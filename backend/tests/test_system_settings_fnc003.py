"""Regression tests for VIMAS-AUD-FNC-003 (Typed System Settings API & Live Runtime Wiring).

Verifies:
1. Strict admin RBAC on BOTH ``GET /api/settings`` and ``PUT /api/settings`` (403 for
   operator/viewer, 401 for unauthenticated), while ``GET /api/system/preferences`` is
   readable by any authenticated user and exposes only non-sensitive site/appearance defaults.
2. Fresh DB ``GET /api/settings`` returns all 5 populated sections (``site``, ``inference``,
   ``recording``, ``appearance``, ``vehicle_intelligence``) plus structured ``schema``
   descriptors covering every editable field.
3. Strict Pydantic validation (``extra="forbid"``) rejects unknown keys, invalid IANA
   timezones, invalid locales, unsupported themes, and out-of-range numeric bounds with 422,
   while preserving Phase 0 VehicleDINO 403 containment and recording ``settings.updated`` in
   ``audit_logs``.
4. Every one of the 5 setting groups drives real backend runtime behavior:
   - ``site.default_timezone`` -> F06 ``/api/search/parse`` and F07 ``/api/reports/dashboard``
   - ``inference`` -> ``GET /api/analysis/config`` & ``monitoring_service._runtime_inference_cfg``
   - ``recording`` -> ``monitoring_service._runtime_recording_cfg``, ``GET /api/security/logs``,
     and ``prune_expired_security_logs``
   - ``appearance`` -> ``GET /api/system/preferences`` & ``GET /api/search/meta`` locale fallback
   - ``vehicle_intelligence`` -> ``resolve_vehicle_retention_days`` & live monitoring sync
5. Frontend ``Settings.tsx`` renders all 5 nested sections without the old scalar-only dead end.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import select

from app.core.config import settings
from app.database.models import AuditLog
from app.database.session import get_db
from app.services.monitoring.manager import monitoring_service
from app.services.security_logs import prune_expired_security_logs, resolve_vehicle_retention_days
from app.services.system_settings import EDITABLE_SETTING_SECTIONS

ADMIN_PW = "Fnc003Admin!Pass#2026"
OP_PW = "Fnc003Oper!Pass#2026"
VIEWER_PW = "Fnc003View!Pass#2026"


def _auth_headers(client, *, email: str, name: str, password: str, role: str, admin_headers=None) -> dict[str, str]:
    reg = client.post(
        "/api/auth/register",
        headers=admin_headers or {},
        json={"name": name, "email": email, "password": password, "role": role},
    )
    assert reg.status_code in (200, 201), reg.text
    token = reg.json().get("access_token")
    if not token:
        login = client.post("/api/auth/login", json={"email": email, "password": password})
        assert login.status_code == 200, login.text
        token = login.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_settings_rbac_and_public_preferences(client):
    assert client.get("/api/settings").status_code == 401
    assert client.put("/api/settings", json={"site": {"name": "X"}}).status_code == 401
    assert client.get("/api/system/preferences").status_code == 401

    admin_h = _auth_headers(client, email="fnc003-admin@example.com", name="Admin", password=ADMIN_PW, role="admin")
    op_h = _auth_headers(
        client, email="fnc003-op@example.com", name="Operator", password=OP_PW, role="operator", admin_headers=admin_h
    )
    viewer_h = _auth_headers(
        client, email="fnc003-view@example.com", name="Viewer", password=VIEWER_PW, role="viewer", admin_headers=admin_h
    )

    for non_admin in (op_h, viewer_h):
        assert client.get("/api/settings", headers=non_admin).status_code == 403
        assert client.put("/api/settings", headers=non_admin, json={"site": {"name": "Hack"}}).status_code == 403
        prefs = client.get("/api/system/preferences", headers=non_admin)
        assert prefs.status_code == 200, prefs.text
        body = prefs.json()
        assert set(body.keys()) == {"site", "appearance"}
        assert "vehicle_intelligence" not in body


def test_settings_schema_validation_and_partial_merge(client, monkeypatch):
    monkeypatch.setattr(settings, "enable_experimental_vehicledino", False)
    admin_h = _auth_headers(client, email="fnc003-val@example.com", name="AdminVal", password=ADMIN_PW, role="admin")

    # Fresh DB GET returns all 5 populated sections + complete schema metadata
    r_get = client.get("/api/settings", headers=admin_h)
    assert r_get.status_code == 200, r_get.text
    body = r_get.json()
    for section in EDITABLE_SETTING_SECTIONS:
        assert isinstance(body.get(section), dict) and len(body[section]) > 0
    schema = body.get("schema")
    assert isinstance(schema, list) and len(schema) >= 18
    schema_sections = {item["section"] for item in schema}
    assert schema_sections == set(EDITABLE_SETTING_SECTIONS)
    for section in EDITABLE_SETTING_SECTIONS:
        described_keys = {item["key"] for item in schema if item["section"] == section}
        assert described_keys == set(body[section].keys())

    # Reject invalid inputs with 422
    bad_payloads = [
        {"unknown_section": {"foo": 1}},
        {"site": {"unknown_key": "x"}},
        {"site": {"default_timezone": "Mars/Olympus_Mons"}},
        {"site": {"name": "   "}},
        {"inference": {"confidence_threshold": 5.0}},
        {"inference": {"frame_interval": 0.0}},
        {"recording": {"retention_days": 0}},
        {"recording": {"pre_event_seconds": 999}},
        {"appearance": {"default_locale": "fr"}},
        {"appearance": {"default_theme_id": "nonexistent-theme"}},
        {"vehicle_intelligence": {"min_crop_width": 8}},
        {"vehicle_intelligence": {"ocr_model": "invalid-ocr"}},
    ]
    for bad in bad_payloads:
        resp = client.put("/api/settings", headers=admin_h, json=bad)
        assert resp.status_code == 422, f"Expected 422 for {bad}, got {resp.status_code}: {resp.text}"

    # VehicleDINO Phase 0 containment still returns 403
    r_dino = client.put(
        "/api/settings",
        headers=admin_h,
        json={"vehicle_intelligence": {"make_model_enabled": True}},
    )
    assert r_dino.status_code == 403

    # Partial update merges cleanly without wiping sibling fields and records audit log
    r_upd1 = client.put(
        "/api/settings",
        headers=admin_h,
        json={"site": {"name": "Dar HQ", "default_timezone": "Africa/Nairobi"}},
    )
    assert r_upd1.status_code == 200, r_upd1.text
    assert r_upd1.json()["site"] == {"name": "Dar HQ", "default_timezone": "Africa/Nairobi"}

    r_upd2 = client.put("/api/settings", headers=admin_h, json={"site": {"name": "Dar HQ North"}})
    assert r_upd2.status_code == 200
    assert r_upd2.json()["site"] == {"name": "Dar HQ North", "default_timezone": "Africa/Nairobi"}

    db_gen = client.app.dependency_overrides[get_db]()
    db = next(db_gen)
    try:
        logs = db.scalars(
            select(AuditLog).where(AuditLog.action == "settings.updated")
        ).all()
        assert len(logs) >= 2
    finally:
        db_gen.close()


def test_all_five_setting_groups_drive_real_runtime_consumers(client, monkeypatch):
    monkeypatch.setattr(settings, "enable_experimental_vehicledino", False)
    admin_h = _auth_headers(client, email="fnc003-rt@example.com", name="AdminRT", password=ADMIN_PW, role="admin")

    # Save concrete custom values across all 5 sections
    save_resp = client.put(
        "/api/settings",
        headers=admin_h,
        json={
            "site": {
                "name": "Mwanza Depot",
                "default_timezone": "Africa/Nairobi",
            },
            "inference": {
                "confidence_threshold": 0.55,
                "frame_interval": 2.5,
                "fire_smoke_enabled": False,
                "fire_smoke_interval": 6.0,
                "analysis_default_sampling_fps": 4.0,
            },
            "recording": {
                "pre_event_seconds": 12,
                "post_event_seconds": 20,
                "retention_days": 30,
            },
            "appearance": {
                "default_locale": "sw",
                "default_theme_id": "midnight-aurora",
            },
            "vehicle_intelligence": {
                "enabled": True,
                "anpr_enabled": True,
                "ocr_model": "cct-xs-v2-global-model",
                "attributes_enabled": False,
                "min_crop_width": 96,
                "retention_days": 14,
            },
        },
    )
    assert save_resp.status_code == 200, save_resp.text

    # 1. SITE -> F06 /api/search/parse & F07 /api/reports/dashboard honor persisted default_timezone when omitted
    ref_iso = "2026-12-14T10:00:00+00:00"
    r_parse = client.post(
        "/api/search/parse",
        headers=admin_h,
        json={"query_text": "Show fire events yesterday", "reference_time": ref_iso},
    )
    assert r_parse.status_code == 200, r_parse.text
    assert r_parse.json()["filters"]["timezone_name"] == "Africa/Nairobi"

    # Explicit timezone_name still overrides the site default
    r_parse_utc = client.post(
        "/api/search/parse",
        headers=admin_h,
        json={"query_text": "Show fire events yesterday", "timezone_name": "UTC", "reference_time": ref_iso},
    )
    assert r_parse_utc.status_code == 200
    assert r_parse_utc.json()["filters"]["timezone_name"] == "UTC"

    r_dash = client.post(
        "/api/reports/dashboard",
        headers=admin_h,
        json={"preset": "today", "reference_time": ref_iso},
    )
    assert r_dash.status_code == 200, r_dash.text
    assert r_dash.json()["period"]["timezone_name"] == "Africa/Nairobi"

    # 2. INFERENCE -> /api/analysis/config & MonitoringService runtime snapshot
    r_acfg = client.get("/api/analysis/config", headers=admin_h)
    assert r_acfg.status_code == 200, r_acfg.text
    assert r_acfg.json()["default_sampling_fps"] == 4.0
    assert r_acfg.json()["default_confidence_threshold"] == 0.55
    assert monitoring_service._runtime_inference_cfg["frame_interval"] == 2.5
    assert monitoring_service._runtime_inference_cfg["fire_smoke_enabled"] is False
    assert monitoring_service._runtime_inference_cfg["fire_smoke_interval"] == 6.0

    # 3. RECORDING -> MonitoringService clip window & Security Logs retention/pruning
    assert monitoring_service._runtime_recording_cfg["pre_event_seconds"] == 12
    assert monitoring_service._runtime_recording_cfg["post_event_seconds"] == 20

    db_gen = client.app.dependency_overrides[get_db]()
    db = next(db_gen)
    try:
        # Insert an audit row 45 days old: retained under old hardcoded 90d, pruned under configured 30d!
        old_entry = AuditLog(
            action="test.retention.probe",
            entity_type="probe",
            entity_id="old-45d",
            details={},
            created_at=datetime.now(timezone.utc) - timedelta(days=45),
        )
        db.add(old_entry)
        db.commit()
        old_id = old_entry.id

        deleted_audit, _ = prune_expired_security_logs(db)
        db.commit()
        assert deleted_audit >= 1
        assert db.get(AuditLog, old_id) is None
        assert resolve_vehicle_retention_days(db) == 14
    finally:
        db_gen.close()

    r_logs = client.get("/api/security/logs", headers=admin_h)
    assert r_logs.status_code == 200, r_logs.text
    assert r_logs.json()["retention_days"] == 30

    # 4. APPEARANCE -> /api/system/preferences & /api/search/meta fallback locale
    r_prefs = client.get("/api/system/preferences", headers=admin_h)
    assert r_prefs.status_code == 200, r_prefs.text
    assert r_prefs.json()["site"]["name"] == "Mwanza Depot"
    assert r_prefs.json()["appearance"] == {
        "default_locale": "sw",
        "default_theme_id": "midnight-aurora",
    }

    r_smeta = client.get("/api/search/meta", headers=admin_h)
    assert r_smeta.status_code == 200, r_smeta.text
    examples = r_smeta.json().get("supported_nl_examples", [])
    assert any("Onyesha" in ex for ex in examples), f"Expected Swahili examples, got {examples}"

    # 5. VEHICLE_INTELLIGENCE -> propagated immediately to MonitoringService
    vi_status = monitoring_service.status()["vehicle_intelligence"]
    assert vi_status["ocr_model"] == "cct-xs-v2-global-model"
    assert vi_status["attributes_enabled"] is False
    assert vi_status["make_model_enabled"] is False


def test_frontend_settings_view_edits_nested_sections():
    repo_root = Path(__file__).resolve().parents[2]
    src = (repo_root / "frontend" / "src" / "views" / "Settings.tsx").read_text(encoding="utf-8")
    assert "No editable settings returned" not in src
    for section in EDITABLE_SETTING_SECTIONS:
        assert f"'{section}'" in src, f"Missing nested section {section!r} in Settings.tsx"
    assert "settings-section-" in src
    assert "api.saveSettings" in src
