# 13 — Acceptance & Validation Matrix (Planning-to-Closure Traceability)

> [!IMPORTANT]
> **DEFERRED EXECUTION GATE — DO NOT IMPLEMENT YET:**
> No item below is verified or complete today. Every future task must pass through the full **9-stage evidence chain** before its status may transition to `RESOLVED_VERIFIED`.

| Metadata | Value |
|---|---|
| **Document ID** | `13_ACCEPTANCE_AND_VALIDATION_MATRIX.md` |
| **Authoring Date** | `2026-12-30` |
| **Anti-Inflation Rule** | Code written != task complete; simulated RTSP != physical camera verified; 1 HTTP ping != federation verified; 50 UI rows != 50-camera capacity verified; displayed ETA != accurate prediction; responsive web page != mobile-ready backend. |

---

## 1. Mandatory 9-Stage Evidence Traceability Pipeline

```mermaid
flowchart LR
    A["1. Requirement /\nAudit Finding"] --> B["2. Architecture\nDecision (ADR)"] --> C["3. Ranked\nTask ID"] --> D["4. Scoped\nCode Change"] --> E["5. Automated\nUnit & API Tests"] --> F["6. Integration /\nPG 18.3 Tests"] --> G["7. Security &\nPerformance Gate"] --> H["8. Archived\nVerification Evidence"] --> I["9. RESOLVED_VERIFIED\nClosure"]
```

---

## 2. Domain Acceptance & Validation Gates

| Domain | Gate ID | Verification Environment | Quantitative Pass / Fail Acceptance Criteria | Required Non-Repudiable Evidence | Current Status (`2026-12-30`) |
|---|---|---|---|---|---|
| **1. Audit Baseline Closure** | `GATE-AUD-01` | Local + Live PostgreSQL 18.3 + Clean Linux/macOS VMs | All `70/70` audit findings `[SOLVED]`; `alembic check == 0`; `0` unhashed `evidence_assets`; `100%` backend & frontend test pass; clean SBOM & licence sign-off (`DST-005`). | Master Plan closure log, pytest/Vitest transcripts, PG SQL checks, clean VM install logs. | **OPEN** (`34/70` fully solved; `36` remaining) |
| **2. Universal Search Functional & Security** | `GATE-SRCH-01` | PostgreSQL 18.3 (≥100k seeded rows) + Vitest + Playwright | `0` cross-site, cross-user private-job, private-note, or unmasked-plate leaks across `/suggest`, `/results`, counts, and fuzzy hints; `/suggest` p95 `<= 150 ms`; all 10 UX states & WCAG 2.2 AA focus/keyboard checks pass; out-of-order responses aborted cleanly. | Multi-role PG pytest suite, `EXPLAIN (ANALYZE, BUFFERS)` report, axe-core report, Playwright E2E log. | **DEFERRED** (`NOT_STARTED`) |
| **3. Media Decoupling & Admission Control** | `GATE-CAP-01` | Dedicated Linux Test Server + Synthetic RTSP (`MediaMTX`) | 10 viewers watching the same camera trigger exactly `1` upstream RTSP connection; submitting jobs past `max_queue_depth` returns deterministic `429` with `Retry-After` & accurate `/api/system/capacity` telemetry; batch saturation cannot degrade live alert latency past threshold. | MediaMTX connection count logs, API load test report, capacity JSON snapshots. | **DEFERRED** (`NOT_STARTED`) |
| **4. 50-Camera + 20-Job Regional Capacity** | `GATE-CAP-02` | **Dedicated GPU Server (NOT dev laptop)** | Sustained **24-hour soak** of `50` concurrent RTSP streams (declared Profile A or B) + `20` simultaneous batch analysis jobs: `<1%` unintended dropped inference ticks, flat RSS/VRAM curve after 2 h warmup, live alert p95 `<= 2.0 s`, Universal Search p95 `<= 500 ms` @ `>=5M` DB rows, `SIGKILL` worker recovery `<= 15 s` with `0` corrupted SHA-256 files. | Machine spec sheet, 24 h Prometheus/sysstat time-series, GPU nvidia-smi log, PG slow-query log, SHA-256 integrity audit post-soak. | **DEFERRED / UNVERIFIED** |
| **5. Zero-Trust Federation (Mwenge ↔ Makumbusho)** | `GATE-FED-01` | **Multi-Machine Lab (≥2 isolated nodes + `tc netem` WAN simulator)** | Mutual TLS (SPIFFE/step-ca) enforced; unsigned/replayed/revoked node requests rejected `100%`; bounded Mwenge -> Makumbusho search returns metadata only (`0` raw video bytes transferred in Phase 1); Phase 2 evidence pull verifies approval + SHA-256 digest; `30 min` simulated WAN cut leaves both nodes `100%` operational locally and reconciles cleanly on reconnect; both nodes hold matching hash-chained audit entries. | Dual-node integration test log, `tc netem` partition drill report, packet/byte audit proving zero raw video in Phase 1, hash-chain verification output on both DBs. | **DEFERRED / UNVERIFIED** |
| **6. Traffic Telemetry Privacy & ETA Calibration** | `GATE-TRF-01` | Multi-Node Lab + Real GPS Ground-Truth Corridor Drives | Automated schema & payload scanner confirms `0` raw video frames, `0` faces, and `0` plaintext license plates in Traffic DB and Public Traffic API; every ETA response includes range, confidence badge, and freshness timestamp; stale (`>120 s`) cameras downgrade confidence automatically; ETA Mean Absolute Percentage Error (MAPE) measured honestly against ≥100 real corridor test drives (peak + off-peak). | Privacy payload audit, Valhalla load test, ground-truth GPS drive MAPE calibration report. | **DEFERRED / UNVERIFIED** |
| **7. Security, Privacy & Governance Gate** | `GATE-GOV-01` | Independent Security Firm + Tanzanian Legal Counsel | Independent penetration test reports `0` open Critical/High findings; PDPC RCMIS registration & DPIA approved; e-GA Cap. 273 clearance obtained (for public-sector scope only); `0` BRT unauthorized access/fining code present anywhere in repo. | Signed pentest report, PDPC/DPIA sign-off, e-GA approval letter (if public sector). | **DEFERRED / REQUIRES EXTERNAL APPROVAL** |
| **8. Home Mobile Readiness & CGNAT Streaming** | `GATE-MOB-01` | Home LAN behind simulated CGNAT + 4G Cellular Smartphones | `0` open inbound home router ports; `0` RTSP URLs/credentials in mobile network capture or device storage; WebRTC/WHEP via TURN starts stream in `<= 3.0 s` p95 on 4G; remote session kill revokes mobile playback within `<= 5 s`; strict tenant isolation prevents viewing any other home or city camera. | Packet capture / proxy inspection log, OWASP MASVS security checklist, CGNAT cellular test report. | **DEFERRED** (`NOT_STARTED`) |
| **9. Physical Hardware & Field Acceptance (LAST)** | `GATE-HW-01` | **Real Physical IP Cameras (≥3 vendors), ONVIF/PTZ, NVR/DVR, Real Field Site** | Continuous **≥72-hour field soak** across day, night, headlight glare, and rain conditions; verified ONVIF Profile S/T/M capability negotiation; verified NTP/camera timestamp drift `< 500 ms`; measured real-world Tanzanian ANPR & Fire/Smoke precision/recall on labelled field ground truth; verified thermal stability in Dar es Salaam ambient conditions and clean UPS/power-loss recovery. | Signed Field Acceptance Report, camera firmware matrix, labelled ground-truth evaluation report, UPS pull-plug recovery log. | **DEFERRED — RESERVED FOR STAGE 10 (LAST)** |
