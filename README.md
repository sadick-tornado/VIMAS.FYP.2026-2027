# VIMAS — Vision-Based Intelligent Monitoring and Alert System

VIMAS is a locally operated, modular camera-monitoring application based on the supplied prototype. It combines a React/TypeScript SPA with a Python/FastAPI backend, PostgreSQL persistence, OpenCV camera access, optional Ultralytics YOLO inference, and a rule/event pipeline. It defaults to localhost and targets Windows and Linux.

## Implemented capabilities

- Backend registration/login with scrypt password hashes and signed bearer tokens.
- Camera CRUD and actual OpenCV open/read connection tests for RTSP, HTTP/IP, local-video, and webcam sources.
- Fernet-encrypted stored camera passwords and redacted stream responses.
- Local YOLO weight registration/class inspection, lazy optional Ultralytics loading, bounded camera workers, CPU-first inference, simple temporary centroid tracking, persisted polygon zones, schedules, rule cooldowns, and rule evaluation.
- Monitoring lifecycle APIs, event persistence, annotated JPEG snapshots, bounded pre-event frame buffering, and post-event video writing.
- Offline video-analysis jobs with FFmpeg-normalized H.264 MP4 uploads and annotated output, progress derived from processed frames, cancellation, and JSON export endpoint.
- Alembic-managed SQLAlchemy schema, PostgreSQL Compose service, Vite/React SPA, light/dark theme, REST/WS integration, cross-platform scripts, and automated tests.

The project does **not** bundle YOLO weights, camera feeds, or specialized detection classes. It never fabricates detections, online status, telemetry, progress, or events. Seeded sample records are labelled `DEMO DATA` and disabled. Physical camera/model inference was not verifiable in this environment.

## Requirements

Python 3.10+, Node.js 20+ and npm, PostgreSQL 14+ (native or Docker Compose), and FFmpeg/FFprobe on the backend PATH. The FFmpeg build must include an H.264 encoder (`libx264` or `libopenh264`) and AAC support. OpenCV is installed from the backend requirements. FFmpeg probes and normalizes uploaded videos and transcodes annotated output; it supports formats/codecs its installed build can decode. YOLO inference additionally requires Ultralytics and compatible local weights; PyTorch can require substantial disk/memory.

## Quick start — Linux

```bash
cd VIMAS
./scripts/setup_linux.sh
# Optional local PostgreSQL via Docker: docker compose up -d postgres
# Configure .env: DATABASE_URL and unique APP_SECRET
./scripts/migrate.sh
./scripts/start_linux.sh
```

Open `http://127.0.0.1:5173`; API docs: `http://127.0.0.1:8000/docs`. Register an operator account. Stop with `./scripts/stop_linux.sh`.

## Quick start — Windows PowerShell

```powershell
cd VIMAS
.\scripts\setup_windows.ps1
# Configure PostgreSQL and .env (DATABASE_URL, unique APP_SECRET)
.\scripts\migrate.ps1
.\scripts\start_windows.ps1
```

Open `http://127.0.0.1:5173`; stop with `scripts\stop_windows.ps1`.

## PostgreSQL

The Compose service listens only on `127.0.0.1:5432`. Run `docker compose up -d postgres`. The sample password is local-development-only; set `POSTGRES_PASSWORD` and adjust `DATABASE_URL` for other use. Docker is optional; VIMAS and camera acquisition run natively on the host.

## Models and cameras

Place compatible local weights in `models/weights/`, register the existing path in Rules & Zones, and activate the model. VIMAS reads actual class labels; do not assume fire, snakes, PPE, age, or any other class unless the chosen weights support it. Add a webcam index such as `0`, a local video path, or an RTSP/HTTP URL. Camera tests really open the input and read a frame. See [camera guide](docs/06-camera-configuration.md) and [model guide](docs/07-yolo-model-management.md).

## Configuration and backups

Copy `.env.example` to `.env`. It controls PostgreSQL URL, signing/encryption secret, storage, limits, and CPU inference defaults. Runtime evidence lives under `data/`; model weights are under `models/weights/`. Back up both evidence files and PostgreSQL:

```bash
pg_dump --format=custom --file=vimas-backup.dump vimas
pg_restore --dbname=vimas --clean vimas-backup.dump
```

## Development and tests

```bash
cd backend
python -m venv ../.venv
# activate, then pip install -r requirements.txt
python -m pytest
alembic current
cd ../frontend && npm install && npm run build
```

SQLite is used only in isolated tests; PostgreSQL is the configured primary database. See [testing and limitations](docs/11-testing-and-limitations.md).

## Further documentation

[Architecture](docs/02-system-architecture.md) · [Folder map](docs/03-folder-structure.md) · [Linux setup](docs/04-installation-linux.md) · [Windows setup](docs/04-installation-windows.md) · [Rules and events](docs/08-rules-and-events.md) · [Database and migrations](docs/09-database-and-migrations.md) · [API reference](docs/10-api-reference.md) · [Security and privacy](docs/13-security-and-privacy.md) · [Developer guide](docs/14-developer-guide.md) · [Maintenance](docs/15-backup-and-maintenance.md)
