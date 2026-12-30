"""F09 — Pure, deterministic health classification, hysteresis, freshness, and outage duration rules.

Invariants:
- Missing, never-checked, or stale evidence is NEVER classified as HEALTHY.
- Unsupported optional capabilities (e.g., missing PTZ or Profile G) NEVER make a device unhealthy.
- Hysteresis prevents alert flapping: requires ``failure_threshold`` consecutive definitive failures
  before transitioning HEALTHY/DEGRADED -> OFFLINE, and ``recovery_threshold`` consecutive successes
  before transitioning OFFLINE -> HEALTHY.
- Outage durations are computed ONLY when both start and end timestamps are known and monotonic;
  uncertain endpoints yield ``duration_seconds = None`` and ``duration_uncertain = True``.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from app.services.health_monitoring.schemas import (
    CheckType,
    DeviceHealthStatus,
    EvidenceCertainty,
    HealthMonitoringPolicy,
    RecordingAvailabilityStatus,
    sanitize_health_message,
)


def _ensure_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


@dataclass(frozen=True, slots=True)
class ProbeOutcome:
    """Normalized outcome of one bounded F03 probe or combined check cycle."""

    check_type: CheckType
    checked_at: datetime
    is_enabled: bool
    is_configured: bool
    rtsp_checked: bool = False
    rtsp_ok: bool | None = None
    rtsp_latency_ms: float | None = None
    rtsp_error_code: str | None = None
    rtsp_error_message: str | None = None
    rtsp_metadata: dict[str, Any] | None = None

    onvif_checked: bool = False
    onvif_ok: bool | None = None
    onvif_latency_ms: float | None = None
    onvif_error_code: str | None = None
    onvif_error_message: str | None = None
    onvif_capabilities: dict[str, Any] | None = None

    recorder_checked: bool = False
    recorder_ok: bool | None = None
    recorder_auth_ok: bool | None = None
    recorder_latency_ms: float | None = None
    recorder_error_code: str | None = None
    recorder_error_message: str | None = None
    recorder_channels_total: int | None = None
    recorder_channels_enabled: int | None = None

    recording_status: RecordingAvailabilityStatus = RecordingAvailabilityStatus.NOT_CHECKED
    recording_reason: str | None = None
    recording_details: dict[str, Any] | None = None

    # Local precondition failure (e.g., local credential vault decryption failure) — never misblamed on remote camera
    local_error_code: str | None = None
    local_error_message: str | None = None
    keyframe_verified: bool | None = None


@dataclass(frozen=True, slots=True)
class ClassificationDecision:
    """Result of evaluating one probe outcome against prior state and hysteresis policy."""

    raw_status: DeviceHealthStatus
    effective_status: DeviceHealthStatus
    evidence_certainty: EvidenceCertainty
    reason_code: str
    sanitized_reason: str
    latency_ms: float | None
    consecutive_successes: int
    consecutive_failures: int
    state_changed: bool
    should_open_incident: bool
    should_resolve_incident: bool
    incident_severity: str | None
    consecutive_degraded: int = 0


def compute_freshness(
    checked_at: datetime | None,
    *,
    now: datetime,
    stale_threshold_seconds: int,
    stored_status: DeviceHealthStatus,
) -> dict[str, Any]:
    """Compute evidence age and whether a stored status has become stale.

    A stale HEALTHY/DEGRADED/OFFLINE record is surfaced as stale and its effective
    display status becomes UNKNOWN unless DISABLED.
    """
    now_utc = _ensure_utc(now) or datetime.now(timezone.utc)
    if stored_status == DeviceHealthStatus.DISABLED:
        return {
            "is_stale": False,
            "age_seconds": None,
            "effective_status": DeviceHealthStatus.DISABLED.value,
            "evidence_certainty": EvidenceCertainty.DEFINITIVE.value,
            "freshness_label": "disabled",
        }
    if checked_at is None:
        return {
            "is_stale": True,
            "age_seconds": None,
            "effective_status": DeviceHealthStatus.UNKNOWN.value,
            "evidence_certainty": EvidenceCertainty.NONE.value,
            "freshness_label": "never_checked",
        }

    chk_utc = _ensure_utc(checked_at)
    assert chk_utc is not None
    age_s = max(0.0, (now_utc - chk_utc).total_seconds())
    is_stale = age_s > float(stale_threshold_seconds)
    if is_stale:
        return {
            "is_stale": True,
            "age_seconds": round(age_s, 1),
            "effective_status": DeviceHealthStatus.UNKNOWN.value,
            "evidence_certainty": EvidenceCertainty.STALE.value,
            "freshness_label": "stale",
        }
    return {
        "is_stale": False,
        "age_seconds": round(age_s, 1),
        "effective_status": stored_status.value,
        "evidence_certainty": EvidenceCertainty.DEFINITIVE.value,
        "freshness_label": "fresh",
    }


def classify_probe_outcome(
    outcome: ProbeOutcome,
    *,
    previous_status: DeviceHealthStatus,
    prev_consecutive_successes: int,
    prev_consecutive_failures: int,
    has_open_incident: bool,
    policy: HealthMonitoringPolicy,
    prev_consecutive_degraded: int = 0,
) -> ClassificationDecision:
    """Classify a single probe outcome with separate degraded/offline hysteresis and atomic recovery."""
    if not outcome.is_enabled:
        return ClassificationDecision(
            raw_status=DeviceHealthStatus.DISABLED,
            effective_status=DeviceHealthStatus.DISABLED,
            evidence_certainty=EvidenceCertainty.DEFINITIVE,
            reason_code="MONITORING_DISABLED",
            sanitized_reason="Device connectivity or monitoring is explicitly disabled.",
            latency_ms=None,
            consecutive_successes=0,
            consecutive_failures=0,
            consecutive_degraded=0,
            state_changed=previous_status != DeviceHealthStatus.DISABLED,
            should_open_incident=False,
            should_resolve_incident=False,
            incident_severity=None,
        )

    if not outcome.is_configured:
        return ClassificationDecision(
            raw_status=DeviceHealthStatus.UNKNOWN,
            effective_status=DeviceHealthStatus.UNKNOWN,
            evidence_certainty=EvidenceCertainty.NONE,
            reason_code="NOT_CONFIGURED",
            sanitized_reason="Device connectivity endpoint has not been configured yet.",
            latency_ms=None,
            consecutive_successes=0,
            consecutive_failures=0,
            consecutive_degraded=0,
            state_changed=previous_status != DeviceHealthStatus.UNKNOWN,
            should_open_incident=False,
            should_resolve_incident=False,
            incident_severity=None,
        )

    # Local vault / configuration failure must never be misclassified as remote camera auth failure or OFFLINE
    if outcome.local_error_code:
        return ClassificationDecision(
            raw_status=DeviceHealthStatus.UNKNOWN,
            effective_status=DeviceHealthStatus.UNKNOWN,
            evidence_certainty=EvidenceCertainty.INCONCLUSIVE,
            reason_code=outcome.local_error_code,
            sanitized_reason=sanitize_health_message(
                outcome.local_error_message or "Local credential vault or probe configuration error."
            ),
            latency_ms=None,
            consecutive_successes=0,
            consecutive_failures=prev_consecutive_failures,
            consecutive_degraded=prev_consecutive_degraded,
            state_changed=previous_status != DeviceHealthStatus.UNKNOWN,
            should_open_incident=False,
            should_resolve_incident=False,
            incident_severity=None,
        )

    any_checked = outcome.rtsp_checked or outcome.onvif_checked or outcome.recorder_checked
    if not any_checked:
        return ClassificationDecision(
            raw_status=DeviceHealthStatus.UNKNOWN,
            effective_status=DeviceHealthStatus.UNKNOWN,
            evidence_certainty=EvidenceCertainty.INCONCLUSIVE,
            reason_code="NO_SUPPORTED_CHECKS",
            sanitized_reason="No supported connectivity probe ran for this device.",
            latency_ms=None,
            consecutive_successes=prev_consecutive_successes,
            consecutive_failures=prev_consecutive_failures,
            consecutive_degraded=prev_consecutive_degraded,
            state_changed=previous_status != DeviceHealthStatus.UNKNOWN,
            should_open_incident=False,
            should_resolve_incident=False,
            incident_severity=None,
        )

    latencies = [
        v for v in (outcome.rtsp_latency_ms, outcome.onvif_latency_ms, outcome.recorder_latency_ms)
        if v is not None
    ]
    latency_ms = round(max(latencies), 2) if latencies else None

    # Determine raw status from actual probe dimensions
    primary_ok: bool | None = None
    secondary_failed = False
    reason_code = "PROBE_OK"
    reason_text = "Bounded connectivity probe succeeded."
    certainty = EvidenceCertainty.DEFINITIVE

    if outcome.recorder_checked:
        primary_ok = outcome.recorder_ok
        if outcome.recorder_ok is False:
            reason_code = outcome.recorder_error_code or "RECORDER_UNREACHABLE"
            reason_text = sanitize_health_message(
                outcome.recorder_error_message or "Recorder API inspection failed."
            )
        else:
            reason_text = "Recorder API responded to bounded inspection."
            if outcome.recording_status == RecordingAvailabilityStatus.CHECK_FAILED:
                secondary_failed = True
                reason_code = "RECORDING_SEARCH_FAILED"
                reason_text = sanitize_health_message(
                    outcome.recording_reason or "Recorder responded, but bounded recording search failed."
                )
    elif outcome.rtsp_checked:
        primary_ok = outcome.rtsp_ok
        if outcome.rtsp_ok is False:
            reason_code = outcome.rtsp_error_code or "RTSP_PROBE_FAILED"
            reason_text = sanitize_health_message(
                outcome.rtsp_error_message or "Bounded RTSP probe failed."
            )
            # If RTSP failed but ONVIF responded -> DEGRADED rather than complete OFFLINE
            if outcome.onvif_checked and outcome.onvif_ok is True:
                secondary_failed = True
                primary_ok = None
                reason_code = outcome.rtsp_error_code or "RTSP_FAILED_ONVIF_OK"
                reason_text = sanitize_health_message(
                    f"ONVIF device service responded, but RTSP stream probe failed: {outcome.rtsp_error_message or 'unavailable'}"
                )
                certainty = EvidenceCertainty.PARTIAL
        else:
            reason_text = "Bounded RTSP stream probe succeeded."
            if outcome.onvif_checked and outcome.onvif_ok is False:
                secondary_failed = True
                reason_code = outcome.onvif_error_code or "ONVIF_CHECK_FAILED"
                reason_text = sanitize_health_message(
                    f"RTSP probe succeeded, but ONVIF check failed: {outcome.onvif_error_message or 'unavailable'}"
                )
                certainty = EvidenceCertainty.PARTIAL
    elif outcome.onvif_checked:
        primary_ok = outcome.onvif_ok
        if outcome.onvif_ok is False:
            reason_code = outcome.onvif_error_code or "ONVIF_UNREACHABLE"
            reason_text = sanitize_health_message(
                outcome.onvif_error_message or "ONVIF device service check failed."
            )
        else:
            reason_text = "ONVIF device service responded."

    # Raw classification
    if primary_ok is False:
        raw_status = DeviceHealthStatus.OFFLINE
    elif secondary_failed or (latency_ms is not None and latency_ms > policy.degraded_latency_ms):
        raw_status = DeviceHealthStatus.DEGRADED
        if not secondary_failed and latency_ms is not None and latency_ms > policy.degraded_latency_ms:
            reason_code = "HIGH_PROBE_LATENCY"
            reason_text = (
                f"Endpoint responded, but probe latency ({latency_ms:.0f} ms) exceeded "
                f"threshold ({policy.degraded_latency_ms:.0f} ms)."
            )
    elif primary_ok is True:
        raw_status = DeviceHealthStatus.HEALTHY
    else:
        raw_status = DeviceHealthStatus.UNKNOWN
        certainty = EvidenceCertainty.INCONCLUSIVE

    # Update separate degraded vs offline consecutive counters & apply atomic recovery hysteresis
    if raw_status == DeviceHealthStatus.OFFLINE:
        succ = 0
        deg = 0
        fail = prev_consecutive_failures + 1
        if fail >= policy.failure_threshold:
            effective = DeviceHealthStatus.OFFLINE
        else:
            # Below threshold: mark DEGRADED if previously HEALTHY/UNKNOWN, or retain OFFLINE if already OFFLINE
            effective = (
                DeviceHealthStatus.OFFLINE
                if previous_status == DeviceHealthStatus.OFFLINE
                else DeviceHealthStatus.DEGRADED
            )
            if effective != DeviceHealthStatus.OFFLINE:
                certainty = EvidenceCertainty.PARTIAL
                reason_text = (
                    f"{reason_text} (failure {fail}/{policy.failure_threshold} before offline transition)"
                )
    elif raw_status == DeviceHealthStatus.DEGRADED:
        # FNC-011: DEGRADED tracks consecutive_degraded separately — NEVER poisons offline consecutive_failures!
        succ = 0
        fail = 0
        deg = prev_consecutive_degraded + 1
        effective = DeviceHealthStatus.DEGRADED
    elif raw_status == DeviceHealthStatus.HEALTHY:
        fail = 0
        deg = 0
        succ = prev_consecutive_successes + 1
        # FNC-011: Require recovery_threshold consecutive successes whenever previous_status is OFFLINE
        # OR an outage incident is still OPEN (prevents HEALTHY + OPEN split state when recovery_threshold >= 3!)
        if (previous_status == DeviceHealthStatus.OFFLINE or has_open_incident) and succ < policy.recovery_threshold:
            effective = DeviceHealthStatus.DEGRADED
            certainty = EvidenceCertainty.PARTIAL
            reason_code = "RECOVERY_PENDING"
            reason_text = (
                f"Endpoint responded ({succ}/{policy.recovery_threshold} consecutive successes required for recovery)."
            )
        else:
            effective = DeviceHealthStatus.HEALTHY
    else:
        succ = prev_consecutive_successes
        fail = prev_consecutive_failures
        deg = prev_consecutive_degraded
        effective = DeviceHealthStatus.UNKNOWN

    # Incident transition decisions (debounced, atomic with recovery transition; never on UNKNOWN/DISABLED/DEGRADED)
    should_open_incident = (
        not has_open_incident
        and effective == DeviceHealthStatus.OFFLINE
        and fail >= policy.failure_threshold
    )
    should_resolve_incident = (
        has_open_incident
        and effective == DeviceHealthStatus.HEALTHY
        and succ >= policy.recovery_threshold
    )
    incident_severity = "high" if should_open_incident else None

    return ClassificationDecision(
        raw_status=raw_status,
        effective_status=effective,
        evidence_certainty=certainty,
        reason_code=reason_code,
        sanitized_reason=sanitize_health_message(reason_text),
        latency_ms=latency_ms,
        consecutive_successes=succ,
        consecutive_failures=fail,
        consecutive_degraded=deg,
        state_changed=effective != previous_status,
        should_open_incident=should_open_incident,
        should_resolve_incident=should_resolve_incident,
        incident_severity=incident_severity,
    )


def compute_outage_duration_seconds(
    started_at: datetime | None,
    resolved_at: datetime | None,
) -> tuple[float | None, bool]:
    """Compute outage duration ONLY when both endpoints exist and are monotonic."""
    if started_at is None or resolved_at is None:
        return None, True
    s = _ensure_utc(started_at)
    e = _ensure_utc(resolved_at)
    assert s is not None and e is not None
    delta = (e - s).total_seconds()
    if delta < 0:
        return None, True
    return round(delta, 2), False
