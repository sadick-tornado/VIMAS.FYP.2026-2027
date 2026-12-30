"""Reusable, model-independent video analysis engine for VIMAS.

Supports:
  - Registered ONNX models (``Fire/Smoke YOLO26n ONNX`` via ``ONNXDetectionSession``)
  - Registered Ultralytics ``.pt`` models (``General YOLO26n`` via ``YOLODetectionModel`` / ``PTDetectionSession``)
  - Model session caching across consecutive FIFO jobs sharing the same weights
  - True Presentation Timestamp (PTS) extraction via FFprobe packet inspection
  - Configurable frame sampling (``0.5``, ``1.0``, ``2.0`` default, ``5.0`` FPS, or Full native FPS)
  - Class-aware spatial-temporal multi-object tracking (``MultiObjectVideoTracker``) with EMA box
    stabilization, nested plume consolidation, persistent track IDs (``T1``, ``T2``, ...), and
    two-endpoint buffered inter-sample visual track continuity so continuous smoke/fire/objects
    never strobe or blink between sampled frames while keeping stored ``job.results`` strictly
    limited to actual inferenced frames.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
from threading import Event, RLock
import time
from typing import Any, Callable

import cv2
import numpy as np

try:
    import psutil
except ImportError:  # pragma: no cover
    psutil = None  # type: ignore[assignment]

from app.core.config import settings
from app.services.ai.base import ModelLoadError
from app.services.ai.onnx_runtime import ONNXDetectionSession
from app.services.ai.guard import guard_model_file
from app.services.ai.yolo import YOLODetectionModel
from app.services.analysis.media import (
    MediaToolUnavailable,
    VideoNormalizationError,
    VfrMjpegMkvWriter,
    extract_frame_pts_seconds,
    probe_video_metadata,
    transcode_annotated_video,
)
from app.services.analysis.temporal import summarize_temporal_events
from app.services.analysis.video_tracker import (
    MultiObjectVideoTracker,
    interpolate_visual_tracks,
)
from app.services.vehicles.consensus import TrackVehicleConsensusAccumulator
from app.services.vehicles.pipeline import enrich_frame_vehicles

logger = logging.getLogger(__name__)

# Distinct BGR color palette for hazard vs general classes
COLOR_FIRE_BGR = (36, 48, 239)      # Vivid red/orange-red
COLOR_SMOKE_BGR = (18, 158, 245)    # Warm amber/orange
COLOR_GENERAL_BGR = (110, 205, 56)  # Emerald green
COLOR_HUD_BG = (22, 26, 33)
COLOR_INFERENCED_TAG = (110, 205, 56)
COLOR_TRACKED_TAG = (235, 175, 55)
COLOR_UNSAMPLED_TAG = (130, 140, 155)


@dataclass
class EngineModelSpec:
    """Immutable snapshot of a registered model resolved at job enqueue/start time."""

    model_id: str | None
    model_name: str
    model_role: str
    model_format: str
    weights_path: str
    model_sha256: str | None
    confidence: float
    iou: float
    image_size: int
    device: str = "cpu"
    intra_op_threads: int = 2
    inter_op_threads: int = 1


@dataclass
class EngineRunRequest:
    """Complete execution parameters for one video analysis job."""

    job_id: str
    source_filename: str
    original_video_path: Path
    effective_processing_path: Path
    output_video_path: Path
    results_json_path: Path
    model_spec: EngineModelSpec
    sampling_fps: float | None  # None or <= 0 => full source FPS
    cancel_event: Event
    is_manager_closed: Callable[[], bool]
    on_frame_preview: Callable[[np.ndarray], None] | None = None
    on_progress: Callable[[dict[str, Any]], None] | None = None
    model_specs: list[EngineModelSpec] | None = None
    vehicle_intelligence_config: dict[str, Any] | None = None


class CachedModelSessionManager:
    """Keeps up to ``max_sessions`` warm model sessions in memory so simultaneous
    multi-model jobs (e.g. General YOLO .pt + Fire/Smoke ONNX) run every sampled
    frame without unloading/reloading weights between models.
    """

    def __init__(self, max_sessions: int = 4) -> None:
        self._lock = RLock()
        self._max_sessions = max(2, int(max_sessions))
        # Ordered mapping: session_key -> (fmt, ONNXDetectionSession | YOLODetectionModel)
        self._sessions: dict[tuple[Any, ...], tuple[str, Any]] = {}

    def release(self) -> None:
        with self._lock:
            items = list(self._sessions.values())
            self._sessions.clear()
            for fmt, instance in items:
                try:
                    instance.unload()
                except Exception:
                    logger.exception("Error unloading cached %s model session", fmt)

    @staticmethod
    def _is_alive(instance: Any) -> bool:
        return bool(instance is not None and getattr(instance, "is_loaded", False))

    def infer_frame(
        self,
        spec: EngineModelSpec,
        frame_bgr: np.ndarray,
    ) -> tuple[list[dict[str, Any]], dict[str, float]]:
        """Ensure ``spec`` is loaded in the warm multi-session cache and run single-frame inference."""
        weights = Path(spec.weights_path).expanduser().resolve()
        if not weights.is_file():
            raise ModelLoadError(f"Registered model weights file not found: {weights}")

        fmt = (spec.model_format or ("onnx" if weights.suffix.lower() == ".onnx" else "pt")).lower()
        session_key = (
            fmt,
            str(weights),
            spec.model_sha256 or "",
            spec.model_role,
            spec.intra_op_threads,
            spec.inter_op_threads,
        )

        with self._lock:
            existing = self._sessions.get(session_key)
            if existing is None or not self._is_alive(existing[1]):
                if existing is not None:
                    self._sessions.pop(session_key, None)
                    try:
                        existing[1].unload()
                    except Exception:
                        pass

                # Evict dead sessions first, then oldest LRU if at capacity
                for k, (_, inst) in list(self._sessions.items()):
                    if not self._is_alive(inst):
                        self._sessions.pop(k, None)
                        try:
                            inst.unload()
                        except Exception:
                            pass
                while len(self._sessions) >= self._max_sessions:
                    oldest_key, (old_fmt, old_inst) = next(iter(self._sessions.items()))
                    self._sessions.pop(oldest_key, None)
                    try:
                        old_inst.unload()
                    except Exception:
                        logger.exception("Error evicting cached %s session", old_fmt)

                if fmt == "onnx":
                    guard_model_file(weights, spec.model_sha256)  # SEC-005 pinned digest before ONNX Runtime opens it
                    sess = ONNXDetectionSession(
                        weights,
                        role=spec.model_role,
                        confidence_threshold=spec.confidence,
                        iou_threshold=spec.iou,
                        intra_op_threads=spec.intra_op_threads,
                        inter_op_threads=spec.inter_op_threads,
                        expected_sha256=spec.model_sha256,
                    )
                    sess.load(weights)
                    self._sessions[session_key] = (fmt, sess)
                else:
                    yolo = YOLODetectionModel(
                        str(weights),
                        device=spec.device or "cpu",
                        confidence_threshold=spec.confidence,
                        iou_threshold=spec.iou,
                        image_size=spec.image_size,
                        expected_sha256=spec.model_sha256,
                    )
                    yolo.load(str(weights), device=spec.device or "cpu")
                    self._sessions[session_key] = (fmt, yolo)
            else:
                # Refresh LRU insertion order
                self._sessions[session_key] = self._sessions.pop(session_key)

            _, active_instance = self._sessions[session_key]

            if fmt == "onnx":
                raw_dets, timing = active_instance.predict_frame_dicts(
                    frame_bgr,
                    confidence_threshold=spec.confidence,
                    iou_threshold=spec.iou,
                )
                for item in raw_dets:
                    item.setdefault("source_model", spec.model_role)
                    item.setdefault("model_name", spec.model_name)
                    if spec.model_id:
                        item.setdefault("model_id", spec.model_id)
                return raw_dets, timing

            t0 = time.perf_counter_ns()
            dets = active_instance.predict(
                frame_bgr,
                confidence_threshold=spec.confidence,
                iou_threshold=spec.iou,
                image_size=spec.image_size,
            )
            elapsed_ms = round((time.perf_counter_ns() - t0) / 1_000_000.0, 4)
            h, w = int(frame_bgr.shape[0]), int(frame_bgr.shape[1])
            normalized_dets: list[dict[str, Any]] = []
            for d in dets:
                box = d.bbox.to_dict()
                px1 = max(0.0, min(float(w), float(box["x1"])))
                py1 = max(0.0, min(float(h), float(box["y1"])))
                px2 = max(px1, min(float(w), float(box["x2"])))
                py2 = max(py1, min(float(h), float(box["y2"])))
                det_dict: dict[str, Any] = {
                    "class_id": int(d.class_id),
                    "class_name": str(d.class_name),
                    "confidence": round(float(d.confidence), 6),
                    "source_model": spec.model_role,
                    "model_name": spec.model_name,
                    "bbox": {
                        "x1": round(px1 / w, 6),
                        "y1": round(py1 / h, 6),
                        "x2": round(px2 / w, 6),
                        "y2": round(py2 / h, 6),
                    },
                    "bbox_xyxy": [
                        round(px1, 2),
                        round(py1, 2),
                        round(px2, 2),
                        round(py2, 2),
                    ],
                }
                if spec.model_id:
                    det_dict["model_id"] = spec.model_id
                normalized_dets.append(det_dict)
            return normalized_dets, {"total_ms": elapsed_ms, "inference_ms": elapsed_ms}


def _color_for_class(class_name: str, model_role: str) -> tuple[int, int, int]:
    from app.services.ai.overlay import resolve_detection_style

    return resolve_detection_style(class_name, model_role).accent_bgr


def _format_pts_clock(seconds: float) -> str:
    mins = int(seconds // 60)
    rem = seconds - mins * 60
    return f"{mins:02d}:{rem:06.3f}"


def render_annotated_frame(
    frame_bgr: np.ndarray,
    *,
    detections: list[dict[str, Any]],
    frame_index: int,
    timestamp_seconds: float,
    was_inferenced: bool,
    model_role: str,
    sampling_fps: float | None,
) -> np.ndarray:
    """Draw professional VIMAS tactical boxes and dark-glass telemetry HUD."""
    from collections import Counter
    from app.services.ai.overlay import (
        COLOR_FIRE_BGR,
        COLOR_SMOKE_BGR,
        draw_frame_telemetry_hud,
        draw_professional_detections,
        resolve_detection_style,
    )

    counts: Counter[str] = Counter()
    class_colors: dict[str, tuple[int, int, int]] = {}
    for det in detections:
        cname = str(det.get("class_name") or "object")
        role = str(det.get("source_model") or model_role)
        style = resolve_detection_style(cname, role)
        key = style.display_label.upper()
        counts[key] += 1
        class_colors.setdefault(key, style.accent_bgr)

    classes_hit = set(counts.keys())
    if was_inferenced:
        status_tag = "INFERENCED" if detections else "INFERENCED (0)"
        badge_color = (
            COLOR_FIRE_BGR
            if "FIRE" in classes_hit
            else (COLOR_SMOKE_BGR if "SMOKE" in classes_hit else COLOR_INFERENCED_TAG)
        )
    else:
        rate_str = f"{sampling_fps:g} FPS" if sampling_fps and sampling_fps > 0 else "SAMPLED"
        status_tag = f"TRACKED @ {rate_str}" if detections else f"PASS-THROUGH @ {rate_str}"
        badge_color = (
            COLOR_FIRE_BGR
            if "FIRE" in classes_hit
            else (COLOR_SMOKE_BGR if "SMOKE" in classes_hit else COLOR_TRACKED_TAG)
        )

    ordered_counts = sorted(
        ((k, v, class_colors[k]) for k, v in counts.items()),
        key=lambda item: (0 if item[0] == "FIRE" else 1 if item[0] == "SMOKE" else 2, -item[1], item[0]),
    )

    # Reserve top-left HUD height so floating detection pills never overlap the HUD bar
    canvas = draw_professional_detections(
        frame_bgr,
        detections,
        default_model_role=model_role,
        top_safe_y=44,
    )
    draw_frame_telemetry_hud(
        canvas,
        primary_text=f"PTS {_format_pts_clock(timestamp_seconds)} | F#{frame_index:04d}",
        status_text=status_tag,
        accent_bgr=badge_color,
        class_counts=ordered_counts,
    )
    return canvas


def _open_working_writer(
    working_base_dir: Path,
    job_id: str,
    fps: float,
    width: int,
    height: int,
) -> tuple[VfrMjpegMkvWriter | cv2.VideoWriter | None, Path | None, str | None]:
    working_base_dir.mkdir(parents=True, exist_ok=True)
    # DB-005: Prefer exact 1-ms VFR Matroska MJPEG writer so variable-frame-rate recordings
    # preserve exact source PTS through FFmpeg -fps_mode passthrough H.264 transcoding.
    mkv_path = working_base_dir / f"{job_id}_working.mkv"
    try:
        return VfrMjpegMkvWriter(mkv_path, width, height), mkv_path, None
    except Exception:
        logger.exception("VfrMjpegMkvWriter initialization failed for job %s; falling back to OpenCV", job_id)

    candidates = [
        ("mp4v", working_base_dir / f"{job_id}_working.mp4"),
        ("MJPG", working_base_dir / f"{job_id}_working.avi"),
        ("avc1", working_base_dir / f"{job_id}_working.mp4"),
        ("VP90", working_base_dir / f"{job_id}_working.webm"),
    ]
    for codec, candidate_path in candidates:
        try:
            fourcc = cv2.VideoWriter_fourcc(*codec)
            writer = cv2.VideoWriter(str(candidate_path), fourcc, fps, (width, height))
            if writer.isOpened():
                return writer, candidate_path, None
            writer.release()
        except Exception:
            logger.exception("VideoWriter candidate %s failed for job %s", codec, job_id)
    return (
        None,
        None,
        "OpenCV could not initialize a temporary annotated video writer.",
    )


class VideoAnalysisEngine:
    """Executes model-independent video analysis jobs with PTS accuracy and smooth visual tracking."""

    def __init__(self, session_cache: CachedModelSessionManager | None = None) -> None:
        self._sessions = session_cache or CachedModelSessionManager()

    def release_cached_models(self) -> None:
        self._sessions.release()

    def run_job(self, req: EngineRunRequest) -> dict[str, Any]:
        """Process a video end-to-end and return structured execution artifacts & statistics."""
        proc_path = req.effective_processing_path.expanduser().resolve()
        orig_path = req.original_video_path.expanduser().resolve()
        if not proc_path.is_file():
            raise FileNotFoundError(f"Effective processing video not found: {proc_path}")

        probe = probe_video_metadata(proc_path, verify_decode=True)
        pts_table = extract_frame_pts_seconds(orig_path) if orig_path.is_file() else []
        pts_source = "ffprobe_original_packet_pts"
        if not pts_table or (
            probe["nb_frames"] > 0 and abs(len(pts_table) - int(probe["nb_frames"])) > 2
        ):
            pts_table = extract_frame_pts_seconds(proc_path)
            pts_source = "ffprobe_processing_packet_pts" if pts_table else "opencv_pos_msec"

        capture: cv2.VideoCapture | None = None
        writer: VfrMjpegMkvWriter | cv2.VideoWriter | None = None
        working_video_path: Path | None = None
        output_video_error: str | None = None

        analysed_records: list[dict[str, Any]] = []
        full_frame_audit: list[dict[str, Any]] = []
        class_counts: dict[str, int] = {}
        inference_ms_samples: list[float] = []
        peak_rss_mb = 0.0
        proc_handle = psutil.Process(os.getpid()) if psutil is not None else None

        t_wall_start = time.perf_counter()
        started_iso = datetime.now(timezone.utc).isoformat()

        active_specs = list(req.model_specs) if req.model_specs else [req.model_spec]
        has_fire_smoke_spec = any(s.model_role == "fire_smoke" for s in active_specs)
        overlay_role = (
            "+".join(dict.fromkeys(s.model_role for s in active_specs))
            if len(active_specs) > 1
            else req.model_spec.model_role
        )

        sampling_fps = req.sampling_fps
        is_full_fps = sampling_fps is None or float(sampling_fps) <= 0.0
        sample_dt = 0.0 if is_full_fps else (1.0 / float(sampling_fps))
        next_sample_pts = 0.0
        sample_step_k = 0

        tracker = MultiObjectVideoTracker(
            max_coast_seconds=max(1.1, sample_dt * 1.6) if not is_full_fps else 0.35,
            max_track_age_seconds=max(2.6, sample_dt * 3.5),
        )

        # Rolling 1-sample-interval buffer of intermediate unsampled frames: (frame_idx, pts_s, bgr_frame)
        pending_unsampled: list[tuple[int, float, np.ndarray]] = []
        vehicle_acc = TrackVehicleConsensusAccumulator()
        vi_cfg = dict(req.vehicle_intelligence_config or {})
        vi_vehicles_processed = 0
        vi_plates_read = 0
        prev_sample_ts: float | None = None
        prev_visual_tracks: list[dict[str, Any]] = []

        frame_index = 0
        analyzed_count = 0
        skipped_count = 0
        last_pts_s = 0.0
        last_progress_cb = time.perf_counter()

        native_fps = float(probe["fps"]) if float(probe["fps"]) > 0.0 else 25.0
        declared_total = max(int(probe["nb_frames"] or 0), len(pts_table))

        def _flush_pending_unsampled(
            end_ts: float,
            end_visual_tracks: list[dict[str, Any]],
        ) -> None:
            if not pending_unsampled:
                return
            start_ts = prev_sample_ts if prev_sample_ts is not None else pending_unsampled[0][1]
            for p_idx, p_ts, p_frame in pending_unsampled:
                ph, pw = int(p_frame.shape[0]), int(p_frame.shape[1])
                interp_boxes = interpolate_visual_tracks(
                    prev_visual_tracks,
                    end_visual_tracks,
                    t_start=start_ts,
                    t_end=end_ts,
                    t_frame=p_ts,
                    frame_width=pw,
                    frame_height=ph,
                )
                ann_inter = render_annotated_frame(
                    p_frame,
                    detections=interp_boxes,
                    frame_index=p_idx,
                    timestamp_seconds=p_ts,
                    was_inferenced=False,
                    model_role=overlay_role,
                    sampling_fps=sampling_fps,
                )
                if writer is not None:
                    if isinstance(writer, VfrMjpegMkvWriter):
                        writer.write(ann_inter, p_ts)
                    else:
                        writer.write(ann_inter)
                if req.on_frame_preview is not None and p_idx % 6 == 0:
                    req.on_frame_preview(ann_inter)
            pending_unsampled.clear()

        try:
            capture = cv2.VideoCapture(str(proc_path))
            if not capture.isOpened():
                raise RuntimeError(f"OpenCV could not open video: {proc_path}")

            if declared_total <= 0:
                declared_total = max(0, int(capture.get(cv2.CAP_PROP_FRAME_COUNT) or 0))

            while not req.cancel_event.is_set() and not req.is_manager_closed():
                ok, frame = capture.read()
                if not ok or frame is None:
                    break

                height, width = int(frame.shape[0]), int(frame.shape[1])

                if frame_index < len(pts_table):
                    ts_seconds = float(pts_table[frame_index])
                else:
                    pos_msec = float(capture.get(cv2.CAP_PROP_POS_MSEC) or 0.0)
                    if pos_msec > 0.0 or frame_index == 0:
                        ts_seconds = max(last_pts_s, pos_msec / 1000.0)
                    else:
                        ts_seconds = frame_index / native_fps
                        if pts_source == "opencv_pos_msec":
                            pts_source = "fps_derived"

                if frame_index > 0 and ts_seconds < last_pts_s:
                    ts_seconds = last_pts_s
                last_pts_s = ts_seconds

                if writer is None and output_video_error is None:
                    writer, working_video_path, output_video_error = _open_working_writer(
                        req.output_video_path.parent,
                        req.job_id,
                        native_fps,
                        width,
                        height,
                    )

                should_analyze = is_full_fps or (frame_index == 0) or (ts_seconds + 1e-6 >= next_sample_pts)
                proc_iso = datetime.now(timezone.utc).isoformat()

                if should_analyze:
                    raw_detections: list[dict[str, Any]] = []
                    frame_total_ms = 0.0
                    for spec_item in active_specs:
                        spec_dets, timing_ms = self._sessions.infer_frame(spec_item, frame)
                        raw_detections.extend(spec_dets)
                        if "total_ms" in timing_ms:
                            frame_total_ms += float(timing_ms["total_ms"])
                        if "worker_rss_mb" in timing_ms:
                            peak_rss_mb = max(peak_rss_mb, float(timing_ms["worker_rss_mb"]))

                    tracked_detections, visual_tracks = tracker.update(
                        raw_detections,
                        timestamp_s=ts_seconds,
                        frame_width=width,
                        frame_height=height,
                    )

                    # F11: Run Vehicle Intelligence & ANPR on every sampled frame with detected vehicles
                    if vi_cfg.get("enabled"):
                        vi_stats = enrich_frame_vehicles(
                            frame,
                            tracked_detections,
                            accumulator=vehicle_acc,
                            frame_index=frame_index,
                            frame_pts_seconds=round(ts_seconds, 4),
                            observed_at=datetime.now(timezone.utc),
                            config=vi_cfg,
                        )
                        vi_vehicles_processed += int(vi_stats.get("vehicles_processed", 0))
                        vi_plates_read += int(vi_stats.get("plates_read", 0))
                        # Mirror live consensus plate/attributes onto visual_tracks for crisp video overlay
                        for vt in visual_tracks:
                            vt_tid = str(vt.get("track_id") or vt.get("tracking_id") or "")
                            if vt_tid:
                                pv = vehicle_acc.preview_track(vt_tid)
                                if pv:
                                    for fk in ("plate_text", "plate_confidence", "vehicle_color", "vehicle_type", "vehicle_make", "vehicle_model"):
                                        if pv.get(fk) is not None:
                                            vt[fk] = pv[fk]
                            for td in tracked_detections:
                                if vt_tid and str(td.get("track_id") or td.get("tracking_id") or "") == vt_tid and td.get("plate_bbox"):
                                    vt["plate_bbox"] = td["plate_bbox"]
                                    break

                    # Flush buffered unsampled frames between prev_sample and this sample with smooth interpolation
                    _flush_pending_unsampled(ts_seconds, visual_tracks)

                    analyzed_count += 1
                    if frame_total_ms > 0.0:
                        inference_ms_samples.append(frame_total_ms)

                    for d in tracked_detections:
                        cname = str(d.get("class_name") or "unknown")
                        class_counts[cname] = class_counts.get(cname, 0) + 1

                    frame_record = {
                        "frame": frame_index,
                        "source_frame_index": frame_index,
                        "timestamp_seconds": round(ts_seconds, 4),
                        "source_timestamp": round(ts_seconds, 4),
                        "inference_status": "analysed",
                        "processing_timestamp": proc_iso,
                        "detections": tracked_detections,
                    }
                    analysed_records.append(frame_record)
                    full_frame_audit.append(frame_record)

                    if not is_full_fps:
                        while sample_step_k * sample_dt <= ts_seconds + 1e-6:
                            sample_step_k += 1
                        next_sample_pts = sample_step_k * sample_dt

                    annotated = render_annotated_frame(
                        frame,
                        detections=visual_tracks,
                        frame_index=frame_index,
                        timestamp_seconds=ts_seconds,
                        was_inferenced=True,
                        model_role=overlay_role,
                        sampling_fps=sampling_fps,
                    )
                    if writer is not None:
                        if isinstance(writer, VfrMjpegMkvWriter):
                            writer.write(annotated, ts_seconds)
                        else:
                            writer.write(annotated)
                    if req.on_frame_preview is not None:
                        req.on_frame_preview(annotated)

                    prev_sample_ts = ts_seconds
                    prev_visual_tracks = visual_tracks
                else:
                    skipped_count += 1
                    full_frame_audit.append(
                        {
                            "source_frame_index": frame_index,
                            "source_timestamp": round(ts_seconds, 4),
                            "inference_status": "skipped_unsampled",
                        }
                    )
                    # Cap buffer size at 120 frames safety bound
                    if len(pending_unsampled) >= 120:
                        _flush_pending_unsampled(ts_seconds, prev_visual_tracks)
                    pending_unsampled.append((frame_index, ts_seconds, frame))

                frame_index += 1

                if proc_handle is not None and frame_index % 25 == 0:
                    try:
                        peak_rss_mb = max(
                            peak_rss_mb,
                            float(proc_handle.memory_info().rss) / (1024 * 1024),
                        )
                    except Exception:
                        pass

                now_perf = time.perf_counter()
                if req.on_progress is not None and (now_perf - last_progress_cb) >= 0.75:
                    elapsed_so_far = max(1e-6, now_perf - t_wall_start)
                    pct = (
                        min(99.0, (frame_index * 100.0 / declared_total))
                        if declared_total > 0
                        else 0.0
                    )
                    req.on_progress(
                        {
                            "processed_frames": frame_index,
                            "total_frames": max(declared_total, frame_index),
                            "analyzed_frames_count": analyzed_count,
                            "skipped_frames_count": skipped_count,
                            "progress": round(pct, 2),
                            "processing_fps": round(analyzed_count / elapsed_so_far, 3),
                            "results": analysed_records,
                            "frame_width": width,
                            "frame_height": height,
                            "video_duration_s": probe["duration_seconds"] or round(last_pts_s, 4),
                            "source_fps": native_fps,
                            "video_codec": probe["codec_name"],
                        }
                    )
                    last_progress_cb = now_perf

            cancelled = req.cancel_event.is_set()
            interrupted = not cancelled and req.is_manager_closed()

            # Flush any trailing frames at end of clip using final active tracks
            if not cancelled and not interrupted and pending_unsampled:
                _flush_pending_unsampled(last_pts_s, prev_visual_tracks)

        finally:
            pending_unsampled.clear()
            if capture is not None:
                try:
                    capture.release()
                except Exception:
                    logger.exception("Error releasing VideoCapture for job %s", req.job_id)
            if writer is not None:
                try:
                    writer.release()
                except Exception:
                    logger.exception("Error releasing VideoWriter for job %s", req.job_id)

        if cancelled:
            if working_video_path is not None:
                working_video_path.unlink(missing_ok=True)
            self._sessions.release()
            return {
                "status": "CANCELLED",
                "processed_frames": frame_index,
                "total_frames": max(declared_total, frame_index),
                "analyzed_frames_count": analyzed_count,
                "skipped_frames_count": skipped_count,
                "results": analysed_records,
            }

        if interrupted:
            if working_video_path is not None:
                working_video_path.unlink(missing_ok=True)
            self._sessions.release()
            return {
                "status": "INTERRUPTED",
                "processed_frames": frame_index,
                "total_frames": max(declared_total, frame_index),
                "analyzed_frames_count": analyzed_count,
                "skipped_frames_count": skipped_count,
                "results": analysed_records,
            }

        if working_video_path is not None and working_video_path.is_file() and working_video_path.stat().st_size > 0:
            try:
                audio_src = orig_path if (orig_path.is_file() and probe.get("has_audio")) else None
                transcode_annotated_video(
                    working_video_path,
                    req.output_video_path,
                    audio_source=audio_src,
                    preserve_pts=True,
                )
            except (MediaToolUnavailable, VideoNormalizationError) as exc:
                output_video_error = str(exc)
                logger.exception("Failed transcoding annotated video for job %s", req.job_id)
            finally:
                working_video_path.unlink(missing_ok=True)

        wall_seconds = max(1e-6, time.perf_counter() - t_wall_start)
        effective_duration_s = round(
            max(float(probe["duration_seconds"] or 0.0), last_pts_s), 4
        )
        frames_with_detections = sum(1 for r in analysed_records if r.get("detections"))
        total_detections = sum(len(r.get("detections") or []) for r in analysed_records)

        proposed_events = summarize_temporal_events(
            analysed_records,
            job_id=req.job_id,
            model_role="fire_smoke" if has_fire_smoke_spec else req.model_spec.model_role,
            sampling_fps=None if is_full_fps else float(sampling_fps),  # type: ignore[arg-type]
            native_fps=native_fps,
        )

        vehicle_consensus = vehicle_acc.finalize_all() if vi_cfg.get("enabled") else []

        detection_summary = {
            "total_source_frames": frame_index,
            "analyzed_frames_count": analyzed_count,
            "skipped_frames_count": skipped_count,
            "frames_with_detections": frames_with_detections,
            "total_detections": total_detections,
            "class_counts": class_counts,
            "models_count": len(active_specs),
            "models_used": [s.model_name for s in active_specs],
            "sampling_mode": "full_fps" if is_full_fps else f"{float(sampling_fps):g}_fps",  # type: ignore[arg-type]
            "sampling_fps": None if is_full_fps else float(sampling_fps),  # type: ignore[arg-type]
            "pts_source": pts_source,
            "visual_tracking": "multi_object_ema_interpolated",
            "proposed_video_classification": proposed_events["proposed_video_classification"],
            "fire_events_count": len(proposed_events["fire_events"]),
            "smoke_events_count": len(proposed_events["smoke_events"]),
            "combined_events_count": len(proposed_events["combined_events"]),
            "general_events_count": len(proposed_events["general_events"]),
            "uncertain_intervals_count": len(proposed_events["uncertain_intervals"]),
            "vehicle_intelligence_enabled": bool(vi_cfg.get("enabled")),
            "vehicle_tracks_recognized": len(vehicle_consensus),
            "vehicle_frames_evaluated": vi_vehicles_processed,
            "vehicle_plates_read": vi_plates_read,
        }

        mean_inf_ms = (
            round(float(np.mean(inference_ms_samples)), 3) if inference_ms_samples else 0.0
        )
        p95_inf_ms = (
            round(float(np.percentile(inference_ms_samples, 95)), 3) if inference_ms_samples else 0.0
        )
        runtime_stats = {
            "started_at": started_iso,
            "completed_at": datetime.now(timezone.utc).isoformat(),
            "wall_seconds": round(wall_seconds, 4),
            "decoded_fps": round(frame_index / wall_seconds, 3),
            "processing_inference_fps": round(analyzed_count / wall_seconds, 3),
            "mean_frame_inference_ms": mean_inf_ms,
            "p95_frame_inference_ms": p95_inf_ms,
            "peak_rss_mb": round(peak_rss_mb, 3),
            "pts_source": pts_source,
            "intra_op_threads": req.model_spec.intra_op_threads,
            "inter_op_threads": req.model_spec.inter_op_threads,
            "output_video_generated": req.output_video_path.is_file(),
            "output_video_error": output_video_error,
        }

        def _to_safe_relative_ref(raw_path: Path) -> str:
            """Return managed storage-relative POSIX key or basename — never leak host paths (SEC-016)."""
            try:
                storage_root = settings.storage_dir.expanduser().resolve()
                resolved = raw_path.expanduser().resolve()
                if resolved != storage_root and storage_root in resolved.parents:
                    return resolved.relative_to(storage_root).as_posix()
            except Exception:
                pass
            return raw_path.name

        def _sanitize_model_spec_dict(spec_obj: ModelSpec) -> dict[str, Any]:
            d = asdict(spec_obj)
            raw_wp = d.pop("weights_path", None)
            if raw_wp:
                d["weights_filename"] = Path(str(raw_wp)).name
            return d

        req.results_json_path.parent.mkdir(parents=True, exist_ok=True)
        artifact_payload = {
            "job_id": req.job_id,
            "source_filename": req.source_filename,
            "original_video_key": _to_safe_relative_ref(orig_path),
            "effective_processing_key": _to_safe_relative_ref(proc_path),
            "video_metadata": {
                **probe,
                "effective_duration_seconds": effective_duration_s,
            },
            "model": {
                "id": req.model_spec.model_id,
                "name": " + ".join(s.model_name for s in active_specs),
                "role": overlay_role,
                "format": "+".join(dict.fromkeys(s.model_format for s in active_specs)),
                "weights_filename": Path(req.model_spec.weights_path).name,
                "sha256": req.model_spec.model_sha256,
                "confidence": req.model_spec.confidence,
                "iou": req.model_spec.iou,
                "image_size": req.model_spec.image_size,
                "device": req.model_spec.device,
                "selected_models": [_sanitize_model_spec_dict(s) for s in active_specs],
            },
            "sampling": {
                "sampling_fps": None if is_full_fps else float(sampling_fps),  # type: ignore[arg-type]
                "full_source_fps": is_full_fps,
                "pts_source": pts_source,
                "visual_tracking": "multi_object_ema_interpolated",
            },
            "detection_summary": detection_summary,
            "model_proposed_events": proposed_events,
            "runtime_stats": runtime_stats,
            "analysed_frames": analysed_records,
            "frame_sampling_audit": full_frame_audit,
        }
        tmp_json = req.results_json_path.with_suffix(".tmp.json")
        tmp_json.write_text(json.dumps(artifact_payload, indent=2), encoding="utf-8")
        tmp_json.replace(req.results_json_path)

        return {
            "status": "COMPLETED",
            "processed_frames": frame_index,
            "total_frames": frame_index,
            "analyzed_frames_count": analyzed_count,
            "skipped_frames_count": skipped_count,
            "video_duration_s": effective_duration_s,
            "source_fps": native_fps,
            "resolution_width": int(probe["width"]),
            "resolution_height": int(probe["height"]),
            "video_codec": str(probe["codec_name"]),
            "processing_fps": runtime_stats["processing_inference_fps"],
            "output_video_path": str(req.output_video_path) if req.output_video_path.is_file() else None,
            "output_video_error": output_video_error,
            "results_json_path": str(req.results_json_path),
            "results": analysed_records,
            "detection_summary": detection_summary,
            "proposed_events": proposed_events,
            "runtime_stats": runtime_stats,
            "vehicle_sightings_consensus": vehicle_consensus,
        }
