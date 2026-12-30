"""Canonical OWASP CSV formula-injection neutralization (VIMAS-AUD-SEC-014).

All CSV exporters in VIMAS (F06 event search, F07 operational reports, F11 vehicle
sightings, and any future exports) must sanitize every cell through ``sanitize_csv_cell``
or ``sanitize_csv_row`` before passing rows to ``csv.writer``.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

# OWASP CSV Injection Prevention trigger prefixes (Excel, LibreOffice Calc, Google Sheets)
CSV_FORMULA_TRIGGERS: tuple[str, ...] = ("=", "+", "-", "@", "\t", "\r")
_LEADING_WHITESPACE_CHARS = " \t\v\f\u00a0\u200b\ufeff"


def sanitize_csv_cell(value: Any) -> str:
    """Neutralize spreadsheet formula-injection payloads and flatten line breaks.

    Checks both raw leading control characters (``\\t``, ``\\r``) and leading formula
    triggers after stripping spaces/tabs/Unicode whitespace so payloads such as
    ``" =CMD(...)"``, ``"\\n=1+1"``, ``"\\r\\n+SUM(A1)"``, and ``"\\t@HYPERLINK(...)"``
    cannot bypass neutralization.
    """
    if value is None:
        return ""
    raw = str(value)
    if not raw:
        return ""

    raw_starts_control = raw[0] in ("\t", "\r")
    cleaned = raw.replace("\r\n", " ").replace("\n", " ").replace("\r", " ")
    stripped = cleaned.lstrip(_LEADING_WHITESPACE_CHARS)

    if raw_starts_control or (stripped and stripped[0] in CSV_FORMULA_TRIGGERS):
        return "'" + cleaned
    return cleaned


def sanitize_csv_row(values: Iterable[Any]) -> list[str]:
    """Apply ``sanitize_csv_cell`` to every element in a CSV output row."""
    return [sanitize_csv_cell(v) for v in values]
