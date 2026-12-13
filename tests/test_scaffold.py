import httpx
import pytest

from app.main import app


@pytest.mark.asyncio
async def test_health_and_ui_routes() -> None:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://bridge") as client:
        health = await client.get("/api/health")
        ui = await client.get("/ui/")
        root = await client.get("/", follow_redirects=False)

    assert health.status_code == 200
    assert health.json()["status"] == "ok"
    assert ui.status_code == 200
    assert root.status_code in {307, 308}
