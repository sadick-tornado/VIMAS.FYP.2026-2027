"""Comprehensive Phase 12A & 12B backend tests for the VIMAS Video Analysis Platform Upgrade."""

from __future__ import annotations

import csv
import io
from pathlib import Path
import time
from typing import Any

import cv2
import numpy as np
import pytest

from app.api.routes import models as models_route
from app.core.config import settings
from app.services.ai.onnx_worker import (
    postprocess_yolo_onnx_output,
    preprocess_frame_letterbox_640,
    sha256_file,
)
from app.services.analysis.dataset_import import (
    DatasetPathSecurityError,
    load_phase5f_catalogue,
    resolve_contained_dataset_path,
)
from app.services.analysis.engine import EngineModelSpec
from app.services.analysis.jobs import AnalysisManager
from app.services.analysis.temporal import summarize_temporal_events


def _register_admin(client, email: str = "upgrade-admin@example.com") -> tuple[str, dict[str, str]]:
    res = client.post(
        "/api/auth/register",
        json={
            "name": "Upgrade Admin",
            "email": email,
            "password": "correct-horse-battery",
        },
    )
    assert res.status_code == 201
    token = res.json()["access_token"]
    return token, {"Authorization": f"Bearer {token}"}


def _write_synthetic_video(
    path: Path,
    *,
    num_frames: int = 12,
    fps: float = 6.0,
    width: int = 160,
    height: int = 120,
) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    fourcc = cv2.VideoWriter_fourcc(*"MJPG")
    avi_path = path if path.suffix.lower() == ".avi" else path.with_suffix(".avi")
    writer = cv2.VideoWriter(str(avi_path), fourcc, fps, (width, height))
    assert writer.isOpened()
    for i in range(num_frames):
        frame = np.zeros((height, width, 3), dtype=np.uint8)
        frame[:, :] = ((i * 20) % 255, 60, 140)
        cv2.rectangle(frame, (20 + i * 2, 20), (80 + i * 2, 80), (30, 80, 240), -1)
        writer.write(frame)
    writer.release()
    if avi_path != path:
        avi_path.replace(path)
    return path


def _create_mock_phase5f_dataset(root: Path) -> Path:
    raw_orig = _write_synthetic_video(root / "raw/firesense_smoke/pos/clip_orig.avi", num_frames=10, fps=5.0)
    raw_norm_src = _write_synthetic_video(root / "raw/firesense_fire/neg/clip_rawvideo.avi", num_frames=8, fps=4.0)
    norm_copy = _write_synthetic_video(
        root / "normalized/mjpeg_rawvideo/firesense_fire/neg/clip_rawvideo.normalized.avi",
        num_frames=8,
        fps=4.0,
    )
    assert raw_orig.is_file() and raw_norm_src.is_file() and norm_copy.is_file()

    reports = root / "reports"
    reports.mkdir(parents=True, exist_ok=True)

    with (reports / "final_video_compatibility.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow([
            "source",
            "effective_path",
            "input_type",
            "ffprobe_codec",
            "declared_frames",
            "ffprobe_decoded_frames",
            "opencv_decoded_frames",
            "status",
            "detail",
        ])
        w.writerow([
            "firesense_smoke/pos/clip_orig.avi",
            "raw/firesense_smoke/pos/clip_orig.avi",
            "original",
            "mjpeg",
            10,
            10,
            10,
            "PASS",
            "OK",
        ])
        w.writerow([
            "firesense_fire/neg/clip_rawvideo.avi",
            "normalized/mjpeg_rawvideo/firesense_fire/neg/clip_rawvideo.normalized.avi",
            "normalized_mjpeg",
            "mjpeg",
            8,
            8,
            8,
            "PASS",
            "OK",
        ])

    with (reports / "video_metadata.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow([
            "source",
            "relative_path",
            "filename",
            "codec",
            "width",
            "height",
            "fps",
            "duration_seconds",
            "frame_count",
            "file_size_mb",
        ])
        w.writerow([
            "firesense_smoke",
            "firesense_smoke/pos/clip_orig.avi",
            "clip_orig.avi",
            "mjpeg",
            160,
            120,
            5.0,
            2.0,
            10,
            0.05,
        ])
        w.writerow([
            "firesense_fire",
            "firesense_fire/neg/clip_rawvideo.avi",
            "clip_rawvideo.avi",
            "rawvideo",
            160,
            120,
            4.0,
            2.0,
            8,
            0.08,
        ])

    with (reports / "rawvideo_normalization.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow([
            "source",
            "normalized",
            "original_frames",
            "converted_frames",
            "opencv_frames",
            "output_codec",
            "status",
        ])
        w.writerow([
            "firesense_fire/neg/clip_rawvideo.avi",
            "normalized/mjpeg_rawvideo/firesense_fire/neg/clip_rawvideo.normalized.avi",
            8,
            8,
            8,
            "mjpeg",
            "PASS",
        ])

    return root


def test_onnx_preprocessing_and_postprocessing_coordinate_restoration():
    frame = np.full((424, 640, 3), 90, dtype=np.uint8)
    tensor, ratio_pad = preprocess_frame_letterbox_640(frame, imgsz=640)
    assert tensor.shape == (1, 3, 640, 640)
    assert tensor.dtype == np.float32

    # Construct synthetic [1, 6, 8400] anchor-free output with 1 fire & 1 smoke box
    raw = np.zeros((1, 6, 8400), dtype=np.float32)
    # Anchor 10: fire (class 0) centered at x=320, y=320, w=120, h=100 in 640x640 letterbox canvas
    raw[0, :4, 10] = [320.0, 320.0, 120.0, 100.0]
    raw[0, 4, 10] = 0.91
    raw[0, 5, 10] = 0.05
    # Overlapping lower-conf duplicate fire box at Anchor 11 (should be suppressed by NMS)
    raw[0, :4, 11] = [321.0, 320.0, 120.0, 100.0]
    raw[0, 4, 11] = 0.55
    # Anchor 50: smoke (class 1) at same location (class-aware NMS must keep smoke!)
    raw[0, :4, 50] = [320.0, 260.0, 180.0, 120.0]
    raw[0, 4, 50] = 0.04
    raw[0, 5, 50] = 0.84

    dets = postprocess_yolo_onnx_output(
        raw,
        orig_hw=(424, 640),
        ratio_pad=ratio_pad,
        class_map={0: "fire", 1: "smoke"},
        conf_threshold=0.25,
        iou_threshold=0.60,
        source_model="fire_smoke",
    )
    assert len(dets) == 2
    by_cls = {d["class_name"]: d for d in dets}
    assert set(by_cls.keys()) == {"fire", "smoke"}
    assert by_cls["fire"]["confidence"] == pytest.approx(0.91, abs=1e-4)
    assert by_cls["smoke"]["confidence"] == pytest.approx(0.84, abs=1e-4)
    for d in dets:
        b = d["bbox"]
        assert 0.0 <= b["x1"] < b["x2"] <= 1.0
        assert 0.0 <= b["y1"] < b["y2"] <= 1.0


def test_temporal_event_aggregation_separates_model_proposed_and_uncertain():
    frames = [
        {"frame": 0, "source_frame_index": 0, "source_timestamp": 0.0, "detections": []},
        {"frame": 2, "source_frame_index": 2, "source_timestamp": 1.0, "detections": []},
        # Isolated 1-frame smoke flicker at t=2.0s -> uncertain interval, not confirmed event
        {
            "frame": 4,
            "source_frame_index": 4,
            "source_timestamp": 2.0,
            "detections": [{"class_name": "smoke", "confidence": 0.42}],
        },
        {"frame": 6, "source_frame_index": 6, "source_timestamp": 3.0, "detections": []},
        {"frame": 8, "source_frame_index": 8, "source_timestamp": 4.0, "detections": []},
        {"frame": 10, "source_frame_index": 10, "source_timestamp": 5.0, "detections": []},
        # Confirmed concurrent fire + smoke episode from t=6.0s..7.5s
        {
            "frame": 12,
            "source_frame_index": 12,
            "source_timestamp": 6.0,
            "detections": [
                {"class_name": "fire", "confidence": 0.88},
                {"class_name": "smoke", "confidence": 0.79},
            ],
        },
        {
            "frame": 13,
            "source_frame_index": 13,
            "source_timestamp": 6.5,
            "detections": [
                {"class_name": "fire", "confidence": 0.91},
                {"class_name": "smoke", "confidence": 0.83},
            ],
        },
        {
            "frame": 14,
            "source_frame_index": 14,
            "source_timestamp": 7.0,
            "detections": [{"class_name": "fire", "confidence": 0.86}],
        },
    ]
    summary = summarize_temporal_events(
        frames,
        job_id="job12345678",
        model_role="fire_smoke",
        sampling_fps=2.0,
        native_fps=25.0,
    )
    assert summary["status"] == "MODEL_PROPOSED"
    assert summary["proposed_video_classification"] == "both"
    assert len(summary["fire_events"]) == 1
    assert len(summary["smoke_events"]) == 1
    assert len(summary["combined_events"]) == 1
    assert len(summary["uncertain_intervals"]) == 1
    assert summary["uncertain_intervals"][0]["class_name"] == "smoke"
    assert all(ev["status"] == "MODEL_PROPOSED" for ev in summary["fire_events"])
    assert len(summary["negative_periods"]) >= 1


def test_onnx_model_registry_metadata_and_sha256_verification(client, monkeypatch, tmp_path):
    _, headers = _register_admin(client)
    models_dir = tmp_path / "weights"
    models_dir.mkdir(parents=True, exist_ok=True)
    onnx_file = models_dir / "fire_smoke_yolo26n_fp32_640.onnx"
    onnx_file.write_bytes(b"deterministic-onnx-payload")
    actual_sha = sha256_file(onnx_file)

    monkeypatch.setattr(settings, "models_dir", models_dir)
    monkeypatch.setattr(
        models_route,
        "inspect_onnx_weights",
        lambda path, expected_sha256=None: {
            "format": "onnx",
            "architecture": "yolo26n",
            "task": "object detection",
            "input_shape": [1, 3, 640, 640],
            "image_size": 640,
            "batch_size": 1,
            "precision": "FP32",
            "classes": {0: "fire", 1: "smoke"},
            "output_shapes": [[1, 6, 8400]],
            "onnxruntime_version": "1.32.0",
            "execution_mode": "isolated_worker",
            "sha256": actual_sha,
        },
    )

    # Wrong SHA-256 must fail with 422
    bad_sha = client.post(
        "/api/models/register",
        headers=headers,
        json={
            "name": "Bad Checksum ONNX",
            "weights_path": onnx_file.name,
            "role": "fire_smoke",
            "expected_sha256": "0" * 64,
        },
    )
    assert bad_sha.status_code == 422

    # Valid registration records complete ONNX metadata and remains inactive by default
    ok = client.post(
        "/api/models/register",
        headers=headers,
        json={
            "name": "Fire/Smoke YOLO26n ONNX",
            "weights_path": onnx_file.name,
            "role": "fire_smoke",
            "confidence": 0.25,
            "iou": 0.60,
            "expected_sha256": actual_sha,
        },
    )
    assert ok.status_code == 201
    body = ok.json()
    assert body["role"] == "fire_smoke"
    assert body["model_format"] == "onnx"
    assert body["architecture"] == "yolo26n"
    assert body["input_shape"] == [1, 3, 640, 640]
    assert body["precision"] == "FP32"
    assert body["sha256"] == actual_sha
    assert body["class_map"] == {"0": "fire", "1": "smoke"}
    assert body["is_active"] is False


def test_dataset_catalogue_containment_and_normalized_path_mapping(tmp_path):
    ds_root = _create_mock_phase5f_dataset(tmp_path / "phase5f_ds")

    with pytest.raises(DatasetPathSecurityError):
        resolve_contained_dataset_path(ds_root, "../../etc/passwd")
    with pytest.raises(DatasetPathSecurityError):
        resolve_contained_dataset_path(ds_root, "/etc/passwd")

    cat = load_phase5f_catalogue(ds_root)
    assert cat["total_videos"] == 2
    assert cat["normalized_videos_count"] == 1

    by_src = {v["source"]: v for v in cat["videos"]}
    orig_item = by_src["firesense_smoke/pos/clip_orig.avi"]
    assert orig_item["is_normalized"] is False
    assert orig_item["original_video_path"] == orig_item["effective_processing_path"]

    norm_item = by_src["firesense_fire/neg/clip_rawvideo.avi"]
    assert norm_item["is_normalized"] is True
    assert norm_item["original_video_path"].endswith("raw/firesense_fire/neg/clip_rawvideo.avi")
    assert norm_item["effective_processing_path"].endswith(
        "normalized/mjpeg_rawvideo/firesense_fire/neg/clip_rawvideo.normalized.avi"
    )


def test_batch_upload_isolation_queue_controls_human_review_and_phase5f_export(
    client,
    monkeypatch,
    tmp_path,
):
    token, headers = _register_admin(client, email="queue-admin@example.com")

    storage_dir = tmp_path / "storage"
    models_dir = tmp_path / "weights"
    ds_root = _create_mock_phase5f_dataset(tmp_path / "dataset")
    storage_dir.mkdir(parents=True, exist_ok=True)
    models_dir.mkdir(parents=True, exist_ok=True)

    onnx_weights = models_dir / "fire_smoke_yolo26n_fp32_640.onnx"
    onnx_weights.write_bytes(b"verified-onnx-weights")
    weights_sha = sha256_file(onnx_weights)

    monkeypatch.setattr(settings, "storage_dir", storage_dir)
    monkeypatch.setattr(settings, "models_dir", models_dir)
    # Multi-model pipeline stub test writes plain bytes to yolo26n.pt with mocked inspect_pt_weights (SEC-005).
    monkeypatch.setattr(settings, "allow_unsafe_pytorch_pickle", True)
    monkeypatch.setattr(settings, "phase5f_dataset_dir", ds_root)

    # Use isolated test AnalysisManager bound to the active test client SQLite session factory
    local_mgr = AnalysisManager(
        workers=1,
        session_factory=client.app.state.security_log_session_factory,
    )
    monkeypatch.setattr("app.api.routes.analysis.analysis_manager", local_mgr)
    monkeypatch.setattr("app.api.routes.models._is_runtime_ready", lambda fmt: True)
    monkeypatch.setattr(
        models_route,
        "inspect_onnx_weights",
        lambda path, expected_sha256=None: {
            "format": "onnx",
            "architecture": "yolo26n",
            "task": "object detection",
            "input_shape": [1, 3, 640, 640],
            "image_size": 640,
            "batch_size": 1,
            "precision": "FP32",
            "classes": {0: "fire", 1: "smoke"},
            "sha256": weights_sha,
        },
    )

    # Mock infer_frame so engine runs full OpenCV decode + PTS + sampling + VideoWriter + H.264 transcode rapidly
    call_counter = {"frames": 0}

    def fake_infer(spec: EngineModelSpec, frame_bgr: np.ndarray):
        if "fail_trigger" in spec.weights_path:
            raise RuntimeError("Simulated isolated model failure")
        call_counter["frames"] += 1
        return (
            [
                {
                    "class_id": 0,
                    "class_name": "fire",
                    "confidence": 0.89,
                    "source_model": spec.model_role,
                    "bbox": {"x1": 0.1, "y1": 0.1, "x2": 0.4, "y2": 0.4},
                    "bbox_xyxy": [16.0, 12.0, 64.0, 48.0],
                },
                {
                    "class_id": 1,
                    "class_name": "smoke",
                    "confidence": 0.82,
                    "source_model": spec.model_role,
                    "bbox": {"x1": 0.4, "y1": 0.05, "x2": 0.9, "y2": 0.6},
                    "bbox_xyxy": [64.0, 6.0, 144.0, 72.0],
                },
            ],
            {"total_ms": 4.2, "inference_ms": 3.5},
        )

    monkeypatch.setattr(local_mgr._engine._sessions, "infer_frame", fake_infer)

    try:
        # 1. Register Fire/Smoke ONNX model (inactive for live monitoring, selectable for Video Analysis)
        reg = client.post(
            "/api/models/register",
            headers=headers,
            json={
                "name": "Fire/Smoke YOLO26n ONNX",
                "weights_path": onnx_weights.name,
                "role": "fire_smoke",
                "confidence": 0.25,
                "iou": 0.60,
            },
        )
        assert reg.status_code == 201
        fs_model = reg.json()

        # 2. Pause queue before batch upload to verify QUEUED state, queue_position, and cancel/remove controls
        paused = client.post("/api/analysis/queue/pause", headers=headers)
        assert paused.status_code == 200 and paused.json()["paused"] is True

        valid_vid = _write_synthetic_video(tmp_path / "sample_upload.avi", num_frames=12, fps=6.0)
        batch_res = client.post(
            "/api/analysis/batch",
            headers=headers,
            data={
                "model_id": fs_model["id"],
                "sampling_fps": "2.0",
                "batch_name": "Mixed Validation Batch",
            },
            files=[
                ("files", ("valid_clip.avi", valid_vid.read_bytes(), "video/x-msvideo")),
                ("files", ("empty_corrupt.mp4", b"", "video/mp4")),
                ("files", ("bad_ext.exe", b"not-a-video", "application/octet-stream")),
            ],
        )
        assert batch_res.status_code == 202
        bbody = batch_res.json()
        assert bbody["accepted_count"] == 1
        assert bbody["rejected_count"] == 2
        upload_job_id = bbody["jobs"][0]["id"]
        assert bbody["jobs"][0]["model_id"] == fs_model["id"]
        assert bbody["jobs"][0]["model_sha256"] == weights_sha
        assert bbody["jobs"][0]["sampling_fps"] == 2.0
        assert bbody["jobs"][0]["status"] == "QUEUED"

        # 3. Import both dataset clips (1 original + 1 normalized MJPEG) while queue is paused
        cat_res = client.get("/api/analysis/dataset", headers=headers)
        assert cat_res.status_code == 200 and cat_res.json()["total_catalogue_videos"] == 2

        bad_imp = client.post(
            "/api/analysis/dataset/import",
            headers=headers,
            json={"selectors": ["../../etc/passwd"], "model_id": fs_model["id"]},
        )
        assert bad_imp.status_code == 403

        imp_res = client.post(
            "/api/analysis/dataset/import",
            headers=headers,
            json={
                "selectors": [
                    "firesense_smoke/pos/clip_orig.avi",
                    "firesense_fire/neg/clip_rawvideo.avi",
                ],
                "model_id": fs_model["id"],
                "sampling_fps": 2.0,
            },
        )
        assert imp_res.status_code == 202
        imp_jobs = imp_res.json()["jobs"]
        assert len(imp_jobs) == 2
        norm_job = next(j for j in imp_jobs if j["is_normalized_processing_copy"])
        orig_ds_job = next(j for j in imp_jobs if not j["is_normalized_processing_copy"])

        # Cancel & remove one queued dataset job -> verify API scrubs absolute host paths (SEC-016)
        # while the real dataset files on disk remain completely untouched!
        from app.services.analysis.jobs import analysis_manager as _am

        assert not Path(norm_job["original_video_path"]).is_absolute()
        assert not Path(norm_job["effective_processing_path"]).is_absolute()
        internal_norm = _am.get(norm_job["id"])
        assert internal_norm is not None
        raw_norm_file = Path(internal_norm.original_video_path)
        eff_norm_file = Path(internal_norm.effective_processing_path)
        removed = client.delete(f"/api/analysis/queue/{norm_job['id']}", headers=headers)
        assert removed.status_code == 200
        assert raw_norm_file.is_file() and eff_norm_file.is_file()

        # 4. Resume queue and wait for both remaining jobs to finish sequentially
        resumed = client.post("/api/analysis/queue/resume", headers=headers)
        assert resumed.status_code == 200 and resumed.json()["paused"] is False

        deadline = time.time() + 25.0
        while time.time() < deadline:
            q_snap = client.get("/api/analysis/queue", headers=headers).json()
            statuses = {j["id"]: j["status"] for j in q_snap["jobs"]}
            if (
                statuses.get(upload_job_id) == "COMPLETED"
                and statuses.get(orig_ds_job["id"]) == "COMPLETED"
            ):
                break
            time.sleep(0.15)

        done_job = client.get(
            f"/api/analysis/{upload_job_id}",
            params={"include_results": "true"},
            headers=headers,
        ).json()
        assert done_job["status"] == "COMPLETED"
        assert done_job["analyzed_frames_count"] < done_job["total_frames"]
        assert done_job["skipped_frames_count"] > 0
        assert done_job["annotated_video_available"] is True
        assert done_job["proposed_events"]["status"] == "MODEL_PROPOSED"
        assert done_job["proposed_events"]["proposed_video_classification"] == "both"
        assert done_job["human_review"] == {}  # Never auto-promoted to HUMAN_VERIFIED!

        # 5. Both source-video (including imported dataset .avi transcoded cleanly to H.264 cache) & annotated-video stream with Range
        src_stream = client.get(
            f"/api/analysis/{orig_ds_job['id']}/source-video",
            headers={"Authorization": f"Bearer {token}", "Range": "bytes=0-63"},
        )
        assert src_stream.status_code in (200, 206)
        assert src_stream.headers["content-type"] == "video/mp4"

        ann_stream = client.get(
            f"/api/analysis/{orig_ds_job['id']}/annotated-video",
            headers={"Authorization": f"Bearer {token}", "Range": "bytes=0-63"},
        )
        assert ann_stream.status_code in (200, 206)
        assert ann_stream.headers["content-type"] == "video/mp4"

        # 6. Save Human Review (video-level 'both', timestamps pending) and verify Phase 5F export separation
        rev_res = client.put(
            f"/api/analysis/{orig_ds_job['id']}/review",
            headers=headers,
            json={
                "video_classification": "both",
                "review_status": "HUMAN_REVIEWED",
                "timestamps_verified": False,
                "notes": "Watched full clip; contains both fire and smoke; timestamps pending.",
                "events": [],
            },
        )
        assert rev_res.status_code == 200
        assert rev_res.json()["model_predictions_untouched"] is True

        p5f = client.get(
            f"/api/analysis/{orig_ds_job['id']}/export/phase5f",
            headers=headers,
        )
        assert p5f.status_code == 200
        p5f_body = p5f.json()
        assert p5f_body["model_predictions"]["provenance"] == "MODEL_PROPOSED"
        assert len(p5f_body["model_predictions"]["model_proposed_events"]["fire_events"]) >= 1
        assert p5f_body["human_verified_annotations"]["video_classification"] == "both"
        assert p5f_body["human_verified_annotations"]["review_status"] == "HUMAN_REVIEWED"
        assert p5f_body["phase5f_manifest_video_entry"]["ground_truth_events"] == []
        assert p5f_body["schema_compatibility"]["ready_for_strict_manifest_evaluation"] is False

        # 7. Clear completed queue items -> hides from queue WITHOUT deleting source files or history!
        clr = client.post("/api/analysis/queue/clear-completed", headers=headers)
        assert clr.status_code == 200 and clr.json()["cleared"] == 2
        q_after = client.get("/api/analysis/queue", headers=headers).json()
        assert len(q_after["jobs"]) == 0
        hist = client.get("/api/analysis", headers=headers).json()
        assert hist["count"] == 2
        assert not Path(orig_ds_job["original_video_path"]).is_absolute()
        internal_orig = local_mgr.get(orig_ds_job["id"])
        assert internal_orig is not None and Path(internal_orig.original_video_path).is_file()
    finally:
        local_mgr.shutdown()


def test_diffuse_plume_consolidation_spatial_tracking_and_inter_sample_visual_interpolation():
    from app.services.analysis.video_tracker import (
        MultiObjectVideoTracker,
        consolidate_diffuse_detections,
        interpolate_visual_tracks,
    )

    # 1. Nested duplicate fire/smoke sub-boxes inside one diffuse plume merge cleanly
    nested_smoke = [
        {
            "class_id": 1,
            "class_name": "smoke",
            "confidence": 0.86,
            "source_model": "fire_smoke",
            "bbox_xyxy": [100.0, 120.0, 460.0, 700.0],
        },
        {
            "class_id": 1,
            "class_name": "smoke",
            "confidence": 0.61,
            "source_model": "fire_smoke",
            "bbox_xyxy": [150.0, 200.0, 380.0, 560.0],  # 100% contained sub-box
        },
        {
            "class_id": 0,
            "class_name": "fire",
            "confidence": 0.77,
            "source_model": "fire_smoke",
            "bbox_xyxy": [210.0, 620.0, 330.0, 820.0],
        },
    ]
    merged = consolidate_diffuse_detections(nested_smoke, frame_width=576, frame_height=1024)
    assert len(merged) == 2
    by_cls = {d["class_name"]: d for d in merged}
    assert set(by_cls.keys()) == {"smoke", "fire"}
    assert by_cls["smoke"]["confidence"] == pytest.approx(0.86, rel=1e-4)

    # 2. MultiObjectVideoTracker preserves stable track IDs across samples and interpolates intermediate frames
    tracker = MultiObjectVideoTracker(ema_alpha=0.65)
    raw_s0, vis_s0 = tracker.update(
        nested_smoke,
        timestamp_s=0.0,
        frame_width=576,
        frame_height=1024,
    )
    assert len(vis_s0) == 2
    smoke_tid = next(v["tracking_id"] for v in vis_s0 if v["class_name"] == "smoke")
    fire_tid = next(v["tracking_id"] for v in vis_s0 if v["class_name"] == "fire")
    assert all(d.get("tracking_id") in {smoke_tid, fire_tid} for d in raw_s0)

    # Next sampled frame at t = 0.50s (shifted slightly) keeps the exact same track IDs
    shifted_sample = [
        {
            "class_id": 1,
            "class_name": "smoke",
            "confidence": 0.84,
            "source_model": "fire_smoke",
            "bbox_xyxy": [108.0, 114.0, 468.0, 692.0],
        },
        {
            "class_id": 0,
            "class_name": "fire",
            "confidence": 0.79,
            "source_model": "fire_smoke",
            "bbox_xyxy": [214.0, 618.0, 334.0, 818.0],
        },
    ]
    raw_s1, vis_s1 = tracker.update(
        shifted_sample,
        timestamp_s=0.50,
        frame_width=576,
        frame_height=1024,
    )
    assert {v["tracking_id"] for v in vis_s1} == {smoke_tid, fire_tid}

    # Intermediate unsampled frames (e.g. t = 0.25s between 0.0s and 0.5s) receive smooth non-blinking boxes
    mid_tracks = interpolate_visual_tracks(
        vis_s0,
        vis_s1,
        t_start=0.0,
        t_end=0.50,
        t_frame=0.25,
        frame_width=576,
        frame_height=1024,
    )
    assert len(mid_tracks) == 2
    assert {t["tracking_id"] for t in mid_tracks} == {smoke_tid, fire_tid}
    assert all(t["interpolated"] is True for t in mid_tracks)
    mid_smoke = next(t for t in mid_tracks if t["class_name"] == "smoke")
    assert 100.0 < mid_smoke["bbox_xyxy"][0] < 108.0

    # Brief 1-sample dip at t = 1.00s coasts multi-hit confirmed tracks visually without adding fake raw records
    raw_s2, vis_s2 = tracker.update(
        [],
        timestamp_s=1.00,
        frame_width=576,
        frame_height=1024,
    )
    assert raw_s2 == []  # Stored JSON record stays strictly empty!
    assert len(vis_s2) == 2
    assert all(v["coasted"] is True for v in vis_s2)


def test_pt_runtime_worker_resolution_and_model_readiness(monkeypatch, tmp_path):
    from app.services.ai import pt_runtime

    fake_py = tmp_path / "fake_yolo_python"
    fake_py.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    fake_py.chmod(0o755)

    monkeypatch.setattr(settings, "yolo_python_executable", str(fake_py))
    monkeypatch.setattr(pt_runtime, "has_inprocess_ultralytics", lambda: False)

    resolved = pt_runtime.resolve_pt_worker_python()
    assert resolved == fake_py
    assert models_route._is_runtime_ready("pt") is True

    monkeypatch.setattr(settings, "yolo_python_executable", str(tmp_path / "missing_python"))
    assert pt_runtime.resolve_pt_worker_python() is None
    assert models_route._is_runtime_ready("pt") is False


def test_simultaneous_multi_model_video_analysis_merges_general_and_fire_smoke(
    client,
    monkeypatch,
    tmp_path,
):
    token, headers = _register_admin(client, email="multimodel-admin@example.com")

    storage_dir = tmp_path / "storage_mm"
    models_dir = tmp_path / "weights_mm"
    storage_dir.mkdir(parents=True, exist_ok=True)
    models_dir.mkdir(parents=True, exist_ok=True)

    pt_weights = models_dir / "yolo26n.pt"
    onnx_weights = models_dir / "fire_smoke_yolo26n_fp32_640.onnx"
    pt_weights.write_bytes(b"general-pt-weights")
    onnx_weights.write_bytes(b"fire-smoke-onnx-weights")

    monkeypatch.setattr(settings, "storage_dir", storage_dir)
    monkeypatch.setattr(settings, "models_dir", models_dir)
    # Multi-model pipeline stub test writes plain bytes to yolo26n.pt with mocked inspect_pt_weights (SEC-005).
    monkeypatch.setattr(settings, "allow_unsafe_pytorch_pickle", True)

    local_mgr = AnalysisManager(
        workers=1,
        session_factory=client.app.state.security_log_session_factory,
    )
    monkeypatch.setattr("app.api.routes.analysis.analysis_manager", local_mgr)
    monkeypatch.setattr("app.api.routes.models._is_runtime_ready", lambda fmt: True)
    monkeypatch.setattr(
        models_route,
        "inspect_pt_weights",
        lambda path, expected_sha256=None: {
            "format": "pt",
            "classes": {0: "person", 2: "car"},
        },
    )
    monkeypatch.setattr(
        models_route,
        "inspect_onnx_weights",
        lambda path, expected_sha256=None: {
            "format": "onnx",
            "architecture": "yolo26n",
            "task": "object detection",
            "input_shape": [1, 3, 640, 640],
            "image_size": 640,
            "batch_size": 1,
            "precision": "FP32",
            "classes": {0: "fire", 1: "smoke"},
            "sha256": sha256_file(onnx_weights),
        },
    )

    roles_invoked: list[str] = []

    def fake_multi_infer(spec: EngineModelSpec, frame_bgr: np.ndarray):
        roles_invoked.append(spec.model_role)
        if spec.model_role == "general":
            return (
                [
                    {
                        "class_id": 0,
                        "class_name": "person",
                        "confidence": 0.91,
                        "source_model": "general",
                        "model_name": spec.model_name,
                        "bbox": {"x1": 0.05, "y1": 0.2, "x2": 0.3, "y2": 0.9},
                        "bbox_xyxy": [8.0, 24.0, 48.0, 108.0],
                    }
                ],
                {"total_ms": 5.0, "inference_ms": 4.5},
            )
        return (
            [
                {
                    "class_id": 1,
                    "class_name": "smoke",
                    "confidence": 0.87,
                    "source_model": "fire_smoke",
                    "model_name": spec.model_name,
                    "bbox": {"x1": 0.4, "y1": 0.1, "x2": 0.9, "y2": 0.7},
                    "bbox_xyxy": [64.0, 12.0, 144.0, 84.0],
                }
            ],
            {"total_ms": 4.0, "inference_ms": 3.5},
        )

    monkeypatch.setattr(local_mgr._engine._sessions, "infer_frame", fake_multi_infer)

    try:
        r_gen = client.post(
            "/api/models/register",
            headers=headers,
            json={"name": "YOLO26 nano", "weights_path": pt_weights.name, "role": "general"},
        )
        assert r_gen.status_code == 201
        r_fs = client.post(
            "/api/models/register",
            headers=headers,
            json={
                "name": "Fire/Smoke YOLO26n ONNX",
                "weights_path": onnx_weights.name,
                "role": "fire_smoke",
            },
        )
        assert r_fs.status_code == 201

        clip_path = tmp_path / "dual_scene.avi"
        _write_synthetic_video(clip_path, num_frames=30, fps=10.0)

        # Submit batch job with model_ids=["all"] so BOTH models execute simultaneously
        with clip_path.open("rb") as fh:
            resp = client.post(
                "/api/analysis/batch",
                headers=headers,
                data={"model_ids": ["all"], "sampling_fps": "2.0", "auto_start": "true"},
                files=[("files", ("dual_scene.avi", fh, "video/x-msvideo"))],
            )
        assert resp.status_code == 202
        created = resp.json()["jobs"][0]
        assert created["multi_model"] is True
        assert "YOLO26 nano" in created["model_name"]
        assert "Fire/Smoke YOLO26n ONNX" in created["model_name"]
        assert len(created["selected_models"]) == 2

        jid = created["id"]
        deadline = time.time() + 20.0
        while time.time() < deadline:
            cur = client.get(f"/api/analysis/{jid}", headers=headers).json()
            if cur["status"] in ("COMPLETED", "FAILED"):
                break
            time.sleep(0.15)

        full = client.get(
            f"/api/analysis/{jid}",
            params={"include_results": "true"},
            headers=headers,
        ).json()
        assert full["status"] == "COMPLETED"
        assert set(roles_invoked) == {"general", "fire_smoke"}
        assert full["detection_summary"]["models_count"] == 2
        assert full["detection_summary"]["class_counts"]["person"] >= 2
        assert full["detection_summary"]["class_counts"]["smoke"] >= 2
        assert len(full["proposed_events"]["smoke_events"]) >= 1
        assert len(full["proposed_events"]["general_events"]) >= 1
    finally:
        local_mgr.shutdown()
