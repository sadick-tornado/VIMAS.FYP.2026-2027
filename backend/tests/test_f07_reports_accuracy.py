"""VIMAS-AUD-FNC-009 — F07 Operational Analytics & Reporting accuracy & hardening tests.

Verifies:
1. Unbiased time-weighted F09 probe_success_rate under heartbeat compaction (1800s vs 120s).
2. Exact detection & track totals across >30 classes (zero .limit(30) truncation) + top-30 & overflow bucket matching F08.
3. Dynamic F09 stale_threshold_seconds from policy, archived device exclusion, unprobed active devices as UNKNOWN,
   legacy Camera inclusion in events_by_camera, job-level evidence parity, and backlog reviews counted via ReviewRecord.created_at.
4. F10 historical as_of backlog isolation & preserved reopened historical resolutions via CaseActivity.
5. DST fall-back 25-hour distinct chronological buckets (both negative-offset America/New_York and positive-offset Europe/Berlin)
   plus naive reference_time interpreted in request timezone (never host OS timezone).
6. Honest CSV/JSON-only meta (no misleading reportlab install claim), complete CSV sections (site/area/zone/F05/F09/F10/reviews),
   and strict MAX_CSV_EXPORT_ROWS enforcement with explicit truncation row + X-VIMAS-Export-Truncated header.
"""

from __future__ import annotations

import csv
from datetime import date, datetime, timedelta, timezone
import io

from app.database.models import (
    Camera,
    CameraInventory,
    CaseActivity,
    Detection,
    DeviceHealthIncident,
    DeviceHealthObservation,
    DeviceHealthState,
    Event,
    EvidenceAsset,
    IncidentCase,
    MediaSource,
    ModelSnapshot,
    ObjectTrack,
    ReviewRecord,
    User,
    VideoAnalysisJob,
)
from app.services.reports.schemas import (
    ReportGenerateRequest,
    ReportPeriodPreset,
    ReportScopeRequest,
    resolve_period_window,
)
from app.services.reports.service import (
    _compute_time_weighted_f09_success_rate,
    export_report_csv,
)

PW = "correct-horse-battery"


def _admin(client) -> tuple[dict[str, str], str]:
    res = client.post(
        "/api/auth/register",
        json={"name": "F07 Acc Admin", "email": "f07-acc-admin@example.com", "password": PW},
    )
    assert res.status_code == 201, res.text
    body = res.json()
    return {"Authorization": f"Bearer {body['access_token']}"}, body["user"]["id"]


def test_f07_f09_time_weighted_probe_success_rate_under_compaction(client):
    admin, _ = _admin(client)
    site = client.post(
        "/api/sites",
        headers=admin,
        json={"name": "Compaction Site", "code": "CMP-1", "site_type": "OFFICE"},
    ).json()
    cam = client.post(
        "/api/camera-inventory",
        headers=admin,
        json={"site_id": site["id"], "code": "CMP-CAM-1", "name": "Gate Cam"},
    ).json()

    # Scenario A: 24h window with 48 compacted healthy heartbeats (every 1800s) + 1 brief 120s failure
    # True uptime = (86400 - 120) / 86400 = 0.998611...
    win_start = datetime(2026, 12, 10, 0, 0, 0, tzinfo=timezone.utc)
    win_end = datetime(2026, 12, 11, 0, 0, 0, tzinfo=timezone.utc)
    obs_rows: list[DeviceHealthObservation] = []

    with client.app.state.security_log_session_factory() as db:
        for h_idx in range(48):
            ts = win_start + timedelta(seconds=h_idx * 1800)
            if h_idx == 24:
                # 12:00:00 failure lasting 120s, recovered at 12:02:00
                obs_rows.append(
                    DeviceHealthObservation(
                        device_type="CAMERA",
                        device_id=cam["id"],
                        site_id=site["id"],
                        camera_inventory_id=cam["id"],
                        check_type="RTSP",
                        health_status="OFFLINE",
                        checked_at=ts,
                    )
                )
                obs_rows.append(
                    DeviceHealthObservation(
                        device_type="CAMERA",
                        device_id=cam["id"],
                        site_id=site["id"],
                        camera_inventory_id=cam["id"],
                        check_type="RTSP",
                        health_status="HEALTHY",
                        checked_at=ts + timedelta(seconds=120),
                    )
                )
            else:
                obs_rows.append(
                    DeviceHealthObservation(
                        device_type="CAMERA",
                        device_id=cam["id"],
                        site_id=site["id"],
                        camera_inventory_id=cam["id"],
                        check_type="RTSP",
                        health_status="HEALTHY",
                        checked_at=ts,
                    )
                )
        db.add_all(obs_rows)
        db.commit()

    dash = client.post(
        "/api/reports/dashboard",
        headers=admin,
        json={
            "preset": "custom",
            "from_time": win_start.isoformat(),
            "to_time": win_end.isoformat(),
            "timezone_name": "UTC",
            "site_id": site["id"],
        },
    )
    assert dash.status_code == 200, dash.text
    hm = dash.json()["health_monitoring_summary"]
    assert hm["probe_success_rate_methodology"] == "time_weighted_state_intervals"
    assert hm["probe_checks_in_period"] == 49
    # True uptime is 86280 / 86400 = 0.9986; must be within ±0.005 (0.5%)
    assert abs(hm["probe_success_rate"] - (86280.0 / 86400.0)) <= 0.005
    assert hm["monitored_seconds_total"] >= 86000.0

    # Scenario B: Audit exact distortion case — 50 min healthy (2 heartbeats @ 0m, 30m) + 10 min offline (5 probes @ 50..58m)
    # Old naive count gave 2/7 = 0.2857; unbiased time-weighted must equal 50/60 = 0.8333!
    t0 = datetime(2026, 12, 12, 10, 0, 0, tzinfo=timezone.utc)
    t_end = t0 + timedelta(minutes=60)
    obs_b = [
        ("CAMERA", "c1", "HEALTHY", t0),
        ("CAMERA", "c1", "HEALTHY", t0 + timedelta(minutes=30)),
        ("CAMERA", "c1", "OFFLINE", t0 + timedelta(minutes=50)),
        ("CAMERA", "c1", "OFFLINE", t0 + timedelta(minutes=52)),
        ("CAMERA", "c1", "OFFLINE", t0 + timedelta(minutes=54)),
        ("CAMERA", "c1", "OFFLINE", t0 + timedelta(minutes=56)),
        ("CAMERA", "c1", "OFFLINE", t0 + timedelta(minutes=58)),
    ]
    rate_b, healthy_b, mon_b = _compute_time_weighted_f09_success_rate(
        obs_b,
        window_end_utc=t_end,
        now_utc=t_end + timedelta(minutes=5),
        lightweight_interval_s=120.0,
        heartbeat_interval_s=1800.0,
        stale_threshold_s=360.0,
    )
    assert rate_b is not None
    assert abs(rate_b - (50.0 / 60.0)) <= 0.005
    assert healthy_b == 3000.0
    assert mon_b == 3600.0

    # Scenario C: 10h monitoring gap after a single healthy probe must NOT extrapolate 10h of uptime
    obs_gap = [("CAMERA", "c1", "HEALTHY", t0)]
    _, healthy_gap, mon_gap = _compute_time_weighted_f09_success_rate(
        obs_gap,
        window_end_utc=t0 + timedelta(hours=10),
        now_utc=t0 + timedelta(hours=10),
        lightweight_interval_s=120.0,
        heartbeat_interval_s=1800.0,
        stale_threshold_s=360.0,
    )
    assert healthy_gap == 1800.0
    assert mon_gap == 1800.0


def test_f07_class_totals_match_all_40_classes_without_limit30_truncation(client):
    admin, _ = _admin(client)
    site = client.post(
        "/api/sites",
        headers=admin,
        json={"name": "Class Totals Site", "code": "CLS-1", "site_type": "WAREHOUSE"},
    ).json()
    cam = client.post(
        "/api/camera-inventory",
        headers=admin,
        json={"site_id": site["id"], "code": "CLS-CAM", "name": "Wide Cam"},
    ).json()

    base = datetime(2026, 12, 14, 12, 0, 0, tzinfo=timezone.utc)
    expected_det_total = 0
    expected_obs_total = 0

    with client.app.state.security_log_session_factory() as db:
        snap = ModelSnapshot(
            snapshot_hash="f07-40cls-snap",
            model_name="YOLO26n",
            model_role="general",
            model_format="pt",
            class_map={str(i): f"cls_{i:02d}" for i in range(40)},
            confidence_threshold=0.35,
            iou_threshold=0.45,
            input_size=640,
        )
        ms = MediaSource(
            source_type="LIVE_CAMERA",
            source_fingerprint="f07-40cls-ms",
            display_name="Wide Cam Live",
            storage_domain="live_camera",
            original_key="camera:40cls",
            site_id=site["id"],
            camera_inventory_id=cam["id"],
        )
        db.add_all([snap, ms])
        db.flush()

        for i in range(40):
            cls_name = f"cls_{i:02d}"
            cnt = i + 1  # 1..40 -> sum = 820
            expected_det_total += cnt
            expected_obs_total += cnt
            for j in range(cnt):
                db.add(
                    Detection(
                        idempotency_key=f"f07-40cls-det-{i}-{j}",
                        source_id=ms.id,
                        site_id=site["id"],
                        camera_inventory_id=cam["id"],
                        model_snapshot_id=snap.id,
                        model_role="general",
                        class_id=i,
                        class_name=cls_name,
                        confidence=0.85,
                        bbox_x1=0.1,
                        bbox_y1=0.1,
                        bbox_x2=0.3,
                        bbox_y2=0.3,
                        frame_width=1280,
                        frame_height=720,
                        observed_at=base - timedelta(minutes=30),
                    )
                )
            db.add(
                ObjectTrack(
                    source_id=ms.id,
                    track_scope=f"40cls:{i}",
                    tracker_track_id=f"t{i}",
                    tracker_type="centroid",
                    site_id=site["id"],
                    camera_inventory_id=cam["id"],
                    model_snapshot_id=snap.id,
                    model_role="general",
                    class_id=i,
                    class_name=cls_name,
                    first_timestamp_s=1.0,
                    last_timestamp_s=1.0 + float(i),
                    first_observed_at=base - timedelta(minutes=30),
                    last_observed_at=base - timedelta(minutes=29),
                    observation_count=cnt,
                )
            )
        db.commit()

    dash = client.post(
        "/api/reports/dashboard",
        headers=admin,
        json={"preset": "today", "timezone_name": "UTC", "reference_time": base.isoformat(), "site_id": site["id"]},
    ).json()

    # Exact totals across ALL 40 classes (NOT silently truncated by .limit(30)!)
    assert dash["overview"]["detections_total"] == expected_det_total == 820
    assert dash["overview"]["tracks_total"] == 40
    assert dash["overview"]["track_observations_total"] == expected_obs_total == 820

    ota = dash["object_track_analytics"]
    assert len(ota["detections_by_class"]) == 30
    assert ota["total_distinct_detection_classes"] == 40
    assert ota["detections_other_classes_count"] == 10
    assert sum(d["count"] for d in ota["detections_by_class"]) + ota["detections_other_classes_total"] == 820

    assert len(ota["tracks_by_class"]) == 30
    assert ota["total_distinct_track_classes"] == 40
    assert ota["tracks_other_classes_count"] == 10
    assert sum(t["tracks"] for t in ota["tracks_by_class"]) + ota["tracks_other_classes_total"] == 40
    assert sum(t["observations"] for t in ota["tracks_by_class"]) + ota["tracks_other_observations_total"] == 820

    # Cross-check F07 tracks_total == F08 Track Search total!
    f08 = client.post(
        "/api/tracks/search",
        headers=admin,
        json={"site_id": site["id"], "limit": 100},
    ).json()
    assert f08["total"] == dash["overview"]["tracks_total"] == 40

    # CSV export includes overflow __other_classes__ rows
    csv_res = client.post(
        "/api/reports/export.csv",
        headers=admin,
        json={"preset": "today", "timezone_name": "UTC", "reference_time": base.isoformat(), "site_id": site["id"]},
    )
    assert csv_res.status_code == 200
    assert "detections_by_class,__other_classes__,other_classes," in csv_res.text
    assert "tracks_by_class,__other_classes__,other_classes,10,tracks" in csv_res.text


def test_f07_dynamic_stale_policy_archived_unprobed_legacy_camera_and_backlog_reviews(client):
    admin, admin_id = _admin(client)
    site = client.post(
        "/api/sites",
        headers=admin,
        json={"name": "Policy Site", "code": "POL-1", "site_type": "SCHOOL"},
    ).json()
    cam_ok = client.post(
        "/api/camera-inventory",
        headers=admin,
        json={"site_id": site["id"], "code": "POL-OK", "name": "Active Healthy Cam"},
    ).json()
    cam_unprobed = client.post(
        "/api/camera-inventory",
        headers=admin,
        json={"site_id": site["id"], "code": "POL-UNP", "name": "Unprobed Active Cam"},
    ).json()
    cam_arch = client.post(
        "/api/camera-inventory",
        headers=admin,
        json={"site_id": site["id"], "code": "POL-ARC", "name": "Archived Cam"},
    ).json()

    # Configure F09 policy stale_threshold_seconds = 900 (higher than legacy hardcoded 360s!)
    pol = client.put(
        "/api/health-monitoring/policy",
        headers=admin,
        json={"stale_threshold_seconds": 900},
    )
    assert pol.status_code == 200, pol.text
    assert pol.json()["stale_threshold_seconds"] == 900

    now = datetime.now(timezone.utc)
    with client.app.state.security_log_session_factory() as db:
        # Archive cam_arch in DB
        arch_obj = db.get(CameraInventory, cam_arch["id"])
        assert arch_obj is not None
        arch_obj.status = "ARCHIVED"
        arch_obj.archived_at = now

        # cam_ok checked 500s ago -> exceeds hardcoded 360s, MUST remain HEALTHY under policy 900s!
        db.add(
            DeviceHealthState(
                device_type="CAMERA",
                device_id=cam_ok["id"],
                site_id=site["id"],
                camera_inventory_id=cam_ok["id"],
                health_status="HEALTHY",
                checked_at=now - timedelta(seconds=500),
            )
        )
        # cam_arch has a stale/offline health row -> MUST be excluded because camera is ARCHIVED!
        db.add(
            DeviceHealthState(
                device_type="CAMERA",
                device_id=cam_arch["id"],
                site_id=site["id"],
                camera_inventory_id=cam_arch["id"],
                health_status="OFFLINE",
                checked_at=now - timedelta(seconds=10),
            )
        )

        # Legacy Camera (not in CameraInventory) emitting an event today
        legacy_cam = Camera(
            name="Legacy Entrance RTSP",
            source_type="rtsp",
            source_uri="rtsp://192.0.2.10/stream",
            enabled=True,
        )
        db.add(legacy_cam)
        db.flush()

        # Job-level evidence asset (event_id=None) linked via job_id
        job = VideoAnalysisJob(
            id="f07-acc-job-ev",
            user_id=admin_id,
            state="COMPLETED",
            source_filename="clip.mp4",
            video_path="/tmp/clip.mp4",
            model_name="YOLO26n",
            model_path="models/weights/yolo26n.pt",
            site_id=site["id"],
        )
        db.add(job)
        db.flush()

        ev_today = Event(
            title="Legacy cam event today",
            explanation="From legacy Camera row",
            event_type="rule_alert",
            origin="rule_engine",
            provenance_status="MODEL_PROPOSED",
            effective_review_status="UNREVIEWED",
            status="new",
            severity="medium",
            site_id=site["id"],
            camera_id=legacy_cam.id,
            camera_inventory_id=None,
            job_id=job.id,
            occurred_at=now - timedelta(minutes=10),
        )
        # Backlog event from 10 days ago, reviewed TODAY!
        ev_old = Event(
            title="Old backlog event",
            explanation="Occurred 10 days ago",
            event_type="rule_alert",
            origin="model_proposed",
            provenance_status="HUMAN_VERIFIED",
            effective_review_status="CONFIRMED",
            status="confirmed",
            severity="high",
            site_id=site["id"],
            camera_inventory_id=cam_ok["id"],
            occurred_at=now - timedelta(days=10),
        )
        db.add_all([ev_today, ev_old])
        db.flush()

        db.add(
            EvidenceAsset(
                asset_type="ANNOTATED_VIDEO",
                mime_type="video/mp4",
                display_name="annotated_job.mp4",
                storage_domain="storage",
                storage_key="jobs/annotated_job.mp4",
                event_id=None,
                job_id=job.id,
            )
        )
        db.add(
            ReviewRecord(
                target_type="EVENT",
                target_id=ev_old.id,
                event_id=ev_old.id,
                reviewer_id=admin_id,
                action="CONFIRM",
                created_at=now - timedelta(minutes=5),
            )
        )
        db.commit()

    dash = client.post(
        "/api/reports/dashboard",
        headers=admin,
        json={"preset": "today", "timezone_name": "UTC", "reference_time": now.isoformat(), "site_id": site["id"]},
    ).json()

    hm = dash["health_monitoring_summary"]
    assert hm["stale_threshold_seconds_policy"] == 900
    assert hm["active_devices_in_scope"] == 2  # cam_ok + cam_unprobed (cam_arch excluded!)
    assert hm["devices_with_health_state"] == 1  # only active cam_ok
    assert hm["unprobed_active_devices_count"] == 1  # cam_unprobed
    assert hm["stale_devices_count"] == 0  # 500s < 900s policy!
    assert hm["current_state_counts"]["HEALTHY"] == 1
    assert hm["current_state_counts"]["OFFLINE"] == 0  # archived offline cam excluded!
    assert hm["current_state_counts"]["UNKNOWN"] == 1  # unprobed active cam counted as UNKNOWN!

    # Legacy camera appears in breakdowns.by_camera with its Camera.name label!
    cams_b = dash["breakdowns"]["by_camera"]
    assert len(cams_b) == 1
    assert cams_b[0]["label"] == "Legacy Entrance RTSP"
    assert cams_b[0]["count"] == 1

    # Job-level EvidenceAsset counts toward events_with_evidence!
    assert dash["overview"]["events_total"] == 1
    assert dash["overview"]["events_with_evidence"] == 1
    assert dash["evidence_summary"]["assets_by_type"].get("ANNOTATED_VIDEO") == 1

    # Backlog review performed TODAY on the 10-day-old event MUST be counted in reviews_total_in_period!
    assert dash["review_workload"]["reviews_total_in_period"] == 1
    assert dash["review_workload"]["reviews_by_action"].get("CONFIRM") == 1
    assert dash["review_workload"]["reviewer_workload"][0]["review_count"] == 1


def test_f07_f10_historical_backlog_isolation_and_preserved_reopened_resolutions(client):
    admin, admin_id = _admin(client)
    site = client.post(
        "/api/sites",
        headers=admin,
        json={"name": "Case History Site", "code": "CH-1", "site_type": "OFFICE"},
    ).json()

    day1 = datetime(2026, 11, 1, 10, 0, 0, tzinfo=timezone.utc)
    day2 = datetime(2026, 11, 2, 14, 0, 0, tzinfo=timezone.utc)
    day3_end = datetime(2026, 11, 3, 23, 59, 59, tzinfo=timezone.utc)
    day5 = datetime(2026, 11, 5, 9, 0, 0, tzinfo=timezone.utc)
    day6 = datetime(2026, 11, 6, 16, 0, 0, tzinfo=timezone.utc)

    with client.app.state.security_log_session_factory() as db:
        # Case 1: created Day 1, resolved Day 2, REOPENED Day 5 (resolved_at cleared to None!)
        c1 = IncidentCase(
            reference_code="CASE-HIST-001",
            title="Reopened historical case",
            status="OPEN",
            priority="HIGH",
            site_id=site["id"],
            created_by_id=admin_id,
            created_at=day1,
            acknowledged_at=day1 + timedelta(minutes=30),
            resolved_at=None,
            reopen_count=1,
            prior_resolutions_json=[{"resolved_at": day2.isoformat(), "resolution_category": "RESOLVED"}],
        )
        # Case 2: created Day 1, resolved Day 6 (was OPEN at end of Day 3!)
        c2 = IncidentCase(
            reference_code="CASE-HIST-002",
            title="Resolved later case",
            status="RESOLVED",
            priority="NORMAL",
            site_id=site["id"],
            created_by_id=admin_id,
            created_at=day1 + timedelta(hours=2),
            resolved_at=day6,
        )
        # Case 3: created Day 5, still OPEN (did NOT exist at end of Day 3!)
        c3 = IncidentCase(
            reference_code="CASE-HIST-003",
            title="Future case after historical window",
            status="OPEN",
            priority="CRITICAL",
            site_id=site["id"],
            created_by_id=admin_id,
            created_at=day5,
        )
        db.add_all([c1, c2, c3])
        db.flush()

        db.add_all([
            CaseActivity(case_id=c1.id, actor_id=admin_id, action="RESOLVE", created_at=day2),
            CaseActivity(case_id=c1.id, actor_id=admin_id, action="REOPEN", created_at=day5),
            CaseActivity(case_id=c2.id, actor_id=admin_id, action="RESOLVE", created_at=day6),
        ])
        db.commit()

    # Historical window Day 1..Day 3:
    hist = client.post(
        "/api/reports/dashboard",
        headers=admin,
        json={
            "preset": "custom",
            "from_time": datetime(2026, 11, 1, 0, 0, 0, tzinfo=timezone.utc).isoformat(),
            "to_time": day3_end.isoformat(),
            "timezone_name": "UTC",
            "site_id": site["id"],
        },
    ).json()["case_workflow_summary"]

    assert hist["backlog_is_historical"] is True
    assert hist["cases_created_in_period"] == 2
    # Case 1's Day 2 resolution is PRESERVED despite Day 5 reopen!
    assert hist["cases_resolved_in_period"] == 1
    assert hist["time_to_resolve_seconds"]["sample_count"] == 1
    assert hist["time_to_resolve_seconds"]["median"] == (day2 - day1).total_seconds()
    # Only Case 2 was open at end of Day 3 (Case 1 was resolved Day 2; Case 3 didn't exist yet!)
    assert hist["open_cases_total"] == 1
    assert "RESOLVED" not in hist["open_cases_by_status"]
    assert hist["open_cases_by_priority"] == {"NORMAL": 1}


def test_f07_dst_fallback_25_distinct_hours_and_naive_reference_time(client):
    admin, _ = _admin(client)
    site = client.post(
        "/api/sites",
        headers=admin,
        json={"name": "DST Site", "code": "DST-1", "site_type": "OFFICE"},
    ).json()

    # Naive reference_time MUST be interpreted in request timezone, never host OS timezone!
    w_nz = resolve_period_window(
        ReportScopeRequest(
            preset=ReportPeriodPreset.TODAY,
            timezone_name="Pacific/Auckland",
            reference_time=datetime(2026, 12, 14, 23, 30, 0),  # naive!
        )
    )
    assert w_nz.from_local.startswith("2026-12-14T00:00:00+13:00")
    assert w_nz.to_local.startswith("2026-12-14T23:59:59")

    with client.app.state.security_log_session_factory() as db:
        # America/New_York fall-back day 2026-11-01:
        # 01:15 EDT = 05:15 UTC; 01:45 EST = 06:45 UTC (TWO distinct 01:00 local hours!)
        db.add_all([
            Event(
                title="NY first 01:00 EDT",
                event_type="rule_alert",
                provenance_status="MODEL_PROPOSED",
                site_id=site["id"],
                occurred_at=datetime(2026, 11, 1, 5, 15, 0, tzinfo=timezone.utc),
            ),
            Event(
                title="NY second 01:00 EST",
                event_type="rule_alert",
                provenance_status="HUMAN_VERIFIED",
                site_id=site["id"],
                occurred_at=datetime(2026, 11, 1, 6, 45, 0, tzinfo=timezone.utc),
            ),
            # Europe/Berlin fall-back day 2026-10-25 (positive offset +0200 -> +0100!):
            # 02:15 CEST = 00:15 UTC; 02:45 CET = 01:45 UTC
            Event(
                title="Berlin first 02:00 CEST",
                event_type="rule_alert",
                provenance_status="MODEL_PROPOSED",
                site_id=site["id"],
                occurred_at=datetime(2026, 10, 25, 0, 15, 0, tzinfo=timezone.utc),
            ),
            Event(
                title="Berlin second 02:00 CET",
                event_type="rule_alert",
                provenance_status="HUMAN_VERIFIED",
                site_id=site["id"],
                occurred_at=datetime(2026, 10, 25, 1, 45, 0, tzinfo=timezone.utc),
            ),
        ])
        db.commit()

    # Check America/New_York fall-back (25 distinct buckets!)
    ny = client.post(
        "/api/reports/dashboard",
        headers=admin,
        json={
            "preset": "daily",
            "anchor_date": "2026-11-01",
            "timezone_name": "America/New_York",
            "site_id": site["id"],
        },
    ).json()
    assert ny["period"]["span_hours"] == 25.0
    assert ny["timeseries_truncated"] is False
    ny_ts = ny["events_timeseries"]
    assert len(ny_ts) == 25
    ny_labels = [b["bucket"] for b in ny_ts]
    assert "2026-11-01 01:00-0400" in ny_labels
    assert "2026-11-01 01:00-0500" in ny_labels
    assert ny_labels.index("2026-11-01 01:00-0400") < ny_labels.index("2026-11-01 01:00-0500")
    ny_by_lbl = {b["bucket"]: b for b in ny_ts}
    assert ny_by_lbl["2026-11-01 01:00-0400"]["total"] == 1
    assert ny_by_lbl["2026-11-01 01:00-0500"]["total"] == 1
    assert sum(b["total"] for b in ny_ts) == 2

    # Check Europe/Berlin positive-offset fall-back (25 distinct buckets in TRUE chronological order!)
    de = client.post(
        "/api/reports/dashboard",
        headers=admin,
        json={
            "preset": "daily",
            "anchor_date": "2026-10-25",
            "timezone_name": "Europe/Berlin",
            "site_id": site["id"],
        },
    ).json()
    assert de["period"]["span_hours"] == 25.0
    de_ts = de["events_timeseries"]
    assert len(de_ts) == 25
    de_labels = [b["bucket"] for b in de_ts]
    assert "2026-10-25 02:00+0200" in de_labels
    assert "2026-10-25 02:00+0100" in de_labels
    # Crucial: +0200 happened BEFORE +0100 chronologically (lexicographic sort would have inverted these!)
    assert de_labels.index("2026-10-25 02:00+0200") < de_labels.index("2026-10-25 02:00+0100")
    de_by_lbl = {b["bucket"]: b for b in de_ts}
    assert de_by_lbl["2026-10-25 02:00+0200"]["total"] == 1
    assert de_by_lbl["2026-10-25 02:00+0100"]["total"] == 1


def test_f07_honest_meta_csv_sections_and_row_cap_truncation(client, monkeypatch):
    admin, admin_id = _admin(client)
    site = client.post(
        "/api/sites",
        headers=admin,
        json={"name": "Export Site", "code": "EXP-1", "site_type": "OFFICE"},
    ).json()
    area = client.post(
        "/api/site-areas",
        headers=admin,
        json={"site_id": site["id"], "name": "Lobby", "area_type": "WAREHOUSE_SECTION"},
    ).json()
    zone = client.post(
        "/api/site-zones",
        headers=admin,
        json={"site_id": site["id"], "area_id": area["id"], "name": "Main Door", "zone_type": "ENTRANCE"},
    ).json()
    cam = client.post(
        "/api/camera-inventory",
        headers=admin,
        json={"site_id": site["id"], "area_id": area["id"], "zone_id": zone["id"], "code": "EXP-C1", "name": "Lobby Cam"},
    ).json()

    # 1. Meta honestly reports CSV/JSON only and removes misleading reportlab install claim
    meta = client.get("/api/reports/meta", headers=admin).json()
    assert meta["supported_export_formats"] == ["json", "csv"]
    assert meta["pdf_export_supported"] is False
    assert "reportlab" not in meta["pdf_export_note"].lower()
    assert "vimas-backend[reports]" not in meta["pdf_export_note"].lower()

    now = datetime.now(timezone.utc)
    with client.app.state.security_log_session_factory() as db:
        db.add(
            Event(
                title="Lobby entry",
                event_type="zone_entry",
                provenance_status="MODEL_PROPOSED",
                site_id=site["id"],
                area_id=area["id"],
                site_zone_id=zone["id"],
                camera_inventory_id=cam["id"],
                occurred_at=now - timedelta(minutes=5),
            )
        )
        db.add(
            IncidentCase(
                reference_code="CASE-EXP-001",
                title="Export test case",
                status="OPEN",
                priority="HIGH",
                site_id=site["id"],
                created_by_id=admin_id,
                created_at=now - timedelta(minutes=2),
            )
        )
        db.commit()

    # 2. Normal export includes site/area/zone, F05, review, F09, F10 sections & X-VIMAS-Export-Truncated: false
    res = client.post(
        "/api/reports/export.csv",
        headers=admin,
        json={"preset": "today", "timezone_name": "UTC", "reference_time": now.isoformat(), "site_id": site["id"]},
    )
    assert res.status_code == 200
    assert res.headers["x-vimas-export-truncated"] == "false"
    parsed_rows = list(csv.reader(io.StringIO(res.text)))
    sections = {r[0] for r in parsed_rows[1:]}
    for expected_sec in (
        "overview",
        "events_by_site",
        "events_by_area",
        "events_by_zone",
        "events_by_camera",
        "f05_by_rule_type",
        "f05_line_crossings",
        "f05_dwell_summary",
        "review_workload",
        "f09_health_monitoring",
        "f10_case_workflow",
        "unavailable_metric",
    ):
        assert expected_sec in sections, f"Missing CSV section: {expected_sec}"

    # 3. Strict MAX_CSV_EXPORT_ROWS cap enforcement + explicit truncation notice row & header
    with client.app.state.security_log_session_factory() as db:
        admin_user = db.get(User, admin_id)
        assert admin_user is not None
        csv_text, count, truncated = export_report_csv(
            db,
            req=ReportGenerateRequest(
                preset=ReportPeriodPreset.TODAY,
                timezone_name="UTC",
                reference_time=now,
                site_id=site["id"],
            ),
            user=admin_user,
            max_rows=12,
        )
        assert truncated is True
        assert count == 12
        capped_rows = list(csv.reader(io.StringIO(csv_text)))
        assert len(capped_rows) == 12
        assert capped_rows[-1][0:4] == ["metadata", "export_truncated", "truncated", "true"]

    # Also verify HTTP route emits X-VIMAS-Export-Truncated: true when capped
    import app.api.routes.reports as reports_route_mod

    orig_export = reports_route_mod.export_report_csv
    monkeypatch.setattr(
        reports_route_mod,
        "export_report_csv",
        lambda db, *, req, user: orig_export(db, req=req, user=user, max_rows=10),
    )
    res_cap = client.post(
        "/api/reports/export.csv",
        headers=admin,
        json={"preset": "today", "timezone_name": "UTC", "reference_time": now.isoformat(), "site_id": site["id"]},
    )
    assert res_cap.status_code == 200
    assert res_cap.headers["x-vimas-export-truncated"] == "true"
    assert res_cap.headers["x-vimas-export-rows"] == "10"
    assert "metadata,export_truncated,truncated,true,boolean," in res_cap.text
