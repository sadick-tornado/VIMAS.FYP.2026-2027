"""F08 — Object & Track Intelligence automated backend test suite.

Covers:
1. Trajectory segmentation across time gaps, non-monotonic timestamps, and uncertain timestamps;
   image-relative direction classification; deterministic downsampling on long tracks (1,200+ obs).
2. Bounded same-camera / same-source image-space proximity: co-occurrence intervals, gap splitting,
   cross-source isolation (even with identical local track IDs), and uncertain-timestamp abstention.
3. Source-scoped track identity, ModelSnapshot provenance & incomplete-taxonomy flagging, strict
   unsupported-attribute gate, private VideoAnalysisJob authorization isolation (including hardened
   F02 GET /api/observations/tracks), F05 event/region config_version linkage, F06 track_id event
   search filter, and exact detection/track metric parity with F07.
4. Bounded constant SQL query budget (zero N+1) on paginated track search.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import event as sa_event

from app.database.models import (
    CameraAnalyticsRegion,
    Detection,
    Event,
    EventTrack,
    EvidenceAsset,
    MediaSource,
    ModelConfig,
    ModelSnapshot,
    ObjectTrack,
    TrackObservation,
    VideoAnalysisJob,
)
from app.services.tracks.proximity import TrackProximitySample, compute_same_source_proximity
from app.services.tracks.trajectory import ObservationPoint, analyze_track_observations

PW = "correct-horse-battery"


def _admin(client) -> tuple[dict[str, str], str]:
    res = client.post(
        "/api/auth/register",
        json={"name": "Admin", "email": "f08-admin@example.com", "password": PW},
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


def test_f08_trajectory_gaps_uncertain_timestamps_and_downsampling():
    # 1. Authoritative PTS trajectory moving left -> right with a 5.0s discontinuity (> 3.0s)
    pts = [
        ObservationPoint(
            sequence_index=0, detection_id="d0", source_frame_index=0, source_pts=0,
            source_timestamp_s=0.0, observed_at_iso="2026-12-10T10:00:00+00:00",
            timestamp_quality="EXACT_PTS", centroid_x=0.10, centroid_y=0.50,
            bbox_x1=0.05, bbox_y1=0.40, bbox_x2=0.15, bbox_y2=0.60,
            confidence=0.80, class_name="person", model_snapshot_id="snap-1",
        ),
        ObservationPoint(
            sequence_index=1, detection_id="d1", source_frame_index=15, source_pts=15,
            source_timestamp_s=1.0, observed_at_iso="2026-12-10T10:00:01+00:00",
            timestamp_quality="EXACT_PTS", centroid_x=0.30, centroid_y=0.50,
            bbox_x1=0.25, bbox_y1=0.40, bbox_x2=0.35, bbox_y2=0.60,
            confidence=0.85, class_name="person", model_snapshot_id="snap-1",
        ),
        # 5.0s gap -> must break trajectory into a new segment!
        ObservationPoint(
            sequence_index=2, detection_id="d2", source_frame_index=90, source_pts=90,
            source_timestamp_s=6.0, observed_at_iso="2026-12-10T10:00:06+00:00",
            timestamp_quality="EXACT_PTS", centroid_x=0.60, centroid_y=0.50,
            bbox_x1=0.55, bbox_y1=0.40, bbox_x2=0.65, bbox_y2=0.60,
            confidence=0.90, class_name="person", model_snapshot_id="snap-1",
        ),
        ObservationPoint(
            sequence_index=3, detection_id="d3", source_frame_index=105, source_pts=105,
            source_timestamp_s=7.0, observed_at_iso="2026-12-10T10:00:07+00:00",
            timestamp_quality="EXACT_PTS", centroid_x=0.80, centroid_y=0.50,
            bbox_x1=0.75, bbox_y1=0.40, bbox_x2=0.85, bbox_y2=0.60,
            confidence=0.95, class_name="person", model_snapshot_id="snap-1",
        ),
    ]
    res = analyze_track_observations(pts, gap_threshold_s=3.0, max_points=100)
    lc = res["lifecycle"]
    tr = res["trajectory"]

    assert lc["termination_reason"] == "not_recorded_by_tracker"
    assert lc["continuity_status"] == "fragmented_with_gaps"
    assert lc["gap_count"] == 1
    assert lc["segment_count"] == 2
    assert lc["duration_status"] == "authoritative_with_gaps"
    assert lc["duration_s"] == 7.0
    assert lc["continuous_observed_duration_s"] == 2.0  # 1.0s + 1.0s (excludes 5.0s gap!)
    assert tr["coordinate_space"] == "normalized_image_xy"
    assert tr["overall_image_direction"] == "left_to_right"
    assert len(tr["segments"]) == 2
    assert len(tr["discontinuities"]) == 1
    assert tr["discontinuities"][0]["reason"] == "time_gap_exceeded"
    assert tr["discontinuities"][0]["gap_seconds"] == 5.0
    # Path length sums only continuous segments (0.20 + 0.20 = 0.40), never bridging the 0.30 jump across the gap!
    assert abs(tr["total_continuous_path_length_norm"] - 0.40) < 1e-5

    # 2. Uncertain timestamp quality must refuse authoritative duration & break continuity
    uncertain_pts = [
        ObservationPoint(
            sequence_index=0, detection_id="u0", source_frame_index=0, source_pts=None,
            source_timestamp_s=0.0, observed_at_iso="2026-12-10T10:00:00+00:00",
            timestamp_quality="NOMINAL_FPS_FALLBACK", centroid_x=0.2, centroid_y=0.2,
            bbox_x1=0.1, bbox_y1=0.1, bbox_x2=0.3, bbox_y2=0.3, confidence=0.6,
        ),
        ObservationPoint(
            sequence_index=1, detection_id="u1", source_frame_index=30, source_pts=None,
            source_timestamp_s=1.0, observed_at_iso="2026-12-10T10:00:01+00:00",
            timestamp_quality="UNKNOWN", centroid_x=0.4, centroid_y=0.2,
            bbox_x1=0.3, bbox_y1=0.1, bbox_x2=0.5, bbox_y2=0.3, confidence=0.65,
        ),
    ]
    ures = analyze_track_observations(uncertain_pts, gap_threshold_s=3.0)
    assert ures["lifecycle"]["has_uncertain_timestamps"] is True
    assert ures["lifecycle"]["duration_s"] is None
    assert ures["lifecycle"]["duration_status"] == "uncertain_timestamps"
    assert ures["lifecycle"]["continuity_status"] == "uncertain_timeline"
    assert ures["trajectory"]["discontinuities"][0]["reason"] == "uncertain_or_missing_timestamp"

    # 3. Long track (1,200 observations) downsampled deterministically within max_points budget
    long_pts = [
        ObservationPoint(
            sequence_index=i, detection_id=f"lp{i}", source_frame_index=i * 5, source_pts=i * 5,
            source_timestamp_s=i * 0.2, observed_at_iso="2026-12-10T10:00:00+00:00",
            timestamp_quality="EXACT_PTS",
            centroid_x=min(0.99, 0.05 + (i / 1200.0) * 0.90),
            centroid_y=0.50,
            bbox_x1=0.0, bbox_y1=0.4, bbox_x2=0.1, bbox_y2=0.6,
            confidence=0.75, class_name="car", model_snapshot_id="snap-1",
        )
        for i in range(1200)
    ]
    lres = analyze_track_observations(long_pts, max_points=120)
    assert lres["trajectory"]["was_downsampled"] is True
    assert lres["trajectory"]["original_observation_count"] == 1200
    assert lres["trajectory"]["returned_point_count"] <= 120
    seg0_pts = lres["trajectory"]["segments"][0]["points"]
    assert seg0_pts[0]["sequence_index"] == 0
    assert seg0_pts[-1]["sequence_index"] == 1199


def test_f08_same_source_proximity_bounds_abstention_and_cross_source_block():
    tr_a = TrackProximitySample(
        track_id="track-a", tracker_track_id="T1", track_scope="job:j1", source_id="src-1",
        class_name="person", model_role="general",
        points=(
            (1.0, 0.40, 0.50, "EXACT_PTS"),
            (1.5, 0.42, 0.50, "EXACT_PTS"),
            (8.0, 0.44, 0.50, "EXACT_PTS"),  # > 3.0s gap -> 2nd interval
            (8.5, 0.45, 0.50, "EXACT_PTS"),
        ),
    )
    tr_b = TrackProximitySample(
        track_id="track-b", tracker_track_id="T2", track_scope="job:j1", source_id="src-1",
        class_name="person", model_role="general",
        points=(
            (1.1, 0.45, 0.50, "EXACT_PTS"),
            (1.6, 0.46, 0.50, "EXACT_PTS"),
            (8.1, 0.48, 0.50, "EXACT_PTS"),
            (8.6, 0.49, 0.50, "EXACT_PTS"),
        ),
    )
    # Different source with identical local tracker_track_id="T1" — MUST NEVER match!
    tr_other_src = TrackProximitySample(
        track_id="track-other", tracker_track_id="T1", track_scope="job:j2", source_id="src-2",
        class_name="person", model_role="general",
        points=(
            (1.0, 0.40, 0.50, "EXACT_PTS"),
            (1.5, 0.42, 0.50, "EXACT_PTS"),
        ),
    )
    # Uncertain timestamp track — MUST abstain!
    tr_uncertain = TrackProximitySample(
        track_id="track-unc", tracker_track_id="T3", track_scope="job:j1", source_id="src-1",
        class_name="person", model_role="general",
        points=(
            (1.0, 0.40, 0.50, "UNKNOWN"),
            (1.5, 0.42, 0.50, "NOMINAL_FPS_FALLBACK"),
        ),
    )

    out = compute_same_source_proximity(
        [tr_a, tr_b, tr_other_src, tr_uncertain],
        distance_threshold_norm=0.12,
        time_tolerance_s=0.40,
        min_cooccurrence_observations=2,
        gap_threshold_s=3.0,
    )
    assert out["metric_kind"] == "image_space_proximity"
    assert out["tracks_abstained_uncertain_ts"] == 1
    assert out["cross_source_pairs_skipped"] == 2  # (a, other) and (b, other)
    assert out["matched_pair_count"] == 1
    pair = out["pairs"][0]
    assert {pair["track_a_id"], pair["track_b_id"]} == {"track-a", "track-b"}
    assert pair["interval_count"] == 2
    assert "physical" in pair["disclaimer"].lower()


def test_f08_api_source_scoped_ids_authorization_f05_f06_f07_and_capabilities(client):
    # Unauthenticated access rejected
    assert client.get("/api/tracks/meta").status_code == 401
    assert client.get("/api/tracks/capabilities").status_code == 401
    assert client.post("/api/tracks/search", json={}).status_code == 401

    admin, admin_id = _admin(client)
    op, op_id = _user(client, admin, "operator", "f08-op@example.com")

    # Site + Camera + F05 Region
    site = client.post(
        "/api/sites", headers=admin,
        json={"name": "Plant Alpha", "code": "PLT-A", "site_type": "FACTORY", "timezone": "UTC"},
    ).json()
    cam = client.post(
        "/api/camera-inventory", headers=admin,
        json={"site_id": site["id"], "code": "CAM-1", "name": "Gate Cam 1"},
    ).json()

    db_session = client.app.state.security_log_session_factory()
    try:
        region = CameraAnalyticsRegion(
            site_id=site["id"],
            camera_inventory_id=cam["id"],
            name="North Gate Line",
            geometry_type="LINE",
            geometry_json={"points": [[0.1, 0.5], [0.9, 0.5]]},
            enabled=True,
            rule_config_json={"enabled_rules": ["line_crossing"], "eligible_classes": ["person"]},
            config_version=3,
        )
        db_session.add(region)

        # Installed models & snapshots (including one legacy snapshot with empty class_map)
        mc_gen = ModelConfig(
            name="YOLO26 nano", weights_path="models/weights/yolo26n.pt", role="general",
            model_format="pt", architecture="yolo26n", task="object detection", precision="FP32",
            is_active=True, confidence=0.35, iou=0.45, image_size=640,
            class_names=["person", "car", "truck"],
        )
        mc_fs = ModelConfig(
            name="Fire/Smoke YOLO26n ONNX", weights_path="models/weights/fire_smoke_yolo26n_fp32_640.onnx",
            role="fire_smoke", model_format="onnx", architecture="yolo26n", task="object detection",
            precision="FP32", is_active=True, confidence=0.25, iou=0.60, image_size=640,
            class_names=["fire", "smoke"],
        )
        db_session.add_all([mc_gen, mc_fs])
        db_session.flush()

        snap_gen = ModelSnapshot(
            snapshot_hash="f08-snap-gen", model_id=mc_gen.id, model_name="YOLO26 nano",
            model_role="general", model_format="pt", confidence_threshold=0.35, iou_threshold=0.45,
            class_map={"0": "person", "2": "car"},
        )
        snap_legacy = ModelSnapshot(
            snapshot_hash="f08-snap-legacy", model_id=None, model_name="legacy.pt",
            model_role="general", model_format="pt", confidence_threshold=0.35, iou_threshold=0.45,
            class_map={},  # incomplete taxonomy!
        )
        db_session.add_all([snap_gen, snap_legacy])
        db_session.flush()

        now = datetime.now(timezone.utc)
        # Two private jobs (admin vs operator) + shared live source
        job_admin = VideoAnalysisJob(
            id="job-f08-admin", user_id=admin_id, source_filename="admin_clip.mp4",
            video_path="/tmp/a.mp4", model_path="yolo26n.pt", state="COMPLETED",
        )
        job_op = VideoAnalysisJob(
            id="job-f08-op", user_id=op_id, source_filename="op_clip.mp4",
            video_path="/tmp/b.mp4", model_path="yolo26n.pt", state="COMPLETED",
        )
        src_admin = MediaSource(
            source_fingerprint="f08-src-admin", source_type="UPLOADED_VIDEO", display_name="admin_clip.mp4",
            storage_domain="storage", original_key="analysis/a.mp4", timestamp_quality="EXACT_PTS",
            site_id=site["id"], camera_inventory_id=cam["id"],
        )
        src_op = MediaSource(
            source_fingerprint="f08-src-op", source_type="UPLOADED_VIDEO", display_name="op_clip.mp4",
            storage_domain="storage", original_key="analysis/b.mp4", timestamp_quality="EXACT_PTS",
            site_id=site["id"], camera_inventory_id=cam["id"],
        )
        db_session.add_all([job_admin, job_op, src_admin, src_op])
        db_session.flush()

        # BOTH sources have tracker_track_id="T1" — must remain distinct source-scoped tracks!
        tr_admin = ObjectTrack(
            track_scope="job:job-f08-admin", tracker_track_id="T1", tracker_type="multi_object_video_tracker",
            source_id=src_admin.id, job_id=job_admin.id, site_id=site["id"], camera_inventory_id=cam["id"],
            model_id=mc_gen.id, model_snapshot_id=snap_gen.id, model_role="general",
            class_id=0, class_name="person", lifecycle_state="COMPLETED",
            first_timestamp_s=0.0, last_timestamp_s=2.0,
            first_observed_at=now - timedelta(hours=1), last_observed_at=now - timedelta(hours=1) + timedelta(seconds=2),
            observation_count=2, mean_confidence=0.82, max_confidence=0.85,
        )
        tr_op_1 = ObjectTrack(
            track_scope="job:job-f08-op", tracker_track_id="T1", tracker_type="multi_object_video_tracker",
            source_id=src_op.id, job_id=job_op.id, site_id=site["id"], camera_inventory_id=cam["id"],
            model_id=mc_gen.id, model_snapshot_id=snap_gen.id, model_role="general",
            class_id=0, class_name="person", lifecycle_state="COMPLETED",
            first_timestamp_s=1.0, last_timestamp_s=2.0,
            first_observed_at=now - timedelta(minutes=30), last_observed_at=now - timedelta(minutes=30) + timedelta(seconds=1),
            observation_count=2, mean_confidence=0.77, max_confidence=0.80,
        )
        tr_op_2 = ObjectTrack(
            track_scope="job:job-f08-op", tracker_track_id="T2", tracker_type="multi_object_video_tracker",
            source_id=src_op.id, job_id=job_op.id, site_id=site["id"], camera_inventory_id=cam["id"],
            model_id=mc_gen.id, model_snapshot_id=snap_gen.id, model_role="general",
            class_id=2, class_name="car", lifecycle_state="COMPLETED",
            first_timestamp_s=1.1, last_timestamp_s=2.1,
            first_observed_at=now - timedelta(minutes=30), last_observed_at=now - timedelta(minutes=30) + timedelta(seconds=1),
            observation_count=2, mean_confidence=0.91, max_confidence=0.92,
        )
        db_session.add_all([tr_admin, tr_op_1, tr_op_2])
        db_session.flush()

        # Detections + TrackObservations
        def _add_obs(tr: ObjectTrack, idx: int, ts: float, cx: float, cy: float, conf: float):
            det = Detection(
                idempotency_key=f"f08-det-{tr.id}-{idx}", source_id=tr.source_id, job_id=tr.job_id,
                site_id=tr.site_id, camera_inventory_id=tr.camera_inventory_id,
                model_id=tr.model_id, model_snapshot_id=tr.model_snapshot_id, model_role=tr.model_role,
                class_id=tr.class_id, class_name=tr.class_name, confidence=conf,
                bbox_x1=cx - 0.05, bbox_y1=cy - 0.05, bbox_x2=cx + 0.05, bbox_y2=cy + 0.05,
                frame_width=640, frame_height=360, source_frame_index=idx * 15, source_pts=idx * 15,
                source_timestamp_s=ts, timestamp_quality="EXACT_PTS",
                observed_at=tr.first_observed_at + timedelta(seconds=idx),
            )
            db_session.add(det)
            db_session.flush()
            db_session.add(
                TrackObservation(
                    track_id=tr.id, detection_id=det.id, sequence_index=idx,
                    source_frame_index=idx * 15, source_pts=idx * 15, source_timestamp_s=ts,
                    observed_at=det.observed_at,
                    bbox_x1=det.bbox_x1, bbox_y1=det.bbox_y1, bbox_x2=det.bbox_x2, bbox_y2=det.bbox_y2,
                    centroid_x=cx, centroid_y=cy, confidence=conf,
                )
            )

        _add_obs(tr_admin, 0, 0.0, 0.20, 0.50, 0.80)
        _add_obs(tr_admin, 1, 2.0, 0.60, 0.50, 0.85)
        _add_obs(tr_op_1, 0, 1.0, 0.40, 0.50, 0.75)
        _add_obs(tr_op_1, 1, 2.0, 0.45, 0.50, 0.80)
        _add_obs(tr_op_2, 0, 1.1, 0.44, 0.50, 0.90)
        _add_obs(tr_op_2, 1, 2.1, 0.48, 0.50, 0.92)

        # Linked F05 Event + EvidenceAsset on tr_op_1
        ev_f05 = Event(
            title="Person crossed North Gate Line",
            event_type="LINE_CROSSING",
            severity="high",
            status="proposed",
            provenance_status="MODEL_PROPOSED",
            effective_review_status="UNREVIEWED",
            object_class="person",
            site_id=site["id"],
            camera_inventory_id=cam["id"],
            analytics_region_id=region.id,
            source_id=src_op.id,
            job_id=job_op.id,
            occurred_at=now - timedelta(minutes=29),
            timestamp_quality="EXACT_PTS",
            original_proposal_json={"region_name": "North Gate Line", "region_config_version": 3},
        )
        db_session.add(ev_f05)
        db_session.flush()
        db_session.add(EventTrack(event_id=ev_f05.id, track_id=tr_op_1.id))
        db_session.add(
            EvidenceAsset(
                asset_type="ANALYZED_VIDEO", storage_domain="storage", storage_key="analysis/b_out.mp4",
                display_name="b_out.mp4", mime_type="video/mp4", source_id=src_op.id,
                job_id=job_op.id, event_id=ev_f05.id,
            )
        )
        db_session.commit()
        tr_admin_id = tr_admin.id
        tr_op_1_id = tr_op_1.id
        src_op_id = src_op.id
        ev_f05_id = ev_f05.id
    finally:
        db_session.close()

    # 1. Capabilities matrix & strict unsupported attribute gate (synchronized with F11!)
    cap_res = client.get("/api/tracks/capabilities", headers=op)
    assert cap_res.status_code == 200
    caps = cap_res.json()
    assert caps["camera_calibration_available"] is False
    assert caps["incomplete_snapshot_count"] == 1
    unsup_keys = {u["attribute"] for u in caps["unsupported_attributes"]}
    provider_attrs = {
        a for p in caps["installed_attribute_providers"] for a in p.get("supported_attributes", [])
    }
    assert {"clothing_color", "facial_recognition_biometrics", "physical_distance_speed"} <= unsup_keys
    assert all(u["supported"] is False for u in caps["unsupported_attributes"])
    # No attribute may simultaneously be declared supported and unsupported
    assert unsup_keys.isdisjoint(provider_attrs)
    assert ("license_plate_anpr" in provider_attrs) or ("license_plate_anpr" in unsup_keys)

    # 2. Admin sees all 3 tracks (two different T1s kept strictly distinct by track_scope)
    admin_list = client.post("/api/tracks/search", headers=admin, json={}).json()
    assert admin_list["total"] == 3
    t1_scopes = {it["track_scope"] for it in admin_list["items"] if it["tracker_track_id"] == "T1"}
    assert t1_scopes == {"job:job-f08-admin", "job:job-f08-op"}

    # 3. Operator sees ONLY own 2 tracks — admin's private job track is completely hidden!
    op_list = client.post("/api/tracks/search", headers=op, json={}).json()
    assert op_list["total"] == 2
    assert all(it["job_id"] == "job-f08-op" for it in op_list["items"])
    # Direct access to admin's private track returns 403
    assert client.get(f"/api/tracks/{tr_admin_id}", headers=op).status_code == 403
    # Hardened F02 GET /api/observations/tracks also isolates operator from admin private job!
    legacy_obs_tracks = client.get("/api/observations/tracks", headers=op).json()
    assert legacy_obs_tracks["total"] == 2
    assert all(it["job_id"] == "job-f08-op" for it in legacy_obs_tracks["items"])

    # 4. Track detail includes F05 event + region config_version + F02 evidence + unsupported attributes notice
    detail_res = client.get(f"/api/tracks/{tr_op_1_id}", headers=op)
    assert detail_res.status_code == 200
    detail = detail_res.json()
    assert detail["source_scoped_label"] == "job:job-f08-op · T1"
    assert detail["appearance_attributes"]["supported"] is False
    assert len(detail["linked_events"]) == 1
    assert detail["linked_events"][0]["is_f05_spatial_event"] is True
    assert detail["linked_events"][0]["analytics_region_config_version"] == 3
    assert len(detail["linked_evidence"]) == 1

    # 5. F06 Event Search supports track_id filter and respects authorization
    f06_res = client.post(
        "/api/search/events", headers=op,
        json={"filters": {"track_id": tr_op_1_id}},
    )
    assert f06_res.status_code == 200
    assert f06_res.json()["total"] == 1
    assert f06_res.json()["items"][0]["id"] == ev_f05_id

    # 6. F08 stats and F07 dashboard report identical detection & track counts for operator scope
    f08_stats = client.post(
        "/api/tracks/stats", headers=op,
        json={"site_id": site["id"]},
    ).json()
    f07_dash = client.post(
        "/api/reports/dashboard", headers=op,
        json={"preset": "last_7_days", "site_id": site["id"], "timezone_name": "UTC"},
    ).json()
    assert f08_stats["summary"]["frame_detections_total"] == f07_dash["overview"]["detections_total"] == 4
    assert f08_stats["summary"]["distinct_session_tracks_total"] == f07_dash["overview"]["tracks_total"] == 2
    assert f08_stats["summary"]["unique_real_world_objects"] is None

    # 7. Proximity endpoint rejects missing scope (422), blocks unauthorized job (403), succeeds on own source
    assert client.post("/api/tracks/proximity", headers=op, json={}).status_code == 422
    assert client.post("/api/tracks/proximity", headers=op, json={"job_id": "job-f08-admin"}).status_code == 403
    prox_res = client.post(
        "/api/tracks/proximity", headers=op,
        json={"source_id": src_op_id, "distance_threshold_norm": 0.10, "time_tolerance_s": 0.50},
    )
    assert prox_res.status_code == 200
    prox = prox_res.json()
    assert prox["matched_pair_count"] == 1
    assert prox["pairs"][0]["metric_kind"] == "image_space_proximity"


def test_f08_bounded_sql_query_budget(client):
    admin, _ = _admin(client)
    with client.app.state.security_log_session_factory() as db_session:
        src = MediaSource(
            source_fingerprint="f08-budget-src", source_type="UPLOADED_VIDEO", display_name="budget.mp4",
            storage_domain="storage", original_key="analysis/budget.mp4", timestamp_quality="EXACT_PTS",
        )
        snap = ModelSnapshot(
            snapshot_hash="f08-budget-snap", model_name="YOLO26 nano", model_role="general",
            model_format="pt", confidence_threshold=0.35, iou_threshold=0.45, class_map={"0": "person"},
        )
        db_session.add_all([src, snap])
        db_session.flush()

        now = datetime.now(timezone.utc)
        for i in range(25):
            tr = ObjectTrack(
                track_scope="job:budget-job", tracker_track_id=f"T{i+1}",
                tracker_type="multi_object_video_tracker", source_id=src.id,
                model_snapshot_id=snap.id, model_role="general", class_id=0, class_name="person",
                first_timestamp_s=float(i), last_timestamp_s=float(i + 1),
                first_observed_at=now - timedelta(minutes=i), last_observed_at=now - timedelta(minutes=i),
                observation_count=3, mean_confidence=0.8, max_confidence=0.9,
            )
            db_session.add(tr)
        db_session.commit()
        bind = db_session.get_bind()

    sql_count = [0]

    def _counter(*args, **kwargs):
        sql_count[0] += 1

    sa_event.listen(bind, "before_cursor_execute", _counter)
    try:
        res = client.post("/api/tracks/search", headers=admin, json={"limit": 25})
        assert res.status_code == 200
        assert res.json()["total"] == 25
    finally:
        sa_event.remove(bind, "before_cursor_execute", _counter)

    # Constant batched queries regardless of 25 rows returned (no N+1!)
    assert sql_count[0] <= 16, f"Expected <= 16 SQL statements for 25 tracks, got {sql_count[0]}"
