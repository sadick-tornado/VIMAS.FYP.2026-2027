"""Comprehensive 4-role security regression suite for VIMAS-AUD-SEC-002.

Verifies SQL-level and entity-level private analysis job isolation across:
- GET /api/events, GET /api/events/{id}, PATCH /api/events/{id}, POST /api/events/{id}/reviews
- GET /api/observations/{sources,detections,tracks,events,evidence,reviews,export} (with & without job_id)
- GET /api/observations/{sources,detections,tracks,events}/{id}
- POST /api/observations/{detections/batch,events,reviews}
- Shared MediaSource export isolation across two operators
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from app.core.config import settings
from app.database.models import (
    Detection,
    Event,
    EventDetection,
    EventTrack,
    EvidenceAsset,
    MediaSource,
    ModelSnapshot,
    ObjectTrack,
    ReviewRecord,
    VideoAnalysisJob,
)
from app.database.session import get_db

PW = "Sec002Pass!2026"


def _create_four_roles(client):
    reg = client.post(
        "/api/auth/register",
        json={"name": "Sec002 Admin", "email": "sec002.admin@example.com", "password": PW},
    )
    assert reg.status_code == 201, reg.text
    admin_tok = reg.json()["access_token"]
    admin_hdr = {"Authorization": f"Bearer {admin_tok}"}

    roles = {"admin": (reg.json()["user"]["id"], admin_tok, admin_hdr)}
    for key, email, role in (
        ("op_a", "sec002.opa@example.com", "operator"),
        ("op_b", "sec002.opb@example.com", "operator"),
        ("viewer", "sec002.viewer@example.com", "viewer"),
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


def _seed_private_and_shared_records(client, op_a_id: str, op_b_id: str):
    storage = Path(settings.storage_dir).resolve()
    (storage / "uploads" / "sources").mkdir(parents=True, exist_ok=True)
    (storage / "snapshots").mkdir(parents=True, exist_ok=True)
    priv_vid = storage / "uploads" / "sources" / "opa_secret.mp4"
    priv_vid.write_bytes(b"PRIVATE-OPA-MP4")
    live_snap = storage / "snapshots" / "live_public.jpg"
    live_snap.write_bytes(b"LIVE-SNAP-JPG")

    now = datetime.now(timezone.utc)
    db_gen = client.app.dependency_overrides[get_db]()
    db = next(db_gen)
    try:
        snap = ModelSnapshot(
            id=str(uuid4()),
            snapshot_hash=uuid4().hex + uuid4().hex,
            model_name="TestONNX",
            model_role="fire_smoke",
            model_format="onnx",
            confidence_threshold=0.3,
            iou_threshold=0.5,
            input_size=640,
            class_map={"0": "fire", "1": "smoke"},
        )
        # Private uploaded video owned by op_a (created_by_id=None to mirror auto-ingested sources!)
        priv_src = MediaSource(
            id=str(uuid4()),
            source_fingerprint=f"upload:{uuid4()}",
            source_type="UPLOADED_VIDEO",
            display_name="opa_secret.mp4",
            storage_domain="storage",
            original_key="uploads/sources/opa_secret.mp4",
            created_by_id=None,
        )
        priv_job = VideoAnalysisJob(
            id=str(uuid4()),
            user_id=op_a_id,
            source_id=priv_src.id,
            source_filename="opa_secret.mp4",
            video_path=str(priv_vid),
            original_video_path=str(priv_vid),
            model_name="TestONNX",
            model_role="fire_smoke",
            model_format="onnx",
            model_path="models/weights/fire_smoke.onnx",
            confidence=0.3,
            sampling_fps=2.0,
            inference_config={},
            state="COMPLETED",
        )
        priv_det = Detection(
            id=str(uuid4()),
            idempotency_key=f"det:{uuid4()}",
            source_id=priv_src.id,
            job_id=priv_job.id,
            model_snapshot_id=snap.id,
            model_role="fire_smoke",
            class_id=0,
            class_name="fire",
            confidence=0.91,
            bbox_x1=0.1,
            bbox_y1=0.1,
            bbox_x2=0.4,
            bbox_y2=0.4,
            frame_width=640,
            frame_height=480,
            source_frame_index=1,
            source_timestamp_s=0.5,
            observed_at=now,
        )
        priv_track = ObjectTrack(
            id=str(uuid4()),
            track_scope=f"job:{priv_job.id}",
            tracker_type="iou",
            source_id=priv_src.id,
            job_id=priv_job.id,
            model_snapshot_id=snap.id,
            model_role="fire_smoke",
            tracker_track_id="T-PRIV-1",
            class_id=0,
            class_name="fire",
            observation_count=1,
            first_timestamp_s=0.5,
            last_timestamp_s=0.5,
            first_observed_at=now,
            last_observed_at=now,
        )
        priv_event = Event(
            id=str(uuid4()),
            event_type="detection",
            title="OP_A Private Fire",
            severity="high",
            status="proposed",
            object_class="fire",
            source_id=priv_src.id,
            job_id=priv_job.id,
            model_snapshot_id=snap.id,
            occurred_at=now,
        )
        priv_asset = EvidenceAsset(
            id=str(uuid4()),
            asset_type="ORIGINAL_VIDEO",
            mime_type="video/mp4",
            display_name="opa_secret.mp4",
            storage_domain="storage",
            storage_key="uploads/sources/opa_secret.mp4",
            source_id=priv_src.id,
            job_id=priv_job.id,
            event_id=priv_event.id,
        )
        priv_review = ReviewRecord(
            id=str(uuid4()),
            target_type="EVENT",
            target_id=priv_event.id,
            event_id=priv_event.id,
            job_id=priv_job.id,
            source_id=priv_src.id,
            action="ADD_NOTE",
            reviewer_id=op_a_id,
            notes="OP_A confidential review note",
        )

        # Shared live-camera records (visible to all authenticated roles)
        live_src = MediaSource(
            id=str(uuid4()),
            source_fingerprint=f"live:{uuid4()}",
            source_type="LIVE_CAMERA",
            display_name="Gate Cam 1",
            storage_domain="live_camera",
            original_key="cam-1",
        )
        live_det = Detection(
            id=str(uuid4()),
            idempotency_key=f"det:{uuid4()}",
            source_id=live_src.id,
            job_id=None,
            model_snapshot_id=snap.id,
            model_role="fire_smoke",
            class_id=1,
            class_name="smoke",
            confidence=0.80,
            bbox_x1=0.2,
            bbox_y1=0.2,
            bbox_x2=0.5,
            bbox_y2=0.5,
            frame_width=640,
            frame_height=480,
            source_frame_index=1,
            source_timestamp_s=1.0,
            observed_at=now,
        )
        live_track = ObjectTrack(
            id=str(uuid4()),
            track_scope=f"live:{live_src.id}",
            tracker_type="iou",
            source_id=live_src.id,
            job_id=None,
            model_snapshot_id=snap.id,
            model_role="fire_smoke",
            tracker_track_id="T-LIVE-1",
            class_id=1,
            class_name="smoke",
            observation_count=1,
            first_timestamp_s=1.0,
            last_timestamp_s=1.0,
            first_observed_at=now,
            last_observed_at=now,
        )
        live_event = Event(
            id=str(uuid4()),
            event_type="detection",
            title="Live Shared Smoke",
            severity="medium",
            status="proposed",
            object_class="smoke",
            source_id=live_src.id,
            job_id=None,
            model_snapshot_id=snap.id,
            occurred_at=now,
        )
        live_asset = EvidenceAsset(
            id=str(uuid4()),
            asset_type="SNAPSHOT_IMAGE",
            mime_type="image/jpeg",
            display_name="live_public.jpg",
            storage_domain="storage",
            storage_key="snapshots/live_public.jpg",
            source_id=live_src.id,
            job_id=None,
            event_id=live_event.id,
        )
        live_review = ReviewRecord(
            id=str(uuid4()),
            target_type="EVENT",
            target_id=live_event.id,
            event_id=live_event.id,
            job_id=None,
            source_id=live_src.id,
            action="ADD_NOTE",
            reviewer_id=op_a_id,
            notes="Shared live review note",
        )

        # Shared dataset source analyzed separately by BOTH op_a and op_b
        shared_ds_src = MediaSource(
            id=str(uuid4()),
            source_fingerprint=f"ds:{uuid4()}",
            source_type="PHASE5F_DATASET",
            display_name="shared_clip.mp4",
            storage_domain="phase5f_dataset",
            original_key="raw/clip/shared_clip.mp4",
        )
        ds_job_a = VideoAnalysisJob(
            id=str(uuid4()),
            user_id=op_a_id,
            source_id=shared_ds_src.id,
            source_filename="shared_clip.mp4",
            video_path="/tmp/a.mp4",
            original_video_path="/tmp/a.mp4",
            model_name="TestONNX",
            model_role="fire_smoke",
            model_format="onnx",
            model_path="models/weights/fire_smoke.onnx",
            confidence=0.3,
            sampling_fps=2.0,
            inference_config={},
            state="COMPLETED",
        )
        ds_job_b = VideoAnalysisJob(
            id=str(uuid4()),
            user_id=op_b_id,
            source_id=shared_ds_src.id,
            source_filename="shared_clip.mp4",
            video_path="/tmp/b.mp4",
            original_video_path="/tmp/b.mp4",
            model_name="TestONNX",
            model_role="fire_smoke",
            model_format="onnx",
            model_path="models/weights/fire_smoke.onnx",
            confidence=0.3,
            sampling_fps=2.0,
            inference_config={},
            state="COMPLETED",
        )
        ds_ev_a = Event(
            id=str(uuid4()),
            event_type="detection",
            title="DS Event Owner A",
            severity="high",
            status="proposed",
            source_id=shared_ds_src.id,
            job_id=ds_job_a.id,
            model_snapshot_id=snap.id,
            occurred_at=now,
        )
        ds_ev_b = Event(
            id=str(uuid4()),
            event_type="detection",
            title="DS Event Owner B",
            severity="high",
            status="proposed",
            source_id=shared_ds_src.id,
            job_id=ds_job_b.id,
            model_snapshot_id=snap.id,
            occurred_at=now,
        )

        for obj in (
            snap,
            priv_src,
            live_src,
            shared_ds_src,
            priv_job,
            ds_job_a,
            ds_job_b,
            priv_det,
            priv_track,
            priv_event,
            priv_asset,
            priv_review,
            live_det,
            live_track,
            live_event,
            live_asset,
            live_review,
            ds_ev_a,
            ds_ev_b,
        ):
            db.add(obj)
            db.flush()
        db.add_all(
            [
                EventDetection(event_id=priv_event.id, detection_id=priv_det.id, link_role="peak"),
                EventTrack(event_id=priv_event.id, track_id=priv_track.id),
            ]
        )
        db.commit()
        return {
            "priv_src": priv_src.id,
            "priv_job": priv_job.id,
            "priv_det": priv_det.id,
            "priv_track": priv_track.id,
            "priv_event": priv_event.id,
            "priv_asset": priv_asset.id,
            "priv_review": priv_review.id,
            "live_event": live_event.id,
            "live_det": live_det.id,
            "live_asset": live_asset.id,
            "live_review": live_review.id,
            "shared_ds_src": shared_ds_src.id,
            "ds_job_a": ds_job_a.id,
            "ds_job_b": ds_job_b.id,
            "ds_ev_a": ds_ev_a.id,
            "ds_ev_b": ds_ev_b.id,
        }
    finally:
        db_gen.close()


def test_sec002_omitting_job_id_hides_other_users_private_records_and_totals(client):
    roles = _create_four_roles(client)
    op_a_id, _, op_a_hdr = roles["op_a"]
    op_b_id, _, op_b_hdr = roles["op_b"]
    _, _, viewer_hdr = roles["viewer"]
    _, _, admin_hdr = roles["admin"]
    ids = _seed_private_and_shared_records(client, op_a_id, op_b_id)

    # 1. GET /api/events (paginated & non-paginated) + GET /api/observations/events
    for hdr in (op_b_hdr, viewer_hdr):
        r_ev = client.get("/api/events?paginated=true", headers=hdr)
        assert r_ev.status_code == 200
        ev_ids = {e["id"] for e in r_ev.json()["items"]}
        assert ids["priv_event"] not in ev_ids
        assert ids["ds_ev_a"] not in ev_ids
        assert ids["live_event"] in ev_ids
        assert r_ev.json()["total"] == len(r_ev.json()["items"])

        r_obs_ev = client.get("/api/observations/events", headers=hdr)
        assert r_obs_ev.status_code == 200
        obs_ev_ids = {e["id"] for e in r_obs_ev.json()["items"]}
        assert ids["priv_event"] not in obs_ev_ids
        assert ids["ds_ev_a"] not in obs_ev_ids
        assert r_obs_ev.json()["total"] == len(r_obs_ev.json()["items"])

    # 2. GET /api/observations/detections — SQL-level total must NOT count op_a's private detections!
    for hdr in (op_b_hdr, viewer_hdr):
        r_det = client.get("/api/observations/detections", headers=hdr)
        assert r_det.status_code == 200
        assert r_det.json()["total"] == 1
        assert [d["id"] for d in r_det.json()["items"]] == [ids["live_det"]]

    # 3. GET /api/observations/tracks
    for hdr in (op_b_hdr, viewer_hdr):
        r_tr = client.get("/api/observations/tracks", headers=hdr)
        assert r_tr.status_code == 200
        tr_ids = {t["id"] for t in r_tr.json()["items"]}
        assert ids["priv_track"] not in tr_ids
        assert r_tr.json()["total"] == len(r_tr.json()["items"])

    # 4. GET /api/observations/evidence — omits op_a's private asset & total
    for hdr in (op_b_hdr, viewer_hdr):
        r_evd = client.get("/api/observations/evidence", headers=hdr)
        assert r_evd.status_code == 200
        assert r_evd.json()["total"] == 1
        assert [a["id"] for a in r_evd.json()["items"]] == [ids["live_asset"]]

    # 5. GET /api/observations/reviews — omits op_a's private review & confidential note
    for hdr in (op_b_hdr, viewer_hdr):
        r_rev = client.get("/api/observations/reviews", headers=hdr)
        assert r_rev.status_code == 200
        assert r_rev.json()["total"] == 1
        assert [rv["id"] for rv in r_rev.json()["items"]] == [ids["live_review"]]

    # 6. GET /api/observations/sources — omits op_a's private uploaded source
    for hdr in (op_b_hdr, viewer_hdr):
        r_src = client.get("/api/observations/sources", headers=hdr)
        assert r_src.status_code == 200
        src_ids = {s["id"] for s in r_src.json()["items"]}
        assert ids["priv_src"] not in src_ids
        assert r_src.json()["total"] == len(r_src.json()["items"])

    # Owner op_a and admin CAN see op_a's private records
    for hdr in (op_a_hdr, admin_hdr):
        r_det = client.get("/api/observations/detections", headers=hdr)
        assert ids["priv_det"] in {d["id"] for d in r_det.json()["items"]}
        r_evd = client.get("/api/observations/evidence", headers=hdr)
        assert ids["priv_asset"] in {a["id"] for a in r_evd.json()["items"]}
        r_rev = client.get("/api/observations/reviews", headers=hdr)
        assert ids["priv_review"] in {rv["id"] for rv in r_rev.json()["items"]}


def test_sec002_direct_reads_mutations_reviews_batch_and_exports_block_cross_user_access(client):
    roles = _create_four_roles(client)
    op_a_id, _, op_a_hdr = roles["op_a"]
    op_b_id, _, op_b_hdr = roles["op_b"]
    _, _, viewer_hdr = roles["viewer"]
    _, _, admin_hdr = roles["admin"]
    ids = _seed_private_and_shared_records(client, op_a_id, op_b_id)

    # Direct detail reads blocked with 403 for op_b & viewer
    for hdr in (op_b_hdr, viewer_hdr):
        assert client.get(f"/api/events/{ids['priv_event']}", headers=hdr).status_code == 403
        assert client.get(f"/api/observations/events/{ids['priv_event']}", headers=hdr).status_code == 403
        assert client.get(f"/api/observations/detections/{ids['priv_det']}", headers=hdr).status_code == 403
        assert client.get(f"/api/observations/tracks/{ids['priv_track']}", headers=hdr).status_code == 403
        assert client.get(f"/api/observations/sources/{ids['priv_src']}", headers=hdr).status_code == 403
        assert client.get(f"/api/observations/export?source_id={ids['priv_src']}", headers=hdr).status_code == 403
        assert client.get(f"/api/observations/export?event_id={ids['priv_event']}", headers=hdr).status_code == 403
        assert client.get(f"/api/observations/export?job_id={ids['priv_job']}", headers=hdr).status_code == 403

    # Unauthorized mutations / reviews / linking blocked with 403 for op_b
    assert (
        client.patch(
            f"/api/events/{ids['priv_event']}",
            headers=op_b_hdr,
            json={"status": "confirmed", "notes": "Hijacked by op_b"},
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/events/{ids['priv_event']}/reviews",
            headers=op_b_hdr,
            json={"action": "CONFIRM", "notes": "Unauthorized review"},
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/observations/reviews",
            headers=op_b_hdr,
            json={
                "target_type": "EVENT",
                "target_id": ids["priv_event"],
                "action": "CONFIRM",
                "notes": "Unauthorized obs review",
            },
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/observations/events",
            headers=op_b_hdr,
            json={
                "title": "Cross-user attach attempt",
                "event_type": "detection",
                "detection_ids": [ids["priv_det"]],
            },
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/observations/events",
            headers=op_b_hdr,
            json={
                "title": "Cross-user track attach attempt",
                "event_type": "detection",
                "track_ids": [ids["priv_track"]],
            },
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/observations/detections/batch",
            headers=op_b_hdr,
            json={
                "source_id": ids["priv_src"],
                "model_snapshot": {
                    "model_name": "Inject",
                    "model_role": "fire_smoke",
                    "model_format": "onnx",
                },
                "detections": [
                    {
                        "class_id": 0,
                        "class_name": "fire",
                        "confidence": 0.9,
                        "bbox": {"x1": 0.1, "y1": 0.1, "x2": 0.2, "y2": 0.2},
                    }
                ],
            },
        ).status_code
        == 403
    )

    # Shared dataset MediaSource export: op_b gets ONLY op_b's job & event, NEVER op_a's!
    exp_b = client.get(
        f"/api/observations/export?source_id={ids['shared_ds_src']}&format=json",
        headers=op_b_hdr,
    )
    assert exp_b.status_code == 200, exp_b.text
    pkg_b = exp_b.json()
    assert {j["id"] for j in pkg_b["analysis_jobs"]} == {ids["ds_job_b"]}
    assert {e["id"] for e in pkg_b["events"]} == {ids["ds_ev_b"]}

    # Owner op_a & admin can still view, update, and export op_a's private event
    assert client.get(f"/api/events/{ids['priv_event']}", headers=op_a_hdr).status_code == 200
    assert (
        client.patch(
            f"/api/events/{ids['priv_event']}",
            headers=op_a_hdr,
            json={"status": "confirmed", "notes": "Confirmed by owner"},
        ).status_code
        == 200
    )
    exp_admin = client.get(
        f"/api/observations/export?source_id={ids['shared_ds_src']}&format=json",
        headers=admin_hdr,
    )
    assert exp_admin.status_code == 200
    assert {j["id"] for j in exp_admin.json()["analysis_jobs"]} == {
        ids["ds_job_a"],
        ids["ds_job_b"],
    }
