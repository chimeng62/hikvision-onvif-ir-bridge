from typing import Literal
from urllib.parse import urlparse

from defusedxml import ElementTree
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class CameraBase(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=200)
    ip: str = Field(min_length=1, max_length=253)
    port: int = Field(default=80, ge=1, le=65535)
    channel: int = Field(default=1, ge=1, le=9999)
    scheme: Literal["http", "https"] = "http"
    timeout_seconds: float = Field(default=5.0, gt=0, le=300)
    actions: list[str] | None = None

    @field_validator("name", "ip")
    @classmethod
    def must_not_be_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("must not be blank")
        return value

    @field_validator("ip")
    @classmethod
    def ip_must_be_host_only(cls, value: str) -> str:
        if "://" in value or "/" in value:
            raise ValueError("ip must be a host name or IP address, not a URL or path")
        return value

    @field_validator("actions")
    @classmethod
    def normalize_actions(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        return [token.strip() for token in value if token.strip()]


class CameraCreate(CameraBase):
    real_user: str = Field(min_length=1, max_length=200)
    real_pass: str = Field(min_length=1, max_length=1000)
    onvif_pass: str = Field(default="", max_length=1000)

    @field_validator("real_user")
    @classmethod
    def real_user_not_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("real_user must not be blank")
        return value


class CameraUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=200)
    ip: str | None = Field(default=None, min_length=1, max_length=253)
    port: int | None = Field(default=None, ge=1, le=65535)
    channel: int | None = Field(default=None, ge=1, le=9999)
    scheme: Literal["http", "https"] | None = None
    timeout_seconds: float | None = Field(default=None, gt=0, le=300)
    actions: list[str] | None = None
    real_user: str | None = Field(default=None, min_length=1, max_length=200)
    real_pass: str | None = Field(default=None, max_length=1000)
    onvif_pass: str | None = Field(default=None, max_length=1000)
    username: str | None = Field(default=None, min_length=1, max_length=200)

    @field_validator("name", "ip", "real_user", "username")
    @classmethod
    def normalize_optional_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            raise ValueError("must not be blank")
        return value

    @field_validator("ip")
    @classmethod
    def ip_must_be_host_only(cls, value: str | None) -> str | None:
        if value is not None and ("://" in value or "/" in value):
            raise ValueError("ip must be a host name or IP address, not a URL or path")
        return value

    @field_validator("actions")
    @classmethod
    def normalize_actions(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        return [token.strip() for token in value if token.strip()]

class CameraPublic(BaseModel):
    name: str
    ip: str
    port: int = 80
    real_user: str
    channel: int = 1
    scheme: Literal["http", "https"] = "http"
    timeout_seconds: float = 5.0
    actions: list[str] | None = None
    onvif_pass_configured: bool = False


class CustomActionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str = Field(min_length=1, max_length=200)
    http_method: Literal["PUT", "POST", "GET"]
    isapi_path: str = Field(min_length=1, max_length=2048)
    xml_payload: str | None = None
    requires_confirmation: bool = False

    @field_validator("label")
    @classmethod
    def label_not_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("label must not be blank")
        return value

    @field_validator("isapi_path")
    @classmethod
    def validate_isapi_path(cls, value: str) -> str:
        value = value.strip()
        if not value.startswith("/ISAPI/"):
            raise ValueError("isapi_path must start with /ISAPI/")
        parsed = urlparse(value)
        if parsed.scheme or parsed.netloc:
            raise ValueError("isapi_path must not contain a scheme or host")
        if ".." in value.replace("\\", "/").split("/"):
            raise ValueError("isapi_path must not contain path traversal")
        if "\\" in value:
            raise ValueError("isapi_path must use forward slashes")
        return value

    @model_validator(mode="after")
    def validate_payload_and_confirmation(self) -> "CustomActionCreate":
        dangerous = (
            "factory", "reboot", "format", "user", "security",
            "firmware", "reset",
        )
        lowered = self.isapi_path.lower()
        if any(marker in lowered for marker in dangerous) and not self.requires_confirmation:
            raise ValueError("dangerous ISAPI path requires requires_confirmation=true")
        if self.http_method in {"PUT", "POST"}:
            if self.xml_payload is None:
                raise ValueError("xml_payload is required for PUT and POST")
            if "{channel}" not in self.xml_payload and self.http_method in {"PUT", "POST"}:
                pass
            try:
                ElementTree.fromstring(self.xml_payload)
            except Exception as exc:
                raise ValueError("xml_payload must be well-formed XML") from exc
        return self


class CustomActionUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str | None = Field(default=None, min_length=1, max_length=200)
    http_method: Literal["PUT", "POST", "GET"] | None = None
    isapi_path: str | None = Field(default=None, min_length=1, max_length=2048)
    xml_payload: str | None = None
    requires_confirmation: bool | None = None

    @model_validator(mode="after")
    def validate_update_payload(self) -> "CustomActionUpdate":
        if self.label is not None:
            self.label = self.label.strip()
            if not self.label:
                raise ValueError("label must not be blank")
        if self.isapi_path is not None:
            value = self.isapi_path.strip()
            if not value.startswith("/ISAPI/"):
                raise ValueError("isapi_path must start with /ISAPI/")
            parsed = urlparse(value)
            if parsed.scheme or parsed.netloc:
                raise ValueError("isapi_path must not contain a scheme or host")
            if ".." in value.replace("\\", "/").split("/"):
                raise ValueError("isapi_path must not contain path traversal")
            if "\\" in value:
                raise ValueError("isapi_path must use forward slashes")
            self.isapi_path = value
        if self.xml_payload is not None:
            try:
                ElementTree.fromstring(self.xml_payload)
            except Exception as exc:
                raise ValueError("xml_payload must be well-formed XML") from exc
        return self
