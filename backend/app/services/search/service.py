"""F06 — Authorized, bounded, database-grounded Event Search & Evidence Retrieval service.

All database queries are constructed exclusively here via parameterized SQLAlchemy
expressions. Enforces non-admin private VideoAnalysisJob isolation, AND filter semantics,
EXISTS subqueries to prevent duplicate Event rows across multi-detection/track joins,
batched enrichment (zero N+1), honest on-disk evidence availability checks, and safe
CSV formula-injection escaping.
"""

from __future__ import annotations

import csv
from datetime import datetime, timezone
import io
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import and_, case, exists, func, or_, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.permissions import has_permission
from app.database.models import (
    Camera,
    CameraAnalyticsRegion,
    CameraInventory,
    Detection,
    Event,
    EventDetection,
    EventTrack,
    EvidenceAsset,
    MediaSource,
    ObjectTrack,
    ReviewRecord,
    Site,
    SiteArea,
    SiteZone,
    User,
    VehicleSighting,
    VideoAnalysisJob,
)
from app.services.vehicles.plates import clean_plate_compact, mask_plate_for_viewer
from app.services.vehicles.privacy import (
    asset_contains_plate_pii,
    redact_event_dict_for_user,
)
from app.services.analytics.regions import list_supported_model_classes
from app.services.analytics.service import F05_EVENT_TYPES
from app.services.observations.authorization import (
    assert_event_visible as _auth_assert_event_visible,
    visible_event_condition,
)
from app.services.observations.service import (
    EffectiveReviewStatus,
    ProvenanceStatus,
    SourceType,
    ensure_utc,
    get_event_detail_enriched,
    resolve_managed_file,
    serialize_event_summary,
)
from app.services.search.schemas import (
    DEFAULT_SEARCH_TIMEZONE,
    EvidenceAvailabilityState,
    MAX_CSV_EXPORT_ROWS,
    SearchFilterSpec,
    SearchSortOrder,
    StructuredSearchRequest,
)

F05_RULE_TO_EVENT_TYPE: dict[str, str] = {
    "occupancy": "occupancy_threshold",
    "occupancy_threshold": "occupancy_threshold",
    "entry": "zone_entry",
    "zone_entry": "zone_entry",
    "exit": "zone_exit",
    "zone_exit": "zone_exit",
    "line_crossing": "line_crossing",
    "dwell": "dwell_threshold",
    "dwell_threshold": "dwell_threshold",
}

EVENT_TYPE_TO_F05_RULE: dict[str, str] = {
    "occupancy_threshold": "occupancy",
    "zone_entry": "entry",
    "zone_exit": "exit",
    "line_crossing": "line_crossing",
    "dwell_threshold": "dwell",
}


def _resolve_f05_rule_type(event_type: str | None) -> str | None:
    """Case-insensitive F05 rule lookup (handles persisted uppercase ZONE_ENTRY / LINE_CROSSING)."""
    if not event_type:
        return None
    return EVENT_TYPE_TO_F05_RULE.get(str(event_type).strip().lower())

KNOWN_EVENT_TYPES: tuple[str, ...] = (
    "rule_alert",
    "fire_temporal",
    "smoke_temporal",
    "general_temporal",
    "zone_entry",
    "zone_exit",
    "line_crossing",
    "dwell_threshold",
    "occupancy_threshold",
)

KNOWN_SEVERITIES: tuple[str, ...] = (
    "critical",
    "high",
    "attention",
    "medium",
    "low",
    "informational",
)

KNOWN_LIFECYCLE_STATUSES: tuple[str, ...] = (
    "new",
    "proposed",
    "acknowledged",
    "confirmed",
    "rejected",
    "closed",
    "archived",
)

from app.core.csv_safety import sanitize_csv_cell as escape_csv_cell, sanitize_csv_row


def _escape_like(term: str) -> str:
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _to_utc_with_tz(dt: datetime, tz_name: str) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=ZoneInfo(tz_name)).astimezone(timezone.utc)
    return dt.astimezone(timezone.utc)


def _owned_jobs_subquery(user: User):
    return select(VideoAnalysisJob.id).where(VideoAnalysisJob.user_id == str(user.id))


def assert_event_visible(db: Session, ev: Event, user: User) -> None:
    """Enforce server-side persisted & private VideoAnalysisJob ownership isolation on an Event."""
    _auth_assert_event_visible(db, ev, user)


def _classify_evidence_asset(asset: EvidenceAsset) -> dict[str, Any]:
    """Check managed-root file presence and classify honest availability without leaking host paths."""
    mime = (asset.mime_type or "").lower()
    asset_type = (asset.asset_type or "").upper()
    try:
        resolved = resolve_managed_file(asset.storage_domain, asset.storage_key)
        on_disk = resolved.is_file() and resolved.stat().st_size > 0
    except (PermissionError, ValueError, OSError):
        on_disk = False

    if not on_disk:
        availability = EvidenceAvailabilityState.MISSING_ON_DISK.value
        reason = "Registered evidence file is not currently present on managed storage."
        playable = False
    elif mime.startswith("video/") or asset_type in {
        "ORIGINAL_VIDEO",
        "ANALYZED_VIDEO",
        "EVENT_CLIP",
        "RETRIEVED_CLIP",
        "NORMALIZED_VIDEO",
    }:
        availability = EvidenceAvailabilityState.PLAYABLE_VIDEO.value
        reason = None
        playable = True
    elif mime.startswith("image/") or asset_type in {"SNAPSHOT", "KEYFRAME", "EVENT_SNAPSHOT"}:
        availability = EvidenceAvailabilityState.IMAGE_PREVIEW.value
        reason = None
        playable = False
    else:
        availability = EvidenceAvailabilityState.DOWNLOAD_ONLY.value
        reason = "Metadata or export artifact (not directly playable as video/image)."
        playable = False

    return {
        "id": asset.id,
        "asset_type": asset.asset_type,
        "mime_type": asset.mime_type,
        "display_name": asset.display_name,
        "is_original": asset.is_original,
        "availability": availability,
        "playable_video": playable,
        "unavailable_reason": reason,
        "content_url": (
            f"/api/observations/evidence/{asset.id}/content"
            if on_disk
            else None
        ),
        "start_timestamp_s": asset.start_timestamp_s,
        "end_timestamp_s": asset.end_timestamp_s,
        "frame_index": asset.frame_index,
        "file_size_bytes": asset.file_size_bytes,
        "sha256": asset.sha256,
    }


def _check_legacy_file_available(raw_path: str | None) -> bool:
    if not raw_path:
        return False
    try:
        p = Path(raw_path).resolve()
        root = settings.storage_dir.resolve()
        return root in p.parents and p.is_file() and p.stat().st_size > 0
    except OSError:
        return False


def _summarize_event_evidence(
    ev: Event,
    assets: list[EvidenceAsset],
) -> dict[str, Any]:
    """Summarize truthful evidence availability for search result cards."""
    classified = [_classify_evidence_asset(a) for a in assets]
    playable_videos = [c for c in classified if c["availability"] == EvidenceAvailabilityState.PLAYABLE_VIDEO.value]
    image_previews = [c for c in classified if c["availability"] == EvidenceAvailabilityState.IMAGE_PREVIEW.value]
    missing = [c for c in classified if c["availability"] == EvidenceAvailabilityState.MISSING_ON_DISK.value]

    legacy_clip_ok = _check_legacy_file_available(ev.clip_path)
    legacy_snap_ok = _check_legacy_file_available(ev.snapshot_path)

    primary_thumbnail_url: str | None = None
    if image_previews:
        primary_thumbnail_url = image_previews[0]["content_url"]
    elif legacy_snap_ok:
        primary_thumbnail_url = f"/api/events/{ev.id}/evidence/snapshot"

    if playable_videos or legacy_clip_ok:
        state = EvidenceAvailabilityState.PLAYABLE_VIDEO.value
        reason = None
    elif image_previews or legacy_snap_ok:
        state = EvidenceAvailabilityState.IMAGE_PREVIEW.value
        reason = "Snapshot image available; no video clip attached."
    elif classified and len(missing) < len(classified):
        state = EvidenceAvailabilityState.DOWNLOAD_ONLY.value
        reason = "Non-video metadata artifact attached; no playable video or image."
    elif missing or ev.snapshot_path or ev.clip_path:
        state = EvidenceAvailabilityState.MISSING_ON_DISK.value
        reason = "Referenced evidence file is currently missing from managed storage."
    else:
        state = EvidenceAvailabilityState.UNAVAILABLE.value
        reason = "No playable video, clip, or snapshot is attached to this event."

    return {
        "availability": state,
        "has_playable_video": bool(playable_videos or legacy_clip_ok),
        "has_image_preview": bool(image_previews or legacy_snap_ok),
        "thumbnail_url": primary_thumbnail_url,
        "asset_count": len(classified) if classified else int(legacy_clip_ok) + int(legacy_snap_ok),
        "unavailable_reason": reason,
    }


def _build_event_conditions(
    db: Session,
    filters: SearchFilterSpec,
    user: User,
) -> tuple[list[Any], bool]:
    """Build parameterized SQLAlchemy filter predicates with AND semantics.

    Returns ``(conditions, short_circuit_empty)``.
    """
    conds: list[Any] = []

    # 1. Server-side persisted & private VideoAnalysisJob ownership isolation
    if user.role != "admin":
        if filters.job_id:
            job = db.get(VideoAnalysisJob, filters.job_id)
            if job is None or str(job.user_id) != str(user.id):
                return [], True
            conds.append(Event.job_id == filters.job_id)
        else:
            vis_ev = visible_event_condition(user)
            if vis_ev is not None:
                conds.append(vis_ev)
    elif filters.job_id:
        conds.append(Event.job_id == filters.job_id)

    # 2. F01 / F05 spatial & hierarchy filters
    if filters.site_id:
        conds.append(Event.site_id == filters.site_id)
    if filters.area_id:
        conds.append(Event.area_id == filters.area_id)
    if filters.zone_id:
        conds.append(or_(Event.site_zone_id == filters.zone_id, Event.runtime_zone_id == filters.zone_id))
    if filters.analytics_region_id:
        conds.append(Event.analytics_region_id == filters.analytics_region_id)
    if filters.camera_id:
        conds.append(or_(Event.camera_inventory_id == filters.camera_id, Event.camera_id == filters.camera_id))
    if filters.source_id:
        conds.append(Event.source_id == filters.source_id)

    # 3. MediaSource.source_type filter via EXISTS (prevents row duplication)
    if filters.source_type:
        conds.append(
            exists(
                select(1).where(
                    MediaSource.id == Event.source_id,
                    func.upper(MediaSource.source_type) == filters.source_type,
                )
            )
        )

    # 4. Event type & F05 rule type filters (combined cleanly with AND if both provided)
    if filters.event_types:
        conds.append(func.lower(Event.event_type).in_(filters.event_types))

    if filters.f05_rule_types:
        mapped_types: list[str] = []
        for rt in filters.f05_rule_types:
            mapped = F05_RULE_TO_EVENT_TYPE.get(rt)
            if mapped and mapped not in mapped_types:
                mapped_types.append(mapped)
        if not mapped_types:
            return [], True
        conds.append(func.lower(Event.event_type).in_(mapped_types))

    # 5. Object class & source-scoped track filters (zero duplicates via EXISTS!)
    if filters.track_id:
        conds.append(
            exists(
                select(1)
                .select_from(EventTrack)
                .where(
                    EventTrack.event_id == Event.id,
                    EventTrack.track_id == filters.track_id,
                )
            )
        )

    if filters.object_classes:
        det_exists = exists(
            select(1)
            .select_from(EventDetection)
            .join(Detection, Detection.id == EventDetection.detection_id)
            .where(
                EventDetection.event_id == Event.id,
                func.lower(Detection.class_name).in_(filters.object_classes),
            )
        )
        conds.append(or_(func.lower(Event.object_class).in_(filters.object_classes), det_exists))

    # 6. Severity, provenance, review, and lifecycle filters
    if filters.severities:
        conds.append(func.lower(Event.severity).in_(filters.severities))
    if filters.provenance_statuses:
        conds.append(func.upper(Event.provenance_status).in_(filters.provenance_statuses))
    if filters.review_statuses:
        conds.append(func.upper(Event.effective_review_status).in_(filters.review_statuses))
    if filters.lifecycle_statuses:
        expanded: list[str] = []
        for st in filters.lifecycle_statuses:
            if st == "proposed":
                expanded.extend(["proposed", "new"])
            elif st == "closed":
                expanded.extend(["closed", "resolved"])
            else:
                expanded.append(st)
        conds.append(func.lower(Event.status).in_(expanded))

    # 7. Exact timezone-aware timestamp window
    if filters.from_time:
        conds.append(Event.occurred_at >= _to_utc_with_tz(filters.from_time, filters.timezone_name))
    if filters.to_time:
        conds.append(Event.occurred_at <= _to_utc_with_tz(filters.to_time, filters.timezone_name))

    # 8. Evidence presence filter (includes shared job-level original/analyzed video assets)
    has_job_level_asset = and_(
        Event.job_id.is_not(None),
        exists(
            select(1).where(
                EvidenceAsset.job_id == Event.job_id,
                EvidenceAsset.event_id.is_(None),
            )
        ),
    )
    if filters.has_evidence is True:
        conds.append(
            or_(
                Event.snapshot_path.is_not(None),
                Event.clip_path.is_not(None),
                exists(select(1).where(EvidenceAsset.event_id == Event.id)),
                has_job_level_asset,
            )
        )
    elif filters.has_evidence is False:
        conds.append(Event.snapshot_path.is_(None))
        conds.append(Event.clip_path.is_(None))
        conds.append(~exists(select(1).where(EvidenceAsset.event_id == Event.id)))
        conds.append(~has_job_level_asset)

    # 9. Safe parameterized text matching over indexed/stored descriptive columns only
    if filters.text_query:
        pat = f"%{_escape_like(filters.text_query)}%"
        conds.append(
            or_(
                Event.title.ilike(pat, escape="\\"),
                Event.explanation.ilike(pat, escape="\\"),
                Event.object_class.ilike(pat, escape="\\"),
            )
        )

    # 10. F11 Vehicle Intelligence & ANPR filters via EXISTS on VehicleSighting (zero row duplication, escaped LIKE)
    if filters.plate_query:
        if not has_permission(user, "vehicles.read_full"):
            raise PermissionError(
                "Searching events by license plate number requires Operator or Administrator permission."
            )
        compact_q = clean_plate_compact(filters.plate_query)
        if compact_q:
            like = f"%{_escape_like(compact_q)}%"
            conds.append(
                exists(
                    select(1).where(
                        or_(
                            VehicleSighting.event_id == Event.id,
                            exists(
                                select(1).where(
                                    EventTrack.event_id == Event.id,
                                    EventTrack.track_id == VehicleSighting.track_id,
                                )
                            ),
                        ),
                        or_(
                            VehicleSighting.plate_compact.ilike(like, escape="\\"),
                            VehicleSighting.verified_plate_compact.ilike(like, escape="\\"),
                        ),
                    )
                )
            )
    if filters.vehicle_colors:
        conds.append(
            exists(
                select(1).where(
                    or_(
                        VehicleSighting.event_id == Event.id,
                        exists(
                            select(1).where(
                                EventTrack.event_id == Event.id,
                                EventTrack.track_id == VehicleSighting.track_id,
                            )
                        ),
                    ),
                    or_(
                        func.lower(VehicleSighting.vehicle_color).in_(filters.vehicle_colors),
                        func.lower(VehicleSighting.verified_color).in_(filters.vehicle_colors),
                    ),
                )
            )
        )
    if filters.vehicle_types:
        conds.append(
            exists(
                select(1).where(
                    or_(
                        VehicleSighting.event_id == Event.id,
                        exists(
                            select(1).where(
                                EventTrack.event_id == Event.id,
                                EventTrack.track_id == VehicleSighting.track_id,
                            )
                        ),
                    ),
                    or_(
                        func.lower(VehicleSighting.vehicle_type).in_(filters.vehicle_types),
                        func.lower(VehicleSighting.verified_type).in_(filters.vehicle_types),
                    ),
                )
            )
        )
    if filters.vehicle_makes:
        make_preds = [
            or_(
                func.lower(VehicleSighting.vehicle_make).like(f"%{_escape_like(mk)}%", escape="\\"),
                func.lower(VehicleSighting.verified_make).like(f"%{_escape_like(mk)}%", escape="\\"),
            )
            for mk in filters.vehicle_makes
        ]
        conds.append(
            exists(
                select(1).where(
                    or_(
                        VehicleSighting.event_id == Event.id,
                        exists(
                            select(1).where(
                                EventTrack.event_id == Event.id,
                                EventTrack.track_id == VehicleSighting.track_id,
                            )
                        ),
                    ),
                    or_(*make_preds),
                )
            )
        )
    if filters.vehicle_models:
        model_preds = [
            or_(
                func.lower(VehicleSighting.vehicle_model).like(f"%{_escape_like(md)}%", escape="\\"),
                func.lower(VehicleSighting.verified_model).like(f"%{_escape_like(md)}%", escape="\\"),
            )
            for md in filters.vehicle_models
        ]
        conds.append(
            exists(
                select(1).where(
                    or_(
                        VehicleSighting.event_id == Event.id,
                        exists(
                            select(1).where(
                                EventTrack.event_id == Event.id,
                                EventTrack.track_id == VehicleSighting.track_id,
                            )
                        ),
                    ),
                    or_(*model_preds),
                )
            )
        )

    return conds, False


_SEVERITY_RANK_MAP: dict[str, int] = {
    "critical": 5,
    "high": 4,
    "attention": 3,
    "medium": 3,
    "low": 2,
    "informational": 1,
}


def _severity_rank_expr():
    return case(
        _SEVERITY_RANK_MAP,
        value=func.lower(Event.severity),
        else_=0,
    )


def _severity_rank_value(severity: str | None) -> int:
    return _SEVERITY_RANK_MAP.get((severity or "").strip().lower(), 0)


def _order_by_clauses(sort: SearchSortOrder) -> list[Any]:
    if sort == SearchSortOrder.OLDEST_FIRST:
        return [Event.occurred_at.asc(), Event.id.asc()]
    if sort == SearchSortOrder.SEVERITY_DESC:
        return [_severity_rank_expr().desc(), Event.occurred_at.desc(), Event.id.asc()]
    return [Event.occurred_at.desc(), Event.id.asc()]


def _keyset_cursor_predicate(sort: SearchSortOrder, last_event: Event):
    """Build deterministic keyset cursor predicate strictly after ``last_event`` (zero OFFSET drift)."""
    if sort == SearchSortOrder.OLDEST_FIRST:
        return or_(
            Event.occurred_at > last_event.occurred_at,
            and_(Event.occurred_at == last_event.occurred_at, Event.id > last_event.id),
        )
    if sort == SearchSortOrder.SEVERITY_DESC:
        sev_expr = _severity_rank_expr()
        last_rank = _severity_rank_value(last_event.severity)
        return or_(
            sev_expr < last_rank,
            and_(sev_expr == last_rank, Event.occurred_at < last_event.occurred_at),
            and_(
                sev_expr == last_rank,
                Event.occurred_at == last_event.occurred_at,
                Event.id > last_event.id,
            ),
        )
    return or_(
        Event.occurred_at < last_event.occurred_at,
        and_(Event.occurred_at == last_event.occurred_at, Event.id > last_event.id),
    )


def _serialize_sighting_summary(vs: VehicleSighting, *, can_full_plate: bool) -> dict[str, Any]:
    eff_plate = vs.verified_plate or vs.normalized_plate or vs.raw_ocr_text
    return {
        "sighting_id": vs.id,
        "effective_plate": eff_plate if can_full_plate else mask_plate_for_viewer(eff_plate),
        "plate_masked": not can_full_plate,
        "plate_format_class": vs.plate_format_class,
        "plate_confidence": vs.plate_confidence,
        "vehicle_color": vs.verified_color or vs.vehicle_color,
        "vehicle_type": vs.verified_type or vs.vehicle_type,
        "vehicle_make": vs.verified_make or vs.vehicle_make,
        "vehicle_model": vs.verified_model or vs.vehicle_model,
        "make_model_experimental": vs.make_model_experimental,
        "watchlist_category": vs.watchlist_category,
        "watchlist_label": vs.watchlist_label,
        "review_status": vs.review_status,
    }


def _enrich_event_rows(db: Session, rows: list[Event], user: User) -> list[dict[str, Any]]:
    """Batch-enrich a page of canonical Events with zero N+1 queries (including track-linked VehicleSighting)."""
    if not rows:
        return []

    ev_ids = [e.id for e in rows]
    job_ids = {e.job_id for e in rows if e.job_id}
    site_ids = {e.site_id for e in rows if e.site_id}
    area_ids = {e.area_id for e in rows if e.area_id}
    zone_ids = {e.site_zone_id for e in rows if e.site_zone_id}
    region_ids = {e.analytics_region_id for e in rows if e.analytics_region_id}
    for e in rows:
        rid = (e.metadata_json or {}).get("region_id")
        if isinstance(rid, str) and rid:
            region_ids.add(rid)
    cam_ids = {e.camera_id for e in rows if e.camera_id}
    cinv_ids = {e.camera_inventory_id for e in rows if e.camera_inventory_id}
    src_ids = {e.source_id for e in rows if e.source_id}

    # Batched lookups (strictly bounded query count, zero N+1)
    sites_map = (
        {s.id: s for s in db.scalars(select(Site).where(Site.id.in_(site_ids))).all()}
        if site_ids
        else {}
    )
    areas_map = (
        {a.id: a for a in db.scalars(select(SiteArea).where(SiteArea.id.in_(area_ids))).all()}
        if area_ids
        else {}
    )
    zones_map = (
        {z.id: z for z in db.scalars(select(SiteZone).where(SiteZone.id.in_(zone_ids))).all()}
        if zone_ids
        else {}
    )
    regions_map = (
        {
            r.id: r
            for r in db.scalars(
                select(CameraAnalyticsRegion).where(CameraAnalyticsRegion.id.in_(region_ids))
            ).all()
        }
        if region_ids
        else {}
    )
    cams_map = (
        {c.id: c for c in db.scalars(select(Camera).where(Camera.id.in_(cam_ids))).all()}
        if cam_ids
        else {}
    )
    cinvs_map = (
        {
            c.id: c
            for c in db.scalars(select(CameraInventory).where(CameraInventory.id.in_(cinv_ids))).all()
        }
        if cinv_ids
        else {}
    )
    srcs_map = (
        {s.id: s for s in db.scalars(select(MediaSource).where(MediaSource.id.in_(src_ids))).all()}
        if src_ids
        else {}
    )

    # Batched detection classes & counts
    det_counts: dict[str, int] = {}
    det_classes: dict[str, list[str]] = {}
    for eid, cname, cnt in db.execute(
        select(EventDetection.event_id, Detection.class_name, func.count())
        .join(Detection, Detection.id == EventDetection.detection_id)
        .where(EventDetection.event_id.in_(ev_ids))
        .group_by(EventDetection.event_id, Detection.class_name)
    ).all():
        det_counts[eid] = det_counts.get(eid, 0) + int(cnt)
        cls_list = det_classes.setdefault(eid, [])
        cl = str(cname).strip().lower()
        if cl and cl not in cls_list:
            cls_list.append(cl)

    # Batched track labels AND track IDs for track-linked F11 VehicleSighting enrichment (0 extra SQL queries)
    track_labels: dict[str, list[str]] = {}
    event_ids_by_track: dict[str, list[str]] = {}
    all_track_ids: set[str] = set()
    for eid, tr_id, tr_label in db.execute(
        select(EventTrack.event_id, ObjectTrack.id, ObjectTrack.tracker_track_id)
        .join(ObjectTrack, ObjectTrack.id == EventTrack.track_id)
        .where(EventTrack.event_id.in_(ev_ids))
    ).all():
        lst = track_labels.setdefault(eid, [])
        label = str(tr_label or tr_id)
        if label not in lst and len(lst) < 10:
            lst.append(label)
        if tr_id:
            all_track_ids.add(str(tr_id))
            event_ids_by_track.setdefault(str(tr_id), []).append(eid)

    # Batched evidence assets (event-linked or shared job-level originals/analyzed videos)
    ev_asset_conds = [EvidenceAsset.event_id.in_(ev_ids)]
    if job_ids:
        ev_asset_conds.append(
            (EvidenceAsset.job_id.in_(job_ids)) & (EvidenceAsset.event_id.is_(None))
        )
    all_assets = list(
        db.scalars(
            select(EvidenceAsset)
            .where(or_(*ev_asset_conds))
            .order_by(EvidenceAsset.is_original.desc(), EvidenceAsset.created_at.asc())
        ).all()
    )
    assets_by_event: dict[str, list[EvidenceAsset]] = {}
    job_level_assets: dict[str, list[EvidenceAsset]] = {}
    for a in all_assets:
        if a.event_id:
            assets_by_event.setdefault(a.event_id, []).append(a)
        elif a.job_id:
            job_level_assets.setdefault(a.job_id, []).append(a)

    # Batched review counts
    rev_counts = dict(
        db.execute(
            select(ReviewRecord.event_id, func.count())
            .where(ReviewRecord.event_id.in_(ev_ids))
            .group_by(ReviewRecord.event_id)
        ).all()
    )

    # Batched F11 linked vehicle sightings (direct event_id OR shared track_id; masked for viewers)
    can_full_plate = has_permission(user, "vehicles.read_full")
    sightings_by_event: dict[str, dict[str, Any]] = {}
    vs_conds = [VehicleSighting.event_id.in_(ev_ids)]
    if all_track_ids:
        vs_conds.append(VehicleSighting.track_id.in_(all_track_ids))
    matched_sightings = list(db.scalars(select(VehicleSighting).where(or_(*vs_conds))).all())
    # Pass 1: Direct event_id links take priority
    for vs in matched_sightings:
        if vs.event_id and vs.event_id in ev_ids and vs.event_id not in sightings_by_event:
            sightings_by_event[vs.event_id] = _serialize_sighting_summary(vs, can_full_plate=can_full_plate)
    # Pass 2: Track-linked sightings fill events matched via EventTrack.track_id == VehicleSighting.track_id
    for vs in matched_sightings:
        if vs.track_id:
            for eid in event_ids_by_track.get(str(vs.track_id), ()):
                if eid not in sightings_by_event:
                    sightings_by_event[eid] = _serialize_sighting_summary(vs, can_full_plate=can_full_plate)

    items: list[dict[str, Any]] = []
    for ev in rows:
        site_obj = sites_map.get(ev.site_id or "")
        area_obj = areas_map.get(ev.area_id or "")
        zone_obj = zones_map.get(ev.site_zone_id or "")
        cinv_obj = cinvs_map.get(ev.camera_inventory_id or "")
        cam_obj = cams_map.get(ev.camera_id or "")
        src_obj = srcs_map.get(ev.source_id or "")
        eff_region_id = ev.analytics_region_id or (ev.metadata_json or {}).get("region_id")
        reg_obj = regions_map.get(eff_region_id or "")

        combined_assets = list(assets_by_event.get(ev.id, []))
        if ev.job_id and ev.job_id in job_level_assets:
            seen_ids = {a.id for a in combined_assets}
            for ja in job_level_assets[ev.job_id]:
                if ja.id not in seen_ids:
                    combined_assets.append(ja)
        if not can_full_plate:
            combined_assets = [a for a in combined_assets if not asset_contains_plate_pii(a)]

        ev_summary = _summarize_event_evidence(ev, combined_assets)
        classes = list(det_classes.get(ev.id, []))
        if ev.object_class:
            primary_cls = ev.object_class.strip().lower()
            if primary_cls and primary_cls not in classes:
                classes.insert(0, primary_cls)

        base = serialize_event_summary(
            ev,
            detections_count=int(det_counts.get(ev.id, 0)),
            tracks_count=len(track_labels.get(ev.id, [])),
            evidence_count=ev_summary["asset_count"],
            reviews_count=int(rev_counts.get(ev.id, 0)),
            site_name=site_obj.name if site_obj else None,
            area_name=area_obj.name if area_obj else None,
            zone_name=zone_obj.name if zone_obj else None,
            camera_name=(cinv_obj.name if cinv_obj else None) or (cam_obj.name if cam_obj else None),
            source_display_name=src_obj.display_name if src_obj else None,
            source_timezone=(src_obj.source_timezone if src_obj else None)
            or (site_obj.timezone if site_obj else None),
        )
        base["camera_code"] = cinv_obj.code if cinv_obj else None
        base["source_type"] = src_obj.source_type if src_obj else None
        base["object_classes"] = classes
        base["track_labels"] = track_labels.get(ev.id, [])
        base["analytics_region_id"] = eff_region_id
        base["analytics_region_name"] = (
            reg_obj.name if reg_obj else (ev.metadata_json or {}).get("region_name")
        )
        base["analytics_region_config_version"] = (ev.metadata_json or {}).get("region_config_version")
        base["f05_rule_type"] = _resolve_f05_rule_type(ev.event_type)
        base["evidence_availability"] = ev_summary["availability"]
        base["has_playable_video"] = ev_summary["has_playable_video"]
        base["has_image_preview"] = ev_summary["has_image_preview"]
        base["thumbnail_url"] = ev_summary["thumbnail_url"]
        base["evidence_unavailable_reason"] = ev_summary["unavailable_reason"]
        base["vehicle_sighting"] = sightings_by_event.get(ev.id)
        items.append(redact_event_dict_for_user(base, user))

    return items


def search_events(
    db: Session,
    *,
    request: StructuredSearchRequest,
    user: User,
) -> dict[str, Any]:
    """Execute a bounded, authorized structured search over canonical F02/F05 Event records."""
    conds, short_circuit = _build_event_conditions(db, request.filters, user)
    if short_circuit:
        return {
            "items": [],
            "total": 0,
            "limit": request.limit,
            "offset": request.offset,
            "has_more": False,
            "sort": request.sort.value,
            "applied_filters": request.filters.model_dump(mode="json"),
        }

    total = int(db.scalar(select(func.count()).select_from(Event).where(*conds)) or 0)
    rows = list(
        db.scalars(
            select(Event)
            .where(*conds)
            .order_by(*_order_by_clauses(request.sort))
            .offset(request.offset)
            .limit(request.limit)
        ).all()
    )

    items = _enrich_event_rows(db, rows, user)

    return {
        "items": items,
        "total": total,
        "limit": request.limit,
        "offset": request.offset,
        "has_more": (request.offset + len(items)) < total,
        "sort": request.sort.value,
        "applied_filters": request.filters.model_dump(mode="json"),
    }


def get_search_event_detail(
    db: Session,
    *,
    event_id: str,
    user: User,
    detections_limit: int = 50,
    detections_offset: int = 0,
) -> dict[str, Any]:
    """Authorized F02/F05 event detail with honest evidence availability and seek provenance."""
    ev = db.get(Event, event_id)
    if ev is None:
        raise LookupError("Event not found.")
    assert_event_visible(db, ev, user)

    detail = get_event_detail_enriched(
        db,
        event_id,
        detections_limit=detections_limit,
        detections_offset=detections_offset,
        viewer_user=user,
    )

    # Enrich each registered evidence asset with truthful on-disk availability & playback semantics
    asset_ids = [a["id"] for a in detail.get("evidence_assets", [])]
    asset_rows = (
        {
            a.id: a
            for a in db.scalars(select(EvidenceAsset).where(EvidenceAsset.id.in_(asset_ids))).all()
        }
        if asset_ids
        else {}
    )

    enriched_assets: list[dict[str, Any]] = []
    for raw_asset in detail.get("evidence_assets", []):
        row = asset_rows.get(raw_asset["id"])
        if row is not None:
            cls = _classify_evidence_asset(row)
            enriched_assets.append(
                {
                    **raw_asset,
                    "availability": cls["availability"],
                    "playable_video": cls["playable_video"],
                    "unavailable_reason": cls["unavailable_reason"],
                    "content_url": cls["content_url"],
                }
            )
        else:
            enriched_assets.append(
                {
                    **raw_asset,
                    "availability": EvidenceAvailabilityState.UNAVAILABLE.value,
                    "playable_video": False,
                    "unavailable_reason": "Evidence record unavailable.",
                    "content_url": None,
                }
            )

    legacy_clip_ok = _check_legacy_file_available(ev.clip_path)
    legacy_snap_ok = _check_legacy_file_available(ev.snapshot_path)

    primary_playback: dict[str, Any] = {
        "available": False,
        "mode": EvidenceAvailabilityState.UNAVAILABLE.value,
        "url": None,
        "asset_id": None,
        "display_name": None,
        "mime_type": None,
        "seek_timestamp_s": ev.start_timestamp_s,
        "end_timestamp_s": ev.end_timestamp_s,
        "timestamp_quality": ev.timestamp_quality,
        "start_pts": ev.start_pts,
        "end_pts": ev.end_pts,
        "time_base": detail.get("time_base"),
        "reason": "No playable video clip or snapshot is currently stored for this event.",
    }

    playable_videos = [
        a for a in enriched_assets if a["availability"] == EvidenceAvailabilityState.PLAYABLE_VIDEO.value
    ]
    image_previews = [
        a for a in enriched_assets if a["availability"] == EvidenceAvailabilityState.IMAGE_PREVIEW.value
    ]

    if playable_videos:
        # Prefer analyzed video or event clip, then original video
        chosen = next(
            (a for a in playable_videos if a.get("asset_type") in {"EVENT_CLIP", "ANALYZED_VIDEO", "RETRIEVED_CLIP"}),
            playable_videos[0],
        )
        primary_playback.update(
            {
                "available": True,
                "mode": EvidenceAvailabilityState.PLAYABLE_VIDEO.value,
                "url": chosen["content_url"],
                "asset_id": chosen["id"],
                "display_name": chosen["display_name"],
                "mime_type": chosen["mime_type"],
                "reason": None,
            }
        )
    elif legacy_clip_ok:
        primary_playback.update(
            {
                "available": True,
                "mode": EvidenceAvailabilityState.PLAYABLE_VIDEO.value,
                "url": f"/api/events/{ev.id}/evidence/clip",
                "display_name": "Event clip",
                "mime_type": "video/mp4",
                "reason": None,
            }
        )
    elif image_previews:
        chosen = image_previews[0]
        primary_playback.update(
            {
                "available": True,
                "mode": EvidenceAvailabilityState.IMAGE_PREVIEW.value,
                "url": chosen["content_url"],
                "asset_id": chosen["id"],
                "display_name": chosen["display_name"],
                "mime_type": chosen["mime_type"],
                "reason": "Snapshot image preview available; no video file attached.",
            }
        )
    elif legacy_snap_ok:
        primary_playback.update(
            {
                "available": True,
                "mode": EvidenceAvailabilityState.IMAGE_PREVIEW.value,
                "url": f"/api/events/{ev.id}/evidence/snapshot",
                "display_name": "Event snapshot",
                "mime_type": "image/jpeg",
                "reason": "Snapshot image preview available; no video file attached.",
            }
        )
    elif any(a["availability"] == EvidenceAvailabilityState.MISSING_ON_DISK.value for a in enriched_assets):
        primary_playback["mode"] = EvidenceAvailabilityState.MISSING_ON_DISK.value
        primary_playback["reason"] = "Referenced evidence asset is missing from managed storage."

    # Enrich F05 analytics region context if present
    eff_region_id = ev.analytics_region_id or (ev.metadata_json or {}).get("region_id")
    region_info: dict[str, Any] | None = None
    if eff_region_id:
        reg = db.get(CameraAnalyticsRegion, eff_region_id)
        region_info = {
            "id": eff_region_id,
            "name": reg.name if reg else (ev.metadata_json or {}).get("region_name"),
            "geometry_type": reg.geometry_type if reg else None,
            "config_version_at_event": (ev.metadata_json or {}).get("region_config_version"),
            "current_config_version": reg.config_version if reg else None,
            "status": reg.status if reg else "UNKNOWN",
        }

    detail["evidence_assets"] = enriched_assets
    detail["primary_evidence"] = primary_playback
    detail["analytics_region"] = region_info
    detail["f05_rule_type"] = _resolve_f05_rule_type(ev.event_type)
    if not detail.get("vehicle_sighting"):
        can_full_plate = has_permission(user, "vehicles.read_full")
        vs = db.scalar(
            select(VehicleSighting).where(
                or_(
                    VehicleSighting.event_id == ev.id,
                    exists(
                        select(1).where(
                            EventTrack.event_id == ev.id,
                            EventTrack.track_id == VehicleSighting.track_id,
                        )
                    ),
                )
            )
        )
        if vs is not None:
            detail["vehicle_sighting"] = _serialize_sighting_summary(vs, can_full_plate=can_full_plate)
    return detail


def get_search_meta(db: Session, *, language: str = "en") -> dict[str, Any]:
    """Return real persisted filter options for structured search and parser UI transparency."""
    model_info = list_supported_model_classes(db)
    sites = db.scalars(select(Site).where(Site.status == "ACTIVE").order_by(Site.name.asc())).all()
    areas = db.scalars(select(SiteArea).where(SiteArea.status == "ACTIVE").order_by(SiteArea.name.asc())).all()
    zones = db.scalars(select(SiteZone).where(SiteZone.status == "ACTIVE").order_by(SiteZone.name.asc())).all()
    regions = db.scalars(
        select(CameraAnalyticsRegion)
        .where(CameraAnalyticsRegion.status == "ACTIVE")
        .order_by(CameraAnalyticsRegion.name.asc())
    ).all()
    cameras = db.scalars(
        select(CameraInventory)
        .where(CameraInventory.status == "ACTIVE")
        .order_by(CameraInventory.name.asc())
    ).all()

    return {
        "sites": [{"id": s.id, "code": s.code, "name": s.name, "timezone": s.timezone, "site_type": s.facility_type} for s in sites],
        "areas": [{"id": a.id, "site_id": a.site_id, "name": a.name, "area_type": a.area_type} for a in areas],
        "zones": [{"id": z.id, "site_id": z.site_id, "area_id": z.area_id, "name": z.name, "code": z.code} for z in zones],
        "analytics_regions": [
            {
                "id": r.id,
                "site_id": r.site_id,
                "camera_inventory_id": r.camera_inventory_id,
                "name": r.name,
                "geometry_type": r.geometry_type,
                "config_version": r.config_version,
            }
            for r in regions
        ],
        "cameras": [
            {
                "id": c.id,
                "site_id": c.site_id,
                "area_id": c.area_id,
                "zone_id": c.zone_id,
                "code": c.code,
                "name": c.name,
            }
            for c in cameras
        ],
        "object_classes": model_info["classes"],
        "classes_by_role": model_info["by_role"],
        "event_types": list(KNOWN_EVENT_TYPES),
        "f05_rule_types": ["occupancy", "entry", "exit", "line_crossing", "dwell"],
        "severities": list(KNOWN_SEVERITIES),
        "provenance_statuses": [e.value for e in ProvenanceStatus],
        "review_statuses": [e.value for e in EffectiveReviewStatus],
        "lifecycle_statuses": list(KNOWN_LIFECYCLE_STATUSES),
        "source_types": [e.value for e in SourceType],
        "sort_options": [e.value for e in SearchSortOrder],
        "parser_provider": "deterministic_v1",
        "supported_nl_examples": (
            [
                "Onyesha matukio ya moshi kutoka kamera za ghala jana",
                "Tafuta watu walioingia eneo lenye vikwazo leo asubuhi",
                "Onyesha matukio ambapo gari lilivuka mstari leo",
                "Tafuta matukio ya moto ambayo hayajakaguliwa siku 7 zilizopita",
                "Onyesha matukio yote kati ya 09:00 na 11:00 tarehe 12 Desemba",
            ]
            if language == "sw"
            else [
                "Show smoke events from the warehouse cameras yesterday",
                "Find people entering the restricted zone this morning",
                "Show events where a vehicle crossed the north gate line",
                "Find unreviewed fire events from Camera 3 during the last seven days",
                "Show all events at Site A between 09:00 and 11:00 on 12 December",
            ]
        ),
        "supported_nl_examples_en": [
            "Show smoke events from the warehouse cameras yesterday",
            "Find people entering the restricted zone this morning",
            "Show events where a vehicle crossed the north gate line",
            "Find unreviewed fire events from Camera 3 during the last seven days",
            "Show all events at Site A between 09:00 and 11:00 on 12 December",
        ],
        "supported_nl_examples_sw": [
            "Onyesha matukio ya moshi kutoka kamera za ghala jana",
            "Tafuta watu walioingia eneo lenye vikwazo leo asubuhi",
            "Onyesha matukio ambapo gari lilivuka mstari leo",
            "Tafuta matukio ya moto ambayo hayajakaguliwa siku 7 zilizopita",
            "Onyesha matukio yote kati ya 09:00 na 11:00 tarehe 12 Desemba",
        ],
        "unsupported_nl_note": (
            "Utafutaji wa lugha ya kawaida hutafsiriwa kuwa vichujio vya VIMAS (matukio, madaraja ya modeli, na taarifa za magari za F11 kama namba ya gari kwa mwendeshaji/msimamizi, rangi, aina, na muundo wa majaribio inapowezeshwa — zote zikihitaji uhakiki wa binadamu). "
            "Rangi za mavazi, utambuzi wa nyuso/bayometriki, umri, jinsia, na mwendo kasi halisi hazihifadhiwi na zitakataliwa kwa uwazi."
            if language == "sw"
            else (
                "Natural-language search maps strictly to stored VIMAS metadata, active model classes, and F11 vehicle intelligence "
                "(license plates for Operator/Admin, vehicle colour/type, and experimental make/model when explicitly enabled — all AI outputs require human verification). "
                "Clothing colours, facial/biometric identity, age, gender, and physical speed estimation are not indexed and are transparently refused."
            )
        ),
    }


def _collect_export_items_keyset(
    session: Session,
    *,
    filters: SearchFilterSpec,
    sort: SearchSortOrder,
    capped: int,
    user: User,
) -> list[dict[str, Any]]:
    """Fetch up to ``capped`` enriched rows using deterministic keyset cursor pagination (zero OFFSET)."""
    conds, short_circuit = _build_event_conditions(session, filters, user)
    if short_circuit:
        return []

    collected: list[dict[str, Any]] = []
    last_event: Event | None = None
    order_clauses = _order_by_clauses(sort)
    while len(collected) < capped:
        batch_size = min(100, capped - len(collected))
        page_conds = list(conds)
        if last_event is not None:
            page_conds.append(_keyset_cursor_predicate(sort, last_event))
        rows = list(
            session.scalars(
                select(Event)
                .where(*page_conds)
                .order_by(*order_clauses)
                .limit(batch_size)
            ).all()
        )
        if not rows:
            break
        collected.extend(_enrich_event_rows(session, rows, user))
        last_event = rows[-1]
        if len(rows) < batch_size:
            break
    return collected


def export_search_results_csv(
    db: Session,
    *,
    filters: SearchFilterSpec,
    sort: SearchSortOrder,
    max_rows: int,
    user: User,
) -> tuple[str, int]:
    """Generate a bounded, formula-safe CSV export via keyset cursor pagination in a snapshot transaction."""
    if not has_permission(user, "vehicles.export"):
        if filters.plate_query or (
            filters.event_types
            and any(str(et).strip().lower() == "vehicle_watchlist_match" for et in filters.event_types)
        ):
            raise PermissionError(
                "Exporting vehicle/license-plate search results requires vehicles.export permission."
            )
    capped = max(1, min(int(max_rows), MAX_CSV_EXPORT_ROWS))

    # FNC-008: On PostgreSQL, isolate multi-chunk keyset export inside a REPEATABLE READ
    # read-only snapshot transaction so concurrent writes cannot cause duplicate/skipped rows.
    bind = db.get_bind()
    dialect_name = bind.dialect.name if bind is not None else ""
    if (
        dialect_name == "postgresql"
        and bind is not None
        and not db.new
        and not db.dirty
        and not db.deleted
        and not db.in_nested_transaction()
    ):
        with bind.connect().execution_options(
            isolation_level="REPEATABLE READ",
            postgresql_readonly=True,
        ) as snap_conn:
            with Session(bind=snap_conn, autoflush=False, expire_on_commit=False) as snap_db:
                collected = _collect_export_items_keyset(
                    snap_db,
                    filters=filters,
                    sort=sort,
                    capped=capped,
                    user=user,
                )
    else:
        collected = _collect_export_items_keyset(
            db,
            filters=filters,
            sort=sort,
            capped=capped,
            user=user,
        )

    tz_name = filters.timezone_name or DEFAULT_SEARCH_TIMEZONE
    tz = ZoneInfo(tz_name)
    generated_at = datetime.now(timezone.utc).astimezone(tz).isoformat()

    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(
        [
            "event_id",
            "occurred_at_utc",
            "occurred_at_local",
            "timezone",
            "event_type",
            "f05_rule_type",
            "title",
            "severity",
            "object_classes",
            "site_name",
            "area_name",
            "zone_name",
            "analytics_region_name",
            "camera_name",
            "camera_code",
            "source_type",
            "provenance_status",
            "effective_review_status",
            "lifecycle_status",
            "start_timestamp_s",
            "end_timestamp_s",
            "timestamp_quality",
            "evidence_availability",
            "detections_count",
            "tracks_count",
            "reviews_count",
            "exported_at",
        ]
    )

    for item in collected:
        occ_iso = item.get("occurred_at") or ""
        occ_local = ""
        if occ_iso:
            try:
                occ_local = ensure_utc(datetime.fromisoformat(occ_iso)).astimezone(tz).isoformat()
            except ValueError:
                occ_local = occ_iso

        writer.writerow(
            sanitize_csv_row(
                [
                    item.get("id"),
                    occ_iso,
                    occ_local,
                    tz_name,
                    item.get("event_type"),
                    item.get("f05_rule_type"),
                    item.get("title"),
                    item.get("severity"),
                    ", ".join(item.get("object_classes") or []),
                    item.get("site_name"),
                    item.get("area_name"),
                    item.get("zone_name"),
                    item.get("analytics_region_name"),
                    item.get("camera_name"),
                    item.get("camera_code"),
                    item.get("source_type"),
                    item.get("provenance_status"),
                    item.get("effective_review_status"),
                    item.get("status"),
                    item.get("start_timestamp_s"),
                    item.get("end_timestamp_s"),
                    item.get("timestamp_quality"),
                    item.get("evidence_availability"),
                    item.get("detections_count"),
                    item.get("tracks_count"),
                    item.get("reviews_count"),
                    generated_at,
                ]
            )
        )

    return buf.getvalue(), len(collected)
