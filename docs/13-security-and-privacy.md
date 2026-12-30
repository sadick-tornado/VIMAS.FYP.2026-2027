# Security and Privacy

VIMAS is engineered as a local-first, privacy-preserving monitoring workstation binding to `127.0.0.1` by default. Exposing the backend or SPA beyond localhost requires deliberate network hardening, TLS termination, strict CORS configuration, firewall rules, and deployment review. Do not expose the Vite development server or an unaudited API to the public internet.

---

## 1. Isolated Authentication & Session Controls

- **Isolated Full-Screen Auth Portal:** Unauthenticated visitors land exclusively on the isolated Sign In / Create Account screen (`Auth.tsx`) with zero workspace navigation chrome, sidebar, or data access until valid authentication succeeds.
- **Password & Token Security:** Passwords are hashed with `scrypt` (Create Account enforces `10+` characters with uppercase/lowercase, digit, and symbol guidance). Authenticated sessions use HMAC-signed bearer tokens derived from `APP_SECRET` with configurable lifetimes.
- **Account Bootstrap & RBAC:** The first registered account becomes the initial `admin`. Thereafter only administrators can create or manage accounts. Role permissions (`admin`, `operator`, `viewer`) are enforced strictly in FastAPI dependencies across all 19 route modules—UI hiding is never the security boundary.
- **Self-Lockout Guards:** Deactivated users lose access immediately. Administrators cannot disable, demote, or delete their own account or the last active administrator. Permanent user deletion removes that user's private video-analysis history and uploaded files while preserving shared camera/security event records.

---

## 2. Credential Protection & Secret Redaction (F03 / F09)

- **Encrypted Storage:** Camera and NVR/DVR passwords (`device_credentials` and legacy `cameras`) are encrypted at rest with a Fernet key derived from `APP_SECRET`. Keep `.env` out of version control and protect `APP_SECRET`—rotating it invalidates active tokens and makes existing credential ciphertext unreadable until re-entered.
- **URL Stripping & Strict Redaction:** Inline RTSP credentials (`rtsp://user:pass@host/...`) are stripped before persisting URLs. API responses, error messages, F09 camera-health observations/incidents, F10 case views, and logs **never return plaintext passwords, tokens, or credentialed URLs**.
- **Authorized Inventory Boundary (F09):** Camera health monitoring checks only configured, authorized inventory devices; it never scans arbitrary network ranges or unauthorized subnets.

---

## 3. Query Safety, Provenance Integrity & Scoped Isolation (F02 / F06 / F10)

- **Zero Arbitrary SQL in Event Search (F06):** Natural-language search (both English and Kiswahili) translates user text into a validated Pydantic `SearchFilterSpec` using deterministic grammar rules and parameterized SQLAlchemy queries. Unsafe SQL-like patterns and unsupported sensitive/biometric attributes (e.g., age, race, clothing color, facial identity) are explicitly refused rather than guessed or executed.
- **Private Video-Analysis Isolation:** Non-admin operators cannot access another user's private uploaded video-analysis jobs, events, tracks, or evidence assets across F02, F06, F07, F08, and F10.
- **Immutable Provenance & Case Accountability:** Append-only `review_records` preserve original `MODEL_PROPOSED` records untouched. F10 `IncidentCase` operations enforce RBAC, site/camera scope, optimistic concurrency (`version`), and audit logging without ever mutating source F02 facts.

---

## 4. Audit Logging, System Logs & Privacy Responsibilities

- **Dedicated Security Logs (`SecurityLogs.tsx`, `/api/security/logs`):** Separate from surveillance `events`, admin-only `audit_logs` record sign-ins, write mutations, case transitions, and screen navigation, while `system_logs` record backend 5xx and unhandled errors. Both support 90-day retention pruning (`DELETE /api/security/logs/expired`).
- **Media Storage & Operator Governance:** Uploaded videos, snapshots, and recordings are extension/size validated and path-contained within `data/` (and read-only containment for `PHASE5F_DATASET_DIR`). Local media files are not encrypted at rest by the application; rely on OS full-disk encryption, host filesystem permissions, lawful signage/consent notices, and encrypted backups. Seeded demo records carry explicit `DEMO DATA` markers.
