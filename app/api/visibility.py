import asyncio
import json
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse

router = APIRouter(prefix="/api")


@router.get("/events")
async def event_history(request: Request) -> dict[str, Any]:
    event_bus = request.app.state.event_bus
    status_tracker = request.app.state.status_tracker
    return {
        "events": event_bus.history(),
        "last_seen": status_tracker.last_seen,
        "reachability": status_tracker.reachability,
        "ir_states": status_tracker.ir_states,
    }


@router.delete("/events")
async def clear_events(request: Request) -> dict[str, str]:
    request.app.state.event_bus.clear()
    return {"status": "cleared"}


@router.get("/events/stream")
async def event_stream(request: Request) -> StreamingResponse:
    event_bus = request.app.state.event_bus

    async def stream():
        yield ": connected\n\n"
        async for event in event_bus.subscribe():
            if await request.is_disconnected():
                break
            yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/status")
async def status(request: Request) -> dict[str, Any]:
    status_tracker = request.app.state.status_tracker
    return {
        "last_seen": status_tracker.last_seen,
        "reachability": status_tracker.reachability,
        "ir_states": status_tracker.ir_states,
    }


@router.post("/status/check/{username}")
async def check_status(username: str, request: Request) -> dict[str, Any]:
    state = await request.app.state.status_tracker.check_camera(username)
    return state


@router.post("/status/check")
async def check_all_status(request: Request) -> dict[str, Any]:
    states = await request.app.state.status_tracker.check_all()
    return states
