# Folder Structure and Responsibilities

Complete map of the VIMAS repository layout and the responsibility of every major module.

```text
VIMAS/
├── backend/
│   ├── alembic.ini
│   ├── pyproject.toml
│   ├── requirements.txt
│   ├── app/
│   │   ├── main.py                      # FastAPI app, CORS, lifespan startup/teardown, WS hub, 20 routers
│   │   ├── api/
│   │   │   ├── dependencies.py          # Auth, RBAC, and DB session dependencies
│   │   │   └── routes/                  # 20 REST / WebSocket route modules
│   │   │       ├── analysis.py          # Multi-model batch queue, wall query, contextual feed, thumbnails, video streams
│   │   │       ├── analytics.py         # F05 spatial regions, polygons/lines, job evaluation, spatial events
│   │   │       ├── auth.py              # Availability check, register, login, logout, current profile
│   │   │       ├── cameras.py           # Legacy direct camera CRUD, OpenCV test, status
│   │   │       ├── cases.py             # F10 incident cases, links, transitions, notes, activity
│   │   │       ├── connectivity.py      # F03 RTSP, ONVIF, PTZ, NVR/DVR, recording retrieval & Bulk Camera Import
│   │   │       ├── events.py            # Core event listing, detail, status updates, reviews, evidence streams
│   │   │       ├── health_monitoring.py # F09 camera/recorder health summary, history, checks, incidents, policy
│   │   │       ├── models.py            # Multi-role model registry (general + fire_smoke), load/unload/delete
│   │   │       ├── monitoring.py        # Live monitoring lifecycle, hot-swap models, context buffer, AI & ?raw=true MJPEG
│   │   │       ├── observations.py      # F02 canonical sources, detections, tracks, events, evidence, reviews, export
│   │   │       ├── reports.py           # F07 operational dashboard, report generation, bounded CSV export
│   │   │       ├── rules.py             # Legacy monitoring rules & zones CRUD
│   │   │       ├── search.py            # F06 structured & bilingual EN/SW natural-language event search
│   │   │       ├── security.py          # Admin RBAC roles, user management, 90-day audit/system logs
│   │   │       ├── sites.py             # F01 sites, installation profiles, areas, zones, camera inventory
│   │   │       ├── system.py            # Health check, host diagnostics, application settings
│   │   │       ├── tracks.py            # F08 track search, lifecycle stats, trajectories, image-space proximity
│   │   │       ├── vehicles.py          # F11 vehicle sightings, ANPR plates, watchlists, reviews & worker status
│   │   │       └── wall.py              # F04 camera wall inventory, stream capacity, AI-priority events + thumbnail URLs
│   │   ├── core/
│   │   │   ├── config.py                # Pydantic settings loaded from root .env
│   │   │   ├── permissions.py           # Role permission matrix (admin / operator / viewer + vehicles.read_full)
│   │   │   └── security.py              # scrypt hashing, HMAC bearer tokens, Fernet credential encryption
│   │   ├── database/
│   │   │   ├── base.py                  # SQLAlchemy DeclarativeBase
│   │   │   ├── session.py               # Engine & sessionmaker
│   │   │   └── models.py                # All 42 ORM entities (Core + Video Analysis + F01–F11)
│   │   └── services/                    # Modular domain service packages
│   │       ├── ai/                      # YOLO, FireSmokeDetector, ONNX/PT/Vehicle isolated workers, pro overlays
│   │       ├── analysis/                # FIFO VideoAnalysisService, Engine, Tracker, wall_query, contextual_feed, thumbnails
│   │       ├── analytics/               # F05 geometry validation, occupancy/entry/exit/line/dwell engine
│   │       ├── cameras/                 # OpenCV CameraSource, bounded CameraWorkerPool
│   │       ├── cases/                   # F10 IncidentCase workflow service & authorization
│   │       ├── connectivity/            # F03 RTSP/ONVIF/PTZ/recorders, StreamSessionManager, bulk_import
│   │       ├── events/                  # Event persistence & evidence path resolution
│   │       ├── health_monitoring/       # F09 background health evaluator, state transitions, incidents
│   │       ├── monitoring/              # Live MonitoringService (raw + AI frames, context ring buffer), F04 wall priority
│   │       ├── observations/            # F02 canonical observation ingestion, backfill, and v1 export
│   │       ├── reports/                 # F07 metric dictionary, DB aggregation engine, CSV renderer
│   │       ├── rules/                   # Schedule, polygon, line-crossing, proximity, and cooldown RuleEngine
│   │       ├── search/                  # F06 bilingual EN/SW NL parser, query builder, evidence availability resolver
│   │       ├── tracks/                  # F08 track lifecycle, trajectory SVG data, image-space proximity
│   │       ├── vehicles/                # F11 Tanzanian plate formatter/masking, watchlist matcher, retention pruning
│   │       ├── security_logs.py         # AuditLog & SystemLog writers + 90-day pruning
│   │       ├── site_registry.py         # F01 SiteType enum & site/area/zone/camera inventory service
│   │       └── system_info.py           # Host CPU/RAM/disk/runtime diagnostics
│   ├── migrations/
│   │   └── versions/                    # 13 sequential Alembic revisions (0001 -> 0013, head c41b9e2d8a73)
│   └── tests/                           # 33 pytest suites + conftest.py covering core, Phase 5A–5F, F01–F11, walls & thumbnails
├── frontend/
│   ├── index.html                       # Zero-FOUC inline boot loader, pre-paint theme hydration, non-blocking fonts
│   ├── package.json
│   ├── public/assets/vimas/             # Local visual & video library (14 WebP assets + 10 <=10s MP4 login showcase clips)
│   │   ├── login/                       # 12 environment WebP images (1280x720)
│   │   ├── scenarios/                   # 2 scenario WebP images (fire-smoke, entrance)
│   │   ├── videos/                      # 10 short MP4 showcase clips illustrating live VIMAS detections & alerts
│   │   └── sites/                       # Reserved for dedicated site cards (.gitkeep; manifests reuse verified imagery)
│   ├── src/
│   │   ├── main.tsx                     # Synchronous pre-render theme, accessibility & locale hydration + React mount
│   │   ├── App.tsx                      # Root auth gate, boot readiness coordination, chrome, shortcuts, persistent views
│   │   ├── styles.css                   # Complete 28-theme gradient system, walls, overlays, neon borders & boot sentinel
│   │   ├── components/                  # 14 shared UI, HCI, overlay, visual-asset, and i18n components
│   │   │   ├── CommandPalette.tsx       # Ctrl+K global navigation & action launcher
│   │   │   ├── ConfirmDialog.tsx        # Themed explicit-verb modal replacing all window.confirm() calls
│   │   │   ├── ContextualVideoOverlay.tsx # Portrait side-gutter scroll & landscape glass HUD commentary overlay
│   │   │   ├── Disclosure.tsx           # Progressive disclosure (Simple vs. Technical details)
│   │   │   ├── HelpDrawer.tsx           # Two-mode slide-over Help? guides & Help! recovery playbooks (EN/SW)
│   │   │   ├── I18nProvider.tsx         # Bilingual EN/SW React context + reversible DOM phrase translator
│   │   │   ├── LanguageSwitcher.tsx     # Visible EN | SW switcher pill (Login, Topbar, Account, Ctrl+K)
│   │   │   ├── LoginVisualCarousel.tsx  # Login video/image showcase carousel with circular countdown timer
│   │   │   ├── SiteTypeImageCard.tsx    # Site-type visual preview cards & list thumbnails
│   │   │   ├── ThemePicker.tsx          # 28 linear-gradient themes with instant cursor-hover live preview
│   │   │   ├── UnsavedChanges.tsx       # Route & beforeunload dirty-form guard
│   │   │   ├── VimasImage.tsx           # Explicit-aspect local image component with graceful fallback
│   │   │   ├── notifications.tsx        # Toast stack with Undo actions & Troubleshoot links
│   │   │   └── ui.tsx                   # Docked Topbar, SecondaryTopbar, monochrome-safe StatusBadge, Modals
│   │   ├── services/                    # 26 typed frontend domain, layout, readiness & API modules
│   │   │   ├── accessibilityPrefs.ts    # Text Size (100/110/120%) & High-Contrast Boost persistence
│   │   │   ├── analysisWallLayout.ts    # Slot-locked Multi-Video Analysis Wall layout, concurrency & saved sets
│   │   │   ├── api.ts                   # Typed REST/WS/media URL client (Accept-Language + Bearer token handling)
│   │   │   ├── audioFeedback.ts         # Optional zero-dependency Web Audio chimes
│   │   │   ├── bootReadiness.ts         # Real CSS sentinel, theme & computed layout readiness coordinator (Zero-FOUC)
│   │   │   ├── bulkImportHelpers.ts     # YAML/JSON/CSV bulk camera import format detection & error retry helpers
│   │   │   ├── caseHelpers.ts           # F10 status/priority/action helpers
│   │   │   ├── contextualOverlay.ts     # Orientation geometry & time-window selector for Contextual Video Overlay
│   │   │   ├── displayLabels.ts         # Human-readable labels hiding raw backend enums & internal codes
│   │   │   ├── errorMessages.ts         # Bilingual EN/SW error humanizer mapped to Help! playbooks
│   │   │   ├── healthHelpers.ts         # F09 health & recording availability badges
│   │   │   ├── helpTopics.ts            # 12 Help? guides + 6 Help! playbooks in English & Kiswahili
│   │   │   ├── i18n.ts                  # EN/SW language registry (690 exact phrases + regex rules)
│   │   │   ├── liveContextualFeed.ts    # Real-time WebSocket -> human-readable ContextualFeedResponse narrator
│   │   │   ├── reportHelpers.ts         # F07 chart scaling, duration formatting, F06 handoff helpers
│   │   │   ├── seamlessWallLayout.ts    # Mixed portrait/landscape row packing & 0%-crop full-screen mosaic engine
│   │   │   ├── searchHelpers.ts         # F06 filter chips, NL spec roundtrip, evidence availability labels
│   │   │   ├── shortcuts.ts             # Global & multi-view-only (F) desktop keyboard shortcuts
│   │   │   ├── streamCoordinator.ts     # F04 ref-counted shared RTSP/MJPEG stream subscription manager
│   │   │   ├── themes.ts                # 28 linear-gradient theme definitions + pre-paint boot snapshot writer
│   │   │   ├── trackHelpers.ts          # F08 duration, continuity disclosures, trajectory SVG builder
│   │   │   ├── vehicleHelpers.ts        # F11 Tanzanian plate format badges, review states & appearance summaries
│   │   │   ├── visualAssets.ts          # Typed manifest for local WebP images, showcase MP4s & circular timer math
│   │   │   ├── wallDragDrop.ts          # Shared drag-and-drop payload serialization, distinct ID badges & thumb helpers
│   │   │   ├── wallLayout.ts            # F04 1/4/6/9/custom grid engine supporting live cameras & pinned critical videos
│   │   │   └── zoneGeometry.ts          # F05 normalized <-> letterboxed canvas math & polygon/line validation
│   │   └── views/                       # 22 feature views (incl. AnalysisVideoWall, BulkCameraImportPanel, VehicleSightings)
│   └── tests/                           # 20 Node.js automated test suites (86 unit tests)
├── models/weights/                      # Local model files (yolo26n.pt, fire_smoke_yolo26n_fp32_640.onnx, vehicle_intelligence/)
├── scripts/
│   ├── setup_linux.sh / setup_windows.ps1
│   ├── migrate.sh / migrate.ps1
│   ├── start_linux.sh / start_windows.ps1 / stop_linux.sh / stop_windows.ps1
│   ├── check_environment.py / seed_demo.py / generate_login_showcase_videos.py
│   └── ai/                              # Phase 5A–5F dataset prep, training, eval, ONNX export, CPU bench, video validation & F11 setup
├── notebooks/                           # 3 Google Colab notebooks (training, held-out eval, ONNX export & parity)
├── data/                                # Runtime artifacts (uploads, source_previews, analysis_output, analysis/thumbnails, evidence, logs)
└── docs/                                # Core guides, Phase 5A–5F reports, F01–F11 handovers, HCI, Visual Assets & Bilingual i18n docs
```

---

## Change-Coupling Guidelines

- **Database changes:** Update `backend/app/database/models.py`, create a new sequential Alembic migration from head `c41b9e2d8a73` under `backend/migrations/versions/` (never mutate applied revisions), and update `docs/09-database-and-migrations.md`.
- **API contract changes:** Update the route module under `backend/app/api/routes/`, its domain service, `frontend/src/services/api.ts`, and `docs/10-api-reference.md` together.
- **Stylesheet hygiene:** Always keep `:root { --vimas-styles-ready: 1; }` at the very end of `frontend/src/styles.css` and never add external `@import url(...)` rules inside `styles.css`.
- **Frontend UI & Localization:** Use shared components (`ConfirmDialog`, `StatusBadge`, `ContextualVideoOverlay`, `VimasImage`), register new UI strings in `frontend/src/services/i18n.ts` without duplicate keys, and run `typecheck`, `build`, and `node --test`.
