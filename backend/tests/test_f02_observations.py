"""F02 — Comprehensive automated tests for Unified Detection, Track, Event,
Evidence, Review, Timestamp/PTS, Migration, Security, and Export foundation.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

from alembic import command
from alembic.config import Config
import numpy as np
import pytest
from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.orm import sessionmaker

from app.core.config import settings
from app.database.models import (
    AuditLog,
    Camera,
    Detection,
    Event,
    EvidenceAsset,
    MediaSource,
    ModelConfig,
    ModelSnapshot,
    ObjectTrack,
    ReviewRecord,
    TrackObservation,
    VideoAnalysisJob,
)
from app.database.session import get_db
from app.services.observations.exporter import (
    F02_EXPORT_SCHEMA_ID,
    F02_EXPORT_SCHEMA_VERSION,
    validate_f02_export_package,
)
from app.services.observations.service import (
    EvidenceType,
    SourceType,
    ingest_completed_video_analysis_job,
    ingest_live_monitoring_trigger_observations,
    register_evidence_asset,
    resolve_or_create_media_source,
    resolve_or_create_model_snapshot,
)
from app.services.observations.timestamps import (
    TimestampQuality,
    align_original_and_derivative_timelines,
    is_timestamp_uncertain,
    parse_ffprobe_pts_payload,
    parse_time_base,
    pts_to_seconds,
)


BACKEND_DIR = Path(__file__).resolve().parents[1]


def _register_admin(client, email: str = "f02-admin@example.com") -> tuple[str, dict[str, str]]:
    res = client.post(
        "/api/auth/register",
        json={"name": "F02 Admin", "email": email, "password": "correct-horse-battery"},
    )
    assert res.status_code == 201, res.text
    token = res.json()["access_token"]
    return token, {"Authorization": f"Bearer {token}"}


def _create_user(
    client,
    admin_headers: dict[str, str],
    *,
    email: str,
    role: str,
) -> tuple[str, dict[str, str], str]:
    created = client.post(
        "/api/security/users",
        headers=admin_headers,
        json={
            "name": f"User {role}",
            "email": email,
            "password": "correct-horse-battery",
            "role": role,
        },
    )
    assert created.status_code == 201, created.text
    uid = str(created.json()["id"])
    login = client.post(
        "/api/auth/login",
        json={"email": email, "password": "correct-horse-battery"},
    )
    assert login.status_code == 200
    tok = login.json()["access_token"]
    return tok, {"Authorization": f"Bearer {tok}"}, uid


def _create_site_hierarchy(client, headers: dict[str, str], code_prefix: str = "HQ") -> dict[str, str]:
    site = client.post(
        "/api/sites",
        headers=headers,
        json={
            "name": f"{code_prefix} Campus",
            "code": f"{code_prefix}-SITE",
            "site_type": "WAREHOUSE",
            "timezone": "Africa/Nairobi",
        },
    )
    assert site.status_code == 201, site.text
    site_id = site.json()["id"]

    area = client.post(
        "/api/site-areas",
        headers=headers,
        json={"site_id": site_id, "name": f"{code_prefix} Bay A", "area_type": "WAREHOUSE_SECTION"},
    )
    assert area.status_code == 201, area.text
    area_id = area.json()["id"]

    zone = client.post(
        "/api/site-zones",
        headers=headers,
        json={
            "site_id": site_id,
            "area_id": area_id,
            "name": f"{code_prefix} Loading Zone",
            "code": f"{code_prefix}-Z1",
            "zone_type": "WAREHOUSE_FLOOR",
            "operator_priority": "HIGH",
        },
    )
    assert zone.status_code == 201, zone.text
    zone_id = zone.json()["id"]

    cam_inv = client.post(
        "/api/camera-inventory",
        headers=headers,
        json={
            "site_id": site_id,
            "area_id": area_id,
            "zone_id": zone_id,
            "code": f"{code_prefix}-CAM01",
            "name": f"{code_prefix} North Dock Cam",
            "purpose": "WAREHOUSE",
            "camera_type": "FIXED",
        },
    )
    assert cam_inv.status_code == 201, cam_inv.text
    return {
        "site_id": site_id,
        "area_id": area_id,
        "zone_id": zone_id,
        "camera_inventory_id": cam_inv.json()["id"],
    }


def _db_session(client):
    gen = client.app.dependency_overrides[get_db]()
    db = next(gen)
    return db, gen


# ---------------------------------------------------------------------------
# 1. Phase C — PTS / Time-Base / Non-Zero Start / Irregular / Derivative Tests
# ---------------------------------------------------------------------------


def test_pts_time_base_nonzero_start_irregular_and_derivative_alignment():
    assert parse_time_base("1/90000") == (1, 90000)
    assert parse_time_base("1001/30000") == (1001, 30000)
    assert parse_time_base("0/0") is None
    assert parse_time_base("1/0") is None
    assert parse_time_base("N/A") is None

    # Exact rational conversion without float drift
    assert pts_to_seconds(90000, 1, 90000) == 1.0
    assert pts_to_seconds(135000, 1, 90000, start_pts=45000) == 1.0
    assert pts_to_seconds(None, 1, 90000) is None

    # Irregular VFR / Indeo5-style stream: container declares nb_frames=748, actual decoded packets=4,
    # plus non-zero stream start_pts=1000 in 1/1000 time_base
    indeo_payload = {
        "streams": [
            {
                "time_base": "1/1000",
                "start_pts": "1000",
                "start_time": "1.000000",
                "nb_frames": "748",
            }
        ],
        "packets": [
            {"pts": "1000", "pts_time": "1.000"},
            {"pts": "1140", "pts_time": "1.140"},
            {"pts": "1520", "pts_time": "1.520"},
            {"pts": "2890", "pts_time": "2.890"},
        ],
    }
    tl = parse_ffprobe_pts_payload(indeo_payload)
    assert tl["declared_frame_count"] == 748
    assert tl["packet_count"] == 4
    assert tl["quality"] == TimestampQuality.EXACT_PTS.value
    assert not is_timestamp_uncertain(tl["quality"])
    assert [e["timestamp_s"] for e in tl["entries"]] == [0.0, 0.14, 0.52, 1.89]
    assert [e["pts"] for e in tl["entries"]] == [1000, 1140, 1520, 2890]

    # Missing PTS payload -> marked UNKNOWN & uncertain (never fabricates 30 FPS)
    missing_tl = parse_ffprobe_pts_payload({"streams": [{"time_base": "1/30"}], "packets": [{}]})
    assert missing_tl["quality"] == TimestampQuality.UNKNOWN.value
    assert is_timestamp_uncertain(missing_tl["quality"])
    assert missing_tl["entries"] == []

    # Original vs normalized derivative: matching count & drift <= tolerance -> verified 1:1
    proc_same = parse_ffprobe_pts_payload(
        {
            "streams": [{"time_base": "1/1000", "start_pts": "0"}],
            "packets": [
                {"pts": "0"},
                {"pts": "141"},
                {"pts": "520"},
                {"pts": "1890"},
            ],
        }
    )
    aligned_1to1 = align_original_and_derivative_timelines(tl, proc_same, is_derivative=True)
    assert aligned_1to1["mapping_mode"] == "verified_1to1_original_pts"
    assert aligned_1to1["entries"][1]["pts"] == 1140

    # Original vs derivative with different frame count -> timestamp_nearest_alignment (never blind index equality)
    proc_diff = parse_ffprobe_pts_payload(
        {
            "streams": [{"time_base": "1/1000", "start_pts": "0"}],
            "packets": [
                {"pts": "0"},
                {"pts": "520"},
                {"pts": "1890"},
            ],
        }
    )
    aligned_nearest = align_original_and_derivative_timelines(tl, proc_diff, is_derivative=True)
    assert aligned_nearest["mapping_mode"] == "timestamp_nearest_alignment"
    assert aligned_nearest["entries"][1]["original_frame_index"] == 2


# ---------------------------------------------------------------------------
# 2. Detection Validation, Class Maps, Cross-Site Rejection & Idempotency
# ---------------------------------------------------------------------------


def test_detection_validation_class_maps_cross_site_rejection_and_idempotency(
    client, monkeypatch, tmp_path
):
    _, headers = _register_admin(client)
    monkeypatch.setattr(settings, "storage_dir", tmp_path)
    vid = tmp_path / "uploads" / "clip.mp4"
    vid.parent.mkdir(parents=True, exist_ok=True)
    vid.write_bytes(b"mp4-stub")

    site_a = _create_site_hierarchy(client, headers, "SITEA")
    site_b = _create_site_hierarchy(client, headers, "SITEB")

    # Cross-site mismatch (Site A + Zone from Site B) must be rejected with 400
    bad_src = client.post(
        "/api/observations/sources",
        headers=headers,
        json={
            "source_type": "UPLOADED_VIDEO",
            "display_name": "clip.mp4",
            "storage_domain": "storage",
            "original_key": "uploads/clip.mp4",
            "site_id": site_a["site_id"],
            "site_zone_id": site_b["zone_id"],
        },
    )
    assert bad_src.status_code == 400

    # Standalone uploaded source without camera/site is valid
    standalone = client.post(
        "/api/observations/sources",
        headers=headers,
        json={
            "source_type": "UPLOADED_VIDEO",
            "display_name": "clip.mp4",
            "storage_domain": "storage",
            "original_key": "uploads/clip.mp4",
            "width": 1280,
            "height": 720,
        },
    )
    assert standalone.status_code == 201, standalone.text
    src_id = standalone.json()["id"]
    assert standalone.json()["site_id"] is None
    assert standalone.json()["original_uri"] == "vimas://storage/uploads/clip.mp4"
    assert str(tmp_path) not in standalone.text

    # Fire/Smoke class_map={0: fire, 1: smoke} rejects class_id=0 labelled 'person'
    bad_class = client.post(
        "/api/observations/detections/batch",
        headers=headers,
        json={
            "source_id": src_id,
            "model_snapshot": {
                "model_name": "Fire/Smoke YOLO26n ONNX",
                "model_role": "fire_smoke",
                "model_format": "onnx",
                "confidence_threshold": 0.25,
                "iou_threshold": 0.6,
                "class_map": {"0": "fire", "1": "smoke"},
            },
            "detections": [
                {
                    "class_id": 0,
                    "class_name": "person",
                    "confidence": 0.85,
                    "bbox": {"x1": 0.1, "y1": 0.1, "x2": 0.4, "y2": 0.4},
                    "source_frame_index": 0,
                }
            ],
        },
    )
    assert bad_class.status_code == 400
    assert "conflicts with model class_map" in bad_class.json()["detail"]

    # Out-of-bounds bbox (x1 > x2) and invalid confidence (> 1.0) rejected
    bad_bbox = client.post(
        "/api/observations/detections/batch",
        headers=headers,
        json={
            "source_id": src_id,
            "model_snapshot": {
                "model_name": "Fire/Smoke YOLO26n ONNX",
                "model_role": "fire_smoke",
                "model_format": "onnx",
                "class_map": {"0": "fire", "1": "smoke"},
            },
            "detections": [
                {
                    "class_id": 0,
                    "class_name": "fire",
                    "confidence": 0.75,
                    "bbox": {"x1": 0.8, "y1": 0.2, "x2": 0.3, "y2": 0.6},
                    "source_frame_index": 0,
                }
            ],
        },
    )
    assert bad_bbox.status_code == 400

    bad_conf = client.post(
        "/api/observations/detections/batch",
        headers=headers,
        json={
            "source_id": src_id,
            "model_snapshot": {
                "model_name": "General YOLO26n",
                "model_role": "general",
                "model_format": "pt",
                "class_map": {"0": "person", "2": "car"},
            },
            "detections": [
                {
                    "class_id": 0,
                    "class_name": "person",
                    "confidence": 1.25,
                    "bbox": {"x1": 0.1, "y1": 0.2, "x2": 0.5, "y2": 0.9},
                    "source_frame_index": 0,
                }
            ],
        },
    )
    assert bad_conf.status_code == 400

    # Valid batch with 1 tracked detection ('T1') and 1 untracked detection -> idempotent on retry!
    batch_payload = {
        "source_id": src_id,
        "track_scope": f"manual_test:{src_id}",
        "model_snapshot": {
            "model_name": "Fire/Smoke YOLO26n ONNX",
            "model_role": "fire_smoke",
            "model_format": "onnx",
            "confidence_threshold": 0.25,
            "iou_threshold": 0.6,
            "model_sha256": "b9c6421f5666ce9f1664dc1d304f47d3be859552df87332226b99baa9deeffa9",
            "class_map": {"0": "fire", "1": "smoke"},
        },
        "detections": [
            {
                "class_id": 0,
                "confidence": 0.91,
                "bbox": {"x1": 0.1, "y1": 0.2, "x2": 0.35, "y2": 0.55},
                "source_frame_index": 10,
                "source_pts": 500,
                "time_base_num": 1,
                "time_base_den": 1000,
                "source_timestamp_s": 0.5,
                "timestamp_quality": "EXACT_PTS",
                "tracking_id": "T1",
            },
            {
                "class_id": 1,
                "confidence": 0.68,
                "bbox": {"x1": 0.4, "y1": 0.1, "x2": 0.85, "y2": 0.6},
                "source_frame_index": 10,
                "source_pts": 500,
                "time_base_num": 1,
                "time_base_den": 1000,
                "source_timestamp_s": 0.5,
                "timestamp_quality": "EXACT_PTS",
            },
        ],
    }
    first = client.post("/api/observations/detections/batch", headers=headers, json=batch_payload)
    assert first.status_code == 201, first.text
    assert first.json()["inserted_count"] == 2
    assert first.json()["deduplicated_count"] == 0
    assert first.json()["tracks_count"] == 1  # No fabricated track for the untracked smoke detection!

    second = client.post("/api/observations/detections/batch", headers=headers, json=batch_payload)
    assert second.status_code == 201
    assert second.json()["inserted_count"] == 0
    assert second.json()["deduplicated_count"] == 2


# ---------------------------------------------------------------------------
# 3. End-to-End Video Analysis + Live Monitoring Ingestion, Reviews, RBAC & Export
# ---------------------------------------------------------------------------


def test_end_to_end_video_and_live_ingestion_reviews_rbac_security_and_exports(
    client, monkeypatch, tmp_path
):
    admin_tok, admin_headers = _register_admin(client)
    _, op1_headers, op1_id = _create_user(
        client, admin_headers, email="op1@example.com", role="operator"
    )
    _, op2_headers, _ = _create_user(
        client, admin_headers, email="op2@example.com", role="operator"
    )
    _, viewer_headers, _ = _create_user(
        client, admin_headers, email="viewer-f02@example.com", role="viewer"
    )

    storage_dir = tmp_path / "storage"
    dataset_dir = tmp_path / "dataset"
    (storage_dir / "uploads" / "sources").mkdir(parents=True, exist_ok=True)
    (storage_dir / "uploads" / "analysis_output").mkdir(parents=True, exist_ok=True)
    (storage_dir / "snapshots").mkdir(parents=True, exist_ok=True)
    (dataset_dir / "raw" / "clip").mkdir(parents=True, exist_ok=True)
    (dataset_dir / "normalized" / "mjpeg_rawvideo").mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(settings, "storage_dir", storage_dir)
    monkeypatch.setattr(settings, "phase5f_dataset_dir", dataset_dir)

    f01 = _create_site_hierarchy(client, admin_headers, "DOCK")

    # Create a runtime camera linked to F01 site/area/zone/camera_inventory
    cam_res = client.post(
        "/api/cameras",
        headers=admin_headers,
        json={
            "name": "Dock Live Cam",
            "source": "0",
            "site_id": f01["site_id"],
            "area_id": f01["area_id"],
            "site_zone_id": f01["zone_id"],
            "camera_inventory_id": f01["camera_inventory_id"],
        },
    )
    assert cam_res.status_code == 201, cam_res.text
    cam_id = cam_res.json()["id"]

    orig_ds_video = dataset_dir / "raw" / "clip" / "testpos02.818.avi"
    norm_ds_video = dataset_dir / "normalized" / "mjpeg_rawvideo" / "testpos02.818_mjpeg.avi"
    out_ann_video = storage_dir / "uploads" / "analysis_output" / "job-f02-1_annotated.mp4"
    snap_img = storage_dir / "snapshots" / "live_trigger_01.jpg"
    orig_ds_video.write_bytes(b"RIFF-raw-original-video")
    norm_ds_video.write_bytes(b"RIFF-mjpeg-normalized-derivative")
    out_ann_video.write_bytes(b"mp4-annotated-output")
    snap_img.write_bytes(b"\xff\xd8\xff\xe0live-jpeg")

    db, db_gen = _db_session(client)
    try:
        m_gen = ModelConfig(
            name="YOLO26 nano",
            weights_path=str(tmp_path / "yolo26n.pt"),
            model_format="pt",
            role="general",
            confidence=0.35,
            iou=0.45,
            image_size=640,
            sha256="a" * 64,
            class_names=["person", "bicycle", "car"],
            metadata_json={"class_map": {"0": "person", "1": "bicycle", "2": "car"}},
            is_active=True,
        )
        m_fs = ModelConfig(
            name="Fire/Smoke YOLO26n ONNX",
            weights_path=str(tmp_path / "fire_smoke.onnx"),
            model_format="onnx",
            role="fire_smoke",
            confidence=0.25,
            iou=0.60,
            image_size=640,
            sha256="b9c6421f5666ce9f1664dc1d304f47d3be859552df87332226b99baa9deeffa9",
            class_names=["fire", "smoke"],
            metadata_json={"class_map": {"0": "fire", "1": "smoke"}},
            is_active=True,
        )
        db.add_all([m_gen, m_fs])
        db.flush()

        # A. Simulate completed VideoAnalysisJob (owned by Operator 1) with normalized MJPEG derivative
        job = VideoAnalysisJob(
            id="job-f02-1",
            user_id=op1_id,
            source_type="dataset_import",
            dataset_clip_id="firesense__pos__testpos02.818",
            dataset_source_name="firesense_fire",
            source_recording_id="rec_818",
            source_group_id="grp_818",
            source_filename="testpos02.818.avi",
            video_path=str(orig_ds_video),
            original_video_path=str(orig_ds_video),
            effective_processing_path=str(norm_ds_video),
            original_sha256=hashlib.sha256(orig_ds_video.read_bytes()).hexdigest(),
            model_id=m_fs.id,
            model_name="YOLO26 nano + Fire/Smoke YOLO26n ONNX",
            model_role="general+fire_smoke",
            model_format="pt+onnx",
            model_sha256=m_fs.sha256,
            model_path=m_fs.weights_path,
            confidence=0.25,
            sampling_fps=2.0,
            inference_config={
                "multi_model": True,
                "model_ids": [m_gen.id, m_fs.id],
                "selected_models": [
                    {
                        "model_id": m_gen.id,
                        "model_name": m_gen.name,
                        "model_role": "general",
                        "model_format": "pt",
                        "weights_path": m_gen.weights_path,
                        "model_sha256": m_gen.sha256,
                        "confidence": 0.35,
                        "iou": 0.45,
                        "image_size": 640,
                    },
                    {
                        "model_id": m_fs.id,
                        "model_name": m_fs.name,
                        "model_role": "fire_smoke",
                        "model_format": "onnx",
                        "weights_path": m_fs.weights_path,
                        "model_sha256": m_fs.sha256,
                        "confidence": 0.25,
                        "iou": 0.60,
                        "image_size": 640,
                    },
                ],
            },
            state="COMPLETED",
            progress=100.0,
            processed_frames=20,
            total_frames=20,
            analyzed_frames_count=2,
            skipped_frames_count=18,
            video_duration_s=1.0,
            source_fps=20.0,
            resolution_width=640,
            resolution_height=480,
            video_codec="mjpeg",
            output_video_path=str(out_ann_video),
            site_id=f01["site_id"],
            area_id=f01["area_id"],
            site_zone_id=f01["zone_id"],
            camera_inventory_id=f01["camera_inventory_id"],
            results=[
                {
                    "frame": 0,
                    "source_frame_index": 0,
                    "timestamp_seconds": 0.0,
                    "source_timestamp": 0.0,
                    "inference_status": "analysed",
                    "processing_timestamp": "2026-12-13T12:00:00+00:00",
                    "detections": [
                        {
                            "class_id": 0,
                            "class_name": "fire",
                            "confidence": 0.88,
                            "source_model": "fire_smoke",
                            "model_id": m_fs.id,
                            "tracking_id": "T1",
                            "bbox": {"x1": 0.2, "y1": 0.2, "x2": 0.5, "y2": 0.6},
                        },
                        {
                            "class_id": 0,
                            "class_name": "person",
                            "confidence": 0.92,
                            "source_model": "general",
                            "model_id": m_gen.id,
                            "tracking_id": "T2",
                            "bbox": {"x1": 0.6, "y1": 0.3, "x2": 0.8, "y2": 0.9},
                        },
                    ],
                },
                {
                    "frame": 10,
                    "source_frame_index": 10,
                    "timestamp_seconds": 0.5,
                    "source_timestamp": 0.5,
                    "inference_status": "analysed",
                    "processing_timestamp": "2026-12-13T12:00:01+00:00",
                    "detections": [
                        {
                            "class_id": 0,
                            "class_name": "fire",
                            "confidence": 0.93,
                            "source_model": "fire_smoke",
                            "model_id": m_fs.id,
                            "tracking_id": "T1",
                            "bbox": {"x1": 0.22, "y1": 0.21, "x2": 0.52, "y2": 0.62},
                        }
                    ],
                },
            ],
            proposed_events={
                "status": "MODEL_PROPOSED",
                "proposed_video_classification": "fire_only",
                "fire_events": [
                    {
                        "event_id": "job-f02-__fire__001",
                        "class_name": "fire",
                        "start_seconds": 0.0,
                        "end_seconds": 0.5,
                        "start_frame": 0,
                        "end_frame": 10,
                        "detection_count": 2,
                        "max_confidence": 0.93,
                        "persistence_ratio": 1.0,
                        "status": "MODEL_PROPOSED",
                    }
                ],
                "smoke_events": [],
                "general_events": [],
            },
        )
        db.add(job)
        db.flush()

        pts_override = {
            "time_base_num": 1,
            "time_base_den": 1000,
            "start_pts": 0,
            "start_time_s": 0.0,
            "declared_frame_count": 20,
            "quality": TimestampQuality.EXACT_PTS.value,
            "mapping_mode": "verified_1to1_original_pts",
            "max_drift_s": 0.0,
            "entries": [
                {
                    "frame_index": i,
                    "pts": i * 50,
                    "time_base_num": 1,
                    "time_base_den": 1000,
                    "timestamp_s": i * 0.05,
                    "quality": TimestampQuality.EXACT_PTS.value,
                }
                for i in range(20)
            ],
        }
        summary = ingest_completed_video_analysis_job(
            db, job, pts_timeline_override=pts_override
        )
        assert summary["detections_count"] == 3
        assert summary["tracks_count"] == 2
        assert summary["events_count"] == 1

        # B. Simulate Live Monitoring trigger persistence on linked Camera
        cam_row = db.get(Camera, cam_id)
        live_trigger = SimpleNamespace(
            rule_id=None,
            rule_name="Warehouse Smoke Alert",
            object_class="smoke",
            confidence=0.84,
            severity="high",
            explanation="Smoke observed in Dock Loading Zone",
            tracking_id="fs1",
        )
        live_events = ingest_live_monitoring_trigger_observations(
            db,
            camera=cam_row,
            session_id="sess-live-001",
            frame_sequence=42,
            frame_width=1280,
            frame_height=720,
            observed_at=datetime(2026, 12, 13, 13, 0, 0, tzinfo=timezone.utc),
            normalized_detections=[
                {
                    "class_id": 1,
                    "class_name": "smoke",
                    "confidence": 0.84,
                    "source_model": "fire_smoke",
                    "tracking_id": "fs1",
                    "bbox": {"x1": 0.15, "y1": 0.15, "x2": 0.65, "y2": 0.70},
                }
            ],
            general_model_cfg={
                "id": m_gen.id,
                "name": m_gen.name,
                "role": "general",
                "weights_path": m_gen.weights_path,
                "confidence": 0.35,
                "iou": 0.45,
                "image_size": 640,
            },
            fire_model_cfg={
                "id": m_fs.id,
                "name": m_fs.name,
                "role": "fire_smoke",
                "weights_path": m_fs.weights_path,
                "confidence": 0.25,
                "iou": 0.60,
                "image_size": 640,
            },
            triggers=[live_trigger],
            snapshot_file=snap_img,
        )
        assert len(live_events) == 1
        live_ev_id = live_events[0].id
        db.commit()
    finally:
        db_gen.close()

    # Query detections by site, zone, class, model_role, confidence with pagination
    fire_q = client.get(
        f"/api/observations/detections?site_id={f01['site_id']}&zone_id={f01['zone_id']}&class_name=fire&min_confidence=0.85",
        headers=op1_headers,
    )
    assert fire_q.status_code == 200, fire_q.text
    assert fire_q.json()["total"] == 2
    det0 = fire_q.json()["items"][0]
    assert det0["source_pts"] == 0
    assert det0["time_base"] == {"num": 1, "den": 1000}
    assert det0["timestamp_quality"] == "EXACT_PTS"
    assert det0["tracker_track_id"] == "T1"
    assert det0["model_snapshot"]["class_map"] == {"0": "fire", "1": "smoke"}

    # General model detection on the exact same frame keeps its own general class_map!
    person_q = client.get(
        "/api/observations/detections?job_id=job-f02-1&class_name=person",
        headers=op1_headers,
    )
    assert person_q.status_code == 200
    assert person_q.json()["total"] == 1
    assert person_q.json()["items"][0]["model_snapshot"]["class_map"]["0"] == "person"

    # Ownership boundary: Operator 2 cannot query Operator 1's private job detections (403)
    forbidden_op2 = client.get(
        "/api/observations/detections?job_id=job-f02-1",
        headers=op2_headers,
    )
    assert forbidden_op2.status_code == 403

    # Track detail has ordered observations (frame 0 -> frame 10)
    track_id = det0["track_id"]
    tr_detail = client.get(f"/api/observations/tracks/{track_id}", headers=op1_headers)
    assert tr_detail.status_code == 200
    assert tr_detail.json()["observation_count"] == 2
    assert [o["source_frame_index"] for o in tr_detail.json()["observations"]] == [0, 10]

    # Candidate Events query: both Video Analysis MODEL_PROPOSED event and Live Monitoring rule event exist
    evs_q = client.get(
        f"/api/observations/events?site_id={f01['site_id']}",
        headers=admin_headers,
    )
    assert evs_q.status_code == 200
    assert evs_q.json()["total"] == 2
    job_ev = next(e for e in evs_q.json()["items"] if e["job_id"] == "job-f02-1")
    live_ev = next(e for e in evs_q.json()["items"] if e["id"] == live_ev_id)
    assert job_ev["provenance_status"] == "MODEL_PROPOSED"
    assert job_ev["effective_review_status"] == "UNREVIEWED"
    assert live_ev["camera_id"] == cam_id
    assert live_ev["site_name"] == "DOCK Campus"

    # Viewer RBAC: can read event details, CANNOT post reviews (403)
    assert client.get(f"/api/events/{live_ev_id}", headers=viewer_headers).status_code == 200
    denied_rev = client.post(
        "/api/observations/reviews",
        headers=viewer_headers,
        json={"target_type": "EVENT", "target_id": live_ev_id, "action": "CONFIRM"},
    )
    assert denied_rev.status_code == 403

    # Append human review on Detection (CORRECT_CLASS) -> original model prediction stays IMMUTABLE!
    det_rev = client.post(
        "/api/observations/reviews",
        headers=op1_headers,
        json={
            "target_type": "DETECTION",
            "target_id": det0["id"],
            "action": "CORRECT_CLASS",
            "new_state": {"corrected_class_name": "smoke"},
            "notes": "Glowing steam/smoke edge rather than open flame on frame 0",
        },
    )
    assert det_rev.status_code == 201, det_rev.text
    det_after = client.get(
        f"/api/observations/detections/{det0['id']}", headers=op1_headers
    ).json()
    assert det_after["class_name"] == "fire"  # Original model prediction unchanged!
    assert det_after["confidence"] == 0.88
    assert len(det_after["reviews"]) == 1
    assert det_after["reviews"][0]["new_state"]["corrected_class_name"] == "smoke"

    # Re-ingesting/retrying the job preserves the reviewed detection (marks superseded, never deletes review!)
    db, db_gen = _db_session(client)
    try:
        j_row = db.get(VideoAnalysisJob, "job-f02-1")
        ingest_completed_video_analysis_job(db, j_row, pts_timeline_override=pts_override)
        db.commit()
        rev_still_exists = db.get(ReviewRecord, det_rev.json()["id"])
        assert rev_still_exists is not None
        assert rev_still_exists.detection_id == det0["id"]
    finally:
        db_gen.close()

    # Append human review on Event (CONFIRM) -> lifecycle becomes confirmed, original_proposal stays untouched!
    ev_rev = client.post(
        f"/api/events/{job_ev['id']}/reviews",
        headers=op1_headers,
        json={
            "action": "CONFIRM",
            "notes": "Confirmed real fire onset at 0.00s in loading bay.",
        },
    )
    assert ev_rev.status_code == 201, ev_rev.text
    ev_detail = ev_rev.json()["event"]
    assert ev_detail["status"] == "confirmed"
    assert ev_detail["provenance_status"] == "HUMAN_VERIFIED"
    assert ev_detail["effective_review_status"] == "CONFIRMED"
    assert ev_detail["original_proposal"]["status"] == "MODEL_PROPOSED"
    assert len(ev_detail["reviews"]) == 1
    assert ev_detail["reviews"][0]["audit_log_id"] is not None

    # Invalid lifecycle transition: archived -> acknowledged is rejected with 409
    arch_res = client.patch(
        f"/api/events/{live_ev_id}",
        headers=admin_headers,
        json={"status": "archived"},
    )
    assert arch_res.status_code == 200
    invalid_trans = client.patch(
        f"/api/events/{live_ev_id}",
        headers=admin_headers,
        json={"status": "acknowledged"},
    )
    assert invalid_trans.status_code == 409

    # Evidence security: path traversal rejected with 403; valid original & derivative assets stream properly
    traversal = client.post(
        "/api/observations/evidence",
        headers=admin_headers,
        json={
            "asset_type": "EXTRACTED_FRAME",
            "storage_domain": "storage",
            "storage_key": "../../etc/passwd",
        },
    )
    assert traversal.status_code == 403

    evd_list = client.get(
        "/api/observations/evidence?job_id=job-f02-1", headers=op1_headers
    ).json()
    asset_types = {a["asset_type"]: a for a in evd_list["items"]}
    assert "ORIGINAL_VIDEO" in asset_types
    assert "NORMALIZED_PROCESSING_VIDEO" in asset_types
    assert "ANALYZED_VIDEO" in asset_types
    assert asset_types["ORIGINAL_VIDEO"]["is_original"] is True
    assert asset_types["NORMALIZED_PROCESSING_VIDEO"]["is_original"] is False
    assert (
        asset_types["NORMALIZED_PROCESSING_VIDEO"]["parent_asset_id"]
        == asset_types["ORIGINAL_VIDEO"]["id"]
    )

    stream_res = client.get(
        asset_types["ANALYZED_VIDEO"]["content_url"],
        headers={"Authorization": f"Bearer {admin_tok}"},
    )
    assert stream_res.status_code == 200
    assert stream_res.content == b"mp4-annotated-output"

    # Versioned F02 JSON and JSONL exports pass validation with zero raw filesystem path leaks!
    json_exp = client.get(
        "/api/observations/export?format=json&job_id=job-f02-1",
        headers=op1_headers,
    )
    assert json_exp.status_code == 200, json_exp.text
    pkg = json_exp.json()
    assert pkg["schema_id"] == F02_EXPORT_SCHEMA_ID
    assert pkg["schema_version"] == F02_EXPORT_SCHEMA_VERSION
    val_report = validate_f02_export_package(pkg)
    assert val_report["valid"] is True, val_report["errors"]
    assert str(tmp_path) not in json_exp.text

    jsonl_exp = client.get(
        "/api/observations/export?format=jsonl&job_id=job-f02-1",
        headers=op1_headers,
    )
    assert jsonl_exp.status_code == 200
    lines = [json.loads(line) for line in jsonl_exp.text.strip().splitlines()]
    assert lines[0]["record_type"] == "header"
    assert lines[0]["schema_version"] == F02_EXPORT_SCHEMA_VERSION
    rec_types = {row["record_type"] for row in lines}
    assert {"header", "source", "model_snapshot", "detection", "track", "event", "evidence_asset", "review"} <= rec_types


# ---------------------------------------------------------------------------
# 4. Migration Upgrade/Downgrade Reversibility & Archival Non-Cascade Safety
# ---------------------------------------------------------------------------


def test_f02_alembic_migration_reversibility_and_archive_safety(monkeypatch, tmp_path):
    db_path = tmp_path / "f02_mig.sqlite3"
    db_url = f"sqlite:///{db_path}"
    monkeypatch.setattr(settings, "database_url", db_url)

    alembic_cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    alembic_cfg.set_main_option("sqlalchemy.url", db_url)

    # Upgrade to F01 head (a1f3c9d27e64), seed F01 site & analysis job, then upgrade to F02 head (b72e4d918c3a)
    command.upgrade(alembic_cfg, "a1f3c9d27e64")
    eng = create_engine(db_url)
    try:
        with eng.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO users (id, name, email, password_hash, role, is_active, created_at) "
                    "VALUES ('u1', 'Admin', 'a@b.c', 'hash', 'admin', 1, '2026-12-13T00:00:00+00:00')"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO sites (id, name, code, facility_type, timezone, status, profile_use_cases, profile_version, created_at, updated_at) "
                    "VALUES ('s1', 'Main Plant', 'PLANT-01', 'FACTORY', 'UTC', 'ACTIVE', '[]', 1, '2026-12-13T00:00:00+00:00', '2026-12-13T00:00:00+00:00')"
                )
            )

        command.upgrade(alembic_cfg, "head")
        insp = inspect(eng)
        tables = set(insp.get_table_names())
        for expected in (
            "media_sources",
            "model_snapshots",
            "detections",
            "object_tracks",
            "track_observations",
            "event_detections",
            "event_tracks",
            "evidence_assets",
            "review_records",
        ):
            assert expected in tables

        # Verify F01 site survived upgrade intact and archival does not cascade-delete evidence/reviews
        SessionLocalTest = sessionmaker(bind=eng)
        with SessionLocalTest() as s:
            monkeypatch.setattr(settings, "storage_dir", tmp_path)
            (tmp_path / "snapshots").mkdir(parents=True, exist_ok=True)
            ev_file = tmp_path / "snapshots" / "sample_frame.jpg"
            ev_file.write_bytes(b"jpeg")
            src = resolve_or_create_media_source(
                s,
                source_type=SourceType.UPLOADED_VIDEO.value,
                display_name="sample_frame.jpg",
                original_path=ev_file,
                site_id="s1",
            )
            asset = register_evidence_asset(
                s,
                asset_type=EvidenceType.SNAPSHOT_IMAGE.value,
                file_path=ev_file,
                source_id=src.id,
            )
            s.execute(text("UPDATE sites SET status = 'ARCHIVED' WHERE id = 's1'"))
            s.commit()

            assert s.get(EvidenceAsset, asset.id) is not None
            assert ev_file.is_file()

        # Reversible downgrade back to F01 head (a1f3c9d27e64) and re-upgrade to head
        command.downgrade(alembic_cfg, "a1f3c9d27e64")
        insp_down = inspect(eng)
        assert "detections" not in set(insp_down.get_table_names())
        with eng.connect() as conn:
            site_code = conn.execute(text("SELECT code FROM sites WHERE id = 's1'")).scalar_one()
            assert site_code == "PLANT-01"

        command.upgrade(alembic_cfg, "head")
        assert "detections" in set(inspect(eng).get_table_names())
    finally:
        eng.dispose()


def test_manual_events_invalid_ranges_job_observations_endpoint_and_retry_supersede(
    client, monkeypatch, tmp_path
):
    _, admin_headers = _register_admin(client, email="f02-extra@example.com")
    monkeypatch.setattr(settings, "storage_dir", tmp_path)
    src_video = tmp_path / "uploads" / "manual_check.mp4"
    src_video.parent.mkdir(parents=True, exist_ok=True)
    src_video.write_bytes(b"mp4-content")

    # Invalid query time ranges must return 400
    bad_range = client.get(
        "/api/observations/detections?min_timestamp_s=10.0&max_timestamp_s=2.0",
        headers=admin_headers,
    )
    assert bad_range.status_code == 400

    bad_dates = client.get(
        "/api/observations/events?from_date=2026-12-13T15:00:00Z&to_date=2026-12-13T10:00:00Z",
        headers=admin_headers,
    )
    assert bad_dates.status_code == 400

    # Manual human event creation with invalid interval (end < start) -> 400
    bad_ev = client.post(
        "/api/observations/events",
        headers=admin_headers,
        json={
            "title": "Bad manual event",
            "origin": "manual_human",
            "start_timestamp_s": 12.0,
            "end_timestamp_s": 4.0,
        },
    )
    assert bad_ev.status_code == 400

    # Valid manual human event -> HUMAN_VERIFIED provenance + initial MANUAL_ANNOTATION review
    manual_ev = client.post(
        "/api/observations/events",
        headers=admin_headers,
        json={
            "title": "Operator spotted smoldering pallet",
            "event_type": "manual_annotation",
            "origin": "manual_human",
            "severity": "high",
            "object_class": "smoke",
            "start_timestamp_s": 3.5,
            "end_timestamp_s": 9.0,
            "notes": "Verified visually during shift audit",
        },
    )
    assert manual_ev.status_code == 201, manual_ev.text
    mev_body = manual_ev.json()
    assert mev_body["origin"] == "manual_human"
    assert mev_body["provenance_status"] == "HUMAN_VERIFIED"
    assert mev_body["effective_review_status"] == "MANUAL"
    assert len(mev_body["reviews"]) == 1
    assert mev_body["reviews"][0]["action"] == "MANUAL_ANNOTATION"

    # Pre-F02 completed job lazy-backfills on GET /api/analysis/{id}/observations,
    # and retry with fewer detections supersedes reviewed detection while pruning unreviewed obsolete ones
    admin_id = client.get("/api/auth/me", headers=admin_headers).json()["id"]
    db, db_gen = _db_session(client)
    try:
        legacy_job = VideoAnalysisJob(
            id="legacy-job-001",
            user_id=str(admin_id),
            source_type="upload",
            source_filename="manual_check.mp4",
            video_path=str(src_video),
            original_video_path=str(src_video),
            effective_processing_path=str(src_video),
            model_role="fire_smoke",
            model_format="onnx",
            model_name="Fire/Smoke YOLO26n ONNX",
            model_path=str(tmp_path / "fs.onnx"),
            confidence=0.25,
            sampling_fps=2.0,
            state="COMPLETED",
            progress=100.0,
            processed_frames=10,
            total_frames=10,
            analyzed_frames_count=2,
            resolution_width=640,
            resolution_height=480,
            results=[
                {
                    "frame": 0,
                    "source_frame_index": 0,
                    "timestamp_seconds": 0.0,
                    "source_timestamp": 0.0,
                    "detections": [
                        {
                            "class_id": 1,
                            "class_name": "smoke",
                            "confidence": 0.77,
                            "source_model": "fire_smoke",
                            "bbox": {"x1": 0.1, "y1": 0.1, "x2": 0.5, "y2": 0.5},
                        }
                    ],
                },
                {
                    "frame": 5,
                    "source_frame_index": 5,
                    "timestamp_seconds": 2.5,
                    "source_timestamp": 2.5,
                    "detections": [
                        {
                            "class_id": 1,
                            "class_name": "smoke",
                            "confidence": 0.81,
                            "source_model": "fire_smoke",
                            "bbox": {"x1": 0.12, "y1": 0.12, "x2": 0.52, "y2": 0.52},
                        }
                    ],
                },
            ],
            proposed_events={"fire_events": [], "smoke_events": [], "general_events": []},
        )
        db.add(legacy_job)
        db.commit()
    finally:
        db_gen.close()

    obs_res = client.get("/api/analysis/legacy-job-001/observations", headers=admin_headers)
    assert obs_res.status_code == 200, obs_res.text
    assert obs_res.json()["f02_ingested_at"] is not None
    assert obs_res.json()["source"]["display_name"] == "manual_check.mp4"

    dets_before = client.get(
        "/api/observations/detections?job_id=legacy-job-001", headers=admin_headers
    ).json()["items"]
    assert len(dets_before) == 2

    # Review frame-0 detection, then simulate retry where only frame-5 detection is emitted
    client.post(
        "/api/observations/reviews",
        headers=admin_headers,
        json={
            "target_type": "DETECTION",
            "target_id": dets_before[0]["id"],
            "action": "REJECT",
            "notes": "Dust puff at clip start",
        },
    )

    db, db_gen = _db_session(client)
    try:
        j_row = db.get(VideoAnalysisJob, "legacy-job-001")
        j_row.results = [j_row.results[1]]  # Only frame 5 remains on retry
        ingest_completed_video_analysis_job(db, j_row)
        db.commit()

        superseded_row = db.get(Detection, dets_before[0]["id"])
        assert superseded_row is not None
        assert superseded_row.is_superseded is True
    finally:
        db_gen.close()

    active_dets = client.get(
        "/api/observations/detections?job_id=legacy-job-001", headers=admin_headers
    ).json()
    assert active_dets["total"] == 1
    assert active_dets["items"][0]["source_frame_index"] == 5

