# Developer guide

## Add a camera source

Implement the `CameraSource` abstract methods `open`, `read`, `release`, and `is_open` in `backend/app/services/cameras/`. Keep imports lazy if an optional native dependency is involved. Add a unit test using a fake backend and integrate source construction in `MonitoringService._source` and the camera API's test-source path.

## Add a detector or rule

Implement the `DetectionModel` contract in `services/ai/` and return typed `Detection`/`BoundingBox` values. Update registration/validation to read actual classes. A monitoring rule should accept normalized real detections, be deterministic and unit tested in `services/rules/engine.py`, then be invoked in the monitor pipeline. Do not add a rule that infers unobservable traits or untrained classes.

## Add persistence and APIs

Add SQLAlchemy entities in `database/models.py`, import them for metadata, generate/review a new Alembic migration, and add repository/service boundaries when logic becomes nontrivial. Put HTTP validation and transport concerns in a route module, register it in `main.py`, and update `docs/10-api-reference.md`. Add API integration tests through the `get_db` dependency override.

## Add a frontend feature

Create a focused page under `frontend/src/views/`, use shared components in `src/components/`, add typed requests to `src/services/api.ts`, and register navigation in the app shell. Handle empty/loading/error states. Do not synthesize detection, connectivity, telemetry, or job progress. Run `npm run build` after changes.

## Extend recording

`services/monitoring/manager.py` currently owns bounded capture, frame sampling, trigger persistence and file writing. Keep buffer capacity finite, update event metadata and database migration as needed, and test real codecs on target operating systems. Record lifecycle failures clearly and avoid unbounded memory or silent evidence deletion.
