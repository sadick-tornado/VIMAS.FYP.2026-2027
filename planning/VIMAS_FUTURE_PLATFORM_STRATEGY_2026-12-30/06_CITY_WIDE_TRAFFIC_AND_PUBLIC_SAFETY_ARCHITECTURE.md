# 06 — City-Wide Traffic Intelligence & Public-Safety Architecture (Dar es Salaam & Tanzania)

> [!IMPORTANT]
> **DEFERRED EXECUTION GATE — DO NOT IMPLEMENT YET:**
> This document is part of the deferred strategic planning package (`planning/VIMAS_FUTURE_PLATFORM_STRATEGY_2026-12-30/`). **No city-wide traffic ingestion, public-road aggregation service, or government integration may be built until ALL remaining `36/70` audit findings are closed, dedicated hardware benchmarks pass, and formal statutory approvals from relevant Tanzanian authorities are secured.**
> **NO ENDORSEMENT DISCLAIMER:** VIMAS has **zero existing contracts, approvals, data-sharing agreements, or institutional endorsements** from DART, LATRA, TANROADS, TARURA, the Tanzania Police Force, or e-GA. Every institutional integration described below is a researched architectural target requiring formal procurement and legal authorisation.

| Metadata | Value |
|---|---|
| **Document ID** | `06_CITY_WIDE_TRAFFIC_AND_PUBLIC_SAFETY_ARCHITECTURE.md` |
| **Authoring Date** | `2026-12-30` |
| **Primary Target Context** | Dar es Salaam Metropolitan Transport & Public-Safety Ecosystem (Tanzania) |
| **Status Classification** | `FUTURE / REQUIRES EXTERNAL APPROVAL / REQUIRES HARDWARE VALIDATION` |

---

## 1. Core Architectural Principle: Separate Public Safety from Traffic Intelligence

Deploying CCTV on public roads, major intersections (e.g., Mwenge, Bamaga, Makumbusho, Ubungo, Morocco, Kariakoo, Magomeni), bridges, and arterial corridors creates two fundamentally different operational domains that **must be strictly separated at the network, data-model, and RBAC boundaries**:

1. **Traffic & Mobility Telemetry Plane (Non-Personal / Aggregated):**
   - Outputs: vehicle counts by class (bus, daladala, car, bajaji, bodaboda, truck), lane occupancy %, directional flow rates, estimated queue length (meters / vehicle equivalents), stopped-vehicle/incident flags, data freshness timestamps, and explicit confidence scores.
   - **Contains ZERO raw CCTV video, ZERO cropped faces, and ZERO vehicle license plate strings.**
2. **Authorised Public-Safety & Investigation Plane (Personal / Evidentiary — Strictly Restricted):**
   - Outputs: audited ANPR observations, verified incident clips, immutable SHA-256 evidence bundles, and case-scoped cross-node search results (`04_FEDERATED_SEARCH_AND_NODE_COMMUNICATION.md`).
   - Accessible **exclusively** to legally authorised operators and investigators under role-based, case-linked, immutable audit logging.

---

## 2. City-Wide Traffic Aggregation Architecture

```mermaid
flowchart TD
    subgraph REGIONS ["Independent Regional VIMAS Nodes [PROPOSED / FUTURE]"]
        R1["Mwenge Regional Node\n(Local CCTV + Edge/GPU Analytics\nOwns Local Raw Video & Evidence)"]
        R2["Makumbusho Regional Node\n(Local CCTV + Edge/GPU Analytics\nOwns Local Raw Video & Evidence)"]
        R3["Ubungo / CBD Regional Node\n(Local CCTV + Edge/GPU Analytics\nOwns Local Raw Video & Evidence)"]
    end

    subgraph EXT ["Authorised External Transport & GIS Data [REQUIRES EXTERNAL APPROVAL]"]
        OSM["GIS Road Network\n(OSM Tanzania / TANROADS / TARURA)"]
        VTMS["Public Transport & GPS Probe Feeds\n(e.g., LATRA VTMS / DART ITMS\nIF Authorised)"]
        SIG["Traffic Signal / Roadwork / Weather Feeds\n(IF Authorised)"]
    end

    subgraph CITY_TRAFFIC ["City-Wide Traffic Aggregation Plane [FUTURE]"]
        AGG["Traffic Telemetry Aggregator\n(Ingests ONLY Anonymised Counts,\nSpeed/Queue Estimates, Incidents,\nFreshness & Confidence)"]
        FUSE["Segment Travel-Time & Fusion Engine\n(Fuses Camera Flow + Road Graph +\nAuthorised External Probe Data)"]
        TDB[("Time-Series Traffic DB\n(Aggregated Road-Segment Metrics;\nZERO Raw Video / ZERO Plates)")]
    end

    subgraph ROLES ["Strictly Role-Separated Consumers [FUTURE]"]
        U1["Regional Camera Operators\n(Local Site Live Wall Only)"]
        U2["City Traffic Operations Centre\n(Map, Congestion, Incidents, Node Health;\nNO Raw CCTV by Default)"]
        U3["Authorised Public-Safety Investigators\n(Federated Case-Linked Search\nvia Separate Zero-Trust Plane)"]
        U4["Public Traffic API / Motorist App\n(Read-Only Aggregated Segments & ETAs)"]
    end

    R1 -->|"Signed Anonymised Telemetry\n(NATS JetStream / HTTPS)"| AGG
    R2 -->|"Signed Anonymised Telemetry"| AGG
    R3 -->|"Signed Anonymised Telemetry"| AGG
    AGG --> TDB
    OSM --> FUSE
    VTMS -.->|"Authorised API"| FUSE
    SIG -.->|"Authorised API"| FUSE
    TDB --> FUSE
    FUSE --> U2
    FUSE --> U4
    R1 -.->|"Local Auth"| U1
    R1 -.->|"Separate mTLS Federation\n(NOT via Traffic DB)"| U3
    R2 -.->|"Separate mTLS Federation"| U3
```

---

## 3. Technical Reality of CCTV-Derived Traffic Intelligence

### 3.1 What Camera Analytics CAN Reliably Measure (After Hardware Calibration)
| Traffic Indicator | Measurement Method | Reliability / Prerequisites |
|---|---|---|
| **Classified Vehicle Counts** | Virtual line crossing (F05) + validated vehicle detector (car, bus, truck, motorcycle/bodaboda, three-wheeler/bajaji) | **High** when camera mounting height, angle, lighting, and African vehicle classes (`AI-004`/`008`) are validated. |
| **Directional Flow Rate (veh/min)** | Rolling window aggregation of directional line crossings | **High** — low bandwidth, trivial to publish every 15–60 s. |
| **Lane Occupancy & Queue Length** | Calibrated zone occupancy (F05) + homography (image pixel -> real-world ground meters) | **Moderate-High** — requires per-camera geometric calibration; degrades in heavy rain, glare, or tall truck occlusion. |
| **Stopped-Vehicle / Road Incident Flag** | Dwell-time threshold (F05) inside active travel lane + human operator confirmation | **Moderate** — must distinguish legal red-light queues from breakdowns/crashes; requires operator verification before public broadcast. |
| **Data Freshness & Confidence Score** | Derived from camera health state (F09), frame drop rate, visibility/blur score, and age since last observation | **Mandatory** — stale (`>120 s`) or `UNKNOWN` cameras must downgrade segment confidence rather than report false "free flow". |

### 3.2 What CCTV Alone CANNOT Reliably Measure
- **End-to-End Road-Segment Travel Time & City-Wide ETA:** Cameras observe **points** (intersections/bridges), not continuous road corridors. Between Mwenge and Makumbusho, a mid-block accident, flooded culvert, or police checkpoint outside camera field-of-view causes severe delay invisible to point cameras alone.
- **Cross-Camera Point-to-Point Re-Identification for Travel Time:** Measuring segment travel time via ANPR plate matching across two intersections triggers **personal data processing** under Tanzania PDPA 2022 unless plates are converted into rotating, salted, non-reversible cryptographic tokens with short TTLs (<15 minutes) inside an authorised lawful basis and DPIA.
- **Required External Data Fusion:** Accurate corridor travel times require fusing camera flow/queue metrics with:
  1. Authoritative road graph geometry, one-way rules, turn restrictions, and speed limits (OpenStreetMap Tanzania + TANROADS/TARURA road classifications).
  2. Authorised GPS probe / transit telemetry (e.g., bus/fleet anonymised probe speeds if legally shared by LATRA/DART or commercial fleets).
  3. Traffic signal phasing/preemption state and planned roadwork/closure notices.
  4. Weather/flooding alerts (heavy seasonal rains sharply alter Dar es Salaam arterial capacity).

---

## 4. Verified Dar es Salaam & Tanzania Institutional & ITS Stakeholder Map

Independent primary research conducted on `2026-12-30` confirms that Dar es Salaam **already has active, multi-million-dollar statutory transport and ITS programmes**. VIMAS must be positioned as an **interoperable, complementary software component** — never as a competing or bypassing shadow system.

| Institution | Statutory Mandate & Verified Current Programmes (Primary Sources) | Overlap / Complementarity with VIMAS | Mandatory Approval / Engagement Gate |
|---|---|---|---|
| **DART (Dar Rapid Transit Agency)** | Operates Dar es Salaam BRT corridors; actively executing **World Bank–funded Dar es Salaam Urban Transport Improvement Project (DUTP)** including **BRT Phase 4 ITS (30.12 km corridor: Bibititi–Ali Hassan Mwinyi–Bagamoyo Rd–Sam Nujoma–Mwenge–Tegeta Dawasa)** (`final_TOR BRT 4.pdf`, verified 2026-12-30). Specifies **DARTnet** high-capacity fiber backbone, **ITMS** (Intelligent Transport Management System), **AFC** (Automated Fare Collection), **CCTV & Traffic Surveillance**, **Variable Message Signs (VMS)**, and dedicated **Traffic Control Centre (TCC)**. | **Direct Institutional Overlap on Mwenge / Bagamoyo Rd / Sam Nujoma corridors!** VIMAS cannot deploy independent cameras on DART corridors, but could offer standards-based analytics/interoperability (ONVIF Profile M, REST/GTFS-RT/DATEX-style telemetry) if tendered or partnered. | Formal procurement / MoU with DART + alignment with DARTnet/ITMS architecture. |
| **LATRA (Land Transport Regulatory Authority)** | Regulates public passenger and freight land transport in mainland Tanzania; operates mandatory **Vehicle Tracking and Monitoring System (VTMS)** tracking licensed buses/public transport vehicles in real time. | **Complementary Data Source:** Aggregated anonymised transit speed/position feeds from LATRA VTMS would dramatically improve city ETA accuracy — **only** under formal data-sharing agreement. | Formal LATRA regulatory & data-sharing authorisation. |
| **TANROADS (Tanzania National Roads Agency)** | Manages trunk and regional roads (including Dar es Salaam arterial highways, bridges, weighbridges, and major trunk corridors). | Controls right-of-way, poles, fiber ducts, and trunk-road traffic infrastructure. | Right-of-way & infrastructure installation permit + MoU. |
| **TARURA (Tanzania Rural and Urban Roads Agency)** | Manages district, feeder, and urban municipal roads across Dar es Salaam municipalities (Kinondoni, Ilala, Temeke, Ubungo, Kigamboni); operates **TeRMIS / DRAMIS** road inventory & management systems. | Controls urban collector/feeder streets where private/municipal junctions connect to trunk roads. | Municipal / TARURA road-asset & installation approvals. |
| **Tanzania Police Force (Traffic Police Division)** | Enforces the **Road Traffic Act (Cap. 168 R.E. 2023)**, including dedicated BRT bus-lane restrictions, incident response, and electronic traffic enforcement. | Sole lawful enforcement authority for road-traffic offences and public-safety investigations. **VIMAS must NEVER autonomously issue fines or declare legal guilt.** | Formal Police / Ministry of Home Affairs authorisation & evidentiary chain-of-custody validation under **Electronic Transactions Act Cap. 442 §18(2)**. |
| **e-GA (e-Government Authority)** | Statutory regulator under the **e-Government Act (Cap. 273 R.E. 2023)** governing all public-sector ICT systems, mandatory pre-deployment ICT project approval, interoperability via **GovESB** (Government Enterprise Service Bus), government payments via **GePG**, cybersecurity standards, and the **Emerging Technologies / AI Governance Framework**. | **Mandatory Gatekeeper** for ANY public-sector VIMAS deployment or integration with DART, TANROADS, TARURA, LATRA, or Police. | Formal e-GA technical compliance review, security assessment, and GovESB/GePG compliance. |
| **PDPC (Personal Data Protection Commission)** | Enforces the **Personal Data Protection Act, 2022 (Cap. 44)** and **2023 Data Protection Regulations**; operates mandatory **RCMIS** (Registration & Compliance Management Information System) for Data Controllers & Data Processors. | Governs ALL processing of identifiable video, faces, license plates, and cross-node personal-data queries in both private and public deployments. | Mandatory PDPC registration (RCMIS), Data Protection Officer (DPO) appointment, DPIA, and lawful-basis documentation. |

---

## 5. Role-Separated City Operations & Governance Model

| Role | Live CCTV Access | Aggregated Traffic Map | ANPR / Vehicle Search | Cross-Node Federation | Case / Evidence Export |
|---|---|---|---|---|---|
| **Regional Camera Operator** | Local authorised site cameras only | Local region overlay | Local site only (if granted) | **NO** | Local site only (audited) |
| **City Traffic Operator** | **NONE by default** (explicit audited incident-clip request only) | Full city road congestion, queue, incidents, node health | **NO** | **NO** | Aggregated CSV/traffic reports only |
| **Authorised Public-Safety Investigator** | Only via approved case-linked evidence pull | Read-only context | Case-scoped local + federated (logged with warrant/case ID) | **YES** (policy-gated & audited) | SHA-256 verified evidence package (audited) |
| **System Administrator** | Health/config telemetry only (no unrestricted live/private snooping) | Node health & SLA metrics | Policy configuration only | Node trust/certificate lifecycle | System diagnostics (redacted) |
| **Public Motorist / Read-Only Consumer** | **NEVER** | Anonymised road-segment traffic & confidence-bounded ETA | **NEVER** | **NEVER** | **NEVER** |

---

## 6. Interoperability Requirements for Public-Sector Readiness

To avoid locking Tanzanian authorities into proprietary formats, any future city-wide VIMAS traffic module must support:
1. **ONVIF Profile M** for ingesting standardized camera-side analytics metadata (vehicle class, bounding box, plate strings where supported by hardware) alongside VIMAS server-side analytics.
2. **Open Geospatial Standards (GeoJSON / OpenStreetMap Way IDs / OpenLR dynamic location referencing)** so road-segment congestion metrics align with TANROADS, TARURA, and DART GIS layers without vendor lock-in.
3. **GovESB-Compatible Signed REST/JSON APIs** (explicit OpenAPI 3.1 contracts, mTLS, immutable audit IDs) for potential future government interoperability.
4. **Strict Offline/Degraded Autonomy:** If the City Traffic Aggregator goes offline, every Regional VIMAS Node continues operating locally without disruption, buffering only recent telemetry summaries up to a bounded TTL (stale traffic telemetry >15 minutes is expired rather than replayed as live congestion).
