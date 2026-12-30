"""Phase 0 Immediate AI Containment & Provenance Tests (VIMAS-AUD-AI-001 through AI-005).

Verifies:
1. ``ENABLE_EXPERIMENTAL_VEHICLEDINO`` defaults to ``False`` and hard-gates VehicleDINO
   make/model estimation OFF across:
   - ``POST /api/vehicles/worker/reload`` (403 when ``make_model_enabled=True``)
   - ``POST /api/monitoring/vehicle-intelligence`` (403 when ``make_model_enabled=True``)
   - ``PUT /api/settings`` (403 when ``vehicle_intelligence.make_model_enabled=True``)
   - ``POST /api/analysis`` (403 when ``enable_vehicle_make_model=True``)
   - ``POST /api/analysis/batch`` (403 when ``enable_vehicle_make_model=True``)
2. Runtime & pipeline defense-in-depth:
   - ``VehicleIntelligenceSession`` refuses to pass ``--enable-make-model`` and forces
     ``run_make_model=False`` when ``enable_experimental_vehicledino=False``, even if
     called directly in Python.
   - ``enrich_frame_vehicles()`` forces ``run_make_model=False`` regardless of caller
     config when ``enable_experimental_vehicledino=False``.
   - Explicit opt-in (``enable_experimental_vehicledino=True``) permits enabling make/model.
3. Explicit ``UNVALIDATED_PROTOTYPE`` provenance metadata is returned by:
   - ``GET /api/models``
   - ``GET /api/vehicles/meta``
   - ``GET /api/monitoring``
   - ``GET /api/analysis/config``
"""

from __future__ import annotations

import io
import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from app.core.ai_containment import (
    FIRE_SMOKE_PROVENANCE_NOTICE,
    GENERAL_MODEL_PROVENANCE_NOTICE,
    UNVALIDATED_PROTOTYPE_STATUS,
    VEHICLEDINO_DISABLED_NOTICE,
    is_vehicledino_allowed,
    resolve_effective_make_model_enabled,
)
from app.core.config import settings
from app.database.models import ModelConfig
from app.database.session import get_db
from app.services.ai.vehicle_runtime import VehicleIntelligenceSession
from app.services.vehicles.consensus import TrackVehicleConsensusAccumulator
from app.services.vehicles.pipeline import enrich_frame_vehicles

ADMIN_PW = "AiPhase0Admin!Pass#2026"


def _login_admin(client) -> dict[str, str]:
    reg = client.post(
        "/api/auth/register",
        json={
            "name": "AI Containment Admin",
            "email": "ai-containment-admin@example.com",
            "password": ADMIN_PW,
            "role": "admin",
        },
    )
    if reg.status_code in (200, 201):
        token = reg.json()["access_token"]
        return {"Authorization": f"Bearer {token}"}
    login = client.post(
        "/api/auth/login",
        json={"email": "ai-containment-admin@example.com", "password": ADMIN_PW},
    )
    assert login.status_code == 200, login.text
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


def test_default_policy_blocks_vehicledino():
    assert settings.enable_experimental_vehicledino is False
    assert is_vehicledino_allowed() is False
    assert resolve_effective_make_model_enabled(True) is False
    assert resolve_effective_make_model_enabled(False) is False
    assert resolve_effective_make_model_enabled(None) is False


def test_all_api_endpoints_reject_vehicledino_enable_by_default(client, monkeypatch):
    monkeypatch.setattr(settings, "enable_experimental_vehicledino", False)
    headers = _login_admin(client)

    # 1. F11 worker reload
    r_reload = client.post(
        "/api/vehicles/worker/reload",
        headers=headers,
        json={"make_model_enabled": True, "anpr_enabled": True, "attributes_enabled": True},
    )
    assert r_reload.status_code == 403, r_reload.text
    assert "ENABLE_EXPERIMENTAL_VEHICLEDINO" in r_reload.json()["detail"]

    # 2. Live monitoring vehicle intelligence config
    r_mon = client.post(
        "/api/monitoring/vehicle-intelligence",
        headers=headers,
        json={"enabled": True, "make_model_enabled": True},
    )
    assert r_mon.status_code == 403, r_mon.text
    assert "ENABLE_EXPERIMENTAL_VEHICLEDINO" in r_mon.json()["detail"]

    # 3. System settings PUT
    r_set = client.put(
        "/api/settings",
        headers=headers,
        json={"vehicle_intelligence": {"enabled": True, "make_model_enabled": True}},
    )
    assert r_set.status_code == 403, r_set.text
    assert "ENABLE_EXPERIMENTAL_VEHICLEDINO" in r_set.json()["detail"]

    # 4. Single-video analysis POST
    r_single = client.post(
        "/api/analysis",
        headers=headers,
        files={"file": ("clip.mp4", io.BytesIO(b"not-a-real-mp4"), "video/mp4")},
        data={"enable_vehicle_intelligence": "true", "enable_vehicle_make_model": "true"},
    )
    assert r_single.status_code == 403, r_single.text
    assert "ENABLE_EXPERIMENTAL_VEHICLEDINO" in r_single.json()["detail"]

    # 5. Batch analysis POST
    r_batch = client.post(
        "/api/analysis/batch",
        headers=headers,
        files=[("files", ("clip.mp4", io.BytesIO(b"not-a-real-mp4"), "video/mp4"))],
        data={"enable_vehicle_intelligence": "true", "enable_vehicle_make_model": "true"},
    )
    assert r_batch.status_code == 403, r_batch.text
    assert "ENABLE_EXPERIMENTAL_VEHICLEDINO" in r_batch.json()["detail"]


def test_runtime_and_pipeline_hard_gate_vehicledino_off(monkeypatch):
    monkeypatch.setattr(settings, "enable_experimental_vehicledino", False)

    session = VehicleIntelligenceSession()
    assert session._make_model_enabled is False

    # Even if configure() is called directly in Python with make_model_enabled=True,
    # it must remain False and expose the containment policy flags.
    monkeypatch.setattr(session, "_start_worker_locked", lambda: False)
    status = session.configure(make_model_enabled=True)
    assert status["config"]["make_model_enabled"] is False
    assert status["config"]["vehicledino_policy_enabled"] is False
    assert status["config"]["vehicledino_disabled_reason"] == VEHICLEDINO_DISABLED_NOTICE

    # Verify _start_worker_locked NEVER passes --enable-make-model when gated off,
    # even if _make_model_enabled were forcibly mutated in memory.
    captured_cmd: list[str] = []

    class _FakeProc:
        def __init__(self, cmd):
            captured_cmd.extend(cmd)
            self.stdin = io.StringIO()
            self.stdout = io.StringIO(
                json.dumps({"ok": True, "active_provider": "CPUExecutionProvider", "stages": {}})
                + "\n"
                + json.dumps({"ok": True, "results": [{}], "batch_latency_ms": {}})
                + "\n"
            )
            self.stderr = io.StringIO("")

        def poll(self):
            return None

        def terminate(self):
            return None

        def wait(self, timeout=None):
            return 0

    session2 = VehicleIntelligenceSession()
    session2._make_model_enabled = True  # simulate stale/tampered in-memory flag
    monkeypatch.setattr(session2, "_resolve_python", lambda: Path("/usr/bin/python3"))
    monkeypatch.setattr("app.services.ai.vehicle_runtime.subprocess.Popen", lambda cmd, **kw: _FakeProc(cmd))
    crop = np.zeros((64, 96, 3), dtype=np.uint8)
    session2.infer_vehicle_crops(
        [crop],
        run_anpr=True,
        run_attributes=True,
        run_make_model=True,
    )
    assert "--enable-make-model" not in captured_cmd
    written_line = session2._proc.stdin.getvalue().strip()  # type: ignore[union-attr]
    sent_payload = json.loads(written_line)
    assert sent_payload["run_make_model"] is False

    # Verify pipeline helper also hard-gates run_make_model=False.
    captured_pipeline: dict = {}

    def _fake_infer(crops, *, run_anpr=None, run_attributes=None, run_make_model=None, ocr_model=None):
        captured_pipeline["run_make_model"] = run_make_model
        return [{} for _ in crops]

    monkeypatch.setattr(
        "app.services.vehicles.pipeline.vehicle_intelligence_session.infer_vehicle_crops",
        _fake_infer,
    )
    frame = np.zeros((240, 320, 3), dtype=np.uint8)
    dets = [
        {
            "class_name": "car",
            "confidence": 0.9,
            "bbox": {"x1": 20, "y1": 20, "x2": 200, "y2": 180},
        }
    ]
    enrich_frame_vehicles(
        frame,
        dets,
        accumulator=TrackVehicleConsensusAccumulator(),
        config={"enabled": True, "anpr_enabled": True, "attributes_enabled": True, "make_model_enabled": True},
        frame_index=0,
    )
    assert captured_pipeline["run_make_model"] is False


def test_explicit_opt_in_allows_vehicledino(monkeypatch):
    monkeypatch.setattr(settings, "enable_experimental_vehicledino", True)
    assert is_vehicledino_allowed() is True
    assert resolve_effective_make_model_enabled(True) is True
    assert resolve_effective_make_model_enabled(False) is False

    session = VehicleIntelligenceSession()
    monkeypatch.setattr(session, "_start_worker_locked", lambda: False)
    status = session.configure(make_model_enabled=True)
    assert status["config"]["make_model_enabled"] is True
    assert status["config"]["vehicledino_policy_enabled"] is True
    assert status["config"]["vehicledino_disabled_reason"] is None


def test_unvalidated_prototype_provenance_present_on_all_ai_endpoints(client, monkeypatch):
    monkeypatch.setattr(settings, "enable_experimental_vehicledino", False)
    headers = _login_admin(client)

    # Seed one fire_smoke and one general model row in the isolated test DB
    db_gen = client.app.dependency_overrides[get_db]()
    db = next(db_gen)
    try:
        db.add(
            ModelConfig(
                name="Fire/Smoke Test ONNX",
                role="fire_smoke",
                weights_path="/tmp/nonexistent-fire.onnx",
                confidence=0.35,
                iou=0.45,
                image_size=640,
                device="cpu",
                is_active=True,
            )
        )
        db.add(
            ModelConfig(
                name="General Test ONNX",
                role="general",
                weights_path="/tmp/nonexistent-general.onnx",
                confidence=0.35,
                iou=0.45,
                image_size=640,
                device="cpu",
                is_active=True,
            )
        )
        db.commit()
    finally:
        db_gen.close()

    # 1. GET /api/models
    r_models = client.get("/api/models", headers=headers)
    assert r_models.status_code == 200, r_models.text
    raw_models = r_models.json()
    models = raw_models if isinstance(raw_models, list) else raw_models.get("models", [])
    assert isinstance(models, list) and len(models) >= 2
    by_role = {m["role"]: m for m in models}
    assert by_role["fire_smoke"]["provenance_banner"] == FIRE_SMOKE_PROVENANCE_NOTICE
    assert by_role["general"]["provenance_banner"] == GENERAL_MODEL_PROVENANCE_NOTICE
    for m in models:
        assert m["validation_status"] == UNVALIDATED_PROTOTYPE_STATUS
        assert m["certified_for_life_safety"] is False
        assert m["human_verification_mandatory"] is True
        assert UNVALIDATED_PROTOTYPE_STATUS in m["provenance_banner"]

    # 2. GET /api/vehicles/meta
    r_vmeta = client.get("/api/vehicles/meta", headers=headers)
    assert r_vmeta.status_code == 200, r_vmeta.text
    vmeta = r_vmeta.json()
    assert vmeta["validation_status"] == UNVALIDATED_PROTOTYPE_STATUS
    assert vmeta["certified_for_life_safety"] is False
    assert vmeta["human_verification_mandatory"] is True
    assert UNVALIDATED_PROTOTYPE_STATUS in vmeta["anpr_provenance_notice"]
    assert vmeta["vehicledino_enabled_by_policy"] is False
    assert vmeta["vehicledino_disabled_notice"] == VEHICLEDINO_DISABLED_NOTICE

    # 3. GET /api/monitoring
    r_mon = client.get("/api/monitoring", headers=headers)
    assert r_mon.status_code == 200, r_mon.text
    mon = r_mon.json()
    prov = mon["ai_provenance"]
    assert prov["validation_status"] == UNVALIDATED_PROTOTYPE_STATUS
    assert prov["certified_for_life_safety"] is False
    assert prov["human_verification_mandatory"] is True
    assert prov["vehicledino_enabled_by_policy"] is False
    assert UNVALIDATED_PROTOTYPE_STATUS in prov["fire_smoke_notice"]
    assert UNVALIDATED_PROTOTYPE_STATUS in prov["anpr_notice"]

    # 4. GET /api/analysis/config
    r_acfg = client.get("/api/analysis/config", headers=headers)
    assert r_acfg.status_code == 200, r_acfg.text
    acfg = r_acfg.json()
    aprov = acfg["ai_provenance"]
    assert aprov["validation_status"] == UNVALIDATED_PROTOTYPE_STATUS
    assert aprov["certified_for_life_safety"] is False
    assert aprov["human_verification_mandatory"] is True
    assert aprov["vehicledino_enabled_by_policy"] is False
    assert UNVALIDATED_PROTOTYPE_STATUS in aprov["fire_smoke_notice"]
    assert UNVALIDATED_PROTOTYPE_STATUS in aprov["anpr_notice"]

    # 5. GET /api/settings reports make_model_enabled=False under containment
    r_set = client.get("/api/settings", headers=headers)
    assert r_set.status_code == 200, r_set.text
    assert r_set.json()["vehicle_intelligence"]["make_model_enabled"] is False


def test_frontend_containment_banner_wired_into_all_ai_views():
    repo_root = Path(__file__).resolve().parents[2]
    banner_file = repo_root / "frontend" / "src" / "components" / "AiProvenanceBanner.tsx"
    assert banner_file.is_file()
    banner_src = banner_file.read_text(encoding="utf-8")
    assert "UNVALIDATED_PROTOTYPE" in banner_src
    assert 'role="status"' in banner_src

    for rel in (
        "frontend/src/views/LiveMonitor.tsx",
        "frontend/src/views/VideoAnalysis.tsx",
        "frontend/src/views/VehicleSightings.tsx",
    ):
        text = (repo_root / rel).read_text(encoding="utf-8")
        assert "AiProvenanceBanner" in text, f"Missing AiProvenanceBanner in {rel}"
        assert "vehicledino_enabled_by_policy" in text, f"Missing VehicleDINO gate in {rel}"
