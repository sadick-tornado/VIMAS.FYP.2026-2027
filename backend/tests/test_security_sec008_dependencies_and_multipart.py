"""Security regression tests for VIMAS-AUD-SEC-008 (Starlette multipart DoS guard & dependency floors)."""
from __future__ import annotations

import importlib.metadata as meta
import re
from pathlib import Path

import pytest

BACKEND_APP_DIR = Path(__file__).resolve().parents[1] / "app"


def _parse_version(raw: str) -> tuple[int, ...]:
    nums = [int(n) for n in re.findall(r"\d+", raw.split("+")[0])]
    return tuple(nums[:3])


@pytest.mark.parametrize(
    "charset",
    [
        "punycode",
        '"punycode"',
        "PUNYCODE",
        "utf-7",
        "hz",
        "iso2022_jp",
    ],
)
def test_sec008_multipart_punycode_and_exotic_charsets_rejected_415(client, charset):
    body = b"------sec008\r\nContent-Disposition: form-data; name=\"file\"; filename=\"a.mp4\"\r\n\r\nx\r\n------sec008--\r\n"
    for endpoint in ("/api/analysis", "/api/analysis/batch"):
        res = client.post(
            endpoint,
            content=body,
            headers={"Content-Type": f"multipart/form-data; boundary=----sec008; charset={charset}"},
        )
        assert res.status_code == 415, f"{endpoint} charset={charset} -> {res.status_code} {res.text}"
        assert "Unsupported multipart charset" in res.text


def test_sec008_utf8_and_default_multipart_pass_charset_guard(client):
    body = b"------sec008\r\nContent-Disposition: form-data; name=\"file\"; filename=\"a.mp4\"\r\n\r\nx\r\n------sec008--\r\n"
    for ct in (
        "multipart/form-data; boundary=----sec008",
        "multipart/form-data; boundary=----sec008; charset=utf-8",
        'multipart/form-data; boundary=----sec008; charset="UTF-8"',
        "multipart/form-data; boundary=----sec008; charset=us-ascii",
    ):
        res = client.post("/api/analysis", content=body, headers={"Content-Type": ct})
        # Passes ASGI charset guard and reaches route auth (401 unauthenticated, NOT 415)
        assert res.status_code == 401, (ct, res.status_code, res.text)


def test_sec008_oversized_multipart_content_type_rejected_400(client):
    huge_ct = "multipart/form-data; boundary=" + ("a" * 600)
    res = client.post("/api/analysis", content=b"", headers={"Content-Type": huge_ct})
    assert res.status_code == 400


def test_sec008_installed_security_package_floors():
    assert _parse_version(meta.version("starlette")) >= (1, 11, 2)
    assert _parse_version(meta.version("fastapi")) >= (0, 169, 1)
    assert _parse_version(meta.version("cryptography")) >= (46, 0, 7)
    assert _parse_version(meta.version("python-multipart")) >= (0, 0, 34)
    assert _parse_version(meta.version("pytest")) >= (9, 0, 3)


def test_sec008_static_reachability_no_vulnerable_crypto_or_pillow_apis():
    forbidden = ("PIL.ImageMath", "ImageMath", "decode_gif", "_extract_tar", "SECT163", "SECT233", "SECT283", "SECT409", "SECT571")
    for py_file in BACKEND_APP_DIR.rglob("*.py"):
        text = py_file.read_text(encoding="utf-8", errors="ignore")
        for token in forbidden:
            assert token not in text, f"Unexpected reference to {token!r} in {py_file}"
