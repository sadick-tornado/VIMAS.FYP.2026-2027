# 05 — Camera & AI Computing Capacity Architecture (50 Live Cameras + 20 Concurrent Analysis Jobs)

> [!IMPORTANT]
> **DEFERRED EXECUTION GATE — DO NOT IMPLEMENT YET:**
> This document is part of the deferred strategic planning package (`planning/VIMAS_FUTURE_PLATFORM_STRATEGY_2026-12-30/`). **No multi-worker inference cluster, MediaMTX stream broker, or regional scaling changes may be implemented until ALL remaining audit remediation findings (`36/70` open at commit `5eca0ea`) and Section 19 production-readiness gates are completed.**
> **CAPACITY CLAIM DISCLAIMER:** The target of **50 live cameras + 20 concurrent recorded-video analysis jobs** is an **unverified design target**, NOT a measured capability of current VIMAS. No 50-camera or 20-job capacity may be claimed until measured under sustained benchmark conditions on target hardware.

| Metadata | Value |
|---|---|
| **Document ID** | `05_CAMERA_AND_AI_COMPUTING_CAPACITY.md` |
| **Authoring Date** | `2026-12-30` |
| **Verified Baseline** | Commit `5eca0ea`, single-node FastAPI + SQLAlchemy/PG 18.3, `CameraStreamCoordinator` (`backend/app/services/monitoring/manager.py`), `AnalysisManager` (`backend/app/services/analysis/jobs.py`), Intel Core i5-6300U (2 cores / 4 threads, CPU-only dev machine) |
| **Linked Open Audit IDs** | `VIMAS-AUD-PRF-001` through `VIMAS-AUD-PRF-006`, `VIMAS-AUD-AI-001`–`008` |

---

## 1. Fundamental Workload Separation

A core engineering flaw in naïve CCTV designs is treating "50 cameras" as a single uniform resource load. In VIMAS, **13 distinct workloads** have radically different CPU, GPU, VRAM, RAM, disk I/O, and network profiles:

| # | Workload Category | Dominant Resource | Current VIMAS Behaviour (`5eca0ea`) | Must Be Decoupled? |
|---|---|---|---|---|
| 1 | **RTSP Stream Ingest** | Network NIC + Demux CPU | OpenCV `VideoCapture` per live camera inside Python monitoring process | **YES** (zero-transcode RTSP/WebRTC broker) |
| 2 | **Operator Live Preview Fan-Out** | Network egress + browser decode | MJPEG/frame relay through FastAPI backend | **YES** (MediaMTX WebRTC/WHEP/HLS passthrough) |
| 3 | **Video Decode (H.264/H.265)** | Hardware NVDEC / QuickSync / VAAPI (or heavy CPU) | Software CPU FFmpeg/OpenCV decode inside Python threads | **YES** (hardware decode / low-FPS sub-stream sampling) |
| 4 | **General Object Detection (`yolo26n`)** | GPU Tensor/CUDA or ONNX/OpenVINO CPU | PyTorch CPU inference (`yolo26n.pt`) | **YES** (batched GPU ONNX/TensorRT inference worker) |
| 5 | **Fire & Smoke Detection (ONNX)** | GPU or ONNX Runtime CPU | Single-frame ONNX Runtime CPU | **YES** (temporal/sampled GPU worker) |
| 6 | **ANPR (FastALPR + FastPlateOCR)** | GPU/CPU (triggered on vehicle crops only) | Synchronous crop-level ONNX execution | **YES** (event-driven vehicle-crop queue only) |
| 7 | **Object Tracking & Continuity** | CPU + RAM (stateful per-camera) | Per-stream tracker state in Python | Keep partitioned per camera shard |
| 8 | **Zone / Line / Dwell Analytics (F05)** | Light CPU | In-process geometry evaluation | Partitioned alongside tracker shard |
| 9 | **Continuous / Event Recording** | Sequential Disk Write IOPS + Capacity | Event clips/snapshots only (`manager.py`) | Separate recording disk array / NVR passthrough |
| 10 | **Recorded-Video Batch Analysis (20 Jobs)** | Decode + GPU/CPU Inference + Disk R/W | Thread-pool inside FastAPI `AnalysisManager` | **YES** (isolated async batch worker pool) |
| 11 | **Historical Search & Analytics (F06/F07)** | PostgreSQL RAM, Disk IOPS, Indexes | Direct PG 18.3 queries (now pooled + `JSONB`/`GIN` from `DB-002`/`004`) | Separate PG tuning / read replica at scale |
| 12 | **Evidence Rendering & Hashing (`DB-001`)** | Disk I/O + CPU SHA-256 | Synchronous crop/clip write + SHA-256 | Async bounded I/O queue with strict commit ordering |
| 13 | **Federation Query & Telemetry** | Low network + PG indexed lookups | **NOT IMPLEMENTED** (`FUTURE`) | Dedicated lightweight federation API/worker |

---

## 2. Explicit Workload Model — 50 Live Cameras + 20 Concurrent Analysis Jobs

Because no real 50-camera + 20-job hardware benchmark exists today, all calculations below are **transparent engineering models** showing explicit assumptions and resource consequences across three operating profiles.

### 2.1 Profile Definitions & Assumptions

| Parameter | Profile A — Low-Resource | Profile B — Standard Regional | Profile C — High-Load / High-Res |
|---|---|---|---|
| **Live Cameras (`N_cam`)** | 50 cameras | 50 cameras | 50 cameras |
| **Live Ingest Stream** | 720p (1280×720), H.264, 15 FPS, ~2 Mbps | 1080p (1920×1080), H.264, 25 FPS, ~4 Mbps | 4K/2K (2560×1440+), H.265, 25–30 FPS, ~8 Mbps |
| **Sub-Stream for Analytics?** | Yes — 640×360 @ 10 FPS (~0.6 Mbps) | Yes — 720p @ 15 FPS (~1.5 Mbps); 1080p keyframe for ANPR | Main stream decode required for distant plates/small objects |
| **AI Sampling Rate (Live)** | 2 FPS general + 1 FPS fire/smoke (adaptive) | 5 FPS general + 2 FPS fire/smoke + event-triggered ANPR (15% frames) | 10 FPS general + 5 FPS fire/smoke + 5 FPS ANPR on traffic lanes |
| **Total Live Inference FPS** | **100 FPS** general + **50 FPS** fire | **250 FPS** general + **100 FPS** fire + **~38 crops/s** ANPR | **500 FPS** general + **250 FPS** fire + **250 crops/s** ANPR |
| **Simultaneous Live Previews** | 16 operator tiles (sub-streams) | 32 operator tiles (sub-streams + 4 full-HD focus) | 64 operator tiles across multi-operator wall |
| **Concurrent Batch Analysis Jobs (`N_job`)** | 20 jobs (720p, sampled @ 2 FPS, real-time 0.5×–1×) | 20 jobs (1080p, sampled @ 5 FPS, target 1× real-time) | 20 jobs (1080p/4K, sampled @ 10 FPS + ANPR + Fire, target ≥1×) |
| **Total Batch Inference FPS** | **40 FPS** general + **20 FPS** fire | **100 FPS** general + **40 FPS** fire + **~30 crops/s** ANPR | **200 FPS** general + **100 FPS** fire + **100 crops/s** ANPR |
| **Combined Aggregate Inference Load** | **~210 model-inferences/sec** | **~558 model-inferences/sec** | **~1,400 model-inferences/sec** |

### 2.2 Calculated Network, Storage & Memory Consequences

| Resource Dimension | Profile A — Low-Resource | Profile B — Standard Regional | Profile C — High-Load |
|---|---|---|---|
| **Camera Ingest Bandwidth (50 cams)** | ~100 Mbps sustained (~12.5 MB/s) | ~200 Mbps sustained (~25 MB/s) | ~400 Mbps sustained (~50 MB/s) |
| **Operator Preview Egress (Zero-Transcode WebRTC)** | ~16–25 Mbps | ~50–80 Mbps | ~150–250 Mbps |
| **30-Day Continuous Recording Storage (if enabled on node)** | ~32 TB raw (H.264 2 Mbps × 50 cams × 30d) | ~65 TB raw (4 Mbps × 50 cams × 30d) | ~130 TB raw (8 Mbps × 50 cams × 30d) |
| **30-Day Event Clips + Crops Only (No Continuous NVR)** | ~0.8–1.5 TB | ~2–4 TB | ~5–10 TB |
| **20 Batch Job Scratch + Encoded Output I/O** | ~20–40 MB/s mixed R/W; ~100 GB active scratch | ~60–120 MB/s mixed R/W; ~250 GB active scratch | ~150–300 MB/s mixed R/W; ~600 GB active scratch |
| **PostgreSQL Metadata Write Load** | ~200–500 rows/sec (detections/observations batched) | ~600–1,500 rows/sec (requires bulk COPY/batching + monthly partitioning) | ~2,000–5,000 rows/sec (requires partitioned tables + dedicated NVMe WAL) |
| **Single-Laptop (`i5-6300U` CPU-Only) Feasibility** | **IMPOSSIBLE** (~2–4 FPS total CPU capacity; ~50× deficit) | **IMPOSSIBLE** (~150× deficit) | **IMPOSSIBLE** (~350× deficit) |

> [!WARNING]
> **Critical Insight on Video Recording:** Storing 30 days of continuous 24/7 H.264 video for 50 cameras consumes **32 TB to 130 TB** per regional node. A regional VIMAS node should **separate continuous NVR/VMS recording storage** (dedicated RAID/NAS or existing hardware NVR) from **NVMe database & active batch-analysis scratch storage** so recording I/O cannot starve PostgreSQL or evidence writes.

---

## 3. Edge & Distributed Processing Topology Alternatives

```mermaid
flowchart LR
    subgraph EDGE ["Edge / Camera Layer [PROPOSED / REQUIRES HARDWARE VALIDATION]"]
        C1["50 IP Cameras / ONVIF Profile M\n(Main Stream + Low-Res Sub-Stream)"]
        J1["Optional Edge AI Box\n(e.g., Jetson Orin Nano / NX\n8-16 cameras per box)"]
    end

    subgraph MEDIA ["Ingest & Preview Layer [PROPOSED]"]
        MM["MediaMTX Stream Broker\n(Zero-Transcode RTSP -> WebRTC/WHEP\n+ Single Ingest Pull per Camera)"]
    end

    subgraph COMPUTE ["Regional Inference & Batch Workers [PROPOSED]"]
        LW["Live Inference Pool\n(GPU TensorRT/ONNX Batched Workers:\nGeneral + Fire/Smoke + Event-Triggered ANPR)"]
        BW["Isolated Batch Analysis Pool\n(20-Job Bounded Queue + Admission Control\nSeparate GPU/CPU Quota)"]
    end

    subgraph CORE ["Regional Data & API Plane [EXISTING BASE -> HARDENED]"]
        API["VIMAS Modular Monolith API\n(FastAPI + Auth + Search + Cases)"]
        PG[("PostgreSQL 18.3\n(Partitioned Observations/Tracks/Events)")]
        OBJ[("Evidence & Artifact Store\n(Immutable SHA-256 + Outbox)")]
    end

    C1 -->|"RTSP / ONVIF"| MM
    C1 -.->|"Optional local offload"| J1
    J1 -.->|"Structured Metadata + Crops"| API
    MM -->|"WebRTC/WHEP Preview (No API proxy)"| OP["Operator Multi-Cam Wall"]
    MM -->|"Sampled Sub-Stream + Keyframes"| LW
    LW -->|"Batched Detections/Tracks/Events"| API
    BW -->|"Job Progress & Results"| API
    API --> PG
    API --> OBJ
```

### Architecture Comparison: Avoiding Premature Microservices

| Architecture Option | Operational Complexity | Failure Surface | Performance Isolation | Fit for VIMAS Regional Node |
|---|---|---|---|---|
| **Option 1 — Current Single-Process Monolith** | Low | High (1 heavy batch job stalls live wall & HTTP API) | None | **UNSUITABLE** for 50 cams + 20 jobs |
| **Option 2 — Modular Monolith API + MediaMTX + Dedicated Worker Pools (Recommended)** | **Moderate** (4 clean deployable roles sharing one codebase/ORM) | **Low** (MediaMTX, Live Inference, Batch Workers, and API/PG restart independently) | **Strong** (live GPU quota isolated from batch queue) | **RECOMMENDED PRIMARY ARCHITECTURE** |
| **Option 3 — Full Fine-Grained Microservices (12+ services, Kafka, Kubernetes)** | **Very High** (requires dedicated SRE team, service mesh, distributed tracing) | High (network hops, schema drift, deployment fragility on low-bandwidth Tanzanian regional sites) | Strong | **REJECTED** — excessive complexity for single-region deployments |
| **Option 4 — Hybrid Edge + Regional (Jetson Orin Nodes + Regional Server)** | Moderate-High (fleet OTA management across field boxes) | Strong (edge survives WAN cut; reduces regional ingest bandwidth) | Strong | **RECOMMENDED ADD-ON** for distributed road intersections or bandwidth-constrained sites |

---

## 4. Load Management, Admission Control & Backpressure

VIMAS **must never** accept unbounded live streams or unlimited batch video-analysis jobs merely because the REST endpoint is reachable.

### 4.1 Hard Capacity Controls
1. **Live-First Resource Reservation:** Live camera safety monitoring (especially Fire/Smoke and Priority Monitoring F04) receives a **hard-reserved GPU/CPU budget (e.g., 70% compute quota)**. Recorded-video batch analysis is strictly constrained to the remaining **30% batch worker pool** (or dedicated batch GPU/node) so 20 concurrent uploaded videos can **never** starve live alerts.
2. **Explicit Admission Control on `POST /api/analysis/jobs`:**
   - Track exact active worker slots (`running_jobs`, `max_concurrent_jobs`) and durable queue depth (`queued_jobs`, `max_queue_depth`).
   - Enforce per-user fair-share limits (e.g., max `N` active + `M` queued jobs per non-admin user) and per-job limits (max duration, max file size, max resolution/FPS decode ceiling).
   - When `queued_jobs >= max_queue_depth`, return **HTTP `429 Too Many Requests`** (or `503 Service Unavailable` when workers are offline) with `Retry-After` and structured capacity telemetry.
3. **Adaptive Live Sampling & Graceful Shedding:**
   - Under sustained GPU/CPU pressure or thermal throttling (`>85°C` GPU/CPU), downgrade non-priority cameras from 5 FPS -> 2 FPS -> motion-triggered keyframes while keeping Priority Monitoring cameras (`F04`) and Fire/Smoke models at target cadence, and emit an explicit operator-visible **`DEGRADED_SAMPLING`** status banner (never silently drop frames).
4. **Shared Model Weight Registry (Zero Model Duplication):**
   - Today, separate worker threads/processes risk duplicating model weights in RAM/VRAM. Regional workers must serve batched inference via a shared GPU inference engine (e.g., **NVIDIA Triton Inference Server** or dedicated ONNX Runtime/TensorRT worker pool per GPU) so 50 cameras share **one** loaded copy of General YOLO, **one** Fire/Smoke model, and **one** ANPR pipeline per GPU.
5. **Capacity & Queue Telemetry Contract (`GET /api/system/capacity` — `PROPOSED`):**
   - Exposes: `active_live_cameras`, `configured_camera_budget`, `running_batch_jobs`, `queued_batch_jobs`, `max_queue_depth`, `estimated_queue_wait_seconds` (rolling p50/p90 of recent job throughput — labelled as estimate), `gpu_utilization_pct`, `vram_used_mb`, `thermal_throttle_active`, and `service_state` (`HEALTHY | DEGRADED_SAMPLING | AT_CAPACITY | WORKERS_OFFLINE`).

---

## 5. Defensible Hardware Sizing Scenarios & Evidence Tiers

> [!NOTE]
> Exact retail/import prices in Tanzania fluctuate significantly with FX rates, import duties, and hardware availability. Ranges below are **indicative USD planning ranges** based on current official/list enterprise hardware classes (2025–2026) and must be re-quoted prior to procurement. **None of these configurations are benchmark-verified with VIMAS yet.**

| Scenario | Target Workload | Indicative Compute & Storage Spec | Indicative Hardware Class Cost (USD, Excl. Cameras/Cabling/Import) | Primary Bottleneck |
|---|---|---|---|---|
| **Tier 1 — Home / Small Office (1–8 cams, 1–2 batch jobs)** | Profile A (low FPS) | 6–8 core x86_64/ARM desktop (16–32 GB RAM, Intel iGPU/OpenVINO or Apple Silicon, 1 TB NVMe) | ~\$600 – \$1,400 | CPU decode / RAM without GPU |
| **Tier 2 — Regional Entry (50 cams @ Profile A + 20 queued/4–8 active batch jobs)** | Profile A live + staggered batch | 1× Regional Server: 16-core CPU, 64 GB RAM, **1× NVIDIA L4 (24 GB VRAM)** or **RTX 4000 Ada (20 GB)**, 2× 2 TB NVMe RAID1 (DB/scratch) + 24–40 TB RAID6 (recording) + Dual PSU/UPS | ~\$6,000 – \$11,000 (server + storage) | Single GPU NVDEC / batch queue latency |
| **Tier 3 — Regional Standard (50 cams @ Profile B + 20 truly concurrent batch jobs)** | Profile B live + 20 simultaneous active batch jobs | **2-Machine Split:** (a) Core/Ingest/DB Server (16-core, 64 GB RAM, NVMe PG + MediaMTX, 10 GbE) + (b) Dedicated AI/Batch Server (24–32 core, 128 GB RAM, **2× NVIDIA L4 24 GB** — GPU 0 reserved for 50 live streams, GPU 1 reserved for 20 batch jobs) + NAS/NVR storage + UPS | ~\$16,000 – \$28,000 | Video decode bandwidth (NVDEC sessions) + PG write IOPS |
| **Tier 4 — Edge-Assisted Corridor (50 intersection cams across Mwenge/Makumbusho)** | Distributed road cameras with constrained WAN | **4–6× Industrial Edge AI Gateways** (e.g., **NVIDIA Jetson Orin NX 16 GB** / **Orin AGX** running DeepStream/TensorRT, 8–12 cams/box; ~\$800–\$2,500/unit) + 1× Regional Core/Batch Server (1× L4 GPU) | ~\$15,000 – \$25,000 + rugged enclosures/UPS | Field power reliability, ambient heat (35°C+ Dar es Salaam enclosures), OTA security |

### Official Hardware Verification Evidence — Four Distinct Tiers

| Verification Environment | What CAN Be Verified | What CANNOT Be Verified Here |
|---|---|---|
| **1. Current Development Laptop (`i5-6300U`, 2c/4t)** | Unit tests, queue/admission-control logic, DB partitioning schemas, API contracts, 1–2 synthetic stream logic tests. | 50-camera concurrency, 20-job throughput, GPU TensorRT parity, sustained thermal/memory stability. |
| **2. Dedicated Single Test Server (16+ core + GPU)** | Synthetic 50-RTSP stream replay via MediaMTX (`ffmpeg -re -stream_loop`), 20 concurrent MP4 batch jobs, GPU VRAM/NVDEC saturation, PG 18.3 sustained write latency, 24-hour soak test. | Multi-node WAN partition recovery, physical camera protocol quirks. |
| **3. Multi-Machine Lab Cluster (2–3 servers + netem WAN simulator)** | Separate Ingest/AI/Batch/DB scaling, worker crash & lease failover, Mwenge ↔ Makumbusho federation load under artificial latency/packet loss (`tc netem`). | Real IP camera H.264/H.265/ONVIF quirks, night/rain/headlight glare accuracy. |
| **4. Physical Camera & Field Deployment (Stage 10 — LAST)** | Real RTSP/ONVIF Profile S/T/M streams, physical PTZ/NVR/DVR behaviour, PoE/UPS resilience, ambient Dar es Salaam heat/humidity thermal throttling, real-world ANPR/Fire accuracy. | N/A — final production acceptance gate. |

---

## 6. Regional-Node Capacity Acceptance Criteria (`VIMAS-CAP-*`)

No regional deployment may claim 50-camera + 20-job readiness until **all** criteria below are empirically measured and archived in a reproducible benchmark report:

1. **50-Camera Sustained Live Soak (24 Hours):** 50 simultaneous RTSP streams (at declared Profile A or B resolution/FPS) sustained for ≥24 h with `<1%` unintended dropped inference ticks, zero memory leaks (RSS slope flat after 2 h warmup), and live-to-alert p95 latency `<= 2.0 s`.
2. **20-Job Concurrent Batch Execution:** 20 recorded-video analysis jobs submitted simultaneously complete without OOM kills, without pushing live fire/smoke detection latency above `2.5 s` p95, and without dropping active MediaMTX previews.
3. **Admission Control Under Overload:** Submitting a 21st..50th job triggers deterministic queuing up to `max_queue_depth` and HTTP `429` beyond capacity, returning accurate queue depth & ETA telemetry.
4. **Database & Search Responsiveness Under Load:** During the 50-cam + 20-job run, Universal Search and F06/F07 queries maintain p95 latency `<= 500 ms` on a dataset of `>= 5,000,000` detection/observation rows.
5. **Graceful Worker Crash Recovery:** Killing (`SIGKILL`) an active inference worker or batch worker recovers live streams within `<= 15 s` and marks/requeues interrupted batch jobs without corrupting evidence SHA-256 hashes or leaving orphaned files.
