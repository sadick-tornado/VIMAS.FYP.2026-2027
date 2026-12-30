"""Regression tests for Step 31 — VIMAS-AUD-PRV-006 (F10 Privacy Persistence, Viewer Redaction & Human-Verification Gate).

Covers:
1. Sticky PRIVATE_JOB ownership on IncidentCase persists permanently after unlinking private
   events (viewer & other operators get 404 and 0 inbox count), plus anti-lockout guards
   blocking linking another user's private source into a case created/assigned/annotated by a
   different operator or mixing two users' private sources in one case.
2. Complete viewer redaction across ALL GET /api/cases* routes: hides assignable_users staff
   roster, CaseActivity notes (is_note=True), free-text activity bodies, escalation_reason,
   resolution_summary, and prior_resolutions summaries while preserving structured status/category.
3. Human-in-the-loop oversight gate for CONFIRMED_ACTION_TAKEN: rejects unreviewed, uncertain,
   rejected, or zero-linked-event cases with HTTP 400; blocks non-admin override (403); allows
   documented admin override (>=10 chars) recorded in CaseActivity & AuditLog; allows normal
   operator closure once at least one linked event is HUMAN_VERIFIED.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.database.models import AuditLog, Event, VideoAnalysisJob

PW = "correct-horse-battery"


def _register_admin(client) -> tuple[dict[str, str], str]:
    res = client.post(
        "/api/auth/register",
        json={"name": "Admin PRV6", "email": "prv006-admin@example.com", "password": PW},
    )
    assert res.status_code == 201, res.text
    body = res.json()
    return {"Authorization": f"Bearer {body['access_token']}"}, body["user"]["id"]


def _create_user(client, admin_hdr: dict[str, str], role: str, email: str) -> tuple[dict[str, str], str]:
    res = client.post(
        "/api/security/users",
        headers=admin_hdr,
        json={"name": f"User {email.split('@')[0]}", "email": email, "password": PW, "role": role},
    )
    assert res.status_code == 201, res.text
    uid = res.json()["id"]
    tok = client.post("/api/auth/login", json={"email": email, "password": PW}).json()["access_token"]
    return {"Authorization": f"Bearer {tok}"}, uid


def test_f10_sticky_private_case_after_unlink_and_anti_lockout_guards(client):
    admin, _ = _register_admin(client)
    op_a, op_a_id = _create_user(client, admin, "operator", "prv006-opa@example.com")
    op_b, op_b_id = _create_user(client, admin, "operator", "prv006-opb@example.com")
    viewer, _ = _create_user(client, admin, "viewer", "prv006-vw@example.com")

    now = datetime.now(timezone.utc)
    with client.app.state.security_log_session_factory() as db:
        job_a = VideoAnalysisJob(
            id="prv006-job-a",
            user_id=op_a_id,
            source_filename="opa_private.mp4",
            video_path="/tmp/opa_private.mp4",
            model_path="yolo26n.pt",
            state="COMPLETED",
        )
        job_b = VideoAnalysisJob(
            id="prv006-job-b",
            user_id=op_b_id,
            source_filename="opb_private.mp4",
            video_path="/tmp/opb_private.mp4",
            model_path="yolo26n.pt",
            state="COMPLETED",
        )
        db.add_all([job_a, job_b])
        db.flush()

        ev_a = Event(
            title="Op A private upload event",
            event_type="fire_temporal",
            severity="high",
            status="proposed",
            provenance_status="MODEL_PROPOSED",
            effective_review_status="UNREVIEWED",
            job_id=job_a.id,
            visibility_scope="PRIVATE_JOB",
            owner_user_id=op_a_id,
            occurred_at=now - timedelta(minutes=10),
        )
        ev_b = Event(
            title="Op B private upload event",
            event_type="smoke_temporal",
            severity="high",
            status="proposed",
            provenance_status="MODEL_PROPOSED",
            effective_review_status="UNREVIEWED",
            job_id=job_b.id,
            visibility_scope="PRIVATE_JOB",
            owner_user_id=op_b_id,
            occurred_at=now - timedelta(minutes=8),
        )
        db.add_all([ev_a, ev_b])
        db.commit()
        ev_a_id, ev_b_id = ev_a.id, ev_b.id

    # 1. Operator A creates a case with private event A, writes a private note, then unlinks event A
    priv_case = client.post(
        "/api/cases",
        headers=op_a,
        json={
            "title": "Op A Private Review",
            "sources": [{"source_type": "F02_EVENT", "source_id": ev_a_id}],
        },
    )
    assert priv_case.status_code == 201, priv_case.text
    cid = priv_case.json()["id"]
    link_id = priv_case.json()["f02_event_sources"][0]["link_id"]

    note_res = client.post(
        f"/api/cases/{cid}/notes",
        headers=op_a,
        json={"expected_version": 1, "body": "TOP_SECRET_OP_A_INVESTIGATION_NOTE"},
    )
    assert note_res.status_code == 201
    v = note_res.json()["version"]

    unlk = client.delete(
        f"/api/cases/{cid}/sources/{link_id}",
        headers={**op_a, "If-Match": f'"{v}"'},
        params={"reason": "Detaching event after taking private notes"},
    )
    assert unlk.status_code == 200, unlk.text
    assert unlk.json()["f02_event_sources"] == []

    # Case MUST remain sticky PRIVATE_JOB owned by Op A — invisible to Op B and Viewer!
    for other_hdr in (op_b, viewer):
        assert client.get(f"/api/cases/{cid}", headers=other_hdr).status_code == 404
        assert client.get(f"/api/cases/{cid}/activity", headers=other_hdr).status_code == 404
        assert client.get("/api/cases", headers=other_hdr).json()["total"] == 0

    # Owner Op A & Admin retain full access to the case and notes
    assert client.get(f"/api/cases/{cid}", headers=op_a).status_code == 200
    assert client.get(f"/api/cases/{cid}", headers=admin).status_code == 200

    # 2. Anti-lockout guards:
    # (a) Admin cannot create a single case mixing Op A's and Op B's private events (422)
    assert client.post(
        "/api/cases",
        headers=admin,
        json={
            "title": "Mixed Private Owners",
            "sources": [
                {"source_type": "F02_EVENT", "source_id": ev_a_id},
                {"source_type": "F02_EVENT", "source_id": ev_b_id},
            ],
        },
    ).status_code == 422

    # (b) Admin cannot link Op B's private event into a shared case created by Op A (would lock Op A out!)
    shared_by_a = client.post(
        "/api/cases",
        headers=op_a,
        json={"title": "Shared Case Created By Op A"},
    ).json()
    assert client.post(
        f"/api/cases/{shared_by_a['id']}/sources",
        headers=admin,
        json={
            "expected_version": 1,
            "source": {"source_type": "F02_EVENT", "source_id": ev_b_id},
        },
    ).status_code == 422
    # Op A still cleanly sees their own case!
    assert client.get(f"/api/cases/{shared_by_a['id']}", headers=op_a).status_code == 200


def test_f10_viewer_redaction_of_notes_summaries_prior_resolutions_and_staff_roster(client):
    admin, _ = _register_admin(client)
    op, _ = _create_user(client, admin, "operator", "prv006-op2@example.com")
    viewer, _ = _create_user(client, admin, "viewer", "prv006-vw2@example.com")

    c = client.post("/api/cases", headers=op, json={"title": "Shared Gate Check"}).json()
    cid = c["id"]
    v = c["version"]

    r = client.post(
        f"/api/cases/{cid}/acknowledge",
        headers=op,
        json={"expected_version": v, "note": "ACK_INTERNAL_SECRET_111"},
    )
    assert r.status_code == 200
    v = r.json()["version"]

    r = client.post(
        f"/api/cases/{cid}/notes",
        headers=op,
        json={"expected_version": v, "body": "NOTE_INTERNAL_SECRET_222"},
    )
    assert r.status_code == 201
    v = r.json()["version"]

    r = client.post(
        f"/api/cases/{cid}/transition",
        headers=op,
        json={"expected_version": v, "action": "escalate", "reason": "ESCALATION_INTERNAL_SECRET_333"},
    )
    assert r.status_code == 200
    v = r.json()["version"]

    r = client.post(
        f"/api/cases/{cid}/transition",
        headers=admin,
        json={
            "expected_version": v,
            "action": "resolve",
            "resolution_category": "FALSE_ALARM_OR_BENIGN",
            "resolution_summary": "RESOLUTION_INTERNAL_SECRET_444",
        },
    )
    assert r.status_code == 200
    v = r.json()["version"]

    r = client.post(
        f"/api/cases/{cid}/transition",
        headers=admin,
        json={"expected_version": v, "action": "reopen", "reason": "REOPEN_INTERNAL_SECRET_555"},
    )
    assert r.status_code == 200
    v = r.json()["version"]

    # Re-escalate so active escalation_reason is populated while testing viewer redaction too
    r = client.post(
        f"/api/cases/{cid}/transition",
        headers=op,
        json={"expected_version": v, "action": "escalate", "reason": "ESCALATION_ACTIVE_SECRET_666"},
    )
    assert r.status_code == 200

    secrets = [
        "ACK_INTERNAL_SECRET_111",
        "NOTE_INTERNAL_SECRET_222",
        "ESCALATION_INTERNAL_SECRET_333",
        "RESOLUTION_INTERNAL_SECRET_444",
        "REOPEN_INTERNAL_SECRET_555",
        "ESCALATION_ACTIVE_SECRET_666",
    ]

    # Viewer receives ZERO staff roster, ZERO internal notes, ZERO summaries, ZERO prior resolutions prose!
    vw_meta = client.get("/api/cases/meta", headers=viewer)
    assert vw_meta.status_code == 200
    assert vw_meta.json()["assignable_users"] == []

    vw_list = client.get("/api/cases", headers=viewer)
    assert vw_list.status_code == 200
    assert vw_list.json()["items"][0]["escalation_reason"] is None
    assert vw_list.json()["items"][0]["resolution_summary"] is None
    for secret in secrets:
        assert secret not in vw_list.text

    vw_detail = client.get(f"/api/cases/{cid}", headers=viewer)
    assert vw_detail.status_code == 200
    vd = vw_detail.json()
    assert vd["escalation_reason"] is None
    assert vd["resolution_summary"] is None
    assert vd["prior_resolutions"] == []
    assert vd["prior_resolutions_count"] == 1
    assert all(not a["is_note"] and a["body"] is None for a in vd["recent_activity"])
    for secret in secrets:
        assert secret not in vw_detail.text

    vw_act = client.get(f"/api/cases/{cid}/activity", headers=viewer)
    assert vw_act.status_code == 200
    assert all(not a["is_note"] and a["body"] is None for a in vw_act.json()["items"])
    for secret in secrets:
        assert secret not in vw_act.text

    vw_notes_only = client.get(f"/api/cases/{cid}/activity?notes_only=true", headers=viewer)
    assert vw_notes_only.status_code == 200
    assert vw_notes_only.json()["items"] == []
    assert vw_notes_only.json()["total"] == 0

    # Operator still has full access to notes, summaries, prior resolutions, and staff roster
    op_detail = client.get(f"/api/cases/{cid}", headers=op).json()
    assert op_detail["escalation_reason"] == "ESCALATION_ACTIVE_SECRET_666"
    assert len(op_detail["prior_resolutions"]) == 1
    assert op_detail["prior_resolutions"][0]["resolution_summary"] == "RESOLUTION_INTERNAL_SECRET_444"
    assert len(client.get("/api/cases/meta", headers=op).json()["assignable_users"]) >= 2


def test_f10_human_verification_gate_for_confirmed_action_taken(client):
    admin, _ = _register_admin(client)
    op, _ = _create_user(client, admin, "operator", "prv006-op3@example.com")

    now = datetime.now(timezone.utc)
    with client.app.state.security_log_session_factory() as db:
        ev_unreviewed = Event(
            title="AI Proposed Fire",
            event_type="fire_temporal",
            severity="critical",
            status="proposed",
            provenance_status="MODEL_PROPOSED",
            effective_review_status="UNREVIEWED",
            occurred_at=now - timedelta(minutes=5),
        )
        ev_rejected = Event(
            title="AI False Alarm Smoke",
            event_type="smoke_temporal",
            severity="high",
            status="rejected",
            provenance_status="HUMAN_REJECTED",
            effective_review_status="REJECTED",
            occurred_at=now - timedelta(minutes=4),
        )
        db.add_all([ev_unreviewed, ev_rejected])
        db.commit()
        ev_unrev_id, ev_rej_id = ev_unreviewed.id, ev_rejected.id

    # 1. Case with UNREVIEWED + HUMAN_REJECTED events cannot close as CONFIRMED_ACTION_TAKEN (400)
    c = client.post(
        "/api/cases",
        headers=op,
        json={
            "title": "Unverified AI Hazard Case",
            "sources": [
                {"source_type": "F02_EVENT", "source_id": ev_unrev_id},
                {"source_type": "F02_EVENT", "source_id": ev_rej_id},
            ],
        },
    ).json()
    cid = c["id"]
    v = c["version"]

    # Operator rejected with 400
    assert client.post(
        f"/api/cases/{cid}/transition",
        headers=op,
        json={
            "expected_version": v,
            "action": "resolve",
            "resolution_category": "CONFIRMED_ACTION_TAKEN",
            "resolution_summary": "Trying to close unreviewed AI proposal as confirmed.",
        },
    ).status_code == 400

    # Operator cannot invoke admin override (403)
    assert client.post(
        f"/api/cases/{cid}/transition",
        headers=op,
        json={
            "expected_version": v,
            "action": "resolve",
            "resolution_category": "CONFIRMED_ACTION_TAKEN",
            "resolution_summary": "Trying override as operator.",
            "human_verification_override_reason": "Operator attempting unauthorized admin override",
        },
    ).status_code == 403

    # Admin without override (or short <10 char override) rejected with 400
    assert client.post(
        f"/api/cases/{cid}/transition",
        headers=admin,
        json={
            "expected_version": v,
            "action": "resolve",
            "resolution_category": "CONFIRMED_ACTION_TAKEN",
            "resolution_summary": "Admin without rationale.",
            "human_verification_override_reason": "too short",
        },
    ).status_code == 400

    # Admin WITH documented override rationale (>=10 chars) succeeds (200) & records override in CaseActivity + AuditLog
    override_res = client.post(
        f"/api/cases/{cid}/transition",
        headers=admin,
        json={
            "expected_version": v,
            "action": "resolve",
            "resolution_category": "CONFIRMED_ACTION_TAKEN",
            "resolution_summary": "Confirmed physically via fire-wardens radio log.",
            "human_verification_override_reason": "Verified physically via fire-warden radio log #8812.",
        },
    )
    assert override_res.status_code == 200, override_res.text
    v = override_res.json()["version"]
    resolve_act = [a for a in override_res.json()["recent_activity"] if a["action"] == "RESOLVE"][-1]
    assert resolve_act["details"]["human_verification_override"] is True
    assert "radio log #8812" in resolve_act["details"]["human_verification_override_reason"]
    assert ev_rej_id in resolve_act["details"]["rejected_event_ids"]

    with client.app.state.security_log_session_factory() as db:
        audit_row = (
            db.query(AuditLog)
            .filter(
                AuditLog.entity_type == "incident_case",
                AuditLog.entity_id == cid,
                AuditLog.action == "cases.resolve",
            )
            .order_by(AuditLog.created_at.desc())
            .first()
        )
        assert audit_row is not None
        assert audit_row.details.get("human_verification_override") is True

    # 2. Reopen, human-verify the event via F02 review, and verify operator can now close normally (200)!
    reopened = client.post(
        f"/api/cases/{cid}/transition",
        headers=admin,
        json={"expected_version": v, "action": "reopen", "reason": "Completing formal event verification"},
    )
    assert reopened.status_code == 200
    v = reopened.json()["version"]

    rev = client.post(
        "/api/observations/reviews",
        headers=op,
        json={
            "target_type": "EVENT",
            "target_id": ev_unrev_id,
            "action": "CONFIRM",
            "notes": "Operator visually confirmed flame on recorded evidence.",
        },
    )
    assert rev.status_code == 201, rev.text

    op_ok = client.post(
        f"/api/cases/{cid}/transition",
        headers=op,
        json={
            "expected_version": v,
            "action": "resolve",
            "resolution_category": "CONFIRMED_ACTION_TAKEN",
            "resolution_summary": "Dispatched site safety team after human-verified event confirmation.",
        },
    )
    assert op_ok.status_code == 200, op_ok.text
    assert op_ok.json()["status"] == "RESOLVED"

    # 3. Empty case with zero linked events cannot bypass CONFIRMED_ACTION_TAKEN gate without admin override (400)
    empty_case = client.post("/api/cases", headers=op, json={"title": "Empty Case Check"}).json()
    assert client.post(
        f"/api/cases/{empty_case['id']}/transition",
        headers=op,
        json={
            "expected_version": 1,
            "action": "resolve",
            "resolution_category": "CONFIRMED_ACTION_TAKEN",
            "resolution_summary": "No verified events linked.",
        },
    ).status_code == 400
