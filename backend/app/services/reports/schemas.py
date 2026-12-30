"""F07 — Typed metric contract, IANA DST-aware period presets, and canonical metric dictionary."""

from __future__ import annotations

from calendar import monthrange
from datetime import date, datetime, time as dt_time, timedelta, timezone
from enum import Enum
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

MAX_REPORT_RANGE_DAYS = 366
MAX_CSV_EXPORT_ROWS = 2000
DEFAULT_REPORT_TIMEZONE = "Africa/Dar_es_Salaam"


class ReportPeriodPreset(str, Enum):
    TODAY = "today"
    YESTERDAY = "yesterday"
    LAST_7_DAYS = "last_7_days"
    LAST_30_DAYS = "last_30_days"
    THIS_WEEK = "this_week"
    PREVIOUS_WEEK = "previous_week"
    THIS_MONTH = "this_month"
    PREVIOUS_MONTH = "previous_month"
    DAILY = "daily"
    WEEKLY = "weekly"
    MONTHLY = "monthly"
    CUSTOM = "custom"


class BucketGranularity(str, Enum):
    HOUR = "hour"
    DAY = "day"
    WEEK = "week"
    MONTH = "month"


class ReportScopeRequest(BaseModel):
    """Unified validated scope & period specification shared by dashboard, reports, and exports."""

    model_config = ConfigDict(extra="forbid")

    preset: ReportPeriodPreset = ReportPeriodPreset.LAST_7_DAYS
    from_time: datetime | None = None
    to_time: datetime | None = None
    anchor_date: date | None = None
    timezone_name: str = Field(default=DEFAULT_REPORT_TIMEZONE, max_length=80)
    reference_time: datetime | None = None

    site_id: str | None = Field(default=None, max_length=36)
    area_id: str | None = Field(default=None, max_length=36)
    zone_id: str | None = Field(default=None, max_length=36)
    analytics_region_id: str | None = Field(default=None, max_length=36)
    camera_id: str | None = Field(default=None, max_length=36)

    event_types: list[str] = Field(default_factory=list, max_length=20)
    provenance_statuses: list[str] = Field(default_factory=list, max_length=10)
    review_statuses: list[str] = Field(default_factory=list, max_length=10)
    severities: list[str] = Field(default_factory=list, max_length=10)

    @field_validator("timezone_name")
    @classmethod
    def _validate_tz(cls, v: str) -> str:
        cleaned = (v or DEFAULT_REPORT_TIMEZONE).strip() or DEFAULT_REPORT_TIMEZONE
        try:
            ZoneInfo(cleaned)
        except ZoneInfoNotFoundError as exc:
            raise ValueError(f"Unsupported IANA timezone '{cleaned}'.") from exc
        return cleaned

    @field_validator("event_types", "severities")
    @classmethod
    def _norm_lower(cls, items: list[str]) -> list[str]:
        out: list[str] = []
        for raw in items:
            c = str(raw).strip().lower()
            if c and c not in out:
                out.append(c)
        return out

    @field_validator("provenance_statuses", "review_statuses")
    @classmethod
    def _norm_upper(cls, items: list[str]) -> list[str]:
        out: list[str] = []
        for raw in items:
            c = str(raw).strip().upper()
            if c and c not in out:
                out.append(c)
        return out

    @model_validator(mode="after")
    def _validate_custom(self) -> "ReportScopeRequest":
        if self.preset == ReportPeriodPreset.CUSTOM:
            if not self.from_time or not self.to_time:
                raise ValueError("Custom period requires both from_time and to_time.")
            tz = ZoneInfo(self.timezone_name)
            ft = (
                self.from_time.replace(tzinfo=tz)
                if self.from_time.tzinfo is None
                else self.from_time
            ).astimezone(timezone.utc)
            tt = (
                self.to_time.replace(tzinfo=tz)
                if self.to_time.tzinfo is None
                else self.to_time
            ).astimezone(timezone.utc)
            if ft > tt:
                raise ValueError("from_time must be earlier than or equal to to_time.")
            span_days = (tt - ft).total_seconds() / 86400.0
            if span_days > MAX_REPORT_RANGE_DAYS:
                raise ValueError(
                    f"Requested period ({span_days:.1f} days) exceeds maximum allowed {MAX_REPORT_RANGE_DAYS} days."
                )
        return self


class ReportGenerateRequest(ReportScopeRequest):
    """Request for structured daily/weekly/monthly/custom operational report generation."""

    title: str | None = Field(default=None, max_length=200)


class ResolvedPeriodWindow(BaseModel):
    preset: str
    timezone_name: str
    from_utc: datetime
    to_utc: datetime
    from_local: str
    to_local: str
    granularity: BucketGranularity
    span_hours: float


def _local_day_bounds(target: date, tz: ZoneInfo) -> tuple[datetime, datetime]:
    start = datetime.combine(target, dt_time(0, 0, 0), tzinfo=tz)
    end = datetime.combine(target, dt_time(23, 59, 59, 999999), tzinfo=tz)
    return start, end


def resolve_period_window(req: ReportScopeRequest) -> ResolvedPeriodWindow:
    """Resolve exact IANA timezone calendar boundaries (DST-aware) and convert to UTC."""
    tz = ZoneInfo(req.timezone_name)
    if req.reference_time is not None:
        if req.reference_time.tzinfo is None:
            # FNC-009: Interpret naive reference_time in request timezone, never host OS local timezone
            now_utc = req.reference_time.replace(tzinfo=tz).astimezone(timezone.utc)
        else:
            now_utc = req.reference_time.astimezone(timezone.utc)
    else:
        now_utc = datetime.now(timezone.utc)
    now_local = now_utc.astimezone(tz)
    anchor = req.anchor_date or now_local.date()

    p = req.preset
    if p == ReportPeriodPreset.CUSTOM:
        assert req.from_time is not None and req.to_time is not None
        start_local = (
            req.from_time.replace(tzinfo=tz)
            if req.from_time.tzinfo is None
            else req.from_time.astimezone(tz)
        )
        end_local = (
            req.to_time.replace(tzinfo=tz)
            if req.to_time.tzinfo is None
            else req.to_time.astimezone(tz)
        )
    elif p in (ReportPeriodPreset.TODAY, ReportPeriodPreset.DAILY):
        start_local, end_local = _local_day_bounds(anchor, tz)
    elif p == ReportPeriodPreset.YESTERDAY:
        start_local, end_local = _local_day_bounds(anchor - timedelta(days=1), tz)
    elif p == ReportPeriodPreset.LAST_7_DAYS:
        start_local = datetime.combine(anchor - timedelta(days=6), dt_time(0, 0, 0), tzinfo=tz)
        end_local = datetime.combine(anchor, dt_time(23, 59, 59, 999999), tzinfo=tz)
    elif p == ReportPeriodPreset.LAST_30_DAYS:
        start_local = datetime.combine(anchor - timedelta(days=29), dt_time(0, 0, 0), tzinfo=tz)
        end_local = datetime.combine(anchor, dt_time(23, 59, 59, 999999), tzinfo=tz)
    elif p in (ReportPeriodPreset.THIS_WEEK, ReportPeriodPreset.WEEKLY):
        # ISO Monday..Sunday local calendar week
        monday = anchor - timedelta(days=anchor.weekday())
        sunday = monday + timedelta(days=6)
        start_local = datetime.combine(monday, dt_time(0, 0, 0), tzinfo=tz)
        end_local = datetime.combine(sunday, dt_time(23, 59, 59, 999999), tzinfo=tz)
    elif p == ReportPeriodPreset.PREVIOUS_WEEK:
        monday = anchor - timedelta(days=anchor.weekday() + 7)
        sunday = monday + timedelta(days=6)
        start_local = datetime.combine(monday, dt_time(0, 0, 0), tzinfo=tz)
        end_local = datetime.combine(sunday, dt_time(23, 59, 59, 999999), tzinfo=tz)
    elif p in (ReportPeriodPreset.THIS_MONTH, ReportPeriodPreset.MONTHLY):
        last_day = monthrange(anchor.year, anchor.month)[1]
        start_local = datetime.combine(date(anchor.year, anchor.month, 1), dt_time(0, 0, 0), tzinfo=tz)
        end_local = datetime.combine(date(anchor.year, anchor.month, last_day), dt_time(23, 59, 59, 999999), tzinfo=tz)
    elif p == ReportPeriodPreset.PREVIOUS_MONTH:
        first_this = date(anchor.year, anchor.month, 1)
        last_prev = first_this - timedelta(days=1)
        start_local = datetime.combine(date(last_prev.year, last_prev.month, 1), dt_time(0, 0, 0), tzinfo=tz)
        end_local = datetime.combine(last_prev, dt_time(23, 59, 59, 999999), tzinfo=tz)
    else:
        start_local, end_local = _local_day_bounds(anchor, tz)

    from_utc = start_local.astimezone(timezone.utc)
    to_utc = end_local.astimezone(timezone.utc)
    span_hours = max(0.0, (to_utc - from_utc).total_seconds() / 3600.0)

    if span_hours <= 48.0:
        gran = BucketGranularity.HOUR
    elif span_hours <= 62.0 * 24.0:
        gran = BucketGranularity.DAY
    elif span_hours <= 180.0 * 24.0:
        gran = BucketGranularity.WEEK
    else:
        gran = BucketGranularity.MONTH

    return ResolvedPeriodWindow(
        preset=p.value,
        timezone_name=req.timezone_name,
        from_utc=from_utc,
        to_utc=to_utc,
        from_local=start_local.isoformat(),
        to_local=end_local.isoformat(),
        granularity=gran,
        span_hours=round(span_hours, 2),
    )


# ---------------------------------------------------------------------------
# Canonical Metric Dictionary & Explicitly Unavailable Metrics
# ---------------------------------------------------------------------------

METRIC_DICTIONARY: list[dict[str, Any]] = [
    {
        "id": "events_total",
        "label": "Persisted Events",
        "unit": "events",
        "formula": "COUNT(events.id) matching authorized scope and selected period.",
        "time_field": "events.occurred_at",
        "provenance": "Includes all provenance states unless filtered; NOT equivalent to confirmed incidents.",
    },
    {
        "id": "events_by_provenance",
        "label": "Events by Provenance Status",
        "unit": "events",
        "formula": "GROUP BY events.provenance_status (MODEL_PROPOSED, HUMAN_VERIFIED, HUMAN_REJECTED, UNCERTAIN).",
        "time_field": "events.occurred_at",
        "provenance": "Distinguishes AI proposals from human-verified or human-rejected outcomes.",
    },
    {
        "id": "events_unreviewed_backlog",
        "label": "Unreviewed Event Backlog",
        "unit": "events",
        "formula": "COUNT(events.id) WHERE effective_review_status = 'UNREVIEWED'.",
        "time_field": "events.occurred_at",
        "provenance": "Missing reviews are awaiting operator decision; never treated as confirmed or rejected.",
    },
    {
        "id": "cameras_with_activity",
        "label": "Cameras with Persisted Activity",
        "unit": "cameras",
        "formula": "COUNT(DISTINCT COALESCE(camera_inventory_id, camera_id)) over matching events.",
        "time_field": "events.occurred_at",
        "provenance": "Counts cameras that emitted ≥1 persisted event; does NOT measure online uptime.",
    },
    {
        "id": "detections_by_class",
        "label": "Frame-Level Detections by Class",
        "unit": "detections",
        "formula": "COUNT(detections.id) WHERE is_superseded = FALSE GROUP BY class_name.",
        "time_field": "detections.observed_at",
        "provenance": "Frame-level model outputs; NOT unique people or unique vehicles.",
    },
    {
        "id": "tracks_by_class",
        "label": "Session-Scoped Tracks by Class",
        "unit": "tracks",
        "formula": "COUNT(object_tracks.id) GROUP BY class_name.",
        "time_field": "object_tracks.first_observed_at",
        "provenance": "Strictly single-camera/session-scoped tracks; no cross-camera identity or re-ID.",
    },
    {
        "id": "track_observations_total",
        "label": "Track Observations",
        "unit": "observations",
        "formula": "SUM(object_tracks.observation_count) over scoped tracks.",
        "time_field": "object_tracks.first_observed_at",
        "provenance": "Per-frame track-to-detection observations across scoped sessions.",
    },
    {
        "id": "track_duration_stats",
        "label": "Track Duration Distribution",
        "unit": "seconds",
        "formula": "min/median/p90/max of (last_timestamp_s - first_timestamp_s) where valid and non-negative.",
        "time_field": "object_tracks.first_observed_at",
        "provenance": "Excludes tracks without valid source timestamps and reports the excluded count.",
    },
    {
        "id": "f05_spatial_events",
        "label": "F05 Zone & Motion Events",
        "unit": "events",
        "formula": "COUNT(events.id) WHERE event_type IN (zone_entry, zone_exit, line_crossing, dwell_threshold, occupancy_threshold).",
        "time_field": "events.occurred_at",
        "provenance": "Grouped by rule type, region (with config_version), and line crossing direction (A_TO_B/B_TO_A).",
    },
    {
        "id": "f05_dwell_summary",
        "label": "F05 Dwell Threshold Summary",
        "unit": "seconds",
        "formula": "min/mean/max of measured dwell seconds on dwell_threshold events where timestamp_uncertain = FALSE.",
        "time_field": "events.occurred_at",
        "provenance": "Excludes UNKNOWN/uncertain timestamp events; never fabricates dwell across gaps.",
    },
    {
        "id": "review_turnaround_seconds",
        "label": "Review Turnaround Time",
        "unit": "seconds",
        "formula": "min/median/mean/p90 of (first ReviewRecord.created_at - Event.occurred_at) for reviewed events where delta >= 0.",
        "time_field": "review_records.created_at",
        "provenance": "Computed only when both event and review timestamps exist; null (not 0) when unreviewed.",
    },
    {
        "id": "connectivity_current_snapshot",
        "label": "Current Camera Connection Snapshot",
        "unit": "cameras",
        "formula": "Point-in-time COUNT of CameraInventory/CameraConnection rows by current connection_state.",
        "time_field": "Point-in-time (now)",
        "provenance": "Reflects current configuration/probe state ONLY — NOT historical uptime.",
    },
    {
        "id": "f08_track_continuity_and_trajectory",
        "label": "F08 Source-Scoped Track Continuity & Image Trajectory",
        "unit": "tracks / normalized_image_xy",
        "formula": "Segments broken at dt > gap_threshold_s, non-monotonic timestamps, or uncertain timestamp_quality; displacement in normalized [0..1] image coordinates.",
        "time_field": "track_observations.source_timestamp_s",
        "provenance": "Strictly single-source/session-scoped; last observed != confirmed exit; image-relative only (no camera calibration).",
    },
    {
        "id": "f08_same_camera_image_proximity",
        "label": "F08 Same-Camera Image-Space Proximity",
        "unit": "track_pairs / normalized_image_xy",
        "formula": "Bounded pairwise normalized centroid distance <= threshold within |dt| <= time_tolerance_s inside one source_id/track_scope.",
        "time_field": "track_observations.source_timestamp_s",
        "provenance": "2D image-plane co-occurrence only; never physical distance, contact, collision, or cross-camera identity.",
    },
    {
        "id": "f09_probe_success_rate",
        "label": "F09 Time-Weighted Bounded Health Probe Success Rate",
        "unit": "ratio (healthy_monitored_seconds / total_monitored_seconds)",
        "formula": "Time-weighted healthy ratio over per-device DeviceHealthObservation state intervals in report window (clamped by policy heartbeat/stale ceilings to remove heartbeat compaction bias); null if monitored_seconds = 0.",
        "time_field": "device_health_observations.checked_at",
        "provenance": "Derived from sparse periodic bounded probes only; NOT equivalent to continuous 24/7 video stream uptime percentage.",
    },
    {
        "id": "f09_observed_outage_intervals",
        "label": "F09 Observed Debounced Outage Count & Duration",
        "unit": "incidents / seconds",
        "formula": "COUNT(device_health_incidents) opened in period; duration sums resolved incidents with authoritative both-endpoint timestamps only (duration_uncertain = FALSE).",
        "time_field": "device_health_incidents.opened_at",
        "provenance": "Debounced connectivity outages strictly separate from AI detection events; never fabricates durations from missing timestamps.",
    },
    {
        "id": "f10_case_workflow_metrics",
        "label": "F10 Operator Case Workload & Elapsed Calendar Durations",
        "unit": "cases / elapsed calendar seconds",
        "formula": "Created/resolved counts in period, open backlog by status/priority, and min/median/mean calendar elapsed seconds (ack_at - created_at, resolved_at - created_at) excluding negative/missing intervals.",
        "time_field": "incident_cases.created_at / resolved_at",
        "provenance": "Operator workflow accountability metrics only; elapsed calendar time is NOT business-hours SLA compliance.",
    },
]

UNAVAILABLE_METRICS: list[dict[str, str]] = [
    {
        "id": "historical_camera_uptime_percent",
        "label": "Continuous 24/7 Video Stream Uptime Percentage",
        "status": "not_currently_measurable",
        "reason": "F09 persists sparse periodic bounded health probes and debounced outage incidents (reported under health_monitoring_summary), not continuous per-second video frame continuity across every camera.",
    },
    {
        "id": "continuous_recording_gaps",
        "label": "Continuous NVR/DVR Recording Coverage & Gaps",
        "status": "not_currently_measurable",
        "reason": "F03 persists operator-triggered RecordingRetrievalTask records only; continuous NVR storage timelines are not archived in PostgreSQL.",
    },
    {
        "id": "historical_continuous_zone_occupancy",
        "label": "Continuous Historical Zone Occupancy Curves",
        "status": "not_currently_measurable",
        "reason": "F05 intentionally avoids per-frame PostgreSQL writes to protect dual-core CPU capacity; only threshold/transition events are persisted historically.",
    },
    {
        "id": "cross_camera_unique_individuals",
        "label": "Cross-Camera Unique Person / Vehicle Counts",
        "status": "not_currently_measurable",
        "reason": "VIMAS tracks are strictly single-camera session-scoped; facial recognition and cross-camera re-identification are intentionally excluded.",
    },
]
