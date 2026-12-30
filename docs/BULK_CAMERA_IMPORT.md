# Bulk Camera Configuration Import

VIMAS supports configuring multiple network cameras at once by uploading or pasting a structured configuration script inside **Sites & Cameras → Bulk Import** (also reachable via the **Bulk Import** button in **Camera Manager**).

Bulk import extends the existing VIMAS architecture directly—every imported camera is registered in the **F01 Camera Inventory** (`camera_inventory`), configured with an **F03 Connectivity Profile** (`camera_connections`), secured with **AES-256-GCM encrypted credentials** (`device_credentials`), optionally synchronized as a Live Monitoring runtime source (`cameras`), and assigned a deterministic relative position for the **F04 Camera Wall**.

> **Honest Status Guarantee:** Bulk-imported cameras start in `UNVERIFIED` / `CONFIGURED` state. VIMAS never marks an imported camera as `ONLINE` until an actual RTSP or ONVIF test succeeds against the device.

---

## 1. Supported File Formats & Limits

| Property | Value |
|---|---|
| **Supported Formats** | **YAML** (`.yaml`, `.yml`), **JSON** (`.json`), **CSV** (`.csv`) — auto-detected or selected explicitly |
| **Maximum Cameras per Script** | `200` cameras |
| **Maximum Script Size** | `512 KB` (`524,288` bytes) |
| **Required Permission** | `cameras.manage` (`admin` or `operator`; `viewer` has read-only access to the spec endpoint) |

---

## 2. Script Structure & Syntax

### YAML & JSON Top-Level Schema

Both YAML and JSON scripts accept either:
1. A structured document with optional `version` and `defaults` plus a `cameras` list (recommended), or
2. A bare top-level list of camera objects.

Any key placed under `defaults` is inherited by every camera entry unless overridden on that individual camera.

```yaml
version: 1
defaults:
  site_code: HQ-MAIN
  rtsp_port: 554
  rtsp_transport: tcp
  rtsp_path: /Streaming/Channels/101
  substream_path: /Streaming/Channels/102
cameras:
  - code: CAM-ENT-01
    name: Main Entrance North
    ip: 192.168.10.21
```

### CSV Tabular Schema

CSV scripts use a header row with any combination of canonical field names or accepted aliases. One row equals one camera. Empty cells fall back to sensible defaults (or the **Default Target Site** chosen in the UI).

---

## 3. Field Reference

### Required Fields

| Field | Accepted Aliases | Requirement & Notes |
|---|---|---|
| `name` | `camera_name`, `title` | Human-readable camera label (`1–150` characters). |
| `ip` | `host`, `ip_address`, `stream_url`, `rtsp_url` | Valid IPv4/IPv6 address, LAN hostname, or full `rtsp://` / `rtsps://` URL. Cloud metadata and SSRF-blocked ranges (e.g., `169.254.169.254`) are rejected; loopback addresses require `is_test_source: true` or server test-source opt-in. |
| `site_code` | `site`, `site_id` | Target site identifier. May be specified per camera, under `defaults`, or via the **Default Target Site** dropdown in the UI. |

### Optional Fields

| Field | Accepted Aliases | Default | Allowed Values / Description |
|---|---|---|---|
| `code` | `camera_code`, `id` | Auto-generated from `name` | Unique camera code within the site (`A–Z`, `0–9`, `-`, `_`, `.`). |
| `camera_type` | `type`, `kind` | `FIXED` | `FIXED`, `PTZ`, `FISHEYE`, `THERMAL`, `MULTISENSOR`, `UNKNOWN` (shorthands `DOME`, `BULLET`, `BOX`, `TURRET`, `STATIC` normalize to `FIXED`). |
| `purpose` | `role`, `category` | `GENERAL` | `GENERAL`, `ENTRANCE`, `PERIMETER`, `CORRIDOR`, `PARKING`, `WAREHOUSE`, `CHECKOUT`, `TRAFFIC`, `SAFETY`, `CUSTOM`. |
| `protocol_mode` | `protocol` | `MANUAL_RTSP` | `MANUAL_RTSP`, `ONVIF`, `NVR_CHANNEL`, `DVR_CHANNEL`. |
| `rtsp_scheme` | `scheme` | `rtsp` | `rtsp`, `rtsps`. |
| `rtsp_port` | `port` | `554` | Integer port `1–65535`. Automatically extracted if supplied in `stream_url`. |
| `rtsp_path` | `main_path`, `stream_path`, `path` | `null` | Main RTSP stream path (e.g., `/Streaming/Channels/101`). |
| `substream_path` | `sub_path`, `preview_path` | `null` | Lower-bandwidth preview path used by F04 Camera Wall (e.g., `/Streaming/Channels/102`). |
| `rtsp_transport` | `transport` | `tcp` | `tcp`, `udp`. |
| `onvif_port` | — | `80` | ONVIF SOAP port (`1–65535`). |
| `onvif_use_tls` | — | `false` | Boolean (`true` / `false`). |
| `onvif_endpoint_path` | — | `/onvif/device_service` | ONVIF service path. |
| `selected_monitoring_profile` | `monitoring_profile` | `substream` | `substream` or `main`. |
| `username` | `user`, `login` | `null` | Device username (stored encrypted; never echoed in responses or logs). |
| `password` | `pass`, `secret` | `null` | Device password (stored encrypted with AES-256-GCM; stripped if embedded inside `stream_url`). |
| `site_name` | — | Same as `site_code` | Display name if auto-creating a missing site. |
| `site_type` | `facility_type` | `OTHER` | `HOME`, `OFFICE`, `WAREHOUSE`, `HOSPITAL`, `SCHOOL`, `FACTORY`, `MALL`, `PARKING_FACILITY`, `TRAFFIC_ROAD`, `STADIUM`, `FARM`, `OTHER`. |
| `area_code`, `area_name`, `area_type` | `building`, `area` | `null` | Building or floor area inside the site (auto-created when enabled). |
| `zone_code`, `zone_name`, `zone_type` | `zone` | `null` | Physical zone inside the site/area (auto-created when enabled). |
| `wall_position` | `position`, `slot`, `order`, `grid_slot` | Auto-ordered | Relative F04 Camera Wall slot (`1–64`). |
| `view_direction` | `facing`, `direction` | `null` | Descriptive orientation note (e.g., `North facing reception doors`). |
| `mounting_notes` | `mounting` | `null` | Mounting height or bracket notes. |
| `manufacturer` | `vendor`, `brand` | `null` | Camera vendor (e.g., `Hikvision`, `Axis`, `Dahua`). |
| `device_model` | `model` | `null` | Hardware model name. |
| `firmware_version` | `firmware` | `null` | Firmware string. |
| `enabled` | `active` | `true` | Whether the camera connection starts enabled. |
| `sync_runtime_camera` | `sync_live_camera` | `true` | Automatically creates/updates the linked Live Monitoring camera record. |
| `is_test_source` | — | `false` | Marks an authorized loopback test source. |

---

## 4. Practical Examples

### YAML Example (Recommended)

```yaml
version: 1

defaults:
  site_code: HQ-MAIN
  site_name: Main Facility
  site_type: OFFICE
  protocol_mode: MANUAL_RTSP
  rtsp_port: 554
  rtsp_transport: tcp
  rtsp_path: /Streaming/Channels/101
  substream_path: /Streaming/Channels/102
  onvif_port: 80
  sync_runtime_camera: true
  enabled: true

cameras:
  - code: CAM-ENT-01
    name: Main Entrance North
    ip: 192.168.10.21
    camera_type: FIXED
    purpose: ENTRANCE
    area_code: BLDG-A
    area_name: Building A
    area_type: BUILDING
    zone_code: Z-ENTRANCE
    zone_name: Main Reception Entrance
    zone_type: ENTRANCE
    view_direction: North facing reception doors
    mounting_notes: Canopy mount, 3.2m height
    wall_position: 1
    username: vimas_cam
    password: ReplaceWithDevicePassword!

  - code: CAM-PRK-02
    name: East Parking PTZ
    ip: 192.168.10.22
    camera_type: PTZ
    purpose: PARKING
    protocol_mode: ONVIF
    area_code: PARK-EAST
    area_name: East Parking Lot
    area_type: PARKING
    zone_code: Z-PARK-BAYS
    zone_name: Visitor Parking Bays
    zone_type: PARKING
    rtsp_path: /h264Preview_01_main
    substream_path: /h264Preview_01_sub
    manufacturer: Hikvision
    device_model: DS-2DE4425IW
    wall_position: 2
    username: vimas_cam
    password: ReplaceWithDevicePassword!

  - code: CAM-WH-03
    name: Warehouse Aisle 3
    ip: 192.168.10.23
    camera_type: FIXED
    purpose: WAREHOUSE
    area_code: WH-MAIN
    area_name: Central Warehouse
    area_type: WAREHOUSE_SECTION
    zone_code: Z-AISLE-3
    zone_name: Restricted Storage Aisle 3
    zone_type: RESTRICTED_STORAGE
    view_direction: East down central rack aisle
    wall_position: 3
```

### JSON Example

```json
{
  "version": 1,
  "defaults": {
    "site_code": "HQ-MAIN",
    "site_name": "Main Facility",
    "site_type": "WAREHOUSE",
    "protocol_mode": "MANUAL_RTSP",
    "rtsp_port": 554,
    "rtsp_transport": "tcp",
    "rtsp_path": "/stream1",
    "substream_path": "/stream2",
    "sync_runtime_camera": true,
    "enabled": true
  },
  "cameras": [
    {
      "code": "CAM-GATE-01",
      "name": "North Gate Entry",
      "ip": "192.168.20.11",
      "camera_type": "FIXED",
      "purpose": "ENTRANCE",
      "area_code": "PERIMETER-N",
      "area_name": "North Perimeter",
      "zone_code": "Z-GATE-N",
      "zone_name": "Main Gate",
      "wall_position": 1,
      "username": "vimas_cam",
      "password": "ReplaceWithDevicePassword!"
    },
    {
      "code": "CAM-DOCK-02",
      "name": "Loading Dock Bay 1",
      "ip": "192.168.20.12",
      "camera_type": "PTZ",
      "purpose": "WAREHOUSE",
      "protocol_mode": "ONVIF",
      "area_code": "DOCK-W",
      "area_name": "West Loading Dock",
      "zone_code": "Z-BAY-1",
      "zone_name": "Bay 1 Apron",
      "wall_position": 2
    }
  ]
}
```

### CSV Example

```csv
code,name,ip,camera_type,purpose,site_code,area_code,zone_code,protocol_mode,rtsp_port,rtsp_path,substream_path,username,password,view_direction,wall_position,enabled
CAM-ENT-01,Main Entrance,192.168.30.11,FIXED,ENTRANCE,HQ-MAIN,BLDG-A,Z-ENTRANCE,MANUAL_RTSP,554,/stream1,/stream2,vimas_cam,ReplaceWithDevicePassword!,Facing front doors,1,true
CAM-PRK-02,Parking Gate PTZ,192.168.30.12,PTZ,PARKING,HQ-MAIN,PARK-A,Z-GATE,ONVIF,554,/h264/ch1/main,/h264/ch1/sub,vimas_cam,ReplaceWithDevicePassword!,South barrier,2,true
CAM-COR-03,Ground Corridor,192.168.30.13,FIXED,CORRIDOR,HQ-MAIN,BLDG-A,Z-CORRIDOR,MANUAL_RTSP,554,/stream1,/stream2,,,East hallway,3,true
```

---

## 5. Pre-Import Validation & Error Recovery

Before anything is written to PostgreSQL, **Validate Script** (`POST /api/connectivity/bulk-import/validate`) runs a strict dry-run check covering:

1. **Syntax & Structural Integrity:** Verifies YAML/JSON/CSV syntax, non-empty camera entries, script size (`<= 512 KB`), and camera count (`<= 200`).
2. **Required Fields & Types:** Verifies `name`, `ip`/`host`/`stream_url`, target `site_code`, port bounds (`1–65535`), stream path sanitization, and enum values.
3. **Network & Security Hygiene:** Uses F03 `validate_device_host()` to reject malformed IPs, link-local metadata endpoints, and unsafe URIs. Inline `stream_url` credentials are parsed out and encrypted separately.
4. **Duplicate Detection:** Flags both in-script duplicates (same `site_code + code` or same `host:port/path`) and database conflicts according to the chosen duplicate strategy (`skip`, `update`, or `fail_on_duplicate`).
5. **Credential Vault Check:** If any entry supplies credentials, verifies `VIMAS_DEVICE_CREDENTIAL_KEY` is configured before attempting import.

### Partial Import & In-Place Error Correction

- Each camera is committed inside its own database savepoint (`db.begin_nested()`), so a failure on one entry never corrupts previously imported cameras.
- If some entries have errors, operators can either fix them immediately or enable **"Allow importing valid cameras while skipping invalid entries"** (`skip_invalid: true`).
- Clicking **Keep Only Failed Entries** slices the editor cleanly down to only the failed camera definitions (preserving YAML/JSON `defaults` or the CSV header row), letting operators fix and re-validate only the broken entries without restarting from scratch.

---

## 6. Intelligent Relative Positioning & Camera Wall Placement

VIMAS computes a deterministic `wall_placement_plan` during validation and import:

1. Cameras with an explicit `wall_position` (`1–64`) are pinned to their requested slot first (collisions receive a warning and shift to the next free slot).
2. Cameras without an explicit `wall_position` are ordered automatically by **Site → Area → Zone → Operational Purpose priority** (`ENTRANCE`, `PERIMETER`, `SAFETY`, `PARKING`, `CHECKOUT`, `WAREHOUSE`, `TRAFFIC`, `CORRIDOR`, `GENERAL`, `CUSTOM`) and then by camera code.
3. When **Auto-arrange imported cameras into Camera Wall positions** is checked in the UI, VIMAS selects the optimal grid preset (`1`, `4`, `6`, `9`, or `custom` up to 16 tiles), saves the layout to the user's personal F04 Camera Wall layouts, and activates it immediately.

---

## 7. API Endpoints

| Method & Path | Permission | Purpose |
|---|---|---|
| `GET /api/connectivity/bulk-import/spec` | Authenticated (`any role`) | Returns supported formats, required/optional field schema, allowed enum values, credential vault readiness, and copyable YAML/JSON/CSV templates. |
| `POST /api/connectivity/bulk-import/validate` | `cameras.manage` | Read-only dry-run validation returning per-camera planned actions, errors, warnings, auto-created hierarchy preview, and `wall_placement_plan`. |
| `POST /api/connectivity/bulk-import/apply` | `cameras.manage` | Applies validated configurations using per-camera savepoints, records an audit entry (`connectivity.bulk_import.applied`), and returns a complete per-camera outcome summary (`CREATED`, `UPDATED`, `SKIPPED`, `FAILED`). |
