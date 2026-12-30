"""F11 — Vehicle Intelligence & ANPR persistence, search, review, watchlist, and export service.

Design invariants:
- Raw model predictions (``raw_ocr_text``, ``normalized_plate``, ``vehicle_color``,
  ``vehicle_type``, ``vehicle_make``, ``vehicle_model``) are immutable; human reviews
  write verified overrides + append-only ``VehicleSightingReview`` logs.
- Privacy & RBAC: users without ``vehicles.read_full`` (i.e. ``viewer``) receive masked
  plate strings across all responses, cannot query by full unmasked plate, and cannot export.
- Private ``VideoAnalysisJob`` ownership isolation matches F06/F08.
- Watchlist matches emit explainable F02 ``Event`` records (``MODEL_PROPOSED``) requiring
  human verification — never automated enforcement.
"""

from __future__ import annotations

import csv
from datetime import datetime, timedelta, timezone
import io
import logging
from pathlib import Path
from typing import Any
from uuid import uuid4
from zoneinfo import ZoneInfo

import cv2
import numpy as np
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.ai_containment import (
    ANPR_PROVENANCE_NOTICE,
    UNVALIDATED_PROTOTYPE_STATUS,
    VEHICLEDINO_DISABLED_NOTICE,
    is_vehicledino_allowed,
)
from app.core.config import settings
from app.core.permissions import has_permission
from app.database.models import (
    Camera,
    CameraInventory,
    Event,
    EventTrack,
    ObjectTrack,
    PlateWatchlistEntry,
    Site,
    SiteArea,
    SiteZone,
    User,
    VehicleSighting,
    VehicleSightingObservation,
    VehicleSightingReview,
    VideoAnalysisJob,
)
from app.services.ai.vehicle_runtime import vehicle_intelligence_session
from app.services.observations.authorization import (
    assert_vehicle_sighting_visible,
    resolve_job_ownership,
    visible_vehicle_sighting_condition,
)
from app.services.observations.service import (
    EvidenceType,
    register_evidence_asset,
)
from app.services.security_logs import resolve_vehicle_retention_days
from app.services.site_registry import record_audit
from app.services.vehicles.consensus import TrackConsensusResult
from app.services.vehicles.plates import (
    PLATE_FORMAT_LABELS,
    clean_plate_compact,
    mask_plate_for_viewer,
    validate_and_classify_plate,
)
from app.services.vehicles.schemas import (
    EXPERIMENTAL_MAKE_MODEL_NOTICE,
    OCR_MODELS,
    OPENVINO_COLORS,
    OPENVINO_TYPES,
    REVIEW_ACTIONS,
    VEHICLE_PRIVACY_DISCLAIMER,
    WATCHLIST_CATEGORIES,
    PlateWatchlistCreateRequest,
    PlateWatchlistUpdateRequest,
    VehicleSightingReviewRequest,
    VehicleSightingSearchRequest,
)

logger = logging.getLogger(__name__)
MAX_VEHICLE_CSV_ROWS = 1000


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _to_utc(dt: datetime | None, tz_name: str) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=ZoneInfo(tz_name)).astimezone(timezone.utc)
    return dt.astimezone(timezone.utc)


def _private_job_cond(user: User):
    return visible_vehicle_sighting_condition(user)


def _save_crop_evidence(
    db: Session,
    *,
    crop_bgr: np.ndarray | None,
    prefix: str,
    source_id: str | None,
    job_id: str | None,
    event_id: str | None,
    pts_seconds: float | None,
    created_by_id: str | None,
) -> str | None:
    if crop_bgr is None or crop_bgr.size == 0:
        return None
    out_dir = Path(settings.storage_dir).expanduser().resolve() / "evidence" / "vehicles"
    out_dir.mkdir(parents=True, exist_ok=True)
    filename = f"{prefix}_{uuid4().hex[:12]}.jpg"
    out_path = out_dir / filename
    ok = cv2.imwrite(str(out_path), crop_bgr, [int(cv2.IMWRITE_JPEG_QUALITY), 92])
    if not ok or not out_path.is_file():
        return None
    try:
        asset = register_evidence_asset(
            db,
            asset_type=EvidenceType.SNAPSHOT_IMAGE.value,
            file_path=out_path,
            display_name=filename,
            mime_type="image/jpeg",
            source_id=source_id,
            job_id=job_id,
            event_id=event_id,
            start_timestamp_s=pts_seconds,
            provenance="vehicle_intelligence",
            contains_plate_pii=True,
            idempotency_key=f"vehicle_crop:{filename}",
            created_by_id=created_by_id,
        )
        return asset.id
    except Exception:
        logger.exception("Failed registering vehicle evidence crop %s", out_path)
        return None


def match_watchlist_entry(
    db: Session,
    *,
    plate_compact: str | None,
    site_id: str | None,
) -> PlateWatchlistEntry | None:
    if not plate_compact:
        return None
    candidates = db.scalars(
        select(PlateWatchlistEntry).where(
            PlateWatchlistEntry.plate_compact == plate_compact,
            PlateWatchlistEntry.enabled.is_(True),
            or_(
                PlateWatchlistEntry.site_id.is_(None),
                PlateWatchlistEntry.site_id == site_id if site_id else PlateWatchlistEntry.site_id.is_(None),
            ),
        )
    ).all()
    if not candidates:
        return None
    # Prefer site-specific match over global match
    for entry in candidates:
        if site_id and entry.site_id == site_id:
            return entry
    return candidates[0]


def persist_track_vehicle_sighting(
    db: Session,
    consensus: TrackConsensusResult,
    *,
    source_scope_key: str,
    site_id: str | None = None,
    area_id: str | None = None,
    site_zone_id: str | None = None,
    camera_inventory_id: str | None = None,
    camera_id: str | None = None,
    camera_name: str | None = None,
    source_id: str | None = None,
    job_id: str | None = None,
    track_id: str | None = None,
    timestamp_quality: str = "UNKNOWN",
    created_by_id: str | None = None,
    commit: bool = True,
) -> VehicleSighting:
    """Persist or update a canonical track-level VehicleSighting, evidence crops, and watchlist F02 event."""
    now = _utcnow()
    retention_days = resolve_vehicle_retention_days(db)
    expires_at = now + timedelta(days=retention_days)

    pv = consensus.plate_validation
    existing = db.scalar(
        select(VehicleSighting).where(VehicleSighting.source_scope_key == source_scope_key)
    )

    wl_entry = match_watchlist_entry(db, plate_compact=pv.plate_compact, site_id=site_id)

    vis_scope, vis_owner = resolve_job_ownership(db, job_id, fallback_owner_id=created_by_id)
    event_id = existing.event_id if existing else None
    if wl_entry is not None and event_id is None:
        sev = (
            "high"
            if wl_entry.category == "ATTENTION_ALERT"
            else ("medium" if wl_entry.category == "VISITOR" else "low")
        )
        # PRV-001: Never persist unmasked plates in shared Event.title/explanation/metadata_json;
        # raw plates reside strictly in vehicle_sightings governed by vehicles.read_full.
        masked_plate_disp = mask_plate_for_viewer(pv.normalized_plate or wl_entry.plate_display) or "***"
        ev = Event(
            title=f"Watchlist Vehicle Match ({wl_entry.category}): {masked_plate_disp}",
            event_type="vehicle_watchlist_match",
            severity=sev,
            status="proposed",
            origin="model_proposed",
            provenance_status="MODEL_PROPOSED",
            effective_review_status="UNREVIEWED",
            camera_id=camera_id,
            site_id=site_id,
            area_id=area_id,
            site_zone_id=site_zone_id,
            camera_inventory_id=camera_inventory_id,
            source_id=source_id,
            job_id=job_id,
            visibility_scope=vis_scope,
            owner_user_id=vis_owner,
            object_class=consensus.vehicle_detector_class or consensus.vehicle_type or "vehicle",
            confidence=consensus.plate_confidence or 0.0,
            occurred_at=consensus.first_seen_at,
            timestamp_quality=timestamp_quality,
            explanation=(
                f"Model-proposed vehicle matched watchlist entry '{wl_entry.label}' "
                f"({wl_entry.category}; masked plate: {masked_plate_disp}). "
                "Human verification required; not proof of owner identity."
            ),
            metadata_json={
                "camera_name": camera_name or "Video Analysis",
                "watchlist_entry_id": wl_entry.id,
                "watchlist_category": wl_entry.category,
                "watchlist_label": wl_entry.label,
                "plate_masked_display": masked_plate_disp,
                "plate_format_class": pv.format_class,
                "plate_confidence": consensus.plate_confidence,
                "vehicle_color": consensus.vehicle_color,
                "vehicle_type": consensus.vehicle_type,
                "vehicle_make": consensus.vehicle_make,
                "vehicle_model": consensus.vehicle_model,
                "make_model_experimental": True,
                "privacy_notice": VEHICLE_PRIVACY_DISCLAIMER,
            },
        )
        db.add(ev)
        db.flush()
        event_id = ev.id
        if track_id:
            db.add(EventTrack(event_id=ev.id, track_id=track_id))

    vehicle_crop_id = existing.vehicle_crop_evidence_id if existing else None
    if vehicle_crop_id is None and consensus.best_vehicle_crop_bgr is not None:
        vehicle_crop_id = _save_crop_evidence(
            db,
            crop_bgr=consensus.best_vehicle_crop_bgr,
            prefix="veh",
            source_id=source_id,
            job_id=job_id,
            event_id=event_id,
            pts_seconds=consensus.best_frame_pts_seconds,
            created_by_id=created_by_id,
        )

    plate_crop_id = existing.plate_crop_evidence_id if existing else None
    if plate_crop_id is None and consensus.best_plate_crop_bgr is not None:
        plate_crop_id = _save_crop_evidence(
            db,
            crop_bgr=consensus.best_plate_crop_bgr,
            prefix="plt",
            source_id=source_id,
            job_id=job_id,
            event_id=event_id,
            pts_seconds=consensus.best_frame_pts_seconds,
            created_by_id=created_by_id,
        )

    if existing is None:
        row = VehicleSighting(
            source_scope_key=source_scope_key,
            site_id=site_id,
            area_id=area_id,
            site_zone_id=site_zone_id,
            camera_inventory_id=camera_inventory_id,
            camera_id=camera_id,
            source_id=source_id,
            job_id=job_id,
            visibility_scope=vis_scope,
            owner_user_id=vis_owner,
            track_id=track_id,
            local_track_label=consensus.local_track_key,
            event_id=event_id,
            created_by_id=created_by_id,
            first_seen_at=consensus.first_seen_at,
            last_seen_at=consensus.last_seen_at,
            best_frame_pts_seconds=consensus.best_frame_pts_seconds,
            timestamp_quality=timestamp_quality,
            frames_evaluated=consensus.frames_evaluated,
            frames_with_plate=consensus.frames_with_plate,
            raw_ocr_text=pv.raw_ocr_text,
            normalized_plate=pv.normalized_plate,
            plate_compact=pv.plate_compact,
            plate_format_class=pv.format_class,
            plate_country=pv.country,
            plate_format_valid=pv.format_valid,
            plate_format_warnings_json=list(pv.warnings),
            plate_confidence=consensus.plate_confidence,
            plate_detector_confidence=consensus.plate_detector_confidence,
            plate_candidates_json=list(consensus.plate_candidates),
            plate_bbox_json=consensus.plate_bbox,
            vehicle_bbox_json=consensus.vehicle_bbox,
            plate_detector_model=consensus.plate_detector_model,
            plate_ocr_model=consensus.plate_ocr_model,
            vehicle_color=consensus.vehicle_color,
            vehicle_color_confidence=consensus.vehicle_color_confidence,
            vehicle_type=consensus.vehicle_type,
            vehicle_type_confidence=consensus.vehicle_type_confidence,
            vehicle_detector_class=consensus.vehicle_detector_class,
            vehicle_attributes_model=consensus.vehicle_attributes_model,
            vehicle_make=consensus.vehicle_make,
            vehicle_make_confidence=consensus.vehicle_make_confidence,
            vehicle_model=consensus.vehicle_model,
            vehicle_model_confidence=consensus.vehicle_model_confidence,
            vehicle_dino_type=consensus.vehicle_dino_type,
            make_model_experimental=True,
            vehicle_make_model_name=consensus.vehicle_make_model_name,
            vehicle_crop_evidence_id=vehicle_crop_id,
            plate_crop_evidence_id=plate_crop_id,
            watchlist_entry_id=wl_entry.id if wl_entry else None,
            watchlist_category=wl_entry.category if wl_entry else None,
            watchlist_label=wl_entry.label if wl_entry else None,
            provenance_status="MODEL_PROPOSED",
            review_status="UNREVIEWED",
            inference_latency_json=dict(consensus.latency_summary),
            expires_at=expires_at,
            created_at=now,
            updated_at=now,
        )
        db.add(row)
        db.flush()
    else:
        row = existing
        row.last_seen_at = consensus.last_seen_at
        row.best_frame_pts_seconds = consensus.best_frame_pts_seconds
        row.frames_evaluated = consensus.frames_evaluated
        row.frames_with_plate = consensus.frames_with_plate
        row.raw_ocr_text = pv.raw_ocr_text
        row.normalized_plate = pv.normalized_plate
        row.plate_compact = pv.plate_compact
        row.plate_format_class = pv.format_class
        row.plate_country = pv.country
        row.plate_format_valid = pv.format_valid
        row.plate_format_warnings_json = list(pv.warnings)
        row.plate_confidence = consensus.plate_confidence
        row.plate_detector_confidence = consensus.plate_detector_confidence
        row.plate_candidates_json = list(consensus.plate_candidates)
        row.plate_bbox_json = consensus.plate_bbox
        row.vehicle_bbox_json = consensus.vehicle_bbox
        row.vehicle_color = consensus.vehicle_color
        row.vehicle_color_confidence = consensus.vehicle_color_confidence
        row.vehicle_type = consensus.vehicle_type
        row.vehicle_type_confidence = consensus.vehicle_type_confidence
        row.vehicle_make = consensus.vehicle_make
        row.vehicle_make_confidence = consensus.vehicle_make_confidence
        row.vehicle_model = consensus.vehicle_model
        row.vehicle_model_confidence = consensus.vehicle_model_confidence
        row.vehicle_dino_type = consensus.vehicle_dino_type
        row.vehicle_crop_evidence_id = vehicle_crop_id
        row.plate_crop_evidence_id = plate_crop_id
        row.event_id = event_id
        row.watchlist_entry_id = wl_entry.id if wl_entry else row.watchlist_entry_id
        row.watchlist_category = wl_entry.category if wl_entry else row.watchlist_category
        row.watchlist_label = wl_entry.label if wl_entry else row.watchlist_label
        row.inference_latency_json = dict(consensus.latency_summary)
        row.updated_at = now
        db.flush()

    # Store bounded per-frame observation snapshots (only insert if none recorded yet for idempotency)
    has_obs = db.scalar(
        select(func.count(VehicleSightingObservation.id)).where(
            VehicleSightingObservation.sighting_id == row.id
        )
    )
    if not has_obs and consensus.observations:
        for obs in consensus.observations:
            db.add(
                VehicleSightingObservation(
                    sighting_id=row.id,
                    frame_index=obs.get("frame_index"),
                    frame_pts_seconds=obs.get("frame_pts_seconds"),
                    observed_at=obs.get("observed_at") or now,
                    raw_ocr_text=obs.get("raw_ocr_text"),
                    normalized_plate=obs.get("normalized_plate"),
                    plate_confidence=obs.get("plate_confidence"),
                    plate_detector_confidence=obs.get("plate_detector_confidence"),
                    sharpness_score=obs.get("sharpness_score"),
                    plate_bbox_json=obs.get("plate_bbox"),
                    vehicle_bbox_json=obs.get("vehicle_bbox"),
                    attributes_json=obs.get("attributes") or {},
                )
            )
        db.flush()

    if commit:
        db.commit()
        db.refresh(row)
    return row


def serialize_vehicle_sighting(
    row: VehicleSighting,
    *,
    can_read_full_plate: bool,
    site_name: str | None = None,
    area_name: str | None = None,
    zone_name: str | None = None,
    camera_name: str | None = None,
    reviewer_name: str | None = None,
) -> dict[str, Any]:
    """Serialize a VehicleSighting with automatic privacy masking for viewers."""

    def _p(val: str | None) -> str | None:
        return val if can_read_full_plate else mask_plate_for_viewer(val)

    candidates_out: list[dict[str, Any]] = []
    for cand in row.plate_candidates_json or []:
        c = dict(cand)
        if not can_read_full_plate:
            c["raw_ocr_text"] = mask_plate_for_viewer(c.get("raw_ocr_text"))
            c["normalized_plate"] = mask_plate_for_viewer(c.get("normalized_plate"))
            c["plate_compact"] = mask_plate_for_viewer(c.get("plate_compact"))
        candidates_out.append(c)

    effective_plate = row.verified_plate or row.normalized_plate or row.raw_ocr_text
    effective_color = row.verified_color or row.vehicle_color
    effective_type = row.verified_type or row.vehicle_type or row.vehicle_detector_class
    effective_make = row.verified_make or row.vehicle_make
    effective_model = row.verified_model or row.vehicle_model

    return {
        "id": row.id,
        "source_scope_key": row.source_scope_key,
        "site_id": row.site_id,
        "site_name": site_name,
        "area_id": row.area_id,
        "area_name": area_name,
        "site_zone_id": row.site_zone_id,
        "zone_name": zone_name,
        "camera_inventory_id": row.camera_inventory_id,
        "camera_id": row.camera_id,
        "camera_name": camera_name,
        "source_id": row.source_id,
        "job_id": row.job_id,
        "track_id": row.track_id,
        "local_track_label": row.local_track_label,
        "event_id": row.event_id,
        "first_seen_at": row.first_seen_at.isoformat() if row.first_seen_at else None,
        "last_seen_at": row.last_seen_at.isoformat() if row.last_seen_at else None,
        "best_frame_pts_seconds": row.best_frame_pts_seconds,
        "timestamp_quality": row.timestamp_quality,
        "frames_evaluated": row.frames_evaluated,
        "frames_with_plate": row.frames_with_plate,
        "plate_masked": not can_read_full_plate,
        "effective_plate": _p(effective_plate),
        "raw_ocr_text": _p(row.raw_ocr_text),
        "normalized_plate": _p(row.normalized_plate),
        "verified_plate": _p(row.verified_plate),
        "plate_format_class": row.plate_format_class,
        "plate_format_label": PLATE_FORMAT_LABELS.get(row.plate_format_class, row.plate_format_class),
        "plate_country": row.plate_country,
        "plate_format_valid": row.plate_format_valid,
        "plate_format_warnings": list(row.plate_format_warnings_json or []),
        "plate_confidence": row.plate_confidence,
        "plate_detector_confidence": row.plate_detector_confidence,
        "plate_candidates": candidates_out,
        "plate_bbox": row.plate_bbox_json,
        "vehicle_bbox": row.vehicle_bbox_json,
        "plate_detector_model": row.plate_detector_model,
        "plate_ocr_model": row.plate_ocr_model,
        "effective_color": effective_color,
        "vehicle_color": row.vehicle_color,
        "verified_color": row.verified_color,
        "vehicle_color_confidence": row.vehicle_color_confidence,
        "effective_type": effective_type,
        "vehicle_type": row.vehicle_type,
        "verified_type": row.verified_type,
        "vehicle_type_confidence": row.vehicle_type_confidence,
        "vehicle_detector_class": row.vehicle_detector_class,
        "vehicle_attributes_model": row.vehicle_attributes_model,
        "effective_make": effective_make,
        "vehicle_make": row.vehicle_make,
        "verified_make": row.verified_make,
        "vehicle_make_confidence": row.vehicle_make_confidence,
        "effective_model": effective_model,
        "vehicle_model": row.vehicle_model,
        "verified_model": row.verified_model,
        "vehicle_model_confidence": row.vehicle_model_confidence,
        "vehicle_dino_type": row.vehicle_dino_type,
        "make_model_experimental": row.make_model_experimental,
        "vehicle_make_model_name": row.vehicle_make_model_name,
        "vehicle_crop_evidence_id": row.vehicle_crop_evidence_id if can_read_full_plate else None,
        "plate_crop_evidence_id": row.plate_crop_evidence_id if can_read_full_plate else None,
        "vehicle_crop_redacted": bool(row.vehicle_crop_evidence_id) and not can_read_full_plate,
        "plate_crop_redacted": bool(row.plate_crop_evidence_id) and not can_read_full_plate,
        "full_frame_evidence_id": row.full_frame_evidence_id,
        "watchlist_entry_id": row.watchlist_entry_id,
        "watchlist_category": row.watchlist_category,
        "watchlist_label": row.watchlist_label,
        "provenance_status": row.provenance_status,
        "review_status": row.review_status,
        "reviewed_by_id": row.reviewed_by_id,
        "reviewed_by_name": reviewer_name,
        "reviewed_at": row.reviewed_at.isoformat() if row.reviewed_at else None,
        "review_notes": row.review_notes,
        "inference_latency_ms": dict(row.inference_latency_json or {}),
        "expires_at": row.expires_at.isoformat() if row.expires_at else None,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "privacy_notice": VEHICLE_PRIVACY_DISCLAIMER,
    }


def _resolve_context_maps(db: Session, rows: list[VehicleSighting]) -> dict[str, dict[str, str]]:
    site_ids = {r.site_id for r in rows if r.site_id}
    area_ids = {r.area_id for r in rows if r.area_id}
    zone_ids = {r.site_zone_id for r in rows if r.site_zone_id}
    cam_inv_ids = {r.camera_inventory_id for r in rows if r.camera_inventory_id}
    cam_ids = {r.camera_id for r in rows if r.camera_id}
    user_ids = {r.reviewed_by_id for r in rows if r.reviewed_by_id}

    sites = {s.id: s.name for s in db.scalars(select(Site).where(Site.id.in_(site_ids))).all()} if site_ids else {}
    areas = {a.id: a.name for a in db.scalars(select(SiteArea).where(SiteArea.id.in_(area_ids))).all()} if area_ids else {}
    zones = {z.id: z.name for z in db.scalars(select(SiteZone).where(SiteZone.id.in_(zone_ids))).all()} if zone_ids else {}
    cam_invs = (
        {c.id: c.name for c in db.scalars(select(CameraInventory).where(CameraInventory.id.in_(cam_inv_ids))).all()}
        if cam_inv_ids
        else {}
    )
    cams = {c.id: c.name for c in db.scalars(select(Camera).where(Camera.id.in_(cam_ids))).all()} if cam_ids else {}
    users = {u.id: u.name for u in db.scalars(select(User).where(User.id.in_(user_ids))).all()} if user_ids else {}

    return {
        "sites": sites,
        "areas": areas,
        "zones": zones,
        "cam_invs": cam_invs,
        "cams": cams,
        "users": users,
    }


def _build_search_conditions(req: VehicleSightingSearchRequest, user: User) -> list[Any]:
    conds: list[Any] = []
    vis = _private_job_cond(user)
    if vis is not None:
        conds.append(vis)

    if req.plate_query:
        if not has_permission(user, "vehicles.read_full"):
            raise PermissionError(
                "Searching by license plate number requires Operator or Administrator permission."
            )
        compact_q = clean_plate_compact(req.plate_query)
        if compact_q:
            from app.core.sql_safety import LIKE_ESCAPE_CHAR, like_contains

            like = like_contains(compact_q)
            conds.append(
                or_(
                    VehicleSighting.plate_compact.ilike(like, escape=LIKE_ESCAPE_CHAR),
                    VehicleSighting.verified_plate_compact.ilike(like, escape=LIKE_ESCAPE_CHAR),
                )
            )
    if req.plate_format_class:
        conds.append(VehicleSighting.plate_format_class == req.plate_format_class.upper())
    if req.vehicle_color:
        col = req.vehicle_color.lower()
        conds.append(
            or_(
                func.lower(VehicleSighting.vehicle_color) == col,
                func.lower(VehicleSighting.verified_color) == col,
            )
        )
    if req.vehicle_type:
        vt = req.vehicle_type.lower()
        conds.append(
            or_(
                func.lower(VehicleSighting.vehicle_type) == vt,
                func.lower(VehicleSighting.verified_type) == vt,
                func.lower(VehicleSighting.vehicle_detector_class) == vt,
            )
        )
    if req.vehicle_make:
        from app.core.sql_safety import LIKE_ESCAPE_CHAR, like_contains

        mk = like_contains(req.vehicle_make.lower())
        conds.append(
            or_(
                func.lower(VehicleSighting.vehicle_make).like(mk, escape=LIKE_ESCAPE_CHAR),
                func.lower(VehicleSighting.verified_make).like(mk, escape=LIKE_ESCAPE_CHAR),
            )
        )
    if req.vehicle_model:
        from app.core.sql_safety import LIKE_ESCAPE_CHAR, like_contains

        md = like_contains(req.vehicle_model.lower())
        conds.append(
            or_(
                func.lower(VehicleSighting.vehicle_model).like(md, escape=LIKE_ESCAPE_CHAR),
                func.lower(VehicleSighting.verified_model).like(md, escape=LIKE_ESCAPE_CHAR),
            )
        )
    if req.review_status:
        conds.append(VehicleSighting.review_status == req.review_status.upper())
    if req.watchlist_category:
        conds.append(VehicleSighting.watchlist_category == req.watchlist_category.upper())
    if req.watchlist_only:
        conds.append(VehicleSighting.watchlist_entry_id.is_not(None))
    if req.site_id:
        conds.append(VehicleSighting.site_id == req.site_id)
    if req.area_id:
        conds.append(VehicleSighting.area_id == req.area_id)
    if req.zone_id:
        conds.append(VehicleSighting.site_zone_id == req.zone_id)
    if req.camera_id:
        conds.append(
            or_(
                VehicleSighting.camera_inventory_id == req.camera_id,
                VehicleSighting.camera_id == req.camera_id,
            )
        )
    if req.job_id:
        conds.append(VehicleSighting.job_id == req.job_id)
    if req.track_id:
        conds.append(VehicleSighting.track_id == req.track_id)

    from_utc = _to_utc(req.from_time, req.timezone_name)
    to_utc = _to_utc(req.to_time, req.timezone_name)
    if from_utc is not None:
        conds.append(VehicleSighting.first_seen_at >= from_utc)
    if to_utc is not None:
        conds.append(VehicleSighting.first_seen_at <= to_utc)

    return conds


def search_vehicle_sightings(
    db: Session,
    req: VehicleSightingSearchRequest,
    user: User,
) -> dict[str, Any]:
    from app.core.tenancy import assert_site_access

    if req.site_id:
        assert_site_access(db, user, req.site_id)
    can_full = has_permission(user, "vehicles.read_full")
    conds = _build_search_conditions(req, user)

    total = int(db.scalar(select(func.count(VehicleSighting.id)).where(*conds)) or 0)
    rows = db.scalars(
        select(VehicleSighting)
        .where(*conds)
        .order_by(VehicleSighting.first_seen_at.desc(), VehicleSighting.id.desc())
        .limit(req.limit)
        .offset(req.offset)
    ).all()

    ctx = _resolve_context_maps(db, rows)
    items = [
        serialize_vehicle_sighting(
            r,
            can_read_full_plate=can_full,
            site_name=ctx["sites"].get(r.site_id or ""),
            area_name=ctx["areas"].get(r.area_id or ""),
            zone_name=ctx["zones"].get(r.site_zone_id or ""),
            camera_name=ctx["cam_invs"].get(r.camera_inventory_id or "") or ctx["cams"].get(r.camera_id or ""),
            reviewer_name=ctx["users"].get(r.reviewed_by_id or ""),
        )
        for r in rows
    ]

    # PRV-005: Always audit ANPR/vehicle sighting queries (including unfiltered & date/site queries).
    record_audit(
        db,
        user,
        action="vehicles.sightings.search",
        entity_type="vehicle_sighting",
        entity_id="search",
        details={
            "has_plate_query": bool(req.plate_query),
            "plate_query_length": len(req.plate_query) if req.plate_query else 0,
            "vehicle_color": req.vehicle_color,
            "vehicle_type": req.vehicle_type,
            "vehicle_make": req.vehicle_make,
            "site_id": req.site_id,
            "watchlist_only": bool(req.watchlist_only),
            "plate_masked": not can_full,
            "total_matches": total,
        },
    )
    db.commit()

    return {
        "total": total,
        "limit": req.limit,
        "offset": req.offset,
        "plate_masked": not can_full,
        "privacy_notice": VEHICLE_PRIVACY_DISCLAIMER,
        "experimental_notice": EXPERIMENTAL_MAKE_MODEL_NOTICE,
        "items": items,
    }


def get_vehicle_sighting_detail(
    db: Session,
    sighting_id: str,
    user: User,
) -> dict[str, Any]:
    row = db.get(VehicleSighting, sighting_id)
    if row is None:
        raise LookupError("Vehicle sighting not found.")
    assert_vehicle_sighting_visible(db, row, user)

    can_full = has_permission(user, "vehicles.read_full")
    ctx = _resolve_context_maps(db, [row])
    record_audit(
        db,
        user,
        action="vehicles.sightings.read",
        entity_type="vehicle_sighting",
        entity_id=row.id,
        details={
            "plate_masked": not can_full,
            "site_id": row.site_id,
            "has_plate": bool(row.normalized_plate or row.raw_ocr_text or row.verified_plate),
        },
    )
    db.commit()
    base = serialize_vehicle_sighting(
        row,
        can_read_full_plate=can_full,
        site_name=ctx["sites"].get(row.site_id or ""),
        area_name=ctx["areas"].get(row.area_id or ""),
        zone_name=ctx["zones"].get(row.site_zone_id or ""),
        camera_name=ctx["cam_invs"].get(row.camera_inventory_id or "") or ctx["cams"].get(row.camera_id or ""),
        reviewer_name=ctx["users"].get(row.reviewed_by_id or ""),
    )

    obs_rows = db.scalars(
        select(VehicleSightingObservation)
        .where(VehicleSightingObservation.sighting_id == row.id)
        .order_by(VehicleSightingObservation.frame_pts_seconds.asc(), VehicleSightingObservation.id.asc())
    ).all()

    rev_rows = db.scalars(
        select(VehicleSightingReview)
        .where(VehicleSightingReview.sighting_id == row.id)
        .order_by(VehicleSightingReview.created_at.desc())
    ).all()
    actor_ids = {rv.actor_id for rv in rev_rows if rv.actor_id}
    actors = {u.id: u.name for u in db.scalars(select(User).where(User.id.in_(actor_ids))).all()} if actor_ids else {}

    def _mask_review_payload(payload: dict[str, Any]) -> dict[str, Any]:
        if can_full:
            return dict(payload)
        copy = dict(payload)
        if copy.get("verified_plate"):
            copy["verified_plate"] = mask_plate_for_viewer(copy["verified_plate"])
        return copy

    base["observations"] = [
        {
            "id": o.id,
            "frame_index": o.frame_index,
            "frame_pts_seconds": o.frame_pts_seconds,
            "observed_at": o.observed_at.isoformat() if o.observed_at else None,
            "raw_ocr_text": o.raw_ocr_text if can_full else mask_plate_for_viewer(o.raw_ocr_text),
            "normalized_plate": o.normalized_plate if can_full else mask_plate_for_viewer(o.normalized_plate),
            "plate_confidence": o.plate_confidence,
            "plate_detector_confidence": o.plate_detector_confidence,
            "sharpness_score": o.sharpness_score,
            "plate_bbox": o.plate_bbox_json,
            "vehicle_bbox": o.vehicle_bbox_json,
            "attributes": o.attributes_json,
        }
        for o in obs_rows
    ]
    base["reviews"] = [
        {
            "id": rv.id,
            "action": rv.action,
            "actor_id": rv.actor_id,
            "actor_name": actors.get(rv.actor_id or ""),
            "before": _mask_review_payload(rv.before_json or {}),
            "after": _mask_review_payload(rv.after_json or {}),
            "notes": rv.notes,
            "created_at": rv.created_at.isoformat() if rv.created_at else None,
        }
        for rv in rev_rows
    ]
    base["experimental_notice"] = EXPERIMENTAL_MAKE_MODEL_NOTICE
    return base


def review_vehicle_sighting(
    db: Session,
    sighting_id: str,
    req: VehicleSightingReviewRequest,
    user: User,
) -> dict[str, Any]:
    row = db.get(VehicleSighting, sighting_id)
    if row is None:
        raise LookupError("Vehicle sighting not found.")
    assert_vehicle_sighting_visible(db, row, user)

    before = {
        "provenance_status": row.provenance_status,
        "review_status": row.review_status,
        "verified_plate": row.verified_plate,
        "verified_color": row.verified_color,
        "verified_type": row.verified_type,
        "verified_make": row.verified_make,
        "verified_model": row.verified_model,
    }

    now = _utcnow()
    if req.action == "CONFIRM":
        row.provenance_status = "HUMAN_VERIFIED"
        row.review_status = "CONFIRMED"
        if not row.verified_plate and row.normalized_plate:
            row.verified_plate = row.normalized_plate
            row.verified_plate_compact = row.plate_compact
    elif req.action == "CORRECT":
        row.provenance_status = "HUMAN_VERIFIED"
        row.review_status = "CORRECTED"
        if req.verified_plate is not None:
            v = validate_and_classify_plate(req.verified_plate)
            row.verified_plate = v.normalized_plate or req.verified_plate.strip().upper()
            row.verified_plate_compact = v.plate_compact or clean_plate_compact(req.verified_plate)
        if req.verified_color is not None:
            row.verified_color = req.verified_color.strip().lower() or None
        if req.verified_type is not None:
            row.verified_type = req.verified_type.strip().lower() or None
        if req.verified_make is not None:
            row.verified_make = req.verified_make.strip() or None
        if req.verified_model is not None:
            row.verified_model = req.verified_model.strip() or None
    elif req.action == "REJECT":
        row.provenance_status = "HUMAN_REJECTED"
        row.review_status = "REJECTED"
    elif req.action == "MARK_UNCERTAIN":
        row.provenance_status = "UNCERTAIN"
        row.review_status = "UNCERTAIN"

    if req.notes is not None:
        row.review_notes = req.notes.strip() or None
    row.reviewed_by_id = user.id
    row.reviewed_at = now
    row.updated_at = now

    after = {
        "provenance_status": row.provenance_status,
        "review_status": row.review_status,
        "verified_plate": row.verified_plate,
        "verified_color": row.verified_color,
        "verified_type": row.verified_type,
        "verified_make": row.verified_make,
        "verified_model": row.verified_model,
    }

    db.add(
        VehicleSightingReview(
            sighting_id=row.id,
            actor_id=user.id,
            action=req.action,
            before_json=before,
            after_json=after,
            notes=req.notes.strip() if req.notes else None,
            created_at=now,
        )
    )
    record_audit(
        db,
        user,
        action="vehicles.sightings.review",
        entity_type="vehicle_sighting",
        entity_id=row.id,
        details={"review_action": req.action, "review_status": row.review_status},
    )
    db.commit()
    return get_vehicle_sighting_detail(db, row.id, user)


def export_vehicle_sightings_csv(
    db: Session,
    req: VehicleSightingSearchRequest,
    user: User,
) -> str:
    conds = _build_search_conditions(req, user)
    rows = db.scalars(
        select(VehicleSighting)
        .where(*conds)
        .order_by(VehicleSighting.first_seen_at.desc(), VehicleSighting.id.desc())
        .limit(MAX_VEHICLE_CSV_ROWS)
    ).all()
    ctx = _resolve_context_maps(db, rows)

    from app.core.csv_safety import sanitize_csv_row

    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(
        sanitize_csv_row(
            [
                "sighting_id",
                "first_seen_at",
                "last_seen_at",
                "site",
                "camera",
                "effective_plate",
                "raw_ocr_text",
                "plate_format_class",
                "plate_country",
                "plate_confidence",
                "vehicle_color",
                "vehicle_type",
                "experimental_make",
                "experimental_model",
                "provenance_status",
                "review_status",
                "watchlist_category",
                "watchlist_label",
                "frames_evaluated",
                "frames_with_plate",
            ]
        )
    )
    for r in rows:
        item = serialize_vehicle_sighting(
            r,
            can_read_full_plate=True,
            site_name=ctx["sites"].get(r.site_id or ""),
            camera_name=ctx["cam_invs"].get(r.camera_inventory_id or "") or ctx["cams"].get(r.camera_id or ""),
        )
        writer.writerow(
            sanitize_csv_row(
                [
                    item["id"],
                    item["first_seen_at"] or "",
                    item["last_seen_at"] or "",
                    item["site_name"] or "",
                    item["camera_name"] or "",
                    item["effective_plate"] or "",
                    item["raw_ocr_text"] or "",
                    item["plate_format_class"],
                    item["plate_country"] or "",
                    f"{item['plate_confidence']:.4f}" if item["plate_confidence"] is not None else "",
                    item["effective_color"] or "",
                    item["effective_type"] or "",
                    item["effective_make"] or "",
                    item["effective_model"] or "",
                    item["provenance_status"],
                    item["review_status"],
                    item["watchlist_category"] or "",
                    item["watchlist_label"] or "",
                    item["frames_evaluated"],
                    item["frames_with_plate"],
                ]
            )
        )

    record_audit(
        db,
        user,
        action="vehicles.sightings.export",
        entity_type="vehicle_sighting",
        entity_id="csv_export",
        details={"exported_rows": len(rows)},
    )
    db.commit()
    return buf.getvalue()


# ---------------------------------------------------------------------------
# Watchlist CRUD
# ---------------------------------------------------------------------------


def serialize_watchlist_entry(
    entry: PlateWatchlistEntry,
    *,
    can_read_full_plate: bool,
    site_name: str | None = None,
) -> dict[str, Any]:
    return {
        "id": entry.id,
        "plate_display": entry.plate_display if can_read_full_plate else mask_plate_for_viewer(entry.plate_display),
        "plate_compact": entry.plate_compact if can_read_full_plate else mask_plate_for_viewer(entry.plate_compact),
        "plate_masked": not can_read_full_plate,
        "category": entry.category,
        "label": entry.label,
        "notes": entry.notes,
        "site_id": entry.site_id,
        "site_name": site_name,
        "enabled": entry.enabled,
        "created_at": entry.created_at.isoformat() if entry.created_at else None,
        "updated_at": entry.updated_at.isoformat() if entry.updated_at else None,
    }


def list_watchlist_entries(db: Session, user: User) -> list[dict[str, Any]]:
    from app.core.tenancy import site_scope_sql_condition

    can_full = has_permission(user, "vehicles.read_full")
    stmt = select(PlateWatchlistEntry).order_by(PlateWatchlistEntry.updated_at.desc())
    site_cond = site_scope_sql_condition(PlateWatchlistEntry.site_id, user, allow_null=True)
    if site_cond is not None:
        stmt = stmt.where(site_cond)
    rows = db.scalars(stmt).all()
    site_ids = {r.site_id for r in rows if r.site_id}
    sites = {s.id: s.name for s in db.scalars(select(Site).where(Site.id.in_(site_ids))).all()} if site_ids else {}
    record_audit(
        db,
        user,
        action="vehicles.watchlist.read",
        entity_type="plate_watchlist",
        entity_id="list",
        details={"returned_count": len(rows), "plate_masked": not can_full},
    )
    db.commit()
    return [
        serialize_watchlist_entry(r, can_read_full_plate=can_full, site_name=sites.get(r.site_id or ""))
        for r in rows
    ]


def create_watchlist_entry(
    db: Session,
    req: PlateWatchlistCreateRequest,
    user: User,
) -> dict[str, Any]:
    from app.core.tenancy import assert_site_access

    pv = validate_and_classify_plate(req.plate)
    compact = pv.plate_compact or clean_plate_compact(req.plate)
    if len(compact) < 2:
        raise ValueError("Plate number must contain at least 2 alphanumeric characters.")
    if req.site_id:
        assert_site_access(db, user, req.site_id)
        if db.get(Site, req.site_id) is None:
            raise LookupError("Referenced site not found.")

    now = _utcnow()
    entry = PlateWatchlistEntry(
        plate_compact=compact,
        plate_display=pv.normalized_plate or req.plate.strip().upper(),
        category=req.category,
        label=req.label.strip(),
        notes=req.notes.strip() if req.notes else None,
        site_id=req.site_id,
        enabled=req.enabled,
        created_by_id=user.id,
        created_at=now,
        updated_at=now,
    )
    db.add(entry)
    db.flush()
    record_audit(
        db,
        user,
        action="vehicles.watchlist.create",
        entity_type="plate_watchlist_entry",
        entity_id=entry.id,
        details={"category": entry.category, "label": entry.label, "site_id": entry.site_id},
    )
    db.commit()
    site = db.get(Site, entry.site_id) if entry.site_id else None
    return serialize_watchlist_entry(entry, can_read_full_plate=True, site_name=site.name if site else None)


def update_watchlist_entry(
    db: Session,
    entry_id: str,
    req: PlateWatchlistUpdateRequest,
    user: User,
) -> dict[str, Any]:
    from app.core.tenancy import assert_site_access

    entry = db.get(PlateWatchlistEntry, entry_id)
    if entry is None:
        raise LookupError("Watchlist entry not found.")
    assert_site_access(db, user, entry.site_id)
    if req.site_id:
        assert_site_access(db, user, req.site_id)
    if req.plate is not None:
        pv = validate_and_classify_plate(req.plate)
        compact = pv.plate_compact or clean_plate_compact(req.plate)
        if len(compact) < 2:
            raise ValueError("Plate number must contain at least 2 alphanumeric characters.")
        entry.plate_compact = compact
        entry.plate_display = pv.normalized_plate or req.plate.strip().upper()
    if req.category is not None:
        entry.category = req.category
    if req.label is not None:
        entry.label = req.label.strip()
    if req.notes is not None:
        entry.notes = req.notes.strip() or None
    if req.site_id is not None:
        if req.site_id == "":
            entry.site_id = None
        else:
            if db.get(Site, req.site_id) is None:
                raise LookupError("Referenced site not found.")
            entry.site_id = req.site_id
    if req.enabled is not None:
        entry.enabled = req.enabled
    entry.updated_at = _utcnow()
    record_audit(
        db,
        user,
        action="vehicles.watchlist.update",
        entity_type="plate_watchlist_entry",
        entity_id=entry.id,
        details={"category": entry.category, "enabled": entry.enabled},
    )
    db.commit()
    site = db.get(Site, entry.site_id) if entry.site_id else None
    return serialize_watchlist_entry(entry, can_read_full_plate=True, site_name=site.name if site else None)


def delete_watchlist_entry(db: Session, entry_id: str, user: User) -> dict[str, Any]:
    from app.core.tenancy import assert_site_access

    entry = db.get(PlateWatchlistEntry, entry_id)
    if entry is None:
        raise LookupError("Watchlist entry not found.")
    assert_site_access(db, user, entry.site_id)
    record_audit(
        db,
        user,
        action="vehicles.watchlist.delete",
        entity_type="plate_watchlist_entry",
        entity_id=entry.id,
        details={"category": entry.category, "label": entry.label},
    )
    db.delete(entry)
    db.commit()
    return {"id": entry_id, "deleted": True}


def get_vehicle_intelligence_meta(db: Session, user: User) -> dict[str, Any]:
    retention_days = resolve_vehicle_retention_days(db)
    worker_status = vehicle_intelligence_session.status()
    if str(user.role or "").lower() != "admin":
        # SEC-012: Strip server filesystem paths & raw internal errors for non-admin callers.
        worker_status = {
            "worker_running": bool(worker_status.get("worker_running")),
            "worker_python_found": bool(worker_status.get("worker_python_found")),
            "config": worker_status.get("config") or {},
            "active_provider": worker_status.get("active_provider"),
            "stages": worker_status.get("stages") or {},
        }
    vehicledino_allowed = is_vehicledino_allowed()
    return {
        "schema_version": "vimas.f11.vehicle_intelligence.v1",
        "validation_status": UNVALIDATED_PROTOTYPE_STATUS,
        "certified_for_life_safety": False,
        "human_verification_mandatory": True,
        "anpr_provenance_notice": ANPR_PROVENANCE_NOTICE,
        "vehicledino_enabled_by_policy": vehicledino_allowed,
        "vehicledino_disabled_notice": None if vehicledino_allowed else VEHICLEDINO_DISABLED_NOTICE,
        "privacy_notice": VEHICLE_PRIVACY_DISCLAIMER,
        "experimental_notice": EXPERIMENTAL_MAKE_MODEL_NOTICE,
        "retention_days": retention_days,
        "ocr_models": list(OCR_MODELS),
        "plate_format_classes": PLATE_FORMAT_LABELS,
        "vehicle_colors": list(OPENVINO_COLORS),
        "vehicle_types": list(OPENVINO_TYPES),
        "watchlist_categories": list(WATCHLIST_CATEGORIES),
        "review_actions": list(REVIEW_ACTIONS),
        "permissions": {
            "can_read_full_plate": has_permission(user, "vehicles.read_full"),
            "can_review": has_permission(user, "vehicles.review"),
            "can_export": has_permission(user, "vehicles.export"),
            "can_manage_watchlist": has_permission(user, "vehicles.watchlist.manage"),
            "can_manage_models": has_permission(user, "models.manage"),
        },
        "worker": worker_status,
    }
