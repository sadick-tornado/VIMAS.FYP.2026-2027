"""F04 — Multi-Camera Wall & Explainable Priority Monitoring API routes."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.api.dependencies import current_user
from app.core.permissions import require_permission
from app.core.tenancy import assert_site_access
from app.database.models import CameraInventory, User
from app.database.session import get_db
from app.services.connectivity.rtsp import stream_session_manager
from app.services.monitoring.wall import (
    get_wall_stream_capacity,
    list_wall_cameras,
    query_priority_events,
)

router = APIRouter(prefix="/api/wall", tags=["monitoring-wall"])


class ReleaseStreamTarget(BaseModel):
    model_config = ConfigDict(extra="forbid")

    camera_inventory_id: str = Field(min_length=1, max_length=36)
    profile: str = Field(default="substream", pattern="^(main|substream)$")


class ReleaseBatchInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    streams: list[ReleaseStreamTarget] = Field(default_factory=list, max_length=32)


@router.get("/cameras")
def wall_cameras(
    site_id: str | None = Query(default=None),
    area_id: str | None = Query(default=None),
    zone_id: str | None = Query(default=None),
    status: str = Query(default="ACTIVE"),
    q: str | None = Query(default=None, max_length=120),
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
):
    """Batched safe camera list combining F01 inventory and F03 connection/capability states."""
    if site_id:
        assert_site_access(db, user, site_id)
    return list_wall_cameras(
        db,
        user=user,
        site_id=site_id,
        area_id=area_id,
        zone_id=zone_id,
        status=status,
        q=q,
        limit=limit,
        offset=offset,
    )


@router.get("/streams/status")
def wall_streams_status(_: User = Depends(current_user)):
    """Return global F03 StreamSessionManager capacity and active preview sessions."""
    return get_wall_stream_capacity()


@router.post("/streams/release-batch")
def release_wall_streams(
    data: ReleaseBatchInput,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("cameras.manage")),
):
    """Safely stop idle UI-owned preview sessions on wall unmount without interrupting active viewers."""
    for item in data.streams:
        cam = db.get(CameraInventory, item.camera_inventory_id)
        if cam is not None and cam.site_id:
            assert_site_access(db, user, cam.site_id)
    released: list[str] = []
    skipped: list[str] = []
    for item in data.streams:
        st = stream_session_manager.get_status(item.camera_inventory_id, item.profile)
        if st is None:
            continue
        if st["consumer_count"] > 0 or st["monitoring_owned"]:
            skipped.append(st["session_key"])
            continue
        if stream_session_manager.stop_session(
            item.camera_inventory_id, item.profile, release_monitoring=False
        ):
            released.append(st["session_key"])
    return {
        "released": released,
        "skipped_active": skipped,
        "capacity": get_wall_stream_capacity(),
    }


@router.get("/priority-events")
def wall_priority_events(
    site_id: str | None = Query(default=None),
    area_id: str | None = Query(default=None),
    zone_id: str | None = Query(default=None),
    severity: str | None = Query(default=None),
    event_type: str | None = Query(default=None),
    status: str | None = Query(default=None),
    include_closed: bool = Query(default=False),
    window_hours: int | None = Query(default=72, ge=1, le=8760),
    group_window_seconds: int = Query(default=300, ge=0, le=3600),
    limit: int = Query(default=30, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
):
    """Return deterministically ranked, explainable F02 priority-monitoring items."""
    if site_id:
        assert_site_access(db, user, site_id)
    return query_priority_events(
        db,
        user=user,
        site_id=site_id,
        area_id=area_id,
        zone_id=zone_id,
        severity=severity,
        event_type=event_type,
        status=status,
        include_closed=include_closed,
        window_hours=window_hours,
        group_window_seconds=group_window_seconds,
        limit=limit,
        offset=offset,
    )
