import json
from pathlib import Path

import httpx
import pytest

from app.api.config import get_repository
from app.events.bus import EventBus
from app.main import app
from app.status.tracker import StatusTracker
from app.store.models import CameraCreate
from app.store.repository import JsonConfigRepository
from tests.fake_camera.fake_camera import app as fake_app, fake


async def configured_app(tmp_path: Path):
    repo = JsonConfigRepository(str(tmp_path))
    app.dependency_overrides[get_repository] = lambda: repo
    app.state.config_repository = repo
    app.state.event_bus = EventBus(500)
    app.state.status_tracker = StatusTracker(repo)
    await repo.create_camera(
        "cam_test",
        CameraCreate.model_validate(
            {
                "name": "Test",
                "ip": "fake",
                "port": 80,
                "real_user": fake.username,
                "real_pass": fake.password,
                "onvif_pass": "virtual-secret",
                "channel": 1,
                "timeout_seconds": 0.05,
            }
        ),
    )
    return repo


@pytest.mark.asyncio
async def test_event_bus_linked_and_bounded_without_secrets() -> None:
    bus = EventBus(3)
    first = bus.emit(
        kind="soap",
        source="frigate",
        username="cam_test",
        soap_action="GotoPreset",
        auth_result="authorized",
    )
    second = bus.emit(
        kind="isapi",
        source="frigate",
        correlation_id=first.correlation_id,
        username="cam_test",
        method="PUT",
        path="/ISAPI/Image/channels/1/supplementLight",
        status_code=200,
        latency_ms=12,
    )
    bus.emit(kind="soap", source="frigate")
    bus.emit(kind="soap", source="frigate")

    history = bus.history()
    assert len(history) == 3
    assert history[-1]["correlation_id"] != second.correlation_id
    assert all("password" not in json.dumps(item).lower() for item in history)
    assert all("authorization" not in json.dumps(item).lower() for item in history)


@pytest.mark.asyncio
async def test_history_status_ui_and_camera_crud(tmp_path: Path) -> None:
    repo = await configured_app(tmp_path)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://bridge") as client:
        ui = await client.get("/ui/")
        cameras = await client.get("/api/cameras")
        history = await client.get("/api/events")
        status = await client.post("/api/status/check/cam_test")

    app.dependency_overrides.pop(get_repository, None)
    assert ui.status_code == 200
    assert b"Hikvision ONVIF" in ui.content
    assert cameras.status_code == 200
    assert "real_pass" not in cameras.text
    assert "onvif_pass" not in cameras.text
    assert history.status_code == 200
    assert "events" in history.json()
    assert status.status_code == 200
    assert status.json()["state"] in {"reachable", "auth_failed", "unreachable"}


@pytest.mark.asyncio
async def test_status_reachability_modes(tmp_path: Path) -> None:
    repo = await configured_app(tmp_path)
    transport = httpx.ASGITransport(app=fake_app)
    tracker = StatusTracker(repo, transport=transport)

    fake.mode = None
    reachable = await tracker.check_camera("cam_test")

    fake.mode = "401"
    auth_failed = await tracker.check_camera("cam_test")

    fake.mode = "500"
    server_error = await tracker.check_camera("cam_test")

    fake.mode = "timeout"
    unreachable = await tracker.check_camera("cam_test")

    fake.mode = None
    assert reachable["state"] == "reachable"
    assert auth_failed["state"] == "auth_failed"
    assert server_error["state"] == "reachable"
    assert unreachable["state"] == "unreachable"
