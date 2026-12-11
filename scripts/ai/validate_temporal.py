"""Temporal consistency and false-alarm validation for Fire & Smoke detection.

Evaluates recorded video sequences for:
- Detection consistency across consecutive frames
- Flickering detections (positive <-> empty state transitions)
- Raw vs. temporally filtered false alarms per video and per camera-hour
- Time to first detection
- Resilience to unclear, blank, or disconnected frames

Preserves operator verification semantics: detections are never marked as
confirmed fire without human operator acknowledgement.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any

import cv2
import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))


def analyze_temporal_sequence(
    frame_detections: list[list[dict[str, Any]]],
    *,
    fps: float = 1.0,
    min_consecutive: int = 2,
    is_negative_video: bool = False,
) -> dict[str, Any]:
    """Compute temporal consistency, flicker, and false-alarm metrics from frame outputs."""
    if fps <= 0:
        raise ValueError("fps must be > 0")
    if min_consecutive < 1:
        raise ValueError("min_consecutive must be >= 1")

    total_frames = len(frame_detections)
    duration_seconds = total_frames / fps
    if total_frames == 0:
        return {
            "total_frames": 0,
            "duration_seconds": 0.0,
            "positive_frames": 0,
            "consistency_ratio": 0.0,
            "flicker_transitions": 0,
            "first_detection_frame": None,
            "time_to_first_detection_s": None,
            "first_filtered_trigger_frame": None,
            "time_to_filtered_trigger_s": None,
            "raw_trigger_events": 0,
            "filtered_trigger_events": 0,
            "false_alarms_per_camera_hour_raw": None,
            "false_alarms_per_camera_hour_filtered": None,
        }

    presence = [len(dets) > 0 for dets in frame_detections]
    positive_frames = sum(1 for p in presence if p)
    consistency_ratio = positive_frames / total_frames

    flicker_transitions = sum(1 for idx in range(1, total_frames) if presence[idx] != presence[idx - 1])

    first_det_frame = next((idx for idx, p in enumerate(presence) if p), None)
    time_to_first = (first_det_frame / fps) if first_det_frame is not None else None

    # Count rising-edge raw triggers vs temporally-filtered triggers (min_consecutive frames)
    raw_triggers = 0
    filtered_triggers = 0
    streak = 0
    in_filtered_episode = False
    first_filtered_frame: int | None = None

    for idx, p in enumerate(presence):
        prev = presence[idx - 1] if idx > 0 else False
        if p and not prev:
            raw_triggers += 1
        if p:
            streak += 1
            if streak >= min_consecutive and not in_filtered_episode:
                filtered_triggers += 1
                in_filtered_episode = True
                if first_filtered_frame is None:
                    first_filtered_frame = idx
        else:
            streak = 0
            in_filtered_episode = False

    hours = duration_seconds / 3600.0
    fa_raw_hr = (raw_triggers / hours) if (is_negative_video and hours > 0) else None
    fa_filt_hr = (filtered_triggers / hours) if (is_negative_video and hours > 0) else None

    return {
        "total_frames": total_frames,
        "fps_sampled": fps,
        "duration_seconds": round(duration_seconds, 2),
        "positive_frames": positive_frames,
        "consistency_ratio": round(consistency_ratio, 4),
        "flicker_transitions": flicker_transitions,
        "first_detection_frame": first_det_frame,
        "time_to_first_detection_s": round(time_to_first, 2) if time_to_first is not None else None,
        "min_consecutive_frames": min_consecutive,
        "first_filtered_trigger_frame": first_filtered_frame,
        "time_to_filtered_trigger_s": round(first_filtered_frame / fps, 2) if first_filtered_frame is not None else None,
        "raw_trigger_events": raw_triggers,
        "filtered_trigger_events": filtered_triggers,
        "is_negative_video": is_negative_video,
        "false_alarms_per_camera_hour_raw": round(fa_raw_hr, 2) if fa_raw_hr is not None else None,
        "false_alarms_per_camera_hour_filtered": round(fa_filt_hr, 2) if fa_filt_hr is not None else None,
        "operator_verification_required": True,
    }


def validate_video_temporal(
    model_path: str | Path,
    video_path: str | Path,
    *,
    sample_fps: float = 1.0,
    confidence_threshold: float = 0.35,
    image_size: int = 640,
    min_consecutive: int = 2,
    is_negative_video: bool = False,
    max_frames: int = 300,
) -> dict[str, Any]:
    """Run FireSmokeDetector over a recorded video and report temporal metrics."""
    from app.services.ai.fire_smoke import FireSmokeDetector

    vid = Path(video_path).expanduser().resolve()
    if not vid.is_file():
        raise FileNotFoundError(f"Video file does not exist: {vid}")

    detector = FireSmokeDetector(
        model_path,
        device="cpu",
        confidence_threshold=confidence_threshold,
        image_size=image_size,
    )
    detector.load()

    cap = cv2.VideoCapture(str(vid))
    if not cap.isOpened():
        detector.unload()
        raise RuntimeError(f"Could not open video file: {vid}")

    frame_detections: list[list[dict[str, Any]]] = []
    decode_failures = 0
    try:
        native_fps = float(cap.get(cv2.CAP_PROP_FPS) or 25.0)
        if native_fps <= 0:
            native_fps = 25.0
        stride = max(1, int(round(native_fps / sample_fps)))
        effective_fps = native_fps / stride

        frame_idx = 0
        while len(frame_detections) < max_frames:
            ok, frame = cap.read()
            if not ok:
                break
            if frame is None or frame.size == 0:
                decode_failures += 1
                frame_idx += 1
                continue
            if frame_idx % stride == 0:
                dets = detector.predict_frame(frame, confidence_threshold=confidence_threshold)
                frame_detections.append(dets)
            frame_idx += 1

        # Verify resilience to blank/unclear frames without raising unhandled errors
        blank_frame = np.zeros((240, 320, 3), dtype=np.uint8)
        blank_dets = detector.predict_frame(blank_frame)
    finally:
        cap.release()
        detector.unload()

    summary = analyze_temporal_sequence(
        frame_detections,
        fps=effective_fps,
        min_consecutive=min_consecutive,
        is_negative_video=is_negative_video,
    )
    summary["video_path"] = str(vid)
    summary["decode_failures"] = decode_failures
    summary["blank_frame_detections"] = len(blank_dets)
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Temporal & false-alarm validation on recorded videos.")
    parser.add_argument("--model", required=True, help="Path to trained fire_smoke.pt or .onnx")
    parser.add_argument("--video", required=True, help="Path to recorded test video")
    parser.add_argument("--sample-fps", type=float, default=1.0)
    parser.add_argument("--conf", type=float, default=0.35)
    parser.add_argument("--imgsz", type=int, default=640)
    parser.add_argument("--min-consecutive", type=int, default=2)
    parser.add_argument("--negative", action="store_true", help="Mark video as negative/hard-negative")
    parser.add_argument("--max-frames", type=int, default=300)
    parser.add_argument("--json-out", default=None)
    args = parser.parse_args(argv)

    result = validate_video_temporal(
        args.model,
        args.video,
        sample_fps=args.sample_fps,
        confidence_threshold=args.conf,
        image_size=args.imgsz,
        min_consecutive=args.min_consecutive,
        is_negative_video=args.negative,
        max_frames=args.max_frames,
    )
    print(json.dumps(result, indent=2))
    if args.json_out:
        out_path = Path(args.json_out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(result, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
