# Linux Installation

Supported baseline: Fedora Workstation or Ubuntu 22.04+ (or another modern Linux distribution) with Python 3.10+ (verified on Fedora 45 with Python 3.15.2), Node.js 20+ (verified on Node v22), PostgreSQL 14+, FFmpeg/FFprobe with an H.264 encoder (`libx264` or `libopenh264`) and AAC support, and a working local camera stack if using USB webcams.

---

## 1. Prerequisites & Base Setup

1. Install Python 3, `venv`, Node.js/npm, PostgreSQL (or Docker Compose), and FFmpeg/FFprobe via your package manager (`dnf` / `apt`). Confirm `ffmpeg` and `ffprobe` are on the `PATH` seen by the backend.
2. Clone or navigate into the project directory and run the setup script:
   ```bash
   cd ~/VIMAS
   ./scripts/setup_linux.sh
   ```
   This creates `.venv`, installs `backend/requirements.txt`, copies `.env.example` to `.env` if missing, installs `frontend/` npm packages, and runs `scripts/check_environment.py`.
3. Configure PostgreSQL and `.env`:
   - **Docker Compose option:** Set `POSTGRES_PASSWORD` and matching `DATABASE_URL` in `.env`, then run `docker compose up -d postgres` (binds strictly to `127.0.0.1:5432`).
   - **Native PostgreSQL option:** Create the `vimas` database and role, and set `DATABASE_URL=postgresql+psycopg://USER:PASSWORD@localhost:5432/vimas`.
4. Set `APP_SECRET` in `.env` to a unique long random value. Changing `APP_SECRET` later invalidates signed bearer tokens and makes previously encrypted camera/recorder credentials unreadable.
5. Apply all 12 Alembic database migrations (head `a93d4e7c2b15`):
   ```bash
   ./scripts/migrate.sh
   ```
   Verify with `(cd backend && ../.venv/bin/alembic current)`.
6. *(Optional)* Seed tagged demo records (`DEMO DATA`; never overwrites existing users/sites):
   ```bash
   DEMO_ADMIN_PASSWORD="ChooseAStrongPassword123!" .venv/bin/python scripts/seed_demo.py
   ```

---

## 2. AI Model Weights & Isolated CPU Inference Runtimes

VIMAS supports simultaneous **General Object Detection** (`models/weights/yolo26n.pt`) and **Fire & Smoke Detection** (`models/weights/fire_smoke_yolo26n_fp32_640.onnx`) on CPU-only hosts.

- **If your main `.venv` uses Python 3.10–3.12:** You may install `ultralytics` (CPU PyTorch) and `onnxruntime` directly, or isolate them in dedicated virtual environments.
- **If your main `.venv` uses Python 3.13–3.15 (e.g., Fedora 45 Python 3.15.2):** Keep `.venv` clean and configure dedicated Python 3.12 CPU worker environments in `.env`:
  - `ONNX_PYTHON_EXECUTABLE=/home/<user>/.venvs/vimas-phase5e-bench/bin/python` (`onnxruntime` CPU + `opencv-python-headless` + `numpy`)
  - `YOLO_PYTHON_EXECUTABLE=/home/<user>/.venvs/vimas-yolo-cpu/bin/python` (`torch` CPU + `ultralytics==8.4.225`)
  - Recommended CPU-bounded defaults for 2-core machines: `ANALYSIS_WORKER_CONCURRENCY=1`, `ONNX_INTRA_OP_THREADS=2`, `ONNX_INTER_OP_THREADS=1`, `ANALYSIS_DEFAULT_SAMPLING_FPS=2.0`.

See [YOLO & ONNX Model Management](07-yolo-model-management.md) and [Video Analysis Platform](VIDEO_ANALYSIS_PLATFORM.md) for checksum verification and registration steps.

---

## 3. Starting & Stopping VIMAS

```bash
# Start FastAPI backend (http://127.0.0.1:8000) and Vite SPA (http://127.0.0.1:5173)
./scripts/start_linux.sh

# Stop running services cleanly
./scripts/stop_linux.sh
```

- **Frontend SPA:** `http://127.0.0.1:5173` (lands on the isolated Sign In / Create Account screen; first registered account becomes the initial Administrator).
- **Interactive API Docs (Swagger):** `http://127.0.0.1:8000/docs`.
- **Logs:** `data/logs/`.

---

## 4. Camera & Hardware Notes

- For local USB webcams, verify `/dev/video*` device permissions (membership in the `video` group) and ensure no other process holds exclusive access.
- For IP/RTSP/ONVIF cameras and NVR/DVR devices, confirm network reachability and valid credentials before testing connections under **Sites & Cameras** or **Camera Connectivity**. Start with 1–2 streams at conservative frame rates on CPU-only hosts.
