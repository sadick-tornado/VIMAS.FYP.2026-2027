"""Monitoring lifecycle, authenticated live video, and status endpoints."""

import asyncio
import logging

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Query,
    Request,
)
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from app.api.dependencies import current_user
from app.core.permissions import require_permission
from app.core.security import read_access_token
from app.database.models import User
from app.services.monitoring.manager import monitoring_service


logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/monitoring",
    tags=["monitoring"],
)


class StartInput(BaseModel):
    camera_ids: list[str] | None = None
    model_ids: list[str] | None = None


class MonitoringModelsInput(BaseModel):
    model_ids: list[str]


@router.get("")
def status(
    _: User = Depends(current_user),
):
    """Return current monitoring and active-camera status."""

    return monitoring_service.status()


@router.post("/start")
def start(
    request: Request,
    data: StartInput = StartInput(),
    _: User = Depends(require_permission("monitoring.control")),
):
    """Start camera capture and YOLO inference."""

    loop = asyncio.get_running_loop()

    def publish(message: dict) -> None:
        """
        Called from camera inference threads.

        Schedule WebSocket broadcasting on the FastAPI event loop
        without blocking the camera inference thread.
        """

        try:
            future = asyncio.run_coroutine_threadsafe(
                request.app.state.ws_hub.broadcast(message),
                loop,
            )

            def report_failure(completed):
                try:
                    completed.result()
                except Exception:
                    logger.exception(
                        "WebSocket broadcast failed"
                    )

            future.add_done_callback(report_failure)

        except Exception:
            logger.exception(
                "Could not schedule WebSocket broadcast"
            )

    monitoring_service._event_callback = publish

    try:
        return monitoring_service.start(
            data.camera_ids,
            model_ids=data.model_ids,
        )

    except Exception as exc:
        logger.exception(
            "Could not start monitoring"
        )

        raise HTTPException(
            status_code=409,
            detail=str(exc),
        ) from exc


@router.post("/models")
def configure_monitoring_models(
    data: MonitoringModelsInput,
    _: User = Depends(require_permission("monitoring.control")),
):
    """Select or hot-swap active live monitoring models (General, Fire & Smoke, or All simultaneously)."""
    try:
        return monitoring_service.configure_models(data.model_ids)
    except Exception as exc:
        logger.exception("Could not configure live monitoring models")
        raise HTTPException(
            status_code=409,
            detail=str(exc),
        ) from exc


@router.post("/stop")
def stop(
    _: User = Depends(require_permission("monitoring.control")),
):
    """Stop monitoring and release camera resources."""

    return monitoring_service.stop()


@router.get("/stream/{camera_id}")
def stream_camera(
    camera_id: str,
    token: str = Query(
        default="",
        description="Valid VIMAS access token for browser image streaming.",
    ),
):
    """
    Return an authenticated MJPEG camera stream.

    HTML image elements cannot attach an Authorization header. This
    endpoint therefore accepts the same signed access token through a
    query parameter, similar to the existing WebSocket endpoint.

    The token is validated before the stream is opened.
    """

    if not token or not read_access_token(token):
        raise HTTPException(
            status_code=401,
            detail="A valid VIMAS access token is required.",
        )

    if not monitoring_service.has_pipeline(camera_id):
        raise HTTPException(
            status_code=404,
            detail=(
                "No active monitoring pipeline exists for this camera. "
                "Start monitoring first."
            ),
        )

    return StreamingResponse(
        monitoring_service.mjpeg_stream(camera_id),
        media_type="multipart/x-mixed-replace; boundary=frame",
        headers={
            "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
            "Pragma": "no-cache",
            "Expires": "0",
            "X-Accel-Buffering": "no",
        },
    )