# 08 — Future Home-Owner Mobile Application Architecture (Explicitly Deferred)

> [!IMPORTANT]
> **DEFERRED EXECUTION GATE — DO NOT IMPLEMENT YET:**
> Per the strategic mandate, the Home-Owner Mobile Application is **NOT scheduled for implementation now**. This document defines only the **API-first architectural guardrails** needed so that ongoing desktop and backend work does not accidentally block a clean, secure future iOS/Android client. **Zero mobile app code, relay infrastructure, or push gateways may be built until ALL `36/70` audit findings are closed and near-term product stages complete.**

| Metadata | Value |
|---|---|
| **Document ID** | `08_FUTURE_HOME_MOBILE_APPLICATION.md` |
| **Authoring Date** | `2026-12-30` |
| **Product Boundary** | **Home / Small-Office Private Installation ONLY** — strictly isolated from Public-Safety Regional Federation (`03`/`04`) and Public Traffic Apps (`07`) |
| **Status Classification** | `FUTURE / DEFERRED` |

---

## 1. Strict Product & Trust Boundary Separation

The future Home-Owner Mobile Application serves **individual homeowners and small-business owners** monitoring their own private VIMAS installation remotely. It must enforce three non-negotiable boundaries:

1. **Zero Link to Public-Safety Federation:** A home VIMAS installation is a standalone private tenant. It **never** joins a regional public-safety federation mesh, never exposes home cameras to city operators, and never receives public-safety queries.
2. **Zero RTSP Credential Exposure to Mobile Devices:** Camera IP addresses, RTSP URLs, ONVIF credentials, and local LAN topology remain strictly inside the encrypted home VIMAS backend (`SEC-008` Fernet encryption). The mobile app receives only short-lived, scope-bound, revocable playback sessions.
3. **Zero Unsafe Home Router Port Forwarding:** Homeowners must **never** be instructed to open ports `8000`, `554`, or `5432` to the public Internet (which exposes residential networks to scanning, brute-force, and CGNAT failures common on Tanzanian mobile/fiber ISPs).

---

## 2. Target Home-Owner User Stories (Deferred Scope)

When built in Stage 9, an authenticated home owner will be able to:
- Pair their mobile device securely to their own home VIMAS node (QR/short-lived pairing token + MFA + hardware-backed keychain token storage).
- View live feeds from **only** their authorised home cameras (adaptive low-bitrate sub-stream suitable for 3G/4G Tanzanian cellular networks).
- Browse recent alerts/events (e.g., perimeter motion, fire/smoke warning, vehicle arrival at gate) and verify SHA-256 evidence snapshots/clips.
- Receive privacy-safe push notifications (generic summary or encrypted notification payload; never exposing sensitive images over third-party push servers without user opt-in).
- Inspect camera health (`ONLINE / DEGRADED / OFFLINE` from F09) and toggle permitted home settings (e.g., arm/disarm notification schedules, mute zone alerts) — **without** granting remote shell/filesystem/database privileges.
- Revoke a lost/stolen phone's session immediately from the home desktop app or another authorised device.

---

## 3. Proposed Future Home-Mobile & NAT-Traversal Architecture

```mermaid
flowchart LR
    subgraph HOME_LAN ["Home Private LAN — Behind NAT / CGNAT [EXISTING BASE + FUTURE RELAY]"]
        CAM["Home IP Cameras\n(Private VLAN / RTSP Local Only)"]
        BOX["Home VIMAS Desktop / Mini-Server\n(FastAPI + PG + Local AI + Local Evidence)"]
        MM["MediaMTX Local Media Engine [PROPOSED]\n(Pulls RTSP Locally; Never Exposes RTSP Externally)"]
        TUN["Outbound Encrypted Tunnel Agent [FUTURE]\n(Outbound HTTPS/WSS + WireGuard / TURN Client\nZERO Inbound Router Ports Opened)"]
    end

    subgraph RELAY_CLOUD ["Minimal Zero-Knowledge Relay Tier [FUTURE]"]
        AUTH["Device Pairing & Relay Broker\n(mTLS Home-Box Tunnel + JWT/DPoP Validation)"]
        TURN["STUN / TURN WebRTC Relay\n(DTLS-SRTP End-to-End Encrypted Media)"]
        PUSH["Push Notification Dispatcher\n(APNs / FCM — Metadata-Only Wakeup)"]
    end

    subgraph MOBILE ["Home-Owner Mobile App — iOS & Android [FUTURE / DEFERRED]"]
        APP["Mobile Client\n(Biometric/Keychain Token + WebRTC/WHEP Player +\nOffline Cached Event History)"]
    end

    CAM -->|"Local LAN RTSP"| MM
    MM -->|"Local Loopback"| BOX
    BOX <-->|"Outbound Persistent TLS/WG Tunnel"| TUN
    MM <-->|"DTLS-SRTP / WHEP"| TUN
    TUN <-->|"Outbound Only (Works Behind CGNAT)"| AUTH
    TUN <-->|"Encrypted ICE/TURN Media"| TURN
    AUTH -->|"Signed Wakeup Trigger"| PUSH
    PUSH -->|"Push Alert (No Raw Image)"| APP
    APP <-->|"HTTPS API (Bearer/Refresh + Device Binding)"| AUTH
    APP <-->|"DTLS-SRTP WebRTC Live View"| TURN
```

---

## 4. Remote-Streaming & NAT-Traversal Options Compared

| Option | Works Behind ISP CGNAT? | Requires Router Port Forwarding? | End-to-End Media Encryption | Bandwidth Efficiency (Mobile 4G) | Operational Cost | VIMAS Recommendation |
|---|---|---|---|---|---|---|
| **Option A — MediaMTX + WebRTC (WHEP) + STUN/TURN Relay** | **YES** (ICE falls back seamlessly to TURN over TLS/443) | **NO** | **YES** (mandatory DTLS-SRTP in WebRTC) | **High** (adaptive H.264 sub-stream, sub-second latency) | Medium (relay egress bandwidth only when P2P STUN fails) | **RECOMMENDED PRIMARY STREAMING PATH** |
| **Option B — Outbound WireGuard Mesh (e.g., Headscale / Self-Hosted DERP)** | **YES** (outbound UDP/443 relay fallback) | **NO** | **YES** (Noise/ChaCha20-Poly1305 end-to-end) | High (direct encrypted tunnel to home box) | Low-Medium | **RECOMMENDED FOR API + CONTROL TUNNEL** (or paired with Option A) |
| **Option C — Cloud Video Upload (24/7 Continuous Cloud Storage)** | YES | NO | Depends on cloud vendor | **Very Poor** (saturates Tanzanian residential upload links) | **Very High** (ongoing cloud storage & egress) | **REJECTED** — violates VIMAS local-first & privacy principles |
| **Option D — Port Forwarding + Dynamic DNS + Exposed FastAPI/RTSP** | **NO** (fails completely on mobile/CGNAT ISPs) | **YES (UNSAFE)** | Weak/misconfigured | Poor | Zero | **STRICTLY PROHIBITED** |

---

## 5. API-First & Desktop Dependencies Preserved Today (Stage 9 Readiness)

To ensure current desktop remediation (`DST-*`, `SEC-*`, `UX-*`) does not create costly rewrites before Stage 9, the existing VIMAS backend must preserve these architectural invariants:

| Invariant | Current VIMAS Status (`5eca0ea`) | Future Requirement Before Mobile Build |
|---|---|---|
| **Strict API-First Backend** | **GOOD:** All workflows live behind REST `/api/*` JSON endpoints (no server-side HTML templating). | Keep all business logic in `backend/app/services/`, never inside desktop-shell IPC code (`DST-*`). |
| **Token & Session Lifecycle** | **GOOD:** `UserSession` tracking, explicit logout/revocation, account deactivation kills sessions (`SEC-010`/`011`), `MediaTicket` short-lived signed tickets (`SEC-004`). | Add rotating refresh tokens, per-device registration table (`user_devices`), device revocation UI, and TOTP/WebAuthn MFA for remote mobile sessions. |
| **Pagination & Delta Sync** | Partial (list endpoints support limits/offsets). | Add cursor-based pagination (`updated_after` / `cursor_id`) and compact thumbnail variants so mobile clients over slow networks do not download multi-megabyte payloads. |
| **Site & Private-Job Isolation** | **STRONG** (`tenancy.py` + `authorization.py`, `SEC-002`/`003`/`005`). | Enforce strict `device_scope` claims on mobile tokens so a mobile token is bound to a single authorised home site ID. |
| **Desktop / Headless Packaging (`DST-001`–`008`)** | **OPEN** (no installable desktop bundle yet). | Ensure the home desktop installer runs the VIMAS backend cleanly as a local background service (Linux `systemd --user` / macOS LaunchAgent) so remote mobile access stays available even when the desktop UI window is closed. |
| **Bandwidth-Aware Evidence Assets** | Full-resolution snapshots/clips stored locally. | Generate small web-safe thumbnails (`<= 64 KB` WebP/JPEG) alongside SHA-256 original evidence so mobile alerts preview instantaneously without modifying original evidence hashes. |

---

## 6. Deferred Implementation Scope & Non-Goals (For Now)

The following items are **explicitly deferred to Stage 9** and must NOT be started before audit remediation, desktop packaging, and MediaMTX integration are complete:
- iOS (Swift/Flutter/React Native) and Android app development, Apple App Store / Google Play Store developer accounts, signing, and review compliance.
- Hosted relay/TURN infrastructure procurement, per-user relay bandwidth budgeting, and abuse rate-limiting.
- Push notification gateway integration (Apple APNs / Firebase FCM) and end-to-end notification payload encryption.
- Mobile offline caching, biometric unlock, and background reconnection state machines.
- Consumer subscription billing and customer support tooling.
