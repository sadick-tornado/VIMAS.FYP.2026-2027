# VIMAS — Team Presentation Preparation Guide

**Presentation:** 17 December 2026  
**Project:** Vision-Based Intelligent Monitoring and Alert System (VIMAS)  
**Team:** Member 1, Member 2, Member 3  
**PowerPoint referenced:** [VIMAS_FYP_Mid_Semester_Presentation-v6.pptx](../Downloads/VIMAS_FYP_Mid_Semester_Presentation-v6.pptx)  
**Role source:** [VIMAS_TEAM_ROLES_AND_PRESENTATION_KNOWLEDGE_BASE.md](../Downloads/VIMAS_TEAM_ROLES_AND_PRESENTATION_KNOWLEDGE_BASE.md)

## 1. How to use this guide

This is a study and Q&A guide, not a script to memorize. Read your role section, then review the shared system explanation, the slides you will present, and the defense questions.

The role document assigns **ownership**; it does not prove who wrote each file. Therefore:

- Explain the area you were assigned to lead. Claim individual contributions only when you can support them with a PR, commit, test, or other evidence.
- PowerPoint v6 is the latest deck I found in Downloads and contains six slides. The first slide lists the team members, but the role document does not map those names to Member 1/2/3. Agree on that mapping before presenting.
- The repository contains many uncommitted changes. This guide does not attribute those changes to any individual.
- Always distinguish between something **shown on a slide**, **implemented**, **automatically tested**, **walked through in a browser**, and **tested on physical hardware**. These are different verification states.

## 2. VIMAS at a glance

VIMAS is a local-first video monitoring system that helps operators review video events. It receives video, analyzes frames using available models, organizes detections into tracks/events, stores relevant evidence, and presents results for operator review.

```text
Camera or video file
  -> acquire and read frames
  -> AI detection (only supported models/classes)
  -> tracking and rule/zone analysis
  -> event proposal + evidence/provenance
  -> API + database/files
  -> monitoring, search and review UI
  -> human operator reviews and decides
```

### Technical terms to know

| Term | Simple explanation |
|---|---|
| **Detection** | The model identifies a class in one frame and returns a bounding box and confidence score. |
| **Tracking** | Connects related detections across frames in one video/session. A track ID does not prove a person's identity or establish cross-camera identity. |
| **Event** | A time-bounded record that groups observations/detections with rule context; it is not necessarily a human-confirmed incident. |
| **Evidence** | A snapshot, video, or export associated with a source/event; availability depends on the underlying file. |
| **PTS** | Presentation Timestamp of the media. It places frames on the video timeline instead of relying only on an assumed frame number/FPS. |
| **ONNX** | A model format supported by ONNX runtimes. A static FP32 export still has a fixed input shape and runtime dependencies. |
| **Parity** | A comparison of outputs from two model implementations on the same input. Good parity does not mean good accuracy against ground truth. |
| **False positive** | A model or rule produces an alert that is not confirmed as the target event. |
| **RBAC** | Role-Based Access Control: permissions depend on a user's role, such as admin, operator, or viewer. |

### Core technology stack

- **Frontend:** React, TypeScript, Vite.
- **Backend:** Python, FastAPI, Pydantic, SQLAlchemy.
- **Database and schema history:** PostgreSQL, Alembic migrations.
- **Video/camera:** OpenCV; FFmpeg/FFprobe for media probing, conversion, and timestamps.
- **AI:** YOLO models (general and fire/smoke, depending on the installed model); ONNX Runtime for ONNX inference.
- **Security:** scrypt password hashing, signed bearer tokens, RBAC; camera/device secrets have storage and redaction controls that depend on the module.
- **Local runtime:** Project documentation describes separate worker subprocesses for Python 3.12 AI dependencies and the Python 3.15 backend environment. Explain this as the documented engineering solution, and check that the demo host is configured consistently.

## 3. PowerPoint v6 — slide by slide

| Slide | Main message | Suggested presenter |
|---|---|---|
| 1. Title | Introduce VIMAS, the team, programme, and supervisor. | Team introductions; Member 1 opens the presentation. |
| 2. Problem and Objectives | CCTV fatigue, cloud cost/latency/privacy, model silos, data leakage, and project objectives. | Member 1. |
| 3. Related Work and Gap | Strengths/limitations of prior work and where VIMAS fits. | Member 1; Members 2 and 3 should be ready to explain how their areas address the gap. |
| 4. Methodology | Data/AI pipeline, software development, and measurements. | Member 1 covers dataset/model/backend; Member 2 covers video/camera acquisition; Member 3 covers UI/review. |
| 5. Significance to Society & Timeline | Safety, CPU affordability, local privacy, and human review. | Member 3 covers the operator/UI and human review; Member 2 covers camera and local-deployment context. |
| 6. Conclusion | Objectives, contribution, and future work. | Member 1 closes; each member adds one takeaway or limitation. |

The deck presents **claims**, not all the evidence behind them. Use Section 4 to prepare evidence for numeric claims and clarify any status differences.

## 4. Evidence and limits of claims on the slides

These are important points to review before the defense. Some repository documents describe different development snapshots and do not fully agree.

| Deck/prompt claim | Evidence found | Safe way to explain it |
|---|---|---|
| D-Fire had `964` cross-split leakage groups; Union-Find grouping produced `11,021` groups without cross-split leakage. | Described in [FIRE_SMOKE_TRAINING.md](docs/FIRE_SMOKE_TRAINING.md) and [MIDSEMESTER_PPT_PROMPT.md](docs/MIDSEMESTER_PPT_PROMPT.md). Grouped dataset: train `13,227`, val `3,589`, test `4,711`. | Explain that dHash/sequence similarity identified related frames, then Union-Find kept each source group within one split. This reduces leakage; it does not prove the model is unbiased or has a particular accuracy. |
| CPU pipeline achieved `10.77 images/s` on an i5-6300U. | Raw report: `/home/sadickgalole/vimas-benchmarks/phase5e/run_20261206_041414/benchmark_report.md`. It measures the standalone ONNX fire/smoke end-to-end pipeline on 96 validation images over 3 repetitions; 2 intra-op threads, mean `92.82 ms`, P95 `125.95 ms`, peak RSS `854.57 MiB`. | You may quote the number with its conditions. It is **not full VIMAS FPS**, dual-model live-monitoring throughput, or a guarantee for multiple cameras. Raw ONNX graph-only throughput was `12.06 images/s`; do not confuse the two metrics. |
| ONNX parity was `60/60` (`100%`). | The deck and prompt state `60/60`; [FIRE_SMOKE_EXPORT.md](docs/FIRE_SMOKE_EXPORT.md) still says actual Colab export/parity artifacts need confirmation. I did not find `export_verification.json` or `prediction_parity.json` in the benchmark results checked here; they may be in Google Drive. | Before presenting it as a verified result, locate the Colab parity report. If it is unavailable, identify it as a result reported in the deck/prompt. Explain that parity compares PyTorch with ONNX; it is not accuracy against ground truth. The documented parity protocol used CPU for both models; do not claim a GPU-vs-CPU cross-device test without its evidence. |
| `87/87` videos passed validation. | [MIDSEMESTER_PPT_PROMPT.md](docs/MIDSEMESTER_PPT_PROMPT.md) reports `87/87` FFprobe/OpenCV checks; [VIDEO_ANALYSIS_PLATFORM.md](docs/VIDEO_ANALYSIS_PLATFORM.md) describes importing the video corpus. | This is a **media compatibility audit** (the videos could be probed/opened), not `87/87` successful fire/smoke detections, model accuracy, or a false-alarm test. |
| False-alarm-per-hour / Phase 5F results. | [FIRE_SMOKE_TEMPORAL_VALIDATION.md](docs/FIRE_SMOKE_TEMPORAL_VALIDATION.md) defines the protocol and formulas, but `/home/sadickgalole/vimas-benchmarks/phase5f` was not present during this review. The deck also lists video timestamping/evaluation as future work. | Say that final temporal evaluation remains future work unless the team has newer Phase 5F output and manual ground-truth annotations. Do not invent FA/hr, precision, recall, or F1. |
| The slide says `96` passing pytest checks. | That is the count in the deck snapshot. The later [F10 handover](docs/F10_INCIDENT_AND_CASE_MANAGEMENT_HANDOVER.md) reports a backend regression suite of `146 passed, 1 skipped`; F09 reported `143 passed, 1 skipped`. | Explain that `96` was the test count at the deck snapshot; the later F10 report records `146 passed, 1 skipped`. Do not mix backend tests with frontend unit tests or imply the manual browser walkthrough passed. |
| The UI is complete/has been walked through. | F06–F10 handovers report frontend typecheck/build and unit tests; manual interactive browser walkthroughs are marked `NOT_VERIFIED`. | You may say that builds/typechecks and automated tests were performed according to the handovers. Do not claim every workflow was manually verified in a browser unless the team has since completed that walkthrough. |
| Camera interoperability / PTZ / NVR. | [F03](docs/F03_CAMERA_CONNECTIVITY.md) describes implementation/protocol flows, but physical IP camera, ONVIF, NVR/DVR, and PTZ hardware are marked `NOT_HARDWARE_VERIFIED`. | Describe the code/prototype and mock/test-stream results if available. Do not say it works with every camera or that PTZ/NVR was tested on physical hardware without evidence. |
| “100% local LAN” / privacy. | The architecture is local-first; [13-security-and-privacy.md](docs/13-security-and-privacy.md) describes localhost defaults, authentication, password hashing, encrypted camera credentials, and storage limitations. | Say the operational application is intended to process footage locally. Project documentation says AI training/development used Colab; do not expand the claim to say data never left the local environment at any stage. Also note that video files/snapshots are not encrypted at rest by the application. |

**Rule:** If a claim differs between the deck, prompt, source code, and handover, identify the source and date/snapshot of the number or status. Do not guess.

## 5. MEMBER 1 — Project Lead, AI & Backend Systems

### Role in simple terms

Member 1 explains how the backend receives requests, manages data, runs analysis/inference, and connects detections, tracks, events, and evidence. This member also leads the deck's AI methodology and dataset explanation. AI output is an observation/proposal; the operator confirms it.

### Files to start with

- Backend entry point and API registration: `backend/app/main.py`
- Models/database: `backend/app/database/models.py`, `backend/app/database/session.py`, `backend/migrations/versions/`
- AI abstraction/runtime:
  - `backend/app/services/ai/base.py`
  - `backend/app/services/ai/yolo.py`
  - `backend/app/services/ai/fire_smoke.py`
  - `backend/app/services/ai/onnx_runtime.py`, `onnx_worker.py`
  - `backend/app/services/ai/pt_runtime.py`, `pt_worker.py`
- Video processing/tracking: `backend/app/services/analysis/engine.py`, `jobs.py`, `media.py`, `temporal.py`, `video_tracker.py`, `phase5f_export.py`
- Unified observations/timestamps: `backend/app/services/observations/service.py`, `timestamps.py`, `exporter.py`
- Representative routes: `backend/app/api/routes/analysis.py`, `observations.py`, `events.py`, `models.py`
- AI/data scripts: `scripts/ai/prepare_dfire.py`, `remediate_dfire_leakage.py`, `train_fire_smoke.py`, `export_fire_smoke.py`, `evaluate_fire_smoke.py`, `benchmark_fire_smoke_cpu.py`, `validate_fire_smoke_videos.py`
- Read: [02-system-architecture.md](docs/02-system-architecture.md), [F02 handover](docs/F02_UNIFIED_DETECTION_EVENT_EVIDENCE.md), [FIRE_SMOKE_TRAINING.md](docs/FIRE_SMOKE_TRAINING.md), [FIRE_SMOKE_EXPORT.md](docs/FIRE_SMOKE_EXPORT.md), [FIRE_SMOKE_BENCHMARK.md](docs/FIRE_SMOKE_BENCHMARK.md), [VIDEO_ANALYSIS_PLATFORM.md](docs/VIDEO_ANALYSIS_PLATFORM.md).

### Points to explain in the defense

1. **Why local-first?** It reduces dependence on cloud services/internet and avoids sending footage off-site during operation; deployment still requires access controls, retention policies, and host/storage protection.
2. **Why two models?** General-object and fire/smoke models have different class taxonomies. Separate roles make their capabilities clearer and allow separate model selection. Actual detection capability depends on the weights, not the application name.
3. **Detection versus tracking:** Detection is a result for one frame; tracking connects observations within a video/session.
4. **What is data leakage?** If near-duplicate images or frames from the same scene are split between training and test sets, the test set may be too similar to training data and produce an unrealistically optimistic evaluation.
5. **Why PTS?** Videos can have variable frame rates or irregular timestamps; PTS represents the media timeline more accurately than assuming `frame/FPS`.
6. **Why is `10.77 images/s` not live-camera FPS?** That benchmark measures a standalone fire/smoke model pipeline. Live VIMAS also performs decoding, general-model inference, tracking/rules, and stream encoding.
7. **Parity is not accuracy.** Parity asks whether PyTorch and ONNX outputs agree on a sample; accuracy requires ground truth and model evaluation against annotations.

### Likely questions

- **Q: What happens when the detector produces a false positive?**  
  **A:** It is recorded as a model observation/proposal with provenance. Thresholds/temporal rules can help reduce transient alerts, but an operator should review the evidence; the system should not present an AI proposal as a confirmed fact.
- **Q: Why not store every frame as an event?**  
  **A:** A detection is a frame-level observation; an event groups a rule-related occurrence. Treating every frame as an event would create excessive records and make review harder. The system uses persistence policies and links evidence to relevant triggers/jobs.
- **Q: How do you evaluate the fire/smoke model?**  
  **A:** Separate held-out image evaluation, ONNX parity, CPU benchmarking, and video temporal/false-alarm evaluation. Each answers a different question; quote only results with an available report.
- **Q: Can the model identify clothing colour or license plates?**  
  **A:** Not simply because tracking exists. Capability depends on a model trained and verified for that attribute; we do not claim attributes that the model does not provide.
- **Q: What is the main AI limitation?**  
  **A:** Results depend on the weights, camera/video conditions, environment, and validation coverage; detection cannot guarantee that every event will be recognized.

## 6. MEMBER 2 — Camera Infrastructure & Device Integration

### Role in simple terms

Member 2 explains the video source: how camera inventory is organized, how streams are tested/opened, and how the system handles connection states and errors. Distinguish **camera metadata** from **a camera that has actually connected**.

### Files to start with

- Camera capture abstraction: `backend/app/services/cameras/source.py`, `worker.py`
- Connectivity services: `backend/app/services/connectivity/rtsp.py`, `onvif.py`, `nvr.py`, `ptz.py`, `security.py`, `service.py`, `state_machine.py`
- Site/camera registry: `backend/app/services/site_registry.py`, `backend/app/api/routes/sites.py`
- Connectivity API: `backend/app/api/routes/connectivity.py`, `cameras.py`
- Shared database entities: `backend/app/database/models.py`
- UI integration point: `frontend/src/views/SitesCameras.tsx`, `CameraConnectivityPanels.tsx`
- Read: [F01 handover](docs/F01_SITES_AND_CAMERA_INVENTORY.md), [F03 handover](docs/F03_CAMERA_CONNECTIVITY.md), [06-camera-configuration.md](docs/06-camera-configuration.md).

### Points to explain in the defense

1. **IP camera / RTSP / ONVIF are not the same thing:** RTSP is used for media streaming; ONVIF is a protocol/service family for device discovery and querying device/media capabilities. An NVR/DVR may provide channels/recordings, depending on the adapter and device.
2. **F01 versus F03:** F01 camera inventory stores metadata; F03 adds connection configuration/state, probes, previews, and recorder workflows.
3. **Resource limits:** Stream previews are bounded/shared according to F03/F04 documentation. The number of camera tiles does not mean all streams are opened simultaneously.
4. **Credentials:** Do not show passwords, credential-bearing RTSP URLs, tokens, or secrets in slides/logs/demos. Explain vault/redaction at a high level.
5. **Failure handling:** A camera may be offline, have failed authentication, be unsupported, or return an error; the UI should show the real state, not fabricate an online status.
6. **Physical testing:** The F03 report says physical hardware has not been verified. Be clear about whether a test used a mock/test stream or a real device.

### Likely questions

- **Q: Does the system work with every camera?**  
  **A:** We cannot guarantee every device. It depends on protocol, authentication, codec, endpoint, and device capabilities; the connection and media stream must be tested for each environment.
- **Q: How are RTSP and ONVIF different?**  
  **A:** RTSP is used to access a media stream; ONVIF helps discover devices and query information/capabilities. Support for one does not automatically prove support for the other.
- **Q: What happens when a camera disconnects?**  
  **A:** Health/connectivity state reports probe/connection failure and a sanitized error. Do not claim automatic-reconnection reliability beyond what has been tested.
- **Q: How are camera credentials protected?**  
  **A:** Use encrypted credential storage/handling, redact secrets from responses/logs, limit access, and do not expose raw URLs. Never use a real secret in the presentation.
- **Q: Have you tested ONVIF/PTZ/NVR on hardware?**  
  **A:** Answer according to the device evidence. The F03 handover says physical verification is not confirmed; say so if no newer test has been done.

## 7. MEMBER 3 — Frontend, Monitoring Interface & User Experience

### Role in simple terms

Member 3 explains how the operator uses the system to view sites/cameras, the monitoring wall, analysis, events/evidence, and search/report/case workflows. The UI communicates with the backend through a typed API layer; UI state is not the source of truth for camera/model status.

### Files to start with

- App/navigation/shared shell: `frontend/src/App.tsx`, `frontend/src/components/ui.tsx`
- API client: `frontend/src/services/api.ts`
- Main views: `frontend/src/views/LiveMonitor.tsx`, `VideoAnalysis.tsx`, `Events.tsx`, `SitesCameras.tsx`, `CameraWall.tsx`, `ZoneAnalytics.tsx`, `EventSearch.tsx`, `ReportsAnalytics.tsx`, `ObjectTracks.tsx`, `CameraHealth.tsx`, `Cases.tsx`
- Feature helpers: `frontend/src/services/streamCoordinator.ts`, `wallLayout.ts`, `zoneGeometry.ts`, `searchHelpers.ts`, `reportHelpers.ts`, `trackHelpers.ts`, `healthHelpers.ts`, `caseHelpers.ts`
- Styling: `frontend/src/styles.css`
- Build setup: `frontend/package.json`
- Read: [F04 handover](docs/F04_MULTI_CAMERA_WALL_AND_PRIORITY_MONITORING.md), [F05 handover](docs/F05_ZONE_AND_MOTION_INTELLIGENCE_HANDOVER.md), [F06 handover](docs/F06_INTELLIGENT_EVENT_SEARCH_AND_EVIDENCE_RETRIEVAL_HANDOVER.md), [F07 handover](docs/F07_OPERATIONAL_ANALYTICS_AND_REPORTING_HANDOVER.md), [F08 handover](docs/F08_ADVANCED_OBJECT_INTELLIGENCE_AND_TRACK_ANALYTICS_HANDOVER.md), [F09 handover](docs/F09_CAMERA_HEALTH_AND_RELIABILITY_MONITORING_HANDOVER.md), [F10 handover](docs/F10_INCIDENT_AND_CASE_MANAGEMENT_HANDOVER.md).

### Points to explain in the defense

1. **UI flow:** The operator chooses a site/camera/video; the frontend sends a request; the API returns typed data/status; the UI shows loading, empty, error, unavailable, or actual data states.
2. **Camera wall:** Tile layout is a UI preference; concurrent stream limits still apply on the backend.
3. **Priority monitoring:** Attention ranking helps prioritize operator review; it is not a verified “risk score” or an autonomous threat decision.
4. **Search:** The natural-language parser is deterministic/constrained according to F06 documentation; it is not a free-form LLM and cannot search unsupported identity/clothing attributes.
5. **Events/review:** The UI should distinguish `MODEL_PROPOSED`, `HUMAN_VERIFIED`, `HUMAN_REJECTED`, and `UNCERTAIN`.
6. **Testing:** Frontend build/typecheck and unit tests differ from a browser walkthrough. F06–F10 handovers mark manual browser walkthroughs `NOT_VERIFIED`; do not claim usability/E2E verification if it has not been done.

### Likely questions

- **Q: How does the frontend get data?**  
  **A:** Typed helpers in `frontend/src/services/api.ts` send REST requests to FastAPI; the UI handles response/error states. WebSocket is used for some live updates, depending on the workflow.
- **Q: What happens when the API fails?**  
  **A:** The UI should show the appropriate error/offline/unavailable state instead of fabricated data or a false “online” status.
- **Q: Does the priority sidebar decide who is a threat?**  
  **A:** No. It ranks operator attention using event attributes; it does not confirm a threat.
- **Q: Does a successful build prove usability?**  
  **A:** No. Build/typecheck verifies compilation; unit tests verify tested helper behavior; manual browser walkthrough/usability is a separate verification step.
- **Q: Why might the video player say unavailable?**  
  **A:** Evidence may be metadata only, a snapshot, a missing file, or a video that cannot be played. Truthfully showing “unavailable” is better than displaying a fake player.

## 8. Questions every member should be able to answer

- What problem does VIMAS address, and who is its primary user?
- Why is the system local-first rather than cloud-dependent?
- How are detection, track, event, and human review different?
- What comes from AI, and what decision is left to the operator?
- What limitations do you acknowledge at this stage?
- What does the CPU benchmark mean, and what does it not mean?
- What evidence shows that a feature was tested? Was it an automated, browser, or physical-hardware test?
- What would you improve in the next semester?

### Suggested general answer about limitations/future work

“VIMAS demonstrates a local video-analytics pipeline and workflows, but results depend on the model, video source, and environment. We distinguish AI proposals from human review. We do not claim universal camera compatibility, production FPS for multiple cameras, or false-alarm performance without sufficient hardware and ground-truth evaluation. Next steps are to complete Phase 5F temporal evaluation and manual annotations, perform a browser walkthrough, and run a soak test on the target camera hardware.”

## 9. Night-before demo and rehearsal

1. **Confirm the role-to-name mapping** for the names on slide 1; do not assume Member 1 is the first presenter without agreement.
2. Open PowerPoint v6 and rehearse all six slides. Each presenter should prepare a transition sentence to the next speaker.
3. Keep raw evidence nearby for every numeric claim:
   - CPU: `benchmark_report.md`, `benchmark_summary.json`, and checksum file.
   - Parity: `prediction_parity.json` + `export_verification.json` from Colab/Drive if continuing to claim `60/60`.
   - Video compatibility: report/manifest supporting the `87/87` media probes.
   - Tests: latest F10 handover or fresh test output.
4. Run a live demo only if the frontend, backend, database, migrations, and demo data have already been tested. Do not try camera/NVR/PTZ hardware for the first time in front of the panel.
5. If the live demo has not passed rehearsal, use genuine architecture/recorded evidence and clearly say the walkthrough is not verified; do not invent screenshots, online status, or AI results.
6. Ensure `.env`, passwords, tokens, credential-bearing RTSP URLs, private video, and personal information are not visible in terminals/screenshares.
7. Each member should answer one question from another role. This demonstrates shared understanding without confusing team ownership with individual contribution.

## 10. Quick reading list

1. [README.md](README.md) — setup, stack, and project boundaries.
2. [02-system-architecture.md](docs/02-system-architecture.md) — backend/video pipeline.
3. [MIDSEMESTER_PPT_PROMPT.md](docs/MIDSEMESTER_PPT_PROMPT.md) — presentation topic and figures used for the deck; cross-check against raw reports.
4. [FIRE_SMOKE_TRAINING.md](docs/FIRE_SMOKE_TRAINING.md), [FIRE_SMOKE_EXPORT.md](docs/FIRE_SMOKE_EXPORT.md), [FIRE_SMOKE_BENCHMARK.md](docs/FIRE_SMOKE_BENCHMARK.md), [FIRE_SMOKE_TEMPORAL_VALIDATION.md](docs/FIRE_SMOKE_TEMPORAL_VALIDATION.md) — data/model/evaluation stages.
5. [03-folder-structure.md](docs/03-folder-structure.md), [10-api-reference.md](docs/10-api-reference.md), [13-security-and-privacy.md](docs/13-security-and-privacy.md) — files, API, privacy, and security.
6. Read the handover for the feature you present and the handover for a feature it integrates with; F01–F10 are modules in one system, not separate projects.

