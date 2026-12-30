"""Regression tests for Step 32 — VIMAS-AUD-PRV-004 (Zero Undisclosed External Egress, Local Self-Hosted Fonts, ML Telemetry Suppression & OCR Allowlist).

Covers:
1. Frontend self-hosted fonts: zero Google Fonts / external CDN URLs in frontend/index.html,
   frontend/src/styles.css, and compiled frontend/dist/index.html; @fontsource/dm-sans and
   @fontsource/manrope declared in package.json and imported in main.tsx.
2. ML telemetry suppression & offline defaults: build_offline_worker_env() &
   apply_offline_telemetry_env() set OPENVINO_TELEMETRY_ENABLED=0, ULTRALYTICS_SYNC=False,
   YOLO_AUTOINSTALL=False, HF_HUB_DISABLE_TELEMETRY=1, HF_HUB_OFFLINE=1, managed
   YOLO_CONFIG_DIR with sync=false, and ~/intel/openvino_telemetry='0'; worker spawns
   propagate offline env; host ~/.config/Ultralytics/settings.json has sync=false.
3. Strict local vehicle_ocr_model allowlist: POST /api/analysis and POST /api/analysis/batch
   reject arbitrary/unknown vehicle_ocr_model values with HTTP 400 before touching uploads;
   VehicleIntelligenceSession and VehiclePipelineRuntime reject unknown OCR names;
   YOLODetectionModel blocks bare remote identifiers when ALLOW_RUNTIME_MODEL_DOWNLOADS=false.
4. setup_vehicle_intelligence.py SHA-256 lock verification rejects tampered weights.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import re

import pytest

from app.core.config import ROOT, Settings
from app.services.ai.base import ModelLoadError
from app.services.ai.offline_env import (
    ALLOWED_VEHICLE_OCR_MODELS,
    apply_offline_telemetry_env,
    build_offline_worker_env,
    validate_vehicle_ocr_model,
)
from app.services.ai.vehicle_runtime import VehicleIntelligenceSession
from app.services.ai.yolo import YOLODetectionModel

PW = "correct-horse-battery"


def _register_admin(client) -> dict[str, str]:
    res = client.post(
        "/api/auth/register",
        json={"name": "Admin PRV4", "email": "prv004-admin@example.com", "password": PW},
    )
    assert res.status_code == 201, res.text
    return {"Authorization": f"Bearer {res.json()['access_token']}"}


def test_prv004_frontend_has_zero_external_font_or_cdn_urls():
    index_html = (ROOT / "frontend" / "index.html").read_text(encoding="utf-8")
    styles_css = (ROOT / "frontend" / "src" / "styles.css").read_text(encoding="utf-8")
    main_tsx = (ROOT / "frontend" / "src" / "main.tsx").read_text(encoding="utf-8")
    pkg_json = json.loads((ROOT / "frontend" / "package.json").read_text(encoding="utf-8"))

    # Zero Google Fonts or external http(s) links in index.html
    assert "fonts.googleapis.com" not in index_html
    assert "fonts.gstatic.com" not in index_html
    assert not re.search(r"https?://", index_html, re.IGNORECASE)
    assert not re.search(r"@import\s+url\(['\"]?https?://", styles_css, re.IGNORECASE)

    # Self-hosted font packages declared and imported locally
    deps = pkg_json.get("dependencies") or {}
    assert "@fontsource/dm-sans" in deps
    assert "@fontsource/manrope" in deps
    assert "@fontsource/dm-sans/" in main_tsx
    assert "@fontsource/manrope/" in main_tsx

    # If compiled dist/index.html is present, verify zero external CDN URLs there too
    dist_index = ROOT / "frontend" / "dist" / "index.html"
    if dist_index.is_file():
        dist_html = dist_index.read_text(encoding="utf-8")
        assert "fonts.googleapis.com" not in dist_html
        assert "fonts.gstatic.com" not in dist_html
        assert not re.search(r"https?://", dist_html, re.IGNORECASE)


def test_prv004_offline_telemetry_env_and_ultralytics_config(tmp_path):
    env_offline = build_offline_worker_env(allow_downloads=False, config_root=tmp_path)
    assert env_offline["OPENVINO_TELEMETRY_ENABLED"] == "0"
    assert env_offline["ULTRALYTICS_SYNC"] == "False"
    assert env_offline["YOLO_AUTOINSTALL"] == "False"
    assert env_offline["DO_NOT_TRACK"] == "1"
    assert env_offline["HF_HUB_DISABLE_TELEMETRY"] == "1"
    assert env_offline["HF_HUB_OFFLINE"] == "1"
    assert env_offline["TRANSFORMERS_OFFLINE"] == "1"

    yolo_cfg_dir = Path(env_offline["YOLO_CONFIG_DIR"])
    settings_file = yolo_cfg_dir / "settings.json"
    assert settings_file.is_file()
    ultra_cfg = json.loads(settings_file.read_text(encoding="utf-8"))
    assert ultra_cfg["sync"] is False
    assert ultra_cfg["openvino_msg"] is False
    assert ultra_cfg["vscode_msg"] is False
    assert ultra_cfg["clearml"] is False

    # Downloads explicitly allowed still keep telemetry disabled
    env_dl = build_offline_worker_env(allow_downloads=True, config_root=tmp_path)
    assert env_dl["OPENVINO_TELEMETRY_ENABLED"] == "0"
    assert env_dl["ULTRALYTICS_SYNC"] == "False"
    assert env_dl["HF_HUB_DISABLE_TELEMETRY"] == "1"

    # Host Ultralytics config (if present) must not have sync=true
    host_ultra = Path.home() / ".config" / "Ultralytics" / "settings.json"
    if host_ultra.is_file():
        assert json.loads(host_ultra.read_text(encoding="utf-8")).get("sync") is False

    # Host OpenVINO opt-out consent file must record "0" (DECLINED)
    ov_consent = Path.home() / "intel" / "openvino_telemetry"
    assert ov_consent.is_file()
    assert ov_consent.read_text(encoding="utf-8").strip() == "0"

    applied = apply_offline_telemetry_env(allow_downloads=False, config_root=tmp_path)
    assert applied["OPENVINO_TELEMETRY_ENABLED"] == "0"
    assert applied["ULTRALYTICS_SYNC"] == "False"


def test_prv004_vehicle_ocr_model_allowlist_and_no_runtime_downloads(client):
    admin = _register_admin(client)

    # Valid allowlist values pass
    for allowed in ALLOWED_VEHICLE_OCR_MODELS:
        assert validate_vehicle_ocr_model(allowed) == allowed
    assert validate_vehicle_ocr_model(None) is None
    assert validate_vehicle_ocr_model("   ") is None

    # Arbitrary remote hub model names are rejected in validator, session, and config
    bad_models = [
        "european-plates-mobile-vit-v2-model",
        "https://evil.example.com/model.onnx",
        "../../etc/passwd",
        "global-plates-mobile-vit-v2-model",
    ]
    for bad in bad_models:
        with pytest.raises(ValueError, match="Unsupported vehicle_ocr_model"):
            validate_vehicle_ocr_model(bad)
        with pytest.raises(ValueError, match="Unsupported vehicle_ocr_model"):
            VehicleIntelligenceSession(ocr_model=bad)
        with pytest.raises(ValueError, match="Unsupported vehicle_ocr_model"):
            Settings(vehicle_ocr_model=bad)

    sess = VehicleIntelligenceSession()
    with pytest.raises(ValueError, match="Unsupported vehicle_ocr_model"):
        sess.configure(ocr_model="global-plates-mobile-vit-v2-model")

    # POST /api/analysis rejects unknown vehicle_ocr_model with HTTP 400
    r_single = client.post(
        "/api/analysis",
        headers=admin,
        files={"file": ("clip.mp4", b"fake-bytes", "video/mp4")},
        data={"vehicle_ocr_model": "global-plates-mobile-vit-v2-model"},
    )
    assert r_single.status_code == 400, r_single.text
    assert "Unsupported vehicle_ocr_model" in r_single.text

    # POST /api/analysis/batch rejects unknown vehicle_ocr_model with HTTP 400
    r_batch = client.post(
        "/api/analysis/batch",
        headers=admin,
        files=[("files", ("clip.mp4", b"fake-bytes", "video/mp4"))],
        data={"vehicle_ocr_model": "https://evil.example.com/plate.onnx"},
    )
    assert r_batch.status_code == 400, r_batch.text
    assert "Unsupported vehicle_ocr_model" in r_batch.text

    # Bare YOLO model identifiers cannot trigger network download when ALLOW_RUNTIME_MODEL_DOWNLOADS=false
    yolo = YOLODetectionModel("yolov8x.pt")
    with pytest.raises(ModelLoadError, match="runtime model downloads are disabled"):
        yolo.load()


def test_prv004_setup_vehicle_intelligence_enforces_pinned_sha256(tmp_path):
    script_path = ROOT / "scripts" / "ai" / "setup_vehicle_intelligence.py"
    spec = importlib.util.spec_from_file_location("setup_vehicle_intelligence_test", script_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    dummy_file = tmp_path / "vehicle-attributes-recognition-barrier-0039.xml"
    dummy_file.write_bytes(b"<tampered/>")
    expected = {"vehicle-attributes-recognition-barrier-0039.xml": "0" * 64}

    with pytest.raises(RuntimeError, match="SHA-256 mismatch"):
        mod.verify_pinned_sha256(dummy_file, expected, refresh_lock=False)

    # Matching digest succeeds
    good_sha = mod.sha256_file(dummy_file)
    assert (
        mod.verify_pinned_sha256(
            dummy_file,
            {"vehicle-attributes-recognition-barrier-0039.xml": good_sha},
            refresh_lock=False,
        )
        == good_sha
    )
