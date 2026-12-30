"""Canonical HTTP response header safety utilities (VIMAS-AUD-SEC-015)."""

from __future__ import annotations

from pathlib import Path
import re
from typing import Literal
from urllib.parse import quote

_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")
_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]")
_MAX_FILENAME_LEN = 120


def sanitize_download_filename(raw_name: str | None, *, fallback: str = "download") -> str:
    """Return a strict ASCII allowlist filename safe for ``Content-Disposition`` headers.

    Strips path separators, control/CRLF characters, quotes, semicolons, Unicode RTL
    overrides, and leading dots (preventing hidden dotfiles and header injection).
    """
    cleaned = _CONTROL_CHARS_RE.sub("", str(raw_name or "")).replace("\\", "/")
    base = Path(cleaned).name
    safe = _SAFE_FILENAME_RE.sub("_", base).lstrip(".")
    safe = re.sub(r"_+", "_", safe).strip("_")
    if not safe or safe in {".", ".."}:
        safe = _SAFE_FILENAME_RE.sub("_", fallback).lstrip(".") or "download"
    if len(safe) > _MAX_FILENAME_LEN:
        p = Path(safe)
        suffix = p.suffix[:16]
        stem = p.stem[: max(1, _MAX_FILENAME_LEN - len(suffix))]
        safe = f"{stem}{suffix}"
    return safe


def build_content_disposition(
    disposition: Literal["attachment", "inline"],
    raw_name: str | None,
    *,
    fallback: str = "download",
) -> str:
    """Build an RFC 6266 / RFC 5987 safe ``Content-Disposition`` header value."""
    disp = "attachment" if disposition == "attachment" else "inline"
    safe = sanitize_download_filename(raw_name, fallback=fallback)
    encoded = quote(safe, safe="A-Za-z0-9._-")
    return f"{disp}; filename=\"{safe}\"; filename*=UTF-8''{encoded}"
