"""Shared per-frame Vehicle Intelligence enrichment helper used by both Video Analysis
and Live Monitoring pipelines.

Given a BGR frame and its tracked detections, extracts vehicle crops, runs the enabled
Vehicle Intelligence stages via ``VehicleIntelligenceSession``, feeds readings into
``TrackVehicleConsensusAccumulator``, and attaches plate/attribute fields directly onto
the detections for crisp VIMAS Pro overlay rendering.
"""

from __future__ import annotations

from datetime import datetime, timezone
import logging
from typing import Any

import numpy as np

from app.core.ai_containment import resolve_effective_make_model_enabled
from app.core.config import settings
from app.services.ai.vehicle_runtime import (
    VehicleIntelligenceSession,
    is_vehicle_class,
    vehicle_intelligence_session,
)
from app.services.vehicles.consensus import (
    FrameVehicleReading,
    TrackVehicleConsensusAccumulator,
    compute_crop_sharpness,
)

logger = logging.getLogger(__name__)


def _extract_bbox_pixels(
    det: dict[str, Any],
    frame_width: int,
    frame_height: int,
) -> tuple[int, int, int, int] | None:
    box = det.get("bbox")
    if isinstance(box, dict):
        x1 = float(box.get("x1", 0.0))
        y1 = float(box.get("y1", 0.0))
        x2 = float(box.get("x2", 0.0))
        y2 = float(box.get("y2", 0.0))
    elif isinstance(box, (list, tuple)) and len(box) >= 4:
        x1, y1, x2, y2 = float(box[0]), float(box[1]), float(box[2]), float(box[3])
    else:
        return None

    # Handle normalized 0..1 coordinates automatically if passed
    if max(abs(x1), abs(y1), abs(x2), abs(y2)) <= 1.5 and frame_width > 2 and frame_height > 2:
        x1 *= frame_width
        x2 *= frame_width
        y1 *= frame_height
        y2 *= frame_height

    ix1 = max(0, min(frame_width - 1, int(round(x1))))
    iy1 = max(0, min(frame_height - 1, int(round(y1))))
    ix2 = max(ix1 + 1, min(frame_width, int(round(x2))))
    iy2 = max(iy1 + 1, min(frame_height, int(round(y2))))
    if (ix2 - ix1) < 16 or (iy2 - iy1) < 16:
        return None
    return ix1, iy1, ix2, iy2


def enrich_frame_vehicles(
    frame_bgr: np.ndarray,
    detections: list[dict[str, Any]],
    *,
    accumulator: TrackVehicleConsensusAccumulator,
    frame_index: int | None = None,
    frame_pts_seconds: float | None = None,
    observed_at: datetime | None = None,
    config: dict[str, Any] | None = None,
    session: VehicleIntelligenceSession | None = None,
) -> dict[str, Any]:
    """Run Vehicle Intelligence on every vehicle detection in ``detections`` (in-place enrichment)."""
    cfg = config or {}
    if not cfg.get("enabled", settings.vehicle_intelligence_enabled):
        return {
            "vehicles_processed": 0,
            "plates_read": 0,
            "degraded": False,
            "vehicle_pipeline_state": "DISABLED",
            "stage_statuses": {},
            "stage_errors": {},
            "abstained_count": 0,
            "invalid_plate_format_count": 0,
        }

    run_anpr = bool(cfg.get("anpr_enabled", settings.vehicle_anpr_enabled))
    run_attrs = bool(cfg.get("attributes_enabled", settings.vehicle_attributes_enabled))
    run_mm = resolve_effective_make_model_enabled(cfg.get("make_model_enabled"))
    ocr_model = str(cfg.get("ocr_model") or settings.vehicle_ocr_model)
    if not (run_anpr or run_attrs or run_mm):
        return {
            "vehicles_processed": 0,
            "plates_read": 0,
            "degraded": False,
            "vehicle_pipeline_state": "DISABLED",
            "stage_statuses": {},
            "stage_errors": {},
            "abstained_count": 0,
            "invalid_plate_format_count": 0,
        }

    height, width = frame_bgr.shape[:2]
    vehicle_entries: list[tuple[dict[str, Any], tuple[int, int, int, int], np.ndarray, str]] = []

    for idx, det in enumerate(detections):
        cls_name = str(det.get("class_name") or det.get("label") or "")
        if not is_vehicle_class(cls_name):
            continue
        coords = _extract_bbox_pixels(det, width, height)
        if coords is None:
            continue
        x1, y1, x2, y2 = coords
        crop = frame_bgr[y1:y2, x1:x2]
        if crop.size == 0:
            continue
        tid = det.get("track_id") or det.get("tracking_id")
        track_key = str(tid) if tid is not None and str(tid) != "" else f"veh_{frame_index or 0}_{idx}"
        vehicle_entries.append((det, coords, crop, track_key))

    if not vehicle_entries:
        return {
            "vehicles_processed": 0,
            "plates_read": 0,
            "degraded": False,
            "vehicle_pipeline_state": "ACTIVE",
            "stage_statuses": {},
            "stage_errors": {},
            "abstained_count": 0,
            "invalid_plate_format_count": 0,
        }

    sess = session or vehicle_intelligence_session
    crops = [entry[2] for entry in vehicle_entries]
    try:
        worker_results = sess.infer_vehicle_crops(
            crops,
            run_anpr=run_anpr,
            run_attributes=run_attrs,
            run_make_model=run_mm,
            ocr_model=ocr_model,
        )
    except Exception as exc:
        logger.exception("Vehicle intelligence enrichment failed on frame %s", frame_index)
        return {
            "vehicles_processed": 0,
            "plates_read": 0,
            "degraded": True,
            "vehicle_pipeline_state": "FAILED",
            "stage_statuses": {"worker": {"state": "FAILED", "error": str(exc)}},
            "stage_errors": {"worker": str(exc)},
            "abstained_count": 0,
            "invalid_plate_format_count": 0,
        }

    obs_time = observed_at or datetime.now(timezone.utc)
    plates_read = 0
    abstained_count = 0
    invalid_plate_format_count = 0
    stage_errors: dict[str, str] = {}
    stage_statuses: dict[str, dict[str, Any]] = {}
    failed_crops = 0
    succeeded_crops = 0

    for (det, (x1, y1, x2, y2), crop, track_key), res in zip(vehicle_entries, worker_results):
        if not isinstance(res, dict):
            failed_crops += 1
            stage_errors["worker"] = "Invalid worker result payload"
            stage_statuses["worker"] = {"state": "FAILED", "error": "Invalid worker result payload"}
            continue

        # Collect structured stage statuses and explicit per-stage errors (AI-006)
        raw_statuses = res.get("stage_statuses")
        if isinstance(raw_statuses, dict):
            for s_name, s_info in raw_statuses.items():
                if isinstance(s_info, dict):
                    stage_statuses[s_name] = dict(s_info)
                    if s_info.get("state") == "FAILED" and s_info.get("error"):
                        stage_errors[s_name] = str(s_info["error"])
        for err_key, stage_name in (
            ("plate_error", "anpr"),
            ("attributes_error", "vehicle_attributes"),
            ("make_model_error", "vehicle_make_model"),
        ):
            if res.get(err_key):
                stage_errors[stage_name] = str(res[err_key])
                stage_statuses[stage_name] = {"state": "FAILED", "error": str(res[err_key])}

        if not res.get("ok"):
            failed_crops += 1
            err_text = str(res.get("error") or "Vehicle worker stage failure")
            if not stage_errors:
                stage_errors["worker"] = err_text
                stage_statuses["worker"] = {"state": "FAILED", "error": err_text}
            continue

        succeeded_crops += 1
        plate_info = res.get("plate") if isinstance(res.get("plate"), dict) else None
        attr_info = res.get("attributes") if isinstance(res.get("attributes"), dict) else None
        mm_info = res.get("make_model") if isinstance(res.get("make_model"), dict) else None
        if mm_info and mm_info.get("abstained"):
            abstained_count += 1

        plate_bbox_full: dict[str, float] | None = None
        plate_crop_bgr: np.ndarray | None = None
        if plate_info and isinstance(plate_info.get("plate_bbox_in_crop"), dict):
            pb = plate_info["plate_bbox_in_crop"]
            px1 = max(0, min(crop.shape[1] - 1, int(pb.get("x1", 0))))
            py1 = max(0, min(crop.shape[0] - 1, int(pb.get("y1", 0))))
            px2 = max(px1 + 1, min(crop.shape[1], int(pb.get("x2", crop.shape[1]))))
            py2 = max(py1 + 1, min(crop.shape[0], int(pb.get("y2", crop.shape[0]))))
            plate_crop_bgr = crop[py1:py2, px1:px2]
            plate_bbox_full = {
                "x1": float(x1 + px1),
                "y1": float(y1 + py1),
                "x2": float(x1 + px2),
                "y2": float(y1 + py2),
            }

        raw_plate = plate_info.get("raw_ocr_text") if plate_info else None
        if raw_plate:
            plates_read += 1

        reading = FrameVehicleReading(
            local_track_key=track_key,
            frame_index=frame_index,
            frame_pts_seconds=frame_pts_seconds,
            observed_at=obs_time,
            vehicle_class=str(det.get("class_name") or det.get("label") or "vehicle").lower(),
            vehicle_bbox={"x1": float(x1), "y1": float(y1), "x2": float(x2), "y2": float(y2)},
            vehicle_sharpness=float(res.get("vehicle_sharpness") or compute_crop_sharpness(crop)),
            plate_raw_text=raw_plate,
            plate_confidence=plate_info.get("plate_confidence") if plate_info else None,
            plate_detector_confidence=plate_info.get("detector_confidence") if plate_info else None,
            plate_bbox=plate_bbox_full,
            plate_sharpness=float(plate_info.get("plate_sharpness") or 0.0) if plate_info else 0.0,
            plate_detector_model=plate_info.get("detector_model") if plate_info else None,
            plate_ocr_model=plate_info.get("ocr_model") if plate_info else None,
            vehicle_color=attr_info.get("vehicle_color") if attr_info else None,
            vehicle_color_confidence=attr_info.get("vehicle_color_confidence") if attr_info else None,
            vehicle_type=attr_info.get("vehicle_type") if attr_info else None,
            vehicle_type_confidence=attr_info.get("vehicle_type_confidence") if attr_info else None,
            vehicle_attributes_model=attr_info.get("model") if attr_info else None,
            vehicle_make=mm_info.get("vehicle_make") if mm_info else None,
            vehicle_make_confidence=mm_info.get("vehicle_make_confidence") if mm_info else None,
            vehicle_model=mm_info.get("vehicle_model") if mm_info else None,
            vehicle_model_confidence=mm_info.get("vehicle_model_confidence") if mm_info else None,
            vehicle_dino_type=mm_info.get("vehicle_dino_type") if mm_info else None,
            vehicle_make_model_name=mm_info.get("model") if mm_info else None,
            latency_ms=res.get("latency_ms") if isinstance(res.get("latency_ms"), dict) else {},
            vehicle_crop_bgr=crop,
            plate_crop_bgr=plate_crop_bgr,
        )

        preview = accumulator.add_reading(reading)
        if raw_plate and preview.get("plate_format_valid") is False:
            invalid_plate_format_count += 1
        # Attach live consensus preview + current plate sub-box for VIMAS Pro overlay
        if preview.get("plate_text"):
            det["plate_text"] = preview["plate_text"]
            det["plate_confidence"] = preview.get("plate_confidence")
        if plate_bbox_full:
            det["plate_bbox"] = plate_bbox_full
        if preview.get("vehicle_color"):
            det["vehicle_color"] = preview["vehicle_color"]
        if preview.get("vehicle_type"):
            det["vehicle_type"] = preview["vehicle_type"]
        if preview.get("vehicle_make"):
            det["vehicle_make"] = preview["vehicle_make"]
        if preview.get("vehicle_model"):
            det["vehicle_model"] = preview["vehicle_model"]

    if failed_crops == len(vehicle_entries):
        v_state = "FAILED"
    elif stage_errors or failed_crops > 0:
        v_state = "DEGRADED"
    else:
        v_state = "ACTIVE"

    return {
        "vehicles_processed": len(vehicle_entries),
        "plates_read": plates_read,
        "degraded": bool(stage_errors or failed_crops > 0),
        "vehicle_pipeline_state": v_state,
        "stage_statuses": stage_statuses,
        "stage_errors": stage_errors,
        "abstained_count": abstained_count,
        "invalid_plate_format_count": invalid_plate_format_count,
    }
