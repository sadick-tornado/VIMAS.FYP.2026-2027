# VIMAS — Vision-Based Intelligent Monitoring and Alert System

> **Primary Project Overview:** See [`README.md`](README.md) for the complete quick-start commands, architecture summary, test commands, and full documentation index.

VIMAS (**Vision-Based Intelligent Monitoring and Alert System**) is a local-first, CPU-efficient surveillance and video-forensics platform combining:

- **Simultaneous Multi-Model CPU AI Inference:** General Object Detection (`models/weights/yolo26n.pt`, 80 COCO classes) and Fire & Smoke Detection (`models/weights/fire_smoke_yolo26n_fp32_640.onnx`, FP32 static `640×640`, `10.77 images/s` on 2 CPU threads) running independently or together via isolated Python 3.12 CPU workers.
- **Persistent Multi-Model Video Analysis & Dual Uncropped Preview:** Batch uploads, read-only 87-video Phase 5F corpus import, PostgreSQL FIFO queue, FFprobe true PTS extraction, `MultiObjectVideoTracker`, and strict separation of `MODEL_PROPOSED` vs. `HUMAN_VERIFIED` reviews.
- **Platform Foundations F01–F10:** Site & Camera Inventory (`F01`), Unified Observations & Evidence (`F02`), RTSP/ONVIF/NVR/PTZ Connectivity (`F03`), Multi-Camera Wall & AI-Priority Sidebar (`F04`), Visual Polygon & Virtual-Line Spatial Analytics (`F05`), Bilingual English/Kiswahili Natural-Language Event Search (`F06`), Operational Reporting (`F07`), Object & Track Intelligence (`F08`), Camera Health Monitoring (`F09`), and Operator Incident & Case Management (`F10`).
- **Desktop HCI Compliance, 28 Themes, Visual Library & Bilingual `EN | SW` UI:** Isolated split-screen Login portal with 14 verified local `1280×720` WebP assets, 28 linear-gradient themes with live hover preview, instant `🌐 EN | SW` localization across UI, Help Center, and Event Search, `Ctrl+K` Command Palette, and explicit-verb confirmations (`0` browser `window.confirm()` calls).

## Current Verified Baseline

- **Database:** PostgreSQL 14+, **38 ORM tables**, **12 Alembic migrations** (single head `a93d4e7c2b15`).
- **Automated Tests:** **`149 passed, 1 skipped`** backend `pytest` + **`46 passed, 0 failed`** frontend Node.js unit tests + `0` TypeScript errors.
- **Key Docs:** [README](README.md) · [System Architecture](docs/02-system-architecture.md) · [Database & Migrations](docs/09-database-and-migrations.md) · [API Reference](docs/10-api-reference.md) · [Testing & Limitations](docs/11-testing-and-limitations.md) · [Bilingual EN/SW Guide](docs/BILINGUAL_I18N_AND_SWAHILI_SEARCH.md) · [HCI Evaluation](docs/HCI_USABILITY_EVALUATION.md)
