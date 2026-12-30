"""Monitoring lifecycle, authenticated live video, and status endpoints."""

import asyncio
import logging

import anyio
from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Query,
    Request,
)
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.dependencies import current_user
from app.core.ai_containment import assert_vehicledino_allowed_if_requested
from app.core.permissions import has_permission, require_permission
from app.core.tenancy import assert_site_access
from app.database.session import SessionLocal, get_db
from app.services.auth_sessions import authenticate_live_principal
from app.services.connectivity.security import redact_secrets
from app.database.models import Camera, CameraInventory, User
from app.services.monitoring.manager import monitoring_service
from app.services.vehicles.plates import mask_plate_for_viewer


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


class MonitoringVehicleIntelligenceInput(BaseModel):
    enabled: bool | None = None
    anpr_enabled: bool | None = None
    ocr_model: str | None = None
    attributes_enabled: bool | None = None
    make_model_enabled: bool | None = None


@router.get("")
def status(
    _: User = Depends(current_user),
):
    """Return current monitoring and active-camera status."""

    return monitoring_service.status()


def _assert_monitoring_camera_site_access(db: Session, user: User | None, camera_id: str) -> None:
    if user is None:
        return
    cam = db.get(Camera, camera_id)
    if cam is not None and cam.site_id:
        assert_site_access(db, user, cam.site_id)
        return
    inv = db.get(CameraInventory, camera_id)
    if inv is not None and inv.site_id:
        assert_site_access(db, user, inv.site_id)


@router.post("/start")
async def start(
    request: Request,
    data: StartInput = StartInput(),
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("monitoring.control")),
):
    """Start camera capture and YOLO inference without blocking the ASGI event loop (FNC-001)."""
    camera_ids = list(data.camera_ids) if data.camera_ids is not None else None
    model_ids = list(data.model_ids) if data.model_ids is not None else None

    def _check_camera_access() -> None:
        for cid in camera_ids or []:
            _assert_monitoring_camera_site_access(db, user, cid)

    await anyio.to_thread.run_sync(_check_camera_access)

    loop = getattr(request.app.state, "event_loop", None)
    if loop is None or loop.is_closed():
        loop = asyncio.get_running_loop()
    ws_hub = request.app.state.ws_hub

    def publish(message: dict) -> None:
        """
        Called from camera inference threads.

        Schedule role-redacted WebSocket broadcasting on the FastAPI event loop
        without blocking the camera inference thread.
        """
        if loop.is_closed():
            return
        try:
            future = asyncio.run_coroutine_threadsafe(
                ws_hub.broadcast(message),
                loop,
            )

            def report_failure(completed) -> None:
                if completed.cancelled():
                    return
                exc = completed.exception()
                if exc is not None:
                    logger.warning("WebSocket broadcast failed: %s", exc)

            future.add_done_callback(report_failure)
        except RuntimeError:
            # Event loop shut down concurrently with an inference thread callback.
            return
        except Exception:
            logger.exception("Could not schedule WebSocket broadcast")

    monitoring_service.set_event_callback(publish)

    try:
        return await anyio.to_thread.run_sync(
            lambda: monitoring_service.start(
                camera_ids,
                model_ids=model_ids,
            )
        )
    except Exception as exc:
        logger.exception("Could not start monitoring")
        raise HTTPException(
            status_code=409,
            detail=redact_secrets(str(exc)),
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


@router.post("/vehicle-intelligence")
def configure_monitoring_vehicle_intelligence(
    data: MonitoringVehicleIntelligenceInput,
    _: User = Depends(require_permission("monitoring.control")),
):
    """Toggle Vehicle Intelligence (ANPR / Colour & Type / Experimental Make & Model) for live streams."""
    try:
        assert_vehicledino_allowed_if_requested(data.make_model_enabled)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return monitoring_service.configure_vehicle_intelligence(
        enabled=data.enabled,
        anpr_enabled=data.anpr_enabled,
        ocr_model=data.ocr_model,
        attributes_enabled=data.attributes_enabled,
        make_model_enabled=data.make_model_enabled,
    )


@router.post("/stop")
def stop(
    _: User = Depends(require_permission("monitoring.control")),
):
    """Stop monitoring and release camera resources."""

    return monitoring_service.stop()


@router.get("/context/{camera_id}")
def get_live_camera_context(
    camera_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
):
    """Return recent rolling live detection frames for an active camera to warm-start Contextual Overlay."""
    _assert_monitoring_camera_site_access(db, user, camera_id)
    can_full_plate = has_permission(user, "vehicles.read_full")
    camera_name, frames = monitoring_service.get_recent_camera_frames(camera_id)

    sanitized_frames = []
    for fr in frames:
        dets = []
        for d in fr.get("detections") or []:
            if not isinstance(d, dict):
                continue
            item = dict(d)
            if not can_full_plate and item.get("plate_text"):
                item["plate_text"] = mask_plate_for_viewer(str(item["plate_text"]))
            dets.append(item)
        sanitized_frames.append({**fr, "detections": dets})

    return {
        "camera_id": str(camera_id),
        "camera_name": camera_name or None,
        "active": monitoring_service.has_pipeline(camera_id),
        "plate_masked": not can_full_plate,
        "frames": sanitized_frames,
    }


@router.get("/stream/{camera_id}")
def stream_camera(
    camera_id: str,
    request: Request,
    raw: bool = Query(
        default=False,
        description="When true, stream the untouched original camera feed without AI overlays (requires vehicles.read_full).",
    ),
    ticket: str = Query(
        default="",
        description="Optional 60s single-use media ticket for non-cookie MJPEG streaming.",
    ),
    db: Session = Depends(get_db),
):
    """
    Return an authenticated MJPEG camera stream (role-aware: viewers receive plate-blurred/masked frames).
    """

    principal = authenticate_live_principal(
        request,
        db,
        resource_type="monitoring_stream",
        resource_id=camera_id,
        ticket=ticket,
    )
    stream_user = db.get(User, principal.user_id)
    _assert_monitoring_camera_site_access(db, stream_user, camera_id)

    if not monitoring_service.has_pipeline(camera_id):
        raise HTTPException(
            status_code=404,
            detail=(
                "No active monitoring pipeline exists for this camera. "
                "Start monitoring first."
            ),
        )

    can_full_plate = principal.can_read_full_plate
    session_factory = getattr(request.app.state, "security_log_session_factory", SessionLocal)
    return StreamingResponse(
        monitoring_service.mjpeg_stream(
            camera_id,
            raw=raw and can_full_plate,
            mask_plates=not can_full_plate,
            user_id=principal.user_id,
            session_id=principal.session_id,
            token_version=principal.token_version,
            session_factory=session_factory,
        ),
        media_type="multipart/x-mixed-replace; boundary=frame",
        headers={
            "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
            "Pragma": "no-cache",
            "Expires": "0",
            "X-Accel-Buffering": "no",
            "X-VIMAS-Plate-Masked": "false" if can_full_plate else "true",
        },
    )