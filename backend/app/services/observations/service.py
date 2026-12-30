"""F02 — Canonical domain services for sources, model snapshots, detections, tracks,
candidate events, evidence assets, append-only human reviews, and filtered queries.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from enum import StrEnum
import hashlib
import json
import logging
import math
import mimetypes
from pathlib import Path, PurePosixPath
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.database.models import (
    AuditLog,
    Camera,
    CameraInventory,
    Detection,
    Event,
    EventDetection,
    EventTrack,
    EvidenceAsset,
    MediaSource,
    ModelConfig,
    ModelSnapshot,
    ObjectTrack,
    ReviewRecord,
    Site,
    SiteArea,
    SiteZone,
    TrackObservation,
    User,
    VideoAnalysisJob,
    Zone,
)
from app.services.observations.authorization import (
    VISIBILITY_PRIVATE_JOB,
    VISIBILITY_SHARED_SITE,
    resolve_job_ownership,
    visible_detection_condition,
    visible_event_condition,
    visible_track_condition,
)
from app.services.observations.timestamps import (
    TimestampQuality,
    align_original_and_derivative_timelines,
    extract_stream_pts_timeline,
    is_timestamp_uncertain,
)

logger = logging.getLogger(__name__)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def ensure_utc(dt: datetime | str | None) -> datetime:
    if dt is None:
        return utcnow()
    if isinstance(dt, str):
        parsed = datetime.fromisoformat(dt.replace("Z", "+00:00"))
        return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=timezone.utc)
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


# ---------------------------------------------------------------------------
# Enumerations & Lifecycle Vocabulary
# ---------------------------------------------------------------------------


class SourceType(StrEnum):
    UPLOADED_VIDEO = "UPLOADED_VIDEO"
    DATASET_VIDEO = "DATASET_VIDEO"
    LIVE_CAMERA = "LIVE_CAMERA"
    MANAGED_RECORDING = "MANAGED_RECORDING"
    NVR_RECORDING = "NVR_RECORDING"


class EvidenceType(StrEnum):
    ORIGINAL_VIDEO = "ORIGINAL_VIDEO"
    NORMALIZED_PROCESSING_VIDEO = "NORMALIZED_PROCESSING_VIDEO"
    ANALYZED_VIDEO = "ANALYZED_VIDEO"
    SOURCE_PREVIEW_VIDEO = "SOURCE_PREVIEW_VIDEO"
    SNAPSHOT_IMAGE = "SNAPSHOT_IMAGE"
    EXTRACTED_FRAME = "EXTRACTED_FRAME"
    EVENT_CLIP = "EVENT_CLIP"
    THUMBNAIL = "THUMBNAIL"
    ANALYSIS_JSON_EXPORT = "ANALYSIS_JSON_EXPORT"
    ANALYSIS_JSONL_EXPORT = "ANALYSIS_JSONL_EXPORT"


class EventOrigin(StrEnum):
    RULE_ENGINE = "rule_engine"
    MODEL_PROPOSED = "model_proposed"
    MANUAL_HUMAN = "manual_human"
    IMPORTED = "imported"


class ProvenanceStatus(StrEnum):
    MODEL_PROPOSED = "MODEL_PROPOSED"
    HUMAN_VERIFIED = "HUMAN_VERIFIED"
    HUMAN_REJECTED = "HUMAN_REJECTED"
    UNCERTAIN = "UNCERTAIN"


class EffectiveReviewStatus(StrEnum):
    UNREVIEWED = "UNREVIEWED"
    CONFIRMED = "CONFIRMED"
    REJECTED = "REJECTED"
    CORRECTED = "CORRECTED"
    UNCERTAIN = "UNCERTAIN"
    MANUAL = "MANUAL"


class ReviewTargetType(StrEnum):
    EVENT = "EVENT"
    DETECTION = "DETECTION"
    TRACK = "TRACK"
    JOB = "JOB"
    SOURCE = "SOURCE"


class ReviewAction(StrEnum):
    CONFIRM = "CONFIRM"
    REJECT = "REJECT"
    CORRECT_CLASS = "CORRECT_CLASS"
    ADJUST_TIME_RANGE = "ADJUST_TIME_RANGE"
    MARK_UNCERTAIN = "MARK_UNCERTAIN"
    ACKNOWLEDGE = "ACKNOWLEDGE"
    CLOSE = "CLOSE"
    MANUAL_ANNOTATION = "MANUAL_ANNOTATION"
    ADD_NOTE = "ADD_NOTE"


# Canonical F02 lifecycle states + backward-compatible legacy aliases (`new`, `resolved`, `archived`).
CANONICAL_EVENT_STATUS_MAP: dict[str, str] = {
    "new": "proposed",
    "proposed": "proposed",
    "acknowledged": "acknowledged",
    "reviewed": "reviewed",
    "confirmed": "confirmed",
    "rejected": "rejected",
    "resolved": "closed",
    "closed": "closed",
    "archived": "archived",
}

ALLOWED_EVENT_STATUSES = frozenset(CANONICAL_EVENT_STATUS_MAP.keys())

# Permitted transitions across canonical states (legacy aliases map through CANONICAL_EVENT_STATUS_MAP).
ALLOWED_CANONICAL_TRANSITIONS: dict[str, frozenset[str]] = {
    "proposed": frozenset(
        {"proposed", "acknowledged", "reviewed", "confirmed", "rejected", "closed", "archived"}
    ),
    "acknowledged": frozenset(
        {"acknowledged", "reviewed", "confirmed", "rejected", "closed", "archived"}
    ),
    "reviewed": frozenset(
        {"reviewed", "confirmed", "rejected", "closed", "archived"}
    ),
    "confirmed": frozenset({"confirmed", "reviewed", "closed", "archived"}),
    "rejected": frozenset({"rejected", "reviewed", "closed", "archived"}),
    "closed": frozenset({"closed", "reviewed", "archived"}),
    "archived": frozenset({"archived"}),
}


class InvalidLifecycleTransitionError(ValueError):
    """Raised when an event lifecycle state transition violates domain rules."""


def canonical_event_lifecycle(status: str | None) -> str:
    norm = (status or "proposed").strip().lower()
    return CANONICAL_EVENT_STATUS_MAP.get(norm, norm)


def validate_event_status_transition(current_status: str | None, next_status: str) -> str:
    """Validate ``next_status`` and ensure ``current_status -> next_status`` is permitted."""
    cleaned = (next_status or "").strip().lower()
    if cleaned not in ALLOWED_EVENT_STATUSES:
        raise ValueError(
            f"Unsupported event status {next_status!r}. "
            f"Allowed: {sorted(ALLOWED_EVENT_STATUSES)}"
        )
    cur_canon = canonical_event_lifecycle(current_status)
    nxt_canon = CANONICAL_EVENT_STATUS_MAP[cleaned]
    allowed = ALLOWED_CANONICAL_TRANSITIONS.get(cur_canon)
    if allowed is not None and nxt_canon not in allowed:
        raise InvalidLifecycleTransitionError(
            f"Cannot transition event from {current_status!r} ({cur_canon}) to {next_status!r} ({nxt_canon})."
        )
    return cleaned


# ---------------------------------------------------------------------------
# Managed Storage Domain, Sub-Root Allowlist & Symlink/Traversal Protection
# ---------------------------------------------------------------------------

ALLOWED_STORAGE_TOP_DIRS: frozenset[str] = frozenset(
    {"uploads", "snapshots", "recordings", "evidence", "analysis"}
)
BLOCKED_STORAGE_EXTENSIONS: frozenset[str] = frozenset(
    {".log", ".lock", ".env", ".pid", ".sqlite", ".sqlite3", ".db", ".key", ".pem"}
)


def _domain_roots() -> dict[str, Path]:
    return {
        "storage": Path(settings.storage_dir).expanduser().resolve(),
        "phase5f_dataset": Path(settings.phase5f_dataset_dir).expanduser().resolve(),
    }


def _assert_no_symlinks_in_relative_path(root: Path, parts: tuple[str, ...]) -> Path:
    current = root
    for part in parts:
        current = current / part
        if current.is_symlink():
            raise PermissionError("Symbolic links are not permitted in VIMAS managed storage.")
    return current


def classify_managed_file(path: Path | str) -> tuple[str, str]:
    """Map an existing/managed file path to ``(storage_domain, relative_posix_key)``.

    Refuses any path outside approved media subdirectories of ``settings.storage_dir``
    and ``settings.phase5f_dataset_dir``, as well as symlinks and sensitive non-media files.
    """
    raw_path = Path(path).expanduser()
    if raw_path.is_symlink():
        raise PermissionError("Symbolic links are not permitted in VIMAS managed storage.")
    resolved = raw_path.resolve()
    for domain, root in _domain_roots().items():
        if resolved != root and root in resolved.parents:
            rel = resolved.relative_to(root).as_posix()
            validated = validate_storage_key(domain, rel)
            return domain, validated
    raise PermissionError(
        "Media file is outside approved VIMAS managed storage and dataset directories."
    )


def validate_storage_key(storage_domain: str, storage_key: str) -> str:
    """Validate a relative ``storage_key`` against traversal, symlinks, logs, and non-media paths."""
    if storage_domain == "live_camera":
        key = (storage_key or "").strip()
        if not key or "\x00" in key or ".." in key:
            raise PermissionError("Invalid live camera storage key.")
        return key

    roots = _domain_roots()
    if storage_domain not in roots:
        raise ValueError(f"Unsupported storage_domain: {storage_domain!r}")

    raw = (storage_key or "").strip()
    if not raw or "\x00" in raw or raw.startswith(("/", "\\")) or ":" in raw.split("/")[0]:
        raise PermissionError("Invalid or absolute media storage key.")

    normalized = raw.replace("\\", "/")
    parts = PurePosixPath(normalized).parts
    if not parts or any(part in {".", "..", ""} or part.startswith(".") for part in parts):
        raise PermissionError("Path traversal or hidden path segments are not permitted in storage keys.")

    if storage_domain == "storage":
        if len(parts) < 2 or parts[0] not in ALLOWED_STORAGE_TOP_DIRS:
            raise PermissionError(
                "Storage key must reside within an approved VIMAS media directory "
                "(uploads, snapshots, recordings, evidence, or analysis)."
            )

    suffix = PurePosixPath(parts[-1]).suffix.lower()
    if suffix in BLOCKED_STORAGE_EXTENSIONS:
        raise PermissionError(f"Files with extension {suffix!r} are not permitted as managed media assets.")

    root = roots[storage_domain]
    joined = _assert_no_symlinks_in_relative_path(root, parts)
    candidate = joined.resolve()
    if candidate == root or root not in candidate.parents:
        raise PermissionError("Resolved media key escapes approved VIMAS storage root.")
    return PurePosixPath(*parts).as_posix()


def resolve_managed_file(storage_domain: str, storage_key: str) -> Path:
    """Safely resolve ``(storage_domain, storage_key)`` to a verified Path inside approved roots."""
    clean_key = validate_storage_key(storage_domain, storage_key)
    roots = _domain_roots()
    if storage_domain not in roots:
        raise ValueError(f"Domain {storage_domain!r} does not map to a file on disk.")
    root = roots[storage_domain]
    parts = PurePosixPath(clean_key).parts
    joined = _assert_no_symlinks_in_relative_path(root, parts)
    resolved = joined.resolve()
    if resolved == root or root not in resolved.parents:
        raise PermissionError("Resolved media path escapes approved VIMAS storage root.")
    return resolved


def format_logical_uri(storage_domain: str, storage_key: str) -> str:
    return f"vimas://{storage_domain}/{storage_key}"


# ---------------------------------------------------------------------------
# F01 Site / Area / Zone / Camera Relationship Validation
# ---------------------------------------------------------------------------


def validate_timezone_optional(tz_name: str | None) -> str | None:
    if tz_name is None:
        return None
    cleaned = tz_name.strip()
    if not cleaned:
        return None
    try:
        ZoneInfo(cleaned)
    except Exception as exc:
        raise ValueError(f"Invalid IANA timezone identifier: {cleaned!r}") from exc
    return cleaned


def validate_f01_context(
    db: Session,
    *,
    site_id: str | None = None,
    area_id: str | None = None,
    site_zone_id: str | None = None,
    camera_inventory_id: str | None = None,
    camera_id: str | None = None,
    runtime_zone_id: str | None = None,
) -> dict[str, str | None]:
    """Validate and resolve consistent F01 site/area/zone/camera hierarchy foreign keys.

    Standalone uploads with all ``None`` values return all ``None`` without error.
    Cross-site or cross-area mismatches raise ``ValueError``; missing rows raise ``LookupError``.
    """
    eff_site = site_id.strip() if isinstance(site_id, str) and site_id.strip() else None
    eff_area = area_id.strip() if isinstance(area_id, str) and area_id.strip() else None
    eff_szone = (
        site_zone_id.strip() if isinstance(site_zone_id, str) and site_zone_id.strip() else None
    )
    eff_cinv = (
        camera_inventory_id.strip()
        if isinstance(camera_inventory_id, str) and camera_inventory_id.strip()
        else None
    )
    eff_cam = camera_id.strip() if isinstance(camera_id, str) and camera_id.strip() else None
    eff_rzone = (
        runtime_zone_id.strip()
        if isinstance(runtime_zone_id, str) and runtime_zone_id.strip()
        else None
    )

    if eff_cam is not None:
        cam = db.get(Camera, eff_cam)
        if cam is None:
            raise LookupError(f"Camera {eff_cam!r} was not found.")
        if cam.site_id and eff_site and cam.site_id != eff_site:
            raise ValueError("Camera belongs to a different site_id.")
        if cam.area_id and eff_area and cam.area_id != eff_area:
            raise ValueError("Camera belongs to a different area_id.")
        if cam.site_zone_id and eff_szone and cam.site_zone_id != eff_szone:
            raise ValueError("Camera belongs to a different site_zone_id.")
        if cam.camera_inventory_id and eff_cinv and cam.camera_inventory_id != eff_cinv:
            raise ValueError("Camera is linked to a different camera_inventory_id.")
        eff_site = eff_site or cam.site_id
        eff_area = eff_area or cam.area_id
        eff_szone = eff_szone or cam.site_zone_id
        eff_cinv = eff_cinv or cam.camera_inventory_id

    if eff_cinv is not None:
        cinv = db.get(CameraInventory, eff_cinv)
        if cinv is None:
            raise LookupError(f"CameraInventory {eff_cinv!r} was not found.")
        if eff_site and cinv.site_id != eff_site:
            raise ValueError("camera_inventory_id belongs to a different site_id.")
        if eff_area and cinv.area_id and cinv.area_id != eff_area:
            raise ValueError("camera_inventory_id belongs to a different area_id.")
        if eff_szone and cinv.zone_id and cinv.zone_id != eff_szone:
            raise ValueError("camera_inventory_id belongs to a different site_zone_id.")
        eff_site = eff_site or cinv.site_id
        eff_area = eff_area or cinv.area_id
        eff_szone = eff_szone or cinv.zone_id

    if eff_szone is not None:
        sz = db.get(SiteZone, eff_szone)
        if sz is None:
            raise LookupError(f"SiteZone {eff_szone!r} was not found.")
        if eff_site and sz.site_id != eff_site:
            raise ValueError("site_zone_id belongs to a different site_id.")
        if eff_area and sz.area_id and sz.area_id != eff_area:
            raise ValueError("site_zone_id belongs to a different area_id.")
        eff_site = eff_site or sz.site_id
        eff_area = eff_area or sz.area_id

    if eff_area is not None:
        ar = db.get(SiteArea, eff_area)
        if ar is None:
            raise LookupError(f"SiteArea {eff_area!r} was not found.")
        if eff_site and ar.site_id != eff_site:
            raise ValueError("area_id belongs to a different site_id.")
        eff_site = eff_site or ar.site_id

    if eff_site is not None:
        st = db.get(Site, eff_site)
        if st is None:
            raise LookupError(f"Site {eff_site!r} was not found.")

    if eff_rzone is not None:
        rz = db.get(Zone, eff_rzone)
        if rz is None:
            raise LookupError(f"Zone {eff_rzone!r} was not found.")
        if eff_cam and rz.camera_id != eff_cam:
            raise ValueError("runtime_zone_id belongs to a different camera_id.")

    return {
        "site_id": eff_site,
        "area_id": eff_area,
        "site_zone_id": eff_szone,
        "camera_inventory_id": eff_cinv,
        "camera_id": eff_cam,
        "runtime_zone_id": eff_rzone,
    }


# ---------------------------------------------------------------------------
# Media Source & Model Snapshot Resolution
# ---------------------------------------------------------------------------


def resolve_or_create_media_source(
    db: Session,
    *,
    source_type: str,
    display_name: str,
    original_path: Path | str | None = None,
    processing_path: Path | str | None = None,
    storage_domain: str | None = None,
    original_key: str | None = None,
    processing_domain: str | None = None,
    processing_key: str | None = None,
    original_sha256: str | None = None,
    processing_sha256: str | None = None,
    file_size_bytes: int | None = None,
    mime_type: str | None = None,
    container_format: str | None = None,
    video_codec: str | None = None,
    duration_seconds: float | None = None,
    nominal_fps: float | None = None,
    declared_frame_count: int | None = None,
    decoded_frame_count: int | None = None,
    width: int | None = None,
    height: int | None = None,
    time_base_num: int | None = None,
    time_base_den: int | None = None,
    start_pts: int | None = None,
    start_time_s: float | None = None,
    timestamp_quality: str = TimestampQuality.UNKNOWN.value,
    recording_started_at: datetime | None = None,
    source_timezone: str | None = None,
    dataset_clip_id: str | None = None,
    dataset_source_name: str | None = None,
    source_recording_id: str | None = None,
    source_group_id: str | None = None,
    site_id: str | None = None,
    area_id: str | None = None,
    site_zone_id: str | None = None,
    camera_inventory_id: str | None = None,
    camera_id: str | None = None,
    created_by_id: str | None = None,
    metadata_json: dict[str, Any] | None = None,
) -> MediaSource:
    """Idempotently register or resolve a canonical ``MediaSource`` record."""
    norm_tz = validate_timezone_optional(source_timezone)
    ctx = validate_f01_context(
        db,
        site_id=site_id,
        area_id=area_id,
        site_zone_id=site_zone_id,
        camera_inventory_id=camera_inventory_id,
        camera_id=camera_id,
    )

    if norm_tz is None and ctx["site_id"] is not None:
        site_row = db.get(Site, ctx["site_id"])
        if site_row is not None and site_row.timezone:
            norm_tz = site_row.timezone

    if source_type == SourceType.LIVE_CAMERA.value:
        if not ctx["camera_id"]:
            raise ValueError("LIVE_CAMERA MediaSource requires a valid camera_id.")
        dom = "live_camera"
        orig_k = f"camera:{ctx['camera_id']}"
        proc_dom = None
        proc_k = None
        is_deriv = False
        deriv_rel = None
        fingerprint = f"live_camera:{ctx['camera_id']}"
    else:
        if original_path is not None:
            dom, orig_k = classify_managed_file(Path(original_path))
            orig_file = Path(original_path).expanduser().resolve()
            if file_size_bytes is None and orig_file.is_file():
                file_size_bytes = orig_file.stat().st_size
        elif storage_domain and original_key:
            dom = storage_domain
            orig_k = validate_storage_key(storage_domain, original_key)
        else:
            raise ValueError("File-based MediaSource requires original_path or (storage_domain, original_key).")

        if processing_path is not None:
            proc_dom, proc_k = classify_managed_file(Path(processing_path))
        elif processing_domain and processing_key:
            proc_dom = processing_domain
            proc_k = validate_storage_key(processing_domain, processing_key)
        else:
            proc_dom = dom
            proc_k = orig_k

        is_deriv = bool(proc_dom != dom or proc_k != orig_k)
        deriv_rel = (
            "normalized_processing_derivative"
            if is_deriv
            else "identity"
        )
        raw_fp = f"{dom}:{orig_k}:{original_sha256 or ''}:{ctx['site_id'] or ''}:{ctx['camera_inventory_id'] or ''}"
        fingerprint = hashlib.sha256(raw_fp.encode("utf-8")).hexdigest()

    if mime_type is None and source_type != SourceType.LIVE_CAMERA.value:
        guessed, _ = mimetypes.guess_type(display_name)
        mime_type = guessed or "video/mp4"

    existing = db.scalar(
        select(MediaSource).where(MediaSource.source_fingerprint == fingerprint)
    )
    if existing is not None:
        # Enrich missing technical metadata without mutating immutable source origin
        if original_sha256 and not existing.original_sha256:
            existing.original_sha256 = original_sha256
        if processing_sha256 and not existing.processing_sha256:
            existing.processing_sha256 = processing_sha256
        if file_size_bytes and not existing.file_size_bytes:
            existing.file_size_bytes = int(file_size_bytes)
        if duration_seconds and not existing.duration_seconds:
            existing.duration_seconds = float(duration_seconds)
        if nominal_fps and not existing.nominal_fps:
            existing.nominal_fps = float(nominal_fps)
        if declared_frame_count is not None and existing.declared_frame_count is None:
            existing.declared_frame_count = int(declared_frame_count)
        if decoded_frame_count is not None:
            existing.decoded_frame_count = int(decoded_frame_count)
        if width and not existing.width:
            existing.width = int(width)
        if height and not existing.height:
            existing.height = int(height)
        if video_codec and not existing.video_codec:
            existing.video_codec = video_codec
        if container_format and not existing.container_format:
            existing.container_format = container_format
        if time_base_num and time_base_den:
            existing.time_base_num = int(time_base_num)
            existing.time_base_den = int(time_base_den)
        if start_pts is not None and existing.start_pts is None:
            existing.start_pts = int(start_pts)
        if start_time_s is not None and existing.start_time_s is None:
            existing.start_time_s = float(start_time_s)
        if (
            timestamp_quality
            and timestamp_quality != TimestampQuality.UNKNOWN.value
            and existing.timestamp_quality == TimestampQuality.UNKNOWN.value
        ):
            existing.timestamp_quality = timestamp_quality
        if recording_started_at and existing.recording_started_at is None:
            existing.recording_started_at = ensure_utc(recording_started_at)
        if norm_tz and not existing.source_timezone:
            existing.source_timezone = norm_tz
        for fk_col in ("site_id", "area_id", "site_zone_id", "camera_inventory_id", "camera_id"):
            if ctx[fk_col] and getattr(existing, fk_col) is None:
                setattr(existing, fk_col, ctx[fk_col])
        if metadata_json:
            merged_meta = {**(existing.metadata_json or {}), **metadata_json}
            existing.metadata_json = merged_meta
        db.flush()
        return existing

    safe_display = Path((display_name or "source").replace("\\", "/")).name[:255] or "source"
    row = MediaSource(
        source_fingerprint=fingerprint,
        source_type=source_type,
        display_name=safe_display,
        storage_domain=dom,
        original_key=orig_k,
        processing_domain=proc_dom,
        processing_key=proc_k,
        is_normalized_derivative=is_deriv,
        derivative_relationship=deriv_rel,
        original_sha256=original_sha256,
        processing_sha256=processing_sha256,
        file_size_bytes=int(file_size_bytes) if file_size_bytes is not None else None,
        mime_type=mime_type,
        container_format=container_format,
        video_codec=video_codec,
        duration_seconds=float(duration_seconds) if duration_seconds is not None else None,
        nominal_fps=float(nominal_fps) if nominal_fps is not None else None,
        declared_frame_count=int(declared_frame_count) if declared_frame_count is not None else None,
        decoded_frame_count=int(decoded_frame_count) if decoded_frame_count is not None else None,
        width=int(width) if width is not None else None,
        height=int(height) if height is not None else None,
        time_base_num=int(time_base_num) if time_base_num is not None else None,
        time_base_den=int(time_base_den) if time_base_den is not None else None,
        start_pts=int(start_pts) if start_pts is not None else None,
        start_time_s=float(start_time_s) if start_time_s is not None else None,
        timestamp_quality=timestamp_quality or TimestampQuality.UNKNOWN.value,
        recording_started_at=ensure_utc(recording_started_at) if recording_started_at else None,
        source_timezone=norm_tz,
        dataset_clip_id=dataset_clip_id,
        dataset_source_name=dataset_source_name,
        source_recording_id=source_recording_id,
        source_group_id=source_group_id,
        site_id=ctx["site_id"],
        area_id=ctx["area_id"],
        site_zone_id=ctx["site_zone_id"],
        camera_inventory_id=ctx["camera_inventory_id"],
        camera_id=ctx["camera_id"],
        created_by_id=created_by_id,
        metadata_json=dict(metadata_json or {}),
    )
    db.add(row)
    db.flush()
    return row


def extract_model_class_map(model_row: ModelConfig | None, *, fallback_role: str = "general") -> tuple[dict[str, str], bool]:
    """Extract ``(class_map, explicitly_defined)`` for a registered ``ModelConfig``."""
    if model_row is not None:
        meta = dict(model_row.metadata_json or {})
        raw_cm = meta.get("class_map")
        if isinstance(raw_cm, dict) and raw_cm:
            return {str(k): str(v) for k, v in raw_cm.items()}, True
        if isinstance(model_row.class_names, list) and model_row.class_names:
            return {str(idx): str(name) for idx, name in enumerate(model_row.class_names)}, True
    if fallback_role == "fire_smoke":
        return {"0": "fire", "1": "smoke"}, False
    return {}, False


def resolve_or_create_model_snapshot(
    db: Session,
    *,
    model_id: str | None = None,
    model_name: str,
    model_role: str,
    model_format: str,
    confidence_threshold: float,
    iou_threshold: float,
    input_size: int = 640,
    sampling_fps: float | None = None,
    model_sha256: str | None = None,
    model_version: str | None = None,
    architecture: str | None = None,
    precision: str = "FP32",
    task: str = "object detection",
    class_map: dict[str, str] | None = None,
    preprocessing_version: str | None = None,
    postprocessing_version: str | None = None,
    extra_config: dict[str, Any] | None = None,
) -> ModelSnapshot:
    """Create or retrieve an immutable content-addressed ``ModelSnapshot``."""
    model_row: ModelConfig | None = None
    valid_model_id: str | None = None
    if model_id:
        model_row = db.get(ModelConfig, str(model_id))
        if model_row is not None:
            valid_model_id = str(model_row.id)

    if class_map is not None and len(class_map) > 0:
        resolved_cmap = {str(k): str(v) for k, v in class_map.items()}
        strict_cmap = True
    else:
        resolved_cmap, strict_cmap = extract_model_class_map(
            model_row, fallback_role=model_role
        )

    sha = model_sha256 or (model_row.sha256 if model_row is not None else None)
    if not sha and model_row is not None and model_row.weights_path:
        wpath = Path(model_row.weights_path).expanduser()
        if wpath.is_file():
            from app.services.observations.integrity import compute_file_sha256

            sha, _ = compute_file_sha256(wpath)
            model_row.sha256 = sha
    arch = architecture or (model_row.architecture if model_row is not None else None)
    prec = precision or (model_row.precision if model_row is not None else "FP32") or "FP32"
    tsk = task or (model_row.task if model_row is not None else "object detection") or "object detection"
    ver = model_version or (
        (model_row.metadata_json or {}).get("version") if model_row is not None else None
    ) or (sha[:12] if sha else None)

    fmt_norm = (model_format or "pt").strip().lower()
    pre_ver = preprocessing_version or (
        "static_letterbox_640_rgb_fp32_v1" if fmt_norm == "onnx" else "ultralytics_letterbox_v1"
    )
    post_ver = postprocessing_version or (
        "onnx_class_aware_nms_v1" if fmt_norm == "onnx" else "ultralytics_nms_v1"
    )
    cfg_payload = {
        "strict_class_map": strict_cmap,
        **(extra_config or {}),
    }

    canonical_blob = json.dumps(
        {
            "model_id": valid_model_id,
            "model_name": model_name,
            "model_role": model_role,
            "task": tsk,
            "model_format": fmt_norm,
            "architecture": arch,
            "precision": prec,
            "model_version": ver,
            "model_sha256": sha,
            "class_map": resolved_cmap,
            "input_size": int(input_size),
            "confidence_threshold": round(float(confidence_threshold), 6),
            "iou_threshold": round(float(iou_threshold), 6),
            "sampling_fps": round(float(sampling_fps), 4) if sampling_fps is not None else None,
            "preprocessing_version": pre_ver,
            "postprocessing_version": post_ver,
            "config_json": cfg_payload,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    snap_hash = hashlib.sha256(canonical_blob.encode("utf-8")).hexdigest()

    existing = db.scalar(
        select(ModelSnapshot).where(ModelSnapshot.snapshot_hash == snap_hash)
    )
    if existing is not None:
        return existing

    snap = ModelSnapshot(
        snapshot_hash=snap_hash,
        model_id=valid_model_id,
        model_name=model_name[:120],
        model_role=model_role[:32],
        task=tsk[:48],
        model_format=fmt_norm[:24],
        architecture=arch[:48] if arch else None,
        precision=prec[:16],
        model_version=str(ver)[:80] if ver else None,
        model_sha256=sha,
        class_map=resolved_cmap,
        input_size=int(input_size),
        confidence_threshold=round(float(confidence_threshold), 6),
        iou_threshold=round(float(iou_threshold), 6),
        sampling_fps=round(float(sampling_fps), 4) if sampling_fps is not None else None,
        preprocessing_version=pre_ver[:64],
        postprocessing_version=post_ver[:64],
        config_json=cfg_payload,
    )
    db.add(snap)
    db.flush()
    return snap


# ---------------------------------------------------------------------------
# Detection Validation & Batched Idempotent Ingestion
# ---------------------------------------------------------------------------


def validate_and_normalize_detection_payload(
    raw: dict[str, Any],
    *,
    snapshot: ModelSnapshot,
    default_width: int,
    default_height: int,
) -> dict[str, Any]:
    """Validate confidence, class map, and bounding-box coordinate conventions."""
    if not isinstance(raw, dict):
        raise ValueError("Detection entry must be an object.")

    fw = int(raw.get("frame_width") or default_width or 0)
    fh = int(raw.get("frame_height") or default_height or 0)
    if fw <= 0 or fh <= 0:
        raise ValueError(f"Valid positive frame_width and frame_height are required (got {fw}x{fh}).")

    if "confidence" not in raw or raw["confidence"] is None:
        raise ValueError("Detection confidence is required.")
    conf = float(raw["confidence"])
    if not math.isfinite(conf) or conf < 0.0 or conf > 1.0:
        raise ValueError(f"Detection confidence must be within [0.0, 1.0] (got {conf}).")

    if "class_id" in raw and raw["class_id"] is not None:
        cid = int(raw["class_id"])
    elif raw.get("class_name") and snapshot.class_map:
        target_lbl = str(raw["class_name"]).strip().lower()
        matched_k = next(
            (int(k) for k, v in snapshot.class_map.items() if str(v).strip().lower() == target_lbl and str(k).isdigit()),
            None,
        )
        cid = matched_k if matched_k is not None else 0
    else:
        raise ValueError("Detection class_id is required.")

    if cid < 0:
        raise ValueError(f"Detection class_id must be >= 0 (got {cid}).")

    cmap = snapshot.class_map or {}
    strict_cmap = bool((snapshot.config_json or {}).get("strict_class_map", False))
    raw_cname = str(raw.get("class_name") or "").strip()

    if str(cid) in cmap:
        expected_name = str(cmap[str(cid)]).strip()
        if raw_cname and raw_cname.lower() != expected_name.lower():
            raise ValueError(
                f"Detection class_name {raw_cname!r} conflicts with model class_map[{cid}]={expected_name!r}."
            )
        cname = expected_name
    else:
        if strict_cmap and cmap:
            raise ValueError(
                f"Detection class_id {cid} is not defined in snapshot class_map for model {snapshot.model_name!r}."
            )
        if not raw_cname:
            raise ValueError("Detection class_name is required when model class_map is empty.")
        cname = raw_cname

    explicit_fmt = raw.get("bbox_format")
    bbox_fmt = str(explicit_fmt or "auto").strip().lower()
    raw_bbox = raw.get("bbox")
    raw_xyxy = raw.get("bbox_xyxy")

    nx1 = ny1 = nx2 = ny2 = 0.0
    px1 = py1 = px2 = py2 = 0.0

    is_pixel_input = (
        bbox_fmt == "pixel_xyxy"
        or (raw_bbox is None and isinstance(raw_xyxy, (list, tuple)))
        or (
            bbox_fmt == "auto"
            and isinstance(raw_bbox, dict)
            and all(k in raw_bbox for k in ("x1", "y1", "x2", "y2"))
            and max(
                float(raw_bbox["x1"]),
                float(raw_bbox["y1"]),
                float(raw_bbox["x2"]),
                float(raw_bbox["y2"]),
            )
            > 1.0001
        )
    )

    if is_pixel_input:
        if isinstance(raw_xyxy, (list, tuple)) and len(raw_xyxy) == 4:
            px1, py1, px2, py2 = (float(v) for v in raw_xyxy)
        elif isinstance(raw_bbox, dict):
            px1 = float(raw_bbox["x1"])
            py1 = float(raw_bbox["y1"])
            px2 = float(raw_bbox["x2"])
            py2 = float(raw_bbox["y2"])
        else:
            raise ValueError("Bounding box coordinates (bbox or bbox_xyxy) are required.")
        if not all(math.isfinite(v) for v in (px1, py1, px2, py2)):
            raise ValueError("Bounding box coordinates must be finite numbers.")
        if px1 < -1e-3 or py1 < -1e-3 or px2 > fw + 1.0 or py2 > fh + 1.0 or px2 < px1 or py2 < py1:
            raise ValueError(
                f"Pixel bounding box [{px1}, {py1}, {px2}, {py2}] out of bounds for {fw}x{fh}."
            )
        px1 = max(0.0, min(float(fw), px1))
        py1 = max(0.0, min(float(fh), py1))
        px2 = max(px1, min(float(fw), px2))
        py2 = max(py1, min(float(fh), py2))
        nx1, ny1, nx2, ny2 = px1 / fw, py1 / fh, px2 / fw, py2 / fh
        stored_fmt = "normalized_xyxy"
    else:
        if not isinstance(raw_bbox, dict) or not all(k in raw_bbox for k in ("x1", "y1", "x2", "y2")):
            raise ValueError("Normalized bbox dict with keys x1, y1, x2, y2 is required.")
        nx1 = float(raw_bbox["x1"])
        ny1 = float(raw_bbox["y1"])
        nx2 = float(raw_bbox["x2"])
        ny2 = float(raw_bbox["y2"])
        if not all(math.isfinite(v) for v in (nx1, ny1, nx2, ny2)):
            raise ValueError("Normalized bounding box coordinates must be finite numbers.")
        if nx1 < -1e-4 or ny1 < -1e-4 or nx2 > 1.0001 or ny2 > 1.0001 or nx2 < nx1 or ny2 < ny1:
            raise ValueError(
                f"Normalized bounding box ({nx1}, {ny1}, {nx2}, {ny2}) must satisfy 0 <= x1 <= x2 <= 1 and 0 <= y1 <= y2 <= 1."
            )
        nx1 = max(0.0, min(1.0, nx1))
        ny1 = max(0.0, min(1.0, ny1))
        nx2 = max(nx1, min(1.0, nx2))
        ny2 = max(ny1, min(1.0, ny2))
        if isinstance(raw_xyxy, (list, tuple)) and len(raw_xyxy) == 4:
            px1, py1, px2, py2 = (float(v) for v in raw_xyxy)
        else:
            px1, py1, px2, py2 = nx1 * fw, ny1 * fh, nx2 * fw, ny2 * fh
        stored_fmt = "normalized_xyxy"

    frame_idx = int(raw["source_frame_index"]) if raw.get("source_frame_index") is not None else None
    pts_val = int(raw["source_pts"]) if raw.get("source_pts") is not None else None
    tb_num = int(raw["time_base_num"]) if raw.get("time_base_num") is not None else None
    tb_den = int(raw["time_base_den"]) if raw.get("time_base_den") is not None else None
    if (tb_num is not None and tb_num <= 0) or (tb_den is not None and tb_den <= 0):
        raise ValueError("time_base_num and time_base_den must be positive integers.")

    ts_s = float(raw["source_timestamp_s"]) if raw.get("source_timestamp_s") is not None else None
    if ts_s is not None and (not math.isfinite(ts_s) or ts_s < 0.0):
        raise ValueError(f"source_timestamp_s must be >= 0.0 (got {ts_s}).")

    ts_qual = str(raw.get("timestamp_quality") or TimestampQuality.UNKNOWN.value)
    if ts_qual not in {q.value for q in TimestampQuality}:
        raise ValueError(f"Invalid timestamp_quality: {ts_qual!r}")

    proc_ts = ensure_utc(raw.get("processing_timestamp"))
    obs_ts = ensure_utc(raw.get("observed_at") or proc_ts)
    tracking_id = (
        str(raw["tracking_id"]).strip()
        if raw.get("tracking_id") is not None and str(raw["tracking_id"]).strip()
        else None
    )

    return {
        "class_id": cid,
        "class_name": cname,
        "confidence": round(conf, 6),
        "bbox_format": stored_fmt,
        "bbox_x1": round(nx1, 6),
        "bbox_y1": round(ny1, 6),
        "bbox_x2": round(nx2, 6),
        "bbox_y2": round(ny2, 6),
        "bbox_px_x1": round(px1, 2),
        "bbox_px_y1": round(py1, 2),
        "bbox_px_x2": round(px2, 2),
        "bbox_px_y2": round(py2, 2),
        "frame_width": fw,
        "frame_height": fh,
        "transform_metadata": dict(
            raw.get("transform_metadata")
            or {
                "coordinate_space": "original_frame",
                "input_size": snapshot.input_size,
                "preprocessing_version": snapshot.preprocessing_version,
            }
        ),
        "source_frame_index": frame_idx,
        "source_pts": pts_val,
        "time_base_num": tb_num,
        "time_base_den": tb_den,
        "source_timestamp_s": round(ts_s, 6) if ts_s is not None else None,
        "timestamp_quality": ts_qual,
        "observed_at": obs_ts,
        "occurred_at_is_synthetic": bool(raw.get("occurred_at_is_synthetic", False)),
        "processing_timestamp": proc_ts,
        "inference_status": str(raw.get("inference_status") or "ANALYSED")[:32],
        "tracking_id": tracking_id,
        "velocity_json": raw.get("velocity_json"),
    }


def _prune_obsolete_unreviewed_job_detections_and_tracks(
    db: Session,
    job_id: str,
    *,
    keep_detection_keys: set[str],
    keep_track_pairs: set[tuple[str, str]],
) -> None:
    """Prune or supersede ONLY obsolete prior job detections/tracks not present in ``keep_*``.

    Preserves stable UUIDs for matching ``idempotency_key`` rows across retries/re-ingestions,
    and never deletes ``ReviewRecord`` rows or human-reviewed detections/tracks.
    """
    reviewed_det_ids = set(
        db.scalars(
            select(ReviewRecord.detection_id).where(
                ReviewRecord.job_id == job_id,
                ReviewRecord.detection_id.is_not(None),
            )
        ).all()
    )
    existing_dets = list(
        db.scalars(
            select(Detection).where(
                Detection.job_id == job_id,
                Detection.is_superseded.is_(False),
            )
        ).all()
    )
    deletable_det_ids: list[str] = []
    for idx, det in enumerate(existing_dets):
        if det.idempotency_key in keep_detection_keys:
            continue
        if det.id in reviewed_det_ids:
            det.is_superseded = True
            det.idempotency_key = f"superseded:{det.id}:{idx}"
        else:
            deletable_det_ids.append(det.id)

    if deletable_det_ids:
        for chunk_start in range(0, len(deletable_det_ids), 400):
            chunk = deletable_det_ids[chunk_start : chunk_start + 400]
            db.execute(delete(TrackObservation).where(TrackObservation.detection_id.in_(chunk)))
            db.execute(delete(EventDetection).where(EventDetection.detection_id.in_(chunk)))
            db.execute(delete(Detection).where(Detection.id.in_(chunk)))

    reviewed_track_ids = set(
        db.scalars(
            select(ReviewRecord.track_id).where(
                ReviewRecord.job_id == job_id,
                ReviewRecord.track_id.is_not(None),
            )
        ).all()
    )
    existing_tracks = list(
        db.scalars(
            select(ObjectTrack).where(
                ObjectTrack.job_id == job_id,
                ObjectTrack.lifecycle_state != "SUPERSEDED",
            )
        ).all()
    )
    for idx, tr in enumerate(existing_tracks):
        if (tr.model_role, tr.tracker_track_id) in keep_track_pairs:
            continue
        if tr.id in reviewed_track_ids:
            tr.track_scope = f"superseded:{tr.id}:{idx}"
            tr.lifecycle_state = "SUPERSEDED"
        else:
            db.execute(delete(EventTrack).where(EventTrack.track_id == tr.id))
            db.delete(tr)

    db.flush()


def _prune_obsolete_unreviewed_job_events(
    db: Session,
    job_id: str,
    *,
    keep_event_keys: set[str],
) -> None:
    reviewed_event_ids = set(
        db.scalars(
            select(ReviewRecord.event_id).where(
                ReviewRecord.job_id == job_id,
                ReviewRecord.event_id.is_not(None),
            )
        ).all()
    )
    existing_events = list(
        db.scalars(
            select(Event).where(
                Event.job_id == job_id,
                Event.origin == EventOrigin.MODEL_PROPOSED.value,
            )
        ).all()
    )
    for idx, ev in enumerate(existing_events):
        if ev.idempotency_key and ev.idempotency_key in keep_event_keys:
            continue
        if (
            ev.id in reviewed_event_ids
            or ev.effective_review_status != EffectiveReviewStatus.UNREVIEWED.value
        ):
            ev.idempotency_key = f"superseded:{ev.id}:{idx}"
        else:
            db.delete(ev)
    db.flush()


def ingest_detection_batch(
    db: Session,
    *,
    source: MediaSource,
    detections: list[dict[str, Any]],
    default_snapshot: ModelSnapshot,
    snapshots_by_key: dict[str, ModelSnapshot] | None = None,
    job_id: str | None = None,
    scope_prefix: str | None = None,
    track_scope: str | None = None,
    tracker_type: str = "multi_object_video_tracker",
    batch_size: int = 500,
    replace_unreviewed_for_job: bool = False,
) -> dict[str, Any]:
    """Persist a batch of detections and optional session-scoped tracks idempotently."""
    if not detections:
        if replace_unreviewed_for_job and job_id:
            _prune_obsolete_unreviewed_job_detections_and_tracks(
                db,
                job_id,
                keep_detection_keys=set(),
                keep_track_pairs=set(),
            )
        return {"detections": [], "tracks": {}, "inserted_count": 0, "deduplicated_count": 0}

    eff_scope = scope_prefix or (f"job:{job_id}" if job_id else f"src:{source.id}")
    eff_track_scope = track_scope or eff_scope
    default_w = int(source.width or 640)
    default_h = int(source.height or 480)
    snap_lookup = dict(snapshots_by_key or {})

    prepared: list[tuple[str, ModelSnapshot, dict[str, Any]]] = []
    frame_model_ordinals: dict[tuple[str, str], int] = {}

    for idx, raw in enumerate(detections):
        snap_key = str(raw.get("model_id") or raw.get("source_model") or default_snapshot.model_role)
        snap = snap_lookup.get(snap_key, default_snapshot)
        norm = validate_and_normalize_detection_payload(
            raw,
            snapshot=snap,
            default_width=default_w,
            default_height=default_h,
        )
        frame_token = (
            f"f{norm['source_frame_index']}"
            if norm["source_frame_index"] is not None
            else (
                f"pts{norm['source_pts']}"
                if norm["source_pts"] is not None
                else f"seq{raw.get('sequence_key', idx)}"
            )
        )
        model_token = snap.model_id or snap.model_role
        ord_key = (frame_token, model_token)
        ordinal = int(
            raw["detection_ordinal"]
            if raw.get("detection_ordinal") is not None
            else frame_model_ordinals.get(ord_key, 0)
        )
        frame_model_ordinals[ord_key] = ordinal + 1

        idem_key = str(
            raw.get("idempotency_key")
            or f"{eff_scope}:{frame_token}:m:{model_token}:ord:{ordinal}"
        )[:180]
        prepared.append((idem_key, snap, norm))

    # Fetch existing rows by idempotency_key in chunks to stay duplicate-free on retries
    all_keys = [item[0] for item in prepared]
    if replace_unreviewed_for_job and job_id:
        keep_tracks = {
            (snap.model_role, str(norm["tracking_id"]))
            for _, snap, norm in prepared
            if norm.get("tracking_id")
        }
        _prune_obsolete_unreviewed_job_detections_and_tracks(
            db,
            job_id,
            keep_detection_keys=set(all_keys),
            keep_track_pairs=keep_tracks,
        )
    existing_by_key: dict[str, Detection] = {}
    for start in range(0, len(all_keys), batch_size):
        key_chunk = all_keys[start : start + batch_size]
        rows = db.scalars(
            select(Detection).where(Detection.idempotency_key.in_(key_chunk))
        ).all()
        for r in rows:
            existing_by_key[r.idempotency_key] = r

    persisted_detections: list[tuple[Detection, dict[str, Any], ModelSnapshot]] = []
    inserted_count = 0
    deduplicated_count = 0

    vis_scope, vis_owner = resolve_job_ownership(db, job_id)
    for chunk_start in range(0, len(prepared), batch_size):
        chunk = prepared[chunk_start : chunk_start + batch_size]
        new_rows: list[Detection] = []
        for idem_key, snap, norm in chunk:
            if idem_key in existing_by_key:
                deduplicated_count += 1
                persisted_detections.append((existing_by_key[idem_key], norm, snap))
                continue

            det_row = Detection(
                idempotency_key=idem_key,
                source_id=source.id,
                job_id=job_id,
                site_id=source.site_id,
                area_id=source.area_id,
                site_zone_id=source.site_zone_id,
                camera_inventory_id=source.camera_inventory_id,
                camera_id=source.camera_id,
                model_id=snap.model_id,
                model_snapshot_id=snap.id,
                model_role=snap.model_role,
                class_id=norm["class_id"],
                class_name=norm["class_name"],
                confidence=norm["confidence"],
                bbox_format=norm["bbox_format"],
                bbox_x1=norm["bbox_x1"],
                bbox_y1=norm["bbox_y1"],
                bbox_x2=norm["bbox_x2"],
                bbox_y2=norm["bbox_y2"],
                bbox_px_x1=norm["bbox_px_x1"],
                bbox_px_y1=norm["bbox_px_y1"],
                bbox_px_x2=norm["bbox_px_x2"],
                bbox_px_y2=norm["bbox_px_y2"],
                frame_width=norm["frame_width"],
                frame_height=norm["frame_height"],
                transform_metadata=norm["transform_metadata"],
                source_frame_index=norm["source_frame_index"],
                source_pts=norm["source_pts"],
                time_base_num=norm["time_base_num"],
                time_base_den=norm["time_base_den"],
                source_timestamp_s=norm["source_timestamp_s"],
                timestamp_quality=norm["timestamp_quality"],
                observed_at=norm["observed_at"],
                occurred_at_is_synthetic=bool(norm.get("occurred_at_is_synthetic", False)),
                processing_timestamp=norm["processing_timestamp"],
                inference_status=norm["inference_status"],
            )
            new_rows.append(det_row)
            existing_by_key[idem_key] = det_row
            persisted_detections.append((det_row, norm, snap))
            inserted_count += 1

        if new_rows:
            for d in new_rows:
                d.visibility_scope = vis_scope
                d.owner_user_id = vis_owner
            db.add_all(new_rows)
            db.flush()

    # Group tracked detections into session-scoped ObjectTrack + TrackObservation rows
    grouped_tracks: dict[tuple[str, str], list[tuple[Detection, dict[str, Any], ModelSnapshot]]] = {}
    for det_row, norm, snap in persisted_detections:
        tid = norm.get("tracking_id")
        if not tid:
            continue
        grouped_tracks.setdefault((snap.model_role, tid), []).append((det_row, norm, snap))

    tracks_by_key: dict[tuple[str, str], ObjectTrack] = {}
    if grouped_tracks:
        existing_tracks = list(
            db.scalars(
                select(ObjectTrack).where(ObjectTrack.track_scope == eff_track_scope)
            ).all()
        )
        for tr in existing_tracks:
            tracks_by_key[(tr.model_role, tr.tracker_track_id)] = tr

        for (m_role, tid), items in grouped_tracks.items():
            # Order observations deterministically by frame index, timestamp, observed_at
            items.sort(
                key=lambda triple: (
                    triple[0].source_frame_index if triple[0].source_frame_index is not None else 10**12,
                    triple[0].source_timestamp_s if triple[0].source_timestamp_s is not None else 1e12,
                    triple[0].observed_at,
                )
            )
            first_det, _, first_snap = items[0]
            last_det = items[-1][0]
            tr_row = tracks_by_key.get((m_role, tid))

            if tr_row is None:
                confs = [d.confidence for d, _, _ in items]
                tr_row = ObjectTrack(
                    track_scope=eff_track_scope,
                    tracker_track_id=tid,
                    tracker_type=tracker_type,
                    source_id=source.id,
                    job_id=job_id,
                    visibility_scope=vis_scope,
                    owner_user_id=vis_owner,
                    site_id=source.site_id,
                    area_id=source.area_id,
                    site_zone_id=source.site_zone_id,
                    camera_inventory_id=source.camera_inventory_id,
                    camera_id=source.camera_id,
                    model_id=first_snap.model_id,
                    model_snapshot_id=first_snap.id,
                    model_role=m_role,
                    class_id=first_det.class_id,
                    class_name=first_det.class_name,
                    lifecycle_state="COMPLETED" if job_id else "ACTIVE",
                    first_frame_index=first_det.source_frame_index,
                    last_frame_index=last_det.source_frame_index,
                    first_pts=first_det.source_pts,
                    last_pts=last_det.source_pts,
                    first_timestamp_s=first_det.source_timestamp_s,
                    last_timestamp_s=last_det.source_timestamp_s,
                    first_observed_at=first_det.observed_at,
                    last_observed_at=last_det.observed_at,
                    observation_count=len(items),
                    max_confidence=round(max(confs), 6),
                    mean_confidence=round(sum(confs) / len(confs), 6),
                    summary_json={
                        "scope_note": "Track ID is strictly scoped to this single session/source; never cross-camera identity.",
                    },
                )
                db.add(tr_row)
                db.flush()
                tracks_by_key[(m_role, tid)] = tr_row

            existing_obs_det_ids = set(
                db.scalars(
                    select(TrackObservation.detection_id).where(
                        TrackObservation.track_id == tr_row.id
                    )
                ).all()
            )
            base_seq = len(existing_obs_det_ids)
            new_obs: list[TrackObservation] = []
            for offset_idx, (det_row, norm, _) in enumerate(items):
                if det_row.id in existing_obs_det_ids:
                    continue
                cx = round(0.5 * (det_row.bbox_x1 + det_row.bbox_x2), 6)
                cy = round(0.5 * (det_row.bbox_y1 + det_row.bbox_y2), 6)
                new_obs.append(
                    TrackObservation(
                        track_id=tr_row.id,
                        detection_id=det_row.id,
                        sequence_index=base_seq + offset_idx,
                        source_frame_index=det_row.source_frame_index,
                        source_pts=det_row.source_pts,
                        source_timestamp_s=det_row.source_timestamp_s,
                        observed_at=det_row.observed_at,
                        bbox_x1=det_row.bbox_x1,
                        bbox_y1=det_row.bbox_y1,
                        bbox_x2=det_row.bbox_x2,
                        bbox_y2=det_row.bbox_y2,
                        centroid_x=cx,
                        centroid_y=cy,
                        confidence=det_row.confidence,
                        velocity_json=norm.get("velocity_json"),
                    )
                )
                existing_obs_det_ids.add(det_row.id)

            if new_obs:
                db.add_all(new_obs)
                # Refresh aggregate stats on incremental track extension (e.g. live session)
                tr_row.last_frame_index = last_det.source_frame_index
                tr_row.last_pts = last_det.source_pts
                tr_row.last_timestamp_s = last_det.source_timestamp_s
                tr_row.last_observed_at = last_det.observed_at
                tr_row.observation_count = len(existing_obs_det_ids)
                tr_row.max_confidence = max(
                    float(tr_row.max_confidence or 0.0),
                    max(d.confidence for d, _, _ in items),
                )
                db.flush()

    return {
        "detections": [d for d, _, _ in persisted_detections],
        "tracks": tracks_by_key,
        "inserted_count": inserted_count,
        "deduplicated_count": deduplicated_count,
    }


# ---------------------------------------------------------------------------
# Candidate Events, Evidence Assets & Append-Only Human Reviews
# ---------------------------------------------------------------------------


def create_or_update_candidate_event(
    db: Session,
    *,
    title: str,
    event_type: str,
    origin: str = EventOrigin.MODEL_PROPOSED.value,
    status: str = "proposed",
    severity: str = "informational",
    object_class: str | None = None,
    confidence: float | None = None,
    explanation: str = "",
    source: MediaSource | None = None,
    job_id: str | None = None,
    rule_id: str | None = None,
    site_id: str | None = None,
    area_id: str | None = None,
    site_zone_id: str | None = None,
    camera_inventory_id: str | None = None,
    camera_id: str | None = None,
    runtime_zone_id: str | None = None,
    model_id: str | None = None,
    model_snapshot_id: str | None = None,
    start_timestamp_s: float | None = None,
    end_timestamp_s: float | None = None,
    start_pts: int | None = None,
    end_pts: int | None = None,
    time_base_num: int | None = None,
    time_base_den: int | None = None,
    start_frame_index: int | None = None,
    end_frame_index: int | None = None,
    timestamp_quality: str = TimestampQuality.LIVE_WALLCLOCK.value,
    occurred_at: datetime | None = None,
    occurred_at_is_synthetic: bool = False,
    ended_at: datetime | None = None,
    snapshot_path: str | None = None,
    clip_path: str | None = None,
    detections: list[Detection] | None = None,
    tracks: list[ObjectTrack] | None = None,
    metadata_json: dict[str, Any] | None = None,
    original_proposal_json: dict[str, Any] | None = None,
    idempotency_key: str | None = None,
    created_by_id: str | None = None,
) -> Event:
    """Create or idempotently update a candidate ``Event`` and link detections/tracks."""
    if (
        start_timestamp_s is not None
        and end_timestamp_s is not None
        and float(end_timestamp_s) < float(start_timestamp_s)
    ):
        raise ValueError(
            f"Event end_timestamp_s ({end_timestamp_s}) cannot precede start_timestamp_s ({start_timestamp_s})."
        )
    if (
        start_frame_index is not None
        and end_frame_index is not None
        and int(end_frame_index) < int(start_frame_index)
    ):
        raise ValueError(
            f"Event end_frame_index ({end_frame_index}) cannot precede start_frame_index ({start_frame_index})."
        )
    if occurred_at and ended_at and ensure_utc(ended_at) < ensure_utc(occurred_at):
        raise ValueError("Event ended_at cannot precede occurred_at.")
    if confidence is not None and (not math.isfinite(float(confidence)) or not (0.0 <= float(confidence) <= 1.0)):
        raise ValueError("Event confidence must be within [0.0, 1.0].")

    norm_status = (status or "proposed").strip().lower()
    if norm_status not in ALLOWED_EVENT_STATUSES:
        raise ValueError(f"Unsupported event status: {status!r}")

    ctx = validate_f01_context(
        db,
        site_id=site_id or (source.site_id if source else None),
        area_id=area_id or (source.area_id if source else None),
        site_zone_id=site_zone_id or (source.site_zone_id if source else None),
        camera_inventory_id=camera_inventory_id or (source.camera_inventory_id if source else None),
        camera_id=camera_id or (source.camera_id if source else None),
        runtime_zone_id=runtime_zone_id,
    )

    is_manual = origin == EventOrigin.MANUAL_HUMAN.value
    prov_status = (
        ProvenanceStatus.HUMAN_VERIFIED.value
        if is_manual
        else ProvenanceStatus.MODEL_PROPOSED.value
    )
    eff_rev_status = (
        EffectiveReviewStatus.MANUAL.value
        if is_manual
        else EffectiveReviewStatus.UNREVIEWED.value
    )

    occ = ensure_utc(occurred_at)
    end_dt = ensure_utc(ended_at) if ended_at else None
    if end_dt is None and start_timestamp_s is not None and end_timestamp_s is not None:
        dur = max(0.0, float(end_timestamp_s) - float(start_timestamp_s))
        end_dt = occ + timedelta(seconds=dur)

    proposal_snapshot = dict(
        original_proposal_json
        or {
            "origin": origin,
            "event_type": event_type,
            "object_class": object_class,
            "confidence": confidence,
            "severity": severity,
            "start_timestamp_s": start_timestamp_s,
            "end_timestamp_s": end_timestamp_s,
            "start_frame_index": start_frame_index,
            "end_frame_index": end_frame_index,
            "timestamp_quality": timestamp_quality,
        }
    )

    ev: Event | None = None
    if idempotency_key:
        ev = db.scalar(select(Event).where(Event.idempotency_key == idempotency_key))

    if ev is None:
        ev_scope, ev_owner = resolve_job_ownership(db, job_id, fallback_owner_id=created_by_id)
        ev = Event(
            camera_id=ctx["camera_id"],
            rule_id=rule_id,
            object_class=object_class,
            confidence=float(confidence) if confidence is not None else None,
            severity=severity,
            title=title[:200],
            explanation=explanation or "",
            status=norm_status,
            snapshot_path=snapshot_path,
            clip_path=clip_path,
            metadata_json=dict(metadata_json or {}),
            occurred_at=occ,
            occurred_at_is_synthetic=bool(occurred_at_is_synthetic),
            ended_at=end_dt,
            event_type=event_type[:64],
            origin=origin[:32],
            provenance_status=prov_status,
            effective_review_status=eff_rev_status,
            source_id=source.id if source is not None else None,
            job_id=job_id,
            visibility_scope=ev_scope,
            owner_user_id=ev_owner,
            site_id=ctx["site_id"],
            area_id=ctx["area_id"],
            site_zone_id=ctx["site_zone_id"],
            camera_inventory_id=ctx["camera_inventory_id"],
            runtime_zone_id=ctx["runtime_zone_id"],
            model_id=model_id,
            model_snapshot_id=model_snapshot_id,
            start_pts=start_pts,
            end_pts=end_pts,
            time_base_num=time_base_num,
            time_base_den=time_base_den,
            start_timestamp_s=start_timestamp_s,
            end_timestamp_s=end_timestamp_s,
            start_frame_index=start_frame_index,
            end_frame_index=end_frame_index,
            timestamp_quality=timestamp_quality,
            original_proposal_json=proposal_snapshot,
            idempotency_key=idempotency_key[:180] if idempotency_key else None,
            created_by_id=created_by_id,
        )
        db.add(ev)
        db.flush()

    if detections:
        existing_d = set(
            db.scalars(
                select(EventDetection.detection_id).where(EventDetection.event_id == ev.id)
            ).all()
        )
        peak_det = max(detections, key=lambda d: float(d.confidence))
        new_links: list[EventDetection] = []
        for idx, d in enumerate(detections):
            if source is not None and d.source_id != source.id:
                raise ValueError("Cannot link a detection from a different MediaSource to this event.")
            if d.id in existing_d:
                continue
            role = "peak" if d.id == peak_det.id else ("onset" if idx == 0 else "member")
            new_links.append(
                EventDetection(event_id=ev.id, detection_id=d.id, link_role=role)
            )
            existing_d.add(d.id)
        if new_links:
            db.add_all(new_links)

    if tracks:
        existing_t = set(
            db.scalars(select(EventTrack.track_id).where(EventTrack.event_id == ev.id)).all()
        )
        new_t_links: list[EventTrack] = []
        for tr in tracks:
            if source is not None and tr.source_id != source.id:
                raise ValueError("Cannot link a track from a different MediaSource to this event.")
            if tr.id in existing_t:
                continue
            new_t_links.append(EventTrack(event_id=ev.id, track_id=tr.id))
            existing_t.add(tr.id)
        if new_t_links:
            db.add_all(new_t_links)

    db.flush()
    return ev


def register_evidence_asset(
    db: Session,
    *,
    asset_type: str,
    file_path: Path | str | None = None,
    storage_domain: str | None = None,
    storage_key: str | None = None,
    display_name: str | None = None,
    mime_type: str | None = None,
    sha256: str | None = None,
    file_size_bytes: int | None = None,
    is_original: bool = False,
    parent_asset_id: str | None = None,
    source_id: str | None = None,
    job_id: str | None = None,
    event_id: str | None = None,
    detection_id: str | None = None,
    start_timestamp_s: float | None = None,
    end_timestamp_s: float | None = None,
    frame_index: int | None = None,
    provenance: str = "system",
    contains_plate_pii: bool = False,
    idempotency_key: str | None = None,
    metadata_json: dict[str, Any] | None = None,
    created_by_id: str | None = None,
) -> EvidenceAsset:
    """Register a managed media reference as an ``EvidenceAsset`` (idempotent on key)."""
    if asset_type not in {e.value for e in EvidenceType}:
        raise ValueError(f"Unsupported evidence asset_type: {asset_type!r}")

    if file_path is not None:
        dom, rel_key = classify_managed_file(Path(file_path))
        p_obj = Path(file_path).expanduser().resolve()
        disp = display_name or p_obj.name
    elif storage_domain and storage_key:
        dom = storage_domain
        rel_key = validate_storage_key(storage_domain, storage_key)
        p_obj = resolve_managed_file(dom, rel_key)
        disp = display_name or PurePosixPath(rel_key).name
    else:
        raise ValueError("register_evidence_asset requires file_path or (storage_domain, storage_key).")

    from app.services.observations.integrity import (
        INTEGRITY_UNVERIFIED,
        INTEGRITY_VERIFIED_AT_WRITE,
        compute_file_sha256,
    )

    provided_sha = sha256.strip().lower() if isinstance(sha256, str) and sha256.strip() else None
    computed_sha: str | None = None
    integrity_status = INTEGRITY_UNVERIFIED
    integrity_verified_at: datetime | None = None
    if p_obj.is_file():
        computed_sha, actual_size = compute_file_sha256(p_obj)
        file_size_bytes = actual_size
        if provided_sha is not None and provided_sha != computed_sha:
            raise ValueError(
                "Provided sha256 does not match the actual managed evidence file digest."
            )
        integrity_status = INTEGRITY_VERIFIED_AT_WRITE
        integrity_verified_at = utcnow()
    effective_sha = computed_sha or provided_sha

    if mime_type is None:
        guessed, _ = mimetypes.guess_type(disp)
        mime_type = guessed or "application/octet-stream"

    if idempotency_key:
        existing = db.scalar(
            select(EvidenceAsset).where(EvidenceAsset.idempotency_key == idempotency_key[:180])
        )
        if existing is not None:
            if file_size_bytes is not None:
                existing.file_size_bytes = int(file_size_bytes)
            if effective_sha:
                if existing.sha256 and existing.sha256.strip().lower() != effective_sha:
                    raise ValueError(
                        "Existing evidence asset digest differs from current file digest on disk."
                    )
                existing.sha256 = effective_sha
                existing.integrity_status = integrity_status
                existing.integrity_verified_at = integrity_verified_at
            db.flush()
            return existing

    asset_scope, asset_owner = resolve_job_ownership(db, job_id, fallback_owner_id=created_by_id)
    if asset_scope != VISIBILITY_PRIVATE_JOB and event_id:
        ev_ref = db.get(Event, event_id)
        if ev_ref is not None and ev_ref.visibility_scope == VISIBILITY_PRIVATE_JOB:
            asset_scope, asset_owner = VISIBILITY_PRIVATE_JOB, ev_ref.owner_user_id
    is_plate_pii = bool(
        contains_plate_pii
        or provenance.lower() == "vehicle_intelligence"
        or str(rel_key).replace("\\", "/").lstrip("/").startswith("evidence/vehicles/")
    )
    asset = EvidenceAsset(
        idempotency_key=idempotency_key[:180] if idempotency_key else None,
        asset_type=asset_type,
        mime_type=mime_type[:80],
        display_name=Path((disp or "evidence").replace("\\", "/")).name[:255],
        storage_domain=dom,
        storage_key=rel_key,
        file_size_bytes=int(file_size_bytes) if file_size_bytes is not None else None,
        sha256=effective_sha,
        integrity_status=integrity_status,
        integrity_verified_at=integrity_verified_at,
        is_original=bool(is_original),
        parent_asset_id=parent_asset_id,
        source_id=source_id,
        job_id=job_id,
        visibility_scope=asset_scope,
        owner_user_id=asset_owner,
        event_id=event_id,
        detection_id=detection_id,
        start_timestamp_s=start_timestamp_s,
        end_timestamp_s=end_timestamp_s,
        frame_index=frame_index,
        provenance=provenance[:32],
        contains_plate_pii=is_plate_pii,
        metadata_json=dict(metadata_json or {}),
        created_by_id=created_by_id,
    )
    db.add(asset)
    db.flush()
    return asset


def append_human_review(
    db: Session,
    *,
    reviewer: User,
    target_type: str,
    target_id: str,
    action: str,
    new_state: dict[str, Any] | None = None,
    notes: str | None = None,
) -> ReviewRecord:
    """Append an immutable human review decision + AuditLog entry.

    Original model ``Detection`` fields and ``Event.original_proposal_json`` are NEVER mutated.
    """
    ttype = (target_type or "").strip().upper()
    act = (action or "").strip().upper()
    if ttype not in {t.value for t in ReviewTargetType}:
        raise ValueError(f"Unsupported review target_type: {target_type!r}")
    if act not in {a.value for a in ReviewAction}:
        raise ValueError(f"Unsupported review action: {action!r}")

    payload = dict(new_state or {})
    event_id: str | None = None
    detection_id: str | None = None
    track_id: str | None = None
    job_id: str | None = None
    source_id: str | None = None
    prev_state: dict[str, Any] = {}

    if ttype == ReviewTargetType.EVENT.value:
        ev = db.get(Event, target_id)
        if ev is None:
            raise LookupError(f"Event {target_id!r} was not found.")
        event_id = ev.id
        job_id = ev.job_id
        source_id = ev.source_id
        prev_state = {
            "status": ev.status,
            "lifecycle_state": canonical_event_lifecycle(ev.status),
            "provenance_status": ev.provenance_status,
            "effective_review_status": ev.effective_review_status,
            "object_class": ev.object_class,
            "start_timestamp_s": ev.start_timestamp_s,
            "end_timestamp_s": ev.end_timestamp_s,
        }

        if act == ReviewAction.CONFIRM.value:
            validate_event_status_transition(ev.status, "confirmed")
            ev.status = "confirmed"
            ev.provenance_status = ProvenanceStatus.HUMAN_VERIFIED.value
            ev.effective_review_status = EffectiveReviewStatus.CONFIRMED.value
        elif act == ReviewAction.REJECT.value:
            validate_event_status_transition(ev.status, "rejected")
            ev.status = "rejected"
            ev.provenance_status = ProvenanceStatus.HUMAN_REJECTED.value
            ev.effective_review_status = EffectiveReviewStatus.REJECTED.value
        elif act == ReviewAction.MARK_UNCERTAIN.value:
            validate_event_status_transition(ev.status, "reviewed")
            ev.status = "reviewed"
            ev.provenance_status = ProvenanceStatus.UNCERTAIN.value
            ev.effective_review_status = EffectiveReviewStatus.UNCERTAIN.value
        elif act == ReviewAction.ACKNOWLEDGE.value:
            validate_event_status_transition(ev.status, "acknowledged")
            ev.status = "acknowledged"
            ev.acknowledged_by = reviewer.id
            ev.acknowledged_at = utcnow()
        elif act == ReviewAction.CLOSE.value:
            validate_event_status_transition(ev.status, "closed")
            ev.status = "closed"
        elif act in {ReviewAction.CORRECT_CLASS.value, ReviewAction.ADJUST_TIME_RANGE.value}:
            if "start_timestamp_s" in payload and "end_timestamp_s" in payload:
                s_val = float(payload["start_timestamp_s"])
                e_val = float(payload["end_timestamp_s"])
                if s_val < 0.0 or e_val < s_val:
                    raise ValueError("Adjusted time range must satisfy 0 <= start_timestamp_s <= end_timestamp_s.")
            validate_event_status_transition(ev.status, "reviewed")
            if canonical_event_lifecycle(ev.status) == "proposed":
                ev.status = "reviewed"
            ev.provenance_status = ProvenanceStatus.HUMAN_VERIFIED.value
            ev.effective_review_status = EffectiveReviewStatus.CORRECTED.value

    elif ttype == ReviewTargetType.DETECTION.value:
        det = db.get(Detection, target_id)
        if det is None:
            raise LookupError(f"Detection {target_id!r} was not found.")
        detection_id = det.id
        job_id = det.job_id
        source_id = det.source_id
        prev_state = {
            "model_predicted_class_id": det.class_id,
            "model_predicted_class_name": det.class_name,
            "model_confidence": det.confidence,
            "bbox": {
                "x1": det.bbox_x1,
                "y1": det.bbox_y1,
                "x2": det.bbox_x2,
                "y2": det.bbox_y2,
            },
        }
        # Note: Detection model prediction columns remain strictly immutable!

    elif ttype == ReviewTargetType.TRACK.value:
        tr = db.get(ObjectTrack, target_id)
        if tr is None:
            raise LookupError(f"ObjectTrack {target_id!r} was not found.")
        track_id = tr.id
        job_id = tr.job_id
        source_id = tr.source_id
        prev_state = {
            "tracker_track_id": tr.tracker_track_id,
            "model_predicted_class_name": tr.class_name,
            "observation_count": tr.observation_count,
        }

    elif ttype == ReviewTargetType.JOB.value:
        job = db.get(VideoAnalysisJob, target_id)
        if job is None:
            raise LookupError(f"VideoAnalysisJob {target_id!r} was not found.")
        job_id = job.id
        source_id = job.source_id
        prev_state = {"previous_human_review_status": (job.human_review or {}).get("review_status")}

    elif ttype == ReviewTargetType.SOURCE.value:
        src = db.get(MediaSource, target_id)
        if src is None:
            raise LookupError(f"MediaSource {target_id!r} was not found.")
        source_id = src.id

    audit = AuditLog(
        user_id=reviewer.id,
        action=f"observation_review.{act.lower()}",
        entity_type=f"f02_{ttype.lower()}",
        entity_id=target_id,
        details={
            "target_type": ttype,
            "target_id": target_id,
            "action": act,
            "has_notes": bool(notes and notes.strip()),
            "new_state_keys": sorted(payload.keys()),
        },
    )
    db.add(audit)
    db.flush()

    rev_scope, rev_owner = resolve_job_ownership(db, job_id, fallback_owner_id=str(reviewer.id))
    if rev_scope != VISIBILITY_PRIVATE_JOB:
        for ref_obj in (
            db.get(Event, event_id) if event_id else None,
            db.get(Detection, detection_id) if detection_id else None,
            db.get(ObjectTrack, track_id) if track_id else None,
        ):
            if ref_obj is not None and ref_obj.visibility_scope == VISIBILITY_PRIVATE_JOB:
                rev_scope, rev_owner = VISIBILITY_PRIVATE_JOB, ref_obj.owner_user_id
                break

    rev = ReviewRecord(
        target_type=ttype,
        target_id=target_id,
        event_id=event_id,
        detection_id=detection_id,
        track_id=track_id,
        job_id=job_id,
        visibility_scope=rev_scope,
        owner_user_id=rev_owner,
        source_id=source_id,
        reviewer_id=reviewer.id,
        action=act,
        previous_state_json=prev_state,
        new_state_json=payload,
        notes=notes.strip() if isinstance(notes, str) and notes.strip() else None,
        audit_log_id=audit.id,
    )
    db.add(rev)
    db.flush()
    return rev


# ---------------------------------------------------------------------------
# End-to-End Video Analysis Job -> Canonical F02 Ingestion
# ---------------------------------------------------------------------------


def ingest_completed_video_analysis_job(
    db: Session,
    job_record: VideoAnalysisJob,
    *,
    pts_timeline_override: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Persist canonical source, snapshots, detections, tracks, candidate events, and evidence
    for a completed ``VideoAnalysisJob`` idempotently in bounded batches.
    """
    orig_path = Path(job_record.original_video_path or job_record.video_path).expanduser().resolve()
    eff_path = Path(job_record.effective_processing_path or job_record.video_path).expanduser().resolve()
    is_deriv = orig_path != eff_path

    if pts_timeline_override is not None:
        aligned_pts = pts_timeline_override
    else:
        orig_tl = extract_stream_pts_timeline(orig_path) if orig_path.is_file() else {"entries": [], "quality": TimestampQuality.UNKNOWN.value}
        proc_tl = (
            extract_stream_pts_timeline(eff_path)
            if (is_deriv and eff_path.is_file())
            else None
        )
        aligned_pts = align_original_and_derivative_timelines(
            orig_tl,
            proc_tl,
            is_derivative=is_deriv,
        )

    pts_entries = list(aligned_pts.get("entries") or [])
    pts_by_frame = {int(e["frame_index"]): e for e in pts_entries}
    pts_source_hint = str((job_record.runtime_stats or {}).get("pts_source") or "")

    if aligned_pts.get("quality") in {
        TimestampQuality.EXACT_PTS.value,
        TimestampQuality.PACKET_PTS_TIME.value,
    } and pts_entries:
        source_ts_quality = str(aligned_pts["quality"])
    elif pts_source_hint == "opencv_pos_msec":
        source_ts_quality = TimestampQuality.DECODER_POS_MSEC.value
    elif pts_source_hint == "fps_derived":
        source_ts_quality = TimestampQuality.NOMINAL_FPS_FALLBACK.value
    else:
        source_ts_quality = TimestampQuality.PACKET_PTS_TIME.value if job_record.results else TimestampQuality.UNKNOWN.value

    src_type = (
        SourceType.DATASET_VIDEO.value
        if job_record.source_type == "dataset_import"
        else SourceType.UPLOADED_VIDEO.value
    )
    media_source = resolve_or_create_media_source(
        db,
        source_type=src_type,
        display_name=job_record.source_filename,
        original_path=orig_path if orig_path.is_file() else None,
        processing_path=eff_path if eff_path.is_file() else None,
        storage_domain="storage" if not orig_path.is_file() else None,
        original_key=f"missing/{job_record.id}/{Path(job_record.source_filename).name}" if not orig_path.is_file() else None,
        original_sha256=job_record.original_sha256,
        video_codec=job_record.video_codec,
        duration_seconds=job_record.video_duration_s,
        nominal_fps=job_record.source_fps,
        declared_frame_count=aligned_pts.get("declared_frame_count") or job_record.total_frames,
        decoded_frame_count=job_record.processed_frames or job_record.total_frames,
        width=job_record.resolution_width,
        height=job_record.resolution_height,
        time_base_num=aligned_pts.get("time_base_num"),
        time_base_den=aligned_pts.get("time_base_den"),
        start_pts=aligned_pts.get("start_pts"),
        start_time_s=aligned_pts.get("start_time_s"),
        timestamp_quality=source_ts_quality,
        dataset_clip_id=job_record.dataset_clip_id,
        dataset_source_name=job_record.dataset_source_name,
        source_recording_id=job_record.source_recording_id,
        source_group_id=job_record.source_group_id,
        site_id=job_record.site_id,
        area_id=job_record.area_id,
        site_zone_id=job_record.site_zone_id,
        camera_inventory_id=job_record.camera_inventory_id,
        camera_id=job_record.camera_id,
        created_by_id=job_record.user_id,
        metadata_json={
            "pts_mapping_mode": aligned_pts.get("mapping_mode"),
            "pts_max_drift_s": aligned_pts.get("max_drift_s"),
        },
    )
    job_record.source_id = media_source.id

    # Build immutable ModelSnapshot(s) for all models executed by this job
    inf_cfg = dict(job_record.inference_config or {})
    selected_models = list(inf_cfg.get("selected_models") or [])
    snapshots_by_key: dict[str, ModelSnapshot] = {}
    provenance_models: list[dict[str, Any]] = []

    if selected_models:
        for sm in selected_models:
            if not isinstance(sm, dict):
                continue
            snap = resolve_or_create_model_snapshot(
                db,
                model_id=sm.get("model_id"),
                model_name=str(sm.get("model_name") or job_record.model_name or "YOLO"),
                model_role=str(sm.get("model_role") or "general"),
                model_format=str(sm.get("model_format") or job_record.model_format or "pt"),
                confidence_threshold=float(sm.get("confidence", job_record.confidence or 0.35)),
                iou_threshold=float(sm.get("iou", inf_cfg.get("iou", 0.45))),
                input_size=int(sm.get("image_size", inf_cfg.get("image_size", 640))),
                sampling_fps=job_record.sampling_fps,
                model_sha256=sm.get("model_sha256"),
                extra_config={
                    "device": sm.get("device", "cpu"),
                    "intra_op_threads": sm.get("intra_op_threads"),
                    "inter_op_threads": sm.get("inter_op_threads"),
                },
            )
            if snap.model_id:
                snapshots_by_key[snap.model_id] = snap
            snapshots_by_key[snap.model_role] = snap
            provenance_models.append(
                {
                    "snapshot_id": snap.id,
                    "snapshot_hash": snap.snapshot_hash,
                    "model_id": snap.model_id,
                    "model_name": snap.model_name,
                    "model_role": snap.model_role,
                    "model_format": snap.model_format,
                    "model_version": snap.model_version,
                    "model_sha256": snap.model_sha256,
                    "class_map": snap.class_map,
                    "confidence_threshold": snap.confidence_threshold,
                    "iou_threshold": snap.iou_threshold,
                    "input_size": snap.input_size,
                }
            )

    if not snapshots_by_key:
        primary_snap = resolve_or_create_model_snapshot(
            db,
            model_id=job_record.model_id,
            model_name=str(job_record.model_name or Path(job_record.model_path).name or "YOLO"),
            model_role=str(job_record.model_role or "general").split("+")[0],
            model_format=str(job_record.model_format or "pt").split("+")[0],
            confidence_threshold=float(job_record.confidence or 0.35),
            iou_threshold=float(inf_cfg.get("iou", 0.45)),
            input_size=int(inf_cfg.get("image_size", 640)),
            sampling_fps=job_record.sampling_fps,
            model_sha256=job_record.model_sha256,
        )
        if primary_snap.model_id:
            snapshots_by_key[primary_snap.model_id] = primary_snap
        snapshots_by_key[primary_snap.model_role] = primary_snap
        provenance_models.append(
            {
                "snapshot_id": primary_snap.id,
                "snapshot_hash": primary_snap.snapshot_hash,
                "model_id": primary_snap.model_id,
                "model_name": primary_snap.model_name,
                "model_role": primary_snap.model_role,
                "model_format": primary_snap.model_format,
                "model_version": primary_snap.model_version,
                "model_sha256": primary_snap.model_sha256,
                "class_map": primary_snap.class_map,
                "confidence_threshold": primary_snap.confidence_threshold,
                "iou_threshold": primary_snap.iou_threshold,
                "input_size": primary_snap.input_size,
            }
        )
    else:
        primary_snap = next(iter(snapshots_by_key.values()))

    job_record.model_provenance = {
        "schema_version": "1.0.0",
        "models": provenance_models,
        "sampling_fps": job_record.sampling_fps,
        "full_source_fps": job_record.sampling_fps is None or float(job_record.sampling_fps) <= 0.0,
        "timestamp_quality": source_ts_quality,
        "time_base_num": aligned_pts.get("time_base_num"),
        "time_base_den": aligned_pts.get("time_base_den"),
        "pts_mapping_mode": aligned_pts.get("mapping_mode"),
    }

    # Flatten frame detections for batched ingestion
    fw = int(job_record.resolution_width or 640)
    fh = int(job_record.resolution_height or 480)
    is_synthetic_clock = media_source.recording_started_at is None
    base_anchor = media_source.recording_started_at or ensure_utc(
        job_record.started_at or job_record.created_at
    )

    flat_detections: list[dict[str, Any]] = []
    for frame_entry in job_record.results or []:
        if not isinstance(frame_entry, dict):
            continue
        f_idx = int(frame_entry.get("source_frame_index", frame_entry.get("frame", 0)))
        f_ts = float(frame_entry.get("source_timestamp", frame_entry.get("timestamp_seconds", 0.0)))
        proc_ts = ensure_utc(frame_entry.get("processing_timestamp") or job_record.finished_at or job_record.created_at)
        pts_info = pts_by_frame.get(f_idx)
        f_pts = pts_info["pts"] if pts_info else None
        tb_n = pts_info["time_base_num"] if pts_info else aligned_pts.get("time_base_num")
        tb_d = pts_info["time_base_den"] if pts_info else aligned_pts.get("time_base_den")
        f_qual = pts_info["quality"] if pts_info else source_ts_quality
        obs_dt = base_anchor + timedelta(seconds=max(0.0, f_ts))

        for det_ord, d in enumerate(frame_entry.get("detections") or []):
            if not isinstance(d, dict):
                continue
            flat_detections.append(
                {
                    **d,
                    "frame_width": fw,
                    "frame_height": fh,
                    "source_frame_index": f_idx,
                    "source_pts": f_pts,
                    "time_base_num": tb_n,
                    "time_base_den": tb_d,
                    "source_timestamp_s": f_ts,
                    "timestamp_quality": f_qual,
                    "observed_at": obs_dt,
                    "occurred_at_is_synthetic": is_synthetic_clock,
                    "processing_timestamp": proc_ts,
                    "detection_ordinal": det_ord,
                }
            )

    batch_result = ingest_detection_batch(
        db,
        source=media_source,
        detections=flat_detections,
        default_snapshot=primary_snap,
        snapshots_by_key=snapshots_by_key,
        job_id=job_record.id,
        scope_prefix=f"job:{job_record.id}",
        track_scope=f"job:{job_record.id}",
        tracker_type="multi_object_video_tracker",
        batch_size=500,
        replace_unreviewed_for_job=True,
    )
    persisted_dets: list[Detection] = batch_result["detections"]
    tracks_map: dict[tuple[str, str], ObjectTrack] = batch_result["tracks"]

    # Map detections -> tracks for quick event association
    det_to_track_id: dict[str, str] = {}
    if tracks_map and persisted_dets:
        track_ids = [t.id for t in tracks_map.values()]
        for tid_val, did_val in db.execute(
            select(TrackObservation.track_id, TrackObservation.detection_id).where(
                TrackObservation.track_id.in_(track_ids)
            )
        ).all():
            det_to_track_id[str(did_val)] = str(tid_val)
    track_by_pk = {t.id: t for t in tracks_map.values()}

    # Register EvidenceAssets for original video, optional derivative, analyzed video, and results JSON
    orig_asset: EvidenceAsset | None = None
    if orig_path.is_file():
        orig_asset = register_evidence_asset(
            db,
            asset_type=EvidenceType.ORIGINAL_VIDEO.value,
            file_path=orig_path,
            display_name=job_record.source_filename,
            sha256=job_record.original_sha256,
            is_original=True,
            source_id=media_source.id,
            job_id=job_record.id,
            start_timestamp_s=0.0,
            end_timestamp_s=job_record.video_duration_s,
            provenance="original_ingest",
            idempotency_key=f"evidence:source:{media_source.id}:original",
            created_by_id=job_record.user_id,
        )

    if is_deriv and eff_path.is_file():
        register_evidence_asset(
            db,
            asset_type=EvidenceType.NORMALIZED_PROCESSING_VIDEO.value,
            file_path=eff_path,
            display_name=eff_path.name,
            is_original=False,
            parent_asset_id=orig_asset.id if orig_asset else None,
            source_id=media_source.id,
            job_id=job_record.id,
            start_timestamp_s=0.0,
            end_timestamp_s=job_record.video_duration_s,
            provenance="preprocessing_normalization",
            idempotency_key=f"evidence:source:{media_source.id}:normalized_derivative",
            created_by_id=job_record.user_id,
        )

    analyzed_asset: EvidenceAsset | None = None
    if job_record.output_video_path:
        out_vp = Path(job_record.output_video_path).expanduser().resolve()
        if out_vp.is_file() and out_vp.stat().st_size > 0:
            analyzed_asset = register_evidence_asset(
                db,
                asset_type=EvidenceType.ANALYZED_VIDEO.value,
                file_path=out_vp,
                display_name=f"{Path(job_record.source_filename).stem}-annotated.mp4",
                mime_type="video/mp4",
                is_original=False,
                parent_asset_id=orig_asset.id if orig_asset else None,
                source_id=media_source.id,
                job_id=job_record.id,
                start_timestamp_s=0.0,
                end_timestamp_s=job_record.video_duration_s,
                provenance="analysis_engine",
                idempotency_key=f"evidence:job:{job_record.id}:analyzed_video",
                created_by_id=job_record.user_id,
            )

    if job_record.results_json_path:
        res_jp = Path(job_record.results_json_path).expanduser().resolve()
        if res_jp.is_file() and res_jp.stat().st_size > 0:
            register_evidence_asset(
                db,
                asset_type=EvidenceType.ANALYSIS_JSON_EXPORT.value,
                file_path=res_jp,
                display_name=f"{Path(job_record.source_filename).stem}-results.json",
                mime_type="application/json",
                is_original=False,
                parent_asset_id=orig_asset.id if orig_asset else None,
                source_id=media_source.id,
                job_id=job_record.id,
                provenance="analysis_engine",
                idempotency_key=f"evidence:job:{job_record.id}:results_json",
                created_by_id=job_record.user_id,
            )

    # Create canonical MODEL_PROPOSED candidate Events from temporal summary
    prop = dict(job_record.proposed_events or {})
    created_events: list[Event] = []
    event_groups = [
        ("fire_temporal", prop.get("fire_events") or []),
        ("smoke_temporal", prop.get("smoke_events") or []),
        ("general_temporal", prop.get("general_events") or []),
    ]
    planned_event_keys: set[str] = set()
    for _, ev_list in event_groups:
        for ev_item in ev_list:
            if isinstance(ev_item, dict):
                cname = str(ev_item.get("class_name") or "object").strip().lower()
                s_sec = float(ev_item.get("start_seconds", 0.0))
                prop_id = str(ev_item.get("event_id") or f"{cname}_{s_sec:.3f}")
                planned_event_keys.add(f"event:job:{job_record.id}:{prop_id}")
    _prune_obsolete_unreviewed_job_events(
        db,
        job_record.id,
        keep_event_keys=planned_event_keys,
    )
    for ev_type, ev_list in event_groups:
        for ev_item in ev_list:
            if not isinstance(ev_item, dict):
                continue
            cname = str(ev_item.get("class_name") or "object").strip().lower()
            s_sec = float(ev_item.get("start_seconds", 0.0))
            e_sec = float(ev_item.get("end_seconds", s_sec))
            s_frm = int(ev_item["start_frame"]) if ev_item.get("start_frame") is not None else None
            e_frm = int(ev_item["end_frame"]) if ev_item.get("end_frame") is not None else None
            max_c = float(ev_item["max_confidence"]) if ev_item.get("max_confidence") is not None else None
            prop_id = str(ev_item.get("event_id") or f"{cname}_{s_sec:.3f}")

            matching_dets = [
                d
                for d in persisted_dets
                if d.class_name.strip().lower() == cname
                and d.source_timestamp_s is not None
                and (s_sec - 1e-4) <= float(d.source_timestamp_s) <= (e_sec + 1e-4)
            ]
            matching_tracks = [
                track_by_pk[det_to_track_id[d.id]]
                for d in matching_dets
                if d.id in det_to_track_id and det_to_track_id[d.id] in track_by_pk
            ]
            # Deduplicate tracks preserving order
            uniq_tracks = list({t.id: t for t in matching_tracks}.values())

            snap_for_ev = (
                snapshots_by_key.get("fire_smoke", primary_snap)
                if cname in {"fire", "smoke"}
                else snapshots_by_key.get("general", primary_snap)
            )
            s_pts = pts_by_frame[s_frm]["pts"] if (s_frm is not None and s_frm in pts_by_frame) else None
            e_pts = pts_by_frame[e_frm]["pts"] if (e_frm is not None and e_frm in pts_by_frame) else None
            sev = (
                "critical"
                if cname == "fire"
                else ("attention" if cname == "smoke" else "informational")
            )
            ev_occ = base_anchor + timedelta(seconds=max(0.0, s_sec))
            ev_end = base_anchor + timedelta(seconds=max(s_sec, e_sec))

            cand_ev = create_or_update_candidate_event(
                db,
                title=f"Proposed {cname} activity ({job_record.source_filename})",
                event_type=ev_type,
                origin=EventOrigin.MODEL_PROPOSED.value,
                status="proposed",
                severity=sev,
                object_class=cname,
                confidence=max_c,
                explanation=(
                    f"AI-proposed {cname} interval {s_sec:.2f}s–{e_sec:.2f}s "
                    f"({len(matching_dets)} detection(s), MODEL_PROPOSED — requires human verification)."
                ),
                source=media_source,
                job_id=job_record.id,
                site_id=media_source.site_id,
                area_id=media_source.area_id,
                site_zone_id=media_source.site_zone_id,
                camera_inventory_id=media_source.camera_inventory_id,
                camera_id=media_source.camera_id,
                model_id=snap_for_ev.model_id,
                model_snapshot_id=snap_for_ev.id,
                start_timestamp_s=s_sec,
                end_timestamp_s=e_sec,
                start_pts=s_pts,
                end_pts=e_pts,
                time_base_num=aligned_pts.get("time_base_num"),
                time_base_den=aligned_pts.get("time_base_den"),
                start_frame_index=s_frm,
                end_frame_index=e_frm,
                timestamp_quality=source_ts_quality,
                occurred_at=ev_occ,
                occurred_at_is_synthetic=is_synthetic_clock,
                ended_at=ev_end,
                detections=matching_dets,
                tracks=uniq_tracks,
                metadata_json={
                    "source_model": snap_for_ev.model_role,
                    "model_name": snap_for_ev.model_name,
                    "proposed_event_id": prop_id,
                    "persistence_ratio": ev_item.get("persistence_ratio"),
                    "source_filename": job_record.source_filename,
                },
                original_proposal_json=ev_item,
                idempotency_key=f"event:job:{job_record.id}:{prop_id}",
            )
            created_events.append(cand_ev)

            if analyzed_asset is not None:
                register_evidence_asset(
                    db,
                    asset_type=EvidenceType.ANALYZED_VIDEO.value,
                    storage_domain=analyzed_asset.storage_domain,
                    storage_key=analyzed_asset.storage_key,
                    display_name=analyzed_asset.display_name,
                    mime_type=analyzed_asset.mime_type,
                    file_size_bytes=analyzed_asset.file_size_bytes,
                    is_original=False,
                    parent_asset_id=orig_asset.id if orig_asset else None,
                    source_id=media_source.id,
                    job_id=job_record.id,
                    event_id=cand_ev.id,
                    start_timestamp_s=s_sec,
                    end_timestamp_s=e_sec,
                    provenance="analysis_engine",
                    idempotency_key=f"evidence:event:{cand_ev.id}:analyzed_video",
                    created_by_id=job_record.user_id,
                )

    # Stage all F02 entities before entering isolated F05 SAVEPOINT (VIMAS-AUD-FNC-002).
    db.flush()

    f05_status = "SKIPPED"
    f05_error: str | None = None
    f05_events_created = 0
    if media_source.camera_inventory_id or job_record.camera_inventory_id:
        try:
            from app.services.analytics.service import evaluate_recorded_job_analytics

            with db.begin_nested():
                f05_res = evaluate_recorded_job_analytics(
                    db,
                    job=job_record,
                    camera_inventory_id=job_record.camera_inventory_id or media_source.camera_inventory_id,
                )
                f05_events_created = int(f05_res.get("events_created") or 0)
            f05_status = "SUCCEEDED"
            if f05_events_created:
                logger.info(
                    "F05 recorded job %s derived %s analytics event(s)",
                    job_record.id,
                    f05_events_created,
                )
        except Exception as exc:
            from app.services.connectivity.security import redact_secrets

            f05_status = "FAILED"
            f05_error = redact_secrets(f"{type(exc).__name__}: {exc}")[:500]
            logger.exception(
                "F05 spatial analytics auto-evaluation failed for job %s (isolated via SAVEPOINT; F02 preserved)",
                job_record.id,
            )

    job_record.f02_ingested_at = utcnow()
    job_record.f02_ingest_status = "SUCCEEDED"
    job_record.f02_ingest_error = None
    job_record.f05_evaluation_status = f05_status
    job_record.f05_evaluation_error = f05_error
    db.flush()
    return {
        "source_id": media_source.id,
        "detections_count": len(persisted_dets),
        "tracks_count": len(tracks_map),
        "events_count": len(created_events),
        "f05_evaluation_status": f05_status,
        "f05_events_count": f05_events_created,
    }


def backfill_unindexed_completed_jobs(db: Session, *, limit: int = 100) -> dict[str, Any]:
    """Idempotently backfill existing completed ``VideoAnalysisJob`` rows with per-job isolation."""
    from app.services.connectivity.security import redact_secrets

    rows = list(
        db.scalars(
            select(VideoAnalysisJob)
            .where(
                VideoAnalysisJob.f02_ingested_at.is_(None),
                func.upper(VideoAnalysisJob.state) == "COMPLETED",
            )
            .order_by(VideoAnalysisJob.created_at.asc())
            .limit(limit)
        ).all()
    )
    jobs_synced = 0
    jobs_failed = 0
    failed_job_ids: list[str] = []
    total_dets = 0
    total_events = 0
    for row in rows:
        job_id = str(row.id)
        try:
            with db.begin_nested():
                summary = ingest_completed_video_analysis_job(db, row)
            db.commit()
            jobs_synced += 1
            total_dets += int(summary["detections_count"])
            total_events += int(summary["events_count"])
        except Exception as exc:
            err_msg = redact_secrets(f"{type(exc).__name__}: {exc}")[:500]
            logger.exception("F02 backfill failed for job %s (isolated; continuing batch)", job_id)
            jobs_failed += 1
            failed_job_ids.append(job_id)
            try:
                failed_row = db.get(VideoAnalysisJob, job_id)
                if failed_row is not None:
                    failed_row.f02_ingest_status = "FAILED"
                    failed_row.f02_ingest_error = err_msg
                    db.commit()
            except Exception:
                db.rollback()
                logger.exception("Could not persist FAILED backfill status for job %s", job_id)
    return {
        "jobs_synced": jobs_synced,
        "jobs_failed": jobs_failed,
        "failed_job_ids": failed_job_ids,
        "detections_persisted": total_dets,
        "events_persisted": total_events,
    }


# ---------------------------------------------------------------------------
# Live Monitoring Canonical Event-Driven Persistence Helper
# ---------------------------------------------------------------------------


def ingest_live_monitoring_trigger_observations(
    db: Session,
    *,
    camera: Camera,
    session_id: str,
    frame_sequence: int,
    frame_width: int,
    frame_height: int,
    observed_at: datetime,
    normalized_detections: list[dict[str, Any]],
    general_model_cfg: dict[str, Any] | None,
    fire_model_cfg: dict[str, Any] | None,
    triggers: list[Any],
    snapshot_file: Path | None,
) -> list[Event]:
    """Persist canonical MediaSource, ModelSnapshot, Detections, Tracks, Events, and Snapshot
    EvidenceAsset in a single bounded transaction when live-monitoring rules fire.
    """
    source = resolve_or_create_media_source(
        db,
        source_type=SourceType.LIVE_CAMERA.value,
        display_name=camera.name,
        width=frame_width,
        height=frame_height,
        timestamp_quality=TimestampQuality.LIVE_WALLCLOCK.value,
        site_id=camera.site_id,
        area_id=camera.area_id,
        site_zone_id=camera.site_zone_id,
        camera_inventory_id=camera.camera_inventory_id,
        camera_id=camera.id,
        metadata_json={"camera_location": camera.location, "camera_source_type": camera.source_type},
    )

    snapshots_by_key: dict[str, ModelSnapshot] = {}
    for cfg in (general_model_cfg, fire_model_cfg):
        if not cfg:
            continue
        wp = str(cfg.get("weights_path") or "")
        fmt = "onnx" if wp.lower().endswith(".onnx") else "pt"
        snap = resolve_or_create_model_snapshot(
            db,
            model_id=cfg.get("id"),
            model_name=str(cfg.get("name") or Path(wp).name or "YOLO"),
            model_role=str(cfg.get("role") or "general"),
            model_format=fmt,
            confidence_threshold=float(cfg.get("confidence", 0.35)),
            iou_threshold=float(cfg.get("iou", 0.45)),
            input_size=int(cfg.get("image_size", 640)),
        )
        snapshots_by_key[snap.model_role] = snap
        if snap.model_id:
            snapshots_by_key[snap.model_id] = snap

    default_snap = next(iter(snapshots_by_key.values())) if snapshots_by_key else resolve_or_create_model_snapshot(
        db,
        model_id=None,
        model_name="Live Detector",
        model_role="general",
        model_format="pt",
        confidence_threshold=0.35,
        iou_threshold=0.45,
    )

    prepared_dets: list[dict[str, Any]] = []
    for ord_idx, det in enumerate(normalized_detections):
        prepared_dets.append(
            {
                **det,
                "frame_width": frame_width,
                "frame_height": frame_height,
                "source_frame_index": frame_sequence,
                "timestamp_quality": TimestampQuality.LIVE_WALLCLOCK.value,
                "observed_at": observed_at,
                "processing_timestamp": observed_at,
                "detection_ordinal": ord_idx,
            }
        )

    batch_res = ingest_detection_batch(
        db,
        source=source,
        detections=prepared_dets,
        default_snapshot=default_snap,
        snapshots_by_key=snapshots_by_key,
        job_id=None,
        scope_prefix=f"live:{camera.id}:{session_id}:seq:{frame_sequence}",
        track_scope=f"live:{camera.id}:{session_id}",
        tracker_type="centroid_tracker",
        batch_size=200,
    )
    det_rows: list[Detection] = batch_res["detections"]
    tracks_map: dict[tuple[str, str], ObjectTrack] = batch_res["tracks"]

    created_events: list[Event] = []
    for trig_idx, trigger in enumerate(triggers):
        matched_idx = next(
            (
                i
                for i, d in enumerate(normalized_detections)
                if (
                    trigger.tracking_id is not None
                    and d.get("tracking_id") == trigger.tracking_id
                )
                or str(d.get("class_name", "")).lower() == trigger.object_class.lower()
            ),
            None,
        )
        matched_raw = normalized_detections[matched_idx] if matched_idx is not None else None
        matched_det_row = det_rows[matched_idx] if (matched_idx is not None and matched_idx < len(det_rows)) else None
        src_role = str(matched_raw.get("source_model") or "general") if matched_raw else "general"
        snap_used = snapshots_by_key.get(src_role, default_snap)
        active_weights = (
            fire_model_cfg["weights_path"]
            if src_role == "fire_smoke" and fire_model_cfg
            else (general_model_cfg["weights_path"] if general_model_cfg else None)
        )

        linked_dets = [matched_det_row] if matched_det_row is not None else list(det_rows)
        linked_tracks: list[ObjectTrack] = []
        if trigger.tracking_id is not None:
            tr_obj = tracks_map.get((src_role, str(trigger.tracking_id)))
            if tr_obj is not None:
                linked_tracks.append(tr_obj)

        ev = create_or_update_candidate_event(
            db,
            title=trigger.rule_name,
            event_type="rule_alert",
            origin=EventOrigin.RULE_ENGINE.value,
            status="new",
            severity=trigger.severity,
            object_class=trigger.object_class,
            confidence=trigger.confidence,
            explanation=trigger.explanation,
            source=source,
            rule_id=trigger.rule_id,
            site_id=source.site_id,
            area_id=source.area_id,
            site_zone_id=source.site_zone_id,
            camera_inventory_id=source.camera_inventory_id,
            camera_id=camera.id,
            model_id=snap_used.model_id,
            model_snapshot_id=snap_used.id,
            start_frame_index=frame_sequence,
            end_frame_index=frame_sequence,
            timestamp_quality=TimestampQuality.LIVE_WALLCLOCK.value,
            occurred_at=observed_at,
            snapshot_path=str(snapshot_file) if snapshot_file else None,
            detections=linked_dets,
            tracks=linked_tracks,
            metadata_json={
                "tracking_id": trigger.tracking_id,
                "source_model": src_role,
                "model_name": snap_used.model_name,
                "model_path": active_weights,
                "detections": normalized_detections,
            },
            idempotency_key=f"live_event:{camera.id}:{session_id}:seq:{frame_sequence}:r:{trigger.rule_id or trig_idx}",
        )
        created_events.append(ev)

        if snapshot_file is not None and snapshot_file.is_file():
            register_evidence_asset(
                db,
                asset_type=EvidenceType.SNAPSHOT_IMAGE.value,
                file_path=snapshot_file,
                display_name=snapshot_file.name,
                mime_type="image/jpeg",
                is_original=False,
                source_id=source.id,
                event_id=ev.id,
                detection_id=matched_det_row.id if matched_det_row else None,
                frame_index=frame_sequence,
                provenance="monitoring_service",
                idempotency_key=f"evidence:event:{ev.id}:snapshot",
            )

    db.flush()
    return created_events


# ---------------------------------------------------------------------------
# Serialization Helpers (Zero Raw Filesystem Paths Exposed!)
# ---------------------------------------------------------------------------


def serialize_media_source(src: MediaSource) -> dict[str, Any]:
    return {
        "id": src.id,
        "source_type": src.source_type,
        "display_name": src.display_name,
        "storage_domain": src.storage_domain,
        "original_uri": format_logical_uri(src.storage_domain, src.original_key),
        "processing_uri": (
            format_logical_uri(src.processing_domain, src.processing_key)
            if src.processing_domain and src.processing_key
            else None
        ),
        "is_normalized_derivative": src.is_normalized_derivative,
        "derivative_relationship": src.derivative_relationship,
        "original_sha256": src.original_sha256,
        "processing_sha256": src.processing_sha256,
        "file_size_bytes": src.file_size_bytes,
        "mime_type": src.mime_type,
        "container_format": src.container_format,
        "video_codec": src.video_codec,
        "duration_seconds": src.duration_seconds,
        "nominal_fps": src.nominal_fps,
        "declared_frame_count": src.declared_frame_count,
        "decoded_frame_count": src.decoded_frame_count,
        "width": src.width,
        "height": src.height,
        "time_base": (
            {"num": src.time_base_num, "den": src.time_base_den}
            if src.time_base_num and src.time_base_den
            else None
        ),
        "start_pts": src.start_pts,
        "start_time_s": src.start_time_s,
        "timestamp_quality": src.timestamp_quality,
        "timestamp_uncertain": is_timestamp_uncertain(src.timestamp_quality),
        "recording_started_at": src.recording_started_at.isoformat() if src.recording_started_at else None,
        "source_timezone": src.source_timezone,
        "dataset_clip_id": src.dataset_clip_id,
        "dataset_source_name": src.dataset_source_name,
        "source_recording_id": src.source_recording_id,
        "source_group_id": src.source_group_id,
        "site_id": src.site_id,
        "area_id": src.area_id,
        "site_zone_id": src.site_zone_id,
        "camera_inventory_id": src.camera_inventory_id,
        "camera_id": src.camera_id,
        "metadata": dict(src.metadata_json or {}),
        "created_at": src.created_at.isoformat() if src.created_at else None,
    }


def serialize_model_snapshot(snap: ModelSnapshot) -> dict[str, Any]:
    return {
        "id": snap.id,
        "snapshot_hash": snap.snapshot_hash,
        "model_id": snap.model_id,
        "model_name": snap.model_name,
        "model_role": snap.model_role,
        "task": snap.task,
        "model_format": snap.model_format,
        "architecture": snap.architecture,
        "precision": snap.precision,
        "model_version": snap.model_version,
        "model_sha256": snap.model_sha256,
        "class_map": dict(snap.class_map or {}),
        "input_size": snap.input_size,
        "confidence_threshold": snap.confidence_threshold,
        "iou_threshold": snap.iou_threshold,
        "sampling_fps": snap.sampling_fps,
        "preprocessing_version": snap.preprocessing_version,
        "postprocessing_version": snap.postprocessing_version,
        "config": dict(snap.config_json or {}),
        "created_at": snap.created_at.isoformat() if snap.created_at else None,
    }


def serialize_detection(
    det: Detection,
    *,
    snapshot: ModelSnapshot | None = None,
    tracker_track_id: str | None = None,
    track_id: str | None = None,
) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": det.id,
        "source_id": det.source_id,
        "job_id": det.job_id,
        "site_id": det.site_id,
        "area_id": det.area_id,
        "site_zone_id": det.site_zone_id,
        "camera_inventory_id": det.camera_inventory_id,
        "camera_id": det.camera_id,
        "model_id": det.model_id,
        "model_snapshot_id": det.model_snapshot_id,
        "model_role": det.model_role,
        "model_name": snapshot.model_name if snapshot else None,
        "class_id": det.class_id,
        "class_name": det.class_name,
        "confidence": det.confidence,
        "bbox_format": det.bbox_format,
        "bbox": {
            "x1": det.bbox_x1,
            "y1": det.bbox_y1,
            "x2": det.bbox_x2,
            "y2": det.bbox_y2,
        },
        "bbox_xyxy": (
            [det.bbox_px_x1, det.bbox_px_y1, det.bbox_px_x2, det.bbox_px_y2]
            if det.bbox_px_x1 is not None
            else None
        ),
        "frame_width": det.frame_width,
        "frame_height": det.frame_height,
        "transform_metadata": dict(det.transform_metadata or {}),
        "source_frame_index": det.source_frame_index,
        "source_pts": det.source_pts,
        "time_base": (
            {"num": det.time_base_num, "den": det.time_base_den}
            if det.time_base_num and det.time_base_den
            else None
        ),
        "source_timestamp_s": det.source_timestamp_s,
        "timestamp_quality": det.timestamp_quality,
        "timestamp_uncertain": is_timestamp_uncertain(det.timestamp_quality),
        "observed_at": det.observed_at.isoformat() if det.observed_at else None,
        "occurred_at_is_synthetic": bool(getattr(det, "occurred_at_is_synthetic", False)),
        "processing_timestamp": (
            det.processing_timestamp.isoformat() if det.processing_timestamp else None
        ),
        "inference_status": det.inference_status,
        "is_superseded": det.is_superseded,
        "track_id": track_id,
        "tracker_track_id": tracker_track_id,
    }
    if snapshot is not None:
        out["model_snapshot"] = serialize_model_snapshot(snapshot)
    return out


def serialize_track(
    tr: ObjectTrack,
    *,
    observations: list[TrackObservation] | None = None,
) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": tr.id,
        "track_scope": tr.track_scope,
        "tracker_track_id": tr.tracker_track_id,
        "tracker_type": tr.tracker_type,
        "scope_notice": "Session/camera-scoped association only; does not represent cross-camera real-world identity.",
        "source_id": tr.source_id,
        "job_id": tr.job_id,
        "site_id": tr.site_id,
        "area_id": tr.area_id,
        "site_zone_id": tr.site_zone_id,
        "camera_inventory_id": tr.camera_inventory_id,
        "camera_id": tr.camera_id,
        "model_id": tr.model_id,
        "model_snapshot_id": tr.model_snapshot_id,
        "model_role": tr.model_role,
        "class_id": tr.class_id,
        "class_name": tr.class_name,
        "lifecycle_state": tr.lifecycle_state,
        "first_frame_index": tr.first_frame_index,
        "last_frame_index": tr.last_frame_index,
        "first_pts": tr.first_pts,
        "last_pts": tr.last_pts,
        "first_timestamp_s": tr.first_timestamp_s,
        "last_timestamp_s": tr.last_timestamp_s,
        "first_observed_at": tr.first_observed_at.isoformat() if tr.first_observed_at else None,
        "last_observed_at": tr.last_observed_at.isoformat() if tr.last_observed_at else None,
        "observation_count": tr.observation_count,
        "max_confidence": tr.max_confidence,
        "mean_confidence": tr.mean_confidence,
        "summary": dict(tr.summary_json or {}),
        "created_at": tr.created_at.isoformat() if tr.created_at else None,
    }
    if observations is not None:
        out["observations"] = [
            {
                "id": obs.id,
                "track_id": obs.track_id,
                "detection_id": obs.detection_id,
                "sequence_index": obs.sequence_index,
                "source_frame_index": obs.source_frame_index,
                "source_pts": obs.source_pts,
                "source_timestamp_s": obs.source_timestamp_s,
                "observed_at": obs.observed_at.isoformat() if obs.observed_at else None,
                "bbox": {
                    "x1": obs.bbox_x1,
                    "y1": obs.bbox_y1,
                    "x2": obs.bbox_x2,
                    "y2": obs.bbox_y2,
                },
                "centroid": {"x": obs.centroid_x, "y": obs.centroid_y},
                "confidence": obs.confidence,
                "velocity": obs.velocity_json,
            }
            for obs in observations
        ]
    return out


def serialize_evidence_asset(asset: EvidenceAsset) -> dict[str, Any]:
    return {
        "id": asset.id,
        "asset_type": asset.asset_type,
        "mime_type": asset.mime_type,
        "display_name": asset.display_name,
        "storage_domain": asset.storage_domain,
        "logical_uri": format_logical_uri(asset.storage_domain, asset.storage_key),
        "content_url": f"/api/observations/evidence/{asset.id}/content",
        "file_size_bytes": asset.file_size_bytes,
        "sha256": asset.sha256,
        "integrity_status": getattr(asset, "integrity_status", "UNVERIFIED"),
        "integrity_verified_at": (
            asset.integrity_verified_at.isoformat()
            if getattr(asset, "integrity_verified_at", None) is not None
            else None
        ),
        "is_original": asset.is_original,
        "parent_asset_id": asset.parent_asset_id,
        "source_id": asset.source_id,
        "job_id": asset.job_id,
        "event_id": asset.event_id,
        "detection_id": asset.detection_id,
        "start_timestamp_s": asset.start_timestamp_s,
        "end_timestamp_s": asset.end_timestamp_s,
        "frame_index": asset.frame_index,
        "provenance": asset.provenance,
        "contains_plate_pii": bool(getattr(asset, "contains_plate_pii", False)),
        "metadata": dict(asset.metadata_json or {}),
        "created_at": asset.created_at.isoformat() if asset.created_at else None,
    }


def serialize_review_record(
    rev: ReviewRecord,
    *,
    reviewer_user: User | None = None,
) -> dict[str, Any]:
    return {
        "id": rev.id,
        "target_type": rev.target_type,
        "target_id": rev.target_id,
        "event_id": rev.event_id,
        "detection_id": rev.detection_id,
        "track_id": rev.track_id,
        "job_id": rev.job_id,
        "source_id": rev.source_id,
        "reviewer_id": rev.reviewer_id,
        "reviewer_name": reviewer_user.name if reviewer_user else None,
        "reviewer_email": reviewer_user.email if reviewer_user else None,
        "action": rev.action,
        "previous_state": dict(rev.previous_state_json or {}),
        "new_state": dict(rev.new_state_json or {}),
        "notes": rev.notes,
        "audit_log_id": rev.audit_log_id,
        "created_at": rev.created_at.isoformat() if rev.created_at else None,
    }


def _sanitize_event_metadata(meta: dict[str, Any] | None) -> dict[str, Any]:
    """Strip any internal server filesystem paths from legacy ``Event.metadata_json``."""
    cleaned: dict[str, Any] = {}
    for k, v in (meta or {}).items():
        if k == "model_path" and isinstance(v, str):
            cleaned["model_artifact_name"] = Path(v).name
            continue
        cleaned[k] = v
    return cleaned


def serialize_event_summary(
    ev: Event,
    *,
    detections_count: int = 0,
    tracks_count: int = 0,
    evidence_count: int = 0,
    reviews_count: int = 0,
    site_name: str | None = None,
    area_name: str | None = None,
    zone_name: str | None = None,
    camera_name: str | None = None,
    source_display_name: str | None = None,
    source_timezone: str | None = None,
) -> dict[str, Any]:
    stamp = ev.occurred_at.isoformat()
    has_snapshot = bool(ev.snapshot_path)
    has_clip = bool(ev.clip_path)
    return {
        "id": ev.id,
        "camera_id": ev.camera_id,
        "camera_inventory_id": ev.camera_inventory_id,
        "camera_name": camera_name,
        "site_id": ev.site_id,
        "site_name": site_name,
        "area_id": ev.area_id,
        "area_name": area_name,
        "site_zone_id": ev.site_zone_id,
        "zone_name": zone_name,
        "runtime_zone_id": ev.runtime_zone_id,
        "source_id": ev.source_id,
        "source_display_name": source_display_name,
        "source_timezone": source_timezone,
        "job_id": ev.job_id,
        "rule_id": ev.rule_id,
        "model_id": ev.model_id,
        "model_snapshot_id": ev.model_snapshot_id,
        "event_type": ev.event_type,
        "origin": ev.origin,
        "provenance_status": ev.provenance_status,
        "effective_review_status": ev.effective_review_status,
        "object_class": ev.object_class,
        "confidence": ev.confidence,
        "severity": ev.severity,
        "title": ev.title,
        "explanation": ev.explanation,
        "description": ev.explanation,
        "status": ev.status,
        "lifecycle_state": canonical_event_lifecycle(ev.status),
        "has_snapshot": has_snapshot,
        "has_clip": has_clip,
        # Backward-compatible boolean/token indicators without leaking raw absolute disk paths
        "snapshot_path": f"/api/events/{ev.id}/evidence/snapshot" if has_snapshot else None,
        "clip_path": f"/api/events/{ev.id}/evidence/clip" if has_clip else None,
        "metadata": _sanitize_event_metadata(ev.metadata_json),
        "original_proposal": dict(ev.original_proposal_json or {}),
        "is_demo": ev.is_demo,
        "start_pts": ev.start_pts,
        "end_pts": ev.end_pts,
        "time_base": (
            {"num": ev.time_base_num, "den": ev.time_base_den}
            if ev.time_base_num and ev.time_base_den
            else None
        ),
        "start_timestamp_s": ev.start_timestamp_s,
        "end_timestamp_s": ev.end_timestamp_s,
        "start_frame_index": ev.start_frame_index,
        "end_frame_index": ev.end_frame_index,
        "timestamp_quality": ev.timestamp_quality,
        "timestamp_uncertain": is_timestamp_uncertain(ev.timestamp_quality),
        "occurred_at": stamp,
        "occurred_at_is_synthetic": bool(getattr(ev, "occurred_at_is_synthetic", False)),
        "legal_hold": bool(getattr(ev, "legal_hold", False)),
        "ended_at": ev.ended_at.isoformat() if ev.ended_at else None,
        "timestamp": stamp,
        "created_at": stamp,
        "updated_at": ev.updated_at.isoformat() if ev.updated_at else stamp,
        "acknowledged_at": ev.acknowledged_at.isoformat() if ev.acknowledged_at else None,
        "detections_count": detections_count,
        "tracks_count": tracks_count,
        "evidence_count": evidence_count + (1 if has_snapshot else 0) + (1 if has_clip else 0)
        if evidence_count == 0
        else evidence_count,
        "reviews_count": reviews_count,
    }


# ---------------------------------------------------------------------------
# Paginated Query Services (Batched Eager Joins / Zero N+1)
# ---------------------------------------------------------------------------


def query_detections(
    db: Session,
    *,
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
    min_confidence: float | None = None,
    max_confidence: float | None = None,
    from_time: datetime | None = None,
    to_time: datetime | None = None,
    min_timestamp_s: float | None = None,
    max_timestamp_s: float | None = None,
    include_superseded: bool = False,
    limit: int = 100,
    offset: int = 0,
    viewer_user: User | None = None,
) -> dict[str, Any]:
    if from_time and to_time and ensure_utc(from_time) > ensure_utc(to_time):
        raise ValueError("from_time must be <= to_time.")
    if min_timestamp_s is not None and max_timestamp_s is not None and min_timestamp_s > max_timestamp_s:
        raise ValueError("min_timestamp_s must be <= max_timestamp_s.")
    if min_confidence is not None and max_confidence is not None and min_confidence > max_confidence:
        raise ValueError("min_confidence must be <= max_confidence.")

    conds = []
    vis_cond = visible_detection_condition(viewer_user)
    if vis_cond is not None:
        conds.append(vis_cond)
    if not include_superseded:
        conds.append(Detection.is_superseded.is_(False))
    if source_id:
        conds.append(Detection.source_id == source_id)
    if job_id:
        conds.append(Detection.job_id == job_id)
    if camera_id:
        conds.append(
            or_(Detection.camera_id == camera_id, Detection.camera_inventory_id == camera_id)
        )
    if site_id:
        conds.append(Detection.site_id == site_id)
    if area_id:
        conds.append(Detection.area_id == area_id)
    if zone_id:
        conds.append(Detection.site_zone_id == zone_id)
    if class_name:
        conds.append(func.lower(Detection.class_name) == class_name.strip().lower())
    if class_id is not None:
        conds.append(Detection.class_id == int(class_id))
    if model_id:
        conds.append(Detection.model_id == model_id)
    if model_role:
        conds.append(Detection.model_role == model_role.strip().lower())
    if min_confidence is not None:
        conds.append(Detection.confidence >= float(min_confidence))
    if max_confidence is not None:
        conds.append(Detection.confidence <= float(max_confidence))
    if from_time:
        conds.append(Detection.observed_at >= ensure_utc(from_time))
    if to_time:
        conds.append(Detection.observed_at <= ensure_utc(to_time))
    if min_timestamp_s is not None:
        conds.append(Detection.source_timestamp_s >= float(min_timestamp_s))
    if max_timestamp_s is not None:
        conds.append(Detection.source_timestamp_s <= float(max_timestamp_s))

    total = int(
        db.scalar(select(func.count()).select_from(Detection).where(*conds)) or 0
    )
    rows = list(
        db.scalars(
            select(Detection)
            .where(*conds)
            .order_by(
                Detection.source_timestamp_s.asc().nulls_last(),
                Detection.observed_at.desc(),
                Detection.id.asc(),
            )
            .offset(offset)
            .limit(limit)
        ).all()
    )

    snap_ids = {r.model_snapshot_id for r in rows if r.model_snapshot_id}
    snaps = (
        {s.id: s for s in db.scalars(select(ModelSnapshot).where(ModelSnapshot.id.in_(snap_ids))).all()}
        if snap_ids
        else {}
    )

    det_ids = [r.id for r in rows]
    track_info_by_det: dict[str, tuple[str, str]] = {}
    if det_ids:
        for det_pk, tr_pk, tr_label in db.execute(
            select(
                TrackObservation.detection_id,
                ObjectTrack.id,
                ObjectTrack.tracker_track_id,
            )
            .join(ObjectTrack, ObjectTrack.id == TrackObservation.track_id)
            .where(TrackObservation.detection_id.in_(det_ids))
        ).all():
            track_info_by_det[str(det_pk)] = (str(tr_pk), str(tr_label))

    items = []
    for r in rows:
        tr_pair = track_info_by_det.get(r.id)
        items.append(
            serialize_detection(
                r,
                snapshot=snaps.get(r.model_snapshot_id),
                track_id=tr_pair[0] if tr_pair else None,
                tracker_track_id=tr_pair[1] if tr_pair else None,
            )
        )

    return {"items": items, "total": total, "limit": limit, "offset": offset}


def get_detection_detail(db: Session, detection_id: str) -> dict[str, Any]:
    det = db.get(Detection, detection_id)
    if det is None:
        raise LookupError("Detection not found.")
    snap = db.get(ModelSnapshot, det.model_snapshot_id) if det.model_snapshot_id else None
    src = db.get(MediaSource, det.source_id) if det.source_id else None

    obs_row = db.execute(
        select(TrackObservation, ObjectTrack)
        .join(ObjectTrack, ObjectTrack.id == TrackObservation.track_id)
        .where(TrackObservation.detection_id == det.id)
    ).first()
    tr_pk = obs_row[1].id if obs_row else None
    tr_tid = obs_row[1].tracker_track_id if obs_row else None

    evidence = list(
        db.scalars(
            select(EvidenceAsset).where(
                or_(
                    EvidenceAsset.detection_id == det.id,
                    (EvidenceAsset.job_id == det.job_id) if det.job_id else False,
                )
            )
        ).all()
    )
    reviews = list(
        db.scalars(
            select(ReviewRecord)
            .where(ReviewRecord.detection_id == det.id)
            .order_by(ReviewRecord.created_at.asc())
        ).all()
    )
    user_ids = {r.reviewer_id for r in reviews if r.reviewer_id}
    users = (
        {u.id: u for u in db.scalars(select(User).where(User.id.in_(user_ids))).all()}
        if user_ids
        else {}
    )

    data = serialize_detection(det, snapshot=snap, track_id=tr_pk, tracker_track_id=tr_tid)
    data["source"] = serialize_media_source(src) if src else None
    data["track"] = serialize_track(obs_row[1]) if obs_row else None
    data["evidence_assets"] = [serialize_evidence_asset(a) for a in evidence]
    data["reviews"] = [serialize_review_record(r, reviewer_user=users.get(r.reviewer_id or "")) for r in reviews]
    return data


def query_tracks(
    db: Session,
    *,
    source_id: str | None = None,
    job_id: str | None = None,
    camera_id: str | None = None,
    site_id: str | None = None,
    zone_id: str | None = None,
    class_name: str | None = None,
    model_role: str | None = None,
    limit: int = 100,
    offset: int = 0,
    viewer_user: User | None = None,
) -> dict[str, Any]:
    conds: list[Any] = [ObjectTrack.lifecycle_state != "SUPERSEDED"]
    vis_cond = visible_track_condition(viewer_user)
    if vis_cond is not None:
        conds.append(vis_cond)
    if source_id:
        conds.append(ObjectTrack.source_id == source_id)
    if job_id:
        conds.append(ObjectTrack.job_id == job_id)
    if camera_id:
        conds.append(
            or_(ObjectTrack.camera_id == camera_id, ObjectTrack.camera_inventory_id == camera_id)
        )
    if site_id:
        conds.append(ObjectTrack.site_id == site_id)
    if zone_id:
        conds.append(ObjectTrack.site_zone_id == zone_id)
    if class_name:
        conds.append(func.lower(ObjectTrack.class_name) == class_name.strip().lower())
    if model_role:
        conds.append(ObjectTrack.model_role == model_role.strip().lower())

    total = int(db.scalar(select(func.count()).select_from(ObjectTrack).where(*conds)) or 0)
    rows = list(
        db.scalars(
            select(ObjectTrack)
            .where(*conds)
            .order_by(ObjectTrack.first_timestamp_s.asc().nulls_last(), ObjectTrack.created_at.desc())
            .offset(offset)
            .limit(limit)
        ).all()
    )
    return {
        "items": [serialize_track(r) for r in rows],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


def get_track_detail(db: Session, track_id: str) -> dict[str, Any]:
    tr = db.get(ObjectTrack, track_id)
    if tr is None:
        raise LookupError("Track not found.")
    observations = list(
        db.scalars(
            select(TrackObservation)
            .where(TrackObservation.track_id == tr.id)
            .order_by(TrackObservation.sequence_index.asc())
        ).all()
    )
    reviews = list(
        db.scalars(
            select(ReviewRecord)
            .where(ReviewRecord.track_id == tr.id)
            .order_by(ReviewRecord.created_at.asc())
        ).all()
    )
    user_ids = {r.reviewer_id for r in reviews if r.reviewer_id}
    users = (
        {u.id: u for u in db.scalars(select(User).where(User.id.in_(user_ids))).all()}
        if user_ids
        else {}
    )
    data = serialize_track(tr, observations=observations)
    data["reviews"] = [serialize_review_record(r, reviewer_user=users.get(r.reviewer_id or "")) for r in reviews]
    return data


def query_events_enriched(
    db: Session,
    *,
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
    limit: int = 100,
    offset: int = 0,
    viewer_user: User | None = None,
) -> dict[str, Any]:
    """Query candidate/rule events with batched counts and F01 names (zero N+1 queries)."""
    if from_date and to_date and ensure_utc(from_date) > ensure_utc(to_date):
        raise ValueError("from_date must be <= to_date.")

    conds = []
    vis_cond = visible_event_condition(viewer_user)
    if vis_cond is not None:
        conds.append(vis_cond)
    if camera_id:
        conds.append(or_(Event.camera_id == camera_id, Event.camera_inventory_id == camera_id))
    if site_id:
        conds.append(Event.site_id == site_id)
    if area_id:
        conds.append(Event.area_id == area_id)
    if zone_id:
        conds.append(or_(Event.site_zone_id == zone_id, Event.runtime_zone_id == zone_id))
    if source_id:
        conds.append(Event.source_id == source_id)
    if job_id:
        conds.append(Event.job_id == job_id)
    if model_id:
        conds.append(Event.model_id == model_id)
    if event_type:
        conds.append(Event.event_type == event_type.strip())
    if object_class:
        conds.append(func.lower(Event.object_class) == object_class.strip().lower())
    if origin:
        conds.append(Event.origin == origin.strip())
    if severity:
        conds.append(Event.severity == severity.strip())
    if status:
        norm_st = status.strip().lower()
        if norm_st == "proposed":
            conds.append(Event.status.in_(["proposed", "new"]))
        elif norm_st == "closed":
            conds.append(Event.status.in_(["closed", "resolved"]))
        else:
            conds.append(Event.status == norm_st)
    if review_status:
        conds.append(Event.effective_review_status == review_status.strip().upper())
    if provenance_status:
        conds.append(Event.provenance_status == provenance_status.strip().upper())
    if from_date:
        conds.append(Event.occurred_at >= ensure_utc(from_date))
    if to_date:
        conds.append(Event.occurred_at <= ensure_utc(to_date))
    if search:
        from app.core.sql_safety import LIKE_ESCAPE_CHAR, like_contains

        pattern = like_contains(search.strip())
        conds.append(
            or_(
                Event.title.ilike(pattern, escape=LIKE_ESCAPE_CHAR),
                Event.explanation.ilike(pattern, escape=LIKE_ESCAPE_CHAR),
            )
        )

    total = int(db.scalar(select(func.count()).select_from(Event).where(*conds)) or 0)
    events = list(
        db.scalars(
            select(Event)
            .where(*conds)
            .order_by(Event.occurred_at.desc(), Event.id.asc())
            .offset(offset)
            .limit(limit)
        ).all()
    )

    if not events:
        return {"items": [], "total": total, "limit": limit, "offset": offset}

    ev_ids = [e.id for e in events]
    det_counts = dict(
        db.execute(
            select(EventDetection.event_id, func.count())
            .where(EventDetection.event_id.in_(ev_ids))
            .group_by(EventDetection.event_id)
        ).all()
    )
    tr_counts = dict(
        db.execute(
            select(EventTrack.event_id, func.count())
            .where(EventTrack.event_id.in_(ev_ids))
            .group_by(EventTrack.event_id)
        ).all()
    )
    evd_counts = dict(
        db.execute(
            select(EvidenceAsset.event_id, func.count())
            .where(EvidenceAsset.event_id.in_(ev_ids))
            .group_by(EvidenceAsset.event_id)
        ).all()
    )
    rev_counts = dict(
        db.execute(
            select(ReviewRecord.event_id, func.count())
            .where(ReviewRecord.event_id.in_(ev_ids))
            .group_by(ReviewRecord.event_id)
        ).all()
    )

    site_ids = {e.site_id for e in events if e.site_id}
    area_ids = {e.area_id for e in events if e.area_id}
    zone_ids = {e.site_zone_id for e in events if e.site_zone_id}
    cam_ids = {e.camera_id for e in events if e.camera_id}
    cinv_ids = {e.camera_inventory_id for e in events if e.camera_inventory_id}
    src_ids = {e.source_id for e in events if e.source_id}

    sites_map = {s.id: s.name for s in db.scalars(select(Site).where(Site.id.in_(site_ids))).all()} if site_ids else {}
    areas_map = {a.id: a.name for a in db.scalars(select(SiteArea).where(SiteArea.id.in_(area_ids))).all()} if area_ids else {}
    zones_map = {z.id: z.name for z in db.scalars(select(SiteZone).where(SiteZone.id.in_(zone_ids))).all()} if zone_ids else {}
    cams_map = {c.id: c.name for c in db.scalars(select(Camera).where(Camera.id.in_(cam_ids))).all()} if cam_ids else {}
    cinvs_map = {c.id: c.name for c in db.scalars(select(CameraInventory).where(CameraInventory.id.in_(cinv_ids))).all()} if cinv_ids else {}
    srcs_map = {s.id: s for s in db.scalars(select(MediaSource).where(MediaSource.id.in_(src_ids))).all()} if src_ids else {}

    items = []
    for e in events:
        src_obj = srcs_map.get(e.source_id or "")
        cam_label = cams_map.get(e.camera_id or "") or cinvs_map.get(e.camera_inventory_id or "")
        from app.services.vehicles.privacy import redact_event_dict_for_user

        items.append(
            redact_event_dict_for_user(
                serialize_event_summary(
                    e,
                    detections_count=int(det_counts.get(e.id, 0)),
                    tracks_count=int(tr_counts.get(e.id, 0)),
                    evidence_count=int(evd_counts.get(e.id, 0)),
                    reviews_count=int(rev_counts.get(e.id, 0)),
                    site_name=sites_map.get(e.site_id or ""),
                    area_name=areas_map.get(e.area_id or ""),
                    zone_name=zones_map.get(e.site_zone_id or ""),
                    camera_name=cam_label,
                    source_display_name=src_obj.display_name if src_obj else None,
                    source_timezone=src_obj.source_timezone if src_obj else None,
                ),
                viewer_user,
            )
        )

    return {"items": items, "total": total, "limit": limit, "offset": offset}


def get_event_detail_enriched(
    db: Session,
    event_id: str,
    *,
    detections_limit: int = 50,
    detections_offset: int = 0,
    viewer_user: User | None = None,
) -> dict[str, Any]:
    ev = db.get(Event, event_id)
    if ev is None:
        raise LookupError("Event not found.")

    total_linked_dets = int(
        db.scalar(
            select(func.count())
            .select_from(EventDetection)
            .where(EventDetection.event_id == ev.id)
        )
        or 0
    )
    linked_det_rows = list(
        db.scalars(
            select(Detection)
            .join(EventDetection, EventDetection.detection_id == Detection.id)
            .where(EventDetection.event_id == ev.id)
            .order_by(Detection.source_timestamp_s.asc().nulls_last(), Detection.observed_at.asc())
            .offset(detections_offset)
            .limit(detections_limit)
        ).all()
    )
    snap_ids = {d.model_snapshot_id for d in linked_det_rows if d.model_snapshot_id}
    if ev.model_snapshot_id:
        snap_ids.add(ev.model_snapshot_id)
    snaps = (
        {s.id: s for s in db.scalars(select(ModelSnapshot).where(ModelSnapshot.id.in_(snap_ids))).all()}
        if snap_ids
        else {}
    )

    linked_tracks = list(
        db.scalars(
            select(ObjectTrack)
            .join(EventTrack, EventTrack.track_id == ObjectTrack.id)
            .where(EventTrack.event_id == ev.id)
            .order_by(ObjectTrack.first_timestamp_s.asc().nulls_last())
        ).all()
    )

    ev_conds = [EvidenceAsset.event_id == ev.id]
    if ev.job_id:
        ev_conds.append(
            (EvidenceAsset.job_id == ev.job_id) & (EvidenceAsset.event_id.is_(None))
        )
    evidence = list(
        db.scalars(
            select(EvidenceAsset)
            .where(or_(*ev_conds))
            .order_by(EvidenceAsset.is_original.desc(), EvidenceAsset.created_at.asc())
        ).all()
    )

    reviews = list(
        db.scalars(
            select(ReviewRecord)
            .where(ReviewRecord.event_id == ev.id)
            .order_by(ReviewRecord.created_at.asc())
        ).all()
    )
    user_ids = {r.reviewer_id for r in reviews if r.reviewer_id}
    users = (
        {u.id: u for u in db.scalars(select(User).where(User.id.in_(user_ids))).all()}
        if user_ids
        else {}
    )

    site_obj = db.get(Site, ev.site_id) if ev.site_id else None
    area_obj = db.get(SiteArea, ev.area_id) if ev.area_id else None
    zone_obj = db.get(SiteZone, ev.site_zone_id) if ev.site_zone_id else None
    cam_obj = db.get(Camera, ev.camera_id) if ev.camera_id else None
    cinv_obj = db.get(CameraInventory, ev.camera_inventory_id) if ev.camera_inventory_id else None
    src_obj = db.get(MediaSource, ev.source_id) if ev.source_id else None

    summary = serialize_event_summary(
        ev,
        detections_count=total_linked_dets,
        tracks_count=len(linked_tracks),
        evidence_count=len(evidence),
        reviews_count=len(reviews),
        site_name=site_obj.name if site_obj else None,
        area_name=area_obj.name if area_obj else None,
        zone_name=zone_obj.name if zone_obj else None,
        camera_name=(cam_obj.name if cam_obj else None) or (cinv_obj.name if cinv_obj else None),
        source_display_name=src_obj.display_name if src_obj else None,
        source_timezone=(src_obj.source_timezone if src_obj else None) or (site_obj.timezone if site_obj else None),
    )
    summary["source"] = serialize_media_source(src_obj) if src_obj else None
    summary["model_snapshot"] = (
        serialize_model_snapshot(snaps[ev.model_snapshot_id])
        if ev.model_snapshot_id and ev.model_snapshot_id in snaps
        else None
    )
    summary["detections"] = {
        "items": [
            serialize_detection(d, snapshot=snaps.get(d.model_snapshot_id))
            for d in linked_det_rows
        ],
        "total": total_linked_dets,
        "limit": detections_limit,
        "offset": detections_offset,
    }
    summary["tracks"] = [serialize_track(t) for t in linked_tracks]
    summary["evidence_assets"] = [serialize_evidence_asset(a) for a in evidence]
    summary["reviews"] = [
        serialize_review_record(r, reviewer_user=users.get(r.reviewer_id or ""))
        for r in reviews
    ]
    from app.services.vehicles.privacy import redact_event_dict_for_user

    return redact_event_dict_for_user(summary, viewer_user)
