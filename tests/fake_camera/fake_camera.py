import asyncio
import hashlib
import hmac
import secrets
from collections.abc import Awaitable, Callable

from fastapi import FastAPI, Request, Response
from fastapi.responses import PlainTextResponse


class DigestState:
    def __init__(self) -> None:
        self.nonce = secrets.token_hex(16)
        self.realm = "fake-hikvision"
        self.username = secrets.token_hex(8)
        self.password = secrets.token_hex(16)
        self.mode: str | None = None
        self.requests: list[dict[str, str]] = []

    def challenge(self) -> Response:
        response = PlainTextResponse("Unauthorized", status_code=401)
        response.headers["WWW-Authenticate"] = (
            f'Digest realm="{self.realm}", qop="auth", '
            f'nonce="{self.nonce}", opaque="fake-opaque"'
        )
        return response

    def authorize(self, authorization: str | None, method: str) -> bool:
        if not authorization or not authorization.startswith("Digest "):
            return False
        fields: dict[str, str] = {}
        for item in authorization[7:].split(","):
            key, separator, value = item.strip().partition("=")
            if separator:
                fields[key] = value.strip('"')
        if fields.get("username") != self.username or fields.get("nonce") != self.nonce:
            return False
        uri = fields.get("uri", "")
        qop = fields.get("qop")
        nc = fields.get("nc", "")
        cnonce = fields.get("cnonce", "")
        ha1 = hashlib.md5(f"{self.username}:{self.realm}:{self.password}".encode()).hexdigest()
        ha2 = hashlib.md5(f"{method}:{uri}".encode()).hexdigest()
        expected = hashlib.md5(
            f"{ha1}:{self.nonce}:{nc}:{cnonce}:{qop}:{ha2}".encode()
        ).hexdigest()
        return hmac.compare_digest(fields.get("response", ""), expected)


fake = DigestState()
app = FastAPI(title="Fake Hikvision ISAPI")


def not_supported() -> Response:
    return PlainTextResponse(
        '<?xml version="1.0"?><ResponseStatus>'
        "<statusCode>1</statusCode><statusString>notSupport</statusString>"
        "</ResponseStatus>",
        status_code=404,
        media_type="application/xml",
    )


@app.post("/__fake__/control")
async def control(request: Request) -> dict[str, str]:
    payload = await request.json()
    mode = payload.get("mode")
    if mode not in {None, "timeout", "500", "401", "slow", "not-supported"}:
        return {"error": "unsupported mode"}
    fake.mode = mode
    return {"mode": fake.mode or ""}


@app.middleware("http")
async def isapi_middleware(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    if not request.url.path.startswith("/ISAPI/"):
        return await call_next(request)
    mode = request.headers.get("X-Fake-Mode", fake.mode)
    if mode == "timeout":
        await asyncio.sleep(2)
        return PlainTextResponse("timeout", status_code=504)
    if mode == "slow":
        await asyncio.sleep(0.5)
    if mode == "401":
        return fake.challenge()
    if mode == "500":
        return PlainTextResponse("internal error", status_code=500)
    if mode == "not-supported":
        return not_supported()
    authorization = request.headers.get("Authorization")
    if not authorization:
        return fake.challenge()
    if not fake.authorize(authorization, request.method):
        return fake.challenge()
    return await call_next(request)


@app.get("/ISAPI/System/status")
async def system_status() -> dict[str, str]:
    return {"deviceName": "Fake Hikvision", "status": "ok"}


@app.get("/ISAPI/Image/channels/{channel}/supplementLight")
async def get_supplement_light(channel: int) -> dict[str, str | int]:
    return {"channel": channel, "supplementLightMode": "close"}


@app.put("/ISAPI/Image/channels/{channel}/supplementLight")
async def put_supplement_light(channel: int, request: Request) -> Response:
    body = await request.body()
    fake.requests.append(
        {"channel": str(channel), "method": "PUT", "body": body.decode("utf-8")}
    )
    return PlainTextResponse(
        '<?xml version="1.0"?><ResponseStatus>'
        "<requestURL>supplementLight</requestURL><statusCode>1</statusCode>"
        "<statusString>OK</statusString></ResponseStatus>",
        status_code=200,
        media_type="application/xml",
    )


@app.put("/ISAPI/PTZCtrl/channels/{channel}/continuous")
async def continuous(channel: int, request: Request) -> Response:
    body = await request.body()
    fake.requests.append(
        {"channel": str(channel), "method": "PUT", "body": body.decode("utf-8")}
    )
    return PlainTextResponse(
        "<ResponseStatus><statusCode>1</statusCode><statusString>OK</statusString></ResponseStatus>",
        status_code=200,
        media_type="application/xml",
    )


@app.put("/ISAPI/PTZCtrl/channels/{channel}/presets/{preset_id}/goto")
async def goto_preset(channel: int, preset_id: int) -> Response:
    fake.requests.append(
        {"channel": str(channel), "method": "PUT", "preset": str(preset_id)}
    )
    return PlainTextResponse(
        "<ResponseStatus><statusCode>1</statusCode><statusString>OK</statusString></ResponseStatus>",
        status_code=200,
        media_type="application/xml",
    )
