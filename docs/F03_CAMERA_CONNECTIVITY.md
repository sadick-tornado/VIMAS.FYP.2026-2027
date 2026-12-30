# F03 — Camera Connectivity (RTSP, ONVIF, NVR/DVR, Recording Retrieval & Manual PTZ)

## 1. Architecture Map & Reused Foundations

Feature **F03** upgrades VIMAS from F01's metadata-only camera inventory into a real, capability-aware device connectivity layer **without duplicating** F01 or F02 infrastructure:

| Layer | Reused VIMAS Component | F03 Extension |
|---|---|---|
| Logical Camera Registry | `Site`, `SiteArea`, `SiteZone`, `CameraInventory` (F01) | `CameraConnection` (1:1 with `CameraInventory`), syncing observed `connection_state` and `capability_certainty` without putting secrets on `CameraInventory`. |
| Credential Vault | New `DeviceCredential` (`device_credentials`) | Separate AES-256-GCM encrypted store derived via HKDF-SHA256 from `DEVICE_CREDENTIAL_KEY` (or non-default `APP_SECRET`); strictly rejects default placeholder secrets. |
| Runtime Live Monitoring | Existing `Camera` (`cameras`) & `MonitoringService` | Optional `sync_runtime_camera=True` binds sanitized RTSP config and F01 FKs to an existing runtime `Camera` so Live Monitoring reuses its event-driven F02 persistence policy. |
| Browser Live Preview | Existing authenticated MJPEG pattern (`StreamingResponse`) | On-demand, reference-counted `StreamSessionManager` (one shared RTSP connection per camera/profile, capped at `max_active_preview_streams=4`, auto-stopped after idle grace). |
| Standards Protocol Layer | Zero bloat dependencies; uses Python stdlib + installed `ffmpeg`/`ffprobe`/`cryptography` | `onvif.py` (WS-Discovery + XXE-safe SOAP 1.2 + WS-Security digest + TLS pinning) and `rtsp.py` (FFprobe stream metadata + bounded FFmpeg MJPEG pipe). |
| NVR / DVR & Recordings | F02 `MediaSource` (`NVR_RECORDING`), `EvidenceAsset` (`ORIGINAL_VIDEO`), `timestamps.py` | `RecorderDevice`, `RecorderChannel`, vendor adapter boundary (`OnvifProfileGRecorderAdapter`, `RtspChannelOnlyRecorderAdapter`), and separate `RecordingRetrievalTask` (never overloading `VideoAnalysisJob`). |
| Manual PTZ & Audit | Existing `AuditLog` & RBAC (`permissions.py`) | Least-privilege `cameras.ptz.control` permission (admin & operator; viewer read-only), strict capability-snapshot gating, velocity/duration bounds, throttling, permanent unthrottled Stop. |

---

## 2. Database Schema & Reversible Migration

- **Migration**: `backend/migrations/versions/0008_f03_camera_connectivity.py`
- **Revision**: `c94f1a8e5d21` (`down_revision = "b72e4d918c3a"`, F02 head)
- **Tables Created**:
  1. `device_credentials` — Separate AES-256-GCM vault (`scheme`, `key_fingerprint`, `nonce_b64`, `ciphertext_b64`, `has_username`, `has_password`, `rotated_at`).
  2. `camera_connections` — 1:1 with `camera_inventory` (`protocol_mode`, `host`, `rtsp_port`, `rtsp_scheme`, `rtsp_path`, `substream_path`, `rtsp_transport`, `onvif_port`, `onvif_use_tls`, `tls_verify`, `trusted_cert_sha256`, `selected_main_profile`, `selected_sub_profile`, `selected_monitoring_profile`, `connection_state`, monotonic `state_updated_at`, sanitized error/latency fields, `stream_metadata_json`).
  3. `recorder_devices` — NVR/DVR per `site_id` (`uq_recorder_devices_site_code`), protocol mode, adapter ID, credential FK, health state.
  4. `recorder_channels` — Composite unique `(recorder_id, channel_id)` mapped to at most one same-site `camera_inventory_id`.
  5. `device_capability_snapshots` — Timestamped capability evidence (`certainty_level`, `advertised_profiles_json`, `conformance_verified_profiles_json`, `services_json`, `media_profiles_json`, `ptz_capabilities_json`, `recording_capabilities_json`, `event_metadata_capabilities_json`, `feature_matrix_json`).
  6. `discovered_devices` — Explicit user-triggered WS-Discovery observations (`uq_discovered_devices_urn_endpoint`); never auto-activates cameras.
  7. `recording_retrieval_tasks` — Persisted bounded NVR clip download tasks linked to F02 `media_sources` and `evidence_assets`.

---

## 3. Connection State Machine & Capability Honesty

### Validated States
`NOT_CONFIGURED` · `DISCOVERED` · `CONFIGURED` · `CONNECTING` · `ONLINE` · `DEGRADED` · `OFFLINE` · `AUTH_FAILED` · `UNSUPPORTED` · `ERROR` · `DISABLED`

- Monotonic `state_updated_at` guard rejects stale health-check updates older than the current state timestamp.
- Structured sanitized error codes: `DEVICE_UNREACHABLE`, `AUTHENTICATION_FAILED`, `ONVIF_UNSUPPORTED`, `RTSP_UNSUPPORTED`, `PROFILE_NOT_FOUND`, `STREAM_TIMEOUT`, `CODEC_UNSUPPORTED`, `RECORDING_RETRIEVAL_UNSUPPORTED`, `PTZ_UNSUPPORTED`, `INSUFFICIENT_STORAGE`, `INVALID_ENDPOINT`, `TLS_VERIFICATION_FAILED`, `CREDENTIAL_ENCRYPTION_UNCONFIGURED`, `MALFORMED_DEVICE_RESPONSE`, `RATE_LIMITED`, `STREAM_LIMIT_REACHED`, `DECODER_ERROR`, `CANCELLED`.

### ONVIF Conformance Honesty
VIMAS explicitly distinguishes:
- `operator_declared` — Entered manually in F01 inventory.
- `protocol_detected` — Device responded to WS-Discovery multicast.
- `service_responded` — Device responded to ONVIF SOAP `GetDeviceInformation` / `GetCapabilities`.
- `profile_reported_by_device` — Self-reported ONVIF Profile T / G / M / S scope or Media2/Recording/Analytics namespace.
- `tested_by_vimas` — VIMAS independently probed and verified media delivery (e.g., FFprobe RTSP verification).
- `profile_verified_against_authoritative_conformance_listing` — Always empty (`[]`) unless independently checked against the official ONVIF Conformant Products database.

---

## 4. Security Architecture

1. **Authenticated Credential Vault**:
   - Configure `DEVICE_CREDENTIAL_KEY` (at least 24 random characters) in host `.env` outside source control (or ensure a strong non-default `APP_SECRET`).
   - If only the default placeholder `change-me-before-deployment` is present, credential storage fails safely with HTTP `503` and `CREDENTIAL_ENCRYPTION_UNCONFIGURED`.
   - Credentials are injected into RTSP URIs and WS-Security `PasswordDigest` headers strictly at execution time; `redact_secrets()` scrubs plaintext and URL-encoded secrets from all errors, logs, and audit entries.
2. **SSRF, XXE & TLS Pinning**:
   - Blocks link-local/cloud metadata (`169.254.0.0/16`, `fe80::/10`), multicast/unspecified/reserved IPs, and loopback (`127.0.0.1` / `::1`) unless `ALLOW_LOOPBACK_TEST_SOURCES=true` for clearly tagged `TEST SOURCE` runs.
   - Blocks ONVIF service XAddrs or RTSP stream URIs that point to a different host than the configured device.
   - Rejects XML `<!DOCTYPE` and `<!ENTITY` declarations (XXE prevention).
   - Disabling TLS CA verification is rejected unless an explicit 64-character SHA-256 peer certificate fingerprint (`trusted_cert_sha256`) is pinned.
   - ONVIF discovery is user-triggered, rate-limited, and strictly limited to standard WS-Discovery multicast (`239.255.255.250:3702`), a specific private IPv4 interface, or a bounded private `/24`–`/30` subnet.

---

## 5. CPU & Resource Bounds (Intel Core i5-6300U)

- **On-demand streams only**: Registered cameras never open RTSP streams automatically on startup.
- **Shared sessions**: One RTSP/FFmpeg session per `(camera_inventory_id, profile)` serves multiple browser viewers via reference counting.
- **Hard caps**: Default `max_active_preview_streams=4`, `stream_preview_max_fps=8.0`, `stream_idle_timeout_seconds=30`, `-threads 1` per FFmpeg preview decoder, and zero continuous frame writes to PostgreSQL.

---

## 6. Manual Verification & Real-Hardware Checklist

### A. No Physical Camera Available
1. Open **Sites & cameras** → **Camera inventory**. Verify registered cameras display `Not configured` with capability certainty `Unknown` or `Declared by operator — not verified` (no fake `Online` status or sample video).
2. Open a camera's detail modal → **Device Connectivity, RTSP/ONVIF, Preview & PTZ** → **Manual PTZ** tab. Verify PTZ shows *"PTZ not supported or not verified"* with zero fake directional buttons.
3. Open **ONVIF discovery** and **NVR / DVR recorders** tabs to confirm honest empty states and explicit user-triggered controls.

### B. Physical Authorized IP Camera Available *(Currently `NOT_HARDWARE_VERIFIED`)*
1. Register or select an F01 `CameraInventory` record under its Site / Area / Zone.
2. Open camera details → **Connection & Secrets** → enter device host, ONVIF port, and masked credentials → **Save configuration**.
3. Click **Inspect ONVIF** → verify manufacturer, model, firmware, masked serial, media profiles, and advertised profiles in **Capabilities & Profiles**.
4. Assign main and substream ONVIF profiles (**Main** / **Sub**) to save sanitized RTSP paths, then click **Test Main RTSP** and **Test Substream RTSP**.
5. Open **Live Preview & Health** → **Open Preview** → verify MJPEG frames render in the browser without exposing raw RTSP credentials, then click **Stop Preview**.
6. If ONVIF inspection verified PTZ nodes, open **Manual PTZ** → issue one short bounded pan/tilt command → click **STOP** → confirm metadata-only entries in **Security Logs**.
7. Record manufacturer, model, firmware, and observed profiles (never credentials).

### C. Physical NVR / DVR Available *(Currently `NOT_HARDWARE_VERIFIED`)*
1. Open **Sites & cameras** → **NVR / DVR recorders** → register the recorder with Site, code, host, protocol mode (`ONVIF_PROFILE_G` or `RTSP_CHANNELS_ONLY`), and encrypted credentials.
2. Click **Test Connection** and **Discover Channels**.
3. Map one channel to a same-site F01 `CameraInventory` record.
4. Select a short bounded date/time window (with explicit IANA timezone) → **Retrieve Segment**.
5. Confirm SHA-256 checksum, `vimas://storage/recordings/...` logical URI, and canonical F02 `MediaSource` (`NVR_RECORDING`) / `EvidenceAsset` (`ORIGINAL_VIDEO`) registration; optionally submit the clip for Video Analysis as a separate action.
