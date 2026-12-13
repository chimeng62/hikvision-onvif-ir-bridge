import asyncio
import copy
import json
import os
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol

from app.store.models import CameraCreate, CameraUpdate


IR_ON_XML = """<?xml version="1.0" encoding="UTF-8"?>
<SupplementLight xmlns="http://www.hikvision.com/ver20/XMLSchema" version="2.0">
    <supplementLightMode>irLight</supplementLightMode>
    <mixedLightBrightnessRegulatMode>auto</mixedLightBrightnessRegulatMode>
    <whiteLightBrightness>50</whiteLightBrightness>
    <irLightBrightness>100</irLightBrightness>
</SupplementLight>"""

IR_OFF_XML = IR_ON_XML.replace(
    "<supplementLightMode>irLight</supplementLightMode>",
    "<supplementLightMode>close</supplementLightMode>",
)


class ConfigCorruptionError(RuntimeError):
    pass


class ConfigRepository(Protocol):
    async def list_cameras(self) -> dict[str, dict[str, Any]]: ...
    async def get_camera(self, username: str) -> dict[str, Any] | None: ...
    async def get_camera_for_internal_use(self, username: str) -> dict[str, Any] | None: ...
    async def get_action(self, token: str) -> dict[str, Any] | None: ...
    async def create_camera(self, username: str, camera: CameraCreate) -> dict[str, Any]: ...
    async def update_camera(
        self, username: str, update: CameraUpdate
    ) -> dict[str, Any] | None: ...
    async def delete_camera(self, username: str) -> bool: ...
    async def list_actions(self) -> dict[str, dict[str, Any]]: ...
    async def get_action(self, token: str) -> dict[str, Any] | None: ...
    async def create_action(self, token: str, action: dict[str, Any]) -> dict[str, Any]: ...
    async def update_action(
        self, token: str, update: dict[str, Any]
    ) -> dict[str, Any] | None: ...
    async def delete_action(self, token: str) -> bool: ...


class JsonConfigRepository:
    def __init__(self, data_dir: str) -> None:
        self.path = Path(data_dir) / "config.json"
        self._lock = asyncio.Lock()
        self._data: dict[str, Any] = {}
        self._load()

    def _seed_data(self) -> dict[str, Any]:
        return {
            "schema_version": 1,
            "settings": {},
            "cameras": {},
            "custom_actions": {
                "98": {
                    "label": "IR ON",
                    "http_method": "PUT",
                    "isapi_path": "/ISAPI/Image/channels/{channel}/supplementLight",
                    "xml_payload": IR_ON_XML,
                    "requires_confirmation": False,
                },
                "99": {
                    "label": "IR OFF",
                    "http_method": "PUT",
                    "isapi_path": "/ISAPI/Image/channels/{channel}/supplementLight",
                    "xml_payload": IR_OFF_XML,
                    "requires_confirmation": False,
                },
            },
        }

    def _load(self) -> None:
        if not self.path.exists():
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._data = self._seed_data()
            self._atomic_write_sync()
            return
        try:
            with self.path.open("r", encoding="utf-8") as handle:
                data = json.load(handle)
            if not isinstance(data, dict):
                raise ValueError("config root must be a JSON object")
            data.setdefault("schema_version", 1)
            data.setdefault("settings", {})
            data.setdefault("cameras", {})
            data.setdefault("custom_actions", {})
            if not isinstance(data["cameras"], dict) or not isinstance(data["custom_actions"], dict):
                raise ValueError("cameras and custom_actions must be JSON objects")
            for camera in data["cameras"].values():
                if not isinstance(camera, dict):
                    raise ValueError("each camera must be a JSON object")
                camera.setdefault("port", 80)
                camera.setdefault("channel", 1)
                camera.setdefault("scheme", "http")
                camera.setdefault("timeout_seconds", 5.0)
                camera.setdefault("actions", None)
            for action in data["custom_actions"].values():
                if not isinstance(action, dict):
                    raise ValueError("each custom action must be a JSON object")
                action.setdefault("requires_confirmation", False)
            self._data = data
        except (json.JSONDecodeError, OSError, ValueError) as exc:
            timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            backup = self.path.with_name(f"{self.path.name}.corrupt-{timestamp}")
            try:
                shutil.copy2(self.path, backup)
            except OSError as copy_error:
                raise ConfigCorruptionError(
                    f"Cannot read config at {self.path}; could not preserve a backup: {copy_error}"
                ) from exc
            raise ConfigCorruptionError(
                f"Refusing to start: config is invalid. Backup saved at {backup}"
            ) from exc

    def _atomic_write_sync(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_name(f".{self.path.name}.tmp-{os.getpid()}")
        with temporary.open("w", encoding="utf-8") as handle:
            json.dump(self._data, handle, indent=2, ensure_ascii=False)
            handle.flush()
            os.fsync(handle.fileno())
        temporary.replace(self.path)

    async def _save(self) -> None:
        await asyncio.to_thread(self._atomic_write_sync)

    def _public_camera(self, camera: dict[str, Any]) -> dict[str, Any]:
        public = copy.deepcopy(camera)
        public.pop("real_pass", None)
        public.pop("onvif_pass", None)
        public["virtual_password_configured"] = bool(camera.get("onvif_pass"))
        return public

    async def list_cameras(self) -> dict[str, dict[str, Any]]:
        async with self._lock:
            return {
                username: self._public_camera(camera)
                for username, camera in self._data["cameras"].items()
            }

    async def get_camera(self, username: str) -> dict[str, Any] | None:
        async with self._lock:
            camera = self._data["cameras"].get(username)
            return self._public_camera(camera) if camera is not None else None

    async def get_camera_for_internal_use(self, username: str) -> dict[str, Any] | None:
        async with self._lock:
            camera = self._data["cameras"].get(username)
            return copy.deepcopy(camera) if camera is not None else None

    async def create_camera(self, username: str, camera: CameraCreate) -> dict[str, Any]:
        async with self._lock:
            if username in self._data["cameras"]:
                raise KeyError("camera username already exists")
            record = camera.model_dump()
            self._data["cameras"][username] = record
            await self._save()
            return self._public_camera(record)

    async def update_camera(
        self, username: str, update: CameraUpdate
    ) -> dict[str, Any] | None:
        async with self._lock:
            if username not in self._data["cameras"]:
                return None
            values = update.model_dump(exclude_unset=True)
            new_username = values.pop("username", None)
            if new_username is not None and new_username != username:
                if new_username in self._data["cameras"]:
                    raise KeyError("camera username already exists")
                record = self._data["cameras"].pop(username)
            else:
                record = self._data["cameras"][username]
            for field, value in values.items():
                if field in {"real_pass", "onvif_pass"} and (value is None or value == ""):
                    continue
                record[field] = value
            if new_username is not None:
                username = new_username
            self._data["cameras"][username] = record
            await self._save()
            return self._public_camera(record)

    async def delete_camera(self, username: str) -> bool:
        async with self._lock:
            if username not in self._data["cameras"]:
                return False
            del self._data["cameras"][username]
            await self._save()
            return True

    async def list_actions(self) -> dict[str, dict[str, Any]]:
        async with self._lock:
            return copy.deepcopy(self._data["custom_actions"])

    async def get_action(self, token: str) -> dict[str, Any] | None:
        async with self._lock:
            action = self._data["custom_actions"].get(token)
            return copy.deepcopy(action) if action is not None else None

    async def create_action(self, token: str, action: dict[str, Any]) -> dict[str, Any]:
        async with self._lock:
            if token in self._data["custom_actions"]:
                raise KeyError("preset token already exists")
            record = copy.deepcopy(action)
            self._data["custom_actions"][token] = record
            await self._save()
            return copy.deepcopy(record)

    async def update_action(
        self, token: str, update: dict[str, Any]
    ) -> dict[str, Any] | None:
        async with self._lock:
            if token not in self._data["custom_actions"]:
                return None
            record = self._data["custom_actions"][token]
            record.update(copy.deepcopy(update))
            await self._save()
            return copy.deepcopy(record)

    async def delete_action(self, token: str) -> bool:
        async with self._lock:
            if token not in self._data["custom_actions"]:
                return False
            del self._data["custom_actions"][token]
            await self._save()
            return True
