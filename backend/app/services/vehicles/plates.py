"""Non-destructive Tanzanian & international license plate formatter, classifier, and viewer masker.

Design invariants:
- NEVER silently mutates uncertain OCR characters (e.g. never substitutes O<->0 or I<->1
  into ``raw_ocr_text``). Raw OCR is always preserved verbatim.
- Classifies ordinary Tanzanian registration plates under the Tanzanian Road Traffic
  (Motor Vehicles Registration) Regulations: ``T 101 AAA`` through ``T 999 ZZZ``,
  with letters ``I`` and ``O`` excluded from the ordinary series.
- Also recognizes special Tanzanian series (motorcycles ``MC``, government ``STK/STJ/SM/SU/DFPA/DFP``,
  police/military ``PT/JW``, diplomatic ``CD``, Zanzibar ``Z``) and generic international formats.
- Provides deterministic plate masking for ``viewer`` role privacy protection.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Any


# Exact ordinary Tanzanian registration series: T + 101..999 + 3 letters (excluding I and O)
_TZ_ORDINARY_STRICT_RE = re.compile(r"^T([1-9][0-9]{2}|[1-9]0[1-9]|[1-9][1-9]0)([A-HJ-NP-Z]{3})$")
# Same structure but allowing I/O or 000..100 so we can emit explicit warnings without mutating OCR
_TZ_ORDINARY_LOOSE_RE = re.compile(r"^T(\d{3})([A-Z]{3})$")

# Tanzanian motorcycles / bajaji: MC 101 AAA .. MC 999 ZZZ
_TZ_MOTORCYCLE_RE = re.compile(r"^MC(\d{3})([A-Z]{3})$")

# Tanzanian government, public institutions, police, defense forces
_TZ_GOV_PREFIXES = ("DFPA", "DFP", "STK", "STJ", "STL", "STM", "SU", "SM", "PT", "JW")
_TZ_GOV_RE = re.compile(r"^(DFPA|DFP|STK|STJ|STL|STM|SU|SM|PT|JW)(\d{2,5})([A-Z]?)$")

# Diplomatic plates in Tanzania: T 123 CD 45 or CD 1234 or T 12 CD 34
_TZ_DIPLOMATIC_RE = re.compile(r"^(?:T(\d{1,3})CD(\d{1,4})|CD(\d{2,5})|T(\d{1,3})CC(\d{1,4}))$")

# Zanzibar plates: Z 123 AB or Z 1234 AB
_TZ_ZANZIBAR_RE = re.compile(r"^Z(\d{3,4})([A-Z]{1,3})$")

# Generic international alphanumeric plate (4–10 chars, must have both letters and digits or valid code)
_GENERIC_INTL_RE = re.compile(r"^[A-Z0-9]{4,10}$")

PLATE_FORMAT_LABELS: dict[str, str] = {
    "TZ_ORDINARY": "Tanzania Ordinary (T 101 AAA–T 999 ZZZ)",
    "TZ_ORDINARY_SUSPECT": "Tanzania Ordinary — Check Excluded Characters (I/O or Range)",
    "TZ_MOTORCYCLE": "Tanzania Motorcycle / Three-Wheeler (MC)",
    "TZ_GOVERNMENT": "Tanzania Government / Public / Defence",
    "TZ_DIPLOMATIC": "Tanzania Diplomatic (CD / CC)",
    "TZ_ZANZIBAR": "Tanzania Zanzibar (Z)",
    "GENERIC_INTERNATIONAL": "International / Other Format",
    "UNRECOGNIZED_FORMAT": "Unrecognized Plate Format",
    "NO_PLATE_READ": "No Plate Read",
}


@dataclass(frozen=True)
class PlateValidationResult:
    raw_ocr_text: str | None
    normalized_plate: str | None
    plate_compact: str | None
    format_class: str
    country: str | None
    format_valid: bool
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "raw_ocr_text": self.raw_ocr_text,
            "normalized_plate": self.normalized_plate,
            "plate_compact": self.plate_compact,
            "plate_format_class": self.format_class,
            "plate_country": self.country,
            "plate_format_valid": self.format_valid,
            "plate_format_warnings": list(self.warnings),
        }


def clean_plate_compact(raw: str | None) -> str:
    """Strip whitespace and punctuation to produce an uppercase alphanumeric search key.

    Does NOT alter letters into digits or vice versa.
    """
    if not raw:
        return ""
    return re.sub(r"[^A-Z0-9]", "", str(raw).upper())


def validate_and_classify_plate(raw_ocr: str | None) -> PlateValidationResult:
    """Validate and format a plate string non-destructively (Tanzania-first)."""
    if raw_ocr is None or not str(raw_ocr).strip():
        return PlateValidationResult(
            raw_ocr_text=None,
            normalized_plate=None,
            plate_compact=None,
            format_class="NO_PLATE_READ",
            country=None,
            format_valid=False,
            warnings=[],
        )

    raw_clean = " ".join(str(raw_ocr).strip().split())
    compact = clean_plate_compact(raw_clean)
    if not compact:
        return PlateValidationResult(
            raw_ocr_text=raw_clean,
            normalized_plate=None,
            plate_compact=None,
            format_class="UNRECOGNIZED_FORMAT",
            country=None,
            format_valid=False,
            warnings=["OCR output contained no alphanumeric characters."],
        )

    warnings: list[str] = []

    # 1. Tanzanian ordinary series: T 101 AAA .. T 999 ZZZ (excluding I and O)
    m_ord = _TZ_ORDINARY_LOOSE_RE.match(compact)
    if m_ord:
        num_str, suffix = m_ord.group(1), m_ord.group(2)
        num_val = int(num_str)
        formatted = f"T {num_str} {suffix}"
        has_excluded = any(ch in ("I", "O") for ch in suffix)
        out_of_range = num_val < 101 or num_val > 999

        if has_excluded:
            warnings.append(
                "Ordinary Tanzanian plates exclude letters 'I' and 'O'; raw OCR was preserved without silent substitution — human verification required."
            )
        if out_of_range:
            warnings.append(
                f"Ordinary Tanzanian numeric series begins at 101 (read '{num_str}'); human verification required."
            )
        if not has_excluded and not out_of_range:
            return PlateValidationResult(
                raw_ocr_text=raw_clean,
                normalized_plate=formatted,
                plate_compact=compact,
                format_class="TZ_ORDINARY",
                country="Tanzania",
                format_valid=True,
                warnings=[],
            )
        return PlateValidationResult(
            raw_ocr_text=raw_clean,
            normalized_plate=formatted,
            plate_compact=compact,
            format_class="TZ_ORDINARY_SUSPECT",
            country="Tanzania",
            format_valid=False,
            warnings=warnings,
        )

    # 2. Tanzanian Motorcycle / Three-Wheeler: MC 123 ABC
    m_mc = _TZ_MOTORCYCLE_RE.match(compact)
    if m_mc:
        num_str, suffix = m_mc.group(1), m_mc.group(2)
        num_val = int(num_str)
        formatted = f"MC {num_str} {suffix}"
        if any(ch in ("I", "O") for ch in suffix):
            warnings.append(
                "Motorcycle series typically excludes 'I' and 'O'; raw OCR preserved for human check."
            )
        if num_val < 101:
            warnings.append(f"Numeric portion '{num_str}' is below 101; verify reading.")
        return PlateValidationResult(
            raw_ocr_text=raw_clean,
            normalized_plate=formatted,
            plate_compact=compact,
            format_class="TZ_MOTORCYCLE",
            country="Tanzania",
            format_valid=len(warnings) == 0,
            warnings=warnings,
        )

    # 3. Tanzanian Diplomatic: T 12 CD 34 / CD 1234
    m_dip = _TZ_DIPLOMATIC_RE.match(compact)
    if m_dip:
        if m_dip.group(1) and m_dip.group(2):
            formatted = f"T {m_dip.group(1)} CD {m_dip.group(2)}"
        elif m_dip.group(4) and m_dip.group(5):
            formatted = f"T {m_dip.group(4)} CC {m_dip.group(5)}"
        else:
            formatted = f"CD {m_dip.group(3)}"
        return PlateValidationResult(
            raw_ocr_text=raw_clean,
            normalized_plate=formatted,
            plate_compact=compact,
            format_class="TZ_DIPLOMATIC",
            country="Tanzania",
            format_valid=True,
            warnings=[],
        )

    # 4. Tanzanian Government / Public / Police / Military
    m_gov = _TZ_GOV_RE.match(compact)
    if m_gov:
        prefix, digits, tail = m_gov.group(1), m_gov.group(2), m_gov.group(3)
        formatted = f"{prefix} {digits}{(' ' + tail) if tail else ''}"
        return PlateValidationResult(
            raw_ocr_text=raw_clean,
            normalized_plate=formatted,
            plate_compact=compact,
            format_class="TZ_GOVERNMENT",
            country="Tanzania",
            format_valid=True,
            warnings=[],
        )

    # 5. Zanzibar: Z 123 AB / Z 1234 AB
    m_znz = _TZ_ZANZIBAR_RE.match(compact)
    if m_znz:
        digits, suffix = m_znz.group(1), m_znz.group(2)
        formatted = f"Z {digits} {suffix}"
        return PlateValidationResult(
            raw_ocr_text=raw_clean,
            normalized_plate=formatted,
            plate_compact=compact,
            format_class="TZ_ZANZIBAR",
            country="Tanzania (Zanzibar)",
            format_valid=True,
            warnings=[],
        )

    # 6. Generic international plate
    if _GENERIC_INTL_RE.match(compact) and any(c.isdigit() for c in compact) and any(c.isalpha() for c in compact):
        return PlateValidationResult(
            raw_ocr_text=raw_clean,
            normalized_plate=raw_clean.upper(),
            plate_compact=compact,
            format_class="GENERIC_INTERNATIONAL",
            country=None,
            format_valid=True,
            warnings=[
                "Does not match a standard Tanzanian registration format; classified as generic international."
            ],
        )

    return PlateValidationResult(
        raw_ocr_text=raw_clean,
        normalized_plate=raw_clean.upper(),
        plate_compact=compact,
        format_class="UNRECOGNIZED_FORMAT",
        country=None,
        format_valid=False,
        warnings=[
            "Reading is incomplete or does not match a known registration format; human verification required."
        ],
    )


def mask_plate_for_viewer(plate: str | None) -> str | None:
    """Mask registration characters for privacy-restricted viewer role.

    Examples:
      - ``T 123 ABC`` -> ``T *** ABC``
      - ``MC 456 DEF`` -> ``MC *** DEF``
      - ``T123ABC`` -> ``T***BC``
      - ``AB12`` -> ``A**2``
    """
    if not plate:
        return None
    cleaned = " ".join(str(plate).strip().split())
    if not cleaned:
        return None

    parts = cleaned.split(" ")
    if len(parts) >= 3:
        # Mask middle group(s) while preserving prefix and trailing letters
        masked_mid = ["*" * max(3, len(p)) for p in parts[1:-1]]
        return " ".join([parts[0], *masked_mid, parts[-1]])
    if len(parts) == 2:
        right = parts[1]
        masked_right = ("*" * max(2, len(right) - 1)) + (right[-1] if len(right) > 2 else "")
        return f"{parts[0]} {masked_right}"

    if len(cleaned) <= 3:
        return "*" * len(cleaned)
    if len(cleaned) <= 5:
        return f"{cleaned[0]}{'*' * (len(cleaned) - 2)}{cleaned[-1]}"
    return f"{cleaned[0]}{'*' * (len(cleaned) - 3)}{cleaned[-2:]}"
