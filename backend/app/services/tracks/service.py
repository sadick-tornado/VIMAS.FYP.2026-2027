"""F08 — Authorized Track Intelligence search, detail, stats, and proximity service.

All operations are read-only over persisted F01–F05 database records:
- Never mutates historical detections, tracks, events, or reviews.
- Enforces server-side private VideoAnalysisJob ownership isolation on every query.
- Uses batched SQL queries (zero N+1) and bounded observation loading.
- Preserves exact metric parity with F07 (frame detections vs session-scoped tracks).
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import and_, exists, func, or_, select
from sqlalchemy.orm import Session

from app.database.models import (
    Camera,
    CameraAnalyticsRegion,
    CameraInventory,
    Detection,
    Event,
    EventTrack,
    EvidenceAsset,
    MediaSource,
    ModelSnapshot,
    ObjectTrack,
    ReviewRecord,
    Site,
    SiteArea,
    SiteZone,
    TrackObservation,
    User,
    VideoAnalysisJob,
)
from app.services.observations.service import (
    format_logical_uri,
    serialize_evidence_asset,
    serialize_review_record,
)
from app.services.observations.timestamps import TimestampQuality, is_timestamp_uncertain
from app.services.observations.authorization import (
    assert_track_visible,
    visible_detection_condition,
    visible_event_condition,
    visible_evidence_condition,
    visible_track_condition,
)
from app.services.vehicles.privacy import (
    asset_contains_plate_pii,
    can_read_full_plate,
    redact_plate_text_for_viewer,
)
from app.services.search.service import get_search_meta
from app.services.tracks.capabilities import build_model_capability_matrix
from app.services.tracks.proximity import TrackProximitySample, compute_same_source_proximity
from app.services.tracks.schemas import (
    DEFAULT_GAP_THRESHOLD_S,
    DEFAULT_TRAJECTORY_POINTS,
    F08_ALGORITHM_VERSION,
    MAX_OBSERVATION_LOAD,
    MAX_PROXIMITY_OBS_PER_TRACK,
    PROXIMITY_REQUEST_TIMEOUT_S,
    TrackProximityRequest,
    TrackScopeFilterMixin,
    TrackSearchRequest,
    TrackSortOrder,
    TrackStatsRequest,
)
from app.services.tracks.trajectory import ObservationPoint, analyze_track_observations


def _to_utc(dt: datetime | None, tz_name: str) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=ZoneInfo(tz_name)).astimezone(timezone.utc)
    return dt.astimezone(timezone.utc)


def _private_job_visibility_cond(job_id_col: Any, user: User) -> Any | None:
    if user.role == "admin":
        return None
    model_cls = getattr(job_id_col, "class_", None)
    if model_cls is Event:
        return visible_event_condition(user)
    if model_cls is Detection:
        return visible_detection_condition(user)
    if model_cls is ObjectTrack:
        return visible_track_condition(user)
    own_jobs = select(VideoAnalysisJob.id).where(VideoAnalysisJob.user_id == str(user.id))
    return or_(job_id_col.is_(None), job_id_col.in_(own_jobs))


def _assert_job_accessible(db: Session, job_id: str | None, user: User) -> None:
    if not job_id or user.role == "admin":
        return
    job = db.get(VideoAnalysisJob, job_id)
    if job is not None and str(job.user_id) != str(user.id):
        raise PermissionError("You do not have access to tracks from another user's private analysis job.")


def _track_scope_conditions(req: TrackScopeFilterMixin, user: User) -> list[Any]:
    conds: list[Any] = [ObjectTrack.lifecycle_state != "SUPERSEDED"]
    vis = _private_job_visibility_cond(ObjectTrack.job_id, user)
    if vis is not None:
        conds.append(vis)

    if req.site_id:
        conds.append(ObjectTrack.site_id == req.site_id)
    if req.area_id:
        conds.append(ObjectTrack.area_id == req.area_id)
    if req.zone_id:
        conds.append(ObjectTrack.site_zone_id == req.zone_id)
    if req.camera_id:
        conds.append(
            or_(
                ObjectTrack.camera_inventory_id == req.camera_id,
                ObjectTrack.camera_id == req.camera_id,
            )
        )
    if req.source_id:
        conds.append(ObjectTrack.source_id == req.source_id)
    if req.job_id:
        conds.append(ObjectTrack.job_id == req.job_id)
    if req.track_scope:
        conds.append(ObjectTrack.track_scope == req.track_scope.strip())
    if req.model_role:
        conds.append(func.lower(ObjectTrack.model_role) == req.model_role)
    if req.model_snapshot_id:
        conds.append(ObjectTrack.model_snapshot_id == req.model_snapshot_id)
    if req.class_names:
        conds.append(func.lower(ObjectTrack.class_name).in_(req.class_names))

    from_utc = _to_utc(req.from_time, req.timezone_name)
    to_utc = _to_utc(req.to_time, req.timezone_name)
    if from_utc is not None:
        conds.append(ObjectTrack.first_observed_at >= from_utc)
    if to_utc is not None:
        conds.append(ObjectTrack.first_observed_at <= to_utc)
    return conds


def _detection_scope_conditions(req: TrackScopeFilterMixin, user: User) -> list[Any]:
    conds: list[Any] = [Detection.is_superseded.is_(False)]
    vis = _private_job_visibility_cond(Detection.job_id, user)
    if vis is not None:
        conds.append(vis)

    if req.site_id:
        conds.append(Detection.site_id == req.site_id)
    if req.area_id:
        conds.append(Detection.area_id == req.area_id)
    if req.zone_id:
        conds.append(Detection.site_zone_id == req.zone_id)
    if req.camera_id:
        conds.append(
            or_(
                Detection.camera_inventory_id == req.camera_id,
                Detection.camera_id == req.camera_id,
            )
        )
    if req.source_id:
        conds.append(Detection.source_id == req.source_id)
    if req.job_id:
        conds.append(Detection.job_id == req.job_id)
    if req.track_scope:
        scope_det_ids = (
            select(TrackObservation.detection_id)
            .join(ObjectTrack, ObjectTrack.id == TrackObservation.track_id)
            .where(
                ObjectTrack.track_scope == req.track_scope.strip(),
                ObjectTrack.lifecycle_state != "SUPERSEDED",
            )
        )
        conds.append(Detection.id.in_(scope_det_ids))
    if req.model_role:
        conds.append(func.lower(Detection.model_role) == req.model_role)
    if req.model_snapshot_id:
        conds.append(Detection.model_snapshot_id == req.model_snapshot_id)
    if req.class_names:
        conds.append(func.lower(Detection.class_name).in_(req.class_names))

    from_utc = _to_utc(req.from_time, req.timezone_name)
    to_utc = _to_utc(req.to_time, req.timezone_name)
    if from_utc is not None:
        conds.append(Detection.observed_at >= from_utc)
    if to_utc is not None:
        conds.append(Detection.observed_at <= to_utc)
    return conds


def get_tracks_meta(db: Session, *, user: User) -> dict[str, Any]:
    """Return authorized filter options, observed track sources/classes, and model capabilities."""
    base = get_search_meta(db)
    vis = _private_job_visibility_cond(ObjectTrack.job_id, user)
    base_conds: list[Any] = [ObjectTrack.lifecycle_state != "SUPERSEDED"]
    if vis is not None:
        base_conds.append(vis)

    # Authorized sources that actually have persisted tracks
    src_rows = db.execute(
        select(
            MediaSource.id,
            MediaSource.display_name,
            MediaSource.source_type,
            MediaSource.timestamp_quality,
            func.count(ObjectTrack.id).label("track_count"),
        )
        .join(ObjectTrack, ObjectTrack.source_id == MediaSource.id)
        .where(*base_conds)
        .group_by(MediaSource.id, MediaSource.display_name, MediaSource.source_type, MediaSource.timestamp_quality)
        .order_by(func.count(ObjectTrack.id).desc(), MediaSource.display_name.asc())
        .limit(100)
    ).all()

    class_rows = db.execute(
        select(ObjectTrack.class_name, ObjectTrack.model_role, func.count(ObjectTrack.id))
        .where(*base_conds)
        .group_by(ObjectTrack.class_name, ObjectTrack.model_role)
        .order_by(func.count(ObjectTrack.id).desc(), ObjectTrack.class_name.asc())
        .limit(100)
    ).all()

    scope_rows = db.execute(
        select(
            ObjectTrack.track_scope,
            ObjectTrack.source_id,
            ObjectTrack.job_id,
            func.count(ObjectTrack.id).label("track_count"),
        )
        .where(*base_conds)
        .group_by(ObjectTrack.track_scope, ObjectTrack.source_id, ObjectTrack.job_id)
        .order_by(func.count(ObjectTrack.id).desc(), ObjectTrack.track_scope.asc())
        .limit(100)
    ).all()

    return {
        "algorithm_version": F08_ALGORITHM_VERSION,
        "sites": base["sites"],
        "areas": base["areas"],
        "zones": base["zones"],
        "cameras": base["cameras"],
        "sources": [
            {
                "id": r[0],
                "display_name": r[1],
                "source_type": r[2],
                "timestamp_quality": r[3],
                "track_count": int(r[4]),
            }
            for r in src_rows
        ],
        "track_scopes": [
            {
                "track_scope": r[0],
                "source_id": r[1],
                "job_id": r[2],
                "track_count": int(r[3]),
            }
            for r in scope_rows
        ],
        "observed_classes": [
            {"class_name": str(r[0]), "model_role": str(r[1]), "track_count": int(r[2])}
            for r in class_rows
        ],
        "model_roles": ["general", "fire_smoke"],
        "sort_options": [s.value for s in TrackSortOrder],
        "capabilities": build_model_capability_matrix(db),
    }


def search_tracks(
    db: Session,
    *,
    req: TrackSearchRequest,
    user: User,
) -> dict[str, Any]:
    """Authorized paginated search over source-scoped tracks with batched enrichment (zero N+1)."""
    _assert_job_accessible(db, req.job_id, user)
    conds = _track_scope_conditions(req, user)

    if req.min_observations is not None:
        conds.append(ObjectTrack.observation_count >= req.min_observations)

    if req.has_events is True:
        conds.append(exists(select(1).where(EventTrack.track_id == ObjectTrack.id)))
    elif req.has_events is False:
        conds.append(~exists(select(1).where(EventTrack.track_id == ObjectTrack.id)))

    total = int(db.scalar(select(func.count(ObjectTrack.id)).where(*conds)) or 0)

    if req.sort_by == TrackSortOrder.FIRST_OBSERVED_ASC:
        order_cols = [ObjectTrack.first_observed_at.asc(), ObjectTrack.first_timestamp_s.asc().nulls_last(), ObjectTrack.id.asc()]
    elif req.sort_by == TrackSortOrder.OBSERVATIONS_DESC:
        order_cols = [ObjectTrack.observation_count.desc(), ObjectTrack.first_observed_at.desc(), ObjectTrack.id.asc()]
    elif req.sort_by == TrackSortOrder.CONFIDENCE_DESC:
        order_cols = [ObjectTrack.max_confidence.desc().nulls_last(), ObjectTrack.observation_count.desc(), ObjectTrack.id.asc()]
    else:
        order_cols = [ObjectTrack.first_observed_at.desc(), ObjectTrack.first_timestamp_s.asc().nulls_last(), ObjectTrack.id.asc()]

    rows = list(
        db.scalars(
            select(ObjectTrack)
            .where(*conds)
            .order_by(*order_cols)
            .offset(req.offset)
            .limit(req.limit)
        ).all()
    )

    if not rows:
        return {
            "algorithm_version": F08_ALGORITHM_VERSION,
            "items": [],
            "total": total,
            "limit": req.limit,
            "offset": req.offset,
            "scope_notice": "All track IDs are strictly source/session-scoped and never represent cross-camera or real-world identity.",
        }

    # Batched metadata lookups (constant number of queries, zero N+1)
    track_ids = [r.id for r in rows]
    source_ids = {r.source_id for r in rows if r.source_id}
    site_ids = {r.site_id for r in rows if r.site_id}
    area_ids = {r.area_id for r in rows if r.area_id}
    zone_ids = {r.site_zone_id for r in rows if r.site_zone_id}
    cinv_ids = {r.camera_inventory_id for r in rows if r.camera_inventory_id}
    cam_ids = {r.camera_id for r in rows if r.camera_id}
    snap_ids = {r.model_snapshot_id for r in rows if r.model_snapshot_id}

    sources_by_id = (
        {s.id: s for s in db.scalars(select(MediaSource).where(MediaSource.id.in_(source_ids))).all()}
        if source_ids
        else {}
    )
    sites_by_id = (
        {s.id: s.name for s in db.scalars(select(Site).where(Site.id.in_(site_ids))).all()}
        if site_ids
        else {}
    )
    areas_by_id = (
        {a.id: a.name for a in db.scalars(select(SiteArea).where(SiteArea.id.in_(area_ids))).all()}
        if area_ids
        else {}
    )
    zones_by_id = (
        {z.id: z.name for z in db.scalars(select(SiteZone).where(SiteZone.id.in_(zone_ids))).all()}
        if zone_ids
        else {}
    )
    cinvs_by_id = (
        {c.id: c.name for c in db.scalars(select(CameraInventory).where(CameraInventory.id.in_(cinv_ids))).all()}
        if cinv_ids
        else {}
    )
    cams_by_id = (
        {c.id: c.name for c in db.scalars(select(Camera).where(Camera.id.in_(cam_ids))).all()}
        if cam_ids
        else {}
    )
    snaps_by_id = (
        {s.id: s for s in db.scalars(select(ModelSnapshot).where(ModelSnapshot.id.in_(snap_ids))).all()}
        if snap_ids
        else {}
    )

    ev_counts = {
        str(tid): int(cnt)
        for tid, cnt in db.execute(
            select(EventTrack.track_id, func.count(EventTrack.event_id))
            .where(EventTrack.track_id.in_(track_ids))
            .group_by(EventTrack.track_id)
        ).all()
    }

    tsq_rows = db.execute(
        select(TrackObservation.track_id, Detection.timestamp_quality, func.count(TrackObservation.id))
        .join(Detection, Detection.id == TrackObservation.detection_id)
        .where(TrackObservation.track_id.in_(track_ids))
        .group_by(TrackObservation.track_id, Detection.timestamp_quality)
    ).all()
    tsq_by_track: dict[str, dict[str, int]] = {}
    for tid, qual, cnt in tsq_rows:
        tsq_by_track.setdefault(str(tid), {})[str(qual or TimestampQuality.UNKNOWN.value)] = int(cnt)

    items: list[dict[str, Any]] = []
    for tr in rows:
        src = sources_by_id.get(tr.source_id)
        snap = snaps_by_id.get(tr.model_snapshot_id or "")
        tsq_map = tsq_by_track.get(tr.id, {})
        if not tsq_map and src is not None:
            tsq_map = {src.timestamp_quality: tr.observation_count}
        uncertain = any(is_timestamp_uncertain(q) for q in tsq_map) or (
            tr.first_timestamp_s is None or tr.last_timestamp_s is None
        )

        duration_s: float | None = None
        if (
            not uncertain
            and tr.observation_count >= 2
            and tr.first_timestamp_s is not None
            and tr.last_timestamp_s is not None
            and tr.last_timestamp_s >= tr.first_timestamp_s
        ):
            duration_s = round(float(tr.last_timestamp_s - tr.first_timestamp_s), 6)

        camera_label = (
            cinvs_by_id.get(tr.camera_inventory_id or "")
            or cams_by_id.get(tr.camera_id or "")
            or None
        )
        items.append(
            {
                "id": tr.id,
                "track_scope": tr.track_scope,
                "tracker_track_id": tr.tracker_track_id,
                "source_scoped_label": f"{tr.track_scope} · {tr.tracker_track_id}",
                "tracker_type": tr.tracker_type,
                "scope_notice": "Session/source-scoped track only; never cross-camera or real-world identity.",
                "source_id": tr.source_id,
                "source_display_name": src.display_name if src else None,
                "source_type": src.source_type if src else None,
                "job_id": tr.job_id,
                "site_id": tr.site_id,
                "site_name": sites_by_id.get(tr.site_id or ""),
                "area_id": tr.area_id,
                "area_name": areas_by_id.get(tr.area_id or ""),
                "site_zone_id": tr.site_zone_id,
                "zone_name": zones_by_id.get(tr.site_zone_id or ""),
                "camera_inventory_id": tr.camera_inventory_id,
                "camera_id": tr.camera_id,
                "camera_name": camera_label,
                "model_id": tr.model_id,
                "model_snapshot_id": tr.model_snapshot_id,
                "model_name": snap.model_name if snap else None,
                "model_role": tr.model_role,
                "class_id": tr.class_id,
                "class_name": tr.class_name,
                "lifecycle_state": tr.lifecycle_state,
                "termination_reason": "not_recorded_by_tracker",
                "observation_count": tr.observation_count,
                "first_frame_index": tr.first_frame_index,
                "last_frame_index": tr.last_frame_index,
                "first_timestamp_s": round(tr.first_timestamp_s, 6) if tr.first_timestamp_s is not None else None,
                "last_timestamp_s": round(tr.last_timestamp_s, 6) if tr.last_timestamp_s is not None else None,
                "first_observed_at": tr.first_observed_at.isoformat() if tr.first_observed_at else None,
                "last_observed_at": tr.last_observed_at.isoformat() if tr.last_observed_at else None,
                "duration_s": duration_s,
                "has_uncertain_timestamps": uncertain,
                "timestamp_quality_breakdown": tsq_map,
                "mean_confidence": round(tr.mean_confidence, 6) if tr.mean_confidence is not None else None,
                "max_confidence": round(tr.max_confidence, 6) if tr.max_confidence is not None else None,
                "linked_event_count": ev_counts.get(tr.id, 0),
                "snapshot_taxonomy_complete": bool(snap and isinstance(snap.class_map, dict) and len(snap.class_map) > 0),
            }
        )

    return {
        "algorithm_version": F08_ALGORITHM_VERSION,
        "items": items,
        "total": total,
        "limit": req.limit,
        "offset": req.offset,
        "scope_notice": "All track IDs are strictly source/session-scoped and never represent cross-camera or real-world identity.",
    }


def get_track_intelligence_detail(
    db: Session,
    *,
    track_id: str,
    user: User,
    gap_threshold_s: float = DEFAULT_GAP_THRESHOLD_S,
    max_points: int = DEFAULT_TRAJECTORY_POINTS,
) -> dict[str, Any]:
    """Return bounded, provenance-complete detail, trajectory, F05 events, and F02 evidence for one track."""
    tr = db.get(ObjectTrack, track_id)
    if tr is None or tr.lifecycle_state == "SUPERSEDED":
        raise LookupError("Track not found.")
    assert_track_visible(db, tr, user)

    src = db.get(MediaSource, tr.source_id) if tr.source_id else None
    snap = db.get(ModelSnapshot, tr.model_snapshot_id) if tr.model_snapshot_id else None
    site = db.get(Site, tr.site_id) if tr.site_id else None
    area = db.get(SiteArea, tr.area_id) if tr.area_id else None
    zone = db.get(SiteZone, tr.site_zone_id) if tr.site_zone_id else None
    cinv = db.get(CameraInventory, tr.camera_inventory_id) if tr.camera_inventory_id else None
    cam = db.get(Camera, tr.camera_id) if tr.camera_id else None

    # Bounded observation load joined with Detection for exact timestamp_quality, class & frame dimensions
    obs_rows = db.execute(
        select(
            TrackObservation,
            Detection.timestamp_quality,
            Detection.class_name,
            Detection.model_snapshot_id,
            Detection.frame_width,
            Detection.frame_height,
        )
        .join(Detection, Detection.id == TrackObservation.detection_id)
        .where(TrackObservation.track_id == tr.id)
        .order_by(TrackObservation.sequence_index.asc())
        .limit(MAX_OBSERVATION_LOAD)
    ).all()

    def _to_obs_point(obs: Any, det_tsq: Any, det_cls: Any, det_snap: Any) -> ObservationPoint:
        return ObservationPoint(
            sequence_index=int(obs.sequence_index),
            detection_id=str(obs.detection_id),
            source_frame_index=obs.source_frame_index,
            source_pts=obs.source_pts,
            source_timestamp_s=obs.source_timestamp_s,
            observed_at_iso=obs.observed_at.isoformat() if obs.observed_at else None,
            timestamp_quality=str(det_tsq or TimestampQuality.UNKNOWN.value),
            centroid_x=float(obs.centroid_x),
            centroid_y=float(obs.centroid_y),
            bbox_x1=float(obs.bbox_x1),
            bbox_y1=float(obs.bbox_y1),
            bbox_x2=float(obs.bbox_x2),
            bbox_y2=float(obs.bbox_y2),
            confidence=float(obs.confidence),
            class_name=str(det_cls) if det_cls else tr.class_name,
            model_snapshot_id=str(det_snap) if det_snap else tr.model_snapshot_id,
        )

    points = [_to_obs_point(obs, det_tsq, det_cls, det_snap) for obs, det_tsq, det_cls, det_snap, _, _ in obs_rows]

    # Resolve frame dimensions for isotropic aspect-ratio geometry (MediaSource first, then Detection fallback)
    frame_width: int | None = src.width if (src and src.width and src.width > 0) else None
    frame_height: int | None = src.height if (src and src.height and src.height > 0) else None
    if not (frame_width and frame_height):
        for _, _, _, _, det_fw, det_fh in obs_rows:
            if det_fw and det_fh and int(det_fw) > 0 and int(det_fh) > 0:
                frame_width = int(det_fw)
                frame_height = int(det_fh)
                break

    # If track exceeds MAX_OBSERVATION_LOAD, fetch the true final observation so duration/endpoints aren't silently truncated
    final_obs_point: ObservationPoint | None = None
    if tr.observation_count > len(points) and len(points) > 0:
        last_row = db.execute(
            select(
                TrackObservation,
                Detection.timestamp_quality,
                Detection.class_name,
                Detection.model_snapshot_id,
            )
            .join(Detection, Detection.id == TrackObservation.detection_id)
            .where(TrackObservation.track_id == tr.id)
            .order_by(TrackObservation.sequence_index.desc())
            .limit(1)
        ).first()
        if last_row is not None:
            final_obs_point = _to_obs_point(*last_row)

    analysis = analyze_track_observations(
        points,
        gap_threshold_s=gap_threshold_s,
        max_points=max_points,
        total_persisted_observations=tr.observation_count,
        frame_width=frame_width,
        frame_height=frame_height,
        final_observation=final_obs_point,
    )

    # Linked F02/F05 events via EventTrack (authorized)
    ev_conds: list[Any] = [EventTrack.track_id == tr.id]
    ev_vis = _private_job_visibility_cond(Event.job_id, user)
    if ev_vis is not None:
        ev_conds.append(ev_vis)
    linked_events = list(
        db.scalars(
            select(Event)
            .join(EventTrack, EventTrack.event_id == Event.id)
            .where(*ev_conds)
            .order_by(Event.occurred_at.desc())
            .limit(100)
        ).all()
    )

    region_ids = {e.analytics_region_id for e in linked_events if e.analytics_region_id}
    regions_by_id = (
        {
            r.id: r
            for r in db.scalars(
                select(CameraAnalyticsRegion).where(CameraAnalyticsRegion.id.in_(region_ids))
            ).all()
        }
        if region_ids
        else {}
    )

    event_ids = [e.id for e in linked_events]
    ev_assets_conds: list[Any] = []
    if event_ids:
        ev_assets_conds.append(EvidenceAsset.event_id.in_(event_ids))
    if tr.job_id:
        ev_assets_conds.append(EvidenceAsset.job_id == tr.job_id)
    elif tr.source_id:
        # Shared live source: include source-level assets ONLY (never unrelated private jobs or other events!)
        ev_assets_conds.append(
            and_(
                EvidenceAsset.source_id == tr.source_id,
                EvidenceAsset.job_id.is_(None),
                EvidenceAsset.event_id.is_(None),
            )
        )

    evd_vis = visible_evidence_condition(user)
    evd_where: list[Any] = [or_(*ev_assets_conds)] if ev_assets_conds else []
    if evd_vis is not None and evd_where:
        evd_where.append(evd_vis)

    evidence_rows = (
        list(
            db.scalars(
                select(EvidenceAsset)
                .where(*evd_where)
                .order_by(EvidenceAsset.created_at.desc())
                .limit(50)
            ).all()
        )
        if evd_where
        else []
    )
    can_full_plate = can_read_full_plate(user)
    if not can_full_plate:
        evidence_rows = [a for a in evidence_rows if not asset_contains_plate_pii(a)]

    # Append-only reviews targeted directly at this track
    reviews = list(
        db.scalars(
            select(ReviewRecord)
            .where(ReviewRecord.track_id == tr.id)
            .order_by(ReviewRecord.created_at.asc())
            .limit(50)
        ).all()
    )
    reviewer_ids = {r.reviewer_id for r in reviews if r.reviewer_id}
    reviewers = (
        {u.id: u for u in db.scalars(select(User).where(User.id.in_(reviewer_ids))).all()}
        if reviewer_ids
        else {}
    )

    serialized_events: list[dict[str, Any]] = []
    for ev in linked_events:
        reg = regions_by_id.get(ev.analytics_region_id or "")
        payload = ev.original_proposal_json if isinstance(ev.original_proposal_json, dict) else {}
        serialized_events.append(
            {
                "id": ev.id,
                "title": ev.title if can_full_plate else redact_plate_text_for_viewer(ev.title),
                "event_type": ev.event_type,
                "severity": ev.severity,
                "status": ev.status,
                "provenance_status": ev.provenance_status,
                "effective_review_status": ev.effective_review_status,
                "occurred_at": ev.occurred_at.isoformat() if ev.occurred_at else None,
                "start_timestamp_s": ev.start_timestamp_s,
                "end_timestamp_s": ev.end_timestamp_s,
                "timestamp_quality": ev.timestamp_quality,
                "analytics_region_id": ev.analytics_region_id,
                "analytics_region_name": reg.name if reg else payload.get("region_name"),
                "analytics_region_config_version": (
                    payload.get("region_config_version")
                    if payload.get("region_config_version") is not None
                    else (reg.config_version if reg else None)
                ),
                "is_f05_spatial_event": bool(
                    ev.analytics_region_id
                    or str(ev.event_type or "").upper()
                    in {"ZONE_ENTRY", "ZONE_EXIT", "LINE_CROSSING", "DWELL_THRESHOLD", "OCCUPANCY_THRESHOLD"}
                ),
            }
        )

    source_context = (
        {
            "id": src.id,
            "display_name": src.display_name,
            "source_type": src.source_type,
            "logical_uri": format_logical_uri(src.storage_domain, src.original_key),
            "duration_seconds": src.duration_seconds,
            "nominal_fps": src.nominal_fps,
            "width": src.width,
            "height": src.height,
            "video_codec": src.video_codec,
            "time_base_num": src.time_base_num,
            "time_base_den": src.time_base_den,
            "timestamp_quality": src.timestamp_quality,
            "is_normalized_derivative": src.is_normalized_derivative,
        }
        if src
        else None
    )

    model_provenance = (
        {
            "model_snapshot_id": snap.id,
            "model_id": snap.model_id,
            "model_name": snap.model_name,
            "model_role": snap.model_role,
            "task": snap.task,
            "model_format": snap.model_format,
            "architecture": snap.architecture,
            "precision": snap.precision,
            "model_sha256": snap.model_sha256,
            "input_size": snap.input_size,
            "confidence_threshold": snap.confidence_threshold,
            "iou_threshold": snap.iou_threshold,
            "preprocessing_version": snap.preprocessing_version,
            "postprocessing_version": snap.postprocessing_version,
            "class_count": len(snap.class_map) if isinstance(snap.class_map, dict) else 0,
            "snapshot_taxonomy_complete": bool(isinstance(snap.class_map, dict) and len(snap.class_map) > 0),
        }
        if snap
        else {
            "model_snapshot_id": tr.model_snapshot_id,
            "model_id": tr.model_id,
            "model_name": None,
            "model_role": tr.model_role,
            "snapshot_taxonomy_complete": False,
        }
    )

    return {
        "algorithm_version": F08_ALGORITHM_VERSION,
        "id": tr.id,
        "track_scope": tr.track_scope,
        "tracker_track_id": tr.tracker_track_id,
        "source_scoped_label": f"{tr.track_scope} · {tr.tracker_track_id}",
        "tracker_type": tr.tracker_type,
        "scope_notice": "Strictly session/source-scoped track association; NEVER represents cross-camera or real-world identity.",
        "class_id": tr.class_id,
        "class_name": tr.class_name,
        "model_role": tr.model_role,
        "lifecycle_state": tr.lifecycle_state,
        "job_id": tr.job_id,
        "context": {
            "site_id": tr.site_id,
            "site_name": site.name if site else None,
            "area_id": tr.area_id,
            "area_name": area.name if area else None,
            "site_zone_id": tr.site_zone_id,
            "zone_name": zone.name if zone else None,
            "camera_inventory_id": tr.camera_inventory_id,
            "camera_id": tr.camera_id,
            "camera_name": cinv.name if cinv else (cam.name if cam else None),
            "source": source_context,
        },
        "model_provenance": model_provenance,
        "lifecycle": analysis["lifecycle"],
        "trajectory": analysis["trajectory"],
        "linked_events": serialized_events,
        "linked_evidence": [serialize_evidence_asset(a) for a in evidence_rows],
        "reviews": [
            serialize_review_record(r, reviewer_user=reviewers.get(r.reviewer_id or ""))
            for r in reviews
        ],
        "appearance_attributes": {
            "supported": False,
            "status": "unsupported_by_object_tracker",
            "attributes": {},
            "notice": (
                "General YOLO track detections output object/hazard classes only. Person clothing, "
                "demographics, and biometric traits are never inferred; vehicle-specific ANPR/colour "
                "proposals (where enabled) are managed separately in F11 Vehicle Intelligence."
            ),
        },
    }


def compute_track_stats(
    db: Session,
    *,
    req: TrackStatsRequest,
    user: User,
) -> dict[str, Any]:
    """Compute class-aware detection vs session-scoped track statistics consistent with F07."""
    _assert_job_accessible(db, req.job_id, user)
    tr_conds = _track_scope_conditions(req, user)
    det_conds = _detection_scope_conditions(req, user)

    tracks_total = int(db.scalar(select(func.count(ObjectTrack.id)).where(*tr_conds)) or 0)
    track_obs_total = int(
        db.scalar(select(func.coalesce(func.sum(ObjectTrack.observation_count), 0)).where(*tr_conds)) or 0
    )
    detections_total = int(db.scalar(select(func.count(Detection.id)).where(*det_conds)) or 0)

    # Grouped by (model_role, model_snapshot_id, class_name) without arbitrary 100-row truncation
    tr_snap_rows = db.execute(
        select(
            ObjectTrack.model_role,
            ObjectTrack.model_snapshot_id,
            ObjectTrack.class_name,
            func.count(ObjectTrack.id),
            func.coalesce(func.sum(ObjectTrack.observation_count), 0),
        )
        .where(*tr_conds)
        .group_by(ObjectTrack.model_role, ObjectTrack.model_snapshot_id, ObjectTrack.class_name)
        .order_by(func.count(ObjectTrack.id).desc(), ObjectTrack.class_name.asc())
    ).all()

    det_snap_rows = db.execute(
        select(
            Detection.model_role,
            Detection.model_snapshot_id,
            Detection.class_name,
            func.count(Detection.id),
        )
        .where(*det_conds)
        .group_by(Detection.model_role, Detection.model_snapshot_id, Detection.class_name)
        .order_by(func.count(Detection.id).desc(), Detection.class_name.asc())
    ).all()

    snap_ids = {r[1] for r in tr_snap_rows if r[1]} | {r[1] for r in det_snap_rows if r[1]}
    snaps = (
        {s.id: s for s in db.scalars(select(ModelSnapshot).where(ModelSnapshot.id.in_(snap_ids))).all()}
        if snap_ids
        else {}
    )

    combined_by_snapshot: dict[tuple[str, str | None, str], dict[str, Any]] = {}
    for role, snap_id, cname, t_cnt, obs_sum in tr_snap_rows:
        key = (str(role), str(snap_id) if snap_id else None, str(cname).lower())
        snap = snaps.get(str(snap_id or ""))
        combined_by_snapshot[key] = {
            "model_role": str(role),
            "model_snapshot_id": str(snap_id) if snap_id else None,
            "model_name": snap.model_name if snap else None,
            "model_sha256": snap.model_sha256 if snap else None,
            "class_name": str(cname),
            "distinct_tracks": int(t_cnt),
            "track_observations": int(obs_sum),
            "frame_detections": 0,
        }

    for role, snap_id, cname, d_cnt in det_snap_rows:
        key = (str(role), str(snap_id) if snap_id else None, str(cname).lower())
        if key not in combined_by_snapshot:
            snap = snaps.get(str(snap_id or ""))
            combined_by_snapshot[key] = {
                "model_role": str(role),
                "model_snapshot_id": str(snap_id) if snap_id else None,
                "model_name": snap.model_name if snap else None,
                "model_sha256": snap.model_sha256 if snap else None,
                "class_name": str(cname),
                "distinct_tracks": 0,
                "track_observations": 0,
                "frame_detections": int(d_cnt),
            }
        else:
            combined_by_snapshot[key]["frame_detections"] = int(d_cnt)

    by_class_snapshot = sorted(
        combined_by_snapshot.values(),
        key=lambda x: (-x["distinct_tracks"], -x["frame_detections"], x["class_name"]),
    )

    # Also roll up by (model_role, class_name) while preserving distinct roles
    role_class_map: dict[tuple[str, str], dict[str, Any]] = {}
    for entry in by_class_snapshot:
        rk = (entry["model_role"], entry["class_name"].lower())
        cur = role_class_map.setdefault(
            rk,
            {
                "model_role": entry["model_role"],
                "class_name": entry["class_name"],
                "frame_detections": 0,
                "distinct_tracks": 0,
                "track_observations": 0,
                "snapshot_count": 0,
                "_snaps": set(),
            },
        )
        cur["frame_detections"] += entry["frame_detections"]
        cur["distinct_tracks"] += entry["distinct_tracks"]
        cur["track_observations"] += entry["track_observations"]
        if entry["model_snapshot_id"]:
            cur["_snaps"].add(entry["model_snapshot_id"])

    by_role_class: list[dict[str, Any]] = []
    for cur in role_class_map.values():
        cur["snapshot_count"] = len(cur.pop("_snaps"))
        by_role_class.append(cur)
    by_role_class.sort(key=lambda x: (-x["distinct_tracks"], -x["frame_detections"], x["class_name"]))

    return {
        "algorithm_version": F08_ALGORITHM_VERSION,
        "summary": {
            "frame_detections_total": detections_total,
            "distinct_session_tracks_total": tracks_total,
            "track_observations_total": track_obs_total,
            "unique_real_world_objects": None,
            "unique_real_world_objects_status": "not_measurable_without_identity",
        },
        "metric_notices": [
            "frame_detections_total counts frame-level model outputs (is_superseded = FALSE); NOT unique people or vehicles.",
            "distinct_session_tracks_total counts single-camera/session-scoped ObjectTrack rows matching F07 tracks_by_class.",
            "unique_real_world_objects is intentionally null because VIMAS does not perform biometric or cross-camera identity matching.",
            "by_class_and_snapshot preserves exact ModelSnapshot provenance so incompatible model versions are not silently merged.",
        ],
        "by_class_and_snapshot": by_class_snapshot,
        "by_role_and_class": by_role_class,
    }


def query_same_source_proximity(
    db: Session,
    *,
    req: TrackProximityRequest,
    user: User,
) -> dict[str, Any]:
    """Run strictly bounded same-camera / same-source image-space proximity analysis."""
    _assert_job_accessible(db, req.job_id, user)

    conds: list[Any] = [ObjectTrack.lifecycle_state != "SUPERSEDED"]
    vis = _private_job_visibility_cond(ObjectTrack.job_id, user)
    if vis is not None:
        conds.append(vis)

    if req.source_id:
        conds.append(ObjectTrack.source_id == req.source_id)
    if req.track_scope:
        conds.append(ObjectTrack.track_scope == req.track_scope.strip())
    if req.job_id:
        conds.append(ObjectTrack.job_id == req.job_id)
    if req.model_role:
        conds.append(func.lower(ObjectTrack.model_role) == req.model_role)
    if req.class_names:
        conds.append(func.lower(ObjectTrack.class_name).in_(req.class_names))

    # Bound candidate tracks strictly
    tracks = list(
        db.scalars(
            select(ObjectTrack)
            .where(*conds)
            .order_by(ObjectTrack.observation_count.desc(), ObjectTrack.first_timestamp_s.asc().nulls_last())
            .limit(req.max_tracks)
        ).all()
    )

    if len(tracks) < 2:
        return compute_same_source_proximity(
            [],
            distance_threshold_norm=req.distance_threshold_norm,
            time_tolerance_s=req.time_tolerance_s,
            min_cooccurrence_observations=req.min_cooccurrence_observations,
            gap_threshold_s=req.gap_threshold_s,
            max_pairs=req.max_pairs,
        )

    track_ids = [t.id for t in tracks]
    source_ids = {t.source_id for t in tracks if t.source_id}
    sources_by_id = (
        {s.id: s for s in db.scalars(select(MediaSource).where(MediaSource.id.in_(source_ids))).all()}
        if source_ids
        else {}
    )

    # Per-track windowed SQL query (ROW_NUMBER() OVER PARTITION BY track_id) eliminates track starvation!
    rn_col = (
        func.row_number()
        .over(
            partition_by=TrackObservation.track_id,
            order_by=TrackObservation.sequence_index.asc(),
        )
        .label("rn")
    )
    ranked_subq = (
        select(
            TrackObservation.track_id.label("track_id"),
            TrackObservation.source_timestamp_s.label("source_timestamp_s"),
            TrackObservation.centroid_x.label("centroid_x"),
            TrackObservation.centroid_y.label("centroid_y"),
            Detection.timestamp_quality.label("timestamp_quality"),
            Detection.frame_width.label("frame_width"),
            Detection.frame_height.label("frame_height"),
            rn_col,
        )
        .join(Detection, Detection.id == TrackObservation.detection_id)
        .where(TrackObservation.track_id.in_(track_ids))
        .subquery()
    )
    obs_rows = db.execute(
        select(
            ranked_subq.c.track_id,
            ranked_subq.c.source_timestamp_s,
            ranked_subq.c.centroid_x,
            ranked_subq.c.centroid_y,
            ranked_subq.c.timestamp_quality,
            ranked_subq.c.frame_width,
            ranked_subq.c.frame_height,
        )
        .where(ranked_subq.c.rn <= MAX_PROXIMITY_OBS_PER_TRACK)
        .order_by(ranked_subq.c.track_id.asc(), ranked_subq.c.rn.asc())
    ).all()

    pts_by_track: dict[str, list[tuple[float, float, float, str]]] = {tid: [] for tid in track_ids}
    det_dims_by_track: dict[str, tuple[int, int]] = {}
    for tid, ts, cx, cy, qual, det_fw, det_fh in obs_rows:
        tid_s = str(tid)
        if tid_s not in det_dims_by_track and det_fw and det_fh and int(det_fw) > 0 and int(det_fh) > 0:
            det_dims_by_track[tid_s] = (int(det_fw), int(det_fh))
        bucket = pts_by_track.get(tid_s)
        if bucket is None or len(bucket) >= MAX_PROXIMITY_OBS_PER_TRACK:
            continue
        if ts is None:
            continue
        bucket.append((float(ts), float(cx), float(cy), str(qual or TimestampQuality.UNKNOWN.value)))

    samples: list[TrackProximitySample] = []
    for t in tracks:
        src = sources_by_id.get(t.source_id)
        fw: int | None = src.width if (src and src.width and src.width > 0) else None
        fh: int | None = src.height if (src and src.height and src.height > 0) else None
        if not (fw and fh) and t.id in det_dims_by_track:
            fw, fh = det_dims_by_track[t.id]
        samples.append(
            TrackProximitySample(
                track_id=t.id,
                tracker_track_id=t.tracker_track_id,
                track_scope=t.track_scope,
                source_id=t.source_id,
                class_name=t.class_name,
                model_role=t.model_role,
                points=tuple(pts_by_track.get(t.id, [])),
                frame_width=fw,
                frame_height=fh,
            )
        )

    return compute_same_source_proximity(
        samples,
        distance_threshold_norm=req.distance_threshold_norm,
        time_tolerance_s=req.time_tolerance_s,
        min_cooccurrence_observations=req.min_cooccurrence_observations,
        gap_threshold_s=req.gap_threshold_s,
        max_pairs=req.max_pairs,
        timeout_seconds=PROXIMITY_REQUEST_TIMEOUT_S,
    )
