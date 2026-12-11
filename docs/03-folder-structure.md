# Folder structure and responsibilities

- `backend/app/main.py` creates the FastAPI app, CORS, lifespan, routes, and WebSocket hub. Route registration and lifespan-owned services must be updated when new API services are added.
- `backend/app/core/config.py` loads validated environment configuration from the project-root `.env`; `security.py` contains password/token/camera-secret primitives. Security changes affect auth, camera persistence, and `.env` documentation.
- `backend/app/api/dependencies.py` holds authenticated-user dependencies. `backend/app/api/routes/` separates auth, camera, model, rules/zones, events, monitoring, analysis, and diagnostics endpoints.
- `backend/app/database/base.py`, `session.py`, and `models.py` define SQLAlchemy metadata, connection pooling, and persistent entities. Schema edits require an Alembic revision and migration tests.
- `backend/app/services/cameras/` defines camera abstractions, OpenCV source, and bounded capture workers. A new adapter belongs beside `source.py` and should satisfy the `CameraSource` lifecycle.
- `backend/app/services/ai/` contains framework-independent detection types and the Ultralytics YOLO adapter. Keep optional heavy imports lazy.
- `backend/app/services/monitoring/` runs camera orchestration, tracking, event triggering, snapshot and clip writing. `services/rules/engine.py` evaluates schedules, geometry and cooldowns.
- `backend/app/services/analysis/jobs.py` processes uploaded files asynchronously; result status is in-memory for this local release.
- `backend/migrations/` and `alembic.ini` manage persistent schema history. Do not change an applied revision; add a subsequent revision.
- `backend/tests/` is for unit and API integration tests; set `DATABASE_URL=sqlite:///...` for isolated tests.
- `frontend/src/services/api.ts` contains REST/auth/WebSocket helpers; `src/views/` contains feature pages; `src/components/` contains shared layout/UI; `src/styles.css` contains tokens and responsive styles.
- `models/weights/` is for operator-supplied weights, excluded from the archive/repository; `models/README.md` describes registration.
- `data/recordings`, `snapshots`, `uploads`, and `logs` contain runtime artifacts, excluded from the source ZIP except `.gitkeep` markers.
- `scripts/` contains Windows/Linux setup and launch scripts, environment checks, migrations, and idempotent demo seeding.
- `docs/` contains installation, API, architecture, security, maintenance, and developer documentation.

Frontend view changes can usually be isolated unless endpoint payloads change; update `api.ts`, FastAPI schemas/routes, and API docs together when changing contracts. Backend source adapters, persistence, and API schemas are separate responsibilities but should be updated and tested together.
