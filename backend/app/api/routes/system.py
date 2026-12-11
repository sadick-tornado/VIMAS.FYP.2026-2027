"""System health, runtime telemetry, and persisted settings endpoints."""

import shutil

import psutil
from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.api.dependencies import current_user
from app.core.permissions import require_permission
from app.core.config import settings
from app.database.models import AppSetting, Camera, User
from app.database.session import get_db
from app.services.monitoring.manager import monitoring_service
from app.services.system_info import get_gpu_info, get_host_info

router = APIRouter(tags=["system"])


class SettingsInput(BaseModel):
    site: dict | None = None
    inference: dict | None = None
    recording: dict | None = None
    appearance: dict | None = None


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
    _: User = Depends(current_user),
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


@router.get("/api/settings")
def get_settings(
    db: Session = Depends(get_db),
    _: User = Depends(current_user),
):
    return {row.key: row.value for row in db.query(AppSetting).all()}


@router.put("/api/settings")
def update_settings(
    data: SettingsInput,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("settings.manage")),
):
    for key, value in data.model_dump(exclude_none=True).items():
        row = db.get(AppSetting, key)
        if row is None:
            db.add(AppSetting(key=key, value=value))
        else:
            row.value = value
    db.commit()
    return get_settings(db, user)
