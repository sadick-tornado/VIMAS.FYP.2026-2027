"""Security regression tests for VIMAS-AUD-SEC-001 (arbitrary managed-storage file read)."""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from app.core.config import settings
from app.database.models import Event, EvidenceAsset, MediaSource, VideoAnalysisJob
from app.database.session import get_db

PW = "Sec001Pass!2026"


def _setup_users(client):
    reg = client.post(
        "/api/auth/register",
        json={"name": "Sec Admin", "email": "sec001.admin@example.com", "password": PW},
    )
    assert reg.status_code == 201, reg.text
    admin_tok = reg.json()["access_token"]
    admin_hdr = {"Authorization": f"Bearer {admin_tok}"}

    created = {}
    for key, email, role in (
        ("op1", "sec001.op1@example.com", "operator"),
        ("op2", "sec001.op2@example.com", "operator"),
        ("viewer", "sec001.viewer@example.com", "viewer"),
    ):
        res = client.post(
            "/api/security/users",
            headers=admin_hdr,
            json={"name": key, "email": email, "password": PW, "role": role},
        )
        assert res.status_code == 201, res.text
        login = client.post("/api/auth/login", json={"email": email, "password": PW})
        assert login.status_code == 200, login.text
        tok = login.json()["access_token"]
        created[key] = (login.json()["user"]["id"], tok, {"Authorization": f"Bearer {tok}"})

    return (reg.json()["user"]["id"], admin_tok, admin_hdr), created


def test_sec001_operator_cannot_register_arbitrary_storage_keys(client, tmp_path):
    _, users = _setup_users(client)
    _, _, op1_hdr = users["op1"]
    _, _, viewer_hdr = users["viewer"]

    storage = Path(settings.storage_dir).resolve()
    (storage / "logs" / "frontend.log").write_text("SECRET_LOG_LINE", encoding="utf-8")
    (storage / "uploads" / "sources").mkdir(parents=True, exist_ok=True)
    (storage / "uploads" / "sources" / "victim_upload.mp4").write_bytes(b"PRIVATE-MP4")
    (storage / "snapshots" / "snap.jpg").write_bytes(b"JPG")

    for hdr in (op1_hdr, viewer_hdr):
        for key in (
            "logs/frontend.log",
            "uploads/sources/victim_upload.mp4",
            "snapshots/snap.jpg",
        ):
            res = client.post(
                "/api/observations/evidence",
                headers=hdr,
                json={
                    "asset_type": "EXTRACTED_FRAME",
                    "storage_domain": "storage",
                    "storage_key": key,
                },
            )
            assert res.status_code == 403, f"Expected 403 for {key}, got {res.status_code}: {res.text}"


def test_sec001_admin_and_content_reject_logs_root_dotfiles_extensions_and_symlinks(client, tmp_path):
    (_, admin_tok, admin_hdr), _ = _setup_users(client)
    storage = Path(settings.storage_dir).resolve()

    (storage / "logs" / "frontend.log").write_text("LEAKED_TOKEN", encoding="utf-8")
    (storage / ".env").write_text("APP_SECRET=fake", encoding="utf-8")
    (storage / "root_file.jpg").write_bytes(b"ROOT")
    (storage / "snapshots" / "fake.log").write_text("LOG", encoding="utf-8")
    outside_secret = tmp_path / "outside_secret.jpg"
    outside_secret.write_bytes(b"OUTSIDE-SECRET")
    symlink_in_snapshots = storage / "snapshots" / "sym_escape.jpg"
    symlink_in_snapshots.symlink_to(outside_secret)

    # Admin POST must still reject disallowed directories, root files, dotfiles, blocked exts, symlinks
    for bad_key in (
        "logs/frontend.log",
        ".env",
        "root_file.jpg",
        "snapshots/fake.log",
        "snapshots/sym_escape.jpg",
        "../../etc/passwd",
    ):
        res = client.post(
            "/api/observations/evidence",
            headers=admin_hdr,
            json={
                "asset_type": "SNAPSHOT_IMAGE",
                "storage_domain": "storage",
                "storage_key": bad_key,
            },
        )
        assert res.status_code == 403, f"Expected 403 for {bad_key}, got {res.status_code}: {res.text}"

    # Defense in depth: even pre-existing DB EvidenceAsset rows pointing to logs/ or symlinks are blocked on /content
    db_gen = client.app.dependency_overrides[get_db]()
    db = next(db_gen)
    try:
        log_asset = EvidenceAsset(
            id=str(uuid4()),
            asset_type="ANALYSIS_JSON_EXPORT",
            mime_type="text/plain",
            display_name="frontend.log",
            storage_domain="storage",
            storage_key="logs/frontend.log",
        )
        sym_asset = EvidenceAsset(
            id=str(uuid4()),
            asset_type="SNAPSHOT_IMAGE",
            mime_type="image/jpeg",
            display_name="sym_escape.jpg",
            storage_domain="storage",
            storage_key="snapshots/sym_escape.jpg",
        )
        db.add_all([log_asset, sym_asset])
        db.commit()
        log_id, sym_id = log_asset.id, sym_asset.id
    finally:
        db_gen.close()

    assert client.get(f"/api/observations/evidence/{log_id}/content", headers=admin_hdr).status_code == 403
    assert client.get(f"/api/observations/evidence/{sym_id}/content", headers=admin_hdr).status_code == 403


def test_sec001_content_blocks_detached_private_upload_and_inherits_event_job_id(client):
    (_, _, admin_hdr), users = _setup_users(client)
    op1_id, _, op1_hdr = users["op1"]
    _, _, op2_hdr = users["op2"]
    _, _, viewer_hdr = users["viewer"]

    storage = Path(settings.storage_dir).resolve()
    (storage / "uploads" / "sources").mkdir(parents=True, exist_ok=True)
    victim_mp4 = storage / "uploads" / "sources" / "op1_private.mp4"
    victim_mp4.write_bytes(b"OP1-PRIVATE-VIDEO")
    ev_snap = storage / "snapshots" / "op1_private_event.jpg"
    ev_snap.write_bytes(b"OP1-PRIVATE-SNAP")

    db_gen = client.app.dependency_overrides[get_db]()
    db = next(db_gen)
    try:
        src = MediaSource(
            id=str(uuid4()),
            source_fingerprint=f"upload:{uuid4()}",
            source_type="UPLOADED_VIDEO",
            display_name="op1_private.mp4",
            storage_domain="storage",
            original_key="uploads/sources/op1_private.mp4",
        )
        job = VideoAnalysisJob(
            id=str(uuid4()),
            user_id=op1_id,
            source_id=src.id,
            source_filename="op1_private.mp4",
            video_path=str(victim_mp4),
            original_video_path=str(victim_mp4),
            model_name="Test",
            model_role="general",
            model_format="onnx",
            model_path="models/weights/test.onnx",
            confidence=0.35,
            sampling_fps=1.0,
            inference_config={},
            state="COMPLETED",
        )
        ev = Event(
            id=str(uuid4()),
            event_type="detection",
            title="Private Event",
            severity="high",
            status="proposed",
            source_id=src.id,
            job_id=job.id,
            occurred_at=datetime.now(timezone.utc),
        )
        # Pre-existing detached asset (job_id=None) pointing to op1's upload in storage/uploads/
        detached_upload = EvidenceAsset(
            id=str(uuid4()),
            asset_type="ORIGINAL_VIDEO",
            mime_type="video/mp4",
            display_name="op1_private.mp4",
            storage_domain="storage",
            storage_key="uploads/sources/op1_private.mp4",
            job_id=None,
            source_id=None,
            created_by_id=op1_id,
        )
        # Pre-existing asset linked only via source_id (job_id=None)
        source_only_asset = EvidenceAsset(
            id=str(uuid4()),
            asset_type="ORIGINAL_VIDEO",
            mime_type="video/mp4",
            display_name="op1_private.mp4",
            storage_domain="storage",
            storage_key="uploads/sources/op1_private.mp4",
            job_id=None,
            source_id=src.id,
        )
        for obj in (src, job, ev, detached_upload, source_only_asset):
            db.add(obj)
            db.flush()
        db.commit()
        ev_id, job_id = ev.id, job.id
        detached_id, src_only_id = detached_upload.id, source_only_asset.id
    finally:
        db_gen.close()

    # Non-owner operator & viewer are denied on detached uploads/ asset and source-linked asset
    for aid in (detached_id, src_only_id):
        assert client.get(f"/api/observations/evidence/{aid}/content", headers=op2_hdr).status_code == 403
        assert client.get(f"/api/observations/evidence/{aid}/content", headers=viewer_hdr).status_code == 403
        assert client.get(f"/api/observations/evidence/{aid}/content", headers=op1_hdr).status_code == 200
        assert client.get(f"/api/observations/evidence/{aid}/content", headers=admin_hdr).status_code == 200

    # Admin registering a snapshot against a private event with job_id=None must inherit event.job_id
    reg_ev = client.post(
        "/api/observations/evidence",
        headers=admin_hdr,
        json={
            "asset_type": "SNAPSHOT_IMAGE",
            "storage_domain": "storage",
            "storage_key": "snapshots/op1_private_event.jpg",
            "event_id": ev_id,
        },
    )
    assert reg_ev.status_code == 201, reg_ev.text
    created_asset = reg_ev.json()
    assert created_asset["job_id"] == job_id
    assert client.get(created_asset["content_url"], headers=op2_hdr).status_code == 403
    assert client.get(created_asset["content_url"], headers=viewer_hdr).status_code == 403
    assert client.get(created_asset["content_url"], headers=op1_hdr).status_code == 200
