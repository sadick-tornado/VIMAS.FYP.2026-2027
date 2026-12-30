# Camera Registry, Connectivity & Health Configuration

VIMAS separates **logical site & camera organization (F01)** from **network connectivity, protocols, and streams (F03)**, **multi-camera operator layouts (F04)**, and **automated health & reliability monitoring (F09)**, while maintaining full backward compatibility with direct webcam/RTSP/local-file camera management.

---

## 1. Site Hierarchy & Camera Inventory (F01)

Manage physical context under **Sites & Cameras** (`SitesCameras.tsx`, `/api/sites`, `/api/site-areas`, `/api/site-zones`, `/api/camera-inventory`):

1. **Site:** Top-level installation with a `SiteType` (`HOME`, `OFFICE`, `WAREHOUSE`, `HOSPITAL`, `SCHOOL`, `FACTORY`, `MALL`, `PARKING_FACILITY`, `TRAFFIC_ROAD`, `STADIUM`, `FARM`, `OTHER`) and an installation profile (`profile_environment`, `profile_description`, `profile_use_cases`). Selecting a site type previews a matching local editorial photograph from the [Visual Asset Library](visual-assets/VIMAS_VISUAL_ASSET_LIBRARY_HANDOVER.md).
2. **Site Area & Site Zone:** Logical building/floor areas and named physical zones scoped to a site (cross-site mismatches are rejected by backend validation).
3. **Camera Inventory:** Logical camera records tied to Site / Area / Zone with archive and restore guards. Metadata-only records start with connection state `NOT_CONFIGURED` and capability certainty `UNKNOWN` or `DECLARED_BY_OPERATOR`—VIMAS never claims a camera is online merely because an inventory entry exists.

See [F01 Sites & Camera Inventory](F01_SITES_AND_CAMERA_INVENTORY.md).

---

## 2. Network Connectivity, ONVIF, NVR/DVR & PTZ (F03)

Configure real device connectivity per inventory camera via **Camera Connectivity** (`CameraConnectivityPanels.tsx`, `/api/connectivity/...`):

- **RTSP Connections (`PUT /api/connectivity/cameras/{id}`, `POST .../test-rtsp`):** Configure RTSP/HTTP stream URLs and credentials. Connection tests actually open the stream and read a frame via OpenCV rather than trusting URL syntax.
- **Credential Protection:** Inline credentials in pasted RTSP URLs are stripped before database persistence. Passwords are stored exclusively as Fernet ciphertext encrypted with a key derived from `APP_SECRET` (`device_credentials`). API responses, logs, health records, and UI views **always redact secrets**.
- **ONVIF Discovery & Capability Inspection:** Discover ONVIF devices on the authorized local network (`POST /api/connectivity/discovery/onvif`), inspect device profiles/capabilities (`POST .../inspect-onvif`, persisted as `DeviceCapabilitySnapshot`), fetch profile stream URIs, and map discovered devices to F01 `CameraInventory` records.
- **NVR / DVR Recorders & Recording Retrieval:** Register recorder devices (`/api/connectivity/recorders`), discover/map recorder channels, search archived recordings (`POST .../recordings/search`), and run bounded retrieval tasks (`POST .../recordings/retrieve`) that register retrieved clips cleanly with F02 `MediaSource` / `EvidenceAsset`.
- **Capability-Gated Manual PTZ:** Pan/tilt/zoom commands (`POST .../ptz`) execute only when capability inspection confirms PTZ support on that device.
- **Shared Browser Stream Delivery (`StreamSessionManager`):** Live streams are delivered to the SPA via authenticated MJPEG preview (`GET /api/connectivity/cameras/{id}/stream/preview`) with reference-counted session sharing so opening a camera in both the F04 Wall and Priority sidebar never spawns duplicate RTSP decoders.

See [F03 Camera Connectivity](F03_CAMERA_CONNECTIVITY.md).

---

## 2B. Bulk Camera Configuration Import (YAML / JSON / CSV)

For multi-camera deployments, **Sites & Cameras → Bulk Import** (also linked from **Camera Manager → Bulk Import**) allows operators and administrators to upload or paste a YAML, JSON, or CSV configuration script defining up to `200` cameras at once:

- **Pre-Import Dry-Run Validation (`POST /api/connectivity/bulk-import/validate`):** Verifies syntax, required fields, IP/host safety, ports, enum values, credential vault readiness, and both in-script and database duplicates before touching the database.
- **Per-Camera Transactional Loading (`POST /api/connectivity/bulk-import/apply`):** Auto-provisions missing F01 sites/areas/zones when enabled, registers F01 `CameraInventory`, configures F03 `CameraConnection` with AES-256-GCM encrypted credentials, syncs Live Monitoring runtime cameras, and isolates failures per camera via database savepoints.
- **Intelligent Relative Positioning:** Pins explicit `wall_position` entries and orders remaining cameras automatically by `Site → Area → Zone → Operational Purpose`, optionally arranging them immediately on the F04 Camera Wall.
- **In-Place Recovery:** Isolates failed entries back into the editor so operators can correct errors and re-validate without restarting.

See [Bulk Camera Configuration Import Guide](BULK_CAMERA_IMPORT.md) for the complete schema, field reference, and copyable YAML/JSON/CSV examples.

---

## 3. Legacy Direct Sources (Webcams, Local Files & Quick RTSP)

For rapid local testing or direct USB webcams, **Camera Manager** (`CameraManager.tsx`, `/api/cameras`) continues to support:
- USB webcam index (e.g., `0`)
- Existing local video file path
- Direct `rtsp://` or `http(s)://` URL

Use **Test Connection** (`POST /api/cameras/{id}/test`) to open the source and read one real frame via OpenCV.

---

## 4. Multi-Camera Wall & Health Monitoring (F04 & F09)

- **F04 Camera Wall (`CameraWall.tsx`):** Arrange cameras in `1`, `4`, `6`, `9`, or custom tile grids (`1–16`), resize/reorder tiles, save personal layouts locally per user, and inspect the collapsible AI-Priority sidebar. Resource allocation enforces `maxActiveStreams=4` concurrently to protect CPU-only hosts. See [F04 Multi-Camera Wall](F04_MULTI_CAMERA_WALL_AND_PRIORITY_MONITORING.md).
- **F09 Camera Health (`CameraHealth.tsx`):** Background health checks evaluate configured cameras and recorders without opening browser previews or scanning unauthorized subnets. Unmeasured devices report `UNKNOWN` / `NOT_MEASURED` honestly, never `HEALTHY`. See [F09 Camera Health Handover](F09_CAMERA_HEALTH_AND_RELIABILITY_MONITORING_HANDOVER.md).

---

## 5. Hardware Verification Status & Troubleshooting

- **Hardware Verification Boundary:** No physical IP camera, ONVIF device, PTZ unit, or NVR/DVR hardware was attached to this Fedora development machine. All F03/F04/F09 protocol adapters and stream limits are verified by deterministic automated backend and frontend tests; physical device interoperability must be validated on your actual LAN hardware.
- **Common Issues:** Check `/dev/video*` permissions on Linux or Camera privacy permissions on Windows; verify firewall/VLAN reachability; confirm RTSP path and H.264/H.265 codec support; lower `FRAME_INTERVAL` and active stream count when CPU usage climbs on 2-core systems.
