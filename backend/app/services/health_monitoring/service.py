"""F09 — Persistence, incident deduplication/recovery, retention, and authorized query service.

All query endpoints enforce authentication and scoped authorization, use batched lookups
(zero N+1), never expose credentials or raw URLs, and distinguish UNKNOWN/STALE/DISABLED
from HEALTHY honestly.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import delete, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.database.models import (
    AppSetting,
    CameraConnection,
    CameraInventory,
    DeviceHealthIncident,
    DeviceHealthObservation,
    DeviceHealthState,
    RecorderChannel,
    RecorderDevice,
    RecordingRetrievalTask,
    Site,
    SiteArea,
    User,
    WorkerLease,
)
from app.services.connectivity.state_machine import DeviceConnectionState, utcnow
from app.services.health_monitoring.classifier import (
    ClassificationDecision,
    ProbeOutcome,
    classify_probe_outcome,
    compute_freshness,
    compute_outage_duration_seconds,
)
from app.services.health_monitoring.probes import (
    DeviceProbeTarget,
    build_camera_probe_target,
    build_recorder_probe_target,
    execute_device_probe,
)
from app.services.health_monitoring.schemas import (
    CheckType,
    DEFAULT_HEALTH_PAGE_SIZE,
    DeviceHealthStatus,
    EvidenceCertainty,
    F09_POLICY_SETTING_KEY,
    F09_SCHEMA_VERSION,
    HealthMonitoringPolicy,
    HealthMonitoringPolicyUpdate,
    IncidentState,
    MAX_HEALTH_PAGE_SIZE,
    MAX_HISTORY_PAGE_SIZE,
    MAX_HISTORY_RANGE_DAYS,
    MonitoredDeviceType,
    RecordingAvailabilityStatus,
    sanitize_health_message,
    utc_iso,
)
from app.services.site_registry import record_audit


def _ensure_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


# ---------------------------------------------------------------------------
# Policy persistence (stored in existing AppSetting table)
# ---------------------------------------------------------------------------


def default_policy_from_settings() -> HealthMonitoringPolicy:
    return HealthMonitoringPolicy(
        enabled=bool(settings.health_monitoring_enabled),
        lightweight_interval_seconds=max(15, int(settings.health_lightweight_interval_seconds)),
        recorder_search_interval_seconds=max(60, int(settings.health_recorder_search_interval_seconds)),
        probe_timeout_seconds=float(settings.health_probe_timeout_seconds),
        max_concurrency=max(1, min(4, int(settings.health_max_concurrency))),
        cycle_budget_seconds=float(settings.health_cycle_budget_seconds),
    )


def get_health_policy(db: Session) -> HealthMonitoringPolicy:
    row = db.get(AppSetting, F09_POLICY_SETTING_KEY)
    base = default_policy_from_settings()
    if row is None or not isinstance(row.value, dict):
        return base
    merged = {**base.model_dump(), **row.value}
    try:
        return HealthMonitoringPolicy(**merged)
    except Exception:
        return base


def update_health_policy(
    db: Session,
    *,
    patch: HealthMonitoringPolicyUpdate,
    actor: User,
) -> HealthMonitoringPolicy:
    current = get_health_policy(db)
    merged = {**current.model_dump(), **patch.model_dump(exclude_none=True)}
    validated = HealthMonitoringPolicy(**merged)
    row = db.get(AppSetting, F09_POLICY_SETTING_KEY)
    if row is None:
        row = AppSetting(key=F09_POLICY_SETTING_KEY, value=validated.model_dump())
        db.add(row)
    else:
        row.value = validated.model_dump()
    record_audit(
        db,
        user=actor,
        action="health_monitoring.policy.updated",
        entity_type="app_setting",
        entity_id=F09_POLICY_SETTING_KEY,
        details=validated.model_dump(),
    )
    db.commit()
    return validated


# ---------------------------------------------------------------------------
# Probe result persistence, transition logging, and debounced incident lifecycle
# ---------------------------------------------------------------------------


def _is_postgres(db: Session) -> bool:
    bind = db.get_bind()
    return bool(bind is not None and bind.dialect.name == "postgresql")


def _select_health_state_locked(
    db: Session,
    *,
    device_type: str,
    device_id: str,
) -> DeviceHealthState | None:
    stmt = select(DeviceHealthState).where(
        DeviceHealthState.device_type == device_type,
        DeviceHealthState.device_id == device_id,
    )
    if _is_postgres(db):
        stmt = stmt.with_for_update()
    return db.scalar(stmt)


def _get_or_create_health_state_locked(
    db: Session,
    *,
    device_type: str,
    device_id: str,
    site_id: str | None,
    area_id: str | None,
    camera_inventory_id: str | None,
    recorder_id: str | None,
    check_source: str,
) -> DeviceHealthState:
    state = _select_health_state_locked(db, device_type=device_type, device_id=device_id)
    if state is not None:
        return state
    try:
        with db.begin_nested():
            state = DeviceHealthState(
                device_type=device_type,
                device_id=device_id,
                site_id=site_id,
                area_id=area_id,
                camera_inventory_id=camera_inventory_id,
                recorder_id=recorder_id,
                health_status=DeviceHealthStatus.UNKNOWN.value,
                evidence_certainty=EvidenceCertainty.NONE.value,
                check_source=check_source,
                consecutive_successes=0,
                consecutive_failures=0,
                consecutive_degraded=0,
                rtsp_status_json={},
                onvif_status_json={},
                recorder_status_json={},
                recording_availability_status=RecordingAvailabilityStatus.NOT_CHECKED.value,
                recording_details_json={},
            )
            db.add(state)
            db.flush()
        return state
    except IntegrityError:
        locked = _select_health_state_locked(db, device_type=device_type, device_id=device_id)
        if locked is None:
            raise
        return locked


def compute_clamped_backoff_seconds(
    *,
    consecutive_failures: int,
    policy: HealthMonitoringPolicy,
) -> float:
    """Compute exponential failure backoff strictly clamped <= 0.5 * stale_threshold_seconds.

    Prevents sustained outages from ever exceeding stale_threshold_seconds and oscillating to UNKNOWN.
    """
    mult = min(4, 2 ** min(2, max(0, int(consecutive_failures) - int(policy.failure_threshold))))
    raw_backoff = float(policy.lightweight_interval_seconds) * float(mult)
    half_stale = float(policy.stale_threshold_seconds) * 0.5
    budget_margin = max(15.0, float(policy.stale_threshold_seconds) - float(policy.cycle_budget_seconds) - 15.0)
    max_safe = max(15.0, min(half_stale, budget_margin))
    return min(raw_backoff, max_safe)


def close_open_health_incidents_for_device(
    db: Session,
    *,
    device_type: MonitoredDeviceType | str,
    device_id: str,
    reason_code: str = "RESOLVED_DEVICE_ARCHIVED",
    reason_text: str = "Device archived; open health incident automatically closed.",
) -> int:
    """Close any OPEN health incidents and mark DeviceHealthState DISABLED when a device is archived."""
    dtype = device_type.value if isinstance(device_type, MonitoredDeviceType) else str(device_type)
    now = utcnow()
    state = _select_health_state_locked(db, device_type=dtype, device_id=device_id)
    if state is not None:
        state.health_status = DeviceHealthStatus.DISABLED.value
        state.evidence_certainty = EvidenceCertainty.DEFINITIVE.value
        state.reason_code = reason_code
        state.sanitized_reason = sanitize_health_message(reason_text)
        state.backoff_until = None
        state.failure_streak_started_at = None
        state.last_transition_at = now

    open_incidents = list(
        db.scalars(
            select(DeviceHealthIncident).where(
                DeviceHealthIncident.device_type == dtype,
                DeviceHealthIncident.device_id == device_id,
                DeviceHealthIncident.state == IncidentState.OPEN.value,
            )
        ).all()
    )
    for inc in open_incidents:
        dur_s, dur_uncertain = compute_outage_duration_seconds(
            inc.first_failure_at or inc.opened_at,
            now,
        )
        inc.state = IncidentState.RESOLVED.value
        inc.resolved_at = now
        inc.duration_seconds = dur_s
        inc.duration_uncertain = dur_uncertain
        inc.resolve_sanitized_reason = sanitize_health_message(f"{reason_code}: {reason_text}")
    return len(open_incidents)


def _sync_f03_connection_state(
    db: Session,
    *,
    target: DeviceProbeTarget,
    decision: ClassificationDecision,
    now: datetime,
) -> None:
    """Propagate authoritative F09 probe outcomes into F03 CameraConnection / RecorderDevice state."""
    if decision.effective_status in {DeviceHealthStatus.UNKNOWN, DeviceHealthStatus.DISABLED}:
        return

    if decision.effective_status == DeviceHealthStatus.HEALTHY:
        mapped_state = DeviceConnectionState.ONLINE.value
    elif decision.effective_status == DeviceHealthStatus.DEGRADED:
        mapped_state = DeviceConnectionState.DEGRADED.value
    else:
        mapped_state = (
            DeviceConnectionState.AUTH_FAILED.value
            if decision.reason_code == "AUTHENTICATION_FAILED"
            else DeviceConnectionState.OFFLINE.value
        )

    if target.device_type == MonitoredDeviceType.CAMERA and target.camera_inventory_id:
        conn = db.scalar(
            select(CameraConnection).where(
                CameraConnection.camera_inventory_id == target.camera_inventory_id
            )
        )
        if conn is not None and conn.enabled:
            if conn.connection_state != mapped_state:
                conn.connection_state = mapped_state
                conn.state_updated_at = now
            conn.last_attempt_at = now
            if decision.effective_status == DeviceHealthStatus.HEALTHY:
                conn.last_success_at = now
                conn.last_seen_at = now
                conn.last_error_code = None
                conn.last_error_message = None
            else:
                conn.last_error_code = decision.reason_code
                conn.last_error_message = decision.sanitized_reason
    elif target.device_type == MonitoredDeviceType.RECORDER and target.recorder_id:
        rec = db.get(RecorderDevice, target.recorder_id)
        if rec is not None and rec.status == "ACTIVE" and rec.connection_state != "DISABLED":
            if rec.connection_state != mapped_state:
                rec.connection_state = mapped_state
                rec.state_updated_at = now
            rec.last_attempt_at = now
            if decision.effective_status == DeviceHealthStatus.HEALTHY:
                rec.last_success_at = now
                rec.last_seen_at = now
                rec.last_error_code = None
                rec.last_error_message = None
            else:
                rec.last_error_code = decision.reason_code
                rec.last_error_message = decision.sanitized_reason


def persist_probe_outcome(
    db: Session,
    *,
    target: DeviceProbeTarget,
    outcome: ProbeOutcome,
    policy: HealthMonitoringPolicy,
    trigger: str = "scheduled",
) -> tuple[DeviceHealthState, ClassificationDecision, DeviceHealthObservation | None]:
    """Upsert DeviceHealthState (row-locked), write bounded Observation log, sync F03 state, and manage Incidents."""
    state = _get_or_create_health_state_locked(
        db,
        device_type=target.device_type.value,
        device_id=target.device_id,
        site_id=target.site_id,
        area_id=target.area_id,
        camera_inventory_id=target.camera_inventory_id,
        recorder_id=target.recorder_id,
        check_source=outcome.check_type.value,
    )

    prev_status = DeviceHealthStatus(state.health_status)
    prev_failures = int(state.consecutive_failures or 0)
    prev_degraded = int(state.consecutive_degraded or 0)
    prev_last_failure_at = _ensure_utc(state.last_failure_at)
    prev_streak_start = _ensure_utc(state.failure_streak_started_at)

    open_incident = db.scalar(
        select(DeviceHealthIncident)
        .where(
            DeviceHealthIncident.device_type == target.device_type.value,
            DeviceHealthIncident.device_id == target.device_id,
            DeviceHealthIncident.state == IncidentState.OPEN.value,
        )
        .order_by(DeviceHealthIncident.opened_at.desc())
        .limit(1)
    )

    decision = classify_probe_outcome(
        outcome,
        previous_status=prev_status,
        prev_consecutive_successes=int(state.consecutive_successes or 0),
        prev_consecutive_failures=prev_failures,
        prev_consecutive_degraded=prev_degraded,
        has_open_incident=open_incident is not None,
        policy=policy,
    )

    now = _ensure_utc(outcome.checked_at) or utcnow()
    state.site_id = target.site_id
    state.area_id = target.area_id
    state.health_status = decision.effective_status.value
    state.evidence_certainty = decision.evidence_certainty.value
    state.check_source = outcome.check_type.value
    state.reason_code = decision.reason_code
    state.sanitized_reason = decision.sanitized_reason
    state.consecutive_successes = decision.consecutive_successes
    state.consecutive_failures = decision.consecutive_failures
    state.consecutive_degraded = decision.consecutive_degraded
    state.last_latency_ms = decision.latency_ms
    state.checked_at = now
    if trigger == "manual":
        state.last_manual_check_at = now
    if outcome.keyframe_verified is not None:
        state.last_keyframe_checked_at = now

    if decision.raw_status == DeviceHealthStatus.HEALTHY:
        state.last_success_at = now
        state.backoff_until = None
        state.failure_streak_started_at = None
    elif decision.raw_status == DeviceHealthStatus.OFFLINE:
        if prev_failures == 0 or prev_streak_start is None:
            state.failure_streak_started_at = prev_last_failure_at if (prev_failures > 0 and prev_last_failure_at) else now
        state.last_failure_at = now
        # FNC-011: Clamped exponential backoff strictly <= 0.5 * stale_threshold_seconds (never oscillates to UNKNOWN!)
        if decision.consecutive_failures >= policy.failure_threshold:
            backoff_s = compute_clamped_backoff_seconds(
                consecutive_failures=decision.consecutive_failures,
                policy=policy,
            )
            state.backoff_until = now + timedelta(seconds=backoff_s)
    elif decision.raw_status == DeviceHealthStatus.DEGRADED:
        state.last_failure_at = now
        state.backoff_until = None

    if decision.state_changed:
        state.last_transition_at = now

    if outcome.rtsp_checked:
        state.rtsp_status_json = {
            "ok": outcome.rtsp_ok,
            "latency_ms": outcome.rtsp_latency_ms,
            "error_code": outcome.rtsp_error_code,
            "error_message": sanitize_health_message(outcome.rtsp_error_message),
            "metadata": outcome.rtsp_metadata or {},
            "keyframe_verified": outcome.keyframe_verified,
            "checked_at": utc_iso(now),
        }
    if outcome.onvif_checked:
        state.onvif_status_json = {
            "ok": outcome.onvif_ok,
            "latency_ms": outcome.onvif_latency_ms,
            "error_code": outcome.onvif_error_code,
            "error_message": sanitize_health_message(outcome.onvif_error_message),
            "capabilities": outcome.onvif_capabilities or {},
            "checked_at": utc_iso(now),
        }
    if outcome.recorder_checked or target.device_type == MonitoredDeviceType.RECORDER:
        state.recorder_status_json = {
            "checked": outcome.recorder_checked,
            "ok": outcome.recorder_ok,
            "auth_ok": outcome.recorder_auth_ok,
            "latency_ms": outcome.recorder_latency_ms,
            "error_code": outcome.recorder_error_code,
            "error_message": sanitize_health_message(outcome.recorder_error_message),
            "channels_total": outcome.recorder_channels_total,
            "channels_enabled": outcome.recorder_channels_enabled,
            "checked_at": utc_iso(now),
        }
    if outcome.recording_status != RecordingAvailabilityStatus.NOT_CHECKED or state.recording_availability_status == RecordingAvailabilityStatus.NOT_CHECKED.value:
        state.recording_availability_status = outcome.recording_status.value
        if outcome.recording_status != RecordingAvailabilityStatus.NOT_CHECKED:
            state.recording_checked_at = now
        state.recording_details_json = {
            "reason": sanitize_health_message(outcome.recording_reason),
            **(outcome.recording_details or {}),
        }

    # Compact observation persistence: always write on transitions, manual checks, failures,
    # or when heartbeat interval has elapsed (avoids noisy write amplification for steady healthy polls).
    last_hb = _ensure_utc(state.last_heartbeat_persisted_at)
    heartbeat_due = (
        last_hb is None
        or (now - last_hb).total_seconds() >= float(policy.heartbeat_persist_interval_seconds)
    )
    should_persist_obs = (
        decision.state_changed
        or trigger == "manual"
        or decision.raw_status in {DeviceHealthStatus.OFFLINE, DeviceHealthStatus.DEGRADED}
        or outcome.local_error_code is not None
        or heartbeat_due
    )
    obs: DeviceHealthObservation | None = None
    if should_persist_obs:
        obs = DeviceHealthObservation(
            device_type=target.device_type.value,
            device_id=target.device_id,
            site_id=target.site_id,
            area_id=target.area_id,
            camera_inventory_id=target.camera_inventory_id,
            recorder_id=target.recorder_id,
            check_type=outcome.check_type.value,
            trigger=trigger,
            health_status=decision.effective_status.value,
            previous_status=prev_status.value,
            is_transition=decision.state_changed,
            evidence_certainty=decision.evidence_certainty.value,
            reason_code=decision.reason_code,
            sanitized_reason=decision.sanitized_reason,
            latency_ms=decision.latency_ms,
            details_json={
                "rtsp_ok": outcome.rtsp_ok,
                "onvif_ok": outcome.onvif_ok,
                "recorder_ok": outcome.recorder_ok,
                "recording_status": outcome.recording_status.value,
                "keyframe_verified": outcome.keyframe_verified,
                "consecutive_failures": decision.consecutive_failures,
                "consecutive_degraded": decision.consecutive_degraded,
                "consecutive_successes": decision.consecutive_successes,
            },
            checked_at=now,
        )
        db.add(obs)
        state.last_heartbeat_persisted_at = now

    # Debounced incident lifecycle (guarded by row lock + partial unique index uq_device_health_open_incident)
    if decision.should_open_incident and open_incident is None:
        first_fail_ts = _ensure_utc(state.failure_streak_started_at) or prev_last_failure_at or now
        inc = DeviceHealthIncident(
            device_type=target.device_type.value,
            device_id=target.device_id,
            site_id=target.site_id,
            area_id=target.area_id,
            camera_inventory_id=target.camera_inventory_id,
            recorder_id=target.recorder_id,
            check_type=outcome.check_type.value,
            severity=decision.incident_severity or "high",
            state=IncidentState.OPEN.value,
            opened_at=now,
            first_failure_at=first_fail_ts,
            failure_count=decision.consecutive_failures,
            recovery_count=0,
            open_reason_code=decision.reason_code,
            open_sanitized_reason=decision.sanitized_reason,
        )
        try:
            with db.begin_nested():
                db.add(inc)
                db.flush()
        except IntegrityError:
            # Concurrent probe already opened the single allowed OPEN incident for this device
            pass
    elif open_incident is not None:
        if decision.should_resolve_incident:
            dur_s, dur_uncertain = compute_outage_duration_seconds(
                open_incident.first_failure_at or open_incident.opened_at,
                now,
            )
            open_incident.state = IncidentState.RESOLVED.value
            open_incident.resolved_at = now
            open_incident.duration_seconds = dur_s
            open_incident.duration_uncertain = dur_uncertain
            open_incident.recovery_count = decision.consecutive_successes
            open_incident.resolve_sanitized_reason = decision.sanitized_reason
        elif decision.raw_status in {DeviceHealthStatus.OFFLINE, DeviceHealthStatus.DEGRADED}:
            open_incident.failure_count = int(open_incident.failure_count or 0) + 1

    # FNC-011: Keep F03 CameraConnection / RecorderDevice connection_state synchronized with F09 health
    _sync_f03_connection_state(db, target=target, decision=decision, now=now)

    db.commit()
    return state, decision, obs


def prune_expired_health_observations(db: Session, *, retention_days: int) -> int:
    """Conservatively prune old non-transition observations older than retention_days."""
    cutoff = utcnow() - timedelta(days=max(1, int(retention_days)))
    res = db.execute(
        delete(DeviceHealthObservation).where(
            DeviceHealthObservation.checked_at < cutoff,
            DeviceHealthObservation.is_transition.is_(False),
        )
    )
    db.commit()
    return int(res.rowcount or 0)


# ---------------------------------------------------------------------------
# Manual bounded check (permission-protected & per-device rate-limited)
# ---------------------------------------------------------------------------


class RateLimitExceededError(RuntimeError):
    """Raised when a manual device health check violates per-device cooldown."""


def run_manual_device_health_check(
    db: Session,
    *,
    device_type: MonitoredDeviceType,
    device_id: str,
    actor: User,
    include_onvif: bool = True,
    include_recording_search: bool = False,
    verify_keyframe: bool = False,
    recording_window_minutes: int = 60,
    rtsp_probe_fn: Any = None,
    onvif_transport_fn: Any = None,
) -> dict[str, Any]:
    """Execute one bounded on-demand F03 probe on a registered device and persist result."""
    policy = get_health_policy(db)
    now = utcnow()

    if device_type == MonitoredDeviceType.CAMERA:
        cam = db.get(CameraInventory, device_id)
        if cam is None:
            raise LookupError("Registered camera not found.")
        from app.core.tenancy import assert_site_access

        assert_site_access(db, actor, cam.site_id)
        target = build_camera_probe_target(db, cam)
    else:
        rec = db.get(RecorderDevice, device_id)
        if rec is None:
            raise LookupError("Registered recorder not found.")
        from app.core.tenancy import assert_site_access

        assert_site_access(db, actor, rec.site_id)
        target = build_recorder_probe_target(db, rec)

    # FNC-011: Lock state row and persist cooldown timestamp BEFORE network probing to stop burst bypasses
    existing = _get_or_create_health_state_locked(
        db,
        device_type=device_type.value,
        device_id=device_id,
        site_id=target.site_id,
        area_id=target.area_id,
        camera_inventory_id=target.camera_inventory_id,
        recorder_id=target.recorder_id,
        check_source=CheckType.COMBINED.value,
    )
    if existing.last_manual_check_at is not None:
        last_m = _ensure_utc(existing.last_manual_check_at)
        assert last_m is not None
        elapsed = (now - last_m).total_seconds()
        if elapsed < float(policy.manual_check_cooldown_seconds):
            wait_s = int(max(1, round(policy.manual_check_cooldown_seconds - elapsed)))
            db.rollback()
            raise RateLimitExceededError(
                f"Manual check rate-limited for this device. Wait {wait_s}s before retrying."
            )

    existing.last_manual_check_at = now

    # Audit manual check request and commit cooldown reservation before network call
    record_audit(
        db,
        user=actor,
        action="health_monitoring.manual_check",
        entity_type=device_type.value.lower(),
        entity_id=device_id,
        details={
            "include_onvif": include_onvif,
            "include_recording_search": include_recording_search,
            "verify_keyframe": verify_keyframe,
        },
    )
    db.commit()

    probe_kwargs: dict[str, Any] = {
        "timeout_seconds": policy.probe_timeout_seconds,
        "include_onvif": include_onvif,
        "include_recording_search": include_recording_search,
        "recording_window_minutes": recording_window_minutes,
        "verify_keyframe": verify_keyframe,
        "onvif_transport_fn": onvif_transport_fn,
    }
    if rtsp_probe_fn is not None:
        probe_kwargs["rtsp_probe_fn"] = rtsp_probe_fn

    outcome = execute_device_probe(target, **probe_kwargs)
    persist_probe_outcome(
        db,
        target=target,
        outcome=outcome,
        policy=policy,
        trigger="manual",
    )
    return get_device_health_detail(
        db,
        device_id=device_id,
        device_type=device_type,
        user=actor,
    )


# ---------------------------------------------------------------------------
# Authorized Read Queries (Summary, Device List, Detail, History, Incidents)
# ---------------------------------------------------------------------------


def _serialize_device_health_row(
    *,
    device_type: MonitoredDeviceType,
    device_id: str,
    name: str,
    code: str | None,
    site_id: str | None,
    site_name: str | None,
    area_id: str | None,
    area_name: str | None,
    is_enabled: bool,
    is_configured: bool,
    supported_checks: list[str],
    state: DeviceHealthState | None,
    open_incident_id: str | None,
    policy: HealthMonitoringPolicy,
    now: datetime,
) -> dict[str, Any]:
    if not is_enabled:
        stored = DeviceHealthStatus.DISABLED
        reason_code = "MONITORING_DISABLED"
        reason = "Device or connectivity monitoring is disabled."
    elif state is None:
        stored = DeviceHealthStatus.UNKNOWN
        reason_code = "NOT_CONFIGURED" if not is_configured else "NOT_CHECKED"
        reason = (
            "Device connectivity endpoint is not configured."
            if not is_configured
            else "No health probe has completed yet."
        )
    else:
        stored = DeviceHealthStatus(state.health_status)
        reason_code = state.reason_code or "NONE"
        reason = sanitize_health_message(state.sanitized_reason)

    fresh = compute_freshness(
        state.checked_at if state else None,
        now=now,
        stale_threshold_seconds=policy.stale_threshold_seconds,
        stored_status=stored,
    )

    return {
        "device_type": device_type.value,
        "device_id": device_id,
        "name": name,
        "code": code,
        "site_id": site_id,
        "site_name": site_name,
        "area_id": area_id,
        "area_name": area_name,
        "is_enabled": is_enabled,
        "is_configured": is_configured,
        "stored_status": stored.value,
        "effective_status": fresh["effective_status"],
        "is_stale": fresh["is_stale"],
        "freshness_label": fresh["freshness_label"],
        "evidence_age_seconds": fresh["age_seconds"],
        "evidence_certainty": fresh["evidence_certainty"] if fresh["is_stale"] else (
            state.evidence_certainty if state else EvidenceCertainty.NONE.value
        ),
        "check_source": state.check_source if state else "NONE",
        "reason_code": reason_code,
        "sanitized_reason": reason,
        "checked_at": utc_iso(state.checked_at) if state else None,
        "last_success_at": utc_iso(state.last_success_at) if state else None,
        "last_failure_at": utc_iso(state.last_failure_at) if state else None,
        "last_transition_at": utc_iso(state.last_transition_at) if state else None,
        "last_latency_ms": state.last_latency_ms if state else None,
        "consecutive_successes": int(state.consecutive_successes) if state else 0,
        "consecutive_failures": int(state.consecutive_failures) if state else 0,
        "consecutive_degraded": int(getattr(state, "consecutive_degraded", 0) or 0) if state else 0,
        "deferred_count": int(state.deferred_count) if state else 0,
        "supported_checks": supported_checks,
        "recording_availability_status": (
            state.recording_availability_status
            if state
            else (
                RecordingAvailabilityStatus.NOT_CHECKED.value
                if device_type == MonitoredDeviceType.RECORDER
                else RecordingAvailabilityStatus.NOT_SUPPORTED.value
            )
        ),
        "open_incident_id": open_incident_id,
    }


def _load_all_authorized_devices(
    db: Session,
    *,
    site_id: str | None = None,
    area_id: str | None = None,
    device_type: MonitoredDeviceType | None = None,
    policy: HealthMonitoringPolicy,
    now: datetime,
    user: User | None = None,
) -> list[dict[str, Any]]:
    """Batched load of registered cameras and recorders joined with F09 health states (zero N+1)."""
    sites_map = {s.id: s.name for s in db.scalars(select(Site)).all()}
    areas_map = {a.id: a.name for a in db.scalars(select(SiteArea)).all()}

    states = list(db.scalars(select(DeviceHealthState)).all())
    state_by_key = {(s.device_type, s.device_id): s for s in states}

    open_incs = list(
        db.scalars(
            select(DeviceHealthIncident).where(DeviceHealthIncident.state == IncidentState.OPEN.value)
        ).all()
    )
    inc_by_key = {(i.device_type, i.device_id): i.id for i in open_incs}

    rows: list[dict[str, Any]] = []

    if device_type in (None, MonitoredDeviceType.CAMERA):
        cam_conds = [CameraInventory.status == "ACTIVE"]
        if site_id:
            cam_conds.append(CameraInventory.site_id == site_id)
        if area_id:
            cam_conds.append(CameraInventory.area_id == area_id)
        if user is not None:
            from app.core.tenancy import site_scope_sql_condition

            sc = site_scope_sql_condition(CameraInventory.site_id, user, allow_null=False)
            if sc is not None:
                cam_conds.append(sc)
        cams = list(
            db.scalars(select(CameraInventory).where(*cam_conds).order_by(CameraInventory.name.asc())).all()
        )
        cam_ids = [c.id for c in cams]
        conns = (
            {
                cc.camera_inventory_id: cc
                for cc in db.scalars(
                    select(CameraConnection).where(CameraConnection.camera_inventory_id.in_(cam_ids))
                ).all()
            }
            if cam_ids
            else {}
        )
        for cam in cams:
            cc = conns.get(cam.id)
            is_cfg = cc is not None and bool(cc.host)
            is_en = cam.status == "ACTIVE" and (True if cc is None else bool(cc.enabled))
            checks: list[str] = []
            if is_cfg and cc is not None:
                checks.append("RTSP")
                if cc.protocol_mode == "ONVIF" or cc.onvif_port is not None:
                    checks.append("ONVIF")
            rows.append(
                _serialize_device_health_row(
                    device_type=MonitoredDeviceType.CAMERA,
                    device_id=cam.id,
                    name=cam.name,
                    code=cam.code,
                    site_id=cam.site_id,
                    site_name=sites_map.get(cam.site_id),
                    area_id=cam.area_id,
                    area_name=areas_map.get(cam.area_id or ""),
                    is_enabled=is_en,
                    is_configured=is_cfg,
                    supported_checks=checks,
                    state=state_by_key.get((MonitoredDeviceType.CAMERA.value, cam.id)),
                    open_incident_id=inc_by_key.get((MonitoredDeviceType.CAMERA.value, cam.id)),
                    policy=policy,
                    now=now,
                )
            )

    if device_type in (None, MonitoredDeviceType.RECORDER) and not area_id:
        rec_conds = [RecorderDevice.status == "ACTIVE"]
        if site_id:
            rec_conds.append(RecorderDevice.site_id == site_id)
        if user is not None:
            from app.core.tenancy import site_scope_sql_condition

            sc = site_scope_sql_condition(RecorderDevice.site_id, user, allow_null=False)
            if sc is not None:
                rec_conds.append(sc)
        recs = list(
            db.scalars(select(RecorderDevice).where(*rec_conds).order_by(RecorderDevice.name.asc())).all()
        )
        for rec in recs:
            is_cfg = bool(rec.host)
            is_en = rec.status == "ACTIVE" and rec.connection_state != "DISABLED"
            checks = []
            if is_cfg:
                if rec.protocol_mode != "RTSP_CHANNELS_ONLY":
                    checks.append("RECORDER_API")
                    checks.append("RECORDING_SEARCH")
            rows.append(
                _serialize_device_health_row(
                    device_type=MonitoredDeviceType.RECORDER,
                    device_id=rec.id,
                    name=rec.name,
                    code=rec.code,
                    site_id=rec.site_id,
                    site_name=sites_map.get(rec.site_id),
                    area_id=None,
                    area_name=None,
                    is_enabled=is_en,
                    is_configured=is_cfg,
                    supported_checks=checks,
                    state=state_by_key.get((MonitoredDeviceType.RECORDER.value, rec.id)),
                    open_incident_id=inc_by_key.get((MonitoredDeviceType.RECORDER.value, rec.id)),
                    policy=policy,
                    now=now,
                )
            )

    return rows


def get_health_meta(db: Session, *, worker_status: dict[str, Any] | None = None) -> dict[str, Any]:
    sites = [
        {"id": s.id, "name": s.name, "code": s.code}
        for s in db.scalars(select(Site).where(Site.status == "ACTIVE").order_by(Site.name.asc())).all()
    ]
    areas = [
        {"id": a.id, "site_id": a.site_id, "name": a.name}
        for a in db.scalars(select(SiteArea).where(SiteArea.status == "ACTIVE").order_by(SiteArea.name.asc())).all()
    ]
    policy = get_health_policy(db)

    merged_worker = dict(worker_status or {"running": False})
    try:
        lease = db.get(WorkerLease, "f09_health_monitor")
        if lease is not None:
            now = utcnow()
            exp = _ensure_utc(lease.expires_at)
            leader_active = bool(exp is not None and exp > now)
            merged_worker["cluster_leader_active"] = leader_active
            merged_worker["lease_holder_id"] = lease.holder_id
            merged_worker["lease_expires_at"] = utc_iso(lease.expires_at)
            merged_worker["lease_heartbeat_at"] = utc_iso(lease.heartbeat_at)
            merged_worker["cluster_cycles_completed"] = int(lease.cycles_completed or 0)
            merged_worker["cluster_last_cycle_at"] = utc_iso(lease.last_cycle_at)
            if leader_active:
                merged_worker["running"] = True
                merged_worker["cycles_completed"] = max(
                    int(merged_worker.get("cycles_completed") or 0),
                    int(lease.cycles_completed or 0),
                )
    except Exception:
        pass

    return {
        "schema_version": F09_SCHEMA_VERSION,
        "sites": sites,
        "areas": areas,
        "device_types": [t.value for t in MonitoredDeviceType],
        "health_statuses": [s.value for s in DeviceHealthStatus],
        "recording_statuses": [r.value for r in RecordingAvailabilityStatus],
        "policy": policy.model_dump(),
        "worker": merged_worker,
        "disclosures": [
            "Missing, unconfigured, or stale evidence is classified as UNKNOWN — never HEALTHY.",
            "A successful bounded RTSP probe does not prove continuous video quality or recording storage.",
            "Health probes use bounded FFprobe/ONVIF/recorder checks (with periodic keyframe decode verification) and never consume F03/F04 preview decoder slots.",
            "Operational health incidents are strictly separate from AI detections and model-proposed safety events.",
        ],
    }


def get_health_summary(
    db: Session,
    *,
    site_id: str | None = None,
    area_id: str | None = None,
    user: User | None = None,
) -> dict[str, Any]:
    now = utcnow()
    policy = get_health_policy(db)
    devices = _load_all_authorized_devices(
        db, site_id=site_id, area_id=area_id, policy=policy, now=now, user=user
    )

    counts = {s.value: 0 for s in DeviceHealthStatus}
    stale_count = 0
    cameras_count = 0
    recorders_count = 0
    open_incidents_count = 0
    rec_avail_counts: dict[str, int] = {}

    for d in devices:
        counts[d["effective_status"]] = counts.get(d["effective_status"], 0) + 1
        if d["is_stale"] and d["effective_status"] != DeviceHealthStatus.DISABLED.value:
            stale_count += 1
        if d["device_type"] == MonitoredDeviceType.CAMERA.value:
            cameras_count += 1
        else:
            recorders_count += 1
            ra = d["recording_availability_status"]
            rec_avail_counts[ra] = rec_avail_counts.get(ra, 0) + 1
        if d["open_incident_id"]:
            open_incidents_count += 1

    return {
        "schema_version": F09_SCHEMA_VERSION,
        "as_of_utc": utc_iso(now),
        "stale_threshold_seconds": policy.stale_threshold_seconds,
        "total_devices": len(devices),
        "cameras_total": cameras_count,
        "recorders_total": recorders_count,
        "counts": counts,
        "stale_count": stale_count,
        "open_incidents_count": open_incidents_count,
        "recorder_recording_availability": rec_avail_counts,
        "point_in_time_notice": "Summary reflects latest bounded probe status at report time; it is NOT continuous historical uptime percentage.",
    }


def list_device_health(
    db: Session,
    *,
    site_id: str | None = None,
    area_id: str | None = None,
    device_type: MonitoredDeviceType | None = None,
    status: DeviceHealthStatus | None = None,
    stale_only: bool = False,
    limit: int = DEFAULT_HEALTH_PAGE_SIZE,
    offset: int = 0,
    user: User | None = None,
) -> dict[str, Any]:
    now = utcnow()
    policy = get_health_policy(db)
    rows = _load_all_authorized_devices(
        db, site_id=site_id, area_id=area_id, device_type=device_type, policy=policy, now=now, user=user
    )
    if status is not None:
        rows = [r for r in rows if r["effective_status"] == status.value]
    if stale_only:
        rows = [r for r in rows if r["is_stale"]]

    total = len(rows)
    lim = max(1, min(MAX_HEALTH_PAGE_SIZE, int(limit)))
    off = max(0, int(offset))
    return {
        "items": rows[off : off + lim],
        "total": total,
        "limit": lim,
        "offset": off,
        "as_of_utc": utc_iso(now),
    }


def get_device_health_detail(
    db: Session,
    *,
    device_id: str,
    device_type: MonitoredDeviceType | None = None,
    user: User | None = None,
) -> dict[str, Any]:
    """Return full sanitized health dimensions, channels, recent history, and incidents for one device."""
    now = utcnow()
    policy = get_health_policy(db)

    cam: CameraInventory | None = None
    rec: RecorderDevice | None = None
    if device_type in (None, MonitoredDeviceType.CAMERA):
        cam = db.get(CameraInventory, device_id)
    if cam is None and device_type in (None, MonitoredDeviceType.RECORDER):
        rec = db.get(RecorderDevice, device_id)
    if cam is None and rec is None:
        raise LookupError("Monitored device not found.")
    if user is not None:
        from app.core.tenancy import assert_site_access

        target_site_id = cam.site_id if cam is not None else (rec.site_id if rec is not None else None)
        assert_site_access(db, user, target_site_id)

    resolved_type = MonitoredDeviceType.CAMERA if cam is not None else MonitoredDeviceType.RECORDER
    all_rows = _load_all_authorized_devices(db, device_type=resolved_type, policy=policy, now=now, user=user)
    row = next((r for r in all_rows if r["device_id"] == device_id), None)
    if row is None:
        raise LookupError("Monitored device is archived or unavailable.")

    state = db.scalar(
        select(DeviceHealthState).where(
            DeviceHealthState.device_type == resolved_type.value,
            DeviceHealthState.device_id == device_id,
        )
    )
    recent_obs = list(
        db.scalars(
            select(DeviceHealthObservation)
            .where(
                DeviceHealthObservation.device_type == resolved_type.value,
                DeviceHealthObservation.device_id == device_id,
            )
            .order_by(DeviceHealthObservation.checked_at.desc())
            .limit(30)
        ).all()
    )
    incidents = list(
        db.scalars(
            select(DeviceHealthIncident)
            .where(
                DeviceHealthIncident.device_type == resolved_type.value,
                DeviceHealthIncident.device_id == device_id,
            )
            .order_by(DeviceHealthIncident.opened_at.desc())
            .limit(20)
        ).all()
    )

    channels_info: list[dict[str, Any]] = []
    retrieval_tasks: list[dict[str, Any]] = []
    if rec is not None:
        channels = list(
            db.scalars(
                select(RecorderChannel)
                .where(RecorderChannel.recorder_id == rec.id)
                .order_by(RecorderChannel.channel_number.asc())
            ).all()
        )
        channels_info = [
            {
                "id": ch.id,
                "channel_number": ch.channel_number,
                "channel_id": ch.channel_id,
                "name": ch.name,
                "enabled": ch.enabled,
                "recording_support": ch.recording_support,
                "mapped_camera_inventory_id": ch.camera_inventory_id,
            }
            for ch in channels
        ]
        tasks = list(
            db.scalars(
                select(RecordingRetrievalTask)
                .where(RecordingRetrievalTask.recorder_id == rec.id)
                .order_by(RecordingRetrievalTask.created_at.desc())
                .limit(10)
            ).all()
        )
        retrieval_tasks = [
            {
                "id": t.id,
                "state": t.state,
                "start_time_utc": utc_iso(t.start_time_utc),
                "end_time_utc": utc_iso(t.end_time_utc),
                "bytes_downloaded": t.bytes_downloaded,
                "sha256_verified": bool(t.sha256),
                "error_code": t.error_code,
                "error_message": sanitize_health_message(t.error_message),
                "completed_at": utc_iso(t.completed_at),
            }
            for t in tasks
        ]

    return {
        **row,
        "dimensions": {
            "rtsp": dict(state.rtsp_status_json or {}) if state else {"checked": False},
            "onvif": dict(state.onvif_status_json or {}) if state else {"checked": False},
            "recorder": dict(state.recorder_status_json or {}) if state else {"checked": False},
            "recording_availability": {
                "status": state.recording_availability_status if state else row["recording_availability_status"],
                "checked_at": utc_iso(state.recording_checked_at) if state else None,
                "details": dict(state.recording_details_json or {}) if state else {},
            },
        },
        "recorder_channels": channels_info,
        "recent_retrieval_tasks": retrieval_tasks,
        "recent_observations": [_serialize_observation(o) for o in recent_obs],
        "incidents": [_serialize_incident(i) for i in incidents],
        "policy_thresholds": {
            "failure_threshold": policy.failure_threshold,
            "recovery_threshold": policy.recovery_threshold,
            "stale_threshold_seconds": policy.stale_threshold_seconds,
            "degraded_latency_ms": policy.degraded_latency_ms,
            "manual_check_cooldown_seconds": policy.manual_check_cooldown_seconds,
        },
    }


def _serialize_observation(obs: DeviceHealthObservation) -> dict[str, Any]:
    return {
        "id": obs.id,
        "device_type": obs.device_type,
        "device_id": obs.device_id,
        "check_type": obs.check_type,
        "trigger": obs.trigger,
        "health_status": obs.health_status,
        "previous_status": obs.previous_status,
        "is_transition": obs.is_transition,
        "evidence_certainty": obs.evidence_certainty,
        "reason_code": obs.reason_code,
        "sanitized_reason": sanitize_health_message(obs.sanitized_reason),
        "latency_ms": obs.latency_ms,
        "details": dict(obs.details_json or {}),
        "checked_at": utc_iso(obs.checked_at),
    }


def _serialize_incident(inc: DeviceHealthIncident) -> dict[str, Any]:
    return {
        "id": inc.id,
        "device_type": inc.device_type,
        "device_id": inc.device_id,
        "site_id": inc.site_id,
        "area_id": inc.area_id,
        "check_type": inc.check_type,
        "severity": inc.severity,
        "state": inc.state,
        "opened_at": utc_iso(inc.opened_at),
        "first_failure_at": utc_iso(inc.first_failure_at),
        "resolved_at": utc_iso(inc.resolved_at),
        "duration_seconds": inc.duration_seconds,
        "duration_uncertain": inc.duration_uncertain,
        "failure_count": inc.failure_count,
        "recovery_count": inc.recovery_count,
        "open_reason_code": inc.open_reason_code,
        "open_sanitized_reason": sanitize_health_message(inc.open_sanitized_reason),
        "resolve_sanitized_reason": sanitize_health_message(inc.resolve_sanitized_reason),
    }


def get_device_health_history(
    db: Session,
    *,
    device_id: str,
    device_type: MonitoredDeviceType | None = None,
    from_time: datetime | None = None,
    to_time: datetime | None = None,
    transitions_only: bool = False,
    limit: int = 50,
    offset: int = 0,
    user: User | None = None,
) -> dict[str, Any]:
    cam = db.get(CameraInventory, device_id) if device_type in (None, MonitoredDeviceType.CAMERA) else None
    rec = db.get(RecorderDevice, device_id) if (cam is None and device_type in (None, MonitoredDeviceType.RECORDER)) else None
    if cam is None and rec is None:
        raise LookupError("Monitored device not found.")
    if user is not None:
        from app.core.tenancy import assert_site_access

        assert_site_access(db, user, cam.site_id if cam is not None else rec.site_id)
    resolved_type = MonitoredDeviceType.CAMERA if cam is not None else MonitoredDeviceType.RECORDER

    if from_time and to_time:
        f_utc = _ensure_utc(from_time)
        t_utc = _ensure_utc(to_time)
        assert f_utc is not None and t_utc is not None
        if f_utc > t_utc:
            raise ValueError("from_time must be <= to_time.")
        if (t_utc - f_utc).total_seconds() > MAX_HISTORY_RANGE_DAYS * 86400:
            raise ValueError(f"History window cannot exceed {MAX_HISTORY_RANGE_DAYS} days.")

    conds: list[Any] = [
        DeviceHealthObservation.device_type == resolved_type.value,
        DeviceHealthObservation.device_id == device_id,
    ]
    if from_time:
        conds.append(DeviceHealthObservation.checked_at >= _ensure_utc(from_time))
    if to_time:
        conds.append(DeviceHealthObservation.checked_at <= _ensure_utc(to_time))
    if transitions_only:
        conds.append(DeviceHealthObservation.is_transition.is_(True))

    lim = max(1, min(MAX_HISTORY_PAGE_SIZE, int(limit)))
    off = max(0, int(offset))
    total = int(db.scalar(select(func.count(DeviceHealthObservation.id)).where(*conds)) or 0)
    rows = list(
        db.scalars(
            select(DeviceHealthObservation)
            .where(*conds)
            .order_by(DeviceHealthObservation.checked_at.desc())
            .offset(off)
            .limit(lim)
        ).all()
    )
    return {
        "device_type": resolved_type.value,
        "device_id": device_id,
        "items": [_serialize_observation(r) for r in rows],
        "total": total,
        "limit": lim,
        "offset": off,
    }


def list_health_incidents(
    db: Session,
    *,
    site_id: str | None = None,
    device_type: MonitoredDeviceType | None = None,
    device_id: str | None = None,
    state: IncidentState | None = None,
    limit: int = DEFAULT_HEALTH_PAGE_SIZE,
    offset: int = 0,
    user: User | None = None,
) -> dict[str, Any]:
    conds: list[Any] = []
    if user is not None:
        from app.core.tenancy import site_scope_sql_condition

        sc = site_scope_sql_condition(DeviceHealthIncident.site_id, user, allow_null=False)
        if sc is not None:
            conds.append(sc)
    if site_id:
        conds.append(DeviceHealthIncident.site_id == site_id)
    if device_type:
        conds.append(DeviceHealthIncident.device_type == device_type.value)
    if device_id:
        conds.append(DeviceHealthIncident.device_id == device_id)
    if state:
        conds.append(DeviceHealthIncident.state == state.value)

    lim = max(1, min(MAX_HEALTH_PAGE_SIZE, int(limit)))
    off = max(0, int(offset))
    total = int(db.scalar(select(func.count(DeviceHealthIncident.id)).where(*conds)) or 0)
    rows = list(
        db.scalars(
            select(DeviceHealthIncident)
            .where(*conds)
            .order_by(DeviceHealthIncident.opened_at.desc())
            .offset(off)
            .limit(lim)
        ).all()
    )

    # Batch enrich device names & site names (zero N+1)
    cam_ids = {r.camera_inventory_id for r in rows if r.camera_inventory_id}
    rec_ids = {r.recorder_id for r in rows if r.recorder_id}
    site_ids = {r.site_id for r in rows if r.site_id}

    cam_names = (
        {c.id: c.name for c in db.scalars(select(CameraInventory).where(CameraInventory.id.in_(cam_ids))).all()}
        if cam_ids
        else {}
    )
    rec_names = (
        {r.id: r.name for r in db.scalars(select(RecorderDevice).where(RecorderDevice.id.in_(rec_ids))).all()}
        if rec_ids
        else {}
    )
    site_names = (
        {s.id: s.name for s in db.scalars(select(Site).where(Site.id.in_(site_ids))).all()}
        if site_ids
        else {}
    )

    items = []
    for inc in rows:
        d = _serialize_incident(inc)
        d["device_name"] = (
            cam_names.get(inc.camera_inventory_id or "")
            or rec_names.get(inc.recorder_id or "")
            or inc.device_id
        )
        d["site_name"] = site_names.get(inc.site_id or "")
        items.append(d)

    return {"items": items, "total": total, "limit": lim, "offset": off}
