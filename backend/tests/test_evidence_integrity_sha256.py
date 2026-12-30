"""Regression tests for VIMAS-AUD-DB-001: SHA-256 evidence integrity at write/read/backfill,
tamper detection & alerting, and collision-free live snapshot/clip naming.
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from sqlalchemy import select

from app.core.config import settings
from app.main import app
from app.database.models import (
    AuditLog,
    Camera,
    Event,
    EvidenceAsset,
    ModelConfig,
    ModelSnapshot,
    SystemLog,
)
from app.services.observations.integrity import (
    INTEGRITY_FILE_MISSING,
    INTEGRITY_HASH_MISMATCH,
    INTEGRITY_HASHED_RETROACTIVELY,
    INTEGRITY_VERIFIED_AT_WRITE,
    backfill_evidence_asset_hashes,
    compute_file_sha256,
)
from app.services.observations.service import (
    EvidenceType,
    register_evidence_asset,
    resolve_or_create_model_snapshot,
    serialize_evidence_asset,
)


@pytest.fixture()
def db_session(client):
    SessionFactory = app.state.security_log_session_factory
    session = SessionFactory()
    try:
        yield session
    finally:
        session.close()


def _bootstrap_admin(client) -> tuple[dict[str, str], str]:
    res = client.post(
        "/api/auth/register",
        json={
            "name": "DB001 Admin",
            "email": "db001.admin@example.com",
            "password": "AdminStrongPassword!2026",
        },
    )
    assert res.status_code == 201, res.text
    body = res.json()
    return {"Authorization": f"Bearer {body['access_token']}"}, body["user"]["id"]


def test_register_evidence_asset_always_computes_sha256_and_rejects_mismatch(
    db_session, tmp_path, monkeypatch
):
    """register_evidence_asset() computes real disk SHA-256 (VERIFIED_AT_WRITE) and rejects wrong caller sha256."""
    storage_dir = tmp_path / "storage"
    (storage_dir / "snapshots").mkdir(parents=True)
    monkeypatch.setattr(settings, "storage_dir", storage_dir)

    snap_file = storage_dir / "snapshots" / "valid_snap.jpg"
    payload = b"\xff\xd8\xff\xe0VIMAS_REAL_SNAPSHOT_BYTES\xff\xd9"
    snap_file.write_bytes(payload)
    expected_sha = hashlib.sha256(payload).hexdigest()

    # 1. Calling without sha256 still computes real digest & marks VERIFIED_AT_WRITE
    asset = register_evidence_asset(
        db_session,
        asset_type=EvidenceType.SNAPSHOT_IMAGE.value,
        file_path=snap_file,
    )
    db_session.commit()
    assert asset.sha256 == expected_sha
    assert asset.file_size_bytes == len(payload)
    assert asset.integrity_status == INTEGRITY_VERIFIED_AT_WRITE
    assert asset.integrity_verified_at is not None

    serialized = serialize_evidence_asset(asset)
    assert serialized["sha256"] == expected_sha
    assert serialized["integrity_status"] == INTEGRITY_VERIFIED_AT_WRITE
    assert serialized["integrity_verified_at"] is not None

    # 2. Supplying a wrong sha256 is strictly rejected
    with pytest.raises(ValueError, match="does not match"):
        register_evidence_asset(
            db_session,
            asset_type=EvidenceType.SNAPSHOT_IMAGE.value,
            file_path=snap_file,
            sha256="0" * 64,
        )


def test_evidence_read_endpoints_emit_integrity_headers_and_refuse_tampered_files(
    client, db_session, tmp_path, monkeypatch
):
    """Both /api/observations/evidence/{id}/content and /api/events/{id}/evidence/{kind} must emit
    ETag + X-VIMAS-Evidence-SHA256 on valid files and return HTTP 409 + critical SystemLog/AuditLog on 1-byte tamper.
    """
    storage_dir = tmp_path / "storage"
    (storage_dir / "snapshots").mkdir(parents=True)
    monkeypatch.setattr(settings, "storage_dir", storage_dir)

    admin_hdr, _ = _bootstrap_admin(client)

    cam = Camera(name="Integrity Cam", source_type="rtsp", source_uri="rtsp://192.0.2.30/s1")
    db_session.add(cam)
    db_session.flush()

    snap_file = storage_dir / "snapshots" / "tamper_test.jpg"
    original_bytes = b"\xff\xd8\xff\xe0ORIGINAL_EVIDENCE_PAYLOAD_2026\xff\xd9"
    snap_file.write_bytes(original_bytes)
    expected_sha, _ = compute_file_sha256(snap_file)

    ev = Event(
        camera_id=cam.id,
        object_class="person",
        confidence=0.91,
        severity="high",
        title="Integrity Test Event",
        snapshot_path=str(snap_file),
    )
    db_session.add(ev)
    db_session.flush()

    asset = register_evidence_asset(
        db_session,
        asset_type=EvidenceType.SNAPSHOT_IMAGE.value,
        file_path=snap_file,
        event_id=ev.id,
    )
    db_session.commit()

    # 1. Valid reads succeed with SHA-256 & ETag headers
    obs_ok = client.get(f"/api/observations/evidence/{asset.id}/content", headers=admin_hdr)
    assert obs_ok.status_code == 200
    assert obs_ok.headers["etag"] == f'"sha256-{expected_sha}"'
    assert obs_ok.headers["x-vimas-evidence-sha256"] == expected_sha
    assert obs_ok.headers["x-vimas-integrity-status"] == INTEGRITY_VERIFIED_AT_WRITE

    ev_ok = client.get(f"/api/events/{ev.id}/evidence/snapshot", headers=admin_hdr)
    assert ev_ok.status_code == 200
    assert ev_ok.headers["etag"] == f'"sha256-{expected_sha}"'
    assert ev_ok.headers["x-vimas-evidence-sha256"] == expected_sha

    # 2. Flip 1 byte on disk -> both endpoints MUST refuse with HTTP 409 and log critical alerts
    tampered = bytearray(original_bytes)
    tampered[10] ^= 0xFF
    snap_file.write_bytes(bytes(tampered))

    obs_tamper = client.get(f"/api/observations/evidence/{asset.id}/content", headers=admin_hdr)
    assert obs_tamper.status_code == 409
    assert "mismatch" in obs_tamper.json()["detail"].lower()

    ev_tamper = client.get(f"/api/events/{ev.id}/evidence/snapshot", headers=admin_hdr)
    assert ev_tamper.status_code == 409

    db_session.expire_all()
    refreshed = db_session.get(EvidenceAsset, asset.id)
    assert refreshed is not None
    assert refreshed.integrity_status == INTEGRITY_HASH_MISMATCH
    assert refreshed.integrity_verified_at is not None

    sys_alerts = list(
        db_session.scalars(
            select(SystemLog).where(
                SystemLog.source == "evidence.integrity",
                SystemLog.level == "critical",
            )
        ).all()
    )
    assert len(sys_alerts) >= 2
    audit_alerts = list(
        db_session.scalars(
            select(AuditLog).where(AuditLog.action == "evidence.integrity.hash_mismatch")
        ).all()
    )
    assert len(audit_alerts) >= 2


def test_backfill_evidence_hashes_and_model_snapshot_sha256(db_session, tmp_path, monkeypatch):
    """Backfill hashes unhashed files as HASHED_RETROACTIVELY, marks absent files FILE_MISSING,
    and resolves missing model_snapshots.model_sha256 from model weights on disk.
    """
    storage_dir = tmp_path / "storage"
    (storage_dir / "snapshots").mkdir(parents=True)
    monkeypatch.setattr(settings, "storage_dir", storage_dir)

    real_file = storage_dir / "snapshots" / "legacy_unhashed.jpg"
    real_file.write_bytes(b"LEGACY_EVIDENCE_BYTES")
    expected_sha = hashlib.sha256(b"LEGACY_EVIDENCE_BYTES").hexdigest()

    a_present = EvidenceAsset(
        asset_type=EvidenceType.SNAPSHOT_IMAGE.value,
        mime_type="image/jpeg",
        display_name="legacy_unhashed.jpg",
        storage_domain="storage",
        storage_key="snapshots/legacy_unhashed.jpg",
        sha256=None,
        integrity_status="UNVERIFIED",
    )
    a_missing = EvidenceAsset(
        asset_type=EvidenceType.SNAPSHOT_IMAGE.value,
        mime_type="image/jpeg",
        display_name="gone.jpg",
        storage_domain="storage",
        storage_key="snapshots/gone.jpg",
        sha256=None,
        integrity_status="UNVERIFIED",
    )

    weights_file = tmp_path / "model_weights.onnx"
    weights_file.write_bytes(b"ONNX_DUMMY_WEIGHTS_BYTES")
    expected_model_sha = hashlib.sha256(b"ONNX_DUMMY_WEIGHTS_BYTES").hexdigest()

    mcfg = ModelConfig(
        name="Backfill Model",
        weights_path=str(weights_file),
        model_format="onnx",
        sha256=None,
        class_names=["fire", "smoke"],
    )
    db_session.add_all([a_present, a_missing, mcfg])
    db_session.flush()

    snap_unhashed = ModelSnapshot(
        snapshot_hash=hashlib.sha256(b"legacy-snap").hexdigest(),
        model_id=mcfg.id,
        model_name=mcfg.name,
        model_role="fire_smoke",
        model_format="onnx",
        model_sha256=None,
        class_map={"0": "fire", "1": "smoke"},
        confidence_threshold=0.35,
        iou_threshold=0.45,
    )
    db_session.add(snap_unhashed)
    db_session.commit()

    # Dry run does not mutate
    dry = backfill_evidence_asset_hashes(db_session, dry_run=True)
    assert dry["hashed"] == 1
    assert dry["missing"] == 1
    assert dry["model_snapshots_backfilled"] == 1
    db_session.expire_all()
    assert db_session.get(EvidenceAsset, a_present.id).sha256 is None

    # Real run hashes in place
    res = backfill_evidence_asset_hashes(db_session, dry_run=False)
    assert res["hashed"] == 1
    assert res["missing"] == 1
    assert res["model_snapshots_backfilled"] == 1

    db_session.expire_all()
    ref_present = db_session.get(EvidenceAsset, a_present.id)
    ref_missing = db_session.get(EvidenceAsset, a_missing.id)
    ref_snap = db_session.get(ModelSnapshot, snap_unhashed.id)
    assert ref_present.sha256 == expected_sha
    assert ref_present.integrity_status == INTEGRITY_HASHED_RETROACTIVELY
    assert ref_missing.integrity_status == INTEGRITY_FILE_MISSING
    assert ref_snap.model_sha256 == expected_model_sha

    # New snapshots auto-compute model_sha256 from weights_path on disk
    mcfg2 = ModelConfig(
        name="Fresh Model",
        weights_path=str(weights_file),
        model_format="onnx",
        sha256=None,
        class_names=["person", "car"],
    )
    db_session.add(mcfg2)
    db_session.flush()
    new_snap = resolve_or_create_model_snapshot(
        db_session,
        model_id=mcfg2.id,
        model_name=mcfg2.name,
        model_role="general",
        model_format="onnx",
        confidence_threshold=0.4,
        iou_threshold=0.45,
    )
    assert new_snap.model_sha256 == expected_model_sha
    assert new_snap.class_map == {"0": "person", "1": "car"}


def test_monitoring_same_second_clip_filenames_do_not_collide(tmp_path, monkeypatch):
    """Two live monitoring clips written within the exact same second must produce distinct filenames."""
    from app.services.monitoring.manager import MonitoringService

    storage_dir = tmp_path / "storage"
    (storage_dir / "recordings").mkdir(parents=True)
    monkeypatch.setattr(settings, "storage_dir", storage_dir)

    svc = MonitoringService()
    pipe = SimpleNamespace(camera_id="cam-collision-test-1234")
    ts = datetime(2026, 12, 30, 14, 0, 0, 123000, tzinfo=timezone.utc)
    dummy_frame = np.zeros((32, 32, 3), dtype=np.uint8)

    # Save two clips with the exact same timestamp and camera_id
    svc._save_clip(pipe, [dummy_frame, dummy_frame], ts, event_ids=[])
    svc._save_clip(pipe, [dummy_frame, dummy_frame], ts, event_ids=[])

    clips = sorted((storage_dir / "recordings").glob("20261230T140000_123_cam-coll_*.mp4"))
    assert len(clips) == 2
    assert clips[0].name != clips[1].name
