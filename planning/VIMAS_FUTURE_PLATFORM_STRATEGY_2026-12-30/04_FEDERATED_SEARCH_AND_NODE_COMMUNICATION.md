# 04 — Federated Search & Node Communication Architecture

> [!IMPORTANT]
> **DEFERRED EXECUTION GATE:** This specification is a **FUTURE architectural blueprint**. No federation code, certificates, or cross-node endpoints may be built until all `70/70` audit findings are resolved and Stage 4 prerequisites are met.

---

## 1. End-to-End Scenario: Mwenge → Bamaga → Makumbusho Vehicle Search (`PROPOSED`)

### Operational Context
- **Node A (`tz-dar-mwenge-01`):** Monitors ~50 cameras along Mwenge → Bamaga (New Bagamoyo Road corridor). Last observes candidate plate `T 482 DQR` (confidence `0.89`, white SUV, heading southbound toward Bamaga) at `2026-12-30T08:14:22Z`.
- **Node B (`tz-dar-makumbusho-01`):** Operates on an independent LAN/ISP covering Makumbusho Bus Terminal & Ali Hassan Mwinyi junction. Owns its own PostgreSQL DB, operators, and retention policies.
- **Objective:** Authorized Mwenge investigator (with an active F10 Case `VIM-2026-00412`) queries the federation for candidate observations of `T 482 DQR` after `08:14:00Z` without accessing Makumbusho's database or live cameras.

```mermaid
sequenceDiagram
    autonumber
    actor Op as Mwenge Operator (F10 Case Active)
    participant NodeA as Mwenge VIMAS Node (tz-dar-mwenge-01)
    participant Broker as Federation Query Broker & Geo-Registry
    participant NodeB as Makumbusho VIMAS Node (tz-dar-makumbusho-01)
    participant NodeC as Ubungo VIMAS Node (tz-dar-ubungo-01)

    Op->>NodeA: Initiate Federated Vehicle Search (plate="T 482 DQR", after=08:14:00Z, case_ref="VIM-2026-00412", radius=8km)
    NodeA->>NodeA: Verify local RBAC (federation.query + vehicles.read_full) & log local AuditLog
    NodeA->>Broker: Signed FederatedQueryRequest (mTLS SVID, correlation_id, ttl=15s, geo_corridor)
    Broker->>Broker: Validate SVID, signature, nonce replay-cache, rate limit & select relevant nodes (Geo/Corridor Index -> NodeB, NodeC; NOT city-wide broadcast!)
    par Fan-out (max_fanout=10, timeout=4000ms)
        Broker->>NodeB: Forward signed FederatedQueryRequest
        Broker->>NodeC: Forward signed FederatedQueryRequest
    end
    NodeB->>NodeB: Independent Policy Enforcement Point (Verify NodeA trust, purpose, case_ref, local retention/scope; audit inbound query)
    NodeB->>NodeB: Query local vehicle_sightings (indexed plate_compact + time window)
    NodeB-->>Broker: Metadata-Only Candidate Response (node_id, camera_code, geo, timestamp, plate_conf=0.86, attrs, review_status="UNREVIEWED", evidence_token_ref, NO raw video)
    NodeC-->>Broker: Status: NODE_OFFLINE (timeout / circuit open)
    Broker-->>NodeA: Aggregated Partial Response (NodeB: 1 candidate, NodeC: UNAVAILABLE)
    NodeA-->>Op: Display Candidate with Provenance Badge ("PROBABLE CROSS-NODE MATCH — UNREVIEWED — Source: Makumbusho")
    Note over Op,NodeB: Phase 2 — Optional Explicit Evidence Retrieval (Separate Authorization Gate)
    Op->>NodeA: Request Plate/Vehicle Crop for Candidate #1 (justified by case_ref)
    NodeA->>NodeB: Signed EvidencePullRequest (via Broker relay, mTLS, evidence_token_ref, case_ref)
    NodeB->>NodeB: Verify NodeA evidence entitlement, verify on-disk SHA-256, log outbound disclosure AuditLog
    NodeB-->>NodeA: Encrypted Crop JPEG + SHA-256 Digest + Provenance Envelope
```

---

## 2. Avoiding City-Wide Broadcast Storms: Geo-Corridor Routing

Broadcasting every search to 50+ city nodes causes unacceptable amplification, latency, and privacy exposure. The Federation Registry indexes every participating node by:
1. **Administrative & Trust Domain:** Organization ID, jurisdiction, and permitted query classes (`VEHICLE_PLATE`, `VEHICLE_ATTR`, `TRAFFIC_AGGREGATE`, `CASE_EVIDENCE`).
2. **Spatial Bounding Polygon + Corridor Graph:** Road segments and exit-heading adjacencies (e.g., Mwenge southbound connects to Bamaga → Makumbusho → Morocco → Posta; Mwenge westbound connects to Mlalakuwa → Ubungo).
3. **Hop-Expanded Selective Fan-Out:**
   - **Ring 1 (Default, `<= 5` nodes):** Nodes reachable within plausible travel time `(query_elapsed_s × max_urban_speed)` along the connected road corridor graph.
   - **Ring 2 (Explicit Operator Escalation, `<= 15` nodes):** Wider Dar es Salaam municipality when a vehicle is not located in Ring 1.
   - **Hard Guardrails:** `max_fanout = 15`, per-node timeout `4,000 ms`, total query wall-clock budget `8,000 ms`, server-side cancellation on client abort, and pagination (`limit <= 50` candidates per node).

---

## 3. Node Trust, Identity & Zero-Trust Enforcement

- **Never Trust IP Addresses:** Every node holds a short-lived X.509 **SPIFFE Verifiable Identity Document (SVID)** (e.g., `spiffe://vimas.tz/org/dar-security/node/tz-dar-mwenge-01`, 1-hour TTL, auto-rotated by SPIRE Agent).
- **Double-Layer Authorization:**
  1. **Requesting Node (Mwenge):** Verifies the operator's role (`federation.query` + `vehicles.read_full`), requires a non-empty `case_reference` & `lawful_purpose_code`, and logs an immutable SHA-256 hash-chained `AuditLog`.
  2. **Receiving Node (Makumbusho):** Independently enforces its own Policy Enforcement Point (PEP) — verifying the requesting node's trust tier, checking whether Mwenge is authorized for `plate_search`, rejecting expired timestamps (`|now - issued_at| > 60s`) or replayed `nonce` UUIDs, filtering out Makumbusho's `PRIVATE_JOB` records completely, and logging the inbound query into Makumbusho's own `audit_logs`.
- **Compromised Node Revocation:** Revoking a node's SPIRE registration entry + publishing a signed revocation event over NATS JetStream invalidates the node across all peers within seconds (`<= 60s` max cache TTL).

---

## 4. Proposed Federation API & Envelope Contract (`PROPOSED`)

```json
{
  "schema_version": "vimas.federation.query.v1",
  "correlation_id": "9f2a1d3e-8b4c-4a12-9f01-2c8d7e6f5a4b",
  "nonce": "3e7b9a10-4c2d-4e8f-8a1b-9c0d1e2f3a4b",
  "issued_at_utc": "2026-12-30T08:16:05.120Z",
  "expires_at_utc": "2026-12-30T08:16:20.120Z",
  "requesting_node_spiffe": "spiffe://vimas.tz/org/dar-ops/node/tz-dar-mwenge-01",
  "actor_pseudonym_hash": "hmac-sha256:7c9e...14a2",
  "case_reference": "VIM-2026-00412",
  "purpose_code": "AUTHORIZED_VEHICLE_INVESTIGATION",
  "query_type": "VEHICLE_CANDIDATE_SEARCH",
  "criteria": {
    "plate_compact": "T482DQR",
    "vehicle_class": "car",
    "vehicle_color": "white",
    "time_from_utc": "2026-12-30T08:14:00Z",
    "time_to_utc": "2026-12-30T08:30:00Z"
  },
  "routing": {
    "corridor_hint": "DAR_BAGAMOYO_SOUTHBOUND",
    "max_nodes": 5,
    "per_node_timeout_ms": 4000
  }
}
```

### Mandatory Provenance & Epistemic Integrity Rules on Responses
Every returned candidate **MUST** explicitly carry:
- `match_relation: "PROBABLE_CROSS_NODE_CANDIDATE"` — **NEVER** labeled `"CONFIRMED_SAME_VEHICLE"` or `"CONTINUOUS_TRACK"`.
- `plate_confidence`, `plate_format_valid`, `raw_ocr_text`, and `review_status` (`UNREVIEWED` | `CONFIRMED` | `CORRECTED`).
- `supported_attributes`: only attributes produced by an actually installed, validated model (unsupported fields explicitly `null` with `attribute_status: "UNSUPPORTED"`).
- `ownership_disclaimer`: plate observation is **never** proof of owner or driver identity.
- `evidence_available: true/false` + opaque `evidence_request_id` (raw crop/clip bytes are **omitted** from Phase-1 metadata responses).

---

## 5. Governance Boundary for Cross-Node Person / Object Search

- **Ordinary Object Search (e.g., abandoned luggage, bicycle, truck):** Permitted across authorized nodes when bound to an F10 Case and supported YOLO classes.
- **Person-Description Search:**
  - Current `yolo26n.pt` detects only `"person"` — it does **NOT** detect clothing color, gender, age, or identity. Any UI or API claiming clothing-color search without a separately installed, validated attribute model is prohibited.
  - **No Silent Biometrics / Facial Recognition:** VIMAS must **not** integrate facial recognition or biometric re-identification without explicit statutory authority, a formal PDPC DPIA, independent bias evaluation, and human-oversight controls.
  - **Access Restriction:** City-wide person-description search is classified as a **High-Impact Restricted Capability** — inaccessible to ordinary operators or public users; requires dual-authorization (investigator + supervisor/warrant reference), short retention, and 100% immutable audit logging on every queried node.
