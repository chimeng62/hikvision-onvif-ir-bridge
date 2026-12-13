from contextlib import asynccontextmanager
from collections.abc import AsyncIterator

from fastapi import FastAPI
from fastapi.responses import RedirectResponse

from app.api.config import get_repository, router as config_router
from app.onvif.routes import router as onvif_router
from app.settings import get_settings
from app.store.repository import ConfigCorruptionError
from app.isapi.engine import IsapiActionEngine
from app.isapi.autostop import AutoStopRegistry


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    try:
        app.state.config_repository = get_repository()
        app.state.isapi_engine = IsapiActionEngine(app.state.config_repository)
        app.state.auto_stop = AutoStopRegistry(app.state.isapi_engine.stop)
    except ConfigCorruptionError as exc:
        raise RuntimeError(str(exc)) from exc
    yield


app = FastAPI(
    title="Hikvision ONVIF-to-ISAPI Bridge",
    version="0.1.0",
    lifespan=lifespan,
)
app.include_router(config_router)
app.include_router(onvif_router)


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
