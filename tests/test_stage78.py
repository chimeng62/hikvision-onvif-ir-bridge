import httpx
import pytest

from app.api.config import get_repository
from app.main import app
from app.store.models import CameraCreate
from app.store.repository import JsonConfigRepository


@pytest.mark.asyncio
async def test_dynamic_actions_reset_and_ptz_api(tmp_path) -> None:
    repo = JsonConfigRepository(str(tmp_path))
    app.dependency_overrides[get_repository] = lambda: repo
    app.state.config_repository = repo
    await repo.create_camera(
        "cam_test",
        CameraCreate.model_validate(
            {
                "name": "Test",
                "ip": "192.0.2.10",
                "real_user": "test",
                "real_pass": "test-secret",
                "onvif_pass": "",
                "channel": 1,
            }
        ),
    )

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://bridge") as client:
        actions = await client.get("/api/actions")
        created = await client.post(
            "/api/actions/100",
            json={
                "label": "Status",
                "http_method": "GET",
                "isapi_path": "/ISAPI/System/status",
            },
        )
        listed = await client.get("/api/actions")

    app.dependency_overrides.pop(get_repository, None)

    assert actions.status_code == 200
    assert "98" in actions.json()
    assert "99" in actions.json()
    assert created.status_code == 201
    assert "100" in listed.json()
    assert listed.json()["100"]["label"] == "Status"


@pytest.mark.asyncio
async def test_ui_serves_stage78_shell(tmp_path) -> None:
    repo = JsonConfigRepository(str(tmp_path))
    app.dependency_overrides[get_repository] = lambda: repo
    app.state.config_repository = repo
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://bridge") as client:
        ui = await client.get("/ui/")
        css = await client.get("/ui/style.css")
        js = await client.get("/ui/app.js")
        history = await client.get("/api/events")

    app.dependency_overrides.pop(get_repository, None)
    assert ui.status_code == 200
    assert b"Translation log" in ui.content
    assert b"SUPPORTED ACTIONS" in ui.content
    assert b"IR ON" in ui.content
    assert b"IR OFF" in ui.content
    assert b"How it works" in ui.content
    assert b"system flow" in ui.content.lower()
    assert b"app/onvif/routes.py" in ui.content
    assert b"Routing key" in ui.content
    assert b"Camera ISAPI login username" in ui.content
    assert css.status_code == 200
    assert js.status_code == 200
    assert b"EventSource" in js.content
    assert b"Asia/Phnom_Penh" in js.content
    assert b"GMT+7" in js.content
    assert history.status_code == 200
