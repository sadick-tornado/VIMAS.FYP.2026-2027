"""F03 high-level connectivity orchestration service integrating F01 inventory and F02 provenance."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.database.models import (
    Camera,
    CameraConnection,
    CameraInventory,
    DeviceCapabilitySnapshot,
    DeviceCredential,
    DiscoveredDevice,
    RecorderChannel,
    RecorderDevice,
    RecordingRetrievalTask,
    Site,
    User,
)
from app.services.connectivity.nvr import (
    RecorderAdapterError,
    get_recorder_adapter,
    recording_retrieval_manager,
    validate_recording_time_range,
)
from app.services.connectivity.onvif import (
    OnvifClient,
    OnvifError,
    SoapTransportFn,
    discover_onvif_devices,
)
from app.services.connectivity.rtsp import (
    RtspProbeResult,
    probe_rtsp_stream,
    stream_session_manager,
)
from app.services.connectivity.security import (
    ConnectivitySecurityError,
    DeviceSecretPayload,
    build_sanitized_rtsp_uri,
    decrypt_device_secret,
    encrypt_device_secret,
    normalize_cert_fingerprint,
    redact_secrets,
    sanitize_stream_path,
    validate_device_host,
    validate_port,
)
from app.services.connectivity.state_machine import (
    CapabilityEvidenceLevel,
    DeviceConnectionState,
    ProtocolMode,
    RecorderProtocolMode,
    RtspTransport,
    SanitizedErrorCode,
    apply_connection_state_transition,
    map_certainty_for_inventory,
    map_connection_state_for_inventory,
    utcnow,
)
from app.services.observations.service import (
    SourceType,
    resolve_or_create_media_source,
)
from app.services.site_registry import record_audit


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt else None


def serialize_credential_meta(cred: DeviceCredential | None) -> dict:
    """Return strictly non-secret metadata about a stored credential reference."""
    if cred is None:
        return {
            "configured": False,
            "credential_id": None,
            "scheme": None,
            "has_username": False,
            "has_password": False,
            "rotated_at": None,
            "updated_at": None,
        }
    return {
        "configured": True,
        "credential_id": cred.id,
        "scheme": cred.scheme,
        "has_username": cred.has_username,
        "has_password": cred.has_password,
        "rotated_at": _iso(cred.rotated_at),
        "updated_at": _iso(cred.updated_at),
    }


def serialize_capability_snapshot(snap: DeviceCapabilitySnapshot | None) -> dict | None:
    if snap is None:
        return None
    return {
        "id": snap.id,
        "camera_inventory_id": snap.camera_inventory_id,
        "recorder_id": snap.recorder_id,
        "certainty_level": snap.certainty_level,
        "verification_method": snap.verification_method,
        "manufacturer": snap.manufacturer,
        "device_model": snap.device_model,
        "firmware_version": snap.firmware_version,
        "serial_masked": snap.serial_masked,
        "device_time_utc": _iso(snap.device_time_utc),
        "clock_offset_seconds": snap.clock_offset_seconds,
        "advertised_profiles": list(snap.advertised_profiles_json or []),
        "conformance_verified_profiles": list(snap.conformance_verified_profiles_json or []),
        "services": dict(snap.services_json or {}),
        "media_profiles": list(snap.media_profiles_json or []),
        "ptz_capabilities": dict(snap.ptz_capabilities_json or {}),
        "recording_capabilities": dict(snap.recording_capabilities_json or {}),
        "event_metadata_capabilities": dict(snap.event_metadata_capabilities_json or {}),
        "feature_matrix": dict(snap.feature_matrix_json or {}),
        "observed_at": _iso(snap.observed_at),
    }


def serialize_camera_connection(
    db: Session,
    cam: CameraInventory,
    conn: CameraConnection | None,
) -> dict:
    cred = db.get(DeviceCredential, conn.credential_id) if (conn and conn.credential_id) else None
    snap = (
        db.get(DeviceCapabilitySnapshot, conn.current_capability_snapshot_id)
        if (conn and conn.current_capability_snapshot_id)
        else None
    )
    channel = db.scalar(
        select(RecorderChannel).where(RecorderChannel.camera_inventory_id == cam.id)
    )
    recorder = db.get(RecorderDevice, channel.recorder_id) if channel else None
    runtime_cam = db.get(Camera, conn.runtime_camera_id) if (conn and conn.runtime_camera_id) else None

    main_uri = (
        build_sanitized_rtsp_uri(conn.rtsp_scheme, conn.host, conn.rtsp_port, conn.rtsp_path)
        if (conn and conn.rtsp_path)
        else None
    )
    sub_uri = (
        build_sanitized_rtsp_uri(conn.rtsp_scheme, conn.host, conn.rtsp_port, conn.substream_path)
        if (conn and conn.substream_path)
        else None
    )
    active_sub = stream_session_manager.get_status(cam.id, "substream")
    active_main = stream_session_manager.get_status(cam.id, "main")

    return {
        "camera_inventory": {
            "id": cam.id,
            "site_id": cam.site_id,
            "area_id": cam.area_id,
            "zone_id": cam.zone_id,
            "code": cam.code,
            "name": cam.name,
            "camera_type_declared": cam.camera_type,
            "capability_certainty": cam.capability_certainty,
            "connection_state": cam.connection_state,
            "manufacturer": cam.manufacturer,
            "device_model": cam.device_model,
            "firmware_version": cam.firmware_version,
            "status": cam.status,
        },
        "configured": conn is not None,
        "connection": (
            {
                "id": conn.id,
                "protocol_mode": conn.protocol_mode,
                "host": conn.host,
                "rtsp_port": conn.rtsp_port,
                "rtsp_scheme": conn.rtsp_scheme,
                "rtsp_path": conn.rtsp_path,
                "substream_path": conn.substream_path,
                "sanitized_main_uri": main_uri,
                "sanitized_substream_uri": sub_uri,
                "rtsp_transport": conn.rtsp_transport,
                "onvif_port": conn.onvif_port,
                "onvif_use_tls": conn.onvif_use_tls,
                "onvif_endpoint_path": conn.onvif_endpoint_path,
                "tls_verify": conn.tls_verify,
                "trusted_cert_sha256": conn.trusted_cert_sha256,
                "selected_main_profile": conn.selected_main_profile,
                "selected_sub_profile": conn.selected_sub_profile,
                "selected_monitoring_profile": conn.selected_monitoring_profile,
                "is_test_source": conn.is_test_source,
                "enabled": conn.enabled,
                "connection_state": conn.connection_state,
                "state_updated_at": _iso(conn.state_updated_at),
                "last_attempt_at": _iso(conn.last_attempt_at),
                "last_success_at": _iso(conn.last_success_at),
                "last_seen_at": _iso(conn.last_seen_at),
                "last_error_code": conn.last_error_code,
                "last_error_message": conn.last_error_message,
                "last_latency_ms": conn.last_latency_ms,
                "stream_metadata": dict(conn.stream_metadata_json or {}),
                "runtime_camera_id": conn.runtime_camera_id,
                "updated_at": _iso(conn.updated_at),
            }
            if conn
            else None
        ),
        "credentials": serialize_credential_meta(cred),
        "capability_snapshot": serialize_capability_snapshot(snap),
        "active_streams": {
            "substream": active_sub,
            "main": active_main,
        },
        "runtime_camera": (
            {
                "id": runtime_cam.id,
                "name": runtime_cam.name,
                "source_type": runtime_cam.source_type,
                "source_uri": runtime_cam.source_uri,
                "enabled": runtime_cam.enabled,
                "status": runtime_cam.status,
            }
            if runtime_cam
            else None
        ),
        "recorder_mapping": (
            {
                "recorder_id": recorder.id,
                "recorder_code": recorder.code,
                "recorder_name": recorder.name,
                "channel_id": channel.id,
                "channel_number": channel.channel_number,
                "channel_identifier": channel.channel_id,
                "channel_name": channel.name,
                "recording_support": channel.recording_support,
            }
            if (channel and recorder)
            else None
        ),
    }


def upsert_device_credential(
    db: Session,
    *,
    existing_credential_id: str | None,
    label: str,
    username: str | None,
    password: str | None,
    clear_credentials: bool,
    user: User,
) -> tuple[str | None, str | None]:
    """Create, rotate, preserve, or clear an encrypted DeviceCredential. Returns (cred_id, audit_action)."""
    if clear_credentials:
        if existing_credential_id:
            old = db.get(DeviceCredential, existing_credential_id)
            if old is not None:
                db.delete(old)
                db.flush()
            return None, "cleared"
        return None, None

    if username is None and password is None:
        return existing_credential_id, None

    blob = encrypt_device_secret(username, password)
    now = utcnow()
    if existing_credential_id:
        row = db.get(DeviceCredential, existing_credential_id)
        if row is not None:
            row.label = label[:120]
            row.scheme = blob.scheme
            row.key_fingerprint = blob.key_fingerprint
            row.salt_b64 = blob.salt_b64
            row.nonce_b64 = blob.nonce_b64
            row.ciphertext_b64 = blob.ciphertext_b64
            row.has_username = blob.has_username
            row.has_password = blob.has_password
            row.rotated_at = now
            row.updated_at = now
            db.flush()
            return row.id, "rotated"

    row = DeviceCredential(
        label=label[:120],
        scheme=blob.scheme,
        key_fingerprint=blob.key_fingerprint,
        salt_b64=blob.salt_b64,
        nonce_b64=blob.nonce_b64,
        ciphertext_b64=blob.ciphertext_b64,
        has_username=blob.has_username,
        has_password=blob.has_password,
        created_by_id=user.id,
        created_at=now,
        updated_at=now,
    )
    db.add(row)
    db.flush()
    return row.id, "created"


def load_connection_credentials(db: Session, conn: CameraConnection) -> DeviceSecretPayload | None:
    if not conn.credential_id:
        return None
    row = db.get(DeviceCredential, conn.credential_id)
    if row is None:
        return None
    return decrypt_device_secret(
        row.nonce_b64,
        row.ciphertext_b64,
        salt_b64=row.salt_b64,
        scheme=row.scheme,
    )


def upsert_camera_connection(
    db: Session,
    *,
    camera_inventory_id: str,
    payload: dict[str, Any],
    user: User,
    commit: bool = True,
) -> CameraConnection:
    cam = db.get(CameraInventory, camera_inventory_id)
    if cam is None:
        raise LookupError("Camera inventory record not found.")

    host, is_lb = validate_device_host(
        payload["host"],
        allow_loopback=settings.loopback_sources_allowed,
        allow_unresolved=True,
    )
    rtsp_port = validate_port(int(payload.get("rtsp_port", 554)), label="RTSP port")
    rtsp_scheme = str(payload.get("rtsp_scheme", "rtsp")).lower()
    if rtsp_scheme not in {"rtsp", "rtsps"}:
        raise ConnectivitySecurityError(SanitizedErrorCode.INVALID_ENDPOINT, "rtsp_scheme must be rtsp or rtsps.")
    rtsp_path = sanitize_stream_path(payload.get("rtsp_path"))
    substream_path = sanitize_stream_path(payload.get("substream_path"))
    transport = RtspTransport(str(payload.get("rtsp_transport", "tcp")).lower()).value
    protocol_mode = ProtocolMode(str(payload.get("protocol_mode", "MANUAL_RTSP"))).value

    onvif_port = payload.get("onvif_port")
    if onvif_port is not None:
        onvif_port = validate_port(int(onvif_port), label="ONVIF port")
    onvif_use_tls = bool(payload.get("onvif_use_tls", False))
    onvif_path = sanitize_stream_path(payload.get("onvif_endpoint_path")) or "/onvif/device_service"
    tls_verify = bool(payload.get("tls_verify", True))
    trusted_fp = normalize_cert_fingerprint(payload.get("trusted_cert_sha256"))
    if onvif_use_tls and not tls_verify and not trusted_fp:
        raise ConnectivitySecurityError(
            SanitizedErrorCode.TLS_VERIFICATION_FAILED,
            "Disabling TLS verification requires an explicit 64-hex SHA-256 trusted_cert_sha256 fingerprint.",
        )

    conn = db.scalar(select(CameraConnection).where(CameraConnection.camera_inventory_id == cam.id))
    cred_id, cred_audit = upsert_device_credential(
        db,
        existing_credential_id=conn.credential_id if conn else None,
        label=f"camera:{cam.code}",
        username=payload.get("username"),
        password=payload.get("password"),
        clear_credentials=bool(payload.get("clear_credentials", False)),
        user=user,
    )

    now = utcnow()
    enabled = bool(payload.get("enabled", True))
    if conn is None:
        conn = CameraConnection(
            camera_inventory_id=cam.id,
            credential_id=cred_id,
            protocol_mode=protocol_mode,
            host=host,
            rtsp_port=rtsp_port,
            rtsp_scheme=rtsp_scheme,
            rtsp_path=rtsp_path,
            substream_path=substream_path,
            rtsp_transport=transport,
            onvif_port=onvif_port,
            onvif_use_tls=onvif_use_tls,
            onvif_endpoint_path=onvif_path,
            tls_verify=tls_verify,
            trusted_cert_sha256=trusted_fp,
            selected_main_profile=payload.get("selected_main_profile"),
            selected_sub_profile=payload.get("selected_sub_profile"),
            selected_monitoring_profile=str(payload.get("selected_monitoring_profile") or "substream"),
            is_test_source=bool(payload.get("is_test_source", False)) or is_lb,
            enabled=enabled,
            connection_state=(
                DeviceConnectionState.CONFIGURED.value if enabled else DeviceConnectionState.DISABLED.value
            ),
            state_updated_at=now,
            created_by_id=user.id,
            created_at=now,
            updated_at=now,
        )
        db.add(conn)
        db.flush()
    else:
        conn.credential_id = cred_id
        conn.protocol_mode = protocol_mode
        conn.host = host
        conn.rtsp_port = rtsp_port
        conn.rtsp_scheme = rtsp_scheme
        conn.rtsp_path = rtsp_path
        conn.substream_path = substream_path
        conn.rtsp_transport = transport
        conn.onvif_port = onvif_port
        conn.onvif_use_tls = onvif_use_tls
        conn.onvif_endpoint_path = onvif_path
        conn.tls_verify = tls_verify
        conn.trusted_cert_sha256 = trusted_fp
        if "selected_main_profile" in payload:
            conn.selected_main_profile = payload["selected_main_profile"]
        if "selected_sub_profile" in payload:
            conn.selected_sub_profile = payload["selected_sub_profile"]
        if "selected_monitoring_profile" in payload and payload["selected_monitoring_profile"]:
            conn.selected_monitoring_profile = str(payload["selected_monitoring_profile"])
        conn.is_test_source = bool(payload.get("is_test_source", conn.is_test_source)) or is_lb
        conn.enabled = enabled
        target_state = DeviceConnectionState.CONFIGURED if enabled else DeviceConnectionState.DISABLED
        apply_connection_state_transition(conn, target_state, observed_at=now)

    cam.connection_state = map_connection_state_for_inventory(conn.connection_state)

    # Optionally synchronize an existing/new runtime Camera record for Live Monitoring reuse
    if payload.get("sync_runtime_camera") and (conn.substream_path or conn.rtsp_path):
        chosen_path = (
            conn.substream_path
            if conn.selected_monitoring_profile == "substream" and conn.substream_path
            else (conn.rtsp_path or conn.substream_path)
        )
        sanitized_uri = build_sanitized_rtsp_uri(conn.rtsp_scheme, conn.host, conn.rtsp_port, chosen_path)
        runtime_cam = db.get(Camera, conn.runtime_camera_id) if conn.runtime_camera_id else None
        if runtime_cam is None:
            runtime_cam = db.scalar(select(Camera).where(Camera.camera_inventory_id == cam.id))
        # SEC-013: Never duplicate or downgrade F03 vault credentials into legacy cameras.password_encrypted;
        # MonitoringService & routes/cameras.py resolve credentials directly from DeviceCredential via camera_inventory_id.
        if runtime_cam is None:
            runtime_cam = Camera(
                name=cam.name[:120],
                source_type="rtsp",
                source_uri=sanitized_uri,
                username=None,
                password_encrypted=None,
                location=cam.code,
                description=cam.description,
                enabled=conn.enabled,
                status="offline",
                site_id=cam.site_id,
                area_id=cam.area_id,
                site_zone_id=cam.zone_id,
                camera_inventory_id=cam.id,
            )
            db.add(runtime_cam)
            db.flush()
        else:
            runtime_cam.name = cam.name[:120]
            runtime_cam.source_type = "rtsp"
            runtime_cam.source_uri = sanitized_uri
            runtime_cam.username = None
            runtime_cam.password_encrypted = None
            runtime_cam.enabled = conn.enabled
            runtime_cam.site_id = cam.site_id
            runtime_cam.area_id = cam.area_id
            runtime_cam.site_zone_id = cam.zone_id
            runtime_cam.camera_inventory_id = cam.id
        conn.runtime_camera_id = runtime_cam.id

    record_audit(
        db,
        user,
        action="connectivity.camera.configure",
        entity_type="camera_inventory",
        entity_id=cam.id,
        details={
            "camera_code": cam.code,
            "protocol_mode": conn.protocol_mode,
            "host": conn.host,
            "rtsp_port": conn.rtsp_port,
            "rtsp_transport": conn.rtsp_transport,
            "enabled": conn.enabled,
            "is_test_source": conn.is_test_source,
            "credential_action": cred_audit,
        },
    )
    if commit:
        db.commit()
        db.refresh(conn)
    else:
        db.flush()
    return conn


def run_camera_rtsp_test(
    db: Session,
    *,
    camera_inventory_id: str,
    user: User,
    profile: str = "main",
    runner=None,
) -> dict:
    cam = db.get(CameraInventory, camera_inventory_id)
    if cam is None:
        raise LookupError("Camera inventory record not found.")
    conn = db.scalar(select(CameraConnection).where(CameraConnection.camera_inventory_id == cam.id))
    if conn is None:
        raise ValueError("Configure a camera connection before running an RTSP test.")

    path = conn.substream_path if (profile == "substream" and conn.substream_path) else (conn.rtsp_path or conn.substream_path)
    if not path:
        raise ValueError("No RTSP stream path is configured for the selected profile.")

    creds = load_connection_credentials(db, conn)
    kwargs = {}
    if runner is not None:
        kwargs["runner"] = runner
    result: RtspProbeResult = probe_rtsp_stream(
        scheme=conn.rtsp_scheme,
        host=conn.host,
        port=conn.rtsp_port,
        path=path,
        credentials=creds,
        transport=conn.rtsp_transport,
        allow_loopback=settings.loopback_sources_allowed,
        tls_verify=conn.tls_verify,
        trusted_cert_sha256=conn.trusted_cert_sha256,
        **kwargs,
    )

    now = utcnow()
    if conn.connection_state != DeviceConnectionState.DISABLED.value:
        apply_connection_state_transition(
            conn,
            result.connection_state,
            observed_at=now,
            error_code=result.error_code,
            error_message=result.error_message,
            latency_ms=result.latency_ms,
        )
    conn.stream_metadata_json = {
        **(conn.stream_metadata_json or {}),
        profile: result.to_metadata_dict(),
        "last_tested_profile": profile,
    }
    cam.connection_state = map_connection_state_for_inventory(conn.connection_state)

    if result.success:
        # Update or append a capability snapshot recording RTSP as TESTED_BY_VIMAS
        prev_snap = (
            db.get(DeviceCapabilitySnapshot, conn.current_capability_snapshot_id)
            if conn.current_capability_snapshot_id
            else None
        )
        feature_matrix = dict(prev_snap.feature_matrix_json or {}) if prev_snap else {}
        feature_matrix["rtsp"] = {
            "supported": True,
            "certainty": CapabilityEvidenceLevel.TESTED_BY_VIMAS.value,
            "evidence": f"FFprobe verified {result.video_codec} {result.width}x{result.height} via {result.transport_used}.",
        }
        if result.video_codec:
            codec_key = "h265" if result.video_codec in ("hevc", "h265") else result.video_codec
            feature_matrix[codec_key] = {
                "supported": True,
                "certainty": CapabilityEvidenceLevel.TESTED_BY_VIMAS.value,
            }
        snap = DeviceCapabilitySnapshot(
            camera_inventory_id=cam.id,
            certainty_level=CapabilityEvidenceLevel.TESTED_BY_VIMAS.value,
            verification_method="rtsp_ffprobe",
            manufacturer=prev_snap.manufacturer if prev_snap else cam.manufacturer,
            device_model=prev_snap.device_model if prev_snap else cam.device_model,
            firmware_version=prev_snap.firmware_version if prev_snap else cam.firmware_version,
            serial_masked=prev_snap.serial_masked if prev_snap else None,
            device_time_utc=prev_snap.device_time_utc if prev_snap else None,
            clock_offset_seconds=prev_snap.clock_offset_seconds if prev_snap else None,
            advertised_profiles_json=list(prev_snap.advertised_profiles_json or []) if prev_snap else [],
            conformance_verified_profiles_json=list(prev_snap.conformance_verified_profiles_json or []) if prev_snap else [],
            services_json=dict(prev_snap.services_json or {}) if prev_snap else {},
            media_profiles_json=list(prev_snap.media_profiles_json or []) if prev_snap else [],
            ptz_capabilities_json=dict(prev_snap.ptz_capabilities_json or {}) if prev_snap else {"supported": False},
            recording_capabilities_json=dict(prev_snap.recording_capabilities_json or {}) if prev_snap else {},
            event_metadata_capabilities_json=dict(prev_snap.event_metadata_capabilities_json or {}) if prev_snap else {},
            feature_matrix_json=feature_matrix,
            observed_at=now,
        )
        db.add(snap)
        db.flush()
        conn.current_capability_snapshot_id = snap.id
        cam.capability_certainty = map_certainty_for_inventory(snap.certainty_level)

        # Register canonical F02 MediaSource for LIVE_CAMERA when linked to a runtime Camera
        if conn.runtime_camera_id:
            resolve_or_create_media_source(
                db,
                source_type=SourceType.LIVE_CAMERA.value,
                display_name=cam.name,
                video_codec=result.video_codec,
                nominal_fps=result.nominal_fps,
                time_base_num=result.time_base_num,
                time_base_den=result.time_base_den,
                start_pts=result.start_pts,
                timestamp_quality=result.timestamp_quality,
                site_id=cam.site_id,
                area_id=cam.area_id,
                site_zone_id=cam.zone_id,
                camera_inventory_id=cam.id,
                camera_id=conn.runtime_camera_id,
                created_by_id=user.id,
                metadata_json={"sanitized_uri": result.sanitized_uri, "is_test_source": conn.is_test_source},
            )

    record_audit(
        db,
        user,
        action="connectivity.camera.rtsp_test",
        entity_type="camera_inventory",
        entity_id=cam.id,
        details={
            "camera_code": cam.code,
            "profile": profile,
            "success": result.success,
            "connection_state": result.connection_state.value,
            "error_code": result.error_code.value if result.error_code else None,
            "video_codec": result.video_codec,
            "resolution": f"{result.width}x{result.height}" if (result.width and result.height) else None,
        },
    )
    db.commit()
    return {
        "success": result.success,
        "connection_state": result.connection_state.value,
        "error_code": result.error_code.value if result.error_code else None,
        "error_message": result.error_message,
        "stream": result.to_metadata_dict(),
    }


def run_camera_onvif_inspection(
    db: Session,
    *,
    camera_inventory_id: str,
    user: User,
    transport_fn: SoapTransportFn | None = None,
) -> dict:
    cam = db.get(CameraInventory, camera_inventory_id)
    if cam is None:
        raise LookupError("Camera inventory record not found.")
    conn = db.scalar(select(CameraConnection).where(CameraConnection.camera_inventory_id == cam.id))
    if conn is None:
        raise ValueError("Configure a camera connection before running ONVIF inspection.")

    creds = load_connection_credentials(db, conn)
    client = OnvifClient(
        host=conn.host,
        port=conn.onvif_port or (443 if conn.onvif_use_tls else 80),
        use_tls=conn.onvif_use_tls,
        endpoint_path=conn.onvif_endpoint_path,
        credentials=creds,
        tls_verify=conn.tls_verify,
        trusted_cert_sha256=conn.trusted_cert_sha256,
        allow_loopback=settings.loopback_sources_allowed,
        transport_fn=transport_fn,
    )

    now = utcnow()
    try:
        info = client.inspect_device()
    except (OnvifError, ConnectivitySecurityError) as exc:
        state = (
            DeviceConnectionState.AUTH_FAILED
            if exc.code == SanitizedErrorCode.AUTHENTICATION_FAILED
            else (
                DeviceConnectionState.UNSUPPORTED
                if exc.code == SanitizedErrorCode.ONVIF_UNSUPPORTED
                else DeviceConnectionState.OFFLINE
            )
        )
        if conn.connection_state != DeviceConnectionState.DISABLED.value:
            apply_connection_state_transition(
                conn,
                state,
                observed_at=now,
                error_code=exc.code,
                error_message=redact_secrets(
                    exc.message, (creds.username if creds else None, creds.password if creds else None)
                ),
            )
        cam.connection_state = map_connection_state_for_inventory(conn.connection_state)
        record_audit(
            db,
            user,
            action="connectivity.camera.onvif_inspect",
            entity_type="camera_inventory",
            entity_id=cam.id,
            details={"camera_code": cam.code, "success": False, "error_code": exc.code.value},
        )
        db.commit()
        raise

    snap = DeviceCapabilitySnapshot(
        camera_inventory_id=cam.id,
        certainty_level=info["certainty_level"],
        verification_method=info["verification_method"],
        manufacturer=info["manufacturer"],
        device_model=info["device_model"],
        firmware_version=info["firmware_version"],
        serial_masked=info["serial_masked"],
        device_time_utc=info["device_time_utc"],
        clock_offset_seconds=info["clock_offset_seconds"],
        advertised_profiles_json=info["advertised_profiles"],
        conformance_verified_profiles_json=info["conformance_verified_profiles"],
        services_json=info["services"],
        media_profiles_json=info["media_profiles"],
        ptz_capabilities_json=info["ptz_capabilities"],
        recording_capabilities_json=info["recording_capabilities"],
        event_metadata_capabilities_json=info["event_metadata_capabilities"],
        feature_matrix_json=info["feature_matrix"],
        observed_at=now,
    )
    db.add(snap)
    db.flush()

    conn.current_capability_snapshot_id = snap.id
    conn.protocol_mode = ProtocolMode.ONVIF.value
    # ONVIF device response confirms service reachability; RTSP stream test remains separate.
    if conn.connection_state in (
        DeviceConnectionState.NOT_CONFIGURED.value,
        DeviceConnectionState.DISCOVERED.value,
        DeviceConnectionState.OFFLINE.value,
        DeviceConnectionState.AUTH_FAILED.value,
        DeviceConnectionState.ERROR.value,
    ):
        apply_connection_state_transition(conn, DeviceConnectionState.CONFIGURED, observed_at=now)
    conn.last_seen_at = now
    conn.last_error_code = None
    conn.last_error_message = None

    if info.get("manufacturer"):
        cam.manufacturer = info["manufacturer"][:120]
    if info.get("device_model"):
        cam.device_model = info["device_model"][:120]
    if info.get("firmware_version"):
        cam.firmware_version = info["firmware_version"][:80]
    cam.capability_certainty = map_certainty_for_inventory(snap.certainty_level)
    cam.connection_state = map_connection_state_for_inventory(conn.connection_state)

    record_audit(
        db,
        user,
        action="connectivity.camera.onvif_inspect",
        entity_type="camera_inventory",
        entity_id=cam.id,
        details={
            "camera_code": cam.code,
            "success": True,
            "manufacturer": snap.manufacturer,
            "device_model": snap.device_model,
            "media_profile_count": len(snap.media_profiles_json or []),
            "ptz_supported": bool((snap.ptz_capabilities_json or {}).get("supported")),
        },
    )
    db.commit()
    db.refresh(snap)
    return serialize_capability_snapshot(snap) or {}


def fetch_onvif_profile_stream_uri(
    db: Session,
    *,
    camera_inventory_id: str,
    profile_token: str,
    slot: str,
    user: User,
    transport_fn: SoapTransportFn | None = None,
) -> dict:
    if slot not in ("main", "substream"):
        raise ValueError("slot must be 'main' or 'substream'.")
    cam = db.get(CameraInventory, camera_inventory_id)
    if cam is None:
        raise LookupError("Camera inventory record not found.")
    conn = db.scalar(select(CameraConnection).where(CameraConnection.camera_inventory_id == cam.id))
    if conn is None or not conn.current_capability_snapshot_id:
        raise ValueError("Run ONVIF inspection first before retrieving a profile stream URI.")
    snap = db.get(DeviceCapabilitySnapshot, conn.current_capability_snapshot_id)
    if snap is None:
        raise ValueError("Device capability snapshot not found.")

    services = snap.services_json or {}
    media_url = services.get("media2") or services.get("media")
    use_media2 = bool(services.get("media2"))
    if not media_url:
        raise OnvifError(SanitizedErrorCode.ONVIF_UNSUPPORTED, "Device does not expose an ONVIF media service.")

    creds = load_connection_credentials(db, conn)
    client = OnvifClient(
        host=conn.host,
        port=conn.onvif_port or (443 if conn.onvif_use_tls else 80),
        use_tls=conn.onvif_use_tls,
        endpoint_path=conn.onvif_endpoint_path,
        credentials=creds,
        tls_verify=conn.tls_verify,
        trusted_cert_sha256=conn.trusted_cert_sha256,
        allow_loopback=settings.loopback_sources_allowed,
        transport_fn=transport_fn,
    )
    uri_info = client.get_stream_uri(
        media_url,
        profile_token,
        transport="UDP" if conn.rtsp_transport == "udp" else "TCP",
        use_media2=use_media2,
    )

    conn.rtsp_scheme = uri_info["scheme"]
    conn.rtsp_port = int(uri_info["port"])
    if slot == "main":
        conn.rtsp_path = uri_info["path"]
        conn.selected_main_profile = profile_token
    else:
        conn.substream_path = uri_info["path"]
        conn.selected_sub_profile = profile_token

    record_audit(
        db,
        user,
        action="connectivity.camera.fetch_stream_uri",
        entity_type="camera_inventory",
        entity_id=cam.id,
        details={
            "camera_code": cam.code,
            "profile_token": profile_token,
            "slot": slot,
            "sanitized_uri": uri_info["sanitized_uri"],
        },
    )
    db.commit()
    return uri_info


# ---------------------------------------------------------------------------
# Explicit Discovery Persistence & Mapping
# ---------------------------------------------------------------------------


def serialize_discovered_device(row: DiscoveredDevice) -> dict:
    return {
        "id": row.id,
        "discovery_run_id": row.discovery_run_id,
        "device_urn": row.device_urn,
        "endpoint_address": row.endpoint_address,
        "host": row.host,
        "port": row.port,
        "xaddrs": list(row.xaddrs_json or []),
        "scopes": list(row.scopes_json or []),
        "advertised_types": list(row.advertised_types_json or []),
        "manufacturer": row.manufacturer,
        "device_model": row.device_model,
        "firmware_version": row.firmware_version,
        "interface_scope": row.interface_scope,
        "status": row.status,
        "mapped_camera_inventory_id": row.mapped_camera_inventory_id,
        "mapped_recorder_id": row.mapped_recorder_id,
        "discovered_at": _iso(row.discovered_at),
        "last_seen_at": _iso(row.last_seen_at),
    }


def run_explicit_onvif_discovery(
    db: Session,
    *,
    interface_or_subnet: str,
    timeout_seconds: float | None,
    user: User,
    enforce_rate_limit: bool = True,
    datagram_exchange=None,
) -> dict:
    run_id = str(uuid4())
    result = discover_onvif_devices(
        interface_or_subnet=interface_or_subnet,
        timeout_seconds=timeout_seconds,
        allow_loopback=settings.loopback_sources_allowed,
        enforce_rate_limit=enforce_rate_limit,
        datagram_exchange=datagram_exchange,
    )
    now = utcnow()
    saved: list[dict] = []
    for obs in result["devices"]:
        existing = db.scalar(
            select(DiscoveredDevice).where(
                DiscoveredDevice.device_urn == obs.device_urn,
                DiscoveredDevice.host == obs.host,
                DiscoveredDevice.port == obs.port,
            )
        )
        if existing is None:
            row = DiscoveredDevice(
                discovery_run_id=run_id,
                device_urn=obs.device_urn,
                endpoint_address=obs.endpoint_address,
                host=obs.host,
                port=obs.port,
                xaddrs_json=obs.xaddrs,
                scopes_json=obs.scopes,
                advertised_types_json=obs.advertised_types,
                manufacturer=obs.manufacturer,
                device_model=obs.device_model,
                interface_scope=result["scope_value"],
                status="DISCOVERED",
                discovered_by_id=user.id,
                discovered_at=now,
                last_seen_at=now,
            )
            db.add(row)
            db.flush()
        else:
            existing.discovery_run_id = run_id
            existing.endpoint_address = obs.endpoint_address
            existing.xaddrs_json = obs.xaddrs
            existing.scopes_json = obs.scopes
            existing.advertised_types_json = obs.advertised_types
            existing.manufacturer = obs.manufacturer or existing.manufacturer
            existing.device_model = obs.device_model or existing.device_model
            existing.interface_scope = result["scope_value"]
            existing.last_seen_at = now
            row = existing
        saved.append(serialize_discovered_device(row))

    record_audit(
        db,
        user,
        action="connectivity.discovery.onvif",
        entity_type="discovery",
        entity_id=run_id,
        details={
            "scope_kind": result["scope_kind"],
            "scope_value": result["scope_value"],
            "discovered_count": len(saved),
        },
    )
    db.commit()
    return {
        "discovery_run_id": run_id,
        "scope_kind": result["scope_kind"],
        "scope_value": result["scope_value"],
        "discovered_count": len(saved),
        "devices": saved,
    }


def map_discovered_device_to_camera(
    db: Session,
    *,
    discovered_id: str,
    camera_inventory_id: str,
    user: User,
) -> dict:
    disc = db.get(DiscoveredDevice, discovered_id)
    if disc is None:
        raise LookupError("Discovered device not found.")
    cam = db.get(CameraInventory, camera_inventory_id)
    if cam is None:
        raise LookupError("Camera inventory record not found.")

    use_tls = disc.endpoint_address.lower().startswith("https://")
    conn = upsert_camera_connection(
        db,
        camera_inventory_id=cam.id,
        payload={
            "protocol_mode": ProtocolMode.ONVIF.value,
            "host": disc.host,
            "rtsp_port": 554,
            "onvif_port": disc.port,
            "onvif_use_tls": use_tls,
            "enabled": True,
        },
        user=user,
    )
    disc.status = "MAPPED"
    disc.mapped_camera_inventory_id = cam.id
    if disc.manufacturer and not cam.manufacturer:
        cam.manufacturer = disc.manufacturer[:120]
    if disc.device_model and not cam.device_model:
        cam.device_model = disc.device_model[:120]
    cam.capability_certainty = "DISCOVERED"
    db.commit()
    return serialize_camera_connection(db, cam, conn)


# ---------------------------------------------------------------------------
# NVR / DVR Recorders & Channels
# ---------------------------------------------------------------------------


def serialize_recorder(db: Session, rec: RecorderDevice) -> dict:
    cred = db.get(DeviceCredential, rec.credential_id) if rec.credential_id else None
    snap = (
        db.get(DeviceCapabilitySnapshot, rec.current_capability_snapshot_id)
        if rec.current_capability_snapshot_id
        else None
    )
    channels = db.scalars(
        select(RecorderChannel)
        .where(RecorderChannel.recorder_id == rec.id)
        .order_by(RecorderChannel.channel_number.asc(), RecorderChannel.channel_id.asc())
    ).all()
    site = db.get(Site, rec.site_id)
    return {
        "id": rec.id,
        "site_id": rec.site_id,
        "site_name": site.name if site else None,
        "code": rec.code,
        "name": rec.name,
        "description": rec.description,
        "host": rec.host,
        "rtsp_port": rec.rtsp_port,
        "onvif_port": rec.onvif_port,
        "use_tls": rec.use_tls,
        "tls_verify": rec.tls_verify,
        "trusted_cert_sha256": rec.trusted_cert_sha256,
        "protocol_mode": rec.protocol_mode,
        "vendor_adapter": rec.vendor_adapter,
        "manufacturer": rec.manufacturer,
        "device_model": rec.device_model,
        "firmware_version": rec.firmware_version,
        "connection_state": rec.connection_state,
        "state_updated_at": _iso(rec.state_updated_at),
        "last_attempt_at": _iso(rec.last_attempt_at),
        "last_success_at": _iso(rec.last_success_at),
        "last_seen_at": _iso(rec.last_seen_at),
        "last_error_code": rec.last_error_code,
        "last_error_message": rec.last_error_message,
        "capabilities": dict(rec.capabilities_json or {}),
        "capability_snapshot": serialize_capability_snapshot(snap),
        "credentials": serialize_credential_meta(cred),
        "channels": [serialize_channel(db, ch) for ch in channels],
        "status": rec.status,
        "archived_at": _iso(rec.archived_at),
        "created_at": _iso(rec.created_at),
        "updated_at": _iso(rec.updated_at),
    }


def serialize_channel(db: Session, ch: RecorderChannel) -> dict:
    cam = db.get(CameraInventory, ch.camera_inventory_id) if ch.camera_inventory_id else None
    return {
        "id": ch.id,
        "recorder_id": ch.recorder_id,
        "channel_number": ch.channel_number,
        "channel_id": ch.channel_id,
        "name": ch.name,
        "enabled": ch.enabled,
        "rtsp_path": ch.rtsp_path,
        "substream_path": ch.substream_path,
        "recording_token": ch.recording_token,
        "profiles": list(ch.profiles_json or []),
        "recording_support": ch.recording_support,
        "camera_inventory_id": ch.camera_inventory_id,
        "camera_inventory_code": cam.code if cam else None,
        "camera_inventory_name": cam.name if cam else None,
        "created_at": _iso(ch.created_at),
        "updated_at": _iso(ch.updated_at),
    }


def serialize_retrieval_task(task: RecordingRetrievalTask) -> dict:
    return {
        "id": task.id,
        "recorder_id": task.recorder_id,
        "recorder_channel_id": task.recorder_channel_id,
        "camera_inventory_id": task.camera_inventory_id,
        "recording_token": task.recording_token,
        "start_time_utc": _iso(task.start_time_utc),
        "end_time_utc": _iso(task.end_time_utc),
        "timezone_name": task.timezone_name,
        "state": task.state,
        "progress": task.progress,
        "bytes_downloaded": task.bytes_downloaded,
        "expected_bytes": task.expected_bytes,
        "sha256": task.sha256,
        "logical_uri": f"vimas://storage/{task.relative_output_key}" if task.relative_output_key else None,
        "error_code": task.error_code,
        "error_message": task.error_message,
        "metadata": dict(task.metadata_json or {}),
        "media_source_id": task.media_source_id,
        "evidence_asset_id": task.evidence_asset_id,
        "started_at": _iso(task.started_at),
        "completed_at": _iso(task.completed_at),
        "created_at": _iso(task.created_at),
        "updated_at": _iso(task.updated_at),
    }


def map_recorder_channel_to_camera(
    db: Session,
    *,
    recorder_id: str,
    channel_id: str,
    camera_inventory_id: str | None,
    user: User,
) -> RecorderChannel:
    rec = db.get(RecorderDevice, recorder_id)
    if rec is None:
        raise LookupError("Recorder device not found.")
    ch = db.scalar(
        select(RecorderChannel).where(
            RecorderChannel.id == channel_id,
            RecorderChannel.recorder_id == rec.id,
        )
    )
    if ch is None:
        raise LookupError("Recorder channel not found.")

    if camera_inventory_id is None:
        ch.camera_inventory_id = None
    else:
        cam = db.get(CameraInventory, camera_inventory_id)
        if cam is None:
            raise LookupError("Camera inventory record not found.")
        if cam.site_id != rec.site_id:
            raise ValueError(
                "Cross-site mapping rejected: camera inventory record belongs to a different site than the recorder."
            )
        existing_map = db.scalar(
            select(RecorderChannel).where(
                RecorderChannel.camera_inventory_id == cam.id,
                RecorderChannel.id != ch.id,
            )
        )
        if existing_map is not None:
            raise ValueError(
                f"Camera '{cam.code}' is already mapped to recorder channel '{existing_map.channel_id}'."
            )
        ch.camera_inventory_id = cam.id
        cam.recorder_channel_ref = f"{rec.code}:{ch.channel_id}"[:120]

    record_audit(
        db,
        user,
        action="connectivity.recorder.map_channel",
        entity_type="recorder_channel",
        entity_id=ch.id,
        details={
            "recorder_id": rec.id,
            "channel_id": ch.channel_id,
            "camera_inventory_id": ch.camera_inventory_id,
        },
    )
    db.commit()
    db.refresh(ch)
    return ch
