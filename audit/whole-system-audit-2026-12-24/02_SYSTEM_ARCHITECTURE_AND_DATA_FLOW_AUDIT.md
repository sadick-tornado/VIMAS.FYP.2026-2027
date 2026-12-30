# VIMAS System Architecture & Data-Flow Audit (Current State Only)

> **Scope Note:** All descriptions and diagrams in this document depict the **actual system discovered in the current checkout** (`25f3a12` + 188 uncommitted working-tree entries) as of `2026-12-24`. No replacement architecture or redesign is proposed.

---

## 1. Actual Process, Runtime & Service Topology

VIMAS is not a single executable or desktop bundle (`VIMAS-AUD-DST-001`). At runtime, full functionality requires **nine distinct process/runtime layers** spanning **four separate Python virtual environments**, Node.js/Vite, PostgreSQL, and system FFmpeg/FFprobe (`VIMAS-AUD-DST-002`, `VIMAS-AUD-DST-006`):

| Layer / Process | Executable / Interpreter | Runtime Scope & Ownership | Observed Limitations |
|---|---|---|---|
| **1. Browser Frontend SPA** | User's external web browser (Chrome/Firefox/Safari) | Renders React 18 SPA (`frontend/src/`), stores bearer token in `localStorage` | No desktop shell; `API_BASE = '/api'` relies on reverse proxy (`VIMAS-AUD-DST-001`) |
| **2. Vite Dev Server** | Node `v22.23.4` (`vite 6.4.5`) | Started by `scripts/start_linux.sh` (`npm run dev`), proxies `/api` & `/api/ws` to `localhost:8000` | Dev server used in launch script; binds `0.0.0.0` in `package.json` & `vite.config.ts`; CVE-2026-140097 (`VIMAS-AUD-SEC-007`, `VIMAS-AUD-DST-008`) |
| **3. FastAPI ASGI Process** | `.venv/bin/python` (**Python `3.15.2`**) + `uvicorn 0.54.0` | Hosts 20 route modules (185 OpenAPI routes), `WebSocketHub`, CORS, audit middleware, thread pools | Does not serve `frontend/dist`; no security headers; single-process in-memory state (`VIMAS-AUD-SEC-015`, `VIMAS-AUD-FNC-011`) |
| **4. PostgreSQL Server** | External `/usr/bin/postgres` (**PostgreSQL `18.3`** host; `16-alpine` compose) | Hosts 42 ORM tables + `alembic_version` | External daemon; default engine pooling with no timeouts (`VIMAS-AUD-DST-006`, `VIMAS-AUD-DB-004`) |
| **5. YOLO `.pt` Worker(s)** | `/home/sadickgalole/.venvs/vimas-yolo-cpu/bin/python` (**Python `3.12.16`**, 1.6 GiB) | Subprocess `pt_worker.py` (`torch 2.7.1+cpu`, `ultralytics 8.4.225`); JSON+raw-bytes stdio IPC | Hardcoded dev path; separate processes spawned by `MonitoringService` vs `VideoAnalysisEngine`; undrained `stderr` (`VIMAS-AUD-PRF-001`, `VIMAS-AUD-PRF-002`) |
| **6. Fire/Smoke ONNX Worker(s)** | `/home/sadickgalole/.venvs/vimas-phase5e-bench/bin/python` (**Python `3.12.16`**, 326 MiB) | Subprocess `onnx_worker.py` (`onnxruntime 1.32.0`, ~855 MiB RSS) | Hardcoded dev path; duplicated across live & analysis caches (`VIMAS-AUD-PRF-001`, `VIMAS-AUD-PRF-002`) |
| **7. Vehicle Intelligence Worker** | `/home/sadickgalole/.venvs/vimas-vehicle-ai/bin/python` (**Python `3.12.16`**, 563 MiB) | Single global subprocess `vehicle_worker.py` (`fast-alpr`, `fast-plate-ocr`, `openvino`, `onnxruntime`); JSON+base64-JPEG stdio IPC | Hardcoded dev path; single global `RLock` blocks live loop; OpenVINO ignores thread limits (`VIMAS-AUD-PRF-001`, `VIMAS-AUD-AI-007`) |
| **8. FFmpeg / FFprobe Subprocesses** | System `/usr/bin/ffmpeg` & `ffprobe` (`9.0.3`, GPLv3+) | Spawned per F03 preview stream (up to 4), per NVR download, per F09 RTSP probe, per video upload/preview/transcode | Credentials passed in argv; undrained `stderr=PIPE` deadlocks; missing timeouts & `-protocol_whitelist` (`VIMAS-AUD-SEC-013`, `VIMAS-AUD-SEC-016`, `VIMAS-AUD-PRF-002`) |
| **9. Background Threads (In-Process)** | Inside FastAPI Python process | `vimas-fifo-analysis-worker` (1 thread), `vimas-f09-health-worker` (1 thread + `ThreadPoolExecutor`), `CameraWorkerPool` (up to 4 capture + 4 inference threads), `vimas-rtsp-*` (up to 4 preview threads), untracked NVR retrieval daemon threads | Uncoordinated dual decoder pools; lock/race hazards; non-leader uvicorn workers never fail over (`VIMAS-AUD-PRF-001`, `VIMAS-AUD-FNC-007`, `VIMAS-AUD-FNC-011`) |

### Current System Architecture Diagram

```mermaid
flowchart TB
    subgraph Client["User Browser (External)"]
        SPA["React 18 SPA (localStorage token, API_BASE=/api)"]
    end

    subgraph DevProxy["Vite Dev Server (Node 22, vite 6.4.5, host 0.0.0.0)"]
        Vite["Vite HTTP + WS Proxy (:5173)"]
    end

    subgraph Backend["FastAPI / Uvicorn Process (Python 3.15.2, 127.0.0.1:8000)"]
        API["20 API Routers (185 OpenAPI paths) + Audit Middleware"]
        WS["WebSocketHub (/api/ws — flat global broadcast set)"]
        Mon["MonitoringService (Legacy cameras, 4 OpenCV workers + 4 infer threads)"]
        F03["StreamSessionManager (F03 camera_inventory, 4 FFmpeg preview threads)"]
        F05["LiveSpatialAnalytics (in-memory tracks & cooldowns)"]
        Ana["AnalysisManager (1 FIFO worker thread + CachedModelSessionManager)"]
        F09["HealthMonitorWorker (flock lease + ThreadPoolExecutor)"]
        NVR["RecordingRetrievalManager (untracked daemon threads)"]
    end

    subgraph AIWorkers["External Python 3.12.16 Subprocess Workers (Hardcoded /home/sadickgalole/.venvs)"]
        PT["pt_worker.py (YOLO26n .pt — duplicated live/analysis)"]
        ONNX["onnx_worker.py (Fire/Smoke ONNX — duplicated live/analysis)"]
        VEH["vehicle_worker.py (FastALPR + OpenVINO + VehicleDINO — global RLock)"]
    end

    subgraph Infra["Local Host Infrastructure & External Services"]
        PG["PostgreSQL 18.3 (42 ORM tables, 127.0.0.1:5432)"]
        FS["Local Filesystem (./data/ unencrypted, ./models/weights/, ~/.cache/)"]
        FF["System FFmpeg / FFprobe (9.0.3, GPLv3+)"]
        CAM["IP Cameras / ONVIF / NVR (Unverified physically; DNS SSRF gap)"]
        EXT["External Internet (Google Fonts, Ultralytics sync, GitHub/HF caches)"]
    end

    SPA -->|"HTTP/WS + ?token="| Vite
    SPA -.->|"Every page load"| EXT
    Vite -->|"/api & /api/ws"| API
    Vite -->|"/api/ws"| WS
    API --> PG
    API --> Mon
    API --> F03
    API --> F05
    API --> Ana
    API --> F09
    API --> NVR
    Mon --> PT
    Mon --> ONNX
    Mon --> VEH
    Mon --> F05
    Mon --> WS
    Mon --> CAM
    Ana --> PT
    Ana --> ONNX
    Ana --> VEH
    Ana --> FF
    F03 --> FF
    F09 --> FF
    F09 --> CAM
    NVR --> FF
    FF --> CAM
    PT -.->|"Unqualified weights / sync=true"| EXT
    VEH -.->|"Missing ~/.cache / openvino-telemetry"| EXT
    Mon --> FS
    Ana --> FS
    NVR --> FS
```

---

## 2. Trust Boundaries & Security Architecture

| Trust Boundary | Crossing Mechanism | Actual Controls Observed | Confirmed Weaknesses Crossing This Boundary |
|---|---|---|---|
| **TB-1: Browser ↔ Vite/Backend** | HTTP JSON, Multipart Uploads, MJPEG `<img>`, `<video>`, `WS /api/ws` | Bearer HMAC token in `Authorization` header (API) or `?token=` query string (WS/media); CORS allowlist | Token stored in `localStorage`; `?token=` leaks in logs (`frontend.log:55`); no CSP/security headers; Vite `6.4.5` RCE on `0.0.0.0`; Starlette `1.10.0` multipart DoS (`VIMAS-AUD-SEC-007`, `008`, `010`, `015`) |
| **TB-2: Role & Private-Job Isolation** | `current_user`, `require_permission`, `require_admin`, `_assert_job_visible` | 3 global roles (`admin`, `operator`, `viewer`); job-level `user_id` check on selected routes | Zero site-level isolation; arbitrary file read via `/api/observations/evidence`; cross-user leakage on `/api/events`, `/api/observations/*`, job-deletion `SET NULL`; 4 `viewer` plate masking bypasses; deactivated users keep WS/MJPEG (`VIMAS-AUD-SEC-001`..`003`, `011`, `012`, `PRV-001`) |
| **TB-3: Backend ↔ External Cameras / LAN / Internet** | `cv2.VideoCapture`, `ffmpeg`, `ffprobe`, `http.client` (ONVIF SOAP), UDP WS-Discovery | F03 `validate_device_host()` (default `resolve_dns=False`), regex XML check, TLS fingerprint pinning (on create) | `resolve_dns=False` everywhere (DNS SSRF/rebinding); `is_test_source` overrides loopback ban; legacy `/api/cameras` has zero SSRF/file checks; TLS check omitted on recorder PATCH; FFmpeg lacks `-protocol_whitelist`; credentials in argv (`VIMAS-AUD-SEC-004`, `013`, `016`) |
| **TB-4: Backend ↔ AI Model Files & Subprocess Workers** | `subprocess.Popen` stdio pipes, `ultralytics.YOLO()`, `onnxruntime`, `openvino` | Path containment inside `models_dir` on registration; `expected_sha256` parameter | Pickle deserialization (`weights_only=False`) runs *before* SHA-256 check; no runtime SHA-256 check on load; undrained stderr deadlocks; IPC desync (`VIMAS-AUD-SEC-005`, `VIMAS-AUD-PRF-002`) |
| **TB-5: Backend ↔ Host Filesystem & PostgreSQL** | SQLAlchemy ORM, `Path` reads/writes, `fcntl.flock` | `.env` configuration, `APP_SECRET` / `DEVICE_CREDENTIAL_KEY` | World-readable `.env` (`0644`); committed placeholder secret bypasses guards; unencrypted video/crop media; 94.7% evidence lacks SHA-256; 73 schema diffs (`VIMAS-AUD-SEC-006`, `015`, `DB-001`, `DB-002`) |

---

## 3. Representative End-to-End Data Flows (Actual vs Broken Links)

### 3.1 Live Camera Preview vs Live Monitoring Flow

```mermaid
sequenceDiagram
    participant UI as Browser UI
    participant F03 as F03 StreamSessionManager (camera_inventory)
    participant Mon as MonitoringService (legacy cameras)
    participant AI as PT/ONNX/Vehicle Workers
    participant F05 as LiveSpatialAnalytics
    participant DB as PostgreSQL + ./data/
    participant WS as WebSocketHub

    Note over F03,Mon: Dual uncoordinated tables & decoder pools (up to 8 decoders; monitoring_owned=True never used)
    UI->>F03: POST /connectivity/cameras/{inv_id}/stream/start
    F03->>F03: Spawn ffmpeg (auth URI in argv; leaked slot if viewer never opens)
    UI->>F03: GET /stream/preview?token=... (no DB is_active check)

    UI->>Mon: POST /monitoring/start
    Note right of Mon: CRITICAL BUG (FNC-001): sync def calls asyncio.get_running_loop() -> HTTP 500
    Mon->>AI: General PT (1s) + Fire/Smoke ONNX (2s; cached boxes re-injected) + Vehicle (sync RLock)
    Note right of AI: Fire/Smoke error swallowed; camera stays online (AI-006)
    Mon->>F05: process_live_frame() (returns early on empty frames -> stale occupancy, FNC-006)
    Mon->>WS: Broadcast detection.update (UNMASKED plate_text to ALL sockets incl. viewer, PRV-001)
    Mon->>DB: Write F02 Detections/Tracks ONLY on legacy RuleEngine triggers; F05 events lack source_id/tracks
    Mon->>DB: Flush VehicleSightings after 10s idle (lost on stop(); no full_frame_evidence_id)
```

### 3.2 Offline Video Upload → Inference → F02/F05/F11 → Search / Reports / Cases Flow

```mermaid
flowchart LR
    U["1. Upload / Batch / Dataset Import\n(No FFmpeg timeout or protocol_whitelist;\n500MB uploaded before F01 validation)"] --> Q["2. Single FIFO Thread\n(concurrency config ignored;\ndelete/queue race)"]
    Q --> D["3. OpenCV Decode + FFprobe PTS\n(PTS!=F02 offset; up to 3GB frame buffer;\nVFR drift in annotated mp4)"]
    D --> I["4. Cached PT + ONNX + Global Vehicle Worker\n(Duplicate workers vs Live;\nVehicleDINO reads arr[0,0];\nJPEG recompression on plate crops)"]
    I --> C["5. Results JSON + DB Checkpoint\n(O(N^2) full-JSON DB write every 2s;\nraw host paths written in results.json)"]
    C --> F02["6. F02 Ingest + Auto F05 + F11 Sightings\n(CRITICAL BUG FNC-002: undefined logger\ncrashes & rolls back ALL rows on F05 events;\n392/414 evidence_assets have NULL sha256)"]
    F02 --> S["7. F06 Search / F07 Reports / F08 Tracks\n(Unmasked plates in Event.title;\nNVR RETRIEVED_RECORDING bug;\nF07 top-30 & F09 bias; F08 aspect distortion)"]
    S --> K["8. F10 Cases & Review\n(Non-atomic version check;\nreopen traps escalation;\nunlink/job delete declassifies private data)"]
```

---

## 4. Architectural Weaknesses & Data-Flow Inconsistencies Summary

1. **Dual Camera & Decoder Architecture (`VIMAS-AUD-PRF-001`, `VIMAS-AUD-SEC-004`, `VIMAS-AUD-SEC-013`):** Legacy `cameras` (used by `MonitoringService` with OpenCV + Fernet encryption + zero SSRF checks) coexists alongside F01/F03 `camera_inventory` + `camera_connections` (used by `StreamSessionManager` with FFmpeg + AES-256-GCM + partial SSRF checks). Credentials, capability certainty, health states, and decoder budgets drift across the two subsystems.
2. **Broken Private-Job Isolation Propagation (`VIMAS-AUD-SEC-001`, `VIMAS-AUD-SEC-002`, `VIMAS-AUD-SEC-003`):** Privacy of uploaded video analyses is inferred dynamically from `job_id -> video_analysis_jobs.user_id`, yet `Event.job_id`, `Detection.job_id`, `ObjectTrack.job_id`, `EvidenceAsset.job_id`, and `VehicleSighting.job_id` all declare `ON DELETE SET NULL`. Deletion (or unlinking in F10) turns `job_id` to `NULL`, which every downstream query treats as globally visible live data.
3. **In-Memory Single-Process State vs Multi-Worker Claims (`VIMAS-AUD-FNC-011`, `VIMAS-AUD-PRF-004`):** `WebSocketHub`, `MonitoringService`, `StreamSessionManager`, `LiveSpatialAnalytics`, `AnalysisManager._queue_order`/`_jobs`, `ptz._stop_timers`, and `health_monitor_worker` counters all reside in single-process Python memory, breaking under multi-worker ASGI (`uvicorn --workers N`) or container scaling.
4. **Cross-Layer Capability & Enum Drift (`VIMAS-AUD-FNC-008`, `VIMAS-AUD-FNC-010`, `VIMAS-AUD-DB-004`):**
   - `video_analysis_jobs.state` holds mixed-case `'completed'` (5 rows) and `'COMPLETED'` (22 rows) in live PostgreSQL.
   - F06 `parser.py` emits `RETRIEVED_RECORDING` while F02/F03 persist `NVR_RECORDING`.
   - F05 persists uppercase `ZONE_ENTRY` while `GET /api/analytics/events` and F06 `EVENT_TYPE_TO_F05_RULE` compare lowercase.
   - F06 `/api/search/meta` and F08 `/api/tracks/capabilities` still claim ANPR/vehicle colour/make-model are unsupported despite active F11.
   - WebSocket emits `vehicle.watchlist_match` while docs specify `vehicle.watchlist`.
5. **Missing Links Between Persistence, Filesystem & Retention (`VIMAS-AUD-PRV-002`, `VIMAS-AUD-DB-001`, `VIMAS-AUD-DB-003`):** File writes occur outside database transaction boundaries (orphaning JPEGs/MP4s on rollback/delete), `RETENTION_DAYS` is unread anywhere, and evidence assets are served without cryptographic hash verification.
