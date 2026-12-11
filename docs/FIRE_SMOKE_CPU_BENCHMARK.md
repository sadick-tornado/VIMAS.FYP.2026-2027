# VIMAS Fire & Smoke Export & CPU Benchmark Guide (Phase 5D–5E)

This document covers deployment format export (PyTorch FP32, ONNX FP32, optional ONNX INT8) and controlled CPU benchmarking on the Fedora target machine.

---

## 1. Model Export & ONNX Compatibility (Phase 5D)

Export a trained `fire_smoke.pt` checkpoint to ONNX using `scripts/ai/export_fire_smoke.py`:

```bash
PYTHONPATH=backend .venv/bin/python scripts/ai/export_fire_smoke.py \
  --weights models/weights/fire_smoke.pt \
  --imgsz 640 \
  --json-out /tmp/export_info.json
```

### Important Format & Runtime Notes
- **PyTorch FP32 (`.pt`)** remains the reference model.
- **ONNX Runtime is optional:** Normal VIMAS startup does **not** require `onnxruntime`. If an `.onnx` model is loaded when `onnxruntime` is missing, `YOLODetectionModel` / `FireSmokeDetector` raises `ModelDependencyError` cleanly.
- **Static ONNX `imgsz` behavior:** Statically exported ONNX models fix their spatial input dimensions (for example `[1, 3, 640, 640]` or `[1, 3, 416, 416]`). `YOLODetectionModel` inspects the ONNX input shape on load:
  - `FireSmokeDetector` syncs `image_size` to the static ONNX dimension (`static_image_size`).
  - Calling `YOLODetectionModel.predict(..., image_size=...)` with a conflicting size raises `ValueError` instead of failing silently.
- **INT8 Quantization:** Pass `--int8` only when `onnxruntime.quantization` is installed and validate accuracy before deploying.

---

## 2. Controlled CPU Benchmarking (Phase 5E)

Run `scripts/ai/benchmark_detection.py` on a bounded set of recorded frames (never against live production cameras without explicit permission):

```bash
PYTHONPATH=backend .venv/bin/python scripts/ai/benchmark_detection.py \
  --source /path/to/recorded_frames_or_video \
  --general-weights models/weights/yolo26n.pt \
  --fire-smoke-weights models/weights/fire_smoke.pt \
  --general-imgsz 640 \
  --fire-smoke-imgsz 640 \
  --fire-smoke-every-n 2 \
  --cameras 1 \
  --max-frames 30 \
  --max-seconds 30 \
  --json-out /tmp/cpu_benchmark_1cam.json
```

Run for `--cameras 1`, `--cameras 2`, and (if CPU/RAM headroom allows) `--cameras 4`, as well as varying `--fire-smoke-imgsz` (`416`, `640`) and `--fire-smoke-every-n` (`1`, `2`, `3`).

### Measured Metrics
- Mode A (`general_only`), Mode B (`fire_smoke_only`), Mode C (`combined`)
- Model loading time (`load_time_ms`) and warm-up time (`warmup_time_ms`)
- Average, Median, and P95 per-frame latency (`avg_latency_ms`, `median_latency_ms`, `p95_latency_ms`)
- Throughput (`fps`)
- Process CPU utilization (`cpu_percent`) and RAM RSS (`ram_rss_mb`)

---

## 3. Current Status

- Export, optional ONNX static-shape handling, and CPU benchmarking scripts are implemented and unit-tested.
- Actual CPU latency, FPS, and RAM measurements on `yolo26n.pt` + `fire_smoke.pt` remain **blocked** until `ultralytics` runtime dependencies and trained `fire_smoke.pt` weights are installed on the target host.
