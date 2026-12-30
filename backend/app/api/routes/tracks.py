"""F08 — Object & Track Intelligence API routes (/api/tracks/*).

All endpoints are read-only, require authentication via ``current_user``,
enforce server-side private VideoAnalysisJob isolation, return strictly
source-scoped track identities, and bound observation/trajectory/proximity work.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.api.dependencies import current_user
from app.core.tenancy import assert_site_access
from app.database.models import User
from app.database.session import get_db
from app.services.system_settings import resolve_default_timezone
from app.services.tracks.capabilities import build_model_capability_matrix
from app.services.tracks.schemas import (
    DEFAULT_GAP_THRESHOLD_S,
    DEFAULT_TRAJECTORY_POINTS,
    MAX_TRAJECTORY_POINTS,
    TrackProximityRequest,
    TrackSearchRequest,
    TrackStatsRequest,
)
from app.services.tracks.service import (
    compute_track_stats,
    get_track_intelligence_detail,
    get_tracks_meta,
    query_same_source_proximity,
    search_tracks,
)

router = APIRouter(prefix="/api/tracks", tags=["object-track-intelligence"])


@router.get("/meta")
def tracks_meta(
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
):
    """Return authorized filter options, observed track sources/classes, and model capabilities."""
    return get_tracks_meta(db, user=user)


@router.get("/capabilities")
def track_capabilities(
    db: Session = Depends(get_db),
    _: User = Depends(current_user),
):
    """Return exact installed model capability matrix, class taxonomies, and unsupported attribute gate."""
    return build_model_capability_matrix(db)


def _apply_default_track_timezone(db: Session, payload: TrackSearchRequest | TrackStatsRequest):
    if (
        (payload.from_time is not None or payload.to_time is not None)
        and "timezone_name" not in payload.model_fields_set
    ):
        return payload.model_copy(update={"timezone_name": resolve_default_timezone(db)})
    return payload


@router.post("/search")
def tracks_search(
    payload: TrackSearchRequest,
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
):
    """Authorized paginated search over source-scoped tracks."""
    if payload.site_id:
        assert_site_access(db, user, payload.site_id)
    eff_payload = _apply_default_track_timezone(db, payload)
    try:
        return search_tracks(db, req=eff_payload, user=user)
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc


@router.post("/stats")
def tracks_stats(
    payload: TrackStatsRequest,
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
):
    """Class-aware frame detections vs session-scoped distinct track statistics preserving snapshot provenance."""
    if payload.site_id:
        assert_site_access(db, user, payload.site_id)
    eff_payload = _apply_default_track_timezone(db, payload)
    try:
        return compute_track_stats(db, req=eff_payload, user=user)
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc


@router.post("/proximity")
def tracks_proximity(
    payload: TrackProximityRequest,
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
):
    """Bounded same-source / same-camera image-space proximity & co-occurrence query."""
    if getattr(payload, "site_id", None):
        assert_site_access(db, user, payload.site_id)
    try:
        return query_same_source_proximity(db, req=payload, user=user)
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc


@router.get("/{track_id}")
def track_detail(
    track_id: str,
    gap_threshold_s: float = Query(default=DEFAULT_GAP_THRESHOLD_S, ge=0.5, le=60.0),
    max_points: int = Query(default=DEFAULT_TRAJECTORY_POINTS, ge=10, le=MAX_TRAJECTORY_POINTS),
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
):
    """Return bounded lifecycle, continuity/gap diagnostics, image-relative trajectory, F05 events & F02 evidence."""
    try:
        return get_track_intelligence_detail(
            db,
            track_id=track_id,
            user=user,
            gap_threshold_s=gap_threshold_s,
            max_points=max_points,
        )
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
