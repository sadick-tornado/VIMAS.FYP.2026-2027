"""Class-aware spatial-temporal multi-object video tracker and inter-sample visual interpolator.

Solves two core video-analytics tracking challenges without fabricating stored JSON data:
  1. **Spatial-Temporal Track Association & Box Stabilization**:
     - Consolidates heavily nested duplicate sub-boxes within diffuse hazard plumes (``fire`` / ``smoke``).
     - Associates detections across consecutive inferenced frames using combined IoU + center-distance
       + area-ratio matching, assigning persistent track IDs (``T1``, ``T2``, ...).
     - Smooths bounding-box jitter via Exponential Moving Average (EMA) and supports brief 1-sample
       coasting for multi-hit confirmed tracks so transient confidence dips do not break continuity.
  2. **Smooth Inter-Sample Visual Continuity**:
     - Between two consecutive inferenced samples ``t_A`` and ``t_B``, smoothly interpolates confirmed
       active tracks across intermediate video frames ``t_A < t < t_B`` so continuous smoke, fire, or
       moving objects never strobe/blink on and off during 25–30 FPS playback.
     - Keeps stored ``job.results`` strictly limited to actual inferenced frames.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import math
from typing import Any


DIFFUSE_CLASSES = frozenset({"fire", "smoke"})


def _box_iou_and_containment(a: list[float], b: list[float]) -> tuple[float, float]:
    ix1 = max(a[0], b[0])
    iy1 = max(a[1], b[1])
    ix2 = min(a[2], b[2])
    iy2 = min(a[3], b[3])
    iw = max(0.0, ix2 - ix1)
    ih = max(0.0, iy2 - iy1)
    inter = iw * ih
    if inter <= 0.0:
        return 0.0, 0.0
    area_a = max(1e-6, (a[2] - a[0]) * (a[3] - a[1]))
    area_b = max(1e-6, (b[2] - b[0]) * (b[3] - b[1]))
    union = area_a + area_b - inter
    iou = inter / max(1e-6, union)
    containment = inter / max(1e-6, min(area_a, area_b))
    return iou, containment


def consolidate_diffuse_detections(
    detections: list[dict[str, Any]],
    *,
    frame_width: int,
    frame_height: int,
) -> list[dict[str, Any]]:
    """Merge heavily nested same-class sub-boxes on diffuse ``fire`` / ``smoke`` regions."""
    if len(detections) <= 1:
        return list(detections)

    def _px_box(det: dict[str, Any]) -> list[float]:
        px = det.get("bbox_xyxy")
        if isinstance(px, (list, tuple)) and len(px) == 4:
            return [float(px[0]), float(px[1]), float(px[2]), float(px[3])]
        b = det.get("bbox") or {}
        return [
            float(b.get("x1", 0.0)) * frame_width,
            float(b.get("y1", 0.0)) * frame_height,
            float(b.get("x2", 0.0)) * frame_width,
            float(b.get("y2", 0.0)) * frame_height,
        ]

    # Sort descending by confidence so primary detections anchor clusters
    ordered = sorted(detections, key=lambda d: float(d.get("confidence", 0.0)), reverse=True)
    kept: list[dict[str, Any]] = []
    kept_boxes: list[list[float]] = []

    for det in ordered:
        cname = str(det.get("class_name") or "").strip().lower()
        box = _px_box(det)
        if cname not in DIFFUSE_CLASSES:
            kept.append(dict(det))
            kept_boxes.append(box)
            continue

        merged_into_existing = False
        for idx, existing in enumerate(kept):
            if str(existing.get("class_name") or "").strip().lower() != cname:
                continue
            eb = kept_boxes[idx]
            iou, containment = _box_iou_and_containment(eb, box)
            if iou >= 0.45 or containment >= 0.76:
                # Expand envelope smoothly weighted toward higher-confidence anchor
                w_exist = float(existing.get("confidence", 0.5))
                w_new = float(det.get("confidence", 0.25)) * 0.35
                tot_w = max(1e-6, w_exist + w_new)
                nx1 = min(eb[0], (eb[0] * w_exist + box[0] * w_new) / tot_w)
                ny1 = min(eb[1], (eb[1] * w_exist + box[1] * w_new) / tot_w)
                nx2 = max(eb[2], (eb[2] * w_exist + box[2] * w_new) / tot_w)
                ny2 = max(eb[3], (eb[3] * w_exist + box[3] * w_new) / tot_w)
                nx1 = max(0.0, min(float(frame_width), nx1))
                ny1 = max(0.0, min(float(frame_height), ny1))
                nx2 = max(nx1, min(float(frame_width), nx2))
                ny2 = max(ny1, min(float(frame_height), ny2))
                kept_boxes[idx] = [nx1, ny1, nx2, ny2]
                existing["bbox_xyxy"] = [round(nx1, 2), round(ny1, 2), round(nx2, 2), round(ny2, 2)]
                existing["bbox"] = {
                    "x1": round(nx1 / max(1, frame_width), 6),
                    "y1": round(ny1 / max(1, frame_height), 6),
                    "x2": round(nx2 / max(1, frame_width), 6),
                    "y2": round(ny2 / max(1, frame_height), 6),
                }
                existing["confidence"] = round(max(w_exist, float(det.get("confidence", 0.0))), 6)
                merged_into_existing = True
                break

        if not merged_into_existing:
            copy_det = dict(det)
            copy_det["bbox_xyxy"] = [round(v, 2) for v in box]
            kept.append(copy_det)
            kept_boxes.append(box)

    return kept


@dataclass
class TrackState:
    track_id: str
    class_id: int
    class_name: str
    source_model: str
    box_xyxy: list[float]
    velocity_xyxy: list[float] = field(default_factory=lambda: [0.0, 0.0, 0.0, 0.0])
    confidence: float = 0.0
    hits: int = 1
    missed_samples: int = 0
    last_seen_ts: float = 0.0
    last_updated_ts: float = 0.0


class MultiObjectVideoTracker:
    """Class-aware spatial-temporal tracker producing stable track IDs and EMA-smoothed boxes."""

    def __init__(
        self,
        *,
        ema_alpha: float = 0.62,
        min_iou: float = 0.12,
        max_center_dist_ratio: float = 0.26,
        max_coast_samples: int = 1,
        max_coast_seconds: float = 1.15,
        max_track_age_seconds: float = 2.6,
    ) -> None:
        self.ema_alpha = float(ema_alpha)
        self.min_iou = float(min_iou)
        self.max_center_dist_ratio = float(max_center_dist_ratio)
        self.max_coast_samples = int(max_coast_samples)
        self.max_coast_seconds = float(max_coast_seconds)
        self.max_track_age_seconds = float(max_track_age_seconds)

        self._next_id = 1
        self._tracks: dict[str, TrackState] = {}

    def update(
        self,
        raw_detections: list[dict[str, Any]],
        *,
        timestamp_s: float,
        frame_width: int,
        frame_height: int,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """Update tracker on one inferenced sample.

        Returns:
          - ``tracked_raw_detections``: actual detections for this inferenced frame (with ``tracking_id``),
            suitable for persisting in ``job.results`` (zero coasted/synthetic detections!).
          - ``visual_tracks``: EMA-smoothed active + 1-sample-coasted visual boxes for smooth video overlay.
        """
        diag = max(1.0, math.hypot(frame_width, frame_height))

        # Prune expired tracks
        self._tracks = {
            tid: tr
            for tid, tr in self._tracks.items()
            if (timestamp_s - tr.last_seen_ts) <= self.max_track_age_seconds
        }

        consolidated = consolidate_diffuse_detections(
            raw_detections,
            frame_width=frame_width,
            frame_height=frame_height,
        )

        # Build candidate (score, track_id, det_idx) pairs per class
        candidates: list[tuple[float, str, int]] = []
        for det_idx, det in enumerate(consolidated):
            cname = str(det.get("class_name") or "").strip().lower()
            dbox = [float(v) for v in det["bbox_xyxy"]]
            dcx = 0.5 * (dbox[0] + dbox[2])
            dcy = 0.5 * (dbox[1] + dbox[3])
            darea = max(1.0, (dbox[2] - dbox[0]) * (dbox[3] - dbox[1]))

            for tid, tr in self._tracks.items():
                if tr.class_name.lower() != cname:
                    continue
                iou, containment = _box_iou_and_containment(tr.box_xyxy, dbox)
                tcx = 0.5 * (tr.box_xyxy[0] + tr.box_xyxy[2])
                tcy = 0.5 * (tr.box_xyxy[1] + tr.box_xyxy[3])
                cdist_ratio = math.hypot(dcx - tcx, dcy - tcy) / diag
                tarea = max(1.0, (tr.box_xyxy[2] - tr.box_xyxy[0]) * (tr.box_xyxy[3] - tr.box_xyxy[1]))
                area_sim = min(darea, tarea) / max(darea, tarea)

                is_diffuse = cname in DIFFUSE_CLASSES
                dist_gate = self.max_center_dist_ratio * (1.25 if is_diffuse else 1.0)
                if iou >= self.min_iou or containment >= 0.45 or (cdist_ratio <= dist_gate and area_sim >= 0.22):
                    score = (iou * 0.55) + (containment * 0.20) + ((1.0 - min(1.0, cdist_ratio)) * 0.25)
                    candidates.append((score, tid, det_idx))

        candidates.sort(key=lambda item: item[0], reverse=True)
        matched_tracks: set[str] = set()
        matched_dets: dict[int, str] = {}
        for _, tid, det_idx in candidates:
            if tid in matched_tracks or det_idx in matched_dets:
                continue
            matched_tracks.add(tid)
            matched_dets[det_idx] = tid

        visual_tracks: list[dict[str, Any]] = []

        # Update matched & create new tracks
        for det_idx, det in enumerate(consolidated):
            dbox = [float(v) for v in det["bbox_xyxy"]]
            conf = float(det.get("confidence", 0.0))
            cid = int(det.get("class_id", 0))
            cname = str(det.get("class_name") or "object")
            src_mod = str(det.get("source_model") or "general")

            if det_idx in matched_dets:
                tid = matched_dets[det_idx]
                tr = self._tracks[tid]
                dt = max(1e-3, timestamp_s - tr.last_seen_ts)
                alpha = self.ema_alpha
                new_smoothed: list[float] = []
                new_vel: list[float] = []
                for k in range(4):
                    sm = alpha * dbox[k] + (1.0 - alpha) * tr.box_xyxy[k]
                    sm = max(0.0, min(float(frame_width if k in (0, 2) else frame_height), sm))
                    vel = (sm - tr.box_xyxy[k]) / dt
                    new_smoothed.append(sm)
                    new_vel.append(0.5 * vel + 0.5 * tr.velocity_xyxy[k])
                new_smoothed[2] = max(new_smoothed[0] + 1.0, new_smoothed[2])
                new_smoothed[3] = max(new_smoothed[1] + 1.0, new_smoothed[3])

                tr.box_xyxy = new_smoothed
                tr.velocity_xyxy = new_vel
                tr.confidence = round(0.7 * conf + 0.3 * tr.confidence, 6)
                tr.hits += 1
                tr.missed_samples = 0
                tr.last_seen_ts = timestamp_s
                tr.last_updated_ts = timestamp_s
            else:
                tid = f"T{self._next_id}"
                self._next_id += 1
                tr = TrackState(
                    track_id=tid,
                    class_id=cid,
                    class_name=cname,
                    source_model=src_mod,
                    box_xyxy=dbox,
                    confidence=conf,
                    hits=1,
                    missed_samples=0,
                    last_seen_ts=timestamp_s,
                    last_updated_ts=timestamp_s,
                )
                self._tracks[tid] = tr

            det["tracking_id"] = tid
            visual_tracks.append(self._track_to_visual_dict(tr, frame_width, frame_height, coasted=False))

        # Handle unmatched tracks: brief 1-sample coasting ONLY for multi-hit confirmed tracks
        for tid, tr in list(self._tracks.items()):
            if tid in matched_tracks:
                continue
            tr.missed_samples += 1
            elapsed = timestamp_s - tr.last_seen_ts
            if (
                tr.hits >= 2
                and tr.missed_samples <= self.max_coast_samples
                and elapsed <= self.max_coast_seconds
            ):
                dt_step = max(0.0, timestamp_s - tr.last_updated_ts)
                coasted_box = [
                    tr.box_xyxy[0] + tr.velocity_xyxy[0] * dt_step * 0.35,
                    tr.box_xyxy[1] + tr.velocity_xyxy[1] * dt_step * 0.35,
                    tr.box_xyxy[2] + tr.velocity_xyxy[2] * dt_step * 0.35,
                    tr.box_xyxy[3] + tr.velocity_xyxy[3] * dt_step * 0.35,
                ]
                coasted_box[0] = max(0.0, min(float(frame_width - 2), coasted_box[0]))
                coasted_box[1] = max(0.0, min(float(frame_height - 2), coasted_box[1]))
                coasted_box[2] = max(coasted_box[0] + 2.0, min(float(frame_width), coasted_box[2]))
                coasted_box[3] = max(coasted_box[1] + 2.0, min(float(frame_height), coasted_box[3]))
                tr.box_xyxy = coasted_box
                tr.last_updated_ts = timestamp_s
                visual_tracks.append(
                    self._track_to_visual_dict(tr, frame_width, frame_height, coasted=True)
                )

        # Attach tracking_id back onto original raw_detections via best IoU with consolidated tracks
        enriched_raw: list[dict[str, Any]] = []
        for raw_d in raw_detections:
            copy_d = dict(raw_d)
            cname = str(copy_d.get("class_name") or "").strip().lower()
            px = copy_d.get("bbox_xyxy")
            if isinstance(px, (list, tuple)) and len(px) == 4:
                rbox = [float(v) for v in px]
                best_tid: str | None = None
                best_score = -1.0
                for cdet in consolidated:
                    if str(cdet.get("class_name") or "").strip().lower() != cname:
                        continue
                    iou, cont = _box_iou_and_containment(rbox, [float(v) for v in cdet["bbox_xyxy"]])
                    sc = max(iou, cont)
                    if sc > best_score:
                        best_score = sc
                        best_tid = cdet.get("tracking_id")
                if best_tid:
                    copy_d["tracking_id"] = best_tid
            enriched_raw.append(copy_d)

        return enriched_raw, visual_tracks

    @staticmethod
    def _track_to_visual_dict(
        tr: TrackState,
        frame_width: int,
        frame_height: int,
        *,
        coasted: bool,
    ) -> dict[str, Any]:
        b = tr.box_xyxy
        return {
            "tracking_id": tr.track_id,
            "class_id": tr.class_id,
            "class_name": tr.class_name,
            "confidence": round(tr.confidence, 4),
            "source_model": tr.source_model,
            "hits": tr.hits,
            "coasted": coasted,
            "bbox_xyxy": [round(b[0], 2), round(b[1], 2), round(b[2], 2), round(b[3], 2)],
            "bbox": {
                "x1": round(b[0] / max(1, frame_width), 6),
                "y1": round(b[1] / max(1, frame_height), 6),
                "x2": round(b[2] / max(1, frame_width), 6),
                "y2": round(b[3] / max(1, frame_height), 6),
            },
        }


def interpolate_visual_tracks(
    tracks_start: list[dict[str, Any]],
    tracks_end: list[dict[str, Any]],
    *,
    t_start: float,
    t_end: float,
    t_frame: float,
    frame_width: int,
    frame_height: int,
) -> list[dict[str, Any]]:
    """Interpolate confirmed visual tracks cleanly for an intermediate frame ``t_start < t_frame < t_end``."""
    span = max(1e-6, t_end - t_start)
    u = max(0.0, min(1.0, (t_frame - t_start) / span))

    end_by_id = {str(d["tracking_id"]): d for d in tracks_end if d.get("tracking_id")}
    interpolated: list[dict[str, Any]] = []

    for s_det in tracks_start:
        tid = str(s_det.get("tracking_id") or "")
        if not tid:
            continue
        e_det = end_by_id.get(tid)
        if e_det is not None:
            sb = s_det["bbox_xyxy"]
            eb = e_det["bbox_xyxy"]
            ib = [
                round((1.0 - u) * float(sb[k]) + u * float(eb[k]), 2)
                for k in range(4)
            ]
            iconf = round(
                (1.0 - u) * float(s_det["confidence"]) + u * float(e_det["confidence"]),
                4,
            )
            interpolated.append(
                {
                    **s_det,
                    "confidence": iconf,
                    "bbox_xyxy": ib,
                    "bbox": {
                        "x1": round(ib[0] / max(1, frame_width), 6),
                        "y1": round(ib[1] / max(1, frame_height), 6),
                        "x2": round(ib[2] / max(1, frame_width), 6),
                        "y2": round(ib[3] / max(1, frame_height), 6),
                    },
                    "interpolated": True,
                }
            )
        elif int(s_det.get("hits", 1)) >= 2 and u <= 0.55:
            # Multi-hit confirmed track ending at t_end: hold smoothly across first half of interval
            interpolated.append({**s_det, "interpolated": True})

    return interpolated
