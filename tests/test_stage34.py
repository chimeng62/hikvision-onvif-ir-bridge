import asyncio

import httpx
import pytest

from app.api.config import get_repository
from app.isapi.engine import IsapiActionEngine, scale_velocity
from app.isapi.autostop import AutoStopRegistry
from app.main import app
from app.store.models import CameraCreate
from app.store.repository import JsonConfigRepository
from tests.fake_camera.fake_camera import app as fake_app, fake, supplement_settings


async def make_engine(tmp_path, **camera_overrides):
    repo = JsonConfigRepository(str(tmp_path))
    camera_values = {
        "name": "Test",
        "ip": "fake",
        "port": 80,
        "real_user": fake.username,
        "real_pass": fake.password,
        "onvif_pass": "virtual-secret",
        "channel": 1,
        "timeout_seconds": 0.05,
    }
    camera_values.update(camera_overrides)
    await repo.create_camera(
        "cam_test",
        CameraCreate.model_validate(camera_values),
    )
    transport = httpx.ASGITransport(app=fake_app)
    return repo, IsapiActionEngine(repo, transport=transport)


@pytest.mark.asyncio
async def test_ir_on_off_payload_matches_seed(tmp_path) -> None:
    repo, engine = await make_engine(tmp_path)
    fake.mode = None
    fake.requests.clear()
    supplement_settings.update({
        "supplementLightMode": "close",
        "mixedLightBrightnessRegulatMode": "auto",
        "whiteLightBrightness": "37",
        "irLightBrightness": "88",
        "nightVisionLevel": "4",
    })

    on = await engine.execute_action("cam_test", "98")
    off = await engine.execute_action("cam_test", "99")

    assert on.ok is True
    assert off.ok is True
    assert fake.requests[0]["method"] == "PUT"
    assert fake.requests[0]["channel"] == "1"
    assert '<SupplementLight xmlns="http://www.hikvision.com/ver20/XMLSchema"' in fake.requests[0]["body"]
    assert "<supplementLightMode>irLight</supplementLightMode>" in fake.requests[0]["body"]
    assert "<mixedLightBrightnessRegulatMode>auto</mixedLightBrightnessRegulatMode>" in fake.requests[0]["body"]
    assert "<whiteLightBrightness>37</whiteLightBrightness>" in fake.requests[0]["body"]
    assert "<irLightBrightness>88</irLightBrightness>" in fake.requests[0]["body"]
    assert "<nightVisionLevel>4</nightVisionLevel>" in fake.requests[0]["body"]
    assert "<supplementLightMode>close</supplementLightMode>" in fake.requests[1]["body"]


@pytest.mark.asyncio
async def test_real_preset_token_hits_preset_goto(tmp_path) -> None:
    _, engine = await make_engine(tmp_path)
    fake.mode = None
    fake.requests.clear()

    result = await engine.execute_action("cam_test", "1")

    assert result.ok is True
    assert fake.requests == [
        {"channel": "1", "method": "PUT", "preset": "1"}
    ]


@pytest.mark.asyncio
async def test_401_500_unsupported_and_timeout_modes(tmp_path) -> None:
    _, engine = await make_engine(tmp_path)

    fake.mode = "401"
    unauthorized = await engine.execute_action("cam_test", "98")

    fake.mode = "500"
    server_error = await engine.execute_action("cam_test", "98")

    fake.mode = "not-supported"
    unsupported = await engine.execute_action("cam_test", "98")

    fake.mode = "timeout"
    timed_out = await engine.execute_action("cam_test", "98")

    fake.mode = None
    assert unauthorized.ok is False
    assert unauthorized.message == "camera authentication rejected"
    assert server_error.ok is False
    assert "500" in server_error.message
    assert unsupported.ok is False
    assert "not supported" in unsupported.message
    assert timed_out.ok is False
    assert "timed out" in timed_out.message


@pytest.mark.asyncio
async def test_velocity_scaling_clamping_stop_and_move_payload(tmp_path) -> None:
    _, engine = await make_engine(tmp_path)
    fake.mode = None
    fake.requests.clear()

    assert scale_velocity(-2.0) == -100
    assert scale_velocity(0.5) == 50
    assert scale_velocity(2.0) == 100

    moved = await engine.continuous_move("cam_test", 0.5, -1.0, 0.25)
    stopped = await engine.stop("cam_test")

    assert moved.ok is True
    assert stopped.ok is True
    assert "<pan>50</pan><tilt>-100</tilt><zoom>25</zoom>" in fake.requests[-2]["body"]
    assert "<pan>0</pan><tilt>0</tilt><zoom>0</zoom>" in fake.requests[-1]["body"]


@pytest.mark.asyncio
async def test_per_camera_locks_do_not_serialize_different_cameras(tmp_path) -> None:
    repo = JsonConfigRepository(str(tmp_path))
    transport = httpx.ASGITransport(app=fake_app)
    engine = IsapiActionEngine(repo, transport=transport)
    for username in ("cam_a", "cam_b"):
        await repo.create_camera(
            username,
            CameraCreate.model_validate(
                {
                    "name": username,
                    "ip": "fake",
                    "port": 80,
                    "real_user": fake.username,
                    "real_pass": fake.password,
                    "onvif_pass": "virtual-secret",
                    "channel": 1,
                    "timeout_seconds": 1,
                }
            ),
        )

    fake.mode = "slow"
    started = asyncio.get_running_loop().time()
    results = await asyncio.gather(
        engine.execute_action("cam_a", "98"),
        engine.execute_action("cam_b", "98"),
    )
    elapsed = asyncio.get_running_loop().time() - started
    fake.mode = None

    assert all(result.ok for result in results)
    assert elapsed < 1.2


def ptz_soap(operation: str, username: str, password: str) -> str:
    extra = ""
    if operation == "GotoPreset":
        extra = "<tptz:PresetToken>98</tptz:PresetToken>"
    elif operation == "ContinuousMove":
        extra = '''<tptz:Velocity>
<tt:PanTilt x="0.5" y="-1"/>
<tt:Zoom x="0.25"/>
</tptz:Velocity><tptz:Timeout>PT1S</tptz:Timeout>'''
    elif operation == "Stop":
        extra = "<tptz:PanTilt>true</tptz:PanTilt><tptz:Zoom>true</tptz:Zoom>"
    return f'''<?xml version="1.0" encoding="UTF-8"?>
<SOAP-ENV:Envelope xmlns:SOAP-ENV="http://www.w3.org/2003/05/soap-envelope"
 xmlns:wsse="http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-secext-1.0.xsd"
 xmlns:wsa="http://www.w3.org/2005/08/addressing"
 xmlns:tptz="http://www.onvif.org/ver20/ptz/wsdl"
 xmlns:tt="http://www.onvif.org/ver10/schema">
 <SOAP-ENV:Header><wsse:Security><wsse:UsernameToken>
 <wsse:Username>{username}</wsse:Username>
 <wsse:Password Type="http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-username-token-profile-1.0#PasswordText">{password}</wsse:Password>
 </wsse:UsernameToken></wsse:Security></SOAP-ENV:Header>
 <SOAP-ENV:Body><tptz:{operation}>{extra}</tptz:{operation}></SOAP-ENV:Body>
</SOAP-ENV:Envelope>'''


@pytest.mark.asyncio
async def test_onvif_goto_continuous_stop_and_rest_test(tmp_path) -> None:
    repo, engine = await make_engine(tmp_path)
    app.state.config_repository = repo
    app.state.isapi_engine = engine
    app.state.auto_stop = AutoStopRegistry(engine.stop)
    app.dependency_overrides[get_repository] = lambda: repo
    fake.mode = None
    fake.requests.clear()

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://bridge.local:8000",
    ) as client:
        goto = await client.post(
            "/onvif/ptz_service",
            content=ptz_soap("GotoPreset", "cam_test", "virtual-secret"),
        )
        move = await client.post(
            "/onvif/ptz_service",
            content=ptz_soap("ContinuousMove", "cam_test", "virtual-secret"),
        )
        stopped = await client.post(
            "/onvif/ptz_service",
            content=ptz_soap("Stop", "cam_test", "virtual-secret"),
        )
        rest = await client.post("/api/cameras/cam_test/actions/98/test")

    app.state.auto_stop.cancel("cam_test")
    app.dependency_overrides.pop(get_repository, None)

    assert goto.status_code == 200
    assert move.status_code == 200
    assert stopped.status_code == 200
    assert rest.status_code == 200
    assert rest.json()["ok"] is True


@pytest.mark.asyncio
async def test_auto_stop_uses_a_stopped_move_payload(tmp_path) -> None:
    _, engine = await make_engine(tmp_path)
    fake.mode = None
    fake.requests.clear()
    registry = AutoStopRegistry(engine.stop)

    registry.replace("cam_test", 0.05)
    await asyncio.sleep(0.12)

    assert fake.requests
    assert "<pan>0</pan><tilt>0</tilt><zoom>0</zoom>" in fake.requests[-1]["body"]
