# API Reference

FastAPI serves live OpenAPI/Swagger documentation at `http://127.0.0.1:8000/docs` and the OpenAPI JSON schema at `http://127.0.0.1:8000/openapi.json`.

- **Authentication:** Except `/`, `/api/health`, `POST /api/auth/check-availability`, `POST /api/auth/register` (initial setup), and `POST /api/auth/login`, every endpoint requires `Authorization: Bearer <access_token>` (media/stream tags such as `<img>` and `<video>` accept `?token=<access_token>`).
- **Real-Time WebSocket:** `/api/ws?token=<access_token>` (live `detection.update`, `event`, `vehicle.watchlist`, camera status, and health notifications).
- **Localization Header:** All endpoints accept `Accept-Language` (`en` or `sw`); the F06 Natural-Language Event Search parser (`POST /api/search/parse` and `POST /api/search/events`) returns English or Kiswahili query interpretations, clarification prompts, and safety refusal messages.
- **Roles & Permissions:** `admin` (full control + security/settings/policy), `operator` (sites/cameras/connectivity/monitoring/analysis/zones/events/reviews/cases/vehicles), `viewer` (read-only workspace with masked license plates `T *** ABC`).

---

## Request & Media Streaming Flow

```mermaid
flowchart LR
  SPA["React SPA (127.0.0.1:5173)"] -->|"Bearer JWT + Accept-Language"| REST["FastAPI REST API (20 Route Modules)"]
  SPA <-->|"WS ?token=..."| WS["WebSocket Hub (/api/ws)"]
  SPA -->|"<img> / <video> ?token=..."| MEDIA["Authenticated Media Endpoints"]

  MEDIA --> LIVE["/api/monitoring/stream/{id} (?raw=true)"]
  MEDIA --> WALLPREV["/api/connectivity/cameras/{id}/stream/preview"]
  MEDIA --> VID["/api/analysis/{job_id}/source-video & annotated-video"]
  MEDIA --> THUMB["/api/analysis/{job_id}/thumbnail (Cached Opening-Frame JPEG)"]
  MEDIA --> EVID["/api/observations/evidence/{asset_id}/content"]
```

---

## Complete Route Inventory (20 Backend Route Modules)

| Domain / Phase | Prefix | Key Endpoints |
|---|---|---|
| **Authentication** (`auth.py`) | `/api/auth` | `POST /check-availability`, `POST /register`, `POST /login`, `POST /logout`, `GET /me` |
| **Security Administration** (`security.py`) | `/api/security` | Admin-only: `GET /roles`, `GET/POST /users`, `PATCH/DELETE /users/{user_id}`, `GET /logs?type=audit\|system`, `DELETE /logs/expired`; Authenticated: `POST /activity` |
| **System & Settings** (`system.py`) | `/api` | `GET /api/health`, `GET /api/system/health`, `GET /api/settings`, admin-only `PUT /api/settings` |
| **AI Models** (`models.py`) | `/api/models` | `GET /`, `POST /register`, `POST /{model_id}/load`, `POST /{model_id}/unload`, `DELETE /{model_id}` *(supports `general` and `fire_smoke` roles)* |
| **Live Monitoring** (`monitoring.py`) | `/api/monitoring` | `GET /`, `POST /start`, `POST /models` *(live multi-model hot-swap)*, `POST /vehicle-intelligence`, `POST /stop`, `GET /context/{camera_id}` *(60-frame live contextual warm-start buffer, viewer-masked)*, `GET /stream/{camera_id}` *(MJPEG; pass `?raw=true` for zero-overhead untouched source stream)* |
| **Legacy Direct Cameras** (`cameras.py`) | `/api/cameras` | `GET/POST /`, `PUT/PATCH/DELETE /{camera_id}`, `POST /{camera_id}/test`, `GET /{camera_id}/status` |
| **Legacy Rules & Zones** (`rules.py`) | `/api` | `GET/POST /api/rules`, `PATCH/DELETE /api/rules/{item_id}`, `GET/POST /api/zones`, `PATCH/DELETE /api/zones/{item_id}` |
| **Core Events & Reviews** (`events.py`) | `/api/events` | `GET /`, `GET/PATCH /{event_id}`, `POST /{event_id}/reviews`, `GET /{event_id}/evidence/{kind}` |
| **Multi-Model Video Analysis** (`analysis.py`) | `/api/analysis` | `GET /config`, `GET /dataset`, `POST /dataset/import`, `POST /batch`, `POST /`, `GET /queue`, `POST /queue/{start\|pause\|resume\|clear-completed}`, `DELETE /queue/{job_id}`, `GET /`, `POST /wall/query` *(cross-video forensic wall filter & timeline markers)*, `DELETE /history`, `DELETE /history/{job_id}`, `GET /{job_id}`, `GET /{job_id}/contextual-feed` *(time-synced human-readable overlay commentary)*, `GET /{job_id}/thumbnail` *(cached opening-frame JPEG via isolated `ffmpeg`; `?variant=source\|annotated`)*, `GET /{job_id}/results`, `POST /{job_id}/retry`, `POST /{job_id}/reanalyze`, `GET/PUT /{job_id}/review`, `GET /{job_id}/observations`, `GET /{job_id}/stream`, `GET /{job_id}/source-video`, `GET /{job_id}/annotated-video`, `DELETE /{job_id}`, `GET /{job_id}/export`, `GET /{job_id}/export/phase5f` |
| **F01 — Sites & Camera Inventory** (`sites.py`) | `/api/sites`, `/api/site-areas`, `/api/site-zones`, `/api/camera-inventory` | Sites: `GET /meta`, `GET/POST /`, `GET/PATCH /{site_id}`, `GET/PUT /{site_id}/profile`, `POST /{site_id}/{archive\|restore}`; Areas/Zones/Camera Inventory: `GET/POST /`, `GET/PATCH /{id}`, `POST /{id}/{archive\|restore}` |
| **F02 — Canonical Observations** (`observations.py`) | `/api/observations` | `GET /meta`, `POST /backfill`, `GET/POST /sources`, `GET /sources/{id}`, `GET /detections`, `GET /detections/{id}`, `POST /detections/batch`, `GET /tracks`, `GET /tracks/{id}`, `GET/POST /events`, `GET /events/{id}`, `GET/POST /evidence`, `GET /evidence/{id}/content`, `GET/POST /reviews`, `GET /export` (`vimas.f02.observations.v1`) |
| **F03 — Connectivity, ONVIF, Bulk Import & Recorders** (`connectivity.py`) | `/api/connectivity` | `GET /meta`; Bulk Import: `GET /bulk-import/spec`, `POST /bulk-import/validate`, `POST /bulk-import/apply`; Cameras: `GET/PUT /cameras/{id}`, `POST /cameras/{id}/{enable\|disable\|test-rtsp\|inspect-onvif\|fetch-profile-uri\|stream/start\|stream/stop\|ptz}`, `GET /cameras/{id}/stream/preview`, `GET /cameras/{id}/health`; Discovery: `POST /discovery/onvif`, `GET /discovery/devices`, `POST /discovery/devices/{id}/map`; Recorders: `GET/POST /recorders`, `GET/PATCH /recorders/{id}`, `POST /recorders/{id}/test`, `POST /recorders/{id}/channels`, `POST /recorders/{id}/channels/discover`, `POST /recorders/{id}/channels/{cid}/map`, `POST /recorders/{id}/recordings/{search\|retrieve}`, `GET /recordings/tasks`, `GET /recordings/tasks/{tid}`, `POST /recordings/tasks/{tid}/cancel` |
| **F04 — Camera Wall & Priority** (`wall.py`) | `/api/wall` | `GET /cameras`, `GET /streams/status`, `POST /streams/release-batch`, `GET /priority-events` *(returns explainable ranking + `thumbnail_url` pointing to F02 snapshot or `/api/analysis/{job_id}/thumbnail`)* |
| **F05 — Spatial Analytics** (`analytics.py`) | `/api/analytics` | `GET /meta`, `POST /regions/validate`, `GET/POST /regions`, `GET/PATCH /regions/{id}`, `POST /regions/{id}/{archive\|restore}`, `GET /cameras/{id}/status`, `GET /summary`, `POST /evaluate-job/{job_id}`, `GET /events` |
| **F06 — Bilingual Event Search** (`search.py`) | `/api/search` | `GET /meta` *(includes `supported_nl_examples` & `supported_nl_examples_sw`)*, `POST /parse`, `POST /events`, `GET /events/{event_id}`, `POST /export.csv` |
| **F07 — Operational Reports** (`reports.py`) | `/api/reports` | `GET /meta` *(metric dictionary)*, `POST /dashboard`, `POST /generate`, `POST /export.csv` |
| **F08 — Object & Track Intelligence** (`tracks.py`) | `/api/tracks` | `GET /meta`, `GET /capabilities`, `POST /search`, `POST /stats`, `POST /proximity`, `GET /{track_id}` |
| **F09 — Camera Health Monitoring** (`health_monitoring.py`) | `/api/health-monitoring` | `GET /meta`, `GET /summary`, `GET /devices`, `GET /devices/{id}`, `GET /devices/{id}/history`, `POST /devices/{id}/check`, `GET /incidents`, `GET/PUT /policy` |
| **F10 — Incident & Case Management** (`cases.py`) | `/api/cases` | `GET /meta`, `GET/POST /`, `GET/PATCH /{case_id}`, `GET /{case_id}/activity`, `POST /{case_id}/{assign\|acknowledge\|notes\|sources\|transition}`, `DELETE /{case_id}/sources/{link_id}` |
| **F11 — Vehicle Intelligence & ANPR** (`vehicles.py`) | `/api/vehicles` | `GET /meta`, `POST /sightings/search`, `GET /sightings/{id}`, `POST /sightings/{id}/review`, `POST /sightings/export.csv`, `GET/POST /watchlist`, `PATCH/DELETE /watchlist/{id}`, `GET /worker/status`, `POST /worker/reload`, `POST /retention/prune` |

---

## Quick Examples

### 1. Register First Account (Initial Administrator)

```bash
curl -X POST http://127.0.0.1:8000/api/auth/register \
  -H 'Content-Type: application/json' \
  -d '{"name":"Operator","email":"operator@example.com","password":"UseALongStrongPassword1!"}'
```

### 2. Bilingual Natural-Language Event Search (Kiswahili)

```bash
curl -X POST http://127.0.0.1:8000/api/search/parse \
  -H 'Authorization: Bearer TOKEN' \
  -H 'Accept-Language: sw' \
  -H 'Content-Type: application/json' \
  -d '{"query":"Onyesha matukio ya moshi kutoka kamera za ghala jana"}'
```

### 3. Opening-Frame Thumbnail & Contextual Video Feed

```bash
# Cached opening-frame JPEG preview (max 480px wide, ownership-enforced)
curl -o thumb.jpg "http://127.0.0.1:8000/api/analysis/JOB_ID/thumbnail?token=TOKEN"

# Human-readable, time-synchronized contextual commentary for playback overlay
curl -H 'Authorization: Bearer TOKEN' \
  "http://127.0.0.1:8000/api/analysis/JOB_ID/contextual-feed"
```

### 4. Query Multi-Video Analysis Wall & Live Raw Stream

```bash
# Query completed analyzed videos by bilingual search or date preset
curl -X POST http://127.0.0.1:8000/api/analysis/wall/query \
  -H 'Authorization: Bearer TOKEN' \
  -H 'Content-Type: application/json' \
  -d '{"date_preset":"this_week","query_text":"moshi","limit":24}'

# Untouched Original Raw live MJPEG stream (encoded only while subscribed)
curl -N "http://127.0.0.1:8000/api/monitoring/stream/CAMERA_ID?raw=true&token=TOKEN"
```

> **Single-Instance Runtime Note:** Live WebSocket sessions, `StreamSessionManager` handles, and the FIFO analysis worker run in-process inside the single local FastAPI instance (`uvicorn app.main:app`); persistent state (jobs, events, observations, health history, cases, vehicle sightings) survives restarts in PostgreSQL.
