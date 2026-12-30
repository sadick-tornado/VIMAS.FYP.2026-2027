# 03 — Distributed VIMAS Architecture

> [!IMPORTANT]
> **DEFERRED EXECUTION GATE:** All proposed distributed and federated topologies below are **CONCEPTUAL ARCHITECTURE DESIGNS** (`PROPOSED` / `FUTURE`). **Zero federation or multi-node clustering code may be written until all 70 audit remediation issues are closed.**

---

## 1. Current vs. Target Architecture Comparison

### 1.1 Current System (`EXISTING` — `commit 5eca0ea`)

```mermaid
flowchart TB
    subgraph SingleHost["EXISTING: Single-Machine VIMAS Host (i5-6300U Dev Machine)"]
        SPA["React/Vite Static SPA (EXISTING)"]
        API["FastAPI Monolith + In-Memory Singletons\nMonitoringService · AnalysisManager · WebSocketHub (EXISTING)"]
        PG["Local PostgreSQL 18.3\n42 Tables · 25 Migrations · JSONB (EXISTING)"]
        DISK["Local Disk ./data/\nUploads · Snapshots · Evidence · Logs (EXISTING)"]
        W1["Python 3.12 Subprocess: pt_worker.py (EXISTING)"]
        W2["Python 3.12 Subprocess: onnx_worker.py (EXISTING)"]
        W3["Python 3.12 Subprocess: vehicle_worker.py (EXISTING)"]
    end
    CAM["IP Cameras / NVR / Local Videos (UNVERIFIED ON PHYSICAL HW)"]

    SPA <-->|"HTTPS / WS / Cookies"| API
    CAM -->|"RTSP / ONVIF"| API
    API <--> PG
    API <--> DISK
    API <-->|"stdio IPC"| W1
    API <-->|"stdio IPC"| W2
    API <-->|"stdio IPC"| W3
```

### 1.2 Why Cloning the Current Monolith Across Servers Is NOT Federation
Installing identical copies of VIMAS in Mwenge and Makumbusho creates isolated silos with:
- Colliding UUID/reference namespaces and uncoordinated clocks.
- No cryptographic node identity or trust revocation.
- No cross-network discovery across private NAT/firewalls.
- No bounded cross-node query protocol, authorization mediation, or partial-failure reporting.

---

## 2. Architectural Pattern Evaluation

| Architecture Option | Autonomy During WAN Outage | Bandwidth Cost | Data Sovereignty | Operational Complexity | Verdict for VIMAS |
|---|---|---|---|---|---|
| **Option A: Centralized City Monolith** (all cameras stream to 1 DC) | **FAILS** — WAN loss blinds entire district | Prohibitive (`500` cams × `4 Mbps` = `2 Gbps` sustained raw video) | Poor — centralizes all raw surveillance | Medium | **REJECTED** |
| **Option B: Shared Cross-WAN Database Replication** (multi-master PG) | Fragile split-brain conflicts | High WAL replication | Poor — leaks raw tables across org boundaries | Very High | **REJECTED** |
| **Option C: Full Microservices + Kubernetes Mesh on Every Node** | Good | Low | Good | **Excessive** for Tanzanian regional sites with small ops teams | **REJECTED** |
| **Option D (RECOMMENDED): Autonomous Regional Nodes + Lightweight Zero-Trust Federation Control Plane** | **EXCELLENT** — each node runs 100% independently offline | **Minimal** — metadata queries only; raw evidence pulled on demand | **EXCELLENT** — each node retains exclusive DB/storage ownership & policy authority | **Moderate & Pragmatic** — modular monolith + worker pools per node | **RECOMMENDED (`ADR-001`)** |

---

## 3. Proposed Multi-Node Distributed Topology (`PROPOSED / FUTURE`)

```mermaid
flowchart TB
    subgraph FedPlane["PROPOSED: Zero-Trust Federation Control Plane (Lightweight — No Raw Video)"]
        REG["Node & Corridor Registry\n(Geo-Bounds · Capabilities · Cert Bundles)"]
        CA["SPIRE Server / mTLS Trust Authority\n(Short-Lived X.509 SVIDs · Revocation)"]
        BRK["Federated Query Broker & NATS JetStream Leaf Hub\n(Routing · Fan-Out Caps · Audit Correlation)"]
    end

    subgraph NodeA["PROPOSED: Regional Node A — Mwenge (~50 Cameras, Independent LAN/Firewall)"]
        GW_A["Federation Gateway (Outbound mTLS)"]
        APP_A["VIMAS Regional Core API + Local UI"]
        DB_A["Node A PostgreSQL + Local Object/Evidence Store"]
        INF_A["Node A MediaMTX + GPU/Edge Inference Pool"]
    end

    subgraph NodeB["PROPOSED: Regional Node B — Makumbusho (~50 Cameras, Independent LAN/Firewall)"]
        GW_B["Federation Gateway (Outbound mTLS)"]
        APP_B["VIMAS Regional Core API + Local UI"]
        DB_B["Node B PostgreSQL + Local Object/Evidence Store"]
        INF_B["Node B MediaMTX + GPU/Edge Inference Pool"]
    end

    subgraph NodeC["FUTURE: Regional Node C — Ubungo / Kariakoo / City Traffic Aggregator"]
        GW_C["Federation Gateway (Outbound mTLS)"]
        APP_C["VIMAS Regional Core or Traffic Aggregator"]
    end

    GW_A <-->|"Outbound mTLS / NATS Leaf + HTTPS Query"| BRK
    GW_B <-->|"Outbound mTLS / NATS Leaf + HTTPS Query"| BRK
    GW_C <-->|"Outbound mTLS / NATS Leaf + HTTPS Query"| BRK
    CA -.->|"Short-lived SVIDs"| GW_A
    CA -.->|"Short-lived SVIDs"| GW_B
    CA -.->|"Short-lived SVIDs"| GW_C
    REG <--> BRK
    APP_A <--> GW_A
    APP_A <--> DB_A
    APP_A <--> INF_A
    APP_B <--> GW_B
    APP_B <--> DB_B
    APP_B <--> INF_B
```

---

## 4. Independent Regional Node Internal Architecture (`PROPOSED`)

To meet the **50 live cameras + 20 recorded analysis jobs** target without microservice sprawl, each regional node separates **four strict data planes** while keeping business logic in one modular FastAPI core:

```mermaid
flowchart LR
    subgraph MediaPlane["1. Raw Video Plane (Local LAN Only — Never Crosses WAN by Default)"]
        CAMS["50 IP Cameras / NVRs\n(REQUIRES HARDWARE VALIDATION)"]
        MTX["MediaMTX Stream Proxy\n(Single RTSP Pull · Zero-Transcode Fan-Out)"]
        NVR_S["Rolling Local Media / Object Store\n(MinIO or Managed POSIX Storage)"]
    end

    subgraph ComputePlane["2. AI Compute & Analysis Plane (Isolated Workers)"]
        LIVE_W["Live GPU/Edge Inference Workers\n(YOLO · Fire/Smoke · ANPR · F05 Zones)"]
        BATCH_W["Recorded Video Analysis Worker Pool\n(Up to 20 Bounded Jobs via PG/Redis Queue)"]
    end

    subgraph DataPlane["3. Derived Metadata & Evidence Plane"]
        CORE["VIMAS Core API & Auth/RBAC\n(FastAPI · F01–F11 · Universal Search)"]
        PG["Node PostgreSQL 18+\n(Partitioned Detections · Hash-Chained Audit)"]
        EV["Cryptographic Evidence Vault\n(SHA-256 Verified Crops & Clips)"]
    end

    subgraph FedTelemetry["4. Federation & Telemetry Plane"]
        FED["Federation Gateway\n(mTLS · Policy Enforcement Point)"]
        OBS["Local Prometheus/OpenTelemetry Metrics"]
    end

    CAMS --> MTX
    MTX --> LIVE_W
    MTX --> NVR_S
    LIVE_W --> CORE
    BATCH_W --> CORE
    CORE <--> PG
    CORE <--> EV
    CORE <--> FED
    CORE --> OBS
```

### Strict Four-Category Data Separation Rule
1. **Raw Video:** Stays on the regional LAN/NVR/local store; never replicated to the federation control plane or other nodes.
2. **Derived Metadata:** Compact JSON/structured rows (plate candidate + confidence, vehicle attributes, camera geo-tag, UTC timestamp + quality, track ID) eligible for bounded federated search responses.
3. **Evidentiary Artefacts:** SHA-256-sealed crops and short clips stored locally in the owning node's Evidence Vault; cross-node access requires a separate Phase-2 authorized retrieval request referencing an F10 Case ID.
4. **Operational Telemetry:** Node health, camera online/offline counts, queue depth, and NTP clock-offset metrics (zero PII).

---

## 5. Edge-to-Regional Processing Flow (`PROPOSED`)

```mermaid
flowchart LR
    CAM["Road/Site Camera\n(RTSP / ONVIF Profile M)"]
    EDGE["Optional Edge Box\n(Jetson Orin Nano / Smart Camera)\nLocal Decode + Pre-Filter"]
    INGEST["Regional MediaMTX Gateway\n(TLS / Segmented Camera VLAN)"]
    GPU["Regional AI Inference Server\n(Batched ONNX / TensorRT)"]
    DB["Regional PostgreSQL + SHA-256 Evidence Store"]

    CAM -->|"Local VLAN (NIST SP 800-82r3)"| EDGE
    EDGE -->|"Metadata + Triggered Clips"| INGEST
    CAM -.->|"Direct RTSP (No Edge Box)"| INGEST
    INGEST --> GPU --> DB
```

---

## 6. Network Partition, Offline Autonomy & Clock Synchronization

- **Outbound-Only NAT/Firewall Traversal:** Regional nodes (Mwenge, Makumbusho) live behind different private networks, ISPs, and NAT firewalls. Neither node needs an inbound public port! Each node's Federation Gateway maintains an **outbound mTLS connection** (NATS Leaf Node + reverse-tunneled HTTPS/gRPC) to the Federation Broker — eliminating open firewall holes.
- **Zero Degradation on WAN Loss:**
  - Local live monitoring, recording, AI inference, batch analysis, local search, and F10 case management continue at 100% capacity with zero dependency on the federation link.
  - Federated search UI immediately surfaces explicit per-node status: `RESPONDED`, `TIMED_OUT`, `NODE_OFFLINE`, or `AUTHORIZATION_DENIED` (never silently pretending an unreachable node returned "0 matches").
  - Outbound permitted status heartbeats / revocations queue durably with bounded TTL and idempotency keys (`request_id`) so reconnection never duplicates records.
- **Clock Drift Discipline:** Every regional node enforces **Chrony/NTP** synchronization (`< 50 ms` drift threshold monitored by F09 health). Cross-node vehicle searches automatically pad query time windows by `±(source_clock_uncertainty + target_clock_uncertainty + 10s)` and display raw node UTC timestamps plus `timestamp_quality`.
