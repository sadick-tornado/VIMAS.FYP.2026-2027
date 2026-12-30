"""F03 API routes — Camera connectivity (RTSP, ONVIF, NVR/DVR, recording retrieval, PTZ & preview)."""

from __future__ import annotations

from datetime import datetime
import threading
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.dependencies import current_user
from app.core.config import settings
from app.core.permissions import require_permission
from app.core.tenancy import assert_site_access, site_scope_sql_condition
from app.services.auth_sessions import authenticate_live_principal
from app.database.models import (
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
from app.database.session import SessionLocal, get_db
from app.services.connectivity.bulk_import import (
    apply_bulk_camera_import,
    get_bulk_import_spec,
    validate_bulk_camera_import,
)
from app.services.connectivity.nvr import (
    ADAPTER_REGISTRY,
    RecorderAdapterError,
    get_recorder_adapter,
    recording_retrieval_manager,
    validate_recording_time_range,
)
from app.services.connectivity.onvif import OnvifError
from app.services.connectivity.ptz import PtzControlError, manual_ptz_controller
from app.services.connectivity.rtsp import stream_session_manager
from app.services.connectivity.security import (
    ConnectivitySecurityError,
    CredentialVaultUnconfiguredError,
    decrypt_device_secret,
    normalize_cert_fingerprint,
    redact_secrets,
    sanitize_stream_path,
    validate_device_host,
    validate_port,
    vault_key_status,
)
from app.services.connectivity.service import (
    fetch_onvif_profile_stream_uri,
    load_connection_credentials,
    map_discovered_device_to_camera,
    map_recorder_channel_to_camera,
    run_camera_onvif_inspection,
    run_camera_rtsp_test,
    run_explicit_onvif_discovery,
    serialize_camera_connection,
    serialize_capability_snapshot,
    serialize_channel,
    serialize_discovered_device,
    serialize_recorder,
    serialize_retrieval_task,
    upsert_camera_connection,
    upsert_device_credential,
)
from app.services.connectivity.state_machine import (
    CapabilityEvidenceLevel,
    DeviceConnectionState,
    ProtocolMode,
    RecorderProtocolMode,
    RtspTransport,
    SanitizedErrorCode,
    apply_connection_state_transition,
    map_connection_state_for_inventory,
    utcnow,
)
from app.services.observations.service import SourceType, resolve_or_create_media_source
from app.services.site_registry import record_audit

router = APIRouter(prefix="/api/connectivity", tags=["connectivity"])


# ---------------------------------------------------------------------------
# Strict Request Schemas (never return credentials)
# ---------------------------------------------------------------------------


class CameraConnectionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    protocol_mode: ProtocolMode = ProtocolMode.MANUAL_RTSP
    host: str = Field(min_length=1, max_length=255)
    rtsp_port: int = Field(default=554, ge=1, le=65535)
    rtsp_scheme: str = Field(default="rtsp", pattern="^(rtsp|rtsps)$")
    rtsp_path: str | None = Field(default=None, max_length=512)
    substream_path: str | None = Field(default=None, max_length=512)
    rtsp_transport: RtspTransport = RtspTransport.TCP
    onvif_port: int | None = Field(default=80, ge=1, le=65535)
    onvif_use_tls: bool = False
    onvif_endpoint_path: str | None = Field(default="/onvif/device_service", max_length=255)
    tls_verify: bool = True
    trusted_cert_sha256: str | None = Field(default=None, max_length=96)
    selected_main_profile: str | None = Field(default=None, max_length=120)
    selected_sub_profile: str | None = Field(default=None, max_length=120)
    selected_monitoring_profile: str = Field(default="substream", pattern="^(main|substream)$")
    is_test_source: bool = False
    enabled: bool = True
    username: str | None = Field(default=None, max_length=128)
    password: str | None = Field(default=None, max_length=256)
    clear_credentials: bool = False
    sync_runtime_camera: bool = False


class RtspTestInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    profile: str = Field(default="main", pattern="^(main|substream)$")


class FetchProfileUriInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    profile_token: str = Field(min_length=1, max_length=120)
    slot: str = Field(default="main", pattern="^(main|substream)$")


class StreamControlInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    profile: str = Field(default="substream", pattern="^(main|substream)$")
    max_fps: float | None = Field(default=None, ge=1.0, le=15.0)


class OnvifDiscoveryInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    interface_or_subnet: str = Field(default="multicast", max_length=64)
    timeout_seconds: float = Field(default=4.0, ge=0.5, le=10.0)


class MapDiscoveredInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    camera_inventory_id: str = Field(min_length=1, max_length=36)


class PtzCommandInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: str = Field(pattern="^(continuous_move|relative_move|goto_preset|stop)$")
    pan: float = Field(default=0.0, ge=-1.0, le=1.0)
    tilt: float = Field(default=0.0, ge=-1.0, le=1.0)
    zoom: float = Field(default=0.0, ge=-1.0, le=1.0)
    duration_seconds: float = Field(default=1.0, ge=0.1, le=5.0)
    preset_token: str | None = Field(default=None, max_length=120)
    confirm_preset: bool = False


class RecorderCreateInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    site_id: str = Field(min_length=1, max_length=36)
    code: str = Field(min_length=1, max_length=40, pattern="^[A-Za-z0-9][A-Za-z0-9_.-]{0,39}$")
    name: str = Field(min_length=1, max_length=150)
    description: str | None = Field(default=None, max_length=1000)
    host: str = Field(min_length=1, max_length=255)
    rtsp_port: int = Field(default=554, ge=1, le=65535)
    onvif_port: int | None = Field(default=80, ge=1, le=65535)
    use_tls: bool = False
    tls_verify: bool = True
    trusted_cert_sha256: str | None = Field(default=None, max_length=96)
    protocol_mode: RecorderProtocolMode = RecorderProtocolMode.ONVIF_PROFILE_G
    vendor_adapter: str = Field(default="generic_onvif", max_length=48)
    manufacturer: str | None = Field(default=None, max_length=120)
    device_model: str | None = Field(default=None, max_length=120)
    firmware_version: str | None = Field(default=None, max_length=80)
    username: str | None = Field(default=None, max_length=128)
    password: str | None = Field(default=None, max_length=256)


class RecorderUpdateInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, min_length=1, max_length=150)
    description: str | None = Field(default=None, max_length=1000)
    host: str | None = Field(default=None, min_length=1, max_length=255)
    rtsp_port: int | None = Field(default=None, ge=1, le=65535)
    onvif_port: int | None = Field(default=None, ge=1, le=65535)
    use_tls: bool | None = None
    tls_verify: bool | None = None
    trusted_cert_sha256: str | None = Field(default=None, max_length=96)
    protocol_mode: RecorderProtocolMode | None = None
    vendor_adapter: str | None = Field(default=None, max_length=48)
    manufacturer: str | None = Field(default=None, max_length=120)
    device_model: str | None = Field(default=None, max_length=120)
    firmware_version: str | None = Field(default=None, max_length=80)
    username: str | None = Field(default=None, max_length=128)
    password: str | None = Field(default=None, max_length=256)
    clear_credentials: bool = False


class RecorderChannelInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    channel_number: int = Field(ge=1, le=512)
    channel_id: str = Field(min_length=1, max_length=80)
    name: str = Field(min_length=1, max_length=150)
    enabled: bool = True
    rtsp_path: str | None = Field(default=None, max_length=512)
    substream_path: str | None = Field(default=None, max_length=512)
    recording_token: str | None = Field(default=None, max_length=120)
    recording_support: str = Field(default="UNKNOWN", pattern="^(UNKNOWN|SUPPORTED|UNSUPPORTED)$")


class MapChannelInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    camera_inventory_id: str | None = Field(default=None, max_length=36)


class RecordingSearchInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    channel_id: str | None = Field(default=None, max_length=36)
    start_time: datetime
    end_time: datetime
    timezone_name: str = Field(default="UTC", max_length=80)


class RecordingRetrieveInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    channel_id: str | None = Field(default=None, max_length=36)
    recording_token: str | None = Field(default=None, max_length=160)
    start_time: datetime
    end_time: datetime
    timezone_name: str = Field(default="UTC", max_length=80)


def _raise_connectivity_error(exc: Exception) -> None:
    if isinstance(exc, CredentialVaultUnconfiguredError):
        raise HTTPException(
            status_code=503,
            detail={"error_code": exc.code.value, "message": exc.message},
        ) from exc
    if isinstance(exc, ConnectivitySecurityError):
        raise HTTPException(
            status_code=400,
            detail={"error_code": exc.code.value, "message": exc.message},
        ) from exc
    if isinstance(exc, PtzControlError):
        raise HTTPException(
            status_code=exc.status_code,
            detail={"error_code": exc.code.value, "message": exc.message},
        ) from exc
    if isinstance(exc, (OnvifError, RecorderAdapterError)):
        status = 429 if exc.code == SanitizedErrorCode.RATE_LIMITED else (
            501 if exc.code in (
                SanitizedErrorCode.ONVIF_UNSUPPORTED,
                SanitizedErrorCode.RECORDING_RETRIEVAL_UNSUPPORTED,
            ) else 502
        )
        if exc.code == SanitizedErrorCode.AUTHENTICATION_FAILED:
            status = 401
        elif exc.code == SanitizedErrorCode.INVALID_ENDPOINT:
            status = 400
        elif exc.code == SanitizedErrorCode.INSUFFICIENT_STORAGE:
            status = 507
        raise HTTPException(
            status_code=status,
            detail={"error_code": exc.code.value, "message": exc.message},
        ) from exc
    if isinstance(exc, LookupError):
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    if isinstance(exc, ValueError):
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    raise HTTPException(status_code=500, detail="Unexpected connectivity error.") from exc


# ---------------------------------------------------------------------------
# Metadata & Health Overview
# ---------------------------------------------------------------------------


@router.get("/meta")
def connectivity_meta(_: User = Depends(current_user)) -> dict[str, Any]:
    return {
        "connection_states": [e.value for e in DeviceConnectionState],
        "protocol_modes": [e.value for e in ProtocolMode],
        "recorder_protocol_modes": [e.value for e in RecorderProtocolMode],
        "recorder_adapters": sorted(ADAPTER_REGISTRY.keys()),
        "rtsp_transports": [e.value for e in RtspTransport],
        "capability_evidence_levels": [e.value for e in CapabilityEvidenceLevel],
        "error_codes": [e.value for e in SanitizedErrorCode],
        "credential_vault": vault_key_status(),
        "limits": {
            "max_active_preview_streams": settings.max_active_preview_streams,
            "stream_idle_timeout_seconds": settings.stream_idle_timeout_seconds,
            "stream_preview_max_fps": settings.stream_preview_max_fps,
            "allow_loopback_test_sources": settings.allow_loopback_test_sources,
            "ptz_max_move_seconds": settings.ptz_max_move_seconds,
            "ptz_min_command_interval_ms": settings.ptz_min_command_interval_ms,
            "recording_max_duration_seconds": settings.recording_max_duration_seconds,
        },
        "active_stream_sessions": stream_session_manager.list_sessions(),
    }


# ---------------------------------------------------------------------------
# Camera Connections, RTSP Probing, ONVIF Inspection, Preview & PTZ
# ---------------------------------------------------------------------------


@router.get("/cameras/{camera_inventory_id}")
def get_camera_connectivity(
    camera_inventory_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
):
    cam = db.get(CameraInventory, camera_inventory_id)
    if cam is None:
        raise HTTPException(404, "Camera inventory record not found.")
    assert_site_access(db, user, cam.site_id)
    conn = db.scalar(select(CameraConnection).where(CameraConnection.camera_inventory_id == cam.id))
    return serialize_camera_connection(db, cam, conn)


@router.put("/cameras/{camera_inventory_id}")
def configure_camera_connectivity(
    camera_inventory_id: str,
    data: CameraConnectionInput,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("cameras.manage")),
):
    cam_check = db.get(CameraInventory, camera_inventory_id)
    if cam_check is not None:
        assert_site_access(db, user, cam_check.site_id)
    try:
        conn = upsert_camera_connection(
            db,
            camera_inventory_id=camera_inventory_id,
            payload=data.model_dump(),
            user=user,
        )
        cam = db.get(CameraInventory, camera_inventory_id)
        assert cam is not None
        return serialize_camera_connection(db, cam, conn)
    except Exception as exc:
        _raise_connectivity_error(exc)


@router.post("/cameras/{camera_inventory_id}/enable")
def enable_camera_connectivity(
    camera_inventory_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("cameras.manage")),
):
    cam = db.get(CameraInventory, camera_inventory_id)
    conn = db.scalar(select(CameraConnection).where(CameraConnection.camera_inventory_id == camera_inventory_id))
    if cam is None or conn is None:
        raise HTTPException(404, "Camera connection not found.")
    assert_site_access(db, user, cam.site_id)
    conn.enabled = True
    apply_connection_state_transition(conn, DeviceConnectionState.CONFIGURED)
    cam.connection_state = map_connection_state_for_inventory(conn.connection_state)
    record_audit(db, user, action="connectivity.camera.enable", entity_type="camera_inventory", entity_id=cam.id)
    db.commit()
    return serialize_camera_connection(db, cam, conn)


@router.post("/cameras/{camera_inventory_id}/disable")
def disable_camera_connectivity(
    camera_inventory_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("cameras.manage")),
):
    cam = db.get(CameraInventory, camera_inventory_id)
    conn = db.scalar(select(CameraConnection).where(CameraConnection.camera_inventory_id == camera_inventory_id))
    if cam is None or conn is None:
        raise HTTPException(404, "Camera connection not found.")
    assert_site_access(db, user, cam.site_id)
    stream_session_manager.stop_session(cam.id, "substream")
    stream_session_manager.stop_session(cam.id, "main")
    conn.enabled = False
    apply_connection_state_transition(conn, DeviceConnectionState.DISABLED)
    cam.connection_state = map_connection_state_for_inventory(conn.connection_state)
    record_audit(db, user, action="connectivity.camera.disable", entity_type="camera_inventory", entity_id=cam.id)
    db.commit()
    return serialize_camera_connection(db, cam, conn)


@router.post("/cameras/{camera_inventory_id}/test-rtsp")
def test_camera_rtsp(
    camera_inventory_id: str,
    data: RtspTestInput = RtspTestInput(),
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("cameras.manage")),
):
    try:
        return run_camera_rtsp_test(db, camera_inventory_id=camera_inventory_id, user=user, profile=data.profile)
    except Exception as exc:
        _raise_connectivity_error(exc)


@router.post("/cameras/{camera_inventory_id}/inspect-onvif")
def inspect_camera_onvif(
    camera_inventory_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("cameras.manage")),
):
    try:
        return run_camera_onvif_inspection(db, camera_inventory_id=camera_inventory_id, user=user)
    except Exception as exc:
        _raise_connectivity_error(exc)


@router.post("/cameras/{camera_inventory_id}/fetch-profile-uri")
def fetch_camera_profile_uri(
    camera_inventory_id: str,
    data: FetchProfileUriInput,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("cameras.manage")),
):
    try:
        return fetch_onvif_profile_stream_uri(
            db,
            camera_inventory_id=camera_inventory_id,
            profile_token=data.profile_token,
            slot=data.slot,
            user=user,
        )
    except Exception as exc:
        _raise_connectivity_error(exc)


@router.post("/cameras/{camera_inventory_id}/stream/start")
def start_camera_preview_stream(
    camera_inventory_id: str,
    data: StreamControlInput = StreamControlInput(),
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("cameras.manage")),
):
    cam = db.get(CameraInventory, camera_inventory_id)
    conn = db.scalar(select(CameraConnection).where(CameraConnection.camera_inventory_id == camera_inventory_id))
    if cam is None or conn is None:
        raise HTTPException(404, "Camera connection not configured.")
    assert_site_access(db, user, cam.site_id)
    if not conn.enabled:
        raise HTTPException(409, "Camera connection is disabled.")
    path = (
        conn.substream_path
        if (data.profile == "substream" and conn.substream_path)
        else (conn.rtsp_path or conn.substream_path)
    )
    if not path:
        raise HTTPException(400, "No RTSP stream path is configured for this camera.")

    try:
        creds = load_connection_credentials(db, conn)
        status = stream_session_manager.start_or_attach(
            camera_inventory_id=cam.id,
            profile_name=data.profile,
            scheme=conn.rtsp_scheme,
            host=conn.host,
            port=conn.rtsp_port,
            path=path,
            credentials=creds,
            transport=conn.rtsp_transport,
            max_fps=data.max_fps,
            is_test_source=conn.is_test_source,
            allow_loopback=settings.loopback_sources_allowed,
            tls_verify=conn.tls_verify,
            trusted_cert_sha256=conn.trusted_cert_sha256,
        )
        # Register canonical F02 MediaSource for this live camera stream when linked to runtime Camera
        if conn.runtime_camera_id:
            resolve_or_create_media_source(
                db,
                source_type=SourceType.LIVE_CAMERA.value,
                display_name=cam.name,
                site_id=cam.site_id,
                area_id=cam.area_id,
                site_zone_id=cam.zone_id,
                camera_inventory_id=cam.id,
                camera_id=conn.runtime_camera_id,
                created_by_id=user.id,
                metadata_json={"profile": data.profile, "is_test_source": conn.is_test_source},
            )
        record_audit(
            db,
            user,
            action="connectivity.stream.start",
            entity_type="camera_inventory",
            entity_id=cam.id,
            details={"profile": data.profile, "camera_code": cam.code},
        )
        db.commit()
        return status
    except RuntimeError as exc:
        if SanitizedErrorCode.STREAM_LIMIT_REACHED.value in str(exc):
            raise HTTPException(
                429,
                detail={"error_code": SanitizedErrorCode.STREAM_LIMIT_REACHED.value, "message": str(exc)},
            ) from exc
        _raise_connectivity_error(exc)
    except Exception as exc:
        _raise_connectivity_error(exc)


@router.post("/cameras/{camera_inventory_id}/stream/stop")
def stop_camera_preview_stream(
    camera_inventory_id: str,
    data: StreamControlInput = StreamControlInput(),
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("cameras.manage")),
):
    stopped = stream_session_manager.stop_session(camera_inventory_id, data.profile)
    record_audit(
        db,
        user,
        action="connectivity.stream.stop",
        entity_type="camera_inventory",
        entity_id=camera_inventory_id,
        details={"profile": data.profile, "was_active": stopped},
    )
    db.commit()
    return {"stopped": stopped, "camera_inventory_id": camera_inventory_id, "profile": data.profile}


@router.get("/cameras/{camera_inventory_id}/stream/preview")
async def preview_camera_stream(
    camera_inventory_id: str,
    request: Request,
    profile: str = Query(default="substream", pattern="^(main|substream)$"),
    ticket: str = Query(default="", description="Optional 60s single-use media ticket for non-cookie MJPEG preview."),
    db: Session = Depends(get_db),
):
    """Browser-compatible authenticated async MJPEG preview stream (never exposes RTSP credentials or blocks threadpool)."""
    principal = authenticate_live_principal(
        request,
        db,
        resource_type="camera_preview",
        resource_id=camera_inventory_id,
        ticket=ticket,
    )
    cam_preview = db.get(CameraInventory, camera_inventory_id)
    if cam_preview is not None:
        assert_site_access(db, principal.user, cam_preview.site_id)
    if stream_session_manager.get_status(camera_inventory_id, profile) is None:
        raise HTTPException(
            status_code=404,
            detail="No active preview stream session for this camera/profile. Start the stream first.",
        )
    session_factory = getattr(request.app.state, "security_log_session_factory", SessionLocal)
    return StreamingResponse(
        stream_session_manager.aiter_mjpeg(
            camera_inventory_id,
            profile,
            user_id=principal.user_id,
            session_id=principal.session_id,
            token_version=principal.token_version,
            session_factory=session_factory,
        ),
        media_type="multipart/x-mixed-replace; boundary=frame",
        headers={"Cache-Control": "no-store, no-cache, must-revalidate"},
    )


@router.get("/cameras/{camera_inventory_id}/health")
def camera_connectivity_health(
    camera_inventory_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
):
    cam = db.get(CameraInventory, camera_inventory_id)
    if cam is None:
        raise HTTPException(404, "Camera inventory record not found.")
    assert_site_access(db, user, cam.site_id)
    conn = db.scalar(select(CameraConnection).where(CameraConnection.camera_inventory_id == cam.id))
    return {
        "camera_inventory_id": cam.id,
        "camera_code": cam.code,
        "connection_state": conn.connection_state if conn else DeviceConnectionState.NOT_CONFIGURED.value,
        "state_updated_at": conn.state_updated_at.isoformat() if conn else None,
        "last_attempt_at": conn.last_attempt_at.isoformat() if (conn and conn.last_attempt_at) else None,
        "last_success_at": conn.last_success_at.isoformat() if (conn and conn.last_success_at) else None,
        "last_seen_at": conn.last_seen_at.isoformat() if (conn and conn.last_seen_at) else None,
        "last_error_code": conn.last_error_code if conn else None,
        "last_error_message": conn.last_error_message if conn else None,
        "last_latency_ms": conn.last_latency_ms if conn else None,
        "active_streams": {
            "substream": stream_session_manager.get_status(cam.id, "substream"),
            "main": stream_session_manager.get_status(cam.id, "main"),
        },
        "ptz_auto_stop_status": manual_ptz_controller.get_auto_stop_status(cam.id),
    }


@router.post("/cameras/{camera_inventory_id}/ptz")
def send_camera_ptz_command(
    camera_inventory_id: str,
    data: PtzCommandInput,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("cameras.ptz.control")),
):
    cam_ptz = db.get(CameraInventory, camera_inventory_id)
    if cam_ptz is not None:
        assert_site_access(db, user, cam_ptz.site_id)
    try:
        res = manual_ptz_controller.execute_command(
            db,
            camera_inventory_id=camera_inventory_id,
            user=user,
            action=data.action,
            pan=data.pan,
            tilt=data.tilt,
            zoom=data.zoom,
            duration_seconds=data.duration_seconds,
            preset_token=data.preset_token,
            confirm_preset=data.confirm_preset,
        )
        return {
            "ok": res.ok,
            "action": res.action,
            "camera_inventory_id": res.camera_inventory_id,
            "profile_token": res.profile_token,
            "clamped_pan": res.clamped_pan,
            "clamped_tilt": res.clamped_tilt,
            "clamped_zoom": res.clamped_zoom,
            "duration_seconds": res.duration_seconds,
            "preset_token": res.preset_token,
            "auto_stop_scheduled": res.auto_stop_scheduled,
            "auto_stop_issued": res.auto_stop_issued,
            "auto_stop_error": res.auto_stop_error,
            "message": res.message,
        }
    except Exception as exc:
        _raise_connectivity_error(exc)


# ---------------------------------------------------------------------------
# Explicit User-Triggered ONVIF Discovery
# ---------------------------------------------------------------------------


@router.post("/discovery/onvif")
def trigger_onvif_discovery(
    data: OnvifDiscoveryInput = OnvifDiscoveryInput(),
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("cameras.manage")),
):
    try:
        return run_explicit_onvif_discovery(
            db,
            interface_or_subnet=data.interface_or_subnet,
            timeout_seconds=data.timeout_seconds,
            user=user,
        )
    except Exception as exc:
        _raise_connectivity_error(exc)


@router.get("/discovery/devices")
def list_discovered_devices(
    status: str | None = Query(default=None),
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    _: User = Depends(current_user),
):
    stmt = select(DiscoveredDevice)
    if status and status.upper() != "ALL":
        stmt = stmt.where(DiscoveredDevice.status == status.upper())
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(
        stmt.order_by(DiscoveredDevice.last_seen_at.desc()).limit(limit).offset(offset)
    ).all()
    return {"items": [serialize_discovered_device(r) for r in rows], "total": total, "limit": limit, "offset": offset}


@router.post("/discovery/devices/{discovered_id}/map")
def map_discovered_device(
    discovered_id: str,
    data: MapDiscoveredInput,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("cameras.manage")),
):
    try:
        return map_discovered_device_to_camera(
            db,
            discovered_id=discovered_id,
            camera_inventory_id=data.camera_inventory_id,
            user=user,
        )
    except Exception as exc:
        _raise_connectivity_error(exc)


# ---------------------------------------------------------------------------
# NVR / DVR Recorders, Channels, Recording Search & Retrieval
# ---------------------------------------------------------------------------


@router.get("/recorders")
def list_recorders(
    site_id: str | None = Query(default=None),
    status: str = Query(default="ACTIVE"),
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
):
    if site_id:
        assert_site_access(db, user, site_id)
    stmt = select(RecorderDevice)
    site_cond = site_scope_sql_condition(RecorderDevice.site_id, user, allow_null=False)
    if site_cond is not None:
        stmt = stmt.where(site_cond)
    if site_id:
        stmt = stmt.where(RecorderDevice.site_id == site_id)
    if status.upper() != "ALL":
        stmt = stmt.where(RecorderDevice.status == status.upper())
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(stmt.order_by(RecorderDevice.name.asc()).limit(limit).offset(offset)).all()
    return {"items": [serialize_recorder(db, r) for r in rows], "total": total, "limit": limit, "offset": offset}


@router.post("/recorders", status_code=201)
def create_recorder(
    data: RecorderCreateInput,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("cameras.manage")),
):
    site = db.get(Site, data.site_id)
    if site is None:
        raise HTTPException(404, "Site not found.")
    assert_site_access(db, user, site.id)
    code = data.code.strip().upper()
    if db.scalar(select(RecorderDevice.id).where(RecorderDevice.site_id == site.id, RecorderDevice.code == code)):
        raise HTTPException(409, f"A recorder with code '{code}' already exists in this site.")
    try:
        host, _ = validate_device_host(data.host, allow_unresolved=True)
        rtsp_port = validate_port(data.rtsp_port, label="RTSP port")
        onvif_port = validate_port(data.onvif_port, label="ONVIF port") if data.onvif_port is not None else None
        trusted_fp = normalize_cert_fingerprint(data.trusted_cert_sha256)
        if data.use_tls and not data.tls_verify and not trusted_fp:
            raise ConnectivitySecurityError(
                SanitizedErrorCode.TLS_VERIFICATION_FAILED,
                "Disabling TLS verification requires an explicit 64-hex SHA-256 trusted_cert_sha256 fingerprint.",
            )
        cred_id, cred_audit = upsert_device_credential(
            db,
            existing_credential_id=None,
            label=f"recorder:{code}",
            username=data.username,
            password=data.password,
            clear_credentials=False,
            user=user,
        )
        now = utcnow()
        rec = RecorderDevice(
            site_id=site.id,
            code=code,
            name=data.name.strip(),
            description=data.description,
            host=host,
            rtsp_port=rtsp_port,
            onvif_port=onvif_port,
            use_tls=data.use_tls,
            tls_verify=data.tls_verify,
            trusted_cert_sha256=trusted_fp,
            protocol_mode=data.protocol_mode.value,
            vendor_adapter=data.vendor_adapter if data.vendor_adapter in ADAPTER_REGISTRY else "generic_onvif",
            manufacturer=data.manufacturer,
            device_model=data.device_model,
            firmware_version=data.firmware_version,
            credential_id=cred_id,
            connection_state=DeviceConnectionState.CONFIGURED.value,
            state_updated_at=now,
            status="ACTIVE",
            created_by_id=user.id,
            created_at=now,
            updated_at=now,
        )
        db.add(rec)
        db.flush()
        record_audit(
            db,
            user,
            action="connectivity.recorder.create",
            entity_type="recorder_device",
            entity_id=rec.id,
            details={"code": rec.code, "site_id": rec.site_id, "protocol_mode": rec.protocol_mode, "credential_action": cred_audit},
        )
        db.commit()
        db.refresh(rec)
        return serialize_recorder(db, rec)
    except Exception as exc:
        _raise_connectivity_error(exc)


@router.get("/recorders/{recorder_id}")
def get_recorder(
    recorder_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
):
    rec = db.get(RecorderDevice, recorder_id)
    if rec is None:
        raise HTTPException(404, "Recorder device not found.")
    assert_site_access(db, user, rec.site_id)
    return serialize_recorder(db, rec)


@router.patch("/recorders/{recorder_id}")
def update_recorder(
    recorder_id: str,
    data: RecorderUpdateInput,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("cameras.manage")),
):
    rec = db.get(RecorderDevice, recorder_id)
    if rec is None:
        raise HTTPException(404, "Recorder device not found.")
    assert_site_access(db, user, rec.site_id)
    try:
        if data.host is not None:
            rec.host, _ = validate_device_host(data.host, allow_unresolved=True)
        if data.name is not None:
            rec.name = data.name.strip()
        if data.description is not None:
            rec.description = data.description
        if data.rtsp_port is not None:
            rec.rtsp_port = validate_port(data.rtsp_port, label="RTSP port")
        if data.onvif_port is not None:
            rec.onvif_port = validate_port(data.onvif_port, label="ONVIF port")
        if data.use_tls is not None:
            rec.use_tls = data.use_tls
        if data.tls_verify is not None:
            rec.tls_verify = data.tls_verify
        if data.trusted_cert_sha256 is not None:
            rec.trusted_cert_sha256 = normalize_cert_fingerprint(data.trusted_cert_sha256)
        # SEC-016: Enforce identical TLS fingerprint-pinning invariant on PATCH as on POST create.
        if rec.use_tls and not rec.tls_verify and not rec.trusted_cert_sha256:
            raise ConnectivitySecurityError(
                SanitizedErrorCode.TLS_VERIFICATION_FAILED,
                "Disabling TLS verification requires an explicit 64-hex SHA-256 trusted_cert_sha256 fingerprint.",
            )
        if data.protocol_mode is not None:
            rec.protocol_mode = data.protocol_mode.value
        if data.vendor_adapter is not None and data.vendor_adapter in ADAPTER_REGISTRY:
            rec.vendor_adapter = data.vendor_adapter
        if data.manufacturer is not None:
            rec.manufacturer = data.manufacturer
        if data.device_model is not None:
            rec.device_model = data.device_model
        if data.firmware_version is not None:
            rec.firmware_version = data.firmware_version

        cred_id, cred_audit = upsert_device_credential(
            db,
            existing_credential_id=rec.credential_id,
            label=f"recorder:{rec.code}",
            username=data.username,
            password=data.password,
            clear_credentials=data.clear_credentials,
            user=user,
        )
        rec.credential_id = cred_id
        record_audit(
            db,
            user,
            action="connectivity.recorder.update",
            entity_type="recorder_device",
            entity_id=rec.id,
            details={"code": rec.code, "credential_action": cred_audit},
        )
        db.commit()
        db.refresh(rec)
        return serialize_recorder(db, rec)
    except Exception as exc:
        _raise_connectivity_error(exc)


@router.post("/recorders/{recorder_id}/test")
def test_recorder_connection(
    recorder_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("cameras.manage")),
):
    rec = db.get(RecorderDevice, recorder_id)
    if rec is None:
        raise HTTPException(404, "Recorder device not found.")
    creds = None
    if rec.credential_id:
        cred_row = db.get(DeviceCredential, rec.credential_id)
        if cred_row is not None:
            creds = decrypt_device_secret(
                cred_row.nonce_b64,
                cred_row.ciphertext_b64,
                salt_b64=cred_row.salt_b64,
                scheme=cred_row.scheme,
            )
    adapter = get_recorder_adapter(rec)
    now = utcnow()
    try:
        info = adapter.inspect_recorder(rec, creds)
        snap = DeviceCapabilitySnapshot(
            recorder_id=rec.id,
            certainty_level=info["certainty_level"],
            verification_method=info["verification_method"],
            manufacturer=info.get("manufacturer"),
            device_model=info.get("device_model"),
            firmware_version=info.get("firmware_version"),
            serial_masked=info.get("serial_masked"),
            device_time_utc=info.get("device_time_utc"),
            clock_offset_seconds=info.get("clock_offset_seconds"),
            advertised_profiles_json=info.get("advertised_profiles") or [],
            conformance_verified_profiles_json=info.get("conformance_verified_profiles") or [],
            services_json=info.get("services") or {},
            media_profiles_json=info.get("media_profiles") or [],
            ptz_capabilities_json=info.get("ptz_capabilities") or {},
            recording_capabilities_json=info.get("recording_capabilities") or {},
            event_metadata_capabilities_json=info.get("event_metadata_capabilities") or {},
            feature_matrix_json=info.get("feature_matrix") or {},
            observed_at=now,
        )
        db.add(snap)
        db.flush()
        rec.current_capability_snapshot_id = snap.id
        rec.capabilities_json = info.get("recording_capabilities") or {}
        if info.get("manufacturer"):
            rec.manufacturer = info["manufacturer"][:120]
        if info.get("device_model"):
            rec.device_model = info["device_model"][:120]
        if info.get("firmware_version"):
            rec.firmware_version = info["firmware_version"][:80]
        target_state = (
            DeviceConnectionState.ONLINE
            if rec.protocol_mode != RecorderProtocolMode.RTSP_CHANNELS_ONLY.value
            else DeviceConnectionState.CONFIGURED
        )
        if rec.connection_state != DeviceConnectionState.DISABLED.value:
            apply_connection_state_transition(rec, target_state, observed_at=now)
        record_audit(
            db,
            user,
            action="connectivity.recorder.test",
            entity_type="recorder_device",
            entity_id=rec.id,
            details={"success": True, "state": rec.connection_state},
        )
        db.commit()
        return {"success": True, "recorder": serialize_recorder(db, rec)}
    except (OnvifError, RecorderAdapterError, ConnectivitySecurityError) as exc:
        state = (
            DeviceConnectionState.AUTH_FAILED
            if exc.code == SanitizedErrorCode.AUTHENTICATION_FAILED
            else DeviceConnectionState.OFFLINE
        )
        if rec.connection_state != DeviceConnectionState.DISABLED.value:
            apply_connection_state_transition(
                rec,
                state,
                observed_at=now,
                error_code=exc.code,
                error_message=redact_secrets(
                    exc.message, (creds.username if creds else None, creds.password if creds else None)
                ),
            )
        db.commit()
        _raise_connectivity_error(exc)


@router.post("/recorders/{recorder_id}/channels", status_code=201)
def add_recorder_channel(
    recorder_id: str,
    data: RecorderChannelInput,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("cameras.manage")),
):
    rec = db.get(RecorderDevice, recorder_id)
    if rec is None:
        raise HTTPException(404, "Recorder device not found.")
    if db.scalar(
        select(RecorderChannel.id).where(
            RecorderChannel.recorder_id == rec.id,
            RecorderChannel.channel_id == data.channel_id,
        )
    ):
        raise HTTPException(409, f"Channel '{data.channel_id}' already exists on this recorder.")
    try:
        ch = RecorderChannel(
            recorder_id=rec.id,
            channel_number=data.channel_number,
            channel_id=data.channel_id.strip(),
            name=data.name.strip(),
            enabled=data.enabled,
            rtsp_path=sanitize_stream_path(data.rtsp_path),
            substream_path=sanitize_stream_path(data.substream_path),
            recording_token=data.recording_token,
            recording_support=data.recording_support,
            profiles_json=[],
        )
        db.add(ch)
        db.flush()
        record_audit(
            db,
            user,
            action="connectivity.recorder.add_channel",
            entity_type="recorder_channel",
            entity_id=ch.id,
            details={"recorder_id": rec.id, "channel_id": ch.channel_id},
        )
        db.commit()
        db.refresh(ch)
        return serialize_channel(db, ch)
    except Exception as exc:
        _raise_connectivity_error(exc)


@router.post("/recorders/{recorder_id}/channels/discover")
def discover_recorder_channels(
    recorder_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("cameras.manage")),
):
    rec = db.get(RecorderDevice, recorder_id)
    if rec is None:
        raise HTTPException(404, "Recorder device not found.")
    creds = None
    if rec.credential_id:
        cred_row = db.get(DeviceCredential, rec.credential_id)
        if cred_row is not None:
            creds = decrypt_device_secret(
                cred_row.nonce_b64,
                cred_row.ciphertext_b64,
                salt_b64=cred_row.salt_b64,
                scheme=cred_row.scheme,
            )
    adapter = get_recorder_adapter(rec)
    try:
        discovered = adapter.discover_channels(rec, creds)
        saved: list[dict] = []
        for item in discovered:
            existing = db.scalar(
                select(RecorderChannel).where(
                    RecorderChannel.recorder_id == rec.id,
                    RecorderChannel.channel_id == item.channel_id,
                )
            )
            if existing is None:
                ch = RecorderChannel(
                    recorder_id=rec.id,
                    channel_number=item.channel_number,
                    channel_id=item.channel_id,
                    name=item.name,
                    rtsp_path=item.rtsp_path,
                    substream_path=item.substream_path,
                    recording_token=item.recording_token,
                    profiles_json=item.profiles or [],
                    recording_support=item.recording_support,
                )
                db.add(ch)
                db.flush()
            else:
                existing.name = item.name
                existing.recording_token = item.recording_token or existing.recording_token
                existing.profiles_json = item.profiles or existing.profiles_json
                existing.recording_support = item.recording_support
                ch = existing
            saved.append(serialize_channel(db, ch))
        record_audit(
            db,
            user,
            action="connectivity.recorder.discover_channels",
            entity_type="recorder_device",
            entity_id=rec.id,
            details={"discovered_count": len(saved)},
        )
        db.commit()
        return {"recorder_id": rec.id, "channels": saved}
    except Exception as exc:
        _raise_connectivity_error(exc)


@router.post("/recorders/{recorder_id}/channels/{channel_id}/map")
def map_channel(
    recorder_id: str,
    channel_id: str,
    data: MapChannelInput,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("cameras.manage")),
):
    try:
        ch = map_recorder_channel_to_camera(
            db,
            recorder_id=recorder_id,
            channel_id=channel_id,
            camera_inventory_id=data.camera_inventory_id,
            user=user,
        )
        return serialize_channel(db, ch)
    except Exception as exc:
        _raise_connectivity_error(exc)


@router.post("/recorders/{recorder_id}/recordings/search")
def search_recorder_recordings(
    recorder_id: str,
    data: RecordingSearchInput,
    db: Session = Depends(get_db),
    _: User = Depends(current_user),
):
    rec = db.get(RecorderDevice, recorder_id)
    if rec is None:
        raise HTTPException(404, "Recorder device not found.")
    channel = (
        db.scalar(
            select(RecorderChannel).where(
                RecorderChannel.id == data.channel_id,
                RecorderChannel.recorder_id == rec.id,
            )
        )
        if data.channel_id
        else None
    )
    if data.channel_id and channel is None:
        raise HTTPException(404, "Recorder channel not found.")
    try:
        start_utc, end_utc, tz_name, duration_s = validate_recording_time_range(
            data.start_time, data.end_time, data.timezone_name
        )
        creds = None
        if rec.credential_id:
            cred_row = db.get(DeviceCredential, rec.credential_id)
            if cred_row is not None:
                creds = decrypt_device_secret(
                cred_row.nonce_b64,
                cred_row.ciphertext_b64,
                salt_b64=cred_row.salt_b64,
                scheme=cred_row.scheme,
            )
        adapter = get_recorder_adapter(rec)
        segments = adapter.search_recordings(
            rec, channel, creds, start_time_utc=start_utc, end_time_utc=end_utc
        )
        return {
            "recorder_id": rec.id,
            "channel_id": channel.id if channel else None,
            "start_time_utc": start_utc.isoformat(),
            "end_time_utc": end_utc.isoformat(),
            "timezone_name": tz_name,
            "duration_seconds": duration_s,
            "segments": segments,
        }
    except Exception as exc:
        _raise_connectivity_error(exc)


@router.post("/recorders/{recorder_id}/recordings/retrieve", status_code=202)
def retrieve_recorder_recording(
    recorder_id: str,
    data: RecordingRetrieveInput,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("cameras.manage")),
):
    rec = db.get(RecorderDevice, recorder_id)
    if rec is None:
        raise HTTPException(404, "Recorder device not found.")
    channel = (
        db.scalar(
            select(RecorderChannel).where(
                RecorderChannel.id == data.channel_id,
                RecorderChannel.recorder_id == rec.id,
            )
        )
        if data.channel_id
        else None
    )
    if data.channel_id and channel is None:
        raise HTTPException(404, "Recorder channel not found.")
    try:
        start_utc, end_utc, tz_name, _ = validate_recording_time_range(
            data.start_time, data.end_time, data.timezone_name
        )
        if rec.protocol_mode == RecorderProtocolMode.RTSP_CHANNELS_ONLY.value:
            raise RecorderAdapterError(
                SanitizedErrorCode.RECORDING_RETRIEVAL_UNSUPPORTED,
                "This recorder is RTSP-channels-only and does not support API recording retrieval.",
            )
        task = RecordingRetrievalTask(
            recorder_id=rec.id,
            recorder_channel_id=channel.id if channel else None,
            camera_inventory_id=channel.camera_inventory_id if channel else None,
            recording_token=data.recording_token or (channel.recording_token if channel else None),
            start_time_utc=start_utc,
            end_time_utc=end_utc,
            timezone_name=tz_name,
            state="queued",
            progress=0.0,
            created_by_id=user.id,
        )
        db.add(task)
        db.flush()
        record_audit(
            db,
            user,
            action="connectivity.recording.retrieve",
            entity_type="recording_retrieval_task",
            entity_id=task.id,
            details={
                "recorder_id": rec.id,
                "channel_id": channel.id if channel else None,
                "start_time_utc": start_utc.isoformat(),
                "end_time_utc": end_utc.isoformat(),
                "timezone_name": tz_name,
            },
        )
        db.commit()
        db.refresh(task)

        # FNC-007: Submit onto bounded managed ThreadPoolExecutor (tracked across shutdown/restart)
        session_factory = getattr(request.app.state, "security_log_session_factory", SessionLocal)
        recording_retrieval_manager.submit_task(task.id, session_factory=session_factory)
        return serialize_retrieval_task(task)
    except Exception as exc:
        _raise_connectivity_error(exc)


@router.get("/recordings/tasks")
def list_retrieval_tasks(
    recorder_id: str | None = Query(default=None),
    state: str | None = Query(default=None),
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    _: User = Depends(current_user),
):
    stmt = select(RecordingRetrievalTask)
    if recorder_id:
        stmt = stmt.where(RecordingRetrievalTask.recorder_id == recorder_id)
    if state:
        stmt = stmt.where(RecordingRetrievalTask.state == state.lower())
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(
        stmt.order_by(RecordingRetrievalTask.created_at.desc()).limit(limit).offset(offset)
    ).all()
    return {"items": [serialize_retrieval_task(r) for r in rows], "total": total, "limit": limit, "offset": offset}


@router.get("/recordings/tasks/{task_id}")
def get_retrieval_task(
    task_id: str,
    db: Session = Depends(get_db),
    _: User = Depends(current_user),
):
    task = db.get(RecordingRetrievalTask, task_id)
    if task is None:
        raise HTTPException(404, "Recording retrieval task not found.")
    return serialize_retrieval_task(task)


@router.post("/recordings/tasks/{task_id}/cancel")
def cancel_retrieval_task(
    task_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("cameras.manage")),
):
    try:
        task = recording_retrieval_manager.cancel_task(db, task_id)
        record_audit(
            db,
            user,
            action="connectivity.recording.cancel",
            entity_type="recording_retrieval_task",
            entity_id=task.id,
        )
        db.commit()
        return serialize_retrieval_task(task)
    except Exception as exc:
        _raise_connectivity_error(exc)


# ---------------------------------------------------------------------------
# Bulk Camera Configuration Import (YAML / JSON / CSV)
# ---------------------------------------------------------------------------


class BulkCameraImportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    content: str = Field(min_length=1, max_length=524288)
    format: str = Field(default="auto", pattern="^(auto|yaml|yml|json|csv)$")
    default_site_id: str | None = Field(default=None, max_length=36)
    duplicate_strategy: str = Field(
        default="skip",
        pattern="^(skip|update|fail_on_duplicate)$",
    )
    auto_create_hierarchy: bool = True
    skip_invalid: bool = False


@router.get("/bulk-import/spec")
def bulk_import_spec(
    _: User = Depends(current_user),
):
    """Return supported formats, schema rules, enums, and copyable script templates."""
    return get_bulk_import_spec()


@router.post("/bulk-import/validate")
def bulk_import_validate(
    data: BulkCameraImportRequest,
    db: Session = Depends(get_db),
    _: User = Depends(require_permission("cameras.manage")),
):
    """Dry-run parse & validate a bulk camera configuration script without writing to DB."""
    return validate_bulk_camera_import(
        db,
        data.content,
        format_hint=data.format,
        default_site_id=data.default_site_id,
        duplicate_strategy=data.duplicate_strategy,
        auto_create_hierarchy=data.auto_create_hierarchy,
    )


@router.post("/bulk-import/apply")
def bulk_import_apply(
    data: BulkCameraImportRequest,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("cameras.manage")),
):
    """Validate and apply a bulk camera configuration script with per-camera isolation."""
    return apply_bulk_camera_import(
        db,
        user,
        data.content,
        format_hint=data.format,
        default_site_id=data.default_site_id,
        duplicate_strategy=data.duplicate_strategy,
        auto_create_hierarchy=data.auto_create_hierarchy,
        skip_invalid=data.skip_invalid,
    )
