import json
from pathlib import Path

import httpx
import pytest
from defusedxml import ElementTree
from fastapi import FastAPI

from app.api.config import get_repository
from app.main import app
from app.store.models import CameraCreate, CustomActionCreate
from app.store.repository import ConfigCorruptionError, JsonConfigRepository


def make_camera(**overrides: object) -> CameraCreate:
    values: dict[str, object] = {
        "name": "Front",
        "ip": "192.0.2.10",
        "port": 80,
        "real_user": "camera-user",
        "real_pass": "camera-secret",
        "onvif_pass": "virtual-secret",
        "channel": 1,
    }
    values.update(overrides)
    return CameraCreate.model_validate(values)


@pytest.mark.asyncio
async def test_seed_and_persistence_across_repository_restart(tmp_path: Path) -> None:
    first = JsonConfigRepository(str(tmp_path))
    actions = await first.list_actions()
    assert set(actions) >= {"98", "99"}
    assert actions["98"]["isapi_path"] == "/ISAPI/Image/channels/{channel}/supplementLight"
    assert "irLight" in actions["98"]["xml_payload"]
    assert "close" in actions["99"]["xml_payload"]

    await first.create_camera("cam_front", make_camera())
    second = JsonConfigRepository(str(tmp_path))
    camera = await second.get_camera("cam_front")
    assert camera is not None
    assert camera["name"] == "Front"
    assert "real_pass" not in camera
    assert "onvif_pass" not in camera


@pytest.mark.asyncio
async def test_blank_password_keeps_existing_value(tmp_path: Path) -> None:
    repo = JsonConfigRepository(str(tmp_path))
    await repo.create_camera("cam", make_camera())
    from app.store.models import CameraUpdate

    updated = await repo.update_camera(
        "cam",
        CameraUpdate.model_validate({"real_pass": "", "onvif_pass": ""}),
    )
    assert updated is not None
    raw = json.loads((tmp_path / "config.json").read_text(encoding="utf-8"))
    assert raw["cameras"]["cam"]["real_pass"] == "camera-secret"
    assert raw["cameras"]["cam"]["onvif_pass"] == "virtual-secret"


@pytest.mark.asyncio
async def test_camera_username_rename_has_no_dangling_key(tmp_path: Path) -> None:
    repo = JsonConfigRepository(str(tmp_path))
    await repo.create_camera("cam_old", make_camera())
    from app.store.models import CameraUpdate

    updated = await repo.update_camera(
        "cam_old", CameraUpdate.model_validate({"username": "cam_new"})
    )
    assert updated is not None
    assert await repo.get_camera("cam_old") is None
    assert await repo.get_camera("cam_new") is not None


def test_corrupt_config_is_backed_up_and_refuses_to_start(tmp_path: Path) -> None:
    path = tmp_path / "config.json"
    path.write_text("{ definitely not json", encoding="utf-8")
    with pytest.raises(ConfigCorruptionError, match="Backup saved"):
        JsonConfigRepository(str(tmp_path))
    backups = list(tmp_path.glob("config.json.corrupt-*"))
    assert len(backups) == 1


def test_validation_rejects_bad_path_xml_and_missing_fields() -> None:
    with pytest.raises(ValueError):
        CustomActionCreate.model_validate(
            {"label": "bad", "http_method": "PUT", "isapi_path": "http://camera/ISAPI/x"}
        )
    with pytest.raises(ValueError):
        CustomActionCreate.model_validate(
            {
                "label": "bad",
                "http_method": "PUT",
                "isapi_path": "/ISAPI/Test",
                "xml_payload": "<broken>",
            }
        )
    with pytest.raises(ValueError):
        CustomActionCreate.model_validate(
            {
                "label": "bad",
                "http_method": "PUT",
                "isapi_path": "/ISAPI/Test",
            }
        )
    with pytest.raises(ValueError):
        CameraCreate.model_validate(
            {
                "name": "Missing",
                "ip": "192.0.2.10",
                "real_user": "camera-user",
            }
        )


def test_dangerous_action_requires_confirmation() -> None:
    with pytest.raises(ValueError, match="requires_confirmation"):
        CustomActionCreate.model_validate(
            {
                "label": "Reboot",
                "http_method": "POST",
                "isapi_path": "/ISAPI/System/reboot",
                "xml_payload": "<Reboot></Reboot>",
            }
        )
    action = CustomActionCreate.model_validate(
        {
            "label": "Reboot",
            "http_method": "POST",
            "isapi_path": "/ISAPI/System/reboot",
            "xml_payload": "<Reboot></Reboot>",
            "requires_confirmation": True,
        }
    )
    assert action.requires_confirmation is True


@pytest.mark.asyncio
async def test_duplicate_action_token_is_rejected(tmp_path: Path) -> None:
    repo = JsonConfigRepository(str(tmp_path))
    action = CustomActionCreate.model_validate(
        {
            "label": "Test",
            "http_method": "GET",
            "isapi_path": "/ISAPI/System/status",
        }
    )
    with pytest.raises(KeyError, match="already exists"):
        await repo.create_action("98", action.model_dump())


@pytest.mark.asyncio
async def test_ir_98_99_regression_and_exact_seed_payload(tmp_path: Path) -> None:
    repo = JsonConfigRepository(str(tmp_path))
    actions = await repo.list_actions()
    ir_on = actions["98"]["xml_payload"]
    ir_off = actions["99"]["xml_payload"]

    assert actions["98"]["isapi_path"] == actions["99"]["isapi_path"]
    assert actions["98"]["isapi_path"] == "/ISAPI/Image/channels/{channel}/supplementLight"
    assert "<supplementLightMode>irLight</supplementLightMode>" in ir_on
    assert "<supplementLightMode>close</supplementLightMode>" in ir_off
    assert "<mixedLightBrightnessRegulatMode>auto</mixedLightBrightnessRegulatMode>" in ir_on
    assert "<whiteLightBrightness>50</whiteLightBrightness>" in ir_on
    assert "<irLightBrightness>100</irLightBrightness>" in ir_on
    ElementTree.fromstring(ir_on)
    ElementTree.fromstring(ir_off)


@pytest.mark.asyncio
async def test_api_never_returns_camera_passwords(tmp_path: Path) -> None:
    repo = JsonConfigRepository(str(tmp_path))
    app.state.config_repository = repo
    app.api_route_dependencies = getattr(app, "api_route_dependencies", {})
    app.dependency_overrides[get_repository] = lambda: repo

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://bridge") as client:
        created = await client.post(
            "/api/cameras/cam_front",
            json={
                "name": "Front",
                "ip": "192.0.2.10",
                "real_user": "camera-user",
                "real_pass": "camera-secret",
                "onvif_pass": "virtual-secret",
            },
        )
        listed = await client.get("/api/cameras")
        action = await client.get("/api/actions/98")

    app.dependency_overrides.pop(get_repository, None)

    assert created.status_code == 201
    created_text = created.text
    assert "camera-secret" not in created_text
    assert "virtual-secret" not in created_text
    assert "real_pass" not in created_text
    assert "onvif_pass" not in created_text
    assert "camera-secret" not in listed.text
    assert "virtual-secret" not in listed.text
    assert action.status_code == 200
