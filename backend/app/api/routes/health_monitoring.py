"""F09 — Camera & Recorder Health Monitoring API routes (/api/health-monitoring/*).

All endpoints require authentication, enforce RBAC on manual checks and policy updates,
reject arbitrary host/URL probes (registered inventory only), and never expose secrets.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.api.dependencies import current_user
from app.core.permissions import require_permission
from app.core.tenancy import assert_site_access
from app.database.models import User
from app.database.session import get_db
from app.services.health_monitoring.schemas import (
    DEFAULT_HEALTH_PAGE_SIZE,
    DeviceHealthStatus,
    HealthMonitoringPolicyUpdate,
    IncidentState,
    MAX_HEALTH_PAGE_SIZE,
    MAX_HISTORY_PAGE_SIZE,
    ManualHealthCheckRequest,
    MonitoredDeviceType,
)
from app.services.health_monitoring.service import (
    RateLimitExceededError,
    get_device_health_detail,
    get_device_health_history,
    get_health_meta,
    get_health_policy,
    get_health_summary,
    list_device_health,
    list_health_incidents,
    run_manual_device_health_check,
    update_health_policy,
)
from app.services.health_monitoring.worker import health_monitor_worker

router = APIRouter(prefix="/api/health-monitoring", tags=["camera-health-monitoring"])


@router.get("/meta")
def health_monitoring_meta(
    db: Session = Depends(get_db),
    _: User = Depends(current_user),
) -> dict[str, Any]:
    """Return F09 scopes, enums, validated policy, worker status, and honest disclosures."""
    return get_health_meta(db, worker_status=health_monitor_worker.status(db=db))


@router.get("/summary")
def health_monitoring_summary(
    site_id: str | None = None,
    area_id: str | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    """Return point-in-time health state counts, stale counts, and open incident counts."""
    if site_id:
        assert_site_access(db, user, site_id)
    return get_health_summary(db, site_id=site_id, area_id=area_id, user=user)


@router.get("/devices")
def health_monitoring_devices(
    site_id: str | None = None,
    area_id: str | None = None,
    device_type: MonitoredDeviceType | None = None,
    status: DeviceHealthStatus | None = None,
    stale_only: bool = False,
    limit: int = Query(default=DEFAULT_HEALTH_PAGE_SIZE, ge=1, le=MAX_HEALTH_PAGE_SIZE),
    offset: int = Query(default=0, ge=0, le=50000),
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    """Return paginated health rows for registered cameras and recorders."""
    if site_id:
        assert_site_access(db, user, site_id)
    return list_device_health(
        db,
        site_id=site_id,
        area_id=area_id,
        device_type=device_type,
        status=status,
        stale_only=stale_only,
        limit=limit,
        offset=offset,
        user=user,
    )


@router.get("/devices/{device_id}")
def health_monitoring_device_detail(
    device_id: str,
    device_type: MonitoredDeviceType | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    """Return detailed sanitized health dimensions, channels, history, and incidents for one device."""
    try:
        return get_device_health_detail(db, device_id=device_id, device_type=device_type, user=user)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.get("/devices/{device_id}/history")
def health_monitoring_device_history(
    device_id: str,
    device_type: MonitoredDeviceType | None = None,
    from_time: datetime | None = None,
    to_time: datetime | None = None,
    transitions_only: bool = False,
    limit: int = Query(default=50, ge=1, le=MAX_HISTORY_PAGE_SIZE),
    offset: int = Query(default=0, ge=0, le=50000),
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    """Return bounded, paginated health check and state transition history for one registered device."""
    try:
        return get_device_health_history(
            db,
            device_id=device_id,
            device_type=device_type,
            from_time=from_time,
            to_time=to_time,
            transitions_only=transitions_only,
            limit=limit,
            offset=offset,
            user=user,
        )
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/devices/{device_id}/check")
def health_monitoring_manual_check(
    device_id: str,
    payload: ManualHealthCheckRequest | None = None,
    db: Session = Depends(get_db),
    actor: User = Depends(require_permission("cameras.manage")),
) -> dict[str, Any]:
    """Trigger one bounded, rate-limited, audited F03 health check on a registered device."""
    req = payload or ManualHealthCheckRequest()
    try:
        return run_manual_device_health_check(
            db,
            device_type=req.device_type,
            device_id=device_id,
            actor=actor,
            include_onvif=req.include_onvif,
            include_recording_search=req.include_recording_search,
            verify_keyframe=req.verify_keyframe,
            recording_window_minutes=req.recording_window_minutes,
        )
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except RateLimitExceededError as exc:
        raise HTTPException(429, str(exc)) from exc


@router.get("/incidents")
def health_monitoring_incidents(
    site_id: str | None = None,
    device_type: MonitoredDeviceType | None = None,
    device_id: str | None = None,
    state: IncidentState | None = None,
    limit: int = Query(default=DEFAULT_HEALTH_PAGE_SIZE, ge=1, le=MAX_HEALTH_PAGE_SIZE),
    offset: int = Query(default=0, ge=0, le=50000),
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    """Return debounced operational health incidents (strictly separate from AI events)."""
    if site_id:
        assert_site_access(db, user, site_id)
    return list_health_incidents(
        db,
        site_id=site_id,
        device_type=device_type,
        device_id=device_id,
        state=state,
        limit=limit,
        offset=offset,
        user=user,
    )


@router.get("/policy")
def health_monitoring_get_policy(
    db: Session = Depends(get_db),
    _: User = Depends(current_user),
) -> dict[str, Any]:
    """Return current validated health monitoring policy (no secrets)."""
    return get_health_policy(db).model_dump()


@router.put("/policy")
def health_monitoring_update_policy(
    payload: HealthMonitoringPolicyUpdate,
    db: Session = Depends(get_db),
    actor: User = Depends(require_permission("settings.manage")),
) -> dict[str, Any]:
    """Update validated health monitoring policy (admin-only settings.manage, audited)."""
    try:
        updated = update_health_policy(db, patch=payload, actor=actor)
        return updated.model_dump()
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
