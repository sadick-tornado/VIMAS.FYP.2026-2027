"""Automated backend tests for Contextual Video Information Overlay (`GET /api/analysis/{job_id}/contextual-feed`).

Covers:
1. Reading persisted JSON analysis files (`analysed_frames`) and transforming raw technical
   timestamps, bounding boxes, classes, confidences, and plate reads into human-readable narration.
2. Reading persisted JSONL (line-delimited JSON) analysis artifacts cleanly.
3. Portrait vs landscape orientation classification and chronological time synchronization.
4. Strict private job ownership isolation (other users receive 404).
5. Strict `viewer` RBAC plate masking (`T *** ABC`) across both narrative items and scene snapshots.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
from uuid import uuid4

from app.database.models import VideoAnalysisJob

PW = "StrongOverlayPass123!"


def _register_admin(client) -> tuple[dict[str, str], str]:
    res = client.post(
        "/api/auth/register",
        json={"name": "Overlay Admin", "email": "overlay.admin@example.com", "password": PW},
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
        json={"name": f"{role.title()} Overlay", "email": email, "password": PW, "role": role},
    )
    assert res.status_code == 201, res.text
    login = client.post("/api/auth/login", json={"email": email, "password": PW})
    assert login.status_code == 200, login.text
    body = login.json()
    return {"Authorization": f"Bearer {body['access_token']}"}, body["user"]["id"]


def _seed_job_with_artifact(
    db,
    *,
    user_id: str,
    filename: str,
    artifact_path: Path | None,
    width: int,
    height: int,
    proposed_events: dict | None = None,
) -> VideoAnalysisJob:
    job_id = str(uuid4())
    job = VideoAnalysisJob(
        id=job_id,
        user_id=user_id,
        source_filename=filename,
        video_path=f"/tmp/{job_id}.mp4",
        original_video_path=f"/tmp/{job_id}.mp4",
        model_name="YOLO26 nano + Fire/Smoke YOLO26n ONNX",
        model_role="general+fire_smoke",
        model_format="pt+onnx",
        model_path="models/weights/yolo26n.pt",
        confidence=0.35,
        sampling_fps=2.0,
        inference_config={},
        state="COMPLETED",
        progress=100.0,
        video_duration_s=12.0,
        resolution_width=width,
        resolution_height=height,
        results_json_path=str(artifact_path) if artifact_path else None,
        detection_summary={"total_detections": 4, "class_counts": {"car": 2, "smoke": 1, "person": 1}},
        proposed_events=proposed_events or {},
        human_review={"review_status": "HUMAN_VERIFIED", "video_classification": "smoke_only", "notes": "Confirmed white sedan and smoke."},
        results=[],
        created_at=datetime.now(timezone.utc),
        finished_at=datetime.now(timezone.utc),
    )
    db.add(job)
    db.commit()
    return job


def test_contextual_feed_from_json_and_jsonl_artifacts_and_ownership(client, tmp_path: Path):
    admin_headers, admin_id = _register_admin(client)
    op_headers, _ = _create_user(client, admin_headers, "operator", "overlay.op@example.com")

    # 1. Portrait JSON analysis artifact with cars, plate read, person, smoke, and scene clearing
    json_path = tmp_path / "portrait_results.json"
    json_payload = {
        "video_metadata": {"width": 576, "height": 1024, "duration_seconds": 12.0, "fps": 30.0},
        "analysed_frames": [
            {
                "frame": 0,
                "source_frame_index": 0,
                "timestamp_seconds": 0.0,
                "source_timestamp": 0.0,
                "detections": [],
            },
            {
                "frame": 45,
                "source_frame_index": 45,
                "timestamp_seconds": 1.5,
                "source_timestamp": 1.5,
                "detections": [
                    {
                        "class_name": "car",
                        "confidence": 0.92,
                        "tracking_id": 1,
                        "vehicle_color": "white",
                        "vehicle_type": "car",
                        "plate_text": "T 123 ABC",
                        "plate_confidence": 0.96,
                        "bbox": {"x1": 0.10, "y1": 0.45, "x2": 0.40, "y2": 0.72},
                    }
                ],
            },
            {
                "frame": 150,
                "source_frame_index": 150,
                "timestamp_seconds": 5.0,
                "source_timestamp": 5.0,
                "detections": [
                    {
                        "class_name": "smoke",
                        "confidence": 0.88,
                        "tracking_id": 2,
                        "bbox": {"x1": 0.65, "y1": 0.20, "x2": 0.92, "y2": 0.55},
                    },
                    {
                        "class_name": "person",
                        "confidence": 0.81,
                        "tracking_id": 3,
                        "bbox": {"x1": 0.42, "y1": 0.55, "x2": 0.58, "y2": 0.88},
                    },
                ],
            },
            {
                "frame": 270,
                "source_frame_index": 270,
                "timestamp_seconds": 9.0,
                "source_timestamp": 9.0,
                "detections": [],
            },
        ],
    }
    json_path.write_text(json.dumps(json_payload), encoding="utf-8")

    # 2. Landscape JSONL artifact
    jsonl_path = tmp_path / "landscape_results.jsonl"
    jsonl_lines = [
        json.dumps({"video_metadata": {"width": 1280, "height": 720, "duration_seconds": 8.0}}),
        json.dumps(
            {
                "frame": 30,
                "timestamp_seconds": 1.0,
                "detections": [
                    {
                        "class_name": "person",
                        "confidence": 0.90,
                        "tracking_id": 11,
                        "bbox": {"x1": 0.40, "y1": 0.40, "x2": 0.60, "y2": 0.80},
                    }
                ],
            }
        ),
    ]
    jsonl_path.write_text("\n".join(jsonl_lines), encoding="utf-8")

    with client.app.state.security_log_session_factory() as db:
        portrait_job = _seed_job_with_artifact(
            db,
            user_id=admin_id,
            filename="dar_gate_portrait.mp4",
            artifact_path=json_path,
            width=576,
            height=1024,
            proposed_events={
                "smoke_events": [
                    {"event_id": "sm1", "class_name": "smoke", "start_seconds": 5.0, "end_seconds": 8.5, "max_confidence": 0.88}
                ]
            },
        )
        landscape_job = _seed_job_with_artifact(
            db,
            user_id=admin_id,
            filename="warehouse_landscape.mp4",
            artifact_path=jsonl_path,
            width=1280,
            height=720,
        )

    # Fetch portrait JSON feed as Admin
    r_p = client.get(f"/api/analysis/{portrait_job.id}/contextual-feed", headers=admin_headers)
    assert r_p.status_code == 200, r_p.text
    body = r_p.json()
    assert body["source_artifact"] == "json_file"
    assert body["orientation"] == "portrait"
    assert body["plate_masked"] is False
    assert len(body["snapshots"]) == 4

    # Verify chronological ordering and human-readable narration
    timestamps = [it["timestamp_s"] for it in body["items"]]
    assert timestamps == sorted(timestamps)
    assert any("T 123 ABC" in it["headline"] for it in body["items"])
    assert any(it["category"] == "hazard" and "smoke" in it["headline"].lower() for it in body["items"])
    assert any("scene cleared" in it["headline"].lower() for it in body["items"])
    # Left & right channels both populated for portrait side rails
    assert any(it["channel"] == "left" for it in body["items"])
    assert any(it["channel"] == "right" for it in body["items"])

    # Fetch landscape JSONL feed
    r_l = client.get(f"/api/analysis/{landscape_job.id}/contextual-feed", headers=admin_headers)
    assert r_l.status_code == 200, r_l.text
    l_body = r_l.json()
    assert l_body["source_artifact"] == "jsonl_file"
    assert l_body["orientation"] == "landscape"
    assert any("person" in it["headline"].lower() for it in l_body["items"])

    # Ownership isolation: Operator cannot read Admin's contextual feed
    r_other = client.get(f"/api/analysis/{portrait_job.id}/contextual-feed", headers=op_headers)
    assert r_other.status_code == 404


def test_contextual_feed_masks_license_plates_for_viewer_role(client, tmp_path: Path):
    admin_headers, _ = _register_admin(client)
    viewer_headers, viewer_id = _create_user(client, admin_headers, "viewer", "overlay.viewer@example.com")

    json_path = tmp_path / "viewer_plate.json"
    json_path.write_text(
        json.dumps(
            {
                "video_metadata": {"width": 576, "height": 1024},
                "analysed_frames": [
                    {
                        "frame": 30,
                        "timestamp_seconds": 1.0,
                        "detections": [
                            {
                                "class_name": "car",
                                "confidence": 0.94,
                                "vehicle_color": "black",
                                "plate_text": "T 888 ZZZ",
                                "plate_confidence": 0.95,
                                "bbox": {"x1": 0.25, "y1": 0.35, "x2": 0.75, "y2": 0.75},
                            }
                        ],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    with client.app.state.security_log_session_factory() as db:
        v_job = _seed_job_with_artifact(
            db,
            user_id=viewer_id,
            filename="viewer_clip.mp4",
            artifact_path=json_path,
            width=576,
            height=1024,
        )

    res = client.get(f"/api/analysis/{v_job.id}/contextual-feed", headers=viewer_headers)
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["plate_masked"] is True
    raw_dump = json.dumps(body)
    assert "T 888 ZZZ" not in raw_dump
    assert "T *** ZZZ" in raw_dump
