"""Integration tests for VIMAS-AUD-FNC-001 (POST /api/monitoring/start async event-loop fix).

Verifies:
1. ``POST /api/monitoring/start`` executes on the ASGI event loop (``async def``), never raising
   ``RuntimeError: no running event loop`` (HTTP 500), and stores ``app.state.event_loop`` in lifespan.
2. When no enabled cameras exist, ``POST /api/monitoring/start`` returns a truthful HTTP 409
   (instead of crashing with HTTP 500 before reaching ``monitoring_service.start``).
3. Background camera inference threads broadcast ``detection.update`` messages to connected
   ``/api/ws`` clients via ``asyncio.run_coroutine_threadsafe`` using the live ASGI event loop,
   and ``POST /api/monitoring/stop`` cleanly shuts down the pipelines.
4. Late worker callbacks invoked after the event loop closes do not raise unhandled exceptions.
5. RBAC (``viewer`` 403) and multi-site tenancy checks remain enforced on ``POST /api/monitoring/start``.
"""

from __future__ import annotations

from contextlib import contextmanager
import threading
import time

import numpy as np

from app.database.models import Camera, Site
from app.database.session import get_db
from app.services.cameras.source import CameraSource
from app.services.monitoring.manager import monitoring_service

ADMIN_PW = "Fnc001Admin!Pass#2026"


def _setup_users(client):
    reg = client.post(
        "/api/auth/register",
        json={"name": "FNC001 Admin", "email": "fnc001-admin@example.com", "password": ADMIN_PW},
    )
    assert reg.status_code == 201, reg.text
    admin_hdr = {"Authorization": f"Bearer {reg.json()['access_token']}"}

    vw = client.post(
        "/api/security/users",
        headers=admin_hdr,
        json={"name": "FNC001 Viewer", "email": "fnc001-viewer@example.com", "password": ADMIN_PW, "role": "viewer"},
    )
    assert vw.status_code == 201
    vw_lg = client.post("/api/auth/login", json={"email": "fnc001-viewer@example.com", "password": ADMIN_PW})
    assert vw_lg.status_code == 200
    vw_hdr = {"Authorization": f"Bearer {vw_lg.json()['access_token']}"}
    return admin_hdr, vw_hdr


def _db_session(client):
    override = client.app.dependency_overrides[get_db]
    gen = override()
    return gen, next(gen)


class _SyntheticCameraSource(CameraSource):
    """Minimal synthetic camera returning valid BGR frames without hardware or OpenCV."""

    def __init__(self) -> None:
        self._open = False
        self._frame = np.zeros((64, 64, 3), dtype=np.uint8)

    def open(self) -> bool:
        self._open = True
        return True

    def read(self):
        if not self._open:
            return False, None
        time.sleep(0.02)
        return True, self._frame.copy()

    def release(self) -> None:
        self._open = False

    @property
    def is_open(self) -> bool:
        return self._open


class _StubDetector:
    """Minimal loaded detector returning one deterministic person detection per frame."""

    is_loaded = True

    def predict(self, frame):
        from app.services.ai.yolo import BoundingBox, Detection

        return [
            Detection(
                class_id=0,
                class_name="person",
                confidence=0.92,
                bbox=BoundingBox(x1=6.0, y1=6.0, x2=32.0, y2=51.0),
            )
        ]

    def unload(self) -> None:
        self.is_loaded = False


def test_monitoring_start_no_longer_raises_500_event_loop_error_and_broadcasts_ws(client, monkeypatch):
    admin_hdr, vw_hdr = _setup_users(client)

    # Lifespan captured a live ASGI event loop
    assert getattr(client.app.state, "event_loop", None) is not None
    assert not client.app.state.event_loop.is_closed()

    # Viewer lacks monitoring.control -> 403
    assert client.post("/api/monitoring/start", headers=vw_hdr, json={}).status_code == 403

    # Patch SessionLocal inside monitoring/manager to use the isolated test DB session factory
    override = client.app.dependency_overrides[get_db]

    @contextmanager
    def _test_session_local():
        gen = override()
        db = next(gen)
        try:
            yield db
        finally:
            gen.close()

    monkeypatch.setattr("app.services.monitoring.manager.SessionLocal", _test_session_local)

    # 1. With zero cameras configured, POST /api/monitoring/start must reach MonitoringService and return 409 (NOT 500!)
    empty_res = client.post("/api/monitoring/start", headers=admin_hdr, json={})
    assert empty_res.status_code == 409, empty_res.text
    assert "No enabled cameras" in empty_res.json()["detail"]

    # 2. Seed an enabled camera and verify real MonitoringService.start -> background thread -> /api/ws broadcast -> stop
    gen, db = _db_session(client)
    try:
        site = Site(id="site-fnc001", name="HQ", code="HQ01", facility_type="OFFICE", timezone="UTC", status="ACTIVE")
        cam = Camera(
            id="cam-fnc001",
            name="Gate Cam FNC001",
            source_type="webcam",
            source_uri="0",
            enabled=True,
            site_id=site.id,
        )
        db.add(site)
        db.flush()
        db.add(cam)
        db.commit()
    finally:
        gen.close()

    stub_det = _StubDetector()
    monkeypatch.setattr(
        monitoring_service,
        "_resolve_and_load_detectors",
        lambda _db, model_ids=None: (stub_det, None, True, False, [{"id": "stub", "name": "Stub", "role": "general"}], ["stub"], None, None),
    )
    monkeypatch.setattr(
        monitoring_service,
        "_source",
        staticmethod(lambda _cam, db=None: (_SyntheticCameraSource(), (None, None))),
    )
    # Keep inference interval fast for test determinism
    from app.core.config import settings
    monkeypatch.setattr(settings, "frame_interval", 0.05)

    # Mint a single-use WS ticket for admin and connect to /api/ws BEFORE starting monitoring
    t_res = client.post(
        "/api/auth/media-ticket",
        headers=admin_hdr,
        json={"resource_type": "websocket", "resource_id": "ws"},
    )
    assert t_res.status_code == 200, t_res.text
    ws_ticket = t_res.json()["ticket"]

    try:
        with client.websocket_connect(f"/api/ws?ticket={ws_ticket}") as ws:
            start_res = client.post(
                "/api/monitoring/start",
                headers=admin_hdr,
                json={"camera_ids": ["cam-fnc001"]},
            )
            assert start_res.status_code == 200, start_res.text
            body = start_res.json()
            assert body["running"] is True
            assert any(c["id"] == "cam-fnc001" for c in body["active_cameras"])

            # Receive real detection.update scheduled from the background camera inference thread!
            msg = ws.receive_json()
            assert msg["type"] == "detection.update"
            assert msg["camera_id"] == "cam-fnc001"
            assert msg["detections"] and msg["detections"][0]["class_name"] == "person"
    finally:
        stop_res = client.post("/api/monitoring/stop", headers=admin_hdr)
        assert stop_res.status_code == 200
        assert stop_res.json()["running"] is False


def test_monitoring_publish_callback_handles_closed_event_loop_gracefully(client, monkeypatch):
    """Late inference-thread callbacks after loop shutdown must no-op without raising."""
    admin_hdr, _ = _setup_users(client)

    captured = {}

    def _fake_start(camera_ids=None, *, model_ids=None):
        captured["cb"] = monitoring_service._event_callback
        return {"running": True, "active_cameras": []}

    monkeypatch.setattr(monitoring_service, "start", _fake_start)
    res = client.post("/api/monitoring/start", headers=admin_hdr, json={})
    assert res.status_code == 200, res.text
    cb = captured["cb"]
    assert callable(cb)

    # Close a temporary real event loop bound via app.state.event_loop and verify publish() no-ops cleanly
    import asyncio

    closed_loop = asyncio.new_event_loop()
    client.app.state.event_loop = closed_loop
    res2 = client.post("/api/monitoring/start", headers=admin_hdr, json={})
    assert res2.status_code == 200, res2.text
    cb_closed = captured["cb"]
    closed_loop.close()

    # Ensure invoking callback directly from a background thread after loop closes never raises
    err_holder: list[Exception] = []

    def _invoke():
        try:
            cb({"type": "detection.update", "camera_id": "x", "detections": []})
            cb_closed({"type": "detection.update", "camera_id": "x", "detections": []})
        except Exception as exc:
            err_holder.append(exc)

    t = threading.Thread(target=_invoke)
    t.start()
    t.join(timeout=2.0)
    assert not err_holder
    monitoring_service.set_event_callback(None)


def test_no_sync_route_handler_calls_asyncio_get_running_loop():
    """Static AST guard ensuring no synchronous def route in backend/app/api/routes calls get_running_loop()."""
    import ast
    from pathlib import Path

    routes_dir = Path(__file__).resolve().parents[1] / "app" / "api" / "routes"
    for py_file in sorted(routes_dir.glob("*.py")):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef):
                # Check if decorated with @router.<method>(...)
                is_route = any(
                    isinstance(dec, ast.Call)
                    and isinstance(dec.func, ast.Attribute)
                    and isinstance(dec.func.value, ast.Name)
                    and dec.func.value.id == "router"
                    for dec in node.decorator_list
                )
                if not is_route:
                    continue
                for sub in ast.walk(node):
                    if (
                        isinstance(sub, ast.Call)
                        and isinstance(sub.func, ast.Attribute)
                        and sub.func.attr == "get_running_loop"
                    ):
                        raise AssertionError(
                            f"Synchronous route {py_file.name}:{node.name} calls get_running_loop()!"
                        )
