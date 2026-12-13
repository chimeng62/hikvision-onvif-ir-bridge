import asyncio
import copy
import time
import uuid
from collections import deque
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any, AsyncIterator


@dataclass(frozen=True)
class Event:
    id: str
    correlation_id: str
    timestamp: str
    kind: str
    source: str
    username: str | None = None
    camera_name: str | None = None
    soap_action: str | None = None
    auth_result: str | None = None
    method: str | None = None
    path: str | None = None
    status_code: int | None = None
    latency_ms: int | None = None
    message: str | None = None
    request_snippet: str | None = None
    response_snippet: str | None = None


class EventBus:
    def __init__(self, max_size: int = 500) -> None:
        self._buffer: deque[Event] = deque(maxlen=max_size)
        self._subscribers: set[asyncio.Queue[Event]] = set()

    def emit(
        self,
        *,
        kind: str,
        source: str,
        correlation_id: str | None = None,
        username: str | None = None,
        camera_name: str | None = None,
        soap_action: str | None = None,
        auth_result: str | None = None,
        method: str | None = None,
        path: str | None = None,
        status_code: int | None = None,
        latency_ms: int | None = None,
        message: str | None = None,
        request_snippet: str | None = None,
        response_snippet: str | None = None,
    ) -> Event:
        event = Event(
            id=str(uuid.uuid4()),
            correlation_id=correlation_id or str(uuid.uuid4()),
            timestamp=datetime.now(timezone.utc).isoformat(),
            kind=kind,
            source=source,
            username=username,
            camera_name=camera_name,
            soap_action=soap_action,
            auth_result=auth_result,
            method=method,
            path=path,
            status_code=status_code,
            latency_ms=latency_ms,
            message=message,
            request_snippet=request_snippet,
            response_snippet=response_snippet,
        )
        self._buffer.append(event)
        for queue in list(self._subscribers):
            queue.put_nowait(event)
        return event

    def history(self) -> list[dict[str, Any]]:
        return [asdict(copy.deepcopy(event)) for event in self._buffer]

    def clear(self) -> None:
        self._buffer.clear()

    async def subscribe(self) -> AsyncIterator[dict[str, Any]]:
        queue: asyncio.Queue[Event] = asyncio.Queue()
        self._subscribers.add(queue)
        try:
            while True:
                event = await queue.get()
                yield asdict(event)
        finally:
            self._subscribers.discard(queue)
