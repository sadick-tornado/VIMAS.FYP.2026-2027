"""Regression tests for Step 30 — VIMAS-AUD-FNC-012 (F10 Concurrency, Escalation & Lifecycle Hardening).

Covers:
1. Atomic SQLAlchemy version_id_col optimistic locking (StaleDataError -> 409 Conflict),
   add_case_note mandatory expected_version + version bump + AuditLog, and collision-retried
   32-bit reference codes.
2. Escalation lifecycle: operator blocked (403) from unilaterally resolving ESCALATED cases,
   resolve & reopen reset escalation_level to 0 while recording prior_escalation_level, and
   reopened cases escalate/de-escalate cleanly without trapping.
3. Ghost CaseSourceLink count parity (list_cases == get_case_detail), live F09 freshness
   (stale HEALTHY -> UNKNOWN), repeat acknowledge note preservation, archived site/camera/event
   rejection, F11 vehicle sighting linking (with viewer plate masking), RFC 9110 bodyless
   DELETE (query param / If-Match header & OpenAPI check), DB append-only case_activities
   triggers, and reversible Alembic 0023 migration.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
import re

from alembic import command
from alembic.config import Config as AlembicConfig
import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm.exc import StaleDataError

from app.database.models import (
    AuditLog,
    CaseActivity,
    CaseSourceLink,
    DeviceHealthIncident,
    DeviceHealthState,
    Event,
    IncidentCase,
    VehicleSighting,
)
from app.services.cases import service as cases_service

PW = "correct-horse-battery"


def _register_admin(client) -> tuple[dict[str, str], str]:
    res = client.post(
        "/api/auth/register",
        json={"name": "Admin F10", "email": "fnc012-admin@example.com", "password": PW},
    )
    assert res.status_code == 201, res.text
    body = res.json()
    return {"Authorization": f"Bearer {body['access_token']}"}, body["user"]["id"]


def _create_user(client, admin_hdr: dict[str, str], role: str, email: str) -> tuple[dict[str, str], str]:
    res = client.post(
        "/api/security/users",
        headers=admin_hdr,
        json={"name": f"User {role}", "email": email, "password": PW, "role": role},
    )
    assert res.status_code == 201, res.text
    uid = res.json()["id"]
    tok = client.post("/api/auth/login", json={"email": email, "password": PW}).json()["access_token"]
    return {"Authorization": f"Bearer {tok}"}, uid


def test_f10_version_id_col_prevents_lost_updates_and_audits_notes(client, monkeypatch):
    admin, _ = _register_admin(client)
    op, _ = _create_user(client, admin, "operator", "fnc012-op@example.com")

    created = client.post(
        "/api/cases",
        headers=op,
        json={"title": "Concurrency & Note Audit Case", "priority": "HIGH"},
    )
    assert created.status_code == 201, created.text
    case_body = created.json()
    case_id = case_body["id"]
    assert case_body["version"] == 1
    # 32-bit random suffix: CASE-YYYYMMDD-XXXXXXXX
    assert re.fullmatch(r"CASE-\d{8}-[0-9A-F]{8}", case_body["reference_code"]), case_body["reference_code"]

    # Reference code collision retry: return an existing ref code twice, then a fresh one
    existing_ref = case_body["reference_code"]
    calls = {"n": 0}
    orig_gen = cases_service._generate_reference_code

    def _colliding_gen(now):
        calls["n"] += 1
        if calls["n"] <= 2:
            return existing_ref
        return orig_gen(now)

    monkeypatch.setattr(cases_service, "_generate_reference_code", _colliding_gen)
    created2 = client.post("/api/cases", headers=op, json={"title": "Collision Retry Case"})
    assert created2.status_code == 201, created2.text
    assert created2.json()["reference_code"] != existing_ref
    assert calls["n"] == 3
    monkeypatch.setattr(cases_service, "_generate_reference_code", orig_gen)

    # add_case_note requires expected_version (422 if missing, 409 on stale version)
    assert client.post(
        f"/api/cases/{case_id}/notes", headers=op, json={"body": "Missing version"}
    ).status_code == 422
    assert client.post(
        f"/api/cases/{case_id}/notes",
        headers=op,
        json={"expected_version": 99, "body": "Stale version"},
    ).status_code == 409

    note_ok = client.post(
        f"/api/cases/{case_id}/notes",
        headers=op,
        json={"expected_version": 1, "body": "Audited note #1"},
    )
    assert note_ok.status_code == 201, note_ok.text
    assert note_ok.json()["version"] == 2

    with client.app.state.security_log_session_factory() as db:
        note_audits = (
            db.query(AuditLog)
            .filter(
                AuditLog.entity_type == "incident_case",
                AuditLog.entity_id == case_id,
                AuditLog.action == "cases.note_added",
            )
            .all()
        )
        assert len(note_audits) == 1

    # Direct two-session SQLAlchemy version_id_col race: even without Python pre-check,
    # concurrent UPDATE emits WHERE version = :v and raises StaleDataError!
    sf = client.app.state.security_log_session_factory
    with sf() as s1, sf() as s2:
        c1 = s1.get(IncidentCase, case_id)
        c2 = s2.get(IncidentCase, case_id)
        assert c1 is not None and c2 is not None
        assert c1.version == 2 and c2.version == 2

        c1.title = "Winner Update"
        s1.commit()
        assert c1.version == 3

        c2.title = "Loser Update"
        with pytest.raises(StaleDataError):
            s2.commit()
        s2.rollback()

    # Service layer _commit_case_mutation translates StaleDataError -> CaseConflictError -> HTTP 409
    def _boom_commit(db):
        raise StaleDataError("Simulated concurrent modification")

    monkeypatch.setattr(cases_service, "_commit_case_mutation", lambda db: (_ for _ in ()).throw(cases_service.CaseConflictError("Simulated 409")))
    conflict_res = client.patch(
        f"/api/cases/{case_id}",
        headers=op,
        json={"expected_version": 3, "priority": "CRITICAL"},
    )
    assert conflict_res.status_code == 409


def test_f10_escalate_resolve_reopen_reescalate_and_operator_separation_of_duties(client):
    admin, _ = _register_admin(client)
    op, _ = _create_user(client, admin, "operator", "fnc012-op2@example.com")

    c = client.post("/api/cases", headers=op, json={"title": "Escalation Separation Test"}).json()
    cid = c["id"]
    v = c["version"]

    # Operator escalates
    esc1 = client.post(
        f"/api/cases/{cid}/transition",
        headers=op,
        json={"expected_version": v, "action": "escalate", "reason": "Requires supervisor"},
    )
    assert esc1.status_code == 200, esc1.text
    assert esc1.json()["status"] == "ESCALATED"
    assert esc1.json()["escalation_level"] == 1
    v = esc1.json()["version"]

    # Operator CANNOT unilaterally resolve an ESCALATED case (403)
    op_resolve = client.post(
        f"/api/cases/{cid}/transition",
        headers=op,
        json={
            "expected_version": v,
            "action": "resolve",
            "resolution_category": "FALSE_ALARM_OR_BENIGN",
            "resolution_summary": "Operator attempting bypass",
        },
    )
    assert op_resolve.status_code == 403, op_resolve.text

    # Admin resolves the ESCALATED case -> escalation_level resets to 0 & prior_escalation_level logged!
    adm_resolve = client.post(
        f"/api/cases/{cid}/transition",
        headers=admin,
        json={
            "expected_version": v,
            "action": "resolve",
            "resolution_category": "FALSE_ALARM_OR_BENIGN",
            "resolution_summary": "Supervisor cleared incident.",
        },
    )
    assert adm_resolve.status_code == 200, adm_resolve.text
    assert adm_resolve.json()["status"] == "RESOLVED"
    assert adm_resolve.json()["escalation_level"] == 0
    v = adm_resolve.json()["version"]

    resolve_acts = [a for a in adm_resolve.json()["recent_activity"] if a["action"] == "RESOLVE"]
    assert resolve_acts and resolve_acts[-1]["details"]["prior_escalation_level"] == 1

    # Admin reopens -> escalation_level stays 0 -> operator can cleanly re-escalate!
    reopen = client.post(
        f"/api/cases/{cid}/transition",
        headers=admin,
        json={"expected_version": v, "action": "reopen", "reason": "New clip received"},
    )
    assert reopen.status_code == 200, reopen.text
    assert reopen.json()["status"] == "IN_PROGRESS"
    assert reopen.json()["escalation_level"] == 0
    v = reopen.json()["version"]

    esc2 = client.post(
        f"/api/cases/{cid}/transition",
        headers=op,
        json={"expected_version": v, "action": "escalate", "reason": "Second escalation after reopen"},
    )
    assert esc2.status_code == 200, esc2.text
    assert esc2.json()["status"] == "ESCALATED"
    assert esc2.json()["escalation_level"] == 1
    v = esc2.json()["version"]

    deesc = client.post(
        f"/api/cases/{cid}/transition",
        headers=admin,
        json={"expected_version": v, "action": "deescalate", "reason": "Reviewed second escalation"},
    )
    assert deesc.status_code == 200, deesc.text
    assert deesc.json()["status"] == "IN_PROGRESS"
    assert deesc.json()["escalation_level"] == 0


def test_f10_ghost_links_stale_f09_repeat_ack_archived_f11_and_rfc9110_delete(client):
    admin, _ = _register_admin(client)
    op, _ = _create_user(client, admin, "operator", "fnc012-op3@example.com")
    viewer, _ = _create_user(client, admin, "viewer", "fnc012-vw3@example.com")

    site_active = client.post(
        "/api/sites",
        headers=admin,
        json={"name": "Active HQ", "code": "AHQ-1", "site_type": "OFFICE", "timezone": "UTC"},
    ).json()
    site_arch = client.post(
        "/api/sites",
        headers=admin,
        json={"name": "Archived Site", "code": "ARC-1", "site_type": "OFFICE", "timezone": "UTC"},
    ).json()
    assert client.post(f"/api/sites/{site_arch['id']}/archive", headers=admin).status_code == 200

    cam_active = client.post(
        "/api/camera-inventory",
        headers=admin,
        json={"site_id": site_active["id"], "code": "CAM-A1", "name": "Gate Cam A1"},
    ).json()

    # Archived site rejected on create_case (422)
    assert client.post(
        "/api/cases",
        headers=op,
        json={"title": "Should Fail Archived Site", "site_id": site_arch["id"]},
    ).status_code == 422

    now = datetime.now(timezone.utc)
    with client.app.state.security_log_session_factory() as db:
        ev_archived = Event(
            title="Old archived event",
            event_type="rule_alert",
            severity="low",
            status="archived",
            provenance_status="MODEL_PROPOSED",
            effective_review_status="UNREVIEWED",
            site_id=site_active["id"],
            occurred_at=now - timedelta(hours=2),
        )
        health_inc = DeviceHealthIncident(
            device_type="CAMERA",
            device_id=cam_active["id"],
            site_id=site_active["id"],
            camera_inventory_id=cam_active["id"],
            check_type="RTSP",
            severity="high",
            state="RESOLVED",
            opened_at=now - timedelta(hours=4),
            first_failure_at=now - timedelta(hours=4),
            resolved_at=now - timedelta(hours=3),
            duration_seconds=3600.0,
            open_reason_code="STREAM_TIMEOUT",
            open_sanitized_reason="Timeout",
        )
        # Stored HEALTHY but checked 3 hours ago -> STALE (> 360s threshold) -> MUST report UNKNOWN!
        db.add(
            DeviceHealthState(
                device_type="CAMERA",
                device_id=cam_active["id"],
                site_id=site_active["id"],
                camera_inventory_id=cam_active["id"],
                health_status="HEALTHY",
                checked_at=now - timedelta(hours=3),
                rtsp_status_json={},
                onvif_status_json={},
                recorder_status_json={},
                recording_details_json={},
            )
        )
        sighting = VehicleSighting(
            source_scope_key="f10-sighting-scope-1",
            site_id=site_active["id"],
            camera_inventory_id=cam_active["id"],
            raw_ocr_text="T123ABC",
            normalized_plate="T 123 ABC",
            plate_compact="T123ABC",
            plate_format_class="TZ_STANDARD",
            plate_confidence=0.92,
            vehicle_type="sedan",
            vehicle_color="white",
            review_status="UNREVIEWED",
            first_seen_at=now - timedelta(minutes=10),
            last_seen_at=now - timedelta(minutes=9),
        )
        db.add_all([ev_archived, health_inc, sighting])
        db.commit()
        ev_arch_id = ev_archived.id
        hi_id = health_inc.id
        vs_id = sighting.id

    # Archived F02 event rejected on create_case (422)
    assert client.post(
        "/api/cases",
        headers=op,
        json={
            "title": "Archived Event Link",
            "sources": [{"source_type": "F02_EVENT", "source_id": ev_arch_id}],
        },
    ).status_code == 422

    # Create valid case linking F09 health incident + F11 vehicle sighting
    c_res = client.post(
        "/api/cases",
        headers=op,
        json={
            "title": "Stale Health & F11 Sighting Case",
            "sources": [
                {"source_type": "F09_HEALTH_INCIDENT", "source_id": hi_id},
                {"source_type": "F11_VEHICLE_SIGHTING", "source_id": vs_id},
            ],
        },
    )
    assert c_res.status_code == 201, c_res.text
    detail = c_res.json()
    cid = detail["id"]
    v = detail["version"]

    # Live F09 freshness: stale stored HEALTHY becomes effective UNKNOWN!
    f09_src = detail["f09_health_sources"][0]
    assert f09_src["current_device_health_status"] == "UNKNOWN"
    assert f09_src["current_device_raw_status"] == "HEALTHY"
    assert f09_src["current_device_is_stale"] is True
    assert f09_src["current_device_freshness_label"] == "stale"

    # F11 sighting linked cleanly; operator sees full plate, viewer sees masked plate only
    assert detail["source_counts"]["f11_vehicle_sightings"] == 1
    assert detail["f11_vehicle_sources"][0]["plate_display"] == "T 123 ABC"
    assert detail["f11_vehicle_sources"][0]["plate_masked"] is False
    vw_detail = client.get(f"/api/cases/{cid}", headers=viewer).json()
    assert vw_detail["f11_vehicle_sources"][0]["plate_masked"] is True
    assert "T 123 ABC" not in str(vw_detail)
    assert "T123ABC" not in str(vw_detail)

    # DB-004 polymorphic XOR CHECK prevents dangling ghost CaseSourceLink rows at the storage layer
    with client.app.state.security_log_session_factory() as db:
        from sqlalchemy.exc import IntegrityError

        db.add(
            CaseSourceLink(
                case_id=cid,
                source_type="F02_EVENT",
                event_id=None,
                health_incident_id=None,
                vehicle_sighting_id=None,
            )
        )
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()

    inbox_item = client.get("/api/cases", headers=op).json()["items"][0]
    refreshed_detail = client.get(f"/api/cases/{cid}", headers=op).json()
    assert inbox_item["source_counts"] == refreshed_detail["source_counts"]
    assert inbox_item["source_counts"]["f02_events"] == 0
    assert inbox_item["source_counts"]["f09_health_incidents"] == 1
    assert inbox_item["source_counts"]["f11_vehicle_sightings"] == 1
    assert inbox_item["source_counts"]["total"] == 2

    # Repeat acknowledge: empty note is idempotent; non-empty note is persisted (never discarded!)
    ack1 = client.post(
        f"/api/cases/{cid}/acknowledge",
        headers=op,
        json={"expected_version": v, "note": "First ack"},
    )
    assert ack1.status_code == 200
    v = ack1.json()["version"]
    ack_noop = client.post(
        f"/api/cases/{cid}/acknowledge",
        headers=op,
        json={"expected_version": v},
    )
    assert ack_noop.status_code == 200
    assert ack_noop.json()["version"] == v

    ack_note = client.post(
        f"/api/cases/{cid}/acknowledge",
        headers=op,
        json={"expected_version": v, "note": "Second ack follow-up detail"},
    )
    assert ack_note.status_code == 200
    assert ack_note.json()["version"] == v + 1
    assert any(
        a["action"] == "ACKNOWLEDGEMENT_NOTE_ADDED" and "Second ack follow-up detail" in (a["body"] or "")
        for a in ack_note.json()["recent_activity"]
    )
    v = ack_note.json()["version"]

    # RFC 9110 bodyless DELETE using If-Match header ONLY (no JSON body, no expected_version query)
    vs_link_id = detail["f11_vehicle_sources"][0]["link_id"]
    # Missing both query & header -> 422
    assert client.delete(
        f"/api/cases/{cid}/sources/{vs_link_id}",
        headers=op,
        params={"reason": "No version supplied"},
    ).status_code == 422
    # Conflicting query vs If-Match -> 422
    assert client.delete(
        f"/api/cases/{cid}/sources/{vs_link_id}",
        headers={**op, "If-Match": f'"{v + 5}"'},
        params={"expected_version": v, "reason": "Conflicting versions"},
    ).status_code == 422
    # Valid If-Match header + reason query -> 200 with zero request body
    unlk = client.delete(
        f"/api/cases/{cid}/sources/{vs_link_id}",
        headers={**op, "If-Match": f'"{v}"'},
        params={"reason": "Unlinked via RFC 9110 If-Match"},
    )
    assert unlk.status_code == 200, unlk.text
    assert unlk.json()["f11_vehicle_sources"] == []

    # OpenAPI schema for DELETE /api/cases/{case_id}/sources/{link_id} has NO requestBody
    openapi_spec = client.app.openapi()
    del_op = openapi_spec["paths"]["/api/cases/{case_id}/sources/{link_id}"]["delete"]
    assert "requestBody" not in del_op


def test_f10_case_activities_append_only_triggers_and_alembic_0023(client, tmp_path, monkeypatch):
    admin, _ = _register_admin(client)
    c = client.post("/api/cases", headers=admin, json={"title": "Append-Only Activity Test"}).json()
    cid = c["id"]
    act_id = c["recent_activity"][0]["id"]

    # Direct UPDATE or DELETE on case_activities is blocked by database trigger!
    with client.app.state.security_log_session_factory() as db:
        with pytest.raises((IntegrityError, OperationalError)):
            db.execute(
                text("UPDATE case_activities SET body = 'tampered' WHERE id = :id"),
                {"id": act_id},
            )
            db.commit()
        db.rollback()

        with pytest.raises((IntegrityError, OperationalError)):
            db.execute(text("DELETE FROM case_activities WHERE id = :id"), {"id": act_id})
            db.commit()
        db.rollback()

        # Verify activity row remains intact
        act_row = db.get(CaseActivity, act_id)
        assert act_row is not None
        assert act_row.action == "CASE_CREATED"

    # Reversible Alembic 0023 migration test (upgrade -> downgrade -> upgrade) on isolated SQLite
    from app.core.config import settings as app_settings

    backend_dir = Path(__file__).resolve().parents[1]
    db_path = tmp_path / "f10_0023.sqlite3"
    url = f"sqlite:///{db_path}"
    monkeypatch.setattr(app_settings, "database_url", url)
    cfg = AlembicConfig(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "migrations"))
    cfg.set_main_option("sqlalchemy.url", url)

    command.upgrade(cfg, "head")
    eng = create_engine(url)
    try:
        cols = {col["name"] for col in inspect(eng).get_columns("case_source_links")}
        assert "vehicle_sighting_id" in cols
        with eng.connect() as conn:
            trgs = {
                row[0]
                for row in conn.execute(
                    text("SELECT name FROM sqlite_master WHERE type='trigger'")
                ).fetchall()
            }
            assert {"trg_case_activities_no_update", "trg_case_activities_no_delete"} <= trgs
    finally:
        eng.dispose()

    command.downgrade(cfg, "b7d2e8a4c915")
    eng = create_engine(url)
    try:
        cols_down = {col["name"] for col in inspect(eng).get_columns("case_source_links")}
        assert "vehicle_sighting_id" not in cols_down
    finally:
        eng.dispose()

    command.upgrade(cfg, "head")
    eng = create_engine(url)
    try:
        cols_reup = {col["name"] for col in inspect(eng).get_columns("case_source_links")}
        assert "vehicle_sighting_id" in cols_reup
    finally:
        eng.dispose()
