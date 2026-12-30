# 07 — Public Traffic Application, Business Feasibility & Restricted BRT-Lane Legal Assessment

> [!IMPORTANT]
> **DEFERRED EXECUTION GATE — DO NOT IMPLEMENT YET:**
> This document is part of the deferred strategic planning package (`planning/VIMAS_FUTURE_PLATFORM_STRATEGY_2026-12-30/`). **Neither the public traffic application nor any BRT corridor access/payment feature may be implemented.** All future product work remains blocked until ALL remaining `36/70` audit findings are closed, and the restricted BRT corridor concept carries an explicit **`NOT LEGALLY ESTABLISHED / NOT APPROVED`** determination below.

| Metadata | Value |
|---|---|
| **Document ID** | `07_TRAFFIC_APPLICATION_AND_BUSINESS_FEASIBILITY.md` |
| **Authoring Date** | `2026-12-30` |
| **Primary Context** | Dar es Salaam Motorist Journey Planning, Sustainable VIMAS Revenue Models, and Statutory BRT Corridor Review |
| **BRT Paid-Access Verdict** | **`NOT LEGALLY ESTABLISHED / NOT APPROVED`** (Road Traffic Act Cap. 168 R.E. 2023) |

---

## 1. Public Traffic & Journey-ETA Application Architecture

The proposed public motorist application (mobile/web) enables Dar es Salaam drivers to compare routes, see corridor congestion and verified road incidents, and inspect confidence-bounded travel-time estimates — **completely isolated from VIMAS CCTV feeds and surveillance databases**.

```mermaid
flowchart LR
    subgraph VIMAS_BOUNDARY ["VIMAS Regional & City Traffic Plane [FUTURE]"]
        TDB[("Aggregated Road-Segment Telemetry\n(Counts, Congestion Index, Incidents,\nFreshness & Confidence — NO CCTV/PLATES)")]
    end

    subgraph EXT_DATA ["External Map & Probe Inputs [PROPOSED]"]
        OSM["OpenStreetMap Tanzania\n(Road Graph, Turn Restrictions, Speed Limits)"]
        PROBE["Authorised External GPS / Transit Probes\n(Required for Non-Camera Segments)"]
    end

    subgraph TRAFFIC_APP_BACKEND ["Public Traffic API Tier — Public DMZ [FUTURE]"]
        TILE["Vector Map Tile Server\n(PMTiles / Martin + MapLibre Style)"]
        ROUTE["Traffic-Aware Routing Engine\n(Valhalla — Dynamic Edge Costing +\nHistorical Time-of-Day Profiles)"]
        ETA["ETA & Uncertainty Estimator\n(Outputs Range: e.g., 32–44 min +\nConfidence + Last-Updated Timestamp)"]
        PUBAPI["Public Read-Only API Gateway\n(Rate-Limited, CDN-Cached, Zero Auth to CCTV)"]
    end

    subgraph CLIENT ["Motorist Web / Mobile App [FUTURE]"]
        UI["MapLibre GL Map UI\n(Start/Destination, Alternative Routes,\nCongestion Overlay, Offline Cached Tiles,\nNo Persistent User Location Tracking)"]
    end

    TDB -->|"One-Way Export\n(Aggregated Segments Only)"| ROUTE
    OSM --> TILE
    OSM --> ROUTE
    PROBE -.->|"If Authorised"| ROUTE
    ROUTE --> ETA
    TILE --> PUBAPI
    ETA --> PUBAPI
    PUBAPI -->|"HTTPS / Low-Bandwidth GeoJSON & PBF"| UI
```

### 1.1 Mapping & Routing Engine Comparison (Tanzania Coverage & Licensing)

| Technology | Licence | Tanzania Road Coverage | Dynamic Traffic Costing | Offline / Low-Bandwidth | Cost / Lock-In | VIMAS Fit |
|---|---|---|---|---|---|---|
| **Valhalla** + **OpenStreetMap (OSM)** + **MapLibre GL** | **MIT / ODbL / BSD-3** | Good on Dar es Salaam arterial/BRT corridors (continuous OSM Tanzania community updates; requires local map QA) | **Native** — supports dynamic traffic speed tiles & historical time-of-day speed profiles without full graph rebuilds | **Excellent** (tiled graph + PMTiles offline Dar es Salaam pack ~30–60 MB) | **Self-hosted infrastructure only; zero per-request API fees** | **RECOMMENDED PRIMARY STACK** |
| **OSRM (Open Source Routing Machine)** + OSM | BSD-2 | Same OSM Tanzania base | Weak for frequent live updates (Contraction Hierarchies require expensive graph preprocessing; MLD helps but less flexible than Valhalla costing) | Good | Self-hosted | Secondary option (less suited to live dynamic traffic edge updates) |
| **GraphHopper** (Open-Source Core) + OSM | Apache-2.0 | Same OSM Tanzania base | Good via custom models / LM / hybrid mode | Moderate (JVM memory footprint higher than Valhalla C++) | Self-hosted (paid SaaS for enterprise traffic) | Viable alternative if JVM operations are acceptable |
| **Google Maps Platform / Mapbox Directions** | Proprietary commercial | Highest global probe traffic accuracy out-of-the-box | Managed live crowd-sourced traffic (already has live Dar es Salaam GPS probe data) | Restricted by TOS (strict caching prohibitions) | High recurring per-1,000 route/map loads cost + hard vendor lock-in + TOS limits combining external telemetry | **Unsuitable** as core open platform; also highlights intense existing competition (Google Maps is already free to Tanzanian drivers) |

### 1.2 ETA Truthfulness, Uncertainty & Motorist Privacy
1. **No False Precision:** ETAs must **never** be presented as exact guarantees. Every route card must display:
   - An **ETA range** (e.g., `34–46 min`),
   - A **coverage & confidence badge** (`High` when camera + probe data are `<5 min` old across `>=70%` of route; `Low / Historical Estimate Only` when corridor segments lack live sensors), and
   - An explicit **`Last updated`** timestamp.
2. **Cold-Start Reality Check:** On Day 1, if VIMAS monitors only 2–5 corridors (e.g., Mwenge–Makumbusho), it **cannot** outperform Google Maps across unmonitored Dar es Salaam neighbourhoods. Value must start as **corridor-specific intelligence** (live intersection queue status, verified flood/accident warnings, historical peak-hour charts) rather than claiming full city-wide GPS-grade navigation.
3. **Motorist Location Privacy:** Route requests (`origin -> destination`) must be **stateless by default** — never linked to user identities, device IMEIs, or stored as personal movement histories without explicit PDPA 2022 opt-in consent.

---

## 2. Sustainable Business & Revenue Feasibility Analysis

No fictional revenue numbers are invented below. Every model is evaluated honestly against Tanzanian market reality, infrastructure costs, procurement complexity, and legal dependencies.

| Revenue Model | Target Customer | Market Need | Legal & Procurement Complexity | Operational Cost | Verdict & Timing |
|---|---|---|---|---|---|
| **1. Per-Site / Per-Node Software Licensing + Annual Support** | Commercial buildings, warehouses, factories, schools, hospitals, private security firms | **High & Immediate** (replaces fragile manual CCTV monitoring) | **Low** (private B2B contract + customer PDPA compliance) | **Low** (customer-hosted hardware; remote updates/support) | **STRONGEST NEAR-TERM COMMERCIAL MODEL** (after 70/70 audit closure + licensing cleanup `DST-005`) |
| **2. Turnkey Installation, Calibration & Integration Services** | Enterprises, gated estates, campuses, industrial parks | **High** (camera placement, ONVIF setup, zone/ANPR calibration) | **Low-Medium** (local contracting, electrical/ICT norms) | **Medium** (field technician labour, hardware warranty) | **VIABLE NEAR-TERM** (cash-flow positive alongside licensing) |
| **3. Institutional / Enterprise Managed Operations & SLA Contracts** | Multi-site corporations, banks, logistics hubs, university campuses | **Medium-High** | **Medium** (SLA liabilities, PDPA Data Processor agreements) | **Medium-High** (24/7 support desk, monitoring reliability) | **VIABLE MEDIUM-TERM** (requires proven reliability & observability `PRF-*`) |
| **4. Commercial Fleet / Logistics Traffic-Data API** | Delivery companies, bus/logistics operators, ride-hailing fleets | **Medium** (only valuable once real corridor density & accuracy beat free maps) | **Medium** (data licensing, non-personal telemetry boundary) | **Medium** (API hosting, corridor data maintenance) | **LONG-TERM / CONDITIONAL** on real corridor sensor coverage |
| **5. Public-Sector ICT Contracts / Subcontracting (DART, TANROADS, TARURA, Municipalities)** | Government agencies & prime ITS contractors | **High** (active World Bank DUTP / BRT ITS tenders) | **Very High** (Public Procurement Act, e-GA Cap. 273 clearance, PDPC RCMIS, multi-year tender cycles, performance bonds) | **High** (compliance audits, local support SLA) | **LONG-TERM ONLY** (best approached as specialized software subcontractor to certified ITS primes after full production validation) |
| **6. Public-Private Partnership (PPP) for City Traffic Infrastructure** | Ministry of Finance / PPP Centre / Transport Authorities | Unproven for startup-led CCTV | **Extreme** (Tanzania PPP Act statutory approval, feasibility studies, multi-year sovereign/municipal approvals) | **Very High** (capital outlay for poles, fiber, power, servers) | **NOT VIABLE NEAR-TERM** — do not build product strategy assuming PPP funding |
| **7. Consumer Home Mobile Subscription** | Private homeowners with VIMAS desktop/box | **Medium** (price-sensitive consumer market vs cheap Chinese cloud camera apps) | **Low-Medium** (PDPA consumer notice, app-store compliance) | **Medium** (TURN/relay bandwidth costs per video stream) | **DEFERRED** (`08_FUTURE_HOME_MOBILE_APPLICATION.md`) |
| **8. Paid Private Access to Restricted BRT Bus Lanes** | Private motorists stuck in traffic | Superficial demand from motorists, **zero statutory basis** | **BLOCKED BY LAW** (see Section 3 below) | Extreme legal/safety liability | **`NOT LEGALLY ESTABLISHED / NOT APPROVED`** |

---

## 3. Special Feasibility Study: Paid Private Motorist Access to Restricted BRT Bus Lanes

> [!CAUTION]
> **FORMAL DETERMINATION: `NOT LEGALLY ESTABLISHED / NOT APPROVED`**
> **VIMAS MUST NOT DESIGN, BUILD, MARKET, OR OPERATE ANY FEATURE THAT AUTHORISES PRIVATE MOTORISTS TO ENTER RESTRICTED DART BRT BUS LANES, COLLECTS ACCESS FEES FOR BRT LANES, OR ISSUES TRAFFIC FINES.**

### 3.1 Verified Legal, Institutional & Regulatory Findings (Tanzania)
1. **Statutory Prohibition Under Road Traffic Act (Cap. 168 R.E. 2023):** Dedicated Dar es Salaam BRT corridors are legally restricted to authorised DART rapid-transit buses and specifically exempted statutory emergency/official vehicles. Private motorists entering BRT lanes commit a traffic offence enforced by the **Tanzania Police Force (Traffic Division)** via on-spot/electronic fines and vehicle impoundment.
2. **No Existing Paid-Access / Congestion-Pricing Permit Framework:** Primary review of **DART**, **LATRA**, **Road Traffic Act Cap. 168 R.E. 2023**, and the **DART BRT Phase 4 ITS Terms of Reference** (`final_TOR BRT 4.pdf`) confirms **zero statutory framework** allowing private vehicles to pay for temporary access to BRT lanes during congestion. Payment through a private software app **cannot** confer legal immunity from traffic enforcement.
3. **Government Payment & Authority Mandate:** Under Tanzania's public finance and **e-Government Act (Cap. 273 R.E. 2023)** rules, any lawful public road-user fee, toll, or permit must be established by statutory instrument (Ministerial regulation / Parliament), administered by the competent transport authority (**DART / TANROADS / LATRA / Police**), and collected strictly through authorised government revenue channels (**GePG — Government Electronic Payment Gateway**), with formal public consultation and legal appeal mechanisms.
4. **Severe Safety & Transit-Service Risks:**
   - Dedicated BRT lanes exist specifically to protect high-capacity public transit (carrying tens of thousands of commuters per hour) from private-car gridlock. Admitting private vehicles during peak congestion **directly defeats BRT reliability** and traps rapid buses behind stalled or broken-down private cars with limited overtaking space.
   - **Emergency Vehicle Priority Conflict:** Ambulances, fire engines, and police vehicles rely on unobstructed BRT lanes during city gridlock; introducing paid private traffic increases collision and blockage risk at narrow BRT stations and barriers.
   - **Liability & Dispute Risk:** If a motorist paid an app fee and was still stopped, fined, or involved in a collision inside a BRT corridor, the software operator would face severe civil, criminal, and regulatory liability.

### 3.2 Mandatory Policy Guardrails
- **Strict Separation of Enforcement:** Even in a hypothetical future where Parliament and transport authorities enacted a lawful High-Occupancy Toll (HOT) or dynamic congestion-pricing corridor, **only the statutory authority** may set access rules, grant exemptions, collect GePG fees, or adjudicate violations. VIMAS could at most serve as a **read-only technical sensor/interoperability component** under formal government contract — never an autonomous issuer of access permits or legal fines.
- **Recommended Commercial Pivot:** Focus VIMAS's mobility ambitions on **lawful, high-value commercial alternatives**: (a) commercial/institutional CCTV analytics licensing, (b) authorised corridor traffic telemetry & bus-lane obstruction *detection* (alerting DART/Police operations centres to breakdowns, flooding, or crashes blocking BRT buses so rapid transit moves faster), and (c) open corridor ETA/incident awareness.
