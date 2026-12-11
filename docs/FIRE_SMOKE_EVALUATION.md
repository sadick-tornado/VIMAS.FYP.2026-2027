# VIMAS Fire & Smoke Evaluation & Temporal Validation Guide (Phase 5C, 5F, 5G)

This document describes how to evaluate a trained `fire_smoke.pt` (or `.onnx`) checkpoint on held-out test data, run temporal/false-alarm validation on recorded videos, and complete end-to-end VIMAS integration verification.

---

## 1. Held-Out Test Evaluation (Phase 5C)

### Option A: Google Colab GPU Evaluation (Recommended for `dfire_grouped_colab.zip`)
Use [`notebooks/colab_fire_smoke_evaluation.ipynb`](../notebooks/colab_fire_smoke_evaluation.ipynb) to evaluate the Phase 5B checkpoint (`vimas_fire_smoke_yolo26n_grouped_20261203_030150/weights/best.pt`, SHA-256 `945fe8e652056d092746557827eb97f12abde45dc38465bc075d996c00556e06`) against the held-out `test` split (`4,711` images: `6` fire-only, `1,287` smoke-only, `685` both, `2,733` negative) and export SHA-256-verified reports/plots back to Google Drive under `evaluation/`.

### Option B: CLI Evaluation (`scripts/ai/evaluate_fire_smoke.py`)
Run Ultralytics held-out evaluation on GPU (refuses `train` split unconditionally, refuses `val` unless `--allow-val-split` is passed, and automatically generates a runtime YAML with absolute `path` when needed):

```bash
PYTHONPATH=backend .venv/bin/python scripts/ai/evaluate_fire_smoke.py \
  --engine ultralytics \
  --model /path/to/best.pt \
  --data /path/to/dfire_grouped/data.yaml \
  --split test \
  --output-dir /tmp/fire_smoke_eval \
  --imgsz 640 \
  --batch 16 \
  --conf 0.001 \
  --iou 0.60
```

Or run the VIMAS `FireSmokeDetector` frame-by-frame IoU evaluator (`.pt` or `.onnx`):

```bash
PYTHONPATH=backend .venv/bin/python scripts/ai/evaluate_fire_smoke.py \
  --engine detector \
  --model models/weights/fire_smoke.pt \
  --dataset /path/to/dfire_grouped \
  --split test \
  --conf 0.25 \
  --iou 0.50 \
  --imgsz 640 \
  --json-out /tmp/fire_smoke_eval.json
```

### Reported Metrics & Limitations
- **Overall & per-class (`fire`, `smoke`):** Precision, Recall, F1, AP@0.50 (`map50`), mAP50-95 (`map50_95`)
- **Confusion Matrix:** 3x3 matrix across `fire`, `smoke`, and `background`
- **Precision-Recall & F1 Curves:** Generated plots (`plots/`) plus curve point arrays in `evaluation_summary.json`
- **Inference Speed & Sample Previews:** Preprocess/inference/postprocess ms/img, FPS, and annotated `test_sample_previews/` across `fire_only`, `smoke_only`, `both`, and `negative`
- **Checksums:** `SHA256SUMS.txt`, `evaluation_artifacts_sha256.json`, and `export_verification.json`
- **Known `dfire_grouped` Limitation:** The held-out `test` split has only **6 standalone `fire_only` images** (alongside `685` combined `both` images), so standalone fire-only performance should be cross-checked with unseen fire-only videos in Phase 5F.

---

## 2. False-Alarm & Temporal Validation (Phase 5F)

Test recorded videos (containing fire, smoke, or hard-negative conditions such as steam/fog/headlights) using `scripts/ai/validate_temporal.py`:

```bash
PYTHONPATH=backend .venv/bin/python scripts/ai/validate_temporal.py \
  --model models/weights/fire_smoke.pt \
  --video /path/to/recorded_negative_or_hazard.mp4 \
  --sample-fps 1.0 \
  --conf 0.35 \
  --min-consecutive 2 \
  --negative \
  --json-out /tmp/temporal_validation.json
```

Metrics reported:
- `consistency_ratio`: fraction of sampled frames with detections
- `flicker_transitions`: count of positive ↔ empty transitions
- `first_detection_frame` & `time_to_first_detection_s`
- `raw_trigger_events` vs. `filtered_trigger_events` (requiring `min_consecutive` frames)
- `false_alarms_per_camera_hour_raw` & `false_alarms_per_camera_hour_filtered` (when `--negative` is set)
- `blank_frame_detections`: verifies graceful handling of unclear/blank frames
- `operator_verification_required`: always `true` — detections are AI observations and never auto-confirmed as verified fires without operator acknowledgement.

---

## 3. VIMAS End-to-End Integration Checklist (Phase 5G)

Once `models/weights/fire_smoke.pt` is trained and placed in `models/weights/`:

1. **Register** `models/weights/fire_smoke.pt` in VIMAS Settings (`POST /api/models`) with `role="fire_smoke"`.
2. **Activate** the `fire_smoke` model (`POST /api/models/{id}/load`) and verify the active `general` model (`yolo26n.pt`) remains active.
3. **Verify dual-model monitoring** via `MonitoringService` using recorded test videos (never create real fire/smoke hazards):
   - Recorded fire video → verify red `FIRE` bounding boxes in MJPEG preview and `detection.update` WebSocket events with `source_model="fire_smoke"`.
   - Recorded smoke video → verify amber `SMOKE` bounding boxes in MJPEG preview and `detection.update` events.
   - Hard-negative recorded video → verify false-alarm rate and temporal/cooldown settings.
4. **Rules & Evidence:** Enable a Fire or Smoke rule preset, trigger on recorded footage, and confirm incidents are created with snapshots, clips, and the AI-observation disclaimer.
5. **Failure Isolation:** Confirm `MonitoringService` continues general object detection if the Fire & Smoke model fails to load or errors on a frame.

---

## 4. Current Status

- Held-out evaluation tooling (`scripts/ai/evaluate_fire_smoke.py`) and Colab GPU notebook (`notebooks/colab_fire_smoke_evaluation.ipynb`) are implemented and unit-tested locally.
- Temporal validation scripts are implemented and unit-tested.
- Actual held-out GPU test metrics (`evaluation_summary.json` / `evaluation_report.md`) await running `notebooks/colab_fire_smoke_evaluation.ipynb` in Colab; live recorded-video integration results remain blocked until Phase 5C completes and `models/weights/fire_smoke.pt` is validated.
