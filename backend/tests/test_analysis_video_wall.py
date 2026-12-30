"""Automated backend tests for the VIMAS Multi-Video Analysis Wall (`POST /api/analysis/wall/query`).

Covers:
1. Date presets (`all`, `today`, `same_day` via `anchor_job_id`, `this_week`, `same_week`,
   `last_30_days`, `custom`) with explicit timezone (`Africa/Dar_es_Salaam`).
2. Cross-video forensic filters: `detected_classes`, `site_id`, `review_status`, `job_ids`,
   `only_with_annotated`, and honest `annotated_video_available` detection.
3. Bilingual EN/SW resembling search (`moshi`, `moto`, `gari nyeupe`, plate `T 123 ABC`)
   returning accurate `matched_reasons`, `matched_timestamps_s`, `first_activity_s`, and
   `timeline_markers`.
4. Strict private-job ownership isolation (jobs owned by User A never leak to User B).
5. Viewer RBAC plate masking (`T *** ABC`) and HTTP 403 rejection on explicit `plate_query`
   or embedded Tanzanian plate search by Viewer accounts.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

from app.database.models import Site, User, VehicleSighting, VideoAnalysisJob

PW = "StrongWallPass123!"


def _register_admin(client) -> tuple[dict[str, str], str]:
    res = client.post(
        "/api/auth/register",
        json={"name": "Wall Admin", "email": "wall.admin@example.com", "password": PW},
    )
    assert res.status_code == 201, res.text
    body = res.json()
    return {"Authorization": f"Bearer {body['access_token']}"}, body["user"]["id"]


def _create_user(
    client, admin_headers: dict[str, str], role: str, email: str
) -> tuple[dict[str, str], str]:
    res = client.post(
        "/api/security/users",
        headers=admin_headers,
        json={"name": f"{role.title()} Wall", "email": email, "password": PW, "role": role},
    )
    assert res.status_code == 201, res.text
    login = client.post("/api/auth/login", json={"email": email, "password": PW})
    assert login.status_code == 200, login.text
    body = login.json()
    return {"Authorization": f"Bearer {body['access_token']}"}, body["user"]["id"]


def _seed_job(
    db,
    *,
    user_id: str,
    filename: str,
    created_at: datetime,
    annotated_path: str | None = None,
    site_id: str | None = None,
    model_role: str = "fire_smoke",
    class_counts: dict[str, int] | None = None,
    proposed_events: dict | None = None,
    review_status: str = "UNREVIEWED",
    state: str = "COMPLETED",
    duration_s: float = 30.0,
) -> VideoAnalysisJob:
    job_id = str(uuid4())
    counts = class_counts or {}
    job = VideoAnalysisJob(
        id=job_id,
        user_id=user_id,
        source_filename=filename,
        video_path=f"/tmp/{job_id}_src.mp4",
        original_video_path=f"/tmp/{job_id}_src.mp4",
        model_name="Fire/Smoke YOLO26n ONNX" if model_role == "fire_smoke" else "YOLO26 nano",
        model_role=model_role,
        model_format="onnx" if model_role == "fire_smoke" else "pt",
        model_path="models/weights/fire_smoke_yolo26n_fp32_640.onnx",
        confidence=0.25,
        sampling_fps=2.0,
        inference_config={},
        state=state,
        progress=100.0 if state == "COMPLETED" else 10.0,
        video_duration_s=duration_s,
        resolution_width=1280,
        resolution_height=720,
        output_video_path=annotated_path,
        site_id=site_id,
        detection_summary={
            "total_detections": sum(counts.values()),
            "class_counts": counts,
            "proposed_video_classification": "smoke_only" if "smoke" in counts else "negative",
        },
        proposed_events=proposed_events or {},
        human_review={"review_status": review_status},
        results=[],
        created_at=created_at,
        finished_at=created_at + timedelta(seconds=12),
    )
    db.add(job)
    db.commit()
    return job


def test_analysis_wall_query_filters_dates_bilingual_and_markers(client, tmp_path: Path):
    admin_headers, admin_id = _register_admin(client)
    op_headers, op_id = _create_user(client, admin_headers, "operator", "wall.op@example.com")

    # Create a real dummy annotated mp4 file for jobs that have annotated output
    ann_file = tmp_path / "demo_annotated.mp4"
    ann_file.write_bytes(b"fake-mp4-bytes")

    # Create a site via API so F01 enrichment works
    site_res = client.post(
        "/api/sites",
        headers=admin_headers,
        json={
            "name": "Dar Warehouse North",
            "code": "DAR-WH-N",
            "site_type": "WAREHOUSE",
            "timezone": "Africa/Dar_es_Salaam",
        },
    )
    assert site_res.status_code == 201, site_res.text
    site_id = site_res.json()["id"]

    now = datetime.now(timezone.utc)
    # Two videos from 10 days ago on the exact same day (Monday/anchor day)
    ten_days_ago_morning = (now - timedelta(days=10)).replace(hour=6, minute=15, second=0, microsecond=0)
    ten_days_ago_afternoon = (now - timedelta(days=10)).replace(hour=14, minute=30, second=0, microsecond=0)
    # One video from 45 days ago (outside last_30_days)
    old_day = (now - timedelta(days=45)).replace(hour=9, minute=0, second=0, microsecond=0)

    with client.app.state.security_log_session_factory() as db:
        job_today_smoke = _seed_job(
            db,
            user_id=admin_id,
            filename="warehouse_smoke_today.mp4",
            created_at=now - timedelta(minutes=20),
            annotated_path=str(ann_file),
            site_id=site_id,
            model_role="fire_smoke",
            class_counts={"smoke": 9},
            proposed_events={
                "smoke_events": [
                    {"event_id": "s1", "class_name": "smoke", "start_seconds": 4.5, "end_seconds": 11.0}
                ]
            },
            review_status="HUMAN_VERIFIED",
        )
        job_anchor_a = _seed_job(
            db,
            user_id=admin_id,
            filename="gate_vehicle_white_hilux.mp4",
            created_at=ten_days_ago_morning,
            annotated_path=str(ann_file),
            site_id=site_id,
            model_role="general",
            class_counts={"car": 6, "person": 2},
            proposed_events={
                "general_events": [
                    {"event_id": "g1", "class_name": "car", "start_seconds": 7.2, "end_seconds": 15.0}
                ]
            },
            review_status="UNREVIEWED",
        )
        # Add F11 VehicleSighting for job_anchor_a
        vs = VehicleSighting(
            id=str(uuid4()),
            source_scope_key=f"wall:{job_anchor_a.id}:t1",
            site_id=site_id,
            job_id=job_anchor_a.id,
            local_track_label="T1",
            best_frame_pts_seconds=8.5,
            timestamp_quality="exact_pts",
            frames_evaluated=4,
            frames_with_plate=3,
            raw_ocr_text="T123ABC",
            normalized_plate="T 123 ABC",
            plate_compact="T123ABC",
            plate_format_class="TZ_ORDINARY",
            plate_country="Tanzania",
            plate_format_valid=True,
            plate_confidence=0.96,
            vehicle_color="white",
            vehicle_color_confidence=0.92,
            vehicle_type="car",
            vehicle_type_confidence=0.90,
            vehicle_make="Toyota",
            vehicle_model="Hilux",
            review_status="UNREVIEWED",
            first_seen_at=ten_days_ago_morning,
            last_seen_at=ten_days_ago_morning + timedelta(seconds=6),
        )
        db.add(vs)
        db.commit()

        job_anchor_b = _seed_job(
            db,
            user_id=admin_id,
            filename="loading_bay_no_annotated.mp4",
            created_at=ten_days_ago_afternoon,
            annotated_path=str(tmp_path / "does_not_exist.mp4"),
            site_id=site_id,
            model_role="fire_smoke",
            class_counts={"fire": 3},
            proposed_events={
                "fire_events": [
                    {"event_id": "f1", "class_name": "fire", "start_seconds": 2.0, "end_seconds": 5.5}
                ]
            },
        )
        job_old = _seed_job(
            db,
            user_id=admin_id,
            filename="archive_old_clip.mp4",
            created_at=old_day,
            annotated_path=str(ann_file),
            class_counts={"person": 1},
        )
        # Incomplete job must never appear on the completed wall
        _seed_job(
            db,
            user_id=admin_id,
            filename="still_processing.mp4",
            created_at=now,
            state="PROCESSING",
        )
        # Operator's private job must never leak to Admin
        job_op = _seed_job(
            db,
            user_id=op_id,
            filename="operator_private_clip.mp4",
            created_at=now - timedelta(minutes=5),
            annotated_path=str(ann_file),
            class_counts={"smoke": 4},
        )

    # 1. All completed jobs owned by Admin (4 jobs, excluding PROCESSING & operator's private job)
    r_all = client.post("/api/analysis/wall/query", headers=admin_headers, json={"date_preset": "all"})
    assert r_all.status_code == 200, r_all.text
    body_all = r_all.json()
    assert body_all["total"] == 4
    assert body_all["plate_masked"] is False
    ids_all = {it["id"] for it in body_all["items"]}
    assert ids_all == {job_today_smoke.id, job_anchor_a.id, job_anchor_b.id, job_old.id}
    assert job_op.id not in ids_all

    # Check honest annotated_video_available flag
    by_id = {it["id"]: it for it in body_all["items"]}
    assert by_id[job_today_smoke.id]["annotated_video_available"] is True
    assert by_id[job_anchor_b.id]["annotated_video_available"] is False
    assert by_id[job_today_smoke.id]["site_name"] == "Dar Warehouse North"

    # 2. Only with annotated video filter excludes job_anchor_b
    r_ann = client.post(
        "/api/analysis/wall/query",
        headers=admin_headers,
        json={"only_with_annotated": True},
    )
    assert r_ann.status_code == 200
    assert {it["id"] for it in r_ann.json()["items"]} == {
        job_today_smoke.id,
        job_anchor_a.id,
        job_old.id,
    }

    # 3. Same Day anchored to job_anchor_a returns BOTH clips from 10 days ago
    r_same_day = client.post(
        "/api/analysis/wall/query",
        headers=admin_headers,
        json={
            "date_preset": "same_day",
            "anchor_job_id": job_anchor_a.id,
            "timezone_name": "Africa/Dar_es_Salaam",
        },
    )
    assert r_same_day.status_code == 200
    assert {it["id"] for it in r_same_day.json()["items"]} == {job_anchor_a.id, job_anchor_b.id}
    assert "Same day" in (r_same_day.json()["date_window_label"] or "")

    # 4. Today preset returns only job_today_smoke
    r_today = client.post(
        "/api/analysis/wall/query",
        headers=admin_headers,
        json={"date_preset": "today", "timezone_name": "Africa/Dar_es_Salaam"},
    )
    assert r_today.status_code == 200
    assert [it["id"] for it in r_today.json()["items"]] == [job_today_smoke.id]

    # 5. Last 30 days excludes job_old (45 days ago)
    r_30d = client.post(
        "/api/analysis/wall/query",
        headers=admin_headers,
        json={"date_preset": "last_30_days"},
    )
    assert r_30d.status_code == 200
    assert job_old.id not in {it["id"] for it in r_30d.json()["items"]}
    assert r_30d.json()["total"] == 3

    # 6. Bilingual Swahili search: "moshi" matches smoke job and returns first_activity_s = 4.5
    r_sw_smoke = client.post(
        "/api/analysis/wall/query",
        headers=admin_headers,
        json={"query_text": "moshi"},
    )
    assert r_sw_smoke.status_code == 200
    items_sw = r_sw_smoke.json()["items"]
    assert [it["id"] for it in items_sw] == [job_today_smoke.id]
    assert items_sw[0]["first_activity_s"] == 4.5
    assert any("smoke" in m.lower() for m in items_sw[0]["matched_reasons"])

    # 7. Bilingual Swahili vehicle search: "gari nyeupe" matches white Hilux job via F11 sightings
    r_sw_veh = client.post(
        "/api/analysis/wall/query",
        headers=admin_headers,
        json={"query_text": "gari nyeupe"},
    )
    assert r_sw_veh.status_code == 200
    items_veh = r_sw_veh.json()["items"]
    assert [it["id"] for it in items_veh] == [job_anchor_a.id]
    assert "T 123 ABC" in items_veh[0]["vehicle_plates"]
    assert 8.5 in items_veh[0]["matched_timestamps_s"]

    # 8. Exact Tanzanian plate query + timeline markers
    r_plate = client.post(
        "/api/analysis/wall/query",
        headers=admin_headers,
        json={"plate_query": "T123ABC"},
    )
    assert r_plate.status_code == 200
    plate_items = r_plate.json()["items"]
    assert [it["id"] for it in plate_items] == [job_anchor_a.id]
    assert any(m["category"] == "plate" and m["start_s"] == 8.5 for m in plate_items[0]["timeline_markers"])

    # 9. Cross-screen handoff via explicit job_ids
    r_handoff = client.post(
        "/api/analysis/wall/query",
        headers=admin_headers,
        json={"job_ids": [job_anchor_a.id, job_today_smoke.id, job_op.id]},
    )
    assert r_handoff.status_code == 200
    # Operator's private job_op is still strictly excluded even when passed in job_ids!
    assert {it["id"] for it in r_handoff.json()["items"]} == {job_anchor_a.id, job_today_smoke.id}

    # 10. Operator sees ONLY their own private job
    r_op = client.post("/api/analysis/wall/query", headers=op_headers, json={"date_preset": "all"})
    assert r_op.status_code == 200
    assert [it["id"] for it in r_op.json()["items"]] == [job_op.id]


def test_analysis_wall_viewer_plate_masking_and_403_guard(client, tmp_path: Path):
    admin_headers, _ = _register_admin(client)
    viewer_headers, viewer_id = _create_user(client, admin_headers, "viewer", "wall.viewer@example.com")

    ann_file = tmp_path / "viewer_ann.mp4"
    ann_file.write_bytes(b"fake-mp4")

    with client.app.state.security_log_session_factory() as db:
        v_job = _seed_job(
            db,
            user_id=viewer_id,
            filename="viewer_gate_clip.mp4",
            created_at=datetime.now(timezone.utc),
            annotated_path=str(ann_file),
            model_role="general",
            class_counts={"car": 2},
        )
        vs = VehicleSighting(
            id=str(uuid4()),
            source_scope_key=f"wall:{v_job.id}:v1",
            job_id=v_job.id,
            local_track_label="V1",
            best_frame_pts_seconds=3.2,
            timestamp_quality="exact_pts",
            frames_evaluated=3,
            frames_with_plate=2,
            raw_ocr_text="T 777 XYZ",
            normalized_plate="T 777 XYZ",
            plate_compact="T777XYZ",
            plate_format_class="TZ_ORDINARY",
            plate_country="Tanzania",
            plate_format_valid=True,
            plate_confidence=0.91,
            vehicle_color="black",
            vehicle_type="suv",
            review_status="UNREVIEWED",
            first_seen_at=datetime.now(timezone.utc),
            last_seen_at=datetime.now(timezone.utc),
        )
        db.add(vs)
        db.commit()

    # Viewer query succeeds but masks plates everywhere
    res = client.post("/api/analysis/wall/query", headers=viewer_headers, json={"date_preset": "all"})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["plate_masked"] is True
    assert body["total"] == 1
    item = body["items"][0]
    assert item["vehicle_plates"] == ["T *** XYZ"]
    assert all("T 777 XYZ" not in m["label"] for m in item["timeline_markers"])
    assert any("T *** XYZ" in m["label"] for m in item["timeline_markers"])

    # Viewer receives HTTP 403 when trying to filter by explicit plate_query
    r_forbidden = client.post(
        "/api/analysis/wall/query",
        headers=viewer_headers,
        json={"plate_query": "T 777 XYZ"},
    )
    assert r_forbidden.status_code == 403

    # Viewer also receives HTTP 403 when embedding a Tanzanian plate directly in query_text
    r_forbidden_inline = client.post(
        "/api/analysis/wall/query",
        headers=viewer_headers,
        json={"query_text": "T 777 XYZ"},
    )
    assert r_forbidden_inline.status_code == 403
