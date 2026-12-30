"""Automated backend tests for Live Streaming feature parity.

Covers:
1. `GET /api/monitoring/context/{camera_id}` rolling live detection warm-start endpoint.
2. Strict `viewer` RBAC plate masking (`T *** DEF`) on live context frames.
3. Dual MJPEG preview support (`raw=true` untouched frame vs `raw=false` annotated frame)
   with zero raw encoding overhead when `raw_stream_subscribers == 0`.
4. Auth / 404 guards on `GET /api/monitoring/stream/{camera_id}?raw=true`.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
from threading import Thread
import time
from types import SimpleNamespace

import numpy as np

from app.services.monitoring.manager import CameraPipeline, monitoring_service

PW = "StrongLiveStreamPass123!"


def _register_admin(client) -> dict[str, str]:
    res = client.post(
        "/api/auth/register",
        json={"name": "Live Admin", "email": "live.admin@example.com", "password": PW},
    )
    assert res.status_code == 201, res.text
    return {"Authorization": f"Bearer {res.json()['access_token']}"}


def _create_viewer(client, admin_headers: dict[str, str]) -> dict[str, str]:
    res = client.post(
        "/api/security/users",
        headers=admin_headers,
        json={"name": "Live Viewer", "email": "live.viewer@example.com", "password": PW, "role": "viewer"},
    )
    assert res.status_code == 201, res.text
    login = client.post("/api/auth/login", json={"email": "live.viewer@example.com", "password": PW})
    assert login.status_code == 200, login.text
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


def test_live_camera_context_endpoint_and_viewer_plate_masking(client):
    admin_headers = _register_admin(client)
    viewer_headers = _create_viewer(client, admin_headers)

    cam_id = "cam-live-ctx-1"
    pipeline = CameraPipeline(
        camera_id=cam_id,
        camera_name="North Gate Live",
        source=SimpleNamespace(),  # type: ignore[arg-type]
        worker=SimpleNamespace(),  # type: ignore[arg-type]
    )

    with monitoring_service._lock:
        monitoring_service._pipelines[cam_id] = pipeline

    try:
        # Publish a real detection update into the pipeline ring buffer
        monitoring_service._publish_detection_update(
            pipeline,
            [
                {
                    "class_name": "car",
                    "confidence": 0.94,
                    "vehicle_color": "white",
                    "plate_text": "T 456 DEF",
                    "plate_confidence": 0.96,
                    "bbox": {"x1": 0.2, "y1": 0.4, "x2": 0.6, "y2": 0.8},
                },
                {
                    "class_name": "smoke",
                    "confidence": 0.85,
                    "source_model": "fire_smoke",
                    "bbox": {"x1": 0.7, "y1": 0.2, "x2": 0.9, "y2": 0.5},
                },
            ],
            576,
            1024,
            datetime.now(timezone.utc),
        )

        # Admin sees full plate & active pipeline context
        r_admin = client.get(f"/api/monitoring/context/{cam_id}", headers=admin_headers)
        assert r_admin.status_code == 200, r_admin.text
        a_body = r_admin.json()
        assert a_body["active"] is True
        assert a_body["plate_masked"] is False
        assert a_body["camera_name"] == "North Gate Live"
        assert len(a_body["frames"]) == 1
        assert a_body["frames"][0]["detections"][0]["plate_text"] == "T 456 DEF"

        # Viewer sees masked plate only
        r_viewer = client.get(f"/api/monitoring/context/{cam_id}", headers=viewer_headers)
        assert r_viewer.status_code == 200, r_viewer.text
        v_body = r_viewer.json()
        assert v_body["plate_masked"] is True
        dumped = json.dumps(v_body)
        assert "T 456 DEF" not in dumped
        assert "T *** DEF" in dumped
    finally:
        pipeline.stop.set()
        with monitoring_service._lock:
            monitoring_service._pipelines.pop(cam_id, None)


def test_raw_and_annotated_mjpeg_stream_separation_and_zero_idle_encoding(client):
    admin_headers = _register_admin(client)
    token = admin_headers["Authorization"].split(" ", 1)[1]

    # Unauthenticated raw stream -> 401
    client.cookies.clear()
    assert client.get("/api/monitoring/stream/missing?raw=true").status_code == 401
    # Unknown active pipeline -> 404
    assert client.get(
        "/api/monitoring/stream/missing?raw=true",
        headers={"Authorization": f"Bearer {token}"},
    ).status_code == 404

    cam_id = "cam-raw-dual-1"
    pipeline = CameraPipeline(
        camera_id=cam_id,
        camera_name="Dual Stream Cam",
        source=SimpleNamespace(),  # type: ignore[arg-type]
        worker=SimpleNamespace(),  # type: ignore[arg-type]
    )
    with monitoring_service._lock:
        monitoring_service._pipelines[cam_id] = pipeline

    try:
        raw_img = np.full((64, 96, 3), 40, dtype=np.uint8)
        ann_img = np.full((64, 96, 3), 210, dtype=np.uint8)

        # With 0 raw subscribers, _publish_raw_preview must do nothing (zero CPU encoding)
        monitoring_service._publish_raw_preview(pipeline, raw_img)
        assert pipeline.latest_raw_jpeg is None
        assert pipeline.raw_frame_sequence == 0

        # Subscribe to raw MJPEG generator and publish one raw frame
        gen = monitoring_service.mjpeg_stream(cam_id, raw=True)
        received: list[bytes] = []

        def _consume():
            for chunk in gen:
                received.append(chunk)
                break

        t = Thread(target=_consume, daemon=True)
        t.start()
        for _ in range(30):
            if pipeline.raw_stream_subscribers > 0:
                break
            time.sleep(0.02)

        assert pipeline.raw_stream_subscribers == 1
        monitoring_service._publish_raw_preview(pipeline, raw_img)
        t.join(timeout=2.0)
        gen.close()

        assert len(received) == 1
        assert b"Content-Type: image/jpeg" in received[0]
        assert pipeline.latest_raw_jpeg is not None
        # Annotated buffer stayed untouched while only raw subscriber was active
        monitoring_service._publish_preview(pipeline, ann_img)
        assert pipeline.latest_jpeg is None
    finally:
        pipeline.stop.set()
        with pipeline.stream_condition:
            pipeline.stream_condition.notify_all()
        with monitoring_service._lock:
            monitoring_service._pipelines.pop(cam_id, None)
