# 01 — Current VIMAS System & Gap Analysis

> [!IMPORTANT]
> **DEFERRED EXECUTION GATE:** This document records the verified engineering reality of VIMAS at commit `5eca0ea` (`2026-12-30`). All future-platform capabilities derived from this analysis are **DEFERRED until the remaining 36/70 audit findings are closed**.

---

## 1. Authoritative Codebase Baseline (`commit 5eca0ea`)

| Layer | Verified Current Implementation | Actual Constraints & Scaling Blockers |
|---|---|---|
| **Backend API** | FastAPI modular monolith (`backend/app/main.py`, **21 route modules** in `backend/app/api/routes/`), synchronous SQLAlchemy 2.0 sessions (`pool_size=10`, `max_overflow=10`, `statement_timeout=30s`). | Single-process in-memory singletons (`MonitoringService`, `AnalysisManager`, `WebSocketHub`, `StreamSessionManager`, `_activity_rate_buckets`) prevent multi-worker horizontal scaling without external coordination. |
| **Database** | PostgreSQL 18.3 (**42 ORM tables**, **25 Alembic migrations**, head `e7a3c9f1d452`, **`alembic check == 0`**), 66 `JSONB` cols + 4 GIN indexes, 32 `CHECK` constraints, `0` unindexed FKs, append-only triggers on `case_activities` & `audit_logs` (+ SHA-256 hash chain). | Single-node relational DB; no partitioning/TimescaleDB for multi-million detection tables (`DB-001` SHA-256 evidence gaps, `DB-003` cascade deletes, `DB-005` timestamp drift, and `PRV-002` retention scheduler remain open). |
| **Frontend** | React + TypeScript + Vite 6.4.6 SPA (**22 views** in `frontend/src/views/`, **86/86** unit tests, self-hosted `@fontsource` fonts, strict `script-src 'self'` CSP, EN/SW i18n, served statically by FastAPI). | Browser SPA only — **not** yet packaged as a native Linux/macOS desktop app (`DST-001`–`DST-008`). `UX-001`–`UX-004` accessibility/UX fixes remain open. |
| **AI Inference** | Isolated Python 3.12 subprocess workers (`pt_worker.py`, `onnx_worker.py`, `vehicle_worker.py`) with SHA-256 + `pickletools` integrity gate (`SEC-005`) and offline telemetry suppression (`PRV-004`). | **CPU-only i5-6300U development machine**; `yolo26n.pt` still depends on Ultralytics AGPL-3.0 + PyTorch; Fire/Smoke dataset has severe leakage (`AI-002`/`AI-003`); VehicleDINO INT8 postprocessing bug (`AI-001`) disabled by kill-switch; zero Tanzanian ANPR accuracy dataset (`AI-004`). |
| **Media & Storage** | Local filesystem `./data/{uploads,snapshots,recordings,analysis,evidence,logs}` (`340` live files) + FFmpeg/FFprobe with `-protocol_whitelist file,pipe`. | Local POSIX disk only — no S3/MinIO object store abstraction for multi-machine nodes; `392/414` live `evidence_assets` lack SHA-256 (`DB-001`); same-second snapshot filename collisions (`PRF-003`). |
| **Security & Auth** | RFC 7519 HS256 JWT (30m TTL) + HttpOnly rotating refresh cookie + CSRF + TOTP MFA + DB login rate limiting + 60s single-use media tickets + active WS/MJPEG revocation + multi-site tenancy (`user_site_memberships`) + AES-256-GCM per-record salted credential vault + SSRF/DNS-pinning + `defusedxml` ONVIF + append-only hash-chained `audit_logs`. | **All 16 `SEC-001`–`SEC-016` findings are `[SOLVED]`**. Missing: mTLS node-to-node identity (`SPIFFE/SPIRE`), OIDC/federated SSO, media encryption-at-rest (`PRV-003`), and camera privacy-masking zones (`PRV-003`). |

---

## 2. Module-by-Module Verification Matrix (F01–F11)

| Module | What Exists & Works (`5eca0ea`) | Incomplete / Unverified | Scaling Blocker | Future Dependency |
|---|---|---|---|---|
| **F01 Site & Camera Inventory** | Sites, areas, zones, camera inventory, bulk CSV import, archive/restore, site tenancy (`SEC-012`, `FNC-004`). | No geographic coordinates (lat/lon/road segment/corridor heading) on sites/cameras. | Single-node hierarchy only; no global node namespace (`node_id`). | Federated routing & GIS road-network indexing require geo-tagged cameras. |
| **F02 Detection, Track, Event & Evidence** | Canonical tables, savepoint-isolated ingestion (`FNC-002`), private-job isolation (`SEC-002`/`003`), human review provenance. | **`DB-001`** (392 unhashed live assets), **`DB-003`** (cascades/outbox), **`DB-005`** (DTS/VFR timestamps). | Local disk storage; no time-based table partitioning for `detections`. | Evidence chain-of-custody & federated two-phase evidence pull depend on `DB-001`/`DB-003`/`DB-005`. |
| **F03 Camera & Recorder Connectivity** | RTSP/ONVIF SOAP (`defusedxml`), PTZ auto-stop, NVR retrieval, AES-256-GCM vault + loopback proxy (`SEC-013`, `FNC-005`). | **ZERO physical IP camera / NVR / PTZ verification (`DOC-003`)**; ONVIF Profile M metadata not ingested. | Per-stream OpenCV/FFmpeg CPU decoding inside backend process (`PRF-001`). | 50-camera regional node requires MediaMTX/NVDEC ingestion decoupled from API process. |
| **F04 Multi-Camera Live Wall** | Priority ranking, batched wall queries, MJPEG preview + viewer plate blur (`PRV-001`, `FNC-006`). | Browser MJPEG memory scaling untested beyond small synthetic counts (`PRF-002`). | MJPEG re-encodes every frame on CPU; untenable at 50 cameras. | WebRTC/WHEP or HLS low-bitrate substream fan-out required for 50+ cameras & mobile. |
| **F05 Zone & Motion Intelligence** | Polygons, virtual lines, directional crossing, occupancy, dwell (`FNC-007`). | Live dwell still uses wall-clock instead of monotonic time (`DB-005`). | Coupled to single-node frame loop. | Foundation for regional traffic queue-length & directional vehicle counting. |
| **F06 Intelligent Event Search** | Structured search, EN/SW bilingual parser, keyset CSV export, `LIKE` escaping (`FNC-008`, `SEC-014`/`016`). | Only searches `events`; no global topbar cross-entity search (`09_UNIVERSAL_SEARCH_SPECIFICATION.md`). | `ILIKE` on unindexed text cols degrades on multi-million rows without `pg_trgm`/FTS. | Basis for Universal Search & Federated Query Adapter. |
| **F07 Operational Analytics & Reporting** | Dynamic stale policy, timezone/DST buckets, review backlog, formula-safe CSV (`FNC-009`). | No traffic-specific corridor KPIs (flow rate, density, queue length, congestion index). | Real-time aggregations over raw `events`/`detections` without rollups. | City-wide traffic dashboard requires materialized/roll-up aggregates. |
| **F08 Object & Track Intelligence** | Aspect-ratio isotropic trajectories, O(n+m) sweep-line proximity, capability reporting (`FNC-010`). | Strictly single-source/camera scoped (correct — no cross-camera Re-ID). | In-memory observation fetches for long tracks. | Federated cross-node candidate matching must preserve probabilistic vs continuous-track separation. |
| **F09 Camera Health & Reliability** | DB `worker_leases` leader election, hysteresis, keyframe decode probe, incident lifecycle (`FNC-011`). | No physical device soak verification (`DOC-003`). | Single-region worker pool. | Extends cleanly to regional node heartbeat & federation health telemetry. |
| **F10 Incident & Case Management** | Optimistic concurrency (`version_id_col` + `FOR UPDATE`), append-only `case_activities`, `ON DELETE RESTRICT` links, human-verification gate (`FNC-012`, `PRV-006`). | No inter-node case reference / cross-agency warrant envelope. | Single-node cases only. | Federated vehicle/person queries must bind to an authorized F10 case reference. |
| **F11 Vehicle Intelligence / ANPR** | FastALPR + FastPlateOCR + OpenVINO attributes + TZ plate validator + watchlist + viewer masking (`PRV-001`). | **Unvalidated prototype (`AI-001`, `AI-004`, `AI-007`)**: zero Tanzanian field dataset; VehicleDINO disabled; CPU-bound (`~7.78 s/crop` when enabled). | Single subprocess worker queue; cannot sustain 50 live ANPR streams on CPU. | Primary payload for Mwenge ↔ Makumbusho federated vehicle intelligence once validated. |

---

## 3. Complete Remaining Audit Backlog (`36` Open Findings Blocking Future Work)

| Phase | Open Audit Finding IDs | Severity Summary | Why It Blocks Future Strategy |
|---|---|---|---|
| **Phase 2 (Database & Retention)** | `DB-001` (H), `DB-003` (H), `DB-005` (M), `PRV-002` (H) | 3 High, 1 Medium | Cannot federate evidence or scale storage without SHA-256 chain of custody, non-destructive referential provenance, truthful timestamps, and automated retention. |
| **Phase 3 (AI/CV Validity)** | `AI-001`–`AI-005` (5C), `AI-006`–`AI-007` (2H), `AI-008` (M) | 5 Critical, 2 High, 1 Medium | Unvalidated Fire/Smoke and Tanzanian ANPR models cannot feed city-wide safety or traffic intelligence. |
| **Phase 4 (Frontend & UX)** | `UX-001` (H), `UX-002`–`003` (2M), `UX-004` (L) | 1 High, 2 Medium, 1 Low | Accessibility, error-boundary, and UI reliability gaps must close before adding Universal Search overlay. |
| **Phase 5 (QA & Verification)** | `DOC-002` (C — partial), `DOC-001` (H), `DOC-003` (H) | 1 Critical, 2 High | Need PostgreSQL CI matrix, Playwright E2E, and truthful docs before platform expansion. |
| **Phase 6 (Performance & Ops)** | `PRF-001`–`004` (4H), `PRF-005`–`006` (2M) | 4 High, 2 Medium | Single-node backpressure, concurrency, backup/restore, and observability must be solid before 50-camera clustering. |
| **Phases 7–9 (Desktop, Licensing, Privacy)** | `DST-001`–`005` (5C), `DST-006`–`008` (3H), `PRV-003` (H), `INF-001` (I), `INF-002` (L) | 5 Critical, 4 High, 1 Low, 1 Info | Licensing (AGPL-3.0/CompCars/FFmpeg), Linux/macOS packaging, and PDPC privacy controls gate every commercial/public deployment. |
