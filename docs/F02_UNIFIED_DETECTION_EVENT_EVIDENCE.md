# F02 — Unified Detection, Track, Event, Evidence, and Review Data Foundation

## 1. Architecture & Separation of Concepts

Feature **F02** establishes one canonical, versioned, and auditable data foundation across VIMAS **Video Analysis** and **Live Monitoring** without duplicating existing job queues, model registries, F01 site registries, or media storage:

1. **Source / Recording (`media_sources`)** — Where media or observations originated (`UPLOADED_VIDEO`, `DATASET_VIDEO`, `LIVE_CAMERA`, `MANAGED_RECORDING`, `NVR_RECORDING`). Distinguishes the immutable original file from any normalized processing derivative (such as the six MJPEG derivatives in the Phase 5F dataset).
2. **Analysis Job (`video_analysis_jobs`)** — Reuses the existing persistent FIFO job table, extended with `source_id`, optional F01 hierarchy links (`site_id`, `area_id`, `site_zone_id`, `camera_inventory_id`, `camera_id`), `model_provenance`, and `f02_ingested_at`.
3. **Model Snapshot (`model_snapshots`)** — Content-addressed (`snapshot_hash`) immutable record of a model's ID, role (`general` / `fire_smoke`), format (`pt` / `onnx`), SHA-256 checksum, class map (`{ "0": "fire", "1": "smoke" }` vs COCO classes), thresholds, and preprocessing/postprocessing versions. Avoids duplicating large class maps across tens of thousands of detection rows while ensuring historical detections remain interpretable even if a `ModelConfig` is later edited.
4. **Detection (`detections`)** — Frame-level model observation storing `class_id`, resolved `class_name`, `confidence`, normalized and pixel bounding boxes, frame dimensions, transform metadata, source frame index, integer `source_pts`, exact stream `time_base` (`time_base_num` / `time_base_den`), `source_timestamp_s`, `timestamp_quality`, and UTC `observed_at` / `processing_timestamp`.
5. **Track & Track Observation (`object_tracks`, `track_observations`)** — Optional session-scoped association emitted by existing trackers (`MultiObjectVideoTracker` in Video Analysis, `CentroidTracker` in Live Monitoring). Never fabricated when tracker output is absent, and **strictly scoped** to one job or camera monitoring session (never cross-camera person/object identity).
6. **Candidate Event (`events`, `event_detections`, `event_tracks`)** — Extends the existing `events` table into a unified time-bounded grouping of detections and tracks with explicit origin (`rule_engine`, `model_proposed`, `manual_human`, `imported`), `provenance_status` (`MODEL_PROPOSED` vs `HUMAN_VERIFIED` / `HUMAN_REJECTED` / `UNCERTAIN`), immutable `original_proposal_json`, and canonical lifecycle states.
7. **Evidence Asset (`evidence_assets`)** — Managed domain-relative media references (`storage` or `phase5f_dataset`) for original videos, normalized derivatives, analyzed videos, snapshots, event clips, and JSON/JSONL exports. Media files remain on disk and are served only through authenticated containment-checked endpoints.
8. **Human Review (`review_records`)** — Append-only operator decisions (`CONFIRM`, `REJECT`, `CORRECT_CLASS`, `ADJUST_TIME_RANGE`, `MARK_UNCERTAIN`, `ACKNOWLEDGE`, `CLOSE`, `MANUAL_ANNOTATION`, `ADD_NOTE`) correlated with `audit_logs`. Human reviews never overwrite `detections` or `events.original_proposal_json`.

---

## 2. Entity-Relationship Diagram

```mermaid
erDiagram
    SITE ||--o{ SITE_AREA : contains
    SITE ||--o{ SITE_ZONE : contains
    SITE ||--o{ CAMERA_INVENTORY : registers
    SITE ||--o{ MEDIA_SOURCE : "optional context"
    CAMERA ||--o{ MEDIA_SOURCE : "live stream origin"

    MEDIA_SOURCE ||--o{ VIDEO_ANALYSIS_JOB : analyzed_by
    MEDIA_SOURCE ||--o{ DETECTION : produces
    MEDIA_SOURCE ||--o{ OBJECT_TRACK : scopes
    MEDIA_SOURCE ||--o{ EVENT : originates
    MEDIA_SOURCE ||--o{ EVIDENCE_ASSET : references

    MODEL_CONFIG ||--o{ MODEL_SNAPSHOT : snapshots
    MODEL_SNAPSHOT ||--o{ DETECTION : provenance
    MODEL_SNAPSHOT ||--o{ OBJECT_TRACK : provenance
    MODEL_SNAPSHOT ||--o{ EVENT : provenance

    VIDEO_ANALYSIS_JOB ||--o{ DETECTION : emits
    VIDEO_ANALYSIS_JOB ||--o{ OBJECT_TRACK : emits
    VIDEO_ANALYSIS_JOB ||--o{ EVENT : proposes
    VIDEO_ANALYSIS_JOB ||--o{ EVIDENCE_ASSET : generates

    OBJECT_TRACK ||--o{ TRACK_OBSERVATION : orders
    DETECTION ||--o| TRACK_OBSERVATION : linked_as

    EVENT ||--o{ EVENT_DETECTION : groups
    DETECTION ||--o{ EVENT_DETECTION : supports
    EVENT ||--o{ EVENT_TRACK : groups
    OBJECT_TRACK ||--o{ EVENT_TRACK : supports

    EVIDENCE_ASSET ||--o{ EVIDENCE_ASSET : "parent_asset_id (original -> derivative)"
    EVENT ||--o{ EVIDENCE_ASSET : supported_by
    EVENT ||--o{ REVIEW_RECORD : reviewed_by
    DETECTION ||--o{ REVIEW_RECORD : reviewed_by
    OBJECT_TRACK ||--o{ REVIEW_RECORD : reviewed_by
    AUDIT_LOG ||--o| REVIEW_RECORD : correlates
```

---

## 3. Data Dictionary, Enums & Lifecycle Rules

### Key Enumerations (`backend/app/services/observations/service.py`)

| Concept | Enum Values |
|---|---|
| `SourceType` | `UPLOADED_VIDEO`, `DATASET_VIDEO`, `LIVE_CAMERA`, `MANAGED_RECORDING`, `NVR_RECORDING` (reserved for F03) |
| `TimestampQuality` | `EXACT_PTS`, `PACKET_PTS_TIME`, `DECODER_POS_MSEC` *(uncertain)*, `NOMINAL_FPS_FALLBACK` *(uncertain)*, `LIVE_WALLCLOCK`, `UNKNOWN` *(uncertain)* |
| `EvidenceType` | `ORIGINAL_VIDEO`, `NORMALIZED_PROCESSING_VIDEO`, `ANALYZED_VIDEO`, `SOURCE_PREVIEW_VIDEO`, `SNAPSHOT_IMAGE`, `EXTRACTED_FRAME`, `EVENT_CLIP`, `THUMBNAIL`, `ANALYSIS_JSON_EXPORT`, `ANALYSIS_JSONL_EXPORT` |
| `EventOrigin` | `rule_engine`, `model_proposed`, `manual_human`, `imported` |
| `ProvenanceStatus` | `MODEL_PROPOSED`, `HUMAN_VERIFIED`, `HUMAN_REJECTED`, `UNCERTAIN` |
| `EffectiveReviewStatus` | `UNREVIEWED`, `CONFIRMED`, `REJECTED`, `CORRECTED`, `UNCERTAIN`, `MANUAL` |
| `ReviewAction` | `CONFIRM`, `REJECT`, `CORRECT_CLASS`, `ADJUST_TIME_RANGE`, `MARK_UNCERTAIN`, `ACKNOWLEDGE`, `CLOSE`, `MANUAL_ANNOTATION`, `ADD_NOTE` |

### Event Lifecycle & Backward-Compatible Legacy Mapping

Canonical F02 lifecycle states map seamlessly onto legacy `events.status` values so existing consumers and tests remain unbroken:

- `proposed` (legacy alias: `new`) → may transition to `acknowledged`, `reviewed`, `confirmed`, `rejected`, `closed`/`resolved`, `archived`.
- `acknowledged` → may transition to `reviewed`, `confirmed`, `rejected`, `closed`/`resolved`, `archived`.
- `reviewed` → may transition to `confirmed`, `rejected`, `closed`/`resolved`, `archived`.
- `confirmed` / `rejected` → may transition to `reviewed`, `closed`/`resolved`, `archived`.
- `closed` (legacy alias: `resolved`) → may transition to `reviewed`, `archived`.
- `archived` → terminal (`409 Conflict` if an invalid transition out of `archived` is attempted).

---

## 4. Source Provenance, Derivatives & Media Security

- Every file-based `MediaSource` and `EvidenceAsset` stores `(storage_domain, relative_posix_key)` confined strictly to `settings.storage_dir` (`storage`) or `settings.phase5f_dataset_dir` (`phase5f_dataset`).
- Public APIs and exports expose logical URIs (`vimas://storage/...`, `vimas://phase5f_dataset/...`) and authenticated endpoints (`/api/observations/evidence/{id}/content`), never raw host filesystem paths (`/home/...`).
- When a Phase 5F clip uses one of the six MJPEG processing copies (`normalized/mjpeg_rawvideo/...`), `MediaSource` records `is_normalized_derivative=True` while keeping `original_key` pointing to `raw/...`, and `EvidenceAsset` links the `NORMALIZED_PROCESSING_VIDEO` and `ANALYZED_VIDEO` back to the `ORIGINAL_VIDEO` via `parent_asset_id`.

---

## 5. Timestamp & PTS / Time-Base Policy (`timestamps.py`)

- `extract_stream_pts_timeline()` inspects FFprobe stream `time_base` (`num/den`), `start_pts`, `start_time`, and packet `pts` / `pts_time` / `dts`.
- Exact rational arithmetic (`fractions.Fraction`) computes `timestamp_s = (pts - offset_pts) * (time_base_num / time_base_den)` (`TimestampQuality.EXACT_PTS`), avoiding nominal-FPS assumptions on VFR, AVI, MJPEG, or Indeo5 streams (such as the 182-packet vs 748-declared Indeo5 sample).
- Non-zero stream start offsets are normalized cleanly to `0.0s` for clip playback while retaining raw integer `source_pts` and `start_pts`.
- `align_original_and_derivative_timelines()` verifies frame count and max per-frame drift (`<= 0.12s`) before mapping 1:1 to original PTS (`verified_1to1_original_pts`), falling back to `timestamp_nearest_alignment` if frame counts ever differ.

---

## 6. Ingestion, Idempotency, Batching & Performance

- **Video Analysis (`AnalysisManager._execute_job` → `ingest_completed_video_analysis_job`)**:
  - Inserts detections in bounded batches (`batch_size=500`) inside a single database transaction (avoiding per-frame or per-box commits).
  - Deterministic `Detection.idempotency_key` (`job:{job_id}:f{frame}:m:{model_id_or_role}:ord:{ordinal}`) prevents duplicate rows on repeated ingestion.
  - On job retry, matching keys keep stable UUIDs; obsolete unreviewed detections/events from a prior attempt are pruned, while any human-reviewed row is preserved with `is_superseded=True` so review history is never lost.
- **Live Monitoring (`MonitoringService._consume` → `ingest_live_monitoring_trigger_observations`)**:
  - Preserves VIMAS's CPU-safe event-driven persistence policy on dual-core hardware: idle non-trigger frames do not hit PostgreSQL. When a monitoring rule triggers, one bounded transaction persists the canonical `LIVE_CAMERA` `MediaSource`, `ModelSnapshot`(s), frame `Detection`(s), session-scoped `ObjectTrack`/`TrackObservation`(s) (`live:{camera_id}:{session_id}`), triggered `Event`(s), and `SNAPSHOT_IMAGE` / `EVENT_CLIP` `EvidenceAsset`s.
- **Indexes**:
  - Composite indexes cover `(source_id, source_timestamp_s)`, `(camera_id, observed_at)`, `(site_id, observed_at)`, `(site_zone_id, observed_at)`, `(class_name, observed_at)`, `(model_id, observed_at)`, `(job_id, source_frame_index)`, `(track_id, sequence_index, source_timestamp_s)`, and `(status, occurred_at)`.

---

## 7. API Endpoints & Permissions

| Method & Path | Permission | Purpose |
|---|---|---|
| `GET /api/observations/meta` | Authenticated (`current_user`) | Supported enums, schema version, and lifecycle states |
| `GET /api/observations/sources` | Authenticated | Paginated media/camera sources list |
| `POST /api/observations/sources` | `analysis.manage` | Register/resolve a managed `MediaSource` |
| `GET /api/observations/detections` | Authenticated | Paginated detections filtered by `source_id`, `job_id`, `camera_id`, `site_id`, `area_id`, `zone_id`, `class_name`, `class_id`, `model_id`, `model_role`, `min_confidence`, `max_confidence`, `from_time`, `to_time`, `min_timestamp_s`, `max_timestamp_s` |
| `GET /api/observations/detections/{id}` | Authenticated | Detection detail with `model_snapshot`, `source`, `track`, `evidence_assets`, `reviews` |
| `POST /api/observations/detections/batch` | `analysis.manage` | Idempotent batched detection + track ingestion |
| `GET /api/observations/tracks` & `/{id}` | Authenticated | Paginated session-scoped tracks & ordered `observations` |
| `GET /api/observations/events` & `/{id}` | Authenticated | Paginated candidate/monitoring events & bounded detail |
| `POST /api/observations/events` | `events.update` | Create candidate or manual (`manual_human`) event |
| `GET /api/observations/evidence` | Authenticated | Paginated evidence assets for source, job, event, or detection |
| `POST /api/observations/evidence` | `events.update` | Register managed evidence reference |
| `GET /api/observations/evidence/{id}/content` | Bearer or `?token=` | Protected containment-checked media stream/download |
| `GET /api/observations/reviews` | Authenticated | Paginated append-only review history |
| `POST /api/observations/reviews` | `events.update` | Append human review on `EVENT`, `DETECTION`, `TRACK`, `JOB`, or `SOURCE` |
| `POST /api/events/{id}/reviews` | `events.update` | Append human review on an event and return updated detail |
| `GET /api/analysis/{job_id}/observations` | Authenticated (owner/admin) | Unified F02 summary for one Video Analysis job |
| `GET /api/observations/export` | Authenticated | Versioned F02 `json` or streaming `jsonl` export (`job_id`, `event_id`, or `source_id`) |
| `POST /api/observations/backfill` | `analysis.manage` | Idempotently index pre-F02 completed `video_analysis_jobs` |

---

## 8. Versioned JSON & JSONL Export (`vimas.f02.observations.v1`)

- `schema_id`: `"vimas.f02.observations.v1"`, `schema_version`: `"1.0.0"`.
- Exports normalized `sources`, `analysis_jobs`, `model_snapshots`, `detections`, `tracks` (with ordered `observations`), `events` (with `detection_ids` and `track_ids`), `evidence_assets`, and `reviews`.
- Validated automatically via `validate_f02_export_package()` to enforce referential closure, zero raw filesystem paths or credentials, and strict `MODEL_PROPOSED` vs `HUMAN_VERIFIED` separation.
- Existing `GET /api/analysis/{job_id}/export/phase5f` remains intact for Phase 5F manifest tooling.

---

## 9. Migration & Rollback

- **Migration file**: `backend/migrations/versions/0007_f02_unified_observations.py`
- **Revision**: `b72e4d918c3a` (`down_revision = "a1f3c9d27e64"`)
- **Upgrade**:
  ```bash
  cd ~/VIMAS/backend
  ../.venv/bin/alembic upgrade head
  ```
- **Rollback to F01**:
  ```bash
  cd ~/VIMAS/backend
  ../.venv/bin/alembic downgrade a1f3c9d27e64
  ```

---

## 10. Known Limitations & Deferred Features

- **Single-tenant local ownership**: Live-monitoring camera events and F01 sites follow VIMAS's single-tenant facility visibility; uploaded `VideoAnalysisJob` observations enforce per-user ownership for non-admin accounts.
- **Event-driven live persistence**: Live monitoring persists canonical detections/tracks when monitoring rules trigger rather than writing every idle camera frame continuously to PostgreSQL, preserving dual-core CPU headroom.
- **Deferred roadmap items (out of scope for F02)**: RTSP/ONVIF/NVR discovery (F03), PTZ controls, multi-camera wall, AI priority sidebar, cross-camera re-identification, clothing/ANPR attributes, crowd/traffic analytics, natural-language/LLM search, voice assistant, and automated PDF/periodic reports.
