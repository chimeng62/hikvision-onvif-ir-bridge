from fastapi import FastAPI
from fastapi.responses import RedirectResponse

from app.settings import get_settings

app = FastAPI(title="Hikvision ONVIF-to-ISAPI Bridge", version="0.1.0")


@app.get("/", include_in_schema=False)
async def root() -> RedirectResponse:
    return RedirectResponse(url="/ui/")


@app.get("/api/health")
async def health() -> dict[str, str]:
    settings = get_settings()
    return {
        "status": "ok",
        "mode": "fake-camera" if settings.fake_camera_url else "standalone",
    }


@app.get("/ui/")
async def ui() -> dict[str, str]:
    return {"status": "Stage 0 scaffold"}
