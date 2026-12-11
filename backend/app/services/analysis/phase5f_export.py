"""Phase 5F-compatible validation export builder for VIMAS Video Analysis jobs.

Maintains strict separation between:
  1. ``model_predictions`` / ``model_proposed_events`` (``MODEL_PROPOSED``)
  2. ``human_verified_annotations`` (``HUMAN_VERIFIED`` / ``HUMAN_REVIEWED``)

Produces export payloads compatible with ``scripts/ai/validate_fire_smoke_videos.py``
and ``scripts/ai/fire_smoke_video_manifest.schema.json`` without fabricating ground-truth
timestamps or automatically assigning calibration/test splits.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import re
from typing import Any

from app.services.ai.onnx_worker import sha256_file

CLIP_ID_RE = re.compile(r"[^A-Za-z0-9._-]+")

CLASSIFICATION_TO_SCENE_CATEGORY: dict[str, str] = {
    "fire_only": "fire",
    "fire": "fire",
    "smoke_only": "smoke",
    "smoke": "smoke",
    "both": "both",
    "negative": "negative",
    "hard_negative": "hard_negative",
}


def _safe_clip_id(raw: str) -> str:
    cleaned = CLIP_ID_RE.sub("_", raw.strip()).strip("_")
    return cleaned or "vimas_clip"


def build_phase5f_job_export(
    job: Any,
    *,
    compute_missing_sha256: bool = True,
) -> dict[str, Any]:
    """Build complete Phase 5F export JSON for one completed/reviewed video analysis job."""
    orig_path = Path(job.original_video_path or job.path)
    eff_path = Path(job.effective_processing_path or job.path)

    orig_sha = job.original_sha256
    if not orig_sha and compute_missing_sha256 and orig_path.is_file():
        try:
            orig_sha = sha256_file(orig_path)
        except OSError:
            orig_sha = None

    clip_id = _safe_clip_id(
        job.dataset_clip_id or Path(job.source_filename).stem or f"job_{job.id[:12]}"
    )
    source_recording_id = _safe_clip_id(job.source_recording_id or clip_id)
    source_group_id = _safe_clip_id(job.source_group_id or source_recording_id)

    review = dict(job.human_review or {})
    video_classification = review.get("video_classification")
    review_status = review.get("review_status") or "UNREVIEWED"
    raw_human_events = list(review.get("events") or [])

    # Only events explicitly confirmed as HUMAN_VERIFIED qualify as ground_truth_events
    verified_gt_events: list[dict[str, Any]] = []
    for idx, ev in enumerate(raw_human_events, start=1):
        ev_status = str(ev.get("review_status") or "").upper()
        cname = str(ev.get("class_name") or "").strip().lower()
        if ev_status != "HUMAN_VERIFIED" or cname not in {"fire", "smoke"}:
            continue
        start_s = float(ev.get("start_seconds", 0.0))
        end_s = float(ev.get("end_seconds", 0.0))
        if end_s <= start_s or end_s <= 0.0:
            continue
        gt_item: dict[str, Any] = {
            "event_id": str(ev.get("event_id") or f"{clip_id}__gt__{cname}__{idx:03d}"),
            "class_name": cname,
            "start_seconds": round(start_s, 4),
            "end_seconds": round(end_s, 4),
            "review_status": "verified",
        }
        if ev.get("confidence") is not None:
            gt_item["annotation_confidence"] = ev["confidence"]
        if ev.get("notes"):
            gt_item["notes"] = str(ev["notes"])
        verified_gt_events.append(gt_item)

    scene_category = (
        CLASSIFICATION_TO_SCENE_CATEGORY.get(str(video_classification or "").lower())
        if video_classification
        else None
    )

    # Check strict readiness for fire_smoke_video_manifest.schema.json
    ready_for_strict_manifest = False
    pending_reasons: list[str] = []
    if scene_category is None:
        pending_reasons.append(
            "Human video-level classification is not yet finalized (or marked 'uncertain')."
        )
    elif scene_category in {"fire", "smoke", "both"} and not verified_gt_events:
        pending_reasons.append(
            f"Video is classified as {video_classification!r}, so exact HUMAN_VERIFIED fire/smoke "
            "event start/end timestamps are still pending before strict Phase 5F ground-truth evaluation."
        )
    elif scene_category in {"negative", "hard_negative"} and verified_gt_events:
        pending_reasons.append(
            "Video is classified as negative/hard_negative but has positive HUMAN_VERIFIED events."
        )
    else:
        ready_for_strict_manifest = True

    width = max(16, int(job.resolution_width or job.frame_width or 640))
    height = max(16, int(job.resolution_height or job.frame_height or 480))
    duration_s = round(max(0.01, float(job.video_duration_s or 0.0)), 4)
    fps = round(max(0.1, float(job.source_fps or 25.0)), 4)

    manifest_video_entry: dict[str, Any] = {
        "clip_id": clip_id,
        "video_path": str(orig_path),
        "source_recording_id": source_recording_id,
        "source_group_id": source_group_id,
        "camera_id": str(job.dataset_source_name or "vimas_analysis"),
        "scene_category": scene_category or "uncertain",
        "duration_seconds": duration_s,
        "fps": fps,
        "resolution": {"width": width, "height": height},
        "ground_truth_events": verified_gt_events,
    }
    if orig_sha and len(orig_sha) == 64:
        manifest_video_entry["video_sha256"] = orig_sha
    if review.get("notes"):
        manifest_video_entry["notes"] = str(review["notes"])

    return {
        "export_format": "vimas-phase5f-video-analysis-v1",
        "schema_compatibility": {
            "manifest_schema_version": "1.0.0",
            "validator_script": "scripts/ai/validate_fire_smoke_videos.py",
            "manifest_schema_path": "scripts/ai/fire_smoke_video_manifest.schema.json",
            "ready_for_strict_manifest_evaluation": ready_for_strict_manifest,
            "pending_verification_notes": pending_reasons,
            "split_assignment": None,
            "anti_leakage_note": (
                "Splits are intentionally left unassigned during export; keep source_group_id "
                "intact when building calibration_manifest.json or test_manifest.json."
            ),
        },
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "job_id": job.id,
        "batch_id": job.batch_id,
        "job_status": job.canonical_status,
        "source": {
            "source_type": job.source_type,
            "source_filename": job.source_filename,
            "clip_id": clip_id,
            "dataset_source_name": job.dataset_source_name,
            "source_recording_id": source_recording_id,
            "source_group_id": source_group_id,
            "original_video_path": str(orig_path),
            "effective_processing_path": str(eff_path),
            "original_sha256": orig_sha,
            "duration_seconds": duration_s,
            "source_fps": fps,
            "resolution": {"width": width, "height": height},
            "video_codec": job.video_codec,
        },
        "model_metadata": {
            "model_id": job.model_id,
            "model_name": job.model_name,
            "model_role": job.model_role,
            "model_format": job.model_format,
            "weights_path": job.model_path,
            "model_sha256": job.model_sha256,
        },
        "inference_config": {
            "confidence_threshold": job.confidence,
            "sampling_fps": job.sampling_fps,
            "full_source_fps": job.sampling_fps is None or float(job.sampling_fps) <= 0.0,
            **(job.inference_config or {}),
        },
        "model_predictions": {
            "provenance": "MODEL_PROPOSED",
            "analyzed_frames_count": job.analyzed_frames_count,
            "skipped_frames_count": job.skipped_frames_count,
            "total_source_frames": job.total_frames,
            "detection_summary": dict(job.detection_summary or {}),
            "model_proposed_events": dict(job.proposed_events or {}),
            "frame_detections": list(job.results or []),
        },
        "human_verified_annotations": {
            "review_status": review_status,
            "video_classification": video_classification,
            "timestamps_verified": bool(review.get("timestamps_verified", False)),
            "reviewed_by": review.get("reviewed_by"),
            "reviewed_at": review.get("reviewed_at"),
            "notes": review.get("notes"),
            "events": raw_human_events,
            "verified_ground_truth_events": verified_gt_events,
        },
        "runtime_stats": dict(job.runtime_stats or {}),
        "processing_errors": {
            "job_error": job.error,
            "output_video_error": job.output_video_error,
        },
        "phase5f_manifest_video_entry": manifest_video_entry,
    }
