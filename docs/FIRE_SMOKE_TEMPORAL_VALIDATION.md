# VIMAS Phase 5F — Temporal Fire & Smoke Video Validation & False Alarm Evaluation Guide

This document defines the reproducible video-based temporal validation, calibration, and false-alarm evaluation workflow for the verified Phase 5D/5E VIMAS FP32 ONNX Fire & Smoke detector on Fedora CPU.

---

## 1. Verified Input Model & Baseline Context

- **ONNX Model Path:** `/home/sadickgalole/vimas-benchmarks/phase5e/fire_smoke_yolo26n_fp32_640.onnx`
- **Mandatory SHA-256:** `b9c6421f5666ce9f1664dc1d304f47d3be859552df87332226b99baa9deeffa9`
- **Runtime:** ONNX Runtime `CPUExecutionProvider` only (`ORT_ENABLE_ALL`, static FP32 `[1, 3, 640, 640]`)
- **Classes:** `0: fire`, `1: smoke`
- **Phase 5E Hardware Baseline (`Intel Core i5-6300U`, 2C/4T):**
  - 1 intra-op thread full pipeline: `~7.15 FPS`
  - 2 intra-op threads full pipeline: `~10.77 FPS`
  - Peak process RSS: `~855 MB`

> **Production & Scope Guardrail:** Do not modify `models/weights/yolo26n.pt`, do not deploy `fire_smoke.pt` or `.onnx` into `models/weights/`, and never equate offline video validation throughput with concurrent live multi-camera RTSP monitoring FPS.

---

## 2. External Video Dataset Layout (`/home/sadickgalole/datasets/vimas_fire_smoke_videos/`)

Store all large evaluation videos outside the VIMAS git/source tree:

```text
/home/sadickgalole/datasets/vimas_fire_smoke_videos/
├── calibration/
│   ├── fire/
│   ├── smoke/
│   ├── both/
│   └── negative/
├── test/
│   ├── fire/
│   ├── smoke/
│   ├── both/
│   └── negative/
└── manifests/
    ├── calibration_manifest.json
    └── test_manifest.json
```

Schema: [`scripts/ai/fire_smoke_video_manifest.schema.json`](../scripts/ai/fire_smoke_video_manifest.schema.json)  
Example template (placeholders only — never real data): [`scripts/ai/fire_smoke_video_manifest.example.json`](../scripts/ai/fire_smoke_video_manifest.example.json)

---

## 3. Data Collection & Safe Annotation Workflow

### 3.1 Safe Collection Guidelines
Only use **lawful, safely obtained** recordings (existing CCTV archives, cleared public safety/research incident footage, normal facility feeds, or benign hard-negative footage). **Never** ignite fires or generate hazardous smoke to create test videos.

Recommended coverage across both splits:
- **Fire-only scenes:** Visible flames across near/medium/far distances, indoor/outdoor, day/night.
- **Smoke-only scenes:** Rising/drifting light or dark smoke plumes against sky, foliage, concrete, and ceilings.
- **Mixed (`both`) scenes:** Smoke onset followed by flame ignition (typical real hazard progression).
- **Ordinary negative scenes:** Normal warehouse, yard, corridor, traffic, and sunlight scenes over extended duration (`>= 30–120+ minutes` total preferred for meaningful false-alarms/hour denominators).
- **Hard-negative scenes:** Steam vents, HVAC vapor, morning fog, dust clouds, vehicle exhaust, headlight glare, or reflections where safely available, tagged with `capture_conditions.hard_negative_type`.

Always record and report the **independent recording count**, **source group count**, **event count**, and **total hours** — many frames sampled from a single clip represent **one** source recording, not many independent tests.

### 3.2 Anti-Leakage Split Discipline
1. Assign every unsplit original video and correlated multi-camera view a `source_recording_id` and `source_group_id`.
2. Partition **by group**, never by clip segment:
   - Two segments cut from the same video must stay in the same split (`calibration` OR `test`).
   - Synchronized/adjacent cameras viewing the same incident must share `source_group_id` and stay in the same split.
3. Always pass `--other-manifest` (e.g., `--other-manifest test_manifest.json` during calibration, and `--other-manifest calibration_manifest.json` during final test). `validate_fire_smoke_videos.py` verifies zero overlap of `source_recording_id`, `source_group_id`, resolved `video_path`, and `video_sha256` across splits.
4. **Two-stage protocol:**
   - **Stage A (Calibration):** Run `--calibration-sweep` on `calibration_manifest.json` **only** (never on `test_manifest.json`) comparing sampling rates (`0.5` = VIMAS 2.0s interval, `1.0`, `2.0`, `5.0` inference FPS), confidence thresholds, consecutive-frame rules, gap tolerances, and cooldowns.
   - **Stage B (Frozen Held-Out Test):** Lock the chosen `--conf`, `--sample-fps`, `--min-consecutive`, `--max-gap-seconds`, `--clearing-frames`, and `--cooldown-seconds`, then run **once** against `test_manifest.json` without `--calibration-sweep` (which is blocked on `--split test`).

### 3.3 Timeline Annotation Rules
- Every clip has manually reviewed `ground_truth_events[]` with unique `event_id`, `class_name` (`fire` or `smoke`), `start_seconds`, `end_seconds`, and `review_status` (`reviewed`, `verified`, `preliminary`, or `consensus`).
- Negative and hard-negative clips must have `ground_truth_events: []`.
- Same-class ground-truth events in the same clip must **not** overlap (`curr.start_seconds >= prev.end_seconds`); overlapping `fire` + `smoke` intervals in a `both` clip are valid.

---

## 4. Video Inference & Temporal Aggregation Mechanics

1. **Deterministic Sampling:** Reads frames sequentially via OpenCV, tracks strictly monotonic timestamps (`timestamp_s`), and samples at exact target period $\Delta t = 1 / f_{\text{sample}}$ (`--sample-fps`).
2. **Preprocess + ORT + Postprocess:** Applies square `640x640` letterbox (`rect=False`), runs static FP32 `[1, 3, 640, 640]` ONNX Runtime (`CPUExecutionProvider`), checks output finiteness, filters by `--conf`, runs class-aware NMS (`--iou`) if required by output layout, and rescales boxes to `(orig_width, orig_height)`.
3. **Configurable Temporal Aggregation (`aggregate_temporal_events`):**
   Evaluated separately for `fire` and `smoke`:
   - **Trigger condition:** Either `min_consecutive_detections` consecutive positive sampled frames OR (when `--window-seconds` & `--window-min-detections` are supplied) reaching `min_detections_in_window` positive samples within the sliding time window.
   - **Gap tolerance & clearing:** Once active, an event remains open while gaps are $\le$ `--max-gap-seconds` or empty streak $<$ `--clearing-frames`; it closes (clears) at timestamp $t_{\text{clear}}$ when `empty_streak >= event_clearing_frames` AND $(t_{\text{clear}} - t_{\text{last\_det}}) > \text{max\_gap\_seconds}$.
   - **Separation / Cooldown:** Optional `--event-separation-seconds` merges closely adjacent episodes; optional `--min-event-duration` prunes brief spikes; optional `--cooldown-seconds` suppresses repeat alert emissions during cooldown while logging both total consolidated events and cooldown-gated alerts.

---

## 5. Explicit Metric Formulas & Definitions

Computed separately for **`fire`**, **`smoke`**, and **`overall`**:

1. **Event-Level Matching & Precision / Recall / F1:**
   A GT event $[g_{\text{start}}, g_{\text{end}}]$ is **correctly detected ($\text{TP}$)** if at least one same-class emitted predicted event $[\text{trigger\_time\_s}, \text{last\_detection\_s}]$ overlaps $[g_{\text{start}} - \tau, g_{\text{end}} + \tau]$ (where $\tau = \text{match\_tolerance\_seconds}$, default `0.0`). Otherwise it is a **missed event ($\text{FN}$)**. Emitted predicted events overlapping zero same-class GT intervals are **false predicted events ($\text{FP}$)**.
   $$\text{Event Precision} = \frac{\text{TP}}{\text{TP} + \text{FP}}, \qquad \text{Event Recall} = \frac{\text{TP}}{\text{TP} + \text{FN}}, \qquad \text{Event F1} = \frac{2 \cdot \text{Precision} \cdot \text{Recall}}{\text{Precision} + \text{Recall}}$$
   *(We also report `strict_1to1_event_precision = TP / total_emitted_predicted_events` and `alert_fragmentation_repeated_alerts = \sum \max(0, k_i - 1)` when multiple alerts overlap a single GT event.)*
2. **False Alarm Rates:**
   $$\text{FA/hr}_{\text{negative}} = \frac{\text{False alarms in pure negative/hard-negative clips}}{\sum \text{duration}_{\text{negative}} / 3600}$$
   $$\text{FA/hr}_{\text{outside GT}} = \frac{\text{All false predicted events outside GT intervals}}{\sum (\text{clip duration} - \text{GT union duration}) / 3600}$$
   If a denominator is $0$ (e.g., no negative clips in the manifest), the metric is reported as `null` (`Unavailable`) with an explicit explanation — never fabricated.
3. **Temporal Latency, Persistence, Gaps & Recovery:**
   - **Detection Latency:** $\max(0,\; t_{\text{trigger}} - g_{\text{start}})$ (first matched predicted confirmation trigger minus GT onset; Mean, Median, P95).
   - **Time to First Correct Detection:** $\max(0,\; t_{\text{first\_raw}} - g_{\text{start}})$ (first raw positive sampled frame inside GT interval minus GT onset).
   - **Detection Persistence Ratio:** $\frac{\text{positive sampled frames inside GT}}{\text{total sampled frames inside GT}}$.
   - **Temporal Gaps During GT Events:** Empty sampled frames occurring *after* first raw detection up to $g_{\text{end}}$, plus longest contiguous gap duration in seconds.
   - **Recovery Time After Event End:** $\max(0,\; t_{\text{cleared}} - g_{\text{end}})$ for detected GT events whose episode clears before clip end (`unrecovered_at_clip_end_count` reported when active until EOF).
4. **Runtime & Real-Time Factors:**
   - $\text{Decode FPS} = N_{\text{decoded}} / T_{\text{decode\_s}}$, $\quad \text{Processed Inference FPS} = N_{\text{sampled}} / T_{\text{e2e\_inference\_s}}$
   - $\text{Real-Time Speedup Factor} = T_{\text{video\_duration}} / T_{\text{wall\_total}}$ ($>1$ means faster than real time; $\text{Load Factor} = T_{\text{wall\_total}} / T_{\text{video\_duration}}$).

---

## 6. Dependencies & Execution Commands (Fedora CPU)

Uses the exact same isolated Python 3.12 CPU environment from Phase 5E (`~/.venvs/vimas-phase5e-bench` — requires only `onnxruntime`, `numpy`, `opencv-python-headless`, `psutil`, `pyyaml`, **no** `pydantic` or `ultralytics`).

### A. Preflight Dry-Run Check (Schema, Anti-Leakage, Video Probing, ONNX SHA-256)
```bash
~/.venvs/vimas-phase5e-bench/bin/python \
  /home/sadickgalole/VIMAS/scripts/ai/validate_fire_smoke_videos.py \
  --manifest /home/sadickgalole/datasets/vimas_fire_smoke_videos/manifests/calibration_manifest.json \
  --other-manifest /home/sadickgalole/datasets/vimas_fire_smoke_videos/manifests/test_manifest.json \
  --dataset-dir /home/sadickgalole/datasets/vimas_fire_smoke_videos \
  --onnx-model /home/sadickgalole/vimas-benchmarks/phase5e/fire_smoke_yolo26n_fp32_640.onnx \
  --expected-sha256 b9c6421f5666ce9f1664dc1d304f47d3be859552df87332226b99baa9deeffa9 \
  --split calibration \
  --dry-run
```

### B. Stage A — Calibration & Sampling Sweep (`calibration` Split Only)
Evaluates VIMAS default `0.5` inference FPS (`2.0s` interval) alongside `1.0`, `2.0`, and `5.0` FPS and candidate confidence / temporal rules:
```bash
~/.venvs/vimas-phase5e-bench/bin/python \
  /home/sadickgalole/VIMAS/scripts/ai/validate_fire_smoke_videos.py \
  --manifest /home/sadickgalole/datasets/vimas_fire_smoke_videos/manifests/calibration_manifest.json \
  --other-manifest /home/sadickgalole/datasets/vimas_fire_smoke_videos/manifests/test_manifest.json \
  --dataset-dir /home/sadickgalole/datasets/vimas_fire_smoke_videos \
  --onnx-model /home/sadickgalole/vimas-benchmarks/phase5e/fire_smoke_yolo26n_fp32_640.onnx \
  --expected-sha256 b9c6421f5666ce9f1664dc1d304f47d3be859552df87332226b99baa9deeffa9 \
  --split calibration \
  --intra-threads 2 \
  --sample-fps 0.5 \
  --conf 0.25 \
  --min-consecutive 2 \
  --max-gap-seconds 2.0 \
  --clearing-frames 2 \
  --calibration-sweep \
  --sweep-fps 0.5,1.0,2.0,5.0 \
  --sweep-conf 0.25,0.35,0.50 \
  --sweep-min-consec 1,2,3 \
  --sweep-max-gap 0.0,2.0
```

### C. Stage B — Frozen Final Held-Out Test Evaluation (`test` Split Only)
Replace `--sample-fps`, `--conf`, `--min-consecutive`, `--max-gap-seconds`, `--clearing-frames`, and `--cooldown-seconds` below **only** with the configuration frozen from Stage A before touching the test split:
```bash
~/.venvs/vimas-phase5e-bench/bin/python \
  /home/sadickgalole/VIMAS/scripts/ai/validate_fire_smoke_videos.py \
  --manifest /home/sadickgalole/datasets/vimas_fire_smoke_videos/manifests/test_manifest.json \
  --other-manifest /home/sadickgalole/datasets/vimas_fire_smoke_videos/manifests/calibration_manifest.json \
  --dataset-dir /home/sadickgalole/datasets/vimas_fire_smoke_videos \
  --onnx-model /home/sadickgalole/vimas-benchmarks/phase5e/fire_smoke_yolo26n_fp32_640.onnx \
  --expected-sha256 b9c6421f5666ce9f1664dc1d304f47d3be859552df87332226b99baa9deeffa9 \
  --split test \
  --intra-threads 2 \
  --sample-fps 0.5 \
  --conf 0.25 \
  --min-consecutive 2 \
  --max-gap-seconds 2.0 \
  --clearing-frames 2 \
  --cooldown-seconds 30.0
```

Outputs are written outside the repo to `~/vimas-benchmarks/phase5f/run_<UTC_TIMESTAMP>/` with `video_validation_summary.json`, `frame_detections.csv`, `predicted_events.json`, `event_metrics.json`, `temporal_metrics.json`, `false_alarm_report.json`, `runtime_benchmark.json`, `validation_report.md`, `manifest_validation.json`, `evidence/`, and `SHA256SUMS.txt`.
