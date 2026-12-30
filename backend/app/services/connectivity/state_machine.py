"""F03 device connection state machine, capability certainty, and sanitized error codes."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import StrEnum


class DeviceConnectionState(StrEnum):
    NOT_CONFIGURED = "NOT_CONFIGURED"
    DISCOVERED = "DISCOVERED"
    CONFIGURED = "CONFIGURED"
    CONNECTING = "CONNECTING"
    ONLINE = "ONLINE"
    DEGRADED = "DEGRADED"
    OFFLINE = "OFFLINE"
    AUTH_FAILED = "AUTH_FAILED"
    UNSUPPORTED = "UNSUPPORTED"
    ERROR = "ERROR"
    DISABLED = "DISABLED"


class CapabilityEvidenceLevel(StrEnum):
    """Explicit separation between operator claims, self-reported device strings, and VIMAS verification."""

    UNKNOWN = "UNKNOWN"
    OPERATOR_DECLARED = "operator_declared"
    PROTOCOL_DETECTED = "protocol_detected"
    SERVICE_RESPONDED = "service_responded"
    PROFILE_REPORTED_BY_DEVICE = "profile_reported_by_device"
    TESTED_BY_VIMAS = "tested_by_vimas"
    PROFILE_VERIFIED_AGAINST_CONFORMANCE_LISTING = "profile_verified_against_authoritative_conformance_listing"


class ProtocolMode(StrEnum):
    MANUAL_RTSP = "MANUAL_RTSP"
    ONVIF = "ONVIF"
    NVR_CHANNEL = "NVR_CHANNEL"


class RecorderProtocolMode(StrEnum):
    ONVIF_PROFILE_G = "ONVIF_PROFILE_G"
    RTSP_CHANNELS_ONLY = "RTSP_CHANNELS_ONLY"
    VENDOR_ADAPTER = "VENDOR_ADAPTER"


class RtspTransport(StrEnum):
    TCP = "tcp"
    UDP = "udp"
    AUTO = "auto"


class SanitizedErrorCode(StrEnum):
    DEVICE_UNREACHABLE = "DEVICE_UNREACHABLE"
    AUTHENTICATION_FAILED = "AUTHENTICATION_FAILED"
    ONVIF_UNSUPPORTED = "ONVIF_UNSUPPORTED"
    RTSP_UNSUPPORTED = "RTSP_UNSUPPORTED"
    PROFILE_NOT_FOUND = "PROFILE_NOT_FOUND"
    STREAM_TIMEOUT = "STREAM_TIMEOUT"
    CODEC_UNSUPPORTED = "CODEC_UNSUPPORTED"
    RECORDING_RETRIEVAL_UNSUPPORTED = "RECORDING_RETRIEVAL_UNSUPPORTED"
    PTZ_UNSUPPORTED = "PTZ_UNSUPPORTED"
    INSUFFICIENT_STORAGE = "INSUFFICIENT_STORAGE"
    INVALID_ENDPOINT = "INVALID_ENDPOINT"
    TLS_VERIFICATION_FAILED = "TLS_VERIFICATION_FAILED"
    CREDENTIAL_ENCRYPTION_UNCONFIGURED = "CREDENTIAL_ENCRYPTION_UNCONFIGURED"
    MALFORMED_DEVICE_RESPONSE = "MALFORMED_DEVICE_RESPONSE"
    RATE_LIMITED = "RATE_LIMITED"
    STREAM_LIMIT_REACHED = "STREAM_LIMIT_REACHED"
    DECODER_ERROR = "DECODER_ERROR"
    CANCELLED = "CANCELLED"
    INTERNAL_ERROR = "INTERNAL_ERROR"


# Valid state transitions for DeviceConnectionState.
ALLOWED_TRANSITIONS: dict[DeviceConnectionState, frozenset[DeviceConnectionState]] = {
    DeviceConnectionState.NOT_CONFIGURED: frozenset(
        {
            DeviceConnectionState.DISCOVERED,
            DeviceConnectionState.CONFIGURED,
            DeviceConnectionState.DISABLED,
        }
    ),
    DeviceConnectionState.DISCOVERED: frozenset(
        {
            DeviceConnectionState.CONFIGURED,
            DeviceConnectionState.CONNECTING,
            DeviceConnectionState.DISABLED,
        }
    ),
    DeviceConnectionState.CONFIGURED: frozenset(
        {
            DeviceConnectionState.CONFIGURED,
            DeviceConnectionState.CONNECTING,
            DeviceConnectionState.ONLINE,
            DeviceConnectionState.DEGRADED,
            DeviceConnectionState.OFFLINE,
            DeviceConnectionState.AUTH_FAILED,
            DeviceConnectionState.UNSUPPORTED,
            DeviceConnectionState.ERROR,
            DeviceConnectionState.DISABLED,
        }
    ),
    DeviceConnectionState.CONNECTING: frozenset(
        {
            DeviceConnectionState.CONNECTING,
            DeviceConnectionState.ONLINE,
            DeviceConnectionState.DEGRADED,
            DeviceConnectionState.OFFLINE,
            DeviceConnectionState.AUTH_FAILED,
            DeviceConnectionState.UNSUPPORTED,
            DeviceConnectionState.ERROR,
            DeviceConnectionState.DISABLED,
        }
    ),
    DeviceConnectionState.ONLINE: frozenset(
        {
            DeviceConnectionState.ONLINE,
            DeviceConnectionState.CONNECTING,
            DeviceConnectionState.DEGRADED,
            DeviceConnectionState.OFFLINE,
            DeviceConnectionState.AUTH_FAILED,
            DeviceConnectionState.UNSUPPORTED,
            DeviceConnectionState.ERROR,
            DeviceConnectionState.DISABLED,
            DeviceConnectionState.CONFIGURED,
        }
    ),
    DeviceConnectionState.DEGRADED: frozenset(
        {
            DeviceConnectionState.DEGRADED,
            DeviceConnectionState.CONNECTING,
            DeviceConnectionState.ONLINE,
            DeviceConnectionState.OFFLINE,
            DeviceConnectionState.AUTH_FAILED,
            DeviceConnectionState.UNSUPPORTED,
            DeviceConnectionState.ERROR,
            DeviceConnectionState.DISABLED,
            DeviceConnectionState.CONFIGURED,
        }
    ),
    DeviceConnectionState.OFFLINE: frozenset(
        {
            DeviceConnectionState.OFFLINE,
            DeviceConnectionState.CONNECTING,
            DeviceConnectionState.ONLINE,
            DeviceConnectionState.DEGRADED,
            DeviceConnectionState.AUTH_FAILED,
            DeviceConnectionState.UNSUPPORTED,
            DeviceConnectionState.ERROR,
            DeviceConnectionState.DISABLED,
            DeviceConnectionState.CONFIGURED,
        }
    ),
    DeviceConnectionState.AUTH_FAILED: frozenset(
        {
            DeviceConnectionState.AUTH_FAILED,
            DeviceConnectionState.CONFIGURED,
            DeviceConnectionState.CONNECTING,
            DeviceConnectionState.ONLINE,
            DeviceConnectionState.OFFLINE,
            DeviceConnectionState.UNSUPPORTED,
            DeviceConnectionState.ERROR,
            DeviceConnectionState.DISABLED,
        }
    ),
    DeviceConnectionState.UNSUPPORTED: frozenset(
        {
            DeviceConnectionState.UNSUPPORTED,
            DeviceConnectionState.CONFIGURED,
            DeviceConnectionState.CONNECTING,
            DeviceConnectionState.ONLINE,
            DeviceConnectionState.OFFLINE,
            DeviceConnectionState.ERROR,
            DeviceConnectionState.DISABLED,
        }
    ),
    DeviceConnectionState.ERROR: frozenset(
        {
            DeviceConnectionState.ERROR,
            DeviceConnectionState.CONFIGURED,
            DeviceConnectionState.CONNECTING,
            DeviceConnectionState.ONLINE,
            DeviceConnectionState.DEGRADED,
            DeviceConnectionState.OFFLINE,
            DeviceConnectionState.AUTH_FAILED,
            DeviceConnectionState.UNSUPPORTED,
            DeviceConnectionState.DISABLED,
        }
    ),
    DeviceConnectionState.DISABLED: frozenset(
        {
            DeviceConnectionState.DISABLED,
            DeviceConnectionState.CONFIGURED,
            DeviceConnectionState.NOT_CONFIGURED,
        }
    ),
}


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def can_transition(current: str | DeviceConnectionState, target: str | DeviceConnectionState) -> bool:
    cur = DeviceConnectionState(current)
    tgt = DeviceConnectionState(target)
    return tgt in ALLOWED_TRANSITIONS.get(cur, frozenset())


def apply_connection_state_transition(
    record,
    target_state: DeviceConnectionState | str,
    *,
    observed_at: datetime | None = None,
    error_code: SanitizedErrorCode | str | None = None,
    error_message: str | None = None,
    latency_ms: float | None = None,
    force: bool = False,
) -> bool:
    """Apply a validated, monotonic state transition on CameraConnection or RecorderDevice.

    Returns False without mutating state if ``observed_at`` is older than
    ``record.state_updated_at`` (preventing stale health checks from overwriting
    newer transitions).
    """
    ts = _as_utc(observed_at) or utcnow()
    existing_ts = _as_utc(getattr(record, "state_updated_at", None))
    if not force and existing_ts is not None and ts < existing_ts:
        return False

    cur = DeviceConnectionState(getattr(record, "connection_state", DeviceConnectionState.CONFIGURED.value))
    tgt = DeviceConnectionState(target_state)
    if not force and not can_transition(cur, tgt):
        raise ValueError(f"Invalid connection state transition: {cur.value} -> {tgt.value}")

    record.connection_state = tgt.value
    record.state_updated_at = ts
    record.last_attempt_at = ts
    if tgt in (DeviceConnectionState.ONLINE, DeviceConnectionState.DEGRADED):
        record.last_success_at = ts
        record.last_seen_at = ts
    if tgt == DeviceConnectionState.ONLINE:
        record.last_error_code = None
        record.last_error_message = None
    else:
        if error_code is not None:
            record.last_error_code = (
                error_code.value if isinstance(error_code, SanitizedErrorCode) else str(error_code)
            )
        if error_message is not None:
            from app.services.connectivity.security import redact_secrets

            record.last_error_message = redact_secrets(error_message)[:500]
    if latency_ms is not None and hasattr(record, "last_latency_ms"):
        record.last_latency_ms = round(float(latency_ms), 2)
    return True


def map_connection_state_for_inventory(state: str | DeviceConnectionState) -> str:
    """Synchronize F01 CameraInventory.connection_state truthfully with F03 state."""
    return DeviceConnectionState(state).value


def map_certainty_for_inventory(level: str | CapabilityEvidenceLevel) -> str:
    """Map fine-grained F03 evidence levels to F01 CameraInventory.capability_certainty."""
    val = CapabilityEvidenceLevel(level)
    if val in (
        CapabilityEvidenceLevel.TESTED_BY_VIMAS,
        CapabilityEvidenceLevel.PROFILE_VERIFIED_AGAINST_CONFORMANCE_LISTING,
    ):
        return "VERIFIED"
    if val in (
        CapabilityEvidenceLevel.PROTOCOL_DETECTED,
        CapabilityEvidenceLevel.SERVICE_RESPONDED,
        CapabilityEvidenceLevel.PROFILE_REPORTED_BY_DEVICE,
    ):
        return "DISCOVERED"
    if val == CapabilityEvidenceLevel.OPERATOR_DECLARED:
        return "DECLARED_BY_OPERATOR"
    return "UNKNOWN"
