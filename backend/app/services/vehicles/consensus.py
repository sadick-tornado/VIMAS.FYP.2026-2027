"""Multi-frame track consensus aggregator for Vehicle Intelligence & ANPR.

Combines per-frame FastALPR readings, OpenVINO vehicle colour/type predictions, and
experimental VehicleDINO make/model predictions across sampled frames belonging to the
same source-scoped vehicle track.

Invariants:
- Never merges tracks across cameras, jobs, or sessions.
- Never silently mutates raw OCR readings.
- Retains Top-K alternative plate readings with frame vote counts and confidences.
- Bounds stored per-frame observations per track (default max 16 sharpest frames) to
  avoid unbounded database growth.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

import cv2
import numpy as np

from .plates import PlateValidationResult, validate_and_classify_plate

MAX_STORED_OBSERVATIONS_PER_TRACK = 16
MAX_PLATE_CANDIDATES = 5


def compute_crop_sharpness(image_bgr: np.ndarray | None) -> float:
    """Estimate focus sharpness via Laplacian variance (higher = crisper crop)."""
    if image_bgr is None or image_bgr.size == 0:
        return 0.0
    try:
        gray = cv2.cvtColor(image_bgr, cv2.COLOR_BGR2GRAY) if image_bgr.ndim == 3 else image_bgr
        return float(cv2.Laplacian(gray, cv2.CV_64F).var())
    except Exception:
        return 0.0


@dataclass
class FrameVehicleReading:
    """Single-frame vehicle AI output attached to one tracked vehicle crop."""

    local_track_key: str
    frame_index: int | None
    frame_pts_seconds: float | None
    observed_at: datetime
    vehicle_class: str
    vehicle_bbox: dict[str, float]  # x1, y1, x2, y2 (pixel coords)
    vehicle_sharpness: float = 0.0
    plate_raw_text: str | None = None
    plate_confidence: float | None = None
    plate_detector_confidence: float | None = None
    plate_bbox: dict[str, float] | None = None  # full-frame pixel coords
    plate_sharpness: float = 0.0
    plate_detector_model: str | None = None
    plate_ocr_model: str | None = None
    vehicle_color: str | None = None
    vehicle_color_confidence: float | None = None
    vehicle_type: str | None = None
    vehicle_type_confidence: float | None = None
    vehicle_attributes_model: str | None = None
    vehicle_make: str | None = None
    vehicle_make_confidence: float | None = None
    vehicle_model: str | None = None
    vehicle_model_confidence: float | None = None
    vehicle_dino_type: str | None = None
    vehicle_make_model_name: str | None = None
    latency_ms: dict[str, float] = field(default_factory=dict)
    vehicle_crop_bgr: np.ndarray | None = None
    plate_crop_bgr: np.ndarray | None = None


@dataclass
class TrackConsensusResult:
    local_track_key: str
    first_seen_at: datetime
    last_seen_at: datetime
    best_frame_pts_seconds: float | None
    frames_evaluated: int
    frames_with_plate: int
    plate_validation: PlateValidationResult
    plate_confidence: float | None
    plate_detector_confidence: float | None
    plate_candidates: list[dict[str, Any]]
    plate_bbox: dict[str, float] | None
    vehicle_bbox: dict[str, float] | None
    plate_detector_model: str | None
    plate_ocr_model: str | None
    vehicle_detector_class: str | None
    vehicle_color: str | None
    vehicle_color_confidence: float | None
    vehicle_type: str | None
    vehicle_type_confidence: float | None
    vehicle_attributes_model: str | None
    vehicle_make: str | None
    vehicle_make_confidence: float | None
    vehicle_model: str | None
    vehicle_model_confidence: float | None
    vehicle_dino_type: str | None
    vehicle_make_model_name: str | None
    best_vehicle_crop_bgr: np.ndarray | None
    best_plate_crop_bgr: np.ndarray | None
    observations: list[dict[str, Any]]
    latency_summary: dict[str, float]


@dataclass
class _TrackBucket:
    local_track_key: str
    first_seen_at: datetime
    last_seen_at: datetime
    frames_evaluated: int = 0
    frames_with_plate: int = 0
    vehicle_class_votes: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    # plate_compact -> list of (raw_text, validation, conf, det_conf, sharpness, pts, plate_bbox, vehicle_bbox)
    plate_votes: dict[str, list[dict[str, Any]]] = field(default_factory=lambda: defaultdict(list))
    color_votes: dict[str, list[float]] = field(default_factory=lambda: defaultdict(list))
    type_votes: dict[str, list[float]] = field(default_factory=lambda: defaultdict(list))
    make_votes: dict[str, list[float]] = field(default_factory=lambda: defaultdict(list))
    model_votes: dict[str, list[float]] = field(default_factory=lambda: defaultdict(list))
    dino_type_votes: dict[str, list[float]] = field(default_factory=lambda: defaultdict(list))
    observations: list[dict[str, Any]] = field(default_factory=list)
    best_vehicle_score: float = -1.0
    best_vehicle_crop_bgr: np.ndarray | None = None
    best_vehicle_bbox: dict[str, float] | None = None
    best_vehicle_pts: float | None = None
    best_plate_score: float = -1.0
    best_plate_crop_bgr: np.ndarray | None = None
    best_plate_bbox: dict[str, float] | None = None
    best_plate_pts: float | None = None
    plate_detector_model: str | None = None
    plate_ocr_model: str | None = None
    vehicle_attributes_model: str | None = None
    vehicle_make_model_name: str | None = None
    latency_totals: dict[str, float] = field(default_factory=lambda: defaultdict(float))
    latency_counts: dict[str, int] = field(default_factory=lambda: defaultdict(int))


def _weighted_top_label(votes: dict[str, list[float]]) -> tuple[str | None, float | None]:
    if not votes:
        return None, None
    best_label: str | None = None
    best_score = -1.0
    best_mean = 0.0
    for label, confs in votes.items():
        if not confs:
            continue
        mean_c = sum(confs) / len(confs)
        # Reward consistent multi-frame agreement while weighting by confidence
        score = sum(confs) * (1.0 + 0.15 * min(len(confs), 10))
        if score > best_score:
            best_score = score
            best_label = label
            best_mean = mean_c
    return best_label, round(best_mean, 4) if best_label else None


class TrackVehicleConsensusAccumulator:
    """Collects per-frame vehicle AI readings per track and builds consensus summaries."""

    def __init__(self, max_observations: int = MAX_STORED_OBSERVATIONS_PER_TRACK) -> None:
        self._max_observations = max(1, int(max_observations))
        self._buckets: dict[str, _TrackBucket] = {}

    def add_reading(self, reading: FrameVehicleReading) -> dict[str, Any]:
        """Ingest one vehicle reading and return current live overlay preview for this track."""
        obs_at = reading.observed_at or datetime.now(timezone.utc)
        bucket = self._buckets.get(reading.local_track_key)
        if bucket is None:
            bucket = _TrackBucket(
                local_track_key=reading.local_track_key,
                first_seen_at=obs_at,
                last_seen_at=obs_at,
            )
            self._buckets[reading.local_track_key] = bucket
        else:
            if obs_at < bucket.first_seen_at:
                bucket.first_seen_at = obs_at
            if obs_at > bucket.last_seen_at:
                bucket.last_seen_at = obs_at

        bucket.frames_evaluated += 1
        if reading.vehicle_class:
            bucket.vehicle_class_votes[reading.vehicle_class.lower()] += 1
        if reading.plate_detector_model:
            bucket.plate_detector_model = reading.plate_detector_model
        if reading.plate_ocr_model:
            bucket.plate_ocr_model = reading.plate_ocr_model
        if reading.vehicle_attributes_model:
            bucket.vehicle_attributes_model = reading.vehicle_attributes_model
        if reading.vehicle_make_model_name:
            bucket.vehicle_make_model_name = reading.vehicle_make_model_name

        for stage_key, ms in (reading.latency_ms or {}).items():
            if isinstance(ms, (int, float)) and ms >= 0:
                bucket.latency_totals[stage_key] += float(ms)
                bucket.latency_counts[stage_key] += 1

        # Evaluate best vehicle crop (area * sharpness)
        bbox = reading.vehicle_bbox or {}
        v_area = max(0.0, float(bbox.get("x2", 0) - bbox.get("x1", 0))) * max(
            0.0, float(bbox.get("y2", 0) - bbox.get("y1", 0))
        )
        v_score = (v_area ** 0.5) * (1.0 + min(reading.vehicle_sharpness, 500.0) / 100.0)
        if reading.vehicle_crop_bgr is not None and v_score > bucket.best_vehicle_score:
            bucket.best_vehicle_score = v_score
            bucket.best_vehicle_crop_bgr = reading.vehicle_crop_bgr.copy()
            bucket.best_vehicle_bbox = dict(bbox)
            bucket.best_vehicle_pts = reading.frame_pts_seconds
        elif bucket.best_vehicle_bbox is None and bbox:
            bucket.best_vehicle_bbox = dict(bbox)
            bucket.best_vehicle_pts = reading.frame_pts_seconds

        # Plate OCR vote
        validation = validate_and_classify_plate(reading.plate_raw_text)
        if validation.plate_compact:
            bucket.frames_with_plate += 1
            conf = float(reading.plate_confidence or 0.0)
            det_conf = float(reading.plate_detector_confidence or 0.0)
            sharp = float(reading.plate_sharpness or 0.0)
            # Small bonus when plate conforms cleanly to a recognized regional format
            format_bonus = 1.12 if validation.format_valid else 1.0
            vote_weight = max(0.05, conf) * (1.0 + min(sharp, 400.0) / 400.0) * format_bonus
            bucket.plate_votes[validation.plate_compact].append(
                {
                    "raw_ocr_text": validation.raw_ocr_text,
                    "normalized_plate": validation.normalized_plate,
                    "plate_compact": validation.plate_compact,
                    "validation": validation,
                    "confidence": conf,
                    "detector_confidence": det_conf,
                    "sharpness": sharp,
                    "weight": vote_weight,
                    "pts": reading.frame_pts_seconds,
                    "plate_bbox": dict(reading.plate_bbox) if reading.plate_bbox else None,
                    "vehicle_bbox": dict(bbox) if bbox else None,
                }
            )
            p_score = conf * (1.0 + min(sharp, 400.0) / 200.0)
            if p_score > bucket.best_plate_score:
                bucket.best_plate_score = p_score
                if reading.plate_crop_bgr is not None:
                    bucket.best_plate_crop_bgr = reading.plate_crop_bgr.copy()
                if reading.plate_bbox:
                    bucket.best_plate_bbox = dict(reading.plate_bbox)
                bucket.best_plate_pts = reading.frame_pts_seconds

        # Vehicle appearance votes
        if reading.vehicle_color:
            bucket.color_votes[reading.vehicle_color.strip().lower()].append(
                float(reading.vehicle_color_confidence or 0.5)
            )
        if reading.vehicle_type:
            bucket.type_votes[reading.vehicle_type.strip().lower()].append(
                float(reading.vehicle_type_confidence or 0.5)
            )
        if reading.vehicle_make:
            bucket.make_votes[reading.vehicle_make.strip()].append(
                float(reading.vehicle_make_confidence or 0.5)
            )
        if reading.vehicle_model:
            bucket.model_votes[reading.vehicle_model.strip()].append(
                float(reading.vehicle_model_confidence or 0.5)
            )
        if reading.vehicle_dino_type:
            bucket.dino_type_votes[reading.vehicle_dino_type.strip().lower()].append(
                float(reading.vehicle_make_confidence or 0.5)
            )

        # Keep bounded per-frame observation audit list (prioritize frames with plate reads & higher sharpness)
        obs_record = {
            "frame_index": reading.frame_index,
            "frame_pts_seconds": reading.frame_pts_seconds,
            "observed_at": obs_at,
            "raw_ocr_text": validation.raw_ocr_text,
            "normalized_plate": validation.normalized_plate,
            "plate_confidence": reading.plate_confidence,
            "plate_detector_confidence": reading.plate_detector_confidence,
            "sharpness_score": round(reading.plate_sharpness or reading.vehicle_sharpness, 2),
            "plate_bbox": dict(reading.plate_bbox) if reading.plate_bbox else None,
            "vehicle_bbox": dict(bbox) if bbox else None,
            "attributes": {
                "vehicle_color": reading.vehicle_color,
                "vehicle_color_confidence": reading.vehicle_color_confidence,
                "vehicle_type": reading.vehicle_type,
                "vehicle_type_confidence": reading.vehicle_type_confidence,
                "vehicle_make": reading.vehicle_make,
                "vehicle_make_confidence": reading.vehicle_make_confidence,
                "vehicle_model": reading.vehicle_model,
                "vehicle_model_confidence": reading.vehicle_model_confidence,
                "experimental_make_model": True,
            },
            "_rank": (
                1000.0 * float(reading.plate_confidence or 0.0)
                + (100.0 if validation.plate_compact else 0.0)
                + min(float(reading.plate_sharpness or reading.vehicle_sharpness), 200.0)
            ),
        }
        bucket.observations.append(obs_record)
        if len(bucket.observations) > self._max_observations * 2:
            bucket.observations.sort(key=lambda o: o["_rank"], reverse=True)
            bucket.observations = bucket.observations[: self._max_observations]

        # Return compact live consensus preview for immediate overlay rendering
        return self.preview_track(reading.local_track_key)

    def preview_track(self, local_track_key: str) -> dict[str, Any]:
        """Return lightweight current best consensus for live overlay rendering."""
        bucket = self._buckets.get(local_track_key)
        if bucket is None:
            return {}
        top_plate, top_conf = self._best_plate_summary(bucket)
        color, color_conf = _weighted_top_label(bucket.color_votes)
        vtype, type_conf = _weighted_top_label(bucket.type_votes)
        make, make_conf = _weighted_top_label(bucket.make_votes)
        model, model_conf = _weighted_top_label(bucket.model_votes)
        return {
            "plate_text": top_plate,
            "plate_confidence": top_conf,
            "vehicle_color": color,
            "vehicle_color_confidence": color_conf,
            "vehicle_type": vtype,
            "vehicle_type_confidence": type_conf,
            "vehicle_make": make,
            "vehicle_make_confidence": make_conf,
            "vehicle_model": model,
            "vehicle_model_confidence": model_conf,
            "frames_evaluated": bucket.frames_evaluated,
            "frames_with_plate": bucket.frames_with_plate,
        }

    @staticmethod
    def _best_plate_summary(bucket: _TrackBucket) -> tuple[str | None, float | None]:
        best_norm: str | None = None
        best_weight = -1.0
        best_conf = 0.0
        for votes in bucket.plate_votes.values():
            w = sum(v["weight"] for v in votes)
            if w > best_weight:
                best_weight = w
                best_norm = votes[0]["normalized_plate"]
                best_conf = sum(v["confidence"] for v in votes) / max(1, len(votes))
        return best_norm, round(best_conf, 4) if best_norm else None

    def finalize_track(self, local_track_key: str) -> TrackConsensusResult | None:
        bucket = self._buckets.get(local_track_key)
        if bucket is None:
            return None

        # Rank plate candidates across all frames in this track
        ranked_candidates: list[dict[str, Any]] = []
        best_validation = validate_and_classify_plate(None)
        best_plate_conf: float | None = None
        best_det_conf: float | None = None

        for compact, votes in bucket.plate_votes.items():
            total_weight = sum(v["weight"] for v in votes)
            mean_conf = sum(v["confidence"] for v in votes) / len(votes)
            max_conf = max(v["confidence"] for v in votes)
            mean_det = sum(v["detector_confidence"] for v in votes) / len(votes)
            # Representative raw OCR = highest-confidence single observation for this compact candidate
            best_obs = max(votes, key=lambda v: (v["confidence"], v["sharpness"]))
            val: PlateValidationResult = best_obs["validation"]
            ranked_candidates.append(
                {
                    "raw_ocr_text": best_obs["raw_ocr_text"],
                    "normalized_plate": val.normalized_plate,
                    "plate_compact": compact,
                    "plate_format_class": val.format_class,
                    "plate_country": val.country,
                    "plate_format_valid": val.format_valid,
                    "plate_format_warnings": list(val.warnings),
                    "frame_votes": len(votes),
                    "mean_confidence": round(mean_conf, 4),
                    "max_confidence": round(max_conf, 4),
                    "detector_confidence": round(mean_det, 4),
                    "consensus_score": round(total_weight, 4),
                    "_validation": val,
                }
            )

        ranked_candidates.sort(
            key=lambda c: (c["consensus_score"], c["frame_votes"], c["mean_confidence"]),
            reverse=True,
        )

        if ranked_candidates:
            winner = ranked_candidates[0]
            best_validation = winner["_validation"]
            best_plate_conf = winner["mean_confidence"]
            best_det_conf = winner["detector_confidence"]

        public_candidates = [
            {k: v for k, v in cand.items() if not k.startswith("_")}
            for cand in ranked_candidates[:MAX_PLATE_CANDIDATES]
        ]

        det_class: str | None = None
        if bucket.vehicle_class_votes:
            det_class = max(bucket.vehicle_class_votes.items(), key=lambda kv: kv[1])[0]

        color, color_conf = _weighted_top_label(bucket.color_votes)
        vtype, type_conf = _weighted_top_label(bucket.type_votes)
        make, make_conf = _weighted_top_label(bucket.make_votes)
        model, model_conf = _weighted_top_label(bucket.model_votes)
        dino_type, _ = _weighted_top_label(bucket.dino_type_votes)

        obs_sorted = sorted(bucket.observations, key=lambda o: o["_rank"], reverse=True)[
            : self._max_observations
        ]
        obs_sorted.sort(key=lambda o: (o["frame_pts_seconds"] or 0.0, o["frame_index"] or 0))
        clean_obs = [{k: v for k, v in o.items() if not k.startswith("_")} for o in obs_sorted]

        latency_summary = {
            k: round(bucket.latency_totals[k] / max(1, bucket.latency_counts[k]), 2)
            for k in bucket.latency_totals
        }

        return TrackConsensusResult(
            local_track_key=bucket.local_track_key,
            first_seen_at=bucket.first_seen_at,
            last_seen_at=bucket.last_seen_at,
            best_frame_pts_seconds=bucket.best_plate_pts
            if bucket.best_plate_pts is not None
            else bucket.best_vehicle_pts,
            frames_evaluated=bucket.frames_evaluated,
            frames_with_plate=bucket.frames_with_plate,
            plate_validation=best_validation,
            plate_confidence=best_plate_conf,
            plate_detector_confidence=best_det_conf,
            plate_candidates=public_candidates,
            plate_bbox=bucket.best_plate_bbox,
            vehicle_bbox=bucket.best_vehicle_bbox,
            plate_detector_model=bucket.plate_detector_model,
            plate_ocr_model=bucket.plate_ocr_model,
            vehicle_detector_class=det_class,
            vehicle_color=color,
            vehicle_color_confidence=color_conf,
            vehicle_type=vtype,
            vehicle_type_confidence=type_conf,
            vehicle_attributes_model=bucket.vehicle_attributes_model,
            vehicle_make=make,
            vehicle_make_confidence=make_conf,
            vehicle_model=model,
            vehicle_model_confidence=model_conf,
            vehicle_dino_type=dino_type,
            vehicle_make_model_name=bucket.vehicle_make_model_name,
            best_vehicle_crop_bgr=bucket.best_vehicle_crop_bgr,
            best_plate_crop_bgr=bucket.best_plate_crop_bgr,
            observations=clean_obs,
            latency_summary=latency_summary,
        )

    def finalize_all(self) -> list[TrackConsensusResult]:
        results: list[TrackConsensusResult] = []
        for key in list(self._buckets.keys()):
            res = self.finalize_track(key)
            if res is not None:
                results.append(res)
        return results

    def pop_stale_tracks(self, *, now: datetime, idle_seconds: float = 10.0) -> list[TrackConsensusResult]:
        """Pop and finalize live-monitoring tracks that haven't been observed for ``idle_seconds``."""
        stale_keys = [
            key
            for key, bucket in self._buckets.items()
            if (now - bucket.last_seen_at).total_seconds() >= idle_seconds
        ]
        out: list[TrackConsensusResult] = []
        for key in stale_keys:
            res = self.finalize_track(key)
            self._buckets.pop(key, None)
            if res is not None:
                out.append(res)
        return out
