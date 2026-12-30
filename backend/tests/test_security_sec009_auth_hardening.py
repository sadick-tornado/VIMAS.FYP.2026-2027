"""Security regression tests for VIMAS-AUD-SEC-009.

Covers:
1. Admin-only /api/auth/check-availability (blocks unauthenticated & non-admin enumeration).
2. Unauthenticated /api/auth/register enumeration closure (authorizes before duplicate checks).
3. Empty-DB initial-admin bootstrap token enforcement (env token & mode-0600 one-time file).
4. Concurrent empty-DB registration race creating exactly one administrator.
5. DB-backed login rate limiting/lockout (429 + Retry-After), anti-spoof IP handling, and IP logging.
6. Constant-time scrypt execution on missing & inactive accounts (timing oracle closure).
7. Parameterized scrypt$n$r$p$salt$digest encoding, legacy 3-part verification + transparent upgrade,
   and NIST SP 800-63B password policy across /register and /security/users.
8. RFC 6238 TOTP MFA lifecycle, encrypted TOTP secret storage, single-use scrypt-hashed recovery
   codes, and optional REQUIRE_ADMIN_MFA enforcement.
9. Alembic migration 0017 upgrade -> downgrade -> re-upgrade cycle with existing users preserved.
"""

from __future__ import annotations

import base64
from concurrent.futures import ThreadPoolExecutor
import hashlib
import os
from pathlib import Path
import stat

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, func, inspect, select, text

from app.api.routes import auth as auth_routes
from app.core.config import settings
from app.core.security import (
    hash_password,
    is_legacy_password_hash,
    totp_code_for_timestamp,
    verify_password,
)
from app.database.models import AuditLog, AuthLoginAttempt, User
from app.database.session import get_db

PW = "Sec009StrongPassphrase!2026"


def _db_session(client):
    gen = client.app.dependency_overrides[get_db]()
    return gen, next(gen)


def _create_admin(client, *, email="sec009-admin@example.com", name="SEC009 Admin") -> tuple[str, dict]:
    res = client.post(
        "/api/auth/register",
        json={"name": name, "email": email, "password": PW},
    )
    assert res.status_code == 201, res.text
    token = res.json()["access_token"]
    return token, {"Authorization": f"Bearer {token}"}


def _create_user_and_login(client, admin_headers, *, name: str, email: str, role: str) -> tuple[dict, dict]:
    created = client.post(
        "/api/security/users",
        headers=admin_headers,
        json={"name": name, "email": email, "password": PW, "role": role},
    )
    assert created.status_code == 201, created.text
    login = client.post("/api/auth/login", json={"email": email, "password": PW})
    assert login.status_code == 200, login.text
    return created.json(), {"Authorization": f"Bearer {login.json()['access_token']}"}


def test_check_availability_requires_admin_and_blocks_enumeration(client):
    _, admin_headers = _create_admin(client)
    _, op_headers = _create_user_and_login(
        client, admin_headers, name="Op User", email="op.sec009@example.com", role="operator"
    )
    _, viewer_headers = _create_user_and_login(
        client, admin_headers, name="Viewer User", email="viewer.sec009@example.com", role="viewer"
    )

    payload = {"name": "SEC009 Admin", "email": "sec009-admin@example.com"}

    # Unauthenticated -> 401
    client.cookies.clear()
    assert client.post("/api/auth/check-availability", json=payload).status_code == 401
    # Operator & Viewer -> 403
    assert client.post("/api/auth/check-availability", headers=op_headers, json=payload).status_code == 403
    assert client.post("/api/auth/check-availability", headers=viewer_headers, json=payload).status_code == 403

    # Admin -> 200
    ok = client.post("/api/auth/check-availability", headers=admin_headers, json=payload)
    assert ok.status_code == 200
    assert ok.json()["available"] is False


def test_register_blocks_unauthenticated_account_enumeration(client):
    _, admin_headers = _create_admin(client)
    _, op_headers = _create_user_and_login(
        client, admin_headers, name="Op Enum", email="op.enum@example.com", role="operator"
    )

    existing_payload = {
        "name": "SEC009 Admin",
        "email": "sec009-admin@example.com",
        "password": PW,
    }
    nonexistent_payload = {
        "name": "Completely Unknown Person",
        "email": "unknown.person@example.com",
        "password": PW,
    }

    # Previously returned 409 for existing and 403 for nonexistent (account enumeration!).
    # Both MUST now return identical 403 before probing user existence.
    client.cookies.clear()
    unauth_existing = client.post("/api/auth/register", json=existing_payload)
    unauth_unknown = client.post("/api/auth/register", json=nonexistent_payload)
    assert unauth_existing.status_code == 403
    assert unauth_unknown.status_code == 403
    assert unauth_existing.json() == unauth_unknown.json()

    # Non-admin operator also gets 403 (not 409)
    op_existing = client.post("/api/auth/register", headers=op_headers, json=existing_payload)
    assert op_existing.status_code == 403


def test_empty_db_bootstrap_requires_configured_token(client, monkeypatch):
    monkeypatch.setattr(settings, "bootstrap_token", "Bootstrap-SEC009-OneTime-Secret-8842")

    # Missing bootstrap token -> 403
    missing = client.post(
        "/api/auth/register",
        json={"name": "First Admin", "email": "first.admin@example.com", "password": PW},
    )
    assert missing.status_code == 403

    # Wrong bootstrap token -> 403
    wrong = client.post(
        "/api/auth/register",
        headers={"X-Bootstrap-Token": "wrong-token-value"},
        json={"name": "First Admin", "email": "first.admin@example.com", "password": PW},
    )
    assert wrong.status_code == 403

    # Valid header token -> 201 admin
    ok = client.post(
        "/api/auth/register",
        headers={"X-Bootstrap-Token": "Bootstrap-SEC009-OneTime-Secret-8842"},
        json={"name": "First Admin", "email": "first.admin@example.com", "password": PW},
    )
    assert ok.status_code == 201
    assert ok.json()["user"]["role"] == "admin"

    # Reusing the bootstrap token after initial admin exists -> 403
    second = client.post(
        "/api/auth/register",
        headers={"X-Bootstrap-Token": "Bootstrap-SEC009-OneTime-Secret-8842"},
        json={"name": "Second Admin", "email": "second.admin@example.com", "password": PW},
    )
    assert second.status_code == 403

    # Verify audit log captured rejected bootstrap attempts with client IP
    gen, db = _db_session(client)
    try:
        rejects = db.scalars(
            select(AuditLog).where(AuditLog.action == "auth.bootstrap_rejected")
        ).all()
        assert len(rejects) == 2
        assert all(bool(row.details.get("ip_address")) for row in rejects)
    finally:
        gen.close()


def test_empty_db_bootstrap_generates_0600_file_and_consumes_it(client, monkeypatch, tmp_path):
    monkeypatch.delenv("VIMAS_TESTING", raising=False)
    monkeypatch.setattr(settings, "bootstrap_token", None)
    monkeypatch.setattr(settings, "storage_dir", tmp_path)

    # First attempt without token fails and provisions mode-0600 token file
    denied = client.post(
        "/api/auth/register",
        json={"name": "File Bootstrap Admin", "email": "file.boot@example.com", "password": PW},
    )
    assert denied.status_code == 403

    token_file = tmp_path / auth_routes.BOOTSTRAP_TOKEN_FILENAME
    assert token_file.is_file()
    mode = stat.S_IMODE(token_file.stat().st_mode)
    assert mode == 0o600
    token_value = token_file.read_text(encoding="utf-8").strip()
    assert len(token_value) >= 32

    # Supplying the file token succeeds and deletes the one-time token file
    ok = client.post(
        "/api/auth/register",
        json={
            "name": "File Bootstrap Admin",
            "email": "file.boot@example.com",
            "password": PW,
            "bootstrap_token": token_value,
        },
    )
    assert ok.status_code == 201
    assert ok.json()["user"]["role"] == "admin"
    assert not token_file.exists()


def test_concurrent_empty_db_registration_race_creates_exactly_one_admin(client, monkeypatch):
    monkeypatch.setattr(settings, "bootstrap_token", "Race-Bootstrap-Token-99102")

    def _attempt(idx: int) -> int:
        resp = client.post(
            "/api/auth/register",
            headers={"X-Bootstrap-Token": "Race-Bootstrap-Token-99102"},
            json={
                "name": f"Concurrent Admin {idx}",
                "email": f"race{idx}@example.com",
                "password": PW,
            },
        )
        return resp.status_code

    with ThreadPoolExecutor(max_workers=6) as pool:
        statuses = list(pool.map(_attempt, range(6)))

    assert statuses.count(201) == 1
    assert statuses.count(403) == 5

    gen, db = _db_session(client)
    try:
        users = db.scalars(select(User)).all()
        assert len(users) == 1
        assert users[0].role == "admin"
    finally:
        gen.close()


def test_login_rate_limiting_lockout_and_ip_logging(client, monkeypatch):
    _create_admin(client)
    monkeypatch.setattr(settings, "auth_rate_limit_max_attempts", 5)
    monkeypatch.setattr(settings, "auth_rate_limit_window_seconds", 900)
    monkeypatch.setattr(settings, "auth_trust_proxy_headers", False)

    # 5 failed logins -> all 401
    for i in range(5):
        resp = client.post(
            "/api/auth/login",
            headers={"X-Forwarded-For": f"203.0.113.{10 + i}"},
            json={"email": "sec009-admin@example.com", "password": f"WrongPassword-{i}!"},
        )
        assert resp.status_code == 401
        assert resp.json()["detail"] == "Invalid email or password"

    # 6th attempt — even with CORRECT password and spoofed X-Forwarded-For — MUST return 429
    locked = client.post(
        "/api/auth/login",
        headers={"X-Forwarded-For": "198.51.100.99"},
        json={"email": "sec009-admin@example.com", "password": PW},
    )
    assert locked.status_code == 429
    assert "retry-after" in {k.lower() for k in locked.headers.keys()}
    assert int(locked.headers["Retry-After"]) >= 1

    # Verify DB-backed AuthLoginAttempt and AuditLog recorded IP & hashed email (zero plaintext email/password)
    gen, db = _db_session(client)
    try:
        attempts = db.scalars(select(AuthLoginAttempt)).all()
        assert len(attempts) == 5
        assert all(a.succeeded is False for a in attempts)
        assert all(a.ip_address != "" for a in attempts)
        # X-Forwarded-For spoofing was ignored when auth_trust_proxy_headers=False
        assert len({a.ip_address for a in attempts}) == 1
        assert all("sec009-admin@example.com" not in a.email_hash for a in attempts)

        rate_audit = db.scalars(
            select(AuditLog).where(AuditLog.action == "auth.login_rate_limited")
        ).all()
        assert len(rate_audit) == 1
        assert rate_audit[0].details.get("ip_address")
        assert rate_audit[0].details.get("retry_after_seconds", 0) >= 1

        fail_audits = db.scalars(
            select(AuditLog).where(AuditLog.action == "auth.login_failed")
        ).all()
        assert len(fail_audits) == 5
        assert all(bool(row.details.get("ip_address")) for row in fail_audits)
        assert all("WrongPassword" not in str(row.details) for row in fail_audits)
    finally:
        gen.close()


def test_login_constant_time_dummy_scrypt_and_identical_401_body(client, monkeypatch):
    _, admin_headers = _create_admin(client)
    inactive_user, _ = _create_user_and_login(
        client, admin_headers, name="Inactive Target", email="inactive.sec009@example.com", role="viewer"
    )
    deact = client.patch(
        f"/api/security/users/{inactive_user['id']}",
        headers=admin_headers,
        json={"is_active": False},
    )
    assert deact.status_code == 200

    dummy_calls = 0
    verify_calls = 0
    real_dummy = auth_routes.dummy_verify_password
    real_verify = auth_routes.verify_password

    def spy_dummy(pw: str) -> bool:
        nonlocal dummy_calls
        dummy_calls += 1
        return real_dummy(pw)

    def spy_verify(pw: str, stored: str) -> bool:
        nonlocal verify_calls
        verify_calls += 1
        return real_verify(pw, stored)

    monkeypatch.setattr(auth_routes, "dummy_verify_password", spy_dummy)
    monkeypatch.setattr(auth_routes, "verify_password", spy_verify)

    r_missing = client.post(
        "/api/auth/login",
        json={"email": "no.such.user@example.com", "password": "SomeRandomPassword!9"},
    )
    r_inactive = client.post(
        "/api/auth/login",
        json={"email": "inactive.sec009@example.com", "password": PW},
    )
    r_wrong_pw = client.post(
        "/api/auth/login",
        json={"email": "sec009-admin@example.com", "password": "IncorrectPassword!9"},
    )

    assert r_missing.status_code == 401
    assert r_inactive.status_code == 401
    assert r_wrong_pw.status_code == 401
    assert r_missing.json() == r_inactive.json() == r_wrong_pw.json() == {"detail": "Invalid email or password"}

    # Missing user executed full dummy scrypt; inactive & active executed full scrypt
    assert dummy_calls == 1
    assert verify_calls == 2


def test_scrypt_parameter_encoding_legacy_compat_and_nist_password_policy(client):
    # 1. New hashes encode scrypt$16384$8$1$<salt>$<digest>
    new_hash = hash_password(PW)
    parts = new_hash.split("$")
    assert len(parts) == 6
    assert parts[:4] == ["scrypt", "16384", "8", "1"]
    assert verify_password(PW, new_hash) is True
    assert verify_password("different-password", new_hash) is False
    assert is_legacy_password_hash(new_hash) is False

    # 2. Legacy 3-part hash still verifies and upgrades transparently on /login
    salt = os.urandom(16)
    legacy_digest = hashlib.scrypt(PW.encode("utf-8"), salt=salt, n=2**14, r=8, p=1)
    legacy_hash = (
        "scrypt$"
        + base64.urlsafe_b64encode(salt).decode("ascii")
        + "$"
        + base64.urlsafe_b64encode(legacy_digest).decode("ascii")
    )
    assert is_legacy_password_hash(legacy_hash) is True
    assert verify_password(PW, legacy_hash) is True

    _, admin_headers = _create_admin(client)
    gen, db = _db_session(client)
    try:
        admin = db.scalar(select(User).where(User.email == "sec009-admin@example.com"))
        admin.password_hash = legacy_hash
        db.commit()
    finally:
        gen.close()

    login_ok = client.post(
        "/api/auth/login",
        json={"email": "sec009-admin@example.com", "password": PW},
    )
    assert login_ok.status_code == 200

    gen, db = _db_session(client)
    try:
        admin = db.scalar(select(User).where(User.email == "sec009-admin@example.com"))
        assert is_legacy_password_hash(admin.password_hash) is False
        assert admin.password_hash.startswith("scrypt$16384$8$1$")
    finally:
        gen.close()

    # 3. NIST SP 800-63B password validation rejects weak / whitespace / repeated / identity passwords
    weak_passwords = [
        "          ",          # 10 spaces
        "  short   ",          # padded < 10 non-edge chars
        "aaaaaaaaaa",          # single repeated character
        "password1234",        # common breached password
        "1234567890",          # common numeric sequence
        "admin123456",         # common admin password
        "weak.user@example.com",  # identical to email
    ]
    for idx, bad_pw in enumerate(weak_passwords):
        res_reg = client.post(
            "/api/auth/register",
            headers=admin_headers,
            json={"name": f"Weak Reg {idx}", "email": "weak.user@example.com", "password": bad_pw},
        )
        assert res_reg.status_code == 422, f"Expected 422 on /register for {bad_pw!r}, got {res_reg.status_code}"

        res_sec = client.post(
            "/api/security/users",
            headers=admin_headers,
            json={"name": f"Weak Sec {idx}", "email": "weak.user@example.com", "password": bad_pw, "role": "viewer"},
        )
        assert res_sec.status_code == 422, f"Expected 422 on /security/users for {bad_pw!r}, got {res_sec.status_code}"

    # Valid passphrase succeeds; PATCH password reset also enforces policy
    created, _ = _create_user_and_login(
        client, admin_headers, name="Policy Check", email="policy.check@example.com", role="viewer"
    )
    bad_patch = client.patch(
        f"/api/security/users/{created['id']}",
        headers=admin_headers,
        json={"password": "password1234"},
    )
    assert bad_patch.status_code == 422


def test_totp_mfa_lifecycle_recovery_codes_and_require_admin_mfa(client, monkeypatch):
    _, admin_headers = _create_admin(client)

    # Optional REQUIRE_ADMIN_MFA blocks admin endpoints until MFA is enabled,
    # while still allowing /api/auth/mfa/setup and /api/auth/mfa/enable.
    monkeypatch.setattr(settings, "require_admin_mfa", True)
    blocked = client.get("/api/security/users", headers=admin_headers)
    assert blocked.status_code == 403
    assert blocked.headers.get("X-MFA-Setup-Required") == "true"

    # 1. Setup MFA
    setup = client.post("/api/auth/mfa/setup", headers=admin_headers)
    assert setup.status_code == 200
    body = setup.json()
    secret_b32 = body["secret"]
    assert body["mfa_enabled"] is False
    assert body["provisioning_uri"].startswith("otpauth://totp/")
    assert secret_b32 in body["provisioning_uri"]

    # Confirm secret is encrypted at rest (never plaintext in DB)
    gen, db = _db_session(client)
    try:
        admin = db.scalar(select(User).where(User.email == "sec009-admin@example.com"))
        assert admin.mfa_secret_encrypted is not None
        assert admin.mfa_secret_encrypted.startswith("mfa-aes256gcm-v1$")
        assert secret_b32 not in admin.mfa_secret_encrypted
    finally:
        gen.close()

    # 2. Invalid code rejected on /enable
    bad_enable = client.post("/api/auth/mfa/enable", headers=admin_headers, json={"code": "000000"})
    assert bad_enable.status_code == 400

    # 3. Valid RFC 6238 TOTP code enables MFA and issues 8 one-time recovery codes
    valid_code = totp_code_for_timestamp(secret_b32)
    enabled = client.post("/api/auth/mfa/enable", headers=admin_headers, json={"code": valid_code})
    assert enabled.status_code == 200
    assert enabled.json()["mfa_enabled"] is True
    recovery_codes = enabled.json()["recovery_codes"]
    assert len(recovery_codes) == 8

    # Recovery codes are stored ONLY as scrypt hashes
    gen, db = _db_session(client)
    try:
        admin = db.scalar(select(User).where(User.email == "sec009-admin@example.com"))
        assert admin.mfa_enabled is True
        assert len(admin.mfa_recovery_codes_json) == 8
        assert all(str(h).startswith("scrypt$16384$8$1$") for h in admin.mfa_recovery_codes_json)
        for plain in recovery_codes:
            assert plain not in str(admin.mfa_recovery_codes_json)
    finally:
        gen.close()

    # Now REQUIRE_ADMIN_MFA permits admin endpoints!
    allowed = client.get("/api/security/users", headers=admin_headers)
    assert allowed.status_code == 200

    # 4. Login without TOTP code fails with 401 + X-MFA-Required
    no_code = client.post(
        "/api/auth/login",
        json={"email": "sec009-admin@example.com", "password": PW},
    )
    assert no_code.status_code == 401
    assert no_code.headers.get("X-MFA-Required") == "true"

    # 5. Login with valid TOTP code succeeds
    with_totp = client.post(
        "/api/auth/login",
        json={
            "email": "sec009-admin@example.com",
            "password": PW,
            "totp_code": totp_code_for_timestamp(secret_b32),
        },
    )
    assert with_totp.status_code == 200
    assert with_totp.json()["user"]["mfa_enabled"] is True

    # 6. Single-use recovery code works ONCE and then fails on replay
    first_recovery = recovery_codes[0]
    with_rec = client.post(
        "/api/auth/login",
        json={
            "email": "sec009-admin@example.com",
            "password": PW,
            "recovery_code": first_recovery,
        },
    )
    assert with_rec.status_code == 200

    replay_rec = client.post(
        "/api/auth/login",
        json={
            "email": "sec009-admin@example.com",
            "password": PW,
            "recovery_code": first_recovery,
        },
    )
    assert replay_rec.status_code == 401

    # 7. Disable MFA requires both password AND valid TOTP/recovery code
    bad_disable = client.post(
        "/api/auth/mfa/disable",
        headers=admin_headers,
        json={"password": "WrongPassword!99", "code": totp_code_for_timestamp(secret_b32)},
    )
    assert bad_disable.status_code == 401

    good_disable = client.post(
        "/api/auth/mfa/disable",
        headers=admin_headers,
        json={"password": PW, "code": totp_code_for_timestamp(secret_b32)},
    )
    assert good_disable.status_code == 200
    assert good_disable.json()["mfa_enabled"] is False


def test_alembic_0017_auth_hardening_upgrade_downgrade_cycle(tmp_path, monkeypatch):
    backend_dir = Path(__file__).resolve().parents[1]
    db_path = tmp_path / "alembic_0017_cycle.db"
    db_url = f"sqlite:///{db_path}"

    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setattr(settings, "database_url", db_url)
    cfg = Config(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "migrations"))
    cfg.set_main_option("sqlalchemy.url", db_url)

    # Upgrade to 0016 (previous head), insert an existing user row, then upgrade to 0017
    command.upgrade(cfg, "f31e8b40c92a")

    eng = create_engine(db_url)
    try:
        with eng.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO users (id, name, email, password_hash, role, is_active, created_at) "
                    "VALUES ('u-pre-0017', 'Existing Admin', 'existing@example.com', 'scrypt$abc$def', 'admin', 1, '2026-12-28 00:00:00')"
                )
            )
    finally:
        eng.dispose()

    command.upgrade(cfg, "a4d91c7e2b58")

    eng = create_engine(db_url)
    try:
        insp = inspect(eng)
        assert "auth_login_attempts" in insp.get_table_names()
        user_cols = {c["name"] for c in insp.get_columns("users")}
        assert {"mfa_enabled", "mfa_secret_encrypted", "mfa_recovery_codes_json"}.issubset(user_cols)
        with eng.connect() as conn:
            row = conn.execute(
                text("SELECT email, mfa_enabled, mfa_recovery_codes_json FROM users WHERE id = 'u-pre-0017'")
            ).one()
            assert row[0] == "existing@example.com"
            assert bool(row[1]) is False
    finally:
        eng.dispose()

    # Downgrade cleanly back to 0016 and re-upgrade to head
    command.downgrade(cfg, "f31e8b40c92a")
    eng = create_engine(db_url)
    try:
        insp = inspect(eng)
        assert "auth_login_attempts" not in insp.get_table_names()
        user_cols = {c["name"] for c in insp.get_columns("users")}
        assert "mfa_enabled" not in user_cols
    finally:
        eng.dispose()

    command.upgrade(cfg, "head")
    eng = create_engine(db_url)
    try:
        insp = inspect(eng)
        assert "auth_login_attempts" in insp.get_table_names()
        with eng.connect() as conn:
            assert conn.execute(text("SELECT COUNT(*) FROM users WHERE id = 'u-pre-0017'")).scalar() == 1
    finally:
        eng.dispose()
