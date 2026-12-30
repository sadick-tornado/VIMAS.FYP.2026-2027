# 02 — Product Vision & Market-Segmented Capability Map

> [!IMPORTANT]
> **DEFERRED EXECUTION GATE:** All new product tiers, mobile apps, federation, and traffic intelligence capabilities mapped below are **DEFERRED** until the remaining `36/70` audit findings are resolved.

---

## 1. Multi-Tier Product Family Architecture

VIMAS must **not** force a single deployment configuration onto homeowners, commercial warehouses, and city transport authorities. Instead, VIMAS should share one hardened core engine packaged into **five clearly bounded product editions** with distinct security, legal, and hardware envelopes:

| Edition | Target Customers | Camera Envelope | Core Capabilities | Explicitly Excluded / Prohibited |
|---|---|---|---|---|
| **VIMAS Home (Desktop + Future Mobile)** | Private homeowners, small residential compounds | 1–8 cameras | Local Linux/macOS desktop app, F01–F05/F09 basic alerts, local storage, optional future home mobile app (`08`) via outbound relay | No federation, no public-safety APIs, no city traffic feeds, no multi-tenant enterprise overhead |
| **VIMAS Business / Institutional** | Offices, warehouses, schools, hospitals, factories, malls, parking | 8–32 cameras | Full F01–F11, multi-site RBAC, Universal Topbar Search (`09`), audit hash chain, validated Fire/Smoke & ANPR, local NVR/ONVIF | No unapproved external data sharing; PDPC controller registration owned by customer |
| **VIMAS Regional Node (Enterprise / Security Ops)** | Private security operations centres, large campuses, municipal districts | 32–50+ live cameras + 20 concurrent analysis jobs | Multi-worker GPU/edge cluster (`05`), MediaMTX ingest, admission control, S3/local object evidence store, optional federation client | Cannot bypass receiving-node authority or pull raw video without case authorization |
| **VIMAS Federated Public-Safety Edition** | Authorised municipal/national public-safety centres (e.g., Mwenge ↔ Makumbusho) | Multiple regional nodes | Zero-Trust SPIFFE/SPIRE mTLS federation (`03`/`04`), bounded vehicle/event query routing, F10 warrant-linked evidence pull, e-GA / PDPC governance | No unrestricted public access; no silent facial recognition; no automated legal enforcement |
| **VIMAS ITS & Traffic Intelligence Feed** | City transport authorities (DART/LATRA/TANROADS/TARURA) + optional public ETA app | Aggregated corridor telemetry | Privacy-stripped vehicle counts, density, queue length, congestion scores, GIS corridor overlays (`06`/`07`) | **ZERO raw CCTV feeds, ZERO license plates, ZERO personal data** in public traffic APIs; **NO unauthorized BRT corridor access** |

---

## 2. Capability Readiness & Governance Classification

| Capability | Current Status (`5eca0ea`) | Target Stage | Legal / External Approval Required? | Hardware Required? |
|---|---|---|---|---|
| Core F01–F10 Local Workflows | **EXISTING** (Hardened in Phase 1; DB/QA/UX gaps remain) | Stage 1–2 (Audit closure) | Customer PDPC registration for commercial CCTV | Physical cameras (Stage 10) |
| Validated Fire/Smoke & TZ ANPR | **UNVALIDATED PROTOTYPE** (`AI-001`–`008` open) | Stage 1–2 (Phase 3 Audit) | Licensing clearance (AGPL/CompCars); PDPA ANPR notice | Labelled TZ field footage |
| Universal Topbar Search | **PROPOSED (Near-Term)** | Stage 3 (Post-Audit) | No external approval (internal RBAC/tenancy enforced) | No |
| Regional 50-Cam / 20-Job Cluster | **PROPOSED (Deep Architecture)** | Stage 5 | No external approval for private sites | Yes (Dedicated GPU server + edge nodes) |
| Federated Node Query (Mwenge ↔ Makumbusho) | **FUTURE** | Stage 4 & 6 | Inter-organizational Data Sharing Agreement + PDPC DPIA | Multi-machine WAN lab |
| City-Wide Traffic Aggregation | **FUTURE** | Stage 7 | **YES** — DART / TANROADS / TARURA / LATRA / e-GA clearance | Road corridor cameras + GIS/probe feeds |
| Public Traffic & ETA Mobile/Web App | **FUTURE** | Stage 7–8 | **YES** — Authorised traffic data license + OSM/MapLibre attribution | Cloud API hosting |
| Paid Access to Restricted BRT Bus Lanes | **`NOT LEGALLY ESTABLISHED / NOT APPROVED`** | **Blocked / Out of Scope** | **YES — Statutory reform + DART + LATRA + Police + Ministry approval** | N/A |
| Home-Owner Mobile App | **FUTURE (Explicitly Deferred)** | Stage 9 | App Store / Play Store + PDPA privacy disclosures | Relay server + iOS/Android devices |
| City-Wide Person-Description Search | **FUTURE (High-Impact Gated)** | Stage 8+ (Optional) | **YES — Explicit statutory lawful basis + PDPC DPIA + warrant control** | Validated attribute model (no biometrics) |

---

## 3. Product-Market Fit & Installation Profile Adaptation

Existing F01 `Site` installation profiles (`HOME`, `OFFICE`, `WAREHOUSE`, `HOSPITAL`, `SCHOOL`, `TRAFFIC_ROAD`, `FACTORY`, `MALL`, `PARKING_FACILITY`) provide a natural configuration hook that future editions can extend (post-audit) to enforce market-appropriate defaults:
- **Retention defaults:** 7–14 days for residential/parking ANPR vs 30–90 days (with F10 legal hold) for institutional security.
- **Role presets:** Single-owner admin for `HOME`; strict multi-site `admin`/`operator`/`viewer` separation for `HOSPITAL`/`SCHOOL`/`OFFICE`; read-only traffic-analyst role for `TRAFFIC_ROAD`.
- **Privacy defaults:** Camera privacy-masking polygons enabled by default for public-facing entrances (`PRV-003`), viewer plate masking strictly enforced (`PRV-001`), and automatic AI provenance banners (`MODEL_PROPOSED` vs `HUMAN_VERIFIED`).
