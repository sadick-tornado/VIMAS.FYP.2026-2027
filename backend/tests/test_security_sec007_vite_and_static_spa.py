"""Security regression tests for VIMAS-AUD-SEC-007 (Vite CVE-2026-140097, 0.0.0.0 binding, static SPA serving)."""
from __future__ import annotations

import json
import re
from pathlib import Path

from app.core.config import settings

REPO_ROOT = Path(__file__).resolve().parents[2]
FRONTEND_DIR = REPO_ROOT / "frontend"


def _parse_semver(version: str) -> tuple[int, int, int]:
    m = re.search(r"(\d+)\.(\d+)\.(\d+)", version)
    assert m, f"Unparseable version: {version}"
    return int(m.group(1)), int(m.group(2)), int(m.group(3))


def test_sec007_vite_upgraded_above_cve_2026_140097_and_no_wildcard_binding():
    pkg = json.loads((FRONTEND_DIR / "package.json").read_text(encoding="utf-8"))
    lock = json.loads((FRONTEND_DIR / "package-lock.json").read_text(encoding="utf-8"))

    # 1. Vite version >= 6.4.6 in both package.json and resolved package-lock.json
    declared_vite = pkg["dependencies"]["vite"]
    assert _parse_semver(declared_vite) >= (6, 4, 6), f"package.json vite too old: {declared_vite}"

    resolved_vite = lock["packages"]["node_modules/vite"]["version"]
    assert _parse_semver(resolved_vite) >= (6, 4, 6), f"package-lock.json vite too old: {resolved_vite}"

    # 2. Zero 0.0.0.0 wildcard host binding in package.json, vite.config.ts, and launchers
    for rel in (
        "frontend/package.json",
        "frontend/vite.config.ts",
        "scripts/start_linux.sh",
        "scripts/start_windows.ps1",
    ):
        text = (REPO_ROOT / rel).read_text(encoding="utf-8")
        assert "0.0.0.0" not in text, f"Wildcard 0.0.0.0 binding found in {rel}"

    # 3. Runtime launchers never spawn Vite dev server
    for script_rel in ("scripts/start_linux.sh", "scripts/start_windows.ps1"):
        text = (REPO_ROOT / script_rel).read_text(encoding="utf-8")
        assert "npm run dev" not in text and "run dev" not in text, f"Dev server still launched in {script_rel}"
        assert "SERVE_FRONTEND_DIST" in text, f"Static dist serving not enabled in {script_rel}"


def test_sec007_fastapi_serves_compiled_spa_without_shadowing_api_or_allowing_traversal(
    client, monkeypatch, tmp_path
):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<!doctype html><html><body>VIMAS_SPA_OK</body></html>", encoding="utf-8")
    (dist / "assets" / "app.js").write_text("console.log('vimas');", encoding="utf-8")
    secret_outside = tmp_path / "outside_secret.txt"
    secret_outside.write_text("TOP_SECRET_OUTSIDE_DIST", encoding="utf-8")

    # Default SERVE_FRONTEND_DIST=False preserves JSON root endpoint
    monkeypatch.setattr(settings, "serve_frontend_dist", False)
    monkeypatch.setattr(settings, "frontend_dist_dir", dist)
    r_json = client.get("/")
    assert r_json.status_code == 200
    assert r_json.json()["name"] == "VIMAS"
    assert client.get("/some-spa-route").status_code == 404

    # Enabled SERVE_FRONTEND_DIST=True serves SPA & static files safely
    monkeypatch.setattr(settings, "serve_frontend_dist", True)
    r_root = client.get("/")
    assert r_root.status_code == 200
    assert "VIMAS_SPA_OK" in r_root.text

    r_asset = client.get("/assets/app.js")
    assert r_asset.status_code == 200
    assert "console.log('vimas')" in r_asset.text

    r_spa = client.get("/cameras/live-wall")
    assert r_spa.status_code == 200
    assert "VIMAS_SPA_OK" in r_spa.text

    # /api/* MUST NEVER be shadowed by SPA index.html
    r_api_404 = client.get("/api/nonexistent-endpoint-sec007")
    assert r_api_404.status_code == 404
    assert r_api_404.json() == {"detail": "Not Found"}

    # Path traversal outside frontend/dist cannot read outside files
    r_trav = client.get("/%2e%2e/outside_secret.txt")
    assert r_trav.status_code in (400, 404)
    assert "TOP_SECRET_OUTSIDE_DIST" not in r_trav.text
