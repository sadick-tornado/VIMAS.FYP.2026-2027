# 12 — Phased Implementation Master Roadmap (Dependency-Aware)

> [!IMPORTANT]
> **DEFERRED EXECUTION GATE — DO NOT IMPLEMENT YET:**
> Stages 3 through 10 below are **STRICTLY DEFERRED** until **Stage 1 (`VIMAS-STRAT-001`: remaining `36/70` audit findings)** and **Stage 2 (Core Platform Reliability & Desktop/Licensing Gates)** are 100% completed and verified. **No task from Stage 3+ may start prematurely.**

| Metadata | Value |
|---|---|
| **Document ID** | `12_PHASED_IMPLEMENTATION_MASTER_ROADMAP.md` |
| **Authoring Date** | `2026-12-30` |
| **Current Active Stage** | **Stage 1 / Stage 2 — Existing Audit Remediation (`34/70` fully `[SOLVED]` at `5eca0ea`; `36` remaining)** |
| **Hardware Validation Placement** | **STRICTLY LAST (Stage 10)** — after software, security, privacy, AI validity, and simulated benchmarks pass |

---

## 1. Transparent Prioritisation & Ranking Model

Every task is ranked using an explicit weighted formula (total `100` points) so exciting future features can **never** outrank unresolved security, privacy, or data-integrity shortcomings:

| Factor | Weight | Scoring Rule |
|---|---|---|
| **1. Security, Privacy & Data-Integrity Risk Reduction** | **35%** | Critical/High audit exposure = 35; New access boundary (Search/Federation) = 20–25; UX/Feature = 5–10 |
| **2. Dependency Blocker Value** | **25%** | Unblocks ≥3 downstream stages = 25; Unblocks 1–2 = 15; Leaf feature = 5 |
| **3. Technical Readiness (No Unresolved External/Hardware Gate)** | **20%** | Buildable & verifiable locally now = 20; Needs dedicated GPU server = 10; Needs legal/gov/physical HW = 0–5 |
| **4. User / Commercial Value Delivery** | **20%** | Direct immediate value to private/commercial VIMAS deployments = 20; Long-term ecosystem = 5–10 |

### Work Categories (A–F)
- **Cat A — Quick / Low-Risk Software Tasks:** Narrow scope, existing test harness, zero architectural change.
- **Cat B — Important Software Foundation Tasks:** Security, DB integrity, API contracts, AI validity, desktop/licensing readiness.
- **Cat C — Deep Architectural Research & Prototyping:** Distributed nodes, federation mTLS, 50-cam/20-job GPU pools, interoperability.
- **Cat D — Near-Term New Product Capabilities:** Universal Topbar Search, ONVIF Profile M ingestion.
- **Cat E — Future Product Strategy:** City traffic aggregation, public ETA app, home mobile app, institutional procurement.
- **Cat F — Physical Hardware & Field Validation (LAST):** Real IP cameras, PTZ, NVRs/DVRs, multi-server lab, field sites.

---

## 2. Dependency-Aware Stage Sequence (Stages 0–10)

```mermaid
flowchart TD
    S0["Stage 0: Current-State Verification\n[COMPLETED at 5eca0ea]"]
    S1["Stage 1: Close Remaining Audit Remediation\n(Steps 38-70: DB-003/001/005, PRV-002/003,\nAI-001-008, UX-001-004, PRF-001-006,\nDST-001-008, DOC-001-004)\n[ACTIVE — MANDATORY GATE]"]
    S2["Stage 2: Core Platform Reliability & Media Decoupling\n(MediaMTX Ingest, Admission Control, PG Partitioning)\n[DEFERRED]"]
    S3["Stage 3: Universal Topbar Search\n(pg_trgm/FTS API + 10-State Accessible Modal)\n[DEFERRED — NEAR-TERM POST-AUDIT]"]
    S4["Stage 4: Distributed Node Foundations\n(Node Identity PKI/SPIFFE, Sovereign Schema,\nOutbox & Data Classification Enforcement)\n[DEFERRED]"]
    S5["Stage 5: Regional Capacity Scaling\n(50 Live Cams + 20 Batch Jobs GPU Pool Benchmark)\n[DEFERRED — NEEDS GPU TEST SERVER]"]
    S6["Stage 6: Zero-Trust Federation\n(Mwenge <-> Makumbusho Broker, NATS Leaf,\n2-Phase Authorized Evidence Pull)\n[DEFERRED — NEEDS MULTI-MACHINE LAB]"]
    S7["Stage 7: City Traffic Intelligence & Public ETA App\n(Aggregated Telemetry + Valhalla/OSM/MapLibre)\n[DEFERRED — NEEDS LEGAL/DATA APPROVAL]"]
    S8["Stage 8: Government & Transport Integration\n(e-GA Cap.273, PDPC RCMIS/DPIA,\nDART/LATRA/TANROADS/Police Standards)\n[DEFERRED — REQUIRES EXTERNAL APPROVAL]"]
    S9["Stage 9: Future Home Mobile Application\n(Device Pairing, WHEP/TURN Relay, Push)\n[DEFERRED]"]
    S10["Stage 10: Physical Hardware & Field Validation\n(Real IP Cameras, ONVIF/PTZ/NVR, Multi-Server Field Soak)\n[DEFERRED — STRICTLY LAST]"]

    S0 --> S1 --> S2 --> S3
    S2 --> S4 --> S5 --> S6 --> S7 --> S8
    S2 --> S9
    S3 --> S10
    S6 --> S10
    S7 --> S10
    S9 --> S10
```

> **Adjustment Rationale vs Draft Concept:** `Stage 1` and `Stage 2` are tightly coupled to the existing **70-finding Master Remediation Plan** (`Steps 38–70`), ensuring zero duplicate tracks. **Stage 9 (Home Mobile Readiness)** branches cleanly off Stage 2 (API-first + MediaMTX) rather than waiting on Stage 8 (Government ITS), because home-owner mobile is strictly isolated from public-safety federation. **Stage 10 (Physical Hardware)** remains strictly last.

---

## 3. Master Ranked Task Register (Complete 18-Field Specification)

| Task ID | Name | Priority / Score | Category / Stage | Source Audit IDs | Root Problem / Opportunity | Expected Outcome | Technical Scope | Dependencies | External Approvals | Research Sources | Impl. / Verif. Complexity | Key Risks | Acceptance Criteria | Required Evidence | Hardware Required? | Stage Placement Rationale |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| **`VIMAS-STRAT-001`** | Complete Remaining 36/70 Audit Remediation Items (Steps 38–70) | **P0 (98)** | Cat B / Stage 1 | `DB-001/003/005`, `PRV-002/003`, `AI-001`–`008`, `UX-001`–`004`, `PRF-001`–`006`, `DST-001`–`008`, `DOC-001`–`004` | Core DB integrity, privacy retention, AI dataset/postproc defects, desktop packaging & licensing blockers remain open | 70/70 audit findings closed & Section 19 gates passed | Full Master Plan Phases 2–10 | None (active now) | Legal counsel for `DST-005`/`PRV-003` | Master Plan §21 | Very Large / High | Scope fatigue; shortcutting AI evaluation | 70/70 `[SOLVED]` in Master Plan | Live PG, pytest, Vitest, model parity, packaging reports | Partial (macOS/GPU for `DST-002`/`AI-*`) | Absolute prerequisite; nothing else is safe before this |
| **`VIMAS-CAP-001`** | Decouple Stream Ingest via MediaMTX + API Admission Control | **P1 (84)** | Cat B / Stage 2 | `PRF-001`, `PRF-003`, `PRF-004` | Python OpenCV ingest & MJPEG preview bottleneck live wall; unbounded job acceptance | Single camera pull via MediaMTX (WebRTC/WHEP) + deterministic queue limits (`429`) + `/api/system/capacity` | MediaMTX integration, `manager.py`, `jobs.py`, capacity telemetry | `VIMAS-STRAT-001` | None | MediaMTX docs, WHEP spec | Medium / Medium | Browser WebRTC fallback quirks | 0 duplicate RTSP pulls; deterministic `429` at queue cap | Integration tests + stream profiling log | No (synthetic RTSP first) | Foundation required by both regional scaling and future mobile |
| **`VIMAS-CAP-002`** | PostgreSQL Time-Series Partitioning & Retention Automation | **P1 (80)** | Cat B / Stage 2 | `PRF-005`, `DB-002`, `PRV-002` | Unpartitioned `detections`/`track_observations`/`events` will degrade over millions of rows | Monthly range-partitioned high-volume tables + instant partition-drop retention | Alembic migration + partition manager worker | `VIMAS-STRAT-001` | None | PostgreSQL 18 Partitioning docs | Medium / Medium | FK constraints across partitioned tables | Sub-second retention purge; stable p95 queries @ 5M rows | `EXPLAIN ANALYZE` on PG 18.3 @ 5M seeded rows | No | Must be in place before multi-camera regional volumes accumulate |
| **`VIMAS-SEARCH-001`** | Universal Search Backend API (`pg_trgm` + FTS + Strict ACL) | **P1 (78)** | Cat D / Stage 3 | None (extends F06/F08/F11 safely) | Users cannot search across all authorised VIMAS entities from one place | `/api/universal-search/suggest` & `/results` with zero cross-tenant/private-job/plate leakage | PG `pg_trgm` + `tsvector` indexes, `tenancy.py`/`authorization.py` enforcement | `VIMAS-STRAT-001` | None | PostgreSQL `pg_trgm`/FTS docs, OWASP API1/API3 | Medium / High | Existence/count leakage; slow unindexed queries | Zero leakage across multi-role matrix; p95 `<=150 ms` | Multi-user PG pytest suite + `EXPLAIN ANALYZE` | No | Highest-value near-term UX feature once permissions/DB are solid |
| **`VIMAS-SEARCH-002`** | Universal Topbar Search Overlay UX & Deep-Link Navigation | **P1 (75)** | Cat A-D / Stage 3 | `UX-001`–`004` | No global topbar search UI | Accessible 10-state modal with blur scrim, 200 ms debounce, `AbortController`, keyboard nav & stale-record handling | React `UniversalSearchModal`, topbar hook, router deep-links | `VIMAS-SEARCH-001` | None | WCAG 2.2 ARIA Combobox pattern | Small-Medium / Medium | Stale response race; focus trap regressions | All 10 states + axe-core 0 critical/serious + keyboard E2E | Vitest + Playwright E2E recordings | No | Pairs immediately with `VIMAS-SEARCH-001` |
| **`VIMAS-STRAT-002`** | ONVIF Profile M Analytics Metadata Ingestion & API-First Contract Audit | **P2 (70)** | Cat D / Stage 3 | `F03` extension | Future cameras/edge boxes emit standardized ONVIF Profile M events | Optional Profile M metadata listener normalized into F02 observations + verified OpenAPI cursor pagination | `onvif` adapter, OpenAPI contract tests | `VIMAS-STRAT-001`, `VIMAS-CAP-001` | None | ONVIF Profile M Specification | Medium / Medium | Vendor dialect variations | Validated against Profile M XML/JSON fixtures | Unit + simulated Profile M integration suite | Deferred to Stage 10 for real cams | Enables clean camera-edge & mobile API compatibility early |
| **`VIMAS-FED-001`** | Sovereign Regional Node Data Model & Zero-Trust PKI/SPIFFE Identity | **P2 (68)** | Cat C / Stage 4 | `SEC-016`, `PRV-005` | Current VIMAS has no `node_id` provenance or mTLS node identity | Globally unique `node_id` provenance on records + automated mTLS (`step-ca`/SPIRE) + signed request envelope | Node identity module, mTLS middleware, replay nonce cache | `VIMAS-STRAT-001`, `VIMAS-CAP-002` | None (internal lab) | NIST SP 800-207, SPIFFE/SPIRE | Large / High | Clock skew; cert expiry outages | 2-node mTLS handshake, replay rejection, revoked-cert rejection | Security integration tests + cert rotation drill | No (multi-container lab) | Foundation for all inter-regional communication |
| **`VIMAS-CAP-003`** | Isolated GPU Live-Inference & 20-Job Batch Worker Pool | **P2 (66)** | Cat C / Stage 5 | `PRF-001`–`006`, `AI-001`–`008` | Single laptop CPU cannot sustain 50 live cameras + 20 batch jobs | Shared GPU ONNX/TensorRT live worker pool (70% reserved) + isolated batch queue (30%) + graceful degradation | Worker process split, Triton/ONNX GPU batcher, queue recovery | `VIMAS-CAP-001`, `VIMAS-CAP-002` | None | ONNX Runtime / NVIDIA DeepStream / Triton docs | Very Large / High | GPU VRAM OOM; NVDEC saturation; thermal throttling | Sustained 24h soak: 50 synthetic cams + 20 batch jobs within SLA | Reproducible GPU benchmark report (logs, RSS, p95 latency) | **YES — Dedicated GPU Test Server** | Must be measured on real server GPU before claiming regional capacity |
| **`VIMAS-FED-002`** | Bounded Federated Search Broker (Mwenge ↔ Makumbusho) & NATS Leaf Resilience | **P2 (62)** | Cat C / Stage 6 | None | No secure cross-node vehicle/event search or WAN partition recovery | Corridor-scoped federated query router + NATS JetStream Leaf Node sync + 2-phase authorized SHA-256 evidence pull | Federation broker, corridor node registry, NATS Leaf config, dual-node audit | `VIMAS-FED-001`, `VIMAS-SEARCH-001` | DPIA required before real personal data | NATS JetStream docs, NIST SP 800-207 | Very Large / Very High | Cross-node ACL bypass; partition split-brain; fan-out amplification | Mwenge ↔ Makumbusho E2E test with `tc netem` partition + dual-node audit verification | Multi-node lab test report + security pen-test | **YES — Multi-Machine Lab** | Depends on Zero-Trust identity (`FED-001`) and local search (`SEARCH-001`) |
| **`VIMAS-TRAFFIC-001`** | Privacy-Separated Regional Traffic Telemetry Aggregator | **P3 (54)** | Cat E / Stage 7 | None | No anonymised road-segment traffic metrics (counts, queue, incidents, confidence) | Anonymised traffic telemetry stream + Time-Series DB with ZERO raw video / ZERO plates | Zone/line traffic aggregator, freshness/confidence scorer, traffic API | `VIMAS-CAP-003`, `VIMAS-FED-002` | Institutional approval for public-road cams | DART BRT 4 ITS ToR, OpenLR/GeoJSON | Large / High | False congestion from uncalibrated cameras or stale streams | Verified zero PII in traffic payloads; accurate synthetic flow/queue metrics | Schema privacy audit + synthetic traffic test suite | Partial (calibration requires real cams in Stage 10) | Must keep traffic telemetry structurally isolated from CCTV plane |
| **`VIMAS-TRAFFIC-002`** | Public Corridor Traffic & ETA App Prototype (Valhalla + OSM + MapLibre) | **P3 (46)** | Cat E / Stage 7 | None | Motorists need transparent, confidence-bounded Dar es Salaam corridor ETAs | Read-only DMZ API + Valhalla dynamic routing + MapLibre UI showing ETA ranges & freshness (**ZERO BRT lane-access feature**) | Valhalla tiles, PMTiles, read-only public API, stateless route client | `VIMAS-TRAFFIC-001` | External probe-data agreements if fused | Valhalla, OSM, MapLibre GL docs | Large / High | Low corridor sensor density -> inaccurate ETAs vs Google Maps | Stateless route privacy; ETA ranges & staleness badges verified | API load test + accuracy calibration against ground-truth GPS drives | Field GPS calibration in Stage 10 | Strictly read-only & legally bounded; excludes unapproved BRT paid access |
| **`VIMAS-GOV-001`** | Tanzania Statutory Compliance, PDPC RCMIS & e-GA Interoperability Dossier | **P3 (52)** | Cat E / Stage 8 | `PRV-003`, `DST-005` | Public-sector deployment blocked without legal/regulatory clearance | Complete PDPA DPIA, RCMIS dossier, e-GA Cap. 273 submission pack, GovESB contract, independent pentest | Legal review, CycloneDX SBOM, third-party pentest, compliance mapping | `VIMAS-STRAT-001`, `VIMAS-FED-002` | **MANDATORY: PDPC, e-GA, DART/LATRA/Police/TANROADS** | PDPA 2022, Cap. 273, Cap. 168, Cap. 442, DART ToR | Large / Regulatory | Procurement delays; statutory refusal | Signed legal counsel opinion + third-party pentest clean report | External regulatory review | Non-negotiable gate before any public-road or municipal pilot |
| **`VIMAS-MOBILE-001`** | Future Home-Owner Mobile Readiness & Client (WHEP/TURN + Device Pairing) | **P3 (44)** | Cat E / Stage 9 | None | Homeowners eventually want secure remote mobile viewing without port forwarding | Outbound MediaMTX/WHEP + TURN/WireGuard relay, device pairing/MFA/revocation, mobile client | Relay broker, `user_devices` table, push gateway, iOS/Android client | `VIMAS-STRAT-001`, `VIMAS-CAP-001` | Apple App Store / Google Play review | MediaMTX WHEP, RFC 8656 (TURN), OWASP MASVS | Very Large / High | Relay egress cost; CGNAT edge cases; mobile token theft | Zero open router ports; zero RTSP creds on phone; instant session kill | Mobile E2E on CGNAT cellular + OWASP MASVS audit | Real smartphones + test home LAN/CGNAT | Explicitly deferred; isolated from public-safety federation |
| **`VIMAS-HW-001`** | Physical IP Camera, ONVIF/PTZ/NVR, Multi-Server & Field Acceptance Programme | **P4 (40 — LAST GATE)** | Cat F / Stage 10 | `DOC-003`, `F03`, `F09`, `AI-001`–`008` | Zero real physical cameras, NVRs, PTZ units, or field sites ever validated | Empirical field validation across real IP cameras, night/rain conditions, real Tanzanian plates, multi-server soak | Controlled camera lab -> physical multi-server lab -> authorised pilot site | **ALL preceding applicable stages** | Site owner / institutional site permits | Master Plan Phase 11, ONVIF Test Specs | Very Large / Very High | Real-world glare/rain drops accuracy; thermal failure in Dar es Salaam heat | Pass all Stage 10 physical test gates (≥72h uninterrupted field soak) | Signed Physical Hardware & Field Acceptance Report | **YES — Physical Cameras, NVR, Servers, Field Site** | Intentionally LAST so software/security flaws are never debugged live on physical sites |
