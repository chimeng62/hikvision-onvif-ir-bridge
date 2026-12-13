import asyncio
from datetime import datetime, timezone
from typing import Any

import httpx

from app.store.repository import JsonConfigRepository


class StatusTracker:
    def __init__(
        self,
        repository: JsonConfigRepository,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.repository = repository
        self.transport = transport
        self.last_seen: dict[str, dict[str, Any]] = {}
        self.reachability: dict[str, dict[str, Any]] = {}

    def mark_seen(self, username: str, camera_name: str | None, action: str) -> None:
        self.last_seen[username] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "action": action,
            "camera_name": camera_name,
        }

    async def check_camera(self, username: str) -> dict[str, Any]:
        camera = await self.repository.get_camera_for_internal_use(username)
        if camera is None:
            return {"state": "unknown", "message": "camera not found"}
        scheme = camera.get("scheme", "http")
        base = f"{scheme}://{camera['ip']}:{camera.get('port', 80)}"
        timeout = min(float(camera.get("timeout_seconds", 5.0)), 3.0)
        try:
            client_kwargs: dict[str, Any] = {
                "base_url": base,
                "timeout": timeout,
                "auth": httpx.DigestAuth(camera["real_user"], camera["real_pass"]),
            }
            if self.transport is not None:
                client_kwargs["transport"] = self.transport
            async with httpx.AsyncClient(**client_kwargs) as client:
                response = await client.get("/ISAPI/System/status")
        except httpx.TimeoutException:
            state = {"state": "unreachable", "message": "request timed out"}
        except httpx.ConnectError:
            state = {"state": "unreachable", "message": "connection failed"}
        except httpx.HTTPError as exc:
            state = {"state": "unreachable", "message": type(exc).__name__}
        else:
            if response.status_code in {401, 403}:
                state = {"state": "auth_failed", "message": "camera authentication rejected"}
            elif response.status_code == 504:
                state = {"state": "unreachable", "message": "request timed out"}
            elif response.status_code >= 500:
                state = {"state": "reachable", "message": f"HTTP {response.status_code}"}
            elif response.status_code == 404:
                state = {"state": "reachable", "message": "status endpoint unsupported"}
            else:
                state = {"state": "reachable", "message": f"HTTP {response.status_code}"}
        state["checked_at"] = datetime.now(timezone.utc).isoformat()
        self.reachability[username] = state
        return state

    async def check_all(self) -> dict[str, dict[str, Any]]:
        cameras = await self.repository.list_cameras()
        results = await asyncio.gather(
            *(self.check_camera(username) for username in cameras),
            return_exceptions=False,
        )
        return dict(zip(cameras, results))
