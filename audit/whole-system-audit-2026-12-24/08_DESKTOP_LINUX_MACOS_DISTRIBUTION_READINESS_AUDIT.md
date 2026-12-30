# VIMAS Desktop Product & Linux / macOS Distribution Readiness Audit

> **Mandatory Audit Area (Section 11):** This report evaluates the actual current form of VIMAS against the stated goal of distributing it as installable desktop software for **Linux** and **macOS** end users who have never used the development repository. No packaging or installer implementation is proposed.

---

## 1. Actual Current Application Form (`VIMAS-AUD-DST-001`)

VIMAS is **not** an installable desktop application. Direct inspection of the repository confirms:
- **Zero desktop shell exists:** No Electron, Tauri, Qt/PyQt, PySide, GTK/WebKitGTK, Neutralino, PyInstaller, Briefcase, or PWA manifest exists anywhere in the repository.
- **Multi-process locally hosted browser SPA:** Running VIMAS requires (1) an external PostgreSQL server (`127.0.0.1:5432`), (2) `uvicorn` serving FastAPI (`127.0.0.1:8000`, Python `3.15.2`), (3) Vite **development server** (`npm run dev` on `:5173`, Node `v22.23.4`) proxying `/api` and `/api/ws` to `:8000`, (4) an external web browser (`xdg-open`), (5) system `ffmpeg`/`ffprobe`, and (6) **three separate external Python `3.12.16` virtual environments** under `/home/sadickgalole/.venvs/` (`vimas-yolo-cpu`, `vimas-phase5e-bench`, `vimas-vehicle-ai`).
- **No static frontend serving & hardcoded proxy path:** `backend/app/main.py` (458 lines) never mounts `frontend/dist` via `StaticFiles`. Meanwhile, `frontend/src/services/api.ts:888` hardcodes `const API_BASE = '/api'` with zero `VITE_API_BASE` or runtime IPC override — meaning opening built `frontend/dist/index.html` directly or inside a `file://` / `tauri://` / `app://` webview breaks every API and WebSocket call.

---

## 2. Manual Dependencies Required by an End User Today (`VIMAS-AUD-DST-002`, `DST-006`)

A non-developer attempting to run VIMAS on a clean machine must manually install, configure, and coordinate all of the following:

| Dependency / Asset | Current Requirement / Footprints | Failure Mode on Clean Machine |
|---|---|---|
| **Python 3.15 + Python 3.12 (dual interpreters)** | Backend `.venv` runs Python `3.15.2` (`372 MiB`); AI workers require Python `3.12.16` (`vimas-yolo-cpu` `1.6 GiB` + `vimas-vehicle-ai` `563 MiB` + `vimas-phase5e-bench` `326 MiB` = **`~2.85 GiB`** total) [SRC-024] | `backend/app/core/config.py:20-23` hardcodes `/home/sadickgalole/.venvs/...` and `/home/sadickgalole/datasets/...`; `setup_linux.sh` creates none of the 3 AI venvs |
| **Undeclared Python Packages** | `PyYAML` (unconditionally imported at app boot via `main.py:21 → connectivity.py:32 → bulk_import.py:31`) and `numpy` (imported in 13 backend modules) | **Clean `pip install -r backend/requirements.txt` crashes immediately on startup (`ModuleNotFoundError: No module named 'yaml'`)** |
| **Node.js 22.6+ & npm** | `frontend/` (`123 MiB` incl. `node_modules`) | Docs falsely claim Node 20+ LTS (`README.md:82`), yet `--experimental-strip-types` requires Node `22.6+`; `start_linux.sh` launches Vite dev server (`npm run dev`) |
| **PostgreSQL Server (External Daemon)** | `docker-compose.yml` uses `postgres:16-alpine`; host runs `PostgreSQL 18.3` [SRC-025] | Must manually install/start PostgreSQL, create role/DB, align mismatched passwords (`vimas` vs `vimas-local-change-me`), and run `alembic upgrade head`; no embedded DB lifecycle (`initdb`, port management, `pg_upgrade`) |
| **FFmpeg & FFprobe** | System `/usr/bin/ffmpeg` & `ffprobe` (`9.0.3` on host) | Not installed or checked by `setup_linux.sh`; video upload/preview/F03/F09 fail without them |
| **AI Model Weights (`~169 MiB` across 2 locations)** | `models/weights/` (`yolo26n.pt` 5.3M, `fire_smoke_yolo26n_fp32_640.onnx` 9.4M, OpenVINO 2.4M, VehicleDINO 139M) **plus** `~/.cache/open-image-models/` (7.4M) & `~/.cache/fast-plate-ocr/` (8.2M) | Not bundled in Git; `FastALPR`/`FastPlateOCR` download from GitHub at runtime if `~/.cache/` is absent (`PRV-004`); `models/weights/vehicle_intelligence/manifest.json` hardcodes `/home/sadickgalole/VIMAS/...` |
| **`.env` & Secrets** | Manual copy/edit of `.env.example` | `setup_linux.sh` copies `.env.example` whose 56-char placeholder `APP_SECRET` bypasses production & vault checks (`SEC-006`); `.env.example` omits all F03/F09/F11/worker variables; UI displays wrong env name `VIMAS_DEVICE_CREDENTIAL_KEY` (`UX-004`) |

---

## 3. Linux Distribution Readiness Audit (`VIMAS-AUD-DST-004`) [SRC-023]

| Linux Packaging / Runtime Dimension | Observed Evidence in VIMAS | Blocker / Gap Status |
|---|---|---|
| **Package Formats (`.AppImage`, `.deb`, `.rpm`, Flatpak)** | **Zero** packaging specs, AppDir manifests, `debian/`, `.spec`, or Flatpak YAML files exist in the repo. | **CONFIRMED BLOCKER** |
| **glibc ABI & Distro Portability** | Built/tested exclusively on Fedora 45 (bleeding-edge kernel `7.3.8`, GCC 16, Python `3.15.2`, FFmpeg `9.0.3`, PG `18.3`). Per AppImage/Linux ABI rules [SRC-023], binaries built on newer glibc fail (`GLIBC_X.XX not found`) on older Ubuntu LTS / Debian Stable / RHEL hosts. Zero Ubuntu/Debian/clean-Fedora tests exist. | **CONFIRMED BLOCKER / UNVERIFIED** |
| **x86_64 vs ARM64 Linux** | Only `x86_64` tested; `vimas-yolo-cpu` includes `nvidia-ml-py` and both `opencv-python` + `opencv-python-headless` (`5.1.0.95`), while `.venv` has `4.14.0.94`; zero ARM64 Linux wheel/binary verification. | **UNVERIFIED BLOCKER** |
| **XDG Base Directory & Writable Install Paths** | Writes `./data/` (uploads, logs, lockfile `f09_health_worker.lock`), `.vimas-*.pid`, and `.env` inside the application root directory (`config.py:17`, `start_linux.sh:8-9`). Fails under read-only `/usr`, `/opt`, AppImage mountpoints, or Flatpak sandboxes; ignores `$XDG_CONFIG_HOME`, `$XDG_DATA_HOME`, `$XDG_CACHE_HOME` [SRC-023]. | **CONFIRMED BLOCKER** |
| **Desktop Integration & Portals** | Zero `.desktop` entry, zero application icons, zero MIME handlers, zero systemd user/system service units, zero Flatpak `xdg-desktop-portal` camera/file integration [SRC-023]. OpenCV in `.venv` reports `GStreamer: NO` and `V4L` absent in build summary. | **CONFIRMED BLOCKER** |
| **FFmpeg / Codec Licensing & Packaging** | Host FFmpeg `9.0.3` is compiled with `--enable-gpl --enable-version3 --enable-libx264 --enable-libx265 --enable-libfdk-aac` [SRC-021]. Bundling a GPLv3+/nonfree FFmpeg conflicts with closed/permissive distribution; relying on distro FFmpeg breaks H.264 transcoding (`analysis/media.py`) on Fedora/Debian stock repos without RPM Fusion/restricted codecs. | **CONFIRMED BLOCKER (`DST-003`)** |
| **SELinux / AppArmor / Firewall / Local Ports** | Hardcodes port `8000` (`start_linux.sh:10`) and `5173`; `package.json` & `vite.config.ts` bind `0.0.0.0`; zero SELinux policy or AppArmor profile testing; local `.env` permissions are `0644` and `scripts/ai/__pycache__` & `frontend/tests/` are `0777`. | **CONFIRMED GAP (`SEC-007`, `SEC-015`, `DST-008`)** |
| **Offline Install, Upgrade, Uninstall & Data Removal** | Cannot install or run first-time F11/Google Fonts offline (`PRV-004`); zero installer, upgrade, rollback, or uninstall mechanism. | **CONFIRMED BLOCKER (`DST-007`)** |

---

## 4. macOS Distribution Readiness Audit (`VIMAS-AUD-DST-005`) [SRC-022]

> **Verification Status:** **100% NOT VERIFIED on macOS hardware or macOS CI runner.** A Linux checkout provides zero evidence of macOS compatibility.

| macOS Distribution Requirement [SRC-022] | Current VIMAS Evidence | Blocker / Verification Status |
|---|---|---|
| **macOS Scripts, Docs & Bundle (`.app` / `.dmg` / `.pkg`)** | Zero macOS installation docs, zero `setup_macos.sh`/`start_macos.sh`/`stop_macos.sh`, zero `.app` bundle, `Info.plist`, `.dmg`, or `.pkg` tooling. `start_linux.sh:11` invokes Linux-only `xdg-open`. | **CONFIRMED BLOCKER** |
| **Intel (`x86_64`) & Apple Silicon (`arm64`) Universal Binaries** | Zero macOS builds; bundling 4 Python runtimes + PyTorch + ONNX Runtime + OpenVINO + OpenCV + FFmpeg + PostgreSQL across `x86_64` and `arm64` is untested. OpenVINO supports Apple Silicon CPU natively on macOS 12.6+ but **not** Intel GPU/NPU [SRC-026]. `system_info.py:32-55,256-278` handles only Linux and Windows (no `Darwin` OS version, CPU fallback, or Apple Metal/GPU reporting). | **CONFIRMED BLOCKER / NOT VERIFIED** |
| **Code Signing (Developer ID), Hardened Runtime & Notarization** | Zero Apple Developer ID certificates, zero `codesign`/Hardened Runtime entitlements (required for Python/JIT/unsigned libraries/child processes like `ffmpeg` & `postgres`), zero `xcrun notarytool` stapling workflow. Unsigned downloads are blocked by macOS Gatekeeper [SRC-022]. | **CONFIRMED BLOCKER** |
| **App Translocation & Quarantine Attributes** | VIMAS resolves `ROOT = Path(__file__).resolve().parents[3]` (`config.py:7`) and writes `./data/`, `.env`, and PID files inside `ROOT`. Under macOS Gatekeeper App Translocation (read-only randomized path), relative writes to `./data/` or sibling `.venvs/` fail immediately [SRC-022]. | **CONFIRMED BLOCKER** |
| **macOS Privacy Permissions & Local Network Privacy** | Zero `Info.plist` usage descriptions (`NSCameraUsageDescription`, `NSLocalNetworkUsageDescription` required on modern macOS for ONVIF/RTSP/UDP WS-Discovery on LAN) [SRC-022]. Zero sandbox entitlement analysis for spawning `postgres`/`ffmpeg`/Python child workers. | **CONFIRMED BLOCKER** |
| **macOS Directories, Launch Agents, Updates & Uninstall** | Ignores `~/Library/Application Support/`, `~/Library/Caches/`, `~/Library/Logs/`; zero `launchd` plist; zero Sparkle/signed update channel; zero uninstall/data-cleanup workflow. | **CONFIRMED BLOCKER** |

---

## 5. Licensing, Redistribution & Supply-Chain Blockers (`VIMAS-AUD-DST-003`, `DST-007`)

1. **Non-Distributable `LICENSE` (`LICENSE:1-3`):** Explicitly grants **no license** for redistribution or deployment and disclaims rights to third-party weights, fonts, or packages.
2. **AGPL-3.0 Network Copyleft (`ultralytics`, `yolo26n.pt`, `fire_smoke_yolo26n_fp32_640.onnx`) [SRC-020]:** Both `ultralytics 8.4.225` and the ONNX embedded metadata declare AGPL-3.0, requiring full source disclosure under AGPL-3.0 for networked/distributed deployments unless an Ultralytics Enterprise License is obtained.
3. **GPLv3+ & Patent-Encumbered FFmpeg (`libx264`, `libx265`, `libfdk-aac`) [SRC-021]:** Host FFmpeg `9.0.3` is GPLv3+ and uses patent-encumbered H.264/H.265/AAC codecs; copyright compliance (LGPL/GPL) does not confer H.264/H.265 patent-pool clearance.
4. **Upstream Dataset Lineage Conflicts:** `fire_smoke_yolo26n_fp32_640.onnx` incorporates non-CC0 D-Fire subsets (HPWREN/FIgLib, FESB University of Split, FireNet); `VehicleDINO` was trained on CompCars (academic/non-commercial lineage) [SRC-028]; `open-image-models` YOLOv9 plate detector lineage is unaudited.
5. **Zero Release Engineering (`VIMAS-AUD-DST-007`):**
   - Zero CI/CD workflows (`.github/workflows/` absent).
   - Zero backend/frontend `Dockerfile`s (`docker-compose.yml` defines Postgres 16 only).
   - Zero Python lockfile (loose `>=` ranges in `requirements.txt` & `pyproject.toml`), zero SBOM (SPDX/CycloneDX) [SRC-011], zero `THIRD_PARTY_LICENSES`/`NOTICE`, zero `CHANGELOG.md`/release notes, zero signed release artifacts or integrity manifests, zero update/rollback mechanism.
   - Single-commit Git history (`25f3a12`) with **188 uncommitted/untracked entries** spanning the entire F01–F11 platform.

---

## 6. Desktop Security & End-User Lifecycle Failures (`VIMAS-AUD-DST-008`, `SEC-007`, `SEC-010`)

Walking through the 15-step end-user journey (Section 11.5) reveals failure at Step 1:
- **Steps 1–4 (Obtain, verify, install, launch without dev tools):** Blocked — no installer, no signatures, no desktop shell, missing `PyYAML` crashes fresh Python boot, hardcoded `/home/sadickgalole/...` paths break all AI workers, Windows crashes on `import fcntl`, macOS has zero support.
- **Steps 5–6 (First-run config & account):** Manual PostgreSQL setup + `.env` editing required; `setup_linux.sh` copies a publicly committed `APP_SECRET` that bypasses validation (`SEC-006`); first-user web registration is unauthenticated with TOCTOU auto-admin race (`SEC-009`).
- **Steps 7–10 (Site, camera, models, monitoring):** `POST /api/monitoring/start` unconditionally crashes (`FNC-001`); `Settings.tsx` cannot edit any setting (`FNC-003`); `FastALPR`/`FastPlateOCR` trigger unexpected GitHub downloads if `~/.cache/` is absent (`PRV-004`).
- **Steps 11–15 (Errors, updates, backup, restore, uninstall):**
  - `start_linux.sh` ignores `.env` `HOST`/`PORT`, launches Vite dev server (exposing CVE-2026-140097 if bound to `0.0.0.0`), overwrites PID files on double launch, runs without `nohup`, and reports success even when backend fails to start.
  - Starting a second backend instance (`data/logs/backend.log:1-16`) runs full `lifespan` DB pruning and job recovery *before* failing with `[Errno 98] address already in use`.
  - `stop_linux.sh` blindly kills whatever PID is stored in stale `.vimas-*.pid` files without checking process identity.
  - Backup docs omit `data/analysis/thumbnails` and `data/evidence/vehicles`; zero update, rollback, or uninstall flows exist.
