"""System health, runtime telemetry, and persisted settings endpoints."""

import shutil

import psutil
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.api.dependencies import current_user
from app.core.config import settings
from app.core.permissions import require_admin
from app.database.models import Camera, User
from app.database.session import get_db
from app.services.monitoring.manager import monitoring_service
from app.services.system_info import get_gpu_info, get_host_info
from app.services.system_settings import (
    SystemSettingsUpdate,
    get_effective_system_settings,
    get_public_preferences,
    resolve_inference_settings,
    resolve_recording_settings,
    resolve_vehicle_intelligence_settings,
    update_system_settings,
)

router = APIRouter(tags=["system"])


@router.get("/api/health")
def health(db: Session = Depends(get_db)):
    try:
        db.execute(text("SELECT 1"))
        database = "connected"
    except SQLAlchemyError:
        database = "disconnected"
    return {
        "status": "ok" if database == "connected" else "degraded",
        "database": database,
        "demo_mode": settings.demo_mode,
        "model_ready": False,
    }


@router.get("/api/system/health")
def system_health(
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    memory = psutil.virtual_memory()
    disk = shutil.disk_usage(settings.storage_dir)
    cameras = db.query(Camera).all()
    monitor = monitoring_service.status()

    return {
        "status": "ok",
        "host": get_host_info(),
        "cpu_percent": psutil.cpu_percent(interval=None),
        "memory": {
            "used_bytes": memory.used,
            "total_bytes": memory.total,
            "percent": memory.percent,
        },
        "storage": {
            "free_bytes": disk.free,
            "total_bytes": disk.total,
        },
        "gpu": get_gpu_info(),
        "database": "connected",
        "model_ready": monitor["model_ready"],
        "monitoring": monitor["running"],
        "cameras_total": len(cameras),
        "cameras_online": sum(
            1 for camera in cameras if camera.status == "online"
        ),
        "demo_mode": settings.demo_mode,
    }


@router.get("/api/system/preferences")
def get_system_preferences(
    db: Session = Depends(get_db),
    _: User = Depends(current_user),
):
    """Return non-sensitive org-wide site/appearance defaults for authenticated UI bootstrap."""
    return get_public_preferences(db)


@router.get("/api/settings")
def get_settings(
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    return get_effective_system_settings(db)


@router.put("/api/settings")
def update_settings(
    data: SystemSettingsUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
):
    try:
        result = update_system_settings(db, data, actor_user_id=str(user.id))
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc

    # Propagate live inference/recording/vehicle-intelligence changes immediately to MonitoringService
    if data.inference is not None or data.recording is not None:
        monitoring_service.apply_runtime_settings(
            inference=resolve_inference_settings(db),
            recording=resolve_recording_settings(db),
        )
    if data.vehicle_intelligence is not None:
        vi = resolve_vehicle_intelligence_settings(db)
        monitoring_service.configure_vehicle_intelligence(
            enabled=vi.enabled,
            anpr_enabled=vi.anpr_enabled,
            ocr_model=vi.ocr_model,
            attributes_enabled=vi.attributes_enabled,
            make_model_enabled=vi.make_model_enabled,
        )
    return result
