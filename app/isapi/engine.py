import asyncio
import copy
import time
from dataclasses import dataclass
from typing import Any

import httpx
from defusedxml import ElementTree

from app.store.repository import ConfigRepository


CONTINUOUS_PATH = "/ISAPI/PTZCtrl/channels/{channel}/continuous"


class IsapiError(RuntimeError):
    pass


@dataclass(frozen=True)
class IsapiResult:
    ok: bool
    status_code: int | None
    message: str


def render_channel(template: str, channel: int) -> str:
    return template.replace("{channel}", str(channel))


def scale_velocity(value: float, limit: float = 100.0) -> int:
    clamped = max(-1.0, min(1.0, value))
    return int(round(clamped * limit))


def extract_status_string(body: bytes) -> str | None:
    if not body:
        return None
    try:
        root = ElementTree.fromstring(body)
    except Exception:
        return None
    for element in root.iter():
        if element.tag.rsplit("}", 1)[-1] == "statusString" and element.text:
            return element.text.strip()
    return None


class IsapiActionEngine:
    def __init__(
        self,
        repository: ConfigRepository,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.repository = repository
        self.transport = transport
        self._locks: dict[str, asyncio.Lock] = {}

    def _lock(self, username: str) -> asyncio.Lock:
        lock = self._locks.get(username)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[username] = lock
        return lock

    def _base_url(self, camera: dict[str, Any]) -> str:
        scheme = camera.get("scheme", "http")
        ip = camera["ip"]
        port = camera.get("port", 80)
        return f"{scheme}://{ip}:{port}"

    async def execute_action(
        self,
        username: str,
        token: str,
    ) -> IsapiResult:
        camera = await self.repository.get_camera_for_internal_use(username)
        if camera is None:
            return IsapiResult(False, None, f"unknown camera username: {username}")
        action = await self.repository.get_action(token)
        if action is None:
            path = f"/ISAPI/PTZCtrl/channels/{camera.get('channel', 1)}/presets/{token}/goto"
            payload = None
            method = "PUT"
        else:
            path = render_channel(action["isapi_path"], camera.get("channel", 1))
            payload = action.get("xml_payload")
            if payload is not None:
                payload = render_channel(payload, camera.get("channel", 1))
            method = action["http_method"]
        return await self._request(camera, username, method, path, payload, movement=False)

    async def _request(
        self,
        camera: dict[str, Any],
        username: str,
        method: str,
        path: str,
        payload: str | None,
        *,
        movement: bool,
    ) -> IsapiResult:
        async with self._lock(username):
            timeout = float(camera.get("timeout_seconds", 5.0))
            base_url = self._base_url(camera)
            auth = httpx.DigestAuth(camera["real_user"], camera["real_pass"])
            client_kwargs: dict[str, Any] = {
                "base_url": base_url,
                "timeout": httpx.Timeout(timeout),
                "auth": auth,
            }
            if self.transport is not None:
                client_kwargs["transport"] = self.transport
            max_attempts = 1 if movement else 3
            backoff = 0.10
            async with httpx.AsyncClient(**client_kwargs) as client:
                for attempt in range(max_attempts):
                    try:
                        content = payload.encode("utf-8") if payload is not None else None
                        headers = {"Content-Type": "application/xml; charset=utf-8"} if content else None
                        response = await client.request(
                            method,
                            path,
                            content=content,
                            headers=headers,
                        )
                    except httpx.TimeoutException:
                        if attempt + 1 >= max_attempts:
                            return IsapiResult(False, None, "camera unreachable: request timed out")
                    except httpx.ConnectError:
                        if attempt + 1 >= max_attempts:
                            return IsapiResult(False, None, "camera unreachable: connection failed")
                    except httpx.HTTPError as exc:
                        return IsapiResult(False, None, f"camera request failed: {type(exc).__name__}")
                    else:
                        if response.status_code in {401, 403}:
                            return IsapiResult(
                                False,
                                response.status_code,
                                "camera authentication rejected",
                            )
                        if response.status_code >= 500:
                            if attempt + 1 >= max_attempts:
                                status_string = extract_status_string(response.content)
                                detail = f" (statusString={status_string})" if status_string else ""
                                if response.status_code == 504:
                                    return IsapiResult(
                                        False,
                                        response.status_code,
                                        "camera unreachable: request timed out",
                                    )
                                return IsapiResult(
                                    False,
                                    response.status_code,
                                    f"camera returned HTTP {response.status_code}{detail}",
                                )
                        elif 200 <= response.status_code < 300:
                            status_string = extract_status_string(response.content)
                            if status_string and status_string.lower() in {"notsupport", "unsupported"}:
                                return IsapiResult(
                                    False,
                                    response.status_code,
                                    "camera reported PTZ/ISAPI not supported",
                                )
                            return IsapiResult(True, response.status_code, "camera command succeeded")
                        else:
                            status_string = extract_status_string(response.content)
                            if response.status_code == 404 and status_string and status_string.lower() in {"notsupport", "unsupported"}:
                                return IsapiResult(
                                    False,
                                    response.status_code,
                                    "camera reported PTZ/ISAPI not supported",
                                )
                            detail = f" (statusString={status_string})" if status_string else ""
                            return IsapiResult(
                                False,
                                response.status_code,
                                f"camera returned HTTP {response.status_code}{detail}",
                            )
                    await asyncio.sleep(backoff)
                    backoff = min(backoff * 2, 0.4)
            return IsapiResult(False, None, "camera request failed")

    async def continuous_move(
        self,
        username: str,
        pan: float,
        tilt: float,
        zoom: float,
    ) -> IsapiResult:
        camera = await self.repository.get_camera_for_internal_use(username)
        if camera is None:
            return IsapiResult(False, None, f"unknown camera username: {username}")
        pan_value = scale_velocity(pan)
        tilt_value = scale_velocity(tilt)
        zoom_value = scale_velocity(zoom)
        payload = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<PTZData xmlns="http://www.hikvision.com/ver20/XMLSchema">'
            f"<pan>{pan_value}</pan><tilt>{tilt_value}</tilt><zoom>{zoom_value}</zoom>"
            "</PTZData>"
        )
        path = render_channel(CONTINUOUS_PATH, camera.get("channel", 1))
        return await self._request(
            camera,
            username,
            "PUT",
            path,
            payload,
            movement=True,
        )

    async def stop(self, username: str) -> IsapiResult:
        return await self.continuous_move(username, 0.0, 0.0, 0.0)
