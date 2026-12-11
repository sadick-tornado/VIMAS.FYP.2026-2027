"""Phase 5F-compatible temporal event aggregation for VIMAS Video Analysis.

All AI-generated temporal events carry ``status="MODEL_PROPOSED"`` and are strictly
separated from ``HUMAN_VERIFIED`` review annotations.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np


MODEL_PROPOSED_STATUS = "MODEL_PROPOSED"
HUMAN_VERIFIED_STATUS = "HUMAN_VERIFIED"


@dataclass(frozen=True)
class TemporalRuleConfig:
    """Phase 5F-aligned temporal grouping parameters scaled dynamically to ``sample_fps``."""

    sample_fps: float = 2.0
    min_consecutive_detections: int = 2
    max_gap_seconds: float = 2.0
    max_gap_frames: int = 2
    event_clearing_frames: int = 2
    event_separation_seconds: float = 1.0
    min_event_duration_seconds: float = 0.0

    @classmethod
    def for_sampling_rate(cls, sample_fps: float | None, native_fps: float = 25.0) -> "TemporalRuleConfig":
        eff_fps = float(sample_fps) if (sample_fps is not None and sample_fps > 0.0) else max(1.0, float(native_fps))
        # At higher sampling rates (>= 5 FPS), allow proportional frame gap for ~2.0s temporal continuity
        gap_frames = max(1, int(round(eff_fps * 1.0)))
        clearing_frames = max(2, int(round(eff_fps * 1.0)))
        min_consec = 2 if eff_fps <= 5.0 else max(2, int(round(eff_fps * 0.2)))
        return cls(
            sample_fps=round(eff_fps, 4),
            min_consecutive_detections=min_consec,
            max_gap_seconds=2.0,
            max_gap_frames=gap_frames,
            event_clearing_frames=clearing_frames,
            event_separation_seconds=1.0,
            min_event_duration_seconds=0.0,
        )


def _group_class_events(
    analysed_frames: list[dict[str, Any]],
    *,
    class_name: str,
    job_id: str,
    cfg: TemporalRuleConfig,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Return ``(confirmed_events, uncertain_singletons)`` for one class, all marked ``MODEL_PROPOSED``."""
    raw_episodes: list[dict[str, Any]] = []
    uncertain_spikes: list[dict[str, Any]] = []

    cand_samples: list[tuple[int, int, float, float]] = []  # (sample_idx, source_frame, ts, max_conf)
    consec_streak = 0
    cand_empty_streak = 0
    active: dict[str, Any] | None = None

    target = class_name.strip().lower()

    for s_idx, frame in enumerate(analysed_frames):
        src_frame = int(frame.get("source_frame_index", frame.get("frame", s_idx)))
        t_s = float(frame.get("source_timestamp", frame.get("timestamp_seconds", 0.0)))
        cls_dets = [
            d
            for d in (frame.get("detections") or [])
            if str(d.get("class_name", "")).strip().lower() == target
        ]
        has_pos = len(cls_dets) > 0
        max_conf = max(float(d.get("confidence", 0.0)) for d in cls_dets) if has_pos else 0.0

        if active is None:
            if has_pos:
                consec_streak += 1
                cand_empty_streak = 0
                cand_samples.append((s_idx, src_frame, t_s, max_conf))
            else:
                cand_empty_streak += 1
                consec_streak = 0
                last_cand_t = cand_samples[-1][2] if cand_samples else t_s
                if cand_samples and (
                    cand_empty_streak > cfg.max_gap_frames
                    or (t_s - last_cand_t) > (cfg.max_gap_seconds + 1e-9)
                ):
                    # Unconfirmed isolated spike -> record as uncertain interval for human inspection
                    uncertain_spikes.append(
                        {
                            "event_id": f"{job_id[:8]}__uncertain__{target}__{len(uncertain_spikes) + 1:03d}",
                            "class_name": target,
                            "start_seconds": round(cand_samples[0][2], 4),
                            "end_seconds": round(cand_samples[-1][2], 4),
                            "start_frame": cand_samples[0][1],
                            "end_frame": cand_samples[-1][1],
                            "detection_count": len(cand_samples),
                            "max_confidence": round(max(c[3] for c in cand_samples), 4),
                            "status": MODEL_PROPOSED_STATUS,
                            "reason": "isolated_unconfirmed_detection",
                        }
                    )
                    cand_samples.clear()

            if has_pos and consec_streak >= cfg.min_consecutive_detections:
                first_s_idx, first_frame, first_t, _ = cand_samples[0]
                active = {
                    "class_name": target,
                    "start_seconds": round(first_t, 4),
                    "trigger_time_s": round(t_s, 4),
                    "end_seconds": round(t_s, 4),
                    "cleared_at_s": None,
                    "start_frame": first_frame,
                    "end_frame": src_frame,
                    "positive_sample_indices": [c[0] for c in cand_samples],
                    "positive_frames": [c[1] for c in cand_samples],
                    "positive_timestamps_s": [round(c[2], 4) for c in cand_samples],
                    "confidences": [c[3] for c in cand_samples],
                    "total_samples_in_episode": (s_idx - first_s_idx) + 1,
                    "gap_frames_count": ((s_idx - first_s_idx) + 1) - len(cand_samples),
                    "empty_streak": 0,
                    "active_at_clip_end": False,
                }
                cand_samples.clear()
                consec_streak = 0
                cand_empty_streak = 0
        else:
            active["total_samples_in_episode"] += 1
            if has_pos:
                active["end_seconds"] = round(t_s, 4)
                active["end_frame"] = src_frame
                active["empty_streak"] = 0
                active["positive_sample_indices"].append(s_idx)
                active["positive_frames"].append(src_frame)
                active["positive_timestamps_s"].append(round(t_s, 4))
                active["confidences"].append(max_conf)
            else:
                active["empty_streak"] += 1
                active["gap_frames_count"] += 1
                gap_elapsed = t_s - float(active["end_seconds"])
                if (
                    active["empty_streak"] >= cfg.event_clearing_frames
                    and gap_elapsed > (cfg.max_gap_seconds + 1e-9)
                ):
                    active["cleared_at_s"] = round(t_s, 4)
                    raw_episodes.append(active)
                    active = None

    if cand_samples:
        uncertain_spikes.append(
            {
                "event_id": f"{job_id[:8]}__uncertain__{target}__{len(uncertain_spikes) + 1:03d}",
                "class_name": target,
                "start_seconds": round(cand_samples[0][2], 4),
                "end_seconds": round(cand_samples[-1][2], 4),
                "start_frame": cand_samples[0][1],
                "end_frame": cand_samples[-1][1],
                "detection_count": len(cand_samples),
                "max_confidence": round(max(c[3] for c in cand_samples), 4),
                "status": MODEL_PROPOSED_STATUS,
                "reason": "isolated_unconfirmed_detection",
            }
        )

    if active is not None:
        active["active_at_clip_end"] = True
        raw_episodes.append(active)

    merged: list[dict[str, Any]] = []
    for ep in raw_episodes:
        if (
            merged
            and cfg.event_separation_seconds > 0.0
            and (float(ep["start_seconds"]) - float(merged[-1]["end_seconds"]))
            <= (cfg.event_separation_seconds + 1e-9)
        ):
            prev = merged[-1]
            prev["end_seconds"] = ep["end_seconds"]
            prev["end_frame"] = ep["end_frame"]
            prev["cleared_at_s"] = ep["cleared_at_s"]
            prev["active_at_clip_end"] = ep["active_at_clip_end"]
            prev["positive_sample_indices"].extend(ep["positive_sample_indices"])
            prev["positive_frames"].extend(ep["positive_frames"])
            prev["positive_timestamps_s"].extend(ep["positive_timestamps_s"])
            prev["confidences"].extend(ep["confidences"])
            prev["total_samples_in_episode"] += ep["total_samples_in_episode"]
            prev["gap_frames_count"] += ep["gap_frames_count"]
        else:
            merged.append(ep)

    events: list[dict[str, Any]] = []
    for idx, ep in enumerate(merged, start=1):
        dur = max(0.0, float(ep["end_seconds"]) - float(ep["start_seconds"]))
        if dur + 1e-9 < cfg.min_event_duration_seconds:
            continue
        n_pos = len(ep["confidences"])
        n_tot = max(1, int(ep["total_samples_in_episode"]))
        events.append(
            {
                "event_id": f"{job_id[:8]}__{target}__{idx:03d}",
                "class_name": target,
                "start_seconds": round(float(ep["start_seconds"]), 4),
                "end_seconds": round(float(ep["end_seconds"]), 4),
                "trigger_time_s": round(float(ep["trigger_time_s"]), 4),
                "cleared_at_s": ep["cleared_at_s"],
                "duration_seconds": round(dur, 4),
                "start_frame": int(ep["start_frame"]),
                "end_frame": int(ep["end_frame"]),
                "detection_count": n_pos,
                "gap_frames_count": int(ep["gap_frames_count"]),
                "persistence_ratio": round(n_pos / n_tot, 4),
                "max_confidence": round(float(max(ep["confidences"])), 4),
                "mean_confidence": round(float(np.mean(ep["confidences"])), 4),
                "active_at_clip_end": bool(ep["active_at_clip_end"]),
                "status": MODEL_PROPOSED_STATUS,
                "provenance": "model_prediction",
            }
        )

    return events, uncertain_spikes


def _compute_combined_fire_smoke_events(
    fire_events: list[dict[str, Any]],
    smoke_events: list[dict[str, Any]],
    *,
    job_id: str,
) -> list[dict[str, Any]]:
    """Compute overlapping time intervals where both proposed fire and smoke events co-occur."""
    combined: list[dict[str, Any]] = []
    idx = 1
    for fe in fire_events:
        for se in smoke_events:
            ov_start = max(float(fe["start_seconds"]), float(se["start_seconds"]))
            ov_end = min(float(fe["end_seconds"]), float(se["end_seconds"]))
            if ov_end >= ov_start:
                combined.append(
                    {
                        "event_id": f"{job_id[:8]}__combined__{idx:03d}",
                        "class_name": "fire_and_smoke",
                        "start_seconds": round(ov_start, 4),
                        "end_seconds": round(ov_end, 4),
                        "duration_seconds": round(max(0.0, ov_end - ov_start), 4),
                        "fire_event_id": fe["event_id"],
                        "smoke_event_id": se["event_id"],
                        "max_confidence": round(
                            max(float(fe["max_confidence"]), float(se["max_confidence"])), 4
                        ),
                        "status": MODEL_PROPOSED_STATUS,
                        "provenance": "model_prediction",
                    }
                )
                idx += 1
    return combined


def _compute_negative_periods(
    analysed_frames: list[dict[str, Any]],
    *,
    min_period_seconds: float = 1.0,
) -> list[dict[str, Any]]:
    """Identify contiguous analysed intervals with zero model detections."""
    periods: list[dict[str, Any]] = []
    cur_start: float | None = None
    cur_end: float | None = None
    cur_count = 0

    for frame in analysed_frames:
        t_s = float(frame.get("source_timestamp", frame.get("timestamp_seconds", 0.0)))
        has_any = bool(frame.get("detections"))
        if not has_any:
            if cur_start is None:
                cur_start = t_s
            cur_end = t_s
            cur_count += 1
        else:
            if cur_start is not None and cur_end is not None:
                dur = cur_end - cur_start
                if dur >= min_period_seconds or (cur_count >= 2 and dur >= 0.0):
                    periods.append(
                        {
                            "start_seconds": round(cur_start, 4),
                            "end_seconds": round(cur_end, 4),
                            "duration_seconds": round(max(0.0, dur), 4),
                            "analysed_frames": cur_count,
                        }
                    )
            cur_start = None
            cur_end = None
            cur_count = 0

    if cur_start is not None and cur_end is not None:
        dur = cur_end - cur_start
        if dur >= min_period_seconds or (cur_count >= 2 and dur >= 0.0):
            periods.append(
                {
                    "start_seconds": round(cur_start, 4),
                    "end_seconds": round(cur_end, 4),
                    "duration_seconds": round(max(0.0, dur), 4),
                    "analysed_frames": cur_count,
                }
            )
    return periods


def summarize_temporal_events(
    analysed_frames: list[dict[str, Any]],
    *,
    job_id: str,
    model_role: str,
    sampling_fps: float | None,
    native_fps: float = 25.0,
) -> dict[str, Any]:
    """Build complete ``MODEL_PROPOSED`` temporal event summary for a video analysis job."""
    cfg = TemporalRuleConfig.for_sampling_rate(sampling_fps, native_fps=native_fps)

    fire_events: list[dict[str, Any]] = []
    smoke_events: list[dict[str, Any]] = []
    combined_events: list[dict[str, Any]] = []
    general_events: list[dict[str, Any]] = []
    uncertain_intervals: list[dict[str, Any]] = []

    observed_classes: sorted_classes_type = sorted(
        {
            str(d.get("class_name", "")).strip().lower()
            for frame in analysed_frames
            for d in (frame.get("detections") or [])
            if str(d.get("class_name", "")).strip()
        }
    )

    if model_role == "fire_smoke" or any(c in {"fire", "smoke"} for c in observed_classes):
        fire_events, fire_unc = _group_class_events(
            analysed_frames, class_name="fire", job_id=job_id, cfg=cfg
        )
        smoke_events, smoke_unc = _group_class_events(
            analysed_frames, class_name="smoke", job_id=job_id, cfg=cfg
        )
        combined_events = _compute_combined_fire_smoke_events(
            fire_events, smoke_events, job_id=job_id
        )
        uncertain_intervals.extend(fire_unc)
        uncertain_intervals.extend(smoke_unc)

    for cname in observed_classes:
        if cname in {"fire", "smoke"}:
            continue
        cls_events, cls_unc = _group_class_events(
            analysed_frames, class_name=cname, job_id=job_id, cfg=cfg
        )
        general_events.extend(cls_events)
        uncertain_intervals.extend(cls_unc)

    uncertain_intervals.sort(key=lambda item: float(item["start_seconds"]))
    negative_periods = _compute_negative_periods(analysed_frames)

    if fire_events and smoke_events:
        proposed_classification = "both"
    elif fire_events:
        proposed_classification = "fire_only"
    elif smoke_events:
        proposed_classification = "smoke_only"
    elif uncertain_intervals:
        proposed_classification = "uncertain"
    else:
        proposed_classification = "negative"

    return {
        "status": MODEL_PROPOSED_STATUS,
        "temporal_config": {
            "sample_fps": cfg.sample_fps,
            "min_consecutive_detections": cfg.min_consecutive_detections,
            "max_gap_seconds": cfg.max_gap_seconds,
            "max_gap_frames": cfg.max_gap_frames,
            "event_clearing_frames": cfg.event_clearing_frames,
            "event_separation_seconds": cfg.event_separation_seconds,
        },
        "proposed_video_classification": proposed_classification,
        "fire_events": fire_events,
        "smoke_events": smoke_events,
        "combined_events": combined_events,
        "general_events": general_events,
        "uncertain_intervals": uncertain_intervals,
        "negative_periods": negative_periods,
    }


sorted_classes_type = list[str]
