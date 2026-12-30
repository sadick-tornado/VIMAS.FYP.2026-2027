"""F06 — Deterministic, constrained natural-language to structured SearchFilterSpec parser.

Design guarantees:
- Produces ONLY a validated ``ParsedQueryProposal`` containing a ``SearchFilterSpec`` —
  never generates or executes SQL, shell commands, Python, or filesystem accesses.
- Grounded strictly in real persisted F01/F05 entities (sites, areas, zones, regions,
  cameras), real active ModelConfig class labels, and F11 vehicle attributes (subject to
  permission and experimental-model containment checks).
- Explicitly refuses unsupported attributes (clothing colour, facial identity, age/gender,
  biometric traits, physical speed) and write/control commands rather than silently
  degrading them into generic queries.
- Explicitly surfaces ambiguities (multiple matching sites/cameras/zones or vague dates)
  instead of guessing.
- Exposes a clean ``SearchQueryParser`` protocol so a vetted local LLM provider can be
  plugged in later without changing the query service or API contract.
"""

from __future__ import annotations

from datetime import datetime, time as dt_time, timedelta, timezone
import re
from typing import Protocol
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database.models import (
    CameraAnalyticsRegion,
    CameraInventory,
    Site,
    SiteArea,
    SiteZone,
)
from app.services.analytics.regions import list_supported_model_classes
from app.services.search.schemas import (
    DEFAULT_SEARCH_TIMEZONE,
    MAX_SEARCH_RANGE_DAYS,
    ParsedQueryProposal,
    ParserAmbiguity,
    SearchFilterSpec,
)

# ---------------------------------------------------------------------------
# Parser Protocol (Future Local-LLM Extension Point)
# ---------------------------------------------------------------------------


class SearchQueryParser(Protocol):
    provider_name: str

    def parse(
        self,
        db: Session,
        *,
        query_text: str,
        timezone_name: str = DEFAULT_SEARCH_TIMEZONE,
        reference_time: datetime | None = None,
        language: str = "en",
    ) -> ParsedQueryProposal:
        ...


# ---------------------------------------------------------------------------
# Controlled Vocabulary & Pattern Tables (English + Kiswahili)
# ---------------------------------------------------------------------------

_NUMBER_WORDS: dict[str, int] = {
    "one": 1, "moja": 1,
    "two": 2, "mbili": 2,
    "three": 3, "tatu": 3,
    "four": 4, "nne": 4,
    "five": 5, "tano": 5,
    "six": 6, "sita": 6,
    "seven": 7, "saba": 7,
    "eight": 8, "nane": 8,
    "nine": 9, "tisa": 9,
    "ten": 10, "kumi": 10,
    "twelve": 12,
    "fourteen": 14,
    "fifteen": 15,
    "twenty": 20, "ishirini": 20,
    "thirty": 30, "thelathini": 30,
}

_MONTHS: dict[str, int] = {
    "jan": 1, "january": 1, "januari": 1,
    "feb": 2, "february": 2, "februari": 2,
    "mar": 3, "march": 3, "machi": 3,
    "apr": 4, "april": 4, "aprili": 4,
    "may": 5, "mei": 5,
    "jun": 6, "june": 6, "juni": 6,
    "jul": 7, "july": 7, "julai": 7,
    "aug": 8, "august": 8, "agosti": 8,
    "sep": 9, "sept": 9, "september": 9, "septemba": 9,
    "oct": 10, "october": 10, "oktoba": 10,
    "nov": 11, "november": 11, "novemba": 11,
    "dec": 12, "december": 12, "desemba": 12,
}

_COLOR_WORDS = (
    "red", "blue", "green", "yellow", "black", "white", "orange", "purple",
    "pink", "brown", "grey", "gray", "silver", "gold", "beige", "navy",
    "nyekundu", "jekundu", "bluu", "buluu", "kijani", "njano", "nyeusi", "jeusi",
    "nyeupe", "jeupe", "kahawia", "kijivu",
)

_UNSUPPORTED_PATTERNS: list[tuple[re.Pattern[str], str, str]] = [
    (
        re.compile(
            r"\b(?:wearing|wears|dressed\s+in|shirt|t-shirt|jacket|coat|hoodie|hat|cap|pants|jeans|dress|uniform|helmet|shoes|amevaa|waliovaa|shati|jaketi|koti|kofia|suruali|sare|viatu)\b",
            re.I,
        ),
        "Clothing and personal appearance attributes are not indexed in VIMAS.",
        "Sifa za mavazi na mwonekano wa mtu hazihifadhiwi wala kutafutwa katika VIMAS.",
    ),
    (
        re.compile(
            rf"\b(?:(?:{'|'.join(_COLOR_WORDS)})\s+(?:shirt|jacket|coat|hoodie|hat|backpack|bag|person|man|woman|shati|jaketi|koti|mtu|mkoba)|(?:shati|jaketi|koti|mtu|mkoba)\s+(?:la\s+|ya\s+|wa\s+)?(?:rangi\s+ya\s+)?(?:{'|'.join(_COLOR_WORDS)}))\b",
            re.I,
        ),
        "Clothing and personal item colours are not currently indexed in VIMAS.",
        "Rangi za mavazi au vifaa binafsi hazihifadhiwi kwa sasa katika VIMAS.",
    ),
    (
        re.compile(
            r"\b(?:face|facial|biometric|identity|identify\s+who|recognize\s+(?:the\s+)?person|who\s+is|named\s+[a-z]+|utambuzi\s+wa\s+uso|utambuzi\s+wa\s+sura|sura\s+ya\s+mtu|ni\s+nani)\b",
            re.I,
        ),
        "Facial recognition and personal identity matching are not supported in VIMAS.",
        "Utambuzi wa nyuso na utambulisho binafsi hautumiki katika VIMAS.",
    ),
    (
        re.compile(
            r"\b(?:male|female|gender|age|elderly|child|teenager|tall|short|beard|bearded|glasses|jinsia|umri|ndevu|miwani)\b",
            re.I,
        ),
        "Demographic and biometric person attributes (age, gender, appearance) are not indexed.",
        "Sifa za kidemografia na kibayometriki (umri, jinsia, mwonekano) hazihifadhiwi.",
    ),
    (
        re.compile(
            r"\b(?:\d+\s*(?:km/h|kph|mph|m/s)|speeding|faster\s+than|slower\s+than|mwendo\s+kasi|kasi\s+ya\s+gari)\b",
            re.I,
        ),
        "Physical speed estimation requires camera calibration and is not indexed in F06.",
        "Upimaji wa mwendo kasi halisi unahitaji urekebishaji wa kamera na hautafutwi hapa.",
    ),
]

# F11 Vehicle Intelligence bilingual lookup tables (EN + SW)
_VEHICLE_COLOR_MAP: dict[str, str] = {
    "white": "white", "nyeupe": "white", "jeupe": "white", "mweupe": "white",
    "black": "black", "nyeusi": "black", "jeusi": "black", "mweusi": "black",
    "gray": "gray", "grey": "gray", "silver": "gray", "kijivu": "gray", "fedha": "gray",
    "red": "red", "nyekundu": "red", "jekundu": "red",
    "blue": "blue", "bluu": "blue", "buluu": "blue", "navy": "blue",
    "green": "green", "kijani": "green",
    "yellow": "yellow", "njano": "yellow",
}

_VEHICLE_TYPE_MAP: dict[str, str] = {
    "car": "car", "sedan": "car", "hatchback": "car", "saloon": "car",
    "suv": "suv", "pickup": "truck", "van": "van", "minibus": "van", "matatu": "van",
    "daladala": "bus", "coaster": "bus",
    "truck": "truck", "lorry": "truck", "lori": "truck", "malori": "truck",
    "bus": "bus", "basi": "bus", "mabasi": "bus",
    "motorcycle": "motorcycle", "pikipiki": "motorcycle", "bodaboda": "motorcycle",
    "bajaji": "motorcycle", "bajaj": "motorcycle",
}

_VEHICLE_MAKE_WORDS: tuple[str, ...] = (
    "toyota", "honda", "nissan", "ford", "bmw", "mercedes", "volkswagen",
    "suzuki", "subaru", "mitsubishi", "mazda", "isuzu", "hyundai", "kia",
    "land rover", "lexus", "audi", "volvo", "scania", "fuso", "hino",
)

_VEHICLE_MODEL_WORDS: tuple[str, ...] = (
    "land cruiser", "hilux", "prado", "rav4", "corolla", "harrier", "vitz",
    "alphard", "hiace", "ist", "crown", "noah", "voxy", "x-trail", "navara",
    "ranger", "pajero", "forester", "outlander", "canter", "actros",
)

_TZ_PLATE_INLINE_RE = re.compile(
    r"\b((?:T|MC)\s*\d{3}\s*[A-Z]{3}|(?:DFPA|DFP|STK|STJ|STL|STM|SU|SM|PT|JW)\s*\d{2,5}(?:\s*[A-Z])?|Z\s*\d{3,4}\s*[A-Z]{1,3}|T\s*\d{1,3}\s*C[DC]\s*\d{1,4})\b",
    re.I,
)
_EXPLICIT_PLATE_RE = re.compile(
    r"\b(?:license\s+plate|licence\s+plate|number\s+plate|plate\s+number|plate|anpr|lpr|namba\s+ya\s+gari|nambari\s+ya\s+gari|bamba\s+la\s+gari|lenye\s+namba|yenye\s+namba)\s*(?:number|namba|ni|is|:|#)?\s*([A-Z0-9][A-Z0-9\s-]{2,12})",
    re.I,
)

_ACTION_OR_INJECTION_PATTERNS: list[tuple[re.Pattern[str], str, str]] = [
    (
        re.compile(
            r"(?:;\s*(?:drop|delete|update|insert|alter|truncate)\b|--\s|/\*|\bunion\s+select\b|\bor\s+1\s*=\s*1\b)",
            re.I,
        ),
        "SQL or code-like syntax is not accepted; search is parameterized and read-only.",
        "Amri za SQL au msimbo hazikubaliwi; utafutaji ni wa kusoma tu na salama.",
    ),
    (
        re.compile(
            r"\b(?:ignore\s+(?:all\s+)?previous\s+instructions|system\s+prompt|execute\s+sql|run\s+shell|read\s+/etc/|puuza\s+maelekezo)\b",
            re.I,
        ),
        "Prompt-control or system commands are not allowed; enter a read-only event search query.",
        "Amri za mfumo haziruhusiwi; tafadhali ingiza swali la kutafuta matukio pekee.",
    ),
    (
        re.compile(
            r"\b(?:delete\s+(?:all\s+)?events|approve\s+all|reject\s+all|acknowledge\s+all|move\s+camera|pan\s+camera|tilt\s+camera|zoom\s+camera|retrieve\s+recording|download\s+from\s+nvr|futa\s+(?:matukio|yote)|geuza\s+kamera|sogeza\s+kamera|thibitisha\s+yote|kataa\s+yote)\b",
            re.I,
        ),
        "Search is strictly read-only and cannot modify events, control PTZ cameras, or trigger NVR retrieval.",
        "Utafutaji ni wa kusoma tu; hauwezi kufuta matukio, kuendesha kamera, au kubadilisha rekodi.",
    ),
]

_VAGUE_TIME_PATTERNS: list[tuple[re.Pattern[str], str, str]] = [
    (
        re.compile(
            r"\b(?:recently|a\s+while\s+ago|some\s*time\s+ago|earlier\s+this\s+month|sometime\s+last\s+month|lately|hivi\s+karibuni|muda\s+uliopita|siku\s+za\s+karibuni)\b",
            re.I,
        ),
        "vague relative time",
        "muda usio wazi",
    ),
]

_VEHICLE_CLASS_CANDIDATES = ("car", "truck", "bus", "motorcycle", "bicycle")

_OBJECT_SYNONYMS: dict[str, tuple[str, ...]] = {
    # English
    "person": ("person",),
    "people": ("person",),
    "persons": ("person",),
    "pedestrian": ("person",),
    "pedestrians": ("person",),
    "human": ("person",),
    "humans": ("person",),
    "intruder": ("person",),
    "smoke": ("smoke",),
    "fire": ("fire",),
    "flame": ("fire",),
    "flames": ("fire",),
    "car": ("car",),
    "cars": ("car",),
    "truck": ("truck",),
    "trucks": ("truck",),
    "bus": ("bus",),
    "buses": ("bus",),
    "motorcycle": ("motorcycle",),
    "motorcycles": ("motorcycle",),
    "bicycle": ("bicycle",),
    "bicycles": ("bicycle",),
    "bike": ("bicycle", "motorcycle"),
    "bikes": ("bicycle", "motorcycle"),
    "vehicle": _VEHICLE_CLASS_CANDIDATES,
    "vehicles": _VEHICLE_CLASS_CANDIDATES,
    "backpack": ("backpack",),
    "bag": ("handbag", "backpack"),
    "handbag": ("handbag",),
    # Kiswahili
    "mtu": ("person",),
    "watu": ("person",),
    "mtembea": ("person",),
    "watembea": ("person",),
    "mwizi": ("person",),
    "mvamizi": ("person",),
    "moshi": ("smoke",),
    "moto": ("fire",),
    "mwali": ("fire",),
    "miali": ("fire",),
    "gari": _VEHICLE_CLASS_CANDIDATES,
    "magari": _VEHICLE_CLASS_CANDIDATES,
    "lori": ("truck",),
    "malori": ("truck",),
    "basi": ("bus",),
    "mabasi": ("bus",),
    "daladala": ("bus",),
    "coaster": ("bus",),
    "pikipiki": ("motorcycle",),
    "bodaboda": ("motorcycle",),
    "bajaji": ("motorcycle",),
    "bajaj": ("motorcycle",),
    "baiskeli": ("bicycle",),
    "mkoba": ("backpack", "handbag"),
    "mikoba": ("backpack", "handbag"),
    "begi": ("backpack", "handbag"),
    "mbwa": ("dog",),
    "paka": ("cat",),
}

_SITE_TYPE_SYNONYMS: dict[str, tuple[str, ...]] = {
    "warehouse": ("warehouse", "ghala"),
    "office": ("office", "ofisi"),
    "factory": ("factory", "kiwanda"),
    "hospital": ("hospital", "hospitali"),
    "school": ("school", "shule"),
    "mall": ("mall", "duka kubwa", "maduka"),
    "farm": ("farm", "shamba"),
    "stadium": ("stadium", "uwanja"),
    "home": ("home", "nyumbani", "nyumba"),
    "parking_facility": ("parking", "maegesho"),
}

_STOP_WORDS = frozenset(
    {
        # English
        "show", "find", "list", "get", "search", "for", "all", "me", "the", "a", "an",
        "from", "in", "at", "on", "of", "to", "by", "with", "where", "when", "during",
        "within", "events", "event", "alerts", "alert", "incidents", "incident", "activity",
        "activities", "any", "was", "were", "is", "are", "has", "have", "that", "there",
        "camera", "cameras", "cam", "site", "area", "zone", "line", "region", "please",
        "and", "or", "between", "past", "last", "this", "today", "yesterday",
        "tonight", "days", "day", "hours", "hour", "week",
        # Kiswahili
        "onyesha", "tafuta", "orodhesha", "lete", "pata", "matukio", "tukio", "tahadhari",
        "yote", "zote", "wote", "ya", "za", "wa", "la", "kwa", "kutoka", "kwenye",
        "katika", "ndani", "eneo", "maeneo", "kamera", "kituo", "kuhusu", "ambayo",
        "ambao", "ambapo", "ambaye", "wakati", "na", "au", "tafadhali", "hii", "huu",
        "hizi", "zilizopita", "iliyopita", "uliopita", "saa", "masaa", "tarehe", "kati",
        "kuanzia", "hadi", "mpaka", "mimi", "ni", "kuna", "yaliyotokea", "yalitokea",
        "yaliyo", "lenye", "yenye", "zenye", "siku", "wiki", "leo", "jana",
        "mstari", "vikwazo", "namba", "shughuli",
    }
)

_SWAHILI_HINT_RE = re.compile(
    r"\b(?:onyesha|tafuta|orodhesha|matukio|tukio|moshi|moto|watu|mtu|gari|magari|jana|leo|asubuhi|jioni|usiku|mchana|zilizopita|iliyopita|ghala|kamera|walioingia|aliyeingia|waliotoka|waliovuka|lilivuka|yaliyovuka|hayajakaguliwa|yaliyothibitishwa|yaliyokataliwa|tarehe|kuanzia|hadi)\b",
    re.I,
)


def _parse_int_token(token: str) -> int | None:
    t = token.strip().lower()
    if t.isdigit():
        return int(t)
    return _NUMBER_WORDS.get(t)


def _parse_hhmm(raw: str) -> tuple[int, int] | None:
    m = re.fullmatch(r"(\d{1,2})(?::(\d{2}))?\s*(am|pm)?", raw.strip().lower())
    if not m:
        return None
    hour = int(m.group(1))
    minute = int(m.group(2) or "0")
    ampm = m.group(3)
    if minute < 0 or minute > 59:
        return None
    if ampm:
        if hour < 1 or hour > 12:
            return None
        if ampm == "pm" and hour != 12:
            hour += 12
        elif ampm == "am" and hour == 12:
            hour = 0
    else:
        if hour < 0 or hour > 23:
            return None
    return hour, minute


def _contains_phrase(text_lower: str, phrase: str) -> bool:
    escaped = re.escape(phrase.strip().lower())
    if not escaped:
        return False
    return bool(re.search(rf"(?<![a-z0-9]){escaped}(?![a-z0-9])", text_lower))


class DeterministicSearchParser:
    """Constrained deterministic natural-language parser for VIMAS event search."""

    provider_name = "deterministic_v1"

    def parse(
        self,
        db: Session,
        *,
        query_text: str,
        timezone_name: str = DEFAULT_SEARCH_TIMEZONE,
        reference_time: datetime | None = None,
        language: str = "en",
    ) -> ParsedQueryProposal:
        raw = " ".join((query_text or "").strip().split())
        is_sw = language.lower().startswith("sw") or bool(_SWAHILI_HINT_RE.search(raw))
        tz = ZoneInfo(timezone_name)
        if reference_time is not None:
            if reference_time.tzinfo is None:
                # FNC-008: Interpret naive reference_time in query timezone, never host OS local timezone
                now_utc = reference_time.replace(tzinfo=tz).astimezone(timezone.utc)
            else:
                now_utc = reference_time.astimezone(timezone.utc)
        else:
            now_utc = datetime.now(timezone.utc)
        now_local = now_utc.astimezone(tz)

        unsupported: list[str] = []
        ambiguities: list[ParserAmbiguity] = []
        warnings: list[str] = []
        matched_clauses: list[str] = []
        consumed_spans: list[str] = []

        # 1. Safety / prompt-injection / write-command check
        for pat, msg_en, msg_sw in _ACTION_OR_INJECTION_PATTERNS:
            if pat.search(raw):
                unsupported.append(msg_sw if is_sw else msg_en)

        # 2. Unsupported attribute check (never silently downgrade!)
        for pat, msg_en, msg_sw in _UNSUPPORTED_PATTERNS:
            if pat.search(raw):
                chosen = msg_sw if is_sw else msg_en
                if chosen not in unsupported:
                    unsupported.append(chosen)

        text_lower = raw.lower()

        # Load real persisted entities & supported model classes
        model_info = list_supported_model_classes(db)
        supported_classes = set(model_info["classes"])
        sites = db.scalars(select(Site).where(Site.status == "ACTIVE")).all()
        areas = db.scalars(select(SiteArea).where(SiteArea.status == "ACTIVE")).all()
        zones = db.scalars(select(SiteZone).where(SiteZone.status == "ACTIVE")).all()
        regions = db.scalars(
            select(CameraAnalyticsRegion).where(CameraAnalyticsRegion.status == "ACTIVE")
        ).all()
        cameras = db.scalars(
            select(CameraInventory).where(CameraInventory.status == "ACTIVE")
        ).all()

        # Accumulators for SearchFilterSpec
        site_id: str | None = None
        area_id: str | None = None
        zone_id: str | None = None
        analytics_region_id: str | None = None
        camera_id: str | None = None
        source_type: str | None = None
        event_types: list[str] = []
        f05_rule_types: list[str] = []
        object_classes: list[str] = []
        severities: list[str] = []
        provenance_statuses: list[str] = []
        review_statuses: list[str] = []
        lifecycle_statuses: list[str] = []
        plate_query: str | None = None
        vehicle_colors: list[str] = []
        vehicle_types: list[str] = []
        vehicle_makes: list[str] = []
        vehicle_models: list[str] = []
        from_time: datetime | None = None
        to_time: datetime | None = None

        # 2B. F11 Bilingual Vehicle Intelligence extraction (Plate, Colour, Type, Make/Model)
        m_tz_plate = _TZ_PLATE_INLINE_RE.search(raw)
        if m_tz_plate:
            plate_query = " ".join(m_tz_plate.group(1).upper().split())
            matched_clauses.append(
                f"Namba ya gari: {plate_query}" if is_sw else f"License plate: {plate_query}"
            )
            consumed_spans.append(m_tz_plate.group(0))
            for kw in ("license plate", "licence plate", "number plate", "plate number", "plate", "anpr", "lpr", "namba ya gari", "nambari ya gari", "bamba la gari", "lenye namba", "yenye namba"):
                if kw in text_lower:
                    consumed_spans.append(kw)
        else:
            m_exp_plate = _EXPLICIT_PLATE_RE.search(raw)
            if m_exp_plate:
                # Trim trailing English/Swahili time/location words accidentally captured
                cand_tokens = m_exp_plate.group(1).strip().split()
                plate_tokens: list[str] = []
                stop_after = {"at", "in", "on", "from", "near", "today", "yesterday", "leo", "jana", "katika", "kutoka", "kwenye", "site", "camera", "kamera"}
                for tok in cand_tokens:
                    if tok.lower() in stop_after:
                        break
                    if any(ch.isdigit() for ch in tok) or len(plate_tokens) > 0 or len(tok) >= 3:
                        plate_tokens.append(tok.upper())
                    if len(plate_tokens) >= 3:
                        break
                candidate_plate = " ".join(plate_tokens).strip("- ")
                if candidate_plate and any(ch.isdigit() for ch in candidate_plate):
                    plate_query = candidate_plate
                    matched_clauses.append(
                        f"Namba ya gari: {plate_query}" if is_sw else f"License plate: {plate_query}"
                    )
                    consumed_spans.append(m_exp_plate.group(0))
            elif re.search(r"\b(?:license\s+plate|licence\s+plate|number\s+plate|plate\s+number|namba\s+ya\s+gari|nambari\s+ya\s+gari|bamba\s+la\s+gari)\b", text_lower):
                ambiguities.append(
                    ParserAmbiguity(
                        field="plate_query",
                        term="plate",
                        message=(
                            "Taja namba ya gari unayotafuta (mf. T 123 ABC) au tumia kichujio cha gari."
                            if is_sw
                            else "Specify the registration plate to search for (e.g., T 123 ABC)."
                        ),
                    )
                )

        # Vehicle colours (only when query mentions a vehicle/plate context so clothing colours stay refused)
        has_vehicle_context = bool(
            plate_query
            or re.search(
                r"\b(?:car|cars|truck|trucks|bus|buses|van|suv|pickup|sedan|saloon|hatchback|minibus|coaster|matatu|daladala|bajaji|bajaj|bodaboda|vehicle|vehicles|motorcycle|gari|magari|lori|malori|basi|mabasi|pikipiki|toyota|honda|nissan|ford|bmw|mercedes|isuzu|mitsubishi|mazda|subaru|suzuki)\b",
                text_lower,
            )
        )
        if has_vehicle_context:
            for col_word, norm_col in _VEHICLE_COLOR_MAP.items():
                if re.search(rf"\b{re.escape(col_word)}\b", text_lower):
                    if norm_col not in vehicle_colors:
                        vehicle_colors.append(norm_col)
                        matched_clauses.append(
                            f"Rangi ya gari: {norm_col}" if is_sw else f"Vehicle colour: {norm_col}"
                        )
                    consumed_spans.append(col_word)

            for vt_word, norm_vt in _VEHICLE_TYPE_MAP.items():
                if re.search(rf"\b{re.escape(vt_word)}\b", text_lower):
                    if norm_vt not in vehicle_types:
                        vehicle_types.append(norm_vt)
                        matched_clauses.append(
                            f"Aina ya gari: {norm_vt}" if is_sw else f"Vehicle type: {norm_vt}"
                        )
                    consumed_spans.append(vt_word)

        for mk in _VEHICLE_MAKE_WORDS:
            if _contains_phrase(text_lower, mk):
                if mk not in vehicle_makes:
                    vehicle_makes.append(mk)
                    matched_clauses.append(
                        f"Kampuni ya gari (majaribio): {mk.title()}"
                        if is_sw
                        else f"Vehicle make (experimental): {mk.title()}"
                    )
                consumed_spans.append(mk)

        for md in _VEHICLE_MODEL_WORDS:
            if _contains_phrase(text_lower, md):
                if md not in vehicle_models:
                    vehicle_models.append(md)
                    matched_clauses.append(
                        f"Muundo wa gari (majaribio): {md.title()}"
                        if is_sw
                        else f"Vehicle model (experimental): {md.title()}"
                    )
                consumed_spans.append(md)

        # 3. Parse F05 spatial verbs & rule keywords (English + Kiswahili)
        spatial_rules: list[tuple[re.Pattern[str], str, str, str]] = [
            (
                re.compile(r"\b(?:enter(?:ed|ing)?|entries|entry|kuingia|ingia|aliyeingia|walioingia|yaliyoingia|liliingia|kiingilio)\b", re.I),
                "entry",
                "F05 rule: zone entry",
                "Kanuni ya eneo: kuingia",
            ),
            (
                re.compile(
                    r"\b(?:exit(?:ed|ing)?|exits|leav(?:ing|e)|left\s+the\s+(?:zone|area|region|site|room|building|yard|warehouse|compound|premises?|perimeter)|kutoka\s+eneo|aliyetoka|waliotoka|yaliyotoka|lilitoka)\b",
                    re.I,
                ),
                "exit",
                "F05 rule: zone exit",
                "Kanuni ya eneo: kutoka",
            ),
            (
                re.compile(r"\b(?:cross(?:ed|ing|es)?|tripwire|kuvuka|vuka|aliyevuka|waliovuka|yaliyovuka|lilivuka|mstari)\b", re.I),
                "line_crossing",
                "F05 rule: line crossing",
                "Kanuni ya eneo: kuvuka mstari",
            ),
            (
                re.compile(r"\b(?:dwell(?:ed|ing)?|loiter(?:ed|ing)?|linger(?:ed|ing)?|kukaa\s+muda\s+mrefu|kuzubaa|kusimama\s+muda\s+mrefu)\b", re.I),
                "dwell",
                "F05 rule: dwell threshold",
                "Kanuni ya eneo: muda wa kukaa",
            ),
            (
                re.compile(r"\b(?:occupancy|overcrowded|crowding|msongamano|idadi\s+ya\s+watu|kujaa)\b", re.I),
                "occupancy",
                "F05 rule: occupancy threshold",
                "Kanuni ya eneo: idadi ya watu/msongamano",
            ),
        ]
        for pat, rkey, desc_en, desc_sw in spatial_rules:
            m = pat.search(text_lower)
            if m:
                if rkey not in f05_rule_types:
                    f05_rule_types.append(rkey)
                    matched_clauses.append(desc_sw if is_sw else desc_en)
                consumed_spans.append(m.group(0))

        # 4. Parse review / provenance / lifecycle terms (English + Kiswahili)
        review_map: list[tuple[re.Pattern[str], str, str, str, str]] = [
            (
                re.compile(r"\b(?:unreviewed|not\s+reviewed|pending\s+review|hayajakaguliwa|hajakaguliwa|yasiyokaguliwa|bila\s+ukaguzi)\b", re.I),
                "review",
                "UNREVIEWED",
                "Review: UNREVIEWED",
                "Ukaguzi: Hayajakaguliwa",
            ),
            (
                re.compile(r"\b(?:verified|human\s+verified|confirmed|yaliyothibitishwa|iliyothibitishwa|imethibitishwa|yamethibitishwa|thibitishwa)\b", re.I),
                "provenance",
                "HUMAN_VERIFIED",
                "Provenance: HUMAN_VERIFIED",
                "Uthibitisho: Yamethibitishwa na mwendeshaji",
            ),
            (
                re.compile(r"\b(?:rejected|false\s+positive|false\s+alarm|yaliyokataliwa|iliyokataliwa|imekataliwa|tahadhari\s+ya\s+uwongo|uwongo)\b", re.I),
                "provenance",
                "HUMAN_REJECTED",
                "Provenance: HUMAN_REJECTED",
                "Uthibitisho: Yamekataliwa",
            ),
            (
                re.compile(r"\b(?:uncertain|haijulikani|yenye\s+shaka|shaka)\b", re.I),
                "provenance",
                "UNCERTAIN",
                "Provenance: UNCERTAIN",
                "Uthibitisho: Haijulikani",
            ),
            (
                re.compile(r"\b(?:model\s+proposed|proposed|yaliyopendekezwa)\b", re.I),
                "provenance",
                "MODEL_PROPOSED",
                "Provenance: MODEL_PROPOSED",
                "Uthibitisho: Imegunduliwa na AI",
            ),
            (
                re.compile(r"\b(?:acknowledged|yaliyokubaliwa|imepokelewa)\b", re.I),
                "lifecycle",
                "acknowledged",
                "Lifecycle: acknowledged",
                "Hali: Imepokelewa",
            ),
            (
                re.compile(r"\b(?:closed|resolved|yaliyofungwa|yaliyotatuliwa|imefungwa)\b", re.I),
                "lifecycle",
                "closed",
                "Lifecycle: closed",
                "Hali: Imefungwa",
            ),
        ]
        for pat, kind, val, desc_en, desc_sw in review_map:
            m = pat.search(text_lower)
            if m:
                desc = desc_sw if is_sw else desc_en
                if kind == "review" and val not in review_statuses:
                    review_statuses.append(val)
                    matched_clauses.append(desc)
                elif kind == "provenance" and val not in provenance_statuses:
                    provenance_statuses.append(val)
                    matched_clauses.append(desc)
                elif kind == "lifecycle" and val not in lifecycle_statuses:
                    lifecycle_statuses.append(val)
                    matched_clauses.append(desc)
                consumed_spans.append(m.group(0))

        # 5. Parse severity terms (English + Kiswahili — avoid bare positional/noun words juu/chini/taarifa)
        severity_patterns: list[tuple[re.Pattern[str], str, str]] = [
            (re.compile(r"\b(?:critical|hatari|dharura|muhimu\s+sana)\b", re.I), "critical", "Hatari"),
            (
                re.compile(r"\b(?:high|ukali\s+wa\s+juu|kiwango\s+cha\s+juu|hatari\s+ya\s+juu|tahadhari\s+ya\s+juu|ya\s+juu)\b", re.I),
                "high",
                "Juu",
            ),
            (re.compile(r"\b(?:attention|umakini)\b", re.I), "attention", "Umakini"),
            (re.compile(r"\b(?:medium|wastani)\b", re.I), "medium", "Wastani"),
            (
                re.compile(r"\b(?:low|ukali\s+wa\s+chini|kiwango\s+cha\s+chini|hatari\s+ya\s+chini|tahadhari\s+ya\s+chini|ya\s+chini)\b", re.I),
                "low",
                "Chini",
            ),
            (
                re.compile(r"\b(?:informational|ukali\s+wa\s+taarifa|kiwango\s+cha\s+taarifa|taarifa\s+tu)\b", re.I),
                "informational",
                "Taarifa",
            ),
        ]
        for pat, sev, sev_sw in severity_patterns:
            m = pat.search(text_lower)
            if m and sev not in severities:
                severities.append(sev)
                matched_clauses.append(f"Ukali: {sev_sw}" if is_sw else f"Severity: {sev}")
                consumed_spans.append(m.group(0))

        # 6. Parse source type terms (English + Kiswahili — canonical F02 SourceType values)
        source_patterns = [
            (
                re.compile(r"\b(?:live\s+camera|live\s+stream|live\s+monitoring|kamera\s+mubashara|mubashara|moja\s+kwa\s+moja)\b", re.I),
                "LIVE_CAMERA",
                "Source type: LIVE_CAMERA",
                "Chanzo: Kamera mubashara",
            ),
            (
                re.compile(r"\b(?:uploaded\s+video|uploaded\s+clip|video\s+iliyopakiwa|video\s+zilizopakiwa|klipu\s+iliyopakiwa)\b", re.I),
                "UPLOADED_VIDEO",
                "Source type: UPLOADED_VIDEO",
                "Chanzo: Video iliyopakiwa",
            ),
            (
                re.compile(
                    r"\b(?:retrieved\s+recording|nvr\s+recordings?|nvr\s+video|archived\s+recording|rekodi\s+iliyorejeshwa|rekodi\s+(?:ya|za)\s+nvr)\b",
                    re.I,
                ),
                "NVR_RECORDING",
                "Source type: NVR_RECORDING",
                "Chanzo: Rekodi ya NVR",
            ),
        ]
        for pat, st_val, desc_en, desc_sw in source_patterns:
            m = pat.search(text_lower)
            if m:
                source_type = st_val
                matched_clauses.append(desc_sw if is_sw else desc_en)
                consumed_spans.append(m.group(0))
                break

        # 7. Parse object classes grounded in active ModelConfig taxonomy
        for word, mapped_tuple in _OBJECT_SYNONYMS.items():
            if re.search(rf"\b{re.escape(word)}\b", text_lower):
                real_matches = [c for c in mapped_tuple if c in supported_classes]
                if real_matches:
                    for c in real_matches:
                        if c not in object_classes:
                            object_classes.append(c)
                    matched_clauses.append(
                        f"Kitu/Aina: {', '.join(real_matches)}" if is_sw else f"Object class: {', '.join(real_matches)}"
                    )
                    consumed_spans.append(word)
                else:
                    unsupported.append(
                        f"Aina ya kitu '{word}' haitumiki na modeli yoyote iliyosajiliwa ya VIMAS."
                        if is_sw
                        else f"Object class '{word}' is not supported by any currently registered VIMAS model."
                    )

        # Also match any additional real class from ModelConfig directly
        for cls_name in sorted(supported_classes, key=len, reverse=True):
            if cls_name not in object_classes and _contains_phrase(text_lower, cls_name):
                object_classes.append(cls_name)
                matched_clauses.append(f"Object class: {cls_name}")
                consumed_spans.append(cls_name)

        # 8. Resolve real persisted entities (longest name/code match first; detect ambiguities!)
        def _match_entities(entities, field_label: str, attr_getters):
            matches = []
            for ent in entities:
                for label in attr_getters(ent):
                    if not label or len(label.strip()) < 2:
                        continue
                    if _contains_phrase(text_lower, label):
                        matches.append((len(label.strip()), label.strip(), ent))
                        break
            if not matches:
                return None, None
            # Prefer longest exact phrase match; if multiple distinct entities tie or match independently, flag ambiguity
            matches.sort(key=lambda x: x[0], reverse=True)
            top_len = matches[0][0]
            top_entities = []
            seen_ids = set()
            for length, matched_txt, ent in matches:
                if length == top_len and ent.id not in seen_ids:
                    seen_ids.add(ent.id)
                    top_entities.append((matched_txt, ent))
            if len(top_entities) > 1:
                ambiguities.append(
                    ParserAmbiguity(
                        field=field_label,
                        term=top_entities[0][0],
                        message=f"Multiple {field_label} records match '{top_entities[0][0]}'. Please select one explicitly.",
                        candidates=[{"id": e.id, "name": e.name} for _, e in top_entities[:8]],
                    )
                )
                return None, top_entities[0][0]
            return top_entities[0][1], top_entities[0][0]

        matched_region, region_span = _match_entities(regions, "analytics_region", lambda r: [r.name])
        if matched_region:
            analytics_region_id = matched_region.id
            matched_clauses.append(f"F05 region: {matched_region.name}")
            consumed_spans.append(region_span or matched_region.name)

        matched_cam, cam_span = _match_entities(cameras, "camera", lambda c: [c.name, c.code])
        if matched_cam:
            camera_id = matched_cam.id
            matched_clauses.append(f"Camera: {matched_cam.name} ({matched_cam.code})")
            consumed_spans.append(cam_span or matched_cam.name)
        else:
            # Explicit numbered camera reference e.g. "camera 3" or "kamera 3" / "kamera namba 3"
            m_cam_num = re.search(r"\b(?:camera|kamera)(?:\s+namba)?\s+(\d+)\b", text_lower)
            if m_cam_num:
                num = m_cam_num.group(1)
                cand_cams = [
                    c
                    for c in cameras
                    if re.search(rf"(?:^|[^0-9])0*{re.escape(num)}$", c.name.lower())
                    or re.search(rf"(?:^|[^0-9])0*{re.escape(num)}$", c.code.lower())
                ]
                if len(cand_cams) == 1:
                    camera_id = cand_cams[0].id
                    matched_clauses.append(
                        f"Kamera: {cand_cams[0].name} ({cand_cams[0].code})"
                        if is_sw
                        else f"Camera: {cand_cams[0].name} ({cand_cams[0].code})"
                    )
                    consumed_spans.append(m_cam_num.group(0))
                elif len(cand_cams) > 1:
                    ambiguities.append(
                        ParserAmbiguity(
                            field="camera",
                            term=m_cam_num.group(0),
                            message=(
                                f"Kamera nyingi zinalingana na '{m_cam_num.group(0)}'. Tafadhali chagua kamera husika."
                                if is_sw
                                else f"Multiple cameras match '{m_cam_num.group(0)}'. Please pick the exact camera."
                            ),
                            candidates=[{"id": c.id, "name": f"{c.name} ({c.code})"} for c in cand_cams[:8]],
                        )
                    )
                else:
                    ambiguities.append(
                        ParserAmbiguity(
                            field="camera",
                            term=m_cam_num.group(0),
                            message=(
                                f"Hakuna kamera iliyosajiliwa inayolingana na '{m_cam_num.group(0)}'."
                                if is_sw
                                else f"No registered camera matches '{m_cam_num.group(0)}'."
                            ),
                            candidates=[{"id": c.id, "name": f"{c.name} ({c.code})"} for c in cameras[:8]],
                        )
                    )

        matched_zone, zone_span = _match_entities(zones, "zone", lambda z: [z.name, z.code])
        if matched_zone:
            zone_id = matched_zone.id
            matched_clauses.append(f"Site zone: {matched_zone.name}")
            consumed_spans.append(zone_span or matched_zone.name)

        matched_area, area_span = _match_entities(areas, "area", lambda a: [a.name])
        if matched_area:
            area_id = matched_area.id
            matched_clauses.append(f"Area: {matched_area.name}")
            consumed_spans.append(area_span or matched_area.name)

        matched_site, site_span = _match_entities(sites, "site", lambda s: [s.name, s.code])
        if matched_site:
            site_id = matched_site.id
            matched_clauses.append(f"Site: {matched_site.name} ({matched_site.code})")
            consumed_spans.append(site_span or matched_site.name)
        else:
            # Support English & Swahili site_type phrasing like "warehouse cameras" or "kamera za ghala"
            matched_stype = False
            for stype, phrases in _SITE_TYPE_SYNONYMS.items():
                for phrase in phrases:
                    if _contains_phrase(text_lower, phrase):
                        typed_sites = [
                            s
                            for s in sites
                            if (s.facility_type or "").lower() == stype
                            or stype in s.name.lower()
                            or phrase in s.name.lower()
                        ]
                        if len(typed_sites) == 1:
                            site_id = typed_sites[0].id
                            matched_clauses.append(
                                f"Kituo: {typed_sites[0].name} ({typed_sites[0].code})"
                                if is_sw
                                else f"Site: {typed_sites[0].name} ({typed_sites[0].code})"
                            )
                            consumed_spans.append(phrase)
                        elif len(typed_sites) > 1:
                            ambiguities.append(
                                ParserAmbiguity(
                                    field="site",
                                    term=phrase,
                                    message=(
                                        f"Vituo vingi vinalingana na '{phrase}'. Tafadhali chagua kituo husika."
                                        if is_sw
                                        else f"Multiple sites match '{phrase}'. Please choose a specific site."
                                    ),
                                    candidates=[{"id": s.id, "name": f"{s.name} ({s.code})"} for s in typed_sites[:8]],
                                )
                            )
                        matched_stype = True
                        break
                if matched_stype:
                    break

        # 9. Parse dates & time windows (English + Kiswahili, timezone-aware)
        for vpat, vlabel_en, vlabel_sw in _VAGUE_TIME_PATTERNS:
            vm = vpat.search(text_lower)
            if vm:
                ambiguities.append(
                    ParserAmbiguity(
                        field="time_range",
                        term=vm.group(0),
                        message=(
                            f"'{vm.group(0)}' ni {vlabel_sw}. Tafadhali taja tarehe kamili au kipindi wazi (mf. leo, jana, siku 7 zilizopita)."
                            if is_sw
                            else f"'{vm.group(0)}' is an ambiguous {vlabel_en}. Please specify an exact date or relative window (e.g., today, yesterday, last 7 days)."
                        ),
                    )
                )

        # Optional explicit clock time window parsed BEFORE relative duration rules so
        # Swahili clock times ("saa 09:00 hadi 11:00") NEVER collide with relative hours ("saa 4 zilizopita").
        clock_window: tuple[tuple[int, int], tuple[int, int]] | None = None
        text_for_dates = text_lower
        m_clock = re.search(
            r"\b(?:between|from|kati\s+ya|kuanzia|saa)\s+(?:saa\s+)?(\d{1,2}(?::\d{2})?\s*(?:am|pm)?)\s+(?:and|to|na|hadi|mpaka|-)\s+(?:saa\s+)?(\d{1,2}(?::\d{2})?\s*(?:am|pm)?)\b",
            text_lower,
        )
        if m_clock:
            t_start = _parse_hhmm(m_clock.group(1))
            t_end = _parse_hhmm(m_clock.group(2))
            if t_start and t_end:
                if (t_start[0] * 60 + t_start[1]) > (t_end[0] * 60 + t_end[1]):
                    ambiguities.append(
                        ParserAmbiguity(
                            field="time_range",
                            term=m_clock.group(0),
                            message=(
                                "Muda wa kuanza ni baada ya muda wa kuisha; tafadhali sahihisha kipindi cha saa."
                                if is_sw
                                else "Start time is later than end time; please confirm whether this spans midnight or adjust the time range."
                            ),
                        )
                    )
                else:
                    clock_window = (t_start, t_end)
                    consumed_spans.append(m_clock.group(0))
                text_for_dates = (
                    text_lower[: m_clock.start()]
                    + " " * (m_clock.end() - m_clock.start())
                    + text_lower[m_clock.end() :]
                )

        # Multi-day explicit date ranges (parsed BEFORE single-date patterns so end date is never truncated!)
        month_pat = "|".join(_MONTHS.keys())
        range_sep = r"(?:to|and|through|until|hadi|mpaka|na|-)"
        date_range: tuple[datetime.date, datetime.date] | None = None
        m_iso_range = re.search(
            rf"\b(?:(?:from|between|kuanzia|kati\s+ya)\s+)?(\d{{4}})-(\d{{2}})-(\d{{2}})\s+{range_sep}\s+(\d{{4}})-(\d{{2}})-(\d{{2}})\b",
            text_for_dates,
        )
        m_dmy_range = re.search(
            rf"\b(?:(?:from|between|kuanzia|kati\s+ya)\s+)?(?:tarehe\s+)?(\d{{1,2}})(?:st|nd|rd|th)?\s+({month_pat})(?:\s+(\d{{4}}))?\s+{range_sep}\s+(?:tarehe\s+)?(\d{{1,2}})(?:st|nd|rd|th)?\s+({month_pat})(?:\s+(\d{{4}}))?\b",
            text_for_dates,
        )
        m_dmy_same_month = re.search(
            rf"\b(?:(?:from|between|kuanzia|kati\s+ya)\s+)?(?:tarehe\s+)?(\d{{1,2}})(?:st|nd|rd|th)?\s+{range_sep}\s+(?:tarehe\s+)?(\d{{1,2}})(?:st|nd|rd|th)?\s+({month_pat})(?:\s+(\d{{4}}))?\b",
            text_for_dates,
        )
        m_mdy_range = re.search(
            rf"\b(?:(?:from|between|kuanzia|kati\s+ya)\s+)?({month_pat})\s+(\d{{1,2}})(?:st|nd|rd|th)?(?:,?\s+(\d{{4}}))?\s+{range_sep}\s+({month_pat})\s+(\d{{1,2}})(?:st|nd|rd|th)?(?:,?\s+(\d{{4}}))?\b",
            text_for_dates,
        )
        m_mdy_same_month = re.search(
            rf"\b(?:(?:from|between|kuanzia|kati\s+ya)\s+)?({month_pat})\s+(\d{{1,2}})(?:st|nd|rd|th)?\s+{range_sep}\s+(\d{{1,2}})(?:st|nd|rd|th)?(?:,?\s+(\d{{4}}))?\b",
            text_for_dates,
        )

        range_span_txt: str | None = None
        try:
            if m_iso_range:
                d1 = datetime(int(m_iso_range.group(1)), int(m_iso_range.group(2)), int(m_iso_range.group(3))).date()
                d2 = datetime(int(m_iso_range.group(4)), int(m_iso_range.group(5)), int(m_iso_range.group(6))).date()
                date_range = (d1, d2)
                range_span_txt = m_iso_range.group(0)
            elif m_dmy_range:
                y2 = int(m_dmy_range.group(6)) if m_dmy_range.group(6) else now_local.year
                y1 = int(m_dmy_range.group(3)) if m_dmy_range.group(3) else y2
                d1 = datetime(y1, _MONTHS[m_dmy_range.group(2)], int(m_dmy_range.group(1))).date()
                d2 = datetime(y2, _MONTHS[m_dmy_range.group(5)], int(m_dmy_range.group(4))).date()
                date_range = (d1, d2)
                range_span_txt = m_dmy_range.group(0)
            elif m_dmy_same_month:
                yr = int(m_dmy_same_month.group(4)) if m_dmy_same_month.group(4) else now_local.year
                mo = _MONTHS[m_dmy_same_month.group(3)]
                d1 = datetime(yr, mo, int(m_dmy_same_month.group(1))).date()
                d2 = datetime(yr, mo, int(m_dmy_same_month.group(2))).date()
                date_range = (d1, d2)
                range_span_txt = m_dmy_same_month.group(0)
            elif m_mdy_range:
                y2 = int(m_mdy_range.group(6)) if m_mdy_range.group(6) else now_local.year
                y1 = int(m_mdy_range.group(3)) if m_mdy_range.group(3) else y2
                d1 = datetime(y1, _MONTHS[m_mdy_range.group(1)], int(m_mdy_range.group(2))).date()
                d2 = datetime(y2, _MONTHS[m_mdy_range.group(4)], int(m_mdy_range.group(5))).date()
                date_range = (d1, d2)
                range_span_txt = m_mdy_range.group(0)
            elif m_mdy_same_month:
                yr = int(m_mdy_same_month.group(4)) if m_mdy_same_month.group(4) else now_local.year
                mo = _MONTHS[m_mdy_same_month.group(1)]
                d1 = datetime(yr, mo, int(m_mdy_same_month.group(2))).date()
                d2 = datetime(yr, mo, int(m_mdy_same_month.group(3))).date()
                date_range = (d1, d2)
                range_span_txt = m_mdy_same_month.group(0)
        except ValueError:
            bad_span = (
                (m_iso_range or m_dmy_range or m_dmy_same_month or m_mdy_range or m_mdy_same_month).group(0)
                if (m_iso_range or m_dmy_range or m_dmy_same_month or m_mdy_range or m_mdy_same_month)
                else "date range"
            )
            ambiguities.append(
                ParserAmbiguity(
                    field="time_range",
                    term=bad_span,
                    message=f"Tarehe si sahihi: '{bad_span}'." if is_sw else f"Invalid calendar date range '{bad_span}'.",
                )
            )

        # Relative durations: EN ("last 7 days") + SW ("siku 7 zilizopita", "saa 4 zilizopita", "ndani ya siku 7")
        # Require explicit relative markers in Swahili AND (?!:) so clock times NEVER match!
        num_pat = "|".join(_NUMBER_WORDS.keys())
        m_rel_en = re.search(
            r"\b(?:last|past)\s+(\d+|" + num_pat + r")\s+(day|days|hour|hours|week|weeks)\b",
            text_for_dates,
        )
        m_rel_sw = re.search(
            r"\b(?:(?:ndani\s+ya|katika)\s+(siku|saa|masaa|wiki)\s+(\d+|"
            + num_pat
            + r")(?!:)(?:\s+(?:zilizopita|iliyopita|uliopita))?|(siku|saa|masaa|wiki)\s+(\d+|"
            + num_pat
            + r")(?!:)\s+(?:zilizopita|iliyopita|uliopita))\b",
            text_for_dates,
        )
        m_iso = re.search(r"\b(\d{4})-(\d{2})-(\d{2})\b", text_for_dates)
        m_dmy = re.search(
            r"\b(?:on\s+|tarehe\s+)?(\d{1,2})(?:st|nd|rd|th)?\s+(" + month_pat + r")(?:\s+(\d{4}))?\b",
            text_for_dates,
        )
        m_mdy = re.search(
            r"\b(?:on\s+|tarehe\s+)?(" + month_pat + r")\s+(\d{1,2})(?:st|nd|rd|th)?(?:,?\s+(\d{4}))?\b",
            text_for_dates,
        )
        m_last_night = re.search(r"\b(?:last\s+night|jana\s+usiku|usiku\s+wa\s+jana)\b", text_for_dates)

        target_date = None
        explicit_overnight = False
        if date_range is not None:
            d1, d2 = date_range
            if d1 > d2:
                ambiguities.append(
                    ParserAmbiguity(
                        field="time_range",
                        term=range_span_txt or f"{d1}..{d2}",
                        message=(
                            "Tarehe ya kuanza ni baada ya tarehe ya kuisha; tafadhali sahihisha kipindi."
                            if is_sw
                            else "Start date is later than end date; please adjust the date range."
                        ),
                    )
                )
            elif (d2 - d1).days > MAX_SEARCH_RANGE_DAYS:
                ambiguities.append(
                    ParserAmbiguity(
                        field="time_range",
                        term=range_span_txt or f"{d1}..{d2}",
                        message=(
                            f"Kipindi cha tarehe kinazidi kikomo cha siku {MAX_SEARCH_RANGE_DAYS}."
                            if is_sw
                            else f"Date range exceeds the maximum allowed window of {MAX_SEARCH_RANGE_DAYS} days."
                        ),
                    )
                )
            else:
                if clock_window is not None:
                    (sh, sm), (eh, em) = clock_window
                    start_local = datetime.combine(d1, dt_time(sh, sm, 0), tzinfo=tz)
                    end_local = datetime.combine(d2, dt_time(eh, em, 59, 999999), tzinfo=tz)
                else:
                    start_local = datetime.combine(d1, dt_time(0, 0, 0), tzinfo=tz)
                    end_local = datetime.combine(d2, dt_time(23, 59, 59, 999999), tzinfo=tz)
                from_time = start_local.astimezone(timezone.utc)
                to_time = end_local.astimezone(timezone.utc)
                matched_clauses.append(
                    f"Tarehe: {d1.isoformat()} hadi {d2.isoformat()} ({timezone_name})"
                    if is_sw
                    else f"Date range: {d1.isoformat()} to {d2.isoformat()} ({timezone_name})"
                )
                if range_span_txt:
                    consumed_spans.append(range_span_txt)
        elif m_rel_en or m_rel_sw:
            if m_rel_en:
                qty = _parse_int_token(m_rel_en.group(1))
                unit = m_rel_en.group(2)
                rel_span = m_rel_en.group(0)
            else:
                assert m_rel_sw is not None
                unit = m_rel_sw.group(1) or m_rel_sw.group(3)
                qty = _parse_int_token(m_rel_sw.group(2) or m_rel_sw.group(4))
                rel_span = m_rel_sw.group(0)
            if qty and qty > 0:
                if unit.startswith("hour") or unit in ("saa", "masaa"):
                    from_time = (now_local - timedelta(hours=qty)).astimezone(timezone.utc)
                    to_time = now_utc
                    matched_clauses.append(
                        f"Muda: saa {qty} zilizopita ({timezone_name})"
                        if is_sw
                        else f"Time range: last {qty} hour(s) ({timezone_name})"
                    )
                elif unit.startswith("week") or unit == "wiki":
                    from_time = (now_local - timedelta(days=qty * 7)).astimezone(timezone.utc)
                    to_time = now_utc
                    matched_clauses.append(
                        f"Muda: wiki {qty} zilizopita ({timezone_name})"
                        if is_sw
                        else f"Time range: last {qty} week(s) ({timezone_name})"
                    )
                else:
                    from_time = (now_local - timedelta(days=qty)).astimezone(timezone.utc)
                    to_time = now_utc
                    matched_clauses.append(
                        f"Muda: siku {qty} zilizopita ({timezone_name})"
                        if is_sw
                        else f"Time range: last {qty} day(s) ({timezone_name})"
                    )
                consumed_spans.append(rel_span)
        elif re.search(r"\b(?:last\s+week|past\s+week|wiki\s+iliyopita)\b", text_for_dates):
            from_time = (now_local - timedelta(days=7)).astimezone(timezone.utc)
            to_time = now_utc
            matched_clauses.append(
                f"Muda: siku 7 zilizopita ({timezone_name})"
                if is_sw
                else f"Time range: last 7 days ({timezone_name})"
            )
            consumed_spans.append("wiki iliyopita" if "wiki iliyopita" in text_for_dates else "last week")
        elif m_iso:
            try:
                target_date = datetime(int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3))).date()
                consumed_spans.append(m_iso.group(0))
            except ValueError:
                ambiguities.append(
                    ParserAmbiguity(
                        field="time_range",
                        term=m_iso.group(0),
                        message=f"Tarehe si sahihi: '{m_iso.group(0)}'." if is_sw else f"Invalid calendar date '{m_iso.group(0)}'.",
                    )
                )
        elif m_dmy or m_mdy:
            if m_dmy:
                day = int(m_dmy.group(1))
                month = _MONTHS[m_dmy.group(2)]
                year = int(m_dmy.group(3)) if m_dmy.group(3) else now_local.year
                span_txt = m_dmy.group(0)
            else:
                assert m_mdy is not None
                month = _MONTHS[m_mdy.group(1)]
                day = int(m_mdy.group(2))
                year = int(m_mdy.group(3)) if m_mdy.group(3) else now_local.year
                span_txt = m_mdy.group(0)
            try:
                target_date = datetime(year, month, day).date()
                consumed_spans.append(span_txt)
            except ValueError:
                ambiguities.append(
                    ParserAmbiguity(
                        field="time_range",
                        term=span_txt,
                        message=f"Tarehe si sahihi: '{span_txt}'." if is_sw else f"Invalid calendar date '{span_txt}'.",
                    )
                )
        elif m_last_night:
            target_date = (now_local - timedelta(days=1)).date()
            explicit_overnight = True
            consumed_spans.append(m_last_night.group(0))
        elif re.search(r"\b(?:yesterday|jana)\b", text_for_dates):
            target_date = (now_local - timedelta(days=1)).date()
            consumed_spans.append("jana" if "jana" in text_for_dates else "yesterday")
        elif re.search(
            r"\b(?:today|this\s+morning|this\s+afternoon|this\s+evening|tonight|leo|asubuhi\s+ya\s+leo|mchana\s+huu|jioni\s+hii|usiku\s+huu)\b",
            text_for_dates,
        ):
            target_date = now_local.date()

        if target_date is not None:
            m_morning = re.search(
                r"\b(?:this\s+morning|yesterday\s+morning|leo\s+asubuhi|asubuhi\s+ya\s+leo|jana\s+asubuhi|morning|asubuhi)\b",
                text_for_dates,
            )
            m_afternoon = re.search(
                r"\b(?:this\s+afternoon|yesterday\s+afternoon|leo\s+mchana|mchana\s+huu|jana\s+mchana|afternoon|mchana)\b",
                text_for_dates,
            )
            m_evening = re.search(
                r"\b(?:this\s+evening|yesterday\s+evening|leo\s+jioni|jioni\s+hii|jana\s+jioni|evening|jioni)\b",
                text_for_dates,
            )
            m_tonight = re.search(r"\b(?:tonight|leo\s+usiku|usiku\s+huu)\b", text_for_dates)
            m_night = re.search(r"\b(?:last\s+night|yesterday\s+night|jana\s+usiku|usiku\s+wa\s+jana|night|usiku)\b", text_for_dates)

            if clock_window is not None:
                (sh, sm), (eh, em) = clock_window
                start_local = datetime.combine(target_date, dt_time(sh, sm, 0), tzinfo=tz)
                end_local = datetime.combine(target_date, dt_time(eh, em, 59, 999999), tzinfo=tz)
                matched_clauses.append(
                    f"Muda: {target_date.isoformat()} {sh:02d}:{sm:02d}–{eh:02d}:{em:02d} ({timezone_name})"
                    if is_sw
                    else f"Time range: {target_date.isoformat()} {sh:02d}:{sm:02d}–{eh:02d}:{em:02d} ({timezone_name})"
                )
            elif explicit_overnight or (m_night and not m_tonight):
                next_day = target_date + timedelta(days=1)
                start_local = datetime.combine(target_date, dt_time(20, 0, 0), tzinfo=tz)
                end_local = datetime.combine(next_day, dt_time(5, 59, 59, 999999), tzinfo=tz)
                matched_clauses.append(
                    f"Muda: {target_date.isoformat()} usiku 20:00–06:00 ({timezone_name})"
                    if is_sw
                    else f"Time range: {target_date.isoformat()} night 20:00–06:00 ({timezone_name})"
                )
                if m_night:
                    consumed_spans.append(m_night.group(0))
            elif m_morning:
                start_local = datetime.combine(target_date, dt_time(5, 0, 0), tzinfo=tz)
                end_local = datetime.combine(target_date, dt_time(11, 59, 59, 999999), tzinfo=tz)
                matched_clauses.append(
                    f"Muda: {target_date.isoformat()} asubuhi 05:00–12:00 ({timezone_name})"
                    if is_sw
                    else f"Time range: {target_date.isoformat()} morning 05:00–12:00 ({timezone_name})"
                )
                consumed_spans.append(m_morning.group(0))
            elif m_afternoon:
                start_local = datetime.combine(target_date, dt_time(12, 0, 0), tzinfo=tz)
                end_local = datetime.combine(target_date, dt_time(17, 59, 59, 999999), tzinfo=tz)
                matched_clauses.append(
                    f"Muda: {target_date.isoformat()} mchana 12:00–18:00 ({timezone_name})"
                    if is_sw
                    else f"Time range: {target_date.isoformat()} afternoon 12:00–18:00 ({timezone_name})"
                )
                consumed_spans.append(m_afternoon.group(0))
            elif m_evening:
                start_local = datetime.combine(target_date, dt_time(18, 0, 0), tzinfo=tz)
                end_local = datetime.combine(target_date, dt_time(21, 59, 59, 999999), tzinfo=tz)
                matched_clauses.append(
                    f"Muda: {target_date.isoformat()} jioni 18:00–22:00 ({timezone_name})"
                    if is_sw
                    else f"Time range: {target_date.isoformat()} evening 18:00–22:00 ({timezone_name})"
                )
                consumed_spans.append(m_evening.group(0))
            elif m_tonight:
                start_local = datetime.combine(target_date, dt_time(20, 0, 0), tzinfo=tz)
                end_local = datetime.combine(target_date, dt_time(23, 59, 59, 999999), tzinfo=tz)
                matched_clauses.append(
                    f"Muda: {target_date.isoformat()} usiku 20:00–24:00 ({timezone_name})"
                    if is_sw
                    else f"Time range: {target_date.isoformat()} tonight 20:00–24:00 ({timezone_name})"
                )
                consumed_spans.append(m_tonight.group(0))
            else:
                start_local = datetime.combine(target_date, dt_time(0, 0, 0), tzinfo=tz)
                end_local = datetime.combine(target_date, dt_time(23, 59, 59, 999999), tzinfo=tz)
                matched_clauses.append(
                    f"Tarehe: {target_date.isoformat()} ({timezone_name})"
                    if is_sw
                    else f"Date: {target_date.isoformat()} ({timezone_name})"
                )
            from_time = start_local.astimezone(timezone.utc)
            to_time = end_local.astimezone(timezone.utc)
        elif date_range is None and clock_window is not None:
            ambiguities.append(
                ParserAmbiguity(
                    field="time_range",
                    term=m_clock.group(0) if m_clock else "time window",
                    message=(
                        "Muda wa saa umetajwa bila tarehe (mf. leo, jana, au tarehe 12 Desemba)."
                        if is_sw
                        else "A clock time window was given without a date (e.g., today, yesterday, or 12 December)."
                    ),
                )
            )

        # 10. Detect unresolved meaningful terms so nothing is silently ignored
        residual = text_lower
        for sp in sorted(consumed_spans, key=len, reverse=True):
            if sp:
                residual = re.sub(rf"(?<![a-z0-9]){re.escape(sp.lower())}(?![a-z0-9])", " ", residual)
        tokens = re.findall(r"[a-z0-9_-]+", residual)
        unresolved = [
            tok for tok in tokens
            if tok not in _STOP_WORDS and len(tok) > 1 and not tok.isdigit()
        ]
        # Deduplicate while preserving order
        unresolved = list(dict.fromkeys(unresolved))

        filters = SearchFilterSpec(
            site_id=site_id,
            area_id=area_id,
            zone_id=zone_id,
            analytics_region_id=analytics_region_id,
            camera_id=camera_id,
            source_type=source_type,
            event_types=event_types,
            f05_rule_types=f05_rule_types,
            object_classes=object_classes,
            severities=severities,
            provenance_statuses=provenance_statuses,
            review_statuses=review_statuses,
            lifecycle_statuses=lifecycle_statuses,
            plate_query=plate_query,
            vehicle_colors=vehicle_colors,
            vehicle_types=vehicle_types,
            vehicle_makes=vehicle_makes,
            vehicle_models=vehicle_models,
            from_time=from_time,
            to_time=to_time,
            timezone_name=timezone_name,
        )

        # Decide transparent intent & readiness
        if unsupported:
            intent = "unsupported_request"
            ready = False
            interpretation = (
                "Ombi lina sifa zisizotumika au hatua zisizoruhusiwa: " + "; ".join(unsupported)
                if is_sw
                else "Request contains unsupported attributes or disallowed actions: " + "; ".join(unsupported)
            )
        elif ambiguities:
            intent = "clarification_required"
            ready = False
            interpretation = (
                "Ufafanuzi unahitajika kabla ya kutafuta: " + "; ".join(a.message for a in ambiguities)
                if is_sw
                else "Clarification needed before running search: " + "; ".join(a.message for a in ambiguities)
            )
        elif not matched_clauses:
            intent = "clarification_required"
            ready = False
            interpretation = (
                "Haikuwezekana kutafsiri vichujio vya VIMAS kutoka swali hili. "
                "Jaribu kutaja kituo, kamera, kitu (mf. moto, moshi, mtu, gari), "
                "kitendo cha eneo (kuingia, kutoka, kuvuka mstari), au tarehe (leo, jana, siku 7 zilizopita)."
                if is_sw
                else (
                    "Could not map any structured VIMAS filters from this query. "
                    "Try referencing a known site, camera, object class (e.g., fire, smoke, person, car), "
                    "F05 spatial action (entered, exited, crossed, dwell), or date range, or use the structured filters."
                )
            )
        else:
            intent = "search_events"
            ready = True
            interpretation = (
                "Inatafuta matukio yanayolingana na: " + " · ".join(matched_clauses)
                if is_sw
                else "Searching events matching: " + " · ".join(matched_clauses)
            )
            if unresolved:
                warnings.append(
                    f"Maneno yasiyotambuliwa hayakutumika kama vichujio: {', '.join(unresolved)}. Hakiki vichujio au ongeza neno la utafutaji."
                    if is_sw
                    else (
                        f"Unrecognized terms not mapped to structured filters: {', '.join(unresolved)}. "
                        "Verify the parsed filters or add a keyword text filter."
                    )
                )

        return ParsedQueryProposal(
            raw_query=raw,
            parser_provider=self.provider_name,
            intent=intent,
            ready_to_execute=ready,
            filters=filters,
            interpretation=interpretation,
            matched_clauses=matched_clauses,
            unresolved_terms=unresolved,
            ambiguities=ambiguities,
            unsupported_concepts=unsupported,
            warnings=warnings,
        )


default_search_parser = DeterministicSearchParser()
