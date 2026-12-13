import httpx
import pytest

from tests.fake_camera.fake_camera import app, fake


@pytest.mark.asyncio
async def test_digest_auth_and_status() -> None:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://fake",
        auth=httpx.DigestAuth(fake.username, fake.password),
    ) as client:
        response = await client.get("/ISAPI/System/status")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


@pytest.mark.asyncio
async def test_unauthorized_status_injection() -> None:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://fake",
        auth=httpx.DigestAuth(fake.username, fake.password),
        headers={"X-Fake-Mode": "401"},
    ) as client:
        response = await client.get("/ISAPI/System/status")
    assert response.status_code == 401


@pytest.mark.asyncio
async def test_ir_presets_and_fault_injections() -> None:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://fake",
        auth=httpx.DigestAuth(fake.username, fake.password),
    ) as client:
        fake.requests.clear()
        ir_on = """<SupplementLight xmlns="http://www.hikvision.com/ver20/XMLSchema">
<supplementLightMode>irLight</supplementLightMode>
<mixedLightBrightnessRegulatMode>auto</mixedLightBrightnessRegulatMode>
<whiteLightBrightness>50</whiteLightBrightness>
<irLightBrightness>100</irLightBrightness>
</SupplementLight>"""
        ir_off = ir_on.replace("irLight</supplementLightMode>", "close</supplementLightMode>")
        on_response = await client.put(
            "/ISAPI/Image/channels/1/supplementLight",
            content=ir_on,
            headers={"Content-Type": "application/xml"},
        )
        off_response = await client.put(
            "/ISAPI/Image/channels/1/supplementLight",
            content=ir_off,
            headers={"Content-Type": "application/xml"},
        )
        not_supported = await client.get(
            "/ISAPI/System/status",
            headers={"X-Fake-Mode": "not-supported"},
        )

    assert on_response.status_code == 200
    assert off_response.status_code == 200
    assert not_supported.status_code == 404
    assert b"notSupport" in not_supported.content
    assert "irLight" in fake.requests[0]["body"]
    assert "close" in fake.requests[1]["body"]
