"""F08 — Typed, strictly validated schemas and constants for Track Intelligence."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

F08_ALGORITHM_VERSION = "vimas.f08.track_intelligence.v1"

DEFAULT_TRACK_PAGE_SIZE = 25
MAX_TRACK_PAGE_SIZE = 100
MAX_TRACK_RANGE_DAYS = 366

MAX_TRAJECTORY_POINTS = 200
DEFAULT_TRAJECTORY_POINTS = 150
MAX_OBSERVATION_LOAD = 5000
DEFAULT_GAP_THRESHOLD_S = 3.0

MAX_PROXIMITY_TRACKS = 25
DEFAULT_PROXIMITY_TRACKS = 25
MAX_PROXIMITY_PAIRS = 250
DEFAULT_PROXIMITY_PAIRS = 100
MAX_PROXIMITY_OBS_PER_TRACK = 300
PROXIMITY_REQUEST_TIMEOUT_S = 5.0


class TrackSortOrder(str, Enum):
    FIRST_OBSERVED_DESC = "first_observed_desc"
    FIRST_OBSERVED_ASC = "first_observed_asc"
    OBSERVATIONS_DESC = "observations_desc"
    CONFIDENCE_DESC = "confidence_desc"


class TrackScopeFilterMixin(BaseModel):
    """Shared strictly validated scope & time filters for track search and stats."""

    model_config = ConfigDict(extra="forbid")

    site_id: str | None = Field(default=None, max_length=36)
    area_id: str | None = Field(default=None, max_length=36)
    zone_id: str | None = Field(default=None, max_length=36)
    camera_id: str | None = Field(default=None, max_length=36)
    source_id: str | None = Field(default=None, max_length=36)
    job_id: str | None = Field(default=None, max_length=36)
    track_scope: str | None = Field(default=None, max_length=160)
    model_role: str | None = Field(default=None, max_length=32)
    model_snapshot_id: str | None = Field(default=None, max_length=36)
    class_names: list[str] = Field(default_factory=list, max_length=30)

    from_time: datetime | None = None
    to_time: datetime | None = None
    timezone_name: str = Field(default="UTC", max_length=80)

    @field_validator("timezone_name")
    @classmethod
    def _validate_tz(cls, v: str) -> str:
        cleaned = (v or "UTC").strip() or "UTC"
        try:
            ZoneInfo(cleaned)
        except ZoneInfoNotFoundError as exc:
            raise ValueError(f"Unsupported IANA timezone '{cleaned}'.") from exc
        return cleaned

    @field_validator("model_role")
    @classmethod
    def _norm_role(cls, v: str | None) -> str | None:
        if v is None:
            return None
        cleaned = v.strip().lower()
        return cleaned or None

    @field_validator("class_names")
    @classmethod
    def _norm_classes(cls, items: list[str]) -> list[str]:
        out: list[str] = []
        for raw in items:
            c = str(raw).strip().lower()
            if c and c not in out:
                out.append(c)
        return out

    @model_validator(mode="after")
    def _validate_window(self) -> "TrackScopeFilterMixin":
        if self.from_time and self.to_time:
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
            if (tt - ft).total_seconds() > MAX_TRACK_RANGE_DAYS * 86400:
                raise ValueError(f"Time range cannot exceed {MAX_TRACK_RANGE_DAYS} days.")
        return self


class TrackSearchRequest(TrackScopeFilterMixin):
    """Authorized paginated source-scoped track search request."""

    min_observations: int | None = Field(default=None, ge=1, le=100000)
    has_events: bool | None = None
    sort_by: TrackSortOrder = TrackSortOrder.FIRST_OBSERVED_DESC
    limit: int = Field(default=DEFAULT_TRACK_PAGE_SIZE, ge=1, le=MAX_TRACK_PAGE_SIZE)
    offset: int = Field(default=0, ge=0, le=50000)


class TrackStatsRequest(TrackScopeFilterMixin):
    """Class-aware detection vs session-scoped track summary request."""


class TrackProximityRequest(BaseModel):
    """Strictly same-source/same-camera bounded image-space co-occurrence query.

    Never joins across cameras, jobs, or media sources.
    """

    model_config = ConfigDict(extra="forbid")

    source_id: str | None = Field(default=None, max_length=36)
    track_scope: str | None = Field(default=None, max_length=160)
    job_id: str | None = Field(default=None, max_length=36)
    class_names: list[str] = Field(default_factory=list, max_length=20)
    model_role: str | None = Field(default=None, max_length=32)

    distance_threshold_norm: float = Field(default=0.15, ge=0.01, le=0.50)
    time_tolerance_s: float = Field(default=0.50, ge=0.05, le=5.0)
    min_cooccurrence_observations: int = Field(default=2, ge=1, le=50)
    gap_threshold_s: float = Field(default=DEFAULT_GAP_THRESHOLD_S, ge=0.5, le=60.0)
    max_tracks: int = Field(default=DEFAULT_PROXIMITY_TRACKS, ge=2, le=MAX_PROXIMITY_TRACKS)
    max_pairs: int = Field(default=DEFAULT_PROXIMITY_PAIRS, ge=1, le=MAX_PROXIMITY_PAIRS)

    @field_validator("class_names")
    @classmethod
    def _norm_classes(cls, items: list[str]) -> list[str]:
        out: list[str] = []
        for raw in items:
            c = str(raw).strip().lower()
            if c and c not in out:
                out.append(c)
        return out

    @field_validator("model_role")
    @classmethod
    def _norm_role(cls, v: str | None) -> str | None:
        if v is None:
            return None
        cleaned = v.strip().lower()
        return cleaned or None

    @model_validator(mode="after")
    def _require_single_scope(self) -> "TrackProximityRequest":
        if not (self.source_id or self.track_scope or self.job_id):
            raise ValueError(
                "Same-camera image-space proximity requires source_id, track_scope, or job_id; "
                "cross-source or global proximity comparisons are not permitted."
            )
        return self
