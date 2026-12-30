"""F05 pure deterministic spatial analytics engine (occupancy, entry/exit, line crossing, dwell, direction).

Zero database, FastAPI, or OpenCV dependencies — designed for exact reproducibility,
bounded memory on dual-core CPU hardware, and exhaustive unit testing.
"""

from __future__ import annotations

from collections import OrderedDict, deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import StrEnum
import math
from typing import Any, Sequence

from app.services.analytics.geometry import (
    AnchorPointPolicy,
    GeometryType,
    LineDirectionPolicy,
    Point,
    compute_image_relative_direction,
    evaluate_line_crossing,
    extract_anchor_point,
    point_in_polygon,
    signed_distance_to_line,
)
from app.services.observations.timestamps import TimestampQuality, is_timestamp_uncertain

MAX_TRACKS_PER_SOURCE = 512
MAX_ANCHOR_HISTORY = 12
MAX_COOLDOWN_ENTRIES = 10_000
MAX_UNIQUE_TRACKS_MEMORY = 4_096
COOLDOWN_TTL_SECONDS = 300.0


class AnalyticsEventType(StrEnum):
    ZONE_ENTRY = "ZONE_ENTRY"
    ZONE_EXIT = "ZONE_EXIT"
    LINE_CROSSING = "LINE_CROSSING"
    DWELL_THRESHOLD = "DWELL_THRESHOLD"
    OCCUPANCY_THRESHOLD = "OCCUPANCY_THRESHOLD"


class AnalyticsRuleType(StrEnum):
    OCCUPANCY = "occupancy"
    ENTRY = "entry"
    EXIT = "exit"
    LINE_CROSSING = "line_crossing"
    DWELL = "dwell"


class RegionEvalState(StrEnum):
    CONFIGURED_DISABLED = "configured_disabled"
    NO_OBSERVATIONS = "no_observations"
    STALE_OBSERVATIONS = "stale_observations"
    UNAVAILABLE_TIMESTAMPS = "unavailable_timestamps"
    EVALUATING = "evaluating"


@dataclass(frozen=True, slots=True)
class RegionRuleSpec:
    region_id: str
    region_name: str
    camera_inventory_id: str
    site_id: str
    area_id: str | None
    site_zone_id: str | None
    geometry_type: GeometryType
    points: tuple[Point, ...]
    config_version: int = 1
    enabled: bool = True
    enabled_rules: frozenset[str] = frozenset({"occupancy", "entry", "exit"})
    eligible_classes: frozenset[str] = frozenset()  # empty => all model classes eligible
    line_direction: LineDirectionPolicy = LineDirectionPolicy.BOTH
    dwell_threshold_seconds: float = 10.0
    occupancy_threshold: int | None = None
    min_confidence: float = 0.25
    cooldown_seconds: float = 5.0
    debounce_observations: int = 2
    max_continuity_gap_seconds: float = 5.0
    stale_timeout_seconds: float = 10.0
    line_dead_band: float = 0.005
    anchor_policy: AnchorPointPolicy = AnchorPointPolicy.BOTTOM_CENTER
    severity: str = "medium"
    side_a_label: str = "Side A"
    side_b_label: str = "Side B"


@dataclass(frozen=True, slots=True)
class SpatialObservation:
    source_key: str
    track_key: str  # must include source/session + model_role + tracker_track_id
    class_name: str
    confidence: float
    bbox_x1: float
    bbox_y1: float
    bbox_x2: float
    bbox_y2: float
    timestamp_s: float | None
    observed_at: datetime
    timestamp_quality: str = TimestampQuality.UNKNOWN.value
    frame_index: int | None = None
    pts: int | None = None
    time_base_num: int | None = None
    time_base_den: int | None = None
    object_track_id: str | None = None
    detection_id: str | None = None
    model_id: str | None = None
    model_snapshot_id: str | None = None


@dataclass(frozen=True, slots=True)
class DerivedAnalyticsEvent:
    event_type: AnalyticsEventType
    region_id: str
    region_name: str
    region_config_version: int
    camera_inventory_id: str
    site_id: str
    area_id: str | None
    site_zone_id: str | None
    source_key: str
    track_key: str | None
    object_class: str | None
    confidence: float | None
    severity: str
    title: str
    explanation: str
    occurred_at: datetime
    start_timestamp_s: float | None
    end_timestamp_s: float | None
    start_pts: int | None
    end_pts: int | None
    time_base_num: int | None
    time_base_den: int | None
    timestamp_quality: str
    timestamp_uncertain: bool
    measured_value: float | int | None
    crossing_direction: str | None
    movement_direction: dict[str, Any] | None
    supporting_track_ids: tuple[str, ...]
    supporting_detection_ids: tuple[str, ...]
    model_id: str | None
    model_snapshot_id: str | None
    idempotency_key: str


@dataclass
class _TrackRegionState:
    track_key: str
    class_name: str
    object_track_id: str | None = None
    last_detection_id: str | None = None
    last_anchor: Point | None = None
    last_non_deadband_anchor: Point | None = None
    last_non_deadband_ts_s: float | None = None
    last_non_deadband_pts: int | None = None
    last_non_deadband_det_id: str | None = None
    last_timestamp_s: float | None = None
    last_observed_at: datetime | None = None
    last_pts: int | None = None
    last_quality: str = TimestampQuality.UNKNOWN.value
    # Membership state: "UNKNOWN" | "INITIAL_INSIDE" | "INSIDE" | "OUTSIDE"
    membership: str = "UNKNOWN"
    pending_inside_streak: int = 0
    pending_outside_streak: int = 0
    dwell_start_s: float | None = None
    dwell_start_pts: int | None = None
    dwell_started_inside: bool = False
    dwell_emitted_for_episode: bool = False
    anchor_history: deque[Point] = field(default_factory=lambda: deque(maxlen=MAX_ANCHOR_HISTORY))


@dataclass
class _SourceMetrics:
    last_timestamp_s: float | None = None
    last_observed_at: datetime | None = None
    last_quality: str = TimestampQuality.UNKNOWN.value
    frames_observed: int = 0
    observations_processed: int = 0
    dropped_out_of_order: int = 0
    dropped_invalid: int = 0
    entry_count: int = 0
    exit_count: int = 0
    line_crossing_a_to_b: int = 0
    line_crossing_b_to_a: int = 0
    dwell_event_count: int = 0
    unique_tracks_seen: OrderedDict[str, None] = field(default_factory=OrderedDict)
    unique_track_total: int = 0

    def record_unique_track(self, track_key: str, *, cap: int = MAX_UNIQUE_TRACKS_MEMORY) -> None:
        if track_key in self.unique_tracks_seen:
            self.unique_tracks_seen.move_to_end(track_key)
            return
        self.unique_track_total += 1
        self.unique_tracks_seen[track_key] = None
        while len(self.unique_tracks_seen) > cap:
            self.unique_tracks_seen.popitem(last=False)


class SpatialAnalyticsEngine:
    """Deterministic, bounded spatial evaluator for one or more RegionRuleSpecs."""

    def __init__(
        self,
        *,
        max_tracks_per_source: int = MAX_TRACKS_PER_SOURCE,
        max_cooldown_entries: int = MAX_COOLDOWN_ENTRIES,
        max_unique_tracks_memory: int = MAX_UNIQUE_TRACKS_MEMORY,
    ) -> None:
        self._max_tracks_per_source = max(16, int(max_tracks_per_source))
        self._max_cooldown_entries = max(64, int(max_cooldown_entries))
        self._max_unique_tracks_memory = max(64, int(max_unique_tracks_memory))
        # (source_key, region_id) -> dict[track_key, _TrackRegionState]
        self._states: dict[tuple[str, str], dict[str, _TrackRegionState]] = {}
        # (source_key, region_id, track_key_or_star, event_type) -> (last_emitted_ts_s, cooldown_s)
        self._cooldowns: OrderedDict[tuple[str, str, str, str], tuple[float, float]] = OrderedDict()
        # (source_key, region_id) -> _SourceMetrics
        self._metrics: dict[tuple[str, str], _SourceMetrics] = {}

    def reset_source(self, source_key: str) -> None:
        """Clear all state for a source/session on reconnect, tracker reset, or job end."""
        for k in [key for key in self._states if key[0] == source_key]:
            self._states.pop(k, None)
        for k in [key for key in self._cooldowns if key[0] == source_key]:
            self._cooldowns.pop(k, None)
        for k in [key for key in self._metrics if key[0] == source_key]:
            self._metrics.pop(k, None)

    def reset_region(self, region_id: str) -> None:
        for k in [key for key in self._states if key[1] == region_id]:
            self._states.pop(k, None)
        for k in [key for key in self._cooldowns if key[1] == region_id]:
            self._cooldowns.pop(k, None)
        for k in [key for key in self._metrics if key[1] == region_id]:
            self._metrics.pop(k, None)

    def state_counts(self) -> dict[str, int]:
        return {
            "source_region_pairs": len(self._states),
            "tracked_entries": sum(len(v) for v in self._states.values()),
            "cooldown_entries": len(self._cooldowns),
            "unique_tracks_memory_entries": sum(
                len(m.unique_tracks_seen) for m in self._metrics.values()
            ),
        }

    def _evict_cooldowns(self, current_ts: float) -> None:
        while self._cooldowns:
            _, (prev_ts, cd_s) = next(iter(self._cooldowns.items()))
            ttl = max(COOLDOWN_TTL_SECONDS, cd_s)
            if (current_ts - prev_ts) > ttl or len(self._cooldowns) > self._max_cooldown_entries:
                self._cooldowns.popitem(last=False)
            else:
                break

    def _can_emit(
        self,
        source_key: str,
        region_id: str,
        track_key: str,
        event_type: AnalyticsEventType,
        current_ts: float,
        cooldown_s: float,
    ) -> bool:
        self._evict_cooldowns(current_ts)
        key = (source_key, region_id, track_key, event_type.value)
        prev = self._cooldowns.get(key)
        if prev is not None and (current_ts - prev[0]) < cooldown_s:
            return False
        self._cooldowns[key] = (current_ts, float(cooldown_s))
        self._cooldowns.move_to_end(key)
        while len(self._cooldowns) > self._max_cooldown_entries:
            self._cooldowns.popitem(last=False)
        return True

    def _evict_if_over_cap(self, track_map: dict[str, _TrackRegionState]) -> None:
        if len(track_map) <= self._max_tracks_per_source:
            return
        # Evict oldest-updated tracks deterministically
        ordered = sorted(
            track_map.items(),
            key=lambda kv: (kv[1].last_timestamp_s if kv[1].last_timestamp_s is not None else -1.0, kv[0]),
        )
        excess = len(track_map) - self._max_tracks_per_source
        for key, _ in ordered[:excess]:
            track_map.pop(key, None)

    def _expire_stale_tracks(
        self,
        track_map: dict[str, _TrackRegionState],
        current_ts: float,
        stale_timeout_s: float,
    ) -> int:
        """Expire tracks absent beyond ``stale_timeout_s`` WITHOUT fabricating exit events."""
        expired = [
            tk
            for tk, st in track_map.items()
            if st.last_timestamp_s is not None and (current_ts - st.last_timestamp_s) > stale_timeout_s
        ]
        for tk in expired:
            track_map.pop(tk, None)
        return len(expired)

    @staticmethod
    def _is_timestamp_usable(obs: SpatialObservation) -> bool:
        if obs.timestamp_s is None or not math.isfinite(obs.timestamp_s):
            return False
        if obs.timestamp_quality == TimestampQuality.UNKNOWN.value:
            return False
        return True

    def advance_empty_frame(
        self,
        source_key: str,
        rules: Sequence[RegionRuleSpec],
        *,
        timestamp_s: float,
        observed_at: datetime,
        timestamp_quality: str = TimestampQuality.LIVE_WALLCLOCK.value,
    ) -> int:
        """Advance heartbeat & expire departed tracks on an empty (zero-detection) live frame.

        Prevents healthy empty rooms from freezing at their last non-zero occupancy or flipping
        to ``STALE_OBSERVATIONS`` (VIMAS-AUD-FNC-006).
        """
        expired_total = 0
        for rule in rules:
            if not rule.enabled:
                continue
            sr_key = (source_key, rule.region_id)
            metrics = self._metrics.setdefault(sr_key, _SourceMetrics())
            track_map = self._states.setdefault(sr_key, {})
            metrics.frames_observed += 1
            metrics.last_observed_at = observed_at
            metrics.last_quality = timestamp_quality
            if math.isfinite(timestamp_s):
                if metrics.last_timestamp_s is None or timestamp_s >= metrics.last_timestamp_s:
                    metrics.last_timestamp_s = timestamp_s
                expired_total += self._expire_stale_tracks(
                    track_map, timestamp_s, rule.stale_timeout_seconds
                )
        if math.isfinite(timestamp_s):
            self._evict_cooldowns(timestamp_s)
        return expired_total

    def process_batch(
        self,
        observations: Sequence[SpatialObservation],
        rules: Sequence[RegionRuleSpec],
    ) -> list[DerivedAnalyticsEvent]:
        """Process a chronological batch of canonical observations across all applicable rules."""
        emitted: list[DerivedAnalyticsEvent] = []
        active_rules = [r for r in rules if r.enabled]
        if not active_rules:
            return emitted

        for obs in observations:
            for rule in active_rules:
                emitted.extend(self.process_observation(obs, rule))
        return emitted

    def process_observation(
        self,
        obs: SpatialObservation,
        rule: RegionRuleSpec,
    ) -> list[DerivedAnalyticsEvent]:
        """Evaluate one canonical observation against one RegionRuleSpec deterministically."""
        if not rule.enabled:
            return []

        sr_key = (obs.source_key, rule.region_id)
        metrics = self._metrics.setdefault(sr_key, _SourceMetrics())
        track_map = self._states.setdefault(sr_key, {})

        # Validate bbox geometry & confidence & class eligibility
        if (
            not (0.0 <= obs.bbox_x1 <= obs.bbox_x2 <= 1.0)
            or not (0.0 <= obs.bbox_y1 <= obs.bbox_y2 <= 1.0)
            or not math.isfinite(obs.confidence)
        ):
            metrics.dropped_invalid += 1
            return []

        cls_norm = (obs.class_name or "").strip().lower()
        if rule.eligible_classes and cls_norm not in rule.eligible_classes:
            return []
        if obs.confidence < rule.min_confidence:
            return []

        ts_usable = self._is_timestamp_usable(obs)
        metrics.frames_observed += 1
        metrics.observations_processed += 1
        metrics.last_observed_at = obs.observed_at
        metrics.last_quality = obs.timestamp_quality
        if ts_usable and obs.timestamp_s is not None:
            if metrics.last_timestamp_s is None or obs.timestamp_s >= metrics.last_timestamp_s:
                metrics.last_timestamp_s = obs.timestamp_s
            self._expire_stale_tracks(track_map, obs.timestamp_s, rule.stale_timeout_seconds)

        anchor = extract_anchor_point(
            obs.bbox_x1,
            obs.bbox_y1,
            obs.bbox_x2,
            obs.bbox_y2,
            policy=rule.anchor_policy,
        )

        st = track_map.get(obs.track_key)
        if st is None:
            st = _TrackRegionState(track_key=obs.track_key, class_name=cls_norm)
            track_map[obs.track_key] = st
            self._evict_if_over_cap(track_map)

        # Out-of-order timestamp protection (never generate invalid dwell or direction!)
        if ts_usable and obs.timestamp_s is not None and st.last_timestamp_s is not None:
            if obs.timestamp_s < st.last_timestamp_s - 1e-6:
                metrics.dropped_out_of_order += 1
                return []

        # Continuity gap reset (do not bridge large missing gaps!)
        gap_exceeded = False
        if ts_usable and obs.timestamp_s is not None and st.last_timestamp_s is not None:
            if (obs.timestamp_s - st.last_timestamp_s) > rule.max_continuity_gap_seconds:
                gap_exceeded = True
                st.membership = "UNKNOWN"
                st.pending_inside_streak = 0
                st.pending_outside_streak = 0
                st.dwell_start_s = None
                st.dwell_start_pts = None
                st.dwell_started_inside = False
                st.dwell_emitted_for_episode = False
                st.last_non_deadband_anchor = None
                st.last_non_deadband_ts_s = None
                st.last_non_deadband_pts = None
                st.last_non_deadband_det_id = None
                st.anchor_history.clear()

        prev_anchor = None if gap_exceeded else st.last_anchor
        prev_det_id = None if gap_exceeded else st.last_detection_id
        prev_ts_s = None if gap_exceeded else st.last_timestamp_s
        prev_pts = None if gap_exceeded else st.last_pts

        st.class_name = cls_norm
        st.object_track_id = obs.object_track_id or st.object_track_id
        st.last_detection_id = obs.detection_id
        st.last_anchor = anchor
        st.last_observed_at = obs.observed_at
        st.last_quality = obs.timestamp_quality
        if ts_usable and obs.timestamp_s is not None:
            st.last_timestamp_s = obs.timestamp_s
        st.last_pts = obs.pts
        st.anchor_history.append(anchor)
        metrics.record_unique_track(obs.track_key, cap=self._max_unique_tracks_memory)

        events: list[DerivedAnalyticsEvent] = []
        movement = compute_image_relative_direction(list(st.anchor_history))
        ts_uncertain = is_timestamp_uncertain(obs.timestamp_quality)
        eff_ts = obs.timestamp_s if (ts_usable and obs.timestamp_s is not None) else 0.0

        # ---- POLYGON RULES (occupancy, entry, exit, dwell) ----
        if rule.geometry_type == GeometryType.POLYGON:
            is_inside = point_in_polygon(anchor, rule.points)
            debounce_n = max(1, int(rule.debounce_observations))

            if st.membership == "UNKNOWN":
                if is_inside:
                    # First observation already inside: establish occupancy WITHOUT fabricating entry!
                    st.membership = "INITIAL_INSIDE"
                    st.pending_inside_streak = debounce_n
                    st.pending_outside_streak = 0
                    if ts_usable and obs.timestamp_s is not None:
                        st.dwell_start_s = obs.timestamp_s
                        st.dwell_start_pts = obs.pts
                        st.dwell_started_inside = True
                        st.dwell_emitted_for_episode = False
                else:
                    st.membership = "OUTSIDE"
                    st.pending_outside_streak = debounce_n
                    st.pending_inside_streak = 0

            elif st.membership == "OUTSIDE":
                if is_inside:
                    st.pending_inside_streak += 1
                    st.pending_outside_streak = 0
                    if st.pending_inside_streak >= debounce_n:
                        st.membership = "INSIDE"
                        if ts_usable and obs.timestamp_s is not None:
                            st.dwell_start_s = obs.timestamp_s
                            st.dwell_start_pts = obs.pts
                            st.dwell_started_inside = False
                            st.dwell_emitted_for_episode = False
                        if AnalyticsRuleType.ENTRY.value in rule.enabled_rules and self._can_emit(
                            obs.source_key,
                            rule.region_id,
                            obs.track_key,
                            AnalyticsEventType.ZONE_ENTRY,
                            eff_ts,
                            rule.cooldown_seconds,
                        ):
                            metrics.entry_count += 1
                            events.append(
                                self._make_event(
                                    event_type=AnalyticsEventType.ZONE_ENTRY,
                                    rule=rule,
                                    obs=obs,
                                    title=f"Zone entry: {cls_norm} entered {rule.region_name}",
                                    explanation=(
                                        f"Tracked {cls_norm} transitioned from outside to inside "
                                        f"'{rule.region_name}' (confirmed across {debounce_n} observation(s))."
                                    ),
                                    start_ts=prev_ts_s if prev_ts_s is not None else obs.timestamp_s,
                                    end_ts=obs.timestamp_s,
                                    start_pts=prev_pts if prev_pts is not None else obs.pts,
                                    end_pts=obs.pts,
                                    measured_value=1,
                                    crossing_direction=None,
                                    movement=movement,
                                    supporting_track_ids=(st.object_track_id,) if st.object_track_id else (),
                                    supporting_detection_ids=tuple(
                                        d for d in (prev_det_id, obs.detection_id) if d
                                    ),
                                    ts_uncertain=ts_uncertain,
                                )
                            )
                else:
                    st.pending_inside_streak = 0
                    st.pending_outside_streak += 1

            elif st.membership in ("INSIDE", "INITIAL_INSIDE"):
                if not is_inside:
                    st.pending_outside_streak += 1
                    st.pending_inside_streak = 0
                    if st.pending_outside_streak >= debounce_n:
                        st.membership = "OUTSIDE"
                        st.dwell_start_s = None
                        st.dwell_start_pts = None
                        st.dwell_started_inside = False
                        st.dwell_emitted_for_episode = False
                        if AnalyticsRuleType.EXIT.value in rule.enabled_rules and self._can_emit(
                            obs.source_key,
                            rule.region_id,
                            obs.track_key,
                            AnalyticsEventType.ZONE_EXIT,
                            eff_ts,
                            rule.cooldown_seconds,
                        ):
                            metrics.exit_count += 1
                            events.append(
                                self._make_event(
                                    event_type=AnalyticsEventType.ZONE_EXIT,
                                    rule=rule,
                                    obs=obs,
                                    title=f"Zone exit: {cls_norm} exited {rule.region_name}",
                                    explanation=(
                                        f"Tracked {cls_norm} transitioned from inside to outside "
                                        f"'{rule.region_name}' (confirmed across {debounce_n} observation(s))."
                                    ),
                                    start_ts=prev_ts_s if prev_ts_s is not None else obs.timestamp_s,
                                    end_ts=obs.timestamp_s,
                                    start_pts=prev_pts if prev_pts is not None else obs.pts,
                                    end_pts=obs.pts,
                                    measured_value=1,
                                    crossing_direction=None,
                                    movement=movement,
                                    supporting_track_ids=(st.object_track_id,) if st.object_track_id else (),
                                    supporting_detection_ids=tuple(
                                        d for d in (prev_det_id, obs.detection_id) if d
                                    ),
                                    ts_uncertain=ts_uncertain,
                                )
                            )
                else:
                    st.pending_outside_streak = 0
                    st.pending_inside_streak += 1

                    # Dwell evaluation (requires usable timestamp & continuous episode)
                    if (
                        AnalyticsRuleType.DWELL.value in rule.enabled_rules
                        and ts_usable
                        and obs.timestamp_s is not None
                        and st.dwell_start_s is not None
                        and not st.dwell_emitted_for_episode
                    ):
                        dwell_s = round(obs.timestamp_s - st.dwell_start_s, 3)
                        if dwell_s >= rule.dwell_threshold_seconds:
                            st.dwell_emitted_for_episode = True
                            metrics.dwell_event_count += 1
                            events.append(
                                self._make_event(
                                    event_type=AnalyticsEventType.DWELL_THRESHOLD,
                                    rule=rule,
                                    obs=obs,
                                    title=f"Dwell threshold: {cls_norm} in {rule.region_name} ({dwell_s:.1f}s)",
                                    explanation=(
                                        f"Tracked {cls_norm} remained continuously inside '{rule.region_name}' "
                                        f"for {dwell_s:.1f}s (threshold {rule.dwell_threshold_seconds:.1f}s, "
                                        f"timestamp quality: {obs.timestamp_quality})."
                                    ),
                                    start_ts=st.dwell_start_s,
                                    end_ts=obs.timestamp_s,
                                    start_pts=st.dwell_start_pts,
                                    end_pts=obs.pts,
                                    measured_value=dwell_s,
                                    crossing_direction=None,
                                    movement=movement,
                                    supporting_track_ids=(st.object_track_id,) if st.object_track_id else (),
                                    supporting_detection_ids=(obs.detection_id,) if obs.detection_id else (),
                                    ts_uncertain=ts_uncertain,
                                )
                            )

            # Occupancy threshold check across distinct currently active inside tracks
            if (
                AnalyticsRuleType.OCCUPANCY.value in rule.enabled_rules
                and rule.occupancy_threshold is not None
                and rule.occupancy_threshold >= 1
            ):
                inside_tracks = [
                    t for t in track_map.values() if t.membership in ("INSIDE", "INITIAL_INSIDE")
                ]
                occ_count = len(inside_tracks)
                if occ_count >= rule.occupancy_threshold and self._can_emit(
                    obs.source_key,
                    rule.region_id,
                    "*",
                    AnalyticsEventType.OCCUPANCY_THRESHOLD,
                    eff_ts,
                    rule.cooldown_seconds,
                ):
                    sup_tracks = tuple(t.object_track_id for t in inside_tracks if t.object_track_id)
                    sup_dets = tuple(t.last_detection_id for t in inside_tracks if t.last_detection_id)
                    events.append(
                        self._make_event(
                            event_type=AnalyticsEventType.OCCUPANCY_THRESHOLD,
                            rule=rule,
                            obs=obs,
                            title=f"Occupancy threshold: {occ_count} tracked object(s) in {rule.region_name}",
                            explanation=(
                                f"{occ_count} distinct active track(s) inside '{rule.region_name}' "
                                f"met or exceeded configured threshold ({rule.occupancy_threshold})."
                            ),
                            start_ts=obs.timestamp_s,
                            end_ts=obs.timestamp_s,
                            start_pts=obs.pts,
                            end_pts=obs.pts,
                            measured_value=occ_count,
                            crossing_direction=None,
                            movement=None,
                            supporting_track_ids=sup_tracks,
                            supporting_detection_ids=sup_dets,
                            ts_uncertain=ts_uncertain,
                        )
                    )

        # ---- VIRTUAL LINE RULE (line_crossing) ----
        elif (
            rule.geometry_type == GeometryType.LINE
            and AnalyticsRuleType.LINE_CROSSING.value in rule.enabled_rules
            and len(rule.points) == 2
            and ts_usable
            and obs.timestamp_s is not None
        ):
            d_curr = signed_distance_to_line(anchor, rule.points[0], rule.points[1])
            outside_deadband = abs(d_curr) >= rule.line_dead_band

            # Retain last_non_deadband_anchor separately so trajectories stepping inside
            # [-dead_band, +dead_band] never lose their pre-crossing reference side (FNC-006).
            ref_anchor = st.last_non_deadband_anchor if not gap_exceeded else None
            ref_ts_s = st.last_non_deadband_ts_s if not gap_exceeded else None
            ref_pts = st.last_non_deadband_pts if not gap_exceeded else None
            ref_det_id = st.last_non_deadband_det_id if not gap_exceeded else None

            if outside_deadband:
                if ref_anchor is not None:
                    cross = evaluate_line_crossing(
                        ref_anchor,
                        anchor,
                        rule.points[0],
                        rule.points[1],
                        dead_band=rule.line_dead_band,
                    )
                    if cross.crossed and cross.direction is not None:
                        allowed = (
                            rule.line_direction == LineDirectionPolicy.BOTH
                            or rule.line_direction.value == cross.direction
                        )
                        if allowed and self._can_emit(
                            obs.source_key,
                            rule.region_id,
                            obs.track_key,
                            AnalyticsEventType.LINE_CROSSING,
                            obs.timestamp_s,
                            rule.cooldown_seconds,
                        ):
                            if cross.direction == LineDirectionPolicy.A_TO_B.value:
                                metrics.line_crossing_a_to_b += 1
                                dir_text = f"{rule.side_a_label} → {rule.side_b_label}"
                            else:
                                metrics.line_crossing_b_to_a += 1
                                dir_text = f"{rule.side_b_label} → {rule.side_a_label}"

                            events.append(
                                self._make_event(
                                    event_type=AnalyticsEventType.LINE_CROSSING,
                                    rule=rule,
                                    obs=obs,
                                    title=f"Line crossing ({cross.direction}): {cls_norm} crossed {rule.region_name}",
                                    explanation=(
                                        f"Tracked {cls_norm} crossed virtual line '{rule.region_name}' "
                                        f"in direction {cross.direction} ({dir_text})."
                                    ),
                                    start_ts=ref_ts_s if ref_ts_s is not None else prev_ts_s,
                                    end_ts=obs.timestamp_s,
                                    start_pts=ref_pts if ref_pts is not None else prev_pts,
                                    end_pts=obs.pts,
                                    measured_value=1,
                                    crossing_direction=cross.direction,
                                    movement=movement,
                                    supporting_track_ids=(st.object_track_id,) if st.object_track_id else (),
                                    supporting_detection_ids=tuple(
                                        d for d in (ref_det_id or prev_det_id, obs.detection_id) if d
                                    ),
                                    ts_uncertain=ts_uncertain,
                                )
                            )
                st.last_non_deadband_anchor = anchor
                st.last_non_deadband_ts_s = obs.timestamp_s
                st.last_non_deadband_pts = obs.pts
                st.last_non_deadband_det_id = obs.detection_id

        return events

    def _make_event(
        self,
        *,
        event_type: AnalyticsEventType,
        rule: RegionRuleSpec,
        obs: SpatialObservation,
        title: str,
        explanation: str,
        start_ts: float | None,
        end_ts: float | None,
        start_pts: int | None,
        end_pts: int | None,
        measured_value: float | int | None,
        crossing_direction: str | None,
        movement: dict[str, Any] | None,
        supporting_track_ids: tuple[str, ...],
        supporting_detection_ids: tuple[str, ...],
        ts_uncertain: bool,
    ) -> DerivedAnalyticsEvent:
        ts_bucket = f"{end_ts:.3f}" if end_ts is not None else obs.observed_at.isoformat()
        tk_part = obs.track_key if event_type != AnalyticsEventType.OCCUPANCY_THRESHOLD else "region"
        idem = f"f05:{rule.region_id}:v{rule.config_version}:{event_type.value}:{obs.source_key}:{tk_part}:{ts_bucket}"
        return DerivedAnalyticsEvent(
            event_type=event_type,
            region_id=rule.region_id,
            region_name=rule.region_name,
            region_config_version=rule.config_version,
            camera_inventory_id=rule.camera_inventory_id,
            site_id=rule.site_id,
            area_id=rule.area_id,
            site_zone_id=rule.site_zone_id,
            source_key=obs.source_key,
            track_key=obs.track_key if event_type != AnalyticsEventType.OCCUPANCY_THRESHOLD else None,
            object_class=obs.class_name if event_type != AnalyticsEventType.OCCUPANCY_THRESHOLD else None,
            confidence=obs.confidence,
            severity=rule.severity,
            title=title[:200],
            explanation=explanation,
            occurred_at=obs.observed_at,
            start_timestamp_s=start_ts,
            end_timestamp_s=end_ts,
            start_pts=start_pts,
            end_pts=end_pts,
            time_base_num=obs.time_base_num,
            time_base_den=obs.time_base_den,
            timestamp_quality=obs.timestamp_quality,
            timestamp_uncertain=ts_uncertain,
            measured_value=measured_value,
            crossing_direction=crossing_direction,
            movement_direction=movement if (movement and movement.get("available")) else None,
            supporting_track_ids=supporting_track_ids,
            supporting_detection_ids=supporting_detection_ids,
            model_id=obs.model_id,
            model_snapshot_id=obs.model_snapshot_id,
            idempotency_key=idem[:180],
        )

    def get_region_snapshot(
        self,
        source_key: str,
        rule: RegionRuleSpec,
        *,
        current_timestamp_s: float | None = None,
        current_wall_time: datetime | None = None,
    ) -> dict[str, Any]:
        """Return truthful current occupancy, counts, freshness, and evaluation state for one region."""
        if not rule.enabled:
            return {
                "region_id": rule.region_id,
                "region_name": rule.region_name,
                "config_version": rule.config_version,
                "evaluation_state": RegionEvalState.CONFIGURED_DISABLED.value,
                "occupancy_available": False,
                "current_occupancy": None,
                "counts_by_class": {},
                "last_observation_at": None,
                "timestamp_quality": TimestampQuality.UNKNOWN.value,
                "entry_count": 0,
                "exit_count": 0,
                "line_crossing_a_to_b": 0,
                "line_crossing_b_to_a": 0,
                "dwell_event_count": 0,
                "unique_track_count": 0,
            }

        sr_key = (source_key, rule.region_id)
        metrics = self._metrics.get(sr_key)
        track_map = self._states.get(sr_key, {})

        if (
            metrics is None
            or (metrics.observations_processed == 0 and metrics.frames_observed == 0)
            or metrics.last_observed_at is None
        ):
            return {
                "region_id": rule.region_id,
                "region_name": rule.region_name,
                "config_version": rule.config_version,
                "evaluation_state": RegionEvalState.NO_OBSERVATIONS.value,
                "occupancy_available": False,
                "current_occupancy": None,
                "counts_by_class": {},
                "last_observation_at": None,
                "timestamp_quality": TimestampQuality.UNKNOWN.value,
                "entry_count": 0,
                "exit_count": 0,
                "line_crossing_a_to_b": 0,
                "line_crossing_b_to_a": 0,
                "dwell_event_count": 0,
                "unique_track_count": 0,
            }

        now_wall = current_wall_time or datetime.now(timezone.utc)
        last_wall = metrics.last_observed_at
        if last_wall.tzinfo is None:
            last_wall = last_wall.replace(tzinfo=timezone.utc)
        stale_by_wall = (now_wall - last_wall).total_seconds() > rule.stale_timeout_seconds
        stale_by_ts = (
            current_timestamp_s is not None
            and metrics.last_timestamp_s is not None
            and (current_timestamp_s - metrics.last_timestamp_s) > rule.stale_timeout_seconds
        )

        if current_timestamp_s is not None:
            self._expire_stale_tracks(track_map, current_timestamp_s, rule.stale_timeout_seconds)

        if stale_by_ts or (current_timestamp_s is None and stale_by_wall):
            return {
                "region_id": rule.region_id,
                "region_name": rule.region_name,
                "config_version": rule.config_version,
                "evaluation_state": RegionEvalState.STALE_OBSERVATIONS.value,
                "occupancy_available": False,
                "current_occupancy": None,
                "counts_by_class": {},
                "last_observation_at": last_wall.isoformat(),
                "timestamp_quality": metrics.last_quality,
                "entry_count": metrics.entry_count,
                "exit_count": metrics.exit_count,
                "line_crossing_a_to_b": metrics.line_crossing_a_to_b,
                "line_crossing_b_to_a": metrics.line_crossing_b_to_a,
                "dwell_event_count": metrics.dwell_event_count,
                "unique_track_count": metrics.unique_track_total,
                "dropped_out_of_order": metrics.dropped_out_of_order,
                "dropped_invalid": metrics.dropped_invalid,
            }

        counts_by_class: dict[str, int] = {}
        occupancy: int | None = None
        if rule.geometry_type == GeometryType.POLYGON:
            inside = [t for t in track_map.values() if t.membership in ("INSIDE", "INITIAL_INSIDE")]
            occupancy = len(inside)
            for t in inside:
                counts_by_class[t.class_name] = counts_by_class.get(t.class_name, 0) + 1

        return {
            "region_id": rule.region_id,
            "region_name": rule.region_name,
            "config_version": rule.config_version,
            "evaluation_state": RegionEvalState.EVALUATING.value,
            "occupancy_available": rule.geometry_type == GeometryType.POLYGON,
            "current_occupancy": occupancy,
            "counts_by_class": counts_by_class,
            "last_observation_at": last_wall.isoformat(),
            "timestamp_quality": metrics.last_quality,
            "entry_count": metrics.entry_count,
            "exit_count": metrics.exit_count,
            "line_crossing_a_to_b": metrics.line_crossing_a_to_b,
            "line_crossing_b_to_a": metrics.line_crossing_b_to_a,
            "dwell_event_count": metrics.dwell_event_count,
            "unique_track_count": metrics.unique_track_total,
            "dropped_out_of_order": metrics.dropped_out_of_order,
            "dropped_invalid": metrics.dropped_invalid,
        }
