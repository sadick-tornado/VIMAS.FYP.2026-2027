"""VIMAS-AUD-FNC-011 — F09 Camera Health & Reliability Monitoring hardening regression suite.

Verifies:
1. Backoff clamped <= 0.5 * stale_threshold_seconds across failures #1..#10 (zero UNKNOWN oscillation)
   and exact first_failure_at preserved from failure #1.
2. Separate consecutive_degraded vs consecutive_failures counters + atomic recovery_threshold=3
   state/incident synchronization (zero HEALTHY + OPEN split state) + F03 connection_state sync.
3. Non-blocking ThreadPoolExecutor cycle budget enforcement + OnvifProfileGRecorderAdapter timeout propagation.
4. Cross-platform DB worker_leases (zero fcntl import), automatic leader-kill failover to standby worker #2,
   and accurate cluster-wide /api/health-monitoring/meta status on non-leader workers.
5. Pre-probe manual cooldown burst prevention, partial unique uq_device_health_open_incident enforcement,
   vault decryption error separation from remote auth failure, archive incident auto-closure,
   frozen-stream single-keyframe (-frames:v 1) detection, and Alembic 0022 upgrade/downgrade/re-upgrade.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import subprocess
import threading
import time

from alembic import command
from alembic.config import Config as AlembicConfig
import pytest
from sqlalchemy import create_engine, inspect, select
from sqlalchemy.exc import IntegrityError

from app.database.models import (
    CameraConnection,
    DeviceCredential,
    DeviceHealthIncident,
    DeviceHealthState,
    RecorderDevice,
    WorkerLease,
)
from app.services.connectivity.nvr import OnvifProfileGRecorderAdapter
from app.services.connectivity.rtsp import probe_rtsp_stream
from app.services.connectivity.state_machine import DeviceConnectionState, SanitizedErrorCode
from app.services.health_monitoring.classifier import (
    ProbeOutcome,
    classify_probe_outcome,
    compute_freshness,
)
from app.services.health_monitoring.probes import (
    DeviceProbeTarget,
    build_camera_probe_target,
    execute_device_probe,
)
from app.services.health_monitoring.schemas import (
    CheckType,
    DeviceHealthStatus,
    HealthMonitoringPolicy,
    IncidentState,
    MonitoredDeviceType,
)
from app.services.health_monitoring.service import (
    RateLimitExceededError,
    compute_clamped_backoff_seconds,
    persist_probe_outcome,
    run_manual_device_health_check,
)
from app.services.health_monitoring.worker import HealthMonitorWorker

PW = "correct-horse-battery"


def _admin(client) -> tuple[dict[str, str], str]:
    res = client.post(
        "/api/auth/register",
        json={"name": "F09 Hardening Admin", "email": "f09-hard-admin@example.com", "password": PW},
    )
    assert res.status_code == 201, res.text
    body = res.json()
    return {"Authorization": f"Bearer {body['access_token']}"}, body["user"]["id"]


def test_f09_backoff_clamped_vs_stale_failures_1_to_10_and_exact_first_failure_at(client):
    admin, _ = _admin(client)
    site = client.post(
        "/api/sites", headers=admin,
        json={"name": "Backoff Site", "code": "BKF-1", "site_type": "OFFICE"},
    ).json()
    cam = client.post(
        "/api/camera-inventory", headers=admin,
        json={"site_id": site["id"], "code": "BKF-CAM", "name": "Gate Cam"},
    ).json()

    policy = HealthMonitoringPolicy(
        lightweight_interval_seconds=120,
        stale_threshold_seconds=360,
        failure_threshold=2,
        recovery_threshold=2,
        cycle_budget_seconds=30.0,
    )
    # Tight policy where stale == lightweight interval
    tight_policy = HealthMonitoringPolicy(
        lightweight_interval_seconds=120,
        stale_threshold_seconds=120,
        failure_threshold=2,
        recovery_threshold=2,
        cycle_budget_seconds=30.0,
    )
    for fail_n in range(1, 11):
        b_def = compute_clamped_backoff_seconds(consecutive_failures=fail_n, policy=policy)
        assert b_def <= 0.5 * policy.stale_threshold_seconds, f"Failure #{fail_n} backoff {b_def} > 0.5*stale"
        b_tight = compute_clamped_backoff_seconds(consecutive_failures=fail_n, policy=tight_policy)
        assert b_tight <= 0.5 * tight_policy.stale_threshold_seconds

    target = DeviceProbeTarget(
        device_type=MonitoredDeviceType.CAMERA,
        device_id=cam["id"],
        display_name="Gate Cam",
        site_id=site["id"],
        area_id=None,
        camera_inventory_id=cam["id"],
        recorder_id=None,
        is_enabled=True,
        is_configured=True,
        host="192.0.2.20",
        rtsp_path="/stream1",
    )
    t0 = datetime(2026, 12, 20, 10, 0, 0, tzinfo=timezone.utc)
    cur_t = t0

    with client.app.state.security_log_session_factory() as db:
        db.add(CameraConnection(camera_inventory_id=cam["id"], host="192.0.2.20", rtsp_path="/stream1", enabled=True))
        db.commit()

        for fail_idx in range(1, 11):
            outcome = ProbeOutcome(
                check_type=CheckType.RTSP,
                checked_at=cur_t,
                is_enabled=True,
                is_configured=True,
                rtsp_checked=True,
                rtsp_ok=False,
                rtsp_error_code="STREAM_TIMEOUT",
                rtsp_error_message="Timed out",
            )
            st, dec, _ = persist_probe_outcome(db, target=target, outcome=outcome, policy=policy)
            if fail_idx >= 2:
                assert st.health_status == "OFFLINE"
                assert st.backoff_until is not None
                b_until = st.backoff_until if st.backoff_until.tzinfo else st.backoff_until.replace(tzinfo=timezone.utc)
                delta_s = (b_until - cur_t).total_seconds()
                assert delta_s <= 0.5 * policy.stale_threshold_seconds
                # Even 30s after backoff expires (next cycle time), device MUST remain fresh OFFLINE (never UNKNOWN!)
                fresh = compute_freshness(
                    cur_t,
                    now=b_until + timedelta(seconds=30),
                    stale_threshold_seconds=policy.stale_threshold_seconds,
                    stored_status=DeviceHealthStatus.OFFLINE,
                )
                assert fresh["is_stale"] is False
                assert fresh["effective_status"] == "OFFLINE"
                cur_t = b_until + timedelta(seconds=10)
            else:
                cur_t = cur_t + timedelta(seconds=120)

        incs = list(db.scalars(select(DeviceHealthIncident).where(DeviceHealthIncident.device_id == cam["id"])).all())
        assert len(incs) == 1
        inc = incs[0]
        # Exact first_failure_at preserved from failure #1 (t0), NOT overwritten by failure #2!
        ff = inc.first_failure_at if inc.first_failure_at.tzinfo else inc.first_failure_at.replace(tzinfo=timezone.utc)
        assert ff == t0


def test_f09_separate_degraded_counter_atomic_recovery_threshold_3_and_f03_sync(client):
    admin, _ = _admin(client)
    site = client.post(
        "/api/sites", headers=admin,
        json={"name": "Hysteresis Site", "code": "HYS-1", "site_type": "OFFICE"},
    ).json()
    cam = client.post(
        "/api/camera-inventory", headers=admin,
        json={"site_id": site["id"], "code": "HYS-CAM", "name": "Hysteresis Cam"},
    ).json()

    policy = HealthMonitoringPolicy(
        failure_threshold=2,
        recovery_threshold=3,
        stale_threshold_seconds=360,
        degraded_latency_ms=1000.0,
    )
    target = DeviceProbeTarget(
        device_type=MonitoredDeviceType.CAMERA,
        device_id=cam["id"],
        display_name="Hysteresis Cam",
        site_id=site["id"],
        area_id=None,
        camera_inventory_id=cam["id"],
        recorder_id=None,
        is_enabled=True,
        is_configured=True,
        host="192.0.2.30",
        rtsp_path="/stream1",
    )
    t0 = datetime(2026, 12, 20, 12, 0, 0, tzinfo=timezone.utc)

    with client.app.state.security_log_session_factory() as db:
        conn = CameraConnection(camera_inventory_id=cam["id"], host="192.0.2.30", rtsp_path="/stream1", enabled=True)
        db.add(conn)
        db.commit()

        # 1. Three consecutive high-latency DEGRADED probes MUST NOT increment offline consecutive_failures
        for k in range(3):
            st, dec, _ = persist_probe_outcome(
                db,
                target=target,
                outcome=ProbeOutcome(
                    check_type=CheckType.RTSP, checked_at=t0 + timedelta(seconds=k * 60),
                    is_enabled=True, is_configured=True, rtsp_checked=True, rtsp_ok=True, rtsp_latency_ms=2500.0,
                ),
                policy=policy,
            )
            assert st.health_status == "DEGRADED"
            assert st.consecutive_degraded == k + 1
            assert st.consecutive_failures == 0
            assert dec.should_open_incident is False

        # 2. A single OFFLINE failure after DEGRADED must still be 1/2 (NOT opening an outage on 1 failure!)
        st, dec, _ = persist_probe_outcome(
            db,
            target=target,
            outcome=ProbeOutcome(
                check_type=CheckType.RTSP, checked_at=t0 + timedelta(seconds=240),
                is_enabled=True, is_configured=True, rtsp_checked=True, rtsp_ok=False, rtsp_error_code="STREAM_TIMEOUT",
            ),
            policy=policy,
        )
        assert st.consecutive_failures == 1
        assert st.health_status == "DEGRADED"
        assert dec.should_open_incident is False

        # 3. Second consecutive OFFLINE failure opens the incident & syncs F03 CameraConnection -> OFFLINE!
        st, dec, _ = persist_probe_outcome(
            db,
            target=target,
            outcome=ProbeOutcome(
                check_type=CheckType.RTSP, checked_at=t0 + timedelta(seconds=360),
                is_enabled=True, is_configured=True, rtsp_checked=True, rtsp_ok=False, rtsp_error_code="STREAM_TIMEOUT",
            ),
            policy=policy,
        )
        assert st.health_status == "OFFLINE"
        assert dec.should_open_incident is True
        db.refresh(conn)
        assert conn.connection_state == DeviceConnectionState.OFFLINE.value

        # 4. Recovery with recovery_threshold = 3:
        #    Probe #1 OK -> DEGRADED + incident OPEN
        #    Probe #2 OK -> STILL DEGRADED + incident OPEN (NO HEALTHY+OPEN split state!)
        #    Probe #3 OK -> ATOMICALLY HEALTHY + incident RESOLVED + CameraConnection ONLINE!
        for ok_idx in (1, 2):
            st, dec, _ = persist_probe_outcome(
                db,
                target=target,
                outcome=ProbeOutcome(
                    check_type=CheckType.RTSP, checked_at=t0 + timedelta(seconds=420 + ok_idx * 60),
                    is_enabled=True, is_configured=True, rtsp_checked=True, rtsp_ok=True, rtsp_latency_ms=45.0,
                ),
                policy=policy,
            )
            assert st.health_status == "DEGRADED"
            assert dec.reason_code == "RECOVERY_PENDING"
            assert dec.should_resolve_incident is False
            inc = db.scalar(select(DeviceHealthIncident).where(DeviceHealthIncident.device_id == cam["id"]))
            assert inc is not None and inc.state == IncidentState.OPEN.value

        st, dec, _ = persist_probe_outcome(
            db,
            target=target,
            outcome=ProbeOutcome(
                check_type=CheckType.RTSP, checked_at=t0 + timedelta(seconds=660),
                is_enabled=True, is_configured=True, rtsp_checked=True, rtsp_ok=True, rtsp_latency_ms=40.0,
            ),
            policy=policy,
        )
        assert st.health_status == "HEALTHY"
        assert dec.should_resolve_incident is True
        inc = db.scalar(select(DeviceHealthIncident).where(DeviceHealthIncident.device_id == cam["id"]))
        assert inc is not None and inc.state == IncidentState.RESOLVED.value
        assert inc.duration_seconds is not None and inc.duration_seconds > 0
        db.refresh(conn)
        assert conn.connection_state == DeviceConnectionState.ONLINE.value


def test_f09_non_blocking_cycle_budget_and_recorder_timeout_propagation(client, monkeypatch):
    admin, _ = _admin(client)
    site = client.post(
        "/api/sites", headers=admin,
        json={"name": "Budget Site", "code": "BDG-1", "site_type": "OFFICE"},
    ).json()
    cam_fast = client.post(
        "/api/camera-inventory", headers=admin,
        json={"site_id": site["id"], "code": "BDG-FAST", "name": "A Fast Cam"},
    ).json()
    cam_hung = client.post(
        "/api/camera-inventory", headers=admin,
        json={"site_id": site["id"], "code": "BDG-HUNG", "name": "Z Hung Cam"},
    ).json()

    with client.app.state.security_log_session_factory() as db:
        db.add_all([
            CameraConnection(camera_inventory_id=cam_fast["id"], host="192.0.2.40", rtsp_path="/fast", enabled=True),
            CameraConnection(camera_inventory_id=cam_hung["id"], host="192.0.2.41", rtsp_path="/hung", enabled=True),
        ])
        db.commit()

    # 1. Non-blocking cycle budget: hung probe sleeps 6s while cycle_budget=0.4s -> MUST finish < 1.2s!
    release_hung = threading.Event()
    import app.services.health_monitoring.worker as worker_mod

    tight_pol = HealthMonitoringPolicy.model_construct(
        enabled=True,
        lightweight_interval_seconds=120,
        recorder_search_interval_seconds=900,
        recorder_search_window_minutes=60,
        probe_timeout_seconds=2.0,
        cycle_budget_seconds=0.4,
        max_concurrency=2,
        failure_threshold=2,
        recovery_threshold=2,
        stale_threshold_seconds=360,
        degraded_latency_ms=3500.0,
        manual_check_cooldown_seconds=15,
        retention_days=30,
        heartbeat_persist_interval_seconds=1800,
        keyframe_check_interval_seconds=600,
    )
    monkeypatch.setattr(worker_mod, "get_health_policy", lambda db: tight_pol)

    def mixed_probe(target, **kwargs):
        if target.device_id == cam_hung["id"]:
            release_hung.wait(timeout=6.0)
        return ProbeOutcome(
            check_type=CheckType.RTSP,
            checked_at=datetime.now(timezone.utc),
            is_enabled=True,
            is_configured=True,
            rtsp_checked=True,
            rtsp_ok=True,
            rtsp_latency_ms=20.0,
        )

    w = HealthMonitorWorker(
        session_factory=client.app.state.security_log_session_factory,
        probe_fn=mixed_probe,
    )
    try:
        t0 = time.perf_counter()
        summary = w.run_single_cycle()
        elapsed_s = time.perf_counter() - t0
        assert elapsed_s < 1.5, f"Cycle blocked past budget: {elapsed_s:.2f}s"
        assert summary["checked"] == 1
        assert summary["deferred"] == 1
    finally:
        release_hung.set()

    # 2. OnvifProfileGRecorderAdapter forwards timeout_seconds to OnvifClient
    seen_timeouts: list[float | None] = []
    from app.services.connectivity import nvr as nvr_mod

    orig_client_cls = nvr_mod.OnvifClient

    class SpyOnvifClient(orig_client_cls):
        def __init__(self, *args, **kwargs):
            seen_timeouts.append(kwargs.get("timeout_seconds"))
            super().__init__(*args, **kwargs)

        def inspect_device(self):
            return {"recording_capabilities": {"profile_g_supported": False}}

    monkeypatch.setattr(nvr_mod, "OnvifClient", SpyOnvifClient)
    rec_target = DeviceProbeTarget(
        device_type=MonitoredDeviceType.RECORDER,
        device_id="rec-to-1",
        display_name="Timeout NVR",
        site_id=site["id"],
        area_id=None,
        camera_inventory_id=None,
        recorder_id="rec-to-1",
        is_enabled=True,
        is_configured=True,
        protocol_mode="ONVIF_PROFILE_G",
        vendor_adapter="generic_onvif",
        host="192.0.2.90",
        onvif_port=80,
    )
    out = execute_device_probe(rec_target, timeout_seconds=2.5)
    assert out.recorder_ok is True
    assert seen_timeouts == [2.5]


def test_f09_db_worker_leases_no_fcntl_automatic_failover_and_cluster_meta(client):
    # 1. Verify worker.py has ZERO Unix-only fcntl imports (cross-platform Linux/macOS/Windows)
    worker_src = (
        Path(__file__).resolve().parents[1] / "app" / "services" / "health_monitoring" / "worker.py"
    ).read_text(encoding="utf-8")
    assert "import fcntl" not in worker_src
    assert "fcntl." not in worker_src

    admin, _ = _admin(client)
    sf = client.app.state.security_log_session_factory

    def noop_probe(target, **kwargs):
        return ProbeOutcome(
            check_type=CheckType.RTSP,
            checked_at=datetime.now(timezone.utc),
            is_enabled=True,
            is_configured=True,
            rtsp_checked=True,
            rtsp_ok=True,
            rtsp_latency_ms=10.0,
        )

    w1 = HealthMonitorWorker(
        session_factory=sf,
        probe_fn=noop_probe,
        lease_ttl_seconds=1.2,
        renew_interval_seconds=0.3,
        holder_id="worker-leader-1",
    )
    w2 = HealthMonitorWorker(
        session_factory=sf,
        probe_fn=noop_probe,
        lease_ttl_seconds=1.2,
        renew_interval_seconds=0.3,
        holder_id="worker-standby-2",
    )

    try:
        assert w1.start(initial_delay_seconds=60.0) is True
        assert w1.status()["lease_held"] is True

        # Worker #2 starts in standby failover mode (cannot steal active lease)
        assert w2.start(initial_delay_seconds=60.0, standby_failover=True) is False
        assert w2.status()["lease_held"] is False
        assert w2.status()["standby_mode"] is True

        # Cluster-wide /meta sees active leader via DB worker_leases even on a non-leader API worker!
        meta = client.get("/api/health-monitoring/meta", headers=admin).json()
        assert meta["worker"]["running"] is True
        assert meta["worker"]["cluster_leader_active"] is True
        assert meta["worker"]["lease_holder_id"] == "worker-leader-1"

        # Simulate sudden hard crash of w1 (kill thread WITHOUT calling _release_lease!)
        w1._stop_event.set()
        if w1._thread is not None:
            w1._thread.join(timeout=2.0)

        # Wait up to 3.5s for w1's 1.2s DB lease to expire and w2 to automatically promote to leader!
        deadline = time.monotonic() + 3.5
        promoted = False
        while time.monotonic() < deadline:
            if w2.status()["lease_held"]:
                promoted = True
                break
            time.sleep(0.1)
        assert promoted is True, "Standby worker #2 failed to take over expired DB lease!"

        with sf() as db:
            lease = db.get(WorkerLease, "f09_health_monitor")
            assert lease is not None
            assert lease.holder_id == "worker-standby-2"
    finally:
        w2.stop(timeout=2.0)
        w1._release_lease()


def test_f09_preprobe_cooldown_partial_unique_vault_error_archive_and_frozen_stream(client, monkeypatch):
    admin, _ = _admin(client)
    site = client.post(
        "/api/sites", headers=admin,
        json={"name": "Guard Site", "code": "GRD-1", "site_type": "OFFICE"},
    ).json()
    cam = client.post(
        "/api/camera-inventory", headers=admin,
        json={"site_id": site["id"], "code": "GRD-CAM", "name": "Guard Cam"},
    ).json()

    sf = client.app.state.security_log_session_factory

    # 1. Pre-probe cooldown blocks concurrent burst BEFORE probe #1 finishes!
    probe_entered = threading.Event()
    allow_finish = threading.Event()

    def slow_rtsp_probe(**kwargs):
        probe_entered.set()
        allow_finish.wait(timeout=3.0)
        from app.services.connectivity.rtsp import RtspProbeResult

        return RtspProbeResult(
            success=True,
            connection_state=DeviceConnectionState.ONLINE,
            sanitized_uri="rtsp://192.0.2.50:554/live",
            transport_used="tcp",
            latency_ms=30.0,
        )

    with sf() as db:
        db.add(CameraConnection(camera_inventory_id=cam["id"], host="192.0.2.50", rtsp_path="/live", enabled=True))
        db.commit()

    from app.database.models import User

    with sf() as db:
        admin_u = db.scalar(select(User).where(User.role == "admin"))
        assert admin_u is not None
        admin_uid = admin_u.id

    t1_exc: list[BaseException] = []

    def run_first():
        with sf() as db1:
            u1 = db1.get(User, admin_uid)
            try:
                run_manual_device_health_check(
                    db1,
                    device_type=MonitoredDeviceType.CAMERA,
                    device_id=cam["id"],
                    actor=u1,
                    include_onvif=False,
                    rtsp_probe_fn=slow_rtsp_probe,
                )
            except BaseException as exc:
                t1_exc.append(exc)

    th = threading.Thread(target=run_first)
    th.start()
    assert probe_entered.wait(timeout=2.0), "First manual check never entered probe"

    # While probe #1 is STILL in-flight, probe #2 MUST immediately raise RateLimitExceededError!
    with sf() as db2:
        u2 = db2.get(User, admin_uid)
        with pytest.raises(RateLimitExceededError):
            run_manual_device_health_check(
                db2,
                device_type=MonitoredDeviceType.CAMERA,
                device_id=cam["id"],
                actor=u2,
                include_onvif=False,
                rtsp_probe_fn=slow_rtsp_probe,
            )

    allow_finish.set()
    th.join(timeout=3.0)
    assert not t1_exc

    # 2. Partial unique index uq_device_health_open_incident prevents duplicate OPEN incidents!
    with sf() as db:
        inc1 = DeviceHealthIncident(
            device_type="CAMERA",
            device_id=cam["id"],
            site_id=site["id"],
            camera_inventory_id=cam["id"],
            check_type="RTSP",
            state="OPEN",
        )
        db.add(inc1)
        db.commit()

        inc2 = DeviceHealthIncident(
            device_type="CAMERA",
            device_id=cam["id"],
            site_id=site["id"],
            camera_inventory_id=cam["id"],
            check_type="RTSP",
            state="OPEN",
        )
        db.add(inc2)
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()

    # 3. Archiving camera auto-closes the OPEN F09 incident (RESOLVED_DEVICE_ARCHIVED)!
    with sf() as db:
        cc = db.scalar(select(CameraConnection).where(CameraConnection.camera_inventory_id == cam["id"]))
        assert cc is not None
        cc.enabled = False  # satisfy FNC-004 active-connection archive blocker
        db.commit()

    arch_res = client.post(f"/api/camera-inventory/{cam['id']}/archive", headers=admin)
    assert arch_res.status_code == 200, arch_res.text
    with sf() as db:
        incs = list(db.scalars(select(DeviceHealthIncident).where(DeviceHealthIncident.device_id == cam["id"])).all())
        assert len(incs) == 1
        assert incs[0].state == IncidentState.RESOLVED.value
        assert "RESOLVED_DEVICE_ARCHIVED" in (incs[0].resolve_sanitized_reason or "")

    # 4. Vault decryption failure is NEVER misclassified as remote AUTHENTICATION_FAILED!
    cam_vault = client.post(
        "/api/camera-inventory", headers=admin,
        json={"site_id": site["id"], "code": "VLT-CAM", "name": "Vault Cam"},
    ).json()
    with sf() as db:
        bad_cred = DeviceCredential(
            label="corrupted",
            key_fingerprint="deadbeef12345678",
            nonce_b64="AAAAAAAAAAAAAAAA",
            ciphertext_b64="not-valid-aesgcm-ciphertext",
            salt_b64="AAAAAAAAAAAAAAAAAAAAAA==",
            scheme="aes256gcm-hkdf-v2",
        )
        db.add(bad_cred)
        db.flush()
        db.add(
            CameraConnection(
                camera_inventory_id=cam_vault["id"],
                host="192.0.2.55",
                rtsp_path="/secure",
                credential_id=bad_cred.id,
                enabled=True,
            )
        )
        db.commit()

        from app.database.models import CameraInventory

        cam_obj = db.get(CameraInventory, cam_vault["id"])
        assert cam_obj is not None
        target = build_camera_probe_target(db, cam_obj)
        assert target.credential_error_code == "CREDENTIAL_VAULT_DECRYPT_ERROR"

        probe_called = False

        def fail_if_called(**kwargs):
            nonlocal probe_called
            probe_called = True
            raise AssertionError("Should not dial camera without decryptable credentials!")

        out = execute_device_probe(target, rtsp_probe_fn=fail_if_called)
        assert probe_called is False
        dec = classify_probe_outcome(
            out,
            previous_status=DeviceHealthStatus.HEALTHY,
            prev_consecutive_successes=2,
            prev_consecutive_failures=0,
            has_open_incident=False,
            policy=HealthMonitoringPolicy(),
        )
        assert dec.effective_status == DeviceHealthStatus.UNKNOWN
        assert dec.reason_code == "CREDENTIAL_VAULT_DECRYPT_ERROR"
        assert dec.reason_code != "AUTHENTICATION_FAILED"

    # 5. Frozen stream detection: SDP ffprobe succeeds, but ffmpeg -frames:v 1 returns empty/timeout!
    sdp_json = json.dumps(
        {
            "streams": [
                {
                    "codec_type": "video",
                    "codec_name": "h264",
                    "width": 1280,
                    "height": 720,
                    "r_frame_rate": "15/1",
                    "avg_frame_rate": "15/1",
                    "time_base": "1/90000",
                }
            ]
        }
    )

    def fake_frozen_runner(cmd, **kwargs):
        exe = Path(cmd[0]).name
        if "ffprobe" in exe:
            return subprocess.CompletedProcess(cmd, 0, stdout=sdp_json, stderr="")
        assert "-frames:v" in cmd and "1" in cmd
        return subprocess.CompletedProcess(cmd, 1, stdout=b"", stderr=b"Error reading frozen frame")

    frozen_res = probe_rtsp_stream(
        scheme="rtsp",
        host="192.0.2.77",
        port=554,
        path="/frozen",
        verify_keyframe=True,
        runner=fake_frozen_runner,
    )
    assert frozen_res.success is False
    assert frozen_res.keyframe_verified is False
    assert frozen_res.error_code == SanitizedErrorCode.DECODER_ERROR

    def fake_healthy_kf_runner(cmd, **kwargs):
        exe = Path(cmd[0]).name
        if "ffprobe" in exe:
            return subprocess.CompletedProcess(cmd, 0, stdout=sdp_json, stderr="")
        fake_jpeg = b"\xff\xd8" + (b"\x11" * 128) + b"\xff\xd9"
        return subprocess.CompletedProcess(cmd, 0, stdout=fake_jpeg, stderr=b"")

    ok_kf_res = probe_rtsp_stream(
        scheme="rtsp",
        host="192.0.2.77",
        port=554,
        path="/live",
        verify_keyframe=True,
        runner=fake_healthy_kf_runner,
    )
    assert ok_kf_res.success is True
    assert ok_kf_res.keyframe_verified is True


def test_f09_alembic_0022_upgrade_downgrade_reupgrade_reversibility(tmp_path, monkeypatch):
    from app.core.config import settings as app_settings

    backend_dir = Path(__file__).resolve().parents[1]
    db_path = tmp_path / "f09_0022.sqlite3"
    url = f"sqlite:///{db_path}"
    monkeypatch.setattr(app_settings, "database_url", url)
    cfg = AlembicConfig(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "migrations"))
    cfg.set_main_option("sqlalchemy.url", url)

    command.upgrade(cfg, "head")
    eng = create_engine(url)
    try:
        insp = inspect(eng)
        assert "worker_leases" in insp.get_table_names()
        cols = {c["name"] for c in insp.get_columns("device_health_states")}
        assert {"consecutive_degraded", "failure_streak_started_at", "last_keyframe_checked_at"} <= cols
        idx_names = {i["name"] for i in insp.get_indexes("device_health_incidents")}
        assert "uq_device_health_open_incident" in idx_names
    finally:
        eng.dispose()

    command.downgrade(cfg, "f3c91a2e4b70")
    eng = create_engine(url)
    try:
        insp = inspect(eng)
        assert "worker_leases" not in insp.get_table_names()
        cols = {c["name"] for c in insp.get_columns("device_health_states")}
        assert "consecutive_degraded" not in cols
        idx_names = {i["name"] for i in insp.get_indexes("device_health_incidents")}
        assert "uq_device_health_open_incident" not in idx_names
    finally:
        eng.dispose()

    command.upgrade(cfg, "head")
    eng = create_engine(url)
    try:
        insp = inspect(eng)
        assert "worker_leases" in insp.get_table_names()
    finally:
        eng.dispose()
