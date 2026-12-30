"""Security & privacy audit-trail integrity regression tests (VIMAS-AUD-PRV-005).

Covers:
1. Auditing of PII reads/downloads/exports & structured user CRUD before/after diffs
   (zero raw passwords or password hashes):
   - ``security.user.created``, ``security.user.updated``, ``security.user.deleted``
   - ``vehicles.sightings.search`` (including unfiltered queries), ``vehicles.sightings.read``,
     ``vehicles.watchlist.read``
   - ``evidence.content.read``
   - ``search.events.export_csv``, ``reports.export_csv``
2. ``GET /api/security/logs`` is strictly read-only (never deletes expired audit rows);
   explicit ``DELETE /api/security/logs/expired`` performs controlled retention pruning
   and logs ``security.logs.expired_pruned``.
3. Database-level append-only triggers on ``audit_logs`` block ad-hoc SQL ``UPDATE`` and
   ``DELETE``; SHA-256 hash chain verifies cleanly across normal operations AND after
   deleting a user (``ON DELETE SET NULL``); synthetic tampering breaks verification.
4. ``POST /api/security/activity`` enforces per-user sliding-window rate limit (30/min -> 429).
5. ``capture_security_activity`` handles lowercase ``bearer `` headers, skips duplicate
   generic ``api.*.post`` entries on read-only/domain-audited endpoints, and safely
   records audits even if the actor ``User`` row was deleted.
6. Alembic migration ``0024`` (``d4f8b2c6a931``) upgrade + backfill + downgrade + re-upgrade.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from alembic import command
from alembic.config import Config
import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import sessionmaker

from app.api.routes.security import (
    ACTIVITY_RATE_LIMIT_MAX_PER_MIN,
    reset_activity_rate_limiter,
)
from app.core.config import settings
from app.database.models import (
    AuditLog,
    EvidenceAsset,
    Event,
    MediaSource,
    PlateWatchlistEntry,
    Site,
    SystemLog,
    User,
    VehicleSighting,
)
from app.main import app
from app.services.audit_integrity import verify_audit_log_hash_chain

PW = "StrongAuditInt123!"
PW2 = "StrongAuditUpdated456!"


@pytest.fixture(autouse=True)
def _reset_activity_bucket():
    reset_activity_rate_limiter()
    yield
    reset_activity_rate_limiter()


def _register_admin(client) -> tuple[dict[str, str], str]:
    res = client.post(
        "/api/auth/register",
        json={"name": "Audit Admin", "email": "prv005.admin@example.com", "password": PW},
    )
    assert res.status_code == 201, res.text
    body = res.json()
    return {"Authorization": f"Bearer {body['access_token']}"}, body["user"]["id"]


def _create_user(client, admin_h: dict[str, str], role: str, email: str) -> tuple[dict[str, str], str]:
    res = client.post(
        "/api/security/users",
        headers=admin_h,
        json={"name": f"{role.title()} Prv005", "email": email, "password": PW, "role": role},
    )
    assert res.status_code == 201, res.text
    uid = res.json()["id"]
    login = client.post("/api/auth/login", json={"email": email, "password": PW})
    assert login.status_code == 200, login.text
    return {"Authorization": f"Bearer {login.json()['access_token']}"}, uid


def test_pii_reads_evidence_downloads_exports_and_user_crud_are_audited(client):
    admin_h, _ = _register_admin(client)
    op_h, op_id = _create_user(client, admin_h, "operator", "prv005.op@example.com")
    _, viewer_id = _create_user(client, admin_h, "viewer", "prv005.viewer@example.com")

    # 1. Admin updates operator (role + password) -> structured before/after diff, zero plaintext secret
    upd = client.patch(
        f"/api/security/users/{op_id}",
        headers=admin_h,
        json={"name": "Updated Op", "password": PW2},
    )
    assert upd.status_code == 200, upd.text
    # Re-login operator after password reset revocation
    op_login = client.post("/api/auth/login", json={"email": "prv005.op@example.com", "password": PW2})
    assert op_login.status_code == 200, op_login.text
    op_h = {"Authorization": f"Bearer {op_login.json()['access_token']}"}

    # 2. Admin deletes viewer -> audited + hash chain survives ON DELETE SET NULL on AuditLog.user_id
    # First trigger a viewer-authored audit entry before deleting viewer
    SessionFactory = app.state.security_log_session_factory
    with SessionFactory() as db:
        db.add(
            AuditLog(
                user_id=viewer_id,
                action="navigation.viewed",
                entity_type="screen",
                entity_id="overview",
                details={"screen": "overview"},
            )
        )
        db.commit()

    del_res = client.delete(f"/api/security/users/{viewer_id}", headers=admin_h)
    assert del_res.status_code == 200, del_res.text

    # 3. Seed site, media source, event, evidence asset (real file in isolated storage), vehicle sighting, watchlist
    site_res = client.post(
        "/api/sites",
        headers=admin_h,
        json={"name": "Audit Site", "code": "AUD-01", "site_type": "OFFICE"},
    )
    assert site_res.status_code == 201, site_res.text
    site_id = site_res.json()["id"]

    # Assign operator to Audit Site so operator can read site evidence/sightings
    assign_res = client.put(
        f"/api/security/users/{op_id}/sites",
        headers=admin_h,
        json={"memberships": [{"site_id": site_id, "site_role": "operator"}]},
    )
    assert assign_res.status_code == 200, assign_res.text

    now = datetime.now(timezone.utc)
    ev_rel_key = "evidence/prv005_crop.jpg"
    ev_file = settings.storage_dir / ev_rel_key
    ev_file.parent.mkdir(parents=True, exist_ok=True)
    ev_file.write_bytes(b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9")

    with SessionFactory() as db:
        src = MediaSource(
            source_fingerprint="fp:cam:aud-01",
            source_type="CAMERA",
            display_name="Audit Gate",
            storage_domain="storage",
            original_key="recordings/aud.mp4",
            site_id=site_id,
        )
        db.add(src)
        db.flush()

        ev = Event(
            source_id=src.id,
            site_id=site_id,
            event_type="VEHICLE_DETECTED",
            object_class="car",
            severity="INFO",
            title="Vehicle entered audit gate",
            occurred_at=now,
        )
        db.add(ev)
        db.flush()

        asset = EvidenceAsset(
            idempotency_key="prv005-ev-crop-1",
            source_id=src.id,
            event_id=ev.id,
            asset_type="EVENT_SNAPSHOT",
            display_name="prv005_crop.jpg",
            storage_domain="storage",
            storage_key=ev_rel_key,
            mime_type="image/jpeg",
            file_size_bytes=ev_file.stat().st_size,
        )
        db.add(asset)

        sighting = VehicleSighting(
            source_scope_key=f"source:{src.id}",
            source_id=src.id,
            site_id=site_id,
            local_track_label="t-aud-1",
            vehicle_detector_class="car",
            vehicle_color="white",
            raw_ocr_text="T 456 XYZ",
            normalized_plate="T 456 XYZ",
            plate_compact="T456XYZ",
            first_seen_at=now,
            last_seen_at=now,
        )
        db.add(sighting)

        wl = PlateWatchlistEntry(
            site_id=site_id,
            plate_display="T 456 XYZ",
            plate_compact="T456XYZ",
            category="ATTENTION_ALERT",
            label="Audit Test Watchlist",
            enabled=True,
        )
        db.add(wl)
        db.commit()
        asset_id = asset.id
        sighting_id = sighting.id

    # 4. Trigger all audited PII read / download / export endpoints
    r_vsearch = client.post("/api/vehicles/sightings/search", headers=op_h, json={})
    assert r_vsearch.status_code == 200, r_vsearch.text

    r_vdetail = client.get(f"/api/vehicles/sightings/{sighting_id}", headers=op_h)
    assert r_vdetail.status_code == 200, r_vdetail.text

    r_wl = client.get("/api/vehicles/watchlist", headers=op_h)
    assert r_wl.status_code == 200, r_wl.text

    r_ev_content = client.get(f"/api/observations/evidence/{asset_id}/content", headers=op_h)
    assert r_ev_content.status_code == 200, r_ev_content.text

    r_search_csv = client.post("/api/search/export.csv", headers=op_h, json={})
    assert r_search_csv.status_code == 200, r_search_csv.text

    r_rep_csv = client.post("/api/reports/export.csv", headers=op_h, json={})
    assert r_rep_csv.status_code == 200, r_rep_csv.text

    # 5. Assert every expected structured audit action exists and no secrets leaked
    with SessionFactory() as db:
        rows = db.scalars(select(AuditLog).order_by(AuditLog.chain_seq.asc())).all()
        actions = [r.action for r in rows]

        for expected in (
            "security.user.created",
            "security.user.updated",
            "security.user.deleted",
            "vehicles.sightings.search",
            "vehicles.sightings.read",
            "vehicles.watchlist.read",
            "evidence.content.read",
            "search.events.export_csv",
            "reports.export_csv",
        ):
            assert expected in actions, f"Missing expected audit action {expected!r} in {actions}"

        # No duplicate generic middleware audit rows on /api/security/users* or read-only/export POSTs
        assert "api.search.post" not in actions
        assert "api.reports.post" not in actions
        assert "api.vehicles.post" not in actions

        upd_rows = [r for r in rows if r.action == "security.user.updated"]
        assert upd_rows
        upd_details = upd_rows[-1].details
        assert upd_details["before"]["name"] == "Operator Prv005"
        assert upd_details["after"]["name"] == "Updated Op"
        assert upd_details["password_changed"] is True
        assert "password_reset" in upd_details["revoke_reasons"]
        # Never persist raw password or hash
        all_details_text = str([r.details for r in rows])
        assert PW not in all_details_text
        assert PW2 not in all_details_text

        # Chain verification STILL passes after viewer deletion caused ON DELETE SET NULL
        chain_check = verify_audit_log_hash_chain(db)
        assert chain_check["valid"] is True, chain_check
        assert chain_check["checked_entries"] == len(rows)


def test_get_security_logs_is_strictly_read_only_and_explicit_prune_works(client):
    admin_h, admin_id = _register_admin(client)
    SessionFactory = app.state.security_log_session_factory
    old_ts = datetime.now(timezone.utc) - timedelta(days=200)

    with SessionFactory() as db:
        old_audit = AuditLog(
            user_id=admin_id,
            action="historical.expired.event",
            entity_type="test",
            details={"expired": True},
            created_at=old_ts,
        )
        old_sys = SystemLog(
            user_id=admin_id,
            level="info",
            source="test.retention",
            message="Expired system log",
            details={},
            created_at=old_ts,
        )
        db.add_all([old_audit, old_sys])
        db.commit()
        old_audit_id = old_audit.id
        old_sys_id = old_sys.id

    # GET /api/security/logs MUST NOT delete expired rows (strictly read-only GET)
    r_get = client.get("/api/security/logs", params={"type": "audit"}, headers=admin_h)
    assert r_get.status_code == 200, r_get.text
    assert all("chain_seq" in e and "entry_hash" in e for e in r_get.json()["entries"])

    with SessionFactory() as db:
        assert db.get(AuditLog, old_audit_id) is not None, "GET /api/security/logs mutated/deleted audit_logs!"
        assert db.get(SystemLog, old_sys_id) is not None

    # Explicit DELETE /api/security/logs/expired DOES prune expired records and logs the prune
    r_del = client.delete("/api/security/logs/expired", headers=admin_h)
    assert r_del.status_code == 200, r_del.text
    assert r_del.json()["audit_deleted"] >= 1
    assert r_del.json()["system_deleted"] >= 1

    with SessionFactory() as db:
        assert db.get(AuditLog, old_audit_id) is None
        assert db.get(SystemLog, old_sys_id) is None
        prune_audits = db.scalars(
            select(AuditLog).where(AuditLog.action == "security.logs.expired_pruned")
        ).all()
        assert len(prune_audits) == 1
        # No duplicate generic api.security.delete from middleware
        dup = db.scalars(
            select(AuditLog).where(AuditLog.action == "api.security.delete")
        ).all()
        assert dup == []


def test_audit_logs_append_only_triggers_and_sha256_hash_chain_verification(client):
    admin_h, _ = _register_admin(client)
    op_h, _ = _create_user(client, admin_h, "operator", "prv005.chain.op@example.com")

    # Verify chain endpoint enforces admin RBAC and reports valid=True
    r_op = client.get("/api/security/logs/verify-chain", headers=op_h)
    assert r_op.status_code == 403

    r_ok = client.get("/api/security/logs/verify-chain", headers=admin_h)
    assert r_ok.status_code == 200, r_ok.text
    body = r_ok.json()
    assert body["valid"] is True
    assert body["checked_entries"] >= 1
    assert body["broken_entry_id"] is None

    # Direct SQL UPDATE and DELETE on audit_logs MUST be rejected by DB triggers
    SessionFactory = app.state.security_log_session_factory
    with SessionFactory() as db:
        first_row = db.scalars(select(AuditLog).order_by(AuditLog.chain_seq.asc()).limit(1)).first()
        assert first_row is not None
        target_id = first_row.id

        with pytest.raises((IntegrityError, OperationalError)):
            db.execute(
                text("UPDATE audit_logs SET action = 'tampered.action' WHERE id = :id"),
                {"id": target_id},
            )
        db.rollback()

        with pytest.raises((IntegrityError, OperationalError)):
            db.execute(
                text("DELETE FROM audit_logs WHERE id = :id"),
                {"id": target_id},
            )
        db.rollback()

        # Synthetic tamper detection: bypass trigger in this isolated test DB and tamper with a row
        db.execute(text("DROP TRIGGER IF EXISTS trg_audit_logs_no_update"))
        db.execute(
            text("UPDATE audit_logs SET action = 'tampered.bypass' WHERE id = :id"),
            {"id": target_id},
        )
        db.commit()

        tampered = verify_audit_log_hash_chain(db)
        assert tampered["valid"] is False
        assert tampered["broken_entry_id"] == target_id
        assert "entry_hash mismatch" in (tampered["reason"] or "")


def test_activity_endpoint_rate_limited_to_30_per_minute(client):
    admin_h, _ = _register_admin(client)
    op_h, _ = _create_user(client, admin_h, "operator", "prv005.rl.op@example.com")

    for i in range(ACTIVITY_RATE_LIMIT_MAX_PER_MIN):
        res = client.post("/api/security/activity", headers=op_h, json={"screen": "overview"})
        assert res.status_code == 204, f"Failed on request #{i + 1}: {res.text}"

    # 31st request within 60s MUST be throttled with HTTP 429 + Retry-After
    blocked = client.post("/api/security/activity", headers=op_h, json={"screen": "overview"})
    assert blocked.status_code == 429, blocked.text
    assert int(blocked.headers.get("retry-after", "0")) >= 1

    # Independent user bucket is unaffected
    other = client.post("/api/security/activity", headers=admin_h, json={"screen": "overview"})
    assert other.status_code == 204


def test_middleware_case_insensitive_bearer_dedup_and_deleted_actor_fk_guard(client):
    admin_h, admin_id = _register_admin(client)
    token = admin_h["Authorization"].split(" ", 1)[1]

    # Lowercase "bearer " header must still resolve actor user_id in middleware audit log
    site_res = client.post(
        "/api/sites",
        headers={"Authorization": f"bearer {token}"},
        json={"name": "Lowercase Bearer Site", "code": "LBEAR-1", "site_type": "OFFICE"},
    )
    assert site_res.status_code == 201, site_res.text

    # Read-only POST /api/search/events must NOT generate generic api.search.post spam
    sr = client.post("/api/search/events", headers=admin_h, json={})
    assert sr.status_code == 200, sr.text

    SessionFactory = app.state.security_log_session_factory
    with SessionFactory() as db:
        mw_rows = db.scalars(
            select(AuditLog).where(AuditLog.action == "api.sites.post")
        ).all()
        assert mw_rows, "Expected api.sites.post middleware audit row"
        assert mw_rows[-1].user_id == admin_id

        spam_rows = db.scalars(
            select(AuditLog).where(AuditLog.action == "api.search.post")
        ).all()
        assert spam_rows == []

    # Deleted-actor FK guard: issue token for a user, delete user directly, call an endpoint
    # that triggers middleware audit (401 on a POST to /api/sites) — must not crash or fail FK
    op_h, op_id = _create_user(client, admin_h, "operator", "prv005.delactor@example.com")
    del_r = client.delete(f"/api/security/users/{op_id}", headers=admin_h)
    assert del_r.status_code == 200
    resp_after_del = client.post(
        "/api/sites",
        headers=op_h,
        json={"name": "Ghost Site", "code": "GHOST-1", "site_type": "OFFICE"},
    )
    assert resp_after_del.status_code == 401
    with SessionFactory() as db:
        ghost_audits = db.scalars(
            select(AuditLog)
            .where(AuditLog.action == "api.sites.post")
            .order_by(AuditLog.chain_seq.desc())
            .limit(1)
        ).all()
        assert ghost_audits
        assert ghost_audits[0].user_id is None
        assert ghost_audits[0].details.get("deleted_actor_id") == op_id


def test_alembic_0024_upgrade_backfill_and_downgrade_reversibility(tmp_path: Path, monkeypatch):
    db_file = tmp_path / "alembic_0024_test.sqlite3"
    db_url = f"sqlite:///{db_file}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setattr(settings, "database_url", db_url)

    backend_dir = Path(__file__).resolve().parents[1]
    cfg = Config(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "migrations"))
    cfg.set_main_option("sqlalchemy.url", db_url)

    # Upgrade to 0023 first and insert legacy audit_logs rows without hash chain
    command.upgrade(cfg, "c9e4a1f6b823")
    eng = create_engine(db_url)
    with eng.begin() as conn:
        for idx in range(1, 4):
            conn.execute(
                text(
                    "INSERT INTO audit_logs (id, user_id, action, entity_type, entity_id, details, created_at) "
                    "VALUES (:id, NULL, :action, 'legacy', :eid, :details, :ts)"
                ),
                {
                    "id": f"00000000-0000-0000-0000-00000000000{idx}",
                    "action": f"legacy.event.{idx}",
                    "eid": str(idx),
                    "details": f'{{"idx": {idx}}}',
                    "ts": f"2026-12-01 10:00:0{idx}+00:00",
                },
            )

    # Upgrade to 0024 (head) -> backfills chain & installs triggers
    command.upgrade(cfg, "head")
    Sess = sessionmaker(bind=eng, autoflush=False, expire_on_commit=False)
    with Sess() as db:
        check = verify_audit_log_hash_chain(db)
        assert check["valid"] is True, check
        assert check["checked_entries"] == 3
        assert check["first_seq"] == 1
        assert check["last_seq"] == 3

        with pytest.raises((IntegrityError, OperationalError)):
            db.execute(text("UPDATE audit_logs SET action = 'evil'"))
        db.rollback()

        with pytest.raises((IntegrityError, OperationalError)):
            db.execute(text("DELETE FROM audit_logs"))
        db.rollback()

    # Downgrade cleanly back to 0023, then re-upgrade to head
    command.downgrade(cfg, "c9e4a1f6b823")
    command.upgrade(cfg, "head")
    with Sess() as db:
        check2 = verify_audit_log_hash_chain(db)
        assert check2["valid"] is True, check2
        assert check2["checked_entries"] == 3
    eng.dispose()
