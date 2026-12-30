# 17 — Architecture Decision Register (ADR-001 through ADR-012)

> [!IMPORTANT]
> **DEFERRED EXECUTION GATE — DO NOT IMPLEMENT YET:**
> All ADRs below carry status **`PROPOSED — DEFERRED PENDING 70/70 AUDIT CLOSURE`** unless explicitly marked `REJECTED / PROHIBITED`. No ADR below authorizes immediate code, schema, dependency, or infrastructure changes.

| Metadata | Value |
|---|---|
| **Document ID** | `17_ARCHITECTURE_DECISION_REGISTER.md` |
| **Authoring Date** | `2026-12-30` |
| **Verified Baseline** | Commit `5eca0ea` |

---

## ADR Summary Table

| ADR ID | Decision Title | Status | Target Stage | Key Approval Gate |
|---|---|---|---|---|
| **`ADR-001`** | Defer All Future Platform Features Until `70/70` Audit Remediation Closes | **ACCEPTED (Governance Rule)** | Active Now -> Stage 1 | Master Plan §19 Gates |
| **`ADR-002`** | Autonomous Regional Nodes (Modular Monolith + Isolated Workers) Over Central Monolith or Full Microservices | `PROPOSED — DEFERRED` | Stage 2 / 4 / 5 | Engineering Architecture Sign-Off |
| **`ADR-003`** | Zero-Trust Federation Using Short-Lived mTLS (`step-ca` -> SPIFFE/SPIRE), Sync HTTPS/gRPC Queries & NATS JetStream Leaf Nodes | `PROPOSED — DEFERRED` | Stage 4 / 6 | Security & DPIA Review |
| **`ADR-004`** | Two-Phase Metadata-First Federation with Sovereign Receiving-Node Authorization (Zero Raw Video Replication) | `PROPOSED — DEFERRED` | Stage 6 | Security & Legal Counsel |
| **`ADR-005`** | Decouple Stream Ingestion & Preview Fan-Out Using MediaMTX (Zero-Transcode RTSP -> WebRTC/WHEP) | `PROPOSED — DEFERRED` | Stage 2 | Synthetic Stream Benchmark (`GATE-CAP-01`) |
| **`ADR-006`** | Separate 70% Live-Safety GPU Quota from 30% Batch-Analysis Pool + Strict `429` Admission Control | `PROPOSED — DEFERRED` | Stage 2 / 5 | Dedicated GPU 24 h Soak (`GATE-CAP-02`) |
| **`ADR-007`** | Implement Universal Topbar Search Directly on PostgreSQL 18.3 (`pg_trgm` + FTS) Rather Than Meilisearch/OpenSearch | `PROPOSED — DEFERRED` | Stage 3 | Multi-Role PG Security Matrix (`GATE-SRCH-01`) |
| **`ADR-008`** | Strict Physical & Data-Model Separation Between City Traffic Telemetry Plane and Public-Safety CCTV/ANPR Plane | `PROPOSED — DEFERRED` | Stage 7 | Privacy Audit & PDPC DPIA |
| **`ADR-009`** | Self-Hosted Valhalla + OpenStreetMap Tanzania + MapLibre GL for Corridor Routing & Uncertainty-Bounded ETAs | `PROPOSED — DEFERRED` | Stage 7 | Ground-Truth Corridor Calibration |
| **`ADR-010`** | Prohibit Autonomous Paid Private Access to Restricted BRT Bus Lanes (`NOT LEGALLY ESTABLISHED / NOT APPROVED`) | **ACCEPTED (Hard Prohibition)** | Permanent Policy | Statutory Law / Parliament / DART / Police |
| **`ADR-011`** | Deferred Home Mobile Access Strictly via Outbound MediaMTX/WHEP + TURN/WireGuard Relay (Zero Open Ports, Zero RTSP Creds) | `PROPOSED — DEFERRED` | Stage 9 | OWASP MASVS & CGNAT Verification |
| **`ADR-012`** | Standardize CV Inference on MIT ONNX Runtime + Clean-Licensed Models + Optional ONVIF Profile M Ingestion | `PROPOSED — DEFERRED` | Stage 1 (`DST-005`/`AI-*`) & Stage 3 | Legal Licence Sign-Off & Model Parity Gates |

---

## Detailed Architecture Decision Records

### `ADR-001` — Strict Audit-First Execution Gate
- **Decision:** Block implementation of Universal Search, Regional Federation, Capacity Clustering, Traffic Intelligence, and Home Mobile until all `36/70` open audit findings (`Steps 38–70`) close.
- **Alternatives Considered:** Building Universal Search or Federation in parallel with unresolved DB integrity (`DB-001`/`003`), privacy retention (`PRV-002`/`003`), and AI/licensing flaws (`AI-001`–`008`, `DST-005`).
- **Rationale:** Adding global search or cross-node sharing on top of unhashed evidence, broken cascade deletions, unvalidated AI outputs, and AGPL licence conflicts multiplies security, privacy, and legal risk.

### `ADR-002` — Autonomous Regional Nodes (Modular Monolith + Isolated Worker Pools)
- **Decision:** Each regional deployment (e.g., Mwenge, Makumbusho) runs as an independent sovereign node owning its own PostgreSQL 18.3 database, managed evidence store, MediaMTX broker, live GPU inference pool, and isolated batch worker pool — sharing one cohesive Python codebase rather than splitting into 12+ microservices.
- **Alternatives Considered:** (a) Single central city monolith ingesting all raw camera feeds (rejected: WAN saturation, catastrophic SPOF, sovereignty violation); (b) 12+ Kubernetes microservices + Kafka (rejected: excessive SRE/hardware complexity for regional sites).
- **Unresolved Decision:** Exact cluster orchestration wrapper (`systemd` + Podman/Docker Compose vs lightweight k3s) to be finalized in Stage 4 based on regional server hardware.

### `ADR-003` — Zero-Trust Federation Transport (`step-ca`/SPIFFE mTLS + HTTPS/gRPC + NATS JetStream Leaf)
- **Decision:** Use short-lived automated X.509 mTLS certificates (`step-ca` for initial 2–10 nodes, graduating to CNCF SPIFFE/SPIRE at scale), synchronous signed HTTPS/gRPC RPCs for interactive bounded corridor queries, and NATS JetStream Leaf Nodes for resilient async telemetry/watchlist synchronization across intermittent WAN links.
- **Alternatives Considered:** Static API keys (rejected: fails NIST SP 800-207); Apache Kafka MirrorMaker 2 (rejected: heavy JVM RAM & ops overhead).

### `ADR-004` — Two-Phase Metadata-First Federation & Sovereign Authorization
- **Decision:** Phase 1 cross-node searches return ONLY signed metadata summaries and clearly labelled `PROBABLE MATCH — UNVERIFIED` references; Phase 2 evidence transfers require explicit human/case justification, receiving-node final policy authorization, SHA-256 verification, and dual-node hash-chained audit logs. Raw live video is NEVER replicated across regions by default.
- **Alternatives Considered:** Centralized raw-video replication or shared master DB (rejected: bandwidth prohibitive, violates data minimisation & local autonomy).

### `ADR-005` — MediaMTX Stream Decoupling
- **Decision:** Introduce MIT-licensed **MediaMTX** as the single RTSP/ONVIF stream puller per camera, delivering zero-transcode WebRTC (WHEP) / HLS previews directly to operator walls and sampled sub-streams to AI workers.
- **Alternatives Considered:** Continuing Python OpenCV per-consumer RTSP connections + FastAPI MJPEG relay (rejected: saturates CPU and duplicates camera connections). `go2rtc` retained as lightweight secondary option for home desktop tier.

### `ADR-006` — Hard 70%/30% Live-vs-Batch Resource Isolation & `429` Admission Control
- **Decision:** Reserve `70%` of regional inference compute strictly for live safety monitoring (prioritising Fire/Smoke & F04 priority cameras) and isolate recorded-video batch analysis into a bounded queue (`30%` or dedicated second GPU) with deterministic HTTP `429` rejection and `/api/system/capacity` telemetry.
- **Alternatives Considered:** Shared unbounded thread pool inside FastAPI (rejected: 20 batch uploads starve live alerts).

### `ADR-007` — PostgreSQL 18.3 Native (`pg_trgm` + FTS) for Universal Search
- **Decision:** Build Universal Topbar Search (`09`) directly on PostgreSQL 18.3 trigram GIN + `tsvector` indexes using existing `tenancy.py` and `authorization.py` inline SQL filters.
- **Alternatives Considered:** Meilisearch (rejected for now due to async ACL drift/leakage risk); OpenSearch (rejected due to JVM footprint on desktop installs).
- **Revisit Trigger:** Only revisit external search index if a single regional node exceeds 50M searchable documents and PG partitioned indexes miss `<150 ms` p95.

### `ADR-008` — Hard Separation of Traffic Telemetry Plane vs Surveillance/ANPR Plane
- **Decision:** Regional nodes emit strictly anonymised, schema-validated road-segment telemetry (counts, queue length, occupancy, incidents, freshness, confidence) to a separate City Traffic Time-Series DB containing **zero** raw video, **zero** faces, and **zero** plaintext license plates.
- **Alternatives Considered:** Allowing traffic operators or motorist apps to query the main VIMAS CCTV database with view-level filtering (rejected: unacceptable privilege-escalation and PDPA blast radius).

### `ADR-009` — Valhalla + OpenStreetMap Tanzania + MapLibre GL for Traffic Routing
- **Decision:** Standardize future corridor routing and map rendering on self-hosted Valhalla (MIT), OpenStreetMap Tanzania (ODbL), and MapLibre GL / PMTiles (BSD-3), always presenting ETAs as confidence-bounded ranges with freshness timestamps and stateless motorist queries.
- **Alternatives Considered:** OSRM (weaker live dynamic edge costing); Google Maps Platform (recurring API fees, TOS restrictions, vendor lock-in).

### `ADR-010` — Permanent Prohibition on Unauthorised Paid BRT Bus-Lane Access
- **Decision:** Explicitly reject any VIMAS feature granting private motorists paid access to restricted DART BRT lanes or issuing automated traffic fines. Mark **`NOT LEGALLY ESTABLISHED / NOT APPROVED`** under Tanzania Road Traffic Act Cap. 168 R.E. 2023.
- **Revisit Condition:** Strictly prohibited unless Tanzanian statutory law, DART, LATRA, Traffic Police, and GePG formally establish a lawful congestion-pricing/exemption corridor and contract VIMAS purely as an approved read-only technical component.

### `ADR-011` — CGNAT-Safe Outbound Relay for Future Home Mobile (`Stage 9`)
- **Decision:** Preserve API-first REST contracts today and defer Home Mobile to Stage 9 using outbound MediaMTX/WebRTC (WHEP) + TURN / outbound WireGuard control tunnel, device pairing, MFA, and instant revocation — zero open router ports, zero RTSP credentials on phones, zero link to public-safety federation.
- **Alternatives Considered:** Router port forwarding / DDNS (rejected: insecure and broken on CGNAT); 24/7 cloud video upload (rejected: bandwidth & privacy cost).

### `ADR-012` — MIT ONNX Runtime + Clean-Licensed CV Models + ONVIF Profile M
- **Decision:** Standardize VIMAS computer-vision deployment on MIT-licensed **ONNX Runtime** (CUDA/TensorRT/OpenVINO/CoreML EPs) with commercially clean Apache-2.0/MIT model weights (closing `DST-005` & `SEC-007` pickle risk), complemented by optional **ONVIF Profile M** edge metadata ingestion.
- **Alternatives Considered:** Retaining PyTorch `.pt` + AGPL-3.0 Ultralytics + non-commercial CompCars weights (rejected: blocks legal commercial distribution and creates pickle security debt).
