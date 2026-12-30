"""F09 — Strict Pydantic schemas, enums, and validated monitoring policy contracts."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

F09_POLICY_SETTING_KEY = "f09_health_monitoring_policy"
F09_SCHEMA_VERSION = "vimas.f09.health_monitoring.v1"

MAX_HEALTH_PAGE_SIZE = 100
DEFAULT_HEALTH_PAGE_SIZE = 25
MAX_HISTORY_PAGE_SIZE = 200
MAX_HISTORY_RANGE_DAYS = 90


class MonitoredDeviceType(StrEnum):
    CAMERA = "CAMERA"
    RECORDER = "RECORDER"


class DeviceHealthStatus(StrEnum):
    HEALTHY = "HEALTHY"
    DEGRADED = "DEGRADED"
    OFFLINE = "OFFLINE"
    UNKNOWN = "UNKNOWN"
    DISABLED = "DISABLED"


class EvidenceCertainty(StrEnum):
    DEFINITIVE = "DEFINITIVE"
    PARTIAL = "PARTIAL"
    STALE = "STALE"
    INCONCLUSIVE = "INCONCLUSIVE"
    NONE = "NONE"


class CheckType(StrEnum):
    RTSP = "RTSP"
    ONVIF = "ONVIF"
    RECORDER_API = "RECORDER_API"
    RECORDING_SEARCH = "RECORDING_SEARCH"
    RETRIEVAL_OUTCOME = "RETRIEVAL_OUTCOME"
    COMBINED = "COMBINED"


class RecordingAvailabilityStatus(StrEnum):
    NOT_SUPPORTED = "NOT_SUPPORTED"
    NOT_CHECKED = "NOT_CHECKED"
    NO_RECORDING_FOUND = "NO_RECORDING_FOUND"
    CHECK_FAILED = "CHECK_FAILED"
    RECORDING_FOUND = "RECORDING_FOUND"


class IncidentState(StrEnum):
    OPEN = "OPEN"
    RESOLVED = "RESOLVED"


class HealthMonitoringPolicy(BaseModel):
    """Validated operational health-monitoring policy (stored in AppSetting; never holds secrets)."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = True
    lightweight_interval_seconds: int = Field(default=120, ge=15, le=3600)
    recorder_search_interval_seconds: int = Field(default=900, ge=60, le=86400)
    recorder_search_window_minutes: int = Field(default=60, ge=5, le=360)
    probe_timeout_seconds: float = Field(default=6.0, ge=1.0, le=20.0)
    cycle_budget_seconds: float = Field(default=30.0, ge=5.0, le=300.0)
    max_concurrency: int = Field(default=2, ge=1, le=4)
    failure_threshold: int = Field(default=2, ge=1, le=10)
    recovery_threshold: int = Field(default=2, ge=1, le=10)
    stale_threshold_seconds: int = Field(default=360, ge=30, le=86400)
    degraded_latency_ms: float = Field(default=3500.0, ge=200.0, le=20000.0)
    manual_check_cooldown_seconds: int = Field(default=15, ge=5, le=300)
    retention_days: int = Field(default=30, ge=1, le=365)
    heartbeat_persist_interval_seconds: int = Field(default=1800, ge=60, le=86400)
    keyframe_check_interval_seconds: int = Field(default=600, ge=60, le=86400)

    @model_validator(mode="after")
    def _validate_policy_coherence(self) -> "HealthMonitoringPolicy":
        if self.stale_threshold_seconds < self.lightweight_interval_seconds:
            raise ValueError("stale_threshold_seconds must be >= lightweight_interval_seconds.")
        if self.recorder_search_interval_seconds < self.lightweight_interval_seconds:
            raise ValueError("recorder_search_interval_seconds must be >= lightweight_interval_seconds.")
        return self


class HealthMonitoringPolicyUpdate(BaseModel):
    """Partial policy update request (validated strictly against extra fields)."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool | None = None
    lightweight_interval_seconds: int | None = Field(default=None, ge=15, le=3600)
    recorder_search_interval_seconds: int | None = Field(default=None, ge=60, le=86400)
    recorder_search_window_minutes: int | None = Field(default=None, ge=5, le=360)
    probe_timeout_seconds: float | None = Field(default=None, ge=1.0, le=20.0)
    cycle_budget_seconds: float | None = Field(default=None, ge=5.0, le=300.0)
    max_concurrency: int | None = Field(default=None, ge=1, le=4)
    failure_threshold: int | None = Field(default=None, ge=1, le=10)
    recovery_threshold: int | None = Field(default=None, ge=1, le=10)
    stale_threshold_seconds: int | None = Field(default=None, ge=30, le=86400)
    degraded_latency_ms: float | None = Field(default=None, ge=200.0, le=20000.0)
    manual_check_cooldown_seconds: int | None = Field(default=None, ge=5, le=300)
    retention_days: int | None = Field(default=None, ge=1, le=365)
    heartbeat_persist_interval_seconds: int | None = Field(default=None, ge=60, le=86400)
    keyframe_check_interval_seconds: int | None = Field(default=None, ge=60, le=86400)


class ManualHealthCheckRequest(BaseModel):
    """Explicit bounded manual check options for a registered device only (no arbitrary host/URL)."""

    model_config = ConfigDict(extra="forbid")

    device_type: MonitoredDeviceType = MonitoredDeviceType.CAMERA
    include_onvif: bool = True
    include_recording_search: bool = False
    verify_keyframe: bool = False
    recording_window_minutes: int = Field(default=60, ge=5, le=180)


def sanitize_health_message(raw: str | None, *, max_len: int = 320) -> str:
    """Redact credentials, tokens, and excessive detail from any health message before storage/display."""
    from app.services.connectivity.security import redact_secrets

    if not raw:
        return ""
    cleaned = redact_secrets(str(raw))
    cleaned = " ".join(cleaned.replace("\r", " ").replace("\n", " ").split())
    if len(cleaned) > max_len:
        cleaned = cleaned[: max_len - 3].rstrip() + "..."
    return cleaned


def utc_iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    return dt.isoformat()
