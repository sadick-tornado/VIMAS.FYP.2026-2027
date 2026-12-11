# Linux installation

Supported baseline: Ubuntu 22.04+ or another Linux distribution with Python 3.10+, Node.js 20+, PostgreSQL 14+, FFmpeg/FFprobe with an H.264 encoder (`libx264` or `libopenh264`) and AAC support, and a working camera stack. FFmpeg normalizes uploaded analysis videos and annotated output to browser-compatible H.264 MP4.

1. Install Python, venv, Node/npm, PostgreSQL, and FFmpeg (including FFprobe) using your distribution package manager. Ensure `ffmpeg` and `ffprobe` are on the PATH used by the backend. PostgreSQL may be replaced by Docker Compose.
2. In a terminal, `cd VIMAS` and run `./scripts/setup_linux.sh`. This creates `.venv`, installs backend requirements, writes `.env.example` to `.env` if absent, installs npm packages, and checks the environment.
3. For Compose PostgreSQL: set a `POSTGRES_PASSWORD` value and `DATABASE_URL` consistent with it, then run `docker compose up -d postgres`. For native PostgreSQL, create a `vimas` database and role and set `DATABASE_URL=postgresql+psycopg://USER:PASSWORD@localhost:5432/vimas`.
4. Set `APP_SECRET` to a unique long random string in `.env`. Changing it later makes stored camera credential ciphertext unreadable and invalidates tokens.
5. Run `./scripts/migrate.sh`. `alembic current` from `backend/` reports applied revision.
6. Optional demo seed: set `DEMO_ADMIN_PASSWORD` in the shell and run `.venv/bin/python scripts/seed_demo.py`. Seed records are tagged `DEMO DATA`; existing user/site records are not overwritten.
7. Add YOLO weights under `models/weights/`, install the optional Ultralytics/PyTorch stack if required, then start with `./scripts/start_linux.sh`. It launches Uvicorn and Vite and opens the SPA when `xdg-open` exists.
8. Open `http://127.0.0.1:5173`. API docs: `http://127.0.0.1:8000/docs`. Stop with `./scripts/stop_linux.sh`; logs are in `data/logs/`.

Camera device permissions vary by distribution. Check `/dev/video*` permissions and ensure no other process exclusively owns the device. RTSP latency, codecs, authentication, and stream limits depend on the camera/network. Start with a single camera and low inference frequency on CPU.
