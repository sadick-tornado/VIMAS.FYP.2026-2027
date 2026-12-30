"""Security regression tests for VIMAS-AUD-SEC-014 (OWASP CSV Formula Injection Prevention).

Verifies:
1. Canonical ``sanitize_csv_cell`` / ``sanitize_csv_row`` neutralizes all OWASP formula-injection
   vectors, including leading-space, leading-tab, leading-newline/CRLF, and Unicode-whitespace
   bypasses (e.g. ``" =SUM(A1)"``, ``"\\n@SUM(1,1)"``, ``"\\t=HYPERLINK(...)"``).
2. All 3 VIMAS CSV export endpoints — F06 (``POST /api/search/export.csv``), F07
   (``POST /api/reports/export.csv``), and F11 (``POST /api/vehicles/sightings/export.csv``) —
   neutralize every dangerous cell consistently and set ``Cache-Control: private, no-store``.
3. Static codebase check ensures every ``csv.writer`` module in ``backend/app/`` uses
   ``app.core.csv_safety``.
"""

from __future__ import annotations

import csv
from datetime import datetime, timezone
import io
from pathlib import Path

import pytest

from app.core.csv_safety import CSV_FORMULA_TRIGGERS, sanitize_csv_cell, sanitize_csv_row
from app.database.models import (
    CameraInventory,
    Event,
    MediaSource,
    Site,
    VehicleSighting,
)
from app.database.session import get_db
from app.services.search.service import escape_csv_cell

ADMIN_PW = "Sec014Admin!Pass#2026"

OWASP_DANGEROUS_VECTORS = [
    "=1+1",
    "+CMD|'/C calc'!A0",
    "-2+3+cmd|' /C calc'!A0",
    "@SUM(1+1)*cmd|' /C calc'!A0",
    " =SUM(A1)",
    "   +1+1",
    "  -CMD|'/C calc'!A0",
    "\t=HYPERLINK(\"http://evil.example\",\"click\")",
    "\n@SUM(1,1)",
    "\r\n=1+1",
    "\r=CMD|'/C calc'!A0",
    "  \t  =1+1",
    "\u00a0=1+1",
    "\ufeff+2+2",
    "\tbenign_after_tab",
    "\rbenign_after_cr",
]


@pytest.mark.parametrize("payload", OWASP_DANGEROUS_VECTORS)
def test_sanitize_csv_cell_neutralizes_all_owasp_vectors(payload: str):
    out = sanitize_csv_cell(payload)
    assert out.startswith("'"), f"Failed to neutralize {payload!r} -> {out!r}"
    assert "\n" not in out and "\r" not in out
    # Backward-compatible search alias uses identical canonical sanitizer
    assert escape_csv_cell(payload) == out


def test_sanitize_csv_cell_preserves_benign_scalars():
    assert sanitize_csv_cell(None) == ""
    assert sanitize_csv_cell("") == ""
    assert sanitize_csv_cell("Gate North") == "Gate North"
    assert sanitize_csv_cell("T 123 ABC") == "T 123 ABC"
    assert sanitize_csv_cell(42) == "42"
    assert sanitize_csv_cell(0.95) == "0.95"
    assert sanitize_csv_row(["ok", "=1+1", " =SUM(A1)", None]) == ["ok", "'=1+1", "' =SUM(A1)", ""]


def _assert_csv_has_zero_unneutralized_formulas(csv_text: str) -> list[list[str]]:
    rows = list(csv.reader(io.StringIO(csv_text)))
    assert len(rows) >= 2, "Expected header and at least one data row"
    for r_idx, row in enumerate(rows):
        for c_idx, cell in enumerate(row):
            if not cell:
                continue
            stripped = cell.lstrip(" \t\v\f\u00a0\u200b\ufeff")
            assert not (
                cell[0] in ("\t", "\r")
                or (stripped and stripped[0] in CSV_FORMULA_TRIGGERS)
            ), f"Unneutralized CSV formula cell at row={r_idx}, col={c_idx}: {cell!r}"
    return rows


def test_all_f06_f07_f11_csv_endpoints_neutralize_formula_payloads(client):
    reg = client.post(
        "/api/auth/register",
        json={"name": "Sec014 Admin", "email": "sec014-admin@example.com", "password": ADMIN_PW},
    )
    assert reg.status_code == 201, reg.text
    hdr = {"Authorization": f"Bearer {reg.json()['access_token']}"}

    now = datetime.now(timezone.utc)
    override = client.app.dependency_overrides[get_db]
    gen = override()
    db = next(gen)
    try:
        site = Site(
            id="site-sec014",
            name="+CMD|'/C calc'!A0",
            code="S14",
            facility_type="OFFICE",
            timezone="UTC",
            status="ACTIVE",
        )
        cam = CameraInventory(
            id="cam-sec014",
            site_id=site.id,
            code="C14",
            name='\t=HYPERLINK("http://evil.example","open")',
            purpose="GENERAL_MONITORING",
            camera_type="FIXED",
            status="ACTIVE",
        )
        src = MediaSource(
            id="src-sec014",
            source_fingerprint="fp-sec014",
            source_type="LIVE_CAMERA",
            display_name="Source 14",
            storage_domain="live",
            original_key="live/cam-sec014",
            site_id=site.id,
            camera_inventory_id=cam.id,
        )
        ev = Event(
            id="ev-sec014",
            source_id=src.id,
            site_id=site.id,
            camera_inventory_id=cam.id,
            event_type="zone_intrusion",
            title=" =SUM(A1)",
            object_class="\n@SUM(1,1)",
            severity="high",
            status="new",
            occurred_at=now,
            visibility_scope="SHARED_SITE",
        )
        ev2 = Event(
            id="ev-sec014-nl",
            source_id=src.id,
            site_id=site.id,
            camera_inventory_id=cam.id,
            event_type="zone_intrusion",
            title="\n@SUM(1,1)",
            object_class="person",
            severity="high",
            status="new",
            occurred_at=now,
            visibility_scope="SHARED_SITE",
        )
        vs = VehicleSighting(
            id="vs-sec014",
            source_scope_key="vs-scope-sec014",
            source_id=src.id,
            site_id=site.id,
            camera_inventory_id=cam.id,
            raw_ocr_text="=1+1",
            normalized_plate=" =CMD|'/C calc'!A0",
            plate_compact="=CMD",
            verified_plate=" =CMD|'/C calc'!A0",
            watchlist_label="\r\n+2+3",
            vehicle_color="-2+3",
            vehicle_type="@SUM(1,1)",
            first_seen_at=now,
            last_seen_at=now,
            visibility_scope="SHARED_SITE",
        )
        for obj in (site, cam, src, ev, ev2, vs):
            db.add(obj)
            db.flush()
        db.commit()
    finally:
        gen.close()

    # 1. F06 Event Search CSV Export
    r_f06 = client.post("/api/search/export.csv", headers=hdr, json={"filters": {}})
    assert r_f06.status_code == 200, r_f06.text
    assert "no-store" in r_f06.headers.get("cache-control", "").lower()
    rows_f06 = _assert_csv_has_zero_unneutralized_formulas(r_f06.text)
    f06_flat = [c for row in rows_f06[1:] for c in row]
    assert "' =SUM(A1)" in f06_flat
    assert "' @SUM(1,1)" in f06_flat
    assert "'+CMD|'/C calc'!A0" in f06_flat
    assert "'\t=HYPERLINK(\"http://evil.example\",\"open\")" in f06_flat

    # 2. F07 Operational Report CSV Export (including malicious report title + camera/class breakdowns)
    r_f07 = client.post(
        "/api/reports/export.csv",
        headers=hdr,
        json={"preset": "last_7_days", "title": " =CMD|'/C calc'!A0"},
    )
    assert r_f07.status_code == 200, r_f07.text
    assert "no-store" in r_f07.headers.get("cache-control", "").lower()
    rows_f07 = _assert_csv_has_zero_unneutralized_formulas(r_f07.text)
    f07_flat = [c for row in rows_f07[1:] for c in row]
    assert "'=CMD|'/C calc'!A0" in f07_flat
    assert any(c.startswith("'") and "=HYPERLINK" in c for c in f07_flat)

    # 3. F11 Vehicle Sightings CSV Export
    r_f11 = client.post("/api/vehicles/sightings/export.csv", headers=hdr, json={})
    assert r_f11.status_code == 200, r_f11.text
    assert "no-store" in r_f11.headers.get("cache-control", "").lower()
    rows_f11 = _assert_csv_has_zero_unneutralized_formulas(r_f11.text)
    f11_flat = [c for row in rows_f11[1:] for c in row]
    assert "'=1+1" in f11_flat
    assert "' =CMD|'/C calc'!A0" in f11_flat
    assert "' +2+3" in f11_flat
    assert "'-2+3" in f11_flat
    assert "'@SUM(1,1)" in f11_flat
    assert "'+CMD|'/C calc'!A0" in f11_flat


def test_every_backend_csv_writer_uses_canonical_csv_safety():
    app_dir = Path(__file__).resolve().parents[1] / "app"
    writers_found = 0
    for py_file in app_dir.rglob("*.py"):
        text = py_file.read_text(encoding="utf-8")
        if "csv.writer(" in text:
            writers_found += 1
            assert "app.core.csv_safety" in text, (
                f"{py_file} uses csv.writer() without importing app.core.csv_safety"
            )
    assert writers_found >= 3
