"""Security regression tests for VIMAS-AUD-SEC-011.

Covers:
1. Immediate (<1s) forcible disconnection of open `/api/ws` WebSocket (WS code 4401),
   `/api/monitoring/stream/{camera_id}` MJPEG stream, and
   `/api/connectivity/cameras/{id}/stream/preview` F03 MJPEG stream upon admin deactivation
   of a user — without disrupting other active users on the same server/camera — and
   rejection of reconnects with WS 4401 / HTTP 401.
2. Immediate forcible disconnection on `POST /api/auth/logout` (session-scoped, leaving
   a user's other active session intact), password reset, and role downgrade (`operator` -> `viewer`).
3. Periodic heartbeat DB revalidation catching out-of-band DB deactivation/revocation
   (bypassing in-process disconnect hooks) across `/api/ws`, `/api/monitoring/stream/{id}`,
   and `/api/connectivity/cameras/{id}/stream/preview`.
4. `AnalysisManager.stream_preview` immediate revocation & clean subscriber decrement.
5. Immediate WebSocket disconnect and reconnect denial (`4401`) upon `DELETE /api/security/users/{id}`.
"""

from __future__ import annotations

import asyncio
import threading
import time
from types import SimpleNamespace

import pytest
from sqlalchemy import text
from starlette.websockets import WebSocketDisconnect

from app.core.config import settings
from app.database.session import get_db
from app.main import hub
from app.services.analysis.jobs import AnalysisJob, analysis_manager
from app.services.connectivity.rtsp import ManagedStreamSession, stream_session_manager
from app.services.live_revocation import live_connection_registry
from app.services.monitoring.manager import CameraPipeline, monitoring_service

PW = "Sec011StrongPassphrase!2026"


def _db_session(client):
    gen = client.app.dependency_overrides[get_db]()
    return gen, next(gen)


def _setup_admin_and_operator(client):
    reg = client.post(
        "/api/auth/register",
        json={"name": "SEC011 Admin", "email": "sec011-admin@example.com", "password": PW},
    )
    assert reg.status_code == 201, reg.text
    admin_tok = reg.json()["access_token"]
    admin_hdr = {"Authorization": f"Bearer {admin_tok}"}

    created = client.post(
        "/api/security/users",
        headers=admin_hdr,
        json={"name": "SEC011 Op", "email": "sec011-op@example.com", "password": PW, "role": "operator"},
    )
    assert created.status_code == 201, created.text
    op_user = created.json()

    login = client.post("/api/auth/login", json={"email": "sec011-op@example.com", "password": PW})
    assert login.status_code == 200, login.text
    op_tok = login.json()["access_token"]
    op_hdr = {"Authorization": f"Bearer {op_tok}"}
    return admin_tok, admin_hdr, op_user, op_tok, op_hdr


def _make_monitoring_pipeline(cam_id: str) -> CameraPipeline:
    pipe = CameraPipeline(
        camera_id=cam_id,
        camera_name="SEC011 Cam",
        source=SimpleNamespace(),  # type: ignore[arg-type]
        worker=SimpleNamespace(),  # type: ignore[arg-type]
    )
    pipe.latest_jpeg = b"\xff\xd8\xff\xe0MONITOR_FRAME\xff\xd9"
    pipe.frame_sequence = 1
    return pipe


def _make_preview_session(cam_id: str, profile: str = "substream") -> ManagedStreamSession:
    sess = ManagedStreamSession(
        session_key=f"{cam_id}:{profile}",
        camera_inventory_id=cam_id,
        profile_name=profile,
        sanitized_uri="rtsp://192.168.1.55:554/stream",
        transport="tcp",
        max_fps=8.0,
    )
    sess.latest_jpeg = b"\xff\xd8\xff\xe0PREVIEW_FRAME\xff\xd9"
    sess.frame_sequence = 1
    return sess


def test_ws_and_mjpeg_disconnect_immediately_on_user_deactivation(client):
    admin_tok, admin_hdr, op_user, op_tok, op_hdr = _setup_admin_and_operator(client)
    cam_id = "cam-sec011-deact"
    pipe = _make_monitoring_pipeline(cam_id)
    prev_sess = _make_preview_session(cam_id)

    sess_key = stream_session_manager.key_for(cam_id, "substream")
    monitoring_service._pipelines[cam_id] = pipe
    with stream_session_manager._lock:
        stream_session_manager._sessions[sess_key] = prev_sess

    # Run operator's two MJPEG HTTP streams in background threads so they remain open
    # waiting for subsequent frames until deactivation kicks them!
    mon_done = threading.Event()
    prev_done = threading.Event()
    mon_result: dict[str, object] = {}
    prev_result: dict[str, object] = {}

    def _run_mon_stream():
        try:
            r = client.get(f"/api/monitoring/stream/{cam_id}", headers=op_hdr)
            mon_result["status"] = r.status_code
            mon_result["body"] = r.content
        finally:
            mon_done.set()

    def _run_prev_stream():
        try:
            r = client.get(
                f"/api/connectivity/cameras/{cam_id}/stream/preview",
                headers=op_hdr,
            )
            prev_result["status"] = r.status_code
            prev_result["body"] = r.content
        finally:
            prev_done.set()

    t_mon = threading.Thread(target=_run_mon_stream, daemon=True)
    t_prev = threading.Thread(target=_run_prev_stream, daemon=True)

    try:
        client.cookies.clear()
        with client.websocket_connect("/api/ws", headers=admin_hdr) as ws_admin:
            with client.websocket_connect("/api/ws", headers=op_hdr) as ws_op:
                t_mon.start()
                t_prev.start()

                # Wait briefly until both MJPEG streams are actively subscribed
                deadline = time.monotonic() + 2.0
                while time.monotonic() < deadline:
                    if (
                        pipe.stream_subscribers >= 1
                        and prev_sess.consumer_count >= 1
                        and live_connection_registry.active_stream_count(user_id=op_user["id"]) == 2
                    ):
                        break
                    time.sleep(0.02)

                assert pipe.stream_subscribers == 1
                assert prev_sess.consumer_count == 1
                assert live_connection_registry.active_stream_count(user_id=op_user["id"]) == 2

                # Admin deactivates operator -> ALL open live connections MUST drop < 1s
                t0 = time.monotonic()
                deact = client.patch(
                    f"/api/security/users/{op_user['id']}",
                    headers=admin_hdr,
                    json={"is_active": False},
                )
                assert deact.status_code == 200

                # 1. Operator's open WS closes immediately with code 4401
                with pytest.raises(WebSocketDisconnect) as ws_exc:
                    ws_op.receive_text()
                ws_elapsed = time.monotonic() - t0
                assert ws_exc.value.code == 4401
                assert ws_elapsed < 1.0, f"WS disconnect took too long: {ws_elapsed:.3f}s"

                # 2. Both open MJPEG streams terminate cleanly < 1s
                assert mon_done.wait(timeout=1.0), "Monitoring MJPEG stream did not terminate on deactivation"
                assert prev_done.wait(timeout=1.0), "F03 preview MJPEG stream did not terminate on deactivation"
                assert mon_result.get("status") == 200
                assert b"MONITOR_FRAME" in mon_result.get("body", b"")
                assert prev_result.get("status") == 200
                assert b"PREVIEW_FRAME" in prev_result.get("body", b"")
                assert pipe.stream_subscribers == 0
                assert prev_sess.consumer_count == 0
                assert live_connection_registry.active_stream_count(user_id=op_user["id"]) == 0

                # 3. Admin's open WS remained completely unaffected!
                asyncio.run(hub.broadcast({"type": "ping", "message": "admin-still-alive"}))
                assert ws_admin.receive_json()["message"] == "admin-still-alive"

        # 4. Reconnect attempts with operator's prior credentials all fail immediately
        with pytest.raises(WebSocketDisconnect) as reconn_exc:
            with client.websocket_connect("/api/ws", headers=op_hdr):
                pass
        assert reconn_exc.value.code == 4401
        assert client.get(f"/api/monitoring/stream/{cam_id}", headers=op_hdr).status_code == 401
        assert (
            client.get(f"/api/connectivity/cameras/{cam_id}/stream/preview", headers=op_hdr).status_code
            == 401
        )
    finally:
        pipe.stop.set()
        prev_sess.stop_event.set()
        with pipe.stream_condition:
            pipe.stream_condition.notify_all()
        with prev_sess.condition:
            prev_sess.condition.notify_all()
        t_mon.join(timeout=2.0)
        t_prev.join(timeout=2.0)
        monitoring_service._pipelines.pop(cam_id, None)
        with stream_session_manager._lock:
            stream_session_manager._sessions.pop(sess_key, None)


def test_ws_disconnects_on_logout_password_reset_and_role_change(client):
    _, admin_hdr, op_user, op_tok1, op_hdr1 = _setup_admin_and_operator(client)

    # Open a second independent session for the same operator
    login2 = client.post("/api/auth/login", json={"email": "sec011-op@example.com", "password": PW})
    assert login2.status_code == 200
    op_hdr2 = {"Authorization": f"Bearer {login2.json()['access_token']}"}

    client.cookies.clear()
    with client.websocket_connect("/api/ws", headers=op_hdr1) as ws1:
        with client.websocket_connect("/api/ws", headers=op_hdr2) as ws2:
            # 1. Logout Session 1 -> ONLY ws1 disconnects (<1s, 4401); ws2 stays alive
            t0 = time.monotonic()
            out = client.post("/api/auth/logout", headers=op_hdr1)
            assert out.status_code == 200
            with pytest.raises(WebSocketDisconnect) as exc1:
                ws1.receive_text()
            assert exc1.value.code == 4401
            assert (time.monotonic() - t0) < 1.0

            asyncio.run(hub.broadcast({"type": "ping", "message": "sess2-ok"}))
            assert ws2.receive_json()["message"] == "sess2-ok"

            # 2. Password reset -> ws2 disconnects immediately (<1s, 4401)
            t1 = time.monotonic()
            pw_res = client.patch(
                f"/api/security/users/{op_user['id']}",
                headers=admin_hdr,
                json={"password": "RotatedSec011Password!2027"},
            )
            assert pw_res.status_code == 200
            with pytest.raises(WebSocketDisconnect) as exc2:
                ws2.receive_text()
            assert exc2.value.code == 4401
            assert (time.monotonic() - t1) < 1.0

    # 3. Role downgrade (operator -> viewer) -> open WS disconnects immediately (<1s, 4401)
    login3 = client.post(
        "/api/auth/login",
        json={"email": "sec011-op@example.com", "password": "RotatedSec011Password!2027"},
    )
    assert login3.status_code == 200
    op_hdr3 = {"Authorization": f"Bearer {login3.json()['access_token']}"}

    client.cookies.clear()
    with client.websocket_connect("/api/ws", headers=op_hdr3) as ws3:
        t2 = time.monotonic()
        demote = client.patch(
            f"/api/security/users/{op_user['id']}",
            headers=admin_hdr,
            json={"role": "viewer"},
        )
        assert demote.status_code == 200
        with pytest.raises(WebSocketDisconnect) as exc3:
            ws3.receive_text()
        assert exc3.value.code == 4401
        assert (time.monotonic() - t2) < 1.0


def test_periodic_heartbeat_catches_out_of_band_db_deactivation(client, monkeypatch):
    _, _, op_user, _, op_hdr = _setup_admin_and_operator(client)
    monkeypatch.setattr(settings, "live_session_heartbeat_seconds", 0.12)

    cam_id = "cam-sec011-hb"
    pipe = _make_monitoring_pipeline(cam_id)
    prev_sess = _make_preview_session(cam_id)
    sess_key = stream_session_manager.key_for(cam_id, "substream")
    monitoring_service._pipelines[cam_id] = pipe
    with stream_session_manager._lock:
        stream_session_manager._sessions[sess_key] = prev_sess

    mon_done = threading.Event()
    prev_done = threading.Event()

    def _run_mon():
        try:
            client.get(f"/api/monitoring/stream/{cam_id}", headers=op_hdr)
        finally:
            mon_done.set()

    def _run_prev():
        try:
            client.get(f"/api/connectivity/cameras/{cam_id}/stream/preview", headers=op_hdr)
        finally:
            prev_done.set()

    t_mon = threading.Thread(target=_run_mon, daemon=True)
    t_prev = threading.Thread(target=_run_prev, daemon=True)

    try:
        client.cookies.clear()
        with client.websocket_connect("/api/ws", headers=op_hdr) as ws_op:
            t_mon.start()
            t_prev.start()

            deadline = time.monotonic() + 2.0
            while time.monotonic() < deadline:
                if pipe.stream_subscribers >= 1 and prev_sess.consumer_count >= 1:
                    break
                time.sleep(0.02)

            assert pipe.stream_subscribers == 1
            assert prev_sess.consumer_count == 1

            # Directly deactivate user in DB WITHOUT calling live_connection_registry!
            # The periodic heartbeat MUST detect this and close WS (4401) + MJPEG streams.
            t0 = time.monotonic()
            gen, db = _db_session(client)
            try:
                db.execute(
                    text("UPDATE users SET is_active = 0 WHERE id = :uid"),
                    {"uid": op_user["id"]},
                )
                db.commit()
            finally:
                gen.close()

            with pytest.raises(WebSocketDisconnect) as ws_exc:
                ws_op.receive_text()
            assert ws_exc.value.code == 4401
            assert (time.monotonic() - t0) < 1.5

            assert mon_done.wait(timeout=1.5), "Monitoring MJPEG heartbeat did not close stream"
            assert prev_done.wait(timeout=1.5), "F03 preview MJPEG heartbeat did not close stream"
            assert pipe.stream_subscribers == 0
            assert prev_sess.consumer_count == 0
    finally:
        pipe.stop.set()
        prev_sess.stop_event.set()
        with pipe.stream_condition:
            pipe.stream_condition.notify_all()
        with prev_sess.condition:
            prev_sess.condition.notify_all()
        t_mon.join(timeout=2.0)
        t_prev.join(timeout=2.0)
        monitoring_service._pipelines.pop(cam_id, None)
        with stream_session_manager._lock:
            stream_session_manager._sessions.pop(sess_key, None)


def test_analysis_preview_and_user_deletion_disconnect_live_connections(client, monkeypatch):
    _, admin_hdr, op_user, _, op_hdr = _setup_admin_and_operator(client)

    # 1. AnalysisManager.stream_preview terminates immediately on disconnect_user()
    job = AnalysisJob(
        id="job-sec011-preview",
        path="/tmp/fake.mp4",
        model_path="/tmp/fake.onnx",
        source_filename="fake.mp4",
        owner_id=op_user["id"],
    )
    job.state = "RUNNING"
    job.latest_preview_jpeg = b"\xff\xd8\xff\xe0ANALYSIS_FRAME\xff\xd9"
    job.frame_sequence = 1

    stream_done = threading.Event()
    chunks: list[bytes] = []

    def _consume_preview():
        try:
            for chunk in analysis_manager.stream_preview(job, user_id=op_user["id"]):
                chunks.append(chunk)
        finally:
            stream_done.set()

    t_job = threading.Thread(target=_consume_preview, daemon=True)
    t_job.start()

    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline and job.preview_subscribers < 1:
        time.sleep(0.02)
    assert job.preview_subscribers == 1

    # 2. Deleting user via DELETE /api/security/users/{id} immediately disconnects BOTH WS and preview stream
    monkeypatch.setattr(analysis_manager, "delete_for_user", lambda _uid: 0)
    client.cookies.clear()
    with client.websocket_connect("/api/ws", headers=op_hdr) as ws_op:
        t0 = time.monotonic()
        del_res = client.delete(f"/api/security/users/{op_user['id']}", headers=admin_hdr)
        assert del_res.status_code == 200

        with pytest.raises(WebSocketDisconnect) as ws_exc:
            ws_op.receive_text()
        assert ws_exc.value.code == 4401
        assert (time.monotonic() - t0) < 1.0

    assert stream_done.wait(timeout=1.0), "Analysis preview stream did not terminate on user deletion"
    assert any(b"ANALYSIS_FRAME" in c for c in chunks)
    assert job.preview_subscribers == 0
    t_job.join(timeout=2.0)
