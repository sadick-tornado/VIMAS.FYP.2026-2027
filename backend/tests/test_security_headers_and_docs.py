"""Regression tests for Step 33 — VIMAS-AUD-SEC-015 (HTTP Security Headers, Production OpenAPI Lock, Content-Disposition Hardening, rel=noopener noreferrer & .env 0600 Enforcement).

Covers:
1. SecurityHeadersMiddleware emits Content-Security-Policy (strict script-src 'self',
   font-src 'self', frame-ancestors 'none', zero fonts.googleapis.com), X-Content-Type-Options,
   X-Frame-Options, Referrer-Policy, Permissions-Policy, Cross-Origin-Opener-Policy, and
   X-Permitted-Cross-Domain-Policies on API, error, and static SPA responses.
2. Production OpenAPI lock: /docs, /redoc, and /openapi.json return 404 when
   environment='production' and enable_openapi_docs=False; when enable_openapi_docs=True in
   production, unauthenticated -> 401, operator/viewer -> 403, admin -> 200.
3. Canonical RFC 5987 Content-Disposition sanitizer blocks CRLF header injection, quotes,
   semicolons, path traversal, dotfiles, and RTL overrides.
4. Frontend static audit: 0 target="_blank" anchors in frontend/src/ omit noopener or
   noreferrer, and 0 inline <script> bodies or onload= handlers remain in frontend/index.html.
5. POSIX .env permission enforcement: 0644 fails closed with RuntimeError in production and
   warns in development; 0600 passes; live host .env (if present) is mode 0600.
"""

from __future__ import annotations

import os
from pathlib import Path
import re

import pytest

from app.core.config import ROOT, check_env_file_permissions, settings
from app.core.http_safety import build_content_disposition, sanitize_download_filename

PW = "correct-horse-battery"


def _register_admin(client) -> dict[str, str]:
    res = client.post(
        "/api/auth/register",
        json={"name": "Admin SEC15", "email": "sec015-admin@example.com", "password": PW},
    )
    assert res.status_code == 201, res.text
    return {"Authorization": f"Bearer {res.json()['access_token']}"}


def _create_user(client, admin_hdr: dict[str, str], role: str, email: str) -> dict[str, str]:
    res = client.post(
        "/api/security/users",
        headers=admin_hdr,
        json={"name": f"User {role}", "email": email, "password": PW, "role": role},
    )
    assert res.status_code == 201, res.text
    tok = client.post("/api/auth/login", json={"email": email, "password": PW}).json()["access_token"]
    return {"Authorization": f"Bearer {tok}"}


def test_sec015_security_headers_present_on_all_http_responses(client):
    for path in ("/api/health", "/", "/api/nonexistent-route-404"):
        resp = client.get(path)
        headers = {k.lower(): v for k, v in resp.headers.items()}
        csp = headers.get("content-security-policy", "")
        assert "default-src 'self'" in csp, f"Missing default-src on {path}: {csp}"
        assert "script-src 'self'" in csp, f"Missing strict script-src on {path}: {csp}"
        assert "font-src 'self'" in csp, f"Missing self-hosted font-src on {path}: {csp}"
        assert "frame-ancestors 'none'" in csp, f"Missing frame-ancestors on {path}: {csp}"
        assert "fonts.googleapis.com" not in csp
        assert "fonts.gstatic.com" not in csp
        assert headers.get("x-content-type-options") == "nosniff"
        assert headers.get("x-frame-options") == "DENY"
        assert headers.get("referrer-policy") == "no-referrer"
        assert "camera=()" in headers.get("permissions-policy", "")
        assert headers.get("cross-origin-opener-policy") == "same-origin"
        assert headers.get("x-permitted-cross-domain-policies") == "none"


def test_sec015_openapi_docs_blocked_in_production_and_admin_gated_when_enabled(client, monkeypatch):
    admin_hdr = _register_admin(client)
    op_hdr = _create_user(client, admin_hdr, "operator", "sec015-op@example.com")
    vw_hdr = _create_user(client, admin_hdr, "viewer", "sec015-vw@example.com")

    # Development default allows local OpenAPI inspection
    assert client.get("/openapi.json").status_code == 200
    assert client.get("/docs").status_code == 200
    assert client.get("/redoc").status_code == 200

    # Production with ENABLE_OPENAPI_DOCS=false (default): all 3 return 404 even for admin!
    monkeypatch.setattr(settings, "environment", "production")
    monkeypatch.setattr(settings, "enable_openapi_docs", False)
    for ep in ("/docs", "/redoc", "/openapi.json"):
        assert client.get(ep).status_code == 404
        assert client.get(ep, headers=admin_hdr).status_code == 404

    # Production with ENABLE_OPENAPI_DOCS=true: strictly requires admin auth (401/403/200)!
    client.cookies.clear()
    monkeypatch.setattr(settings, "enable_openapi_docs", True)
    for ep in ("/docs", "/redoc", "/openapi.json"):
        assert client.get(ep).status_code == 401
        assert client.get(ep, headers=vw_hdr).status_code == 403
        assert client.get(ep, headers=op_hdr).status_code == 403
        assert client.get(ep, headers=admin_hdr).status_code == 200


def test_sec015_content_disposition_sanitizes_injection_and_traversal():
    evil_names = [
        '../../etc/passwd\r\nX-Injected: 1',
        'report"; filename*=UTF-8\'\'evil.exe; foo="bar.csv',
        '.hidden_secret.env',
        'clip\x00\u202eexe.mp4',
        '   ',
    ]
    for raw in evil_names:
        safe = sanitize_download_filename(raw, fallback="safe.bin")
        assert "\r" not in safe and "\n" not in safe and "\x00" not in safe
        assert '"' not in safe and ";" not in safe and "/" not in safe and "\\" not in safe
        assert not safe.startswith(".")
        assert re.fullmatch(r"[A-Za-z0-9._-]+", safe), safe

        hdr = build_content_disposition("attachment", raw, fallback="safe.bin")
        assert hdr.startswith('attachment; filename="')
        assert "; filename*=UTF-8''" in hdr
        assert "\r" not in hdr and "\n" not in hdr


def test_sec015_frontend_target_blank_and_zero_inline_scripts():
    frontend_src = ROOT / "frontend" / "src"
    blank_tag_re = re.compile(r"<a\b[^>]*target=[\"']_blank[\"'][^>]*>", re.DOTALL)
    offenders: list[str] = []
    for tsx_file in frontend_src.rglob("*.tsx"):
        text = tsx_file.read_text(encoding="utf-8")
        for match in blank_tag_re.finditer(text):
            tag = match.group(0)
            rel_match = re.search(r'rel=["\']([^"\']+)["\']', tag)
            tokens = set((rel_match.group(1).lower().split()) if rel_match else [])
            if not {"noopener", "noreferrer"} <= tokens:
                offenders.append(f"{tsx_file.relative_to(ROOT)}: {tag[:120]}")
    assert offenders == [], f"Unsafe target=_blank anchors found: {offenders}"

    # Verify index.html has zero inline <script> bodies and zero onload= attributes
    index_html = (ROOT / "frontend" / "index.html").read_text(encoding="utf-8")
    assert not re.search(r"\sonload\s*=", index_html, re.IGNORECASE)
    for script_match in re.finditer(r"<script\b([^>]*)>(.*?)</script>", index_html, re.DOTALL | re.IGNORECASE):
        attrs, body = script_match.group(1), script_match.group(2).strip()
        assert "src=" in attrs.lower(), f"Inline <script> without src= found in index.html"
        assert body == "", f"Non-empty inline <script> body found in index.html: {body[:80]}"


def test_sec015_env_file_permissions_enforcement(tmp_path):
    if os.name != "posix":
        pytest.skip("POSIX permission bits only apply on Linux/macOS")

    env_file = tmp_path / ".env"
    env_file.write_text("APP_SECRET=test\n", encoding="utf-8")

    # 0644 warns in development and fails closed in production
    env_file.chmod(0o644)
    ok_dev, mode_dev, msg_dev = check_env_file_permissions(env_file, environment="development")
    assert ok_dev is False
    assert mode_dev == 0o644
    assert msg_dev and "0600" in msg_dev

    with pytest.raises(RuntimeError, match="0600"):
        check_env_file_permissions(env_file, environment="production")

    # 0600 passes in both development and production
    env_file.chmod(0o600)
    ok_prod, mode_prod, msg_prod = check_env_file_permissions(env_file, environment="production")
    assert ok_prod is True
    assert mode_prod == 0o600
    assert msg_prod is None

    # Live repo .env (if present) must already be 0600
    live_env = ROOT / ".env"
    if live_env.is_file():
        assert (live_env.stat().st_mode & 0o077) == 0, f"Live .env is overly permissive: {oct(live_env.stat().st_mode & 0o777)}"
