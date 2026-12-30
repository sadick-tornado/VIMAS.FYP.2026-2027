"""F08 — Bounded same-camera / same-source aspect-corrected image-space proximity & co-occurrence.

Core invariants:
- Strictly single-source / single-track_scope: NEVER compares tracks across different cameras or sources.
- Uses isotropic aspect-ratio scaling (x * W/H, y) whenever frame dimensions are known so 16:9 / 9:16
  horizontal and vertical distances have zero aspect distortion.
- Strictly O(|A| + |B|) symmetric two-pointer synchronous sweep-line matching (eliminating O(M^2)
  worst-case CPU exhaustion, track-order dependence, and non-monotonic hit midpoints) with an
  explicit wall-clock timeout guard.
- Separates tracks lacking observations from tracks abstained due to uncertain timestamps.
- Strictly normalized image-space distance: NEVER claims physical distance (metres), contact,
  collision, or aggression.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
import time
from typing import Any, Sequence

from app.services.observations.timestamps import is_timestamp_uncertain
from app.services.tracks.schemas import (
    DEFAULT_GAP_THRESHOLD_S,
    F08_ALGORITHM_VERSION,
    MAX_PROXIMITY_OBS_PER_TRACK,
    MAX_PROXIMITY_PAIRS,
    PROXIMITY_REQUEST_TIMEOUT_S,
)
from app.services.tracks.trajectory import resolve_aspect_ratio


@dataclass(frozen=True, slots=True)
class TrackProximitySample:
    track_id: str
    tracker_track_id: str
    track_scope: str
    source_id: str
    class_name: str
    model_role: str
    points: tuple[tuple[float, float, float, str], ...]  # (timestamp_s, cx, cy, timestamp_quality)
    frame_width: int | None = None
    frame_height: int | None = None


def _match_track_pair(
    a: TrackProximitySample,
    b: TrackProximitySample,
    *,
    distance_threshold_norm: float,
    time_tolerance_s: float,
    min_cooccurrence_observations: int,
    gap_threshold_s: float,
    aspect_ratio: float = 1.0,
    _already_clean: bool = False,
) -> dict[str, Any] | None:
    """Symmetric O(|A| + |B|) two-pointer sweep finding simultaneous aspect-corrected co-occurrence intervals."""
    if _already_clean:
        pts_a = a.points
        pts_b = b.points
    else:
        pts_a = tuple(
            sorted(
                (p for p in a.points if not is_timestamp_uncertain(p[3]) and math.isfinite(p[0])),
                key=lambda x: x[0],
            )
        )
        pts_b = tuple(
            sorted(
                (p for p in b.points if not is_timestamp_uncertain(p[3]) and math.isfinite(p[0])),
                key=lambda x: x[0],
            )
        )
    if not pts_a or not pts_b:
        return None

    # Quick temporal overlap reject
    if pts_a[-1][0] + time_tolerance_s < pts_b[0][0] or pts_b[-1][0] + time_tolerance_s < pts_a[0][0]:
        return None

    hits: list[tuple[float, float]] = []  # (midpoint_t, aspect_corrected_distance)
    i = 0
    j = 0
    na = len(pts_a)
    nb = len(pts_b)
    thresh_sq = distance_threshold_norm * distance_threshold_norm
    tol = time_tolerance_s
    ar = aspect_ratio

    while i < na and j < nb:
        pa = pts_a[i]
        pb = pts_b[j]
        ta = pa[0]
        tb = pb[0]
        if ta < tb - tol:
            i += 1
            continue
        if tb < ta - tol:
            j += 1
            continue

        # Mutually closest synchronous observation pair within time_tolerance_s (strictly symmetric & O(M))
        diff = abs(ta - tb)
        while True:
            if i + 1 < na:
                na_t = pts_a[i + 1][0]
                nd = abs(na_t - tb)
                if nd < diff:
                    i += 1
                    ta = na_t
                    diff = nd
                    continue
            if j + 1 < nb:
                nb_t = pts_b[j + 1][0]
                nd = abs(nb_t - ta)
                if nd < diff:
                    j += 1
                    tb = nb_t
                    diff = nd
                    continue
            break

        pa = pts_a[i]
        pb = pts_b[j]
        dx = (pa[1] - pb[1]) * ar
        dy = pa[2] - pb[2]
        d2 = dx * dx + dy * dy
        if d2 <= thresh_sq:
            hits.append((0.5 * (ta + tb), math.sqrt(d2)))

        i += 1
        j += 1

    if len(hits) < min_cooccurrence_observations:
        return None

    # Because both pointers advance monotonically, hit midpoints are monotonically non-decreasing.
    intervals: list[dict[str, Any]] = []
    cur_start = hits[0][0]
    cur_end = hits[0][0]
    cur_dists = [hits[0][1]]

    for t_val, d_val in hits[1:]:
        if (t_val - cur_end) > gap_threshold_s:
            intervals.append(
                {
                    "start_timestamp_s": round(cur_start, 6),
                    "end_timestamp_s": round(cur_end, 6),
                    "duration_s": round(max(0.0, cur_end - cur_start), 6),
                    "matched_observations": len(cur_dists),
                    "min_distance_norm": round(min(cur_dists), 6),
                    "mean_distance_norm": round(sum(cur_dists) / len(cur_dists), 6),
                }
            )
            cur_start = t_val
            cur_end = t_val
            cur_dists = [d_val]
        else:
            cur_end = max(cur_end, t_val)
            cur_dists.append(d_val)

    intervals.append(
        {
            "start_timestamp_s": round(cur_start, 6),
            "end_timestamp_s": round(cur_end, 6),
            "duration_s": round(max(0.0, cur_end - cur_start), 6),
            "matched_observations": len(cur_dists),
            "min_distance_norm": round(min(cur_dists), 6),
            "mean_distance_norm": round(sum(cur_dists) / len(cur_dists), 6),
        }
    )

    all_dists = [d for _, d in hits]
    return {
        "track_a_id": a.track_id,
        "track_a_local_id": a.tracker_track_id,
        "track_a_class": a.class_name,
        "track_a_model_role": a.model_role,
        "track_b_id": b.track_id,
        "track_b_local_id": b.tracker_track_id,
        "track_b_class": b.class_name,
        "track_b_model_role": b.model_role,
        "track_scope": a.track_scope,
        "source_id": a.source_id,
        "matched_observation_count": len(hits),
        "min_distance_norm": round(min(all_dists), 6),
        "mean_distance_norm": round(sum(all_dists) / len(all_dists), 6),
        "first_cooccurrence_s": round(hits[0][0], 6),
        "last_cooccurrence_s": round(hits[-1][0], 6),
        "interval_count": len(intervals),
        "intervals": intervals,
        "metric_kind": "image_space_proximity",
        "disclaimer": (
            "Simultaneous aspect-corrected image-plane proximity within one camera/source only. "
            "Without camera calibration or depth estimation, 2D closeness ignores perspective scale "
            "and MUST NOT be interpreted as physical distance in metres, contact, collision, or aggression."
        ),
    }


def compute_same_source_proximity(
    tracks: Sequence[TrackProximitySample],
    *,
    distance_threshold_norm: float = 0.15,
    time_tolerance_s: float = 0.50,
    min_cooccurrence_observations: int = 2,
    gap_threshold_s: float = DEFAULT_GAP_THRESHOLD_S,
    max_pairs: int = MAX_PROXIMITY_PAIRS,
    frame_width: int | None = None,
    frame_height: int | None = None,
    timeout_seconds: float = PROXIMITY_REQUEST_TIMEOUT_S,
) -> dict[str, Any]:
    """Compute bounded same-source aspect-corrected image-space proximity pairs with timeout & abstention accounting."""
    t_start = time.monotonic()
    deadline = t_start + max(0.05, float(timeout_seconds))
    pair_cap = max(1, min(MAX_PROXIMITY_PAIRS, int(max_pairs)))

    # Resolve top-level default frame dimensions from explicit args or first sample carrying them
    eff_fw = frame_width
    eff_fh = frame_height
    if not (eff_fw and eff_fh):
        for tr in tracks:
            if tr.frame_width and tr.frame_height and tr.frame_width > 0 and tr.frame_height > 0:
                eff_fw = tr.frame_width
                eff_fh = tr.frame_height
                break
    default_aspect, default_aspect_corrected = resolve_aspect_ratio(eff_fw, eff_fh)

    skipped_uncertain_tracks = 0
    tracks_without_observations = 0
    eligible: list[TrackProximitySample] = []
    # Pre-computed per-track spatial/temporal AABB (min_t, max_t, min_x, max_x, min_y, max_y, aspect_ratio)
    track_bounds: list[tuple[float, float, float, float, float, float, float]] = []

    for tr in tracks:
        bounded_pts = tr.points[:MAX_PROXIMITY_OBS_PER_TRACK]
        if not bounded_pts:
            tracks_without_observations += 1
            continue
        valid_pts = [
            p for p in bounded_pts if not is_timestamp_uncertain(p[3]) and math.isfinite(p[0])
        ]
        if not valid_pts:
            skipped_uncertain_tracks += 1
            continue
        sorted_pts = tuple(sorted(valid_pts, key=lambda x: x[0]))
        fw = tr.frame_width or eff_fw
        fh = tr.frame_height or eff_fh
        ar, _ = resolve_aspect_ratio(fw, fh)
        xs = [p[1] for p in sorted_pts]
        ys = [p[2] for p in sorted_pts]
        eligible.append(
            TrackProximitySample(
                track_id=tr.track_id,
                tracker_track_id=tr.tracker_track_id,
                track_scope=tr.track_scope,
                source_id=tr.source_id,
                class_name=tr.class_name,
                model_role=tr.model_role,
                points=sorted_pts,
                frame_width=fw,
                frame_height=fh,
            )
        )
        track_bounds.append((sorted_pts[0][0], sorted_pts[-1][0], min(xs), max(xs), min(ys), max(ys), ar))

    pairs_evaluated = 0
    cross_source_skipped = 0
    matches: list[dict[str, Any]] = []
    truncated = False
    timed_out = False

    n = len(eligible)
    for i in range(n):
        if truncated or timed_out:
            break
        ta = eligible[i]
        a_t0, a_t1, a_x0, a_x1, a_y0, a_y1, a_ar = track_bounds[i]
        for j in range(i + 1, n):
            if time.monotonic() > deadline:
                timed_out = True
                truncated = True
                break
            tb = eligible[j]
            # Strict invariant: NEVER compare across different sources or scopes
            if ta.source_id != tb.source_id or ta.track_scope != tb.track_scope:
                cross_source_skipped += 1
                continue
            pairs_evaluated += 1
            b_t0, b_t1, b_x0, b_x1, b_y0, b_y1, b_ar = track_bounds[j]
            # O(1) exact temporal & spatial AABB pruning (never drops any valid pair!)
            if a_t1 + time_tolerance_s < b_t0 or b_t1 + time_tolerance_s < a_t0:
                continue
            pair_aspect = a_ar if ta.frame_width else b_ar
            if (a_x1 - b_x0) * pair_aspect < -distance_threshold_norm or (b_x1 - a_x0) * pair_aspect < -distance_threshold_norm:
                continue
            if (a_y1 - b_y0) < -distance_threshold_norm or (b_y1 - a_y0) < -distance_threshold_norm:
                continue
            res = _match_track_pair(
                ta,
                tb,
                distance_threshold_norm=distance_threshold_norm,
                time_tolerance_s=time_tolerance_s,
                min_cooccurrence_observations=min_cooccurrence_observations,
                gap_threshold_s=gap_threshold_s,
                aspect_ratio=pair_aspect,
                _already_clean=True,
            )
            if res is not None:
                matches.append(res)
                if len(matches) >= pair_cap:
                    truncated = True
                    break

    matches.sort(key=lambda m: (m["min_distance_norm"], -m["matched_observation_count"]))
    elapsed_ms = round((time.monotonic() - t_start) * 1000.0, 2)
    return {
        "algorithm_version": F08_ALGORITHM_VERSION,
        "metric_kind": "image_space_proximity",
        "coordinate_space": "normalized_image_xy",
        "distance_metric_space": "aspect_corrected_image_xy" if default_aspect_corrected else "unscaled_normalized_xy",
        "aspect_ratio_corrected": default_aspect_corrected,
        "aspect_ratio": round(default_aspect, 6),
        "frame_width": int(eff_fw) if (eff_fw and int(eff_fw) > 0) else None,
        "frame_height": int(eff_fh) if (eff_fh and int(eff_fh) > 0) else None,
        "parameters": {
            "distance_threshold_norm": distance_threshold_norm,
            "time_tolerance_s": time_tolerance_s,
            "min_cooccurrence_observations": min_cooccurrence_observations,
            "gap_threshold_s": gap_threshold_s,
            "max_obs_per_track": MAX_PROXIMITY_OBS_PER_TRACK,
            "max_pairs": pair_cap,
            "timeout_seconds": round(float(timeout_seconds), 2),
        },
        "tracks_considered": len(tracks),
        "tracks_eligible_authoritative_ts": len(eligible),
        "tracks_abstained_uncertain_ts": skipped_uncertain_tracks,
        "tracks_without_observations": tracks_without_observations,
        "pairs_evaluated": pairs_evaluated,
        "cross_source_pairs_skipped": cross_source_skipped,
        "matched_pair_count": len(matches),
        "truncated": truncated,
        "timed_out": timed_out,
        "elapsed_ms": elapsed_ms,
        "disclaimer": (
            "Image-space proximity measures aspect-corrected 2D bounding-box centroid co-occurrence "
            "within a single camera/source only. Without camera calibration, 2D overlap/closeness "
            "can occur at different depths and MUST NOT be interpreted as physical contact, "
            "collision, aggression, or metric distance."
        ),
        "pairs": matches,
    }
