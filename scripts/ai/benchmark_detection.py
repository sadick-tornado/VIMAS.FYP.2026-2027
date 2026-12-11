"""Controlled CPU benchmarking for VIMAS general + Fire & Smoke dual-model inference.

Measures separately:
  A. General YOLO only
  B. Fire & Smoke only
  C. Both models running together (with configurable fire_smoke_every_n)

Reports loading time, warm-up time, average/median/P95 latency, FPS, CPU %, and RAM RSS.
Supports bounded multi-camera simulation (1, 2, 4 cameras) using recorded frames.
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import platform
import sys
import time
from typing import Any, Callable

import cv2
import numpy as np
import psutil

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

IMAGE_EXTENSIONS = frozenset({".jpg", ".jpeg", ".png", ".bmp", ".webp"})


def summarize_latencies(
    latencies_ms: list[float],
    *,
    wall_seconds: float,
    load_time_ms: float,
    warmup_time_ms: float,
    cpu_percent: float,
    rss_mb: float,
) -> dict[str, Any]:
    """Compute bounded summary statistics from measured per-frame latencies."""
    if not latencies_ms:
        raise ValueError("latencies_ms must contain at least one measurement")
    arr = np.asarray(latencies_ms, dtype=np.float64)
    fps = len(latencies_ms) / wall_seconds if wall_seconds > 0 else 0.0
    return {
        "frames_processed": len(latencies_ms),
        "wall_seconds": round(wall_seconds, 4),
        "load_time_ms": round(load_time_ms, 2),
        "warmup_time_ms": round(warmup_time_ms, 2),
        "avg_latency_ms": round(float(np.mean(arr)), 2),
        "median_latency_ms": round(float(np.median(arr)), 2),
        "p95_latency_ms": round(float(np.percentile(arr, 95)), 2),
        "fps": round(fps, 2),
        "cpu_percent": round(cpu_percent, 2),
        "ram_rss_mb": round(rss_mb, 2),
    }


def load_frames_from_source(source: str | Path, *, max_frames: int = 30) -> list[np.ndarray]:
    """Load up to max_frames from a video file or directory of images."""
    path = Path(source).expanduser().resolve()
    frames: list[np.ndarray] = []
    if path.is_dir():
        for img_path in sorted(path.rglob("*")):
            if img_path.is_file() and img_path.suffix.lower() in IMAGE_EXTENSIONS:
                img = cv2.imread(str(img_path))
                if img is not None:
                    frames.append(img)
                    if len(frames) >= max_frames:
                        break
    elif path.is_file():
        cap = cv2.VideoCapture(str(path))
        try:
            while len(frames) < max_frames:
                ok, frame = cap.read()
                if not ok or frame is None:
                    break
                frames.append(frame)
        finally:
            cap.release()
    else:
        raise FileNotFoundError(f"Benchmark source does not exist: {path}")

    if not frames:
        raise ValueError(f"No readable frames found in benchmark source: {path}")
    return frames


def run_benchmark_loop(
    frames: list[np.ndarray],
    infer_fn: Callable[[np.ndarray, int], Any],
    *,
    load_time_ms: float = 0.0,
    warmup_frames: int = 2,
    cameras: int = 1,
    max_seconds: float = 30.0,
) -> dict[str, Any]:
    """Run a bounded single- or multi-camera benchmark loop over provided frames."""
    if cameras < 1:
        raise ValueError("cameras must be >= 1")
    if not frames:
        raise ValueError("frames cannot be empty")

    proc = psutil.Process(os.getpid())

    # Warm-up
    t_warm0 = time.perf_counter()
    for idx in range(min(warmup_frames, len(frames))):
        infer_fn(frames[idx], idx)
    warmup_time_ms = (time.perf_counter() - t_warm0) * 1000.0

    proc.cpu_percent(interval=None)
    t_start = time.perf_counter()

    def _camera_worker(cam_idx: int) -> list[float]:
        lats: list[float] = []
        for step, frame in enumerate(frames):
            if (time.perf_counter() - t_start) >= max_seconds:
                break
            t0 = time.perf_counter()
            infer_fn(frame, step + cam_idx)
            lats.append((time.perf_counter() - t0) * 1000.0)
        return lats

    all_latencies: list[float] = []
    if cameras == 1:
        all_latencies = _camera_worker(0)
    else:
        with ThreadPoolExecutor(max_workers=cameras) as pool:
            futures = [pool.submit(_camera_worker, c) for c in range(cameras)]
            for fut in futures:
                all_latencies.extend(fut.result())

    wall_seconds = time.perf_counter() - t_start
    cpu_pct = proc.cpu_percent(interval=None)
    rss_mb = proc.memory_info().rss / (1024 * 1024)

    summary = summarize_latencies(
        all_latencies,
        wall_seconds=wall_seconds,
        load_time_ms=load_time_ms,
        warmup_time_ms=warmup_time_ms,
        cpu_percent=cpu_pct,
        rss_mb=rss_mb,
    )
    summary["cameras_simulated"] = cameras
    return summary


def benchmark_models(
    frames: list[np.ndarray],
    *,
    general_weights: str | Path | None = None,
    fire_smoke_weights: str | Path | None = None,
    general_imgsz: int = 640,
    fire_smoke_imgsz: int = 640,
    fire_smoke_every_n: int = 2,
    cameras: int = 1,
    max_seconds: float = 30.0,
) -> dict[str, Any]:
    """Benchmark A (general only), B (fire_smoke only), and C (combined)."""
    from app.services.ai.fire_smoke import FireSmokeDetector
    from app.services.ai.yolo import YOLODetectionModel

    report: dict[str, Any] = {
        "hardware": {
            "platform": platform.platform(),
            "cpu_count_logical": os.cpu_count(),
            "ram_total_gb": round(psutil.virtual_memory().total / (1024 ** 3), 2),
        },
        "config": {
            "frames_in_pool": len(frames),
            "cameras": cameras,
            "general_imgsz": general_imgsz,
            "fire_smoke_imgsz": fire_smoke_imgsz,
            "fire_smoke_every_n": fire_smoke_every_n,
            "max_seconds": max_seconds,
        },
        "modes": {},
    }

    general_detector: YOLODetectionModel | None = None
    fire_detector: FireSmokeDetector | None = None
    general_load_ms = 0.0
    fire_load_ms = 0.0

    try:
        if general_weights is not None:
            t0 = time.perf_counter()
            general_detector = YOLODetectionModel(str(general_weights), device="cpu", image_size=general_imgsz)
            general_detector.load()
            general_load_ms = (time.perf_counter() - t0) * 1000.0
            report["modes"]["general_only"] = run_benchmark_loop(
                frames,
                lambda f, _i: general_detector.predict(f, image_size=general_imgsz),
                load_time_ms=general_load_ms,
                cameras=cameras,
                max_seconds=max_seconds,
            )

        if fire_smoke_weights is not None:
            t0 = time.perf_counter()
            fire_detector = FireSmokeDetector(str(fire_smoke_weights), device="cpu", image_size=fire_smoke_imgsz)
            fire_detector.load()
            fire_load_ms = (time.perf_counter() - t0) * 1000.0
            report["modes"]["fire_smoke_only"] = run_benchmark_loop(
                frames,
                lambda f, _i: fire_detector.predict_frame(f),
                load_time_ms=fire_load_ms,
                cameras=cameras,
                max_seconds=max_seconds,
            )

        if general_detector is not None and fire_detector is not None:
            every_n = max(1, int(fire_smoke_every_n))

            def _combined(frame: np.ndarray, idx: int) -> None:
                general_detector.predict(frame, image_size=general_imgsz)
                if idx % every_n == 0:
                    fire_detector.predict_frame(frame)

            report["modes"]["combined"] = run_benchmark_loop(
                frames,
                _combined,
                load_time_ms=general_load_ms + fire_load_ms,
                cameras=cameras,
                max_seconds=max_seconds,
            )
    finally:
        if general_detector is not None:
            general_detector.unload()
        if fire_detector is not None:
            fire_detector.unload()

    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Benchmark VIMAS general + Fire & Smoke CPU inference.")
    parser.add_argument("--source", required=True, help="Recorded video file or directory of frames")
    parser.add_argument("--general-weights", default=str(REPO_ROOT / "models" / "weights" / "yolo26n.pt"))
    parser.add_argument("--fire-smoke-weights", default=None, help="Path to trained fire_smoke.pt or .onnx")
    parser.add_argument("--general-imgsz", type=int, default=640)
    parser.add_argument("--fire-smoke-imgsz", type=int, default=640)
    parser.add_argument("--fire-smoke-every-n", type=int, default=2)
    parser.add_argument("--cameras", type=int, default=1, help="Simulated camera count (e.g. 1, 2, 4)")
    parser.add_argument("--max-frames", type=int, default=30)
    parser.add_argument("--max-seconds", type=float, default=30.0)
    parser.add_argument("--json-out", default=None)
    args = parser.parse_args(argv)

    frames = load_frames_from_source(args.source, max_frames=args.max_frames)
    report = benchmark_models(
        frames,
        general_weights=args.general_weights,
        fire_smoke_weights=args.fire_smoke_weights,
        general_imgsz=args.general_imgsz,
        fire_smoke_imgsz=args.fire_smoke_imgsz,
        fire_smoke_every_n=args.fire_smoke_every_n,
        cameras=args.cameras,
        max_seconds=args.max_seconds,
    )
    print(json.dumps(report, indent=2))
    if args.json_out:
        out_path = Path(args.json_out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
