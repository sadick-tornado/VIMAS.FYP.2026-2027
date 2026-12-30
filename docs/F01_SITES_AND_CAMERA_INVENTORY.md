# F01 — Site & Installation Profile Management, Areas, Zones, and Camera Registry

## Overview

Feature **F01** establishes the physical and operational organizational hierarchy in VIMAS without modifying existing runtime monitoring, Fire/Smoke inference, or general YOLO detection behavior:

- **Sites** (`sites`): Monitored locations with unique `code`, environment type (`facility_type`), IANA `timezone`, optional `address`, lifecycle `status` (`active` / `archived`), and an inline **Installation Profile**.
- **Installation Profile** (inline on `sites`): Records `profile_environment`, `profile_description`, `profile_notes`, selected `profile_use_cases`, `profile_version`, and advisory use-case recommendations (`RECOMMENDED_USE_CASES`). Recommendations are **advisory only** and never silently enable models, rules, alerts, or camera controls.
- **Buildings / Areas** (`site_areas`): Named physical areas within a site (supports optional `parent_area_id` within the same site, preventing self-references and cycles).
- **Zones** (`site_zones`): Named monitoring sub-areas within a site and optional area, with unique `code` per site and an operator-configured `operator_priority` (`low`, `medium`, `high`, `critical`) clearly distinct from any AI-generated risk score.
- **Camera Inventory** (`camera_inventory`): **Metadata-only** camera registry entries assigned to a site, optional area, and optional zone. No RTSP/ONVIF stream URLs, device passwords, or credentials are stored.

## Separation from Runtime Camera/Zone Tables

VIMAS retains existing runtime `cameras` and `zones` tables used by OpenCV capture, live monitoring, polygon rules, and video analysis. F01 adds `site_areas`, `site_zones`, and `camera_inventory` alongside the extended `sites` table so historical recordings, video analysis jobs, events, and evidence are never disturbed or cascade-deleted when F01 records are archived.

## Capability Certainty & Connection State

Camera inventory records enforce honest metadata states:

- `capability_certainty`: `UNKNOWN` (when `camera_type` is `UNKNOWN`) or `DECLARED_BY_OPERATOR` (when `camera_type` is `FIXED` or `PTZ`). `DISCOVERED` and `VERIFIED` are reserved for future ONVIF/device discovery phases and cannot be set in F01.
- `connection_state`: Always `NOT_CONFIGURED` in F01 (no live health check or stream connection exists in this phase).

## Database & Migrations

- **Model file:** `backend/app/database/models.py` (`Site`, `SiteArea`, `SiteZone`, `CameraInventory`)
- **Migration:** `backend/migrations/versions/0006_sites_and_camera_inventory.py`
  - Revision: `a1f3c9d27e64`
  - Down revision: `f8a4c2d91b05`
- Upgrade command:

```bash
cd backend
../.venv/bin/alembic upgrade head
```

## Backend API Endpoints

Implemented in `backend/app/api/routes/sites.py` and `backend/app/services/site_registry.py`:

- **Sites (`/api/sites`)**
  - `GET /api/sites/meta` — Supported enums, advisory use-case recommendations, and advisory notice.
  - `GET /api/sites` — Paginated, searchable, filterable (`status`, `facility_type`), sortable list.
  - `POST /api/sites` — Create site + initial installation profile (`sites.manage`).
  - `GET /api/sites/{site_id}` — Site detail including active/archived counts.
  - `PATCH /api/sites/{site_id}` — Update site metadata (`sites.manage`).
  - `PUT /api/sites/{site_id}/profile` — Update installation profile and increment `profile_version` (`sites.manage`).
  - `POST /api/sites/{site_id}/archive` — Archive site (rejects if active areas, zones, or cameras still exist unless archived first) (`sites.manage`).
  - `POST /api/sites/{site_id}/restore` — Restore archived site (`sites.manage`).
- **Buildings / Areas (`/api/site-areas`)**
  - `GET /api/site-areas`, `POST /api/site-areas`, `PATCH /api/site-areas/{area_id}`, `POST /api/site-areas/{area_id}/archive`, `POST /api/site-areas/{area_id}/restore`.
- **Zones (`/api/site-zones`)**
  - `GET /api/site-zones`, `POST /api/site-zones`, `PATCH /api/site-zones/{zone_id}`, `POST /api/site-zones/{zone_id}/archive`, `POST /api/site-zones/{zone_id}/restore`.
- **Camera Inventory (`/api/camera-inventory`)**
  - `GET /api/camera-inventory`, `POST /api/camera-inventory`, `GET /api/camera-inventory/{camera_id}`, `PATCH /api/camera-inventory/{camera_id}`, `POST /api/camera-inventory/{camera_id}/archive`, `POST /api/camera-inventory/{camera_id}/restore`.

### Security, Validation, and Audit

- **RBAC:** Uses existing `sites.manage` permission (`admin` and `operator` roles can manage; `viewer` is read-only).
- **Ownership scope:** Single-tenant local VIMAS installation (`created_by_id` recorded on creation; no multi-tenant isolation layer exists yet).
- **Input hardening:** Unknown fields are rejected (`extra="forbid"`), control characters are stripped, credential-bearing URLs (`rtsp://`, `http://`, `https://`, `onvif://`, `user:pass@`) are rejected, and IANA timezones are validated via `zoneinfo`.
- **Cross-site integrity:** Assigning a `parent_area_id`, `area_id`, or `zone_id` belonging to a different `site_id` (or mismatched area/zone hierarchy) returns `400`.
- **Audit logging:** All create, update, profile update, archive, and restore actions record `AuditLog` entries with actor, target entity, action, timestamp, and non-secret change summary.

## Frontend UI

- **Navigation:** `Sites & cameras` (`page === 'sites'`) in `frontend/src/components/ui.tsx` and `frontend/src/App.tsx`.
- **Components:** `frontend/src/views/SitesCameras.tsx`, `frontend/src/views/siteRegistryLabels.ts`, `frontend/src/services/api.ts`, `frontend/src/styles.css`.
- Supports site list with search/filter/pagination, site detail tabs (Installation Profile, Buildings & Areas, Zones, Camera Inventory), detail inspector drawer/panel for camera metadata, and confirmation modals before archive/restore actions.

## Known Limitations (By Design for F01)

1. Single-tenant local ownership model (no multi-organization isolation yet).
2. No RTSP/ONVIF discovery, PTZ commands, multi-camera wall, or polygon zone drawing in F01.
3. No automated frontend unit/component test runner is configured in `frontend/package.json` (`tsc --noEmit` and `vite build` are verified).
