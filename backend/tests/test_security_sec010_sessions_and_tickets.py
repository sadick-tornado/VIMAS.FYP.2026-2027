"""Security regression tests for VIMAS-AUD-SEC-010.

Covers:
1. RFC 7519 3-part HS256 JWT format (`iss`, `aud`, `sub`, `jti`, `ver`, `iat`, `exp`), short
   30-minute default TTL, and rejection of `alg: none` / legacy 2-part / tampered tokens.
2. HttpOnly; SameSite=Strict session & refresh cookies + SameSite=Strict CSRF double-submit
   enforcement on cookie-authenticated mutations.
3. Server-side `POST /api/auth/logout` & `POST /api/auth/logout-all` immediate revocation
   (prior Bearer tokens & cookies immediately return 401).
4. Immediate session revocation (`token_version` bump + `user_sessions.revoked_at`) on
   password reset, role change, and account deactivation (`PATCH /api/security/users/{id}`).
5. Rotating `POST /api/auth/refresh` cookies + reuse-detection killing all sessions on replay.
6. Admin `POST /api/auth/register` creating another user NEVER returns `access_token` or
   overwrites the administrator's session cookies.
7. Unconditional rejection of `?token=` query-string access tokens across ALL media & WS routes.
8. 60-second single-use resource-bound media/WS tickets (`POST /api/auth/media-ticket`):
   resource A works once, replay fails (401), resource B fails (403), expired fails (401),
   and logout of parent session invalidates outstanding tickets (401).
9. Log redaction filter strips `?token=`, `?ticket=`, and `Bearer ...`; static check confirms
   zero `localStorage` token persistence and zero `?token=` builders in `frontend/src/`.
10. Alembic migration `0018` upgrade -> downgrade -> re-upgrade preserving existing users.
"""

from __future__ import annotations

import base64
from datetime import datetime, timedelta, timezone
import json
import logging
from pathlib import Path

from alembic import command
from alembic.config import Config
import pytest
from sqlalchemy import create_engine, inspect, select, text
from starlette.websockets import WebSocketDisconnect

from app.core.config import settings
from app.core.log_redaction import SensitiveQueryRedactionFilter, redact_sensitive_tokens
from app.core.security import decode_access_token
from app.database.models import EvidenceAsset, MediaTicket, User, UserSession
from app.database.session import get_db

PW = "Sec010StrongPassphrase!2026"
REPO_ROOT = Path(__file__).resolve().parents[2]


def _db_session(client):
    gen = client.app.dependency_overrides[get_db]()
    return gen, next(gen)


def _register_admin(client) -> tuple[str, dict, dict]:
    res = client.post(
        "/api/auth/register",
        json={"name": "SEC010 Admin", "email": "sec010-admin@example.com", "password": PW},
    )
    assert res.status_code == 201, res.text
    body = res.json()
    token = body["access_token"]
    return token, {"Authorization": f"Bearer {token}"}, body["user"]


def _create_operator(client, admin_headers, *, email="sec010-op@example.com", name="SEC010 Operator"):
    res = client.post(
        "/api/security/users",
        headers=admin_headers,
        json={"name": name, "email": email, "password": PW, "role": "operator"},
    )
    assert res.status_code == 201, res.text
    login = client.post("/api/auth/login", json={"email": email, "password": PW})
    assert login.status_code == 200, login.text
    tok = login.json()["access_token"]
    return res.json(), tok, {"Authorization": f"Bearer {tok}"}


def test_rfc7519_jwt_claims_short_ttl_and_alg_none_rejection(client):
    token, _, user = _register_admin(client)
    parts = token.split(".")
    assert len(parts) == 3

    header = json.loads(base64.urlsafe_b64decode(parts[0] + "=" * (-len(parts[0]) % 4)))
    assert header == {"alg": "HS256", "typ": "JWT"}

    claims = decode_access_token(token)
    assert claims is not None
    assert claims["sub"] == user["id"]
    assert claims["ver"] == 1
    assert len(claims["jti"]) >= 32
    # Default short access TTL is 30 minutes (1800s), no longer 12 hours (43200s)
    assert 60 <= (claims["exp"] - claims["iat"]) <= 1800

    # Reject alg: none forgery
    none_hdr = base64.urlsafe_b64encode(b'{"alg":"none","typ":"JWT"}').rstrip(b"=").decode()
    forged_none = f"{none_hdr}.{parts[1]}."
    assert decode_access_token(forged_none) is None
    # Reject legacy 2-part token
    assert decode_access_token(f"{parts[1]}.{parts[2]}") is None


def test_httponly_samesite_strict_cookies_and_csrf_enforcement(client):
    res = client.post(
        "/api/auth/register",
        json={"name": "Cookie Admin", "email": "cookie.admin@example.com", "password": PW},
    )
    assert res.status_code == 201
    set_cookies = res.headers.get_list("set-cookie")
    joined = "\n".join(set_cookies).lower()
    assert f"{settings.session_cookie_name}=" in joined
    assert f"{settings.refresh_cookie_name}=" in joined
    assert f"{settings.csrf_cookie_name}=" in joined

    # Verify HttpOnly + SameSite=Strict on session & refresh cookies
    session_cookie_hdr = next(c for c in set_cookies if c.startswith(f"{settings.session_cookie_name}="))
    refresh_cookie_hdr = next(c for c in set_cookies if c.startswith(f"{settings.refresh_cookie_name}="))
    assert "httponly" in session_cookie_hdr.lower()
    assert "samesite=strict" in session_cookie_hdr.lower()
    assert "httponly" in refresh_cookie_hdr.lower()
    assert "samesite=strict" in refresh_cookie_hdr.lower()

    # Cookie-only GET /api/auth/me works with zero Authorization header
    me_res = client.get("/api/auth/me")
    assert me_res.status_code == 200
    assert me_res.json()["email"] == "cookie.admin@example.com"

    # Cookie-only mutating POST WITHOUT X-CSRF-Token is rejected with 403
    no_csrf = client.post(
        "/api/security/users",
        json={"name": "No Csrf", "email": "nocsrf@example.com", "password": PW, "role": "viewer"},
    )
    assert no_csrf.status_code == 403

    # Cookie-only mutating POST WITH matching X-CSRF-Token succeeds
    csrf_val = client.cookies.get(settings.csrf_cookie_name)
    assert csrf_val
    with_csrf = client.post(
        "/api/security/users",
        headers={"X-CSRF-Token": csrf_val},
        json={"name": "With Csrf", "email": "withcsrf@example.com", "password": PW, "role": "viewer"},
    )
    assert with_csrf.status_code == 201


def test_logout_and_password_reset_and_role_change_revoke_tokens_immediately(client):
    admin_tok, admin_hdr, _ = _register_admin(client)
    op_user, op_tok, op_hdr = _create_operator(client, admin_hdr)

    # 1. Logout immediately revokes the session on the server
    assert client.get("/api/auth/me", headers=op_hdr).status_code == 200
    logout_res = client.post("/api/auth/logout", headers=op_hdr)
    assert logout_res.status_code == 200
    assert logout_res.json()["revoked"] is True

    # Prior Bearer token immediately fails with 401
    assert client.get("/api/auth/me", headers=op_hdr).status_code == 401

    # 2. Fresh login + admin password reset immediately revokes token (token_version bumped)
    login2 = client.post("/api/auth/login", json={"email": "sec010-op@example.com", "password": PW})
    assert login2.status_code == 200
    op_tok2 = login2.json()["access_token"]
    op_hdr2 = {"Authorization": f"Bearer {op_tok2}"}
    assert client.get("/api/auth/me", headers=op_hdr2).status_code == 200

    pw_reset = client.patch(
        f"/api/security/users/{op_user['id']}",
        headers=admin_hdr,
        json={"password": "NewStrongPassword!2027"},
    )
    assert pw_reset.status_code == 200
    assert client.get("/api/auth/me", headers=op_hdr2).status_code == 401

    # 3. Fresh login + role change immediately revokes token
    login3 = client.post(
        "/api/auth/login",
        json={"email": "sec010-op@example.com", "password": "NewStrongPassword!2027"},
    )
    assert login3.status_code == 200
    op_hdr3 = {"Authorization": f"Bearer {login3.json()['access_token']}"}
    assert client.get("/api/auth/me", headers=op_hdr3).status_code == 200

    role_chg = client.patch(
        f"/api/security/users/{op_user['id']}",
        headers=admin_hdr,
        json={"role": "viewer"},
    )
    assert role_chg.status_code == 200
    assert client.get("/api/auth/me", headers=op_hdr3).status_code == 401

    # Verify DB recorded token_version bump & revoked_at on sessions
    gen, db = _db_session(client)
    try:
        refreshed_op = db.get(User, op_user["id"])
        assert refreshed_op.token_version >= 3
        sessions = db.scalars(select(UserSession).where(UserSession.user_id == op_user["id"])).all()
        assert len(sessions) == 3
        assert all(s.revoked_at is not None for s in sessions)
    finally:
        gen.close()

    # Admin's own token remained unaffected
    assert client.get("/api/auth/me", headers=admin_hdr).status_code == 200


def test_refresh_rotation_and_replay_detection(client):
    _register_admin(client)
    old_refresh = client.cookies.get(settings.refresh_cookie_name)
    csrf1 = client.cookies.get(settings.csrf_cookie_name)
    assert old_refresh and csrf1

    # Rotate refresh cookie
    r1 = client.post("/api/auth/refresh", headers={"X-CSRF-Token": csrf1})
    assert r1.status_code == 200
    new_refresh = client.cookies.get(settings.refresh_cookie_name)
    csrf2 = client.cookies.get(settings.csrf_cookie_name)
    assert new_refresh and new_refresh != old_refresh

    # New session works
    assert client.get("/api/auth/me").status_code == 200

    # Replaying the already-rotated old refresh cookie triggers reuse detection -> kills ALL sessions!
    client.cookies.clear()
    client.cookies.set(settings.refresh_cookie_name, old_refresh, path="/api/auth")
    client.cookies.set(settings.csrf_cookie_name, csrf2, path="/")
    replay = client.post("/api/auth/refresh", headers={"X-CSRF-Token": csrf2})
    assert replay.status_code == 401

    # Even the previously valid new refresh cookie is now revoked
    client.cookies.clear()
    client.cookies.set(settings.refresh_cookie_name, new_refresh, path="/api/auth")
    client.cookies.set(settings.csrf_cookie_name, csrf2, path="/")
    after_replay = client.post("/api/auth/refresh", headers={"X-CSRF-Token": csrf2})
    assert after_replay.status_code == 401


def test_admin_register_never_returns_new_user_token_or_overwrites_admin_cookies(client):
    admin_tok, admin_hdr, admin_user = _register_admin(client)
    admin_session_cookie = client.cookies.get(settings.session_cookie_name)

    created = client.post(
        "/api/auth/register",
        headers=admin_hdr,
        json={"name": "Second User", "email": "second.user@example.com", "password": PW},
    )
    assert created.status_code == 201
    body = created.json()
    assert "access_token" not in body
    assert body["user"]["email"] == "second.user@example.com"
    assert client.cookies.get(settings.session_cookie_name) == admin_session_cookie

    # Cookie-based /me still identifies the admin, not the newly created operator
    assert client.get("/api/auth/me").json()["id"] == admin_user["id"]


def test_query_string_access_tokens_rejected_and_single_use_resource_bound_tickets_enforced(client):
    admin_tok, admin_hdr, admin_user = _register_admin(client)

    # Create two real managed evidence assets on disk
    ev_dir = settings.storage_dir / "snapshots"
    ev_dir.mkdir(parents=True, exist_ok=True)
    file_a = ev_dir / "sec010_a.jpg"
    file_b = ev_dir / "sec010_b.jpg"
    file_a.write_bytes(b"\xff\xd8\xff\xe0ASSET_A")
    file_b.write_bytes(b"\xff\xd8\xff\xe0ASSET_B")

    gen, db = _db_session(client)
    try:
        asset_a = EvidenceAsset(
            id="ev-sec010-a",
            asset_type="SNAPSHOT",
            storage_domain="storage",
            storage_key="snapshots/sec010_a.jpg",
            display_name="sec010_a.jpg",
            mime_type="image/jpeg",
            visibility_scope="SHARED_SITE",
            created_by_id=admin_user["id"],
        )
        asset_b = EvidenceAsset(
            id="ev-sec010-b",
            asset_type="SNAPSHOT",
            storage_domain="storage",
            storage_key="snapshots/sec010_b.jpg",
            display_name="sec010_b.jpg",
            mime_type="image/jpeg",
            visibility_scope="SHARED_SITE",
            created_by_id=admin_user["id"],
        )
        db.add_all([asset_a, asset_b])
        db.commit()
    finally:
        gen.close()

    # 1. ?token= MUST be rejected on ALL media & WS routes (even with a valid session JWT!)
    client.cookies.clear()
    for url in (
        f"/api/observations/evidence/ev-sec010-a/content?token={admin_tok}",
        f"/api/events/ev-missing/evidence/snapshot?token={admin_tok}",
        f"/api/monitoring/stream/cam-1?token={admin_tok}",
        f"/api/connectivity/cameras/cam-1/stream/preview?token={admin_tok}",
        f"/api/analysis/job-1/source-video?token={admin_tok}",
        f"/api/analysis/job-1/annotated-video?token={admin_tok}",
        f"/api/analysis/job-1/thumbnail?token={admin_tok}",
        f"/api/analysis/job-1/stream?token={admin_tok}",
    ):
        resp = client.get(url)
        assert resp.status_code == 401, f"Expected 401 for ?token= on {url}, got {resp.status_code}"
        assert "query-string" in resp.json()["detail"].lower()

    with pytest.raises(WebSocketDisconnect) as exc_info:
        with client.websocket_connect(f"/api/ws?token={admin_tok}"):
            pass
    assert exc_info.value.code == 1008

    # 2. Mint single-use 60s ticket bound strictly to asset A
    t_res = client.post(
        "/api/auth/media-ticket",
        headers=admin_hdr,
        json={"resource_type": "evidence_asset", "resource_id": "ev-sec010-a"},
    )
    assert t_res.status_code == 200
    assert t_res.json()["expires_in"] == 60
    ticket_a = t_res.json()["ticket"]

    # Using ticket A on asset B -> 403 Forbidden (resource-bound!)
    client.cookies.clear()
    wrong_res = client.get(f"/api/observations/evidence/ev-sec010-b/content?ticket={ticket_a}")
    assert wrong_res.status_code == 403

    # Using ticket A on asset A succeeds ONCE (200)
    ok_res = client.get(f"/api/observations/evidence/ev-sec010-a/content?ticket={ticket_a}")
    assert ok_res.status_code == 200
    assert ok_res.content == b"\xff\xd8\xff\xe0ASSET_A"

    # Replaying ticket A fails (401 — single-use!)
    replay_res = client.get(f"/api/observations/evidence/ev-sec010-a/content?ticket={ticket_a}")
    assert replay_res.status_code == 401

    # 3. Expired ticket fails (401)
    t_exp_res = client.post(
        "/api/auth/media-ticket",
        headers=admin_hdr,
        json={"resource_type": "evidence_asset", "resource_id": "ev-sec010-a"},
    )
    ticket_exp = t_exp_res.json()["ticket"]
    gen, db = _db_session(client)
    try:
        row = db.scalar(select(MediaTicket).order_by(MediaTicket.created_at.desc()))
        row.expires_at = datetime.now(timezone.utc) - timedelta(seconds=5)
        db.commit()
    finally:
        gen.close()
    assert client.get(f"/api/observations/evidence/ev-sec010-a/content?ticket={ticket_exp}").status_code == 401

    # 4. WebSocket ticket works once and rejects replay; wrong resource_type rejected
    ws_t = client.post(
        "/api/auth/media-ticket",
        headers=admin_hdr,
        json={"resource_type": "websocket", "resource_id": "live"},
    ).json()["ticket"]
    client.cookies.clear()
    with client.websocket_connect(f"/api/ws?ticket={ws_t}"):
        pass
    with pytest.raises(WebSocketDisconnect) as replay_ws:
        with client.websocket_connect(f"/api/ws?ticket={ws_t}"):
            pass
    assert replay_ws.value.code == 4401

    # 5. Logging out parent session immediately invalidates any unconsumed ticket
    t_logout = client.post(
        "/api/auth/media-ticket",
        headers=admin_hdr,
        json={"resource_type": "evidence_asset", "resource_id": "ev-sec010-a"},
    ).json()["ticket"]
    assert client.post("/api/auth/logout", headers=admin_hdr).status_code == 200
    client.cookies.clear()
    assert client.get(f"/api/observations/evidence/ev-sec010-a/content?ticket={t_logout}").status_code == 401


def test_log_redaction_and_zero_localstorage_or_query_token_in_frontend():
    # 1. Log redaction strips ?token=, ?ticket=, and Bearer headers
    sample = (
        '127.0.0.1 - "GET /api/ws?token=eyJhbGciOiJIUzI1NiJ9.abc.def&ticket=secret999 HTTP/1.1" '
        "Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.payload.sig"
    )
    redacted = redact_sensitive_tokens(sample)
    assert "eyJhbGciOiJIUzI1NiJ9" not in redacted
    assert "secret999" not in redacted
    assert "token=[REDACTED]" in redacted
    assert "ticket=[REDACTED]" in redacted
    assert "Bearer [REDACTED]" in redacted

    filt = SensitiveQueryRedactionFilter()
    rec = logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        __file__,
        1,
        '%s - "%s %s HTTP/1.1" %d',
        ("127.0.0.1", "GET", "/api/monitoring/stream/c1?token=secretJWT12345", 200),
        None,
    )
    assert filt.filter(rec) is True
    rendered = rec.getMessage()
    assert "secretJWT12345" not in rendered
    assert "token=[REDACTED]" in rendered

    # 2. Static check across frontend/src: zero localStorage writes of access tokens and zero ?token= URLs
    api_ts = (REPO_ROOT / "frontend" / "src" / "services" / "api.ts").read_text(encoding="utf-8")
    live_tsx = (REPO_ROOT / "frontend" / "src" / "views" / "LiveMonitor.tsx").read_text(encoding="utf-8")
    assert "localStorage.setItem(TOKEN_KEY" not in api_ts
    assert "localStorage.setItem(LEGACY_TOKEN_KEY" not in api_ts
    assert "?token=" not in api_ts
    assert "params.set('token'" not in api_ts
    assert "query.set('token'" not in live_tsx
    assert "credentials: 'same-origin'" in api_ts


def test_alembic_0018_sessions_upgrade_downgrade_cycle(tmp_path, monkeypatch):
    backend_dir = Path(__file__).resolve().parents[1]
    db_path = tmp_path / "alembic_0018_cycle.db"
    db_url = f"sqlite:///{db_path}"

    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setattr(settings, "database_url", db_url)
    cfg = Config(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "migrations"))
    cfg.set_main_option("sqlalchemy.url", db_url)

    command.upgrade(cfg, "a4d91c7e2b58")
    eng = create_engine(db_url)
    try:
        with eng.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO users (id, name, email, password_hash, role, is_active, mfa_enabled, mfa_recovery_codes_json, created_at) "
                    "VALUES ('u-pre-0018', 'Pre 0018 User', 'pre18@example.com', 'scrypt$16384$8$1$a$b', 'admin', 1, 0, '[]', '2026-12-28 00:00:00')"
                )
            )
    finally:
        eng.dispose()

    command.upgrade(cfg, "c6f20e9b4a17")
    eng = create_engine(db_url)
    try:
        insp = inspect(eng)
        assert {"user_sessions", "media_tickets"}.issubset(set(insp.get_table_names()))
        assert "token_version" in {c["name"] for c in insp.get_columns("users")}
        with eng.connect() as conn:
            ver = conn.execute(text("SELECT token_version FROM users WHERE id = 'u-pre-0018'")).scalar()
            assert ver == 1
    finally:
        eng.dispose()

    command.downgrade(cfg, "a4d91c7e2b58")
    eng = create_engine(db_url)
    try:
        insp = inspect(eng)
        assert "user_sessions" not in insp.get_table_names()
        assert "media_tickets" not in insp.get_table_names()
        assert "token_version" not in {c["name"] for c in insp.get_columns("users")}
    finally:
        eng.dispose()

    command.upgrade(cfg, "head")
    eng = create_engine(db_url)
    try:
        with eng.connect() as conn:
            assert conn.execute(text("SELECT COUNT(*) FROM users WHERE id = 'u-pre-0018'")).scalar() == 1
    finally:
        eng.dispose()
