"""F07 — Operational Analytics & Reporting exhaustive backend tests.

Covers:
1. Exact metric definitions & unit separation (events vs detections vs tracks vs observations).
2. Provenance & review separation (MODEL_PROPOSED, HUMAN_VERIFIED, HUMAN_REJECTED, UNCERTAIN),
   unreviewed backlog, review turnaround calculation, and admin-only reviewer_workload restriction.
3. IANA timezone & DST boundary handling (daily/weekly/monthly/custom presets, reversed & excessive ranges).
4. F05 spatial analytics (rule types, region config versions, line-crossing A_TO_B/B_TO_A directions,
   dwell summary excluding UNKNOWN/uncertain timestamps, honest not_currently_measurable disclosures).
5. Server-side authorization & private VideoAnalysisJob isolation across dashboard, reports, and CSV export.
6. Exact numerical consistency across F06 Event Search, F07 Dashboard, F07 Generated Report, and CSV Export.
7. CSV formula-injection escaping and bounded SQL query budget (zero N+1).
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import time

from sqlalchemy import event as sa_event

from app.database.models import (
    Detection,
    Event,
    EvidenceAsset,
    MediaSource,
    ModelSnapshot,
    ObjectTrack,
    ReviewRecord,
    VideoAnalysisJob,
)
from app.services.reports.schemas import (
    ReportPeriodPreset,
    ReportScopeRequest,
    resolve_period_window,
)

PW = "correct-horse-battery"


def _admin(client) -> tuple[dict[str, str], str]:
    res = client.post(
        "/api/auth/register",
        json={"name": "Admin", "email": "f07-admin@example.com", "password": PW},
    )
    assert res.status_code == 201, res.text
    body = res.json()
    return {"Authorization": f"Bearer {body['access_token']}"}, body["user"]["id"]


def _user(client, admin: dict, role: str, email: str) -> tuple[dict[str, str], str]:
    created = client.post(
        "/api/security/users",
        headers=admin,
        json={"name": f"User {role}", "email": email, "password": PW, "role": role},
    )
    assert created.status_code == 201, created.text
    uid = created.json()["id"]
    tok = client.post("/api/auth/login", json={"email": email, "password": PW}).json()["access_token"]
    return {"Authorization": f"Bearer {tok}"}, uid


def _seed_f07_data(client, admin, admin_id: str, op1_id: str, op2_id: str):
    s1 = client.post(
        "/api/sites",
        headers=admin,
        json={"name": "Warehouse North", "code": "WH-N", "site_type": "WAREHOUSE", "timezone": "Africa/Nairobi"},
    ).json()
    a1 = client.post(
        "/api/site-areas",
        headers=admin,
        json={"site_id": s1["id"], "name": "Bay 1", "area_type": "WAREHOUSE_SECTION"},
    ).json()
    z1 = client.post(
        "/api/site-zones",
        headers=admin,
        json={"site_id": s1["id"], "area_id": a1["id"], "name": "Dock Entry", "zone_type": "ENTRANCE"},
    ).json()
    cam1 = client.post(
        "/api/camera-inventory",
        headers=admin,
        json={"site_id": s1["id"], "area_id": a1["id"], "zone_id": z1["id"], "code": "CAM-1", "name": "=Dock Cam 1"},
    ).json()
    reg_line = client.post(
        "/api/analytics/regions",
        headers=admin,
        json={
            "camera_inventory_id": cam1["id"],
            "name": "Dock Tripwire",
            "geometry_type": "LINE",
            "geometry": {"points": [[0.2, 0.5], [0.8, 0.5]]},
            "rule_config": {"enabled_rules": ["line_crossing"], "eligible_classes": ["car"]},
        },
    ).json()
    reg_poly = client.post(
        "/api/analytics/regions",
        headers=admin,
        json={
            "camera_inventory_id": cam1["id"],
            "name": "Dock Dwell Zone",
            "geometry_type": "POLYGON",
            "geometry": {"points": [[0.2, 0.2], [0.8, 0.2], [0.8, 0.8], [0.2, 0.8]]},
            "rule_config": {"enabled_rules": ["dwell", "entry"], "eligible_classes": ["person"]},
        },
    ).json()

    base = datetime(2026, 12, 14, 10, 0, 0, tzinfo=timezone.utc)
    with client.app.state.security_log_session_factory() as db:
        snap = ModelSnapshot(
            snapshot_hash="f07-snap-1",
            model_name="YOLO26n",
            model_role="general",
            model_format="pt",
            class_map={"0": "person", "2": "car"},
            confidence_threshold=0.35,
            iou_threshold=0.45,
            input_size=640,
        )
        ms = MediaSource(
            source_type="LIVE_CAMERA",
            source_fingerprint="f07-ms-1",
            display_name="Dock Cam Live",
            storage_domain="live_camera",
            original_key="camera:f07-1",
            site_id=s1["id"],
            area_id=a1["id"],
            site_zone_id=z1["id"],
            camera_inventory_id=cam1["id"],
        )
        db.add_all([snap, ms])
        db.flush()

        job_op1 = VideoAnalysisJob(
            id="f07-job-op1",
            user_id=op1_id,
            state="COMPLETED",
            source_filename="op1_clip.mp4",
            video_path="/tmp/op1_clip.mp4",
            model_name="YOLO26n",
            model_path="models/weights/yolo26n.pt",
            source_id=ms.id,
            site_id=s1["id"],
            camera_inventory_id=cam1["id"],
        )
        job_op2 = VideoAnalysisJob(
            id="f07-job-op2",
            user_id=op2_id,
            state="COMPLETED",
            source_filename="op2_private.mp4",
            video_path="/tmp/op2_private.mp4",
            model_name="YOLO26n",
            model_path="models/weights/yolo26n.pt",
            source_id=ms.id,
            site_id=s1["id"],
            camera_inventory_id=cam1["id"],
        )
        db.add_all([job_op1, job_op2])
        db.flush()

        # 5 frame-level detections + 2 session-scoped tracks (1 valid duration 10s, 1 missing timestamp)
        for i in range(5):
            db.add(
                Detection(
                    idempotency_key=f"f07-det-{i}",
                    source_id=ms.id,
                    job_id=job_op1.id if i < 3 else job_op2.id,
                    site_id=s1["id"],
                    area_id=a1["id"],
                    site_zone_id=z1["id"],
                    camera_inventory_id=cam1["id"],
                    model_snapshot_id=snap.id,
                    model_role="general",
                    class_id=0 if i < 3 else 2,
                    class_name="person" if i < 3 else "car",
                    confidence=0.9,
                    bbox_x1=0.2,
                    bbox_y1=0.2,
                    bbox_x2=0.4,
                    bbox_y2=0.5,
                    frame_width=1280,
                    frame_height=720,
                    observed_at=base - timedelta(hours=2),
                )
            )

        db.add(
            ObjectTrack(
                source_id=ms.id,
                job_id=job_op1.id,
                track_scope="f07:op1",
                tracker_track_id="t1",
                tracker_type="centroid",
                site_id=s1["id"],
                camera_inventory_id=cam1["id"],
                model_snapshot_id=snap.id,
                model_role="general",
                class_id=0,
                class_name="person",
                first_timestamp_s=5.0,
                last_timestamp_s=15.0,
                first_observed_at=base - timedelta(hours=2),
                last_observed_at=base - timedelta(hours=2),
                observation_count=12,
            )
        )
        db.add(
            ObjectTrack(
                source_id=ms.id,
                job_id=job_op2.id,
                track_scope="f07:op2",
                tracker_track_id="t2",
                tracker_type="centroid",
                site_id=s1["id"],
                camera_inventory_id=cam1["id"],
                model_snapshot_id=snap.id,
                model_role="general",
                class_id=2,
                class_name="car",
                first_timestamp_s=None,
                last_timestamp_s=None,
                first_observed_at=base - timedelta(hours=2),
                last_observed_at=base - timedelta(hours=2),
                observation_count=8,
            )
        )

        # Events:
        # 1. Line crossing A_TO_B (HUMAN_VERIFIED, reviewed 120s after occurrence by admin)
        ev1 = Event(
            title="Line crossing A->B",
            explanation="Car crossed Dock Tripwire",
            event_type="line_crossing",
            origin="rule_engine",
            provenance_status="HUMAN_VERIFIED",
            effective_review_status="CONFIRMED",
            status="confirmed",
            severity="medium",
            object_class="car",
            site_id=s1["id"],
            area_id=a1["id"],
            site_zone_id=z1["id"],
            camera_inventory_id=cam1["id"],
            analytics_region_id=reg_line["id"],
            source_id=ms.id,
            job_id=job_op1.id,
            occurred_at=base - timedelta(hours=3),
            timestamp_quality="EXACT_PTS",
            metadata_json={
                "region_id": reg_line["id"],
                "region_name": reg_line["name"],
                "region_config_version": 1,
                "crossing_direction": "A_TO_B",
            },
        )
        # 2. Dwell event valid timestamp (18.5s dwell, MODEL_PROPOSED, UNREVIEWED)
        ev2 = Event(
            title="Dwell valid",
            explanation="Person dwelled 18.5s",
            event_type="dwell_threshold",
            origin="rule_engine",
            provenance_status="MODEL_PROPOSED",
            effective_review_status="UNREVIEWED",
            status="new",
            severity="high",
            object_class="person",
            site_id=s1["id"],
            area_id=a1["id"],
            site_zone_id=z1["id"],
            camera_inventory_id=cam1["id"],
            analytics_region_id=reg_poly["id"],
            source_id=ms.id,
            occurred_at=base - timedelta(hours=1),
            timestamp_quality="EXACT_PTS",
            metadata_json={
                "region_id": reg_poly["id"],
                "region_name": reg_poly["name"],
                "region_config_version": 1,
                "measured_value": 18.5,
                "timestamp_uncertain": False,
            },
        )
        # 3. Dwell event with UNKNOWN timestamp (must be excluded from dwell mean!)
        ev3 = Event(
            title="Dwell uncertain",
            explanation="Uncertain timestamp dwell",
            event_type="dwell_threshold",
            origin="rule_engine",
            provenance_status="UNCERTAIN",
            effective_review_status="UNREVIEWED",
            status="new",
            severity="low",
            object_class="person",
            site_id=s1["id"],
            camera_inventory_id=cam1["id"],
            analytics_region_id=reg_poly["id"],
            occurred_at=base - timedelta(minutes=45),
            timestamp_quality="UNKNOWN",
            metadata_json={
                "region_id": reg_poly["id"],
                "region_name": reg_poly["name"],
                "region_config_version": 1,
                "measured_value": 999.0,
                "timestamp_uncertain": True,
            },
        )
        # 4. Private op2 event (HUMAN_REJECTED, must be invisible to op1!)
        ev4_priv = Event(
            title="Private op2 smoke false alarm",
            explanation="Private op2 job event",
            event_type="smoke_temporal",
            origin="model_proposed",
            provenance_status="HUMAN_REJECTED",
            effective_review_status="REJECTED",
            status="rejected",
            severity="critical",
            object_class="smoke",
            site_id=s1["id"],
            camera_inventory_id=cam1["id"],
            source_id=ms.id,
            job_id=job_op2.id,
            occurred_at=base - timedelta(minutes=30),
            timestamp_quality="EXACT_PTS",
        )
        db.add_all([ev1, ev2, ev3, ev4_priv])
        db.flush()

        # Attach evidence asset to ev1
        db.add(
            EvidenceAsset(
                asset_type="SNAPSHOT",
                mime_type="image/jpeg",
                display_name="dock_ev1.jpg",
                storage_domain="storage",
                storage_key="snapshots/dock_ev1.jpg",
                event_id=ev1.id,
                job_id=job_op1.id,
            )
        )
        # Append-only ReviewRecord on ev1 exactly 120s after occurred_at
        db.add(
            ReviewRecord(
                target_type="EVENT",
                target_id=ev1.id,
                event_id=ev1.id,
                reviewer_id=admin_id,
                action="CONFIRM",
                created_at=(base - timedelta(hours=3)) + timedelta(seconds=120),
            )
        )
        db.commit()

    return {"s1": s1, "cam1": cam1, "reg_line": reg_line, "reg_poly": reg_poly, "base": base}


def test_f07_timezone_and_dst_period_resolution():
    # America/New_York spring-forward day (2026-03-08 has 23 hours!)
    req_dst = ReportScopeRequest(
        preset=ReportPeriodPreset.DAILY,
        anchor_date=date(2026, 3, 8),
        timezone_name="America/New_York",
    )
    w_dst = resolve_period_window(req_dst)
    assert w_dst.span_hours == 23.0
    assert w_dst.granularity.value == "hour"

    # Weekly ISO Monday..Sunday
    req_wk = ReportScopeRequest(
        preset=ReportPeriodPreset.WEEKLY,
        anchor_date=date(2026, 12, 14),  # Monday
        timezone_name="Africa/Nairobi",
    )
    w_wk = resolve_period_window(req_wk)
    assert w_wk.from_local.startswith("2026-12-14T00:00:00+03:00")
    assert w_wk.to_local.startswith("2026-12-20T23:59:59")

    # Monthly
    req_mo = ReportScopeRequest(
        preset=ReportPeriodPreset.MONTHLY,
        anchor_date=date(2026, 2, 10),
        timezone_name="UTC",
    )
    w_mo = resolve_period_window(req_mo)
    assert w_mo.from_local.startswith("2026-02-01")
    assert w_mo.to_local.startswith("2026-02-28")


def test_f07_metrics_authorization_consistency_f05_and_csv_export(client):
    admin, admin_id = _admin(client)
    op1, op1_id = _user(client, admin, "operator", "f07-op1@example.com")
    op2, op2_id = _user(client, admin, "operator", "f07-op2@example.com")
    w = _seed_f07_data(client, admin, admin_id, op1_id, op2_id)
    ref_iso = w["base"].isoformat()

    # Meta exposes metric dictionary & explicit unavailable metrics
    meta = client.get("/api/reports/meta", headers=op1)
    assert meta.status_code == 200
    assert any(u["id"] == "historical_camera_uptime_percent" for u in meta.json()["unavailable_metrics"])

    # Admin sees all 4 events, 5 detections, 2 tracks (20 obs), AND reviewer_workload
    dash_admin = client.post(
        "/api/reports/dashboard",
        headers=admin,
        json={"preset": "today", "timezone_name": "UTC", "reference_time": ref_iso, "site_id": w["s1"]["id"]},
    )
    assert dash_admin.status_code == 200, dash_admin.text
    da = dash_admin.json()
    assert da["overview"]["events_total"] == 4
    assert da["overview"]["human_verified_events"] == 1
    assert da["overview"]["human_rejected_events"] == 1
    assert da["overview"]["model_proposed_events"] == 1
    assert da["overview"]["uncertain_events"] == 1
    assert da["overview"]["unreviewed_backlog"] == 2
    assert da["overview"]["detections_total"] == 5
    assert da["overview"]["tracks_total"] == 2
    assert da["overview"]["track_observations_total"] == 20
    assert da["object_track_analytics"]["track_duration_stats"]["valid_track_count"] == 1
    assert da["object_track_analytics"]["track_duration_stats"]["excluded_missing_timestamp_count"] == 1
    assert da["object_track_analytics"]["track_duration_stats"]["median_seconds"] == 10.0

    # F05 spatial analytics: line crossing A_TO_B=1, dwell excludes 999s UNKNOWN timestamp event!
    f05 = da["f05_spatial_analytics"]
    assert f05["total_events"] == 3
    assert f05["line_crossings_by_direction"]["A_TO_B"] == 1
    assert f05["dwell_summary"]["valid_event_count"] == 1
    assert f05["dwell_summary"]["excluded_uncertain_timestamp_count"] == 1
    assert f05["dwell_summary"]["mean_seconds"] == 18.5
    assert f05["historical_occupancy_status"] == "not_currently_measurable"

    # Review turnaround = 120s; reviewer_workload visible ONLY to admin
    assert da["review_workload"]["turnaround"]["sample_count"] == 1
    assert da["review_workload"]["turnaround"]["median_seconds"] == 120.0
    assert da["review_workload"]["reviewer_workload_restricted"] is False
    assert da["review_workload"]["reviewer_workload"][0]["review_count"] == 1
    assert da["coverage_snapshot"]["historical_uptime_status"] == "not_currently_measurable"

    # Operator op1 isolation: sees ONLY 3 events, 3 detections, 1 track, AND reviewer_workload is withheld!
    dash_op1 = client.post(
        "/api/reports/dashboard",
        headers=op1,
        json={"preset": "today", "timezone_name": "UTC", "reference_time": ref_iso, "site_id": w["s1"]["id"]},
    ).json()
    assert dash_op1["overview"]["events_total"] == 3
    assert dash_op1["overview"]["human_rejected_events"] == 0
    assert dash_op1["overview"]["detections_total"] == 3
    assert dash_op1["overview"]["tracks_total"] == 1
    assert dash_op1["review_workload"]["reviewer_workload"] is None
    assert dash_op1["review_workload"]["reviewer_workload_restricted"] is True

    # Exact consistency: F06 Event Search total == F07 Dashboard total == F07 Report total!
    f06_res = client.post(
        "/api/search/events",
        headers=op1,
        json={
            "filters": {
                "site_id": w["s1"]["id"],
                "from_time": dash_op1["period"]["from_utc"],
                "to_time": dash_op1["period"]["to_utc"],
                "timezone_name": "UTC",
            }
        },
    ).json()
    assert f06_res["total"] == dash_op1["overview"]["events_total"] == 3

    rep_op1 = client.post(
        "/api/reports/generate",
        headers=op1,
        json={"preset": "daily", "timezone_name": "UTC", "reference_time": ref_iso, "site_id": w["s1"]["id"]},
    )
    assert rep_op1.status_code == 200
    assert rep_op1.json()["overview"]["events_total"] == 3
    assert rep_op1.json()["summary_mode"] == "deterministic_measured_only"

    # CSV export enforces ownership, matches overview count, and escapes '=Dock Cam 1' formula injection!
    csv_res = client.post(
        "/api/reports/export.csv",
        headers=op1,
        json={"preset": "daily", "timezone_name": "UTC", "reference_time": ref_iso, "site_id": w["s1"]["id"], "title": "=MALICIOUS_TITLE"},
    )
    assert csv_res.status_code == 200
    assert "text/csv" in csv_res.headers["content-type"]
    assert "'=MALICIOUS_TITLE" in csv_res.text
    assert "'=Dock Cam 1 (CAM-1)" in csv_res.text
    assert "overview,events_total,events_total,3,events" in csv_res.text
    assert "not_currently_measurable" in csv_res.text

    # Reversed / excessive custom range returns 422
    assert (
        client.post(
            "/api/reports/dashboard",
            headers=op1,
            json={"preset": "custom", "from_time": "2026-12-14T10:00:00Z", "to_time": "2026-12-10T10:00:00Z"},
        ).status_code
        == 422
    )


def test_f07_bounded_sql_query_budget(client):
    admin, admin_id = _admin(client)
    op1, op1_id = _user(client, admin, "operator", "f07-q-op1@example.com")
    op2, op2_id = _user(client, admin, "operator", "f07-q-op2@example.com")
    w = _seed_f07_data(client, admin, admin_id, op1_id, op2_id)

    with client.app.state.security_log_session_factory() as db:
        engine = db.get_bind()
        qlog: list[str] = []
        fn = lambda conn, cur, st, params, ctx, ex: qlog.append(st)
        sa_event.listen(engine, "before_cursor_execute", fn)
        try:
            t0 = time.perf_counter()
            res = client.post(
                "/api/reports/dashboard",
                headers=admin,
                json={"preset": "last_7_days", "timezone_name": "UTC", "reference_time": w["base"].isoformat()},
            )
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            assert res.status_code == 200
            q_count = len(qlog)
        finally:
            sa_event.remove(engine, "before_cursor_execute", fn)
        # Bounded constant aggregate SQL budget (including F09 health & F10 case summaries + auth/audit)
        assert q_count <= 40, f"Expected constant bounded aggregate SQL queries, got {q_count}"
        assert elapsed_ms < 2000.0
