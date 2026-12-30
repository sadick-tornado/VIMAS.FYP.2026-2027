"""Authenticated multi-model video analysis, batch upload, Phase 5F dataset import,
persistent FIFO queue control, human review, and Phase 5F export endpoints.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import logging
from pathlib import Path
from typing import Any, Literal
from urllib.parse import quote
from uuid import uuid4

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    UploadFile,
)
from fastapi.responses import (
    FileResponse,
    JSONResponse,
    StreamingResponse,
)
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.dependencies import current_user
from app.api.routes.models import model_dict
from app.core.ai_containment import (
    assert_vehicledino_allowed_if_requested,
    build_ai_containment_summary,
    resolve_effective_make_model_enabled,
)
from app.core.config import settings
from app.core.http_safety import build_content_disposition
from app.core.permissions import require_permission
from app.services.ai.offline_env import validate_vehicle_ocr_model
from app.services.auth_sessions import authenticate_live_principal, authenticate_media_request
from app.database.models import Event, EvidenceAsset, MediaSource, ReviewRecord, ModelConfig, User, VideoAnalysisJob
from app.database.session import SessionLocal, get_db
from app.services.observations.service import (
    ReviewAction,
    ReviewTargetType,
    append_human_review,
    ingest_completed_video_analysis_job,
    query_events_enriched,
    query_tracks,
    serialize_evidence_asset,
    serialize_media_source,
    serialize_review_record,
    validate_f01_context,
)
from app.services.ai.model_integrity import PICKLE_SUFFIXES
from app.services.ai.onnx_worker import sha256_file
from app.services.analysis.dataset_import import (
    DatasetImportError,
    DatasetPathSecurityError,
    is_contained_in_dataset_root,
    load_phase5f_catalogue,
    resolve_catalogue_selection,
)
from app.services.analysis.engine import EngineModelSpec
from app.services.analysis.wall_query import (
    AnalysisWallQueryRequest,
    query_analysis_wall_videos,
)
from app.services.analysis.contextual_feed import build_contextual_video_feed
from app.services.analysis.thumbnails import (
    extract_video_opening_thumbnail,
    pick_job_video_for_thumbnail,
)
from app.services.analysis.jobs import (
    AnalysisJob,
    analysis_manager,
    is_active_status,
    is_terminal_status,
)
from app.services.analysis.media import (
    MediaToolUnavailable,
    VideoNormalizationError,
    check_available_disk_space,
    ensure_browser_playable_preview,
    probe_video_metadata,
    require_media_tools,
)
from app.services.analysis.phase5f_export import build_phase5f_job_export

router = APIRouter(
    prefix="/api/analysis",
    tags=["video analysis"],
)

logger = logging.getLogger(__name__)

UPLOAD_CHUNK_SIZE = 1024 * 1024
SAMPLING_RATE_PRESETS = (0.5, 1.0, 2.0, 5.0, 0.0)


# ---------------------------------------------------------------------------
# Request Schemas
# ---------------------------------------------------------------------------

class DatasetImportRequest(BaseModel):
    selectors: list[str] = Field(min_length=1, max_length=100)
    model_id: str | None = None
    model_ids: list[str] | None = None
    sampling_fps: float | None = None
    confidence: float | None = Field(default=None, ge=0.01, le=1.0)
    batch_name: str | None = Field(default=None, max_length=200)
    site_id: str | None = None
    area_id: str | None = None
    site_zone_id: str | None = None
    camera_inventory_id: str | None = None
    camera_id: str | None = None
    auto_start: bool = True


class HumanReviewEventInput(BaseModel):
    event_id: str | None = None
    class_name: Literal["fire", "smoke"]
    start_seconds: float = Field(ge=0.0)
    end_seconds: float = Field(ge=0.0)
    review_status: Literal["HUMAN_VERIFIED", "REJECTED", "UNCERTAIN"] = "HUMAN_VERIFIED"
    provenance: str = "human_reviewer"
    source_proposed_event_id: str | None = None
    confidence: float | str | None = "high"
    notes: str | None = None


class HumanReviewUpdateRequest(BaseModel):
    video_classification: Literal[
        "fire_only",
        "smoke_only",
        "both",
        "negative",
        "hard_negative",
        "uncertain",
    ] | None = None
    review_status: Literal[
        "UNREVIEWED",
        "IN_REVIEW",
        "HUMAN_REVIEWED",
        "HUMAN_VERIFIED",
        "UNCERTAIN",
    ] = "HUMAN_REVIEWED"
    timestamps_verified: bool = False
    notes: str | None = Field(default=None, max_length=4000)
    events: list[HumanReviewEventInput] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Serialization & Model Resolution Helpers
# ---------------------------------------------------------------------------

def job_dict(
    job: AnalysisJob,
    include_results: bool = False,
) -> dict[str, Any]:
    """Serialize an ``AnalysisJob`` to an enriched, backward-compatible API response."""
    output_path = analysis_manager.output_video_path(job)
    output_available = output_path.is_file() and output_path.stat().st_size > 0

    frames_with_dets = sum(
        1 for item in (job.results or []) if isinstance(item, dict) and item.get("detections")
    )
    total_dets = sum(
        len(item.get("detections") or [])
        for item in (job.results or [])
        if isinstance(item, dict)
    )

    def _safe_media_ref(raw_path: str | None) -> str | None:
        """Convert absolute host paths into storage-relative keys or basenames (SEC-016)."""
        if not raw_path:
            return None
        p = Path(str(raw_path))
        try:
            storage_root = settings.storage_dir.expanduser().resolve()
            resolved = p.expanduser().resolve()
            if resolved != storage_root and storage_root in resolved.parents:
                return resolved.relative_to(storage_root).as_posix()
        except Exception:
            pass
        return p.name

    def _sanitize_cfg(obj: Any) -> Any:
        if isinstance(obj, dict):
            out: dict[str, Any] = {}
            for k, v in obj.items():
                if k in {"weights_path", "model_path", "original_video_path", "effective_processing_path", "video_path", "python_executable"}:
                    if isinstance(v, str) and v:
                        out[f"{k}_name"] = Path(v).name
                    continue
                out[k] = _sanitize_cfg(v)
            return out
        if isinstance(obj, list):
            return [_sanitize_cfg(item) for item in obj]
        return obj

    sanitized_inf_cfg = _sanitize_cfg(dict(job.inference_config or {}))

    data: dict[str, Any] = {
        "id": job.id,
        "batch_id": job.batch_id,
        "state": job.canonical_status,
        "status": job.canonical_status,
        "queue_position": job.queue_position,
        "progress": job.progress,
        "processed_frames": job.processed_frames,
        "total_frames": job.total_frames,
        "analyzed_frames_count": job.analyzed_frames_count,
        "skipped_frames_count": job.skipped_frames_count,
        "source_type": job.source_type,
        "dataset_clip_id": job.dataset_clip_id,
        "dataset_source_name": job.dataset_source_name,
        "source_recording_id": job.source_recording_id,
        "source_group_id": job.source_group_id,
        "source_file": job.source_filename,
        "source_filename": job.source_filename,
        "original_filename": job.source_filename,
        "original_video_path": _safe_media_ref(job.original_video_path or job.path),
        "effective_processing_path": _safe_media_ref(job.effective_processing_path or job.path),
        "original_sha256": job.original_sha256,
        "is_normalized_processing_copy": (
            bool(job.original_video_path and job.effective_processing_path)
            and str(job.original_video_path) != str(job.effective_processing_path)
        ),
        "source_video_url": f"/api/analysis/{job.id}/source-video",
        "model_id": job.model_id,
        "model_ids": list(
            sanitized_inf_cfg.get("model_ids")
            or ([job.model_id] if job.model_id else [])
        ),
        "selected_models": list(sanitized_inf_cfg.get("selected_models") or []),
        "multi_model": bool(sanitized_inf_cfg.get("multi_model", False)),
        "model_name": job.model_name or Path(job.model_path).name,
        "model_role": job.model_role,
        "model_format": job.model_format,
        "model_sha256": job.model_sha256,
        "confidence": job.confidence,
        "sampling_fps": job.sampling_fps,
        "inference_config": sanitized_inf_cfg,
        "video_duration_s": job.video_duration_s,
        "source_fps": job.source_fps,
        "resolution_width": job.resolution_width,
        "resolution_height": job.resolution_height,
        "video_codec": job.video_codec,
        "processing_fps": job.processing_fps,
        "error": job.error,
        "created_at": job.created_at,
        "started_at": job.started_at,
        "finished_at": job.finished_at,
        "live_preview_url": f"/api/analysis/{job.id}/stream",
        "annotated_video_url": f"/api/analysis/{job.id}/annotated-video",
        "annotated_video_available": output_available,
        "annotated_video_error": job.output_video_error,
        "detection_summary": dict(job.detection_summary or {}),
        "proposed_events": dict(job.proposed_events or {}),
        "human_review": dict(job.human_review or {}),
        "runtime_stats": dict(job.runtime_stats or {}),
        "hidden_from_queue": job.hidden_from_queue,
        "source_id": job.source_id,
        "site_id": job.site_id,
        "area_id": job.area_id,
        "site_zone_id": job.site_zone_id,
        "camera_inventory_id": job.camera_inventory_id,
        "camera_id": job.camera_id,
        "model_provenance": dict(job.model_provenance or {}),
        "f02_ingested_at": job.f02_ingested_at,
        "f02_ingest_status": job.f02_ingest_status,
        "f02_ingest_error": job.f02_ingest_error,
        "f05_evaluation_status": job.f05_evaluation_status,
        "f05_evaluation_error": job.f05_evaluation_error,
        "result_summary": {
            "frames_with_detections": frames_with_dets,
            "analyzed_frames_count": job.analyzed_frames_count or len(job.results or []),
            "skipped_frames_count": job.skipped_frames_count,
            "total_detections": total_dets,
            "error": job.error,
        },
    }

    if include_results:
        data["results"] = job.results
        data["result"] = {
            "detections": job.results,
            "error": job.error,
        }

    return data


def _resolve_selected_model_spec(
    db: Session,
    *,
    model_id: str | None = None,
    confidence_override: float | None = None,
) -> EngineModelSpec:
    """Resolve an explicitly selected ``ModelConfig`` (or default active/ready model) via registry."""
    model: ModelConfig | None = None
    if model_id and str(model_id).strip():
        model = db.get(ModelConfig, str(model_id).strip())
        if model is None:
            raise HTTPException(404, f"Selected model {model_id!r} is not registered.")
    else:
        # Backward-compatible default: active general model if runtime_ready, else any runtime_ready registered model, else active model
        all_models = list(
            db.scalars(select(ModelConfig).order_by(ModelConfig.created_at.asc())).all()
        )
        active_general = next(
            (m for m in all_models if m.is_active and m.role == "general"),
            None,
        )
        if active_general is not None and model_dict(active_general)["runtime_ready"]:
            model = active_general
        else:
            ready_any = next(
                (m for m in all_models if model_dict(m)["runtime_ready"]),
                None,
            )
            model = ready_any or active_general or next((m for m in all_models if m.is_active), None)

    if model is None:
        raise HTTPException(
            409,
            "Register or select a validated inference model before starting video analysis.",
        )

    info = model_dict(model)
    weights_path = Path(model.weights_path).expanduser().resolve()
    if not weights_path.is_file():
        raise HTTPException(
            409,
            f"Weights file for model '{model.name}' is missing on disk ({weights_path.name}).",
        )
    if not info["runtime_ready"]:
        fmt = info["model_format"]
        raise HTTPException(
            503,
            f"Model '{model.name}' ({fmt.upper()}) cannot run in the current runtime environment "
            f"(missing {'onnxruntime' if fmt == 'onnx' else 'ultralytics'} dependency). "
            "Select a runtime-ready model such as Fire/Smoke YOLO26n ONNX or install the optional runtime.",
        )

    sha = model.sha256
    if not sha:
        if weights_path.suffix.lower() in PICKLE_SUFFIXES and not settings.allow_unsafe_pytorch_pickle:
            # SEC-005: never trust-on-first-use a pickle artefact; it must carry a digest pinned at registration.
            raise HTTPException(
                409,
                f"Model '{model.name}' has no pinned SHA-256 and is a pickle-based PyTorch artefact; "
                "re-register it with an expected_sha256 before running analysis.",
            )
        sha = sha256_file(weights_path)

    conf = float(confidence_override) if confidence_override is not None else float(model.confidence)
    return EngineModelSpec(
        model_id=str(model.id),
        model_name=str(model.name),
        model_role=str(model.role or "general"),
        model_format=str(info["model_format"]),
        weights_path=str(weights_path),
        model_sha256=sha,
        confidence=conf,
        iou=float(model.iou),
        image_size=int(model.image_size or 640),
        device=str(model.device or settings.inference_device),
        intra_op_threads=settings.onnx_intra_op_threads,
        inter_op_threads=settings.onnx_inter_op_threads,
    )


def _parse_raw_model_ids(
    model_ids: list[str] | str | None,
    model_id: str | None = None,
) -> list[str]:
    """Normalize form/query/JSON ``model_ids`` (including comma-separated or ``'all'``) and ``model_id``."""
    items: list[str] = []
    if isinstance(model_ids, list):
        for entry in model_ids:
            for part in str(entry or "").split(","):
                cleaned = part.strip()
                if cleaned and cleaned not in items:
                    items.append(cleaned)
    elif isinstance(model_ids, str):
        for part in model_ids.split(","):
            cleaned = part.strip()
            if cleaned and cleaned not in items:
                items.append(cleaned)

    if not items and model_id and str(model_id).strip():
        for part in str(model_id).split(","):
            cleaned = part.strip()
            if cleaned and cleaned not in items:
                items.append(cleaned)

    return items


def _resolve_selected_model_specs(
    db: Session,
    *,
    model_ids: list[str] | str | None = None,
    model_id: str | None = None,
    confidence_override: float | None = None,
) -> list[EngineModelSpec]:
    """Resolve one or multiple selected models (including ``'all'`` for simultaneous multi-model analysis)."""
    requested = _parse_raw_model_ids(model_ids, model_id)
    if not requested:
        return [
            _resolve_selected_model_spec(
                db,
                model_id=None,
                confidence_override=confidence_override,
            )
        ]

    if any(token.lower() in {"all", "*"} for token in requested):
        all_models = list(
            db.scalars(select(ModelConfig).order_by(ModelConfig.created_at.asc())).all()
        )
        ready_models = [
            m
            for m in all_models
            if Path(m.weights_path).expanduser().is_file() and model_dict(m)["runtime_ready"]
        ]
        if not ready_models:
            raise HTTPException(
                409,
                "No runtime-ready inference models are available on disk for simultaneous analysis.",
            )
        return [
            _resolve_selected_model_spec(
                db,
                model_id=str(m.id),
                confidence_override=confidence_override,
            )
            for m in ready_models
        ]

    return [
        _resolve_selected_model_spec(
            db,
            model_id=mid,
            confidence_override=confidence_override,
        )
        for mid in requested
    ]


def _normalize_sampling_fps(raw: float | None, db: Session | None = None) -> float | None:
    if raw is None:
        if db is not None:
            from app.services.system_settings import resolve_inference_settings

            return float(resolve_inference_settings(db).analysis_default_sampling_fps)
        return float(settings.analysis_default_sampling_fps)
    val = float(raw)
    if val <= 0.0:
        return None  # Full source frame rate
    if val > 120.0:
        raise HTTPException(422, "sampling_fps must be <= 120 FPS (or 0 for full source FPS).")
    return round(val, 4)


def get_owned_job(job_id: str, user: User) -> AnalysisJob:
    job = analysis_manager.get(job_id, owner_id=str(user.id))
    if job is None:
        raise HTTPException(status_code=404, detail="Analysis job not found")
    return job


def get_stream_job(job_id: str, request: Request, ticket: str, db: Session) -> AnalysisJob:
    user = authenticate_media_request(
        request,
        db,
        resource_type="analysis_media",
        resource_id=job_id,
        ticket=ticket,
    )
    job = analysis_manager.get(job_id, owner_id=str(user.id))
    if job is None:
        raise HTTPException(status_code=404, detail="Analysis job not found")
    return job


async def _stream_and_validate_single_upload(
    file: UploadFile,
    *,
    sources_dir: Path,
    max_file_bytes: int,
    allowed_exts: set[str],
    remaining_batch_bytes: int,
) -> dict[str, Any]:
    """Stream one UploadFile to disk without loading into RAM, then validate with FFprobe & OpenCV."""
    original_name = Path((file.filename or "uploaded-video").replace("\\", "/")).name
    ext = Path(original_name).suffix.lower()
    if not ext or ext not in allowed_exts:
        raise ValueError(
            f"Unsupported video file extension '{ext or '(none)'}'. "
            f"Allowed formats: {', '.join(sorted(allowed_exts))}"
        )

    check_available_disk_space(sources_dir, min_free_mb=settings.min_free_disk_mb)
    stored_path = sources_dir / f"{uuid4().hex}{ext}"
    total_bytes = 0

    try:
        with stored_path.open("wb") as out:
            while True:
                chunk = await file.read(UPLOAD_CHUNK_SIZE)
                if not chunk:
                    break
                total_bytes += len(chunk)
                if total_bytes > max_file_bytes:
                    raise OverflowError(
                        f"File exceeds maximum per-video upload limit ({settings.max_upload_mb} MB)."
                    )
                if total_bytes > remaining_batch_bytes:
                    raise OverflowError(
                        f"Batch exceeds maximum total batch upload limit ({settings.max_batch_upload_mb} MB)."
                    )
                out.write(chunk)

        if total_bytes == 0:
            raise ValueError("The uploaded video file is empty (0 bytes).")

        probe = await asyncio.to_thread(probe_video_metadata, stored_path, verify_decode=True)
        file_sha = await asyncio.to_thread(sha256_file, stored_path)
        return {
            "original_name": original_name,
            "stored_path": stored_path,
            "size_bytes": total_bytes,
            "sha256": file_sha,
            "probe": probe,
        }
    except Exception:
        stored_path.unlink(missing_ok=True)
        raise
    finally:
        await file.close()


# ---------------------------------------------------------------------------
# Platform Config, Dataset Catalogue & Controlled Local Dataset Import
# ---------------------------------------------------------------------------

@router.get("/config")
def get_analysis_platform_config(
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    ds_root = settings.phase5f_dataset_dir.expanduser().resolve()
    ds_available = (ds_root / "reports" / "final_video_compatibility.csv").is_file()
    include_paths = str(user.role or "").lower() == "admin"
    models = [
        model_dict(m, include_host_paths=include_paths)
        for m in db.scalars(select(ModelConfig).order_by(ModelConfig.created_at.asc())).all()
    ]
    from app.services.system_settings import resolve_inference_settings

    eff_inf = resolve_inference_settings(db)
    return {
        "default_sampling_fps": eff_inf.analysis_default_sampling_fps,
        "default_confidence_threshold": eff_inf.confidence_threshold,
        "sampling_presets": [
            {"value": 0.5, "label": "0.5 FPS (Every 2.0s)"},
            {"value": 1.0, "label": "1 FPS (Every 1.0s)"},
            {"value": 2.0, "label": "2 FPS (Default CPU balanced)"},
            {"value": 5.0, "label": "5 FPS (High temporal detail)"},
            {"value": 0.0, "label": "Full source frame rate"},
        ],
        "worker_concurrency": settings.analysis_worker_concurrency,
        "onnx_intra_op_threads": settings.onnx_intra_op_threads,
        "onnx_inter_op_threads": settings.onnx_inter_op_threads,
        "max_upload_mb": settings.max_upload_mb,
        "max_batch_upload_mb": settings.max_batch_upload_mb,
        "max_batch_videos": settings.max_batch_videos,
        "allowed_extensions": sorted(settings.allowed_video_extension_set),
        "phase5f_dataset_available": ds_available,
        "phase5f_dataset_root": str(ds_root) if (ds_available and include_paths) else None,
        "models": models,
        "ai_provenance": build_ai_containment_summary(),
    }


@router.get("/dataset")
def get_phase5f_dataset_catalogue(
    search: str = Query(default="", max_length=120),
    dataset_source: str = Query(default="", max_length=80),
    category: str = Query(default="", max_length=40),
    normalized_only: bool = Query(default=False),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    """Return the validated 87-video Phase 5F dataset catalogue (strictly confined to dataset_root)."""
    try:
        cat = load_phase5f_catalogue()
    except DatasetPathSecurityError as exc:
        raise HTTPException(403, str(exc)) from exc
    except DatasetImportError as exc:
        raise HTTPException(404, str(exc)) from exc

    videos = cat["videos"]
    q = search.strip().lower()
    src_filter = dataset_source.strip().lower()
    cat_filter = category.strip().lower()

    if q:
        videos = [
            v
            for v in videos
            if q in v["source"].lower()
            or q in v["filename"].lower()
            or q in v["clip_id"].lower()
            or q in v["raw_codec"].lower()
        ]
    if src_filter:
        videos = [v for v in videos if v["dataset_source_name"].lower() == src_filter]
    if cat_filter:
        videos = [v for v in videos if v["category_hint"].lower() == cat_filter]
    if normalized_only:
        videos = [v for v in videos if v["is_normalized"]]

    return {
        "dataset_root": cat["dataset_root"] if user.role == "admin" else None,
        "total_catalogue_videos": cat["total_videos"],
        "normalized_videos_count": cat["normalized_videos_count"],
        "dataset_sources": cat["dataset_sources"],
        "filtered_count": len(videos),
        "videos": videos,
    }


@router.post("/dataset/import", status_code=202)
async def import_phase5f_dataset_videos(
    payload: DatasetImportRequest,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("analysis.manage")),
) -> dict[str, Any]:
    """Enqueue one or more validated Phase 5F dataset videos without copying or altering source files."""
    if len(payload.selectors) > settings.max_batch_videos:
        raise HTTPException(
            422,
            f"Maximum {settings.max_batch_videos} videos can be imported in one batch.",
        )

    try:
        require_media_tools()
    except MediaToolUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc

    model_specs = _resolve_selected_model_specs(
        db,
        model_ids=payload.model_ids,
        model_id=payload.model_id,
        confidence_override=payload.confidence,
    )
    model_spec = model_specs[0]
    batch_model_name = " + ".join(s.model_name for s in model_specs)
    batch_model_role = "+".join(dict.fromkeys(s.model_role for s in model_specs))
    sampling_fps = _normalize_sampling_fps(payload.sampling_fps, db=db)

    try:
        entries = resolve_catalogue_selection(payload.selectors)
    except DatasetPathSecurityError as exc:
        raise HTTPException(403, str(exc)) from exc
    except DatasetImportError as exc:
        raise HTTPException(422, str(exc)) from exc

    try:
        f01_ctx = validate_f01_context(
            db,
            site_id=payload.site_id,
            area_id=payload.area_id,
            site_zone_id=payload.site_zone_id,
            camera_inventory_id=payload.camera_inventory_id,
            camera_id=payload.camera_id,
        )
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc

    batch_id = analysis_manager.create_batch(
        owner_id=str(user.id),
        source_type="dataset_import",
        total_videos=len(entries),
        name=payload.batch_name or f"Phase 5F Import ({len(entries)} video{'s' if len(entries) != 1 else ''})",
        model_id=model_spec.model_id,
        model_name=batch_model_name,
        model_role=batch_model_role,
        sampling_fps=sampling_fps,
    )

    created_jobs: list[dict[str, Any]] = []
    file_results: list[dict[str, Any]] = []

    for entry in entries:
        orig_path = Path(entry["original_video_path"])
        eff_path = Path(entry["effective_processing_path"])
        try:
            orig_sha = await asyncio.to_thread(sha256_file, orig_path)
            job = analysis_manager.enqueue_job(
                owner_id=str(user.id),
                source_filename=entry["filename"],
                original_video_path=orig_path,
                effective_processing_path=eff_path,
                model_spec=model_spec,
                model_specs=model_specs,
                sampling_fps=sampling_fps,
                batch_id=batch_id,
                source_type="dataset_import",
                dataset_clip_id=entry["clip_id"],
                dataset_source_name=entry["dataset_source_name"],
                source_recording_id=entry["source_recording_id"],
                source_group_id=entry["source_group_id"],
                original_sha256=orig_sha,
                video_metadata={
                    "width": entry["width"],
                    "height": entry["height"],
                    "fps": entry["fps"],
                    "duration_seconds": entry["duration_seconds"],
                    "nb_frames": entry["frame_count"],
                    "codec_name": entry["processing_codec"],
                },
                site_id=f01_ctx["site_id"],
                area_id=f01_ctx["area_id"],
                site_zone_id=f01_ctx["site_zone_id"],
                camera_inventory_id=f01_ctx["camera_inventory_id"],
                camera_id=f01_ctx["camera_id"],
                initial_state="QUEUED" if payload.auto_start else "PENDING",
                auto_start=payload.auto_start,
            )
            jd = job_dict(job)
            created_jobs.append(jd)
            file_results.append(
                {
                    "filename": entry["filename"],
                    "clip_id": entry["clip_id"],
                    "accepted": True,
                    "job_id": job.id,
                    "status": job.canonical_status,
                    "is_normalized": entry["is_normalized"],
                    "error": None,
                }
            )
        except Exception as exc:
            file_results.append(
                {
                    "filename": entry["filename"],
                    "clip_id": entry["clip_id"],
                    "accepted": False,
                    "job_id": None,
                    "status": "FAILED",
                    "is_normalized": entry["is_normalized"],
                    "error": str(exc),
                }
            )

    return {
        "batch_id": batch_id,
        "accepted_count": len(created_jobs),
        "rejected_count": len(file_results) - len(created_jobs),
        "file_results": file_results,
        "jobs": created_jobs,
    }


# ---------------------------------------------------------------------------
# Multi-Video Batch Upload & Single-Video Upload
# ---------------------------------------------------------------------------

@router.post("/batch", status_code=202)
async def start_batch_analysis(
    files: list[UploadFile] = File(...),
    model_id: str | None = Form(default=None),
    model_ids: list[str] | None = Form(default=None),
    sampling_fps: float | None = Form(default=None),
    confidence: float | None = Form(default=None),
    batch_name: str | None = Form(default=None),
    site_id: str | None = Form(default=None),
    area_id: str | None = Form(default=None),
    site_zone_id: str | None = Form(default=None),
    camera_inventory_id: str | None = Form(default=None),
    camera_id: str | None = Form(default=None),
    enable_vehicle_intelligence: bool | None = Form(default=None),
    vehicle_ocr_model: str | None = Form(default=None),
    enable_vehicle_attributes: bool | None = Form(default=None),
    enable_vehicle_make_model: bool | None = Form(default=None),
    auto_start: bool = Form(default=True),
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("analysis.manage")),
) -> dict[str, Any]:
    """Stream, validate, and enqueue multiple uploaded videos with per-file error isolation."""
    try:
        assert_vehicledino_allowed_if_requested(enable_vehicle_make_model)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    try:
        vehicle_ocr_model = validate_vehicle_ocr_model(vehicle_ocr_model)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not files:
        raise HTTPException(400, "No video files were uploaded.")
    if len(files) > settings.max_batch_videos:
        raise HTTPException(
            422,
            f"Batch exceeds maximum allowed videos per batch ({settings.max_batch_videos}).",
        )

    try:
        require_media_tools()
    except MediaToolUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc

    model_specs = _resolve_selected_model_specs(
        db,
        model_ids=model_ids,
        model_id=model_id,
        confidence_override=confidence,
    )
    model_spec = model_specs[0]
    eff_sampling = _normalize_sampling_fps(sampling_fps, db=db)

    try:
        f01_ctx = validate_f01_context(
            db,
            site_id=site_id,
            area_id=area_id,
            site_zone_id=site_zone_id,
            camera_inventory_id=camera_inventory_id,
            camera_id=camera_id,
        )
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc

    sources_dir = (analysis_manager.managed_uploads_dir() / "sources").resolve()
    sources_dir.mkdir(parents=True, exist_ok=True)

    max_file_bytes = int(settings.max_upload_mb) * 1024 * 1024
    remaining_batch_bytes = int(settings.max_batch_upload_mb) * 1024 * 1024
    allowed_exts = settings.allowed_video_extension_set

    batch_id = analysis_manager.create_batch(
        owner_id=str(user.id),
        source_type="upload",
        total_videos=len(files),
        name=batch_name or f"Upload Batch ({len(files)} video{'s' if len(files) != 1 else ''})",
        model_id=model_spec.model_id,
        model_name=" + ".join(s.model_name for s in model_specs),
        model_role="+".join(dict.fromkeys(s.model_role for s in model_specs)),
        sampling_fps=eff_sampling,
    )

    created_jobs: list[dict[str, Any]] = []
    file_results: list[dict[str, Any]] = []

    for upload in files:
        fname = Path((upload.filename or "uploaded-video").replace("\\", "/")).name
        try:
            validated = await _stream_and_validate_single_upload(
                upload,
                sources_dir=sources_dir,
                max_file_bytes=max_file_bytes,
                allowed_exts=allowed_exts,
                remaining_batch_bytes=remaining_batch_bytes,
            )
            remaining_batch_bytes -= int(validated["size_bytes"])
            stored_path: Path = validated["stored_path"]
            probe = validated["probe"]

            job = analysis_manager.enqueue_job(
                owner_id=str(user.id),
                source_filename=validated["original_name"],
                original_video_path=stored_path,
                effective_processing_path=stored_path,
                model_spec=model_spec,
                model_specs=model_specs,
                sampling_fps=eff_sampling,
                batch_id=batch_id,
                source_type="upload",
                original_sha256=validated["sha256"],
                video_metadata=probe,
                site_id=f01_ctx["site_id"],
                area_id=f01_ctx["area_id"],
                site_zone_id=f01_ctx["site_zone_id"],
                camera_inventory_id=f01_ctx["camera_inventory_id"],
                camera_id=f01_ctx["camera_id"],
                vehicle_intelligence=(
                    {
                        k: v
                        for k, v in {
                            "enabled": enable_vehicle_intelligence,
                            "ocr_model": vehicle_ocr_model,
                            "attributes_enabled": enable_vehicle_attributes,
                            "make_model_enabled": (
                                resolve_effective_make_model_enabled(enable_vehicle_make_model)
                                if enable_vehicle_make_model is not None
                                else None
                            ),
                        }.items()
                        if v is not None
                    }
                    or None
                ),
                initial_state="QUEUED" if auto_start else "PENDING",
                auto_start=auto_start,
            )
            jd = job_dict(job)
            created_jobs.append(jd)
            file_results.append(
                {
                    "filename": fname,
                    "accepted": True,
                    "job_id": job.id,
                    "status": job.canonical_status,
                    "metadata": probe,
                    "error": None,
                }
            )
        except Exception as exc:
            # Per-file isolation: one bad file never invalidates other valid uploads in the batch
            logger.warning("Batch upload rejected file %s: %s", fname, exc)
            file_results.append(
                {
                    "filename": fname,
                    "accepted": False,
                    "job_id": None,
                    "status": "FAILED",
                    "metadata": None,
                    "error": str(exc),
                }
            )

    return {
        "batch_id": batch_id,
        "accepted_count": len(created_jobs),
        "rejected_count": len(file_results) - len(created_jobs),
        "file_results": file_results,
        "jobs": created_jobs,
    }


@router.post("", status_code=202)
async def start_analysis(
    file: UploadFile = File(...),
    model_id: str | None = Form(default=None),
    model_ids: list[str] | None = Form(default=None),
    sampling_fps: float | None = Form(default=None),
    confidence: float | None = Form(default=None),
    site_id: str | None = Form(default=None),
    area_id: str | None = Form(default=None),
    site_zone_id: str | None = Form(default=None),
    camera_inventory_id: str | None = Form(default=None),
    camera_id: str | None = Form(default=None),
    enable_vehicle_intelligence: bool | None = Form(default=None),
    vehicle_ocr_model: str | None = Form(default=None),
    enable_vehicle_attributes: bool | None = Form(default=None),
    enable_vehicle_make_model: bool | None = Form(default=None),
    q_model_id: str | None = Query(default=None, alias="model_id"),
    q_model_ids: list[str] | None = Query(default=None, alias="model_ids"),
    q_sampling_fps: float | None = Query(default=None, alias="sampling_fps"),
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("analysis.manage")),
) -> dict[str, Any]:
    """Backward-compatible single-video upload & analysis enqueue endpoint."""
    try:
        assert_vehicledino_allowed_if_requested(enable_vehicle_make_model)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    try:
        vehicle_ocr_model = validate_vehicle_ocr_model(vehicle_ocr_model)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    try:
        require_media_tools()
    except MediaToolUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    chosen_model_ids = model_ids or q_model_ids
    chosen_model_id = model_id or q_model_id
    chosen_sampling = sampling_fps if sampling_fps is not None else q_sampling_fps

    model_specs = _resolve_selected_model_specs(
        db,
        model_ids=chosen_model_ids,
        model_id=chosen_model_id,
        confidence_override=confidence,
    )
    model_spec = model_specs[0]
    eff_sampling = _normalize_sampling_fps(chosen_sampling, db=db)

    sources_dir = (analysis_manager.managed_uploads_dir() / "sources").resolve()
    sources_dir.mkdir(parents=True, exist_ok=True)
    max_file_bytes = int(settings.max_upload_mb) * 1024 * 1024

    try:
        validated = await _stream_and_validate_single_upload(
            file,
            sources_dir=sources_dir,
            max_file_bytes=max_file_bytes,
            allowed_exts=settings.allowed_video_extension_set,
            remaining_batch_bytes=max_file_bytes,
        )
    except OverflowError as exc:
        raise HTTPException(status_code=413, detail=str(exc)) from exc
    except MediaToolUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except VideoNormalizationError as exc:
        raise HTTPException(status_code=415, detail=str(exc)) from exc
    except ValueError as exc:
        msg = str(exc)
        code = 400 if "empty" in msg.lower() else 415
        raise HTTPException(status_code=code, detail=msg) from exc

    stored_path: Path = validated["stored_path"]
    try:
        f01_ctx = validate_f01_context(
            db,
            site_id=site_id,
            area_id=area_id,
            site_zone_id=site_zone_id,
            camera_inventory_id=camera_inventory_id,
            camera_id=camera_id,
        )
    except LookupError as exc:
        stored_path.unlink(missing_ok=True)
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        stored_path.unlink(missing_ok=True)
        raise HTTPException(400, str(exc)) from exc

    job = analysis_manager.enqueue_job(
        owner_id=str(user.id),
        source_filename=validated["original_name"],
        original_video_path=stored_path,
        effective_processing_path=stored_path,
        model_spec=model_spec,
        model_specs=model_specs,
        sampling_fps=eff_sampling,
        vehicle_intelligence=(
            {
                k: v
                for k, v in {
                    "enabled": enable_vehicle_intelligence,
                    "ocr_model": vehicle_ocr_model,
                    "attributes_enabled": enable_vehicle_attributes,
                    "make_model_enabled": (
                        resolve_effective_make_model_enabled(enable_vehicle_make_model)
                        if enable_vehicle_make_model is not None
                        else None
                    ),
                }.items()
                if v is not None
            }
            or None
        ),
        source_type="upload",
        original_sha256=validated["sha256"],
        video_metadata=validated["probe"],
        site_id=f01_ctx["site_id"],
        area_id=f01_ctx["area_id"],
        site_zone_id=f01_ctx["site_zone_id"],
        camera_inventory_id=f01_ctx["camera_inventory_id"],
        camera_id=f01_ctx["camera_id"],
        auto_start=True,
    )
    return job_dict(job)


# ---------------------------------------------------------------------------
# Persistent Queue Management Endpoints
# ---------------------------------------------------------------------------

@router.get("/queue")
def get_analysis_queue(
    include_cleared: bool = Query(default=False),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    snap = analysis_manager.get_queue_snapshot(
        owner_id=str(user.id),
        include_cleared=include_cleared,
    )
    return {
        **snap,
        "jobs": [job_dict(j) for j in snap["jobs"]],
    }


@router.post("/queue/start")
def start_analysis_queue(
    user: User = Depends(require_permission("analysis.manage")),
) -> dict[str, Any]:
    state = analysis_manager.start_queue()
    snap = analysis_manager.get_queue_snapshot(owner_id=str(user.id))
    return {**state, "counts": snap["counts"], "worker_state": snap["worker_state"]}


@router.post("/queue/pause")
def pause_analysis_queue(
    user: User = Depends(require_permission("analysis.manage")),
) -> dict[str, Any]:
    state = analysis_manager.pause_queue()
    snap = analysis_manager.get_queue_snapshot(owner_id=str(user.id))
    return {**state, "counts": snap["counts"], "worker_state": snap["worker_state"]}


@router.post("/queue/resume")
def resume_analysis_queue(
    user: User = Depends(require_permission("analysis.manage")),
) -> dict[str, Any]:
    state = analysis_manager.resume_queue()
    snap = analysis_manager.get_queue_snapshot(owner_id=str(user.id))
    return {**state, "counts": snap["counts"], "worker_state": snap["worker_state"]}


@router.post("/queue/clear-completed")
def clear_completed_queue_items(
    user: User = Depends(require_permission("analysis.manage")),
) -> dict[str, Any]:
    cleared = analysis_manager.clear_completed_queue(owner_id=str(user.id))
    return {
        "cleared": cleared,
        "message": "Cleared completed queue items without deleting source videos or history.",
    }


@router.delete("/queue/{job_id}")
def remove_queued_job(
    job_id: str,
    user: User = Depends(require_permission("analysis.manage")),
) -> dict[str, Any]:
    try:
        removed = analysis_manager.remove_pending_job(job_id=job_id, owner_id=str(user.id))
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    if not removed:
        raise HTTPException(404, "Queued job not found.")
    return {"id": job_id, "removed": True}


# ---------------------------------------------------------------------------
# History & Deletion (Must precede dynamic /{job_id} routes)
# ---------------------------------------------------------------------------

@router.get("")
def list_analysis(
    limit: int = Query(default=100, ge=1, le=500),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    jobs = analysis_manager.list_for_user(owner_id=str(user.id), limit=limit)
    return {
        "jobs": [job_dict(job) for job in jobs],
        "count": len(jobs),
    }


@router.post("/wall/query")
def query_analysis_wall(
    payload: AnalysisWallQueryRequest,
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    """Query completed analyzed videos for the Multi-Video Analysis Wall."""
    try:
        return query_analysis_wall_videos(db, payload, user)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.delete("/history")
def delete_all_analysis_history(
    user: User = Depends(require_permission("analysis.manage")),
) -> dict[str, Any]:
    try:
        deleted_count = analysis_manager.delete_for_user(owner_id=str(user.id))
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {
        "deleted": deleted_count,
        "message": "Analysis history cleared successfully.",
    }


@router.delete("/history/{job_id}")
def delete_analysis_history_item(
    job_id: str,
    user: User = Depends(require_permission("analysis.manage")),
) -> dict[str, Any]:
    try:
        deleted = analysis_manager.delete_job(job_id=job_id, owner_id=str(user.id))
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if not deleted:
        raise HTTPException(status_code=404, detail="Analysis history item was not found.")
    return {
        "id": job_id,
        "deleted": True,
        "message": "Analysis history item deleted successfully.",
    }


# ---------------------------------------------------------------------------
# Per-Job Status, Results, Retry, Reanalyze, Review, Media & Export
# ---------------------------------------------------------------------------

@router.get("/{job_id}")
def get_analysis(
    job_id: str,
    include_results: bool = False,
    user: User = Depends(current_user),
) -> dict[str, Any]:
    job = get_owned_job(job_id, user)
    return job_dict(job, include_results=include_results)


@router.get("/{job_id}/contextual-feed")
def get_analysis_contextual_feed(
    job_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    """Return human-readable, time-synchronized contextual overlay items from JSON/JSONL analysis artifacts."""
    job = get_owned_job(job_id, user)
    return build_contextual_video_feed(db, job, user)


@router.get("/{job_id}/results")
def get_analysis_results(
    job_id: str,
    after_frame: int = Query(default=-1, ge=-1),
    only_detections: bool = Query(default=False),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    job = get_owned_job(job_id, user)
    new_results = [
        item
        for item in job.results
        if (
            isinstance(item, dict)
            and isinstance(item.get("frame"), int)
            and item["frame"] > after_frame
            and (not only_detections or bool(item.get("detections")))
        )
    ]
    next_after_frame = after_frame
    if new_results:
        next_after_frame = max(int(item["frame"]) for item in new_results)

    frames_with_dets = sum(
        1 for item in job.results if isinstance(item, dict) and item.get("detections")
    )
    return {
        "id": job.id,
        "state": job.canonical_status,
        "status": job.canonical_status,
        "progress": job.progress,
        "processed_frames": job.processed_frames,
        "total_frames": job.total_frames,
        "analyzed_frames_count": job.analyzed_frames_count,
        "skipped_frames_count": job.skipped_frames_count,
        "result_summary": {
            "frames_with_detections": frames_with_dets,
            "analyzed_frames_count": job.analyzed_frames_count or len(job.results),
            "skipped_frames_count": job.skipped_frames_count,
        },
        "proposed_events": dict(job.proposed_events or {}),
        "human_review": dict(job.human_review or {}),
        "results": new_results,
        "next_after_frame": next_after_frame,
    }


@router.post("/{job_id}/retry", status_code=202)
def retry_failed_analysis_job(
    job_id: str,
    user: User = Depends(require_permission("analysis.manage")),
) -> dict[str, Any]:
    try:
        retried = analysis_manager.retry_job(job_id=job_id, owner_id=str(user.id))
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    return job_dict(retried)


@router.post("/{job_id}/reanalyze", status_code=202)
def reanalyze_analysis(
    job_id: str,
    model_id: str | None = Query(default=None),
    model_ids: list[str] | None = Query(default=None),
    sampling_fps: float | None = Query(default=None),
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("analysis.manage")),
) -> dict[str, Any]:
    original_job = get_owned_job(job_id, user)
    if is_active_status(original_job.state):
        raise HTTPException(
            status_code=409,
            detail="Wait for the current analysis to finish before re-analysing.",
        )

    orig_path = Path(original_job.original_video_path or original_job.path).resolve()
    eff_path = Path(original_job.effective_processing_path or original_job.path).resolve()
    if not orig_path.is_file() or not eff_path.is_file():
        raise HTTPException(404, "The original source video is no longer available.")

    prev_ids = (original_job.inference_config or {}).get("model_ids") or (
        [original_job.model_id] if original_job.model_id else None
    )
    if model_ids or model_id or prev_ids:
        specs = _resolve_selected_model_specs(
            db,
            model_ids=model_ids or (None if model_id else prev_ids),
            model_id=model_id,
        )
    else:
        weights_p = Path(original_job.model_path).resolve()
        if not weights_p.is_file():
            raise HTTPException(409, "The original model weights are unavailable.")
        fmt = "onnx" if weights_p.suffix.lower() == ".onnx" else "pt"
        specs = [
            EngineModelSpec(
                model_id=None,
                model_name=original_job.model_name or weights_p.name,
                model_role=original_job.model_role or "general",
                model_format=fmt,
                weights_path=str(weights_p),
                model_sha256=original_job.model_sha256,
                confidence=float(original_job.confidence),
                iou=0.60 if fmt == "onnx" else 0.45,
                image_size=640,
            )
        ]

    chosen_sampling = (
        _normalize_sampling_fps(sampling_fps)
        if sampling_fps is not None
        else original_job.sampling_fps
    )

    new_job = analysis_manager.enqueue_job(
        owner_id=str(user.id),
        source_filename=original_job.source_filename,
        original_video_path=orig_path,
        effective_processing_path=eff_path,
        model_spec=specs[0],
        model_specs=specs,
        sampling_fps=chosen_sampling,
        source_type=original_job.source_type,
        dataset_clip_id=original_job.dataset_clip_id,
        dataset_source_name=original_job.dataset_source_name,
        source_recording_id=original_job.source_recording_id,
        source_group_id=original_job.source_group_id,
        original_sha256=original_job.original_sha256,
        auto_start=True,
    )
    return job_dict(new_job)


# ---------------------------------------------------------------------------
# Human Review & Annotation Endpoints (Phase 9)
# ---------------------------------------------------------------------------

@router.get("/{job_id}/review")
def get_job_human_review(
    job_id: str,
    user: User = Depends(current_user),
) -> dict[str, Any]:
    job = get_owned_job(job_id, user)
    return {
        "job_id": job.id,
        "model_predictions": {
            "status": "MODEL_PROPOSED",
            "proposed_events": dict(job.proposed_events or {}),
            "detection_summary": dict(job.detection_summary or {}),
        },
        "human_verified_annotations": dict(job.human_review or {}),
    }


@router.put("/{job_id}/review")
def save_job_human_review(
    job_id: str,
    payload: HumanReviewUpdateRequest,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("analysis.manage")),
) -> dict[str, Any]:
    job = get_owned_job(job_id, user)

    normalized_events: list[dict[str, Any]] = []
    for idx, ev in enumerate(payload.events, start=1):
        if ev.end_seconds < ev.start_seconds:
            raise HTTPException(
                422,
                f"Event {idx} end_seconds ({ev.end_seconds}) cannot precede start_seconds ({ev.start_seconds}).",
            )
        normalized_events.append(
            {
                "event_id": ev.event_id or f"{job.id[:8]}__human__{ev.class_name}__{idx:03d}",
                "class_name": ev.class_name,
                "start_seconds": round(float(ev.start_seconds), 4),
                "end_seconds": round(float(ev.end_seconds), 4),
                "review_status": ev.review_status,
                "provenance": ev.provenance or "human_reviewer",
                "source_proposed_event_id": ev.source_proposed_event_id,
                "confidence": ev.confidence,
                "notes": ev.notes,
            }
        )

    review_record = {
        "video_classification": payload.video_classification,
        "review_status": payload.review_status,
        "timestamps_verified": bool(payload.timestamps_verified),
        "notes": payload.notes,
        "reviewed_by": getattr(user, "email", None) or str(user.id),
        "reviewed_at": datetime.now(timezone.utc).isoformat(),
        "events": normalized_events,
    }

    updated = analysis_manager.update_human_review(
        job_id=job.id,
        owner_id=str(user.id),
        review_data=review_record,
    )

    # Also append immutable F02 ReviewRecord(s) + AuditLog while keeping model predictions untouched
    db_job = db.get(VideoAnalysisJob, job.id)
    if db_job is not None:
        job_action = (
            ReviewAction.CONFIRM.value
            if payload.review_status == "HUMAN_VERIFIED"
            else (
                ReviewAction.MARK_UNCERTAIN.value
                if payload.review_status == "UNCERTAIN"
                else ReviewAction.ADD_NOTE.value
            )
        )
        append_human_review(
            db,
            reviewer=user,
            target_type=ReviewTargetType.JOB.value,
            target_id=job.id,
            action=job_action,
            new_state={
                "video_classification": payload.video_classification,
                "review_status": payload.review_status,
                "timestamps_verified": bool(payload.timestamps_verified),
                "events_count": len(normalized_events),
            },
            notes=payload.notes,
        )
        for hev in normalized_events:
            src_prop_id = hev.get("source_proposed_event_id")
            if not src_prop_id:
                continue
            cand_ev = db.scalar(
                select(Event).where(
                    Event.idempotency_key == f"event:job:{job.id}:{src_prop_id}"
                )
            )
            if cand_ev is not None:
                ev_act = (
                    ReviewAction.CONFIRM.value
                    if hev["review_status"] == "HUMAN_VERIFIED"
                    else (
                        ReviewAction.REJECT.value
                        if hev["review_status"] == "REJECTED"
                        else ReviewAction.MARK_UNCERTAIN.value
                    )
                )
                try:
                    append_human_review(
                        db,
                        reviewer=user,
                        target_type=ReviewTargetType.EVENT.value,
                        target_id=cand_ev.id,
                        action=ev_act,
                        new_state={
                            "class_name": hev["class_name"],
                            "start_seconds": hev["start_seconds"],
                            "end_seconds": hev["end_seconds"],
                        },
                        notes=hev.get("notes") or payload.notes,
                    )
                except ValueError:
                    pass
        db.commit()

    return {
        "job_id": updated.id,
        "human_verified_annotations": dict(updated.human_review),
        "model_predictions_untouched": True,
    }


@router.get("/{job_id}/observations")
def get_job_f02_observations(
    job_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    """Return unified F02 source, model provenance, candidate events, tracks, evidence, and append-only reviews."""
    job = get_owned_job(job_id, user)
    db_job = db.get(VideoAnalysisJob, job.id)
    if db_job is not None and is_terminal_status(job.state) and job.canonical_status == "COMPLETED" and db_job.f02_ingested_at is None:
        try:
            ingest_completed_video_analysis_job(db, db_job)
            db.commit()
            db.refresh(db_job)
            job.source_id = db_job.source_id
            job.model_provenance = dict(db_job.model_provenance or {})
            job.f02_ingested_at = db_job.f02_ingested_at.isoformat() if db_job.f02_ingested_at else None
            job.f02_ingest_status = db_job.f02_ingest_status
            job.f02_ingest_error = db_job.f02_ingest_error
            job.f05_evaluation_status = db_job.f05_evaluation_status
            job.f05_evaluation_error = db_job.f05_evaluation_error
        except Exception as exc:
            from app.services.connectivity.security import redact_secrets

            db.rollback()
            err_msg = redact_secrets(f"{type(exc).__name__}: {exc}")[:500]
            logger.exception("Lazy F02 backfill failed for job %s", job.id)
            db_job = db.get(VideoAnalysisJob, job.id)
            if db_job is not None:
                db_job.f02_ingest_status = "FAILED"
                db_job.f02_ingest_error = err_msg
                db.commit()
                db.refresh(db_job)
            job.f02_ingest_status = "FAILED"
            job.f02_ingest_error = err_msg

    src_row = db.get(MediaSource, db_job.source_id) if (db_job and db_job.source_id) else None
    ev_res = query_events_enriched(db, job_id=job.id, limit=100, offset=0)
    tr_res = query_tracks(db, job_id=job.id, limit=100, offset=0)
    evd_rows = list(
        db.scalars(
            select(EvidenceAsset)
            .where(EvidenceAsset.job_id == job.id)
            .order_by(EvidenceAsset.is_original.desc(), EvidenceAsset.created_at.asc())
        ).all()
    )
    rev_rows = list(
        db.scalars(
            select(ReviewRecord)
            .where(ReviewRecord.job_id == job.id)
            .order_by(ReviewRecord.created_at.desc())
            .limit(100)
        ).all()
    )
    user_ids = {r.reviewer_id for r in rev_rows if r.reviewer_id}
    users = (
        {u.id: u for u in db.scalars(select(User).where(User.id.in_(user_ids))).all()}
        if user_ids
        else {}
    )
    return {
        "job_id": job.id,
        "f02_ingested_at": db_job.f02_ingested_at.isoformat() if (db_job and db_job.f02_ingested_at) else None,
        "f02_ingest_status": db_job.f02_ingest_status if db_job else job.f02_ingest_status,
        "f02_ingest_error": db_job.f02_ingest_error if db_job else job.f02_ingest_error,
        "f05_evaluation_status": db_job.f05_evaluation_status if db_job else job.f05_evaluation_status,
        "f05_evaluation_error": db_job.f05_evaluation_error if db_job else job.f05_evaluation_error,
        "source": serialize_media_source(src_row) if src_row else None,
        "model_provenance": dict((db_job.model_provenance if db_job else job.model_provenance) or {}),
        "events": ev_res["items"],
        "events_total": ev_res["total"],
        "tracks": tr_res["items"],
        "tracks_total": tr_res["total"],
        "evidence_assets": [serialize_evidence_asset(a) for a in evd_rows],
        "reviews": [
            serialize_review_record(r, reviewer_user=users.get(r.reviewer_id or ""))
            for r in rev_rows
        ],
    }


# ---------------------------------------------------------------------------
# Live MJPEG, Original Video Preview & AI Analyzed Video Playback
# ---------------------------------------------------------------------------

@router.get("/{job_id}/stream")
def stream_analysis_preview(
    job_id: str,
    request: Request,
    ticket: str = Query(default=""),
    db: Session = Depends(get_db),
):
    principal = authenticate_live_principal(
        request,
        db,
        resource_type="analysis_media",
        resource_id=job_id,
        ticket=ticket,
    )
    job = analysis_manager.get(job_id, owner_id=principal.user_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Analysis job not found")
    session_factory = getattr(request.app.state, "security_log_session_factory", SessionLocal)
    return StreamingResponse(
        analysis_manager.stream_preview(
            job,
            user_id=principal.user_id,
            session_id=principal.session_id,
            token_version=principal.token_version,
            session_factory=session_factory,
        ),
        media_type="multipart/x-mixed-replace; boundary=frame",
        headers={
            "Cache-Control": "no-store, no-cache, must-revalidate",
            "Pragma": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/{job_id}/source-video")
def get_source_video(
    job_id: str,
    request: Request,
    ticket: str = Query(default=""),
    download_raw: bool = Query(default=False),
    db: Session = Depends(get_db),
):
    """Serve the unmodified original video (or PTS-exact H.264 browser stream for non-HTML5 containers)."""
    job = get_stream_job(job_id, request, ticket, db)
    source_path = Path(job.original_video_path or job.path).expanduser().resolve()

    if not source_path.is_file():
        raise HTTPException(status_code=404, detail="The original source video is not available.")

    storage_root = settings.storage_dir.expanduser().resolve()
    in_storage = source_path != storage_root and storage_root in source_path.parents
    in_dataset = is_contained_in_dataset_root(source_path)

    if not (in_storage or in_dataset):
        raise HTTPException(
            status_code=404,
            detail="The source video file is outside approved VIMAS storage and dataset directories.",
        )

    if download_raw:
        return FileResponse(
            path=source_path,
            media_type="application/octet-stream",
            headers={
                "Content-Disposition": build_content_disposition(
                    "attachment", job.source_filename, fallback="source-video.mp4"
                ),
                "Cache-Control": "private, no-store",
            },
        )

    cache_path = analysis_manager.source_preview_cache_path(job)
    try:
        playable_path = ensure_browser_playable_preview(source_path, cache_path)
    except (MediaToolUnavailable, VideoNormalizationError) as exc:
        logger.warning("Falling back to raw source response for %s: %s", job_id, exc)
        playable_path = source_path

    source_stem = Path(job.source_filename).stem or "original-video"
    ext = playable_path.suffix.lower() or ".mp4"
    mime = "video/webm" if ext == ".webm" else "video/mp4"

    return FileResponse(
        path=playable_path,
        media_type=mime,
        headers={
            "Content-Disposition": build_content_disposition(
                "inline", f"{source_stem}{ext}", fallback=f"original-video{ext}"
            ),
            "Cache-Control": "private, no-store",
        },
    )


@router.get("/{job_id}/annotated-video")
def get_annotated_video(
    job_id: str,
    request: Request,
    ticket: str = Query(default=""),
    db: Session = Depends(get_db),
):
    """Return the complete AI-analyzed H.264 MP4 artifact."""
    job = get_stream_job(job_id, request, ticket, db)

    if not is_terminal_status(job.state):
        raise HTTPException(
            status_code=409,
            detail=(
                "The annotated video is still being generated. "
                "Watch the live preview while processing continues."
            ),
        )

    output_path = analysis_manager.output_video_path(job)
    if not output_path.is_file() or output_path.stat().st_size <= 0:
        detail = job.output_video_error or "The annotated video file is not available."
        raise HTTPException(status_code=404, detail=detail)

    download_name = Path(job.source_filename).stem or "vimas-analysis"

    return FileResponse(
        path=output_path,
        media_type="video/mp4",
        headers={
            "Content-Disposition": build_content_disposition(
                "inline", f"{download_name}-annotated.mp4", fallback="vimas-analysis-annotated.mp4"
            ),
            "Cache-Control": "private, no-store",
        },
    )


@router.get("/{job_id}/thumbnail")
def get_analysis_thumbnail(
    job_id: str,
    request: Request,
    variant: Literal["source", "annotated"] = Query(default="source"),
    ticket: str = Query(default=""),
    db: Session = Depends(get_db),
):
    """Return a cached JPEG thumbnail extracted from the video's representative opening frame."""
    job = get_stream_job(job_id, request, ticket, db)

    storage_root = settings.storage_dir.expanduser().resolve()

    def _approved(candidate: Path | None) -> Path | None:
        if candidate is None:
            return None
        resolved = candidate.expanduser().resolve()
        if not resolved.is_file():
            return None
        in_storage = resolved != storage_root and storage_root in resolved.parents
        in_dataset = is_contained_in_dataset_root(resolved)
        return resolved if (in_storage or in_dataset) else None

    original_raw = Path(job.original_video_path or job.path) if (job.original_video_path or job.path) else None
    output_raw = analysis_manager.output_video_path(job)

    video_path = pick_job_video_for_thumbnail(
        original_path=_approved(original_raw),
        output_path=_approved(output_raw),
        variant=variant,
    )
    if video_path is None:
        raise HTTPException(status_code=404, detail="No playable video file is available for thumbnail extraction.")

    cache_dir = (storage_root / "analysis" / "thumbnails").resolve()
    cache_path = cache_dir / f"{job.id}_{variant}.jpg"
    try:
        thumb_path = extract_video_opening_thumbnail(video_path, cache_path, max_width=480, quality=82)
    except (FileNotFoundError, RuntimeError) as exc:
        logger.warning("Thumbnail generation failed for job %s: %s", job_id, exc)
        raise HTTPException(status_code=404, detail="Could not extract a representative frame from this video.") from exc

    return FileResponse(
        path=thumb_path,
        media_type="image/jpeg",
        headers={
            "Cache-Control": "private, max-age=86400",
        },
    )


# ---------------------------------------------------------------------------
# Cancellation & Exports
# ---------------------------------------------------------------------------

@router.delete("/{job_id}")
def cancel_analysis(
    job_id: str,
    user: User = Depends(require_permission("analysis.manage")),
) -> dict[str, Any]:
    job = get_owned_job(job_id, user)
    if is_terminal_status(job.state):
        return job_dict(job)

    cancelled = analysis_manager.cancel(job_id, owner_id=str(user.id))
    if not cancelled:
        raise HTTPException(status_code=409, detail="The analysis job could not be cancelled.")

    refreshed = get_owned_job(job_id, user)
    return {
        "id": job_id,
        "state": refreshed.canonical_status,
        "status": refreshed.canonical_status,
        "message": "Cancellation requested.",
    }


@router.get("/{job_id}/export")
def export_analysis(
    job_id: str,
    user: User = Depends(current_user),
):
    """Export complete VIMAS analysis metadata, frame detections, proposed events, and human review."""
    job = get_owned_job(job_id, user)
    if not is_terminal_status(job.state):
        raise HTTPException(status_code=409, detail="Analysis has not finished yet.")

    payload = {
        **job_dict(job, include_results=True),
        "model_name": job.model_name or Path(job.model_path).name,
        "export_format": "vimas-analysis-json",
        "annotated_video_available": analysis_manager.has_output_video(job),
    }

    download_name = Path(job.source_filename).stem or "vimas-analysis"
    filename = f"{download_name}-analysis.json"

    return JSONResponse(
        content=payload,
        headers={
            "Content-Disposition": build_content_disposition(
                "attachment", filename, fallback="vimas-analysis.json"
            ),
            "Cache-Control": "private, no-store",
        },
    )


@router.get("/{job_id}/export/phase5f")
def export_analysis_phase5f(
    job_id: str,
    user: User = Depends(current_user),
):
    """Export Phase 5F-compatible temporal validation JSON separating MODEL_PROPOSED and HUMAN_VERIFIED."""
    job = get_owned_job(job_id, user)
    if not is_terminal_status(job.state):
        raise HTTPException(status_code=409, detail="Analysis has not finished yet.")

    payload = build_phase5f_job_export(job)
    download_name = Path(job.source_filename).stem or "vimas-phase5f"
    filename = f"{download_name}-phase5f.json"

    return JSONResponse(
        content=payload,
        headers={
            "Content-Disposition": build_content_disposition(
                "attachment", filename, fallback="vimas-phase5f.json"
            ),
            "Cache-Control": "private, no-store",
        },
    )
