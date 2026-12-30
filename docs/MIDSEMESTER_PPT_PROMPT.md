# VIMAS — FYP Mid-Semester Presentation Prompt (Copy-Paste Ready for Any Presentation AI)

> **How to Use This File:** Copy everything inside the **"MASTER PROMPT TO PASTE"** section below into your presentation-generation AI (e.g., Gamma, ChatGPT + Python-PPTX, Claude, Copilot, Gemini, Presenton, etc.). It contains **complete, verified technical context** about **VIMAS**, exact alignment with every Mid-Semester Presentation & Report rubric criterion, real measured datasets and hardware benchmarks, diagram/chart data, speaker notes, and Q&A defense preparation.
>
> *(Note: Where Google Colab Phase 5C Drive numbers live outside this local workspace, explicit `[INSERT FROM COLAB evaluation_summary.json]` tags are provided so your slides remain 100% factual and never invent metrics.)*

---

## MASTER PROMPT TO PASTE

You are an expert Academic Final Year Project (FYP) Presentation Designer, Computer Vision Engineer, and Software Architect. Your task is to design and generate a **polished, academically rigorous, visually compelling PowerPoint presentation (`.pptx` / 16:9 widescreen)** for the **Mid-Semester FYP Presentation** of a project titled:

**VIMAS — Vision-Based Intelligent Monitoring and Alert System**  
*(A Local-First, CPU-Efficient, Simultaneous Multi-Model Computer Vision Platform for Real-Time Surveillance, Early Fire & Smoke Hazard Detection, and Human-in-the-Loop Video Forensics)*

Assume you know **nothing prior** about this project. Use **strictly and accurately** all verified project facts, architecture, datasets, benchmarks, and engineering trade-offs provided below. **Do NOT fabricate or guess any unverified evaluation metrics or accuracy scores**—use exact verified figures provided here, and clearly label any `[INSERT FROM COLAB ...]` placeholders where noted.

---

### SECTION 1: COMPLETE VERIFIED KNOWLEDGE BASE ABOUT THIS PROJECT (VIMAS)

#### 1.1 What VIMAS Is
VIMAS (**Vision-Based Intelligent Monitoring and Alert System**) is a locally operated, privacy-preserving, modular monolith surveillance and video-analytics platform built specifically to run reliably on **affordable CPU-only commodity hardware** (no dedicated GPU required in deployment). It unifies:
1. **Real-Time Multi-Camera Monitoring & Configurable Wall (F01 / F03 / F04 / F09):** Hierarchical Site/Area/Zone/Camera Inventory (`F01`), RTSP/ONVIF discovery, capability-gated PTZ, NVR/DVR recording retrieval & shared `StreamSessionManager` (`F03`), configurable 1/4/6/9/custom Multi-Camera Wall with an explainable AI-Priority sidebar (`F04`), simultaneous dual-model AI inference, live MJPEG streaming, WebSocket telemetry, and non-secret background camera health reliability monitoring (`F09`).
2. **Offline Multi-Model Video Analysis, Spatial Analytics & Forensics (F02 / F05 / F06 / F07 / F08 / F10):** Multi-file drag-and-drop batch video upload (FFprobe + OpenCV verified), controlled read-only 87-video benchmark dataset import, persistent single-worker FIFO analysis queue surviving server restarts, true container PTS extraction, smooth `MultiObjectVideoTracker`, non-cropping native-dimension Dual Synchronized Preview (`Fit`, `1:1 Actual`, `25%–300%` Zoom & Pan), canonical F02 observations/tracks/events/evidence/reviews (`MODEL_PROPOSED` vs. `HUMAN_VERIFIED`), visual camera-relative polygon & virtual-line spatial analytics (`F05`), **bilingual English & Kiswahili natural-language event search** (`F06`), operational reporting & CSV exports (`F07`), track trajectory diagnostics (`F08`), and accountable operator incident case management (`F10`).
3. **Desktop HCI Compliance, Bilingual `EN | SW` UX & Local Security:** Isolated full-screen split Login/Register portal (14 verified local `1280×720` WebP visual assets + real-time animated forms), **28 linear-gradient themes** (14 light + 14 dark) with live hover preview, instant **English (`EN`) / Kiswahili (`SW`)** localization across UI, Help Center (`Help?` + `Help!`), humanized errors, and Event Search, `Ctrl+K` Command Palette, themed explicit-verb `<ConfirmDialog />` (`0` browser popups), `scrypt` password hashing, HMAC-signed JWT tokens, RBAC (`admin`, `operator`, `viewer`), Fernet-encrypted redacted camera credentials, audit/system logs, and PostgreSQL + Alembic persistence.

#### 1.2 Target Hardware & Real Deployment Constraints
- **Target Deployment Host:** Dell Latitude-class CPU-only laptop running **Fedora Linux 45 (Workstation Edition, Kernel `7.3.6`)**
- **CPU:** **Intel(R) Core(TM) i5-6300U @ 2.40 GHz** (**2 physical cores / 4 logical SMT threads**, Skylake architecture, **zero dedicated NVIDIA/AMD GPU**)
- **RAM:** **15.277 GiB** total system RAM
- **Engineering Challenge Solved by VIMAS:** Main backend `.venv` runs **Python 3.15.2**, for which prebuilt `onnxruntime` and `torch`/`ultralytics` wheels do not exist. Rather than downgrading or breaking the core application environment, VIMAS uses an **isolated persistent worker subprocess bridge** over binary/JSON pipes connecting Python 3.15.2 cleanly to **Python 3.12.16 CPU runtimes**:
  - **ONNX Fire/Smoke Worker** (`onnxruntime 1.32.0`, `CPUExecutionProvider`, `ORT_ENABLE_ALL`, conservative `2` intra-op / `1` inter-op threads)
  - **PyTorch/Ultralytics General Worker** (`torch 2.7.1+cpu`, `ultralytics 8.4.225`)

#### 1.3 Complete Technology Stack
- **Frontend SPA:** React `18.3.1`, TypeScript `5.7.2`, Vite `6.0.5`, Lucide React icons (`19` feature views across *Overview*, *Camera Wall*, *Live Monitor*, *Video Analysis*, *Event Search*, *Events*, *Incident Cases*, *Zone Analytics*, *Object Tracks*, *Reports & Analytics*, *Sites & Cameras*, *Camera Connectivity*, *Camera Health*, *Camera Manager*, *Resources*, *Settings*, *Security Users*, *Security Logs*, and isolated *Auth*; `13` shared HCI/UI/i18n/visual components; `18` typed service modules; `28` linear-gradient themes; full **English / Kiswahili** localization; `14` verified local `1280×720` WebP visual assets)
- **Backend API & Services:** Python `3.15.2`, FastAPI `>=0.115` (`19` API route modules, `18` modular domain service packages), Uvicorn, SQLAlchemy `2.x` (`38` ORM tables), Alembic (**`12` sequential migrations** up to single head `a93d4e7c2b15` — `0012_f10_incident_case_management`), Pydantic v2, Cryptography (Fernet), OpenCV Headless, NumPy, `psutil`
- **Media Engine:** System `FFmpeg` + `FFprobe` (`libx264` / `libopenh264`, `aac`, `H.264`, `-fps_mode passthrough` true PTS extraction, browser-playable H.264 caching for legacy `.avi` / MJPEG / `rawvideo` / `Indeo5` codecs)
- **Database:** PostgreSQL 14+ (Docker Compose on `127.0.0.1:5432`, isolated SQLite used strictly for automated tests)
- **AI Inference & Training Stack:**
  - **General Object Detector:** `YOLO26 nano` (`yolo26n.pt`, role: `general`, **80 COCO classes** including `person`, `car`, `truck`, `bicycle`, etc., `.pt` via isolated CPU worker)
  - **Specialized Fire & Smoke Detector:** `Fire/Smoke YOLO26n ONNX` (`fire_smoke_yolo26n_fp32_640.onnx`, `9.397 MiB`, role: `fire_smoke`, canonical classes `{0: "fire", 1: "smoke"}`, static FP32 `[1, 3, 640, 640]`, output `[1, 6, 8400]`, trained 100 epochs on Colab GPU with best checkpoint at Epoch 82)
  - **Simultaneous Multi-Model Execution:** Users can choose **Select All Models** (running General YOLO + Fire/Smoke ONNX together on every sampled frame/camera tick), **General Only**, or **Fire & Smoke Only**—both in Live Monitoring (including live hot-swapping) and in batch Video Analysis.

#### 1.4 Verified AI Dataset Engineering, Training & Benchmarks
1. **D-Fire Dataset Preparation & Sanitization (`dfire_prepared`):**
   - Total dataset: **21,527 images & labels** (`1,164` fire-only, `5,867` smoke-only, `4,658` both fire+smoke, `9,838` negative scenes).
   - Remapped inconsistent source labels (`0: smoke, 1: fire` -> VIMAS canonical `0: fire, 1: smoke`).
   - Bounding-box sanitization clamped `379` slightly edge-overflowing boxes to `[0, 1]` and dropped `18` degenerate zero-area boxes, leaving **`14,685` fire boxes** and **`11,854` smoke boxes**.
2. **Critical Scientific Discovery — Data Leakage Audit & Remediation (`dfire_grouped`):**
   - Original D-Fire pre-splits contained severe temporal/visual leakage: **64-bit dHash** + **RGB MAE** auditing uncovered **`1,421` exact dHash collision groups** (`964` cross-split groups!) because consecutive frames from the same static surveillance cameras were split across `train`, `val`, and `test`.
   - Built a **Union-Find connected-components clustering pipeline** (`remediate_dfire_leakage.py`) over verified dHash matches (`3,910` edges, RGB MAE $\le 18.0$) and consecutive sequence IDs (`6,596` edges, RGB MAE $\le 22.0$), forming **`11,021` independent scene groups** with **`0` cross-split leakage**.
   - Leakage-free splits: **`train`: 13,227** (`fire_only: 1,158`, `smoke_only: 3,803`, `both: 3,550`, `negative: 4,716`), **`val`: 3,589** (`smoke_only: 777`, `both: 423`, `negative: 2,389`, `fire_only: 0`), **`test`: 4,711** (`fire_only: 6`, `smoke_only: 1,287`, `both: 685`, `negative: 2,733`).
   - Known dataset limitation transparently documented: clustering fixed-camera `AoF*` sequences left only **6 standalone `fire_only` images** in `test` and **0** in `val` (though `fire` is heavily represented in `both`: `423` val / `685` test images, `1,945` fire test boxes), motivating real-world Phase 5F video validation.
3. **Training & ONNX Parity Validation (Google Colab GPU + CPU):**
   - Trained `YOLO26n` for **100 epochs** (`imgsz=640`, seed `42`, best epoch **82**, SHA-256 verified checkpoints). Fixed a subtle Colab/Ultralytics `path: .` resolution bug by generating runtime absolute-path YAMLs without mutating portable archives.
   - Exported FP32 static `[1, 3, 640, 640]` ONNX (`simplify=True`, no INT8 quantization).
   - Solved a real **PyTorch vs. ONNX parity failure** (initial match rate dropped to **88.89%**, `56/63`) caused by Ultralytics defaulting PyTorch `.pt` to minimum-rectangle `rect=True` padding vs. ONNX static square padding (`640×640`). Enforcing **`rect=False`** + exact 1-to-1 **Kuhn-Munkres (Hungarian) maximum-IoU assignment** (`IoU >= 0.95`) achieved **100% parity: `60/60` matched detections** across 32 deterministic validation images (mean IoU $\approx 1.0$, zero missing/extra boxes).
4. **Measured Hardware CPU Benchmark (Intel Core i5-6300U, Fedora Linux):**
   - Measured over `96` deterministic validation images (`32` both, `32` smoke-only, `32` negative) $\times$ `3` steady-state repetitions after `10` warm-up iterations:
   - **1 Intra-Op Thread (`inter_op=1`):**
     - Full CPU Pipeline (Letterbox + ORT CPU + Decode/NMS + Rescale): **139.82 ms mean** (`P95: 165.50 ms`), **7.15 images/s**, **33.6% avg sys CPU**, **853.13 MiB peak RSS**.
     - Raw ORT Graph only: **130.26 ms**, **7.68 img/s**.
   - **2 Intra-Op Threads (`inter_op=1`):** *(Recommended Default)*
     - Full CPU Pipeline: **92.82 ms mean** (`P95: 125.95 ms`), **10.77 images/s** (+50.6% speedup), **58.9% avg sys CPU**, **854.57 MiB peak RSS**.
     - Raw ORT Graph only: **82.92 ms**, **12.06 img/s**.
   - (`4` SMT threads intentionally skipped by default because `4 > 2` physical cores causes Hyper-Threading contention.)
5. **External Video Validation Dataset & Key Engineering Innovations:**
   - Curated **87 real-world fire/smoke/hard-negative videos** (`firesense_fire`: 27, `firesense_smoke`: 22, `kmu_short_distance_flame`: 22, `kmu_hard_negative_candidates`: 10, `kmu_wildfire_smoke`: 4, `kmu_short_distance_smoke`: 2), audited **87/87 PASS** across FFprobe & OpenCV (with `6` rawvideo clips safely normalized to MJPEG while keeping raw originals intact for preview).
   - **End-to-End Pilot Verification (`ssstik.io_1794984051678.mp4`, portrait `576×1024`, 1,800 frames):** Running both models simultaneously (`YOLO26 nano + Fire/Smoke YOLO26n ONNX`) @ 2.0 FPS detected **`person` (102)**, **`smoke` (130)**, **`fire` (136)**, and **`boat` (21)** across continuous tracked frames.
   - **Software & Usability Quality:** **`195` passing automated tests** — **`149` passing backend `pytest` tests** (`149 passed, 1 skipped, 0 failed` across 26 test suites covering auth, RBAC, encryption, rule engine, dual monitoring, Colab pipeline guards, ONNX parity, CPU benchmark, Phase 5F temporal rules, multi-model video engine, F01–F10 full platform suites, and Swahili NLP search) **+ `46` passing frontend Node.js unit tests** (`46 passed, 0 failed` across 12 test suites covering F04–F10 helpers, 28 themes, HCI compliance, visual asset WebP integrity, and EN/SW i18n) + `0` TypeScript errors, clean `1,629`-module Vite production build, and formal Desktop HCI Usability Evaluation (`0` Catastrophic / `0` Severe heuristic defects; `docs/HCI_USABILITY_EVALUATION.md`).

---

### SECTION 2: MANDATORY PRESENTATION & RUBRIC REQUIREMENTS

Structure the slide deck (**14–16 clean, visual, scannable slides**) so that **every single University Assessment Criterion** is explicitly visible and effortless for graders to score:

1. **Title Slide:** Project title, subtitle, FYP Mid-Semester Presentation label, student/presenter placeholder `[Student Name / Reg No / Supervisor / Date]`, clean system badge (`Python · FastAPI · React · ONNX · YOLO26n`).
2. **Presentation Outline (Organization):** Clear numbered roadmap showing exact coverage of Introduction, Problem Statement, Objectives, Significance to Society, Literature Review, Methodology, Timeline/Work Plan, Visual Architecture/Benchmarks, and Q&A Readiness. *(Note: Follows Mid-Semester Report guideline explicitly—focuses on Ch. 1–3 & Methodology while deferring exhaustive Chapter 4 System Design tables/schemas to the Final Report).*
3. **Introduction (Relevance & Completeness):** Context of CCTV proliferation vs. human monitoring fatigue; rise of urban/industrial fire hazards and perimeter security threats; what VIMAS delivers (a unified, local, CPU-viable AI surveillance + forensic video analysis platform).
4. **Statement of the Problem (Clarity — 5 Sharp Evidence-Backed Gaps):**
   - *Manual CCTV Monitoring Fatigue:* Operators miss brief or early-stage smoke/intrusion events in multi-camera feeds.
   - *Cloud AI Cost, Latency & Privacy Risks:* Streaming sensitive CCTV footage off-premise consumes bandwidth, adds network latency, and violates local privacy.
   - *Hardware Barrier (GPU Dependency):* Standard deep-learning VMS deployments assume expensive GPUs, failing on existing CPU-only institutional hardware.
   - *Single-Model Silos & Visual Flicker:* General object detectors miss fire/smoke; fire models miss people/vehicles; sub-FPS sampling causes strobe/blinking boxes without spatial-temporal tracking; standard dataset splits (e.g., raw D-Fire) suffer from severe cross-split frame leakage inflating reported accuracy.
   - *False Alarms & Ground-Truth Confusion:* Unfiltered frame predictions cause alert fatigue, while automated tools rarely separate `MODEL_PROPOSED` alerts from `HUMAN_VERIFIED` truth.
5. **Objective & Specific Objectives (Tightly Aligned with Problem Statement):**
   - **Main Objective:** To design, train, optimize, and validate **VIMAS**, a local-first, CPU-efficient, multi-model computer vision platform combining real-time surveillance alerting with forensic multi-video analysis.
   - **5 Specific SMART Objectives** mapped 1-to-1 to the problems above:
     1. Build a secure local multi-camera & video-forensics web platform (FastAPI + React + PostgreSQL + FFmpeg).
     2. Remediate temporal/visual leakage in D-Fire (`21,527` images) via perceptual hashing & sequence grouping and train a dedicated lightweight `{fire, smoke}` YOLO26n detector.
     3. Export and validate static FP32 ONNX inference achieving $\ge 98\%$ CPU prediction parity with PyTorch and benchmark real CPU latency/throughput on target 2-core hardware.
     4. Engineer simultaneous multi-model execution (**Select All Models**: General YOLO + Fire/Smoke ONNX) with smooth spatial-temporal tracking (`MultiObjectVideoTracker`) and zero-crop responsive Dual Preview.
     5. Implement Phase 5F-compliant temporal event aggregation, separating `MODEL_PROPOSED` outputs from `HUMAN_VERIFIED` annotations to quantify and minimize false alarms per hour.
6. **Significance of the Project to Society (Real-World Impact):**
   - **Life Safety & Property Preservation:** Earlier automated warning for incipient smoke/fire in campuses, warehouses, workshops, hostels, and small businesses before flames escalate.
   - **Economic Accessibility:** Runs on standard CPU hardware (`10.77 img/s` on a 2-core i5 laptop), removing the USD 1,000+ GPU requirement for SMEs and public institutions in developing regions.
   - **Data Sovereignty & Privacy:** 100% local on-premise execution—sensitive footage never leaves the organization's LAN.
   - **Human-Centric Trust & Safety:** Strict AI-observation disclaimers + human verification prevent blind automated panic while reducing operator blind spots.
   - **Methodological Rigor:** Openly solves and documents cross-split data leakage, setting an honest benchmark standard for academic fire-AI research.
7. **Literature Review (Relevance, Depth & Gap Analysis Matrix):**
   - Include a crisp **Comparative Literature Table** reviewing **5–6 relevant academic & system benchmarks**:
     1. *Venâncio et al. (2022, Neural Comput. & Appl.)* — D-Fire CNNs for low-power devices *(Strength: lightweight fire/smoke dataset; Gap: single-frame image focus, raw official splits contain sequential frame leakage across splits)*.
     2. *Venâncio et al. (2023, Neural Comput. & Appl.)* — Spatial-temporal fire patterns in video *(Strength: reduces transient false alarms; Gap: lacks general object/person co-detection & interactive forensic web workflow)*.
     3. *Jadon et al. (2019) — FireNet* — Specialized fire detection CNN *(Strength: mobile/embedded focus; Gap: limited smoke modeling and no multi-model rule engine)*.
     4. *Redmon / Jocher (Ultralytics YOLO Architecture) & ONNX Runtime* — Unified single-stage anchor-free detection + CPU graph execution *(Strength: fast multi-scale detection; Gap: default `rect=True` vs static ONNX mismatch if uncalibrated, heavy PyTorch dependency overhead)*.
     5. *FireSense & KMU Fire-Smoke Surveillance Video Benchmarks* — Real-world multi-condition videos including hard negatives (steam/fog/glare) *(Gap: disparate legacy codecs like rawvideo/Indeo5 break naive browser/OpenCV pipelines without FFprobe/FFmpeg normalization)*.
     6. *Existing NVR / Cloud VMS Platforms* — Commercial cloud/GPU alerting *(Gap: recurring cloud costs, privacy leakage, single-purpose black-box models without human-in-the-loop temporal manifest export)*.
   - **Synthesis:** Show clearly how VIMAS bridges these gaps simultaneously.
8. **Methodology — Two-Track Engineering & ML Pipeline (Clarity & Correlation to Objectives, Excluding Detailed Ch. 4 Design Diagrams):**
   - Track A (**Iterative Software & HCI Engineering**): Modular Monolith lifecycle—Core Platform (Auth/Cameras/Rules) -> Persistent FIFO Queue & Media Normalization -> Simultaneous Dual-Model Workers & `MultiObjectVideoTracker` -> Platform Foundations F01–F10 (Site Inventory, Canonical Observations, RTSP/ONVIF Connectivity, Camera Wall, Visual Spatial Zones, Bilingual EN/SW Event Search, Reporting, Track Intelligence, Health Monitoring, Incident Cases) -> Formal Desktop HCI Evaluation & Bilingual Localization -> `195` automated tests (`149` backend pytest + `46` frontend Node tests).
   - Track B (**Leakage-Free AI & MLOps Methodology**): Phase 5A Sanitation & Union-Find dHash/MAE Leakage Grouping -> Phase 5B Colab GPU Training (100 epochs) -> Phase 5C Held-Out Test Evaluation (`test` strict isolation) -> Phase 5D Static FP32 ONNX Export + Hungarian `IoU >= 0.95` CPU Parity (`rect=False`) -> Phase 5E Real Fedora i5-6300U CPU Benchmark -> Phase 5F Group-Aware Video Validation & False-Alarm Calibration.
   - *(Include explicit alignment table mapping Each Objective -> Methodology Phase -> Verification Artifact, while respecting the Mid-Semester Report scope excluding detailed Chapter 4 System Design specifications).*
9. **Multimedia Visual Slide 1 — High-Level Conceptual Workflow & Dataset Integrity Chart:**
   - **Diagram 1 (Data Flow Diagram):** Camera / Video Batch Upload -> FFprobe/PTS Validation -> Dual CPU Workers (`YOLO26n .pt` + `Fire/Smoke ONNX`) -> `MultiObjectVideoTracker` + Temporal Aggregator -> Dual Preview & Rule Alerts -> Human Review (`HUMAN_VERIFIED` vs `MODEL_PROPOSED`).
   - **Chart 1 (Dataset Remediation Stacked Bar / Breakdown Chart):** Comparing D-Fire Grouped Split counts (`train: 13,227`, `val: 3,589`, `test: 4,711`, `0` leakage groups vs `964` leaked groups in ungrouped split) + **87 Real-World Video Corpus Breakdown** (`FireSense Fire: 27`, `FireSense Smoke: 22`, `KMU Flame: 22`, `Hard Negatives: 10`, `KMU Wildfire: 4`, `KMU Smoke: 2`).
10. **Multimedia Visual Slide 2 — Measured Hardware Performance & Engineering Breakthroughs:**
    - **Chart 2 (Grouped Bar Chart from Real Fedora i5-6300U Benchmarks):** Comparing **1 Thread vs. 2 Threads** for *Full CPU Pipeline* (`7.15 img/s · 139.82 ms` vs. `10.77 img/s · 92.82 ms`, P95 `165.50 ms` -> `125.95 ms`) and *Raw ORT Graph* (`7.68 img/s · 130.26 ms` vs. `12.06 img/s · 82.92 ms`), alongside peak memory (`~855 MiB RSS`).
    - **Visual Callout Cards (Solved Engineering Challenges):**
      - *Parity Fix:* `rect=True` mismatch (`88.89%`) -> `rect=False` + Hungarian assignment (`60/60 = 100%` parity, mean IoU $\approx 1.0$).
      - *Tracking Continuity:* 2.0 FPS sampling box flicker -> `MultiObjectVideoTracker` EMA smoothing + diffuse plume consolidation (`100%` smooth intermediate frame continuity without fabricating JSON records).
      - *Uncropped Portrait Playback:* Grid crop fixed via `ResizeObserver` aspect-ratio assessment (`Fit Uncropped`, `1:1 Actual`, `25%–300%` Zoom/Pan).
      - *Multi-Model Simultaneous Execution:* `YOLO26 nano` (`person: 102, boat: 21`) + `Fire/Smoke ONNX` (`fire: 136, smoke: 130`) running together on `ssstik.io_1794984051678.mp4` (`576×1024`).
    - *(Optional placeholder callout box for held-out test metrics: `[INSERT HELD-OUT TEST METRICS FROM COLAB Drive evaluation_summary.json: Fire AP50 / Smoke AP50 / Overall mAP50 / mAP50-95]` — strictly labeled as user-populated from Colab Drive).*
11. **Project Work Plan & Timeline (Gantt Chart Slide):**
    - Visual horizontal Gantt chart spanning the full FYP lifecycle clearly divided into **Completed by Mid-Semester** vs **Second-Half / Final Defense Phase**:
      - *Completed (Weeks 1–7 / Up to Mid-Semester):*
        - Core VIMAS Platform (Auth, Cameras, Rules/Zones, Events, PostgreSQL/Alembic) — **Done**
        - Phase 5A–5B: D-Fire Sanitation, Union-Find Leakage Remediation (`0` leaked groups), & 100-Epoch Colab Training — **Done**
        - Phase 5C–5D: Colab Evaluation Notebook, FP32 ONNX Export & `60/60` CPU Parity Validation — **Done**
        - Phase 5E: Real Fedora i5-6300U CPU Benchmarking (`10.77 img/s` @ 2 threads) — **Done**
        - Phase 5F Tooling + Platform Upgrade: 87-Video Compatibility Audit (`87/87 PASS`), Multi-Model Simultaneous Engine, `MultiObjectVideoTracker`, Non-Cropping Zoom UI — **Done**
        - Platform Foundations F01–F10, Formal Desktop HCI Usability Compliance, Visual Asset Library (14 WebP assets), 28 Linear-Gradient Themes & Full Bilingual English/Kiswahili UI + Swahili NLP Search (`149` backend + `46` frontend tests passing) — **Done**
      - *Remaining (Post Mid-Semester -> Final Defense):*
        - Full Manual Event-Timestamp Annotation & Stage A/B Phase 5F Evaluation (Calibration -> Frozen Test `FA/hr` & Event F1 across 87 videos) — **In Progress**
        - Live Multi-Camera RTSP End-to-End CPU Stress & Soak Testing — **Planned**
        - Chapter 4 System Design, Final Evaluation Results, Thesis Report & Final Defense — **Planned**
12. **Conclusion & Q&A / Defense Readiness Slide:**
    - Concise summary of Mid-Semester readiness (working platform, verified CPU feasibility, leakage-free ML methodology, transparent limitations).
    - Invite questions cleanly.

---

### SECTION 3: DESIGN, MULTIMEDIA & SPEAKER-NOTE INSTRUCTIONS FOR THE PPT AI

Follow these strict visual and presentation rules:
- **Slide Density & Readability:** Never write walls of prose. Max **4–5 concise bullets per slide**, **10–18 words per bullet**, high-contrast sans-serif typography (e.g., *Inter* / *Segoe UI* / *Calibri*), title font $\ge 26\text{ pt}$, body $\ge 15\text{ pt}$, table/caption $\ge 12\text{ pt}$.
- **Consistent Academic Theme:** Deep Navy (`#0F172A`) primary headers, Slate (`#334155`) body text on clean off-white slides (`#F8FAFC`), highlighted with Semantic VIMAS Accent Colors: Signal Blue (`#2563EB`) for architecture/system, Emerald (`#10B981`) for general detections/passing metrics, Amber (`#F59E0B`) for smoke, and Crimson (`#EF4444`) for fire hazards.
- **Required Real Diagrams/Charts (Do Not Leave Empty Boxes):** Actually render vector shapes, clean flow diagrams, literature matrix tables, stacked bar charts (D-Fire & 87-video counts), benchmark bar charts (1T vs 2T `7.15` vs `10.77 img/s`), and a horizontal Gantt bar chart!
- **Presenter Speaker Notes on Every Slide:** For *each* slide, write clear, natural spoken **Speaker Notes** (60–90 seconds per slide, ~12–15 minutes total presentation) explaining *why* each engineering decision was made.
- **Dedicated Final Appendix (Not Displayed During Main Talk Unless Asked — For Q&A Accuracy):** Include **8 Anticipated Examiner Q&A Pairs** covering:
  1. *Why CPU-only + ONNX instead of GPU PyTorch?* (Cost/accessibility on i5-6300U; 50.6% speedup from 7.15 -> 10.77 img/s at 2 threads; ~855 MiB RSS).
  2. *Why train a separate Fire/Smoke model instead of fine-tuning General COCO?* (Preserves all 80 COCO classes `person`/`vehicle` intact while adding `{fire, smoke}`, enabling independent or simultaneous execution and failure isolation).
  3. *What was the data leakage discovery in D-Fire and how did you fix it?* (964 cross-split dHash sequence groups fixed with Union-Find dHash+MAE -> `11,021` leak-free groups, `0` cross-split overlap; honestly acknowledge 6 `fire_only` test images limitation).
  4. *Why did PyTorch vs. ONNX parity fail initially at 88.89% and reach 100% (60/60)?* (`rect=True` rectangular padding vs. static `640×640` ONNX padding fixed with `rect=False` + Hungarian bipartite assignment).
  5. *Why did boxes flicker at 2.0 FPS sampling and how does `MultiObjectVideoTracker` fix it without cheating metrics?* (Interpolates visuals only between consecutive inferenced frames while keeping stored `job.results` and Phase 5F JSON strictly limited to actual inferenced frames).
  6. *How do you run `ultralytics`/ONNX on Python 3.15.2?* (Isolated Python 3.12 CPU worker subprocess bridge over pipe without downgrading or breaking `.venv`).
  7. *How do you prevent AI predictions from silently becoming ground truth?* (Strict database & export separation: `MODEL_PROPOSED` vs `HUMAN_VERIFIED` status with explicit review workflow).
  8. *What is left for the second half of the FYP?* (Human timestamping on the 87-video corpus, frozen Stage B Phase 5F false-alarm/hour evaluation, RTSP multi-camera soak test, Chapter 4 System Design & final thesis).

---

### SECTION 4: ALSO NOTE — MID-SEMESTER WRITTEN REPORT ALIGNMENT

If asked to generate companion report outlines or speaker talking points, ensure the **Written Report structure** strictly matches the department's Mid-Semester Report rubric:
- **Chapter 1: Introduction** (Relevance to expected outcomes, Problem Statement clarity, General & Specific Objectives, Significance to Society, Scope & Limitations)
- **Chapter 2: Literature Review** (Detailed critical review & comparative table of >= 5 peer-reviewed papers and comparable surveillance systems, ending with identified research gaps)
- **Chapter 3: Methodology** (Detailed software + ML/MLOps methodology correlated directly with each objective: dataset curation, anti-leakage grouping, training, ONNX parity, CPU benchmarking, multi-model integration, and validation protocol)
- **EXCLUSION RULE:** Explicitly **EXCLUDE Chapter 4 (System Design)** from the Mid-Semester Report as instructed by the guidelines (keep high-level conceptual pipeline diagrams in Presentation / Ch. 3 Methodology only, reserving full UML, ER schemas, API specs, and UI wireframes for the Final Report's Chapter 4).
