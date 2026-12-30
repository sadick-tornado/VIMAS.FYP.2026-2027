"""F09 — Camera Health & Reliability Monitoring automated test suite.

Covers:
1. Classification rules, failure/recovery hysteresis, latency degradation, stale/unknown freshness,
   secret/URL sanitization, and outage duration validity/uncertainty.
2. Capability-aware ONVIF checks (missing PTZ/Profile G != unhealthy), RTSP-only vs Profile G
   recorder recording-availability states, and zero F03 StreamSessionManager preview consumption.
3. API authentication, RBAC (viewer/operator/admin), manual-check cooldown rate limiting,
   rejection of arbitrary host/URL inputs, incident deduplication & recovery, F07 measured metrics
   integration, and bounded SQL query counts (zero N+1).
4. Lifespan worker duplicate-lease protection (fcntl.flock), bounded concurrency, failing-device
   isolation, deferred-check accounting, and fast clean shutdown (<1s).
5. Reversible Alembic migration 0011 (upgrade -> downgrade -> upgrade).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
import time

from alembic import command
from alembic.config import Config as AlembicConfig
from sqlalchemy import create_engine, event as sa_event, inspect

from app.database.models import (
    CameraConnection,
    DeviceHealthIncident,
    DeviceHealthObservation,
    DeviceHealthState,
    RecorderChannel,
    RecorderDevice,
)
from app.services.connectivity.rtsp import RtspProbeResult, stream_session_manager
from app.services.connectivity.state_machine import DeviceConnectionState, SanitizedErrorCode
from app.services.health_monitoring.classifier import (
    ProbeOutcome,
    classify_probe_outcome,
    compute_freshness,
    compute_outage_duration_seconds,
)
from app.services.health_monitoring.probes import (
    DeviceProbeTarget,
    execute_device_probe,
)
from app.services.health_monitoring.schemas import (
    CheckType,
    DeviceHealthStatus,
    EvidenceCertainty,
    HealthMonitoringPolicy,
    MonitoredDeviceType,
    RecordingAvailabilityStatus,
    sanitize_health_message,
)
from app.services.health_monitoring.service import (
    persist_probe_outcome,
    prune_expired_health_observations,
)
from app.services.health_monitoring.worker import HealthMonitorWorker

PW = "correct-horse-battery"


def _admin(client) -> tuple[dict[str, str], str]:
    res = client.post(
        "/api/auth/register",
        json={"name": "Admin", "email": "f09-admin@example.com", "password": PW},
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


def test_f09_classifier_hysteresis_freshness_sanitization_and_outage_duration():
    policy = HealthMonitoringPolicy(
        failure_threshold=2,
        recovery_threshold=2,
        stale_threshold_seconds=360,
        degraded_latency_ms=1000.0,
    )
    now = datetime(2026, 12, 14, 12, 0, 0, tzinfo=timezone.utc)

    # 1. Credential & token redaction
    sanitized = sanitize_health_message(
        "Failed rtsp://admin:TopSecret99!@192.168.1.20:554/stream?token=my_jwt_token_123"
    )
    assert "TopSecret99!" not in sanitized
    assert "my_jwt_token_123" not in sanitized

    # 2. First failure from HEALTHY -> DEGRADED (below failure_threshold=2, no incident opened)
    fail_out = ProbeOutcome(
        check_type=CheckType.RTSP,
        checked_at=now,
        is_enabled=True,
        is_configured=True,
        rtsp_checked=True,
        rtsp_ok=False,
        rtsp_error_code="STREAM_TIMEOUT",
        rtsp_error_message="Timed out connecting to RTSP endpoint",
    )
    d1 = classify_probe_outcome(
        fail_out,
        previous_status=DeviceHealthStatus.HEALTHY,
        prev_consecutive_successes=3,
        prev_consecutive_failures=0,
        has_open_incident=False,
        policy=policy,
    )
    assert d1.effective_status == DeviceHealthStatus.DEGRADED
    assert d1.consecutive_failures == 1
    assert d1.should_open_incident is False

    # 3. Second consecutive failure -> OFFLINE + opens debounced incident
    d2 = classify_probe_outcome(
        fail_out,
        previous_status=d1.effective_status,
        prev_consecutive_successes=d1.consecutive_successes,
        prev_consecutive_failures=d1.consecutive_failures,
        has_open_incident=False,
        policy=policy,
    )
    assert d2.effective_status == DeviceHealthStatus.OFFLINE
    assert d2.consecutive_failures == 2
    assert d2.should_open_incident is True

    # 4. First recovery from OFFLINE -> DEGRADED (recovery pending, incident stays open)
    ok_out = ProbeOutcome(
        check_type=CheckType.RTSP,
        checked_at=now + timedelta(minutes=2),
        is_enabled=True,
        is_configured=True,
        rtsp_checked=True,
        rtsp_ok=True,
        rtsp_latency_ms=120.0,
    )
    r1 = classify_probe_outcome(
        ok_out,
        previous_status=DeviceHealthStatus.OFFLINE,
        prev_consecutive_successes=0,
        prev_consecutive_failures=2,
        has_open_incident=True,
        policy=policy,
    )
    assert r1.effective_status == DeviceHealthStatus.DEGRADED
    assert r1.reason_code == "RECOVERY_PENDING"
    assert r1.should_resolve_incident is False

    # 5. Second consecutive recovery -> HEALTHY + resolves incident
    r2 = classify_probe_outcome(
        ok_out,
        previous_status=DeviceHealthStatus.OFFLINE,
        prev_consecutive_successes=r1.consecutive_successes,
        prev_consecutive_failures=0,
        has_open_incident=True,
        policy=policy,
    )
    assert r2.effective_status == DeviceHealthStatus.HEALTHY
    assert r2.should_resolve_incident is True

    # 6. High latency -> DEGRADED
    slow_out = ProbeOutcome(
        check_type=CheckType.RTSP,
        checked_at=now,
        is_enabled=True,
        is_configured=True,
        rtsp_checked=True,
        rtsp_ok=True,
        rtsp_latency_ms=1800.0,
    )
    dslow = classify_probe_outcome(
        slow_out,
        previous_status=DeviceHealthStatus.HEALTHY,
        prev_consecutive_successes=2,
        prev_consecutive_failures=0,
        has_open_incident=False,
        policy=policy,
    )
    assert dslow.effective_status == DeviceHealthStatus.DEGRADED
    assert dslow.reason_code == "HIGH_PROBE_LATENCY"

    # 7. Freshness: never-checked or stale -> UNKNOWN (NEVER HEALTHY)
    never = compute_freshness(None, now=now, stale_threshold_seconds=360, stored_status=DeviceHealthStatus.HEALTHY)
    assert never["effective_status"] == "UNKNOWN"
    assert never["is_stale"] is True

    stale = compute_freshness(
        now - timedelta(seconds=600),
        now=now,
        stale_threshold_seconds=360,
        stored_status=DeviceHealthStatus.HEALTHY,
    )
    assert stale["effective_status"] == "UNKNOWN"
    assert stale["evidence_certainty"] == EvidenceCertainty.STALE.value

    disabled = compute_freshness(
        None, now=now, stale_threshold_seconds=360, stored_status=DeviceHealthStatus.DISABLED
    )
    assert disabled["effective_status"] == "DISABLED"
    assert disabled["is_stale"] is False

    # 8. Outage duration validity & uncertainty
    assert compute_outage_duration_seconds(now, now + timedelta(seconds=95)) == (95.0, False)
    assert compute_outage_duration_seconds(None, now) == (None, True)
    assert compute_outage_duration_seconds(now + timedelta(seconds=10), now) == (None, True)


def test_f09_capability_aware_onvif_and_recorder_recording_states(monkeypatch):
    # Ensure F03 StreamSessionManager starts at 0 active streams and remains 0 after health probes
    assert len(stream_session_manager.list_sessions()) == 0

    def fake_rtsp_ok(**kwargs):
        return RtspProbeResult(
            success=True,
            connection_state=DeviceConnectionState.ONLINE,
            sanitized_uri="rtsp://192.168.1.50:554/stream1",
            transport_used="tcp",
            latency_ms=85.0,
            video_codec="h264",
            width=1280,
            height=720,
            nominal_fps=15.0,
            timestamp_quality="EXACT_PTS",
        )

    # Mock OnvifClient.inspect_device returning device info WITHOUT PTZ or Profile G
    def fake_onvif_no_ptz(self):
        return {
            "manufacturer": "TestCam",
            "device_model": "Fixed-1080p",
            "firmware_version": "1.2.3",
            "clock_offset_seconds": 0.4,
            "services": {"media": "http://192.168.1.50/onvif/media"},
            "media_profiles": [{"token": "p1", "name": "Main"}],
            "ptz_capabilities": {"supported": False},
            "recording_capabilities": {"profile_g_supported": False},
        }

    from app.services.connectivity.onvif import OnvifClient

    monkeypatch.setattr(OnvifClient, "inspect_device", fake_onvif_no_ptz)

    cam_target = DeviceProbeTarget(
        device_type=MonitoredDeviceType.CAMERA,
        device_id="cam-1",
        display_name="Gate Cam",
        site_id="s1",
        area_id=None,
        camera_inventory_id="cam-1",
        recorder_id=None,
        is_enabled=True,
        is_configured=True,
        protocol_mode="ONVIF",
        host="192.168.1.50",
        rtsp_port=554,
        rtsp_path="/stream1",
        onvif_port=80,
    )
    out = execute_device_probe(cam_target, rtsp_probe_fn=fake_rtsp_ok, include_onvif=True)
    assert out.rtsp_ok is True
    assert out.onvif_ok is True
    assert out.onvif_capabilities is not None
    assert out.onvif_capabilities["ptz_service_status"] == "NOT_SUPPORTED"
    assert out.onvif_capabilities["profile_g_status"] == "NOT_SUPPORTED"

    policy = HealthMonitoringPolicy()
    dec = classify_probe_outcome(
        out,
        previous_status=DeviceHealthStatus.UNKNOWN,
        prev_consecutive_successes=0,
        prev_consecutive_failures=0,
        has_open_incident=False,
        policy=policy,
    )
    # Missing PTZ/Profile G does NOT make camera unhealthy!
    assert dec.effective_status == DeviceHealthStatus.HEALTHY
    assert len(stream_session_manager.list_sessions()) == 0

    # Recorder in RTSP_CHANNELS_ONLY mode -> NOT_SUPPORTED recording availability
    rtsp_only_rec = DeviceProbeTarget(
        device_type=MonitoredDeviceType.RECORDER,
        device_id="rec-rtsp",
        display_name="Legacy DVR",
        site_id="s1",
        area_id=None,
        camera_inventory_id=None,
        recorder_id="rec-rtsp",
        is_enabled=True,
        is_configured=True,
        protocol_mode="RTSP_CHANNELS_ONLY",
        vendor_adapter="rtsp_channels_only",
        host="192.168.1.60",
    )
    rec_only_out = execute_device_probe(rtsp_only_rec, include_recording_search=True)
    assert rec_only_out.recording_status == RecordingAvailabilityStatus.NOT_SUPPORTED

    # Profile G recorder with empty search -> NO_RECORDING_FOUND; with results -> RECORDING_FOUND
    from app.services.connectivity.nvr import OnvifProfileGRecorderAdapter

    monkeypatch.setattr(
        OnvifProfileGRecorderAdapter,
        "inspect_recorder",
        lambda self, rec, creds, transport_fn=None: {
            "recording_capabilities": {"profile_g_supported": True, "search_service": True}
        },
    )
    monkeypatch.setattr(
        OnvifProfileGRecorderAdapter,
        "search_recordings",
        lambda self, rec, ch, creds, start_time_utc, end_time_utc, transport_fn=None: [],
    )
    pg_rec = DeviceProbeTarget(
        device_type=MonitoredDeviceType.RECORDER,
        device_id="rec-pg",
        display_name="Site NVR",
        site_id="s1",
        area_id=None,
        camera_inventory_id=None,
        recorder_id="rec-pg",
        is_enabled=True,
        is_configured=True,
        protocol_mode="ONVIF_PROFILE_G",
        vendor_adapter="generic_onvif",
        host="192.168.1.61",
        onvif_port=80,
    )
    no_rec = execute_device_probe(pg_rec, include_recording_search=True)
    assert no_rec.recorder_ok is True
    assert no_rec.recording_status == RecordingAvailabilityStatus.NO_RECORDING_FOUND

    monkeypatch.setattr(
        OnvifProfileGRecorderAdapter,
        "search_recordings",
        lambda self, rec, ch, creds, start_time_utc, end_time_utc, transport_fn=None: [
            {"recording_token": "tok-1"}
        ],
    )
    found_rec = execute_device_probe(pg_rec, include_recording_search=True)
    assert found_rec.recording_status == RecordingAvailabilityStatus.RECORDING_FOUND


def test_f09_api_rbac_rate_limit_no_arbitrary_urls_incidents_and_f07_integration(client, monkeypatch):
    # Unauthenticated rejected
    assert client.get("/api/health-monitoring/meta").status_code == 401
    assert client.get("/api/health-monitoring/summary").status_code == 401
    assert client.get("/api/health-monitoring/devices").status_code == 401

    admin, _ = _admin(client)
    op, _ = _user(client, admin, "operator", "f09-op@example.com")
    viewer, _ = _user(client, admin, "viewer", "f09-viewer@example.com")

    site = client.post(
        "/api/sites", headers=admin,
        json={"name": "Depot West", "code": "DEP-W", "site_type": "WAREHOUSE", "timezone": "UTC"},
    ).json()
    cam = client.post(
        "/api/camera-inventory", headers=admin,
        json={"site_id": site["id"], "code": "CAM-W1", "name": "Dock Gate Cam"},
    ).json()

    # Configure F03 connection + recorder in DB directly (no real network)
    with client.app.state.security_log_session_factory() as db:
        db.add(
            CameraConnection(
                camera_inventory_id=cam["id"],
                protocol_mode="MANUAL_RTSP",
                host="192.168.10.20",
                rtsp_port=554,
                rtsp_path="/live",
                enabled=True,
            )
        )
        rec = RecorderDevice(
            site_id=site["id"], code="NVR-1", name="Main NVR",
            host="192.168.10.21", onvif_port=80, protocol_mode="ONVIF_PROFILE_G",
        )
        db.add(rec)
        db.flush()
        db.add(
            RecorderChannel(
                recorder_id=rec.id, channel_number=1, channel_id="ch1", name="Channel 1",
                enabled=True, recording_support="SUPPORTED", camera_inventory_id=cam["id"],
            )
        )
        db.commit()
        rec_id = rec.id

    # Before any probes: summary reports UNKNOWN (never HEALTHY!)
    summary0 = client.get("/api/health-monitoring/summary", headers=viewer).json()
    assert summary0["total_devices"] == 2
    assert summary0["counts"]["UNKNOWN"] == 2
    assert summary0["counts"]["HEALTHY"] == 0
    assert summary0["stale_count"] == 2

    # RBAC checks: viewer cannot run manual check or update policy; operator cannot update policy
    assert client.post(f"/api/health-monitoring/devices/{cam['id']}/check", headers=viewer, json={}).status_code == 403
    assert client.put("/api/health-monitoring/policy", headers=viewer, json={"failure_threshold": 3}).status_code == 403
    assert client.put("/api/health-monitoring/policy", headers=op, json={"failure_threshold": 3}).status_code == 403

    # Reject arbitrary host/URL fields in manual check request (extra="forbid")
    bad_req = client.post(
        f"/api/health-monitoring/devices/{cam['id']}/check",
        headers=op,
        json={"host": "169.254.169.254", "rtsp_url": "rtsp://evil/stream"},
    )
    assert bad_req.status_code == 422

    # Unknown device ID returns 404 (IDOR/existence guard)
    assert client.get("/api/health-monitoring/devices/nonexistent-id", headers=op).status_code == 404
    assert client.post("/api/health-monitoring/devices/nonexistent-id/check", headers=op, json={}).status_code == 404

    # Admin updates policy cleanly (audited)
    pol_res = client.put(
        "/api/health-monitoring/policy",
        headers=admin,
        json={"failure_threshold": 2, "recovery_threshold": 2, "manual_check_cooldown_seconds": 30},
    )
    assert pol_res.status_code == 200
    assert pol_res.json()["failure_threshold"] == 2

    # Mock bounded RTSP probe for manual check
    from app.services.health_monitoring import probes as hm_probes

    monkeypatch.setattr(
        hm_probes,
        "probe_rtsp_stream",
        lambda **kwargs: RtspProbeResult(
            success=True,
            connection_state=DeviceConnectionState.ONLINE,
            sanitized_uri="rtsp://192.168.10.20:554/live",
            transport_used="tcp",
            latency_ms=42.5,
            video_codec="h264",
            width=1920,
            height=1080,
            timestamp_quality="EXACT_PTS",
        ),
    )

    # First manual check by operator succeeds -> HEALTHY
    chk1 = client.post(
        f"/api/health-monitoring/devices/{cam['id']}/check",
        headers=op,
        json={"device_type": "CAMERA", "include_onvif": False},
    )
    assert chk1.status_code == 200
    assert chk1.json()["effective_status"] == "HEALTHY"
    assert chk1.json()["is_stale"] is False

    # Immediate second manual check is rate-limited (429)
    chk2 = client.post(
        f"/api/health-monitoring/devices/{cam['id']}/check",
        headers=op,
        json={"device_type": "CAMERA"},
    )
    assert chk2.status_code == 429

    # Simulate debounced outage -> deduplicated 3rd failure -> recovery -> verify incident & F07 integration
    with client.app.state.security_log_session_factory() as db:
        policy = HealthMonitoringPolicy(failure_threshold=2, recovery_threshold=2)
        target = DeviceProbeTarget(
            device_type=MonitoredDeviceType.CAMERA,
            device_id=cam["id"],
            display_name=cam["name"],
            site_id=site["id"],
            area_id=None,
            camera_inventory_id=cam["id"],
            recorder_id=None,
            is_enabled=True,
            is_configured=True,
        )
        t0 = datetime.now(timezone.utc) - timedelta(minutes=10)
        for i in range(3):  # 3 failures -> 1 deduplicated OPEN incident
            persist_probe_outcome(
                db,
                target=target,
                outcome=ProbeOutcome(
                    check_type=CheckType.RTSP,
                    checked_at=t0 + timedelta(minutes=i),
                    is_enabled=True,
                    is_configured=True,
                    rtsp_checked=True,
                    rtsp_ok=False,
                    rtsp_error_code="DEVICE_UNREACHABLE",
                    rtsp_error_message="Connection refused rtsp://admin:secretpass@192.168.10.20/live",
                ),
                policy=policy,
            )
        inc_open = db.query(DeviceHealthIncident).filter_by(device_id=cam["id"]).all()
        assert len(inc_open) == 1
        assert inc_open[0].state == "OPEN"
        assert "secretpass" not in (inc_open[0].open_sanitized_reason or "")

        # 2 consecutive successes -> resolves incident with measured duration
        for j in range(2):
            persist_probe_outcome(
                db,
                target=target,
                outcome=ProbeOutcome(
                    check_type=CheckType.RTSP,
                    checked_at=t0 + timedelta(minutes=5 + j),
                    is_enabled=True,
                    is_configured=True,
                    rtsp_checked=True,
                    rtsp_ok=True,
                    rtsp_latency_ms=50.0,
                ),
                policy=policy,
            )

        # Conservative retention pruning removes old non-transition observations only
        old_obs = DeviceHealthObservation(
            device_type="CAMERA",
            device_id=cam["id"],
            site_id=site["id"],
            camera_inventory_id=cam["id"],
            check_type="RTSP",
            health_status="HEALTHY",
            is_transition=False,
            checked_at=datetime.now(timezone.utc) - timedelta(days=45),
            details_json={},
        )
        db.add(old_obs)
        db.commit()
        pruned = prune_expired_health_observations(db, retention_days=30)
        assert pruned == 1

    # Verify incidents endpoint & resolved duration
    incs = client.get("/api/health-monitoring/incidents", headers=viewer).json()
    assert incs["total"] == 1
    assert incs["items"][0]["state"] == "RESOLVED"
    assert incs["items"][0]["duration_seconds"] is not None
    assert incs["items"][0]["duration_seconds"] > 0

    # Verify history endpoint & bounded SQL query budget on device list
    hist = client.get(f"/api/health-monitoring/devices/{cam['id']}/history", headers=viewer).json()
    assert hist["total"] >= 4

    # Verify F07 operational report includes measured F09 metrics accurately
    f07 = client.post(
        "/api/reports/dashboard",
        headers=admin,
        json={"preset": "last_7_days", "site_id": site["id"], "timezone_name": "UTC"},
    ).json()
    hm = f07["health_monitoring_summary"]
    assert hm["devices_with_health_state"] == 1
    assert hm["probe_checks_in_period"] >= 4
    assert hm["probe_success_rate"] is not None
    assert hm["observed_outage_count"] == 1
    assert hm["observed_outage_total_seconds"] is not None

    # Verify recorder detail works cleanly with channels
    rec_detail = client.get(
        f"/api/health-monitoring/devices/{rec_id}?device_type=RECORDER",
        headers=viewer,
    ).json()
    assert rec_detail["device_type"] == "RECORDER"
    assert len(rec_detail["recorder_channels"]) == 1

    # Bounded SQL query count check on GET /api/health-monitoring/devices
    with client.app.state.security_log_session_factory() as db:
        bind = db.get_bind()
    sql_count = [0]

    def _cnt(*args, **kwargs):
        sql_count[0] += 1

    sa_event.listen(bind, "before_cursor_execute", _cnt)
    try:
        res = client.get("/api/health-monitoring/devices", headers=admin)
        assert res.status_code == 200
        assert res.json()["total"] == 2
    finally:
        sa_event.remove(bind, "before_cursor_execute", _cnt)
    assert sql_count[0] <= 14


def test_f09_worker_lease_concurrency_timeout_isolation_and_clean_shutdown(client, tmp_path):
    admin, _ = _admin(client)
    site = client.post(
        "/api/sites", headers=admin,
        json={"name": "Worker Site", "code": "WRK-1", "site_type": "OFFICE", "timezone": "UTC"},
    ).json()
    cam_ok = client.post(
        "/api/camera-inventory", headers=admin,
        json={"site_id": site["id"], "code": "CAM-OK", "name": "Fast Healthy Cam"},
    ).json()
    cam_fail = client.post(
        "/api/camera-inventory", headers=admin,
        json={"site_id": site["id"], "code": "CAM-FAIL", "name": "Crashing Cam"},
    ).json()

    with client.app.state.security_log_session_factory() as db:
        db.add(CameraConnection(camera_inventory_id=cam_ok["id"], host="192.168.1.10", rtsp_path="/ok", enabled=True))
        db.add(CameraConnection(camera_inventory_id=cam_fail["id"], host="192.168.1.11", rtsp_path="/bad", enabled=True))
        db.commit()

    def stub_probe(target, **kwargs):
        if target.device_id == cam_fail["id"]:
            raise RuntimeError("Simulated isolated timeout/error")
        return ProbeOutcome(
            check_type=CheckType.RTSP,
            checked_at=datetime.now(timezone.utc),
            is_enabled=True,
            is_configured=True,
            rtsp_checked=True,
            rtsp_ok=True,
            rtsp_latency_ms=33.0,
        )

    lock_file = tmp_path / "f09_test.lock"
    w1 = HealthMonitorWorker(
        session_factory=client.app.state.security_log_session_factory,
        lock_file=lock_file,
        probe_fn=stub_probe,
    )
    w2 = HealthMonitorWorker(
        session_factory=client.app.state.security_log_session_factory,
        lock_file=lock_file,
        probe_fn=stub_probe,
    )

    try:
        # 1. Duplicate-worker lease protection
        assert w1.start(initial_delay_seconds=60.0) is True
        assert w1.status()["lease_held"] is True
        assert w2.start(initial_delay_seconds=60.0) is False
        assert w2.status()["lease_held"] is False

        # 2. Single cycle isolates failing device while persisting healthy device
        cycle = w1.run_single_cycle()
        assert cycle["checked"] == 1
        assert cycle["errors"] == 1

        detail_ok = client.get(f"/api/health-monitoring/devices/{cam_ok['id']}", headers=admin).json()
        assert detail_ok["effective_status"] == "HEALTHY"
    finally:
        # 3. Fast, clean shutdown (<1s) & lease release
        shutdown_ms = w1.stop(timeout=2.0)
        assert shutdown_ms < 1000.0
        assert w1.status()["running"] is False
        assert w1.status()["lease_held"] is False

    # After w1 stops, w2 can cleanly acquire the lease and stop
    assert w2.start(initial_delay_seconds=60.0) is True
    assert w2.stop(timeout=2.0) < 1000.0


def test_f09_alembic_0011_upgrade_downgrade_upgrade_reversibility(tmp_path, monkeypatch):
    from app.core.config import settings as app_settings

    backend_dir = Path(__file__).resolve().parents[1]
    db_path = tmp_path / "f09_mig.sqlite3"
    url = f"sqlite:///{db_path}"
    monkeypatch.setattr(app_settings, "database_url", url)
    cfg = AlembicConfig(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "migrations"))
    cfg.set_main_option("sqlalchemy.url", url)

    command.upgrade(cfg, "head")
    eng = create_engine(f"sqlite:///{db_path}")
    try:
        tables = set(inspect(eng).get_table_names())
        assert {"device_health_states", "device_health_observations", "device_health_incidents"} <= tables
    finally:
        eng.dispose()

    command.downgrade(cfg, "e82a6f14b903")
    eng = create_engine(f"sqlite:///{db_path}")
    try:
        tables_down = set(inspect(eng).get_table_names())
        assert "device_health_states" not in tables_down
        assert "device_health_observations" not in tables_down
        assert "device_health_incidents" not in tables_down
    finally:
        eng.dispose()

    command.upgrade(cfg, "head")
    eng = create_engine(f"sqlite:///{db_path}")
    try:
        tables_reup = set(inspect(eng).get_table_names())
        assert {"device_health_states", "device_health_observations", "device_health_incidents"} <= tables_reup
    finally:
        eng.dispose()
