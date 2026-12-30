# Windows Installation

Supported baseline: Windows 10 or Windows 11 (64-bit) with Python 3.10+, Node.js 20+ LTS, PostgreSQL 14+ (native or Docker Desktop), FFmpeg/FFprobe with an H.264 encoder (`libx264` or `libopenh264`) and AAC support, and current camera drivers. The backend runs natively on the host so it can access local files, webcams, and LAN RTSP/ONVIF cameras.

---

## 1. Prerequisites & Base Setup

1. Install Python (enable the `py` launcher and add to `PATH`), Node.js LTS/npm, PostgreSQL (or Docker Desktop), and FFmpeg/FFprobe (add the FFmpeg `bin` directory to your system `PATH`).
2. Open PowerShell in the project folder and run:
   ```powershell
   cd VIMAS
   .\scripts\setup_windows.ps1
   ```
   This creates `.venv`, installs `backend\requirements.txt`, copies `.env.example` to `.env` if absent, installs `frontend` npm dependencies, and runs environment diagnostics.
3. Configure PostgreSQL and `.env`:
   - **Docker Desktop option:** Update `POSTGRES_PASSWORD` and matching `DATABASE_URL` in `.env`, then run `docker compose up -d postgres`.
   - **Native PostgreSQL option:** Create the `vimas` database/role and configure `DATABASE_URL=postgresql+psycopg://USER:PASSWORD@localhost:5432/vimas`.
4. Set a unique, long random `APP_SECRET` in `.env` and keep `.env` private. Signed bearer tokens and Fernet-encrypted camera/recorder credentials depend on it.
5. Apply all 12 Alembic migrations (head `a93d4e7c2b15`):
   ```powershell
   .\scripts\migrate.ps1
   ```
6. *(Optional)* Seed tagged demo records (`DEMO DATA`):
   ```powershell
   $env:DEMO_ADMIN_PASSWORD = "ChooseAStrongPassword123!"
   .\.venv\Scripts\python.exe scripts\seed_demo.py
   ```

---

## 2. AI Model Weights & CPU Inference Runtimes

1. Place compatible local model weights inside `models\weights\`:
   - General detector (`role="general"`): `models\weights\yolo26n.pt`
   - Fire & Smoke detector (`role="fire_smoke"`): `models\weights\fire_smoke_yolo26n_fp32_640.onnx`
2. Ensure compatible CPU inference packages are available—either in `.venv` (Python 3.10–3.12) or in isolated Python 3.12 worker environments referenced by `YOLO_PYTHON_EXECUTABLE` (PyTorch CPU + `ultralytics==8.4.225`) and `ONNX_PYTHON_EXECUTABLE` (`onnxruntime` CPU + `opencv-python-headless` + `numpy`) in `.env`.
3. Recommended CPU defaults in `.env`: `ANALYSIS_WORKER_CONCURRENCY=1`, `ONNX_INTRA_OP_THREADS=2`, `ONNX_INTER_OP_THREADS=1`, `ANALYSIS_DEFAULT_SAMPLING_FPS=2.0`.

See [YOLO & ONNX Model Management](07-yolo-model-management.md) for registration and verification details.

---

## 3. Starting & Stopping VIMAS

```powershell
# Launch FastAPI (http://127.0.0.1:8000) and Vite SPA (http://127.0.0.1:5173)
.\scripts\start_windows.ps1

# Stop services
.\scripts\stop_windows.ps1
```

- **Frontend SPA:** `http://127.0.0.1:5173` (isolated Sign In / Create Account screen; the first registered account becomes the initial Administrator).
- **API Documentation:** `http://127.0.0.1:8000/docs`.

---

## 4. Camera & Port Notes

- Webcam access requires Windows Camera privacy permissions enabled for desktop applications and no conflicting app locking the device.
- RTSP/ONVIF connection tests open the configured endpoint and verify actual stream/device responses; physical camera compatibility must be verified on your local hardware and LAN.
- If ports `8000` or `5173` are occupied, update the launcher script and `frontend/vite.config.ts` proxy together.
