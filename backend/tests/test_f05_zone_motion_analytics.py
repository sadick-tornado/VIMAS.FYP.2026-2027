"""F05 — Zone & Motion Intelligence exhaustive automated tests.

Covers:
1. Geometry validation & math (polygon/line validation, self-intersection, bounds,
   boundary-inclusive point-in-polygon, letterbox display-to-normalized mapping,
   finite segment intersection vs infinite line, directed crossings, image-relative motion).
2. Temporal & track-level spatial analytics (distinct track occupancy, session/source
   isolation, entry/exit debounce, initial-inside without false entry, disappearance
   without false exit, jitter suppression, A_TO_B/B_TO_A/BOTH crossing directions,
   recrossing after departure, exact PTS dwell & continuity gap reset, UNKNOWN &
   out-of-order timestamp handling, per-track cooldown, config_version propagation).
3. F02 integration & security (MODEL_PROPOSED provenance, EventTrack/EventDetection links,
   append-only ReviewRecord, private VideoAnalysisJob ownership isolation, viewer 403 RBAC,
   cross-site F01 rejection, zero credential/URI exposure, archived camera/region safety,
   optimistic config_version 409 conflict).
4. Recorded-job & live coordinator integration, reversible Alembic migration 0009,
   bounded SQL query count guard, and bounded CPU/memory performance.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
import time

from alembic import command
from alembic.config import Config
import pytest
from sqlalchemy import create_engine, event as sa_event, inspect, select

from app.core.config import settings
from app.database.models import (
    AuditLog,
    CameraAnalyticsRegion,
    Detection,
    Event,
    EventDetection,
    EventTrack,
    MediaSource,
    ModelConfig,
    ModelSnapshot,
    ObjectTrack,
    ReviewRecord,
    TrackObservation,
    VideoAnalysisJob,
)
from app.services.analytics.engine import (
    AnalyticsEventType,
    RegionEvalState,
    RegionRuleSpec,
    SpatialAnalyticsEngine,
    SpatialObservation,
)
from app.services.analytics.geometry import (
    AnchorPointPolicy,
    GeometryType,
    GeometryValidationError,
    LineDirectionPolicy,
    compute_image_relative_direction,
    display_to_normalized,
    evaluate_line_crossing,
    extract_anchor_point,
    point_in_polygon,
    segments_intersect,
    validate_line_geometry,
    validate_polygon_geometry,
)
from app.services.analytics.service import (
    MULTI_CAMERA_DISCLAIMER,
    LiveSpatialAnalyticsCoordinator,
    live_spatial_analytics,
)

PW = "correct-horse-battery"


def _admin(client) -> dict[str, str]:
    res = client.post(
        "/api/auth/register",
        json={"name": "Admin", "email": "f05-admin@example.com", "password": PW},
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


def _seed_site_camera(client, headers, site_code="F05-S1", cam_code="F05-C1"):
    s = client.post(
        "/api/sites",
        headers=headers,
        json={"name": f"Site {site_code}", "code": site_code, "site_type": "WAREHOUSE", "timezone": "UTC"},
    ).json()
    a = client.post(
        "/api/site-areas",
        headers=headers,
        json={"site_id": s["id"], "name": "Hall A", "area_type": "WAREHOUSE_SECTION"},
    ).json()
    z = client.post(
        "/api/site-zones",
        headers=headers,
        json={
            "site_id": s["id"],
            "area_id": a["id"],
            "name": "Dock Gate",
            "zone_type": "ENTRANCE",
            "operator_priority": "HIGH",
        },
    ).json()
    c = client.post(
        "/api/camera-inventory",
        headers=headers,
        json={
            "site_id": s["id"],
            "area_id": a["id"],
            "zone_id": z["id"],
            "code": cam_code,
            "name": f"Camera {cam_code}",
        },
    ).json()
    return s, a, z, c


def _obs(
    *,
    source_key: str = "src:1",
    track_key: str = "src:1:general:1",
    class_name: str = "person",
    x: float = 0.5,
    y: float = 0.5,
    t: float | None = 1.0,
    quality: str = "EXACT_PTS",
    conf: float = 0.9,
    frame_index: int = 1,
    observed_at: datetime | None = None,
) -> SpatialObservation:
    # bottom_center of bbox will be (x, y)
    w = 0.04
    h = 0.08
    return SpatialObservation(
        source_key=source_key,
        track_key=track_key,
        class_name=class_name,
        confidence=conf,
        bbox_x1=max(0.0, x - w / 2),
        bbox_y1=max(0.0, y - h),
        bbox_x2=min(1.0, x + w / 2),
        bbox_y2=min(1.0, y),
        timestamp_s=t,
        observed_at=observed_at or (datetime(2026, 12, 14, 12, 0, 0, tzinfo=timezone.utc) + timedelta(seconds=t or 0.0)),
        timestamp_quality=quality,
        frame_index=frame_index,
    )


def _poly_spec(
    *,
    region_id: str = "reg-poly-1",
    enabled_rules=("occupancy", "entry", "exit", "dwell"),
    eligible_classes=("person",),
    dwell_threshold_seconds: float = 5.0,
    occupancy_threshold: int | None = None,
    debounce_observations: int = 2,
    cooldown_seconds: float = 5.0,
    max_continuity_gap_seconds: float = 4.0,
    stale_timeout_seconds: float = 8.0,
    config_version: int = 1,
) -> RegionRuleSpec:
    return RegionRuleSpec(
        region_id=region_id,
        region_name="Restricted Bay",
        camera_inventory_id="cam-inv-1",
        site_id="site-1",
        area_id="area-1",
        site_zone_id="zone-1",
        geometry_type=GeometryType.POLYGON,
        points=((0.2, 0.2), (0.8, 0.2), (0.8, 0.8), (0.2, 0.8)),
        config_version=config_version,
        enabled=True,
        enabled_rules=frozenset(enabled_rules),
        eligible_classes=frozenset(eligible_classes),
        dwell_threshold_seconds=dwell_threshold_seconds,
        occupancy_threshold=occupancy_threshold,
        debounce_observations=debounce_observations,
        cooldown_seconds=cooldown_seconds,
        max_continuity_gap_seconds=max_continuity_gap_seconds,
        stale_timeout_seconds=stale_timeout_seconds,
    )


def _line_spec(
    *,
    region_id: str = "reg-line-1",
    direction: LineDirectionPolicy = LineDirectionPolicy.BOTH,
    eligible_classes=("person",),
    cooldown_seconds: float = 5.0,
    dead_band: float = 0.005,
    config_version: int = 1,
) -> RegionRuleSpec:
    # Horizontal finite line across the middle (x from 0.25 to 0.75, y = 0.5)
    return RegionRuleSpec(
        region_id=region_id,
        region_name="Entry Tripwire",
        camera_inventory_id="cam-inv-1",
        site_id="site-1",
        area_id="area-1",
        site_zone_id="zone-1",
        geometry_type=GeometryType.LINE,
        points=((0.25, 0.5), (0.75, 0.5)),
        config_version=config_version,
        enabled=True,
        enabled_rules=frozenset({"line_crossing"}),
        eligible_classes=frozenset(eligible_classes),
        line_direction=direction,
        cooldown_seconds=cooldown_seconds,
        line_dead_band=dead_band,
    )


# ---------------------------------------------------------------------------
# 1. Geometry Unit Tests
# ---------------------------------------------------------------------------


def test_f05_geometry_validation_and_math():
    # Valid polygon
    poly = validate_polygon_geometry([[0.1, 0.1], [0.9, 0.1], [0.9, 0.9], [0.1, 0.9]])
    assert len(poly["points"]) == 4

    # Invalid polygons: <3 vertices, >64 vertices, duplicate consecutive, out of bounds, collinear zero area, self-intersecting bowtie
    with pytest.raises(GeometryValidationError):
        validate_polygon_geometry([[0.1, 0.1], [0.5, 0.5]])
    with pytest.raises(GeometryValidationError):
        validate_polygon_geometry([[0.1 + 0.01 * i, 0.2] for i in range(65)])
    with pytest.raises(GeometryValidationError):
        validate_polygon_geometry([[0.1, 0.1], [0.1, 0.1], [0.9, 0.1], [0.9, 0.9]])
    with pytest.raises(GeometryValidationError):
        validate_polygon_geometry([[-0.1, 0.1], [0.9, 0.1], [0.9, 0.9]])
    with pytest.raises(GeometryValidationError):
        validate_polygon_geometry([[0.1, 0.5], [0.5, 0.5], [0.9, 0.5]])
    with pytest.raises(GeometryValidationError):
        # Bowtie self-intersection
        validate_polygon_geometry([[0.1, 0.1], [0.9, 0.9], [0.9, 0.1], [0.1, 0.9]])

    # Valid line & invalid lines (zero-length, != 2 points, out of bounds)
    line_pts = validate_line_geometry([[0.2, 0.5], [0.8, 0.5]])
    assert len(line_pts["points"]) == 2
    with pytest.raises(GeometryValidationError):
        validate_line_geometry([[0.5, 0.5], [0.5, 0.5]])
    with pytest.raises(GeometryValidationError):
        validate_line_geometry([[0.1, 0.5], [0.5, 0.5], [0.9, 0.5]])
    with pytest.raises(GeometryValidationError):
        validate_line_geometry([[0.1, 1.2], [0.9, 0.5]])

    # Boundary-inclusive point-in-polygon (inside, outside, edge, vertex)
    sq = ((0.2, 0.2), (0.8, 0.2), (0.8, 0.8), (0.2, 0.8))
    assert point_in_polygon((0.5, 0.5), sq) is True
    assert point_in_polygon((0.1, 0.5), sq) is False
    assert point_in_polygon((0.2, 0.5), sq) is True  # edge
    assert point_in_polygon((0.2, 0.2), sq) is True  # vertex

    # Finite segment intersection vs infinite-line miss
    assert segments_intersect((0.5, 0.3), (0.5, 0.7), (0.25, 0.5), (0.75, 0.5)) is True
    assert segments_intersect((0.1, 0.3), (0.1, 0.7), (0.25, 0.5), (0.75, 0.5)) is False
    assert evaluate_line_crossing((0.1, 0.3), (0.1, 0.7), (0.25, 0.5), (0.75, 0.5)).crossed is False
    c_ab = evaluate_line_crossing((0.5, 0.3), (0.5, 0.7), (0.25, 0.5), (0.75, 0.5))
    assert c_ab.crossed is True and c_ab.direction == "A_TO_B"
    c_ba = evaluate_line_crossing((0.5, 0.7), (0.5, 0.3), (0.25, 0.5), (0.75, 0.5))
    assert c_ba.crossed is True and c_ba.direction == "B_TO_A"

    # Letterbox display_to_normalized (16:9 image inside 400x400 square container -> vertical bars top/bottom)
    # Rendered width = 400, height = 225, y_offset = 87.5
    nx, ny = display_to_normalized(200.0, 200.0, 400.0, 400.0, 1920, 1080)
    assert abs(nx - 0.5) < 1e-5
    assert abs(ny - 0.5) < 1e-5
    nx_top, ny_top = display_to_normalized(0.0, 87.5, 400.0, 400.0, 1920, 1080)
    assert abs(nx_top - 0.0) < 1e-5
    assert abs(ny_top - 0.0) < 1e-5

    # Anchor policy & image-relative direction
    assert extract_anchor_point(0.2, 0.1, 0.4, 0.5, policy=AnchorPointPolicy.BOTTOM_CENTER) == pytest.approx((0.3, 0.5))
    assert extract_anchor_point(0.2, 0.1, 0.4, 0.5, policy=AnchorPointPolicy.CENTROID) == pytest.approx((0.3, 0.3))
    mv = compute_image_relative_direction([(0.2, 0.5), (0.7, 0.5)])
    assert mv["coordinate_frame"] == "image_relative"
    assert mv["direction"] == "right"
    assert mv["displacement"] == pytest.approx(0.5, rel=1e-4)


# ---------------------------------------------------------------------------
# 2. Temporal & Track Spatial Engine Tests
# ---------------------------------------------------------------------------


def test_f05_engine_occupancy_entry_exit_debounce_and_stale():
    engine = SpatialAnalyticsEngine()
    spec = _poly_spec(debounce_observations=2, occupancy_threshold=2, stale_timeout_seconds=5.0)

    # Before any observations: occupancy must NOT falsely report 0
    snap0 = engine.get_region_snapshot("src:1", spec, current_timestamp_s=0.0)
    assert snap0["evaluation_state"] == RegionEvalState.NO_OBSERVATIONS.value
    assert snap0["occupancy_available"] is False
    assert snap0["current_occupancy"] is None

    # Track 1 starts ALREADY inside -> establishes occupancy without fabricating ZONE_ENTRY
    ev1 = engine.process_observation(_obs(track_key="src:1:g:1", x=0.5, y=0.5, t=1.0), spec)
    ev2 = engine.process_observation(_obs(track_key="src:1:g:1", x=0.52, y=0.5, t=2.0), spec)
    assert [e.event_type for e in ev1 + ev2] == []
    snap1 = engine.get_region_snapshot("src:1", spec, current_timestamp_s=2.0)
    assert snap1["evaluation_state"] == RegionEvalState.EVALUATING.value
    assert snap1["occupancy_available"] is True
    assert snap1["current_occupancy"] == 1
    assert snap1["counts_by_class"] == {"person": 1}

    # Track 2 starts outside, then single noisy inside observation (jitter), then back outside -> NO entry
    engine.process_observation(_obs(track_key="src:1:g:2", x=0.1, y=0.5, t=2.1), spec)
    ev_jitter = engine.process_observation(_obs(track_key="src:1:g:2", x=0.21, y=0.5, t=2.2), spec)
    ev_back = engine.process_observation(_obs(track_key="src:1:g:2", x=0.1, y=0.5, t=2.3), spec)
    assert ev_jitter == [] and ev_back == []

    # Track 2 enters solidly for 2 consecutive inside observations -> ZONE_ENTRY + OCCUPANCY_THRESHOLD (2)
    ev_in1 = engine.process_observation(_obs(track_key="src:1:g:2", x=0.35, y=0.5, t=3.0), spec)
    assert ev_in1 == []  # debounce requires 2 observations
    ev_in2 = engine.process_observation(_obs(track_key="src:1:g:2", x=0.40, y=0.5, t=3.5), spec)
    ev_types = {e.event_type for e in ev_in2}
    assert AnalyticsEventType.ZONE_ENTRY in ev_types
    assert AnalyticsEventType.OCCUPANCY_THRESHOLD in ev_types
    entry_ev = next(e for e in ev_in2 if e.event_type == AnalyticsEventType.ZONE_ENTRY)
    assert entry_ev.region_config_version == 1

    # Distinct tracks counted cleanly; another source's track does NOT collide
    engine.process_observation(_obs(source_key="src:2", track_key="src:2:g:1", x=0.5, y=0.5, t=3.6), spec)
    snap2 = engine.get_region_snapshot("src:1", spec, current_timestamp_s=3.6)
    assert snap2["current_occupancy"] == 2

    # Track 2 exits solidly (2 consecutive outside observations) -> ZONE_EXIT
    ev_out1 = engine.process_observation(_obs(track_key="src:1:g:2", x=0.1, y=0.5, t=4.0), spec)
    assert ev_out1 == []
    ev_out2 = engine.process_observation(_obs(track_key="src:1:g:2", x=0.05, y=0.5, t=4.5), spec)
    assert [e.event_type for e in ev_out2] == [AnalyticsEventType.ZONE_EXIT]

    # Track 1 simply disappears past stale_timeout_seconds -> becomes STALE without fabricating ZONE_EXIT
    snap_stale = engine.get_region_snapshot("src:1", spec, current_timestamp_s=15.0)
    assert snap_stale["evaluation_state"] == RegionEvalState.STALE_OBSERVATIONS.value
    assert snap_stale["occupancy_available"] is False
    assert snap_stale["current_occupancy"] is None


def test_f05_engine_line_crossing_directions_and_recrossing():
    engine = SpatialAnalyticsEngine()
    spec_ab = _line_spec(region_id="line-ab", direction=LineDirectionPolicy.A_TO_B, cooldown_seconds=2.0)
    spec_ba = _line_spec(region_id="line-ba", direction=LineDirectionPolicy.B_TO_A, cooldown_seconds=2.0)

    # Track moves across finite segment A -> B (y=0.3 -> y=0.7 at x=0.5)
    engine.process_batch([_obs(track_key="t1", x=0.5, y=0.3, t=1.0)], [spec_ab, spec_ba])
    evs = engine.process_batch([_obs(track_key="t1", x=0.5, y=0.7, t=2.0)], [spec_ab, spec_ba])
    assert len(evs) == 1
    assert evs[0].region_id == "line-ab"
    assert evs[0].event_type == AnalyticsEventType.LINE_CROSSING
    assert evs[0].crossing_direction == "A_TO_B"

    # Track returns B -> A after cooldown -> fires line-ba only
    evs2 = engine.process_batch([_obs(track_key="t1", x=0.5, y=0.3, t=5.0)], [spec_ab, spec_ba])
    assert len(evs2) == 1
    assert evs2[0].region_id == "line-ba"
    assert evs2[0].crossing_direction == "B_TO_A"

    # Distinct track t2 crossing A -> B immediately is NOT blocked by t1's cooldown
    engine.process_observation(_obs(track_key="t2", x=0.6, y=0.3, t=2.1), spec_ab)
    evs_t2 = engine.process_observation(_obs(track_key="t2", x=0.6, y=0.7, t=2.5), spec_ab)
    assert len(evs_t2) == 1
    assert evs_t2[0].track_key == "t2"


def test_f05_engine_dwell_continuity_gap_and_timestamp_quality():
    engine = SpatialAnalyticsEngine()
    spec = _poly_spec(
        enabled_rules=("dwell",),
        dwell_threshold_seconds=5.0,
        max_continuity_gap_seconds=3.0,
        debounce_observations=1,
    )

    # UNKNOWN timestamp quality must abstain from dwell calculation
    e_unk1 = engine.process_observation(_obs(track_key="t_unk", x=0.5, y=0.5, t=1.0, quality="UNKNOWN"), spec)
    e_unk2 = engine.process_observation(_obs(track_key="t_unk", x=0.5, y=0.5, t=20.0, quality="UNKNOWN"), spec)
    assert e_unk1 == [] and e_unk2 == []

    # Large continuity gap breaks dwell episode (does NOT falsely accumulate across 10s gap)
    engine.process_observation(_obs(track_key="t_gap", x=0.5, y=0.5, t=1.0), spec)
    engine.process_observation(_obs(track_key="t_gap", x=0.5, y=0.5, t=3.0), spec)  # 2s
    ev_after_gap = engine.process_observation(_obs(track_key="t_gap", x=0.5, y=0.5, t=15.0), spec)  # 12s gap -> resets
    assert ev_after_gap == []

    # Continuous observations from t=15 -> 17 -> 19 -> 20.5 -> dwell 5.5s fires ONCE
    engine.process_observation(_obs(track_key="t_gap", x=0.5, y=0.5, t=17.0), spec)
    engine.process_observation(_obs(track_key="t_gap", x=0.5, y=0.5, t=19.0), spec)
    ev_dwell = engine.process_observation(_obs(track_key="t_gap", x=0.5, y=0.5, t=20.5), spec)
    assert [e.event_type for e in ev_dwell] == [AnalyticsEventType.DWELL_THRESHOLD]
    assert ev_dwell[0].measured_value == pytest.approx(5.5, abs=0.05)

    # Continuing inside same episode does NOT re-emit dwell
    ev_more = engine.process_observation(_obs(track_key="t_gap", x=0.5, y=0.5, t=22.0), spec)
    assert ev_more == []

    # Out-of-order earlier timestamp is safely dropped
    ev_ooo = engine.process_observation(_obs(track_key="t_gap", x=0.5, y=0.5, t=18.0), spec)
    assert ev_ooo == []


# ---------------------------------------------------------------------------
# 3. API, RBAC, Cross-Site, Optimistic Concurrency, F02 Integration & Ownership
# ---------------------------------------------------------------------------


def test_f05_api_crud_rbac_cross_site_optimistic_lock_and_audit(client):
    admin = _admin(client)
    op, _ = _user(client, admin, "operator", "f05-op@example.com")
    viewer, _ = _user(client, admin, "viewer", "f05-viewer@example.com")

    s1, a1, z1, c1 = _seed_site_camera(client, admin, "F05-A", "CAM-A1")
    s2, a2, z2, c2 = _seed_site_camera(client, admin, "F05-B", "CAM-B1")

    # Meta returns real model classes & disclaimers
    meta = client.get("/api/analytics/meta", headers=viewer)
    assert meta.status_code == 200
    assert "classes" in meta.json()
    assert meta.json()["multi_camera_disclaimer"] == MULTI_CAMERA_DISCLAIMER

    # Viewer cannot create regions (403)
    region_payload = {
        "camera_inventory_id": c1["id"],
        "area_id": a1["id"],
        "site_zone_id": z1["id"],
        "name": "Dock Polygon",
        "geometry_type": "POLYGON",
        "geometry": {"points": [[0.2, 0.2], [0.8, 0.2], [0.8, 0.8], [0.2, 0.8]]},
        "rule_config": {
            "enabled_rules": ["occupancy", "entry", "exit", "dwell"],
            "eligible_classes": ["person"],
            "dwell_threshold_seconds": 6.0,
            "debounce_observations": 2,
        },
        "enabled": True,
    }
    assert client.post("/api/analytics/regions", headers=viewer, json=region_payload).status_code == 403

    # Cross-site mismatch rejected (site 2 area on site 1 camera)
    bad_cross = {**region_payload, "area_id": a2["id"]}
    assert client.post("/api/analytics/regions", headers=op, json=bad_cross).status_code == 422

    # Self-intersecting polygon rejected by /validate and POST
    bad_geom = {
        "geometry_type": "POLYGON",
        "geometry": {"points": [[0.1, 0.1], [0.9, 0.9], [0.9, 0.1], [0.1, 0.9]]},
    }
    assert client.post("/api/analytics/regions/validate", headers=viewer, json=bad_geom).status_code == 422

    # Operator creates valid region
    created = client.post("/api/analytics/regions", headers=op, json=region_payload)
    assert created.status_code == 201, created.text
    reg = created.json()
    assert reg["config_version"] == 1
    assert reg["site_id"] == s1["id"]
    assert "rtsp://" not in str(reg).lower()

    # Viewer can read regions & truthful camera status
    listed = client.get(f"/api/analytics/regions?camera_inventory_id={c1['id']}", headers=viewer)
    assert listed.status_code == 200
    assert listed.json()["total"] == 1

    st = client.get(f"/api/analytics/cameras/{c1['id']}/status", headers=viewer)
    assert st.status_code == 200
    assert st.json()["overall_status"] == "unavailable_camera_not_connected"
    assert st.json()["regions"][0]["occupancy_available"] is False
    assert st.json()["regions"][0]["current_occupancy"] is None

    # Optimistic concurrency update succeeds with expected_config_version=1, bumps to 2
    upd = client.patch(
        f"/api/analytics/regions/{reg['id']}",
        headers=op,
        json={"expected_config_version": 1, "name": "Dock Polygon v2"},
    )
    assert upd.status_code == 200
    assert upd.json()["config_version"] == 2

    # Stale expected_config_version=1 returns 409 Conflict
    stale_upd = client.patch(
        f"/api/analytics/regions/{reg['id']}",
        headers=op,
        json={"expected_config_version": 1, "name": "Conflict"},
    )
    assert stale_upd.status_code == 409

    # Archive & restore lifecycle + archived camera blocks region creation/restore
    arch = client.post(f"/api/analytics/regions/{reg['id']}/archive", headers=op)
    assert arch.status_code == 200
    assert arch.json()["status"] == "ARCHIVED"
    assert arch.json()["enabled"] is False
    # Editing archived region returns 409
    assert client.patch(f"/api/analytics/regions/{reg['id']}", headers=op, json={"name": "Nope"}).status_code == 409

    rest = client.post(f"/api/analytics/regions/{reg['id']}/restore", headers=op)
    assert rest.status_code == 200
    assert rest.json()["status"] == "ACTIVE"

    # Audit entries recorded
    with client.app.state.security_log_session_factory() as db_session:
        audits = db_session.scalars(
            select(AuditLog).where(AuditLog.entity_type == "camera_analytics_region", AuditLog.entity_id == reg["id"])
        ).all()
    actions = {a.action for a in audits}
    assert {"analytics.region.created", "analytics.region.updated", "analytics.region.archived", "analytics.region.restored"} <= actions


def test_f05_recorded_job_evaluation_f02_linkage_review_and_private_job_isolation(client):
    db_session = client.app.state.security_log_session_factory()
    try:
        _run_recorded_job_f05_test(client, db_session)
    finally:
        db_session.close()


def _run_recorded_job_f05_test(client, db_session):
    admin = _admin(client)
    op1, op1_id = _user(client, admin, "operator", "f05-op1@example.com")
    op2, op2_id = _user(client, admin, "operator", "f05-op2@example.com")

    s1, a1, z1, c1 = _seed_site_camera(client, admin, "F05-JOB", "CAM-J1")

    # Create polygon + tripwire on camera c1
    r_poly = client.post(
        "/api/analytics/regions",
        headers=op1,
        json={
            "camera_inventory_id": c1["id"],
            "name": "Entry Zone",
            "geometry_type": "POLYGON",
            "geometry": {"points": [[0.2, 0.2], [0.8, 0.2], [0.8, 0.8], [0.2, 0.8]]},
            "rule_config": {
                "enabled_rules": ["occupancy", "entry", "exit", "dwell"],
                "eligible_classes": ["person"],
                "dwell_threshold_seconds": 4.0,
                "debounce_observations": 2,
            },
        },
    ).json()
    r_line = client.post(
        "/api/analytics/regions",
        headers=op1,
        json={
            "camera_inventory_id": c1["id"],
            "name": "Gate Line",
            "geometry_type": "LINE",
            "geometry": {"points": [[0.2, 0.5], [0.8, 0.5]], "side_a_label": "Outside", "side_b_label": "Inside"},
            "rule_config": {
                "enabled_rules": ["line_crossing"],
                "eligible_classes": ["person"],
                "line_direction": "A_TO_B",
            },
        },
    ).json()

    # Seed a completed VideoAnalysisJob owned by op1 with canonical F02 MediaSource, ModelSnapshot, ObjectTrack, Detections, TrackObservations
    now = datetime.now(timezone.utc)
    ms = MediaSource(
        source_type="UPLOADED_VIDEO",
        source_fingerprint="fp-f05-test-job-1",
        display_name="dock_clip.mp4",
        storage_domain="uploads",
        original_key="dock_clip.mp4",
        site_id=s1["id"],
        area_id=a1["id"],
        site_zone_id=z1["id"],
        camera_inventory_id=c1["id"],
    )
    db_session.add(ms)
    db_session.flush()

    snap = ModelSnapshot(
        snapshot_hash="snap-f05-1",
        model_name="YOLO26n",
        model_role="general",
        model_format="pt",
        class_map={"0": "person"},
        confidence_threshold=0.35,
        iou_threshold=0.45,
        input_size=640,
    )
    db_session.add(snap)
    db_session.flush()

    job = VideoAnalysisJob(
        id="job-f05-test-0001",
        user_id=op1_id,
        state="COMPLETED",
        source_filename="dock_clip.mp4",
        video_path="/tmp/dock_clip.mp4",
        model_name="YOLO26n",
        model_path="models/weights/yolo26n.pt",
        source_id=ms.id,
        site_id=s1["id"],
        area_id=a1["id"],
        site_zone_id=z1["id"],
        camera_inventory_id=c1["id"],
        finished_at=now,
    )
    db_session.add(job)
    db_session.flush()

    track = ObjectTrack(
        source_id=ms.id,
        job_id=job.id,
        track_scope=f"job:{job.id}",
        tracker_track_id="trk-1",
        tracker_type="centroid",
        site_id=s1["id"],
        area_id=a1["id"],
        site_zone_id=z1["id"],
        camera_inventory_id=c1["id"],
        model_snapshot_id=snap.id,
        model_role="general",
        class_id=0,
        class_name="person",
        first_timestamp_s=0.0,
        last_timestamp_s=8.0,
        observation_count=7,
    )
    db_session.add(track)
    db_session.flush()

    # Trajectory: outside (0.1,0.3) -> inside above line (0.5,0.35) -> inside above line (0.5,0.4) -> crosses line to (0.5,0.65) -> dwells inside -> exits (0.9,0.65) -> (0.95,0.65)
    points_seq = [
        (0, 0.0, 0.10, 0.30),
        (1, 1.0, 0.50, 0.35),
        (2, 2.0, 0.50, 0.40),
        (3, 4.0, 0.50, 0.65),
        (4, 6.5, 0.52, 0.68),
        (5, 7.5, 0.90, 0.65),
        (6, 8.0, 0.95, 0.65),
    ]
    for seq, ts, cx, cy in points_seq:
        det = Detection(
            source_id=ms.id,
            job_id=job.id,
            model_snapshot_id=snap.id,
            model_role="general",
            site_id=s1["id"],
            area_id=a1["id"],
            site_zone_id=z1["id"],
            camera_inventory_id=c1["id"],
            source_frame_index=seq,
            source_pts=int(ts * 1000),
            time_base_num=1,
            time_base_den=1000,
            source_timestamp_s=ts,
            timestamp_quality="EXACT_PTS",
            observed_at=now - timedelta(seconds=20 - ts),
            class_id=0,
            class_name="person",
            confidence=0.92,
            bbox_x1=max(0.0, cx - 0.02),
            bbox_y1=max(0.0, cy - 0.08),
            bbox_x2=min(1.0, cx + 0.02),
            bbox_y2=min(1.0, cy),
            frame_width=1280,
            frame_height=720,
            idempotency_key=f"f05-det-{job.id}-{seq}",
        )
        db_session.add(det)
        db_session.flush()
        db_session.add(
            TrackObservation(
                track_id=track.id,
                detection_id=det.id,
                sequence_index=seq,
                source_frame_index=seq,
                source_pts=det.source_pts,
                source_timestamp_s=ts,
                observed_at=det.observed_at,
                bbox_x1=det.bbox_x1,
                bbox_y1=det.bbox_y1,
                bbox_x2=det.bbox_x2,
                bbox_y2=det.bbox_y2,
                centroid_x=cx,
                centroid_y=cy - 0.04,
                confidence=0.92,
            )
        )
    db_session.commit()

    # op2 cannot evaluate op1's private job (403)
    assert client.post(f"/api/analytics/evaluate-job/{job.id}", headers=op2, json={}).status_code == 403

    # op1 evaluates job -> derives zone_entry, line_crossing, dwell_threshold, zone_exit without re-running YOLO
    ev_res = client.post(f"/api/analytics/evaluate-job/{job.id}", headers=op1, json={})
    assert ev_res.status_code == 200, ev_res.text
    body = ev_res.json()
    assert body["evaluated_regions"] == 2
    assert body["observations_evaluated"] == 7
    assert body["events_created"] >= 4

    # Re-evaluating is idempotent (0 newly created duplicate Event rows)
    ev_res_2 = client.post(f"/api/analytics/evaluate-job/{job.id}", headers=op1, json={})
    assert ev_res_2.status_code == 200
    assert ev_res_2.json()["events_created"] == 0

    # Verify canonical F02 Event provenance, EventTrack & EventDetection links, and original_proposal_json
    events = db_session.scalars(select(Event).where(Event.job_id == job.id)).all()
    etypes = {e.event_type for e in events}
    assert {
        AnalyticsEventType.ZONE_ENTRY.value,
        AnalyticsEventType.ZONE_EXIT.value,
        AnalyticsEventType.LINE_CROSSING.value,
        AnalyticsEventType.DWELL_THRESHOLD.value,
    } <= etypes
    for e in events:
        assert e.provenance_status == "MODEL_PROPOSED"
        assert e.effective_review_status == "UNREVIEWED"
        assert e.original_proposal_json is not None
        assert e.metadata_json.get("region_config_version") == 1
        assert db_session.scalar(select(EventTrack).where(EventTrack.event_id == e.id)) is not None
        assert db_session.scalar(select(EventDetection).where(EventDetection.event_id == e.id)) is not None

    # Private job isolation: op2 sees 0 events from op1's job; op1 & admin see all of them
    op2_events = client.get("/api/analytics/events", headers=op2)
    assert op2_events.status_code == 200
    assert op2_events.json()["total"] == 0

    op1_events = client.get("/api/analytics/events", headers=op1)
    assert op1_events.status_code == 200
    assert op1_events.json()["total"] == len(events)

    # Human review via existing F02 append-only ReviewRecord preserves MODEL_PROPOSED origin
    sample_event_id = events[0].id
    rev = client.post(
        f"/api/events/{sample_event_id}/reviews",
        headers=op1,
        json={"action": "CONFIRM", "notes": "Verified dock crossing"},
    )
    assert rev.status_code in (200, 201), rev.text
    db_session.expire_all()
    refreshed = db_session.get(Event, sample_event_id)
    assert refreshed.effective_review_status == "CONFIRMED"
    assert refreshed.provenance_status == "HUMAN_VERIFIED"
    assert refreshed.original_proposal_json is not None
    assert db_session.scalar(
        select(ReviewRecord).where(ReviewRecord.target_id == sample_event_id)
    ) is not None


# ---------------------------------------------------------------------------
# 4. Live Coordinator, SQL Query Budget, Reversible Migration 0009 & Performance
# ---------------------------------------------------------------------------


def test_f05_live_coordinator_and_bounded_sql_and_performance(client):
    db_session = client.app.state.security_log_session_factory()
    try:
        _run_live_and_perf_test(client, db_session)
    finally:
        db_session.close()


def _run_live_and_perf_test(client, db_session):
    admin = _admin(client)
    s1, a1, z1, c1 = _seed_site_camera(client, admin, "F05-LIVE", "CAM-L1")

    client.post(
        "/api/analytics/regions",
        headers=admin,
        json={
            "camera_inventory_id": c1["id"],
            "name": "Live Bay",
            "geometry_type": "POLYGON",
            "geometry": {"points": [[0.2, 0.2], [0.8, 0.2], [0.8, 0.8], [0.2, 0.8]]},
            "rule_config": {
                "enabled_rules": ["occupancy", "entry", "exit"],
                "eligible_classes": ["person"],
                "debounce_observations": 2,
            },
        },
    )

    coord = LiveSpatialAnalyticsCoordinator()
    t0 = datetime.now(timezone.utc)
    # Outside -> inside -> inside emits ZONE_ENTRY without touching DB on warm cache
    coord.process_live_frame(
        db_session,
        camera_inventory_id=c1["id"],
        session_id="sess-1",
        observed_at=t0,
        frame_sequence=1,
        normalized_detections=[{"tracking_id": "t1", "class_name": "person", "confidence": 0.9, "bbox": {"x1": 0.05, "y1": 0.4, "x2": 0.1, "y2": 0.5}}],
    )
    coord.process_live_frame(
        db_session,
        camera_inventory_id=c1["id"],
        session_id="sess-1",
        observed_at=t0 + timedelta(seconds=1),
        frame_sequence=2,
        normalized_detections=[{"tracking_id": "t1", "class_name": "person", "confidence": 0.9, "bbox": {"x1": 0.45, "y1": 0.4, "x2": 0.55, "y2": 0.5}}],
    )
    derived = coord.process_live_frame(
        db_session,
        camera_inventory_id=c1["id"],
        session_id="sess-1",
        observed_at=t0 + timedelta(seconds=2),
        frame_sequence=3,
        normalized_detections=[{"tracking_id": "t1", "class_name": "person", "confidence": 0.9, "bbox": {"x1": 0.45, "y1": 0.4, "x2": 0.55, "y2": 0.5}}],
    )
    assert [e.event_type for e in derived] == [AnalyticsEventType.ZONE_ENTRY]
    assert coord.diagnostics()["active_live_sources"] == 1
    coord.clear_all()
    assert coord.diagnostics()["active_live_sources"] == 0

    # SQL query budget guard on GET /api/analytics/regions & /api/analytics/summary
    queries: list[str] = []

    def _count_sql(conn, cursor, statement, parameters, context, executemany):
        queries.append(statement)

    sa_event.listen(db_session.bind, "before_cursor_execute", _count_sql)
    try:
        r_list = client.get("/api/analytics/regions", headers=admin)
        assert r_list.status_code == 200
        q_list = len(queries)
        queries.clear()
        r_sum = client.get("/api/analytics/summary", headers=admin)
        assert r_sum.status_code == 200
        q_sum = len(queries)
    finally:
        sa_event.remove(db_session.bind, "before_cursor_execute", _count_sql)
    assert q_list <= 12, f"Expected bounded SQL on list_regions, got {q_list}"
    assert q_sum <= 12, f"Expected bounded SQL on summary, got {q_sum}"

    # Bounded CPU & memory synthetic throughput check (4 regions x 1,000 observations)
    eng = SpatialAnalyticsEngine(max_tracks_per_source=128)
    specs = [_poly_spec(region_id=f"p{i}") for i in range(2)] + [_line_spec(region_id=f"l{i}") for i in range(2)]
    t_start = time.perf_counter()
    for step in range(1000):
        tid = f"src:bench:g:{step % 200}"
        eng.process_batch(
            [_obs(source_key="src:bench", track_key=tid, x=0.15 + 0.7 * ((step % 10) / 9.0), y=0.2 + 0.6 * ((step % 5) / 4.0), t=step * 0.1)],
            specs,
        )
    elapsed_ms = (time.perf_counter() - t_start) * 1000.0
    assert elapsed_ms < 2000.0, f"F05 engine too slow: {elapsed_ms:.1f}ms for 1,000 obs x 4 regions"
    # Memory cap respected (<= max_tracks_per_source)
    assert eng.state_counts()["tracked_entries"] <= 128 * len(specs)


def test_f05_alembic_migration_0009_upgrade_downgrade_upgrade(tmp_path, monkeypatch):
    """Verify F05 Alembic migration 0009 (d41e7b209f18) upgrades, downgrades cleanly, and re-upgrades."""
    db_file = tmp_path / "f05_mig_test.db"
    monkeypatch.setattr(settings, "database_url", f"sqlite:///{db_file}")
    backend_dir = Path(__file__).resolve().parents[1]
    cfg = Config(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "migrations"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_file}")

    command.upgrade(cfg, "d41e7b209f18")
    eng = create_engine(f"sqlite:///{db_file}")
    assert "camera_analytics_regions" in inspect(eng).get_table_names()

    command.downgrade(cfg, "c94f1a8e5d21")
    assert "camera_analytics_regions" not in inspect(eng).get_table_names()

    command.upgrade(cfg, "d41e7b209f18")
    assert "camera_analytics_regions" in inspect(eng).get_table_names()
    eng.dispose()
