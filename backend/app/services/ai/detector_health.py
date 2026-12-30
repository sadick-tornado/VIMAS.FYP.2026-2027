"""Per-detector operational health states, ModelCard metadata, and rolling inference drift telemetry.

Resolves ``VIMAS-AUD-AI-006`` (Phase 3 AI/CV):
- Tracks independent detector states (``ACTIVE | DEGRADED | FAILED | DISABLED``) for
  ``general``, ``fire_smoke``, and ``vehicle_pipeline`` per camera and service-wide.
- Guarantees that a failed or unloaded Fire & Smoke detector NEVER masquerades as
  ``online`` / "no detection" — cameras transition immediately to
  ``degraded_safety_detector_offline`` with explicit operator-facing error messages and
  ``system.detector_failure`` WebSocket alerts.
- Tracks bounded rolling per-camera inference telemetry (latency P50/P95, confidence
  percentiles, abstention rate, plate format-invalid rate, stage error counts) to
  surface environmental and pipeline drift without unbounded memory growth.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from threading import RLock
from time import monotonic
from typing import Any

from app.core.ai_containment import UNVALIDATED_PROTOTYPE_STATUS
from app.services.connectivity.security import redact_secrets

STATE_ACTIVE = "ACTIVE"
STATE_DEGRADED = "DEGRADED"
STATE_FAILED = "FAILED"
STATE_DISABLED = "DISABLED"

VALID_DETECTOR_STATES = frozenset({STATE_ACTIVE, STATE_DEGRADED, STATE_FAILED, STATE_DISABLED})

CAMERA_STATUS_SAFETY_DEGRADED = "degraded_safety_detector_offline"
CAMERA_STATUS_DEGRADED = "degraded"

FIRE_SMOKE_OFFLINE_BANNER = (
    "Fire/Smoke detection unavailable — camera NOT monitored for fire"
)


def _percentile(values: list[float], p: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return round(float(ordered[0]), 2)
    idx = (len(ordered) - 1) * max(0.0, min(1.0, p))
    lo = int(idx)
    hi = min(len(ordered) - 1, lo + 1)
    frac = idx - lo
    val = ordered[lo] * (1.0 - frac) + ordered[hi] * frac
    return round(float(val), 2)


@dataclass
class DetectorSlotHealth:
    name: str
    state: str = STATE_DISABLED
    last_error: str | None = None
    consecutive_failures: int = 0
    total_failures: int = 0
    total_successes: int = 0
    last_success_at: str | None = None
    last_failure_at: str | None = None
    last_alert_monotonic: float = 0.0
    substage_statuses: dict[str, dict[str, Any]] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "state": self.state,
            "last_error": self.last_error,
            "consecutive_failures": self.consecutive_failures,
            "total_failures": self.total_failures,
            "total_successes": self.total_successes,
            "last_success_at": self.last_success_at,
            "last_failure_at": self.last_failure_at,
        }
        if self.substage_statuses:
            payload["stages"] = dict(self.substage_statuses)
        return payload


class CameraDetectorHealthTracker:
    """Thread-safe per-camera detector health state machine and bounded drift telemetry."""

    def __init__(
        self,
        *,
        general_enabled: bool = True,
        fire_smoke_enabled: bool = False,
        vehicle_enabled: bool = False,
        fire_smoke_load_error: str | None = None,
        window_size: int = 200,
    ) -> None:
        self._lock = RLock()
        self.slots: dict[str, DetectorSlotHealth] = {
            "general": DetectorSlotHealth(
                name="general",
                state=STATE_ACTIVE if general_enabled else STATE_DISABLED,
            ),
            "fire_smoke": DetectorSlotHealth(
                name="fire_smoke",
                state=(
                    STATE_FAILED
                    if fire_smoke_load_error
                    else (STATE_ACTIVE if fire_smoke_enabled else STATE_DISABLED)
                ),
                last_error=redact_secrets(fire_smoke_load_error) if fire_smoke_load_error else None,
                consecutive_failures=1 if fire_smoke_load_error else 0,
                total_failures=1 if fire_smoke_load_error else 0,
                last_failure_at=(
                    datetime.now(timezone.utc).isoformat() if fire_smoke_load_error else None
                ),
            ),
            "vehicle_pipeline": DetectorSlotHealth(
                name="vehicle_pipeline",
                state=STATE_ACTIVE if vehicle_enabled else STATE_DISABLED,
            ),
        }
        self._latencies_ms: dict[str, deque[float]] = {
            "general": deque(maxlen=window_size),
            "fire_smoke": deque(maxlen=window_size),
            "vehicle_pipeline": deque(maxlen=window_size),
        }
        self._confidences: deque[float] = deque(maxlen=window_size)
        self.frames_evaluated: int = 0
        self.abstained_count: int = 0
        self.invalid_plate_format_count: int = 0
        self.stage_errors_count: int = 0

    def set_disabled(self, slot_name: str) -> None:
        with self._lock:
            slot = self.slots.get(slot_name)
            if slot is None:
                return
            slot.state = STATE_DISABLED
            slot.last_error = None
            slot.consecutive_failures = 0
            slot.substage_statuses = {}

    def record_success(
        self,
        slot_name: str,
        *,
        latency_ms: float | None = None,
        confidences: list[float] | None = None,
        substage_statuses: dict[str, dict[str, Any]] | None = None,
    ) -> bool:
        """Record a healthy inference cycle; returns True if recovering from FAILED/DEGRADED."""
        with self._lock:
            slot = self.slots.get(slot_name)
            if slot is None:
                return False
            recovered = slot.state in (STATE_FAILED, STATE_DEGRADED)
            slot.state = STATE_ACTIVE
            slot.last_error = None
            slot.consecutive_failures = 0
            slot.total_successes += 1
            slot.last_success_at = datetime.now(timezone.utc).isoformat()
            if substage_statuses is not None:
                slot.substage_statuses = dict(substage_statuses)
            if latency_ms is not None and latency_ms >= 0:
                self._latencies_ms[slot_name].append(float(latency_ms))
            if confidences:
                for c in confidences:
                    self._confidences.append(float(c))
            if slot_name in ("general", "fire_smoke"):
                self.frames_evaluated += 1
            return recovered

    def record_failure(
        self,
        slot_name: str,
        error: str,
        *,
        degraded_only: bool = False,
        latency_ms: float | None = None,
        substage_statuses: dict[str, dict[str, Any]] | None = None,
        alert_cooldown_seconds: float = 30.0,
    ) -> bool:
        """Record a detector/stage failure; returns True if an alert should be emitted now."""
        with self._lock:
            slot = self.slots.get(slot_name)
            if slot is None:
                return False
            prev_state = slot.state
            new_state = STATE_DEGRADED if degraded_only else STATE_FAILED
            slot.state = new_state
            slot.last_error = redact_secrets(str(error or "Detector failure"))
            slot.consecutive_failures += 1
            slot.total_failures += 1
            slot.last_failure_at = datetime.now(timezone.utc).isoformat()
            if substage_statuses is not None:
                slot.substage_statuses = dict(substage_statuses)
            if latency_ms is not None and latency_ms >= 0:
                self._latencies_ms[slot_name].append(float(latency_ms))
            self.stage_errors_count += 1

            now_m = monotonic()
            should_alert = (
                prev_state != new_state
                or slot.last_alert_monotonic == 0.0
                or (now_m - slot.last_alert_monotonic) >= max(1.0, float(alert_cooldown_seconds))
            )
            if should_alert:
                slot.last_alert_monotonic = now_m
            return should_alert

    def record_vehicle_telemetry(
        self,
        *,
        abstained_count: int = 0,
        invalid_plate_format_count: int = 0,
    ) -> None:
        with self._lock:
            self.abstained_count += max(0, int(abstained_count))
            self.invalid_plate_format_count += max(0, int(invalid_plate_format_count))

    def effective_camera_status(self) -> tuple[str, str | None]:
        """Compute canonical camera status and error message; never masks safety-detector failure."""
        with self._lock:
            gen = self.slots["general"]
            fs = self.slots["fire_smoke"]
            veh = self.slots["vehicle_pipeline"]

            if fs.state in (STATE_FAILED, STATE_DEGRADED):
                detail = f" ({fs.last_error})" if fs.last_error else ""
                return (
                    CAMERA_STATUS_SAFETY_DEGRADED,
                    f"{FIRE_SMOKE_OFFLINE_BANNER}{detail}",
                )
            if gen.state == STATE_FAILED and fs.state != STATE_ACTIVE:
                return ("error", gen.last_error or "General detector failed")
            if gen.state in (STATE_FAILED, STATE_DEGRADED):
                return (
                    CAMERA_STATUS_DEGRADED,
                    f"General detector degraded: {gen.last_error or 'inference error'}",
                )
            if veh.state in (STATE_FAILED, STATE_DEGRADED):
                return (
                    CAMERA_STATUS_DEGRADED,
                    f"Vehicle intelligence degraded: {veh.last_error or 'stage error'}",
                )
            return ("online", None)

    def snapshot_states(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            return {name: slot.to_dict() for name, slot in self.slots.items()}

    def snapshot_telemetry(self) -> dict[str, Any]:
        with self._lock:
            all_lat = (
                list(self._latencies_ms["general"])
                + list(self._latencies_ms["fire_smoke"])
                + list(self._latencies_ms["vehicle_pipeline"])
            )
            confs = list(self._confidences)
            return {
                "frames_evaluated": self.frames_evaluated,
                "latency_p50_ms": _percentile(all_lat, 0.50),
                "latency_p95_ms": _percentile(all_lat, 0.95),
                "general_latency_p95_ms": _percentile(list(self._latencies_ms["general"]), 0.95),
                "fire_smoke_latency_p95_ms": _percentile(list(self._latencies_ms["fire_smoke"]), 0.95),
                "confidence_p50": _percentile(confs, 0.50),
                "confidence_p95": _percentile(confs, 0.95),
                "abstained_count": self.abstained_count,
                "invalid_plate_format_count": self.invalid_plate_format_count,
                "stage_errors_count": self.stage_errors_count,
            }


def build_model_card(
    model_cfg: dict[str, Any] | None,
    *,
    role: str,
    health_state: str,
    load_error: str | None = None,
    validation_status: str = UNVALIDATED_PROTOTYPE_STATUS,
) -> dict[str, Any]:
    """Construct a versioned runtime ModelCard summary for observability and API responses."""
    cfg = model_cfg or {}
    return {
        "schema_version": "vimas.model_card.v1",
        "model_id": str(cfg.get("id") or f"unconfigured_{role}"),
        "name": str(cfg.get("name") or role),
        "role": role,
        "sha256": cfg.get("sha256"),
        "weights_path": cfg.get("weights_path"),
        "validation_status": validation_status,
        "health_state": health_state,
        "load_error": redact_secrets(load_error) if load_error else None,
    }
