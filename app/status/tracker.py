import asyncio
from datetime import datetime, timezone
from typing import Any

import httpx
from defusedxml import ElementTree

from app.store.repository import JsonConfigRepository


def _parse_supplement_mode(body: bytes) -> str | None:
    if not body:
        return None
    try:
        root = ElementTree.fromstring(body)
    except Exception:
        return None
    for element in root.iter():
        if element.tag.rsplit("}", 1)[-1] == "supplementLightMode":
            return element.text.strip() if element.text else None
    return None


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
        self.ir_states: dict[str, str] = {}

    def set_ir_state(self, username: str, mode: str | None) -> None:
        if mode == "irLight":
            self.ir_states[username] = "on"
        elif mode == "close":
            self.ir_states[username] = "off"
        else:
            self.ir_states[username] = "unknown"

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
                if response.status_code not in {401, 403, 504}:
                    channel = camera.get("channel", 1)
                    try:
                        light_resp = await client.get(f"/ISAPI/Image/channels/{channel}/supplementLight")
                        if 200 <= light_resp.status_code < 300:
                            self.set_ir_state(username, _parse_supplement_mode(light_resp.content))
                    except httpx.HTTPError:
                        pass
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
