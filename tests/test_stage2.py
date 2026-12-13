import base64
import hashlib
from pathlib import Path

import httpx
import pytest
from defusedxml import ElementTree

from app.api.config import get_repository
from app.main import app
from app.store.models import CameraCreate
from app.store.repository import JsonConfigRepository


def digest_soap(
    operation: str,
    username: str,
    password: str,
    nonce: bytes = b"stage2-nonce",
    created: str = "2026-12-13T06:00:00Z",
) -> str:
    encoded_nonce = base64.b64encode(nonce).decode("ascii")
    digest = base64.b64encode(
        hashlib.sha1(nonce + created.encode("utf-8") + password.encode("utf-8")).digest()
    ).decode("ascii")
    return f'''<?xml version="1.0" encoding="UTF-8"?>
<SOAP-ENV:Envelope xmlns:SOAP-ENV="http://www.w3.org/2003/05/soap-envelope"
 xmlns:wsse="http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-secext-1.0.xsd"
 xmlns:wsa="http://www.w3.org/2005/08/addressing">
 <SOAP-ENV:Header>
  <wsa:MessageID>urn:uuid:test-message</wsa:MessageID>
  <wsse:Security>
   <wsse:UsernameToken>
    <wsse:Username>{username}</wsse:Username>
    <wsse:Password Type="http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-username-token-profile-1.0#PasswordDigest">{digest}</wsse:Password>
    <wsse:Nonce EncodingType="http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-software-ecprofile-1.0#Base64Binary">{encoded_nonce}</wsse:Nonce>
    <wsse:Created>{created}</wsse:Created>
   </wsse:UsernameToken>
  </wsse:Security>
 </SOAP-ENV:Header>
 <SOAP-ENV:Body><tds:{operation} xmlns:tds="http://www.onvif.org/ver10/device/wsdl"/></SOAP-ENV:Body>
</SOAP-ENV:Envelope>'''


def text_soap(operation: str, username: str, password: str) -> str:
    return f'''<?xml version="1.0" encoding="UTF-8"?>
<SOAP-ENV:Envelope xmlns:SOAP-ENV="http://www.w3.org/2003/05/soap-envelope"
 xmlns:wsse="http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-secext-1.0.xsd">
 <SOAP-ENV:Header><wsse:Security><wsse:UsernameToken>
 <wsse:Username>{username}</wsse:Username>
 <wsse:Password Type="http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-username-token-profile-1.0#PasswordText">{password}</wsse:Password>
 </wsse:UsernameToken></wsse:Security></SOAP-ENV:Header>
 <SOAP-ENV:Body><trt:{operation} xmlns:trt="http://www.onvif.org/ver10/media/wsdl"/></SOAP-ENV:Body>
</SOAP-ENV:Envelope>'''


async def configure_repository(tmp_path: Path) -> JsonConfigRepository:
    repo = JsonConfigRepository(str(tmp_path))
    app.dependency_overrides[get_repository] = lambda: repo
    app.state.config_repository = repo
    await repo.create_camera(
        "cam_front",
        CameraCreate.model_validate(
            {
                "name": "Front",
                "ip": "192.0.2.10",
                "real_user": "camera-user",
                "real_pass": "camera-secret",
                "onvif_pass": "virtual-secret",
                "actions": ["98", "99"],
            }
        ),
    )
    await repo.create_camera(
        "cam_back",
        CameraCreate.model_validate(
            {
                "name": "Back",
                "ip": "192.0.2.11",
                "real_user": "camera-user",
                "real_pass": "camera-secret",
                "onvif_pass": "virtual-back-secret",
                "actions": ["98"],
            }
        ),
    )
    return repo


@pytest.mark.asyncio
async def test_digest_auth_routes_two_cameras_and_presets(tmp_path: Path) -> None:
    await configure_repository(tmp_path)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://bridge.local:8000",
        headers={"host": "bridge.local:8000"},
    ) as client:
        front_profiles = await client.post(
            "/onvif/media_service",
            content=text_soap("GetProfiles", "cam_front", "virtual-secret"),
        )
        back_presets = await client.post(
            "/onvif/ptz_service",
            content=digest_soap("GetPresets", "cam_back", "virtual-back-secret"),
        )
        front_presets = await client.post(
            "/onvif/ptz_service",
            content=digest_soap("GetPresets", "cam_front", "virtual-secret"),
        )

    app.dependency_overrides.pop(get_repository, None)

    assert front_profiles.status_code == 200
    assert b"Profile_1" in front_profiles.content
    assert b"VSrc_1" in front_profiles.content
    assert b"VEnc_1" in front_profiles.content
    assert b"PTZCfg_1" in front_profiles.content
    assert back_presets.status_code == 200
    assert b'token="98"' in back_presets.content
    assert b'token="99"' not in back_presets.content
    assert front_presets.status_code == 200
    assert b'token="98"' in front_presets.content
    assert b'token="99"' in front_presets.content


@pytest.mark.asyncio
async def test_wrong_password_unknown_user_and_malformed_xml(tmp_path: Path) -> None:
    await configure_repository(tmp_path)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://bridge.local:8000",
    ) as client:
        wrong = await client.post(
            "/onvif/media_service",
            content=text_soap("GetProfiles", "cam_front", "wrong"),
        )
        unknown = await client.post(
            "/onvif/media_service",
            content=text_soap("GetProfiles", "unknown", "anything"),
        )
        malformed = await client.post(
            "/onvif/device_service",
            content=b"<Envelope>",
        )

    app.dependency_overrides.pop(get_repository, None)

    assert wrong.status_code == 500
    assert b"NotAuthorized" in wrong.content
    assert unknown.status_code == 500
    assert b"NotAuthorized" in unknown.content
    assert malformed.status_code == 500
    assert b"malformed SOAP XML" in malformed.content


@pytest.mark.asyncio
async def test_password_text_and_unauthenticated_date_time(tmp_path: Path) -> None:
    await configure_repository(tmp_path)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://bridge.local:8000",
    ) as client:
        text = await client.post(
            "/onvif/media_service",
            content=text_soap("GetProfiles", "cam_front", "virtual-secret"),
        )
        date = await client.post(
            "/onvif/device_service",
            content=b'''<SOAP-ENV:Envelope xmlns:SOAP-ENV="http://www.w3.org/2003/05/soap-envelope"><SOAP-ENV:Header><wsa:MessageID xmlns:wsa="http://www.w3.org/2005/08/addressing">urn:test</wsa:MessageID></SOAP-ENV:Header><SOAP-ENV:Body><tds:GetSystemDateAndTime xmlns:tds="http://www.onvif.org/ver10/device/wsdl"/></SOAP-ENV:Body></SOAP-ENV:Envelope>''',
        )

    app.dependency_overrides.pop(get_repository, None)

    assert text.status_code == 200
    assert date.status_code == 200
    root = ElementTree.fromstring(date.content)
    assert any(element.tag.rsplit("}", 1)[-1] == "UTCDateTime" for element in root.iter())


@pytest.mark.asyncio
async def test_empty_virtual_password_routes_by_username(tmp_path: Path) -> None:
    repo = await configure_repository(tmp_path)
    repo._data["cameras"]["cam_front"]["onvif_pass"] = ""
    transport = httpx.ASGITransport(app=app)
    app.state.config_repository = repo
    app.dependency_overrides[get_repository] = lambda: repo
    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://bridge.local:8000",
    ) as client:
        response = await client.post(
            "/onvif/media_service",
            content=text_soap("GetProfiles", "cam_front", "any-password"),
        )

    app.dependency_overrides.pop(get_repository, None)
    assert response.status_code == 200
