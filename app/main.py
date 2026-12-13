import asyncio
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
from app.events.bus import EventBus
from app.status.tracker import StatusTracker
from app.api.visibility import router as visibility_router
from pathlib import Path
from fastapi.staticfiles import StaticFiles


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    try:
        app.state.config_repository = get_repository()
        settings = get_settings()
        app.state.event_bus = EventBus(settings.log_buffer_size)
        app.state.status_tracker = StatusTracker(app.state.config_repository)
        app.state.isapi_engine = IsapiActionEngine(
            app.state.config_repository,
            event_bus=app.state.event_bus,
            status_tracker=app.state.status_tracker,
        )
        app.state.auto_stop = AutoStopRegistry(app.state.isapi_engine.stop)
    except ConfigCorruptionError as exc:
        raise RuntimeError(str(exc)) from exc

    async def periodic_reachability_check() -> None:
        while True:
            try:
                await app.state.status_tracker.check_all()
            except Exception:
                pass
            await asyncio.sleep(60)

    check_task = asyncio.create_task(periodic_reachability_check())
    try:
        yield
    finally:
        check_task.cancel()
        await asyncio.gather(check_task, return_exceptions=True)


app = FastAPI(
    title="Hikvision ONVIF-to-ISAPI Bridge",
    version="0.1.0",
    lifespan=lifespan,
)
app.include_router(config_router)
app.include_router(onvif_router)
app.include_router(visibility_router)

static_dir = Path(__file__).resolve().parent / "web" / "static"
app.mount("/ui", StaticFiles(directory=static_dir, html=True), name="ui")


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
