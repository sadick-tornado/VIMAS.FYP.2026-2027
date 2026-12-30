"""VIMAS Phase 5F — Temporal Fire & Smoke Video Validation & False Alarm Evaluation CLI.

Evaluates the verified FP32 static ``1x3x640x640`` ONNX Fire & Smoke model
through ONNX Runtime ``CPUExecutionProvider`` against manually annotated
calibration and held-out test video manifests, reporting:

  - Event-level detection metrics (Precision, Recall, F1) separately for ``fire`` & ``smoke``
  - False-alarm rates (per hour of negative video & per hour outside GT events, plus hard negatives)
  - Temporal metrics (detection latency mean/median/P95, time to first detection, persistence,
    in-event gaps, alert fragmentation, and recovery time after event end)
  - Runtime CPU telemetry (decode FPS, processed inference FPS, per-stage latency, peak RSS,
    CPU %, and real-time factor)
  - Optional calibration grid sweeps across sampling intervals (including VIMAS default 2.0s / 0.5 FPS)
    and temporal rules (strictly prohibited on the held-out ``test`` split)
  - Annotated video previews, false-positive/missed-event frame snapshots, and timeline charts

Preserves production VIMAS code, checkpoints, ONNX weights, datasets, and source videos untouched.
"""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import csv
import json
import os
from pathlib import Path
import re
import sys
import time
from typing import Any

import cv2
import numpy as np
import psutil

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS_AI_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_AI_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_AI_DIR))

try:
    from .benchmark_fire_smoke_cpu import (
        DEFAULT_EXPECTED_ONNX_SHA256,
        collect_system_info,
        get_process_peak_rss_mb,
        get_process_rss_mb,
        postprocess_yolo_onnx_output,
        preprocess_frame_letterbox_640,
        validate_and_plan_threads,
        verify_onnx_cpu_artifact,
        write_sha256_manifest,
    )
    from .evaluate_fire_smoke import CLASS_NAMES
    from .train_fire_smoke import atomic_write_json, atomic_write_text, sha256_file
except ImportError:  # pragma: no cover - direct CLI execution
    from benchmark_fire_smoke_cpu import (
        DEFAULT_EXPECTED_ONNX_SHA256,
        collect_system_info,
        get_process_peak_rss_mb,
        get_process_rss_mb,
        postprocess_yolo_onnx_output,
        preprocess_frame_letterbox_640,
        validate_and_plan_threads,
        verify_onnx_cpu_artifact,
        write_sha256_manifest,
    )
    from evaluate_fire_smoke import CLASS_NAMES
    from train_fire_smoke import atomic_write_json, atomic_write_text, sha256_file

DEFAULT_VIDEO_DATASET_DIR = Path(
    os.environ.get("PHASE5F_DATASET_DIR", str(Path.home() / "datasets" / "vimas_fire_smoke_videos"))
).expanduser()
DEFAULT_PHASE5F_OUTPUT_ROOT = Path.home() / "vimas-benchmarks" / "phase5f"
VALID_SPLITS = frozenset({"calibration", "test"})
VALID_SCENE_CATEGORIES = frozenset({"fire", "smoke", "both", "negative", "hard_negative"})
VALID_REVIEW_STATUSES = frozenset({"reviewed", "verified", "preliminary", "consensus"})
CLIP_ID_RE = re.compile(r"^[A-Za-z0-9._-]+$")
SHA256_RE = re.compile(r"^[a-fA-F0-9]{64}$")


class ManifestValidationError(ValueError):
    """Raised when a Phase 5F video or event manifest violates schema or integrity rules."""


class DataLeakageError(ValueError):
    """Raised when calibration/test separation or anti-leakage rules are violated."""


class CorruptVideoError(RuntimeError):
    """Raised when one or more video files are unreadable or corrupted."""


@dataclass(frozen=True)
class TemporalAggregationConfig:
    sample_fps: float = 0.5  # 0.5 FPS matches VIMAS default 2.0s fire_smoke_interval
    min_consecutive_detections: int = 2
    window_size_seconds: float | None = None
    min_detections_in_window: int | None = None
    max_gap_seconds: float = 2.0
    max_gap_frames: int = 1
    min_event_duration_seconds: float = 0.0
    event_clearing_frames: int = 2
    event_separation_seconds: float = 0.0
    cooldown_seconds: float = 0.0
    match_tolerance_seconds: float = 0.0

    def validate(self) -> None:
        if self.sample_fps <= 0.0:
            raise ValueError(f"sample_fps must be > 0, got {self.sample_fps}")
        if self.min_consecutive_detections < 1:
            raise ValueError("min_consecutive_detections must be >= 1")
        if self.window_size_seconds is not None and self.window_size_seconds <= 0.0:
            raise ValueError("window_size_seconds must be > 0 when provided")
        if self.min_detections_in_window is not None and self.min_detections_in_window < 1:
            raise ValueError("min_detections_in_window must be >= 1 when provided")
        if (self.window_size_seconds is None) != (self.min_detections_in_window is None):
            raise ValueError("window_size_seconds and min_detections_in_window must be set together")
        if self.max_gap_seconds < 0.0:
            raise ValueError("max_gap_seconds must be >= 0")
        if self.max_gap_frames < 0:
            raise ValueError("max_gap_frames must be >= 0")
        if self.min_event_duration_seconds < 0.0:
            raise ValueError("min_event_duration_seconds must be >= 0")
        if self.event_clearing_frames < 1:
            raise ValueError("event_clearing_frames must be >= 1")
        if self.event_separation_seconds < 0.0:
            raise ValueError("event_separation_seconds must be >= 0")
        if self.cooldown_seconds < 0.0:
            raise ValueError("cooldown_seconds must be >= 0")
        if self.match_tolerance_seconds < 0.0:
            raise ValueError("match_tolerance_seconds must be >= 0")


def _resolve_video_path(raw_path: str, *, manifest_path: Path, dataset_dir: Path | None) -> Path:
    candidate = Path(raw_path).expanduser()
    if candidate.is_absolute():
        return candidate.resolve()
    if dataset_dir is not None:
        under_ds = (dataset_dir / candidate).resolve()
        if under_ds.exists():
            return under_ds
    return (manifest_path.parent / candidate).resolve()


def _probe_video_file(video_path: Path) -> dict[str, Any]:
    """Verify video file opens cleanly and decodes its first frame."""
    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        cap.release()
        raise CorruptVideoError(f"OpenCV VideoCapture failed to open video: {video_path}")
    try:
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0)
        frame_count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
        height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
        ok, frame = cap.read()
        if not ok or frame is None or getattr(frame, "size", 0) <= 0:
            raise CorruptVideoError(f"Video opened but failed to decode first frame: {video_path}")
        act_h, act_w = int(frame.shape[0]), int(frame.shape[1])
        if act_h <= 0 or act_w <= 0:
            raise CorruptVideoError(f"Invalid decoded frame dimensions ({act_w}x{act_h}): {video_path}")
        return {
            "opened": True,
            "reported_fps": round(fps, 4),
            "reported_frame_count": frame_count,
            "width": width or act_w,
            "height": height or act_h,
            "first_frame_decoded": True,
        }
    finally:
        cap.release()


def _parse_manifest_entries(
    manifest_path: Path,
    *,
    dataset_dir: Path | None = None,
    allow_placeholder: bool = False,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Video manifest file does not exist: {manifest_path}")
    try:
        raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ManifestValidationError(f"Invalid JSON in manifest {manifest_path}: {exc}") from exc
    if not isinstance(raw, dict):
        raise ManifestValidationError(f"Manifest root must be a JSON object: {manifest_path}")

    for req_key in ("schema_version", "dataset_name", "dataset_source", "split", "videos"):
        if req_key not in raw:
            raise ManifestValidationError(f"Manifest {manifest_path} missing required field {req_key!r}")

    if raw["schema_version"] != "1.0.0":
        raise ManifestValidationError(f"Unsupported manifest schema_version: {raw['schema_version']!r}")
    if raw["split"] not in VALID_SPLITS:
        raise ManifestValidationError(f"Invalid manifest split {raw['split']!r}; expected one of {sorted(VALID_SPLITS)}")
    if not str(raw["dataset_name"]).strip() or not str(raw["dataset_source"]).strip():
        raise ManifestValidationError("Manifest dataset_name and dataset_source must be non-empty strings")

    if bool(raw.get("example_only")) and not allow_placeholder:
        raise ManifestValidationError(
            f"Refusing to run validation on illustrative placeholder manifest {manifest_path} "
            "('example_only': true). Provide a real annotated calibration_manifest.json or test_manifest.json."
        )

    videos = raw.get("videos")
    if not isinstance(videos, list) or not videos:
        raise ManifestValidationError(f"Manifest {manifest_path} must contain a non-empty 'videos' list")

    return raw, videos


def validate_video_manifest(
    manifest_path: str | Path,
    *,
    expected_split: str | None = None,
    dataset_dir: str | Path | None = None,
    other_manifest_path: str | Path | None = None,
    check_videos: bool = True,
    compute_video_sha256: bool = True,
    allow_placeholder: bool = False,
    allow_corrupt_videos: bool = False,
    strict: bool = True,
) -> dict[str, Any]:
    """Validate manifest schema, event intervals, anti-leakage rules, and source video readability."""
    m_path = Path(manifest_path).expanduser().resolve()
    ds_dir = Path(dataset_dir).expanduser().resolve() if dataset_dir else None
    raw, videos = _parse_manifest_entries(m_path, dataset_dir=ds_dir, allow_placeholder=allow_placeholder)

    if expected_split is not None:
        if expected_split not in VALID_SPLITS:
            raise ValueError(f"Invalid expected_split {expected_split!r}; must be 'calibration' or 'test'")
        if raw["split"] != expected_split:
            raise DataLeakageError(
                f"Manifest split {raw['split']!r} does not match requested --split {expected_split!r}"
            )

    errors: list[str] = []
    leakage_violations: list[str] = []
    missing_videos: list[dict[str, Any]] = []
    corrupt_videos: list[dict[str, Any]] = []
    validated_entries: list[dict[str, Any]] = []

    seen_clips: set[str] = set()
    seen_events: set[str] = set()
    split_groups: dict[str, set[str]] = {"calibration": set(), "test": set()}
    split_recordings: dict[str, set[str]] = {"calibration": set(), "test": set()}
    split_paths: dict[str, set[str]] = {"calibration": set(), "test": set()}
    split_shas: dict[str, set[str]] = {"calibration": set(), "test": set()}

    required_vid_keys = (
        "clip_id",
        "video_path",
        "source_recording_id",
        "camera_id",
        "split",
        "scene_category",
        "duration_seconds",
        "fps",
        "resolution",
        "ground_truth_events",
    )

    for idx, entry in enumerate(videos):
        if not isinstance(entry, dict):
            errors.append(f"videos[{idx}] is not a JSON object")
            continue

        missing_keys = [k for k in required_vid_keys if k not in entry]
        if missing_keys:
            errors.append(f"videos[{idx}] missing required fields: {missing_keys}")
            continue

        clip_id = str(entry["clip_id"]).strip()
        if not clip_id or not CLIP_ID_RE.match(clip_id):
            errors.append(f"videos[{idx}] invalid clip_id {entry['clip_id']!r}")
            continue
        if clip_id in seen_clips:
            errors.append(f"Duplicate clip_id {clip_id!r}")
            continue
        seen_clips.add(clip_id)

        if "PLACEHOLDER" in str(entry["video_path"]) and not allow_placeholder:
            errors.append(f"Clip {clip_id!r} references PLACEHOLDER video_path {entry['video_path']!r}")

        v_split = entry["split"]
        if v_split not in VALID_SPLITS:
            errors.append(f"Clip {clip_id!r} invalid split {v_split!r}")
            continue
        if v_split != raw["split"]:
            leakage_violations.append(
                f"Clip {clip_id!r} has split={v_split!r} inside {raw['split']!r} manifest"
            )
        if expected_split and v_split != expected_split:
            leakage_violations.append(
                f"Clip {clip_id!r} belongs to {v_split!r}, not requested {expected_split!r}"
            )

        rec_id = str(entry["source_recording_id"]).strip()
        grp_id = str(entry.get("source_group_id") or rec_id).strip()
        cam_id = str(entry["camera_id"]).strip()
        if not rec_id or not grp_id or not cam_id:
            errors.append(f"Clip {clip_id!r} must have non-empty source_recording_id, source_group_id, and camera_id")
            continue

        split_recordings[v_split].add(rec_id)
        split_groups[v_split].add(grp_id)

        scene_cat = entry["scene_category"]
        if scene_cat not in VALID_SCENE_CATEGORIES:
            errors.append(f"Clip {clip_id!r} invalid scene_category {scene_cat!r}")
            continue

        try:
            dur = float(entry["duration_seconds"])
            fps = float(entry["fps"])
        except (TypeError, ValueError):
            errors.append(f"Clip {clip_id!r} has non-numeric duration_seconds or fps")
            continue
        if dur <= 0.0 or fps <= 0.0:
            errors.append(f"Clip {clip_id!r} duration_seconds ({dur}) and fps ({fps}) must be > 0")
            continue

        res = entry.get("resolution")
        if (
            not isinstance(res, dict)
            or isinstance(res.get("width"), bool)
            or isinstance(res.get("height"), bool)
            or int(res.get("width", 0)) < 16
            or int(res.get("height", 0)) < 16
        ):
            errors.append(f"Clip {clip_id!r} has invalid resolution {res!r}")
            continue

        gt_events = entry.get("ground_truth_events")
        if not isinstance(gt_events, list):
            errors.append(f"Clip {clip_id!r} ground_truth_events must be a list")
            continue

        if scene_cat in {"negative", "hard_negative"} and len(gt_events) > 0:
            errors.append(
                f"Clip {clip_id!r} is marked {scene_cat!r} but contains {len(gt_events)} ground_truth_events"
            )
        if scene_cat in {"fire", "smoke", "both"} and len(gt_events) == 0:
            errors.append(
                f"Clip {clip_id!r} is marked {scene_cat!r} (positive) but is missing ground_truth_events annotations"
            )

        events_by_class: dict[str, list[tuple[float, float, str]]] = {"fire": [], "smoke": []}
        normalized_events: list[dict[str, Any]] = []
        for e_idx, ev in enumerate(gt_events):
            if not isinstance(ev, dict):
                errors.append(f"Clip {clip_id!r} event[{e_idx}] must be an object")
                continue
            ev_missing = [k for k in ("event_id", "class_name", "start_seconds", "end_seconds", "review_status") if k not in ev]
            if ev_missing:
                errors.append(f"Clip {clip_id!r} event[{e_idx}] missing fields: {ev_missing}")
                continue
            ev_id = str(ev["event_id"]).strip()
            if not ev_id:
                errors.append(f"Clip {clip_id!r} event[{e_idx}] has empty event_id")
                continue
            if ev_id in seen_events:
                errors.append(f"Duplicate event_id {ev_id!r} across manifest")
                continue
            seen_events.add(ev_id)

            cname = str(ev["class_name"]).strip().lower()
            if cname not in CLASS_NAMES:
                errors.append(f"Clip {clip_id!r} event {ev_id!r} invalid class_name {ev['class_name']!r}")
                continue

            rev_status = str(ev["review_status"]).strip().lower()
            if rev_status not in VALID_REVIEW_STATUSES:
                errors.append(f"Clip {clip_id!r} event {ev_id!r} invalid review_status {ev['review_status']!r}")
                continue

            try:
                s_t = float(ev["start_seconds"])
                e_t = float(ev["end_seconds"])
            except (TypeError, ValueError):
                errors.append(f"Clip {clip_id!r} event {ev_id!r} non-numeric timestamps")
                continue

            if s_t < 0.0 or e_t <= s_t or e_t > (dur + 0.5):
                errors.append(
                    f"Clip {clip_id!r} event {ev_id!r} invalid timestamps "
                    f"[{s_t}, {e_t}] for clip duration {dur}s"
                )
                continue

            events_by_class[cname].append((s_t, e_t, ev_id))
            normalized_events.append(
                {
                    "event_id": ev_id,
                    "class_name": cname,
                    "start_seconds": s_t,
                    "end_seconds": e_t,
                    "review_status": rev_status,
                    "annotation_confidence": ev.get("annotation_confidence", "reviewed"),
                    "notes": ev.get("notes", ""),
                }
            )

        # Check positive category class coverage
        present_classes = {c for c, lst in events_by_class.items() if lst}
        if scene_cat == "fire" and "fire" not in present_classes:
            errors.append(f"Clip {clip_id!r} has scene_category='fire' but no 'fire' ground_truth_events")
        elif scene_cat == "smoke" and "smoke" not in present_classes:
            errors.append(f"Clip {clip_id!r} has scene_category='smoke' but no 'smoke' ground_truth_events")
        elif scene_cat == "both" and present_classes != {"fire", "smoke"}:
            errors.append(f"Clip {clip_id!r} has scene_category='both' but annotated classes={sorted(present_classes)}")

        # Reject overlapping same-class events within the same clip (cross-class overlap in 'both' is valid)
        for cname, intervals in events_by_class.items():
            ordered = sorted(intervals, key=lambda x: (x[0], x[1]))
            for prev, curr in zip(ordered, ordered[1:]):
                if curr[0] < prev[1]:
                    errors.append(
                        f"Clip {clip_id!r} has overlapping same-class ({cname}) ground-truth events: "
                        f"{prev[2]} [{prev[0]}, {prev[1]}] overlaps {curr[2]} [{curr[0]}, {curr[1]}]"
                    )

        resolved_vid = _resolve_video_path(str(entry["video_path"]), manifest_path=m_path, dataset_dir=ds_dir)
        split_paths[v_split].add(str(resolved_vid))

        sup_sha = entry.get("video_sha256")
        if sup_sha is not None and not SHA256_RE.match(str(sup_sha)):
            errors.append(f"Clip {clip_id!r} has invalid video_sha256 format {sup_sha!r}")
            sup_sha = None

        actual_sha: str | None = None
        probe_info: dict[str, Any] | None = None
        clip_healthy = True

        if check_videos:
            if not resolved_vid.is_file():
                clip_healthy = False
                missing_videos.append({"clip_id": clip_id, "video_path": str(resolved_vid)})
            else:
                if compute_video_sha256 or sup_sha is not None:
                    actual_sha = sha256_file(resolved_vid)
                    split_shas[v_split].add(actual_sha)
                    if sup_sha is not None and actual_sha.lower() != str(sup_sha).lower():
                        errors.append(
                            f"Clip {clip_id!r} SHA-256 mismatch: expected={sup_sha}, actual={actual_sha}"
                        )
                try:
                    probe_info = _probe_video_file(resolved_vid)
                except CorruptVideoError as exc:
                    clip_healthy = False
                    corrupt_videos.append({"clip_id": clip_id, "video_path": str(resolved_vid), "error": str(exc)})
        elif sup_sha is not None:
            actual_sha = str(sup_sha).lower()
            split_shas[v_split].add(actual_sha)

        cap_cond = dict(entry.get("capture_conditions") or {})
        validated_entries.append(
            {
                "clip_id": clip_id,
                "video_path": str(resolved_vid),
                "video_sha256": actual_sha,
                "source_recording_id": rec_id,
                "source_group_id": grp_id,
                "camera_id": cam_id,
                "split": v_split,
                "scene_category": scene_cat,
                "duration_seconds": dur,
                "fps": fps,
                "resolution": {"width": int(res["width"]), "height": int(res["height"])},
                "capture_conditions": cap_cond,
                "ground_truth_events": sorted(normalized_events, key=lambda e: (e["start_seconds"], e["class_name"])),
                "probe_info": probe_info,
                "healthy": clip_healthy,
            }
        )

    # Cross-manifest leakage verification (e.g., calibration_manifest.json vs test_manifest.json)
    if other_manifest_path is not None:
        o_path = Path(other_manifest_path).expanduser().resolve()
        other_raw, other_videos = _parse_manifest_entries(o_path, dataset_dir=ds_dir, allow_placeholder=allow_placeholder)
        for o_entry in other_videos:
            if not isinstance(o_entry, dict):
                continue
            o_split = o_entry.get("split")
            if o_split not in VALID_SPLITS or o_split == raw["split"]:
                continue
            o_rec = str(o_entry.get("source_recording_id", "")).strip()
            o_grp = str(o_entry.get("source_group_id") or o_rec).strip()
            if o_rec:
                split_recordings[o_split].add(o_rec)
            if o_grp:
                split_groups[o_split].add(o_grp)
            if o_entry.get("video_path"):
                split_paths[o_split].add(str(_resolve_video_path(str(o_entry["video_path"]), manifest_path=o_path, dataset_dir=ds_dir)))
            if o_entry.get("video_sha256"):
                split_shas[o_split].add(str(o_entry["video_sha256"]).lower())

    shared_recs = sorted(split_recordings["calibration"] & split_recordings["test"])
    shared_grps = sorted(split_groups["calibration"] & split_groups["test"])
    shared_paths = sorted(split_paths["calibration"] & split_paths["test"])
    shared_shas = sorted(split_shas["calibration"] & split_shas["test"])
    if shared_recs:
        leakage_violations.append(f"Shared source_recording_id across calibration & test: {shared_recs}")
    if shared_grps:
        leakage_violations.append(f"Shared source_group_id across calibration & test: {shared_grps}")
    if shared_paths:
        leakage_violations.append(f"Shared video_path across calibration & test: {shared_paths}")
    if shared_shas:
        leakage_violations.append(f"Shared video_sha256 across calibration & test: {shared_shas}")

    # Inventory provenance / independence summary
    unique_recordings = sorted({v["source_recording_id"] for v in validated_entries})
    unique_groups = sorted({v["source_group_id"] for v in validated_entries})
    total_hours = sum(v["duration_seconds"] for v in validated_entries) / 3600.0
    total_gt_events = sum(len(v["ground_truth_events"]) for v in validated_entries)

    report = {
        "valid": (
            len(errors) == 0
            and len(leakage_violations) == 0
            and len(missing_videos) == 0
            and len(corrupt_videos) == 0
        ),
        "manifest_path": str(m_path),
        "other_manifest_path": str(Path(other_manifest_path).expanduser().resolve()) if other_manifest_path else None,
        "dataset_name": raw["dataset_name"],
        "dataset_source": raw["dataset_source"],
        "collection_date": raw.get("collection_date"),
        "split": raw["split"],
        "clip_count": len(validated_entries),
        "independent_source_recordings": len(unique_recordings),
        "independent_source_groups": len(unique_groups),
        "total_duration_hours": round(total_hours, 4),
        "total_gt_events": total_gt_events,
        "errors": errors,
        "leakage_violations": leakage_violations,
        "missing_videos": missing_videos,
        "corrupt_videos": corrupt_videos,
        "videos": validated_entries,
    }

    if strict:
        if leakage_violations:
            raise DataLeakageError("; ".join(leakage_violations))
        if errors:
            raise ManifestValidationError("Manifest validation failed:\n  - " + "\n  - ".join(errors))
        if missing_videos:
            missing_desc = ", ".join(m["video_path"] for m in missing_videos)
            raise FileNotFoundError(f"Missing video file(s) referenced in manifest: {missing_desc}")
        if corrupt_videos and not allow_corrupt_videos:
            bad_desc = ", ".join(c["video_path"] for c in corrupt_videos)
            raise CorruptVideoError(f"Corrupt or unreadable video file(s): {bad_desc}")

    return report


def _extract_frame_timestamp_s(
    frame_idx: int,
    native_fps: float,
    raw_pos_msec: float | None,
    prev_pos_msec: float | None,
) -> tuple[float, float | None]:
    """Return strictly non-decreasing timestamp in seconds for decoded frame index."""
    fallback_t = frame_idx / native_fps
    if raw_pos_msec is not None and np.isfinite(raw_pos_msec):
        if frame_idx == 0 and raw_pos_msec >= 0.0:
            # Prefer 0.0 for frame 0 unless container explicitly starts at a non-zero offset
            return (round(raw_pos_msec / 1000.0, 6) if raw_pos_msec > 0.0 else 0.0), float(raw_pos_msec)
        if frame_idx > 0 and prev_pos_msec is not None and raw_pos_msec > prev_pos_msec + 1e-6:
            return round(raw_pos_msec / 1000.0, 6), float(raw_pos_msec)
    return round(fallback_t, 6), prev_pos_msec


def decode_and_infer_video(
    clip_entry: dict[str, Any],
    *,
    ort_session: Any,
    input_name: str,
    sample_fps: float,
    conf_threshold: float = 0.25,
    iou_threshold: float = 0.60,
    max_det: int = 300,
) -> dict[str, Any]:
    """Deterministically sample frames from a video and execute ONNX CPU inference."""
    if sample_fps <= 0.0:
        raise ValueError(f"sample_fps must be > 0, got {sample_fps}")

    vid_path = Path(clip_entry["video_path"])
    cap = cv2.VideoCapture(str(vid_path))
    if not cap.isOpened():
        cap.release()
        raise CorruptVideoError(f"Could not open video for inference: {vid_path}")

    proc = psutil.Process(os.getpid())
    proc.cpu_percent(interval=None)
    psutil.cpu_percent(interval=None)
    sampled_rss_max = get_process_rss_mb(proc)

    native_fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0)
    if not (0.1 <= native_fps <= 240.0):
        native_fps = float(clip_entry["fps"])

    dt = 1.0 / float(sample_fps)
    sample_k = 0
    next_sample_t = 0.0

    sampled_frames: list[dict[str, Any]] = []
    decode_ms_list: list[float] = []
    pre_ms_list: list[float] = []
    inf_ms_list: list[float] = []
    post_ms_list: list[float] = []
    e2e_ms_list: list[float] = []
    decode_errors: list[dict[str, Any]] = []

    frame_idx = 0
    prev_pos_msec: float | None = None
    last_timestamp_s = 0.0
    orig_hw: tuple[int, int] | None = None
    reported_frame_count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)

    t_wall0 = time.perf_counter_ns()
    try:
        while True:
            t_d0 = time.perf_counter_ns()
            ok, frame = cap.read()
            d_ms = (time.perf_counter_ns() - t_d0) / 1_000_000.0
            if not ok:
                if frame_idx == 0:
                    raise CorruptVideoError(f"Video produced zero decodable frames: {vid_path}")
                break

            decode_ms_list.append(d_ms)
            if frame is None or getattr(frame, "size", 0) <= 0:
                decode_errors.append(
                    {"frame_index": frame_idx, "error": "Empty/corrupt frame decoded mid-stream"}
                )
                frame_idx += 1
                continue

            cur_h, cur_w = int(frame.shape[0]), int(frame.shape[1])
            if orig_hw is None:
                orig_hw = (cur_h, cur_w)

            raw_pos = float(cap.get(cv2.CAP_PROP_POS_MSEC))
            timestamp_s, prev_pos_msec = _extract_frame_timestamp_s(
                frame_idx, native_fps, raw_pos, prev_pos_msec
            )
            last_timestamp_s = max(last_timestamp_s, timestamp_s)

            if timestamp_s + 1e-6 >= next_sample_t:
                t_p0 = time.perf_counter_ns()
                tensor, ratio_pad = preprocess_frame_letterbox_640(frame, imgsz=640)
                p_ms = (time.perf_counter_ns() - t_p0) / 1_000_000.0

                t_i0 = time.perf_counter_ns()
                ort_out = ort_session.run(None, {input_name: tensor})
                i_ms = (time.perf_counter_ns() - t_i0) / 1_000_000.0
                if not ort_out or not bool(np.all(np.isfinite(np.asarray(ort_out[0])))):
                    raise ValueError(
                        f"Non-finite ONNX inference output in clip={clip_entry['clip_id']} frame={frame_idx}"
                    )

                t_post0 = time.perf_counter_ns()
                norm_dets = postprocess_yolo_onnx_output(
                    ort_out[0],
                    orig_hw=(cur_h, cur_w),
                    ratio_pad=ratio_pad,
                    conf_threshold=conf_threshold,
                    iou_threshold=iou_threshold,
                    max_det=max_det,
                )
                # Attach exact pixel bbox_xyxy alongside normalized coordinates
                enriched_dets: list[dict[str, Any]] = []
                for det in norm_dets:
                    b = det["bbox"]
                    det_copy = dict(det)
                    det_copy["bbox_xyxy_px"] = [
                        round(b["x1"] * cur_w, 2),
                        round(b["y1"] * cur_h, 2),
                        round(b["x2"] * cur_w, 2),
                        round(b["y2"] * cur_h, 2),
                    ]
                    enriched_dets.append(det_copy)
                post_ms = (time.perf_counter_ns() - t_post0) / 1_000_000.0

                pre_ms_list.append(p_ms)
                inf_ms_list.append(i_ms)
                post_ms_list.append(post_ms)
                e2e_ms_list.append(p_ms + i_ms + post_ms)

                sampled_frames.append(
                    {
                        "sample_index": len(sampled_frames),
                        "source_frame_index": frame_idx,
                        "timestamp_s": round(timestamp_s, 4),
                        "orig_width": cur_w,
                        "orig_height": cur_h,
                        "detections": enriched_dets,
                    }
                )

                while sample_k * dt <= timestamp_s + 1e-6:
                    sample_k += 1
                next_sample_t = sample_k * dt
                if len(sampled_frames) % 16 == 0:
                    sampled_rss_max = max(sampled_rss_max, get_process_rss_mb(proc))

            frame_idx += 1
    finally:
        cap.release()

    wall_s = max((time.perf_counter_ns() - t_wall0) / 1_000_000_000.0, 1e-9)
    proc_cpu = float(proc.cpu_percent(interval=None))
    sys_cpu = float(psutil.cpu_percent(interval=None))
    peak_rss_mb = get_process_peak_rss_mb(proc, sampled_rss_max)

    actual_duration_s = round(max(float(clip_entry["duration_seconds"]), last_timestamp_s), 4)
    return {
        "clip_id": clip_entry["clip_id"],
        "video_path": str(vid_path),
        "scene_category": clip_entry.get("scene_category", "unknown"),
        "capture_conditions": dict(clip_entry.get("capture_conditions") or {}),
        "ground_truth_events": list(clip_entry.get("ground_truth_events") or []),
        "orig_width": orig_hw[1] if orig_hw else clip_entry["resolution"]["width"],
        "orig_height": orig_hw[0] if orig_hw else clip_entry["resolution"]["height"],
        "decoded_frames_count": frame_idx,
        "reported_frame_count": reported_frame_count,
        "sampled_frames_count": len(sampled_frames),
        "native_fps": round(native_fps, 4),
        "sample_fps": float(sample_fps),
        "effective_duration_seconds": actual_duration_s,
        "decode_errors": decode_errors,
        "wall_seconds": round(wall_s, 6),
        "timing": {
            "decode_ms": decode_ms_list,
            "preprocess_ms": pre_ms_list,
            "inference_ms": inf_ms_list,
            "postprocess_ms": post_ms_list,
            "end_to_end_ms": e2e_ms_list,
        },
        "process_cpu_percent": round(proc_cpu, 2),
        "system_cpu_percent": round(sys_cpu, 2),
        "peak_rss_mb": round(peak_rss_mb, 3),
        "sampled_frames": sampled_frames,
    }


def aggregate_temporal_events(
    sampled_frames: list[dict[str, Any]],
    *,
    clip_id: str,
    config: TemporalAggregationConfig,
) -> dict[str, list[dict[str, Any]]]:
    """Aggregate frame-level detections into predicted ``fire`` & ``smoke`` temporal events."""
    config.validate()
    if not sampled_frames:
        return {cname: [] for cname in CLASS_NAMES}

    by_class: dict[str, list[dict[str, Any]]] = {}
    for cname in CLASS_NAMES:
        raw_episodes: list[dict[str, Any]] = []
        # Pending candidate detections before confirmation threshold is met
        cand_samples: list[tuple[int, float, float]] = []
        consec_streak = 0
        cand_empty_streak = 0
        window_positives: list[float] = []

        # Active confirmed episode state
        active: dict[str, Any] | None = None

        for frame in sampled_frames:
            s_idx = int(frame["sample_index"])
            t_s = float(frame["timestamp_s"])
            cls_dets = [d for d in frame["detections"] if str(d.get("class_name", "")).lower() == cname]
            has_pos = len(cls_dets) > 0
            max_conf = max(float(d["confidence"]) for d in cls_dets) if has_pos else 0.0

            if config.window_size_seconds is not None:
                if has_pos:
                    window_positives.append(t_s)
                window_positives = [
                    tp for tp in window_positives if (t_s - tp) <= (config.window_size_seconds + 1e-9)
                ]

            if active is None:
                if has_pos:
                    consec_streak += 1
                    cand_empty_streak = 0
                    cand_samples.append((s_idx, t_s, max_conf))
                else:
                    cand_empty_streak += 1
                    consec_streak = 0
                    last_cand_t = cand_samples[-1][1] if cand_samples else t_s
                    if cand_empty_streak > config.max_gap_frames or (t_s - last_cand_t) > (config.max_gap_seconds + 1e-9):
                        cand_samples.clear()

                consec_ok = consec_streak >= config.min_consecutive_detections
                window_ok = (
                    config.window_size_seconds is not None
                    and config.min_detections_in_window is not None
                    and len(window_positives) >= config.min_detections_in_window
                )
                if has_pos and (consec_ok or window_ok):
                    first_s_idx, first_t, _ = cand_samples[0]
                    confs = [c[2] for c in cand_samples]
                    active = {
                        "clip_id": clip_id,
                        "class_name": cname,
                        "onset_first_detection_s": round(first_t, 4),
                        "trigger_time_s": round(t_s, 4),
                        "last_detection_s": round(t_s, 4),
                        "cleared_at_s": None,
                        "active_at_clip_end": False,
                        "positive_sample_indices": [c[0] for c in cand_samples],
                        "positive_timestamps_s": [round(c[1], 4) for c in cand_samples],
                        "confidences": confs,
                        "total_samples_in_episode": (s_idx - first_s_idx) + 1,
                        "gap_frames_count": ((s_idx - first_s_idx) + 1) - len(cand_samples),
                        "empty_streak": 0,
                    }
                    cand_samples.clear()
                    consec_streak = 0
                    cand_empty_streak = 0
            else:
                active["total_samples_in_episode"] += 1
                if has_pos:
                    active["last_detection_s"] = round(t_s, 4)
                    active["empty_streak"] = 0
                    active["positive_sample_indices"].append(s_idx)
                    active["positive_timestamps_s"].append(round(t_s, 4))
                    active["confidences"].append(max_conf)
                else:
                    active["empty_streak"] += 1
                    active["gap_frames_count"] += 1
                    gap_elapsed = t_s - float(active["last_detection_s"])
                    if (
                        active["empty_streak"] >= config.event_clearing_frames
                        and gap_elapsed > (config.max_gap_seconds + 1e-9)
                    ):
                        active["cleared_at_s"] = round(t_s, 4)
                        raw_episodes.append(active)
                        active = None

        if active is not None:
            active["active_at_clip_end"] = True
            raw_episodes.append(active)

        # Merge episodes separated by <= event_separation_seconds (if configured)
        merged: list[dict[str, Any]] = []
        for ep in raw_episodes:
            if (
                merged
                and config.event_separation_seconds > 0.0
                and (ep["onset_first_detection_s"] - merged[-1]["last_detection_s"])
                <= (config.event_separation_seconds + 1e-9)
            ):
                prev = merged[-1]
                prev["last_detection_s"] = ep["last_detection_s"]
                prev["cleared_at_s"] = ep["cleared_at_s"]
                prev["active_at_clip_end"] = ep["active_at_clip_end"]
                prev["positive_sample_indices"].extend(ep["positive_sample_indices"])
                prev["positive_timestamps_s"].extend(ep["positive_timestamps_s"])
                prev["confidences"].extend(ep["confidences"])
                prev["total_samples_in_episode"] += ep["total_samples_in_episode"]
                prev["gap_frames_count"] += ep["gap_frames_count"]
            else:
                merged.append(ep)

        # Filter by minimum confirmed duration and apply alert cooldown tracking
        final_events: list[dict[str, Any]] = []
        last_alert_emit_t: float | None = None
        for idx, ep in enumerate(merged, start=1):
            confirmed_duration = float(ep["last_detection_s"]) - float(ep["trigger_time_s"])
            if confirmed_duration + 1e-9 < config.min_event_duration_seconds:
                continue

            trig_t = float(ep["trigger_time_s"])
            suppressed = (
                config.cooldown_seconds > 0.0
                and last_alert_emit_t is not None
                and (trig_t - last_alert_emit_t) < (config.cooldown_seconds - 1e-9)
            )
            if not suppressed:
                last_alert_emit_t = trig_t

            n_pos = len(ep["positive_sample_indices"])
            n_tot = max(1, int(ep["total_samples_in_episode"]))
            final_events.append(
                {
                    "predicted_event_id": f"{clip_id}__{cname}__{idx:03d}",
                    "clip_id": clip_id,
                    "class_name": cname,
                    "onset_first_detection_s": ep["onset_first_detection_s"],
                    "trigger_time_s": ep["trigger_time_s"],
                    "last_detection_s": ep["last_detection_s"],
                    "cleared_at_s": ep["cleared_at_s"],
                    "active_at_clip_end": ep["active_at_clip_end"],
                    "duration_from_trigger_s": round(max(0.0, confirmed_duration), 4),
                    "duration_from_onset_s": round(
                        max(0.0, float(ep["last_detection_s"]) - float(ep["onset_first_detection_s"])), 4
                    ),
                    "detection_count": n_pos,
                    "gap_frames_count": int(ep["gap_frames_count"]),
                    "persistence_ratio": round(n_pos / n_tot, 4),
                    "max_confidence": round(float(max(ep["confidences"])), 4),
                    "mean_confidence": round(float(np.mean(ep["confidences"])), 4),
                    "alert_emitted": not suppressed,
                    "suppressed_by_cooldown": suppressed,
                    "positive_timestamps_s": ep["positive_timestamps_s"],
                }
            )
        by_class[cname] = final_events

    return by_class


def _intervals_overlap(a_start: float, a_end: float, b_start: float, b_end: float, *, tol: float = 0.0) -> bool:
    return (a_start <= (b_end + tol + 1e-9)) and (a_end >= (b_start - tol - 1e-9))


def _summarize_scalar_distribution(values: list[float]) -> dict[str, Any]:
    if not values:
        return {"count": 0, "mean": None, "median": None, "p95": None, "min": None, "max": None}
    arr = np.asarray(values, dtype=np.float64)
    return {
        "count": len(values),
        "mean": round(float(np.mean(arr)), 4),
        "median": round(float(np.percentile(arr, 50)), 4),
        "p95": round(float(np.percentile(arr, 95)), 4),
        "min": round(float(np.min(arr)), 4),
        "max": round(float(np.max(arr)), 4),
    }


def evaluate_video_validation(
    clip_records: list[dict[str, Any]],
    *,
    config: TemporalAggregationConfig,
) -> dict[str, Any]:
    """Compute event-level, false-alarm, temporal, and runtime metrics across validated clips."""
    config.validate()

    per_class_event: dict[str, Any] = {}
    per_class_temporal: dict[str, Any] = {}
    per_class_false_alarms: dict[str, Any] = {}
    all_predicted_events: list[dict[str, Any]] = []
    all_false_alarms: list[dict[str, Any]] = []
    missed_gt_events: list[dict[str, Any]] = []
    matched_gt_examples: list[dict[str, Any]] = []
    per_clip_summaries: list[dict[str, Any]] = []

    # Aggregate raw frame detections per clip across classes using temporal config
    clip_predictions: dict[str, dict[str, list[dict[str, Any]]]] = {}
    for rec in clip_records:
        clip_id = rec["clip_id"]
        preds_by_cls = aggregate_temporal_events(
            rec["sampled_frames"], clip_id=clip_id, config=config
        )
        clip_predictions[clip_id] = preds_by_cls
        for cname in CLASS_NAMES:
            all_predicted_events.extend(preds_by_cls[cname])

    negative_clips = [
        r for r in clip_records if r["scene_category"] in {"negative", "hard_negative"} and not r["ground_truth_events"]
    ]
    negative_video_seconds = sum(float(r["effective_duration_seconds"]) for r in negative_clips)
    negative_video_hours = negative_video_seconds / 3600.0
    total_video_seconds = sum(float(r["effective_duration_seconds"]) for r in clip_records)

    hard_neg_stats: dict[str, dict[str, Any]] = {}
    for r in negative_clips:
        hn_type = str((r.get("capture_conditions") or {}).get("hard_negative_type") or r["scene_category"]).strip().lower()
        st = hard_neg_stats.setdefault(
            hn_type,
            {
                "clip_count": 0,
                "duration_seconds": 0.0,
                "false_fire_alarms": 0,
                "false_smoke_alarms": 0,
                "total_false_alarms": 0,
            },
        )
        st["clip_count"] += 1
        st["duration_seconds"] += float(r["effective_duration_seconds"])

    # Evaluate per class ('fire', 'smoke')
    for cname in CLASS_NAMES:
        gt_count = 0
        detected_gt_count = 0
        missed_count = 0
        false_pred_count = 0
        false_neg_video_count = 0
        suppressed_count = 0
        total_emitted_preds = 0
        fragmentation_count = 0
        non_event_seconds = 0.0

        det_latencies_s: list[float] = []
        first_det_latencies_s: list[float] = []
        recovery_times_s: list[float] = []
        unrecovered_at_eof = 0
        gt_positive_samples = 0
        gt_total_samples = 0
        gt_gap_frames = 0
        max_contiguous_gap_s = 0.0

        for rec in clip_records:
            clip_id = rec["clip_id"]
            dur_s = float(rec["effective_duration_seconds"])
            gt_cls = sorted(
                [e for e in rec["ground_truth_events"] if e["class_name"] == cname],
                key=lambda e: e["start_seconds"],
            )
            gt_interval_sum = sum(max(0.0, float(e["end_seconds"]) - float(e["start_seconds"])) for e in gt_cls)
            non_event_seconds += max(0.0, dur_s - gt_interval_sum)

            preds_all = clip_predictions[clip_id][cname]
            suppressed_count += sum(1 for p in preds_all if p["suppressed_by_cooldown"])
            preds = [p for p in preds_all if p["alert_emitted"]]
            total_emitted_preds += len(preds)

            matched_pred_ids: set[str] = set()
            is_pure_neg = rec["scene_category"] in {"negative", "hard_negative"} and not rec["ground_truth_events"]

            for gt in gt_cls:
                gt_count += 1
                g_start = float(gt["start_seconds"])
                g_end = float(gt["end_seconds"])

                # Compute frame-level persistence and in-event gaps for this GT event
                samples_in_gt = [
                    sf
                    for sf in rec["sampled_frames"]
                    if g_start - 1e-6 <= float(sf["timestamp_s"]) <= g_end + 1e-6
                ]
                gt_total_samples += len(samples_in_gt)
                seen_first_raw = False
                cur_gap_start_t: float | None = None
                first_raw_t: float | None = None
                for sf in samples_in_gt:
                    sf_t = float(sf["timestamp_s"])
                    has_cls = any(d["class_name"] == cname for d in sf["detections"])
                    if has_cls:
                        gt_positive_samples += 1
                        if first_raw_t is None:
                            first_raw_t = sf_t
                        seen_first_raw = True
                        if cur_gap_start_t is not None:
                            max_contiguous_gap_s = max(max_contiguous_gap_s, sf_t - cur_gap_start_t)
                            cur_gap_start_t = None
                    elif seen_first_raw:
                        gt_gap_frames += 1
                        if cur_gap_start_t is None:
                            cur_gap_start_t = sf_t
                if cur_gap_start_t is not None:
                    max_contiguous_gap_s = max(max_contiguous_gap_s, g_end - cur_gap_start_t)

                # Event-level matching (predicted trigger/last_detection interval overlaps GT interval)
                overlapping_preds = [
                    p
                    for p in preds
                    if _intervals_overlap(
                        float(p["trigger_time_s"]),
                        float(p["last_detection_s"]),
                        g_start,
                        g_end,
                        tol=config.match_tolerance_seconds,
                    )
                ]
                if overlapping_preds:
                    detected_gt_count += 1
                    overlapping_preds.sort(key=lambda p: float(p["trigger_time_s"]))
                    for p in overlapping_preds:
                        matched_pred_ids.add(p["predicted_event_id"])
                    if len(overlapping_preds) > 1:
                        fragmentation_count += len(overlapping_preds) - 1

                    first_p = overlapping_preds[0]
                    det_lat = max(0.0, float(first_p["trigger_time_s"]) - g_start)
                    det_latencies_s.append(det_lat)

                    first_raw_onset = (
                        first_raw_t if first_raw_t is not None else float(first_p["onset_first_detection_s"])
                    )
                    first_det_latencies_s.append(max(0.0, first_raw_onset - g_start))

                    last_p = overlapping_preds[-1]
                    if last_p["cleared_at_s"] is not None:
                        rec_t = max(0.0, float(last_p["cleared_at_s"]) - g_end)
                        recovery_times_s.append(rec_t)
                    else:
                        unrecovered_at_eof += 1

                    matched_gt_examples.append(
                        {
                            "clip_id": clip_id,
                            "video_path": rec["video_path"],
                            "class_name": cname,
                            "gt_event_id": gt["event_id"],
                            "gt_start_s": g_start,
                            "gt_end_s": g_end,
                            "predicted_event_id": first_p["predicted_event_id"],
                            "pred_trigger_s": first_p["trigger_time_s"],
                            "detection_latency_s": round(det_lat, 4),
                            "first_detection_timestamp_s": first_p["onset_first_detection_s"],
                        }
                    )
                else:
                    missed_count += 1
                    missed_gt_events.append(
                        {
                            "clip_id": clip_id,
                            "video_path": rec["video_path"],
                            "class_name": cname,
                            "gt_event_id": gt["event_id"],
                            "gt_start_s": g_start,
                            "gt_end_s": g_end,
                            "samples_inside_gt": len(samples_in_gt),
                        }
                    )

            for p in preds:
                if p["predicted_event_id"] in matched_pred_ids:
                    continue
                false_pred_count += 1
                if is_pure_neg:
                    false_neg_video_count += 1
                    hn_type = str(
                        (rec.get("capture_conditions") or {}).get("hard_negative_type") or rec["scene_category"]
                    ).strip().lower()
                    if hn_type in hard_neg_stats:
                        hard_neg_stats[hn_type][f"false_{cname}_alarms"] += 1
                        hard_neg_stats[hn_type]["total_false_alarms"] += 1
                all_false_alarms.append(
                    {
                        **p,
                        "video_path": rec["video_path"],
                        "scene_category": rec["scene_category"],
                        "in_pure_negative_video": is_pure_neg,
                        "capture_conditions": rec.get("capture_conditions", {}),
                    }
                )

        prec_denom = detected_gt_count + false_pred_count
        precision = (detected_gt_count / prec_denom) if prec_denom > 0 else None
        recall = (detected_gt_count / gt_count) if gt_count > 0 else None
        f1 = (
            (2.0 * precision * recall / (precision + recall))
            if (precision is not None and recall is not None and (precision + recall) > 0.0)
            else (0.0 if (precision == 0.0 or recall == 0.0) else None)
        )
        strict_1to1_prec = (detected_gt_count / total_emitted_preds) if total_emitted_preds > 0 else None

        per_class_event[cname] = {
            "gt_event_count": gt_count,
            "correctly_detected_events": detected_gt_count,
            "missed_events": missed_count,
            "false_predicted_events": false_pred_count,
            "total_emitted_predicted_events": total_emitted_preds,
            "suppressed_by_cooldown_events": suppressed_count,
            "event_precision": round(precision, 4) if precision is not None else None,
            "event_recall": round(recall, 4) if recall is not None else None,
            "event_f1": round(f1, 4) if f1 is not None else None,
            "strict_1to1_event_precision": round(strict_1to1_prec, 4) if strict_1to1_prec is not None else None,
            "unavailable_reason": ("No ground-truth events in this class" if gt_count == 0 else None),
        }

        persistence = (gt_positive_samples / gt_total_samples) if gt_total_samples > 0 else None
        per_class_temporal[cname] = {
            "detection_latency_from_onset_s": _summarize_scalar_distribution(det_latencies_s),
            "time_to_first_correct_detection_s": _summarize_scalar_distribution(first_det_latencies_s),
            "detection_persistence_ratio": round(persistence, 4) if persistence is not None else None,
            "gt_positive_sample_frames": gt_positive_samples,
            "gt_total_sample_frames": gt_total_samples,
            "temporal_gaps_during_gt_events": {
                "empty_sample_frames_after_first_detection": gt_gap_frames,
                "max_contiguous_gap_seconds": round(max_contiguous_gap_s, 4) if gt_count > 0 else None,
            },
            "alert_fragmentation_repeated_alerts": fragmentation_count,
            "recovery_time_after_event_end_s": {
                **_summarize_scalar_distribution(recovery_times_s),
                "unrecovered_at_clip_end_count": unrecovered_at_eof,
            },
        }

        non_event_hours = non_event_seconds / 3600.0
        fa_neg_hr = (false_neg_video_count / negative_video_hours) if negative_video_hours > 0.0 else None
        fa_out_hr = (false_pred_count / non_event_hours) if non_event_hours > 0.0 else None
        per_class_false_alarms[cname] = {
            "false_alarms_total": false_pred_count,
            "false_alarms_in_negative_videos": false_neg_video_count,
            "negative_video_hours": round(negative_video_hours, 4),
            "false_alarms_per_hour_negative_video": round(fa_neg_hr, 4) if fa_neg_hr is not None else None,
            "non_event_hours": round(non_event_hours, 4),
            "false_alarms_per_hour_outside_gt": round(fa_out_hr, 4) if fa_out_hr is not None else None,
        }

    # Overall metrics across fire + smoke
    ov_gt = sum(per_class_event[c]["gt_event_count"] for c in CLASS_NAMES)
    ov_tp = sum(per_class_event[c]["correctly_detected_events"] for c in CLASS_NAMES)
    ov_fn = sum(per_class_event[c]["missed_events"] for c in CLASS_NAMES)
    ov_fp = sum(per_class_event[c]["false_predicted_events"] for c in CLASS_NAMES)
    ov_prec = (ov_tp / (ov_tp + ov_fp)) if (ov_tp + ov_fp) > 0 else None
    ov_rec = (ov_tp / ov_gt) if ov_gt > 0 else None
    ov_f1 = (
        (2.0 * ov_prec * ov_rec / (ov_prec + ov_rec))
        if (ov_prec is not None and ov_rec is not None and (ov_prec + ov_rec) > 0.0)
        else (0.0 if (ov_prec == 0.0 or ov_rec == 0.0) else None)
    )

    total_fa_neg_videos = sum(per_class_false_alarms[c]["false_alarms_in_negative_videos"] for c in CLASS_NAMES)
    total_gt_union_seconds = 0.0
    for rec in clip_records:
        # Union of any GT event interval regardless of class for overall outside-any-GT hours
        raw_ivs = sorted(
            [(float(e["start_seconds"]), float(e["end_seconds"])) for e in rec["ground_truth_events"]]
        )
        merged_ivs: list[list[float]] = []
        for s, e in raw_ivs:
            if merged_ivs and s <= merged_ivs[-1][1]:
                merged_ivs[-1][1] = max(merged_ivs[-1][1], e)
            else:
                merged_ivs.append([s, e])
        total_gt_union_seconds += sum(max(0.0, e - s) for s, e in merged_ivs)
    ov_non_event_hours = max(0.0, total_video_seconds - total_gt_union_seconds) / 3600.0

    for hn_type, st in hard_neg_stats.items():
        hrs = st["duration_seconds"] / 3600.0
        st["duration_hours"] = round(hrs, 4)
        st["false_alarms_per_hour"] = round(st["total_false_alarms"] / hrs, 4) if hrs > 0.0 else None

    for rec in clip_records:
        clip_id = rec["clip_id"]
        preds_map = clip_predictions[clip_id]
        per_clip_summaries.append(
            {
                "clip_id": clip_id,
                "scene_category": rec["scene_category"],
                "duration_seconds": rec["effective_duration_seconds"],
                "gt_fire": sum(1 for e in rec["ground_truth_events"] if e["class_name"] == "fire"),
                "gt_smoke": sum(1 for e in rec["ground_truth_events"] if e["class_name"] == "smoke"),
                "pred_fire": len([p for p in preds_map["fire"] if p["alert_emitted"]]),
                "pred_smoke": len([p for p in preds_map["smoke"] if p["alert_emitted"]]),
            }
        )

    return {
        "temporal_config": asdict(config),
        "event_metrics": {
            "overall": {
                "gt_event_count": ov_gt,
                "correctly_detected_events": ov_tp,
                "missed_events": ov_fn,
                "false_predicted_events": ov_fp,
                "event_precision": round(ov_prec, 4) if ov_prec is not None else None,
                "event_recall": round(ov_rec, 4) if ov_rec is not None else None,
                "event_f1": round(ov_f1, 4) if ov_f1 is not None else None,
            },
            "per_class": per_class_event,
            "per_clip": per_clip_summaries,
        },
        "temporal_metrics": {
            "per_class": per_class_temporal,
        },
        "false_alarm_report": {
            "overall": {
                "total_false_alarms": ov_fp,
                "false_fire_alarms": per_class_false_alarms["fire"]["false_alarms_total"],
                "false_smoke_alarms": per_class_false_alarms["smoke"]["false_alarms_total"],
                "negative_video_count": len(negative_clips),
                "negative_video_hours": round(negative_video_hours, 4),
                "false_alarms_in_negative_videos": total_fa_neg_videos,
                "false_alarms_per_hour_negative_video": (
                    round(total_fa_neg_videos / negative_video_hours, 4)
                    if negative_video_hours > 0.0
                    else None
                ),
                "non_event_hours_outside_any_gt": round(ov_non_event_hours, 4),
                "false_alarms_per_hour_outside_any_gt": (
                    round(ov_fp / ov_non_event_hours, 4) if ov_non_event_hours > 0.0 else None
                ),
                "negative_rate_unavailable_reason": (
                    "No pure negative/hard_negative clips supplied in manifest"
                    if negative_video_hours == 0.0
                    else None
                ),
            },
            "per_class": per_class_false_alarms,
            "hard_negative_breakdown": hard_neg_stats,
            "false_alarm_events": all_false_alarms,
        },
        "predicted_events": all_predicted_events,
        "missed_events": missed_gt_events,
        "matched_gt_examples": matched_gt_examples,
    }


def _compute_runtime_summary(
    clip_records: list[dict[str, Any]],
    *,
    intra_threads: int,
    inter_threads: int,
    sample_fps: float,
    total_wall_seconds: float,
) -> dict[str, Any]:
    decode_all: list[float] = []
    pre_all: list[float] = []
    inf_all: list[float] = []
    post_all: list[float] = []
    e2e_all: list[float] = []
    cpu_proc: list[float] = []
    cpu_sys: list[float] = []
    peak_rss: list[float] = []
    total_decoded_frames = 0
    total_sampled_frames = 0
    total_video_dur_s = 0.0

    for rec in clip_records:
        total_decoded_frames += int(rec["decoded_frames_count"])
        total_sampled_frames += int(rec["sampled_frames_count"])
        total_video_dur_s += float(rec["effective_duration_seconds"])
        tm = rec["timing"]
        decode_all.extend(tm["decode_ms"])
        pre_all.extend(tm["preprocess_ms"])
        inf_all.extend(tm["inference_ms"])
        post_all.extend(tm["postprocess_ms"])
        e2e_all.extend(tm["end_to_end_ms"])
        cpu_proc.append(float(rec["process_cpu_percent"]))
        cpu_sys.append(float(rec["system_cpu_percent"]))
        peak_rss.append(float(rec["peak_rss_mb"]))

    def _ms_stats(vals: list[float]) -> dict[str, Any]:
        if not vals:
            return {"count": 0, "mean_ms": None, "median_ms": None, "p95_ms": None}
        arr = np.asarray(vals, dtype=np.float64)
        return {
            "count": len(vals),
            "mean_ms": round(float(np.mean(arr)), 4),
            "median_ms": round(float(np.percentile(arr, 50)), 4),
            "p95_ms": round(float(np.percentile(arr, 95)), 4),
        }

    total_decode_s = sum(decode_all) / 1000.0
    total_e2e_s = sum(e2e_all) / 1000.0
    decode_fps = (total_decoded_frames / total_decode_s) if total_decode_s > 0.0 else None
    processed_inf_fps = (total_sampled_frames / total_e2e_s) if total_e2e_s > 0.0 else None
    speedup_vs_realtime = (total_video_dur_s / total_wall_seconds) if total_wall_seconds > 0.0 else None
    realtime_load_factor = (total_wall_seconds / total_video_dur_s) if total_video_dur_s > 0.0 else None

    return {
        "intra_op_threads": int(intra_threads),
        "inter_op_threads": int(inter_threads),
        "sample_fps": float(sample_fps),
        "clips_evaluated": len(clip_records),
        "total_source_video_duration_seconds": round(total_video_dur_s, 4),
        "total_wall_processing_seconds": round(total_wall_seconds, 4),
        "total_decoded_frames": total_decoded_frames,
        "total_sampled_inference_frames": total_sampled_frames,
        "decode_fps": round(decode_fps, 2) if decode_fps is not None else None,
        "processed_inference_fps": round(processed_inf_fps, 2) if processed_inf_fps is not None else None,
        "realtime_speedup_factor": round(speedup_vs_realtime, 4) if speedup_vs_realtime is not None else None,
        "realtime_load_factor": round(realtime_load_factor, 4) if realtime_load_factor is not None else None,
        "note": (
            "Offline video evaluation throughput does not include multi-camera RTSP capture overhead, "
            "concurrent general YOLO inference, rule/zone SQLite persistence, or live MJPEG streaming."
        ),
        "latency": {
            "decode": _ms_stats(decode_all),
            "preprocess": _ms_stats(pre_all),
            "onnx_inference": _ms_stats(inf_all),
            "postprocess": _ms_stats(post_all),
            "end_to_end_per_sampled_frame": _ms_stats(e2e_all),
        },
        "avg_process_cpu_percent": round(float(np.mean(cpu_proc)), 2) if cpu_proc else 0.0,
        "avg_system_cpu_percent": round(float(np.mean(cpu_sys)), 2) if cpu_sys else 0.0,
        "peak_rss_mb": round(float(max(peak_rss)), 3) if peak_rss else 0.0,
    }


def _draw_detections_on_frame(frame: np.ndarray, detections: list[dict[str, Any]], banner: str) -> np.ndarray:
    try:
        from app.services.ai.overlay import (
            COLOR_FIRE_BGR,
            COLOR_SMOKE_BGR,
            draw_frame_telemetry_hud,
            draw_professional_detections,
        )

        canvas = draw_professional_detections(
            frame,
            detections,
            default_model_role="fire_smoke",
            top_safe_y=46,
        )
        classes = {str(d.get("class_name", "")).upper() for d in detections}
        accent = (
            COLOR_FIRE_BGR
            if "FIRE" in classes
            else (COLOR_SMOKE_BGR if "SMOKE" in classes else (233, 165, 14))
        )
        draw_frame_telemetry_hud(
            canvas,
            primary_text=banner,
            status_text=f"{len(detections)} DET" if detections else "CLEAR",
            accent_bgr=accent,
        )
        return canvas
    except Exception:
        pass

    canvas = frame.copy()
    h, w = canvas.shape[:2]
    cv2.rectangle(canvas, (0, 0), (w, 34), (16, 22, 32), -1)
    cv2.putText(canvas, banner, (10, 23), cv2.FONT_HERSHEY_SIMPLEX, 0.52, (240, 244, 248), 1, cv2.LINE_AA)
    for det in detections:
        b = det["bbox"]
        x1, y1 = max(0, int(b["x1"] * w)), max(0, int(b["y1"] * h))
        x2, y2 = min(w - 1, int(b["x2"] * w)), min(h - 1, int(b["y2"] * h))
        cname = str(det["class_name"]).upper()
        color = (58, 69, 255) if cname == "FIRE" else (11, 158, 245)
        arm = max(8, min(22, min(x2 - x1, y2 - y1) // 4))
        cv2.rectangle(canvas, (x1, y1), (x2, y2), color, 1, cv2.LINE_AA)
        for p1, p2 in (
            ((x1, y1), (x1 + arm, y1)), ((x1, y1), (x1, y1 + arm)),
            ((x2, y1), (x2 - arm, y1)), ((x2, y1), (x2, y1 + arm)),
            ((x1, y2), (x1 + arm, y2)), ((x1, y2), (x1, y2 - arm)),
            ((x2, y2), (x2 - arm, y2)), ((x2, y2), (x2, y2 - arm)),
        ):
            cv2.line(canvas, p1, p2, color, 3, cv2.LINE_AA)
        label = f"{cname} {int(round(det['confidence']*100))}%"
        (tw, th), _ = cv2.getTextSize(label, cv2.FONT_HERSHEY_SIMPLEX, 0.46, 1)
        ly = max(40, y1 - th - 10)
        cv2.rectangle(canvas, (x1, ly), (min(w - 1, x1 + tw + 12), ly + th + 10), (16, 22, 32), -1)
        cv2.rectangle(canvas, (x1, ly), (x1 + 3, ly + th + 10), color, -1)
        cv2.putText(canvas, label, (x1 + 7, ly + th + 4), cv2.FONT_HERSHEY_SIMPLEX, 0.46, (248, 250, 252), 1, cv2.LINE_AA)
    return canvas


def _render_timeline_chart(
    clip_records: list[dict[str, Any]],
    predicted_events: list[dict[str, Any]],
    out_png: Path,
) -> bool:
    if not clip_records:
        return False
    clips_show = clip_records[:12]
    row_h = 70
    header_h = 64
    width = 960
    height = header_h + len(clips_show) * row_h + 24
    canvas = np.full((height, width, 3), 248, dtype=np.uint8)
    cv2.putText(
        canvas,
        "VIMAS Phase 5F - Ground-Truth (Top Bar) vs Predicted (Bottom Bar) Timelines",
        (20, 28),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.58,
        (20, 20, 28),
        2,
    )
    cv2.putText(
        canvas,
        "Red=Fire | Orange=Smoke | Gray=Negative Clip Baseline",
        (20, 50),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.44,
        (75, 75, 85),
        1,
    )

    x0, bar_w = 240, 690
    pred_by_clip: dict[str, list[dict[str, Any]]] = {}
    for p in predicted_events:
        if p.get("alert_emitted", True):
            pred_by_clip.setdefault(p["clip_id"], []).append(p)

    for idx, rec in enumerate(clips_show):
        y = header_h + idx * row_h
        cid = rec["clip_id"]
        dur = max(float(rec["effective_duration_seconds"]), 1e-3)
        cv2.putText(canvas, cid[:26], (16, y + 26), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (25, 25, 30), 1)
        cv2.putText(
            canvas,
            f"{rec['scene_category']} ({dur:.1f}s)",
            (16, y + 48),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.40,
            (95, 95, 105),
            1,
        )
        cv2.rectangle(canvas, (x0, y + 14), (x0 + bar_w, y + 28), (225, 225, 230), -1)
        cv2.rectangle(canvas, (x0, y + 36), (x0 + bar_w, y + 50), (225, 225, 230), -1)

        for gt in rec["ground_truth_events"]:
            sx = x0 + int((float(gt["start_seconds"]) / dur) * bar_w)
            ex = x0 + max(sx - x0 + 3, int((float(gt["end_seconds"]) / dur) * bar_w))
            col = (30, 50, 230) if gt["class_name"] == "fire" else (25, 155, 235)
            cv2.rectangle(canvas, (sx, y + 14), (min(x0 + bar_w, ex), y + 28), col, -1)

        for pr in pred_by_clip.get(cid, []):
            sx = x0 + int((float(pr["trigger_time_s"]) / dur) * bar_w)
            ex = x0 + max(sx - x0 + 3, int((float(pr["last_detection_s"]) / dur) * bar_w))
            col = (30, 50, 230) if pr["class_name"] == "fire" else (25, 155, 235)
            cv2.rectangle(canvas, (sx, y + 36), (min(x0 + bar_w, ex), y + 50), col, -1)

    out_png.parent.mkdir(parents=True, exist_ok=True)
    return bool(cv2.imwrite(str(out_png), canvas))


def generate_visual_evidence(
    clip_records: list[dict[str, Any]],
    evaluation: dict[str, Any],
    *,
    output_dir: Path,
    max_preview_clips: int = 4,
    max_snapshot_examples: int = 8,
) -> dict[str, Any]:
    """Save timeline plot, annotated preview videos, false-positive, missed, and TP frame snapshots."""
    ev_dir = output_dir / "evidence"
    previews_dir = ev_dir / "previews"
    fp_dir = ev_dir / "frames" / "false_positives"
    missed_dir = ev_dir / "frames" / "missed_events"
    tp_dir = ev_dir / "frames" / "true_positives"
    for d in (ev_dir, previews_dir, fp_dir, missed_dir, tp_dir):
        d.mkdir(parents=True, exist_ok=True)

    timeline_path = ev_dir / "timeline_comparison.png"
    timeline_ok = _render_timeline_chart(
        clip_records, evaluation["predicted_events"], timeline_path
    )

    clip_by_id = {r["clip_id"]: r for r in clip_records}

    def _grab_frame(video_path: str, timestamp_s: float) -> np.ndarray | None:
        cap = cv2.VideoCapture(video_path)
        if not cap.isOpened():
            cap.release()
            return None
        try:
            fps = float(cap.get(cv2.CAP_PROP_FPS) or 25.0)
            target_idx = max(0, int(round(timestamp_s * fps)))
            cap.set(cv2.CAP_PROP_POS_FRAMES, target_idx)
            ok, frm = cap.read()
            return frm if ok and frm is not None else None
        finally:
            cap.release()

    saved_fp: list[str] = []
    for fa in evaluation["false_alarm_report"]["false_alarm_events"][:max_snapshot_examples]:
        rec = clip_by_id.get(fa["clip_id"])
        if not rec:
            continue
        ts = float(fa["trigger_time_s"])
        frm = _grab_frame(rec["video_path"], ts)
        if frm is None:
            continue
        sf = min(rec["sampled_frames"], key=lambda x: abs(float(x["timestamp_s"]) - ts), default=None)
        dets = sf["detections"] if sf else []
        annotated = _draw_detections_on_frame(
            frm, dets, f"FALSE ALARM {fa['class_name'].upper()} | {fa['clip_id']} @ {ts:.2f}s"
        )
        out_jpg = fp_dir / f"fp_{fa['clip_id']}_{fa['class_name']}_{ts:.2f}s.jpg"
        if cv2.imwrite(str(out_jpg), annotated):
            saved_fp.append(out_jpg.relative_to(output_dir).as_posix())

    saved_missed: list[str] = []
    for miss in evaluation["missed_events"][:max_snapshot_examples]:
        rec = clip_by_id.get(miss["clip_id"])
        if not rec:
            continue
        mid_ts = 0.5 * (float(miss["gt_start_s"]) + float(miss["gt_end_s"]))
        frm = _grab_frame(rec["video_path"], mid_ts)
        if frm is None:
            continue
        annotated = _draw_detections_on_frame(
            frm, [], f"MISSED GT {miss['class_name'].upper()} ({miss['gt_event_id']}) @ {mid_ts:.2f}s"
        )
        out_jpg = missed_dir / f"missed_{miss['clip_id']}_{miss['class_name']}_{mid_ts:.2f}s.jpg"
        if cv2.imwrite(str(out_jpg), annotated):
            saved_missed.append(out_jpg.relative_to(output_dir).as_posix())

    saved_tp: list[str] = []
    for tp in evaluation["matched_gt_examples"][:max_snapshot_examples]:
        rec = clip_by_id.get(tp["clip_id"])
        if not rec:
            continue
        ts = float(tp["pred_trigger_s"])
        frm = _grab_frame(rec["video_path"], ts)
        if frm is None:
            continue
        sf = min(rec["sampled_frames"], key=lambda x: abs(float(x["timestamp_s"]) - ts), default=None)
        dets = sf["detections"] if sf else []
        annotated = _draw_detections_on_frame(
            frm, dets, f"TP {tp['class_name'].upper()} (lat={tp['detection_latency_s']:.2f}s) | {tp['clip_id']}"
        )
        out_jpg = tp_dir / f"tp_{tp['clip_id']}_{tp['class_name']}_{ts:.2f}s.jpg"
        if cv2.imwrite(str(out_jpg), annotated):
            saved_tp.append(out_jpg.relative_to(output_dir).as_posix())

    # Write short annotated preview clips for up to max_preview_clips
    saved_videos: list[str] = []
    for rec in clip_records[:max_preview_clips]:
        if not rec["sampled_frames"]:
            continue
        cid = rec["clip_id"]
        w, h = int(rec["orig_width"]), int(rec["orig_height"])
        out_vid = previews_dir / f"{cid}_preview.avi"
        writer = cv2.VideoWriter(
            str(out_vid),
            cv2.VideoWriter_fourcc(*"MJPG"),
            max(1.0, float(rec["sample_fps"])),
            (w, h),
        )
        if not writer.isOpened():
            writer.release()
            continue
        wrote_frames = 0
        try:
            for sf in rec["sampled_frames"]:
                frm = _grab_frame(rec["video_path"], float(sf["timestamp_s"]))
                if frm is None:
                    continue
                if frm.shape[1] != w or frm.shape[0] != h:
                    frm = cv2.resize(frm, (w, h))
                ann = _draw_detections_on_frame(
                    frm, sf["detections"], f"{cid} ({rec['scene_category']}) t={sf['timestamp_s']:.2f}s"
                )
                writer.write(ann)
                wrote_frames += 1
        finally:
            writer.release()
        if wrote_frames > 0 and out_vid.is_file():
            saved_videos.append(out_vid.relative_to(output_dir).as_posix())
        elif out_vid.exists():
            out_vid.unlink()

    return {
        "timeline_chart_relpath": timeline_path.relative_to(output_dir).as_posix() if timeline_ok else None,
        "preview_videos": saved_videos,
        "false_positive_snapshots": saved_fp,
        "missed_event_snapshots": saved_missed,
        "true_positive_snapshots": saved_tp,
    }


def write_frame_detections_csv(clip_records: list[dict[str, Any]], csv_path: Path) -> None:
    fieldnames = [
        "clip_id",
        "sample_index",
        "source_frame_index",
        "timestamp_s",
        "orig_width",
        "orig_height",
        "detection_count",
        "fire_count",
        "smoke_count",
        "max_fire_conf",
        "max_smoke_conf",
        "detections_json",
    ]
    tmp_path = csv_path.parent / f".{csv_path.name}.tmp.{os.getpid()}"
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with tmp_path.open("w", encoding="utf-8", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=fieldnames)
            writer.writeheader()
            for rec in clip_records:
                for sf in rec["sampled_frames"]:
                    dets = sf["detections"]
                    fire_confs = [float(d["confidence"]) for d in dets if d["class_name"] == "fire"]
                    smoke_confs = [float(d["confidence"]) for d in dets if d["class_name"] == "smoke"]
                    writer.writerow(
                        {
                            "clip_id": rec["clip_id"],
                            "sample_index": sf["sample_index"],
                            "source_frame_index": sf["source_frame_index"],
                            "timestamp_s": sf["timestamp_s"],
                            "orig_width": sf["orig_width"],
                            "orig_height": sf["orig_height"],
                            "detection_count": len(dets),
                            "fire_count": len(fire_confs),
                            "smoke_count": len(smoke_confs),
                            "max_fire_conf": round(max(fire_confs), 4) if fire_confs else "",
                            "max_smoke_conf": round(max(smoke_confs), 4) if smoke_confs else "",
                            "detections_json": json.dumps(dets),
                        }
                    )
        os.replace(tmp_path, csv_path)
    finally:
        if tmp_path.exists():
            tmp_path.unlink()


def format_video_validation_markdown(summary: dict[str, Any]) -> str:
    mv = summary["manifest_validation"]
    em = summary["event_metrics"]
    tm = summary["temporal_metrics"]["per_class"]
    fa = summary["false_alarm_report"]
    rt = summary["runtime_benchmark"]
    tc = summary["temporal_config"]

    lines = [
        "# VIMAS Phase 5F — Temporal Fire & Smoke Video Validation Report",
        "",
        f"- **Split Evaluated:** `{summary['split']}` (`{mv['dataset_name']}` | Source: `{mv['dataset_source']}`)",
        f"- **Independent Scope:** `{mv['clip_count']}` clip(s) from `{mv['independent_source_recordings']}` source recording(s) / `{mv['independent_source_groups']}` group(s), totaling `{mv['total_duration_hours']} hours` and `{mv['total_gt_events']}` GT events",
        f"- **Verified ONNX Model:** `{summary['onnx_artifact']['onnx_path']}` (SHA-256 `{summary['onnx_artifact']['sha256']}` | `CPUExecutionProvider`)",
        f"- **Sampling & Thresholds:** `sample_fps={tc['sample_fps']}` (`interval={1.0/tc['sample_fps']:.2f}s`), `conf={summary['inference_config']['conf_threshold']}`, `iou={summary['inference_config']['iou_threshold']}`, `min_consecutive={tc['min_consecutive_detections']}`, `max_gap_s={tc['max_gap_seconds']}`, `clearing_frames={tc['event_clearing_frames']}`, `cooldown_s={tc['cooldown_seconds']}`",
        "",
        "> **Honesty Note:** Offline video validation evaluates recorded footage with deterministic temporal sampling and is not identical to live multi-camera concurrent RTSP + general-YOLO monitoring.",
        "",
        "## 1. Event-Level Detection Metrics",
        "",
        "| Class | GT Events | Detected | Missed | False Predicted | Precision | Recall | F1 |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for label, block in (("fire", em["per_class"]["fire"]), ("smoke", em["per_class"]["smoke"]), ("overall", em["overall"])):
        p_s = f"{block['event_precision']:.4f}" if block["event_precision"] is not None else "N/A"
        r_s = f"{block['event_recall']:.4f}" if block["event_recall"] is not None else "N/A"
        f_s = f"{block['event_f1']:.4f}" if block["event_f1"] is not None else "N/A"
        lines.append(
            f"| `{label}` | {block['gt_event_count']} | {block['correctly_detected_events']} | "
            f"{block['missed_events']} | {block['false_predicted_events']} | {p_s} | {r_s} | {f_s} |"
        )
    lines.append("")

    ov_fa = fa["overall"]
    lines.extend(
        [
            "## 2. False Alarm Analysis",
            "",
            f"- **False Alarms (Total / Fire / Smoke):** `{ov_fa['total_false_alarms']}` (`fire={ov_fa['false_fire_alarms']}`, `smoke={ov_fa['false_smoke_alarms']}`)",
            f"- **Pure Negative / Hard-Negative Video Hours:** `{ov_fa['negative_video_hours']}` (`{ov_fa['negative_video_count']}` clips)",
            f"- **False Alarms / Hour (Negative Videos):** `{ov_fa['false_alarms_per_hour_negative_video'] if ov_fa['false_alarms_per_hour_negative_video'] is not None else 'Unavailable (0 negative video hours)'}`",
            f"- **False Alarms / Hour (Outside Annotated GT):** `{ov_fa['false_alarms_per_hour_outside_any_gt'] if ov_fa['false_alarms_per_hour_outside_any_gt'] is not None else 'Unavailable'}` (`{ov_fa['non_event_hours_outside_any_gt']} h` non-event time)",
            "",
            "## 3. Temporal Metrics (Per Class)",
            "",
            "| Class | Latency Mean (s) | Latency Median (s) | Latency P95 (s) | 1st Det Mean (s) | Persistence | Frag Alerts | Recovery Mean (s) |",
            "|---|---:|---:|---:|---:|---:|---:|---:|",
        ]
    )
    for cname in CLASS_NAMES:
        tcls = tm[cname]
        lat = tcls["detection_latency_from_onset_s"]
        fdt = tcls["time_to_first_correct_detection_s"]
        rec_s = tcls["recovery_time_after_event_end_s"]
        lines.append(
            f"| `{cname}` | {lat['mean'] if lat['mean'] is not None else 'N/A'} | "
            f"{lat['median'] if lat['median'] is not None else 'N/A'} | "
            f"{lat['p95'] if lat['p95'] is not None else 'N/A'} | "
            f"{fdt['mean'] if fdt['mean'] is not None else 'N/A'} | "
            f"{tcls['detection_persistence_ratio'] if tcls['detection_persistence_ratio'] is not None else 'N/A'} | "
            f"{tcls['alert_fragmentation_repeated_alerts']} | "
            f"{rec_s['mean'] if rec_s['mean'] is not None else 'N/A'} |"
        )
    lines.append("")

    lat_rt = rt["latency"]
    lines.extend(
        [
            "## 4. CPU Runtime Performance",
            "",
            f"- **Decode FPS / Processed Inference FPS:** `{rt['decode_fps']}` decode fps | `{rt['processed_inference_fps']}` inference fps",
            f"- **Per-Frame Mean (Pre / ORT / Post / E2E):** `{lat_rt['preprocess']['mean_ms']}` / `{lat_rt['onnx_inference']['mean_ms']}` / `{lat_rt['postprocess']['mean_ms']}` / `{lat_rt['end_to_end_per_sampled_frame']['mean_ms']}` ms",
            f"- **Real-Time Speedup Factor / CPU Load Factor:** `{rt['realtime_speedup_factor']}x` realtime speedup (`{rt['realtime_load_factor']}` load factor)",
            f"- **Peak RSS / Avg Sys CPU:** `{rt['peak_rss_mb']} MiB` | `{rt['avg_system_cpu_percent']}%`",
            "",
        ]
    )

    if summary.get("calibration_sweep"):
        lines.extend(
            [
                "## 5. Calibration Sweep Candidates (Ranked by Overall Event F1 & Low False Alarms)",
                "",
                "| Sample FPS | Conf | Min Consec | Max Gap (s) | Cooldown (s) | Overall F1 | False Alarms | Latency Mean (s) |",
                "|---:|---:|---:|---:|---:|---:|---:|---:|",
            ]
        )
        for row in summary["calibration_sweep"][:15]:
            lines.append(
                f"| {row['sample_fps']} | {row['conf_threshold']} | {row['min_consecutive_detections']} | "
                f"{row['max_gap_seconds']} | {row['cooldown_seconds']} | "
                f"{row['overall_event_f1'] if row['overall_event_f1'] is not None else 'N/A'} | "
                f"{row['total_false_alarms']} | {row['mean_detection_latency_s'] if row['mean_detection_latency_s'] is not None else 'N/A'} |"
            )
        lines.append("")

    return "\n".join(lines)


def _resolve_phase5f_output_dir(raw_output_dir: str | None, *, overwrite: bool) -> Path:
    if raw_output_dir:
        out_dir = Path(raw_output_dir).expanduser().resolve()
    else:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        out_dir = (DEFAULT_PHASE5F_OUTPUT_ROOT / f"run_{stamp}").resolve()
    if REPO_ROOT.resolve() in out_dir.parents or out_dir == REPO_ROOT.resolve():
        if not raw_output_dir:
            raise ValueError(f"Default Phase 5F outputs must stay outside {REPO_ROOT}")
    models_dir = (REPO_ROOT / "models").resolve()
    if out_dir == models_dir or models_dir in out_dir.parents:
        raise ValueError(f"Refusing to write Phase 5F outputs inside {models_dir}: {out_dir}")
    if out_dir.exists() and any(out_dir.iterdir()) and not overwrite:
        raise FileExistsError(f"Output directory already exists and is non-empty: {out_dir}")
    return out_dir


def _run_sweep_if_calibration(
    *,
    manifest_report: dict[str, Any],
    ort_session: Any,
    input_name: str,
    split: str,
    sweep_fps: tuple[float, ...],
    sweep_conf: tuple[float, ...],
    sweep_min_consec: tuple[int, ...],
    sweep_max_gap: tuple[float, ...],
    cooldown_seconds: float,
    iou_threshold: float,
    max_det: int,
) -> list[dict[str, Any]]:
    if split != "calibration":
        raise DataLeakageError(
            "Calibration parameter sweep (--calibration-sweep) is strictly forbidden on the held-out 'test' split."
        )

    candidates: list[dict[str, Any]] = []
    min_conf = min(sweep_conf)
    for fps_val in sweep_fps:
        # Decode once per sample_fps using the lowest candidate conf so higher conf thresholds filter deterministically
        raw_clips: list[dict[str, Any]] = []
        for entry in manifest_report["videos"]:
            if not entry["healthy"]:
                continue
            raw_clips.append(
                decode_and_infer_video(
                    entry,
                    ort_session=ort_session,
                    input_name=input_name,
                    sample_fps=fps_val,
                    conf_threshold=min_conf,
                    iou_threshold=iou_threshold,
                    max_det=max_det,
                )
            )
        for conf_val in sweep_conf:
            filtered_clips = []
            for rec in raw_clips:
                filt_samples = []
                for sf in rec["sampled_frames"]:
                    filt_samples.append(
                        {
                            **sf,
                            "detections": [d for d in sf["detections"] if float(d["confidence"]) >= conf_val],
                        }
                    )
                filtered_clips.append({**rec, "sampled_frames": filt_samples})

            for min_c in sweep_min_consec:
                for m_gap in sweep_max_gap:
                    tcfg = TemporalAggregationConfig(
                        sample_fps=fps_val,
                        min_consecutive_detections=min_c,
                        max_gap_seconds=m_gap,
                        cooldown_seconds=cooldown_seconds,
                    )
                    ev = evaluate_video_validation(filtered_clips, config=tcfg)
                    lats = []
                    for c in CLASS_NAMES:
                        m = ev["temporal_metrics"]["per_class"][c]["detection_latency_from_onset_s"]["mean"]
                        if m is not None:
                            lats.append(float(m))
                    candidates.append(
                        {
                            "sample_fps": fps_val,
                            "conf_threshold": conf_val,
                            "min_consecutive_detections": min_c,
                            "max_gap_seconds": m_gap,
                            "cooldown_seconds": cooldown_seconds,
                            "overall_event_f1": ev["event_metrics"]["overall"]["event_f1"],
                            "overall_precision": ev["event_metrics"]["overall"]["event_precision"],
                            "overall_recall": ev["event_metrics"]["overall"]["event_recall"],
                            "total_false_alarms": ev["false_alarm_report"]["overall"]["total_false_alarms"],
                            "mean_detection_latency_s": round(float(np.mean(lats)), 4) if lats else None,
                        }
                    )

    candidates.sort(
        key=lambda r: (
            -(r["overall_event_f1"] if r["overall_event_f1"] is not None else -1.0),
            r["total_false_alarms"],
            r["mean_detection_latency_s"] if r["mean_detection_latency_s"] is not None else 9999.0,
        )
    )
    return candidates


def run_video_validation(
    *,
    manifest_path: str | Path,
    onnx_model: str | Path,
    output_dir: str | Path | None = None,
    split: str = "calibration",
    dataset_dir: str | Path | None = str(DEFAULT_VIDEO_DATASET_DIR),
    other_manifest_path: str | Path | None = None,
    expected_sha256: str = DEFAULT_EXPECTED_ONNX_SHA256,
    intra_threads: int = 2,
    inter_threads: int = 1,
    allow_smt_threads: bool = False,
    conf_threshold: float = 0.25,
    iou_threshold: float = 0.60,
    max_det: int = 300,
    temporal_config: TemporalAggregationConfig | None = None,
    calibration_sweep: bool = False,
    sweep_fps: tuple[float, ...] = (0.5, 1.0, 2.0, 5.0),
    sweep_conf: tuple[float, ...] = (0.25, 0.35, 0.50),
    sweep_min_consec: tuple[int, ...] = (1, 2, 3),
    sweep_max_gap: tuple[float, ...] = (0.0, 2.0),
    save_previews: bool = True,
    allow_placeholder: bool = False,
    allow_corrupt_videos: bool = False,
    overwrite: bool = False,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Execute Phase 5F preflight, ONNX video inference, temporal validation, and artifact export."""
    if split not in VALID_SPLITS:
        raise ValueError(f"split must be 'calibration' or 'test', got {split!r}")
    if calibration_sweep and split != "calibration":
        raise DataLeakageError(
            "Calibration parameter sweep (--calibration-sweep) is forbidden on the held-out 'test' split."
        )

    tcfg = temporal_config or TemporalAggregationConfig()
    tcfg.validate()

    out_dir = _resolve_phase5f_output_dir(str(output_dir) if output_dir else None, overwrite=overwrite)
    sys_info = collect_system_info()
    thread_plan = validate_and_plan_threads(
        [intra_threads],
        physical_cores=sys_info["physical_cores"],
        logical_cores=sys_info["logical_cores"],
        allow_smt_threads=allow_smt_threads,
    )
    eff_intra = int(thread_plan["selected"][0])

    onnx_info = verify_onnx_cpu_artifact(onnx_model, expected_sha256=expected_sha256)
    manifest_report = validate_video_manifest(
        manifest_path,
        expected_split=split,
        dataset_dir=dataset_dir,
        other_manifest_path=other_manifest_path,
        check_videos=True,
        allow_placeholder=allow_placeholder,
        allow_corrupt_videos=allow_corrupt_videos,
        strict=True,
    )

    if dry_run:
        return {
            "status": "dry_run_ok",
            "split": split,
            "output_dir": str(out_dir),
            "onnx_artifact": onnx_info,
            "manifest_validation": {k: v for k, v in manifest_report.items() if k != "videos"},
            "temporal_config": asdict(tcfg),
            "thread_plan": thread_plan,
        }

    import onnxruntime as ort  # type: ignore[import-not-found]

    so = ort.SessionOptions()
    so.intra_op_num_threads = eff_intra
    so.inter_op_num_threads = int(inter_threads)
    so.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL if int(inter_threads) == 1 else ort.ExecutionMode.ORT_PARALLEL
    so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL

    onnx_path = Path(onnx_info["onnx_path"])
    sess = ort.InferenceSession(str(onnx_path), sess_options=so, providers=["CPUExecutionProvider"])
    if list(sess.get_providers()) != ["CPUExecutionProvider"]:
        raise RuntimeError(f"Expected strictly ['CPUExecutionProvider'], got {sess.get_providers()}")

    clip_records: list[dict[str, Any]] = []
    corrupt_or_failed: list[dict[str, Any]] = list(manifest_report["corrupt_videos"])

    t_all0 = time.perf_counter_ns()
    for entry in manifest_report["videos"]:
        if not entry["healthy"]:
            continue
        try:
            rec = decode_and_infer_video(
                entry,
                ort_session=sess,
                input_name=onnx_info["input_name"],
                sample_fps=tcfg.sample_fps,
                conf_threshold=conf_threshold,
                iou_threshold=iou_threshold,
                max_det=max_det,
            )
            rec["scene_category"] = entry["scene_category"]
            rec["capture_conditions"] = entry["capture_conditions"]
            rec["ground_truth_events"] = entry["ground_truth_events"]
            clip_records.append(rec)
        except CorruptVideoError as exc:
            if not allow_corrupt_videos:
                raise
            corrupt_or_failed.append(
                {"clip_id": entry["clip_id"], "video_path": entry["video_path"], "error": str(exc)}
            )
    total_wall_s = max((time.perf_counter_ns() - t_all0) / 1_000_000_000.0, 1e-9)

    sweep_results: list[dict[str, Any]] | None = None
    if calibration_sweep:
        sweep_results = _run_sweep_if_calibration(
            manifest_report=manifest_report,
            ort_session=sess,
            input_name=onnx_info["input_name"],
            split=split,
            sweep_fps=sweep_fps,
            sweep_conf=sweep_conf,
            sweep_min_consec=sweep_min_consec,
            sweep_max_gap=sweep_max_gap,
            cooldown_seconds=tcfg.cooldown_seconds,
            iou_threshold=iou_threshold,
            max_det=max_det,
        )

    del sess
    post_onnx_sha = sha256_file(onnx_path)
    if post_onnx_sha != onnx_info["sha256"]:
        raise RuntimeError(f"ONNX SHA-256 changed during video validation: {post_onnx_sha}")

    evaluation = evaluate_video_validation(clip_records, config=tcfg)
    runtime_bench = _compute_runtime_summary(
        clip_records,
        intra_threads=eff_intra,
        inter_threads=inter_threads,
        sample_fps=tcfg.sample_fps,
        total_wall_seconds=total_wall_s,
    )

    out_dir.mkdir(parents=True, exist_ok=True)
    evidence_info: dict[str, Any] | None = None
    if save_previews:
        evidence_info = generate_visual_evidence(clip_records, evaluation, output_dir=out_dir)

    manifest_out = {k: v for k, v in manifest_report.items() if k != "videos"}
    manifest_out["clips"] = [
        {
            "clip_id": v["clip_id"],
            "video_path": v["video_path"],
            "video_sha256": v["video_sha256"],
            "source_recording_id": v["source_recording_id"],
            "source_group_id": v["source_group_id"],
            "scene_category": v["scene_category"],
            "healthy": v["healthy"],
        }
        for v in manifest_report["videos"]
    ]

    summary: dict[str, Any] = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "phase": "5F",
        "status": "completed",
        "split": split,
        "output_dir": str(out_dir),
        "onnx_artifact": onnx_info,
        "onnx_unmodified_post_run": True,
        "inference_config": {
            "conf_threshold": float(conf_threshold),
            "iou_threshold": float(iou_threshold),
            "max_det": int(max_det),
            "intra_op_threads": eff_intra,
            "inter_op_threads": int(inter_threads),
        },
        "temporal_config": asdict(tcfg),
        "manifest_validation": manifest_out,
        "corrupt_or_failed_videos": corrupt_or_failed,
        "event_metrics": evaluation["event_metrics"],
        "temporal_metrics": evaluation["temporal_metrics"],
        "false_alarm_report": evaluation["false_alarm_report"],
        "runtime_benchmark": runtime_bench,
        "calibration_sweep": sweep_results,
        "evidence": evidence_info,
        "system_info": sys_info,
    }

    atomic_write_json(out_dir / "manifest_validation.json", manifest_out)
    atomic_write_json(out_dir / "predicted_events.json", {"predicted_events": evaluation["predicted_events"]})
    atomic_write_json(out_dir / "event_metrics.json", evaluation["event_metrics"])
    atomic_write_json(out_dir / "temporal_metrics.json", evaluation["temporal_metrics"])
    atomic_write_json(out_dir / "false_alarm_report.json", evaluation["false_alarm_report"])
    atomic_write_json(out_dir / "runtime_benchmark.json", runtime_bench)
    atomic_write_json(out_dir / "video_validation_summary.json", summary)
    write_frame_detections_csv(clip_records, out_dir / "frame_detections.csv")
    atomic_write_text(out_dir / "validation_report.md", format_video_validation_markdown(summary))
    sha_manifest = write_sha256_manifest(out_dir)
    summary["sha256_manifest_files"] = sha_manifest["file_count"]
    return summary


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="VIMAS Phase 5F — Temporal Fire & Smoke Video Validation & False Alarm Evaluation CLI."
    )
    parser.add_argument("--manifest", required=True, help="Path to calibration_manifest.json or test_manifest.json")
    parser.add_argument("--onnx-model", required=True, help="Path to verified fire_smoke_yolo26n_fp32_640.onnx")
    parser.add_argument("--split", required=True, choices=["calibration", "test"], help="Dataset split being evaluated")
    parser.add_argument("--dataset-dir", default=str(DEFAULT_VIDEO_DATASET_DIR), help="Base directory for relative video_path entries")
    parser.add_argument("--other-manifest", default=None, help="Optional opposite-split manifest to verify zero data leakage")
    parser.add_argument("--output-dir", default=None, help=f"Output directory (default: {DEFAULT_PHASE5F_OUTPUT_ROOT}/run_<UTC>)")
    parser.add_argument("--expected-sha256", default=DEFAULT_EXPECTED_ONNX_SHA256)
    parser.add_argument("--intra-threads", type=int, default=2)
    parser.add_argument("--inter-threads", type=int, default=1)
    parser.add_argument("--allow-smt-threads", action="store_true")
    parser.add_argument("--conf", type=float, default=0.25)
    parser.add_argument("--iou", type=float, default=0.60)
    parser.add_argument("--max-det", type=int, default=300)
    parser.add_argument("--sample-fps", type=float, default=0.5, help="Inference sampling rate (default 0.5 FPS = 2.0s interval)")
    parser.add_argument("--min-consecutive", type=int, default=2)
    parser.add_argument("--window-seconds", type=float, default=None)
    parser.add_argument("--window-min-detections", type=int, default=None)
    parser.add_argument("--max-gap-seconds", type=float, default=2.0)
    parser.add_argument("--max-gap-frames", type=int, default=1)
    parser.add_argument("--min-event-duration", type=float, default=0.0)
    parser.add_argument("--clearing-frames", type=int, default=2)
    parser.add_argument("--event-separation-seconds", type=float, default=0.0)
    parser.add_argument("--cooldown-seconds", type=float, default=0.0)
    parser.add_argument("--match-tolerance-seconds", type=float, default=0.0)
    parser.add_argument("--calibration-sweep", action="store_true", help="Run parameter sweep on calibration split only")
    parser.add_argument("--sweep-fps", default="0.5,1.0,2.0,5.0")
    parser.add_argument("--sweep-conf", default="0.25,0.35,0.50")
    parser.add_argument("--sweep-min-consec", default="1,2,3")
    parser.add_argument("--sweep-max-gap", default="0.0,2.0")
    parser.add_argument("--no-previews", action="store_true")
    parser.add_argument("--allow-placeholder", action="store_true")
    parser.add_argument("--allow-corrupt-videos", action="store_true")
    parser.add_argument("--overwrite", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)
    tcfg = TemporalAggregationConfig(
        sample_fps=args.sample_fps,
        min_consecutive_detections=args.min_consecutive,
        window_size_seconds=args.window_seconds,
        min_detections_in_window=args.window_min_detections,
        max_gap_seconds=args.max_gap_seconds,
        max_gap_frames=args.max_gap_frames,
        min_event_duration_seconds=args.min_event_duration,
        event_clearing_frames=args.clearing_frames,
        event_separation_seconds=args.event_separation_seconds,
        cooldown_seconds=args.cooldown_seconds,
        match_tolerance_seconds=args.match_tolerance_seconds,
    )
    summary = run_video_validation(
        manifest_path=args.manifest,
        onnx_model=args.onnx_model,
        output_dir=args.output_dir,
        split=args.split,
        dataset_dir=args.dataset_dir,
        other_manifest_path=args.other_manifest,
        expected_sha256=args.expected_sha256,
        intra_threads=args.intra_threads,
        inter_threads=args.inter_threads,
        allow_smt_threads=args.allow_smt_threads,
        conf_threshold=args.conf,
        iou_threshold=args.iou,
        max_det=args.max_det,
        temporal_config=tcfg,
        calibration_sweep=args.calibration_sweep,
        sweep_fps=tuple(float(x) for x in args.sweep_fps.split(",") if x.strip()),
        sweep_conf=tuple(float(x) for x in args.sweep_conf.split(",") if x.strip()),
        sweep_min_consec=tuple(int(x) for x in args.sweep_min_consec.split(",") if x.strip()),
        sweep_max_gap=tuple(float(x) for x in args.sweep_max_gap.split(",") if x.strip()),
        save_previews=not args.no_previews,
        allow_placeholder=args.allow_placeholder,
        allow_corrupt_videos=args.allow_corrupt_videos,
        overwrite=args.overwrite,
        dry_run=args.dry_run,
    )
    if args.dry_run:
        print(json.dumps(summary, indent=2))
    else:
        print(
            json.dumps(
                {
                    "status": summary["status"],
                    "split": summary["split"],
                    "output_dir": summary["output_dir"],
                    "event_metrics_overall": summary["event_metrics"]["overall"],
                    "false_alarm_overall": summary["false_alarm_report"]["overall"],
                    "sha256_manifest_files": summary["sha256_manifest_files"],
                },
                indent=2,
            )
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
