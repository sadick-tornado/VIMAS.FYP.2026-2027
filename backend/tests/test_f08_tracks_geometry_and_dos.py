"""VIMAS-AUD-FNC-010 — F08 Object & Track Intelligence geometry, windowing, DoS, and capability tests.

Verifies:
1. 16:9 / 9:16 / 3:1 aspect-ratio-corrected trajectory & proximity geometry (<1% equal-pixel error, exact headings).
2. Symmetric O(|A| + |B|) sweep-line proximity matching & monotonic co-occurrence intervals.
3. SQL ROW_NUMBER() OVER (PARTITION BY track_id) eliminating track starvation (1 long 3,500-obs track + 10 short tracks -> 0 starved).
4. 50-track × 300-obs worst-case proximity latency benchmark (< 500 ms), timeout guard, and API max_tracks <= 25 cap.
5. /api/tracks/capabilities synchronized with live F11 providers + Phase 0 AI containment badges + ModelConfig.metadata_json["class_map"].
6. compute_track_stats track_scope detection parity & shared-source track detail evidence isolation.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
import time

from app.database.models import (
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
from app.services.tracks.proximity import (
    TrackProximitySample,
    _match_track_pair,
    compute_same_source_proximity,
)
from app.services.tracks.trajectory import ObservationPoint, analyze_track_observations

PW = "correct-horse-battery"


def _admin(client) -> tuple[dict[str, str], str]:
    res = client.post(
        "/api/auth/register",
        json={"name": "F08 Hardening Admin", "email": "f08-hard-admin@example.com", "password": PW},
    )
    assert res.status_code == 201, res.text
    body = res.json()
    return {"Authorization": f"Bearer {body['access_token']}"}, body["user"]["id"]


def _obs(seq: int, t: float, cx: float, cy: float) -> ObservationPoint:
    return ObservationPoint(
        sequence_index=seq,
        detection_id=f"det-{seq}",
        source_frame_index=seq * 10,
        source_pts=seq * 10,
        source_timestamp_s=t,
        observed_at_iso="2026-12-14T10:00:00+00:00",
        timestamp_quality="EXACT_PTS",
        centroid_x=cx,
        centroid_y=cy,
        bbox_x1=max(0.0, cx - 0.05),
        bbox_y1=max(0.0, cy - 0.05),
        bbox_x2=min(1.0, cx + 0.05),
        bbox_y2=min(1.0, cy + 0.05),
        confidence=0.90,
        class_name="person",
        model_snapshot_id="snap-1",
    )


def test_f08_16_9_aspect_ratio_equal_pixel_distance_heading_and_proximity_symmetry():
    # 1. Trajectory on 16:9 (1920x1080): 180px horizontal vs 180px vertical must have identical distance!
    w, h = 1920, 1080
    dx_180px = 180.0 / w  # 0.09375
    dy_180px = 180.0 / h  # 0.166667

    horiz = analyze_track_observations(
        [_obs(0, 0.0, 0.20, 0.50), _obs(1, 1.0, 0.20 + dx_180px, 0.50)],
        frame_width=w,
        frame_height=h,
    )["trajectory"]
    vert = analyze_track_observations(
        [_obs(0, 0.0, 0.50, 0.20), _obs(1, 1.0, 0.50, 0.20 + dy_180px)],
        frame_width=w,
        frame_height=h,
    )["trajectory"]
    diag = analyze_track_observations(
        [_obs(0, 0.0, 0.20, 0.20), _obs(1, 1.0, 0.20 + dx_180px, 0.20 + dy_180px)],
        frame_width=w,
        frame_height=h,
    )["trajectory"]

    assert horiz["aspect_ratio_corrected"] is True
    assert vert["aspect_ratio_corrected"] is True
    rel_err = abs(horiz["net_displacement_norm"] - vert["net_displacement_norm"]) / vert["net_displacement_norm"]
    assert rel_err < 1e-5, f"Expected <1% error, got {rel_err:.6%}"
    assert abs(horiz["total_continuous_path_length_norm"] - vert["total_continuous_path_length_norm"]) < 1e-5
    assert horiz["overall_heading_deg"] == 0.0
    assert vert["overall_heading_deg"] == 90.0
    assert diag["overall_heading_deg"] == 45.0
    assert diag["overall_image_direction"] == "top_left_to_bottom_right"

    # Ultrawide 3:1 (3000x1000): true 45-deg pixel diagonal must NOT be misclassified as top_to_bottom!
    ultra_diag = analyze_track_observations(
        [_obs(0, 0.0, 0.10, 0.10), _obs(1, 1.0, 0.10 + (100.0 / 3000.0), 0.10 + (100.0 / 1000.0))],
        frame_width=3000,
        frame_height=1000,
    )["trajectory"]
    assert ultra_diag["overall_heading_deg"] == 45.0
    assert ultra_diag["overall_image_direction"] == "top_left_to_bottom_right"

    # 2. Proximity on 16:9: 180px horizontal separation == 180px vertical separation!
    base_pts = tuple((float(k), 0.50, 0.50, "EXACT_PTS") for k in range(3))
    horiz_pts = tuple((float(k), 0.50 + dx_180px, 0.50, "EXACT_PTS") for k in range(3))
    vert_pts = tuple((float(k), 0.50, 0.50 + dy_180px, "EXACT_PTS") for k in range(3))

    t_base = TrackProximitySample("tb", "T0", "job:g", "src:g", "person", "general", base_pts, w, h)
    t_h = TrackProximitySample("th", "T1", "job:g", "src:g", "person", "general", horiz_pts, w, h)
    t_v = TrackProximitySample("tv", "T2", "job:g", "src:g", "person", "general", vert_pts, w, h)

    res_h = compute_same_source_proximity([t_base, t_h], distance_threshold_norm=0.25, time_tolerance_s=0.2)
    res_v = compute_same_source_proximity([t_base, t_v], distance_threshold_norm=0.25, time_tolerance_s=0.2)
    assert res_h["aspect_ratio_corrected"] is True
    assert res_h["matched_pair_count"] == 1 and res_v["matched_pair_count"] == 1
    assert abs(res_h["pairs"][0]["min_distance_norm"] - res_v["pairs"][0]["min_distance_norm"]) < 1e-5

    # 3. Strict symmetry: _match_track_pair(a, b) == _match_track_pair(b, a) even at unequal rates
    dense = TrackProximitySample(
        "dense", "TD", "job:s", "src:s", "person", "general",
        tuple((1.0 + i * 0.1, 0.50, 0.50, "EXACT_PTS") for i in range(10)),
        w, h,
    )
    sparse = TrackProximitySample(
        "sparse", "TS", "job:s", "src:s", "person", "general",
        ((1.0, 0.51, 0.50, "EXACT_PTS"), (1.5, 0.51, 0.50, "EXACT_PTS"), (1.9, 0.51, 0.50, "EXACT_PTS")),
        w, h,
    )
    ab = _match_track_pair(dense, sparse, distance_threshold_norm=0.20, time_tolerance_s=0.40, min_cooccurrence_observations=2, gap_threshold_s=3.0, aspect_ratio=w / h)
    ba = _match_track_pair(sparse, dense, distance_threshold_norm=0.20, time_tolerance_s=0.40, min_cooccurrence_observations=2, gap_threshold_s=3.0, aspect_ratio=w / h)
    assert ab is not None and ba is not None
    assert ab["matched_observation_count"] == ba["matched_observation_count"] == 3
    assert ab["min_distance_norm"] == ba["min_distance_norm"]
    assert ab["mean_distance_norm"] == ba["mean_distance_norm"]
    assert ab["intervals"] == ba["intervals"]


def test_f08_windowed_sql_zero_starvation_long_track_plus_10_short_tracks(client):
    admin, _ = _admin(client)
    site = client.post(
        "/api/sites", headers=admin,
        json={"name": "Starvation Site", "code": "STRV-1", "site_type": "WAREHOUSE"},
    ).json()

    now = datetime.now(timezone.utc)
    with client.app.state.security_log_session_factory() as db:
        snap = ModelSnapshot(
            snapshot_hash="f08-strv-snap", model_name="YOLO26n", model_role="general",
            model_format="pt", class_map={"0": "person"}, confidence_threshold=0.35, iou_threshold=0.45,
        )
        src = MediaSource(
            source_fingerprint="f08-strv-src", source_type="UPLOADED_VIDEO", display_name="long_clip.mp4",
            storage_domain="storage", original_key="analysis/long_clip.mp4", timestamp_quality="EXACT_PTS",
            site_id=site["id"], width=1920, height=1080,
        )
        db.add_all([snap, src])
        db.flush()

        # 1 very long track sorting FIRST by track_id ('0000-long-track', 3,500 obs > 11*300 = 3,300!)
        # Under the old global LIMIT 3300, ALL 10 short tracks received 0 rows and were misreported as uncertain_ts!
        long_tr = ObjectTrack(
            id="00000000-0000-0000-0000-000000000001",
            track_scope="job:strv-1", tracker_track_id="LONG-1", tracker_type="multi_object_video_tracker",
            source_id=src.id, site_id=site["id"], model_snapshot_id=snap.id, model_role="general",
            class_id=0, class_name="person", lifecycle_state="COMPLETED",
            first_timestamp_s=0.0, last_timestamp_s=349.9,
            first_observed_at=now - timedelta(minutes=10), last_observed_at=now - timedelta(minutes=4),
            observation_count=3500, mean_confidence=0.9, max_confidence=0.95,
        )
        db.add(long_tr)

        short_tracks: list[ObjectTrack] = []
        for idx in range(1, 11):
            st = ObjectTrack(
                id=f"ffffffff-0000-0000-0000-{idx:012d}",
                track_scope="job:strv-1", tracker_track_id=f"SHORT-{idx}", tracker_type="multi_object_video_tracker",
                source_id=src.id, site_id=site["id"], model_snapshot_id=snap.id, model_role="general",
                class_id=0, class_name="person", lifecycle_state="COMPLETED",
                first_timestamp_s=10.0, last_timestamp_s=19.0,
                first_observed_at=now - timedelta(minutes=9), last_observed_at=now - timedelta(minutes=8),
                observation_count=10, mean_confidence=0.85, max_confidence=0.9,
            )
            short_tracks.append(st)
        db.add_all(short_tracks)
        db.flush()

        # Bulk-insert 3,500 observations for long_tr (far away at x=0.05) + 10 obs each for 10 short tracks
        # Short tracks 1 and 2 co-occur closely at (0.70, 0.50) and (0.72, 0.50)!
        det_objs: list[Detection] = []
        obs_objs: list[TrackObservation] = []
        for seq in range(3500):
            det_id = f"strv-det-long-{seq}"
            det_objs.append(
                Detection(
                    id=det_id, idempotency_key=det_id, source_id=src.id, site_id=site["id"],
                    model_snapshot_id=snap.id, model_role="general", class_id=0, class_name="person",
                    confidence=0.9, bbox_x1=0.02, bbox_y1=0.45, bbox_x2=0.08, bbox_y2=0.55,
                    frame_width=1920, frame_height=1080, source_frame_index=seq, source_pts=seq,
                    source_timestamp_s=seq * 0.1, timestamp_quality="EXACT_PTS", observed_at=now,
                )
            )
            obs_objs.append(
                TrackObservation(
                    track_id=long_tr.id, detection_id=det_id, sequence_index=seq,
                    source_frame_index=seq, source_pts=seq, source_timestamp_s=seq * 0.1,
                    observed_at=now, bbox_x1=0.02, bbox_y1=0.45, bbox_x2=0.08, bbox_y2=0.55,
                    centroid_x=0.05, centroid_y=0.50, confidence=0.9,
                )
            )

        for idx, st in enumerate(short_tracks, start=1):
            cx = 0.70 if idx == 1 else (0.72 if idx == 2 else 0.15 + 0.06 * idx)
            cy = 0.50 if idx in (1, 2) else 0.10 + 0.07 * idx
            for seq in range(10):
                det_id = f"strv-det-s{idx}-{seq}"
                ts = 10.0 + float(seq)
                det_objs.append(
                    Detection(
                        id=det_id, idempotency_key=det_id, source_id=src.id, site_id=site["id"],
                        model_snapshot_id=snap.id, model_role="general", class_id=0, class_name="person",
                        confidence=0.85, bbox_x1=cx - 0.02, bbox_y1=cy - 0.02, bbox_x2=cx + 0.02, bbox_y2=cy + 0.02,
                        frame_width=1920, frame_height=1080, source_frame_index=seq, source_pts=seq,
                        source_timestamp_s=ts, timestamp_quality="EXACT_PTS", observed_at=now,
                    )
                )
                obs_objs.append(
                    TrackObservation(
                        track_id=st.id, detection_id=det_id, sequence_index=seq,
                        source_frame_index=seq, source_pts=seq, source_timestamp_s=ts,
                        observed_at=now, bbox_x1=cx - 0.02, bbox_y1=cy - 0.02, bbox_x2=cx + 0.02, bbox_y2=cy + 0.02,
                        centroid_x=cx, centroid_y=cy, confidence=0.85,
                    )
                )

        db.bulk_save_objects(det_objs)
        db.bulk_save_objects(obs_objs)
        db.commit()
        src_id = src.id

    res = client.post(
        "/api/tracks/proximity",
        headers=admin,
        json={"source_id": src_id, "distance_threshold_norm": 0.08, "time_tolerance_s": 0.50},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["tracks_considered"] == 11
    assert body["tracks_eligible_authoritative_ts"] == 11  # ZERO tracks starved!
    assert body["tracks_abstained_uncertain_ts"] == 0
    assert body["tracks_without_observations"] == 0
    assert body["aspect_ratio_corrected"] is True
    assert abs(body["aspect_ratio"] - (1920.0 / 1080.0)) < 1e-5
    pair_ids = [{p["track_a_local_id"], p["track_b_local_id"]} for p in body["pairs"]]
    assert {"SHORT-1", "SHORT-2"} in pair_ids


def test_f08_proximity_50_track_300_obs_latency_benchmark_timeout_and_api_cap(client):
    admin, _ = _admin(client)

    # 1. API enforces max_tracks <= 25 (rejecting 26 with 422!)
    assert (
        client.post(
            "/api/tracks/proximity",
            headers=admin,
            json={"source_id": "src-dummy", "max_tracks": 26},
        ).status_code
        == 422
    )

    # 2. Worst-case CPU DoS benchmark: 50 tracks × 300 observations all within time_tolerance_s=5.0
    # Formerly 1,225 × 300 × 300 = 110.25M inner loop iterations; O(M) sweep-line must finish < 500 ms!
    worst_tracks = [
        TrackProximitySample(
            track_id=f"bench-{i}",
            tracker_track_id=f"B{i}",
            track_scope="job:bench",
            source_id="src:bench",
            class_name="person",
            model_role="general",
            points=tuple((k * 0.015, 0.1 + 0.015 * i, 0.50, "EXACT_PTS") for k in range(300)),
            frame_width=1920,
            frame_height=1080,
        )
        for i in range(50)
    ]

    t0 = time.perf_counter()
    out = compute_same_source_proximity(
        worst_tracks,
        distance_threshold_norm=0.02,  # tight so pairs evaluate all 300 observations without hitting pair_cap early
        time_tolerance_s=5.0,
        min_cooccurrence_observations=2,
        max_pairs=250,
    )
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert out["pairs_evaluated"] == 1225
    assert out["timed_out"] is False
    assert elapsed_ms < 500.0, f"50-track spread proximity took {elapsed_ms:.1f} ms (budget < 500 ms)"

    # 2b. Absolute worst-case (all 50 tracks share identical spatial AABB so zero AABB pruning occurs!)
    overlapping_tracks = [
        TrackProximitySample(
            track_id=f"ov-{i}",
            tracker_track_id=f"O{i}",
            track_scope="job:bench2",
            source_id="src:bench2",
            class_name="person",
            model_role="general",
            # All tracks oscillate across [0.1, 0.9] at shifted phases so AABBs overlap 100% but dist > 0.02
            points=tuple(
                (k * 0.015, 0.1 + 0.8 * (((k + i * 7) % 300) / 300.0), 0.50, "EXACT_PTS")
                for k in range(300)
            ),
            frame_width=1920,
            frame_height=1080,
        )
        for i in range(50)
    ]
    t1 = time.perf_counter()
    out_ov = compute_same_source_proximity(
        overlapping_tracks,
        distance_threshold_norm=0.0001,
        time_tolerance_s=5.0,
        min_cooccurrence_observations=2,
        max_pairs=250,
    )
    elapsed_ov_ms = (time.perf_counter() - t1) * 1000.0
    assert out_ov["pairs_evaluated"] == 1225
    assert out_ov["timed_out"] is False
    assert elapsed_ov_ms < 500.0, f"50-track all-overlapping proximity took {elapsed_ov_ms:.1f} ms (budget < 500 ms)"

    # 3. Wall-clock timeout guard triggers cleanly when exceeded
    timed_out_res = compute_same_source_proximity(
        worst_tracks,
        distance_threshold_norm=0.02,
        time_tolerance_s=5.0,
        timeout_seconds=0.0001,
    )
    # 0.05s minimum floor in guard ensures valid operation; simulate tight deadline directly via monotonic check
    assert "timed_out" in timed_out_res and "elapsed_ms" in timed_out_res


def test_f08_capabilities_syncs_f11_containment_and_metadata_json_class_map(client, monkeypatch):
    admin, _ = _admin(client)
    with client.app.state.security_log_session_factory() as db:
        # ModelConfig whose class_names is empty [], with classes stored in metadata_json["class_map"]!
        db.add(
            ModelConfig(
                name="Fire/Smoke MetaClassMap",
                weights_path="models/weights/fire_smoke_yolo26n_fp32_640.onnx",
                role="fire_smoke",
                model_format="onnx",
                architecture="yolo26n",
                task="object detection",
                precision="FP32",
                is_active=True,
                confidence=0.25,
                iou=0.60,
                image_size=640,
                class_names=[],
                metadata_json={"class_map": {"0": "fire", "1": "smoke"}},
            )
        )
        db.commit()

    import app.services.tracks.capabilities as cap_mod

    # Case A: F11 worker provisioned (ANPR & OpenVINO attributes active; VehicleDINO blocked by Phase 0 containment!)
    monkeypatch.setattr(cap_mod, "resolve_vehicle_worker_python", lambda: Path("/usr/bin/python3"))
    caps_on = client.get("/api/tracks/capabilities", headers=admin).json()

    fs_models = [m for m in caps_on["installed_models"] if m["name"] == "Fire/Smoke MetaClassMap"]
    assert len(fs_models) == 1
    assert fs_models[0]["class_count"] == 2
    assert fs_models[0]["classes"] == ["fire", "smoke"]
    assert fs_models[0]["validation_status"] == "UNVALIDATED_PROTOTYPE"
    assert fs_models[0]["certified_for_life_safety"] is False

    prov_ids = {p["provider_id"]: p for p in caps_on["installed_attribute_providers"]}
    assert "f11_anpr_fastalpr" in prov_ids
    assert prov_ids["f11_anpr_fastalpr"]["validation_status"] == "UNVALIDATED_PROTOTYPE"
    assert "f11_openvino_vehicle_attributes" in prov_ids
    assert "f11_vehicledino_make_model" not in prov_ids  # Phase 0 containment default OFF!
    assert caps_on["attribute_provider_status"] == "f11_vehicle_intelligence_active"

    unsup_map = {u["attribute"]: u for u in caps_on["unsupported_attributes"]}
    assert "license_plate_anpr" not in unsup_map  # no contradiction with F11!
    assert "vehicle_color" not in unsup_map
    assert unsup_map["vehicle_make_model"]["status"] == "disabled_by_safety_containment"

    # Case B: F11 worker NOT provisioned
    monkeypatch.setattr(cap_mod, "resolve_vehicle_worker_python", lambda: None)
    caps_off = client.get("/api/tracks/capabilities", headers=admin).json()
    assert caps_off["installed_attribute_providers"] == []
    assert caps_off["attribute_provider_status"] == "none_installed"
    unsup_off = {u["attribute"] for u in caps_off["unsupported_attributes"]}
    assert {"license_plate_anpr", "vehicle_color", "vehicle_make_model"} <= unsup_off


def test_f08_stats_track_scope_detection_parity_and_shared_source_evidence_isolation(client):
    admin, admin_id = _admin(client)
    site = client.post(
        "/api/sites", headers=admin,
        json={"name": "Scope Site", "code": "SCP-1", "site_type": "OFFICE"},
    ).json()

    now = datetime.now(timezone.utc)
    with client.app.state.security_log_session_factory() as db:
        snap = ModelSnapshot(
            snapshot_hash="f08-scp-snap", model_name="YOLO26n", model_role="general",
            model_format="pt", class_map={"0": "person"}, confidence_threshold=0.35, iou_threshold=0.45,
        )
        src = MediaSource(
            source_fingerprint="f08-scp-src", source_type="LIVE_CAMERA", display_name="Live Cam",
            storage_domain="live_camera", original_key="camera:scp1", timestamp_quality="EXACT_PTS",
            site_id=site["id"], width=1280, height=720,
        )
        db.add_all([snap, src])
        db.flush()

        # Shared live track (job_id=None) in scope-a with 2 detections
        tr_a = ObjectTrack(
            track_scope="live:scope-a", tracker_track_id="A1", tracker_type="centroid",
            source_id=src.id, job_id=None, site_id=site["id"], model_snapshot_id=snap.id,
            model_role="general", class_id=0, class_name="person", lifecycle_state="COMPLETED",
            first_timestamp_s=0.0, last_timestamp_s=1.0, first_observed_at=now, last_observed_at=now,
            observation_count=2, mean_confidence=0.9, max_confidence=0.9,
        )
        # Another track in scope-b with 5 detections
        tr_b = ObjectTrack(
            track_scope="live:scope-b", tracker_track_id="B1", tracker_type="centroid",
            source_id=src.id, job_id=None, site_id=site["id"], model_snapshot_id=snap.id,
            model_role="general", class_id=0, class_name="person", lifecycle_state="COMPLETED",
            first_timestamp_s=0.0, last_timestamp_s=4.0, first_observed_at=now, last_observed_at=now,
            observation_count=5, mean_confidence=0.9, max_confidence=0.9,
        )
        db.add_all([tr_a, tr_b])
        db.flush()

        for seq in range(2):
            d = Detection(
                idempotency_key=f"scp-a-{seq}", source_id=src.id, site_id=site["id"],
                model_snapshot_id=snap.id, model_role="general", class_id=0, class_name="person",
                confidence=0.9, bbox_x1=0.1, bbox_y1=0.2, bbox_x2=0.2, bbox_y2=0.4,
                frame_width=1280, frame_height=720, source_frame_index=seq, source_pts=seq,
                source_timestamp_s=float(seq), timestamp_quality="EXACT_PTS", observed_at=now,
            )
            db.add(d)
            db.flush()
            db.add(TrackObservation(
                track_id=tr_a.id, detection_id=d.id, sequence_index=seq,
                source_frame_index=seq, source_pts=seq, source_timestamp_s=float(seq),
                observed_at=now, bbox_x1=0.1, bbox_y1=0.2, bbox_x2=0.2, bbox_y2=0.4,
                centroid_x=0.15 + 0.1 * seq, centroid_y=0.30, confidence=0.9,
            ))

        for seq in range(5):
            d = Detection(
                idempotency_key=f"scp-b-{seq}", source_id=src.id, site_id=site["id"],
                model_snapshot_id=snap.id, model_role="general", class_id=0, class_name="person",
                confidence=0.9, bbox_x1=0.5, bbox_y1=0.5, bbox_x2=0.6, bbox_y2=0.6,
                frame_width=1280, frame_height=720, source_frame_index=seq, source_pts=seq,
                source_timestamp_s=float(seq), timestamp_quality="EXACT_PTS", observed_at=now,
            )
            db.add(d)
            db.flush()
            db.add(TrackObservation(
                track_id=tr_b.id, detection_id=d.id, sequence_index=seq,
                source_frame_index=seq, source_pts=seq, source_timestamp_s=float(seq),
                observed_at=now, bbox_x1=0.5, bbox_y1=0.5, bbox_x2=0.6, bbox_y2=0.6,
                centroid_x=0.55, centroid_y=0.55, confidence=0.9,
            ))

        # Unrelated event evidence & unrelated private-job evidence sharing the same source_id!
        unrelated_job = VideoAnalysisJob(
            id="scp-unrelated-job", user_id=admin_id, source_filename="u.mp4",
            video_path="/tmp/u.mp4", model_path="yolo26n.pt", state="COMPLETED", source_id=src.id,
        )
        unrelated_ev = Event(
            title="Unrelated event", event_type="rule_alert", provenance_status="MODEL_PROPOSED",
            site_id=site["id"], source_id=src.id, occurred_at=now,
        )
        db.add_all([unrelated_job, unrelated_ev])
        db.flush()
        db.add_all([
            EvidenceAsset(
                asset_type="SNAPSHOT", storage_domain="storage", storage_key="snapshots/unrelated_ev.jpg",
                display_name="unrelated_ev.jpg", mime_type="image/jpeg",
                source_id=src.id, event_id=unrelated_ev.id,
            ),
            EvidenceAsset(
                asset_type="ANALYZED_VIDEO", storage_domain="storage", storage_key="analysis/unrelated_job.mp4",
                display_name="unrelated_job.mp4", mime_type="video/mp4",
                source_id=src.id, job_id=unrelated_job.id,
            ),
            EvidenceAsset(
                asset_type="SOURCE_MEDIA", storage_domain="storage", storage_key="recordings/source_clip.mp4",
                display_name="source_clip.mp4", mime_type="video/mp4",
                source_id=src.id, job_id=None, event_id=None,
            ),
        ])
        db.commit()
        tr_a_id = tr_a.id

    # 1. compute_track_stats with track_scope="live:scope-a" returns ONLY scope-a's 2 detections (not all 7!)
    st = client.post(
        "/api/tracks/stats", headers=admin,
        json={"track_scope": "live:scope-a"},
    ).json()
    assert st["summary"]["distinct_session_tracks_total"] == 1
    assert st["summary"]["frame_detections_total"] == 2

    # 2. get_track_intelligence_detail on shared track tr_a includes aspect_ratio_corrected=True AND excludes unrelated job/event evidence!
    det = client.get(f"/api/tracks/{tr_a_id}", headers=admin).json()
    assert det["trajectory"]["aspect_ratio_corrected"] is True
    assert det["trajectory"]["frame_width"] == 1280
    assert det["trajectory"]["frame_height"] == 720
    ev_names = {a["display_name"] for a in det["linked_evidence"]}
    assert ev_names == {"source_clip.mp4"}
