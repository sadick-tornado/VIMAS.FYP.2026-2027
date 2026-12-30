# 00 — VIMAS Executive Future Platform Strategy

> [!IMPORTANT]
> **DEFERRED EXECUTION GATE — DO NOT IMPLEMENT YET:**
> This strategic planning package (`planning/VIMAS_FUTURE_PLATFORM_STRATEGY_2026-12-30/`) is **strictly deferred**. **No feature in this package (Universal Search, Regional Multi-Node Federation, 50-Camera/20-Job Scaling, City-Wide Traffic Intelligence, Motorist Traffic App, or Home Mobile App) may be implemented until ALL remaining audit remediation findings (`36` open out of `70` audited in `audit/whole-system-audit-2026-12-24/`) and their Section 19 production-readiness gates are completed and verified.**

| Metadata | Value |
|---|---|
| **Document ID** | `00_EXECUTIVE_STRATEGY.md` |
| **Authoring Date** | `2026-12-30` |
| **Verified Repository Baseline** | `VIMAS` repository root — branch `main`, commit `5eca0ea37a5df952b9227012f1610a8ffd87de01` |
| **Audit Remediation Status at Baseline** | **34/70 fully `[SOLVED]`** (+ `DOC-002` Phase 0 partial + `AI-001`–`005` / `DST-001`–`005` Phase 0 containment); **36/70 findings still OPEN** |
| **Live Database Baseline** | PostgreSQL 18.3, **25 Alembic migrations** (head `e7a3c9f1d452`), `alembic check` == `0` diffs, `401 passed, 1 skipped` backend tests |
| **Code/DB Modified by This Package** | **NONE (`0` application code, migration, dependency, config, or DB edits)** |

---

## 1. Strategic Vision & Reality Check

The long-term vision for **VIMAS (Vision-Based Intelligent Monitoring and Alert System)** is to evolve from a single-machine desktop/on-premise CCTV analytics platform into a modular, privacy-respecting, multi-tier product family serving:

1. **Tier 1 — Private Homes & Small Offices:** Single-node local desktop installations (Linux/macOS) with optional future remote mobile viewing (`08_FUTURE_HOME_MOBILE_APPLICATION.md`).
2. **Tier 2 — Commercial Buildings, Warehouses, Campuses & Institutions:** Multi-camera on-premise installations with multi-site RBAC, F01–F11 workflows, and Universal Topbar Search (`09_UNIVERSAL_SEARCH_SPECIFICATION.md`).
3. **Tier 3 — Independent Regional Monitoring Centres (50 Live Cameras + 20 Concurrent Analysis Jobs):** Multi-machine GPU/edge-assisted regional VIMAS nodes with bounded admission control and independent local data sovereignty (`05_CAMERA_AND_AI_COMPUTING_CAPACITY.md`).
4. **Tier 4 — Federated Inter-Regional Intelligence (e.g., Mwenge ↔ Makumbusho ↔ City-Wide):** Zero-Trust mutually authenticated VIMAS nodes exchanging bounded metadata queries without raw video centralization or single-point-of-failure dependencies (`03_DISTRIBUTED_VIMAS_ARCHITECTURE.md`, `04_FEDERATED_SEARCH_AND_NODE_COMMUNICATION.md`).
5. **Tier 5 — Authorised Intelligent Transportation Systems (ITS) & Public Traffic Ecosystem (Dar es Salaam & Beyond):** Aggregated, privacy-separated traffic intelligence interoperable with Tanzanian statutory authorities (**DART**, **LATRA**, **TANROADS**, **TARURA**, **Traffic Police**, **e-GA**), plus an optional consumer traffic/ETA routing app (`06_CITY_WIDE_TRAFFIC_AND_PUBLIC_SAFETY_ARCHITECTURE.md`, `07_TRAFFIC_APPLICATION_AND_BUSINESS_FEASIBILITY.md`).

### Honest Current-State Reality (`5eca0ea`)
VIMAS has completed **100% of Phase 0 Critical Security and 100% of Phase 1 Backend/API Hardening**, plus the first two milestones of Phase 2 Database Integrity (`DB-002`, `DB-004`). However, VIMAS is **NOT yet production-ready, city-ready, hardware-verified, or redistributable**:

- **36 of 70 audit findings remain OPEN**, including:
  - **Database & Evidence Integrity (`DB-001`, `DB-003`, `DB-005`, `PRV-002`):** `392/414` live `evidence_assets` rows still lack SHA-256 hashes; destructive `ON DELETE CASCADE` links remain on evidentiary parents; automated retention scheduling is unbuilt; timestamp DTS/VFR inaccuracies remain.
  - **AI / CV Validity (`AI-001`–`AI-008`):** Fire/Smoke dataset has severe train/val/test leakage and fire-only collapse; VehicleDINO INT8 postprocessing reads arbitrary DETR query slot `0` (`~7.78 s/crop`, currently disabled via Phase 0 kill-switch); zero labelled Tanzanian ANPR accuracy benchmark exists; general `yolo26n.pt` still uses PyTorch pickle runtime.
  - **Desktop Packaging & Licensing (`DST-001`–`DST-008`):** No installable Linux/macOS desktop shell exists yet; macOS is completely unverified; Ultralytics AGPL-3.0 / CompCars non-commercial / FFmpeg GPL licensing obligations remain unresolved.
  - **Performance & Hardware Verification (`PRF-001`–`PRF-006`, `DOC-003`):** Tested exclusively on a 2-core Intel i5-6300U CPU laptop; **zero physical IP cameras, ONVIF devices, PTZ units, or NVRs/DVRs have been tested**.
  - **Governance & Privacy (`PRV-003`):** Missing PDPC RCMIS registration guidance, privacy-masking zones, media encryption-at-rest, DSAR redaction workflows, and legal counsel sign-off.

---

## 2. Strict Three-Category Separation

Every initiative across all 18 documents is strictly classified into one of three categories:

| Category | Scope | Gate / Timing |
|---|---|---|
| **A. Existing System Remediation** | Close all remaining `36/70` audit findings (`DB-003`, `DB-001`, `DB-005`, `PRV-002/003`, `AI-001`–`008`, `UX-001`–`004`, `PRF-001`–`006`, `DST-001`–`008`, `DOC-001`–`004`). | **MANDATORY FIRST — ACTIVE NOW** (Steps 38–70 in Master Remediation Plan). |
| **B. Near-Term Product Development** | **Universal Topbar Search** (`VIMAS-SEARCH-001`–`004`), PostgreSQL `pg_trgm`/FTS indexing, API-first mobile readiness contracts, and ONVIF Profile M metadata ingestion readiness. | **DEFERRED** — begins **only after** `70/70` audit gates pass. |
| **C. Long-Term Platform Strategy** | Regional 50-camera/20-job clusters (`VIMAS-CAP-*`), Zero-Trust Federated VIMAS (`VIMAS-FED-*`), City-Wide Traffic Intelligence & Public ETA App (`VIMAS-TRAFFIC-*`), Future Home Mobile App (`VIMAS-MOBILE-*`), and Public-Sector ICT/ITS Partnerships. | **DEFERRED** — gated on Category A + Category B + dedicated server/GPU hardware + legal/institutional approvals. |

---

## 3. Core Strategic Conclusions & Feasibility Verdicts

| Strategic Pillar | Feasibility Verdict | Key Architectural / Legal Reality |
|---|---|---|
| **1. Universal Topbar Search** | **HIGHLY FEASIBLE (Near-Term Post-Audit)** | Implement directly on PostgreSQL 18.3 (`pg_trgm` + `tsvector` + existing SQL authorization helpers `authorization.py` & `tenancy.py`). Avoids adding an external JVM search cluster while guaranteeing zero cross-tenant or private-job leakage. |
| **2. Multi-Node Federated VIMAS (Mwenge ↔ Makumbusho)** | **TECHNICALLY FEASIBLE (Medium-Term Post-Audit)** | **Recommended Topology:** Independent Autonomous Regional Nodes (each owning its own PostgreSQL DB, object storage, and inference cluster) + lightweight **Zero-Trust Federation Control Plane & Query Broker** using **SPIFFE/SPIRE mTLS**, **HTTPS/gRPC** synchronous federated queries + **NATS JetStream** durable asynchronous events/watchlists. Metadata-first responses; raw video NEVER replicated by default. |
| **3. 50 Live Cameras + 20 Concurrent Analysis Jobs per Regional Node** | **FEASIBLE WITH DEDICATED GPU/EDGE HARDWARE (NOT on Current Laptop)** | Requires decoupling ingestion/preview (**MediaMTX** zero-transcode proxy), GPU/hardware-decoded inference (**NVIDIA L4 / RTX Ada or Jetson Orin edge tiers + ONNX/TensorRT**), and isolated batch analysis workers with strict admission control. **Unverified** until benchmarked on target hardware. |
| **4. Dar es Salaam City-Wide Traffic & Public-Safety Ecosystem** | **INSTITUTIONALLY GATED (Long-Term)** | Must complement — never duplicate or bypass — active statutory programmes: **DART BRT Phase 4 ITS (30.12 km / World Bank DUTP / DARTnet / ITMS)**, **LATRA VTMS**, **TANROADS**, **TARURA**, **Tanzania Traffic Police**, and mandatory **e-Government Authority (e-GA)** ICT clearance under Cap. 273 R.E. 2023 + **PDPC** registration under PDPA 2022. |
| **5. Public Traffic & Journey-ETA App** | **TECHNICALLY FEASIBLE (Requires External Data)** | CCTV alone cannot produce city-wide ETAs without dense corridor coverage + external GPS/probe/signal feeds. Best technical stack: **OpenStreetMap (Tanzania) + Valhalla routing engine + MapLibre GL**. Strict architectural separation from CCTV feeds. |
| **6. Paid Private Motorist Access to Restricted BRT Bus Lanes** | **`NOT LEGALLY ESTABLISHED / NOT APPROVED`** | Under the **Tanzania Road Traffic Act (Cap. 168 R.E. 2023)**, private vehicles are prohibited from dedicated DART BRT lanes and enforced via Police electronic fines/impoundment. No statutory permit/congestion-pricing framework currently authorizes private BRT lane access. **VIMAS must NEVER implement unauthorized corridor access or automated fining.** |
| **7. Future Home-Owner Mobile App** | **FEASIBLE (Explicitly Deferred)** | Preserve API-first REST/JWT/ticket contracts today; add outbound **MediaMTX + WebRTC/WHEP + TURN** (or WireGuard relay) later so home users never open router ports or expose RTSP credentials. Strictly separate from public-safety federation. |
| **8. City-Wide Person-Description Search** | **HIGH-IMPACT / LEGALLY & TECHNICALLY CONSTRAINED** | Existing YOLO models do **not** detect clothing color/attributes or identity. Zero facial recognition/biometrics may be silently added. Any future attribute search requires dedicated lawful-purpose case warrants, PDPC DPIA, strict retention, and mandatory human verification. |

---

## 4. Top 10 Ranked Strategic Initiatives (Post-Audit Sequence)

1. **`VIMAS-STRAT-001` (P0 — Active Prerequisite):** Complete all remaining `36/70` audit findings (Steps 38–70) & Section 19 production-readiness gates.
2. **`VIMAS-SEARCH-001` (P1 — Near-Term):** Permission-aware PostgreSQL `pg_trgm`/FTS Universal Search backend API across F01–F11.
3. **`VIMAS-SEARCH-002` (P1 — Near-Term):** Accessible Topbar Universal Search overlay UX (debounce, `AbortController`, keyboard navigation, deep links).
4. **`VIMAS-CAP-001` (P1 — Foundation):** Decouple live stream ingestion/fan-out via MediaMTX + explicit admission control & queue capacity telemetry.
5. **`VIMAS-CAP-002` (P2 — Deep Architecture):** Distributed inference worker pool & GPU/edge hardware sizing benchmark (50 live cameras + 20 batch jobs).
6. **`VIMAS-FED-001` (P2 — Deep Architecture):** Zero-Trust Node Identity (SPIFFE/SPIRE mTLS), Regional Node Registry & Signed Federation Contract.
7. **`VIMAS-FED-002` (P2 — Deep Architecture):** Bounded Federated Vehicle/Event Query Broker (Mwenge ↔ Makumbusho workflow) + two-phase authorized evidence pull.
8. **`VIMAS-TRAFFIC-001` (P3 — Long-Term):** Privacy-separated Regional Traffic Aggregation Service (counts, occupancy, queue, congestion confidence) + ONVIF Profile M ingestion.
9. **`VIMAS-MOBILE-001` (P3 — Future):** Home-User Mobile Readiness Layer (outbound MediaMTX/WHEP relay, push notification gateway, device binding).
10. **`VIMAS-HW-001` (P4 — Final Gate):** Physical IP camera, ONVIF, PTZ, NVR/DVR, multi-server regional lab, and field acceptance testing.

---

## 5. Package Index

All 18 deliverables in `planning/VIMAS_FUTURE_PLATFORM_STRATEGY_2026-12-30/` form one cohesive, cross-referenced programme:
- `00` Executive Strategy · `01` Current System & Gap Analysis · `02` Product Vision & Capability Map · `03` Distributed Architecture · `04` Federated Search & Node Communication · `05` Camera & AI Computing Capacity · `06` City-Wide Traffic & Public Safety · `07` Traffic App & Business Feasibility · `08` Future Home Mobile App · `09` Universal Search Spec · `10` Security, Privacy & Governance · `11` Technology Research & Comparison · `12` Phased Master Roadmap · `13` Acceptance & Validation Matrix · `14` Risk & Dependency Register · `15` External Research Register · `16` Implementation Progress Tracker · `17` Architecture Decision Register.
