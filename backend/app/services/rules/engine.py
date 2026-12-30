"""Deterministic, thread-safe, bounded-memory legacy rule evaluation over real detector outputs.

Hardened for VIMAS-AUD-FNC-005:
- Fails closed on missing, disabled, deleted, malformed, or cross-camera zones.
- Excludes self-matching in same-class proximity rules and avoids unordered-set class selection.
- Uses exact finite line-segment intersection (including on-segment pass-through handling) keyed
  by ``(camera_id, rule_id, track)`` so multiple line rules never clobber one another.
- Evaluates ``time_schedule`` strictly (fails closed if schedule is missing/invalid).
- Guards all rule/condition/geometry fields against malformed JSON so a bad rule never crashes
  the monitoring thread.
- Protects internal state with an ``RLock`` and bounds ``_last_trigger`` and ``_previous_centers``
  via TTL + LRU eviction (default ``max_entries=10_000``, ``state_ttl_seconds=300.0``).
"""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime, time, timezone
import logging
from math import hypot, isfinite
from threading import RLock
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

logger = logging.getLogger(__name__)

_EPS = 1e-12


@dataclass(frozen=True)
class RuleTrigger:
    rule_id: str
    rule_name: str
    camera_id: str
    object_class: str
    confidence: float
    explanation: str
    severity: str
    tracking_id: str | None = None


def _safe_float(value: Any, default: float | None = None) -> float | None:
    try:
        num = float(value)
    except (TypeError, ValueError):
        return default
    return num if isfinite(num) else default


def _parse_point(raw: Any) -> tuple[float, float] | None:
    if not isinstance(raw, (list, tuple)) or len(raw) < 2:
        return None
    x = _safe_float(raw[0])
    y = _safe_float(raw[1])
    if x is None or y is None:
        return None
    return (x, y)


def _orient(a: tuple[float, float], b: tuple[float, float], c: tuple[float, float]) -> float:
    """Signed 2D cross product (b - a) x (c - a)."""
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _on_segment(a: tuple[float, float], b: tuple[float, float], p: tuple[float, float]) -> bool:
    """Return True if point ``p`` lies on closed finite segment ``[a, b]``."""
    if abs(_orient(a, b, p)) > _EPS:
        return False
    return (
        min(a[0], b[0]) - _EPS <= p[0] <= max(a[0], b[0]) + _EPS
        and min(a[1], b[1]) - _EPS <= p[1] <= max(a[1], b[1]) + _EPS
    )


def _segments_intersect(
    p1: tuple[float, float],
    p2: tuple[float, float],
    q1: tuple[float, float],
    q2: tuple[float, float],
) -> bool:
    """Exact finite closed segment intersection test between ``[p1, p2]`` and ``[q1, q2]``."""
    o1 = _orient(p1, p2, q1)
    o2 = _orient(p1, p2, q2)
    o3 = _orient(q1, q2, p1)
    o4 = _orient(q1, q2, p2)

    if ((o1 > _EPS and o2 < -_EPS) or (o1 < -_EPS and o2 > _EPS)) and (
        (o3 > _EPS and o4 < -_EPS) or (o3 < -_EPS and o4 > _EPS)
    ):
        return True

    if abs(o1) <= _EPS and _on_segment(p1, p2, q1):
        return True
    if abs(o2) <= _EPS and _on_segment(p1, p2, q2):
        return True
    if abs(o3) <= _EPS and _on_segment(q1, q2, p1):
        return True
    if abs(o4) <= _EPS and _on_segment(q1, q2, p2):
        return True
    return False


class RuleEngine:
    """Thread-safe, bounded-memory rule evaluator over normalized detections and polygons."""

    def __init__(
        self,
        *,
        max_entries: int = 10_000,
        state_ttl_seconds: float = 300.0,
    ) -> None:
        self._lock = RLock()
        self._max_entries = max(1, int(max_entries))
        self._state_ttl_seconds = max(1.0, float(state_ttl_seconds))
        # key: (rule_id, camera_id, track) -> (last_trigger_at, cooldown_seconds)
        self._last_trigger: OrderedDict[tuple[str, str, str], tuple[datetime, int]] = OrderedDict()
        # key: (camera_id, rule_id, track) -> (last_center, last_non_collinear_center, updated_at)
        self._previous_centers: OrderedDict[
            tuple[str, str, str],
            tuple[tuple[float, float], tuple[float, float] | None, datetime],
        ] = OrderedDict()

    @staticmethod
    def centroid(box: dict[str, Any]) -> tuple[float, float]:
        if not isinstance(box, dict):
            raise ValueError("Bounding box must be a dict")
        coords = [_safe_float(box.get(k)) for k in ("x1", "y1", "x2", "y2")]
        if any(c is None for c in coords):
            raise ValueError("Bounding box coordinates must be finite numbers")
        x1, y1, x2, y2 = coords  # type: ignore[misc]
        return ((x1 + x2) / 2.0, (y1 + y2) / 2.0)

    @staticmethod
    def contains(
        point: tuple[float, float],
        polygon: list[list[float]] | list[tuple[float, float]],
    ) -> bool:
        if not isinstance(polygon, (list, tuple)) or len(polygon) < 3:
            return False
        pts: list[tuple[float, float]] = []
        for vertex in polygon:
            parsed = _parse_point(vertex)
            if parsed is None:
                return False
            pts.append(parsed)
        x, y = point
        inside = False
        j = len(pts) - 1
        for i in range(len(pts)):
            xi, yi = pts[i]
            xj, yj = pts[j]
            if ((yi > y) != (yj > y)) and x < (xj - xi) * (y - yi) / (yj - yi + 1e-15) + xi:
                inside = not inside
            j = i
        return inside

    @staticmethod
    def schedule_active(schedule: dict | None, at: datetime) -> bool:
        if not schedule:
            return True
        if not isinstance(schedule, dict):
            return False
        tz_name = schedule.get("timezone", "UTC")
        if not isinstance(tz_name, str) or not tz_name.strip():
            return False
        try:
            local = at.astimezone(ZoneInfo(tz_name.strip()))
        except (ZoneInfoNotFoundError, ValueError, KeyError):
            return False
        days = schedule.get("days")
        if days is not None:
            if not isinstance(days, (list, tuple, set)):
                return False
            if local.weekday() not in days:
                return False
        start = schedule.get("start_time")
        end = schedule.get("end_time")
        if not start or not end:
            return True
        if not isinstance(start, str) or not isinstance(end, str):
            return False
        try:
            current = local.time().replace(tzinfo=None)
            begins = time.fromisoformat(start)
            finishes = time.fromisoformat(end)
        except ValueError:
            return False
        return (
            begins <= current <= finishes
            if begins <= finishes
            else (current >= begins or current <= finishes)
        )

    def _evict_stale_locked(self, clock_s: float) -> None:
        """Bound memory of both state caches via TTL expiration and LRU cap."""
        ttl = self._state_ttl_seconds
        # Evict expired previous-center entries from oldest side
        while self._previous_centers:
            _, (_, _, ts) = next(iter(self._previous_centers.items()))
            if (clock_s - ts) > ttl or len(self._previous_centers) > self._max_entries:
                self._previous_centers.popitem(last=False)
            else:
                break

        # Evict expired cooldown entries from oldest side
        while self._last_trigger:
            _, (ts, cd) = next(iter(self._last_trigger.items()))
            effective_ttl = max(ttl, float(cd))
            if (clock_s - ts) > effective_ttl or len(self._last_trigger) > self._max_entries:
                self._last_trigger.popitem(last=False)
            else:
                break

    def _put_previous_center_locked(
        self,
        key: tuple[str, str, str],
        center: tuple[float, float],
        non_collinear_anchor: tuple[float, float] | None,
        clock_s: float,
    ) -> None:
        self._previous_centers[key] = (center, non_collinear_anchor, clock_s)
        self._previous_centers.move_to_end(key)
        while len(self._previous_centers) > self._max_entries:
            self._previous_centers.popitem(last=False)

    def _put_last_trigger_locked(
        self,
        key: tuple[str, str, str],
        clock_s: float,
        cooldown: int,
    ) -> None:
        self._last_trigger[key] = (clock_s, cooldown)
        self._last_trigger.move_to_end(key)
        while len(self._last_trigger) > self._max_entries:
            self._last_trigger.popitem(last=False)

    def state_counts(self) -> dict[str, int]:
        """Return current bounded in-memory entry counts for diagnostics & tests."""
        with self._lock:
            return {
                "last_trigger_entries": len(self._last_trigger),
                "previous_center_entries": len(self._previous_centers),
            }

    def evaluate(
        self,
        camera_id: str,
        detections: list[dict],
        rules: list[dict],
        zones: list[dict],
        at: datetime | None = None,
        monotonic_s: float | None = None,
    ) -> list[RuleTrigger]:
        now = at or datetime.now(timezone.utc)
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        clock_s = float(monotonic_s) if monotonic_s is not None else now.timestamp()
        cam_id_str = str(camera_id)
        output: list[RuleTrigger] = []

        # Only enabled zones belonging to THIS camera (or explicitly camera-agnostic test zones)
        zone_by_id: dict[Any, dict] = {}
        for z in zones or []:
            if not isinstance(z, dict):
                continue
            if not z.get("enabled", True):
                continue
            z_cam = z.get("camera_id")
            if z_cam is not None and str(z_cam) != cam_id_str:
                continue
            zid = z.get("id")
            if zid is not None:
                zone_by_id[str(zid)] = z

        # Pre-validate detections safely so malformed boxes never crash the monitoring loop
        valid_detections: list[tuple[dict, tuple[float, float], float, str]] = []
        for det in detections or []:
            if not isinstance(det, dict):
                continue
            conf = _safe_float(det.get("confidence", 0.0))
            if conf is None:
                continue
            try:
                center = self.centroid(det.get("bbox"))  # type: ignore[arg-type]
            except ValueError:
                continue
            cls_name = str(det.get("class_name", "")).strip().lower()
            valid_detections.append((det, center, conf, cls_name))

        with self._lock:
            self._evict_stale_locked(clock_s)

            for rule in rules or []:
                if not isinstance(rule, dict):
                    continue
                if not rule.get("enabled", True):
                    continue

                rule_id_str = str(rule.get("id", ""))
                cameras = rule.get("camera_ids") or []
                if isinstance(cameras, (list, tuple, set)) and cameras:
                    if cam_id_str not in {str(c) for c in cameras}:
                        continue

                rule_type = str(rule.get("rule_type") or "").strip().lower()
                schedule = rule.get("schedule")
                if rule_type == "time_schedule":
                    if not isinstance(schedule, dict) or not schedule:
                        logger.warning(
                            "Skipping time_schedule rule %s: missing or invalid schedule (fail-closed)",
                            rule_id_str,
                        )
                        continue
                if not self.schedule_active(schedule, now):
                    continue

                conditions = rule.get("conditions")
                if conditions is None:
                    conditions = {}
                elif not isinstance(conditions, dict):
                    logger.warning(
                        "Skipping rule %s: malformed conditions payload (%s)",
                        rule_id_str,
                        type(conditions).__name__,
                    )
                    continue

                raw_targets = rule.get("target_classes") or []
                target_classes_list = (
                    [str(x).strip().lower() for x in raw_targets if str(x).strip()]
                    if isinstance(raw_targets, (list, tuple))
                    else []
                )
                target_classes = set(target_classes_list)

                min_conf = _safe_float(conditions.get("min_confidence", 0.0))
                if min_conf is None:
                    logger.warning("Skipping rule %s: invalid min_confidence", rule_id_str)
                    continue

                # Resolve zone & fail closed whenever a zone is required or explicitly referenced
                raw_zone_id = rule.get("zone_id")
                zone: dict | None = None
                if raw_zone_id is not None and str(raw_zone_id).strip():
                    zone = zone_by_id.get(str(raw_zone_id))
                    if zone is None:
                        logger.warning(
                            "Rule %s (%s) references missing, disabled, or cross-camera zone %s on camera %s; failing closed",
                            rule_id_str,
                            rule_type,
                            raw_zone_id,
                            cam_id_str,
                        )
                        continue
                elif rule_type == "restricted_zone":
                    logger.warning(
                        "Restricted-zone rule %s has no zone_id configured; failing closed",
                        rule_id_str,
                    )
                    continue

                if zone is not None:
                    poly = zone.get("polygon")
                    if not isinstance(poly, (list, tuple)) or len(poly) < 3:
                        logger.warning(
                            "Rule %s references zone %s with invalid polygon; failing closed",
                            rule_id_str,
                            raw_zone_id,
                        )
                        continue

                relevant = [
                    (det, center, conf, cls_name)
                    for (det, center, conf, cls_name) in valid_detections
                    if conf >= min_conf
                    and (rule_type == "proximity" or not target_classes or cls_name in target_classes)
                ]

                matches: list[tuple[dict, tuple[float, float], float, str | None]] = []
                if rule_type == "proximity":
                    class_a = str(
                        conditions.get("class_a")
                        or (target_classes_list[0] if target_classes_list else "")
                    ).strip().lower()
                    class_b = str(conditions.get("class_b") or "").strip().lower()
                    threshold = _safe_float(conditions.get("distance_threshold", 0.05))
                    if not class_a or not class_b or threshold is None or threshold < 0.0:
                        continue
                    same_class = class_a == class_b
                    for idx_a, (det_a, center_a, conf_a, cls_a) in enumerate(relevant):
                        if cls_a != class_a:
                            continue
                        for idx_b, (_, center_b, _, cls_b) in enumerate(relevant):
                            if idx_b == idx_a:
                                continue  # Never self-match
                            if same_class and idx_b < idx_a:
                                continue  # Emit once per distinct unordered same-class pair
                            if cls_b != class_b:
                                continue
                            if hypot(center_a[0] - center_b[0], center_a[1] - center_b[1]) <= threshold:
                                matches.append(
                                    (
                                        det_a,
                                        center_a,
                                        conf_a,
                                        f"{class_a} and {class_b} detected within configured normalized distance {threshold:g}",
                                    )
                                )
                                break
                else:
                    matches = [(det, center, conf, None) for (det, center, conf, _) in relevant]

                # Validate line once for line_crossing rules
                line_pts: tuple[tuple[float, float], tuple[float, float]] | None = None
                if rule_type == "line_crossing":
                    raw_line = conditions.get("line")
                    if isinstance(raw_line, (list, tuple)) and len(raw_line) == 2:
                        pa = _parse_point(raw_line[0])
                        pb = _parse_point(raw_line[1])
                        if pa is not None and pb is not None and hypot(pb[0] - pa[0], pb[1] - pa[1]) > _EPS:
                            line_pts = (pa, pb)
                    if line_pts is None:
                        logger.warning(
                            "Skipping line_crossing rule %s: missing or degenerate line segment",
                            rule_id_str,
                        )
                        continue

                try:
                    cooldown = max(0, int(rule.get("cooldown_seconds", 60)))
                except (TypeError, ValueError):
                    cooldown = 60

                for det, center, conf, pair_explanation in matches:
                    track = str(det.get("tracking_id") or "untracked")
                    applies = False
                    explanation = pair_explanation or f"{det.get('class_name', 'object')} detected"

                    if rule_type == "restricted_zone":
                        assert zone is not None
                        applies = self.contains(center, zone.get("polygon", []))
                        explanation = f"{explanation} in zone '{zone.get('name', 'unnamed')}'"
                    elif rule_type in {"object_presence", "proximity", "time_schedule"}:
                        if zone is not None:
                            applies = self.contains(center, zone.get("polygon", []))
                            explanation = f"{explanation} in zone '{zone.get('name', 'unnamed')}'"
                        else:
                            applies = True
                        if rule_type == "time_schedule":
                            explanation = f"{explanation} during scheduled window"
                    elif rule_type == "line_crossing":
                        if track == "untracked" or line_pts is None:
                            applies = False
                        else:
                            a, b = line_pts
                            prev_key = (cam_id_str, rule_id_str, track)
                            prev_entry = self._previous_centers.get(prev_key)
                            side_now = _orient(a, b, center)

                            if prev_entry is None:
                                applies = False
                                anchor = center if abs(side_now) > _EPS else None
                                self._put_previous_center_locked(prev_key, center, anchor, clock_s)
                            else:
                                old_center, old_anchor, _ = prev_entry
                                ref_point = old_anchor if old_anchor is not None else old_center
                                side_before = _orient(a, b, ref_point)

                                if abs(side_now) <= _EPS:
                                    # Point landed directly on the infinite line: keep previous non-collinear
                                    # anchor so the crossing fires cleanly on the next frame if it exits to the other side.
                                    applies = False
                                    self._put_previous_center_locked(prev_key, center, old_anchor, clock_s)
                                else:
                                    crossed_sides = (side_before > _EPS and side_now < -_EPS) or (
                                        side_before < -_EPS and side_now > _EPS
                                    )
                                    applies = crossed_sides and _segments_intersect(ref_point, center, a, b)
                                    self._put_previous_center_locked(prev_key, center, center, clock_s)
                            explanation = "Tracked object crossed configured line"
                    else:
                        # Unknown rule_type fails closed
                        applies = False

                    if not applies:
                        continue

                    trig_key = (rule_id_str, cam_id_str, track)
                    last_entry = self._last_trigger.get(trig_key)
                    if last_entry is not None and (clock_s - last_entry[0]) < cooldown:
                        continue
                    self._put_last_trigger_locked(trig_key, clock_s, cooldown)
                    output.append(
                        RuleTrigger(
                            rule_id=rule_id_str,
                            rule_name=str(rule.get("name") or "Monitoring rule"),
                            camera_id=cam_id_str,
                            object_class=str(det.get("class_name") or "unknown"),
                            confidence=conf,
                            explanation=explanation,
                            severity=str(rule.get("severity") or "attention"),
                            tracking_id=det.get("tracking_id"),
                        )
                    )

        return output
