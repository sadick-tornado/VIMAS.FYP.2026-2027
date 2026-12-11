# Windows installation

Use Windows 10/11 with Python 3.10+, Node.js 20+, PostgreSQL 14+, FFmpeg/FFprobe with an H.264 encoder (`libx264` or `libopenh264`) and AAC support, and current camera drivers. The backend runs natively so it can access host cameras and local files.

1. Install Python (enable the `py` launcher), Node.js LTS/npm, PostgreSQL, and FFmpeg with FFprobe. Add the FFmpeg `bin` directory to the PATH available to the backend. For PostgreSQL via Docker, install Docker Desktop and use the Compose service.
2. Open PowerShell in the project folder and run `scripts\setup_windows.ps1`. It creates `.venv`, installs backend dependencies, copies `.env.example` if needed, installs frontend packages, and runs environment checks.
3. Configure PostgreSQL. Compose option: update `POSTGRES_PASSWORD` and `DATABASE_URL`, then run `docker compose up -d postgres`. Native option: create the `vimas` database/role and put its connection URL in `.env`.
4. Set a long random `APP_SECRET`; keep `.env` private. Credential encryption and bearer-token signing depend on it.
5. Run `scripts\migrate.ps1`. Optionally set `$env:DEMO_ADMIN_PASSWORD` and run `.venv\Scripts\python.exe scripts\seed_demo.py`.
6. Place compatible YOLO weights in `models\weights\`; install the optional Ultralytics package and supported PyTorch runtime if real inference is needed.
7. Run `scripts\start_windows.ps1`; browse to `http://127.0.0.1:5173` (API docs at `http://127.0.0.1:8000/docs`). Stop using `scripts\stop_windows.ps1`.

Camera access depends on Windows privacy settings, device permissions, codecs, and drivers. An RTSP connection test must open the stream and read a frame; no successful physical camera test is claimed unless you run one on your hardware. If ports 8000 or 5173 are occupied, change the launcher configuration and Vite proxy together.
