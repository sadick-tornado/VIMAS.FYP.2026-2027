# VIMAS Fire & Smoke FP32 ONNX CPU Benchmarking Guide (Phase 5E)

This document specifies the reproducible Phase 5E CPU benchmarking methodology, VIMAS inference-interface compatibility analysis, isolated dependency setup, CLI commands, and output schema for evaluating the verified FP32 static ONNX Fire & Smoke detector on the local Fedora host.

---

## 1. Verified ONNX Artifact & Local Dataset

- **ONNX Artifact Path (Fedora):** `/home/sadickgalole/vimas-benchmarks/phase5e/fire_smoke_yolo26n_fp32_640.onnx`
- **Source Provenance (Drive):** `MyDrive/VIMAS/runs/fire_smoke/vimas_fire_smoke_yolo26n_grouped_20261203_030150/export/onnx/fire_smoke_yolo26n_fp32_640.onnx` *(Phase 5D validated: 60/60 detections matched against PyTorch on 32 deterministic validation images)*
- **Pinned SHA-256:** `b9c6421f5666ce9f1664dc1d304f47d3be859552df87332226b99baa9deeffa9`
- **Input Specification:** Static `[1, 3, 640, 640]`, `tensor(float)` (`FP32`), `batch=1`, no quantization
- **Runtime Target:** ONNX Runtime `CPUExecutionProvider` only (`ORT_ENABLE_ALL` graph optimization)
- **Local Grouped Dataset:** `/home/sadickgalole/datasets/dfire_grouped` (`val` split **only** — held-out `test` split is never touched)

> **Production Isolation Rule:** Do **not** copy `fire_smoke_yolo26n_fp32_640.onnx` or `fire_smoke.pt` into `models/weights/`, and do **not** alter `models/weights/yolo26n.pt` or active database `ModelConfig` entries during Phase 5E.

---

## 2. Three Distinct Measurement Tiers (Honest FPS Reporting)

`scripts/ai/benchmark_fire_smoke_cpu.py` strictly separates three latency regimes and **never** equates raw ONNX graph execution speed with end-to-end or live VIMAS monitoring FPS:

1. **Tier 1 — Raw ONNX Runtime Graph Inference (`raw_ort_graph`):**
   - Pre-decodes and pre-letterboxes images into contiguous `float32` `[1, 3, 640, 640]` tensors in RAM before timing starts.
   - Times `ort.InferenceSession.run()` per image using `time.perf_counter_ns()`.
   - Measures pure neural-network operator execution without image resize, padding, channel transpose, or box postprocessing.
2. **Tier 2 — Full CPU Detection Pipeline (`end_to_end_cpu_pipeline`) *(Primary Standalone Metric)*:**
   - Starts from in-memory BGR `uint8` OpenCV frames `(H, W, 3)` (matching frames delivered by `OpenCVCameraSource` in RAM; one-time disk JPEG decode I/O is timed and reported separately in `disk_image_decode_io`).
   - Times per frame:
     1. Square `640x640` letterbox resize + `(114, 114, 114)` padding (`rect=False`)
     2. BGR-to-RGB conversion, HWC-to-CHW transpose, and contiguous `float32 / 255.0` scaling
     3. `CPUExecutionProvider` `session.run()`
     4. Confidence filtering (`conf=0.25`), NMS if non-end2end (`iou=0.60`, `max_det=300`), coordinate unpadding/rescaling to `(orig_h, orig_w)`, and normalized `[0, 1]` VIMAS detection dictionary construction.
3. **Tier 3 — Optional VIMAS `FireSmokeDetector` Interface (`vimas_interface`):**
   - Optional comparison against `app.services.ai.fire_smoke.FireSmokeDetector(onnx_path, device="cpu", confidence_threshold=0.25, iou_threshold=0.60, image_size=640)` calling `detector.predict_frame(frame)`.
   - Executed automatically when both VIMAS backend dependencies (`pydantic`, `pydantic-settings`, `sqlalchemy`, etc.) and `ultralytics` are present.
   - If optional backend/vision dependencies (such as `pydantic` or `ultralytics`) are unavailable in `~/.venvs/vimas-phase5e-bench`, Tier 3 is recorded as `status="skipped"` (with `missing_module`, `reason`, and setup instructions) while Tier 1 (`raw_ort_graph`) and Tier 2 (`end_to_end_cpu_pipeline`) still run and save full JSON/CSV/Markdown reports.
   - Pass `--skip-vimas-interface` to skip Tier 3 upfront without attempting backend imports, or `--require-vimas-interface` if a workflow explicitly requires Tier 3 to fail on missing backend dependencies. Real non-dependency `FireSmokeDetector` load/inference errors always raise and are never hidden as skips.

> **Why Standalone Detector FPS != Full VIMAS Camera Monitoring FPS:** In live production (`MonitoringService`), the CPU simultaneously runs RTSP/video H.264 decoding, general object detection (`yolo26n.pt` every `frame_interval=1.0s`), Fire & Smoke detection (every `fire_smoke_interval=2.0s`), rule/polygon zone evaluation, centroid tracking, event clip buffering, and MJPEG stream encoding.

---

## 3. VIMAS Inference Architecture Compatibility Findings

Inspection of `YOLODetectionModel` (`backend/app/services/ai/yolo.py`), `FireSmokeDetector` (`backend/app/services/ai/fire_smoke.py`), `MonitoringService` (`backend/app/services/monitoring/manager.py`), `backend/app/api/routes/models.py`, and `backend/pyproject.toml` confirmed:

1. **Conditional `.onnx` Support via Ultralytics Wrapper:**
   - `YOLODetectionModel.load()` detects `.onnx` paths, uses `onnxruntime.InferenceSession(..., providers=["CPUExecutionProvider"])` to inspect `[1, 3, 640, 640]` and lock `static_image_size = 640` (propagated to `FireSmokeDetector.image_size`), and then delegates inference to `ultralytics.YOLO(selected_path, task="detect")`.
2. **Current Limitations Identified (Unmodified in Phase 5E):**
   - **Mandatory `ultralytics` + `torch` Dependency:** Even for `.onnx` weights, `YOLODetectionModel.load()` unconditionally executes `from ultralytics import YOLO`, pulling PyTorch CPU libraries (~800 MB+ wheel footprint and higher RSS) instead of running directly through lightweight `onnxruntime`.
   - **No Intra/Inter-Op Thread Control:** `YOLODetectionModel` discards its shape-probe `ort.InferenceSession` and relies on Ultralytics `AutoBackend`'s internal ORT session, exposing no `intra_op_num_threads` or `inter_op_num_threads` controls to `MonitoringService`.
   - **Packaging & Python Version Gap:** `backend/pyproject.toml` optional `vision` extra lists `ultralytics` + `numpy` without `onnxruntime`. Additionally, the local repository `.venv` uses Python `3.15.2`, whereas prebuilt `onnxruntime` / `torch` wheels target Python `<= 3.12/3.13` (Fedora provides `/usr/bin/python3.12` out of the box).
   - **Model Registration Route (`backend/app/api/routes/models.py`):** `validate_weights()` calls `YOLO(str(path))` without `task="detect"` and does not validate `onnxruntime` presence or canonical `{0: "fire", 1: "smoke"}` class IDs for `role="fire_smoke"`.
3. **Phase 5G Integration Requirements:**
   - Add a direct `onnxruntime` CPU execution backend in `YOLODetectionModel` / `FireSmokeDetector` with explicit `CPUExecutionProvider` and configurable `intra_op_num_threads` / `inter_op_num_threads` (eliminating any `torch` requirement for ONNX deployment).
   - Update `/api/models` weight validation for `.onnx` models (`task="detect"` / direct ORT metadata validation + `fire_smoke` class enforcement).
   - Budget `intra_op_num_threads` alongside `frame_interval` and `fire_smoke_interval` for dual-model CPU monitoring.

---

## 4. Methodology, Sample Design & CPU Thread Plan

- **Deterministic 96-Image `val` Sample:**
  - Evenly spaced across sorted stems in `/home/sadickgalole/datasets/dfire_grouped` (`val` split): `32` `both` (fire + smoke), `32` `smoke_only`, `32` `negative` (`96` total).
  - **Known Dataset Limitation:** Grouped `val` contains `0` standalone `fire_only` images (`both=423`, `smoke_only=777`, `negative=2389`); `fire` class postprocessing is exercised across the `32` `both` scenes.
  - Every image's existence, readability, pixel dimensions, and aspect ratio are verified upfront, and the exact same 96-image sequence is reused across all thread settings and repetitions.
- **CPU Thread Configurations on Target Host (`Intel Core i5-6300U`):**
  - Target Fedora host has **2 physical cores** and **4 logical SMT threads** (`15 GiB` RAM).
  - Requested intra-op settings: `1, 2, 4` (`inter_op_threads = 1`, `ORT_SEQUENTIAL`, `ORT_ENABLE_ALL`).
  - By default, `validate_and_plan_threads()` executes **`1` and `2` intra-op threads** and **skips `4` intra-op threads** with an explicit documented reason because `4 > 2` physical cores (avoiding Hyper-Threading oversubscription). Pass `--allow-smt-threads` only if intentionally measuring SMT logical thread scaling up to `4`.
- **Cold-Start vs. Steady-State & Dispersion:**
  - Records RSS before/after `ort.InferenceSession` creation, session load latency (`ms`), cold first-inference latency (`ms`), and `10` warm-up iterations (`--warmup 10`).
  - Runs `3` steady-state repetitions (`--repetitions 3`, minimum `2` enforced) of all `96` images per thread setting, reporting Mean, Median, P90, P95, P99, Min, Max, Throughput (`images/s`), repetition-to-repetition Std Dev and CV%, average process/system CPU%, and peak process RSS (`MiB`).

---

## 5. Isolated Benchmark Environment Setup (Fedora)

Do **not** modify `/home/sadickgalole/VIMAS/.venv`. Create a dedicated Python `3.12` virtual environment outside the workspace using `/usr/bin/python3.12`:

```bash
/usr/bin/python3.12 -m venv ~/.venvs/vimas-phase5e-bench
~/.venvs/vimas-phase5e-bench/bin/pip install --upgrade pip
~/.venvs/vimas-phase5e-bench/bin/pip install -r /home/sadickgalole/VIMAS/scripts/ai/requirements-benchmark-cpu.txt
```

*(Optional — only if you also want Tier 3 `FireSmokeDetector` Ultralytics wrapper timing in addition to native ORT Tier 1 & Tier 2; note this downloads backend deps + CPU PyTorch + Ultralytics into the isolated benchmark venv only, and is NOT needed for Tier 1 + Tier 2):*
```bash
~/.venvs/vimas-phase5e-bench/bin/pip install "pydantic>=2.8,<3" "pydantic-settings>=2.4,<3" "sqlalchemy>=2.0,<3"
~/.venvs/vimas-phase5e-bench/bin/pip install --index-url https://download.pytorch.org/whl/cpu torch torchvision
~/.venvs/vimas-phase5e-bench/bin/pip install "ultralytics==8.4.225"
```

---

## 6. Exact Commands to Run on Fedora

### Step 1: Preflight Dry-Run Check (Verifies SHA-256, Static `[1,3,640,640]`, CPU Provider, Thread Plan & 96-Image Sample)

```bash
~/.venvs/vimas-phase5e-bench/bin/python \
  /home/sadickgalole/VIMAS/scripts/ai/benchmark_fire_smoke_cpu.py \
  --onnx-model /home/sadickgalole/vimas-benchmarks/phase5e/fire_smoke_yolo26n_fp32_640.onnx \
  --dataset /home/sadickgalole/datasets/dfire_grouped \
  --expected-sha256 b9c6421f5666ce9f1664dc1d304f47d3be859552df87332226b99baa9deeffa9 \
  --dry-run
```

### Step 2: Full Fedora CPU Benchmark Run (Works Directly in `~/.venvs/vimas-phase5e-bench`; Gracefully Skips Tier 3 When `pydantic`/`ultralytics` Are Absent)

```bash
~/.venvs/vimas-phase5e-bench/bin/python \
  /home/sadickgalole/VIMAS/scripts/ai/benchmark_fire_smoke_cpu.py \
  --onnx-model /home/sadickgalole/vimas-benchmarks/phase5e/fire_smoke_yolo26n_fp32_640.onnx \
  --dataset /home/sadickgalole/datasets/dfire_grouped \
  --expected-sha256 b9c6421f5666ce9f1664dc1d304f47d3be859552df87332226b99baa9deeffa9 \
  --intra-threads 1,2,4 \
  --inter-threads 1 \
  --warmup 10 \
  --repetitions 3
```

*(Optionally pass `--skip-vimas-interface` to skip Tier 3 without probing backend imports, or `--require-vimas-interface` if you intentionally want a missing backend dependency to abort.)*

---

## 7. Generated Output Artifacts (`~/vimas-benchmarks/phase5e/run_<UTC_TIMESTAMP>/`)

Each run writes to a fresh timestamped subfolder under `/home/sadickgalole/vimas-benchmarks/phase5e/`:

- `benchmark_summary.json` — Complete cold-start, per-repetition, pooled percentile (`mean`, `median`, `p90`, `p95`, `p99`, `min`, `max`), throughput, dispersion (`std`, `CV%`), CPU%, RSS memory, disk decode I/O, and VIMAS interface compatibility results.
- `benchmark_results.csv` — Tabular per-repetition and pooled rows across tiers and thread settings.
- `benchmark_report.md` — Human-readable Markdown benchmark report with explicit FPS caveats and Phase 5G guidance.
- `system_info.json` — CPU model, physical/logical core counts, RAM, OS/kernel, Python/ORT versions, and optional unprivileged CPU frequency/governor/thermal readings.
- `benchmark_config.json` — Validated benchmark configuration and sample counts.
- `latency_throughput_chart.png` — Comparison chart of Raw ORT Graph vs. Full CPU Pipeline mean/P95 latency and throughput.
- `SHA256SUMS.txt` — SHA-256 checksums of all generated run artifacts.

---

## 8. Current Status

- **Implemented & Unit-Tested Locally:** `scripts/ai/benchmark_fire_smoke_cpu.py`, `scripts/ai/requirements-benchmark-cpu.txt`, and automated backend pytest coverage (`backend/tests/test_phase5e_cpu_benchmark.py`).
- **Real Hardware Benchmark Status:** **Not yet executed.** Run the Step 1 `--dry-run` and Step 2 benchmark command above on Fedora to collect real `Intel Core i5-6300U` CPU measurements.
