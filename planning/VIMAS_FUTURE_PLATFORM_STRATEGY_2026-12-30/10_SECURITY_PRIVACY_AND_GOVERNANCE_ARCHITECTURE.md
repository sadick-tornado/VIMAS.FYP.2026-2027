# 10 — Security, Privacy, Legal & Public-Sector Governance Architecture

> [!IMPORTANT]
> **DEFERRED EXECUTION GATE — DO NOT IMPLEMENT YET:**
> This document defines the security, privacy, and statutory governance architecture required for future distributed, public-road, and institutional VIMAS deployments. **No federation or public-sector deployment may proceed until ALL `36/70` open audit findings are closed, independent security testing is completed, and formal legal/regulatory counsel signs off on jurisdiction-specific compliance.**
> **NO UNSUPPORTED SECURITY CLAIMS:** VIMAS is **NOT** "national security ready", **NOT** ISO/IEC 27001 certified, **NOT** e-GA cleared, and **NOT** PDPC registered as of `2026-12-30`.

| Metadata | Value |
|---|---|
| **Document ID** | `10_SECURITY_PRIVACY_AND_GOVERNANCE_ARCHITECTURE.md` |
| **Authoring Date** | `2026-12-30` |
| **Baseline Security Posture (`5eca0ea`)** | Phase 0 & Phase 1 Security (`SEC-001`–`016`, `PRV-001/004/005/006`) `[SOLVED]`; `DB-001`/`003`/`005` & `PRV-002`/`003` still OPEN |
| **Primary Legal & Standards Basis** | Tanzania PDPA 2022 (Cap. 44) & 2023 Regs, e-Government Act (Cap. 273 R.E. 2023), Road Traffic Act (Cap. 168 R.E. 2023), Electronic Transactions Act (Cap. 442 §18(2)), NIST SP 800-207 (Zero Trust), NIST SP 800-82r3 (OT Security), OWASP ASVS / API Security Top 10 |

---

## 1. Zero-Trust Cross-Node Event & Evidence Authorization Flow

In a federated multi-node deployment (e.g., Mwenge Regional Node querying Makumbusho Regional Node), **network reachability NEVER implies trust**, and **every receiving node retains sovereign final authorization authority over its local records and evidence**.

```mermaid
sequenceDiagram
    autonumber
    participant INV as "Authorised Investigator\n(Mwenge Node — Authenticated + MFA)"
    participant MW as "Mwenge VIMAS Node\n(Requesting Node)"
    participant CA as "SPIFFE / SPIRE Trust Plane\n(Short-Lived X.509 SVIDs)"
    participant MK as "Makumbusho VIMAS Node\n(Receiving Sovereign Node)"
    participant AUD as "Immutable Hash-Chained Audit Logs\n(Local on BOTH Nodes)"

    Note over MW,MK: "Phase 1 — Bounded Metadata-Only Federated Search [PROPOSED]"
    MW->>CA: "Renew short-lived mTLS X.509 SVID (<=1h TTL)"
    MK->>CA: "Renew short-lived mTLS X.509 SVID (<=1h TTL)"
    INV->>MW: "Submit Case-Linked Query (Case ID + Reason + Time Window <=24h)"
    MW->>MW: "Verify Local Role, Active Case & Rate Limit"
    MW->>AUD: "Log Outbound Query (Actor, Case ID, Scope, Nonce, Timestamp)"
    MW->>MK: "mTLS + Signed Request Token (Actor Claims, Case Ref, Purpose, JTI Nonce, TTL=60s)"
    MK->>MK: "1. Verify mTLS SVID & Replay Nonce\n2. Verify Bilateral Trust Policy for Mwenge\n3. Enforce Local Legal/Privacy Scope (No Raw Video)"
    MK->>AUD: "Log Inbound Query + Policy Decision (ALLOW / DENY)"
    MK-->>MW: "Signed Metadata Summary ONLY (Time, Camera Label, Probable Match Confidence, Evidence Ref ID)"
    MW-->>INV: "Render Candidate Matches (Clearly Labelled 'PROBABLE MATCH — UNVERIFIED')"

    Note over MW,MK: "Phase 2 — Explicit Human-Reviewed Evidence Pull [PROPOSED / REQUIRES APPROVAL]"
    INV->>MW: "Request Specific Evidence Asset ID (Justification + Supervisor/Warrant Approval Ref)"
    MW->>MK: "mTLS Signed Evidence-Pull Request (Evidence Ref ID + Approval Proof)"
    MK->>MK: "Re-Verify Evidence ACL, SHA-256 On-Disk Integrity & Approval Policy"
    MK->>AUD: "Log Evidence Disclosure (SHA-256 Digest, Recipient Node, Case ID)"
    MK-->>MW: "Encrypted Evidence Package + SHA-256 Manifest + Provenance Signature"
    MW->>MW: "Verify SHA-256 Digest Matches Manifest -> Store Read-Only Copy Linked to Case"
    MW->>AUD: "Log Evidence Receipt & Hash Verification"
```

---

## 2. Technical Security Controls Across Architecture Layers

| Security Domain | Authoritative Standard Reference | Mandatory VIMAS Engineering Control |
|---|---|---|
| **Inter-Node Identity & Transport** | **NIST SP 800-207** (Zero Trust Architecture, §2–§3) | Mutual TLS (TLS 1.3) using **SPIFFE/SPIRE** (or tightly scoped internal PKI with `<=24h` leaf rotation); zero long-lived static API keys shared across nodes; per-request JTI nonce + clock-skew bound (`<=30 s`) to block replay attacks. |
| **Camera / OT Network Segmentation** | **NIST SP 800-82r3** (Guide to OT Security, §5–§6) | Cameras, PoE switches, and NVRs isolated on a dedicated non-routable VLAN (`Camera OT VLAN`) with zero outbound Internet access; VIMAS MediaMTX ingest interface dual-homed strictly through stateful firewall rules allowing only RTSP/ONVIF ports to registered camera IPs (hardening existing `SEC-006` SSRF guard). |
| **Cryptographic Evidence Integrity** | **Electronic Transactions Act (Cap. 442) §18(2)** & ISO/IEC 27037 concepts | Every captured snapshot, crop, and clip hashed with SHA-256 at write (`DB-001`), verified on read/export (`HTTP 409` tamper alarm on mismatch), linked to immutable `ModelSnapshot` SHA-256 and hash-chained `AuditLog` (`PRV-005`). Cross-node transfers wrap evidence in a signed JSON manifest containing source node ID, UTC timestamp provenance, camera ID, and SHA-256 digest. |
| **Encryption at Rest & Key Separation** | OWASP ASVS V6 / PDPA 2022 §25 | Distinct encryption keys for (a) database/camera credentials (`VIMAS_CREDENTIAL_KEY`), (b) JWT/session signing, (c) node federation mTLS private keys (HSM/TPM2-backed where available on regional servers), and (d) disk/volume encryption (`LUKS2` / FileVault) for raw video and evidence stores (`PRV-003`). |
| **Identity, MFA & Revocation** | OWASP ASVS V2 / V3 | Mandatory phishing-resistant MFA (TOTP/WebAuthn) for any operator with federated search, unmasked ANPR, or remote mobile access; instant cross-node certificate revocation (CRL/OCSP/SPIRE trust-bundle update) when a regional node is compromised. |
| **Audit Tamper-Evidence** | `PRV-005` (`audit_logs` hash chain) | Both requesting and receiving nodes append immutable, hash-chained records for every federated query, denial, and evidence disclosure, plus periodic external WORM/append-only checkpoint anchoring so a compromised node administrator cannot silently rewrite local history. |

---

## 3. Tanzania Legal & Public-Sector Governance Requirements

> [!WARNING]
> **Distinction Between Technical Controls and Legal Counsel:** The table below maps verified Tanzanian primary statutory frameworks (researched `2026-12-30`) to concrete VIMAS technical/operational gaps. Formal legal interpretation, lawful-basis selection, and regulatory filings **must be executed by qualified Tanzanian legal counsel** prior to commercial or public-sector deployment.

| Statutory Framework / Regulator | Verified Legal Obligation (Primary Source) | Concrete VIMAS Governance & Technical Gate |
|---|---|---|
| **Personal Data Protection Act, 2022 (Cap. 44) & 2023 Data Protection Regulations (GN 449/2023)** — **PDPC** (`pdpc.go.tz`) | Regulates collection, storage, sharing, retention, and cross-border transfer of personal data (which encompasses identifiable CCTV footage, vehicle registration plates linked to identifiable persons, and investigator queries). Requires **mandatory Data Controller / Data Processor registration via PDPC RCMIS**, Data Protection Officer (DPO) designation, lawful purpose, data minimisation, security safeguards (§25), retention limits, data subject rights (access, correction, erasure where lawful), and breach notification. | **Before Commercial/Regional Rollout:** (1) Complete `PRV-002` automated retention & purge scheduling and `PRV-003` privacy masking/DSAR export-redaction; (2) Deploying organisation must register on **PDPC RCMIS** and publish public CCTV/ANPR signage & privacy notices; (3) Execute formal **DPIA** prior to any ANPR, multi-node federation, or public-road deployment; (4) Keep all personal CCTV/plate data inside Tanzania unless explicit PDPA cross-border transfer safeguards & PDPC authorisation are met. |
| **e-Government Act (Cap. 273 R.E. 2023)** — **e-Government Authority (e-GA)** (`ega.go.tz`) | Mandates that all public institutions obtain e-GA technical clearance/approval prior to procuring, developing, or deploying public ICT systems; enforces interoperability via **GovESB**, government revenue collection via **GePG**, national cybersecurity standards, and e-GA's **Emerging Technologies / AI Governance Framework**. | **Before ANY Public-Sector / Municipal / ITS Pilot:** Submit architecture, security audit reports, API specs, and AI risk documentation for e-GA review; never connect unofficial payment channels or bypass GovESB/GePG. |
| **Road Traffic Act (Cap. 168 R.E. 2023)** — **Tanzania Police Force / Ministry of Home Affairs / Transport Authorities** | Governs road usage, traffic offences, restricted BRT bus-lane prohibitions, and lawful traffic enforcement. | **Hard Product Boundary:** VIMAS must NEVER grant private access to restricted BRT lanes (`07_TRAFFIC_APPLICATION_AND_BUSINESS_FEASIBILITY.md`), NEVER issue autonomous traffic fines, and NEVER assert legal guilt. |
| **Electronic Transactions Act (Cap. 442) §18(2)** | Establishes admissibility criteria for electronic evidence in Tanzanian courts based on the reliability of generation, storage, communication, maintenance of integrity, and originator identification. | **Technical Prerequisite:** Complete `DB-001` (SHA-256 at write/read), `DB-003` (`ON DELETE RESTRICT` + transactional outbox), `DB-005` (accurate PTS/NTP timestamp provenance), and `PRV-005` (verifiable hash-chained audit logs) before claiming forensic/evidentiary suitability. |

---

## 4. High-Impact Safeguards: Person-Description Search & Responsible AI

Because searching for people across multiple regional camera nodes carries acute privacy, discrimination, and wrongful-identification risks, VIMAS establishes **strict non-negotiable guardrails**:

1. **No Covert Facial Recognition or Biometric Matching:** VIMAS does **not** include facial recognition, gait biometrics, or identity-reidentification models today (`5eca0ea`), and **must not silently introduce biometric identification**. Any hypothetical future biometric feature would require explicit statutory authority, separate high-risk DPIA, PDPC approval, and independent bias/accuracy auditing.
2. **Attribute Search Limitations Stated Honestly:** Current YOLO models detect generic `"person"` bounding boxes only — **not** clothing colour, age, gender, or carried items. Any future structured person-attribute search (e.g., clothing colour / backpack) must be treated as **weak probabilistic triage**, never identification.
3. **Mandatory Case Warrant / Justification Gate:** Cross-node person-related queries must require an active incident case ID, legal justification code, supervisor dual-approval, narrow time/geography bounds (e.g., `<= 2 hours`, `<= 3 adjacent nodes`), and automatic expiration of federated query caches.
4. **Mandatory Human-in-the-Loop Verification:** Every AI output (fire/smoke alert, ANPR plate candidate, vehicle attribute, or cross-node probable match) must remain visually labelled **`UNVERIFIED AI PROPOSAL`** until an authenticated human operator records an audited `ReviewRecord` (`F02`). Automated AI outputs may **never** directly trigger enforcement, punitive actions, or public broadcasts without human sign-off.

---

## 5. Independent Public-Sector Assurance Prerequisites

Before any public-sector or multi-node federation pilot is proposed, VIMAS must obtain:
1. Closure of `70/70` internal audit remediation items and clean CI security/SAST/dependency scans.
2. Independent third-party penetration test (web API, mTLS federation broker, MediaMTX/RTSP boundary, OS hardening).
3. Independently audited AI evaluation benchmarks on labelled Tanzanian video datasets (`AI-001`–`008`).
4. Complete Software Bill of Materials (SBOM in CycloneDX/SPDX) and clean commercial/open-source licensing clearance (`DST-005` — replacing AGPL-3.0 Ultralytics / non-commercial CompCars / GPL FFmpeg dependencies).
5. Qualified Tanzanian legal counsel sign-off on PDPA 2022 DPIA, RCMIS registration dossier, and e-GA submission pack.
