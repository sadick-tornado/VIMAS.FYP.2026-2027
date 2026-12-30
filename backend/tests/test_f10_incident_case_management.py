"""F10 — Incident & Case Management automated backend test suite.

Covers:
1. Lifecycle state machine (valid/invalid transitions, optimistic concurrency 409,
   resolved-case immutability, elapsed calendar duration & uncertain exclusion).
2. Typed F02 Event & F09 DeviceHealthIncident linking (no coercion, source facts unchanged,
   duplicate-link 409, cross-site 422, audited unlink preserving original sources).
3. RBAC (viewer read-only & non-assignable, operator cases.manage, admin cases.reopen & deescalate),
   private VideoAnalysisJob case isolation (zero side channels in counts/lists/detail/F07,
   blocks assigning private-job case to unauthorized operator).
4. Acknowledgement idempotency (no silent assignment; preserved across reassignment),
   append-only notes/chronology, AuditLog persistence, escalation & reopen history preservation.
5. F07 case_workflow_summary integration, bounded SQL query budget (zero N+1),
   and reversible Alembic migration 0012 (upgrade -> downgrade -> upgrade).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from alembic import command
from alembic.config import Config as AlembicConfig
import pytest
from sqlalchemy import create_engine, event as sa_event, inspect

from app.database.models import (
    AuditLog,
    CameraAnalyticsRegion,
    DeviceHealthIncident,
    DeviceHealthState,
    Event,
    EventTrack,
    EvidenceAsset,
    MediaSource,
    ModelSnapshot,
    ObjectTrack,
    VideoAnalysisJob,
)
from app.services.cases.lifecycle import (
    CaseConflictError,
    assert_case_editable,
    assert_version_matches,
    compute_elapsed_seconds,
    validate_case_transition,
)
from app.services.cases.schemas import CaseStatus, sanitize_case_text

PW = "correct-horse-battery"


def _admin(client) -> tuple[dict[str, str], str]:
    res = client.post(
        "/api/auth/register",
        json={"name": "Admin", "email": "f10-admin@example.com", "password": PW},
    )
    assert res.status_code == 201, res.text
    body = res.json()
    return {"Authorization": f"Bearer {body['access_token']}"}, body["user"]["id"]


def _user(client, admin: dict, role: str, email: str) -> tuple[dict[str, str], str]:
    created = client.post(
        "/api/security/users",
        headers=admin,
        json={"name": f"User {role}", "email": email, "password": PW, "role": role},
    )
    assert created.status_code == 201, created.text
    uid = created.json()["id"]
    tok = client.post("/api/auth/login", json={"email": email, "password": PW}).json()["access_token"]
    return {"Authorization": f"Bearer {tok}"}, uid


def test_f10_lifecycle_state_machine_concurrency_and_duration_helpers():
    assert validate_case_transition(CaseStatus.OPEN, "acknowledge") == CaseStatus.ACKNOWLEDGED
    assert validate_case_transition(CaseStatus.ACKNOWLEDGED, "start_progress") == CaseStatus.IN_PROGRESS
    assert validate_case_transition(CaseStatus.IN_PROGRESS, "escalate") == CaseStatus.ESCALATED
    assert validate_case_transition(CaseStatus.ESCALATED, "deescalate") == CaseStatus.IN_PROGRESS
    assert validate_case_transition(CaseStatus.IN_PROGRESS, "resolve") == CaseStatus.RESOLVED
    assert validate_case_transition(CaseStatus.RESOLVED, "reopen") == CaseStatus.IN_PROGRESS

    with pytest.raises(CaseConflictError):
        validate_case_transition(CaseStatus.RESOLVED, "start_progress")
    with pytest.raises(CaseConflictError):
        validate_case_transition(CaseStatus.OPEN, "deescalate")
    with pytest.raises(CaseConflictError):
        validate_case_transition(CaseStatus.OPEN, "reopen")
    with pytest.raises(CaseConflictError):
        assert_case_editable(CaseStatus.RESOLVED, "edit")
    with pytest.raises(CaseConflictError):
        assert_version_matches(3, 2)

    now = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)
    assert compute_elapsed_seconds(now, now + timedelta(seconds=120)) == 120.0
    assert compute_elapsed_seconds(None, now) is None
    assert compute_elapsed_seconds(now + timedelta(seconds=10), now) is None

    clean = sanitize_case_text("Note with rtsp://admin:SuperPass@10.0.0.1/s?token=abc123")
    assert "SuperPass" not in clean
    assert "abc123" not in clean


def test_f10_case_workflow_sources_audit_rbac_isolation_and_f07_integration(client):
    # 1. Unauthenticated blocked
    assert client.get("/api/cases/meta").status_code == 401
    assert client.get("/api/cases").status_code == 401
    assert client.post("/api/cases", json={"title": "Test"}).status_code == 401

    admin, admin_id = _admin(client)
    op, op_id = _user(client, admin, "operator", "f10-op@example.com")
    viewer, viewer_id = _user(client, admin, "viewer", "f10-viewer@example.com")

    site1 = client.post(
        "/api/sites", headers=admin,
        json={"name": "Plant North", "code": "PN-1", "site_type": "FACTORY", "timezone": "UTC"},
    ).json()
    site2 = client.post(
        "/api/sites", headers=admin,
        json={"name": "Depot South", "code": "DS-2", "site_type": "WAREHOUSE", "timezone": "UTC"},
    ).json()
    cam1 = client.post(
        "/api/camera-inventory", headers=admin,
        json={"site_id": site1["id"], "code": "CAM-N1", "name": "North Gate Cam"},
    ).json()

    now = datetime.now(timezone.utc)
    with client.app.state.security_log_session_factory() as db:
        reg = CameraAnalyticsRegion(
            site_id=site1["id"], camera_inventory_id=cam1["id"], name="North Entry Zone",
            geometry_type="POLYGON", geometry_json={"points": [[0.1, 0.1], [0.5, 0.1], [0.5, 0.5]]},
            rule_config_json={"enabled_rules": ["entry"]}, config_version=2,
        )
        src = MediaSource(
            source_fingerprint="f10-src-shared", source_type="LIVE_CAMERA", display_name="North Gate Live",
            storage_domain="live_camera", original_key="cam-n1", timestamp_quality="LIVE_WALLCLOCK",
            site_id=site1["id"], camera_inventory_id=cam1["id"],
        )
        snap = ModelSnapshot(
            snapshot_hash="f10-snap-1", model_name="YOLO26 nano", model_role="general",
            model_format="pt", confidence_threshold=0.35, iou_threshold=0.45, class_map={"0": "person"},
        )
        job_admin = VideoAnalysisJob(
            id="f10-priv-admin-job", user_id=admin_id, source_filename="private_admin.mp4",
            video_path="/tmp/priv.mp4", model_path="yolo26n.pt", state="COMPLETED",
        )
        db.add_all([reg, src, snap, job_admin])
        db.flush()

        tr = ObjectTrack(
            track_scope="live:cam-n1", tracker_track_id="t1", tracker_type="centroid_tracker",
            source_id=src.id, site_id=site1["id"], camera_inventory_id=cam1["id"],
            model_snapshot_id=snap.id, model_role="general", class_id=0, class_name="person",
            observation_count=4, mean_confidence=0.81, max_confidence=0.88,
        )
        ev_shared = Event(
            title="Person entered North Entry Zone", event_type="ZONE_ENTRY", severity="high",
            status="proposed", provenance_status="MODEL_PROPOSED", effective_review_status="UNREVIEWED",
            object_class="person", confidence=0.84, site_id=site1["id"], camera_inventory_id=cam1["id"],
            analytics_region_id=reg.id, source_id=src.id, occurred_at=now - timedelta(minutes=20),
            timestamp_quality="LIVE_WALLCLOCK",
            original_proposal_json={"region_name": "North Entry Zone", "region_config_version": 2},
        )
        ev_other_site = Event(
            title="Depot South Event", event_type="rule_alert", severity="attention",
            status="proposed", provenance_status="MODEL_PROPOSED", effective_review_status="UNREVIEWED",
            site_id=site2["id"], occurred_at=now - timedelta(minutes=15),
        )
        ev_priv_admin = Event(
            title="Private Admin Upload Smoke", event_type="smoke_temporal", severity="critical",
            status="proposed", provenance_status="MODEL_PROPOSED", effective_review_status="UNREVIEWED",
            site_id=site1["id"], job_id=job_admin.id, occurred_at=now - timedelta(minutes=10),
        )
        health_inc = DeviceHealthIncident(
            device_type="CAMERA", device_id=cam1["id"], site_id=site1["id"], camera_inventory_id=cam1["id"],
            check_type="RTSP", severity="high", state="RESOLVED",
            opened_at=now - timedelta(minutes=30), first_failure_at=now - timedelta(minutes=30),
            resolved_at=now - timedelta(minutes=25), duration_seconds=300.0,
            open_reason_code="STREAM_TIMEOUT", open_sanitized_reason="RTSP timeout",
        )
        db.add(
            DeviceHealthState(
                device_type="CAMERA", device_id=cam1["id"], site_id=site1["id"], camera_inventory_id=cam1["id"],
                health_status="HEALTHY", checked_at=now - timedelta(minutes=1),
                rtsp_status_json={}, onvif_status_json={}, recorder_status_json={}, recording_details_json={},
            )
        )
        db.add_all([tr, ev_shared, ev_other_site, ev_priv_admin, health_inc])
        db.flush()
        db.add(EventTrack(event_id=ev_shared.id, track_id=tr.id))
        db.add(
            EvidenceAsset(
                asset_type="SNAPSHOT", storage_domain="storage", storage_key="snapshots/missing_f10.jpg",
                display_name="missing_f10.jpg", mime_type="image/jpeg", event_id=ev_shared.id,
            )
        )
        db.commit()
        ev_shared_id = ev_shared.id
        ev_other_site_id = ev_other_site.id
        ev_priv_id = ev_priv_admin.id
        health_inc_id = health_inc.id

    # 2. Viewer is read-only & cannot be assigned cases
    assert client.post("/api/cases", headers=viewer, json={"title": "Viewer Case"}).status_code == 403
    assert client.post(
        "/api/cases", headers=op,
        json={"title": "Bad Assignee", "assignee_id": viewer_id},
    ).status_code == 422

    # 3. Operator creates case referencing BOTH F02 Event AND F09 Health Incident
    c_res = client.post(
        "/api/cases",
        headers=op,
        json={
            "title": "Investigate North Gate activity & prior RTSP drop",
            "description": "Reviewing entry event alongside recovered RTSP outage.",
            "category": "SECURITY_REVIEW",
            "priority": "HIGH",
            "sources": [
                {"source_type": "F02_EVENT", "source_id": ev_shared_id},
                {"source_type": "F09_HEALTH_INCIDENT", "source_id": health_inc_id},
            ],
        },
    )
    assert c_res.status_code == 201, c_res.text
    case_data = c_res.json()
    case_id = case_data["id"]
    assert case_data["status"] == "OPEN"
    assert case_data["version"] == 1
    assert case_data["site_id"] == site1["id"]
    assert len(case_data["f02_event_sources"]) == 1
    assert len(case_data["f09_health_sources"]) == 1
    # F05 region, F08 track, and honest MISSING_ON_DISK evidence availability preserved!
    f02_src = case_data["f02_event_sources"][0]
    assert f02_src["analytics_region_config_version"] == 2
    assert len(f02_src["linked_tracks"]) == 1
    assert f02_src["evidence_assets"][0]["availability"] == "MISSING_ON_DISK"
    # F09 health incident stays distinct and shows current HEALTHY device without auto-resolving case!
    f09_src = case_data["f09_health_sources"][0]
    assert f09_src["incident_state"] == "RESOLVED"
    assert f09_src["current_device_health_status"] == "HEALTHY"
    assert case_data["status"] == "OPEN"

    # 4. Duplicate source link rejected (409) & cross-site source rejected (422)
    assert client.post(
        f"/api/cases/{case_id}/sources", headers=op,
        json={"expected_version": 1, "source": {"source_type": "F02_EVENT", "source_id": ev_shared_id}},
    ).status_code == 409
    assert client.post(
        f"/api/cases/{case_id}/sources", headers=op,
        json={"expected_version": 1, "source": {"source_type": "F02_EVENT", "source_id": ev_other_site_id}},
    ).status_code == 422

    # 5. Acknowledgement is idempotent and does NOT silently assign
    ack1 = client.post(f"/api/cases/{case_id}/acknowledge", headers=op, json={"expected_version": 1, "note": "On it"})
    assert ack1.status_code == 200
    assert ack1.json()["status"] == "ACKNOWLEDGED"
    assert ack1.json()["assignee"] is None
    assert ack1.json()["version"] == 2
    # Idempotent 2nd acknowledge does not increment version or duplicate activity
    ack2 = client.post(f"/api/cases/{case_id}/acknowledge", headers=op, json={"expected_version": 2})
    assert ack2.status_code == 200
    assert ack2.json()["version"] == 2

    # 6. Stale optimistic concurrency version -> 409 Conflict
    assert client.post(
        f"/api/cases/{case_id}/assign", headers=op,
        json={"expected_version": 1, "assignee_id": op_id},
    ).status_code == 409

    # 7. Assign -> preserves acknowledgement; append note -> start progress -> escalate -> deescalate -> resolve -> reopen
    asg = client.post(
        f"/api/cases/{case_id}/assign", headers=op,
        json={"expected_version": 2, "assignee_id": op_id, "reason": "Taking ownership"},
    )
    assert asg.status_code == 200
    assert asg.json()["assignee"]["id"] == op_id
    assert asg.json()["acknowledged_at"] is not None
    v = asg.json()["version"]

    note_res = client.post(
        f"/api/cases/{case_id}/notes",
        headers=op,
        json={"expected_version": v, "body": "Verified gate logbook entry."},
    )
    assert note_res.status_code == 201
    v = note_res.json()["version"]

    esc = client.post(
        f"/api/cases/{case_id}/transition", headers=op,
        json={"expected_version": v, "action": "escalate", "reason": "Needs supervisor sign-off"},
    )
    assert esc.status_code == 200
    assert esc.json()["status"] == "ESCALATED"
    v = esc.json()["version"]

    # Operator cannot de-escalate (403); admin can (200)
    assert client.post(
        f"/api/cases/{case_id}/transition", headers=op,
        json={"expected_version": v, "action": "deescalate", "reason": "Trying"},
    ).status_code == 403
    deesc = client.post(
        f"/api/cases/{case_id}/transition", headers=admin,
        json={"expected_version": v, "action": "deescalate", "reason": "Supervisor reviewed"},
    )
    assert deesc.status_code == 200
    assert deesc.json()["status"] == "IN_PROGRESS"
    v = deesc.json()["version"]

    # Audited unlink of health incident keeps F09 incident intact in DB (RFC 9110 bodyless DELETE)
    link_to_remove = f09_src["link_id"]
    unlk = client.delete(
        f"/api/cases/{case_id}/sources/{link_to_remove}",
        headers={**op, "If-Match": f'"{v}"'},
        params={"expected_version": v, "reason": "Tracked separately"},
    )
    assert unlk.status_code == 200
    assert len(unlk.json()["f09_health_sources"]) == 0
    v = unlk.json()["version"]

    # Resolve requires category + summary
    assert client.post(
        f"/api/cases/{case_id}/transition", headers=op,
        json={"expected_version": v, "action": "resolve"},
    ).status_code == 422
    res_out = client.post(
        f"/api/cases/{case_id}/transition", headers=op,
        json={
            "expected_version": v,
            "action": "resolve",
            "resolution_category": "FALSE_ALARM_OR_BENIGN",
            "resolution_summary": "Authorized maintenance contractor verified on logbook.",
        },
    )
    assert res_out.status_code == 200
    assert res_out.json()["status"] == "RESOLVED"
    v = res_out.json()["version"]

    # Resolved case cannot be silently edited or noted (409)
    assert client.post(
        f"/api/cases/{case_id}/notes",
        headers=op,
        json={"expected_version": v, "body": "Late note"},
    ).status_code == 409
    assert client.patch(f"/api/cases/{case_id}", headers=op, json={"expected_version": v, "priority": "LOW"}).status_code == 409

    # Operator cannot reopen (403); admin reopens with reason and preserves prior resolution!
    assert client.post(
        f"/api/cases/{case_id}/transition", headers=op,
        json={"expected_version": v, "action": "reopen", "reason": "New info"},
    ).status_code == 403
    reop = client.post(
        f"/api/cases/{case_id}/transition", headers=admin,
        json={"expected_version": v, "action": "reopen", "reason": "Additional footage arrived"},
    )
    assert reop.status_code == 200
    assert reop.json()["status"] == "IN_PROGRESS"
    assert reop.json()["reopen_count"] == 1
    assert len(reop.json()["prior_resolutions"]) == 1
    assert reop.json()["prior_resolutions"][0]["resolution_category"] == "FALSE_ALARM_OR_BENIGN"

    # 8. Original F02 Event provenance/review & F09 incident remain 100% UNCHANGED!
    with client.app.state.security_log_session_factory() as db:
        ev_after = db.get(Event, ev_shared_id)
        assert ev_after is not None
        assert ev_after.provenance_status == "MODEL_PROPOSED"
        assert ev_after.effective_review_status == "UNREVIEWED"
        hi_after = db.get(DeviceHealthIncident, health_inc_id)
        assert hi_after is not None
        assert hi_after.state == "RESOLVED"
        audits = db.query(AuditLog).filter(AuditLog.entity_type == "incident_case", AuditLog.entity_id == case_id).all()
        assert len(audits) >= 6

    # 9. Private VideoAnalysisJob isolation: admin case linked to admin private job is invisible to operator/viewer!
    priv_case = client.post(
        "/api/cases",
        headers=admin,
        json={
            "title": "Private Admin Investigation",
            "sources": [{"source_type": "F02_EVENT", "source_id": ev_priv_id}],
        },
    )
    assert priv_case.status_code == 201
    priv_case_id = priv_case.json()["id"]

    # Admin cannot assign private-job case to operator without access (422)
    assert client.post(
        f"/api/cases/{priv_case_id}/assign", headers=admin,
        json={"expected_version": 1, "assignee_id": op_id},
    ).status_code == 422

    # Operator sees only 1 visible case (never infers private case from inbox counts or 403 vs 404!)
    op_inbox = client.get("/api/cases", headers=op).json()
    assert op_inbox["total"] == 1
    assert op_inbox["summary"]["total_visible"] == 1
    assert client.get(f"/api/cases/{priv_case_id}", headers=op).status_code == 404
    assert client.get(f"/api/cases/{priv_case_id}/activity", headers=op).status_code == 404
    assert client.post(
        "/api/cases", headers=op,
        json={"title": "Sneaky link", "sources": [{"source_type": "F02_EVENT", "source_id": ev_priv_id}]},
    ).status_code == 404

    # 10. F07 integration reflects case_workflow_summary respecting private-case isolation
    f07_admin = client.post(
        "/api/reports/dashboard", headers=admin,
        json={"preset": "last_7_days", "site_id": site1["id"], "timezone_name": "UTC"},
    ).json()["case_workflow_summary"]
    f07_op = client.post(
        "/api/reports/dashboard", headers=op,
        json={"preset": "last_7_days", "site_id": site1["id"], "timezone_name": "UTC"},
    ).json()["case_workflow_summary"]
    assert f07_admin["cases_created_in_period"] == 2
    assert f07_op["cases_created_in_period"] == 1
    assert "sla" in f07_admin["calendar_elapsed_caveat"].lower()

    # 11. Bounded SQL query budget on GET /api/cases (zero N+1)
    with client.app.state.security_log_session_factory() as db:
        bind = db.get_bind()
    sql_count = [0]

    def _cnt(*args, **kwargs):
        sql_count[0] += 1

    sa_event.listen(bind, "before_cursor_execute", _cnt)
    try:
        res = client.get("/api/cases", headers=admin)
        assert res.status_code == 200
        assert res.json()["total"] == 2
    finally:
        sa_event.remove(bind, "before_cursor_execute", _cnt)
    assert sql_count[0] <= 16


def test_f10_alembic_0012_upgrade_downgrade_upgrade_reversibility(tmp_path, monkeypatch):
    from app.core.config import settings as app_settings

    backend_dir = Path(__file__).resolve().parents[1]
    db_path = tmp_path / "f10_mig.sqlite3"
    url = f"sqlite:///{db_path}"
    monkeypatch.setattr(app_settings, "database_url", url)
    cfg = AlembicConfig(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "migrations"))
    cfg.set_main_option("sqlalchemy.url", url)

    command.upgrade(cfg, "head")
    eng = create_engine(url)
    try:
        tables = set(inspect(eng).get_table_names())
        assert {"incident_cases", "case_source_links", "case_activities"} <= tables
    finally:
        eng.dispose()

    command.downgrade(cfg, "f19c8e3a7b42")
    eng = create_engine(url)
    try:
        tables_down = set(inspect(eng).get_table_names())
        assert "incident_cases" not in tables_down
        assert "case_source_links" not in tables_down
        assert "case_activities" not in tables_down
    finally:
        eng.dispose()

    command.upgrade(cfg, "head")
    eng = create_engine(url)
    try:
        tables_reup = set(inspect(eng).get_table_names())
        assert {"incident_cases", "case_source_links", "case_activities"} <= tables_reup
    finally:
        eng.dispose()
