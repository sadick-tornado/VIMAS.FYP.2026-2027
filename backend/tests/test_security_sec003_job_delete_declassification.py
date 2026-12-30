"""Security regression tests for VIMAS-AUD-SEC-003 (job deletion SET NULL declassification)."""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, select, text

from app.core.config import settings
from app.database.models import (
    Detection,
    Event,
    EventDetection,
    EventTrack,
    EvidenceAsset,
    IncidentCase,
    MediaSource,
    ModelSnapshot,
    ObjectTrack,
    ReviewRecord,
    VehicleSighting,
    VideoAnalysisJob,
)
from app.database.session import get_db

BACKEND_DIR = Path(__file__).resolve().parents[1]
PW = "Sec003Pass!2026"


def _setup_roles(client):
    reg = client.post(
        "/api/auth/register",
        json={"name": "Sec003 Admin", "email": "sec003.admin@example.com", "password": PW},
    )
    assert reg.status_code == 201, reg.text
    admin_tok = reg.json()["access_token"]
    admin_hdr = {"Authorization": f"Bearer {admin_tok}"}
    roles = {"admin": (reg.json()["user"]["id"], admin_tok, admin_hdr)}

    for key, email, role in (
        ("op_a", "sec003.opa@example.com", "operator"),
        ("op_b", "sec003.opb@example.com", "operator"),
        ("viewer", "sec003.viewer@example.com", "viewer"),
    ):
        r = client.post(
            "/api/security/users",
            headers=admin_hdr,
            json={"name": key, "email": email, "password": PW, "role": role},
        )
        assert r.status_code == 201, r.text
        login = client.post("/api/auth/login", json={"email": email, "password": PW})
        assert login.status_code == 200, login.text
        tok = login.json()["access_token"]
        roles[key] = (login.json()["user"]["id"], tok, {"Authorization": f"Bearer {tok}"})
    return roles


def _seed_private_job_bundle(client, owner_id: str, tag: str):
    storage = Path(settings.storage_dir).resolve()
    (storage / "uploads" / "sources").mkdir(parents=True, exist_ok=True)
    (storage / "evidence" / "vehicles").mkdir(parents=True, exist_ok=True)

    vid = storage / "uploads" / "sources" / f"{tag}_src.mp4"
    veh_crop = storage / "evidence" / "vehicles" / f"veh_{tag}.jpg"
    plt_crop = storage / "evidence" / "vehicles" / f"plt_{tag}.jpg"
    vid.write_bytes(b"PRIVATE-MP4-DATA")
    veh_crop.write_bytes(b"\xff\xd8\xff\xe0VEH-CROP")
    plt_crop.write_bytes(b"\xff\xd8\xff\xe0PLT-CROP")

    now = datetime.now(timezone.utc)
    db_gen = client.app.dependency_overrides[get_db]()
    db = next(db_gen)
    try:
        snap = ModelSnapshot(
            id=str(uuid4()),
            snapshot_hash=uuid4().hex + uuid4().hex,
            model_name="Sec003ONNX",
            model_role="general",
            model_format="onnx",
            confidence_threshold=0.35,
            iou_threshold=0.45,
            input_size=640,
            class_map={"2": "car"},
        )
        src = MediaSource(
            id=str(uuid4()),
            source_fingerprint=f"upload:{tag}:{uuid4()}",
            source_type="UPLOADED_VIDEO",
            display_name=vid.name,
            storage_domain="storage",
            original_key=f"uploads/sources/{vid.name}",
            created_by_id=owner_id,
        )
        job = VideoAnalysisJob(
            id=str(uuid4()),
            user_id=owner_id,
            source_id=src.id,
            source_filename=vid.name,
            video_path=str(vid),
            original_video_path=str(vid),
            model_name="Sec003ONNX",
            model_role="general",
            model_format="onnx",
            model_path="models/weights/test.onnx",
            confidence=0.35,
            sampling_fps=2.0,
            inference_config={},
            state="COMPLETED",
        )
        det = Detection(
            id=str(uuid4()),
            idempotency_key=f"det:{tag}:{uuid4()}",
            source_id=src.id,
            job_id=job.id,
            visibility_scope="PRIVATE_JOB",
            owner_user_id=owner_id,
            model_snapshot_id=snap.id,
            model_role="general",
            class_id=2,
            class_name="car",
            confidence=0.92,
            bbox_x1=0.1,
            bbox_y1=0.1,
            bbox_x2=0.5,
            bbox_y2=0.5,
            frame_width=640,
            frame_height=480,
            source_frame_index=1,
            source_timestamp_s=0.5,
            observed_at=now,
        )
        tr = ObjectTrack(
            id=str(uuid4()),
            track_scope=f"job:{job.id}",
            tracker_track_id=f"T-{tag}",
            tracker_type="iou",
            source_id=src.id,
            job_id=job.id,
            visibility_scope="PRIVATE_JOB",
            owner_user_id=owner_id,
            model_snapshot_id=snap.id,
            model_role="general",
            class_id=2,
            class_name="car",
            observation_count=1,
            first_timestamp_s=0.5,
            last_timestamp_s=0.5,
            first_observed_at=now,
            last_observed_at=now,
        )
        ev = Event(
            id=str(uuid4()),
            event_type="vehicle_watchlist_match",
            title=f"Private Alert {tag}",
            severity="high",
            status="proposed",
            object_class="car",
            source_id=src.id,
            job_id=job.id,
            visibility_scope="PRIVATE_JOB",
            owner_user_id=owner_id,
            model_snapshot_id=snap.id,
            occurred_at=now,
        )
        veh_asset = EvidenceAsset(
            id=str(uuid4()),
            asset_type="SNAPSHOT_IMAGE",
            mime_type="image/jpeg",
            display_name=veh_crop.name,
            storage_domain="storage",
            storage_key=f"evidence/vehicles/{veh_crop.name}",
            source_id=src.id,
            job_id=job.id,
            visibility_scope="PRIVATE_JOB",
            owner_user_id=owner_id,
            event_id=ev.id,
            created_by_id=owner_id,
        )
        plt_asset = EvidenceAsset(
            id=str(uuid4()),
            asset_type="SNAPSHOT_IMAGE",
            mime_type="image/jpeg",
            display_name=plt_crop.name,
            storage_domain="storage",
            storage_key=f"evidence/vehicles/{plt_crop.name}",
            source_id=src.id,
            job_id=job.id,
            visibility_scope="PRIVATE_JOB",
            owner_user_id=owner_id,
            event_id=ev.id,
            created_by_id=owner_id,
        )
        sighting = VehicleSighting(
            id=str(uuid4()),
            source_scope_key=f"job:{job.id}:T-{tag}",
            source_id=src.id,
            job_id=job.id,
            visibility_scope="PRIVATE_JOB",
            owner_user_id=owner_id,
            track_id=tr.id,
            event_id=ev.id,
            created_by_id=owner_id,
            first_seen_at=now,
            last_seen_at=now,
            normalized_plate="T 123 ABC",
            plate_compact="T123ABC",
            plate_format_valid=True,
            vehicle_crop_evidence_id=veh_asset.id,
            plate_crop_evidence_id=plt_asset.id,
        )
        rev = ReviewRecord(
            id=str(uuid4()),
            target_type="EVENT",
            target_id=ev.id,
            event_id=ev.id,
            job_id=job.id,
            visibility_scope="PRIVATE_JOB",
            owner_user_id=owner_id,
            source_id=src.id,
            reviewer_id=owner_id,
            action="ADD_NOTE",
            notes=f"Confidential {tag}",
        )
        for obj in (snap, src, job, det, tr, ev, veh_asset, plt_asset, sighting, rev):
            db.add(obj)
            db.flush()
        db.add_all(
            [
                EventDetection(event_id=ev.id, detection_id=det.id, link_role="peak"),
                EventTrack(event_id=ev.id, track_id=tr.id),
            ]
        )
        db.commit()
        return {
            "job_id": job.id,
            "src_id": src.id,
            "det_id": det.id,
            "track_id": tr.id,
            "event_id": ev.id,
            "veh_asset_id": veh_asset.id,
            "plt_asset_id": plt_asset.id,
            "sighting_id": sighting.id,
            "review_id": rev.id,
            "vid_path": vid,
            "veh_crop_path": veh_crop,
            "plt_crop_path": plt_crop,
        }
    finally:
        db_gen.close()


def test_sec003_deleting_unlinked_private_job_purges_rows_and_crops_on_disk(client):
    roles = _setup_roles(client)
    op_a_id, _, op_a_hdr = roles["op_a"]
    _, _, op_b_hdr = roles["op_b"]
    _, _, viewer_hdr = roles["viewer"]

    ids = _seed_private_job_bundle(client, op_a_id, "purge1")
    assert ids["veh_crop_path"].is_file()
    assert ids["plt_crop_path"].is_file()

    del_res = client.delete(f"/api/analysis/history/{ids['job_id']}", headers=op_a_hdr)
    assert del_res.status_code == 200, del_res.text

    # Unlinked crop JPEGs and uploaded video must be deleted from disk
    assert not ids["veh_crop_path"].exists()
    assert not ids["plt_crop_path"].exists()
    assert not ids["vid_path"].exists()

    # All derived DB rows must be purged (zero declassified survivors)
    db_gen = client.app.dependency_overrides[get_db]()
    db = next(db_gen)
    try:
        assert db.get(Event, ids["event_id"]) is None
        assert db.get(Detection, ids["det_id"]) is None
        assert db.get(ObjectTrack, ids["track_id"]) is None
        assert db.get(EvidenceAsset, ids["veh_asset_id"]) is None
        assert db.get(EvidenceAsset, ids["plt_asset_id"]) is None
        assert db.get(VehicleSighting, ids["sighting_id"]) is None
        assert db.get(ReviewRecord, ids["review_id"]) is None
    finally:
        db_gen.close()

    # Confirm op_b & viewer see 0 rows across F02, F06, F08, F11
    for hdr in (op_b_hdr, viewer_hdr):
        assert client.get("/api/events?paginated=true", headers=hdr).json()["total"] == 0
        assert client.post("/api/search/events", headers=hdr, json={}).json()["total"] == 0
        assert client.post("/api/tracks/search", headers=hdr, json={}).json()["total"] == 0
        assert client.post("/api/vehicles/sightings/search", headers=hdr, json={}).json()["total"] == 0


def test_sec003_deleting_case_linked_private_job_keeps_records_strictly_private_across_all_modules(client):
    roles = _setup_roles(client)
    op_a_id, _, op_a_hdr = roles["op_a"]
    _, _, op_b_hdr = roles["op_b"]
    _, _, viewer_hdr = roles["viewer"]
    _, _, admin_hdr = roles["admin"]

    ids = _seed_private_job_bundle(client, op_a_id, "retain1")

    # Link private event to an F10 IncidentCase as op_a
    case_res = client.post(
        "/api/cases",
        headers=op_a_hdr,
        json={
            "title": "Confidential Investigation Case",
            "category": "SECURITY_REVIEW",
            "priority": "HIGH",
            "sources": [{"source_type": "F02_EVENT", "source_id": ids["event_id"]}],
        },
    )
    assert case_res.status_code == 201, case_res.text
    case_id = case_res.json()["id"]

    # Now delete the parent VideoAnalysisJob (triggers ON DELETE SET NULL on retained records!)
    del_res = client.delete(f"/api/analysis/history/{ids['job_id']}", headers=op_a_hdr)
    assert del_res.status_code == 200, del_res.text

    # Retained records exist with job_id=None, visibility_scope='PRIVATE_JOB', owner_user_id=op_a_id
    db_gen = client.app.dependency_overrides[get_db]()
    db = next(db_gen)
    try:
        ev = db.get(Event, ids["event_id"])
        tr = db.get(ObjectTrack, ids["track_id"])
        vs = db.get(VehicleSighting, ids["sighting_id"])
        va = db.get(EvidenceAsset, ids["veh_asset_id"])
        cs = db.get(IncidentCase, case_id)
        assert ev is not None and ev.job_id is None and ev.visibility_scope == "PRIVATE_JOB" and ev.owner_user_id == op_a_id
        assert tr is not None and tr.job_id is None and tr.visibility_scope == "PRIVATE_JOB" and tr.owner_user_id == op_a_id
        assert vs is not None and vs.job_id is None and vs.visibility_scope == "PRIVATE_JOB" and vs.owner_user_id == op_a_id
        assert va is not None and va.job_id is None and va.visibility_scope == "PRIVATE_JOB" and va.owner_user_id == op_a_id
        assert cs is not None and cs.visibility_scope == "PRIVATE_JOB" and cs.owner_user_id == op_a_id
    finally:
        db_gen.close()

    # Crops linked to the retained case survive on disk for the owner/admin
    assert ids["veh_crop_path"].is_file()
    assert ids["plt_crop_path"].is_file()

    # CRITICAL ASSERTION: op_b and viewer MUST see ZERO retained records across F02, F06, F07, F08, F10, F11!
    for hdr in (op_b_hdr, viewer_hdr):
        # F02
        assert client.get("/api/events?paginated=true", headers=hdr).json()["total"] == 0
        assert client.get(f"/api/events/{ids['event_id']}", headers=hdr).status_code == 403
        assert client.get("/api/observations/events", headers=hdr).json()["total"] == 0
        assert client.get("/api/observations/detections", headers=hdr).json()["total"] == 0
        assert client.get("/api/observations/tracks", headers=hdr).json()["total"] == 0
        assert client.get("/api/observations/evidence", headers=hdr).json()["total"] == 0
        assert client.get("/api/observations/reviews", headers=hdr).json()["total"] == 0
        assert client.get(f"/api/observations/evidence/{ids['veh_asset_id']}/content", headers=hdr).status_code == 403
        # F04 live wall priority feed & F05 spatial analytics events
        assert client.get("/api/wall/priority-events?include_closed=true&window_hours=8760", headers=hdr).json()["total_underlying_events"] == 0
        assert client.get("/api/analytics/events", headers=hdr).json()["total"] == 0
        # F06
        assert client.post("/api/search/events", headers=hdr, json={}).json()["total"] == 0
        # F07
        rep = client.post("/api/reports/dashboard", headers=hdr, json={"preset": "today", "timezone_name": "UTC"})
        assert rep.status_code == 200, rep.text
        assert rep.json()["overview"]["events_total"] == 0
        assert rep.json()["overview"]["detections_total"] == 0
        # F08
        assert client.post("/api/tracks/search", headers=hdr, json={}).json()["total"] == 0
        assert client.get(f"/api/tracks/{ids['track_id']}", headers=hdr).status_code == 403
        # F10
        assert client.get("/api/cases", headers=hdr).json()["total"] == 0
        assert client.get(f"/api/cases/{case_id}", headers=hdr).status_code == 404
        # F11
        assert client.post("/api/vehicles/sightings/search", headers=hdr, json={}).json()["total"] == 0
        assert client.get(f"/api/vehicles/sightings/{ids['sighting_id']}", headers=hdr).status_code == 403

    # Owner op_a and admin retain full access to the case and evidence after job deletion
    for hdr in (op_a_hdr, admin_hdr):
        assert client.get(f"/api/cases/{case_id}", headers=hdr).status_code == 200
        assert client.get(f"/api/events/{ids['event_id']}", headers=hdr).status_code == 200
        assert client.get(f"/api/tracks/{ids['track_id']}", headers=hdr).status_code == 200
        assert client.get(f"/api/vehicles/sightings/{ids['sighting_id']}", headers=hdr).status_code == 200
        assert client.get(f"/api/observations/evidence/{ids['veh_asset_id']}/content", headers=hdr).status_code == 200


def test_sec003_alembic_0014_backfill_downgrade_and_reupgrade(monkeypatch, tmp_path):
    db_path = tmp_path / "sec003_mig0014.sqlite3"
    db_url = f"sqlite:///{db_path}"
    monkeypatch.setattr(settings, "database_url", db_url)

    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    cfg.set_main_option("sqlalchemy.url", db_url)

    # Upgrade to 0013 (c41b9e2d8a73) and seed pre-0014 private job + detached upload + linked case
    command.upgrade(cfg, "c41b9e2d8a73")
    eng = create_engine(db_url)
    try:
        with eng.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO users (id, name, email, password_hash, role, is_active, created_at) "
                    "VALUES ('u-own', 'Owner', 'own@example.com', 'hash', 'operator', 1, '2026-12-24T00:00:00+00:00')"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO media_sources (id, source_fingerprint, source_type, display_name, storage_domain, original_key, is_normalized_derivative, timestamp_quality, metadata_json, created_at, updated_at) "
                    "VALUES ('src-1', 'fp-1', 'UPLOADED_VIDEO', 'a.mp4', 'storage', 'uploads/sources/a.mp4', 0, 'UNKNOWN', '{}', '2026-12-24T00:00:00+00:00', '2026-12-24T00:00:00+00:00')"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO video_analysis_jobs (id, user_id, source_id, source_type, source_filename, video_path, model_name, model_role, model_format, model_path, confidence, sampling_fps, inference_config, state, progress, processed_frames, total_frames, analyzed_frames_count, skipped_frames_count, results, detection_summary, proposed_events, human_review, model_provenance, created_at, updated_at) "
                    "VALUES ('job-1', 'u-own', 'src-1', 'upload', 'a.mp4', '/tmp/a.mp4', 'M', 'general', 'onnx', 'm.onnx', 0.3, 1.0, '{}', 'COMPLETED', 100.0, 1, 1, 1, 0, '[]', '{}', '{}', '{}', '{}', '2026-12-24T00:00:00+00:00', '2026-12-24T00:00:00+00:00')"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO events (id, severity, title, explanation, status, metadata_json, is_demo, updated_at, occurred_at, event_type, origin, provenance_status, effective_review_status, source_id, job_id, original_proposal_json, timestamp_quality) "
                    "VALUES ('ev-1', 'high', 'Priv Ev', '', 'proposed', '{}', 0, '2026-12-24T00:00:00+00:00', '2026-12-24T00:00:00+00:00', 'detection', 'model_proposed', 'MODEL_PROPOSED', 'UNREVIEWED', 'src-1', 'job-1', '{}', 'UNKNOWN')"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO events (id, severity, title, explanation, status, metadata_json, is_demo, updated_at, occurred_at, event_type, origin, provenance_status, effective_review_status, source_id, job_id, original_proposal_json, timestamp_quality) "
                    "VALUES ('ev-orph', 'high', 'Orphaned Upload Ev', '', 'proposed', '{}', 0, '2026-12-24T00:00:00+00:00', '2026-12-24T00:00:00+00:00', 'detection', 'model_proposed', 'MODEL_PROPOSED', 'UNREVIEWED', 'src-1', NULL, '{}', 'UNKNOWN')"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO incident_cases (id, reference_code, title, category, priority, status, version, escalation_level, reopen_count, prior_resolutions_json, created_at, updated_at) "
                    "VALUES ('case-1', 'CASE-20261224-ABCD', 'Priv Case', 'SECURITY', 'HIGH', 'OPEN', 1, 0, 0, '[]', '2026-12-24T00:00:00+00:00', '2026-12-24T00:00:00+00:00')"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO case_source_links (id, case_id, source_type, event_id, linked_at) "
                    "VALUES ('lk-1', 'case-1', 'F02_EVENT', 'ev-1', '2026-12-24T00:00:00+00:00')"
                )
            )

        # Upgrade to 0014 head
        command.upgrade(cfg, "head")
        with eng.connect() as conn:
            ev1 = conn.execute(text("SELECT visibility_scope, owner_user_id FROM events WHERE id = 'ev-1'")).one()
            assert ev1 == ("PRIVATE_JOB", "u-own")
            ev_orph = conn.execute(text("SELECT visibility_scope, owner_user_id FROM events WHERE id = 'ev-orph'")).one()
            assert ev_orph == ("PRIVATE_JOB", None)
            cs1 = conn.execute(text("SELECT visibility_scope, owner_user_id FROM incident_cases WHERE id = 'case-1'")).one()
            assert cs1 == ("PRIVATE_JOB", "u-own")

        # Downgrade back to 0013 and verify columns removed cleanly
        command.downgrade(cfg, "c41b9e2d8a73")
        cols_after_down = {c["name"] for c in inspect(eng).get_columns("events")}
        assert "visibility_scope" not in cols_after_down
        assert "owner_user_id" not in cols_after_down

        # Re-upgrade to head cleanly
        command.upgrade(cfg, "head")
        cols_after_reup = {c["name"] for c in inspect(eng).get_columns("events")}
        assert {"visibility_scope", "owner_user_id"} <= cols_after_reup
    finally:
        eng.dispose()
