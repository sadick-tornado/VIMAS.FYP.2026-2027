"""Canonical SQL LIKE/ILIKE wildcard escaping utilities (VIMAS-AUD-SEC-016)."""

from __future__ import annotations

LIKE_ESCAPE_CHAR = "\\"


def escape_like(value: str) -> str:
    """Escape SQL LIKE/ILIKE wildcards (``%``, ``_``) and the escape char ``\\``."""
    return (
        str(value)
        .replace("\\", "\\\\")
        .replace("%", "\\%")
        .replace("_", "\\_")
    )


def like_contains(value: str) -> str:
    """Build a safely escaped substring ``%...%`` pattern for SQL ``.like/.ilike(..., escape='\\\\')``."""
    return f"%{escape_like(value)}%"
