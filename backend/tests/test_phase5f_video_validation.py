"""Automated tests for VIMAS Phase 5F temporal video validation & false alarm evaluation.

Uses only synthetic test videos and mocked ONNX Runtime inference outputs for software verification.
Never represents synthetic test results as real-world fire/smoke video validation results.
"""

from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path
import sys
import types

import cv2
import numpy as np
import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS_AI_DIR = REPO_ROOT / "scripts" / "ai"
if str(SCRIPTS_AI_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_AI_DIR))

import validate_fire_smoke_videos as v5f  # noqa: E402


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _write_synthetic_avi(
    out_path: Path,
    *,
    fps: float = 10.0,
    duration_seconds: float = 6.0,
    size: tuple[int, int] = (64, 48),
) -> Path:
    """Create a tiny deterministic synthetic AVI clip tagged by frame intensity for mock tests."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    w, h = size
    writer = cv2.VideoWriter(str(out_path), cv2.VideoWriter_fourcc(*"MJPG"), float(fps), (w, h))
    assert writer.isOpened(), f"Could not open VideoWriter for {out_path}"
    total_frames = max(1, int(round(fps * duration_seconds)))
    try:
        for i in range(total_frames):
            # Encode frame index mod 250 into blue channel so mock inference can inspect approximate frame progress
            frame = np.zeros((h, w, 3), dtype=np.uint8)
            frame[:, :, 0] = i % 250
            frame[:, :, 1] = 30
            frame[:, :, 2] = 60
            writer.write(frame)
    finally:
        writer.release()
    assert out_path.is_file() and out_path.stat().st_size > 0
    return out_path


def _install_mock_ort_video(
    monkeypatch,
    *,
    available_providers: list[str] | None = None,
    active_providers: list[str] | None = None,
    nan_on_call: int | None = None,
    fire_frames: set[int] | None = None,
    smoke_frames: set[int] | None = None,
    per_frame_fn=None,
):
    avail = ["CPUExecutionProvider"] if available_providers is None else list(available_providers)
    active = ["CPUExecutionProvider"] if active_providers is None else list(active_providers)
    run_counter = {"n": 0}
    f_set = fire_frames or set()
    s_set = smoke_frames or set()

    fake_ort = types.ModuleType("onnxruntime")
    fake_ort.__version__ = "1.20.1"
    fake_ort.get_available_providers = lambda: list(avail)
    fake_ort.ExecutionMode = types.SimpleNamespace(ORT_SEQUENTIAL=0, ORT_PARALLEL=1)
    fake_ort.GraphOptimizationLevel = types.SimpleNamespace(ORT_ENABLE_ALL=99)

    class _SessionOptions:
        def __init__(self) -> None:
            self.intra_op_num_threads = 0
            self.inter_op_num_threads = 0
            self.execution_mode = 0
            self.graph_optimization_level = 99

    class _InferenceSession:
        def __init__(self, path: str, sess_options=None, providers=None) -> None:
            self._providers = list(active)

        def get_providers(self):
            return list(self._providers)

        def get_inputs(self):
            return [types.SimpleNamespace(name="images", shape=[1, 3, 640, 640], type="tensor(float)")]

        def get_outputs(self):
            return [types.SimpleNamespace(name="output0", shape=[1, 300, 6], type="tensor(float)")]

        def get_modelmeta(self):
            return types.SimpleNamespace(custom_metadata_map={"names": "{0: 'fire', 1: 'smoke'}"})

        def run(self, _outputs, feed):
            call_idx = run_counter["n"]
            run_counter["n"] += 1
            out = np.zeros((1, 300, 6), dtype=np.float32)
            # First call (call_idx == 0) is verify_onnx_cpu_artifact's synthetic finite check
            if nan_on_call is not None and call_idx == nan_on_call:
                out[0, 0, 0] = np.nan
                return [out]
            if call_idx > 0:
                if per_frame_fn is not None:
                    per_frame_fn(call_idx - 1, out)
                else:
                    # Decode approximate frame_idx written in channel 0 (center pixel of 640x640 letterbox, normalized *255)
                    # Note BGR->RGB swap moves channel 0 (B) to index 2 in RGB tensor [1, 3, 640, 640]
                    approx_b = int(round(float(feed["images"][0, 2, 320, 320]) * 255.0))
                    row_i = 0
                    if approx_b in f_set:
                        out[0, row_i] = [100.0, 140.0, 280.0, 340.0, 0.88, 0.0]
                        row_i += 1
                    if approx_b in s_set:
                        out[0, row_i] = [220.0, 120.0, 420.0, 360.0, 0.79, 1.0]
            return [out]

    fake_ort.SessionOptions = _SessionOptions
    fake_ort.InferenceSession = _InferenceSession
    monkeypatch.setitem(sys.modules, "onnxruntime", fake_ort)
    return run_counter


def _make_manifest(
    path: Path,
    *,
    split: str = "calibration",
    videos: list[dict],
    extra: dict | None = None,
) -> Path:
    payload = {
        "schema_version": "1.0.0",
        "dataset_name": "synthetic_test_suite",
        "dataset_source": "unit_test_synthetic",
        "collection_date": "2026-12-06",
        "split": split,
        "videos": videos,
    }
    if extra:
        payload.update(extra)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return path


def _video_entry(
    clip_id: str,
    video_path: str,
    *,
    source_recording_id: str,
    source_group_id: str | None = None,
    split: str = "calibration",
    scene_category: str = "fire",
    duration_seconds: float = 6.0,
    fps: float = 10.0,
    gt_events: list[dict] | None = None,
    capture_conditions: dict | None = None,
) -> dict:
    return {
        "clip_id": clip_id,
        "video_path": video_path,
        "source_recording_id": source_recording_id,
        "source_group_id": source_group_id or source_recording_id,
        "camera_id": "cam_test_01",
        "split": split,
        "scene_category": scene_category,
        "duration_seconds": duration_seconds,
        "fps": fps,
        "resolution": {"width": 64, "height": 48},
        "capture_conditions": capture_conditions or {"lighting": "day", "environment": "outdoor"},
        "ground_truth_events": gt_events if gt_events is not None else [],
    }


def test_schema_and_example_manifest_files_are_valid(tmp_path: Path):
    schema_path = SCRIPTS_AI_DIR / "fire_smoke_video_manifest.schema.json"
    example_path = SCRIPTS_AI_DIR / "fire_smoke_video_manifest.example.json"
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    example = json.loads(example_path.read_text(encoding="utf-8"))

    assert schema["$schema"].startswith("https://json-schema.org/")
    assert example["example_only"] is True

    # Reject example manifest by default (never treat placeholders as real evaluation data)
    with pytest.raises(v5f.ManifestValidationError, match="illustrative placeholder"):
        v5f.validate_video_manifest(example_path, check_videos=False)

    # Structural validation succeeds only when allow_placeholder=True and check_videos=False
    rep = v5f.validate_video_manifest(
        example_path,
        expected_split="calibration",
        check_videos=False,
        allow_placeholder=True,
    )
    assert rep["valid"] is True
    assert rep["clip_count"] == 3


def test_manifest_missing_corrupt_invalid_timestamps_overlapping_and_leakage(tmp_path: Path):
    vid_ok = _write_synthetic_avi(tmp_path / "ok.avi", fps=10.0, duration_seconds=6.0)
    vid_corrupt = tmp_path / "corrupt.avi"
    vid_corrupt.write_bytes(b"NOT_A_VALID_VIDEO_FILE_BYTES")

    # 1. Invalid manifest JSON
    bad_json = tmp_path / "bad.json"
    bad_json.write_text("{broken json", encoding="utf-8")
    with pytest.raises(v5f.ManifestValidationError, match="Invalid JSON"):
        v5f.validate_video_manifest(bad_json)

    # 2. Missing video file
    m_missing = _make_manifest(
        tmp_path / "m_missing.json",
        videos=[
            _video_entry(
                "C_MISS",
                str(tmp_path / "does_not_exist.avi"),
                source_recording_id="REC_1",
                scene_category="negative",
            )
        ],
    )
    with pytest.raises(FileNotFoundError, match="Missing video"):
        v5f.validate_video_manifest(m_missing)

    # 3. Corrupt / unreadable video
    m_corrupt = _make_manifest(
        tmp_path / "m_corrupt.json",
        videos=[
            _video_entry(
                "C_CORRUPT",
                str(vid_corrupt),
                source_recording_id="REC_2",
                scene_category="negative",
            )
        ],
    )
    with pytest.raises(v5f.CorruptVideoError, match="Corrupt or unreadable"):
        v5f.validate_video_manifest(m_corrupt)

    # 4. Missing annotation on positive video & invalid event on negative video
    m_no_ann = _make_manifest(
        tmp_path / "m_no_ann.json",
        videos=[
            _video_entry(
                "C_POS_EMPTY",
                str(vid_ok),
                source_recording_id="REC_3",
                scene_category="fire",
                gt_events=[],
            )
        ],
    )
    with pytest.raises(v5f.ManifestValidationError, match="missing ground_truth_events"):
        v5f.validate_video_manifest(m_no_ann, check_videos=False)

    m_neg_with_gt = _make_manifest(
        tmp_path / "m_neg_gt.json",
        videos=[
            _video_entry(
                "C_NEG_GT",
                str(vid_ok),
                source_recording_id="REC_4",
                scene_category="negative",
                gt_events=[
                    {"event_id": "E1", "class_name": "smoke", "start_seconds": 1.0, "end_seconds": 3.0, "review_status": "reviewed"}
                ],
            )
        ],
    )
    with pytest.raises(v5f.ManifestValidationError, match="negative"):
        v5f.validate_video_manifest(m_neg_with_gt, check_videos=False)

    # 5. Invalid event timestamps (end <= start and end > duration)
    m_bad_ts = _make_manifest(
        tmp_path / "m_bad_ts.json",
        videos=[
            _video_entry(
                "C_BAD_TS",
                str(vid_ok),
                source_recording_id="REC_5",
                scene_category="fire",
                duration_seconds=6.0,
                gt_events=[
                    {"event_id": "E_REV", "class_name": "fire", "start_seconds": 4.0, "end_seconds": 2.0, "review_status": "reviewed"}
                ],
            )
        ],
    )
    with pytest.raises(v5f.ManifestValidationError, match="invalid timestamps"):
        v5f.validate_video_manifest(m_bad_ts, check_videos=False)

    # 6. Overlapping same-class events rejected; overlapping cross-class (fire + smoke) allowed
    m_same_overlap = _make_manifest(
        tmp_path / "m_overlap.json",
        videos=[
            _video_entry(
                "C_OVLP",
                str(vid_ok),
                source_recording_id="REC_6",
                scene_category="fire",
                gt_events=[
                    {"event_id": "E_A", "class_name": "fire", "start_seconds": 1.0, "end_seconds": 3.5, "review_status": "reviewed"},
                    {"event_id": "E_B", "class_name": "fire", "start_seconds": 3.0, "end_seconds": 5.0, "review_status": "reviewed"},
                ],
            )
        ],
    )
    with pytest.raises(v5f.ManifestValidationError, match="overlapping same-class"):
        v5f.validate_video_manifest(m_same_overlap, check_videos=False)

    m_cross_overlap = _make_manifest(
        tmp_path / "m_both_ok.json",
        videos=[
            _video_entry(
                "C_BOTH_OK",
                str(vid_ok),
                source_recording_id="REC_7",
                scene_category="both",
                gt_events=[
                    {"event_id": "E_S", "class_name": "smoke", "start_seconds": 0.5, "end_seconds": 5.0, "review_status": "verified"},
                    {"event_id": "E_F", "class_name": "fire", "start_seconds": 2.0, "end_seconds": 4.5, "review_status": "verified"},
                ],
            )
        ],
    )
    assert v5f.validate_video_manifest(m_cross_overlap, check_videos=False)["valid"] is True

    # 7. Cross-manifest data leakage detection (shared source_recording_id / source_group_id / video_sha256)
    vid_cal = _write_synthetic_avi(tmp_path / "cal.avi", fps=10.0, duration_seconds=6.0)
    vid_test = _write_synthetic_avi(tmp_path / "test.avi", fps=10.0, duration_seconds=6.0)
    m_cal = _make_manifest(
        tmp_path / "cal_manifest.json",
        split="calibration",
        videos=[_video_entry("CAL_1", str(vid_cal), source_recording_id="SHARED_INCIDENT", split="calibration", scene_category="negative")],
    )
    m_test = _make_manifest(
        tmp_path / "test_manifest.json",
        split="test",
        videos=[_video_entry("TEST_1", str(vid_test), source_recording_id="SHARED_INCIDENT", split="test", scene_category="negative")],
    )
    with pytest.raises(v5f.DataLeakageError, match="SHARED_INCIDENT"):
        v5f.validate_video_manifest(m_test, expected_split="test", other_manifest_path=m_cal)


def test_deterministic_sampling_and_video_timestamp_handling(monkeypatch, tmp_path: Path):
    vid = _write_synthetic_avi(tmp_path / "sample.avi", fps=10.0, duration_seconds=5.0)
    _install_mock_ort_video(monkeypatch, fire_frames={10, 20, 30})
    import onnxruntime as ort

    sess = ort.InferenceSession("dummy.onnx", providers=["CPUExecutionProvider"])
    entry = _video_entry("C_SAMP", str(vid), source_recording_id="REC_SAMP", duration_seconds=5.0, fps=10.0)

    r1 = v5f.decode_and_infer_video(entry, ort_session=sess, input_name="images", sample_fps=2.0)
    r2 = v5f.decode_and_infer_video(entry, ort_session=sess, input_name="images", sample_fps=2.0)
    ts1 = [sf["timestamp_s"] for sf in r1["sampled_frames"]]
    ts2 = [sf["timestamp_s"] for sf in r2["sampled_frames"]]
    assert ts1 == ts2
    assert len(ts1) == 10  # 5.0s at 2.0 FPS -> [0.0, 0.5, ..., 4.5]
    assert ts1[0] == 0.0 and ts1[1] == pytest.approx(0.5)

    # Verify timestamp helper fallback when container POS_MSEC does not advance
    t0, p0 = v5f._extract_frame_timestamp_s(0, 10.0, 0.0, None)
    t1, p1 = v5f._extract_frame_timestamp_s(5, 10.0, 0.0, p0)
    t2, p2 = v5f._extract_frame_timestamp_s(10, 10.0, 1000.0, p1)
    assert t0 == 0.0
    assert t1 == pytest.approx(0.5)
    assert t2 == pytest.approx(1.0) and p2 == 1000.0


def test_temporal_aggregation_metrics_fragmentation_latency_and_recovery():
    # Helper to construct sampled frames cleanly at 1.0 FPS over 30s (t = 0..29)
    def _frames(fire_at: set[int], smoke_at: set[int], total_s: int = 30) -> list[dict]:
        out = []
        for t in range(total_s):
            dets = []
            if t in fire_at:
                dets.append({"class_id": 0, "class_name": "fire", "confidence": 0.85, "bbox": {"x1": 0.2, "y1": 0.2, "x2": 0.4, "y2": 0.4}})
            if t in smoke_at:
                dets.append({"class_id": 1, "class_name": "smoke", "confidence": 0.78, "bbox": {"x1": 0.5, "y1": 0.1, "x2": 0.8, "y2": 0.5}})
            out.append({"sample_index": t, "source_frame_index": t * 10, "timestamp_s": float(t), "orig_width": 64, "orig_height": 48, "detections": dets})
        return out

    # Case 1: Consecutive rule (min_consecutive=2) + allowed temporal gap (max_gap_seconds=2.0, clearing=2):
    # - Isolated single detection at t=2 must NOT trigger.
    # - Fire GT [5.0, 18.0]: raw onset at t=6, confirmed at t=7 (latency=2.0s), 1-sec gap at t=10 tolerated,
    #   ends at t=17, clears after 3 empty secs at t=20 (gap 20-17=3.0 > 2.0 and empty_streak=3>=2 -> recovery = 20-18 = 2.0s).
    # - Smoke fragmented into two triggers inside 1 GT smoke [4.0, 26.0] -> fragmentation = 1.
    cfg = v5f.TemporalAggregationConfig(
        sample_fps=1.0,
        min_consecutive_detections=2,
        max_gap_seconds=2.0,
        max_gap_frames=0,
        event_clearing_frames=2,
    )
    pos_clip = {
        "clip_id": "CLIP_POS",
        "video_path": "/tmp/pos.avi",
        "scene_category": "both",
        "effective_duration_seconds": 30.0,
        "capture_conditions": {"lighting": "day"},
        "ground_truth_events": [
            {"event_id": "GT_F1", "class_name": "fire", "start_seconds": 5.0, "end_seconds": 18.0, "review_status": "verified"},
            {"event_id": "GT_S1", "class_name": "smoke", "start_seconds": 4.0, "end_seconds": 26.0, "review_status": "verified"},
        ],
        "sampled_frames": _frames(
            fire_at={2, 6, 7, 8, 9, 11, 12, 17},  # t=17 has gap 5s from t=12? Wait 17-12=5s>2s! Keep consecutive/gap<=2s -> 11,12,14,15,17
            smoke_at={5, 6, 7, 15, 16, 17},
            total_s=30,
        ),
    }
    # Fix fire_at so gap stays <=2.0s through t=17: empty at 10 (1s), 13 (1s), 16 (1s) -> never clears until t=20!
    pos_clip["sampled_frames"] = _frames(
        fire_at={2, 6, 7, 8, 9, 11, 12, 14, 15, 17},
        smoke_at={5, 6, 7, 15, 16, 17},
        total_s=30,
    )

    # Case 2: Negative steam video (3600s equivalent scaled: 180s = 0.05h) with 1 false smoke alarm -> 20.0 FA/hr
    neg_frames = _frames(fire_at=set(), smoke_at={40, 41, 42}, total_s=180)
    neg_clip = {
        "clip_id": "CLIP_NEG",
        "video_path": "/tmp/neg.avi",
        "scene_category": "hard_negative",
        "effective_duration_seconds": 180.0,
        "capture_conditions": {"hard_negative_type": "steam"},
        "ground_truth_events": [],
        "sampled_frames": neg_frames,
    }

    ev = v5f.evaluate_video_validation([pos_clip, neg_clip], config=cfg)

    # Fire: 1/1 detected, 0 FP, latency = 7.0 - 5.0 = 2.0s, time_to_1st_det = 6.0 - 5.0 = 1.0s, recovery = 20.0 - 18.0 = 2.0s
    f_ev = ev["event_metrics"]["per_class"]["fire"]
    assert f_ev["gt_event_count"] == 1
    assert f_ev["correctly_detected_events"] == 1
    assert f_ev["false_predicted_events"] == 0
    assert f_ev["event_f1"] == 1.0

    f_tmp = ev["temporal_metrics"]["per_class"]["fire"]
    assert f_tmp["detection_latency_from_onset_s"]["mean"] == pytest.approx(2.0)
    assert f_tmp["time_to_first_correct_detection_s"]["mean"] == pytest.approx(1.0)
    assert f_tmp["recovery_time_after_event_end_s"]["mean"] == pytest.approx(2.0)
    assert f_tmp["temporal_gaps_during_gt_events"]["empty_sample_frames_after_first_detection"] == 4  # t=10,13,16,18

    # Smoke: 1/1 GT detected, 2 overlapping preds -> fragmentation == 1, plus 1 false alarm in negative clip
    s_ev = ev["event_metrics"]["per_class"]["smoke"]
    assert s_ev["correctly_detected_events"] == 1
    assert s_ev["false_predicted_events"] == 1
    s_tmp = ev["temporal_metrics"]["per_class"]["smoke"]
    assert s_tmp["alert_fragmentation_repeated_alerts"] == 1

    # False alarm rate: 1 smoke false alarm in 180s (0.05h) negative video -> 20.0 FA/hr
    fa_ov = ev["false_alarm_report"]["overall"]
    assert fa_ov["negative_video_hours"] == pytest.approx(0.05)
    assert fa_ov["false_alarms_per_hour_negative_video"] == pytest.approx(20.0)
    assert ev["false_alarm_report"]["hard_negative_breakdown"]["steam"]["false_smoke_alarms"] == 1


def test_window_aggregation_cooldown_and_model_preflight_guards(monkeypatch, tmp_path: Path):
    # Verify sliding window aggregation & alert cooldown
    frames = [
        {"sample_index": i, "source_frame_index": i * 5, "timestamp_s": float(i), "orig_width": 64, "orig_height": 48,
         "detections": [{"class_id": 0, "class_name": "fire", "confidence": 0.9, "bbox": {"x1": 0.1, "y1": 0.1, "x2": 0.3, "y2": 0.3}}] if i in {1, 3, 20, 22} else []}
        for i in range(30)
    ]
    wcfg = v5f.TemporalAggregationConfig(
        sample_fps=1.0,
        min_consecutive_detections=5,  # consecutive alone won't trigger
        window_size_seconds=3.0,
        min_detections_in_window=2,    # 2 hits within 3s triggers at t=3 and t=22
        max_gap_seconds=1.0,
        event_clearing_frames=1,
        cooldown_seconds=25.0,         # t=22 within 25s of t=3 -> suppressed by cooldown
    )
    preds = v5f.aggregate_temporal_events(frames, clip_id="WIN", config=wcfg)["fire"]
    assert len(preds) == 2
    assert preds[0]["trigger_time_s"] == 3.0 and preds[0]["alert_emitted"] is True
    assert preds[1]["trigger_time_s"] == 22.0 and preds[1]["suppressed_by_cooldown"] is True

    # Verify ONNX SHA mismatch, non-CPU provider rejection, and NaN finite output guard
    vid = _write_synthetic_avi(tmp_path / "c.avi", fps=10.0, duration_seconds=2.0)
    manifest = _make_manifest(
        tmp_path / "m.json",
        split="calibration",
        videos=[_video_entry("C1", str(vid), source_recording_id="R1", scene_category="negative")],
    )
    onnx_bytes = b"phase5f-onnx-bytes"
    onnx_sha = _sha256_bytes(onnx_bytes)
    onnx_path = tmp_path / "model.onnx"
    onnx_path.write_bytes(onnx_bytes)

    _install_mock_ort_video(monkeypatch)
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        v5f.run_video_validation(manifest_path=manifest, onnx_model=onnx_path, expected_sha256="a" * 64, dry_run=True)

    _install_mock_ort_video(
        monkeypatch,
        available_providers=["CUDAExecutionProvider", "CPUExecutionProvider"],
        active_providers=["CUDAExecutionProvider", "CPUExecutionProvider"],
    )
    with pytest.raises(Exception, match="CPUExecutionProvider"):
        v5f.run_video_validation(manifest_path=manifest, onnx_model=onnx_path, expected_sha256=onnx_sha, dry_run=True)

    # NaN on video inference frame (call_idx == 1, right after verify call_idx == 0)
    _install_mock_ort_video(monkeypatch, nan_on_call=1)
    with pytest.raises(ValueError, match="Non-finite"):
        v5f.run_video_validation(
            manifest_path=manifest,
            onnx_model=onnx_path,
            output_dir=tmp_path / "out_nan",
            expected_sha256=onnx_sha,
            intra_threads=1,
            save_previews=False,
        )


def test_end_to_end_calibration_sweep_test_guard_reports_and_sha256(monkeypatch, tmp_path: Path):
    vid_pos = _write_synthetic_avi(tmp_path / "cal" / "pos.avi", fps=10.0, duration_seconds=6.0)
    vid_neg = _write_synthetic_avi(tmp_path / "cal" / "neg.avi", fps=10.0, duration_seconds=6.0)
    vid_test = _write_synthetic_avi(tmp_path / "test" / "test_neg.avi", fps=10.0, duration_seconds=4.0)

    m_cal = _make_manifest(
        tmp_path / "cal_manifest.json",
        split="calibration",
        videos=[
            _video_entry(
                "CAL_FIRE",
                str(vid_pos),
                source_recording_id="REC_CAL_1",
                split="calibration",
                scene_category="fire",
                duration_seconds=6.0,
                gt_events=[
                    {"event_id": "EV_CAL_1", "class_name": "fire", "start_seconds": 1.0, "end_seconds": 4.5, "review_status": "verified"}
                ],
            ),
            _video_entry(
                "CAL_NEG",
                str(vid_neg),
                source_recording_id="REC_CAL_2",
                split="calibration",
                scene_category="hard_negative",
                duration_seconds=6.0,
                capture_conditions={"hard_negative_type": "fog"},
            ),
        ],
    )
    m_test = _make_manifest(
        tmp_path / "test_manifest.json",
        split="test",
        videos=[
            _video_entry(
                "TEST_NEG",
                str(vid_test),
                source_recording_id="REC_TEST_1",
                split="test",
                scene_category="negative",
                duration_seconds=4.0,
            )
        ],
    )

    onnx_bytes = b"phase5f-verified-onnx"
    onnx_sha = _sha256_bytes(onnx_bytes)
    onnx_path = tmp_path / "fire_smoke_yolo26n_fp32_640.onnx"
    onnx_path.write_bytes(onnx_bytes)

    # Fire frames correspond to frame indices [10..40] in CAL_FIRE (t=1.0s..4.0s)
    _install_mock_ort_video(monkeypatch, fire_frames=set(range(10, 45)))

    # 1. Calibration sweep MUST be refused on 'test' split
    with pytest.raises(v5f.DataLeakageError, match="forbidden on the held-out 'test' split"):
        v5f.run_video_validation(
            manifest_path=m_test,
            onnx_model=onnx_path,
            output_dir=tmp_path / "out_illegal_sweep",
            split="test",
            other_manifest_path=m_cal,
            expected_sha256=onnx_sha,
            calibration_sweep=True,
        )

    # 2. Run calibration with sweep enabled + visual evidence generation
    out_cal = tmp_path / "out_cal"
    summary = v5f.run_video_validation(
        manifest_path=m_cal,
        onnx_model=onnx_path,
        output_dir=out_cal,
        split="calibration",
        other_manifest_path=m_test,
        expected_sha256=onnx_sha,
        intra_threads=1,
        temporal_config=v5f.TemporalAggregationConfig(sample_fps=1.0, min_consecutive_detections=2, max_gap_seconds=1.0),
        calibration_sweep=True,
        sweep_fps=(0.5, 1.0),
        sweep_conf=(0.25, 0.50),
        sweep_min_consec=(1, 2),
        sweep_max_gap=(1.0,),
        save_previews=True,
    )
    assert summary["status"] == "completed"
    assert summary["onnx_unmodified_post_run"] is True
    assert onnx_path.read_bytes() == onnx_bytes
    assert len(summary["calibration_sweep"]) == 8  # 2 fps x 2 conf x 2 min_consec x 1 gap

    required_files = (
        "video_validation_summary.json",
        "frame_detections.csv",
        "predicted_events.json",
        "event_metrics.json",
        "temporal_metrics.json",
        "false_alarm_report.json",
        "runtime_benchmark.json",
        "validation_report.md",
        "manifest_validation.json",
        "SHA256SUMS.txt",
    )
    for fname in required_files:
        assert (out_cal / fname).is_file(), f"Missing {fname}"
    assert (out_cal / "evidence" / "timeline_comparison.png").is_file()

    # Check frame_detections.csv contents & SHA256SUMS.txt integrity
    with (out_cal / "frame_detections.csv").open("r", encoding="utf-8") as fh:
        csv_rows = list(csv.DictReader(fh))
    assert len(csv_rows) == 12  # 6 frames cal_fire + 6 frames cal_neg at 1.0 FPS
    for line in (out_cal / "SHA256SUMS.txt").read_text(encoding="utf-8").strip().splitlines():
        rec_sha, rel = line.split("  ", 1)
        assert hashlib.sha256((out_cal / rel).read_bytes()).hexdigest() == rec_sha
