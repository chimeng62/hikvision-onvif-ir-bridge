import asyncio
import copy
import time
from dataclasses import dataclass
from typing import Any

import httpx
from defusedxml import ElementTree
import xml.etree.ElementTree as StdElementTree

from app.store.repository import ConfigRepository


CONTINUOUS_PATH = "/ISAPI/PTZCtrl/channels/{channel}/continuous"


class IsapiError(RuntimeError):
    pass


@dataclass(frozen=True)
class IsapiResult:
    ok: bool
    status_code: int | None
    message: str
    response_body: bytes | None = None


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


def desired_supplement_mode(payload: str | None) -> str | None:
    if payload is None:
        return None
    try:
        root = ElementTree.fromstring(payload)
    except Exception:
        return None
    for element in root.iter():
        if element.tag.rsplit("}", 1)[-1] == "supplementLightMode":
            return element.text.strip() if element.text else None
    return None


def merge_supplement_mode(existing: bytes, desired_mode: str) -> str:
    root = ElementTree.fromstring(existing)
    mode_element = None
    for element in root.iter():
        if element.tag.rsplit("}", 1)[-1] == "supplementLightMode":
            mode_element = element
            break
    if mode_element is None:
        mode_element = StdElementTree.SubElement(
            root,
            "{http://www.hikvision.com/ver20/XMLSchema}supplementLightMode",
        )
    mode_element.text = desired_mode
    StdElementTree.register_namespace("", "http://www.hikvision.com/ver20/XMLSchema")
    xml = StdElementTree.tostring(root, encoding="utf-8", xml_declaration=True)
    return xml.decode("utf-8")


class IsapiActionEngine:
    def __init__(
        self,
        repository: ConfigRepository,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        event_bus: Any | None = None,
        status_tracker: Any | None = None,
    ) -> None:
        self.repository = repository
        self.transport = transport
        self.event_bus = event_bus
        self.status_tracker = status_tracker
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
        *,
        source: str = "onvif",
        correlation_id: str | None = None,
    ) -> IsapiResult:
        camera = await self.repository.get_camera_for_internal_use(username)
        if camera is None:
            return IsapiResult(False, None, f"unknown camera username: {username}")
        action = await self.repository.get_action(token)
        desired_mode: str | None = None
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
            desired_mode = desired_supplement_mode(payload)
            if (
                method == "PUT"
                and path.endswith("/supplementLight")
                and desired_mode is not None
            ):
                existing = await self._request(
                    camera,
                    username,
                    "GET",
                    path,
                    None,
                    movement=False,
                    source=source,
                    correlation_id=correlation_id,
                )
                if not existing.ok:
                    if existing.status_code in {401, 403}:
                        return existing
                    return IsapiResult(
                        False,
                        existing.status_code,
                        f"could not read existing SupplementLight settings: {existing.message}",
                    )
                if existing.response_body is None:
                    return IsapiResult(
                        False,
                        existing.status_code,
                        "could not read existing SupplementLight settings: empty response",
                    )
                try:
                    payload = merge_supplement_mode(existing.response_body, desired_mode)
                except Exception as exc:
                    return IsapiResult(
                        False,
                        existing.status_code,
                        f"could not merge existing SupplementLight settings: {type(exc).__name__}",
                    )
        result = await self._request(
            camera,
            username,
            method,
            path,
            payload,
            movement=False,
            source=source,
            correlation_id=correlation_id,
        )
        if result.ok and desired_mode is not None and self.status_tracker is not None:
            self.status_tracker.set_ir_state(username, desired_mode)
        return result

    async def _request(
        self,
        camera: dict[str, Any],
        username: str,
        method: str,
        path: str,
        payload: str | None,
        *,
        movement: bool,
        source: str = "onvif",
        correlation_id: str | None = None,
    ) -> IsapiResult:
        async with self._lock(username):
            started = time.monotonic()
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
                        latency_ms = int((time.monotonic() - started) * 1000)
                        if self.event_bus is not None:
                            self.event_bus.emit(
                                kind="isapi",
                                source=source,
                                correlation_id=correlation_id,
                                username=username,
                                camera_name=camera.get("name"),
                                method=method,
                                path=path,
                                status_code=response.status_code,
                                latency_ms=latency_ms,
                                message="camera command succeeded" if 200 <= response.status_code < 300 else None,
                                request_snippet=(payload[:512] if payload else None),
                                response_snippet=(response.text[:512] if response.text else None),
                            )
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
                            return IsapiResult(
                                True,
                                response.status_code,
                                "camera command succeeded",
                                response.content,
                            )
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
        *,
        source: str = "onvif",
        correlation_id: str | None = None,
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
            source=source,
            correlation_id=correlation_id,
        )

    async def stop(
        self,
        username: str,
        *,
        source: str = "onvif",
        correlation_id: str | None = None,
    ) -> IsapiResult:
        return await self.continuous_move(
            username,
            0.0,
            0.0,
            0.0,
            source=source,
            correlation_id=correlation_id,
        )
