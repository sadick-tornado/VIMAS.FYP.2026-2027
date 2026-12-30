"""Lease-coordinated automated data-retention scheduler & Legal Hold engine (VIMAS-AUD-PRV-002).

Enforces dynamic retention cutoffs across:
1. F11 Vehicle Sightings (dynamic ``vehicle_retention_days``, ref-counted deletion of
   ``vehicle_crop_evidence_id``, ``plate_crop_evidence_id``, AND ``full_frame_evidence_id``).
2. Expired unheld Events, Detections, ObjectTracks, completed VideoAnalysisJobs, EvidenceAssets,
   and orphaned managed storage artifacts (dynamic ``RETENTION_DAYS`` / ``recording.retention_days``).
3. Security logs, sessions, login attempts, and media tickets (via ``prune_expired_security_logs``).

Hard invariants:
- Never deletes any record marked ``legal_hold = True`` or linked via ``CaseSourceLink`` to an
  F10 ``IncidentCase``.
- Never unlinks a file shared by any remaining ``EvidenceAsset``, ``VehicleSighting``, ``Event``,
  or ``VideoAnalysisJob``.
- Never deletes files outside managed ``settings.storage_dir`` or inside ``phase5f_dataset_dir``.
- All managed file deletions go through ``file_deletion_outbox`` inside the DB transaction and
  are unlinked on disk strictly AFTER ``COMMIT`` (with automatic retries on ``OSError``).
- Leader-elected across workers via ``worker_leases`` (PostgreSQL & SQLite compatible).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import logging
import os
from pathlib import Path
import socket
import threading
from typing import Any, Callable
from uuid import uuid4

from sqlalchemy import case, delete, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from app.core.config import settings
from app.database.models import (
    AppSetting,
    AuditLog,
    CaseSourceLink,
    Detection,
    Event,
    EvidenceAsset,
    IncidentCase,
    ObjectTrack,
    ReviewRecord,
    VehicleSighting,
    VideoAnalysisJob,
    WorkerLease,
    utcnow,
)
from app.database.session import SessionLocal
from app.services.analysis.dataset_import import is_contained_in_dataset_root
from app.services.analysis.jobs import is_active_status
from app.services.storage_outbox import (
    drain_file_deletion_outbox,
    enqueue_file_deletion,
    enqueue_managed_path_deletion,
)


logger = logging.getLogger("vimas.retention_worker")

ACTIVE_CASE_HOLD_STATUSES: frozenset[str] = frozenset(
    {"OPEN", "ACKNOWLEDGED", "IN_INVESTIGATION", "ESCALATED", "REOPENED"}
)

_MANAGED_SWEEP_SUBDIRS: tuple[str, ...] = (
    "uploads/sources",
    "uploads/analysis_output",
    "uploads/analysis_results",
    "snapshots",
    "recordings",
    "analysis/thumbnails",
)


def resolve_media_retention_days(db: Session) -> int:
    """Resolve active media/event retention days dynamically.

    Honors persisted ``app_settings['recording'].retention_days`` when explicitly configured by
    an administrator; otherwise honors ``settings.retention_days`` (``RETENTION_DAYS``, default 30).
    """
    row = db.get(AppSetting, "recording")
    if row and isinstance(row.value, dict):
        raw = row.value.get("retention_days")
        if raw is not None:
            try:
                return max(1, min(3650, int(raw)))
            except (TypeError, ValueError):
                pass
    return max(1, min(3650, int(settings.retention_days)))


def _active_case_protected_ids(db: Session) -> tuple[set[str], set[str], set[str]]:
    """Return ``(all_case_event_ids, all_case_sighting_ids, held_evidence_ids)``.

    Any event or vehicle sighting linked to a ``CaseSourceLink`` cannot be hard-deleted because
    of ``ON DELETE RESTRICT`` (F10 provenance); records linked to open/active cases are also
    strictly protected along with their associated ``EvidenceAsset`` rows.
    """
    link_rows = db.execute(
        select(
            CaseSourceLink.event_id,
            CaseSourceLink.vehicle_sighting_id,
            IncidentCase.status,
        ).join(IncidentCase, IncidentCase.id == CaseSourceLink.case_id)
    ).all()

    linked_event_ids: set[str] = set()
    linked_sighting_ids: set[str] = set()
    for ev_id, vs_id, _status in link_rows:
        if ev_id:
            linked_event_ids.add(str(ev_id))
        if vs_id:
            linked_sighting_ids.add(str(vs_id))

    held_evidence_ids: set[str] = set(
        str(eid)
        for eid in db.scalars(
            select(EvidenceAsset.id).where(EvidenceAsset.legal_hold.is_(True))
        ).all()
    )
    if linked_event_ids:
        held_evidence_ids.update(
            str(eid)
            for eid in db.scalars(
                select(EvidenceAsset.id).where(EvidenceAsset.event_id.in_(linked_event_ids))
            ).all()
        )
    if linked_sighting_ids:
        for v_eid, p_eid, f_eid in db.execute(
            select(
                VehicleSighting.vehicle_crop_evidence_id,
                VehicleSighting.plate_crop_evidence_id,
                VehicleSighting.full_frame_evidence_id,
            ).where(VehicleSighting.id.in_(linked_sighting_ids))
        ).all():
            for eid in (v_eid, p_eid, f_eid):
                if eid:
                    held_evidence_ids.add(str(eid))

    return linked_event_ids, linked_sighting_ids, held_evidence_ids


def _enqueue_unreferenced_evidence_assets(
    db: Session,
    candidate_asset_ids: set[str],
    *,
    held_evidence_ids: set[str],
    reason: str,
    dry_run: bool = False,
) -> tuple[int, int]:
    """Delete unheld, zero-reference ``EvidenceAsset`` rows and enqueue managed storage keys.

    Returns ``(assets_deleted_count, outbox_enqueued_count)``.
    """
    if not candidate_asset_ids:
        return 0, 0

    eligible_ids = {aid for aid in candidate_asset_ids if aid not in held_evidence_ids}
    if not eligible_ids:
        return 0, 0

    assets = list(
        db.scalars(
            select(EvidenceAsset).where(
                EvidenceAsset.id.in_(eligible_ids),
                EvidenceAsset.legal_hold.is_(False),
            )
        ).all()
    )
    if not assets:
        return 0, 0

    deleted_assets = 0
    enqueued_files = 0
    keys_to_check: list[tuple[str, str]] = []

    for asset in assets:
        aid = str(asset.id)
        # Verify zero remaining VehicleSighting references across all 3 evidence columns
        vs_ref = db.scalar(
            select(VehicleSighting.id)
            .where(
                or_(
                    VehicleSighting.vehicle_crop_evidence_id == aid,
                    VehicleSighting.plate_crop_evidence_id == aid,
                    VehicleSighting.full_frame_evidence_id == aid,
                )
            )
            .limit(1)
        )
        if vs_ref is not None:
            continue

        # Verify zero remaining Event link if event still exists
        if asset.event_id and db.get(Event, asset.event_id) is not None:
            continue

        # Verify zero child EvidenceAsset pointing to this parent
        child_ref = db.scalar(
            select(EvidenceAsset.id)
            .where(EvidenceAsset.parent_asset_id == aid, EvidenceAsset.id != aid)
            .limit(1)
        )
        if child_ref is not None:
            continue

        deleted_assets += 1
        if asset.storage_domain == "storage" and asset.storage_key:
            keys_to_check.append((str(asset.storage_domain), str(asset.storage_key)))
        if not dry_run:
            db.delete(asset)

    if not dry_run:
        db.flush()

    for dom, rel_key in dict.fromkeys(keys_to_check):
        still_used = db.scalar(
            select(EvidenceAsset.id)
            .where(
                EvidenceAsset.storage_domain == dom,
                EvidenceAsset.storage_key == rel_key,
            )
            .limit(1)
        )
        if still_used is not None:
            continue
        enqueued_files += 1
        if not dry_run:
            enqueue_file_deletion(
                db,
                storage_domain=dom,
                storage_key=rel_key,
                reason=reason,
            )

    return deleted_assets, enqueued_files


def prune_expired_vehicle_sightings_dynamic(
    db: Session,
    *,
    now: datetime | None = None,
    dry_run: bool = False,
) -> dict[str, int]:
    """Prune expired unheld ``VehicleSighting`` rows using dynamic ``vehicle_retention_days``.

    Checks BOTH ``created_at < now - vehicle_retention_days`` AND ``expires_at < now`` so
    shortening retention takes effect immediately on the next cycle. Protects ``legal_hold``
    and F10 case-linked sightings, and ref-count-cleans all three crop/full-frame evidence refs
    through ``file_deletion_outbox``.
    """
    from app.services.security_logs import resolve_vehicle_retention_days

    now_dt = now or utcnow()
    vehicle_days = resolve_vehicle_retention_days(db)
    cutoff = now_dt - timedelta(days=vehicle_days)

    _linked_events, linked_sightings, held_evidence_ids = _active_case_protected_ids(db)

    candidates = list(
        db.scalars(
            select(VehicleSighting).where(
                or_(
                    VehicleSighting.created_at < cutoff,
                    VehicleSighting.expires_at < now_dt,
                )
            )
        ).all()
    )

    pruned_sightings = 0
    skipped_legal_hold = 0
    candidate_asset_ids: set[str] = set()

    for row in candidates:
        if bool(row.legal_hold) or str(row.id) in linked_sightings:
            skipped_legal_hold += 1
            continue
        if row.event_id and str(row.event_id) in _linked_events:
            skipped_legal_hold += 1
            continue
        for eid in (
            row.vehicle_crop_evidence_id,
            row.plate_crop_evidence_id,
            row.full_frame_evidence_id,
        ):
            if eid:
                candidate_asset_ids.add(str(eid))
        pruned_sightings += 1
        if not dry_run:
            db.delete(row)

    if not dry_run and pruned_sightings:
        db.flush()

    assets_deleted, files_enqueued = _enqueue_unreferenced_evidence_assets(
        db,
        candidate_asset_ids,
        held_evidence_ids=held_evidence_ids,
        reason="retention_vehicle_sighting_expired",
        dry_run=dry_run,
    )
    return {
        "vehicle_retention_days": vehicle_days,
        "sightings_deleted": pruned_sightings,
        "sightings_skipped_legal_hold": skipped_legal_hold,
        "vehicle_evidence_deleted": assets_deleted,
        "vehicle_files_enqueued": files_enqueued,
    }


def _prune_expired_media_and_events(
    db: Session,
    *,
    now: datetime,
    dry_run: bool = False,
) -> dict[str, int]:
    """Prune expired unheld events, detections, tracks, completed jobs, evidence, and orphan files."""
    media_days = resolve_media_retention_days(db)
    cutoff = now - timedelta(days=media_days)

    linked_events, _linked_sightings, held_evidence_ids = _active_case_protected_ids(db)

    events_deleted = 0
    events_skipped_legal_hold = 0
    jobs_deleted = 0
    jobs_skipped_legal_hold = 0
    detections_deleted = 0
    tracks_deleted = 0
    evidence_deleted = 0
    files_enqueued = 0
    orphan_files_enqueued = 0

    # 1. Expired completed/terminal VideoAnalysisJobs with no case-linked or legal-held events
    expired_jobs = list(
        db.scalars(
            select(VideoAnalysisJob).where(VideoAnalysisJob.created_at < cutoff)
        ).all()
    )
    candidate_asset_ids: set[str] = set()
    for job_rec in expired_jobs:
        if is_active_status(job_rec.state):
            continue
        job_events = list(
            db.scalars(select(Event).where(Event.job_id == job_rec.id)).all()
        )
        job_has_hold = any(
            bool(ev.legal_hold) or str(ev.id) in linked_events for ev in job_events
        )
        if not job_has_hold:
            held_asset = db.scalar(
                select(EvidenceAsset.id)
                .where(
                    EvidenceAsset.job_id == job_rec.id,
                    or_(
                        EvidenceAsset.legal_hold.is_(True),
                        EvidenceAsset.id.in_(held_evidence_ids) if held_evidence_ids else False,
                    ),
                )
                .limit(1)
            )
            if held_asset is not None:
                job_has_hold = True
        if job_has_hold:
            jobs_skipped_legal_hold += 1
            continue

        # Collect job-owned paths & assets for transactional outbox deletion
        job_assets = list(
            db.scalars(select(EvidenceAsset).where(EvidenceAsset.job_id == job_rec.id)).all()
        )
        for a in job_assets:
            candidate_asset_ids.add(str(a.id))

        jobs_deleted += 1
        if not dry_run:
            job_paths = [
                job_rec.video_path,
                job_rec.original_video_path,
                job_rec.effective_processing_path,
                job_rec.output_video_path,
                job_rec.results_json_path,
            ]
            # Remove derived rows cleanly
            db.execute(delete(ReviewRecord).where(ReviewRecord.job_id == job_rec.id))
            for ev in job_events:
                db.delete(ev)
                events_deleted += 1
            for d_row in db.scalars(select(Detection).where(Detection.job_id == job_rec.id)).all():
                db.delete(d_row)
                detections_deleted += 1
            for t_row in db.scalars(select(ObjectTrack).where(ObjectTrack.job_id == job_rec.id)).all():
                db.delete(t_row)
                tracks_deleted += 1
            db.delete(job_rec)
            db.flush()

            for raw_p in dict.fromkeys(p for p in job_paths if p):
                if enqueue_managed_path_deletion(
                    db, raw_p, reason="retention_analysis_job_expired"
                ) is not None:
                    files_enqueued += 1
        else:
            events_deleted += len(job_events)

    # 2. Expired standalone/live Events (not owned by an active/held job and not legal-held)
    expired_events = list(
        db.scalars(select(Event).where(Event.occurred_at < cutoff)).all()
    )
    for ev in expired_events:
        if bool(ev.legal_hold) or str(ev.id) in linked_events:
            events_skipped_legal_hold += 1
            continue
        ev_assets = list(
            db.scalars(select(EvidenceAsset).where(EvidenceAsset.event_id == ev.id)).all()
        )
        if any(bool(a.legal_hold) or str(a.id) in held_evidence_ids for a in ev_assets):
            events_skipped_legal_hold += 1
            continue
        for a in ev_assets:
            candidate_asset_ids.add(str(a.id))

        snap_p = ev.snapshot_path
        clip_p = ev.clip_path
        events_deleted += 1
        if not dry_run:
            db.execute(delete(ReviewRecord).where(ReviewRecord.event_id == ev.id))
            db.delete(ev)
            db.flush()
            for raw_p in (snap_p, clip_p):
                if raw_p and enqueue_managed_path_deletion(
                    db, raw_p, reason="retention_event_expired"
                ) is not None:
                    files_enqueued += 1

    # 3. Expired standalone EvidenceAssets older than cutoff (unheld, unreferenced)
    old_assets = list(
        db.scalars(
            select(EvidenceAsset).where(
                EvidenceAsset.created_at < cutoff,
                EvidenceAsset.legal_hold.is_(False),
            )
        ).all()
    )
    for a in old_assets:
        candidate_asset_ids.add(str(a.id))

    a_del, a_enq = _enqueue_unreferenced_evidence_assets(
        db,
        candidate_asset_ids,
        held_evidence_ids=held_evidence_ids,
        reason="retention_media_expired",
        dry_run=dry_run,
    )
    evidence_deleted += a_del
    files_enqueued += a_enq

    # 4. Expired unlinked orphan files on disk inside managed storage subdirs (older than cutoff)
    storage_root = Path(settings.storage_dir).expanduser().resolve()
    cutoff_epoch = cutoff.timestamp()
    referenced_keys = {
        str(k)
        for k in db.scalars(
            select(EvidenceAsset.storage_key).where(EvidenceAsset.storage_domain == "storage")
        ).all()
        if k
    }
    referenced_paths: set[str] = set()
    for p1, p2, p3, p4 in db.execute(
        select(
            VideoAnalysisJob.video_path,
            VideoAnalysisJob.original_video_path,
            VideoAnalysisJob.effective_processing_path,
            VideoAnalysisJob.output_video_path,
        )
    ).all():
        for raw_p in (p1, p2, p3, p4):
            if raw_p:
                try:
                    referenced_paths.add(str(Path(raw_p).expanduser().resolve()))
                except OSError:
                    pass
    for sp, cp in db.execute(select(Event.snapshot_path, Event.clip_path)).all():
        for raw_p in (sp, cp):
            if raw_p:
                try:
                    referenced_paths.add(str(Path(raw_p).expanduser().resolve()))
                except OSError:
                    pass

    for sub in _MANAGED_SWEEP_SUBDIRS:
        sub_dir = storage_root / sub
        if not sub_dir.is_dir():
            continue
        for fpath in sub_dir.rglob("*"):
            if not fpath.is_file():
                continue
            try:
                resolved = fpath.resolve()
                if is_contained_in_dataset_root(resolved) or storage_root not in resolved.parents:
                    continue
                if resolved.stat().st_mtime >= cutoff_epoch:
                    continue
                rel_key = resolved.relative_to(storage_root).as_posix()
                if rel_key in referenced_keys or str(resolved) in referenced_paths:
                    continue
                orphan_files_enqueued += 1
                if not dry_run:
                    enqueue_file_deletion(
                        db,
                        storage_domain="storage",
                        storage_key=rel_key,
                        reason="retention_orphan_file_expired",
                    )
            except OSError:
                continue

    return {
        "media_retention_days": media_days,
        "events_deleted": events_deleted,
        "events_skipped_legal_hold": events_skipped_legal_hold,
        "jobs_deleted": jobs_deleted,
        "jobs_skipped_legal_hold": jobs_skipped_legal_hold,
        "detections_deleted": detections_deleted,
        "tracks_deleted": tracks_deleted,
        "evidence_deleted": evidence_deleted,
        "files_enqueued": files_enqueued,
        "orphan_files_enqueued": orphan_files_enqueued,
    }


def run_retention_sweep(
    *,
    session_factory: Callable[[], Session] | None = None,
    dry_run: bool = False,
    now_override: datetime | None = None,
) -> dict[str, Any]:
    """Execute one complete dynamic retention sweep and drain ``file_deletion_outbox`` post-commit."""
    from app.services.security_logs import prune_expired_security_logs

    factory = session_factory or SessionLocal
    now_dt = now_override or utcnow()

    with factory() as db:
        veh = prune_expired_vehicle_sightings_dynamic(db, now=now_dt, dry_run=dry_run)
        med = _prune_expired_media_and_events(db, now=now_dt, dry_run=dry_run)
        if dry_run:
            audit_pruned, system_pruned = 0, 0
        else:
            audit_pruned, system_pruned = prune_expired_security_logs(db)

        summary: dict[str, Any] = {
            "dry_run": bool(dry_run),
            "ran_at": now_dt.isoformat(),
            **veh,
            **med,
            "audit_logs_deleted": audit_pruned,
            "system_logs_deleted": system_pruned,
        }

        total_deleted = (
            veh["sightings_deleted"]
            + veh["vehicle_evidence_deleted"]
            + med["events_deleted"]
            + med["jobs_deleted"]
            + med["evidence_deleted"]
            + med["orphan_files_enqueued"]
            + audit_pruned
            + system_pruned
        )
        if not dry_run and total_deleted > 0:
            db.add(
                AuditLog(
                    user_id=None,
                    action="retention.sweep.completed",
                    entity_type="retention_policy",
                    entity_id="scheduled_sweep",
                    details=summary,
                )
            )

        if not dry_run:
            db.commit()
        else:
            db.rollback()

    outbox_stats = (
        {"processed": 0, "deleted": 0, "skipped": 0, "failed": 0}
        if dry_run
        else drain_file_deletion_outbox(session_factory=factory)
    )
    summary["outbox"] = outbox_stats
    return summary


class RetentionWorker:
    """Cross-platform leader-elected background retention scheduler backed by ``worker_leases``."""

    def __init__(
        self,
        *,
        session_factory: Callable[[], Session] | None = None,
        worker_name: str = "vimas_retention_worker",
        interval_seconds: float | None = None,
        lease_ttl_seconds: int = 300,
    ) -> None:
        self._session_factory = session_factory or SessionLocal
        self._worker_name = worker_name
        self._holder_id = f"{socket.gethostname()}:{os.getpid()}:{uuid4().hex[:8]}"
        self._interval_seconds = float(
            interval_seconds
            if interval_seconds is not None
            else max(60, int(settings.retention_sweep_interval_seconds))
        )
        self._lease_ttl_seconds = max(30, int(lease_ttl_seconds))
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._lease_held = False
        self._last_summary: dict[str, Any] = {}

    @property
    def is_leader(self) -> bool:
        with self._lock:
            return self._lease_held

    def _acquire_or_renew_lease(
        self,
        *,
        cycle_summary: dict[str, Any] | None = None,
        increment_cycles: bool = False,
    ) -> bool:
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
                    won = db.scalar(stmt)
                    db.commit()
                    held = won == self._holder_id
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
            logger.exception("Retention worker lease acquire/renew failed")
            with self._lock:
                self._lease_held = False
            return False

    def _release_lease(self) -> None:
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
            logger.debug("Retention worker lease release failed", exc_info=True)

    def run_once(self, *, dry_run: bool = False) -> dict[str, Any]:
        summary = run_retention_sweep(session_factory=self._session_factory, dry_run=dry_run)
        with self._lock:
            self._last_summary = summary
        if not dry_run:
            self._acquire_or_renew_lease(cycle_summary=summary, increment_cycles=True)
        return summary

    def start(self, *, initial_delay_seconds: float = 5.0, standby_failover: bool = True) -> bool:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return self._lease_held
            self._stop_event.clear()

        acquired = self._acquire_or_renew_lease()
        if not acquired and not standby_failover:
            return False

        self._thread = threading.Thread(
            target=self._loop,
            args=(max(0.0, float(initial_delay_seconds)),),
            name="vimas-retention-worker",
            daemon=True,
        )
        self._thread.start()
        return acquired

    def _loop(self, initial_delay: float) -> None:
        if initial_delay > 0 and self._stop_event.wait(timeout=initial_delay):
            self._release_lease()
            return

        while not self._stop_event.is_set():
            if self._acquire_or_renew_lease():
                try:
                    summary = run_retention_sweep(session_factory=self._session_factory)
                    with self._lock:
                        self._last_summary = summary
                    self._acquire_or_renew_lease(cycle_summary=summary, increment_cycles=True)
                except Exception:
                    logger.exception("Scheduled retention sweep failed")
            if self._stop_event.wait(timeout=self._interval_seconds):
                break

        self._release_lease()

    def stop(self, timeout: float = 3.0) -> None:
        self._stop_event.set()
        th = self._thread
        if th is not None and th.is_alive():
            th.join(timeout=timeout)
        self._release_lease()


retention_worker = RetentionWorker()
