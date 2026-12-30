# 11 — Technology Research & Multi-Option Architecture Comparison

> [!IMPORTANT]
> **DEFERRED EXECUTION GATE — DO NOT IMPLEMENT YET:**
> This document records evidence-based technology comparisons for future VIMAS platform stages. **Zero new packages, services, or infrastructure components listed here may be installed or adopted until ALL `36/70` open audit findings are resolved and the corresponding roadmap stage is formally opened.**

| Metadata | Value |
|---|---|
| **Document ID** | `11_TECHNOLOGY_RESEARCH_AND_COMPARISON.md` |
| **Authoring Date** | `2026-12-30` |
| **Research Standard** | Minimum two credible options per domain evaluated on maturity, security, licence, performance, offline capability, operational complexity, lock-in, and VIMAS fit. All citations cross-indexed in `15_EXTERNAL_RESEARCH_REGISTER.md`. |

---

## 1. Domain-by-Domain Technology Evaluation Matrix

### 1.1 Live Video Ingestion & Multi-Protocol Streaming (Regional + Home Mobile)
| Option | Maturity & Version | Licence | Offline / LAN Support | Performance & Transcoding | Operational Complexity | VIMAS Fit & Verdict |
|---|---|---|---|---|---|---|
| **MediaMTX** (`bluenviron/mediamtx`) | High (Go single binary, v1.x active) | **MIT** | **100% local/offline** | Zero-transcode RTSP -> WebRTC (WHEP), HLS, RTSP fan-out; minimal CPU/RAM overhead | **Very Low** (single static binary + YAML/API) | **RECOMMENDED PRIMARY** — eliminates Python MJPEG fan-out bottleneck (`PRF-001`) and powers both 50-camera regional walls and future home WebRTC mobile (`08`) |
| **go2rtc** (`AlexxIT/go2rtc`) | High (Go single binary, popular in Frigate/Home Assistant) | **MIT** | 100% local/offline | Zero-transcode RTSP/ONVIF/WebRTC/MSE; lightweight | Very Low | **STRONG ALTERNATIVE** (especially for home/desktop edition); slightly less enterprise cluster tooling than MediaMTX |
| **LiveKit / Janus Gateway** | High (enterprise WebRTC SFUs) | Apache-2.0 / GPLv3 (Janus) | Self-hostable | Full multi-party WebRTC SFU | Medium-High (separate RTSP ingress pipeline required) | Overkill for CCTV ingest unless building interactive two-way audio conferencing |

### 1.2 Inter-Node Messaging & Asynchronous Event Federation
| Option | Maturity & Version | Licence | Offline / Partition Tolerance | Performance & Security | Operational Complexity | VIMAS Fit & Verdict |
|---|---|---|---|---|---|---|
| **HTTPS/REST or gRPC (Sync Queries) + NATS JetStream (Async Events/Telemetry)** | High (CNCF incubating, Go single binary, v2.10+/2.11+) | **Apache-2.0** | **Excellent** — Leaf Nodes natively buffer local streams during WAN outages and resync automatically on reconnect | Very low RAM (~50–200 MB), native mTLS, decentralized NKey/JWT accounts | **Low-Medium** (no ZooKeeper/KRaft JVM overhead) | **RECOMMENDED PRIMARY** — ideal for low-bandwidth Tanzanian regional links and Mwenge ↔ Makumbusho resilience |
| **Apache Kafka (KRaft)** | Very High (enterprise streaming) | Apache-2.0 | Weak across intermittent WAN without MirrorMaker 2 complexity | Very high throughput; heavy RAM/JVM footprint | **High** (multi-broker ops burden) | Rejected for regional VIMAS nodes — disproportionate operational burden |
| **RabbitMQ (Shovel / Federation)** | Very High (Erlang/OTP) | MPL-2.0 | Good (Federation / Shovel plugins) | Moderate throughput; native TLS | Medium | Viable secondary option, though NATS Leaf Nodes are simpler and lighter for edge-to-regional topologies |

### 1.3 Inter-Node Identity Federation & Zero-Trust mTLS
| Option | Maturity | Licence | Offline Resilience | Security Posture | Operational Complexity | VIMAS Fit & Verdict |
|---|---|---|---|---|---|---|
| **SPIFFE / SPIRE** (CNCF Graduated) | High (industry standard workload identity) | **Apache-2.0** | Good (cached short-lived X.509 SVIDs continue working during control-plane outage until TTL expiry) | Automatic short-lived mTLS cert rotation, cryptographic workload attestation | Medium | **RECOMMENDED FOR MULTI-NODE FEDERATION** (Stage 6) |
| **Smallstep (`step-ca`) Internal ACME/mTLS PKI** | High (Go single binary) | **Apache-2.0** | Good (local cert renewal + CRL/OCSP) | Strong automated short-lived X.509 certs | **Low-Medium** (simpler than SPIRE for 2–10 regional nodes) | **RECOMMENDED INITIAL / SMALL-FEDERATION OPTION** (clean upgrade path to SPIRE) |
| **Static Shared API Keys / Long-Lived Self-Signed Certs** | Legacy | N/A | Works offline | **Weak** (hard rotation, blast radius on compromise) | Low | **REJECTED** — fails NIST SP 800-207 Zero Trust |

### 1.4 Universal Search & Indexing Engine (Stage 3)
| Option | Maturity | Licence | Offline / Desktop Fit | ACL / Isolation Accuracy | Operational Complexity | VIMAS Fit & Verdict |
|---|---|---|---|---|---|---|
| **PostgreSQL 18.3 Native (`pg_trgm` GIN + `tsvector` FTS)** | Very High (already deployed in VIMAS!) | **PostgreSQL License** | **100% embedded with existing DB** | **EXACT** (inline transactional SQL tenancy & private-job filters) | **Zero new infrastructure** | **RECOMMENDED PRIMARY** (`09_UNIVERSAL_SEARCH_SPECIFICATION.md`) |
| **Meilisearch** | High (Rust) | MIT | Good single binary | Requires async ACL sync (leakage risk on drift) | Medium | Deferred — only if regional scale exceeds 50M+ searchable records |
| **OpenSearch** | Very High | Apache-2.0 | Poor on desktop (heavy JVM RAM) | Requires document-level security sync | High | **REJECTED** for VIMAS |

### 1.5 Database Scaling & Time-Series Observation Storage
| Option | Maturity | Licence | Offline Support | Scaling Capacity | Operational Complexity | VIMAS Fit & Verdict |
|---|---|---|---|---|---|---|
| **PostgreSQL 18.3 Native Declarative Monthly/Weekly Partitioning (`detections`, `track_observations`, `events`)** | Very High (native PG core) | **PostgreSQL License** | 100% local | Easily handles 100M+ rows/node with instant `DROP TABLE` retention purges (`PRV-002`) | **Low** (no extension lock-in) | **RECOMMENDED PRIMARY** |
| **TimescaleDB (Apache-2.0 Community vs TSL)** | High | Mixed (Apache-2.0 core / TSL for compression & continuous aggregates) | Local | Excellent time-series compression | Medium (extension upgrade coupling + TSL licence caveat) | Secondary option ONLY for City Traffic Time-Series DB if Apache-2.0 subset suffices |

### 1.6 Evidence & Media Object Storage
| Option | Maturity | Licence | Offline / Local Fit | Immutability / Integrity | Operational Complexity | VIMAS Fit & Verdict |
|---|---|---|---|---|---|---|
| **Local POSIX Managed Storage + SHA-256 + Transactional Outbox (`DB-001`/`003`)** | High (native) | Built-in | **100% local/desktop** | Enforced via VIMAS SHA-256 + OS read-only perms / `chattr +i` where supported | **Very Low** | **RECOMMENDED FOR DESKTOP & SINGLE-SERVER NODES** |
| **SeaweedFS / Garage (S3-Compatible Local Object Store)** | High | **Apache-2.0 / AGPL-3.0 (Garage)** *(Note: MinIO is AGPL-3.0 & enterprise community shifts require licence review)* | 100% self-hosted | Native S3 Object Lock (WORM) on supported engines | Medium | **RECOMMENDED FOR MULTI-MACHINE REGIONAL CLUSTERS** (Apache-2.0 SeaweedFS preferred over AGPL-3.0 for commercial licensing cleanliness) |

### 1.7 Computer-Vision Runtime & Edge Accelerators
| Option | Maturity | Licence | Offline Fit | Performance (50 Cams + 20 Jobs) | Commercial Licence Safety | VIMAS Fit & Verdict |
|---|---|---|---|---|---|---|
| **ONNX Runtime (CUDA / TensorRT / OpenVINO EPs) + Clean-Licensed Models (RT-DETR / RF-DETR / Apache-2.0 YOLO-NAS or MIT YOLOX/YOLOv9-MIT)** | High | **MIT** (ONNX Runtime) + **Apache-2.0 / MIT** (selected models) | **100% offline** | High on NVIDIA L4/RTX & Intel OpenVINO; portable to macOS CoreML EP | **CLEAN** (resolves `DST-005` AGPL-3.0 Ultralytics blocker!) | **RECOMMENDED PRIMARY PRODUCTION RUNTIME** |
| **NVIDIA DeepStream SDK / Triton Inference Server (on L4 / Jetson Orin)** | High | Proprietary Free Redistribution (NVIDIA EULA) | 100% offline | **Highest** multi-stream NVDEC + TensorRT throughput (zero CPU frame copies) | NVIDIA hardware lock-in; EULA review required | **RECOMMENDED OPTIONAL ACCELERATOR** for dedicated 50-camera regional/edge GPU appliances |
| **Current PyTorch `.pt` + Ultralytics AGPL-3.0 (`yolo26n.pt`)** | Mature for R&D | **AGPL-3.0** (copyleft conflict for proprietary distribution!) | Offline | Poor CPU latency; pickle deserialization risk (`SEC-007`) | **BLOCKED FOR COMMERCIAL DISTRIBUTION (`DST-005`)** | **PHASE OUT** during Phase 3 (`AI-*`) & Phase 9 (`DST-005`) |

### 1.8 Camera Analytics Interoperability Standards
| Standard | Scope & Official Status | Compatibility Reality | VIMAS Fit & Verdict |
|---|---|---|---|
| **ONVIF Profile S / T + Profile M** (`onvif.org/profiles/profile-m/`) | Profile S/T cover RTSP/H.264/H.265/PTZ; **Profile M** defines standardized XML/JSON analytics metadata & events (vehicles, license plates, humans, geolocation, MQTT event delivery). | **Device-dependent:** Not all IP cameras implement Profile M or reliable ANPR edge metadata; requires per-model capability probe (`F03`) and physical validation (`Stage 10`). | **RECOMMENDED INTEROPERABILITY STANDARD** — ingest Profile M metadata when camera supports it, falling back to VIMAS server-side inference seamlessly |
| **Vendor-Proprietary SDKs (Hikvision ISAPI / Dahua CGI)** | Rich vendor features | Proprietary, high maintenance, breaks across firmware versions | Avoid as core dependency; isolate behind optional adapter only if a contracted site mandates it |

### 1.9 GIS, Mapping & Traffic-Aware Routing (Stage 7)
| Option | Licence | Tanzania Coverage | Live Dynamic Edge Costing | Offline Packs | VIMAS Fit & Verdict |
|---|---|---|---|---|---|
| **Valhalla + OpenStreetMap (OSM) + MapLibre GL + PMTiles** | **MIT / ODbL / BSD-3** | Active Dar es Salaam road & BRT mapping (needs QA) | **Native live traffic tiles + historical profiles** | **Excellent** | **RECOMMENDED PRIMARY STACK** (`07_TRAFFIC_APPLICATION_AND_BUSINESS_FEASIBILITY.md`) |
| **GraphHopper Core + OSM** | Apache-2.0 | Same OSM base | Good (LM/custom models) | Moderate (JVM) | Viable alternative |
| **OSRM + OSM** | BSD-2 | Same OSM base | Weaker for rapid dynamic traffic updates | Good | Not preferred for dynamic congestion ETA |

### 1.10 Distributed Observability & Telemetry
| Option | Licence | Footprint | Offline / LAN Fit | VIMAS Fit & Verdict |
|---|---|---|---|---|
| **OpenTelemetry (OTel) + Prometheus + Grafana + Loki** | **Apache-2.0 / AGPL-3.0 (Grafana/Loki — ops tooling, not linked into VIMAS binary)** | Low-Medium | **100% local/offline** | **RECOMMENDED FOR REGIONAL CLUSTERS** (structured JSON logs + `/metrics` + alert rules) |
| **Local Structured JSON Logs + Built-In `/api/system/capacity` & `SystemLog`** | Built-in | Minimal | **100% desktop** | **RECOMMENDED FOR SINGLE-NODE DESKTOP** (no extra monitoring stack required for homeowners/small offices) |

### 1.11 Desktop Packaging (Linux & macOS — Linked to `DST-001`–`008`)
| Option | Licence | Linux & macOS Parity | Bundle Size & RAM | Security Sandbox | VIMAS Fit & Verdict |
|---|---|---|---|---|---|
| **Tauri v2 (Rust shell + OS native webview) bundling Static React SPA + Frozen Python Backend Sidecar** | **MIT / Apache-2.0** | Strong (AppImage/deb/rpm on Linux; signed/notarised `.app`/`.dmg` on macOS Intel + Apple Silicon) | **Small** (~15–30 MB shell + Python/ONNX sidecar; low idle RAM) | Strong IPC allow-list & hardened runtime | **RECOMMENDED PRIMARY DESKTOP SHELL** (after `DST-*` audit remediation) |
| **Electron** | MIT | Mature cross-platform | Heavy (+150–250 MB Chromium + higher RAM) | Good with `contextIsolation` | Viable fallback if Linux WebKitGTK rendering quirks impact multi-camera WebRTC walls |
| **Browser-Served Local Service + System Tray Helper** | Native | Universal | Lowest | Relies on browser security + loopback auth | Acceptable interim operational packaging for Linux servers; does not satisfy native consumer desktop expectation |

### 1.12 Mobile NAT Traversal & Remote Access (Stage 9 — Deferred)
| Option | Licence | CGNAT Traversal | Router Port Forwarding? | VIMAS Fit & Verdict |
|---|---|---|---|---|
| **MediaMTX + WebRTC (WHEP) + Coturn (STUN/TURN) + Outbound WireGuard/TLS Control Agent** | **MIT / BSD-3 / GPLv2 (kernel WG) or MIT (boringtun)** | **100% CGNAT compatible** | **NONE** | **RECOMMENDED PRIMARY** (`08_FUTURE_HOME_MOBILE_APPLICATION.md`) |
| **Headscale / Tailscale-style Outbound DERP Overlay** | BSD-3 | **100% CGNAT compatible** | **NONE** | Strong companion for control-plane tunneling |
