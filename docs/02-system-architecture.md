# System architecture

VIMAS is a local modular monolith. The SPA is served by Vite during development and communicates with FastAPI over `/api`; PostgreSQL stores structured configuration and event metadata. Video frames and evidence stay in managed filesystem storage.

```mermaid
flowchart LR
  SPA[React + TypeScript SPA] -->|REST + bearer token| API[FastAPI]
  SPA <-->|authenticated WebSocket| API
  API --> DB[(PostgreSQL)]
  API --> Cam[OpenCV CameraSource]
  Cam --> Q[Bounded latest-frame queue]
  Q --> Infer[YOLODetectionModel · CPU default]
  Infer --> Track[Centroid tracking]
  Track --> Rules[Schedules + zone RuleEngine]
  Rules --> Event[Event persistence]
  Event --> Evidence[Snapshots + pre/post video files]
  API --> Analysis[Background video-analysis worker]
```

## Camera pipeline

The camera API tests sources by opening them and reading an actual frame. Continuous capture uses a bounded `CameraWorkerPool`; each worker retains a latest-frame queue, drops stale frames under load, and releases its source during shutdown. A separate per-camera consumer samples frames at the configured interval and invokes a loaded YOLO adapter. Camera status reflects successful frame acquisition or an observed failure, not URL shape.

## Inference and rules

`YOLODetectionModel` loads only explicit local compatible weights, retrieves their actual class labels, and returns typed pixel-space boxes. The monitoring pipeline normalizes box coordinates, assigns short-lived centroid tracking IDs, then passes detections to `RuleEngine`. The engine supports normalized polygon containment, object presence, configured day/time schedules with `zoneinfo`, basic line-crossing with tracked centroids, target classes, minimum confidence, and cooldown deduplication. Unsupported model classes cannot be inferred.

## Events and evidence

Triggered rules persist event metadata and an annotated JPEG in `data/snapshots`. A bounded per-camera frame ring retains recent sampled frames; the current recording path writes a short pre/post clip under `data/recordings`. Paths, not binary media, are stored in SQL. Evidence access is authenticated and restricted to the configured storage tree.

## Video analysis

Uploads are size- and extension-limited, written under `data/uploads`, and processed on a background thread by an active YOLO model. Progress reflects processed/total frames. Result collections currently reside in process memory; restarting the backend loses in-flight job status. Large results may consume memory, so this implementation is intended for local project-scale analysis.

## Database and lifecycle

SQLAlchemy models are under `backend/app/database/models.py`; Alembic migrations are authoritative. The API validates configuration, verifies the DB connection, and shuts camera/inference threads down during lifespan teardown. There is no distributed broker or separate microservice.
