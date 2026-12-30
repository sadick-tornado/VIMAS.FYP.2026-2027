"""Regression tests for VIMAS-AUD-PRV-002: Automated Retention Scheduler, Dynamic Cutoffs,
F10 Legal Hold protection, ref-counted full-frame + crop deletion via file_deletion_outbox,
WorkerLease coordination, and Alembic 0027 reversibility.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import os
from pathlib import Path

from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig
import pytest
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker

from app.core.config import settings
from app.core.security import hash_password
from app.database.models import (
    AppSetting,
    AuditLog,
    Camera,
    CaseSourceLink,
    Event,
    EvidenceAsset,
    FileDeletionOutbox,
    IncidentCase,
    SystemLog,
    User,
    VehicleSighting,
    VideoAnalysisJob,
    WorkerLease,
)
from app.main import app
from app.services.retention_worker import (
    RetentionWorker,
    resolve_media_retention_days,
    run_retention_sweep,
)
from app.services.storage_outbox import drain_file_deletion_outbox


@pytest.fixture()
def db_session(client):
    SessionFactory = app.state.security_log_session_factory
    session = SessionFactory()
    try:
        yield session
    finally:
        session.close()


def test_dynamic_retention_sweep_prunes_expired_and_protects_legal_hold_and_shared_assets(
    db_session, tmp_path, monkeypatch
):
    """End-to-end PRV-002 sweep verifying:
    - Shortening vehicle_retention_days immediately prunes sightings whose old expires_at is still in future
    - Vehicle cleanup deletes vehicle_crop, plate_crop, AND full_frame_evidence_id via file_deletion_outbox
    - Shared full_frame_evidence_id referenced by an active sighting is preserved on disk and DB
    - Legal-held & active-case-linked events/sightings/evidence are NEVER deleted
    - Expired unheld events, jobs, orphan disk files, and old security logs are cleanly pruned
    """
    storage_dir = tmp_path / "storage"
    for sub in ("uploads/sources", "snapshots", "recordings", "evidence/vehicles"):
        (storage_dir / sub).mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(settings, "storage_dir", storage_dir)
    monkeypatch.setattr(settings, "retention_days", 30)

    SessionFactory = sessionmaker(bind=db_session.get_bind(), expire_on_commit=False)
    now = datetime(2026, 12, 30, 12, 0, 0, tzinfo=timezone.utc)
    old_40d = now - timedelta(days=40)
    old_20d = now - timedelta(days=20)
    recent_2d = now - timedelta(days=2)

    # Configure vehicle_retention_days = 14 (shortened from 90!) & media retention = 30
    with SessionFactory() as s:
        s.add(AppSetting(key="vehicle_intelligence", value={"retention_days": 14}))
        user = User(
            name="Ret Op",
            email="ret.op@example.com",
            password_hash=hash_password("RetStrongPass!2026"),
            role="operator",
            is_active=True,
        )
        cam = Camera(name="Ret Cam", source_type="rtsp", source_uri="rtsp://192.0.2.50/s1")
        s.add_all([user, cam])
        s.flush()

        # 1. Expired vehicle sighting (20d old, old expires_at still 70d in future!) with ALL 3 evidence refs
        f_veh_exp = storage_dir / "evidence/vehicles/veh_exp.jpg"
        f_plt_exp = storage_dir / "evidence/vehicles/plt_exp.jpg"
        f_full_exp = storage_dir / "evidence/vehicles/full_exp.jpg"
        f_full_shared = storage_dir / "evidence/vehicles/full_shared.jpg"
        for fp in (f_veh_exp, f_plt_exp, f_full_exp, f_full_shared):
            fp.write_bytes(b"img-bytes")

        a_veh = EvidenceAsset(asset_type="SNAPSHOT_IMAGE", mime_type="image/jpeg", display_name="veh_exp.jpg", storage_domain="storage", storage_key="evidence/vehicles/veh_exp.jpg", created_at=old_20d)
        a_plt = EvidenceAsset(asset_type="SNAPSHOT_IMAGE", mime_type="image/jpeg", display_name="plt_exp.jpg", storage_domain="storage", storage_key="evidence/vehicles/plt_exp.jpg", created_at=old_20d)
        a_full = EvidenceAsset(asset_type="SNAPSHOT_IMAGE", mime_type="image/jpeg", display_name="full_exp.jpg", storage_domain="storage", storage_key="evidence/vehicles/full_exp.jpg", created_at=old_20d)
        a_shared = EvidenceAsset(asset_type="SNAPSHOT_IMAGE", mime_type="image/jpeg", display_name="full_shared.jpg", storage_domain="storage", storage_key="evidence/vehicles/full_shared.jpg", created_at=old_20d)
        s.add_all([a_veh, a_plt, a_full, a_shared])
        s.flush()

        vs_expired = VehicleSighting(
            source_scope_key="ret-exp-1",
            vehicle_crop_evidence_id=a_veh.id,
            plate_crop_evidence_id=a_plt.id,
            full_frame_evidence_id=a_full.id,
            created_at=old_20d,
            expires_at=now + timedelta(days=70),  # Frozen old 90d expiry must NOT block dynamic 14d prune!
        )
        vs_exp_sharing = VehicleSighting(
            source_scope_key="ret-exp-shared",
            full_frame_evidence_id=a_shared.id,
            created_at=old_20d,
            expires_at=now + timedelta(days=70),
        )
        vs_fresh_sharing = VehicleSighting(
            source_scope_key="ret-fresh-shared",
            full_frame_evidence_id=a_shared.id,
            created_at=recent_2d,
            expires_at=now + timedelta(days=12),
        )
        vs_legal_held = VehicleSighting(
            source_scope_key="ret-held-1",
            legal_hold=True,
            created_at=old_40d,
            expires_at=old_20d,
        )
        s.add_all([vs_expired, vs_exp_sharing, vs_fresh_sharing, vs_legal_held])

        # 2. Expired unheld event vs expired F10 case-linked legal-held event
        f_ev_exp = storage_dir / "snapshots/ev_exp.jpg"
        f_ev_held = storage_dir / "snapshots/ev_held.jpg"
        f_ev_exp.write_bytes(b"exp-snap")
        f_ev_held.write_bytes(b"held-snap")

        ev_expired = Event(
            camera_id=cam.id,
            object_class="person",
            confidence=0.8,
            severity="high",
            title="Expired Unheld Event",
            snapshot_path=str(f_ev_exp),
            occurred_at=old_40d,
        )
        ev_case_held = Event(
            camera_id=cam.id,
            object_class="fire",
            confidence=0.95,
            severity="critical",
            title="Case Held Event",
            snapshot_path=str(f_ev_held),
            occurred_at=old_40d,
            legal_hold=True,
        )
        s.add_all([ev_expired, ev_case_held])
        s.flush()

        a_held_ev = EvidenceAsset(
            asset_type="SNAPSHOT_IMAGE",
            mime_type="image/jpeg",
            display_name="ev_held.jpg",
            storage_domain="storage",
            storage_key="snapshots/ev_held.jpg",
            event_id=ev_case_held.id,
            legal_hold=True,
            created_at=old_40d,
        )
        inc_case = IncidentCase(
            reference_code="CASE-RET-001",
            title="Active Investigation",
            category="SECURITY_REVIEW",
            priority="HIGH",
            status="OPEN",
            created_by_id=user.id,
        )
        s.add_all([a_held_ev, inc_case])
        s.flush()
        s.add(
            CaseSourceLink(
                case_id=inc_case.id,
                source_type="F02_EVENT",
                event_id=ev_case_held.id,
                linked_by_id=user.id,
            )
        )

        # 3. Expired completed VideoAnalysisJob + upload file + expired orphan file on disk
        f_job_src = storage_dir / "uploads/sources/old_job.mp4"
        f_job_src.write_bytes(b"old-job-video")
        job_expired = VideoAnalysisJob(
            id="job-ret-expired-1",
            user_id=user.id,
            video_path=str(f_job_src),
            original_video_path=str(f_job_src),
            model_path="/tmp/m.onnx",
            source_filename="old_job.mp4",
            state="COMPLETED",
            created_at=old_40d,
        )
        s.add(job_expired)

        f_orphan = storage_dir / "recordings/orphan_old.mp4"
        f_orphan.write_bytes(b"orphan-bytes")
        old_mtime = old_40d.timestamp()
        os.utime(f_orphan, (old_mtime, old_mtime))

        # 4. Old SystemLog (120d old)
        s.add(
            SystemLog(
                level="info",
                source="test.retention",
                message="old log",
                details={},
                created_at=now - timedelta(days=120),
            )
        )
        s.commit()

        ids = {
            "vs_expired": vs_expired.id,
            "vs_exp_sharing": vs_exp_sharing.id,
            "vs_fresh_sharing": vs_fresh_sharing.id,
            "vs_legal_held": vs_legal_held.id,
            "a_veh": a_veh.id,
            "a_plt": a_plt.id,
            "a_full": a_full.id,
            "a_shared": a_shared.id,
            "a_held_ev": a_held_ev.id,
            "ev_expired": ev_expired.id,
            "ev_case_held": ev_case_held.id,
            "job_expired": job_expired.id,
        }

    # Dry-run leaves DB and disk untouched
    dry = run_retention_sweep(session_factory=SessionFactory, dry_run=True, now_override=now)
    assert dry["sightings_deleted"] == 2
    assert dry["sightings_skipped_legal_hold"] == 1
    assert f_full_exp.is_file() and f_ev_exp.is_file() and f_orphan.is_file()

    # Real sweep executes dynamically & drains outbox post-commit
    res = run_retention_sweep(session_factory=SessionFactory, dry_run=False, now_override=now)
    assert res["vehicle_retention_days"] == 14
    assert res["media_retention_days"] == 30
    assert res["sightings_deleted"] == 2
    assert res["sightings_skipped_legal_hold"] == 1
    assert res["events_deleted"] == 1
    assert res["events_skipped_legal_hold"] == 1
    assert res["jobs_deleted"] == 1
    assert res["orphan_files_enqueued"] == 1
    assert res["outbox"]["deleted"] >= 5

    # Verify disk outcomes: unheld expired files gone, shared & legal-held files intact!
    assert not f_veh_exp.exists()
    assert not f_plt_exp.exists()
    assert not f_full_exp.exists()
    assert not f_ev_exp.exists()
    assert not f_job_src.exists()
    assert not f_orphan.exists()

    assert f_full_shared.is_file()  # Still referenced by vs_fresh_sharing!
    assert f_ev_held.is_file()      # Protected by legal_hold + F10 IncidentCase!

    # Verify DB state & audit trail
    with SessionFactory() as s:
        assert s.get(VehicleSighting, ids["vs_expired"]) is None
        assert s.get(VehicleSighting, ids["vs_exp_sharing"]) is None
        assert s.get(VehicleSighting, ids["vs_fresh_sharing"]) is not None
        assert s.get(VehicleSighting, ids["vs_legal_held"]) is not None
        assert s.get(EvidenceAsset, ids["a_veh"]) is None
        assert s.get(EvidenceAsset, ids["a_plt"]) is None
        assert s.get(EvidenceAsset, ids["a_full"]) is None
        assert s.get(EvidenceAsset, ids["a_shared"]) is not None
        assert s.get(EvidenceAsset, ids["a_held_ev"]) is not None
        assert s.get(Event, ids["ev_expired"]) is None
        assert s.get(Event, ids["ev_case_held"]) is not None
        assert s.get(VideoAnalysisJob, ids["job_expired"]) is None
        sweep_audits = list(
            s.scalars(select(AuditLog).where(AuditLog.action == "retention.sweep.completed")).all()
        )
        assert len(sweep_audits) >= 1


def test_retention_worker_leader_lease_and_media_retention_fallback(db_session, monkeypatch):
    """RetentionWorker acquires WorkerLease exclusively (blocking second leader) and honors settings.retention_days."""
    monkeypatch.setattr(settings, "retention_days", 21)
    assert resolve_media_retention_days(db_session) == 21

    SessionFactory = sessionmaker(bind=db_session.get_bind(), expire_on_commit=False)
    w1 = RetentionWorker(session_factory=SessionFactory, worker_name="test_retention_lease", lease_ttl_seconds=60)
    w2 = RetentionWorker(session_factory=SessionFactory, worker_name="test_retention_lease", lease_ttl_seconds=60)

    assert w1._acquire_or_renew_lease() is True
    assert w2._acquire_or_renew_lease() is False  # Leader lease mutually exclusive!

    with SessionFactory() as s:
        lease = s.get(WorkerLease, "test_retention_lease")
        assert lease is not None and lease.holder_id == w1._holder_id

    w1._release_lease()
    assert w2._acquire_or_renew_lease() is True
    w2._release_lease()


def test_case_creation_auto_marks_linked_event_and_evidence_legal_hold(client, db_session, tmp_path, monkeypatch):
    """Linking an Event to an F10 IncidentCase automatically sets legal_hold=True on Event and its EvidenceAssets."""
    storage_dir = tmp_path / "storage"
    (storage_dir / "snapshots").mkdir(parents=True)
    monkeypatch.setattr(settings, "storage_dir", storage_dir)

    reg = client.post(
        "/api/auth/register",
        json={
            "name": "Hold Admin",
            "email": "hold.admin@example.com",
            "password": "AdminStrongPassword!2026",
        },
    )
    assert reg.status_code == 201
    hdr = {"Authorization": f"Bearer {reg.json()['access_token']}"}

    cam = Camera(name="Hold Cam", source_type="rtsp", source_uri="rtsp://192.0.2.60/s1")
    db_session.add(cam)
    db_session.flush()
    ev = Event(camera_id=cam.id, object_class="fire", confidence=0.9, severity="critical", title="Hold Event")
    db_session.add(ev)
    db_session.flush()
    asset = EvidenceAsset(
        asset_type="SNAPSHOT_IMAGE",
        mime_type="image/jpeg",
        display_name="h.jpg",
        storage_domain="storage",
        storage_key="snapshots/h.jpg",
        event_id=ev.id,
    )
    db_session.add(asset)
    db_session.commit()
    assert ev.legal_hold is False and asset.legal_hold is False

    res = client.post(
        "/api/cases",
        headers=hdr,
        json={
            "title": "Fire Legal Hold Case",
            "category": "SAFETY_HAZARD",
            "priority": "CRITICAL",
            "sources": [{"source_type": "F02_EVENT", "source_id": ev.id}],
        },
    )
    assert res.status_code == 201, res.text

    db_session.expire_all()
    assert db_session.get(Event, ev.id).legal_hold is True
    assert db_session.get(EvidenceAsset, asset.id).legal_hold is True


def test_alembic_0027_upgrade_downgrade_reupgrade_sqlite(tmp_path):
    """Alembic 0027 upgrades cleanly from base, downgrades back to 0026, and re-upgrades cleanly on SQLite."""
    db_file = tmp_path / "alembic_0027_test.sqlite3"
    db_url = f"sqlite:///{db_file}"
    backend_dir = Path(__file__).resolve().parents[1]
    cfg = AlembicConfig(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "migrations"))
    cfg.set_main_option("sqlalchemy.url", db_url)

    alembic_command.upgrade(cfg, "head")

    eng = create_engine(db_url)
    with eng.connect() as conn:
        from sqlalchemy import inspect as sa_inspect

        insp = sa_inspect(conn)
        assert "occurred_at_is_synthetic" in {c["name"] for c in insp.get_columns("events")}
        assert "legal_hold" in {c["name"] for c in insp.get_columns("events")}
        assert "occurred_at_is_synthetic" in {c["name"] for c in insp.get_columns("detections")}
        assert "legal_hold" in {c["name"] for c in insp.get_columns("evidence_assets")}
        assert "legal_hold" in {c["name"] for c in insp.get_columns("vehicle_sightings")}
    eng.dispose()

    alembic_command.downgrade(cfg, "f9c4a1e8b210")
    alembic_command.upgrade(cfg, "head")
