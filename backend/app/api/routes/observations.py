"""F02 — Canonical observation, track, candidate-event, evidence, review, and export APIs."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path, PurePosixPath
import re
from typing import Any, Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.api.dependencies import current_user
from app.core.http_safety import build_content_disposition
from app.core.permissions import require_admin, require_permission
from app.core.sql_safety import LIKE_ESCAPE_CHAR, like_contains
from app.services.auth_sessions import authenticate_media_request
from app.database.models import (
    Detection,
    Event,
    EvidenceAsset,
    MediaSource,
    ModelSnapshot,
    ObjectTrack,
    ReviewRecord,
    User,
    VideoAnalysisJob,
)
from app.database.session import get_db
from app.services.observations.authorization import (
    assert_detection_visible,
    assert_event_visible,
    assert_evidence_asset_visible,
    assert_job_visible,
    assert_review_target_visible,
    assert_source_visible,
    assert_track_visible,
    visible_evidence_condition,
    visible_review_condition,
    visible_source_condition,
)
from app.services.vehicles.privacy import asset_contains_plate_pii, can_read_full_plate
from app.services.observations.exporter import (
    F02_EXPORT_SCHEMA_ID,
    F02_EXPORT_SCHEMA_VERSION,
    build_f02_json_export,
    iter_f02_jsonl_export,
    validate_f02_export_package,
)
from app.services.observations.service import (
    EffectiveReviewStatus,
    EventOrigin,
    EvidenceType,
    InvalidLifecycleTransitionError,
    ProvenanceStatus,
    ReviewAction,
    ReviewTargetType,
    SourceType,
    append_human_review,
    backfill_unindexed_completed_jobs,
    create_or_update_candidate_event,
    ensure_utc,
    get_detection_detail,
    get_event_detail_enriched,
    get_track_detail,
    ingest_detection_batch,
    query_detections,
    query_events_enriched,
    query_tracks,
    register_evidence_asset,
    resolve_managed_file,
    resolve_or_create_media_source,
    resolve_or_create_model_snapshot,
    serialize_evidence_asset,
    serialize_media_source,
    serialize_model_snapshot,
    serialize_review_record,
)
from app.services.observations.timestamps import TimestampQuality

router = APIRouter(prefix="/api/observations", tags=["observations"])


# ---------------------------------------------------------------------------
# Ownership & Visibility Helpers
# ---------------------------------------------------------------------------


def _accessible_job_ids_subquery(user: User):
    return select(VideoAnalysisJob.id).where(VideoAnalysisJob.user_id == str(user.id))


def _assert_job_visible(db: Session, job_id: str | None, user: User) -> None:
    try:
        assert_job_visible(db, job_id, user)
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc


def _assert_source_visible(db: Session, source: MediaSource | str | None, user: User) -> None:
    try:
        assert_source_visible(db, source, user)
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc


def _assert_event_visible(db: Session, event: Event | str | None, user: User) -> None:
    try:
        assert_event_visible(db, event, user)
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc


def _assert_detection_visible(db: Session, det: Detection | str | None, user: User) -> None:
    try:
        assert_detection_visible(db, det, user)
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc


def _assert_track_visible(db: Session, tr: ObjectTrack | str | None, user: User) -> None:
    try:
        assert_track_visible(db, tr, user)
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc


def _assert_evidence_asset_visible(db: Session, asset: EvidenceAsset, user: User) -> None:
    try:
        assert_evidence_asset_visible(db, asset, user)
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc


def _resolve_media_auth_user(
    request: Request,
    evidence_id: str,
    ticket: str,
    db: Session,
) -> User:
    return authenticate_media_request(
        request,
        db,
        resource_type="evidence_asset",
        resource_id=evidence_id,
        ticket=ticket,
    )


# ---------------------------------------------------------------------------
# Strict Request Schemas
# ---------------------------------------------------------------------------


class StrictBody(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SourceRegisterInput(StrictBody):
    source_type: SourceType = SourceType.UPLOADED_VIDEO
    display_name: str = Field(min_length=1, max_length=255)
    storage_domain: Literal["storage", "phase5f_dataset", "live_camera"] | None = None
    original_key: str | None = Field(default=None, max_length=1024)
    processing_domain: Literal["storage", "phase5f_dataset"] | None = None
    processing_key: str | None = Field(default=None, max_length=1024)
    original_sha256: str | None = Field(default=None, min_length=64, max_length=64)
    file_size_bytes: int | None = Field(default=None, ge=0)
    mime_type: str | None = Field(default=None, max_length=80)
    container_format: str | None = Field(default=None, max_length=48)
    video_codec: str | None = Field(default=None, max_length=48)
    duration_seconds: float | None = Field(default=None, ge=0.0)
    nominal_fps: float | None = Field(default=None, gt=0.0, le=240.0)
    declared_frame_count: int | None = Field(default=None, ge=0)
    decoded_frame_count: int | None = Field(default=None, ge=0)
    width: int | None = Field(default=None, gt=0, le=16384)
    height: int | None = Field(default=None, gt=0, le=16384)
    time_base_num: int | None = Field(default=None, gt=0)
    time_base_den: int | None = Field(default=None, gt=0)
    start_pts: int | None = None
    start_time_s: float | None = None
    timestamp_quality: TimestampQuality = TimestampQuality.UNKNOWN
    recording_started_at: datetime | None = None
    source_timezone: str | None = Field(default=None, max_length=80)
    dataset_clip_id: str | None = Field(default=None, max_length=160)
    dataset_source_name: str | None = Field(default=None, max_length=120)
    source_recording_id: str | None = Field(default=None, max_length=160)
    source_group_id: str | None = Field(default=None, max_length=160)
    site_id: str | None = None
    area_id: str | None = None
    site_zone_id: str | None = None
    camera_inventory_id: str | None = None
    camera_id: str | None = None


class ModelSnapshotInput(StrictBody):
    model_id: str | None = None
    model_name: str = Field(min_length=1, max_length=120)
    model_role: Literal["general", "fire_smoke"] = "general"
    model_format: Literal["pt", "onnx"] = "pt"
    confidence_threshold: float = Field(default=0.35, ge=0.0, le=1.0)
    iou_threshold: float = Field(default=0.45, ge=0.0, le=1.0)
    input_size: int = Field(default=640, ge=64, le=4096)
    sampling_fps: float | None = Field(default=None, ge=0.0, le=240.0)
    model_sha256: str | None = Field(default=None, min_length=64, max_length=64)
    model_version: str | None = Field(default=None, max_length=80)
    class_map: dict[str, str] | None = None


class DetectionBatchInput(StrictBody):
    source_id: str
    job_id: str | None = None
    track_scope: str | None = Field(default=None, max_length=160)
    tracker_type: str = Field(default="multi_object_video_tracker", max_length=48)
    replace_unreviewed_for_job: bool = False
    model_snapshot: ModelSnapshotInput
    detections: list[dict[str, Any]] = Field(min_length=1, max_length=5000)


class CandidateEventCreateInput(StrictBody):
    title: str = Field(min_length=1, max_length=200)
    event_type: str = Field(default="manual_annotation", min_length=1, max_length=64)
    origin: EventOrigin = EventOrigin.MANUAL_HUMAN
    status: str = Field(default="proposed", max_length=24)
    severity: Literal["informational", "attention", "high", "critical"] = "informational"
    object_class: str | None = Field(default=None, max_length=100)
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    explanation: str = Field(default="", max_length=4000)
    source_id: str | None = None
    job_id: str | None = None
    site_id: str | None = None
    area_id: str | None = None
    site_zone_id: str | None = None
    camera_inventory_id: str | None = None
    camera_id: str | None = None
    runtime_zone_id: str | None = None
    model_id: str | None = None
    model_snapshot_id: str | None = None
    start_timestamp_s: float | None = Field(default=None, ge=0.0)
    end_timestamp_s: float | None = Field(default=None, ge=0.0)
    start_pts: int | None = None
    end_pts: int | None = None
    time_base_num: int | None = Field(default=None, gt=0)
    time_base_den: int | None = Field(default=None, gt=0)
    start_frame_index: int | None = Field(default=None, ge=0)
    end_frame_index: int | None = Field(default=None, ge=0)
    timestamp_quality: TimestampQuality = TimestampQuality.UNKNOWN
    occurred_at: datetime | None = None
    ended_at: datetime | None = None
    detection_ids: list[str] = Field(default_factory=list, max_length=1000)
    track_ids: list[str] = Field(default_factory=list, max_length=200)
    idempotency_key: str | None = Field(default=None, max_length=180)
    notes: str | None = Field(default=None, max_length=2000)


class EvidenceCreateInput(StrictBody):
    asset_type: EvidenceType
    storage_domain: Literal["storage", "phase5f_dataset"]
    storage_key: str = Field(min_length=1, max_length=1024)
    display_name: str | None = Field(default=None, max_length=255)
    mime_type: str | None = Field(default=None, max_length=80)
    sha256: str | None = Field(default=None, min_length=64, max_length=64)
    is_original: bool = False
    parent_asset_id: str | None = None
    source_id: str | None = None
    job_id: str | None = None
    event_id: str | None = None
    detection_id: str | None = None
    start_timestamp_s: float | None = Field(default=None, ge=0.0)
    end_timestamp_s: float | None = Field(default=None, ge=0.0)
    frame_index: int | None = Field(default=None, ge=0)
    provenance: str = Field(default="human_reviewer", max_length=32)
    idempotency_key: str | None = Field(default=None, max_length=180)


class ReviewCreateInput(StrictBody):
    target_type: ReviewTargetType
    target_id: str = Field(min_length=1, max_length=36)
    action: ReviewAction
    new_state: dict[str, Any] = Field(default_factory=dict)
    notes: str | None = Field(default=None, max_length=4000)


# ---------------------------------------------------------------------------
# Metadata & Backfill Endpoints
# ---------------------------------------------------------------------------


@router.get("/meta")
def get_f02_observations_meta(_: User = Depends(current_user)) -> dict[str, Any]:
    return {
        "schema_id": F02_EXPORT_SCHEMA_ID,
        "schema_version": F02_EXPORT_SCHEMA_VERSION,
        "source_types": [e.value for e in SourceType],
        "evidence_types": [e.value for e in EvidenceType],
        "event_origins": [e.value for e in EventOrigin],
        "provenance_statuses": [e.value for e in ProvenanceStatus],
        "effective_review_statuses": [e.value for e in EffectiveReviewStatus],
        "review_target_types": [e.value for e in ReviewTargetType],
        "review_actions": [e.value for e in ReviewAction],
        "timestamp_qualities": [e.value for e in TimestampQuality],
        "canonical_event_lifecycle": [
            "proposed",
            "acknowledged",
            "reviewed",
            "confirmed",
            "rejected",
            "closed",
            "archived",
        ],
    }


@router.post("/backfill")
def trigger_f02_backfill(
    limit: int = Query(default=100, ge=1, le=500),
    db: Session = Depends(get_db),
    _: User = Depends(require_permission("analysis.manage")),
) -> dict[str, Any]:
    return backfill_unindexed_completed_jobs(db, limit=limit)


# ---------------------------------------------------------------------------
# Sources Endpoints
# ---------------------------------------------------------------------------


@router.get("/sources")
def list_sources(
    source_type: str | None = None,
    site_id: str | None = None,
    area_id: str | None = None,
    zone_id: str | None = None,
    camera_id: str | None = None,
    search: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    conds = []
    vis_src = visible_source_condition(user)
    if vis_src is not None:
        conds.append(vis_src)
    if source_type:
        conds.append(MediaSource.source_type == source_type.strip().upper())
    if site_id:
        conds.append(MediaSource.site_id == site_id)
    if area_id:
        conds.append(MediaSource.area_id == area_id)
    if zone_id:
        conds.append(MediaSource.site_zone_id == zone_id)
    if camera_id:
        conds.append(
            or_(MediaSource.camera_id == camera_id, MediaSource.camera_inventory_id == camera_id)
        )
    if search:
        conds.append(
            MediaSource.display_name.ilike(like_contains(search.strip()), escape=LIKE_ESCAPE_CHAR)
        )

    total = int(db.scalar(select(func.count()).select_from(MediaSource).where(*conds)) or 0)
    rows = list(
        db.scalars(
            select(MediaSource)
            .where(*conds)
            .order_by(MediaSource.created_at.desc())
            .offset(offset)
            .limit(limit)
        ).all()
    )
    return {
        "items": [serialize_media_source(s) for s in rows],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


@router.get("/sources/{source_id}")
def get_source(
    source_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    src = db.get(MediaSource, source_id)
    if src is None:
        raise HTTPException(404, "MediaSource not found.")
    _assert_source_visible(db, src, user)
    return serialize_media_source(src)


@router.post("/sources", status_code=201)
def create_source(
    body: SourceRegisterInput,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("analysis.manage")),
) -> dict[str, Any]:
    try:
        src = resolve_or_create_media_source(
            db,
            source_type=body.source_type.value,
            display_name=body.display_name,
            storage_domain=body.storage_domain,
            original_key=body.original_key,
            processing_domain=body.processing_domain,
            processing_key=body.processing_key,
            original_sha256=body.original_sha256,
            file_size_bytes=body.file_size_bytes,
            mime_type=body.mime_type,
            container_format=body.container_format,
            video_codec=body.video_codec,
            duration_seconds=body.duration_seconds,
            nominal_fps=body.nominal_fps,
            declared_frame_count=body.declared_frame_count,
            decoded_frame_count=body.decoded_frame_count,
            width=body.width,
            height=body.height,
            time_base_num=body.time_base_num,
            time_base_den=body.time_base_den,
            start_pts=body.start_pts,
            start_time_s=body.start_time_s,
            timestamp_quality=body.timestamp_quality.value,
            recording_started_at=body.recording_started_at,
            source_timezone=body.source_timezone,
            dataset_clip_id=body.dataset_clip_id,
            dataset_source_name=body.dataset_source_name,
            source_recording_id=body.source_recording_id,
            source_group_id=body.source_group_id,
            site_id=body.site_id,
            area_id=body.area_id,
            site_zone_id=body.site_zone_id,
            camera_inventory_id=body.camera_inventory_id,
            camera_id=body.camera_id,
            created_by_id=str(user.id),
        )
        db.commit()
        db.refresh(src)
        return serialize_media_source(src)
    except LookupError as exc:
        db.rollback()
        raise HTTPException(404, str(exc)) from exc
    except PermissionError as exc:
        db.rollback()
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        db.rollback()
        raise HTTPException(400, str(exc)) from exc


# ---------------------------------------------------------------------------
# Detections Endpoints
# ---------------------------------------------------------------------------


@router.get("/detections")
def list_detections(
    source_id: str | None = None,
    job_id: str | None = None,
    camera_id: str | None = None,
    site_id: str | None = None,
    area_id: str | None = None,
    zone_id: str | None = None,
    class_name: str | None = None,
    class_id: int | None = None,
    model_id: str | None = None,
    model_role: str | None = None,
    min_confidence: float | None = Query(default=None, ge=0.0, le=1.0),
    max_confidence: float | None = Query(default=None, ge=0.0, le=1.0),
    from_time: datetime | None = None,
    to_time: datetime | None = None,
    min_timestamp_s: float | None = Query(default=None, ge=0.0),
    max_timestamp_s: float | None = Query(default=None, ge=0.0),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    _assert_job_visible(db, job_id, user)
    if source_id:
        _assert_source_visible(db, source_id, user)
    try:
        return query_detections(
            db,
            source_id=source_id,
            job_id=job_id,
            camera_id=camera_id,
            site_id=site_id,
            area_id=area_id,
            zone_id=zone_id,
            class_name=class_name,
            class_id=class_id,
            model_id=model_id,
            model_role=model_role,
            min_confidence=min_confidence,
            max_confidence=max_confidence,
            from_time=from_time,
            to_time=to_time,
            min_timestamp_s=min_timestamp_s,
            max_timestamp_s=max_timestamp_s,
            limit=limit,
            offset=offset,
            viewer_user=user,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("/detections/{detection_id}")
def read_detection(
    detection_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    det = db.get(Detection, detection_id)
    if det is None:
        raise HTTPException(404, "Detection not found.")
    _assert_detection_visible(db, det, user)
    try:
        return get_detection_detail(db, detection_id)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.post("/detections/batch", status_code=201)
def create_detection_batch(
    body: DetectionBatchInput,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("analysis.manage")),
) -> dict[str, Any]:
    src = db.get(MediaSource, body.source_id)
    if src is None:
        raise HTTPException(404, f"MediaSource {body.source_id!r} not found.")
    _assert_source_visible(db, src, user)
    if body.job_id:
        job = db.get(VideoAnalysisJob, body.job_id)
        if job is None:
            raise HTTPException(404, f"Analysis job {body.job_id!r} not found.")
        _assert_job_visible(db, body.job_id, user)

    try:
        snap = resolve_or_create_model_snapshot(
            db,
            model_id=body.model_snapshot.model_id,
            model_name=body.model_snapshot.model_name,
            model_role=body.model_snapshot.model_role,
            model_format=body.model_snapshot.model_format,
            confidence_threshold=body.model_snapshot.confidence_threshold,
            iou_threshold=body.model_snapshot.iou_threshold,
            input_size=body.model_snapshot.input_size,
            sampling_fps=body.model_snapshot.sampling_fps,
            model_sha256=body.model_snapshot.model_sha256,
            model_version=body.model_snapshot.model_version,
            class_map=body.model_snapshot.class_map,
        )
        outcome = ingest_detection_batch(
            db,
            source=src,
            detections=body.detections,
            default_snapshot=snap,
            job_id=body.job_id,
            track_scope=body.track_scope,
            tracker_type=body.tracker_type,
            replace_unreviewed_for_job=body.replace_unreviewed_for_job,
        )
        db.commit()
        return {
            "source_id": src.id,
            "job_id": body.job_id,
            "model_snapshot": serialize_model_snapshot(snap),
            "inserted_count": outcome["inserted_count"],
            "deduplicated_count": outcome["deduplicated_count"],
            "tracks_count": len(outcome["tracks"]),
            "detection_ids": [d.id for d in outcome["detections"]],
        }
    except LookupError as exc:
        db.rollback()
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        db.rollback()
        raise HTTPException(400, str(exc)) from exc


# ---------------------------------------------------------------------------
# Tracks Endpoints
# ---------------------------------------------------------------------------


@router.get("/tracks")
def list_tracks(
    source_id: str | None = None,
    job_id: str | None = None,
    camera_id: str | None = None,
    site_id: str | None = None,
    zone_id: str | None = None,
    class_name: str | None = None,
    model_role: str | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    _assert_job_visible(db, job_id, user)
    if source_id:
        _assert_source_visible(db, source_id, user)
    return query_tracks(
        db,
        source_id=source_id,
        job_id=job_id,
        camera_id=camera_id,
        site_id=site_id,
        zone_id=zone_id,
        class_name=class_name,
        model_role=model_role,
        limit=limit,
        offset=offset,
        viewer_user=user,
    )


@router.get("/tracks/{track_id}")
def read_track(
    track_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    tr = db.get(ObjectTrack, track_id)
    if tr is None:
        raise HTTPException(404, "Track not found.")
    _assert_track_visible(db, tr, user)
    try:
        return get_track_detail(db, track_id)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc


# ---------------------------------------------------------------------------
# Candidate Events Endpoints
# ---------------------------------------------------------------------------


@router.get("/events")
def list_canonical_events(
    search: str | None = None,
    camera_id: str | None = None,
    site_id: str | None = None,
    area_id: str | None = None,
    zone_id: str | None = None,
    source_id: str | None = None,
    job_id: str | None = None,
    model_id: str | None = None,
    event_type: str | None = None,
    object_class: str | None = None,
    origin: str | None = None,
    severity: str | None = None,
    status: str | None = None,
    review_status: str | None = None,
    provenance_status: str | None = None,
    from_date: datetime | None = None,
    to_date: datetime | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    _assert_job_visible(db, job_id, user)
    if source_id:
        _assert_source_visible(db, source_id, user)
    try:
        return query_events_enriched(
            db,
            search=search,
            camera_id=camera_id,
            site_id=site_id,
            area_id=area_id,
            zone_id=zone_id,
            source_id=source_id,
            job_id=job_id,
            model_id=model_id,
            event_type=event_type,
            object_class=object_class,
            origin=origin,
            severity=severity,
            status=status,
            review_status=review_status,
            provenance_status=provenance_status,
            from_date=from_date,
            to_date=to_date,
            limit=limit,
            offset=offset,
            viewer_user=user,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("/events/{event_id}")
def read_canonical_event(
    event_id: str,
    detections_limit: int = Query(default=50, ge=1, le=500),
    detections_offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    ev = db.get(Event, event_id)
    if ev is None:
        raise HTTPException(404, "Event not found.")
    _assert_event_visible(db, ev, user)
    try:
        return get_event_detail_enriched(
            db,
            event_id,
            detections_limit=detections_limit,
            detections_offset=detections_offset,
            viewer_user=user,
        )
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.post("/events", status_code=201)
def create_canonical_event(
    body: CandidateEventCreateInput,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("events.update")),
) -> dict[str, Any]:
    src = db.get(MediaSource, body.source_id) if body.source_id else None
    if body.source_id and src is None:
        raise HTTPException(404, f"MediaSource {body.source_id!r} not found.")
    if src is not None:
        _assert_source_visible(db, src, user)
    if body.job_id:
        job = db.get(VideoAnalysisJob, body.job_id)
        if job is None:
            raise HTTPException(404, f"Analysis job {body.job_id!r} not found.")
        _assert_job_visible(db, body.job_id, user)

    dets: list[Detection] = []
    if body.detection_ids:
        dets = list(
            db.scalars(select(Detection).where(Detection.id.in_(body.detection_ids))).all()
        )
        if len(dets) != len(set(body.detection_ids)):
            raise HTTPException(404, "One or more detection_ids were not found.")
        for d in dets:
            _assert_detection_visible(db, d, user)

    tracks: list[ObjectTrack] = []
    if body.track_ids:
        tracks = list(
            db.scalars(select(ObjectTrack).where(ObjectTrack.id.in_(body.track_ids))).all()
        )
        if len(tracks) != len(set(body.track_ids)):
            raise HTTPException(404, "One or more track_ids were not found.")
        for t in tracks:
            _assert_track_visible(db, t, user)

    try:
        ev = create_or_update_candidate_event(
            db,
            title=body.title,
            event_type=body.event_type,
            origin=body.origin.value,
            status=body.status,
            severity=body.severity,
            object_class=body.object_class,
            confidence=body.confidence,
            explanation=body.explanation,
            source=src,
            job_id=body.job_id,
            site_id=body.site_id,
            area_id=body.area_id,
            site_zone_id=body.site_zone_id,
            camera_inventory_id=body.camera_inventory_id,
            camera_id=body.camera_id,
            runtime_zone_id=body.runtime_zone_id,
            model_id=body.model_id,
            model_snapshot_id=body.model_snapshot_id,
            start_timestamp_s=body.start_timestamp_s,
            end_timestamp_s=body.end_timestamp_s,
            start_pts=body.start_pts,
            end_pts=body.end_pts,
            time_base_num=body.time_base_num,
            time_base_den=body.time_base_den,
            start_frame_index=body.start_frame_index,
            end_frame_index=body.end_frame_index,
            timestamp_quality=body.timestamp_quality.value,
            occurred_at=body.occurred_at,
            ended_at=body.ended_at,
            detections=dets,
            tracks=tracks,
            idempotency_key=body.idempotency_key,
            created_by_id=str(user.id) if body.origin == EventOrigin.MANUAL_HUMAN else None,
        )
        if body.origin == EventOrigin.MANUAL_HUMAN:
            append_human_review(
                db,
                reviewer=user,
                target_type=ReviewTargetType.EVENT.value,
                target_id=ev.id,
                action=ReviewAction.MANUAL_ANNOTATION.value,
                new_state={
                    "title": ev.title,
                    "object_class": ev.object_class,
                    "start_timestamp_s": ev.start_timestamp_s,
                    "end_timestamp_s": ev.end_timestamp_s,
                },
                notes=body.notes or "Manual operator event annotation created.",
            )
        db.commit()
        return get_event_detail_enriched(db, ev.id, viewer_user=user)
    except LookupError as exc:
        db.rollback()
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        db.rollback()
        raise HTTPException(400, str(exc)) from exc


# ---------------------------------------------------------------------------
# Evidence Assets & Protected Media Serving Endpoints
# ---------------------------------------------------------------------------


@router.get("/evidence")
def list_evidence_assets(
    source_id: str | None = None,
    job_id: str | None = None,
    event_id: str | None = None,
    detection_id: str | None = None,
    asset_type: str | None = None,
    is_original: bool | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    _assert_job_visible(db, job_id, user)
    if source_id:
        _assert_source_visible(db, source_id, user)
    if event_id:
        _assert_event_visible(db, event_id, user)
    if detection_id:
        _assert_detection_visible(db, detection_id, user)
    conds = []
    vis_evd = visible_evidence_condition(user)
    if vis_evd is not None:
        conds.append(vis_evd)
    if not can_read_full_plate(user):
        # PRV-001: viewers lacking vehicles.read_full cannot list plate/vehicle crop PII assets
        conds.append(EvidenceAsset.contains_plate_pii.is_(False))
        conds.append(EvidenceAsset.provenance != "vehicle_intelligence")
        conds.append(~EvidenceAsset.storage_key.like("evidence/vehicles/%"))
    if source_id:
        conds.append(EvidenceAsset.source_id == source_id)
    if job_id:
        conds.append(EvidenceAsset.job_id == job_id)
    if event_id:
        conds.append(EvidenceAsset.event_id == event_id)
    if detection_id:
        conds.append(EvidenceAsset.detection_id == detection_id)
    if asset_type:
        conds.append(EvidenceAsset.asset_type == asset_type.strip().upper())
    if is_original is not None:
        conds.append(EvidenceAsset.is_original.is_(is_original))

    total = int(db.scalar(select(func.count()).select_from(EvidenceAsset).where(*conds)) or 0)
    rows = list(
        db.scalars(
            select(EvidenceAsset)
            .where(*conds)
            .order_by(EvidenceAsset.is_original.desc(), EvidenceAsset.created_at.desc())
            .offset(offset)
            .limit(limit)
        ).all()
    )
    return {
        "items": [serialize_evidence_asset(a) for a in rows],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


@router.post("/evidence", status_code=201)
def create_evidence_reference(
    body: EvidenceCreateInput,
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
) -> dict[str, Any]:
    """Admin-only managed evidence registration with strict allowlist & parent-ownership binding."""
    effective_job_id = body.job_id
    if body.job_id:
        if db.get(VideoAnalysisJob, body.job_id) is None:
            raise HTTPException(404, "Referenced analysis job not found.")
    if body.source_id and db.get(MediaSource, body.source_id) is None:
        raise HTTPException(404, "Referenced media source not found.")
    if body.event_id:
        ev = db.get(Event, body.event_id)
        if ev is None:
            raise HTTPException(404, "Referenced event not found.")
        if effective_job_id is None and ev.job_id:
            effective_job_id = str(ev.job_id)
    if body.detection_id:
        det = db.get(Detection, body.detection_id)
        if det is None:
            raise HTTPException(404, "Referenced detection not found.")
        if effective_job_id is None and det.job_id:
            effective_job_id = str(det.job_id)
    if body.parent_asset_id:
        parent = db.get(EvidenceAsset, body.parent_asset_id)
        if parent is None:
            raise HTTPException(404, "Referenced parent evidence asset not found.")
        if effective_job_id is None and parent.job_id:
            effective_job_id = str(parent.job_id)

    try:
        resolved = resolve_managed_file(body.storage_domain, body.storage_key)
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc

    if not resolved.is_file():
        raise HTTPException(404, "Target managed evidence file does not exist on disk.")

    try:
        asset = register_evidence_asset(
            db,
            asset_type=body.asset_type.value,
            storage_domain=body.storage_domain,
            storage_key=body.storage_key,
            display_name=body.display_name,
            mime_type=body.mime_type,
            sha256=body.sha256,
            is_original=body.is_original,
            parent_asset_id=body.parent_asset_id,
            source_id=body.source_id,
            job_id=effective_job_id,
            event_id=body.event_id,
            detection_id=body.detection_id,
            start_timestamp_s=body.start_timestamp_s,
            end_timestamp_s=body.end_timestamp_s,
            frame_index=body.frame_index,
            provenance=body.provenance,
            idempotency_key=body.idempotency_key,
            created_by_id=str(user.id),
        )
        db.commit()
        db.refresh(asset)
        return serialize_evidence_asset(asset)
    except PermissionError as exc:
        db.rollback()
        raise HTTPException(403, str(exc)) from exc
    except ValueError as exc:
        db.rollback()
        raise HTTPException(400, str(exc)) from exc


@router.get("/evidence/{evidence_id}/content")
def serve_evidence_asset_content(
    evidence_id: str,
    request: Request,
    ticket: str = Query(default=""),
    download: bool = Query(default=False),
    db: Session = Depends(get_db),
):
    """Serve an EvidenceAsset through authorized managed-root containment (never raw path access)."""
    user = _resolve_media_auth_user(request, evidence_id, ticket, db)
    asset = db.get(EvidenceAsset, evidence_id)
    if asset is None:
        raise HTTPException(404, "Evidence asset not found.")
    _assert_evidence_asset_visible(db, asset, user)
    if asset_contains_plate_pii(asset) and not can_read_full_plate(user):
        raise HTTPException(
            403,
            "Access to license-plate / vehicle crop evidence requires vehicles.read_full permission.",
        )

    try:
        resolved = resolve_managed_file(asset.storage_domain, asset.storage_key)
    except (PermissionError, ValueError) as exc:
        raise HTTPException(403, str(exc)) from exc

    if not resolved.is_file():
        raise HTTPException(404, "Evidence media file is currently unavailable on disk.")

    from app.services.observations.integrity import (
        EvidenceTamperError,
        build_integrity_headers,
        verify_evidence_asset_integrity,
    )

    try:
        verified_sha = verify_evidence_asset_integrity(
            db,
            asset,
            resolved,
            actor=user,
            verify_always=bool(download),
        )
    except EvidenceTamperError as exc:
        raise HTTPException(
            409,
            "Evidence integrity verification failed: on-disk SHA-256 mismatch detected and logged.",
        ) from exc
    except FileNotFoundError as exc:
        raise HTTPException(404, "Evidence media file is currently unavailable on disk.") from exc

    # PRV-005: Audit sensitive evidence media access & plate/vehicle crop downloads.
    from app.services.site_registry import record_audit

    record_audit(
        db,
        user,
        action="evidence.content.read",
        entity_type="evidence_asset",
        entity_id=asset.id,
        details={
            "download": bool(download),
            "asset_type": asset.asset_type,
            "contains_plate_pii": bool(asset_contains_plate_pii(asset)),
            "sha256": verified_sha,
            "integrity_status": asset.integrity_status,
        },
    )
    db.commit()

    disposition = "attachment" if download else "inline"
    headers = {
        "Content-Disposition": build_content_disposition(
            disposition, asset.display_name or resolved.name, fallback="evidence"
        ),
        "Cache-Control": "private, no-store",
        **build_integrity_headers(asset, sha256=verified_sha),
    }
    return FileResponse(
        path=resolved,
        media_type=asset.mime_type or "application/octet-stream",
        headers=headers,
    )


# ---------------------------------------------------------------------------
# Append-Only Human Reviews Endpoints
# ---------------------------------------------------------------------------


@router.get("/reviews")
def list_reviews(
    target_type: str | None = None,
    target_id: str | None = None,
    event_id: str | None = None,
    detection_id: str | None = None,
    track_id: str | None = None,
    job_id: str | None = None,
    source_id: str | None = None,
    action: str | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    _assert_job_visible(db, job_id, user)
    if source_id:
        _assert_source_visible(db, source_id, user)
    if event_id:
        _assert_event_visible(db, event_id, user)
    if detection_id:
        _assert_detection_visible(db, detection_id, user)
    if track_id:
        _assert_track_visible(db, track_id, user)
    conds = []
    vis_rev = visible_review_condition(user)
    if vis_rev is not None:
        conds.append(vis_rev)
    if target_type:
        conds.append(ReviewRecord.target_type == target_type.strip().upper())
    if target_id:
        conds.append(ReviewRecord.target_id == target_id)
    if event_id:
        conds.append(ReviewRecord.event_id == event_id)
    if detection_id:
        conds.append(ReviewRecord.detection_id == detection_id)
    if track_id:
        conds.append(ReviewRecord.track_id == track_id)
    if job_id:
        conds.append(ReviewRecord.job_id == job_id)
    if source_id:
        conds.append(ReviewRecord.source_id == source_id)
    if action:
        conds.append(ReviewRecord.action == action.strip().upper())

    total = int(db.scalar(select(func.count()).select_from(ReviewRecord).where(*conds)) or 0)
    rows = list(
        db.scalars(
            select(ReviewRecord)
            .where(*conds)
            .order_by(ReviewRecord.created_at.desc())
            .offset(offset)
            .limit(limit)
        ).all()
    )
    user_ids = {r.reviewer_id for r in rows if r.reviewer_id}
    users = (
        {u.id: u for u in db.scalars(select(User).where(User.id.in_(user_ids))).all()}
        if user_ids
        else {}
    )
    return {
        "items": [
            serialize_review_record(r, reviewer_user=users.get(r.reviewer_id or ""))
            for r in rows
        ],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


@router.post("/reviews", status_code=201)
def create_review(
    body: ReviewCreateInput,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("events.update")),
) -> dict[str, Any]:
    try:
        assert_review_target_visible(db, body.target_type.value, body.target_id, user)
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    try:
        rev = append_human_review(
            db,
            reviewer=user,
            target_type=body.target_type.value,
            target_id=body.target_id,
            action=body.action.value,
            new_state=body.new_state,
            notes=body.notes,
        )
        _assert_job_visible(db, rev.job_id, user)
        if rev.source_id:
            _assert_source_visible(db, rev.source_id, user)
        db.commit()
        db.refresh(rev)
        return serialize_review_record(rev, reviewer_user=user)
    except HTTPException:
        db.rollback()
        raise
    except LookupError as exc:
        db.rollback()
        raise HTTPException(404, str(exc)) from exc
    except InvalidLifecycleTransitionError as exc:
        db.rollback()
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        db.rollback()
        raise HTTPException(400, str(exc)) from exc


# ---------------------------------------------------------------------------
# Versioned F02 JSON & JSONL Exports
# ---------------------------------------------------------------------------


@router.get("/export")
def export_f02_observations(
    format: Literal["json", "jsonl"] = Query(default="json"),
    job_id: str | None = None,
    event_id: str | None = None,
    source_id: str | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
):
    """Export versioned F02 observations package as JSON or streaming JSONL."""
    _assert_job_visible(db, job_id, user)
    if source_id:
        src = db.get(MediaSource, source_id)
        if src is None:
            raise HTTPException(404, f"MediaSource {source_id!r} not found.")
        _assert_source_visible(db, src, user)
    if event_id:
        ev = db.get(Event, event_id)
        if ev is None:
            raise HTTPException(404, f"Event {event_id!r} not found.")
        _assert_event_visible(db, ev, user)

    scope_tag = job_id or event_id or source_id or "scope"
    short_tag = str(scope_tag)[:12]

    try:
        if format == "jsonl":
            gen = iter_f02_jsonl_export(
                db,
                job_id=job_id,
                event_id=event_id,
                source_id=source_id,
                exported_by=user,
            )
            filename = f"vimas-f02-{short_tag}.jsonl"
            return StreamingResponse(
                gen,
                media_type="application/x-ndjson",
                headers={
                    "Content-Disposition": build_content_disposition(
                        "attachment", filename, fallback="vimas-f02.jsonl"
                    ),
                    "Cache-Control": "private, no-store",
                },
            )

        pkg = build_f02_json_export(
            db,
            job_id=job_id,
            event_id=event_id,
            source_id=source_id,
            exported_by=user,
        )
        validation = validate_f02_export_package(pkg)
        if not validation["valid"]:
            raise HTTPException(
                500,
                f"Export schema validation failed: {'; '.join(validation['errors'][:3])}",
            )
        filename = f"vimas-f02-{short_tag}.json"
        return JSONResponse(
            content=pkg,
            headers={
                "Content-Disposition": build_content_disposition(
                    "attachment", filename, fallback="vimas-f02.json"
                ),
                "Cache-Control": "private, no-store",
            },
        )
    except PermissionError as exc:
        raise HTTPException(403, str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
