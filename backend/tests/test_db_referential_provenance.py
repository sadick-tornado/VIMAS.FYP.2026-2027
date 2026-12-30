"""Regression tests for VIMAS-AUD-DB-003: ON DELETE RESTRICT evidentiary provenance &
transactional file_deletion_outbox atomicity.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig
import pytest
from sqlalchemy import create_engine, event, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from app.core.config import settings
from app.core.security import hash_password
from app.database.models import (
    Camera,
    CameraAnalyticsRegion,
    CameraInventory,
    DeviceCapabilitySnapshot,
    DeviceHealthIncident,
    DeviceHealthObservation,
    EvidenceAsset,
    FileDeletionOutbox,
    MonitoringRule,
    RecorderDevice,
    RecordingRetrievalTask,
    Site,
    User,
    VideoAnalysisBatch,
    VideoAnalysisJob,
    Zone,
)
from app.main import app
from app.services.analysis.jobs import AnalysisManager
from app.services.storage_outbox import (
    drain_file_deletion_outbox,
    enqueue_file_deletion,
    enqueue_managed_path_deletion,
)


@pytest.fixture()
def db_session(client):
    SessionFactory = app.state.security_log_session_factory
    session = SessionFactory()
    try:
        yield session
    finally:
        session.close()


def _auth_header(client, email: str, password: str) -> dict[str, str]:
    res = client.post("/api/auth/login", json={"email": email, "password": password})
    assert res.status_code == 200, res.text
    return {"Authorization": f"Bearer {res.json()['access_token']}"}


def _bootstrap_admin(client) -> tuple[dict[str, str], str]:
    res = client.post(
        "/api/auth/register",
        json={
            "name": "DB003 Admin",
            "email": "db003.admin@example.com",
            "password": "AdminStrongPassword!2026",
        },
    )
    assert res.status_code == 201, res.text
    body = res.json()
    return {"Authorization": f"Bearer {body['access_token']}"}, body["user"]["id"]


def test_db_restrict_blocks_hard_deleting_evidentiary_parents(db_session):
    """ON DELETE RESTRICT must block hard-deleting users, camera_inventory, recorder_devices, and zones with children."""
    user = User(
        name="Owner User",
        email="restrict.owner@example.com",
        password_hash=hash_password("OwnerStrongPass!2026"),
        role="operator",
        is_active=True,
    )
    site = Site(name="Restrict Site", code="RST-01", facility_type="OFFICE")
    db_session.add_all([user, site])
    db_session.flush()

    batch = VideoAnalysisBatch(user_id=user.id, name="Batch 1", source_type="upload", total_videos=1)
    job = VideoAnalysisJob(
        id="job-restrict-001",
        user_id=user.id,
        batch_id=batch.id,
        video_path="/tmp/test.mp4",
        model_path="/tmp/model.onnx",
        source_filename="test.mp4",
        state="COMPLETED",
    )
    cam_inv = CameraInventory(site_id=site.id, name="Gate Cam", code="CAM-RST-1")
    rec = RecorderDevice(
        site_id=site.id, code="REC-RST-1", name="Main NVR", host="192.0.2.10"
    )
    cam = Camera(
        name="Runtime Cam", source_type="rtsp", source_uri="rtsp://192.0.2.10/stream", site_id=site.id
    )
    db_session.add_all([batch, cam_inv, rec, cam])
    db_session.flush()
    db_session.add(job)
    db_session.flush()

    now = datetime.now(timezone.utc)
    region = CameraAnalyticsRegion(
        camera_inventory_id=cam_inv.id,
        site_id=site.id,
        name="Entry Zone",
        geometry_type="polygon",
        geometry_json={"points": [[0.1, 0.1], [0.9, 0.1], [0.9, 0.9]]},
    )
    cap_cam = DeviceCapabilitySnapshot(camera_inventory_id=cam_inv.id)
    cap_rec = DeviceCapabilitySnapshot(recorder_id=rec.id)
    obs_cam = DeviceHealthObservation(
        device_type="CAMERA",
        device_id=cam_inv.id,
        camera_inventory_id=cam_inv.id,
        check_type="RTSP",
        health_status="HEALTHY",
    )
    inc_rec = DeviceHealthIncident(
        device_type="RECORDER",
        device_id=rec.id,
        recorder_id=rec.id,
        check_type="ONVIF",
        severity="high",
        state="OPEN",
    )
    retr = RecordingRetrievalTask(
        recorder_id=rec.id,
        start_time_utc=now - timedelta(minutes=10),
        end_time_utc=now,
    )
    zone = Zone(name="Legacy Zone", camera_id=cam.id, polygon=[[0.1, 0.1], [0.8, 0.1], [0.8, 0.8]])
    db_session.add_all([region, cap_cam, cap_rec, obs_cam, inc_rec, retr, zone])
    db_session.flush()
    rule = MonitoringRule(name="Zone Rule", zone_id=zone.id, rule_type="restricted_zone")
    db_session.add(rule)
    db_session.commit()

    # Every hard delete of a parent with evidentiary children must raise IntegrityError
    for parent in (user, cam_inv, rec, zone):
        with pytest.raises(IntegrityError):
            with db_session.begin_nested():
                db_session.delete(parent)
                db_session.flush()

    # Confirm all parents and children remain intact
    assert db_session.get(User, user.id) is not None
    assert db_session.get(CameraInventory, cam_inv.id) is not None
    assert db_session.get(RecorderDevice, rec.id) is not None
    assert db_session.get(Zone, zone.id) is not None


def test_api_delete_user_and_zone_return_409_when_evidentiary_children_exist(client, db_session):
    """DELETE /api/security/users/{id} and DELETE /api/zones/{id} must return 409 Conflict instead of cascading or 500."""
    admin_hdr, _ = _bootstrap_admin(client)
    created = client.post(
        "/api/security/users",
        headers=admin_hdr,
        json={
            "name": "Evidentiary Op",
            "email": "ev.op@example.com",
            "password": "OpStrongPassword!2026",
            "role": "operator",
        },
    )
    assert created.status_code == 201, created.text
    op_id = created.json()["id"]

    # Attach an analysis job to this user
    db_session.add(
        VideoAnalysisJob(
            id="job-api-restrict-1",
            user_id=op_id,
            video_path="/tmp/fake.mp4",
            model_path="/tmp/fake.onnx",
            source_filename="fake.mp4",
            state="COMPLETED",
        )
    )
    db_session.commit()

    # Hard delete must fail with 409 advising deactivation
    del_res = client.delete(f"/api/security/users/{op_id}", headers=admin_hdr)
    assert del_res.status_code == 409
    assert "Deactivate" in del_res.json()["detail"]

    # Deactivation works cleanly and preserves the job provenance
    deact = client.patch(
        f"/api/security/users/{op_id}",
        headers=admin_hdr,
        json={"is_active": False},
    )
    assert deact.status_code == 200
    assert deact.json()["is_active"] is False
    assert db_session.get(VideoAnalysisJob, "job-api-restrict-1") is not None

    # Zone with referencing MonitoringRule must fail delete with 409 Conflict
    cam = Camera(name="Rule Cam", source_type="rtsp", source_uri="rtsp://192.0.2.20/s1")
    db_session.add(cam)
    db_session.commit()
    z_res = client.post(
        "/api/zones",
        headers=admin_hdr,
        json={
            "name": "Protected Zone",
            "camera_id": cam.id,
            "polygon": [[0.1, 0.1], [0.5, 0.1], [0.5, 0.5]],
        },
    )
    assert z_res.status_code == 201, z_res.text
    zone_id = z_res.json()["id"]
    r_res = client.post(
        "/api/rules",
        headers=admin_hdr,
        json={"name": "Uses Protected Zone", "zone_id": zone_id, "rule_type": "restricted_zone"},
    )
    assert r_res.status_code == 201, r_res.text

    z_del = client.delete(f"/api/zones/{zone_id}", headers=admin_hdr)
    assert z_del.status_code == 409
    assert "monitoring rules" in z_del.json()["detail"].lower()


def test_file_deletion_outbox_atomicity_refcount_and_retry(db_session, tmp_path, monkeypatch):
    """Outbox preserves files on DB rollback, skips still-referenced files, retries OSError, and drains committed deletes."""
    storage_dir = tmp_path / "storage"
    (storage_dir / "analysis").mkdir(parents=True)
    monkeypatch.setattr(settings, "storage_dir", storage_dir)

    SessionFactory = sessionmaker(bind=db_session.get_bind(), expire_on_commit=False)

    # 1. Rolled-back transaction MUST NOT delete file or leave outbox row
    f_rollback = storage_dir / "analysis" / "keep_on_rollback.mp4"
    f_rollback.write_bytes(b"rollback-video-bytes")
    with SessionFactory() as s:
        enqueue_managed_path_deletion(s, f_rollback, reason="test_rollback")
        s.flush()
        s.rollback()
    stats = drain_file_deletion_outbox(session_factory=SessionFactory)
    assert stats["processed"] == 0
    assert f_rollback.is_file()

    # 2. Still-referenced EvidenceAsset file MUST NOT be unlinked even if enqueued
    f_shared = storage_dir / "analysis" / "shared_crop.jpg"
    f_shared.write_bytes(b"shared-image-bytes")
    with SessionFactory() as s:
        s.add(
            EvidenceAsset(
                asset_type="SNAPSHOT_IMAGE",
                mime_type="image/jpeg",
                display_name="shared_crop.jpg",
                storage_domain="storage",
                storage_key="analysis/shared_crop.jpg",
            )
        )
        enqueue_file_deletion(
            s,
            storage_domain="storage",
            storage_key="analysis/shared_crop.jpg",
            reason="test_refcount",
        )
        s.commit()
    stats_shared = drain_file_deletion_outbox(session_factory=SessionFactory)
    assert stats_shared["skipped"] == 1
    assert f_shared.is_file()

    # 3. Simulated OSError increments attempts & leaves file pending until retry succeeds
    f_retry = storage_dir / "analysis" / "retry_delete.mp4"
    f_retry.write_bytes(b"retry-video-bytes")
    with SessionFactory() as s:
        row = enqueue_managed_path_deletion(s, f_retry, reason="test_retry")
        assert row is not None
        s.commit()
        outbox_id = row.id

    real_unlink = Path.unlink

    def _boom_unlink(self, *args, **kwargs):
        if self.name == "retry_delete.mp4":
            raise PermissionError("simulated busy file")
        return real_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", _boom_unlink)
    stats_fail = drain_file_deletion_outbox(session_factory=SessionFactory)
    assert stats_fail["failed"] == 1
    assert f_retry.is_file()
    with SessionFactory() as s:
        r = s.get(FileDeletionOutbox, outbox_id)
        assert r is not None and r.attempts == 1 and r.deleted_at is None

    monkeypatch.setattr(Path, "unlink", real_unlink)
    stats_ok = drain_file_deletion_outbox(session_factory=SessionFactory)
    assert stats_ok["deleted"] == 1
    assert not f_retry.exists()
    with SessionFactory() as s:
        r = s.get(FileDeletionOutbox, outbox_id)
        assert r is not None and r.deleted_at is not None


def test_analysis_manager_delete_job_uses_transactional_outbox(db_session, tmp_path, monkeypatch):
    """Deleting a completed analysis job enqueues its managed artifacts inside the DB txn and drains post-commit."""
    storage_dir = tmp_path / "storage"
    (storage_dir / "uploads").mkdir(parents=True)
    monkeypatch.setattr(settings, "storage_dir", storage_dir)

    SessionFactory = sessionmaker(bind=db_session.get_bind(), expire_on_commit=False)
    user = User(
        name="Outbox Op",
        email="outbox.op@example.com",
        password_hash=hash_password("OutboxPass!2026"),
        role="operator",
        is_active=True,
    )
    src_video = storage_dir / "uploads" / "clip1.mp4"
    src_video.write_bytes(b"source-bytes")
    out_video = AnalysisManager.managed_output_dir() / "job-outbox-1_annotated.mp4"
    out_video.write_bytes(b"annotated-bytes")

    with SessionFactory() as s:
        s.add(user)
        s.flush()
        s.add(
            VideoAnalysisJob(
                id="job-outbox-1",
                user_id=user.id,
                video_path=str(src_video),
                original_video_path=str(src_video),
                model_path="/tmp/fake.onnx",
                source_filename="clip1.mp4",
                state="COMPLETED",
            )
        )
        s.commit()

    mgr = AnalysisManager(session_factory=SessionFactory)
    assert mgr.delete_job("job-outbox-1", user.id) is True

    # Files are unlinked post-commit and outbox rows are marked deleted
    assert not src_video.exists()
    assert not out_video.exists()
    with SessionFactory() as s:
        rows = list(s.scalars(select(FileDeletionOutbox)).all())
        assert len(rows) >= 2
        assert all(r.deleted_at is not None for r in rows)


def test_alembic_0026_upgrade_downgrade_reupgrade_sqlite(tmp_path):
    """Alembic 0026 must upgrade cleanly from base, downgrade back to 0025, and re-upgrade cleanly on SQLite."""
    db_file = tmp_path / "alembic_0026_test.sqlite3"
    db_url = f"sqlite:///{db_file}"
    backend_dir = Path(__file__).resolve().parents[1]
    cfg = AlembicConfig(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "migrations"))
    cfg.set_main_option("sqlalchemy.url", db_url)

    alembic_command.upgrade(cfg, "head")

    eng = create_engine(db_url)

    @event.listens_for(eng, "connect")
    def _fk_on(dbapi_conn, _):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    with eng.connect() as conn:
        from sqlalchemy import inspect as sa_inspect

        insp = sa_inspect(conn)
        assert "file_deletion_outbox" in insp.get_table_names()
        ev_cols = {c["name"] for c in insp.get_columns("evidence_assets")}
        assert "integrity_status" in ev_cols and "integrity_verified_at" in ev_cols
        fks = insp.get_foreign_keys("video_analysis_jobs")
        user_fk = next(fk for fk in fks if fk["constrained_columns"] == ["user_id"])
        assert (user_fk.get("options") or {}).get("ondelete", "").upper() == "RESTRICT"

    eng.dispose()

    # Reversible downgrade to 0025 and re-upgrade to head
    alembic_command.downgrade(cfg, "e7a3c9f1d452")
    alembic_command.upgrade(cfg, "head")
