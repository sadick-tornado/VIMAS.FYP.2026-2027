"""F08 — Deterministic, gap-aware, image-relative trajectory & lifecycle analytics.

Core invariants:
- Coordinates are strictly normalized camera-image space: x in [0, 1] left->right, y in [0, 1] top->bottom.
- Never reports metres, km/h, or real-world compass bearings (no camera calibration).
- Uses authoritative F02 ``source_timestamp_s`` and ``timestamp_quality``; never replaces valid PTS
  with ``frame_index / fps``.
- Splits trajectory into discrete continuous segments across gaps (``dt > gap_threshold_s``),
  non-monotonic timestamps, or uncertain timestamp quality — never draws a continuous line across gaps.
- Downsamples long tracks deterministically while always preserving segment endpoints and gap boundaries.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any, Sequence

from app.services.observations.timestamps import TimestampQuality, is_timestamp_uncertain
from app.services.tracks.schemas import (
    DEFAULT_GAP_THRESHOLD_S,
    DEFAULT_TRAJECTORY_POINTS,
    F08_ALGORITHM_VERSION,
    MAX_TRAJECTORY_POINTS,
)

STATIONARY_NORM_EPS = 0.015


def resolve_aspect_ratio(frame_width: int | None, frame_height: int | None) -> tuple[float, bool]:
    """Resolve isotropic horizontal scale factor (W / H) from known positive frame dimensions."""
    if (
        frame_width is not None
        and frame_height is not None
        and int(frame_width) > 0
        and int(frame_height) > 0
    ):
        return float(frame_width) / float(frame_height), True
    return 1.0, False


@dataclass(frozen=True, slots=True)
class ObservationPoint:
    sequence_index: int
    detection_id: str
    source_frame_index: int | None
    source_pts: int | None
    source_timestamp_s: float | None
    observed_at_iso: str | None
    timestamp_quality: str
    centroid_x: float
    centroid_y: float
    bbox_x1: float
    bbox_y1: float
    bbox_x2: float
    bbox_y2: float
    confidence: float
    class_name: str | None = None
    model_snapshot_id: str | None = None


def classify_image_direction(dx: float, dy: float, *, aspect_ratio: float = 1.0) -> str:
    """Classify net image-space displacement in aspect-corrected isotropic coordinates."""
    ax = dx * aspect_ratio
    ay = dy
    dist = math.hypot(ax, ay)
    if dist < STATIONARY_NORM_EPS:
        return "stationary_in_image"

    angle_deg = math.degrees(math.atan2(ay, ax))  # +x right, +y down
    # 8-sector compass in image coordinates (explicitly image-relative)
    if -22.5 <= angle_deg < 22.5:
        return "left_to_right"
    if 22.5 <= angle_deg < 67.5:
        return "top_left_to_bottom_right"
    if 67.5 <= angle_deg < 112.5:
        return "top_to_bottom"
    if 112.5 <= angle_deg < 157.5:
        return "top_right_to_bottom_left"
    if angle_deg >= 157.5 or angle_deg < -157.5:
        return "right_to_left"
    if -157.5 <= angle_deg < -112.5:
        return "bottom_right_to_top_left"
    if -112.5 <= angle_deg < -67.5:
        return "bottom_to_top"
    return "bottom_left_to_top_right"


def _downsample_segment(points: list[ObservationPoint], budget: int) -> list[ObservationPoint]:
    """Deterministically downsample a continuous segment while preserving start and end points."""
    n = len(points)
    if n <= budget or budget < 2:
        return points[: max(1, budget)] if n > budget else list(points)
    if budget == 2:
        return [points[0], points[-1]]

    # Evenly spaced interior indices preserving exact endpoints
    indices = {0, n - 1}
    step = (n - 1) / float(budget - 1)
    for k in range(1, budget - 1):
        indices.add(int(round(k * step)))
    return [points[i] for i in sorted(indices)]


def _point_to_dict(pt: ObservationPoint) -> dict[str, Any]:
    return {
        "sequence_index": pt.sequence_index,
        "detection_id": pt.detection_id,
        "source_frame_index": pt.source_frame_index,
        "source_pts": pt.source_pts,
        "source_timestamp_s": round(pt.source_timestamp_s, 6) if pt.source_timestamp_s is not None else None,
        "observed_at": pt.observed_at_iso,
        "timestamp_quality": pt.timestamp_quality,
        "centroid": {"x": round(pt.centroid_x, 6), "y": round(pt.centroid_y, 6)},
        "bbox": {
            "x1": round(pt.bbox_x1, 6),
            "y1": round(pt.bbox_y1, 6),
            "x2": round(pt.bbox_x2, 6),
            "y2": round(pt.bbox_y2, 6),
        },
        "confidence": round(pt.confidence, 6),
    }


def analyze_track_observations(
    points: Sequence[ObservationPoint],
    *,
    gap_threshold_s: float = DEFAULT_GAP_THRESHOLD_S,
    max_points: int = DEFAULT_TRAJECTORY_POINTS,
    total_persisted_observations: int | None = None,
    frame_width: int | None = None,
    frame_height: int | None = None,
    final_observation: ObservationPoint | None = None,
) -> dict[str, Any]:
    """Compute lifecycle quality, continuity/gap diagnostics, and aspect-corrected image-relative trajectory."""
    clamped_budget = max(10, min(MAX_TRAJECTORY_POINTS, int(max_points)))
    gap_thresh = max(0.1, float(gap_threshold_s))
    aspect_ratio, aspect_corrected = resolve_aspect_ratio(frame_width, frame_height)
    ordered = sorted(
        points,
        key=lambda p: (
            p.sequence_index,
            p.source_timestamp_s if p.source_timestamp_s is not None else 1e18,
        ),
    )

    loaded_count = len(ordered)
    persisted_count = total_persisted_observations if total_persisted_observations is not None else loaded_count
    truncated_at_load = persisted_count > loaded_count
    end_point = (
        final_observation
        if (truncated_at_load and final_observation is not None and ordered and final_observation.sequence_index > ordered[-1].sequence_index)
        else (ordered[-1] if ordered else None)
    )

    # Timestamp quality & class consistency census
    tsq_counts: dict[str, int] = {}
    class_counts: dict[str, int] = {}
    snapshot_ids: set[str] = set()
    confs: list[float] = []
    valid_ts_values: list[float] = []

    for pt in ordered:
        q = pt.timestamp_quality or TimestampQuality.UNKNOWN.value
        tsq_counts[q] = tsq_counts.get(q, 0) + 1
        if pt.class_name:
            cname = pt.class_name.strip().lower()
            class_counts[cname] = class_counts.get(cname, 0) + 1
        if pt.model_snapshot_id:
            snapshot_ids.add(pt.model_snapshot_id)
        if math.isfinite(pt.confidence):
            confs.append(float(pt.confidence))
        if pt.source_timestamp_s is not None and math.isfinite(pt.source_timestamp_s):
            valid_ts_values.append(float(pt.source_timestamp_s))

    uncertain_obs_count = sum(cnt for q, cnt in tsq_counts.items() if is_timestamp_uncertain(q))
    has_uncertain_timestamps = uncertain_obs_count > 0 or (loaded_count > 0 and len(valid_ts_values) < loaded_count)

    # Split observations into continuous segments & record discontinuities
    raw_segments: list[list[ObservationPoint]] = []
    discontinuities: list[dict[str, Any]] = []
    non_monotonic_count = 0
    positive_dts: list[float] = []

    cur_seg: list[ObservationPoint] = []
    for pt in ordered:
        if not cur_seg:
            cur_seg = [pt]
            continue
        prev = cur_seg[-1]
        prev_uncertain = is_timestamp_uncertain(prev.timestamp_quality) or prev.source_timestamp_s is None
        cur_uncertain = is_timestamp_uncertain(pt.timestamp_quality) or pt.source_timestamp_s is None

        reason: str | None = None
        dt_val: float | None = None
        if prev_uncertain or cur_uncertain:
            reason = "uncertain_or_missing_timestamp"
        else:
            dt_val = round(float(pt.source_timestamp_s) - float(prev.source_timestamp_s), 6)  # type: ignore[arg-type]
            if dt_val < -1e-6:
                reason = "non_monotonic_timestamp"
                non_monotonic_count += 1
            elif dt_val > gap_thresh:
                reason = "time_gap_exceeded"
                positive_dts.append(dt_val)
            else:
                if dt_val >= 0.0:
                    positive_dts.append(dt_val)

        if reason is not None:
            raw_segments.append(cur_seg)
            discontinuities.append(
                {
                    "from_sequence_index": prev.sequence_index,
                    "to_sequence_index": pt.sequence_index,
                    "from_timestamp_s": round(prev.source_timestamp_s, 6) if prev.source_timestamp_s is not None else None,
                    "to_timestamp_s": round(pt.source_timestamp_s, 6) if pt.source_timestamp_s is not None else None,
                    "gap_seconds": dt_val,
                    "reason": reason,
                }
            )
            cur_seg = [pt]
        else:
            cur_seg.append(pt)

    if cur_seg:
        raw_segments.append(cur_seg)

    gap_count = sum(1 for d in discontinuities if d["reason"] == "time_gap_exceeded")
    max_gap_s = max(positive_dts) if positive_dts else None
    median_interval_s: float | None = None
    if positive_dts:
        s_dts = sorted(positive_dts)
        mid = len(s_dts) // 2
        median_interval_s = round(
            s_dts[mid] if len(s_dts) % 2 == 1 else 0.5 * (s_dts[mid - 1] + s_dts[mid]),
            6,
        )

    # Authoritative duration semantics: ONLY report duration when >= 2 observations have
    # authoritative timestamps, monotonic ordering, and no uncertain timestamp rows.
    first_ts = ordered[0].source_timestamp_s if ordered else None
    last_ts = end_point.source_timestamp_s if end_point else None
    if truncated_at_load and end_point is not None:
        if is_timestamp_uncertain(end_point.timestamp_quality) or end_point.source_timestamp_s is None:
            has_uncertain_timestamps = True
    duration_s: float | None = None
    continuous_observed_duration_s: float | None = None
    if loaded_count < 2:
        duration_status = "single_or_no_observation"
    elif has_uncertain_timestamps:
        duration_status = "uncertain_timestamps"
    elif non_monotonic_count > 0:
        duration_status = "non_monotonic_timestamps"
    elif first_ts is not None and last_ts is not None and last_ts >= first_ts:
        duration_s = round(float(last_ts - first_ts), 6)
        # Sum of within-segment continuous spans (excludes gap intervals)
        seg_span_sum = 0.0
        for seg in raw_segments:
            if len(seg) >= 2 and seg[0].source_timestamp_s is not None and seg[-1].source_timestamp_s is not None:
                seg_span_sum += max(0.0, float(seg[-1].source_timestamp_s) - float(seg[0].source_timestamp_s))
        continuous_observed_duration_s = round(seg_span_sum, 6)
        if truncated_at_load:
            duration_status = "truncated_observation_window"
        else:
            duration_status = "authoritative_with_gaps" if gap_count > 0 else "authoritative"
    else:
        duration_status = "missing_timestamps"

    # Compute segment-level image-relative metrics & allocate downsampling budget
    total_path_length_norm = 0.0
    segment_payloads: list[dict[str, Any]] = []

    # Allocate downsampling point budget proportionally across segments (minimum 2 for multi-pt segments)
    seg_budgets: list[int] = []
    if loaded_count <= clamped_budget:
        seg_budgets = [len(seg) for seg in raw_segments]
    else:
        n_segs = len(raw_segments)
        # Ensure we never exceed clamped_budget even when there are many tiny segments
        if n_segs >= clamped_budget:
            seg_budgets = [1 if i < clamped_budget else 0 for i in range(n_segs)]
        else:
            remaining = clamped_budget
            for seg in raw_segments:
                base = min(len(seg), 2 if len(seg) >= 2 else 1)
                seg_budgets.append(base)
                remaining -= base
            # If base minimums exceeded budget, trim back to 1
            while remaining < 0:
                trimmed = False
                for idx in range(len(seg_budgets)):
                    if seg_budgets[idx] > 1 and remaining < 0:
                        seg_budgets[idx] -= 1
                        remaining += 1
                        trimmed = True
                if not trimmed:
                    break
            extra_capacity = [max(0, len(raw_segments[i]) - seg_budgets[i]) for i in range(n_segs)]
            total_cap = sum(extra_capacity)
            if remaining > 0 and total_cap > 0:
                for i in range(n_segs):
                    share = int(round(remaining * (extra_capacity[i] / total_cap)))
                    add = min(extra_capacity[i], share)
                    seg_budgets[i] += add
                # Adjust rounding delta
                diff = clamped_budget - sum(seg_budgets)
                for i in range(n_segs):
                    if diff == 0:
                        break
                    if diff > 0 and seg_budgets[i] < len(raw_segments[i]):
                        seg_budgets[i] += 1
                        diff -= 1
                    elif diff < 0 and seg_budgets[i] > 1:
                        seg_budgets[i] -= 1
                        diff += 1

    returned_point_count = 0
    for seg_idx, seg in enumerate(raw_segments):
        seg_path = 0.0
        for j in range(1, len(seg)):
            seg_path += math.hypot(
                (seg[j].centroid_x - seg[j - 1].centroid_x) * aspect_ratio,
                seg[j].centroid_y - seg[j - 1].centroid_y,
            )
        total_path_length_norm += seg_path

        seg_dx = seg[-1].centroid_x - seg[0].centroid_x
        seg_dy = seg[-1].centroid_y - seg[0].centroid_y
        seg_disp = math.hypot(seg_dx * aspect_ratio, seg_dy)
        seg_heading_deg = (
            round(math.degrees(math.atan2(seg_dy, seg_dx * aspect_ratio)), 2)
            if seg_disp >= STATIONARY_NORM_EPS
            else None
        )
        seg_uncertain = any(
            is_timestamp_uncertain(p.timestamp_quality) or p.source_timestamp_s is None for p in seg
        )

        budget = seg_budgets[seg_idx] if seg_idx < len(seg_budgets) else 0
        sampled = _downsample_segment(seg, budget) if budget > 0 else []
        returned_point_count += len(sampled)

        segment_payloads.append(
            {
                "segment_index": seg_idx,
                "observation_count": len(seg),
                "returned_point_count": len(sampled),
                "start_sequence_index": seg[0].sequence_index,
                "end_sequence_index": seg[-1].sequence_index,
                "start_timestamp_s": round(seg[0].source_timestamp_s, 6) if seg[0].source_timestamp_s is not None else None,
                "end_timestamp_s": round(seg[-1].source_timestamp_s, 6) if seg[-1].source_timestamp_s is not None else None,
                "timestamp_uncertain": seg_uncertain,
                "net_dx_norm": round(seg_dx, 6),
                "net_dy_norm": round(seg_dy, 6),
                "net_displacement_norm": round(seg_disp, 6),
                "path_length_norm": round(seg_path, 6),
                "heading_deg": seg_heading_deg,
                "image_direction": classify_image_direction(seg_dx, seg_dy, aspect_ratio=aspect_ratio),
                "points": [_point_to_dict(p) for p in sampled],
            }
        )

    net_dx = (end_point.centroid_x - ordered[0].centroid_x) if (loaded_count >= 2 and end_point is not None) else 0.0
    net_dy = (end_point.centroid_y - ordered[0].centroid_y) if (loaded_count >= 2 and end_point is not None) else 0.0
    net_disp = math.hypot(net_dx * aspect_ratio, net_dy) if (loaded_count >= 2 and end_point is not None) else 0.0
    overall_heading_deg = (
        round(math.degrees(math.atan2(net_dy, net_dx * aspect_ratio)), 2)
        if (loaded_count >= 2 and net_disp >= STATIONARY_NORM_EPS)
        else None
    )

    # Continuity classification
    if loaded_count == 0:
        continuity_status = "no_observations"
    elif loaded_count == 1:
        continuity_status = "single_observation"
    elif has_uncertain_timestamps or non_monotonic_count > 0:
        continuity_status = "uncertain_timeline"
    elif gap_count > 0:
        continuity_status = "fragmented_with_gaps"
    else:
        continuity_status = "continuous"

    was_downsampled = (returned_point_count < loaded_count) or truncated_at_load

    return {
        "algorithm_version": F08_ALGORITHM_VERSION,
        "lifecycle": {
            "first_timestamp_s": round(first_ts, 6) if first_ts is not None else None,
            "last_timestamp_s": round(last_ts, 6) if last_ts is not None else None,
            "first_frame_index": ordered[0].source_frame_index if ordered else None,
            "last_frame_index": end_point.source_frame_index if end_point else None,
            "first_observed_at": ordered[0].observed_at_iso if ordered else None,
            "last_observed_at": end_point.observed_at_iso if end_point else None,
            "last_observed_note": "Last observed timestamp only; never represents a confirmed exit from the scene.",
            "termination_reason": "not_recorded_by_tracker",
            "duration_s": duration_s,
            "continuous_observed_duration_s": continuous_observed_duration_s,
            "duration_status": duration_status,
            "persisted_observation_count": persisted_count,
            "analyzed_observation_count": loaded_count,
            "truncated_at_load": truncated_at_load,
            "timestamp_quality_breakdown": tsq_counts,
            "has_uncertain_timestamps": has_uncertain_timestamps,
            "uncertain_observation_count": uncertain_obs_count,
            "continuity_status": continuity_status,
            "gap_threshold_s": gap_thresh,
            "gap_count": gap_count,
            "discontinuity_count": len(discontinuities),
            "segment_count": len(raw_segments),
            "max_interval_s": round(max_gap_s, 6) if max_gap_s is not None else None,
            "median_interval_s": median_interval_s,
            "confidence_stats": {
                "semantics": "Per-observation model detection confidence in [0, 1]; not a calibrated identity probability.",
                "min": round(min(confs), 6) if confs else None,
                "mean": round(sum(confs) / len(confs), 6) if confs else None,
                "max": round(max(confs), 6) if confs else None,
            },
            "class_consistency": {
                "is_consistent": len(class_counts) <= 1,
                "observed_classes": class_counts,
                "distinct_model_snapshots": sorted(snapshot_ids),
            },
        },
        "trajectory": {
            "coordinate_space": "normalized_image_xy",
            "distance_metric_space": "aspect_corrected_image_xy" if aspect_corrected else "unscaled_normalized_xy",
            "aspect_ratio_corrected": aspect_corrected,
            "aspect_ratio": round(aspect_ratio, 6),
            "frame_width": int(frame_width) if (frame_width and int(frame_width) > 0) else None,
            "frame_height": int(frame_height) if (frame_height and int(frame_height) > 0) else None,
            "coordinate_notice": (
                "Plotted centroids are normalized [0..1] x [0..1] (origin top-left); displacement, path length, "
                "and headings are aspect-ratio corrected using (x * W/H, y) for isotropic pixel geometry. "
                "Not metres, not km/h, not compass bearing."
                if aspect_corrected
                else "Normalized camera-image coordinates [0..1] x [0..1] (origin top-left; frame dimensions unavailable for aspect correction). Not metres, not km/h, not compass bearing."
            ),
            "gap_handling_notice": "Segments are broken at time gaps, non-monotonic timestamps, or uncertain timestamps; segments must NOT be joined across discontinuities.",
            "original_observation_count": persisted_count,
            "returned_point_count": returned_point_count,
            "max_points_budget": clamped_budget,
            "was_downsampled": was_downsampled,
            "net_dx_norm": round(net_dx, 6),
            "net_dy_norm": round(net_dy, 6),
            "net_displacement_norm": round(net_disp, 6),
            "total_continuous_path_length_norm": round(total_path_length_norm, 6),
            "overall_heading_deg": overall_heading_deg,
            "overall_image_direction": classify_image_direction(net_dx, net_dy, aspect_ratio=aspect_ratio) if loaded_count >= 2 else "insufficient_observations",
            "segments": segment_payloads,
            "discontinuities": discontinuities,
        },
    }
