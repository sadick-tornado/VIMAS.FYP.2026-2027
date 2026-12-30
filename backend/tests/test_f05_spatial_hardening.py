"""Regression tests for VIMAS-AUD-FNC-006 (F05 Spatial Analytics Hardening).

Verifies:
1. Empty live frames keep healthy cameras ``EVALUATING`` with ``occupancy_available=True``
   and ``current_occupancy=0`` (never freezing at prior count or falsely going ``STALE``),
   and monotonic timestamps remain immune to NTP wall-clock jumps.
2. 3-point trajectories stepping inside ``[-dead_band, +dead_band]`` retain
   ``last_non_deadband_anchor`` and trigger ``LINE_CROSSING`` 100% cleanly on opposite-side
   exit (while jitter returning to the same side emits 0 crossings).
3. ``SpatialAnalyticsEngine`` keeps ``tracked_entries``, ``cooldown_entries``, and
   ``unique_tracks_memory_entries`` strictly bounded across 100,000 synthetic observations
   while reporting exact ``unique_track_count``.
4. ``LiveSpatialAnalyticsCoordinator`` invalidation epoch prevents stale DB reads from
   overwriting cache after a concurrent ``invalidate_region``.
5. ``evaluate_recorded_job_analytics`` skips ``SUPERSEDED`` tracks cleanly.
6. ``persist_live_analytics_events`` links live F05 events to canonical ``MediaSource``,
   ``EventTrack``, ``EventDetection``, and snapshot ``EvidenceAsset``.
7. ``PATCH /api/analytics/regions/{id}`` requires ``expected_config_version`` (409 when
   omitted or stale) and ``GET /api/analytics/meta`` handles null ``metadata_json`` safely.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import select

from app.database.models import (
    Camera,
    CameraAnalyticsRegion,
    Detection,
    Event,
    EventDetection,
    EventTrack,
    EvidenceAsset,
    MediaSource,
    ModelConfig,
    ModelSnapshot,
    ObjectTrack,
    TrackObservation,
    User,
    VideoAnalysisJob,
)
from app.database.session import get_db
from app.services.analytics.engine import (
    AnalyticsEventType,
    RegionEvalState,
    RegionRuleSpec,
    SpatialAnalyticsEngine,
    SpatialObservation,
)
from app.services.analytics.geometry import GeometryType, LineDirectionPolicy
from app.services.analytics.regions import region_to_rule_spec
from app.services.analytics.service import (
    LiveSpatialAnalyticsCoordinator,
    evaluate_recorded_job_analytics,
    persist_live_analytics_events,
)
from app.services.observations.timestamps import TimestampQuality

ADMIN_PW = "Fnc006Admin!Pass#2026"


def _login_admin(client) -> dict[str, str]:
    reg = client.post(
        "/api/auth/register",
        json={
            "name": "FNC006 Admin",
            "email": "fnc006-admin@example.com",
            "password": ADMIN_PW,
            "role": "admin",
        },
    )
    assert reg.status_code in (200, 201), reg.text
    return {"Authorization": f"Bearer {reg.json()['access_token']}"}


def _seed_site_cam(client, headers):
    s = client.post(
        "/api/sites",
        headers=headers,
        json={"name": "Spatial Site", "code": "SP-01", "site_type": "WAREHOUSE"},
    ).json()
    c = client.post(
        "/api/camera-inventory",
        headers=headers,
        json={
            "site_id": s["id"],
            "code": "SP-CAM-1",
            "name": "Bay Cam",
            "purpose": "PERIMETER",
            "camera_type": "FIXED",
        },
    ).json()
    return s, c


def test_empty_live_frames_decay_occupancy_without_stale_and_monotonic_immunity(client):
    h = _login_admin(client)
    _, c = _seed_site_cam(client, h)
    reg_resp = client.post(
        "/api/analytics/regions",
        headers=h,
        json={
            "camera_inventory_id": c["id"],
            "name": "Empty Bay",
            "geometry_type": "POLYGON",
            "geometry": {"points": [[0.2, 0.2], [0.8, 0.2], [0.8, 0.8], [0.2, 0.8]]},
            "rule_config": {
                "enabled_rules": ["occupancy", "entry", "exit", "dwell"],
                "eligible_classes": ["person"],
                "debounce_observations": 1,
                "stale_timeout_seconds": 3.0,
                "dwell_threshold_seconds": 5.0,
            },
        },
    )
    assert reg_resp.status_code == 201, reg_resp.text
    reg_id = reg_resp.json()["id"]

    db_gen = client.app.dependency_overrides[get_db]()
    db = next(db_gen)
    try:
        reg_row = db.get(CameraAnalyticsRegion, reg_id)
        assert reg_row is not None
        spec = region_to_rule_spec(reg_row)

        coord = LiveSpatialAnalyticsCoordinator()
        now_utc = datetime.now(timezone.utc)
        mono = 1000.0

        # 1. Empty live frame from start -> EVALUATING, occupancy_available=True, current_occupancy=0
        coord.process_live_frame(
            db,
            camera_inventory_id=c["id"],
            session_id="s1",
            observed_at=now_utc,
            frame_sequence=1,
            normalized_detections=[],
            monotonic_s=mono,
        )
        snap0 = coord.get_live_region_snapshot(c["id"], spec, current_monotonic_s=mono + 0.5)
        assert snap0["evaluation_state"] == RegionEvalState.EVALUATING.value
        assert snap0["occupancy_available"] is True
        assert snap0["current_occupancy"] == 0

        # 2. Person enters -> occupancy becomes 1; wall clock jumps BACKWARDS 1 hour (NTP step)
        # while monotonic advances in continuous 2s ticks (+6s total >= 5s threshold) -> dwell fires cleanly!
        coord.process_live_frame(
            db,
            camera_inventory_id=c["id"],
            session_id="s1",
            observed_at=now_utc + timedelta(seconds=1),
            frame_sequence=2,
            normalized_detections=[
                {"tracking_id": "p1", "class_name": "person", "confidence": 0.9, "bbox": {"x1": 0.4, "y1": 0.4, "x2": 0.5, "y2": 0.5}}
            ],
            monotonic_s=mono + 1.0,
        )
        snap1 = coord.get_live_region_snapshot(c["id"], spec, current_monotonic_s=mono + 1.5)
        assert snap1["current_occupancy"] == 1

        for idx, dt_s in enumerate((3.0, 5.0), start=3):
            coord.process_live_frame(
                db,
                camera_inventory_id=c["id"],
                session_id="s1",
                observed_at=now_utc - timedelta(hours=1) + timedelta(seconds=dt_s),  # simulated NTP backward jump!
                frame_sequence=idx,
                normalized_detections=[
                    {"tracking_id": "p1", "class_name": "person", "confidence": 0.9, "bbox": {"x1": 0.4, "y1": 0.4, "x2": 0.5, "y2": 0.5}}
                ],
                monotonic_s=mono + dt_s,
            )

        dwell_ev = coord.process_live_frame(
            db,
            camera_inventory_id=c["id"],
            session_id="s1",
            observed_at=now_utc - timedelta(hours=1) + timedelta(seconds=7),  # still 1h behind wall clock!
            frame_sequence=5,
            normalized_detections=[
                {"tracking_id": "p1", "class_name": "person", "confidence": 0.9, "bbox": {"x1": 0.4, "y1": 0.4, "x2": 0.5, "y2": 0.5}}
            ],
            monotonic_s=mono + 7.0,  # +6.0s monotonic dwell >= 5.0s threshold
        )
        assert any(e.event_type == AnalyticsEventType.DWELL_THRESHOLD for e in dwell_ev)

        # 3. Empty frames arrive past stale_timeout_seconds (3s) -> departed track expires to 0 WITHOUT STALE!
        coord.process_live_frame(
            db,
            camera_inventory_id=c["id"],
            session_id="s1",
            observed_at=now_utc + timedelta(seconds=12),
            frame_sequence=4,
            normalized_detections=[],
            monotonic_s=mono + 12.0,
        )
        snap2 = coord.get_live_region_snapshot(c["id"], spec, current_monotonic_s=mono + 12.5)
        assert snap2["evaluation_state"] == RegionEvalState.EVALUATING.value
        assert snap2["occupancy_available"] is True
        assert snap2["current_occupancy"] == 0
    finally:
        db_gen.close()


def test_deadband_three_point_line_crossing_and_same_side_jitter():
    engine = SpatialAnalyticsEngine()
    line_rule = RegionRuleSpec(
        region_id="line-db-1",
        region_name="Gate Line",
        camera_inventory_id="cam-1",
        site_id="s1",
        area_id=None,
        site_zone_id=None,
        geometry_type=GeometryType.LINE,
        points=((0.2, 0.5), (0.8, 0.5)),
        config_version=1,
        enabled=True,
        enabled_rules=frozenset({"line_crossing"}),
        eligible_classes=frozenset({"person"}),
        line_direction=LineDirectionPolicy.BOTH,
        line_dead_band=0.02,
        cooldown_seconds=5.0,
    )
    t0 = datetime(2026, 12, 29, 10, 0, tzinfo=timezone.utc)

    def _obs(tk: str, ts: float, y: float) -> SpatialObservation:
        return SpatialObservation(
            source_key="src-1",
            track_key=tk,
            class_name="person",
            confidence=0.95,
            bbox_x1=0.45,
            bbox_y1=max(0.0, y - 0.08),
            bbox_x2=0.55,
            bbox_y2=y,
            timestamp_s=ts,
            observed_at=t0 + timedelta(seconds=ts),
            timestamp_quality=TimestampQuality.EXACT_PTS.value,
        )

    # 3-point crossing stepping directly inside [-0.02, +0.02] dead-band at y=0.505 -> MUST fire on exit!
    e1 = engine.process_observation(_obs("tr-cross", 1.0, 0.40), line_rule)
    e2 = engine.process_observation(_obs("tr-cross", 2.0, 0.505), line_rule)  # inside dead-band
    e3 = engine.process_observation(_obs("tr-cross", 3.0, 0.60), line_rule)
    assert e1 == [] and e2 == []
    assert [e.event_type for e in e3] == [AnalyticsEventType.LINE_CROSSING]
    assert e3[0].crossing_direction == "A_TO_B"

    # Jitter stepping into dead-band and returning to Side A -> MUST NOT fire!
    j1 = engine.process_observation(_obs("tr-jitter", 1.0, 0.40), line_rule)
    j2 = engine.process_observation(_obs("tr-jitter", 2.0, 0.505), line_rule)
    j3 = engine.process_observation(_obs("tr-jitter", 3.0, 0.41), line_rule)
    assert j1 == [] and j2 == [] and j3 == []


def test_spatial_engine_memory_bounded_over_100k_observations():
    engine = SpatialAnalyticsEngine(
        max_tracks_per_source=128,
        max_cooldown_entries=512,
        max_unique_tracks_memory=256,
    )
    poly_rule = RegionRuleSpec(
        region_id="reg-mem",
        region_name="Stress Zone",
        camera_inventory_id="cam-1",
        site_id="s1",
        area_id=None,
        site_zone_id=None,
        geometry_type=GeometryType.POLYGON,
        points=((0.1, 0.1), (0.9, 0.1), (0.9, 0.9), (0.1, 0.9)),
        config_version=1,
        enabled=True,
        enabled_rules=frozenset({"occupancy", "entry"}),
        eligible_classes=frozenset({"person"}),
        debounce_observations=1,
        cooldown_seconds=5.0,
    )
    t0 = datetime(2026, 12, 29, 10, 0, tzinfo=timezone.utc)

    # 100,000 observations across 50,000 unique tracks (2 obs each: outside -> inside)
    for idx in range(50_000):
        ts1 = float(idx) * 0.2
        ts2 = ts1 + 0.1
        tk = f"t-{idx}"
        engine.process_observation(
            SpatialObservation(
                source_key="stress",
                track_key=tk,
                class_name="person",
                confidence=0.9,
                bbox_x1=0.01,
                bbox_y1=0.01,
                bbox_x2=0.05,
                bbox_y2=0.05,
                timestamp_s=ts1,
                observed_at=t0 + timedelta(seconds=ts1),
                timestamp_quality=TimestampQuality.EXACT_PTS.value,
            ),
            poly_rule,
        )
        engine.process_observation(
            SpatialObservation(
                source_key="stress",
                track_key=tk,
                class_name="person",
                confidence=0.9,
                bbox_x1=0.45,
                bbox_y1=0.45,
                bbox_x2=0.55,
                bbox_y2=0.55,
                timestamp_s=ts2,
                observed_at=t0 + timedelta(seconds=ts2),
                timestamp_quality=TimestampQuality.EXACT_PTS.value,
            ),
            poly_rule,
        )

    counts = engine.state_counts()
    assert counts["tracked_entries"] <= 128
    assert counts["cooldown_entries"] <= 512
    assert counts["unique_tracks_memory_entries"] <= 256
    snap = engine.get_region_snapshot("stress", poly_rule, current_timestamp_s=10_000.0)
    assert snap["unique_track_count"] == 50_000


def test_cache_invalidation_epoch_superseded_tracks_live_lineage_and_mandatory_version(client, tmp_path):
    h = _login_admin(client)
    s, c = _seed_site_cam(client, h)
    reg = client.post(
        "/api/analytics/regions",
        headers=h,
        json={
            "camera_inventory_id": c["id"],
            "name": "Lineage Bay",
            "geometry_type": "POLYGON",
            "geometry": {"points": [[0.2, 0.2], [0.8, 0.2], [0.8, 0.8], [0.2, 0.8]]},
            "rule_config": {
                "enabled_rules": ["occupancy", "entry"],
                "eligible_classes": ["person"],
                "debounce_observations": 1,
            },
        },
    ).json()

    # 1. PATCH active region WITHOUT expected_config_version returns 409 Conflict
    r_no_ver = client.patch(f"/api/analytics/regions/{reg['id']}", headers=h, json={"name": "Bypass Attempt"})
    assert r_no_ver.status_code == 409, r_no_ver.text
    r_ok_ver = client.patch(
        f"/api/analytics/regions/{reg['id']}",
        headers=h,
        json={"expected_config_version": 1, "name": "Lineage Bay v2"},
    )
    assert r_ok_ver.status_code == 200 and r_ok_ver.json()["config_version"] == 2

    # 2. /api/analytics/meta handles null metadata_json safely
    db_gen = client.app.dependency_overrides[get_db]()
    db = next(db_gen)
    try:
        db.add(
            ModelConfig(
                name="Null Meta Model",
                role="general",
                weights_path="/tmp/null-meta.onnx",
                confidence=0.35,
                iou=0.45,
                image_size=640,
                device="cpu",
                metadata_json=None,  # type: ignore[arg-type]
                is_active=False,
            )
        )
        db.commit()
    finally:
        db_gen.close()

    r_meta = client.get("/api/analytics/meta", headers=h)
    assert r_meta.status_code == 200, r_meta.text

    # 3. Cache invalidation epoch prevents stale DB result from repopulating cache
    coord = LiveSpatialAnalyticsCoordinator()

    class _RacingSession:
        def scalars(self, _stmt):
            # Simulate concurrent invalidate_region while DB query is in flight!
            coord.invalidate_region(c["id"], reg["id"])

            class _Res:
                def all(self):
                    return []

            return _Res()

    coord._load_rules_cached(_RacingSession(), c["id"])  # type: ignore[arg-type]
    assert c["id"] not in coord._rule_cache

    # 4. SUPERSEDED tracks skipped in evaluate_recorded_job_analytics & live F05 lineage persists source/tracks/dets/snapshot
    db_gen = client.app.dependency_overrides[get_db]()
    db = next(db_gen)
    try:
        ms = MediaSource(
            source_fingerprint="fnc006-superseded-fp",
            source_type="UPLOADED_VIDEO",
            display_name="superseded.mp4",
            storage_domain="storage",
            original_key="uploads/superseded.mp4",
            width=640,
            height=480,
            timestamp_quality="EXACT_PTS",
            site_id=s["id"],
            camera_inventory_id=c["id"],
        )
        snap = ModelSnapshot(
            snapshot_hash="fnc006-snap-hash",
            model_name="gen",
            model_role="general",
            task="detect",
            model_format="onnx",
            precision="fp32",
            class_map={"0": "person"},
            input_size=640,
            confidence_threshold=0.35,
            iou_threshold=0.45,
        )
        admin_user = db.scalar(select(User).limit(1))
        assert admin_user is not None
        job = VideoAnalysisJob(
            id="job-superseded-1",
            user_id=admin_user.id,
            source_filename="superseded.mp4",
            video_path="/tmp/superseded.mp4",
            original_video_path="/tmp/superseded.mp4",
            effective_processing_path="/tmp/superseded.mp4",
            model_path="/tmp/gen.onnx",
            state="COMPLETED",
            site_id=s["id"],
            camera_inventory_id=c["id"],
        )
        db.add_all([ms, snap, job])
        db.flush()
        job.source_id = ms.id

        tr_sup = ObjectTrack(
            track_scope=f"job:{job.id}",
            tracker_track_id="sup-1",
            tracker_type="centroid",
            source_id=ms.id,
            job_id=job.id,
            model_snapshot_id=snap.id,
            model_role="general",
            class_id=0,
            class_name="person",
            lifecycle_state="SUPERSEDED",
        )
        db.add(tr_sup)
        db.flush()
        now = datetime.now(timezone.utc)
        for seq, (ts, y) in enumerate([(1.0, 0.1), (2.0, 0.5)]):
            d = Detection(
                source_id=ms.id,
                job_id=job.id,
                model_snapshot_id=snap.id,
                model_role="general",
                site_id=s["id"],
                camera_inventory_id=c["id"],
                source_frame_index=seq,
                source_timestamp_s=ts,
                timestamp_quality="EXACT_PTS",
                observed_at=now + timedelta(seconds=ts),
                class_id=0,
                class_name="person",
                confidence=0.9,
                bbox_x1=0.45,
                bbox_y1=max(0.0, y - 0.05),
                bbox_x2=0.55,
                bbox_y2=y,
                frame_width=640,
                frame_height=480,
                idempotency_key=f"sup-det-{seq}",
            )
            db.add(d)
            db.flush()
            db.add(
                TrackObservation(
                    track_id=tr_sup.id,
                    detection_id=d.id,
                    sequence_index=seq,
                    source_frame_index=seq,
                    source_timestamp_s=ts,
                    observed_at=d.observed_at,
                    bbox_x1=d.bbox_x1,
                    bbox_y1=d.bbox_y1,
                    bbox_x2=d.bbox_x2,
                    bbox_y2=d.bbox_y2,
                    centroid_x=0.5,
                    centroid_y=y,
                    confidence=0.9,
                )
            )
        db.commit()

        rec_res = evaluate_recorded_job_analytics(db, job=job)
        assert rec_res["observations_evaluated"] == 0
        assert rec_res["events_created"] == 0

        # Now verify persist_live_analytics_events attaches MediaSource, EventTrack, EventDetection, EvidenceAsset
        rt_cam = Camera(
            name="Live Lineage Cam",
            source_type="webcam",
            source_uri="0",
            site_id=s["id"],
            camera_inventory_id=c["id"],
            enabled=True,
        )
        db.add(rt_cam)
        db.commit()

        coord2 = LiveSpatialAnalyticsCoordinator()
        dets_out = [{"tracking_id": "t1", "class_id": 0, "class_name": "person", "confidence": 0.92, "source_model": "general", "bbox": {"x1": 0.05, "y1": 0.05, "x2": 0.1, "y2": 0.1}}]
        dets_in = [{"tracking_id": "t1", "class_id": 0, "class_name": "person", "confidence": 0.92, "source_model": "general", "bbox": {"x1": 0.45, "y1": 0.45, "x2": 0.55, "y2": 0.55}}]
        coord2.process_live_frame(db, camera_inventory_id=c["id"], session_id="live-s1", observed_at=now, frame_sequence=1, normalized_detections=dets_out, monotonic_s=500.0)
        derived = coord2.process_live_frame(db, camera_inventory_id=c["id"], session_id="live-s1", observed_at=now + timedelta(seconds=1), frame_sequence=2, normalized_detections=dets_in, monotonic_s=501.0)
        assert len(derived) == 1

        from app.core.config import settings as app_settings

        snap_dir = app_settings.storage_dir / "snapshots"
        snap_dir.mkdir(parents=True, exist_ok=True)
        snap_file = snap_dir / "live_f05_test.jpg"
        snap_file.write_bytes(b"\xff\xd8\xff\xe0fake-jpeg\xff\xd9")

        persisted = persist_live_analytics_events(
            db,
            camera=rt_cam,
            session_id="live-s1",
            frame_sequence=2,
            frame_width=640,
            frame_height=480,
            observed_at=now + timedelta(seconds=1),
            normalized_detections=dets_in,
            general_model_cfg={"id": None, "name": "LiveGen", "role": "general", "weights_path": "gen.onnx", "confidence": 0.35, "iou": 0.45, "image_size": 640},
            fire_model_cfg=None,
            derived_events=derived,
            snapshot_file=snap_file,
        )
        db.commit()
        assert len(persisted) == 1
        ev = persisted[0]
        assert ev.source_id is not None
        assert ev.snapshot_path == str(snap_file)
        assert db.scalar(select(EventTrack).where(EventTrack.event_id == ev.id)) is not None
        assert db.scalar(select(EventDetection).where(EventDetection.event_id == ev.id)) is not None
        assert db.scalar(select(EvidenceAsset).where(EvidenceAsset.event_id == ev.id)) is not None
    finally:
        db_gen.close()
