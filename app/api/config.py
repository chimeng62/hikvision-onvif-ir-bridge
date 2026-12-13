from fastapi import APIRouter, Depends, HTTPException, status

from app.settings import get_settings
from app.store.models import (
    CameraCreate,
    CameraUpdate,
    CustomActionCreate,
    CustomActionUpdate,
)
from app.store.repository import JsonConfigRepository

router = APIRouter(prefix="/api")


def get_repository() -> JsonConfigRepository:
    settings = get_settings()
    repository = getattr(get_repository, "_repository", None)
    if repository is None:
        repository = JsonConfigRepository(settings.data_dir)
        setattr(get_repository, "_repository", repository)
    return repository


def validate_username(username: str) -> str:
    username = username.strip()
    if not username:
        raise HTTPException(status_code=422, detail="camera username must not be blank")
    return username


def validate_token(token: str) -> str:
    token = token.strip()
    if not token:
        raise HTTPException(status_code=422, detail="preset token must not be blank")
    return token


@router.get("/cameras")
async def list_cameras(repo: JsonConfigRepository = Depends(get_repository)) -> dict:
    return await repo.list_cameras()


@router.get("/cameras/{username}")
async def get_camera(
    username: str, repo: JsonConfigRepository = Depends(get_repository)
) -> dict:
    username = validate_username(username)
    camera = await repo.get_camera(username)
    if camera is None:
        raise HTTPException(status_code=404, detail="camera not found")
    return camera


@router.post("/cameras/{username}", status_code=status.HTTP_201_CREATED)
async def create_camera(
    username: str,
    camera: CameraCreate,
    repo: JsonConfigRepository = Depends(get_repository),
) -> dict:
    username = validate_username(username)
    try:
        return await repo.create_camera(username, camera)
    except KeyError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.put("/cameras/{username}")
async def update_camera(
    username: str,
    update: CameraUpdate,
    repo: JsonConfigRepository = Depends(get_repository),
) -> dict:
    username = validate_username(username)
    try:
        camera = await repo.update_camera(username, update)
    except KeyError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if camera is None:
        raise HTTPException(status_code=404, detail="camera not found")
    return camera


@router.delete("/cameras/{username}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_camera(
    username: str, repo: JsonConfigRepository = Depends(get_repository)
) -> None:
    username = validate_username(username)
    if not await repo.delete_camera(username):
        raise HTTPException(status_code=404, detail="camera not found")


@router.get("/actions")
async def list_actions(repo: JsonConfigRepository = Depends(get_repository)) -> dict:
    return await repo.list_actions()


@router.get("/actions/{token}")
async def get_action(
    token: str, repo: JsonConfigRepository = Depends(get_repository)
) -> dict:
    token = validate_token(token)
    action = await repo.get_action(token)
    if action is None:
        raise HTTPException(status_code=404, detail="custom action not found")
    return action


@router.post("/actions/{token}", status_code=status.HTTP_201_CREATED)
async def create_action(
    token: str,
    action: CustomActionCreate,
    repo: JsonConfigRepository = Depends(get_repository),
) -> dict:
    token = validate_token(token)
    try:
        return await repo.create_action(token, action.model_dump())
    except KeyError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.put("/actions/{token}")
async def update_action(
    token: str,
    update: CustomActionUpdate,
    repo: JsonConfigRepository = Depends(get_repository),
) -> dict:
    token = validate_token(token)
    existing = await repo.get_action(token)
    if existing is None:
        raise HTTPException(status_code=404, detail="custom action not found")
    merged = dict(existing)
    merged.update(update.model_dump(exclude_unset=True, exclude_none=True))
    if merged.get("http_method") in {"PUT", "POST"} and not merged.get("xml_payload"):
        raise HTTPException(status_code=422, detail="xml_payload is required for PUT and POST")
    try:
        validated = CustomActionCreate.model_validate(merged)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=exc.errors()) from exc
    result = await repo.update_action(token, validated.model_dump())
    return result if result is not None else {}


@router.delete("/actions/{token}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_action(
    token: str, repo: JsonConfigRepository = Depends(get_repository)
) -> None:
    token = validate_token(token)
    if not await repo.delete_action(token):
        raise HTTPException(status_code=404, detail="custom action not found")


@router.post("/cameras/{username}/actions/{token}/test")
async def test_camera_action(
    username: str,
    token: str,
    repo: JsonConfigRepository = Depends(get_repository),
) -> dict:
    from app.main import app

    username = validate_username(username)
    token = validate_token(token)
    engine = app.state.isapi_engine
    import uuid
    result = await engine.execute_action(
        username,
        token,
        source="ui",
        correlation_id=str(uuid.uuid4()),
    )
    if not result.ok:
        raise HTTPException(status_code=502, detail=result.message)
    return {
        "ok": True,
        "status_code": result.status_code,
        "message": result.message,
    }



@router.post("/cameras/{username}/ptz/{direction}")
async def ptz_direction(
    username: str,
    direction: str,
    repo: JsonConfigRepository = Depends(get_repository),
) -> dict:
    from app.main import app

    username = validate_username(username)
    if direction == "stop":
        app.state.auto_stop.cancel(username)
        result = await app.state.isapi_engine.stop(username, source="ui")
        if not result.ok:
            raise HTTPException(status_code=502, detail=result.message)
        return {"ok": True, "message": result.message}
    vectors = {
        "up": (0.0, 1.0, 0.0),
        "down": (0.0, -1.0, 0.0),
        "left": (-1.0, 0.0, 0.0),
        "right": (1.0, 0.0, 0.0),
        "zoom_in": (0.0, 0.0, 1.0),
        "zoom_out": (0.0, 0.0, -1.0),
    }
    if direction not in vectors:
        raise HTTPException(status_code=404, detail="unknown PTZ direction")
    pan, tilt, zoom = vectors[direction]
    result = await app.state.isapi_engine.continuous_move(
        username,
        pan,
        tilt,
        zoom,
        source="ui",
    )
    if not result.ok:
        raise HTTPException(status_code=502, detail=result.message)
    app.state.auto_stop.replace(username, 5.0)
    return {"ok": True, "message": result.message}


@router.post("/cameras/{username}/ptz/stop")
async def ptz_stop(
    username: str,
    repo: JsonConfigRepository = Depends(get_repository),
) -> dict:
    from app.main import app

    username = validate_username(username)
    app.state.auto_stop.cancel(username)
    result = await app.state.isapi_engine.stop(username, source="ui")
    if not result.ok:
        raise HTTPException(status_code=502, detail=result.message)
    return {"ok": True, "message": result.message}
