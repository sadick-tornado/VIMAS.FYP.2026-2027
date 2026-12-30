"""F09 — Cross-platform, DB-leased, resource-bounded Camera & Recorder Health Monitor Worker.

Operational guarantees (VIMAS-AUD-FNC-011):
- Zero Unix-only ``fcntl`` dependency: works across Linux, macOS, Windows, PostgreSQL, and SQLite.
- Atomic database leader lease in ``worker_leases`` (default TTL 45s, renewed every 15s) enabling
  automatic multi-worker / container failover when a leader crashes or stalls.
- Accurate cluster-wide worker status via ``worker_leases`` on both leader and non-leader API workers.
- Never holds a SQLAlchemy DB session open across network I/O.
- Non-blocking ``ThreadPoolExecutor`` cancellation (``shutdown(wait=False, cancel_futures=True)``)
  so hung probe threads NEVER stall a monitoring cycle past ``cycle_budget_seconds``.
- Periodic single-keyframe RTSP decode checks (``keyframe_check_interval_seconds``) to detect
  frozen/stalled video streams that still serve RTSP SDP headers.
- Auto-closes any stranded OPEN incidents belonging to archived devices.
- Zero F03/F04 preview decoder slot consumption; fast interruptible shutdown (<1s).
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
import logging
import os
from pathlib import Path
import random
import socket
import threading
import time
from typing import Any, Callable
from uuid import uuid4

from sqlalchemy import case, delete, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from app.database.models import (
    CameraInventory,
    DeviceHealthIncident,
    DeviceHealthState,
    RecorderDevice,
    WorkerLease,
)
from app.database.session import SessionLocal
from app.services.connectivity.state_machine import utcnow
from app.services.health_monitoring.probes import (
    DeviceProbeTarget,
    build_camera_probe_target,
    build_recorder_probe_target,
    execute_device_probe,
)
from app.services.health_monitoring.schemas import IncidentState, MonitoredDeviceType, utc_iso
from app.services.health_monitoring.service import (
    close_open_health_incidents_for_device,
    get_health_policy,
    persist_probe_outcome,
    prune_expired_health_observations,
)

logger = logging.getLogger("vimas.health_worker")

DEFAULT_WORKER_NAME = "f09_health_monitor"
DEFAULT_LEASE_TTL_SECONDS = 45.0
DEFAULT_LEASE_RENEW_SECONDS = 15.0


def _ensure_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def _default_holder_id() -> str:
    host = socket.gethostname()[:40]
    return f"{host}:{os.getpid()}:{uuid4().hex[:8]}"


class HealthMonitorWorker:
    """Single-leader DB-leased background health-monitoring scheduler with automatic failover."""

    def __init__(
        self,
        *,
        session_factory: Callable[[], Session] = SessionLocal,
        lock_file: Path | None = None,  # retained for backward-compatible caller signatures; unused (DB leases)
        probe_fn: Callable[..., Any] = execute_device_probe,
        worker_name: str = DEFAULT_WORKER_NAME,
        lease_ttl_seconds: float = DEFAULT_LEASE_TTL_SECONDS,
        renew_interval_seconds: float = DEFAULT_LEASE_RENEW_SECONDS,
        holder_id: str | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._lock_file = lock_file
        self._probe_fn = probe_fn
        self._worker_name = str(worker_name or DEFAULT_WORKER_NAME)[:80]
        self._lease_ttl_seconds = max(1.0, float(lease_ttl_seconds))
        self._renew_interval_seconds = max(0.2, min(float(renew_interval_seconds), self._lease_ttl_seconds * 0.5))
        self._holder_id = str(holder_id or _default_holder_id())[:120]

        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._lease_held = False
        self._standby_mode = False

        # Observable local runtime telemetry (no secrets)
        self._cycles_completed = 0
        self._last_cycle_started_at: datetime | None = None
        self._last_cycle_finished_at: datetime | None = None
        self._last_cycle_duration_ms: float | None = None
        self._last_cycle_checked = 0
        self._last_cycle_deferred = 0
        self._last_cycle_errors = 0
        self._last_prune_at: datetime | None = None

    @property
    def holder_id(self) -> str:
        return self._holder_id

    @property
    def worker_name(self) -> str:
        return self._worker_name

    def _acquire_or_renew_lease(
        self,
        *,
        cycle_summary: dict[str, Any] | None = None,
        increment_cycles: bool = False,
    ) -> bool:
        """Atomically acquire or renew the database leader lease in ``worker_leases``."""
        now = utcnow()
        expires = now + timedelta(seconds=self._lease_ttl_seconds)
        try:
            with self._session_factory() as db:
                bind = db.get_bind()
                dialect = bind.dialect.name if bind is not None else "sqlite"

                update_set: dict[str, Any] = {
                    "holder_id": self._holder_id,
                    "acquired_at": case(
                        (WorkerLease.holder_id == self._holder_id, WorkerLease.acquired_at),
                        else_=now,
                    ),
                    "heartbeat_at": now,
                    "expires_at": expires,
                }
                if increment_cycles:
                    update_set["last_cycle_at"] = now
                    update_set["cycles_completed"] = WorkerLease.cycles_completed + 1
                if cycle_summary is not None:
                    update_set["last_cycle_summary_json"] = cycle_summary

                base_values = {
                    "worker_name": self._worker_name,
                    "holder_id": self._holder_id,
                    "acquired_at": now,
                    "heartbeat_at": now,
                    "expires_at": expires,
                    "last_cycle_at": now if increment_cycles else None,
                    "cycles_completed": 1 if increment_cycles else 0,
                    "last_cycle_summary_json": cycle_summary or {},
                }
                eligible_where = or_(
                    WorkerLease.holder_id == self._holder_id,
                    WorkerLease.expires_at < now,
                )

                if dialect == "postgresql":
                    stmt = (
                        pg_insert(WorkerLease)
                        .values(**base_values)
                        .on_conflict_do_update(
                            index_elements=[WorkerLease.worker_name],
                            set_=update_set,
                            where=eligible_where,
                        )
                        .returning(WorkerLease.holder_id)
                    )
                    won_holder = db.scalar(stmt)
                    db.commit()
                    held = won_holder == self._holder_id
                else:
                    stmt = (
                        sqlite_insert(WorkerLease)
                        .values(**base_values)
                        .on_conflict_do_update(
                            index_elements=[WorkerLease.worker_name],
                            set_=update_set,
                            where=eligible_where,
                        )
                    )
                    db.execute(stmt)
                    db.commit()
                    row = db.get(WorkerLease, self._worker_name)
                    held = bool(row is not None and row.holder_id == self._holder_id)

                with self._lock:
                    self._lease_held = held
                return held
        except Exception:
            logger.exception("F09 DB worker lease acquire/renew failed for %s", self._worker_name)
            with self._lock:
                self._lease_held = False
            return False

    def _release_lease(self) -> None:
        """Delete lease row ONLY if currently held by this holder_id."""
        with self._lock:
            self._lease_held = False
        try:
            with self._session_factory() as db:
                db.execute(
                    delete(WorkerLease).where(
                        WorkerLease.worker_name == self._worker_name,
                        WorkerLease.holder_id == self._holder_id,
                    )
                )
                db.commit()
        except Exception:
            logger.debug("F09 DB worker lease release skipped/failed for %s", self._worker_name, exc_info=True)

    def start(
        self,
        *,
        initial_delay_seconds: float | None = None,
        standby_failover: bool = False,
    ) -> bool:
        """Start the background worker.

        Returns True when this instance immediately acquires the active leader lease.
        When ``standby_failover=True`` and another leader already holds the lease, starts a
        lightweight standby loop that automatically takes over if the leader's lease expires.
        """
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return self._lease_held

        acquired = self._acquire_or_renew_lease()
        if not acquired and not standby_failover:
            logger.info("F09 health worker lease held by another worker; running in API-only mode.")
            return False

        with self._lock:
            self._stop_event.clear()
            self._standby_mode = not acquired
            delay = (
                float(initial_delay_seconds)
                if initial_delay_seconds is not None
                else random.uniform(2.0, 6.0)
            )
            self._thread = threading.Thread(
                target=self._run_loop,
                args=(delay,),
                name=f"vimas-{self._worker_name}",
                daemon=True,
            )
            self._thread.start()
        if not acquired:
            logger.info(
                "F09 health worker started in standby failover mode (holder=%s).",
                self._holder_id,
            )
        return acquired

    def stop(self, *, timeout: float = 3.0) -> float:
        """Signal cancellation, join worker thread, and release DB lease. Returns shutdown ms."""
        t0 = time.perf_counter()
        self._stop_event.set()
        with self._lock:
            thread = self._thread
            self._thread = None
            self._standby_mode = False
        if thread is not None and thread.is_alive():
            thread.join(timeout=timeout)
        self._release_lease()
        return round((time.perf_counter() - t0) * 1000.0, 2)

    def status(self, *, db: Session | None = None) -> dict[str, Any]:
        with self._lock:
            alive = self._thread is not None and self._thread.is_alive()
            info: dict[str, Any] = {
                "running": alive and self._lease_held,
                "thread_alive": alive,
                "lease_held": self._lease_held,
                "standby_mode": alive and not self._lease_held,
                "holder_id": self._holder_id,
                "worker_name": self._worker_name,
                "lease_ttl_seconds": self._lease_ttl_seconds,
                "cycles_completed": self._cycles_completed,
                "last_cycle_started_at": utc_iso(self._last_cycle_started_at),
                "last_cycle_finished_at": utc_iso(self._last_cycle_finished_at),
                "last_cycle_duration_ms": self._last_cycle_duration_ms,
                "last_cycle_checked": self._last_cycle_checked,
                "last_cycle_deferred": self._last_cycle_deferred,
                "last_cycle_errors": self._last_cycle_errors,
            }
        if db is not None:
            try:
                lease = db.get(WorkerLease, self._worker_name)
                if lease is not None:
                    now = utcnow()
                    exp = _ensure_utc(lease.expires_at)
                    leader_active = bool(exp is not None and exp > now)
                    info["cluster_leader_active"] = leader_active
                    info["lease_holder_id"] = lease.holder_id
                    info["lease_expires_at"] = utc_iso(lease.expires_at)
                    info["lease_heartbeat_at"] = utc_iso(lease.heartbeat_at)
                    info["cluster_cycles_completed"] = int(lease.cycles_completed or 0)
                    info["cluster_last_cycle_at"] = utc_iso(lease.last_cycle_at)
                    if leader_active:
                        info["running"] = True
            except Exception:
                pass
        return info

    def _reconcile_archived_open_incidents(self, db: Session) -> int:
        """Close any stranded OPEN incidents belonging to cameras/recorders no longer ACTIVE."""
        open_incs = list(
            db.scalars(
                select(DeviceHealthIncident).where(
                    DeviceHealthIncident.state == IncidentState.OPEN.value
                )
            ).all()
        )
        if not open_incs:
            return 0
        active_cam_ids = set(
            db.scalars(select(CameraInventory.id).where(CameraInventory.status == "ACTIVE")).all()
        )
        active_rec_ids = set(
            db.scalars(select(RecorderDevice.id).where(RecorderDevice.status == "ACTIVE")).all()
        )
        closed = 0
        for inc in open_incs:
            if inc.device_type == MonitoredDeviceType.CAMERA.value and inc.device_id not in active_cam_ids:
                closed += close_open_health_incidents_for_device(
                    db, device_type=MonitoredDeviceType.CAMERA, device_id=inc.device_id
                )
            elif inc.device_type == MonitoredDeviceType.RECORDER.value and inc.device_id not in active_rec_ids:
                closed += close_open_health_incidents_for_device(
                    db, device_type=MonitoredDeviceType.RECORDER, device_id=inc.device_id
                )
        if closed:
            db.commit()
        return closed

    def run_single_cycle(self) -> dict[str, Any]:
        """Execute one bounded monitoring cycle without holding DB sessions across I/O or blocking past budget."""
        cycle_start = utcnow()
        t0 = time.perf_counter()

        # Phase 1: Short DB read — load policy, reconcile archived incidents & build detached probe targets
        with self._session_factory() as db:
            policy = get_health_policy(db)
            if not policy.enabled:
                return {"skipped": True, "reason": "policy_disabled", "checked": 0, "deferred": 0}

            try:
                self._reconcile_archived_open_incidents(db)
            except Exception:
                db.rollback()

            existing_states = {
                (s.device_type, s.device_id): s
                for s in db.scalars(select(DeviceHealthState)).all()
            }

            # Tuple: (target, include_recording_search, verify_keyframe)
            targets: list[tuple[DeviceProbeTarget, bool, bool]] = []
            cams = list(
                db.scalars(
                    select(CameraInventory)
                    .where(CameraInventory.status == "ACTIVE")
                    .order_by(CameraInventory.name.asc())
                ).all()
            )
            for cam in cams:
                st = existing_states.get((MonitoredDeviceType.CAMERA.value, cam.id))
                if st and st.backoff_until and _ensure_utc(st.backoff_until) and _ensure_utc(st.backoff_until) > cycle_start:  # type: ignore[operator]
                    continue
                target = build_camera_probe_target(db, cam)
                if target.is_configured and target.is_enabled:
                    last_kf = _ensure_utc(getattr(st, "last_keyframe_checked_at", None)) if st else None
                    keyframe_due = (
                        last_kf is None
                        or (cycle_start - last_kf).total_seconds() >= float(policy.keyframe_check_interval_seconds)
                    )
                    targets.append((target, False, keyframe_due))

            recs = list(
                db.scalars(
                    select(RecorderDevice)
                    .where(RecorderDevice.status == "ACTIVE")
                    .order_by(RecorderDevice.name.asc())
                ).all()
            )
            for rec in recs:
                st = existing_states.get((MonitoredDeviceType.RECORDER.value, rec.id))
                if st and st.backoff_until and _ensure_utc(st.backoff_until) and _ensure_utc(st.backoff_until) > cycle_start:  # type: ignore[operator]
                    continue
                target = build_recorder_probe_target(db, rec)
                if target.is_configured and target.is_enabled:
                    last_rec_chk = _ensure_utc(st.recording_checked_at) if st else None
                    rec_search_due = (
                        last_rec_chk is None
                        or (cycle_start - last_rec_chk).total_seconds() >= float(policy.recorder_search_interval_seconds)
                    )
                    targets.append((target, rec_search_due, False))

        # Phase 2: Bounded concurrent probes WITHOUT DB session open & NON-BLOCKING pool shutdown!
        checked = 0
        deferred = 0
        errors = 0
        results: list[tuple[DeviceProbeTarget, Any]] = []
        deferred_targets: list[DeviceProbeTarget] = []

        deadline = t0 + float(policy.cycle_budget_seconds)

        if targets and not self._stop_event.is_set():
            pool = ThreadPoolExecutor(
                max_workers=max(1, min(4, int(policy.max_concurrency))),
                thread_name_prefix="vimas-f09-probe",
            )
            future_map: dict[Any, DeviceProbeTarget] = {}
            try:
                for target, include_rec_search, verify_kf in targets:
                    if self._stop_event.is_set() or time.perf_counter() >= deadline:
                        deferred_targets.append(target)
                        deferred += 1
                        continue
                    per_probe_timeout = max(
                        1.0,
                        min(float(policy.probe_timeout_seconds), max(1.0, deadline - time.perf_counter())),
                    )
                    fut = pool.submit(
                        self._probe_fn,
                        target,
                        timeout_seconds=per_probe_timeout,
                        include_onvif=True,
                        include_recording_search=include_rec_search,
                        recording_window_minutes=policy.recorder_search_window_minutes,
                        verify_keyframe=verify_kf,
                    )
                    future_map[fut] = target

                remaining = max(0.05, deadline - time.perf_counter())
                try:
                    for fut in as_completed(future_map, timeout=remaining):
                        target = future_map[fut]
                        try:
                            outcome = fut.result(timeout=0.05)
                            results.append((target, outcome))
                            checked += 1
                        except Exception:
                            errors += 1
                            logger.warning(
                                "F09 probe isolated failure for %s:%s",
                                target.device_type.value,
                                target.device_id,
                            )
                        if self._stop_event.is_set() or time.perf_counter() >= deadline:
                            for rem_fut, rem_target in future_map.items():
                                if not rem_fut.done():
                                    rem_fut.cancel()
                                    deferred_targets.append(rem_target)
                                    deferred += 1
                            break
                except TimeoutError:
                    for fut, target in future_map.items():
                        if not fut.done():
                            fut.cancel()
                            deferred_targets.append(target)
                            deferred += 1
            finally:
                # FNC-011: Non-blocking shutdown so a hung probe thread NEVER stalls past cycle_budget_seconds!
                pool.shutdown(wait=False, cancel_futures=True)

        # Phase 3: Short DB write session — persist outcomes, record deferred checks, periodic prune
        with self._session_factory() as db:
            for target, outcome in results:
                try:
                    persist_probe_outcome(
                        db,
                        target=target,
                        outcome=outcome,
                        policy=policy,
                        trigger="scheduled",
                    )
                except Exception:
                    db.rollback()
                    errors += 1
                    logger.exception("F09 failed persisting outcome for %s:%s", target.device_type.value, target.device_id)

            if deferred_targets:
                for dt in deferred_targets:
                    st = db.scalar(
                        select(DeviceHealthState).where(
                            DeviceHealthState.device_type == dt.device_type.value,
                            DeviceHealthState.device_id == dt.device_id,
                        )
                    )
                    if st is not None:
                        st.deferred_count = int(st.deferred_count or 0) + 1
                db.commit()

            # Conservative retention pruning at most once every 6 hours
            if self._last_prune_at is None or (utcnow() - self._last_prune_at) >= timedelta(hours=6):
                try:
                    prune_expired_health_observations(db, retention_days=policy.retention_days)
                    self._last_prune_at = utcnow()
                except Exception:
                    db.rollback()

        dur_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        summary = {
            "skipped": False,
            "checked": checked,
            "deferred": deferred,
            "errors": errors,
            "duration_ms": dur_ms,
        }
        with self._lock:
            self._cycles_completed += 1
            self._last_cycle_started_at = cycle_start
            self._last_cycle_finished_at = utcnow()
            self._last_cycle_duration_ms = dur_ms
            self._last_cycle_checked = checked
            self._last_cycle_deferred = deferred
            self._last_cycle_errors = errors
            currently_leader = self._lease_held

        if currently_leader:
            self._acquire_or_renew_lease(cycle_summary=summary, increment_cycles=True)

        return summary

    def _wait_with_lease_renewal(self, total_seconds: float) -> bool:
        """Sleep up to total_seconds while renewing the active DB lease every renew_interval_seconds.

        Returns True if stop_event was triggered during wait.
        """
        deadline = time.monotonic() + max(0.0, float(total_seconds))
        while not self._stop_event.is_set():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            slice_s = min(remaining, self._renew_interval_seconds)
            if self._stop_event.wait(timeout=slice_s):
                return True
            if not self._acquire_or_renew_lease():
                logger.warning("F09 health worker lost DB lease (holder=%s); entering standby.", self._holder_id)
                return False
        return True

    def _run_loop(self, initial_delay: float) -> None:
        if initial_delay > 0:
            if self._lease_held:
                if self._wait_with_lease_renewal(initial_delay):
                    return
            elif self._stop_event.wait(timeout=min(initial_delay, self._renew_interval_seconds)):
                return

        while not self._stop_event.is_set():
            if not self._lease_held:
                # Standby failover mode: attempt takeover as soon as active leader expires
                if self._acquire_or_renew_lease():
                    logger.info("F09 standby worker promoted to leader (holder=%s).", self._holder_id)
                    with self._lock:
                        self._standby_mode = False
                else:
                    if self._stop_event.wait(timeout=self._renew_interval_seconds):
                        break
                    continue

            interval = 120.0
            try:
                if not self._acquire_or_renew_lease():
                    continue
                self.run_single_cycle()
                with self._session_factory() as db:
                    interval = float(get_health_policy(db).lightweight_interval_seconds)
            except Exception:
                logger.exception("F09 health worker cycle encountered an error")
                interval = 60.0

            # Add +/- 10% jitter while keeping lease renewed throughout sleep
            jittered = max(15.0, interval * random.uniform(0.9, 1.1))
            if self._wait_with_lease_renewal(jittered):
                break


health_monitor_worker = HealthMonitorWorker()
