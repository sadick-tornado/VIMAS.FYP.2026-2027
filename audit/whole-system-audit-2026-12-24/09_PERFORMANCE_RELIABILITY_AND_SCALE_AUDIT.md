# VIMAS Performance, Reliability, Observability & Scale Audit

> **Scope Note:** Distinguishes strictly between **measured host metrics**, **statically verified resource/reliability defects**, and **unmeasured capacity claims**. No load/DoS tests were executed against the live database or host services. No remediation advice is included.

---

## 1. Host Environment & Measured Baselines

| Parameter | Measured Value (`2026-12-24`) |
|---|---|
| **Machine Specifications** | Fedora Linux 45 (`x86_64`), Intel Core i5-6300U @ 2.40 GHz (**2 physical cores / 4 logical threads**), 15 GiB RAM (9.3 GiB available), 237 GiB disk (75 GiB available), no discrete GPU |
| **Live Uvicorn RSS (Idle, PID 34098)** | `~201 MiB` RSS (`ps aux`), 5 idle PostgreSQL backend processes (`~20–24 MiB` each) |
| **External Standalone Phase 5E Benchmark** (`/home/sadickgalole/vimas-benchmarks/phase5e/run_20261206_041414/benchmark_report.md`) | `fire_smoke_yolo26n_fp32_640.onnx` (ORT CPU, 2 threads, isolated standalone): `92.82 ms` mean, `125.95 ms` P95 (`10.77 img/s`), `~854.57 MiB` RSS, `58.9%` avg system CPU (skipped Tier 3 `FireSmokeDetector`) |
| **F11 Single-Crop CPU Smoke Timings** (`models/weights/vehicle_intelligence/manifest.json:145-150`) | `fast_alpr (cct-s-v2)`: `131.44 ms`; `fast_alpr (cct-xs-v2)`: `94.65 ms`; `openvino_vehicle_attributes`: `4.43 ms`; **`vehicledino_int8`: `7,775.55 ms`** |
| **Frontend Build Footprint** (`frontend/dist/assets/`) | Single monolithic JS chunk `1,100,509` bytes (`1.10 MB`), CSS `316,782` bytes (`316.8 KB`, raw `styles.css` `450,115` bytes / 24,349 lines) |
| **Test Suite Runtime (Measured)** | Isolated backend `pytest` (SQLite, temp storage): `172 passed, 1 skipped` in `75.18s`; frontend `tsc --noEmit` + `node --test`: `86 passed` in `6.58s` |
| **Current Disk Footprint (`./data/` & venvs)** | `./data/` `522 MiB` (`520 MiB` `uploads`, `1.7 MiB` `evidence`, `764 KiB` `analysis`); 4 Python venvs `~2.85 GiB`; `models/` `156 MiB`; `frontend/` `123 MiB` |

---

## 2. Resource Contention & CPU/Memory Scalability Weaknesses

### 2.1 Multi-Process CPU Oversubscription & Duplicate AI Workers (`VIMAS-AUD-PRF-001`)
On the 2-physical-core i5-6300U target machine:
1. **Duplicate AI worker pools:** `MonitoringService` (`manager.py:409-437`) spawns its own `pt_worker.py` (2 PyTorch threads) + `onnx_worker.py` (2 ORT threads, `~855 MiB` RSS), while `VideoAnalysisEngine`'s `CachedModelSessionManager` (`analysis/engine.py:110`, cache size up to 4) spawns a **separate** `pt_worker.py` + `onnx_worker.py` (another `~855 MiB` RSS) when offline analysis overlaps live monitoring.
2. **Uncapped OpenVINO threading:** `vehicle_worker.py:165-167` calls `core.compile_model(model, device_name="CPU")` without setting `INFERENCE_NUM_THREADS`, spawning threads across all 4 logical cores alongside ORT (FastALPR/FastPlateOCR/VehicleDINO) and PyTorch workers.
3. **Synchronous global lock stalling live monitoring:** `vehicle_intelligence_session` shares one global `RLock` (`vehicle_runtime.py:271`), and `MonitoringService._consume()` calls `enrich_frame_vehicles()` synchronously inside the camera inference loop (`manager.py:1148`). Five vehicles on one frame add `~657 ms` (FastALPR) or **`~38.9 seconds`** (with VehicleDINO enabled), blocking fire/smoke hazard detection, rule evaluation, MJPEG preview frames, and concurrent analysis jobs.
4. **Dual uncoordinated video decoder pools:** F03 `StreamSessionManager` (max 4 FFmpeg) and F04 `MonitoringService` (max 4 OpenCV) do not share sessions (`monitoring_owned=True` never passed), enabling up to **8 concurrent decoders** (including decoding the same camera twice) while UI stream limits report only F03 slots.

### 2.2 Video Analysis Memory, DB Write Amplification & Queue Bottlenecks (`VIMAS-AUD-PRF-004`)
- **Up to 3 GB raw frame buffer:** `VideoAnalysisEngine.run_job()` (`analysis/engine.py:428,619`) buffers up to 120 uncompressed BGR frames in `pending_unsampled` (`~746 MB` at 1080p, `~3.0 GB` at 4K).
- **Unbounded in-memory job cache:** `AnalysisManager._jobs` (`analysis/jobs.py:194`) retains completed `AnalysisJob` objects (including full `results` lists) indefinitely in RAM without eviction.
- **O(N²) database checkpointing:** `_on_progress` (`jobs.py:1601-1616`) copies the entire `analysed_records` list and rewrites the full `VideoAnalysisJob.results` JSON column to PostgreSQL every 2.0 seconds.
- **Synchronous HTTP preview transcoding & temp-file race:** `GET /api/analysis/{id}/source-video` (`analysis.py:1556-1565`) runs FFmpeg synchronously inside the HTTP handler using fixed temp filename `{stem}.preview_tmp.mp4` (`media.py:434,466,491`), corrupting concurrent requests and starving FastAPI worker threads.
- **Ignored concurrency & non-cancellable transcode:** `settings.analysis_worker_concurrency` is reported via `/api/analysis/queue` but strictly 1 FIFO dispatcher thread exists (`jobs.py:329-400`); `cancel()` is never checked during `transcode_annotated_video()`.
- **Synchronous uncached endpoints & CPU DoS vectors:**
  - `GET /api/system/health` spawns blocking `nvidia-smi`/`lspci` subprocesses and loads all `Camera` ORM rows on every request (`system.py:52`, `system_info.py:70-215`).
  - `GET /api/vehicles/worker/status` spawns a full Python 3.12 ML subprocess (`45s` timeout) on every request, callable by any `viewer` (`vehicles.py:157-166`).
  - `GET /api/analysis/dataset` parses 3 CSVs and runs 174 `stat()` calls synchronously per request (`dataset_import.py`).
  - `POST /api/tracks/proximity` allows ~110M Python loop iterations in one request (`FNC-010`).
  - `GET /api/health-monitoring/devices/{id}` loads ALL sites, areas, health states, open incidents, and cameras/recorders into Python for a single device lookup (`FNC-011`).
  - `POST /api/search/events` wraps indexed columns in `func.lower()`/`func.upper()` defeating B-tree indexes, and `export_search_results_csv` runs up to 100+ queries + 1,000 `stat()` calls (`FNC-008`).

---

## 3. Reliability, Concurrency & Failure-Path Weaknesses

### 3.1 Pipe Deadlocks, Missing Timeouts, IPC Desync & Leaks (`VIMAS-AUD-PRF-002`)
- **Undrained `stderr=subprocess.PIPE` deadlocks:** `PTDetectionSession` (`pt_runtime.py:203-226`), `ONNXDetectionSession` (`onnx_runtime.py:251-271`), `VehicleIntelligenceSession` (`vehicle_runtime.py:157-179`), F03 RTSP preview (`rtsp.py:737`), and NVR downloader (`nvr.py:474`) open `stderr=subprocess.PIPE` without draining it while alive. Emitting >64 KiB to `stderr` permanently deadlocks the child process and parent reader.
- **Unbounded blocking calls:** AI worker `stdout.readline()` calls have zero timeout while holding `self._lock`; FFmpeg/FFprobe calls in `analysis/media.py:40,112,166,404` and NVR download (`nvr.py:474`) have zero timeouts.
- **IPC stream desynchronization:** In `pt_worker.py:167-175` and `onnx_worker.py:482-490`, header validation failures return `{"ok": false}` without draining the trailing `raw_bytes` already sent by the parent, permanently corrupting the stdin JSON stream.
- **Zombie processes & leaked FDs/slots/memory:** `VehicleIntelligenceSession` fails to `wait()` after `terminate()`/`kill()` and never closes pipes (`vehicle_runtime.py:173-189,238-243`); `rtsp.py:733-741` assigns `session.process` outside `self._lock`; preview streams started without a consumer leak slots forever (`FNC-007`); `RuleEngine` (`FNC-005`) and `SpatialAnalyticsEngine` (`FNC-006`) leak unbounded per-track dicts/sets; `I18nProvider` walks the entire DOM on every mutation in Swahili (`UX-001`).

### 3.2 Live Monitoring, Health Worker & Restart Failure Paths (`VIMAS-AUD-PRF-003`, `FNC-001`, `FNC-011`, `DST-008`)
- `POST /api/monitoring/start` crashes unconditionally (`RuntimeError: no running event loop`, `FNC-001`).
- `settings.camera_reconnect_seconds` is completely unused — after 10 read failures (~1s), live `CameraWorker` exits permanently with zero reconnect (`manager.py:598-603`).
- `configure_models()` calls `old_det.unload()` while inference threads may still call `predict()` (`manager.py:470-509`).
- Stopping monitoring discards all buffered post-event clips and all unflushed vehicle tracks (`manager.py:1160,1463,1597`), and backend shutdown never invokes pending PTZ `_stop_timers` (`FNC-007`).
- F09 `ThreadPoolExecutor` context manager blocks past `cycle_budget_seconds` (up to 58s–88s per slow device), and non-leader uvicorn workers never fail over if the `flock` leader exits (`FNC-011`).
- `recover_pending()` auto-starts `auto_start=False` `PENDING` jobs, ignores multi-model weights, and leaves orphaned `.tmp.json`/`.encoding.mp4`/`.preview_tmp.mp4`/`.mp4.part` files; `delete_job`/`delete_for_user` race with `_dispatcher_loop` (`PRF-004`).
- Starting a second backend instance mutates DB state (`prune_*`, `recover_pending`) before failing on port `8000` bind (`data/logs/backend.log:1-16`, `DST-008`).

---

## 4. Observability & Supportability Weaknesses (`VIMAS-AUD-PRF-005`)

- **Misleading Health Endpoint:** `GET /api/health` (`system.py:31-43`) returns **HTTP `200 OK`** even when `database == "disconnected"` (`status: "degraded"`) and **hardcodes `"model_ready": False`** regardless of loaded models (verified live on `127.0.0.1:8000`).
- **Live Unhandled Backend Crash Observed:** Live PostgreSQL `system_logs` already contains two unhandled `AttributeError` entries on `GET /api/analytics/meta` (`source: "api.request"`).
- **Silent Degradation Masked as Healthy:** Fire/smoke detector crashes keep camera `online` with `last_error=None` (`AI-006`); F09 SDP-only probes mark frozen/corrupt streams `HEALTHY` (`FNC-011`); F09 worker status reports false `running: false` on non-leader workers.
- **Audit Write Amplification & Missing Diagnostics:** `capture_security_activity` (`main.py:331-365`) commits an extra DB transaction + `AuditLog` row for every read-only `POST` query on F06/F07/F08 (`82+` search/report/track audit rows already in live DB alongside `254` `navigation.viewed` rows).
- **Missing Operational Tooling:** Plain text logging only (no structured JSON logs, no request correlation IDs, no log rotation on `data/logs/backend.log` or `frontend.log`, no sensitive-data redaction — confirmed by live bearer token in `frontend.log:55`), no Prometheus/OpenTelemetry metrics export (despite `opentelemetry-api` in `.venv`), and no privacy-safe diagnostics/support-bundle exporter.

---

## 5. Limits of Measured Capacity (`VIMAS-AUD-PRF-006`)

The following performance and resilience dimensions have **zero empirical measurements** and are classified `NOT VERIFIED`:
- Combined multi-model inference throughput (`yolo26n.pt` + `fire_smoke_yolo26n_fp32_640.onnx` + `fast-alpr` + `openvino` + `vehicledino`) on live streams (`scripts/ai/benchmark_detection.py:137-138` also omits child worker CPU/RSS).
- Simultaneous multi-camera load (4 live previews + 4 monitoring streams + background F09 probes + offline analysis).
- Multi-hour sustained thermal throttling and memory leak behavior on the 2-core i5-6300U CPU.
- Large-database query latency (100k+ events, 1M+ detections, multi-site deployments, PostgreSQL vacuum/bloat effects).
- Disk-full graceful handling (disk check omits incoming batch size and output transcode sizes) and PostgreSQL + media backup/restore verification.
