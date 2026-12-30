"""F04 backend tests: wall camera projection, stream sharing/cap/cleanup, explainable priority ranking, ownership & N+1 guard."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import time

from sqlalchemy import event as sa_event, select

from app.core.config import settings
from app.database.models import (
    CameraInventory,
    Event,
    EvidenceAsset,
    User,
    VideoAnalysisJob,
)
from app.services.connectivity.rtsp import StreamSessionManager
from app.services.monitoring.wall import compute_attention_rank, query_priority_events

PW = "correct-horse-battery"
TEST_VAULT_KEY = "vimas-f04-test-vault-key-32-chars-minimum-0123456789"


def _admin(client) -> dict[str, str]:
    res = client.post(
        "/api/auth/register",
        json={"name": "Admin", "email": "f04-admin@example.com", "password": PW},
    )
    assert res.status_code == 201, res.text
    return {"Authorization": f"Bearer {res.json()['access_token']}"}


def _user(client, admin: dict, role: str, email: str) -> tuple[dict[str, str], str]:
    created = client.post(
        "/api/security/users",
        headers=admin,
        json={"name": role, "email": email, "password": PW, "role": role},
    )
    assert created.status_code == 201, created.text
    uid = created.json()["id"]
    tok = client.post("/api/auth/login", json={"email": email, "password": PW}).json()["access_token"]
    return {"Authorization": f"Bearer {tok}"}, uid


def _seed_hierarchy(client, h, site_code="WALL-1"):
    s = client.post(
        "/api/sites",
        headers=h,
        json={"name": f"Site {site_code}", "code": site_code, "site_type": "WAREHOUSE", "timezone": "UTC"},
    ).json()
    a = client.post(
        "/api/site-areas",
        headers=h,
        json={"site_id": s["id"], "name": "Loading Bay", "area_type": "WAREHOUSE_SECTION"},
    ).json()
    z = client.post(
        "/api/site-zones",
        headers=h,
        json={
            "site_id": s["id"],
            "area_id": a["id"],
            "name": "Dock Entrance",
            "zone_type": "ENTRANCE",
            "operator_priority": "HIGH",
        },
    ).json()
    c1 = client.post(
        "/api/camera-inventory",
        headers=h,
        json={"site_id": s["id"], "area_id": a["id"], "zone_id": z["id"], "code": "CAM-W1", "name": "Dock Cam 1"},
    ).json()
    c2 = client.post(
        "/api/camera-inventory",
        headers=h,
        json={"site_id": s["id"], "area_id": a["id"], "zone_id": z["id"], "code": "CAM-W2", "name": "Dock Cam 2"},
    ).json()
    return s, a, z, c1, c2


def test_f04_priority_ranking_determinism_explanations_and_grouping(client, monkeypatch):
    ref = datetime(2026, 12, 14, 12, 0, 0, tzinfo=timezone.utc)

    # Identical inputs produce identical scores & explanations
    s1, r1 = compute_attention_rank(
        severity="high",
        status="new",
        effective_review_status="UNREVIEWED",
        provenance_status="MODEL_PROPOSED",
        origin="rule_engine",
        occurred_at=ref - timedelta(minutes=2),
        confidence=0.91,
        zone_operator_priority="HIGH",
        has_evidence=True,
        reference_time=ref,
    )
    s2, r2 = compute_attention_rank(
        severity="high",
        status="new",
        effective_review_status="UNREVIEWED",
        provenance_status="MODEL_PROPOSED",
        origin="rule_engine",
        occurred_at=ref - timedelta(minutes=2),
        confidence=0.91,
        zone_operator_priority="HIGH",
        has_evidence=True,
        reference_time=ref,
    )
    assert s1 == s2 and r1 == r2
    assert any("High severity" in x for x in r1)
    assert any("Human review pending" in x for x in r1)
    assert any("Evidence available" in x for x in r1)
    assert any("Zone operator priority: HIGH" in x for x in r1)

    # Acknowledged / rejected / closed score significantly lower than unreviewed high event
    s_ack, r_ack = compute_attention_rank(
        severity="high",
        status="acknowledged",
        effective_review_status="UNREVIEWED",
        provenance_status="MODEL_PROPOSED",
        origin="rule_engine",
        occurred_at=ref - timedelta(minutes=2),
        confidence=0.91,
        zone_operator_priority="HIGH",
        has_evidence=True,
        reference_time=ref,
    )
    s_rej, _ = compute_attention_rank(
        severity="high",
        status="rejected",
        effective_review_status="REJECTED",
        provenance_status="HUMAN_REJECTED",
        origin="model_proposed",
        occurred_at=ref - timedelta(minutes=2),
        confidence=0.91,
        zone_operator_priority="HIGH",
        has_evidence=True,
        reference_time=ref,
    )
    assert s1 > s_ack > s_rej
    assert any("Previously acknowledged" in x for x in r_ack)


def test_f04_wall_cameras_security_priority_ownership_grouping_and_no_n_plus_1(client, monkeypatch):
    monkeypatch.setattr(settings, "device_credential_key", TEST_VAULT_KEY)
    admin_h = _admin(client)
    op_a_h, op_a_id = _user(client, admin_h, "operator", "f04-op-a@example.com")
    op_b_h, op_b_id = _user(client, admin_h, "operator", "f04-op-b@example.com")
    viewer_h, _ = _user(client, admin_h, "viewer", "f04-viewer@example.com")

    site, area, zone, cam1, cam2 = _seed_hierarchy(client, admin_h)

    # Configure cam1 with secret credentials; leave cam2 unconfigured
    cfg = client.put(
        f"/api/connectivity/cameras/{cam1['id']}",
        headers=admin_h,
        json={
            "protocol_mode": "MANUAL_RTSP",
            "host": "192.168.50.10",
            "rtsp_port": 554,
            "rtsp_path": "/main",
            "substream_path": "/sub",
            "username": "walluser",
            "password": "WallSuperSecretPassword!",
        },
    )
    assert cfg.status_code == 200, cfg.text

    # Wall camera list exposes safe metadata ONLY (never secrets or raw RTSP URIs)
    wall_res = client.get(f"/api/wall/cameras?site_id={site['id']}", headers=viewer_h)
    assert wall_res.status_code == 200, wall_res.text
    assert "WallSuperSecretPassword!" not in wall_res.text
    assert "rtsp://" not in wall_res.text
    items = wall_res.json()["items"]
    assert len(items) == 2
    by_code = {c["code"]: c for c in items}
    assert by_code["CAM-W1"]["configured"] is True
    assert by_code["CAM-W1"]["preview_available"] is True
    assert by_code["CAM-W1"]["available_profiles"] == ["substream", "main"]
    assert by_code["CAM-W1"]["zone_operator_priority"] == "HIGH"
    assert by_code["CAM-W2"]["configured"] is False
    assert by_code["CAM-W2"]["connection_state"] == "NOT_CONFIGURED"
    assert by_code["CAM-W2"]["preview_available"] is False

    # Viewer cannot call release-batch (requires cameras.manage)
    assert (
        client.post(
            "/api/wall/streams/release-batch",
            headers=viewer_h,
            json={"streams": [{"camera_inventory_id": cam1["id"], "profile": "substream"}]},
        ).status_code
        == 403
    )

    # Seed F02 events across private job (owned by op_a), shared live events (2 close smoke events to group), and rejected event
    from app.database.session import get_db
    from app.main import app

    db_gen = app.dependency_overrides[get_db]()
    db = next(db_gen)
    try:
        now = datetime.now(timezone.utc)
        job_a = VideoAnalysisJob(
            id="job-private-a",
            user_id=op_a_id,
            source_filename="private_a.mp4",
            video_path="/tmp/private_a.mp4",
            model_path="/tmp/mock.onnx",
            state="COMPLETED",
        )
        db.add(job_a)
        db.flush()

        ev_private = Event(
            title="Private Job Fire Candidate",
            event_type="fire",
            object_class="fire",
            severity="critical",
            status="new",
            origin="model_proposed",
            provenance_status="MODEL_PROPOSED",
            effective_review_status="UNREVIEWED",
            confidence=0.92,
            occurred_at=now - timedelta(minutes=1),
            site_id=site["id"],
            area_id=area["id"],
            site_zone_id=zone["id"],
            camera_inventory_id=cam1["id"],
            job_id=job_a.id,
        )
        ev_live_1 = Event(
            title="Smoke candidate 1",
            event_type="smoke",
            object_class="smoke",
            severity="high",
            status="new",
            origin="rule_engine",
            provenance_status="MODEL_PROPOSED",
            effective_review_status="UNREVIEWED",
            confidence=0.85,
            occurred_at=now - timedelta(minutes=2),
            site_id=site["id"],
            area_id=area["id"],
            site_zone_id=zone["id"],
            camera_inventory_id=cam1["id"],
        )
        ev_live_2 = Event(
            title="Smoke candidate 2",
            event_type="smoke",
            object_class="smoke",
            severity="high",
            status="new",
            origin="rule_engine",
            provenance_status="MODEL_PROPOSED",
            effective_review_status="UNREVIEWED",
            confidence=0.81,
            occurred_at=now - timedelta(minutes=3),
            site_id=site["id"],
            area_id=area["id"],
            site_zone_id=zone["id"],
            camera_inventory_id=cam1["id"],
        )
        ev_rejected = Event(
            title="Rejected False Alarm",
            event_type="smoke",
            object_class="smoke",
            severity="high",
            status="rejected",
            origin="model_proposed",
            provenance_status="HUMAN_REJECTED",
            effective_review_status="REJECTED",
            occurred_at=now - timedelta(minutes=1),
            site_id=site["id"],
            camera_inventory_id=cam1["id"],
        )
        db.add_all([ev_private, ev_live_1, ev_live_2, ev_rejected])
        db.flush()

        # Attach real image evidence asset to ev_live_1
        snap = EvidenceAsset(
            asset_type="SNAPSHOT_IMAGE",
            mime_type="image/jpeg",
            display_name="smoke_snap.jpg",
            storage_domain="storage",
            storage_key="events/smoke_snap.jpg",
            event_id=ev_live_1.id,
        )
        db.add(snap)
        db.commit()

        # Verify ownership: op_b MUST NOT see op_a's private job event!
        p_b = client.get("/api/wall/priority-events", headers=op_b_h)
        assert p_b.status_code == 200, p_b.text
        body_b = p_b.json()
        assert "Not proof of danger" in body_b["disclaimer"]
        # The 2 close smoke events are grouped into 1 presentation card preserving BOTH event_ids!
        assert body_b["total"] == 1
        assert body_b["items"][0]["grouped_count"] == 2
        assert set(body_b["items"][0]["event_ids"]) == {ev_live_1.id, ev_live_2.id}
        assert body_b["items"][0]["thumbnail_asset_id"] == snap.id
        assert body_b["items"][0]["thumbnail_logical_uri"] == "vimas://storage/events/smoke_snap.jpg"
        assert all(ev_private.id not in it["event_ids"] for it in body_b["items"])
        assert all(ev_rejected.id not in it["event_ids"] for it in body_b["items"])

        # op_a sees their own critical private job event ranked #1 ahead of live smoke group
        p_a = client.get("/api/wall/priority-events", headers=op_a_h)
        assert p_a.status_code == 200
        items_a = p_a.json()["items"]
        assert len(items_a) == 2
        assert items_a[0]["event_id"] == ev_private.id
        assert items_a[0]["attention_score"] > items_a[1]["attention_score"]

        # include_closed=true surfaces the rejected event at the bottom
        p_all = client.get("/api/wall/priority-events?include_closed=true", headers=admin_h)
        assert p_all.status_code == 200
        assert p_all.json()["items"][-1]["event_id"] == ev_rejected.id

        # Query-count N+1 guard: querying priority events executes a small constant number of SQL queries
        sql_count = 0

        def _count_sql(conn, cursor, statement, parameters, context, executemany):
            nonlocal sql_count
            sql_count += 1

        engine = db.get_bind()
        sa_event.listen(engine, "before_cursor_execute", _count_sql)
        try:
            admin_user = db.scalar(select(User).where(User.email == "f04-admin@example.com"))
            query_priority_events(db, user=admin_user, limit=30)
        finally:
            sa_event.remove(engine, "before_cursor_execute", _count_sql)
        assert sql_count <= 10, f"Expected batched queries (<=10), saw {sql_count}"
    finally:
        try:
            next(db_gen)
        except StopIteration:
            pass


def test_f04_stream_sharing_cap_idle_shutdown_and_auth():
    # Verify default cap & shared reference counting across multiple UI subscribers (wall + sidebar)
    created = 0

    def fake_producer(session, auth_uri, extra_secrets):
        nonlocal created
        created += 1
        while not session.stop_event.is_set():
            yield b"\xff\xd8FRAME\xff\xd9"
            time.sleep(0.01)

    mgr = StreamSessionManager(max_active_streams=4, idle_timeout_seconds=0.1, producer_factory=fake_producer)
    for idx in range(4):
        mgr.start_or_attach(
            camera_inventory_id=f"cam-{idx}",
            profile_name="substream",
            scheme="rtsp",
            host=f"192.168.1.{10 + idx}",
            port=554,
            path="/sub",
        )
    # Re-attaching an already-active camera (e.g., sidebar + wall) reuses session, never duplicates!
    mgr.start_or_attach(
        camera_inventory_id="cam-0",
        profile_name="substream",
        scheme="rtsp",
        host="192.168.1.10",
        port=554,
        path="/sub",
    )
    assert created == 4 and mgr.active_count() == 4

    # 5th distinct camera is rejected by the default cap (max_active_preview_streams=4)
    try:
        mgr.start_or_attach(
            camera_inventory_id="cam-4",
            profile_name="substream",
            scheme="rtsp",
            host="192.168.1.14",
            port=554,
            path="/sub",
        )
        assert False, "Expected STREAM_LIMIT_REACHED"
    except RuntimeError as exc:
        assert "STREAM_LIMIT_REACHED" in str(exc)

    # Reference counting: 2 concurrent viewers increment to 2, releasing 1 keeps consumer_count=1
    s_a = mgr.acquire_consumer("cam-0", "substream")
    s_b = mgr.acquire_consumer("cam-0", "substream")
    assert s_a is s_b and s_a.consumer_count == 2
    mgr.release_consumer("cam-0", "substream")
    assert mgr.get_status("cam-0", "substream")["consumer_count"] == 1
    mgr.release_consumer("cam-0", "substream")
    assert mgr.get_status("cam-0", "substream")["consumer_count"] == 0

    # Idle auto-shutdown stops ALL unwatched/unattached preview sessions cleanly after grace period (FNC-007: zero leaked slots)
    time.sleep(0.15)
    mgr.reap_idle_sessions()
    assert mgr.get_status("cam-0", "substream") is None
    assert mgr.active_count() == 0

    # Monitoring-owned stream survives idle reaping until explicitly stopped
    mgr.start_or_attach(
        camera_inventory_id="cam-mon",
        profile_name="substream",
        scheme="rtsp",
        host="192.168.1.99",
        port=554,
        path="/sub",
        monitoring_owned=True,
    )
    time.sleep(0.15)
    mgr.reap_idle_sessions()
    assert mgr.active_count() == 1
    assert mgr.stop_all() == 1
    assert mgr.active_count() == 0
