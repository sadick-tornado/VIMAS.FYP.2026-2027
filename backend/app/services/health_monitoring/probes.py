"""F09 — Capability-aware, bounded F03 probe wrappers (zero preview decoder consumption).

Invariants:
- Reuses F03 ``probe_rtsp_stream``, ``OnvifClient``, and ``RecorderAdapter`` directly.
- Never opens ``stream_session_manager`` preview decoders or downloads recordings.
- Never moves PTZ cameras during health checks.
- Operates strictly on ``DeviceProbeTarget`` snapshots detached from SQLAlchemy sessions so
  DB connections are never held open during network I/O.
- Sanitizes every error and strips all credentials/tokens before returning.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import inspect
import time
from typing import Any, Callable

from app.core.config import settings
from app.database.models import (
    CameraConnection,
    CameraInventory,
    DeviceCapabilitySnapshot,
    DeviceCredential,
    RecorderChannel,
    RecorderDevice,
    RecordingRetrievalTask,
)
from app.services.connectivity.nvr import (
    RecorderAdapterError,
    get_recorder_adapter,
    validate_recording_time_range,
)
from app.services.connectivity.onvif import OnvifClient, OnvifError, SoapTransportFn
from app.services.connectivity.rtsp import RtspProbeResult, probe_rtsp_stream
from app.services.connectivity.security import (
    ConnectivitySecurityError,
    DeviceSecretPayload,
    decrypt_device_secret,
    redact_secrets,
)
from app.services.connectivity.state_machine import (
    ProtocolMode,
    RecorderProtocolMode,
    RtspTransport,
)
from app.services.health_monitoring.classifier import ProbeOutcome
from app.services.health_monitoring.schemas import (
    CheckType,
    MonitoredDeviceType,
    RecordingAvailabilityStatus,
    sanitize_health_message,
)
from sqlalchemy import select
from sqlalchemy.orm import Session


@dataclass(frozen=True, slots=True)
class DeviceProbeTarget:
    """Detached, immutable probe target built from authorized registered DB records only."""

    device_type: MonitoredDeviceType
    device_id: str
    display_name: str
    site_id: str | None
    area_id: str | None
    camera_inventory_id: str | None
    recorder_id: str | None
    is_enabled: bool
    is_configured: bool

    # Connection coordinates (registered inventory only)
    protocol_mode: str = "MANUAL_RTSP"
    vendor_adapter: str = "generic_onvif"
    host: str | None = None
    rtsp_scheme: str = "rtsp"
    rtsp_port: int = 554
    rtsp_path: str | None = None
    rtsp_transport: str = "tcp"
    onvif_port: int | None = None
    onvif_use_tls: bool = False
    onvif_endpoint_path: str | None = None
    tls_verify: bool = True
    trusted_cert_sha256: str | None = None
    is_test_source: bool = False
    credentials: DeviceSecretPayload | None = None

    # Known capability snapshot metadata for capability-aware checks
    known_onvif_services: dict[str, Any] = field(default_factory=dict)
    known_recording_caps: dict[str, Any] = field(default_factory=dict)
    recorder_channels_total: int = 0
    recorder_channels_enabled: int = 0
    sample_recording_token: str | None = None
    last_retrieval_summary: dict[str, Any] | None = None
    # FNC-011: Local credential vault decryption error (never misblame remote camera as AUTHENTICATION_FAILED!)
    credential_error_code: str | None = None
    credential_error_message: str | None = None


def _decrypt_credential_safe(
    db: Session,
    credential_id: str | None,
) -> tuple[DeviceSecretPayload | None, str | None, str | None]:
    if not credential_id:
        return None, None, None
    cred = db.get(DeviceCredential, credential_id)
    if cred is None:
        return (
            None,
            "CREDENTIAL_RECORD_MISSING",
            "Referenced device credential record was not found in local database.",
        )
    try:
        payload = decrypt_device_secret(
            cred.nonce_b64,
            cred.ciphertext_b64,
            salt_b64=cred.salt_b64,
            scheme=cred.scheme,
        )
        return payload, None, None
    except Exception:
        return (
            None,
            "CREDENTIAL_VAULT_DECRYPT_ERROR",
            "Stored device credentials could not be decrypted by local vault (verify DEVICE_CREDENTIAL_KEY).",
        )


def build_camera_probe_target(db: Session, cam: CameraInventory) -> DeviceProbeTarget:
    """Build a detached probe target for a registered F01 CameraInventory."""
    conn = db.scalar(
        select(CameraConnection).where(CameraConnection.camera_inventory_id == cam.id)
    )
    if conn is None:
        return DeviceProbeTarget(
            device_type=MonitoredDeviceType.CAMERA,
            device_id=cam.id,
            display_name=cam.name,
            site_id=cam.site_id,
            area_id=cam.area_id,
            camera_inventory_id=cam.id,
            recorder_id=None,
            is_enabled=cam.status == "ACTIVE",
            is_configured=False,
        )

    snap = (
        db.get(DeviceCapabilitySnapshot, conn.current_capability_snapshot_id)
        if conn.current_capability_snapshot_id
        else None
    )
    chosen_path = (
        conn.substream_path
        if conn.selected_monitoring_profile == "substream" and conn.substream_path
        else (conn.rtsp_path or conn.substream_path)
    )
    creds, cred_err_code, cred_err_msg = _decrypt_credential_safe(db, conn.credential_id)
    return DeviceProbeTarget(
        device_type=MonitoredDeviceType.CAMERA,
        device_id=cam.id,
        display_name=cam.name,
        site_id=cam.site_id,
        area_id=cam.area_id,
        camera_inventory_id=cam.id,
        recorder_id=None,
        is_enabled=(cam.status == "ACTIVE" and bool(conn.enabled)),
        is_configured=bool(conn.host),
        protocol_mode=conn.protocol_mode,
        host=conn.host,
        rtsp_scheme=conn.rtsp_scheme,
        rtsp_port=conn.rtsp_port,
        rtsp_path=chosen_path,
        rtsp_transport=conn.rtsp_transport,
        onvif_port=conn.onvif_port,
        onvif_use_tls=bool(conn.onvif_use_tls),
        onvif_endpoint_path=conn.onvif_endpoint_path,
        tls_verify=bool(conn.tls_verify),
        trusted_cert_sha256=conn.trusted_cert_sha256,
        is_test_source=bool(conn.is_test_source),
        credentials=creds,
        known_onvif_services=dict(snap.services_json or {}) if snap else {},
        known_recording_caps=dict(snap.recording_capabilities_json or {}) if snap else {},
        credential_error_code=cred_err_code,
        credential_error_message=cred_err_msg,
    )


def build_recorder_probe_target(db: Session, rec: RecorderDevice) -> DeviceProbeTarget:
    """Build a detached probe target for a registered F03 RecorderDevice."""
    channels = list(
        db.scalars(select(RecorderChannel).where(RecorderChannel.recorder_id == rec.id)).all()
    )
    enabled_channels = [c for c in channels if c.enabled]
    sample_token = next((c.recording_token for c in enabled_channels if c.recording_token), None)

    latest_task = db.scalar(
        select(RecordingRetrievalTask)
        .where(RecordingRetrievalTask.recorder_id == rec.id)
        .order_by(RecordingRetrievalTask.created_at.desc())
        .limit(1)
    )
    last_retrieval = (
        {
            "task_id": latest_task.id,
            "state": latest_task.state,
            "bytes_downloaded": latest_task.bytes_downloaded,
            "sha256_verified": bool(latest_task.sha256),
            "error_code": latest_task.error_code,
            "completed_at": latest_task.completed_at.isoformat() if latest_task.completed_at else None,
        }
        if latest_task
        else None
    )

    snap = (
        db.get(DeviceCapabilitySnapshot, rec.current_capability_snapshot_id)
        if rec.current_capability_snapshot_id
        else None
    )
    creds, cred_err_code, cred_err_msg = _decrypt_credential_safe(db, rec.credential_id)
    return DeviceProbeTarget(
        device_type=MonitoredDeviceType.RECORDER,
        device_id=rec.id,
        display_name=rec.name,
        site_id=rec.site_id,
        area_id=None,
        camera_inventory_id=None,
        recorder_id=rec.id,
        is_enabled=(rec.status == "ACTIVE" and rec.connection_state != "DISABLED"),
        is_configured=bool(rec.host),
        protocol_mode=rec.protocol_mode,
        vendor_adapter=rec.vendor_adapter,
        host=rec.host,
        rtsp_port=rec.rtsp_port,
        onvif_port=rec.onvif_port,
        onvif_use_tls=bool(rec.use_tls),
        tls_verify=bool(rec.tls_verify),
        trusted_cert_sha256=rec.trusted_cert_sha256,
        credentials=creds,
        known_onvif_services=dict(snap.services_json or {}) if snap else {},
        known_recording_caps=dict(snap.recording_capabilities_json or {}) if snap else {},
        recorder_channels_total=len(channels),
        recorder_channels_enabled=len(enabled_channels),
        sample_recording_token=sample_token,
        last_retrieval_summary=last_retrieval,
        credential_error_code=cred_err_code,
        credential_error_message=cred_err_msg,
    )


def execute_device_probe(
    target: DeviceProbeTarget,
    *,
    timeout_seconds: float = 6.0,
    include_onvif: bool = True,
    include_recording_search: bool = False,
    recording_window_minutes: int = 60,
    verify_keyframe: bool = False,
    rtsp_probe_fn: Callable[..., RtspProbeResult] | None = None,
    onvif_transport_fn: SoapTransportFn | None = None,
) -> ProbeOutcome:
    """Execute bounded F03 health checks against a detached target (no DB session held open)."""
    now = datetime.now(timezone.utc)
    if not target.is_enabled or not target.is_configured or not target.host:
        return ProbeOutcome(
            check_type=CheckType.COMBINED,
            checked_at=now,
            is_enabled=target.is_enabled,
            is_configured=target.is_configured,
        )

    # FNC-011: Local vault decryption failure must NOT send unauthenticated requests or blame remote auth
    if target.credential_error_code:
        return ProbeOutcome(
            check_type=CheckType.COMBINED,
            checked_at=now,
            is_enabled=target.is_enabled,
            is_configured=target.is_configured,
            local_error_code=target.credential_error_code,
            local_error_message=target.credential_error_message,
        )

    if target.device_type == MonitoredDeviceType.RECORDER:
        return _probe_recorder(
            target,
            now=now,
            timeout_seconds=timeout_seconds,
            include_recording_search=include_recording_search,
            recording_window_minutes=recording_window_minutes,
            onvif_transport_fn=onvif_transport_fn,
        )

    return _probe_camera(
        target,
        now=now,
        timeout_seconds=timeout_seconds,
        include_onvif=include_onvif,
        verify_keyframe=verify_keyframe,
        rtsp_probe_fn=rtsp_probe_fn or probe_rtsp_stream,
        onvif_transport_fn=onvif_transport_fn,
    )


def _probe_camera(
    target: DeviceProbeTarget,
    *,
    now: datetime,
    timeout_seconds: float,
    include_onvif: bool,
    verify_keyframe: bool = False,
    rtsp_probe_fn: Callable[..., RtspProbeResult],
    onvif_transport_fn: SoapTransportFn | None,
) -> ProbeOutcome:
    rtsp_checked = False
    rtsp_ok: bool | None = None
    rtsp_latency: float | None = None
    rtsp_err_code: str | None = None
    rtsp_err_msg: str | None = None
    rtsp_meta: dict[str, Any] | None = None
    keyframe_verified: bool | None = None

    # 1. Bounded RTSP FFprobe check (plus optional periodic -frames:v 1 keyframe decode check; never opens preview slot!)
    if target.rtsp_path is not None or target.protocol_mode in {
        ProtocolMode.MANUAL_RTSP.value,
        ProtocolMode.NVR_CHANNEL.value,
        ProtocolMode.ONVIF.value,
    }:
        rtsp_checked = True
        try:
            transport = (
                RtspTransport(target.rtsp_transport)
                if target.rtsp_transport in {t.value for t in RtspTransport}
                else RtspTransport.TCP
            )
            rtsp_kwargs: dict[str, Any] = {
                "scheme": target.rtsp_scheme,
                "host": target.host or "",
                "port": target.rtsp_port,
                "path": target.rtsp_path,
                "credentials": target.credentials,
                "transport": transport,
                "timeout_seconds": timeout_seconds,
                "allow_loopback": settings.loopback_sources_allowed,
            }
            if verify_keyframe:
                rtsp_kwargs["verify_keyframe"] = True
            res = rtsp_probe_fn(**rtsp_kwargs)
            rtsp_ok = bool(res.success)
            rtsp_latency = res.latency_ms
            rtsp_err_code = res.error_code.value if res.error_code else None
            rtsp_err_msg = sanitize_health_message(res.error_message)
            keyframe_verified = getattr(res, "keyframe_verified", None)
            rtsp_meta = {
                "sanitized_uri": res.sanitized_uri,
                "video_codec": res.video_codec,
                "width": res.width,
                "height": res.height,
                "nominal_fps": res.nominal_fps,
                "timestamp_quality": res.timestamp_quality,
                "transport_used": res.transport_used,
                "keyframe_verified": keyframe_verified,
            }
        except ConnectivitySecurityError as exc:
            rtsp_ok = False
            rtsp_err_code = exc.code.value
            rtsp_err_msg = sanitize_health_message(exc.message)
        except Exception as exc:
            rtsp_ok = False
            rtsp_err_code = "RTSP_PROBE_ERROR"
            rtsp_err_msg = sanitize_health_message(f"RTSP probe failed: {redact_secrets(str(exc))}")

    # 2. Capability-aware read-only ONVIF check (only when ONVIF is configured; NEVER moves PTZ!)
    onvif_checked = False
    onvif_ok: bool | None = None
    onvif_latency: float | None = None
    onvif_err_code: str | None = None
    onvif_err_msg: str | None = None
    onvif_caps: dict[str, Any] | None = None

    if include_onvif and (target.protocol_mode == ProtocolMode.ONVIF.value or target.onvif_port is not None):
        onvif_checked = True
        t0 = time.perf_counter()
        try:
            client = OnvifClient(
                host=target.host or "",
                port=target.onvif_port or (443 if target.onvif_use_tls else 80),
                use_tls=target.onvif_use_tls,
                endpoint_path=target.onvif_endpoint_path or "/onvif/device_service",
                credentials=target.credentials,
                timeout_seconds=timeout_seconds,
                tls_verify=target.tls_verify,
                trusted_cert_sha256=target.trusted_cert_sha256,
                allow_loopback=settings.loopback_sources_allowed,
                transport_fn=onvif_transport_fn,
            )
            info = client.inspect_device()
            onvif_latency = round((time.perf_counter() - t0) * 1000.0, 2)
            onvif_ok = True
            services = info.get("services") or {}
            ptz_caps = info.get("ptz_capabilities") or {}
            rec_caps = info.get("recording_capabilities") or {}
            onvif_caps = {
                "device_service_ok": True,
                "manufacturer": info.get("manufacturer"),
                "device_model": info.get("device_model"),
                "firmware_version": info.get("firmware_version"),
                "clock_offset_seconds": info.get("clock_offset_seconds"),
                "media_service_available": bool(services.get("media") or services.get("media2")),
                "ptz_service_status": "AVAILABLE" if ptz_caps.get("supported") else "NOT_SUPPORTED",
                "profile_g_status": "AVAILABLE" if rec_caps.get("profile_g_supported") else "NOT_SUPPORTED",
                "profile_count": len(info.get("media_profiles") or []),
            }
        except (OnvifError, ConnectivitySecurityError) as exc:
            onvif_latency = round((time.perf_counter() - t0) * 1000.0, 2)
            onvif_ok = False
            onvif_err_code = exc.code.value
            onvif_err_msg = sanitize_health_message(exc.message)
        except Exception as exc:
            onvif_latency = round((time.perf_counter() - t0) * 1000.0, 2)
            onvif_ok = False
            onvif_err_code = "ONVIF_CHECK_ERROR"
            onvif_err_msg = sanitize_health_message(f"ONVIF inspection failed: {redact_secrets(str(exc))}")

    check_type = (
        CheckType.COMBINED
        if (rtsp_checked and onvif_checked)
        else (CheckType.RTSP if rtsp_checked else CheckType.ONVIF)
    )
    return ProbeOutcome(
        check_type=check_type,
        checked_at=now,
        is_enabled=target.is_enabled,
        is_configured=target.is_configured,
        rtsp_checked=rtsp_checked,
        rtsp_ok=rtsp_ok,
        rtsp_latency_ms=rtsp_latency,
        rtsp_error_code=rtsp_err_code,
        rtsp_error_message=rtsp_err_msg,
        rtsp_metadata=rtsp_meta,
        onvif_checked=onvif_checked,
        onvif_ok=onvif_ok,
        onvif_latency_ms=onvif_latency,
        onvif_error_code=onvif_err_code,
        onvif_error_message=onvif_err_msg,
        onvif_capabilities=onvif_caps,
        recording_status=RecordingAvailabilityStatus.NOT_SUPPORTED,
        recording_reason="Recording archive checks apply to NVR/DVR recorder devices.",
        keyframe_verified=keyframe_verified,
    )


def _probe_recorder(
    target: DeviceProbeTarget,
    *,
    now: datetime,
    timeout_seconds: float,
    include_recording_search: bool,
    recording_window_minutes: int,
    onvif_transport_fn: SoapTransportFn | None,
) -> ProbeOutcome:
    # Build lightweight dummy RecorderDevice shell for F03 adapter without holding DB session
    shell = RecorderDevice(
        id=target.device_id,
        site_id=target.site_id or "",
        code="probe",
        name=target.display_name,
        host=target.host or "",
        rtsp_port=target.rtsp_port,
        onvif_port=target.onvif_port,
        use_tls=target.onvif_use_tls,
        tls_verify=target.tls_verify,
        trusted_cert_sha256=target.trusted_cert_sha256,
        protocol_mode=target.protocol_mode,
        vendor_adapter=target.vendor_adapter,
    )
    adapter = get_recorder_adapter(shell)

    if target.protocol_mode == RecorderProtocolMode.RTSP_CHANNELS_ONLY.value:
        return ProbeOutcome(
            check_type=CheckType.RECORDER_API,
            checked_at=now,
            is_enabled=target.is_enabled,
            is_configured=target.is_configured,
            recorder_checked=False,
            recorder_channels_total=target.recorder_channels_total,
            recorder_channels_enabled=target.recorder_channels_enabled,
            recording_status=RecordingAvailabilityStatus.NOT_SUPPORTED,
            recording_reason="Recorder is configured in RTSP-channels-only mode; API health and archive search are not supported.",
            recording_details={"last_retrieval": target.last_retrieval_summary},
        )

    t0 = time.perf_counter()
    rec_ok = False
    auth_ok: bool | None = None
    rec_err_code: str | None = None
    rec_err_msg: str | None = None
    rec_caps: dict[str, Any] = {}
    recording_status = RecordingAvailabilityStatus.NOT_CHECKED
    recording_reason = "Bounded recording search was not scheduled for this cycle."
    recording_details: dict[str, Any] = {"last_retrieval": target.last_retrieval_summary}

    def _supports_kwarg(fn: Any, kw: str) -> bool:
        try:
            sig = inspect.signature(fn)
        except (TypeError, ValueError):
            return False
        if kw in sig.parameters:
            return True
        return any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())

    try:
        inspect_kwargs: dict[str, Any] = {"transport_fn": onvif_transport_fn}
        if _supports_kwarg(adapter.inspect_recorder, "timeout_seconds"):
            inspect_kwargs["timeout_seconds"] = timeout_seconds
        info = adapter.inspect_recorder(shell, target.credentials, **inspect_kwargs)
        rec_latency = round((time.perf_counter() - t0) * 1000.0, 2)
        rec_ok = True
        auth_ok = True
        rec_caps = dict(info.get("recording_capabilities") or {})
        if not rec_caps.get("profile_g_supported"):
            recording_status = RecordingAvailabilityStatus.NOT_SUPPORTED
            recording_reason = "Recorder does not advertise ONVIF Profile G search/replay services."
        elif include_recording_search:
            end_utc = now
            start_utc = now - timedelta(minutes=max(5, min(360, int(recording_window_minutes))))
            validate_recording_time_range(start_utc, end_utc, "UTC")
            try:
                ch_shell = (
                    RecorderChannel(
                        recorder_id=target.device_id,
                        channel_number=1,
                        channel_id="sample",
                        name="sample",
                        recording_token=target.sample_recording_token,
                    )
                    if target.sample_recording_token
                    else None
                )
                search_kwargs: dict[str, Any] = {
                    "start_time_utc": start_utc,
                    "end_time_utc": end_utc,
                    "transport_fn": onvif_transport_fn,
                }
                if _supports_kwarg(adapter.search_recordings, "timeout_seconds"):
                    search_kwargs["timeout_seconds"] = timeout_seconds
                found = adapter.search_recordings(
                    shell,
                    ch_shell,
                    target.credentials,
                    **search_kwargs,
                )
                recording_details.update(
                    {
                        "window_start_utc": start_utc.isoformat(),
                        "window_end_utc": end_utc.isoformat(),
                        "matched_recordings_count": len(found),
                    }
                )
                if found:
                    recording_status = RecordingAvailabilityStatus.RECORDING_FOUND
                    recording_reason = f"Bounded search ({recording_window_minutes}m) returned {len(found)} recording(s)."
                else:
                    recording_status = RecordingAvailabilityStatus.NO_RECORDING_FOUND
                    recording_reason = f"Bounded search ({recording_window_minutes}m) completed with no recordings found."
            except (RecorderAdapterError, OnvifError) as exc:
                if exc.code.value == "RECORDING_RETRIEVAL_UNSUPPORTED":
                    recording_status = RecordingAvailabilityStatus.NOT_SUPPORTED
                else:
                    recording_status = RecordingAvailabilityStatus.CHECK_FAILED
                recording_reason = sanitize_health_message(exc.message)
    except (RecorderAdapterError, OnvifError, ConnectivitySecurityError) as exc:
        rec_latency = round((time.perf_counter() - t0) * 1000.0, 2)
        rec_ok = False
        rec_err_code = exc.code.value
        rec_err_msg = sanitize_health_message(exc.message)
        auth_ok = False if rec_err_code == "AUTHENTICATION_FAILED" else None
        recording_status = RecordingAvailabilityStatus.CHECK_FAILED
        recording_reason = "Recorder API unreachable; recording availability could not be checked."
    except Exception as exc:
        rec_latency = round((time.perf_counter() - t0) * 1000.0, 2)
        rec_ok = False
        rec_err_code = "RECORDER_CHECK_ERROR"
        rec_err_msg = sanitize_health_message(f"Recorder probe failed: {redact_secrets(str(exc))}")
        recording_status = RecordingAvailabilityStatus.CHECK_FAILED
        recording_reason = "Recorder API check failed unexpectedly."

    return ProbeOutcome(
        check_type=CheckType.RECORDING_SEARCH if include_recording_search else CheckType.RECORDER_API,
        checked_at=now,
        is_enabled=target.is_enabled,
        is_configured=target.is_configured,
        recorder_checked=True,
        recorder_ok=rec_ok,
        recorder_auth_ok=auth_ok,
        recorder_latency_ms=rec_latency,
        recorder_error_code=rec_err_code,
        recorder_error_message=rec_err_msg,
        recorder_channels_total=target.recorder_channels_total,
        recorder_channels_enabled=target.recorder_channels_enabled,
        onvif_capabilities=rec_caps,
        recording_status=recording_status,
        recording_reason=recording_reason,
        recording_details=recording_details,
    )
