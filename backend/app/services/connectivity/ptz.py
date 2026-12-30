"""F03 capability-gated manual PTZ control with movement bounds, throttling, safe Stop, and audit logging."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import logging
import threading
import time
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import settings
from app.database.models import (
    CameraConnection,
    CameraInventory,
    DeviceCapabilitySnapshot,
    DeviceCredential,
    User,
)
from app.services.connectivity.onvif import OnvifClient, OnvifError, SoapTransportFn
from app.services.connectivity.security import DeviceSecretPayload, decrypt_device_secret, redact_secrets
from app.services.connectivity.state_machine import SanitizedErrorCode
from app.services.site_registry import record_audit

logger = logging.getLogger(__name__)


class PtzControlError(RuntimeError):
    def __init__(self, code: SanitizedErrorCode, message: str, *, status_code: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


@dataclass(frozen=True, slots=True)
class PtzCommandResult:
    ok: bool
    action: str
    camera_inventory_id: str
    profile_token: str
    clamped_pan: float = 0.0
    clamped_tilt: float = 0.0
    clamped_zoom: float = 0.0
    duration_seconds: float | None = None
    preset_token: str | None = None
    auto_stop_scheduled: bool = False
    auto_stop_issued: bool = False
    auto_stop_error: str | None = None
    message: str = "PTZ command executed."


@dataclass
class _ActivePtzMove:
    camera_inventory_id: str
    ptz_url: str
    profile_token: str
    client: OnvifClient
    extra_secrets: tuple[str | None, ...]
    timer: threading.Timer | None = None
    started_at_m: float = 0.0
    duration_seconds: float = 0.0


class ManualPtzController:
    """Strictly capability-gated manual PTZ controller.

    - Never issues PTZ commands unless a device capability snapshot proves PTZ service support.
    - Enforces velocity bounds [-1.0, 1.0], max move duration, per-camera mutexes, and throttling.
    - ``stop`` is always unthrottled and executed automatically on continuous-move timeout, error, or shutdown.
    - Auto-stop failures are logged and surfaced truthfully (never swallowed).
    - Never supports autonomous/AI-driven PTZ tracking in F03.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._camera_locks: dict[str, threading.Lock] = {}
        self._last_command_at: dict[str, float] = {}
        self._stop_timers: dict[str, threading.Timer] = {}
        self._active_moves: dict[str, _ActivePtzMove] = {}
        self._last_auto_stop_status: dict[str, dict[str, Any]] = {}

    def _get_camera_lock(self, camera_inventory_id: str) -> threading.Lock:
        with self._lock:
            lock = self._camera_locks.get(camera_inventory_id)
            if lock is None:
                lock = threading.Lock()
                self._camera_locks[camera_inventory_id] = lock
            return lock

    def get_auto_stop_status(self, camera_inventory_id: str) -> dict[str, Any] | None:
        with self._lock:
            st = self._last_auto_stop_status.get(camera_inventory_id)
            return dict(st) if st is not None else None

    def active_move_count(self) -> int:
        with self._lock:
            return len(self._active_moves)

    def _cancel_timer(self, camera_inventory_id: str) -> _ActivePtzMove | None:
        with self._lock:
            t = self._stop_timers.pop(camera_inventory_id, None)
            move = self._active_moves.pop(camera_inventory_id, None)
        if t is not None:
            t.cancel()
        if move is not None and move.timer is not None:
            move.timer.cancel()
        return move

    def _record_auto_stop_status(
        self,
        camera_inventory_id: str,
        *,
        status: str,
        auto_stop_issued: bool,
        error_message: str | None = None,
    ) -> None:
        with self._lock:
            self._last_auto_stop_status[camera_inventory_id] = {
                "status": status,
                "auto_stop_issued": bool(auto_stop_issued),
                "error_message": error_message,
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }

    def _run_auto_stop_for_move(self, move: _ActivePtzMove, *, reason: str = "timeout") -> bool:
        cam_lock = self._get_camera_lock(move.camera_inventory_id)
        with cam_lock:
            with self._lock:
                current = self._active_moves.get(move.camera_inventory_id)
                if reason == "timeout" and current is not move:
                    # Superseded by a newer move or already stopped manually/on shutdown
                    return False
                if current is move:
                    self._active_moves.pop(move.camera_inventory_id, None)
                    self._stop_timers.pop(move.camera_inventory_id, None)
            try:
                move.client.ptz_stop(move.ptz_url, move.profile_token, pan_tilt=True, zoom=True)
                self._record_auto_stop_status(
                    move.camera_inventory_id,
                    status=f"succeeded:{reason}",
                    auto_stop_issued=True,
                    error_message=None,
                )
                return True
            except Exception as exc:
                redacted = redact_secrets(str(exc), move.extra_secrets)[:300]
                logger.error(
                    "PTZ auto-stop (%s) FAILED for camera %s (profile=%s): %s",
                    reason,
                    move.camera_inventory_id,
                    move.profile_token,
                    redacted,
                )
                self._record_auto_stop_status(
                    move.camera_inventory_id,
                    status=f"failed:{reason}",
                    auto_stop_issued=False,
                    error_message=redacted,
                )
                return False

    def stop_all_active_moves(self) -> dict[str, Any]:
        """Cancel all pending PTZ timers and issue ONVIF Stop to every camera currently moving (shutdown safety)."""
        with self._lock:
            moves = list(self._active_moves.values())
            for t in self._stop_timers.values():
                t.cancel()
            self._stop_timers.clear()
            self._active_moves.clear()

        stopped = 0
        failed = 0
        errors: dict[str, str] = {}
        for move in moves:
            if move.timer is not None:
                move.timer.cancel()
            ok = self._run_auto_stop_for_move(move, reason="shutdown")
            if ok:
                stopped += 1
            else:
                failed += 1
                st = self.get_auto_stop_status(move.camera_inventory_id) or {}
                errors[move.camera_inventory_id] = str(st.get("error_message") or "Unknown PTZ stop error")
        return {
            "attempted": len(moves),
            "stopped": stopped,
            "failed": failed,
            "errors": errors,
        }

    def _check_throttle(self, camera_inventory_id: str) -> None:
        min_gap_s = max(0.05, float(settings.ptz_min_command_interval_ms) / 1000.0)
        now_m = time.monotonic()
        with self._lock:
            prev = self._last_command_at.get(camera_inventory_id)
            if prev is not None and (now_m - prev) < min_gap_s:
                raise PtzControlError(
                    SanitizedErrorCode.RATE_LIMITED,
                    f"PTZ commands are rate-limited to one movement every {settings.ptz_min_command_interval_ms}ms.",
                    status_code=429,
                )
            self._last_command_at[camera_inventory_id] = now_m

    @staticmethod
    def _validate_velocity(value: float, name: str) -> float:
        if not (-1.0 <= float(value) <= 1.0):
            raise PtzControlError(
                SanitizedErrorCode.INVALID_ENDPOINT,
                f"PTZ {name} velocity/translation must be between -1.0 and 1.0.",
                status_code=422,
            )
        return round(float(value), 3)

    @staticmethod
    def _resolve_ptz_context(
        db: Session,
        camera_inventory_id: str,
    ) -> tuple[CameraInventory, CameraConnection, DeviceCapabilitySnapshot, str, str, DeviceSecretPayload | None]:
        cam = db.get(CameraInventory, camera_inventory_id)
        if cam is None:
            raise PtzControlError(SanitizedErrorCode.INVALID_ENDPOINT, "Camera inventory record not found.", status_code=404)
        conn = (
            db.query(CameraConnection)
            .filter(CameraConnection.camera_inventory_id == camera_inventory_id)
            .first()
        )
        if conn is None or not conn.enabled:
            raise PtzControlError(
                SanitizedErrorCode.PTZ_UNSUPPORTED,
                "Camera has no active F03 device connection configured.",
                status_code=409,
            )
        if not conn.current_capability_snapshot_id:
            raise PtzControlError(
                SanitizedErrorCode.PTZ_UNSUPPORTED,
                "PTZ capabilities have not been inspected on this device yet. Run ONVIF inspection first.",
                status_code=409,
            )
        snap = db.get(DeviceCapabilitySnapshot, conn.current_capability_snapshot_id)
        if snap is None:
            raise PtzControlError(
                SanitizedErrorCode.PTZ_UNSUPPORTED,
                "Device capability snapshot is unavailable.",
                status_code=409,
            )
        ptz_caps = snap.ptz_capabilities_json or {}
        ptz_url = (snap.services_json or {}).get("ptz")
        if not ptz_caps.get("supported") or not ptz_url:
            raise PtzControlError(
                SanitizedErrorCode.PTZ_UNSUPPORTED,
                "Device capability inspection confirmed PTZ control is not supported on this camera.",
                status_code=409,
            )

        profile_token = conn.selected_main_profile or conn.selected_sub_profile
        if not profile_token:
            profiles = snap.media_profiles_json or []
            if profiles:
                profile_token = profiles[0].get("token")
        if not profile_token:
            raise PtzControlError(
                SanitizedErrorCode.PROFILE_NOT_FOUND,
                "No ONVIF media profile token is configured for PTZ commands.",
                status_code=409,
            )

        creds: DeviceSecretPayload | None = None
        if conn.credential_id:
            cred_row = db.get(DeviceCredential, conn.credential_id)
            if cred_row is not None:
                creds = decrypt_device_secret(
                    cred_row.nonce_b64,
                    cred_row.ciphertext_b64,
                    salt_b64=cred_row.salt_b64,
                    scheme=cred_row.scheme,
                )

        return cam, conn, snap, str(ptz_url), str(profile_token), creds

    def execute_command(
        self,
        db: Session,
        *,
        camera_inventory_id: str,
        user: User,
        action: str,
        pan: float = 0.0,
        tilt: float = 0.0,
        zoom: float = 0.0,
        duration_seconds: float = 1.0,
        preset_token: str | None = None,
        confirm_preset: bool = False,
        transport_fn: SoapTransportFn | None = None,
    ) -> PtzCommandResult:
        norm_action = (action or "").strip().lower()
        if norm_action not in {"continuous_move", "relative_move", "goto_preset", "stop"}:
            raise PtzControlError(
                SanitizedErrorCode.INVALID_ENDPOINT,
                "Unsupported PTZ action. Use continuous_move, relative_move, goto_preset, or stop.",
                status_code=422,
            )

        cam, conn, snap, ptz_url, profile_token, creds = self._resolve_ptz_context(db, camera_inventory_id)
        ptz_caps = snap.ptz_capabilities_json or {}

        # Capability gate per operation
        if norm_action == "continuous_move" and not ptz_caps.get("continuous_move"):
            raise PtzControlError(
                SanitizedErrorCode.PTZ_UNSUPPORTED,
                "This camera does not report continuous PTZ movement support.",
                status_code=409,
            )
        if norm_action == "relative_move" and not ptz_caps.get("relative_move"):
            raise PtzControlError(
                SanitizedErrorCode.PTZ_UNSUPPORTED,
                "This camera does not report relative PTZ movement support.",
                status_code=409,
            )
        if norm_action in ("continuous_move", "relative_move") and abs(float(zoom)) > 0.0 and not ptz_caps.get("zoom"):
            raise PtzControlError(
                SanitizedErrorCode.PTZ_UNSUPPORTED,
                "This camera does not report optical/PTZ zoom support.",
                status_code=409,
            )
        if norm_action == "goto_preset":
            if not ptz_caps.get("presets_supported"):
                raise PtzControlError(
                    SanitizedErrorCode.PTZ_UNSUPPORTED,
                    "This camera does not report PTZ preset support.",
                    status_code=409,
                )
            if not preset_token or not preset_token.strip():
                raise PtzControlError(
                    SanitizedErrorCode.INVALID_ENDPOINT,
                    "preset_token is required for goto_preset.",
                    status_code=422,
                )
            if not confirm_preset:
                raise PtzControlError(
                    SanitizedErrorCode.INVALID_ENDPOINT,
                    "Explicit operator confirmation (confirm_preset=true) is required before moving to a PTZ preset.",
                    status_code=400,
                )

        # Rate-limit movements, NEVER throttle Stop!
        if norm_action != "stop":
            self._check_throttle(camera_inventory_id)

        v_pan = self._validate_velocity(pan, "pan")
        v_tilt = self._validate_velocity(tilt, "tilt")
        v_zoom = self._validate_velocity(zoom, "zoom")
        max_dur = float(settings.ptz_max_move_seconds)
        dur = min(max_dur, max(0.1, float(duration_seconds)))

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

        auto_stop_scheduled = False
        auto_stop_issued = False
        auto_stop_error: str | None = None
        outcome = "succeeded"
        err_msg: str | None = None
        extra_secrets = (creds.username if creds else None, creds.password if creds else None)
        cam_lock = self._get_camera_lock(camera_inventory_id)
        try:
            with cam_lock:
                if norm_action == "stop":
                    prev_move = self._cancel_timer(camera_inventory_id)
                    client.ptz_stop(ptz_url, profile_token, pan_tilt=True, zoom=True)
                    if prev_move is not None:
                        self._record_auto_stop_status(
                            camera_inventory_id,
                            status="cancelled_by_manual_stop",
                            auto_stop_issued=False,
                            error_message=None,
                        )
                elif norm_action == "continuous_move":
                    self._cancel_timer(camera_inventory_id)
                    client.ptz_continuous_move(
                        ptz_url,
                        profile_token,
                        pan=v_pan,
                        tilt=v_tilt,
                        zoom=v_zoom,
                        timeout_seconds=dur,
                    )
                    move = _ActivePtzMove(
                        camera_inventory_id=camera_inventory_id,
                        ptz_url=ptz_url,
                        profile_token=profile_token,
                        client=client,
                        extra_secrets=extra_secrets,
                        started_at_m=time.monotonic(),
                        duration_seconds=dur,
                    )
                    timer = threading.Timer(dur, self._run_auto_stop_for_move, args=(move,))
                    timer.daemon = True
                    move.timer = timer
                    with self._lock:
                        self._stop_timers[camera_inventory_id] = timer
                        self._active_moves[camera_inventory_id] = move
                    self._record_auto_stop_status(
                        camera_inventory_id,
                        status="scheduled",
                        auto_stop_issued=False,
                        error_message=None,
                    )
                    timer.start()
                    auto_stop_scheduled = True
                elif norm_action == "relative_move":
                    client.ptz_relative_move(ptz_url, profile_token, pan=v_pan, tilt=v_tilt, zoom=v_zoom)
                elif norm_action == "goto_preset":
                    client.ptz_goto_preset(ptz_url, profile_token, preset_token.strip())
        except OnvifError as exc:
            outcome = f"failed:{exc.code.value}"
            err_msg = redact_secrets(exc.message, extra_secrets)
            # Best-effort safe stop on continuous_move transport interruption (never swallow errors silently)
            if norm_action == "continuous_move":
                with cam_lock:
                    self._cancel_timer(camera_inventory_id)
                    try:
                        client.ptz_stop(ptz_url, profile_token, pan_tilt=True, zoom=True)
                        auto_stop_issued = True
                        self._record_auto_stop_status(
                            camera_inventory_id,
                            status="succeeded:error_recovery",
                            auto_stop_issued=True,
                            error_message=None,
                        )
                    except Exception as stop_exc:
                        auto_stop_issued = False
                        auto_stop_error = redact_secrets(str(stop_exc), extra_secrets)[:300]
                        logger.error(
                            "PTZ emergency auto-stop FAILED after continuous_move error on camera %s: %s",
                            camera_inventory_id,
                            auto_stop_error,
                        )
                        self._record_auto_stop_status(
                            camera_inventory_id,
                            status="failed:error_recovery",
                            auto_stop_issued=False,
                            error_message=auto_stop_error,
                        )
            record_audit(
                db,
                user,
                action=f"connectivity.ptz.{norm_action}",
                entity_type="camera_inventory",
                entity_id=cam.id,
                details={
                    "camera_code": cam.code,
                    "profile_token": profile_token,
                    "pan": v_pan,
                    "tilt": v_tilt,
                    "zoom": v_zoom,
                    "duration_seconds": dur if norm_action == "continuous_move" else None,
                    "preset_token": preset_token,
                    "auto_stop_issued": auto_stop_issued,
                    "auto_stop_error": auto_stop_error,
                    "outcome": outcome,
                    "error_code": exc.code.value,
                },
            )
            db.commit()
            raise PtzControlError(exc.code, err_msg, status_code=502) from exc

        record_audit(
            db,
            user,
            action=f"connectivity.ptz.{norm_action}",
            entity_type="camera_inventory",
            entity_id=cam.id,
            details={
                "camera_code": cam.code,
                "profile_token": profile_token,
                "pan": v_pan,
                "tilt": v_tilt,
                "zoom": v_zoom,
                "duration_seconds": dur if norm_action == "continuous_move" else None,
                "preset_token": preset_token,
                "auto_stop_scheduled": auto_stop_scheduled,
                "auto_stop_issued": auto_stop_issued,
                "outcome": outcome,
            },
        )
        db.commit()

        return PtzCommandResult(
            ok=True,
            action=norm_action,
            camera_inventory_id=cam.id,
            profile_token=profile_token,
            clamped_pan=v_pan,
            clamped_tilt=v_tilt,
            clamped_zoom=v_zoom,
            duration_seconds=dur if norm_action == "continuous_move" else None,
            preset_token=preset_token,
            auto_stop_scheduled=auto_stop_scheduled,
            auto_stop_issued=auto_stop_issued,
            auto_stop_error=auto_stop_error,
            message=f"PTZ {norm_action} command accepted by camera.",
        )


manual_ptz_controller = ManualPtzController()
