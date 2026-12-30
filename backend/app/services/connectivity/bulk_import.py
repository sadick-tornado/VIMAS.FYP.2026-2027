"""Bulk Camera Configuration Import — Parser, Pre-Import Validator & Atomic Per-Camera Applier.

Integrates natively with VIMAS's existing canonical architecture without introducing a
duplicate camera registry:
- F01: Site, SiteArea, SiteZone, and CameraInventory (with hierarchy & purpose metadata)
- F03: CameraConnection + AES-256-GCM DeviceCredential vault (zero plaintext secret storage)
- Runtime Live Monitoring: Optional automatic sync into `cameras` via `upsert_camera_connection`
- F04 Camera Wall: Deterministic relative positioning plan ordered by Site -> Area -> Zone ->
  explicit `wall_position` -> purpose priority -> camera name.

Security & truthfulness invariants:
- Plaintext passwords are NEVER returned in validation responses, error details, or audit logs.
- Imported cameras always begin in `CONFIGURED` / `UNVERIFIED` connectivity state—never claimed
  `ONLINE` until an actual RTSP/ONVIF probe succeeds.
- Every camera is applied inside its own SQLAlchemy savepoint so a single device error never
  aborts or corrupts valid sibling cameras.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass, field
import io
import json
import re
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import func, select
from sqlalchemy.orm import Session
import yaml

from app.core.config import settings
from app.database.models import (
    CameraConnection,
    CameraInventory,
    Site,
    SiteArea,
    SiteZone,
    User,
)
from app.services.connectivity.security import (
    ConnectivitySecurityError,
    redact_secrets,
    sanitize_stream_path,
    validate_device_host,
    validate_port,
    vault_key_status,
)
from app.services.connectivity.service import upsert_camera_connection
from app.services.connectivity.state_machine import (
    ProtocolMode,
    RtspTransport,
    utcnow,
)
from app.services.site_registry import (
    AreaType,
    CameraPurpose,
    CameraType,
    CapabilityCertainty,
    ConnectionState,
    RecordStatus,
    SiteType,
    ZoneType,
    record_audit,
)

MAX_BULK_IMPORT_CAMERAS = 200
MAX_SCRIPT_BYTES = 512 * 1024  # 512 KiB

_CODE_CLEAN_RE = re.compile(r"[^A-Z0-9_.-]+")
_CODE_VALID_RE = re.compile(r"^[A-Z0-9][A-Z0-9_.-]{0,39}$")

# Logical operational priority order when auto-positioning cameras without explicit wall_position
_PURPOSE_ORDER: dict[str, int] = {
    "ENTRANCE": 1,
    "PERIMETER": 2,
    "EXIT": 3,
    "PARKING": 4,
    "TRAFFIC": 5,
    "WAREHOUSE": 6,
    "PRODUCTION_LINE": 7,
    "CROWD": 8,
    "CORRIDOR": 9,
    "GENERAL": 10,
    "OTHER": 11,
}

# Field alias map so operators can write clean intuitive YAML/JSON/CSV scripts
_FIELD_ALIASES: dict[str, str] = {
    "camera_code": "code",
    "id": "code",
    "camera_name": "name",
    "title": "name",
    "ip": "host",
    "ip_address": "host",
    "address": "host",
    "hostname": "host",
    "rtsp_url": "stream_url",
    "url": "stream_url",
    "source_url": "stream_url",
    "source": "stream_url",
    "type": "camera_type",
    "cam_type": "camera_type",
    "role": "purpose",
    "protocol": "protocol_mode",
    "port": "rtsp_port",
    "scheme": "rtsp_scheme",
    "path": "rtsp_path",
    "stream_path": "rtsp_path",
    "main_path": "rtsp_path",
    "sub_path": "substream_path",
    "transport": "rtsp_transport",
    "profile": "selected_monitoring_profile",
    "monitoring_profile": "selected_monitoring_profile",
    "user": "username",
    "login": "username",
    "pass": "password",
    "pwd": "password",
    "site": "site_code",
    "area": "area_code",
    "building": "area_code",
    "building_code": "area_code",
    "building_name": "area_name",
    "zone": "zone_code",
    "direction": "view_direction",
    "facing": "view_direction",
    "notes": "mounting_notes",
    "mount_notes": "mounting_notes",
    "location_notes": "mounting_notes",
    "vendor": "manufacturer",
    "brand": "manufacturer",
    "model": "device_model",
    "firmware": "firmware_version",
    "position": "wall_position",
    "slot": "wall_position",
    "order": "wall_position",
    "grid_position": "wall_position",
    "sync_live": "sync_runtime_camera",
    "sync_monitoring": "sync_runtime_camera",
    "active": "enabled",
}

_KNOWN_CAMERA_FIELDS: frozenset[str] = frozenset(
    {
        "code",
        "name",
        "description",
        "host",
        "stream_url",
        "camera_type",
        "purpose",
        "purpose_custom",
        "protocol_mode",
        "rtsp_scheme",
        "rtsp_port",
        "rtsp_path",
        "substream_path",
        "rtsp_transport",
        "onvif_port",
        "onvif_use_tls",
        "onvif_endpoint_path",
        "tls_verify",
        "trusted_cert_sha256",
        "selected_monitoring_profile",
        "username",
        "password",
        "site_id",
        "site_code",
        "site_name",
        "site_type",
        "area_id",
        "area_code",
        "area_name",
        "area_type",
        "zone_id",
        "zone_code",
        "zone_name",
        "zone_type",
        "view_direction",
        "mounting_notes",
        "manufacturer",
        "device_model",
        "firmware_version",
        "recorder_channel_ref",
        "wall_position",
        "enabled",
        "sync_runtime_camera",
        "is_test_source",
    }
)


def _normalize_code(raw: str) -> str:
    cleaned = _CODE_CLEAN_RE.sub("-", raw.strip().upper()).strip("-._")
    if not cleaned:
        return ""
    if not cleaned[0].isalnum():
        cleaned = f"C{cleaned}"
    return cleaned[:40]


def _coerce_bool(val: Any, default: bool) -> bool:
    if val is None or val == "":
        return default
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return bool(val)
    s = str(val).strip().lower()
    if s in {"1", "true", "yes", "y", "on", "enabled"}:
        return True
    if s in {"0", "false", "no", "n", "off", "disabled"}:
        return False
    raise ValueError(f"Expected boolean value (true/false), got '{val}'.")


def _coerce_int(val: Any, field_name: str) -> int | None:
    if val is None or val == "":
        return None
    if isinstance(val, bool):
        raise ValueError(f"{field_name} must be an integer, not a boolean.")
    try:
        return int(str(val).strip())
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field_name} must be a whole number, got '{val}'.") from exc


def _normalize_raw_dict(raw: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """Map user-friendly aliases to canonical field names and track unknown keys."""
    out: dict[str, Any] = {}
    unknown: list[str] = []
    for k, v in raw.items():
        if k is None:
            continue
        key = str(k).strip().lower().replace(" ", "_").replace("-", "_")
        if not key:
            continue
        canonical = _FIELD_ALIASES.get(key, key)
        if canonical not in _KNOWN_CAMERA_FIELDS:
            unknown.append(str(k).strip())
            continue
        # Normalize empty CSV strings to None
        if isinstance(v, str) and v.strip() == "":
            v = None
        if canonical not in out or out[canonical] is None:
            out[canonical] = v
    return out, unknown


def _detect_format(content: str, format_hint: str) -> str:
    hint = (format_hint or "auto").strip().lower()
    if hint in {"yaml", "yml"}:
        return "yaml"
    if hint == "json":
        return "json"
    if hint == "csv":
        return "csv"

    stripped = content.lstrip("\ufeff").strip()
    if not stripped:
        return "yaml"
    if stripped.startswith("{") or stripped.startswith("["):
        return "json"

    first_non_comment = ""
    for line in stripped.splitlines():
        s = line.strip()
        if s and not s.startswith("#"):
            first_non_comment = s
            break

    # CSV header detection: comma-separated header tokens without YAML key: value colon
    if "," in first_non_comment and ":" not in first_non_comment:
        return "csv"
    return "yaml"


def parse_bulk_camera_script(
    content: str,
    format_hint: str = "auto",
) -> tuple[str, dict[str, Any], list[tuple[int, dict[str, Any]]], list[str]]:
    """Parse YAML, JSON, or CSV bulk camera script into (format, defaults, indexed_rows, errors)."""
    if not content or not content.strip():
        return "yaml", {}, [], ["Configuration script is empty. Paste or upload a YAML, JSON, or CSV script."]

    raw_bytes = content.encode("utf-8", errors="replace")
    if len(raw_bytes) > MAX_SCRIPT_BYTES:
        return (
            "yaml",
            {},
            [],
            [f"Script exceeds maximum size of {MAX_SCRIPT_BYTES // 1024} KiB."],
        )

    cleaned_content = content.lstrip("\ufeff")
    fmt = _detect_format(cleaned_content, format_hint)
    defaults: dict[str, Any] = {}
    rows: list[tuple[int, dict[str, Any]]] = []
    errors: list[str] = []

    if fmt == "json":
        try:
            doc = json.loads(cleaned_content)
        except json.JSONDecodeError as exc:
            return fmt, {}, [], [f"Invalid JSON syntax at line {exc.lineno}, column {exc.colno}: {redact_secrets(exc.msg)}"]
        if isinstance(doc, list):
            raw_list = doc
        elif isinstance(doc, dict):
            if isinstance(doc.get("defaults"), dict):
                defaults = dict(doc["defaults"])
            elif doc.get("defaults") is not None:
                errors.append("Top-level 'defaults' must be an object.")
            raw_list = doc.get("cameras")
            if not isinstance(raw_list, list):
                errors.append("JSON object must contain a 'cameras' array (or supply a top-level JSON array).")
                return fmt, defaults, [], errors
        else:
            return fmt, {}, [], ["JSON root must be an object with 'cameras' or a JSON array of camera objects."]
        for idx, item in enumerate(raw_list, start=1):
            if not isinstance(item, dict):
                errors.append(f"Camera entry #{idx} must be an object, got {type(item).__name__}.")
            else:
                rows.append((idx, item))

    elif fmt == "yaml":
        try:
            doc = yaml.safe_load(cleaned_content)
        except yaml.YAMLError as exc:
            mark = getattr(exc, "problem_mark", None)
            loc = f" at line {mark.line + 1}, column {mark.column + 1}" if mark else ""
            problem = redact_secrets(str(getattr(exc, "problem", None) or exc))
            return fmt, {}, [], [f"Invalid YAML syntax{loc}: {problem}"]
        if doc is None:
            return fmt, {}, [], ["YAML document is empty."]
        if isinstance(doc, list):
            raw_list = doc
        elif isinstance(doc, dict):
            if isinstance(doc.get("defaults"), dict):
                defaults = dict(doc["defaults"])
            elif doc.get("defaults") is not None:
                errors.append("Top-level 'defaults' must be a mapping.")
            raw_list = doc.get("cameras")
            if not isinstance(raw_list, list):
                errors.append("YAML document must contain a 'cameras:' list (or be a top-level list of cameras).")
                return fmt, defaults, [], errors
        else:
            return fmt, {}, [], ["YAML root must be a mapping with 'cameras:' or a list of camera entries."]
        for idx, item in enumerate(raw_list, start=1):
            if not isinstance(item, dict):
                errors.append(f"Camera entry #{idx} must be a mapping, got {type(item).__name__}.")
            else:
                rows.append((idx, item))

    else:  # csv
        # Filter leading comment lines starting with '#'
        lines = [ln for ln in cleaned_content.splitlines() if ln.strip() and not ln.lstrip().startswith("#")]
        if len(lines) < 2:
            return fmt, {}, [], ["CSV script must include a header row and at least one camera data row."]
        try:
            reader = csv.DictReader(io.StringIO("\n".join(lines)))
            if not reader.fieldnames:
                return fmt, {}, [], ["CSV header row is missing."]
            for row_num, rec in enumerate(reader, start=1):
                if not any(v and str(v).strip() for v in rec.values()):
                    continue
                rows.append((row_num, dict(rec)))
        except csv.Error as exc:
            return fmt, {}, [], [f"Invalid CSV format: {exc}"]

    if not rows and not errors:
        errors.append("No camera entries were found in the script.")
    if len(rows) > MAX_BULK_IMPORT_CAMERAS:
        errors.append(
            f"Script defines {len(rows)} cameras, exceeding the maximum of {MAX_BULK_IMPORT_CAMERAS} cameras per import."
        )

    return fmt, defaults, rows, errors


@dataclass
class _PreparedCamera:
    index: int
    code: str
    name: str
    description: str | None
    site_id: str | None
    site_code: str
    site_name: str
    site_type: str
    site_exists: bool
    area_id: str | None
    area_code: str | None
    area_name: str | None
    area_type: str
    area_exists: bool
    zone_id: str | None
    zone_code: str | None
    zone_name: str | None
    zone_type: str
    zone_exists: bool
    camera_type: str
    purpose: str
    purpose_custom: str | None
    view_direction: str | None
    mounting_notes: str | None
    manufacturer: str | None
    device_model: str | None
    firmware_version: str | None
    recorder_channel_ref: str | None
    protocol_mode: str
    host: str
    rtsp_scheme: str
    rtsp_port: int
    rtsp_path: str | None
    substream_path: str | None
    rtsp_transport: str
    onvif_port: int | None
    onvif_use_tls: bool
    onvif_endpoint_path: str
    tls_verify: bool
    trusted_cert_sha256: str | None
    selected_monitoring_profile: str
    enabled: bool
    sync_runtime_camera: bool
    is_test_source: bool
    username: str | None
    password: str | None
    wall_position: int | None
    existing_camera_id: str | None = None
    planned_action: str = "CREATE"  # CREATE | UPDATE | SKIP | ERROR
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    assigned_slot: int | None = None

    def to_public_dict(self) -> dict[str, Any]:
        """Strictly secret-free representation safe for API responses and UI previews."""
        sanitized_uri = (
            f"{self.rtsp_scheme}://{self.host}:{self.rtsp_port}{self.rtsp_path}"
            if (self.host and self.rtsp_path)
            else (f"{self.rtsp_scheme}://{self.host}:{self.rtsp_port}" if self.host else None)
        )
        return {
            "index": self.index,
            "code": self.code,
            "name": self.name,
            "host": self.host,
            "rtsp_port": self.rtsp_port,
            "rtsp_scheme": self.rtsp_scheme,
            "rtsp_path": self.rtsp_path,
            "substream_path": self.substream_path,
            "sanitized_uri": sanitized_uri,
            "protocol_mode": self.protocol_mode,
            "rtsp_transport": self.rtsp_transport,
            "onvif_port": self.onvif_port,
            "camera_type": self.camera_type,
            "purpose": self.purpose,
            "site_id": self.site_id,
            "site_code": self.site_code,
            "site_name": self.site_name,
            "site_exists": self.site_exists,
            "area_code": self.area_code,
            "area_name": self.area_name,
            "area_exists": self.area_exists,
            "zone_code": self.zone_code,
            "zone_name": self.zone_name,
            "zone_exists": self.zone_exists,
            "view_direction": self.view_direction,
            "mounting_notes": self.mounting_notes,
            "manufacturer": self.manufacturer,
            "device_model": self.device_model,
            "enabled": self.enabled,
            "sync_runtime_camera": self.sync_runtime_camera,
            "has_credentials": bool(self.username or self.password),
            "has_username": bool(self.username),
            "has_password": bool(self.password),
            "wall_position": self.wall_position,
            "assigned_slot": self.assigned_slot,
            "existing_camera_id": self.existing_camera_id,
            "planned_action": self.planned_action,
            "errors": list(self.errors),
            "warnings": list(self.warnings),
        }


def _recommended_wall_grid(count: int) -> tuple[str, int]:
    if count <= 1:
        return "1", 1
    if count <= 4:
        return "4", 2
    if count <= 6:
        return "6", 3
    if count <= 9:
        return "9", 3
    return "custom", 4


def _assign_relative_positions(items: list[_PreparedCamera]) -> list[dict[str, Any]]:
    """Compute deterministic relative positions & Camera Wall placement plan for valid items."""
    placeable = [it for it in items if it.planned_action in {"CREATE", "UPDATE"}]
    if not placeable:
        return []

    used_slots: set[int] = set()
    explicit = sorted(
        [it for it in placeable if it.wall_position is not None],
        key=lambda it: (it.wall_position or 0, it.index),
    )
    for it in explicit:
        slot = it.wall_position or 1
        while slot in used_slots:
            slot += 1
        it.assigned_slot = slot
        used_slots.add(slot)

    auto_items = [it for it in placeable if it.wall_position is None]
    auto_items.sort(
        key=lambda it: (
            it.site_code or "",
            it.area_code or "ZZZ",
            it.zone_code or "ZZZ",
            _PURPOSE_ORDER.get(it.purpose, 99),
            it.name.lower(),
            it.index,
        )
    )
    next_slot = 1
    for it in auto_items:
        while next_slot in used_slots:
            next_slot += 1
        it.assigned_slot = next_slot
        used_slots.add(next_slot)
        next_slot += 1

    ordered = sorted(placeable, key=lambda it: (it.assigned_slot or 9999, it.index))
    return [
        {
            "slot": it.assigned_slot,
            "index": it.index,
            "code": it.code,
            "name": it.name,
            "site_code": it.site_code,
            "site_name": it.site_name,
            "area_code": it.area_code,
            "zone_code": it.zone_code,
            "purpose": it.purpose,
            "camera_type": it.camera_type,
            "explicit_position": it.wall_position is not None,
        }
        for it in ordered
    ]


def _prepare_and_validate(
    db: Session,
    content: str,
    *,
    format_hint: str = "auto",
    default_site_id: str | None = None,
    duplicate_strategy: str = "skip",
    auto_create_hierarchy: bool = True,
) -> tuple[str, list[_PreparedCamera], list[str], list[str], dict[str, Any]]:
    if duplicate_strategy not in {"skip", "update", "fail_on_duplicate"}:
        return (
            "yaml",
            [],
            [f"Unsupported duplicate_strategy '{duplicate_strategy}'. Use 'skip', 'update', or 'fail_on_duplicate'."],
            [],
            {},
        )

    fmt, raw_defaults, raw_rows, parse_errors = parse_bulk_camera_script(content, format_hint)
    if parse_errors:
        return fmt, [], parse_errors, [], {}

    norm_defaults, unknown_defaults = _normalize_raw_dict(raw_defaults)
    global_warnings: list[str] = []
    global_errors: list[str] = []
    if unknown_defaults:
        global_warnings.append(
            f"Ignored unrecognized field(s) in defaults: {', '.join(sorted(set(unknown_defaults)))}."
        )

    # Pre-load existing F01 & F03 snapshots in single queries for fast validation
    sites_all = db.scalars(select(Site)).all()
    sites_by_id = {s.id: s for s in sites_all}
    sites_by_code = {s.code.upper(): s for s in sites_all if s.code}
    sites_by_name = {s.name.strip().lower(): s for s in sites_all if s.name}

    fallback_site: Site | None = None
    if default_site_id:
        fallback_site = sites_by_id.get(default_site_id)
        if fallback_site is None:
            global_errors.append(f"Selected default site '{default_site_id}' was not found.")
        elif fallback_site.status != RecordStatus.ACTIVE.value:
            global_errors.append(f"Selected default site '{fallback_site.name}' is archived.")

    areas_all = db.scalars(select(SiteArea)).all()
    areas_by_site_name = {(a.site_id, a.name.strip().lower()): a for a in areas_all}
    areas_by_id = {a.id: a for a in areas_all}

    zones_all = db.scalars(select(SiteZone)).all()
    zones_by_site_code = {
        (z.site_id, z.code.strip().upper()): z
        for z in zones_all
        if z.code and z.code.strip()
    }
    zones_by_id = {z.id: z for z in zones_all}

    cams_all = db.scalars(select(CameraInventory)).all()
    cams_by_site_code = {
        (c.site_id, c.code.strip().upper()): c
        for c in cams_all
        if c.code and c.code.strip()
    }

    conns_all = db.scalars(select(CameraConnection)).all()
    conns_by_endpoint: dict[tuple[str, int, str], CameraConnection] = {
        (c.host.lower(), int(c.rtsp_port), (c.rtsp_path or "").strip()): c
        for c in conns_all
    }

    vault_status = vault_key_status()
    any_credentials_present = False

    seen_script_codes: dict[tuple[str, str], int] = {}
    seen_script_endpoints: dict[tuple[str, int, str], int] = {}
    seen_wall_positions: dict[int, int] = {}

    prepared: list[_PreparedCamera] = []
    hierarchy_sites_new: dict[str, dict[str, Any]] = {}
    hierarchy_areas_new: dict[tuple[str, str], dict[str, Any]] = {}
    hierarchy_zones_new: dict[tuple[str, str], dict[str, Any]] = {}

    for idx, raw_entry in raw_rows:
        norm_entry, unknown_keys = _normalize_raw_dict(raw_entry)
        merged = {**norm_defaults, **{k: v for k, v in norm_entry.items() if v is not None}}

        item_errors: list[str] = []
        item_warnings: list[str] = []

        if unknown_keys:
            item_warnings.append(f"Ignored unrecognized field(s): {', '.join(sorted(set(unknown_keys)))}.")

        # 1. Name & Code
        name = str(merged.get("name") or "").strip()
        if not name:
            item_errors.append("Missing required field 'name'.")
        elif len(name) > 150:
            item_errors.append("Camera 'name' exceeds 150 characters.")

        raw_code = str(merged.get("code") or "").strip()
        if raw_code:
            code = _normalize_code(raw_code)
            if not _CODE_VALID_RE.match(code):
                item_errors.append(
                    f"Invalid camera code '{raw_code}'. Use 1–40 letters, digits, '-', '_' or '.' starting with a letter/digit."
                )
        else:
            base_slug = _normalize_code(name)[:28] if name else ""
            code = f"{base_slug}-{idx:02d}" if base_slug else f"CAM-{idx:02d}"
            item_warnings.append(f"No 'code' provided; auto-generated code '{code}'.")

        # 2. Parse optional shorthand stream_url into scheme / host / port / path / credentials
        # Per-camera stream_url overrides inherited defaults unless explicitly set on the entry itself.
        host_raw = str(merged.get("host") or "").strip()
        rtsp_scheme = str(merged.get("rtsp_scheme") or "rtsp").strip().lower()
        rtsp_port_raw = merged.get("rtsp_port")
        rtsp_path_raw = merged.get("rtsp_path")
        username = str(merged.get("username")).strip() if merged.get("username") is not None else None
        password = str(merged.get("password")) if merged.get("password") is not None else None

        stream_url_raw = str(merged.get("stream_url") or "").strip()
        if stream_url_raw:
            try:
                parsed = urlsplit(stream_url_raw)
                if parsed.scheme.lower() not in {"rtsp", "rtsps"}:
                    item_errors.append(
                        f"stream_url scheme '{parsed.scheme or 'missing'}' is unsupported; use rtsp:// or rtsps://."
                    )
                else:
                    if norm_entry.get("rtsp_scheme") is None:
                        rtsp_scheme = parsed.scheme.lower()
                    if norm_entry.get("host") is None and parsed.hostname:
                        host_raw = parsed.hostname
                    if norm_entry.get("rtsp_port") is None and parsed.port:
                        rtsp_port_raw = parsed.port
                    if norm_entry.get("rtsp_path") is None and parsed.path:
                        rtsp_path_raw = parsed.path + (f"?{parsed.query}" if parsed.query else "")
                    if parsed.username and norm_entry.get("username") is None:
                        username = parsed.username
                    if parsed.password and norm_entry.get("password") is None:
                        password = parsed.password
                        item_warnings.append(
                            "Inline password detected in stream_url; it will be stripped from the URL and stored encrypted."
                        )
            except ValueError as exc:
                item_errors.append(
                    f"Invalid stream_url: {redact_secrets(str(exc), (username, password))}"
                )

        # 3. Validate Host / IP address strictly using F03 validate_device_host
        is_test_source = False
        try:
            is_test_source = _coerce_bool(merged.get("is_test_source"), False)
        except ValueError as exc:
            item_errors.append(str(exc))

        validated_host = ""
        if not host_raw:
            item_errors.append("Missing required field 'ip' (or 'host' / 'stream_url').")
        else:
            try:
                allow_lb = settings.loopback_sources_allowed
                validated_host, _ = validate_device_host(host_raw, allow_loopback=allow_lb, allow_unresolved=True)
            except ConnectivitySecurityError as exc:
                item_errors.append(f"Invalid IP/host '{host_raw}': {exc.message}")

        # 4. Ports, Scheme, Paths & Protocol
        if rtsp_scheme not in {"rtsp", "rtsps"}:
            item_errors.append(f"Invalid rtsp_scheme '{rtsp_scheme}'. Must be 'rtsp' or 'rtsps'.")

        rtsp_port = 554
        try:
            parsed_port = _coerce_int(rtsp_port_raw, "rtsp_port")
            rtsp_port = validate_port(parsed_port if parsed_port is not None else 554, label="rtsp_port")
        except (ValueError, ConnectivitySecurityError) as exc:
            item_errors.append(str(exc))

        onvif_port: int | None = 80
        try:
            parsed_onvif = _coerce_int(merged.get("onvif_port"), "onvif_port")
            if parsed_onvif is not None:
                onvif_port = validate_port(parsed_onvif, label="onvif_port")
            elif "onvif_port" in merged and merged.get("onvif_port") is None:
                onvif_port = None
        except (ValueError, ConnectivitySecurityError) as exc:
            item_errors.append(str(exc))

        rtsp_path: str | None = None
        substream_path: str | None = None
        onvif_endpoint_path = "/onvif/device_service"
        try:
            rtsp_path = sanitize_stream_path(str(rtsp_path_raw)) if rtsp_path_raw else None
        except ConnectivitySecurityError as exc:
            item_errors.append(f"Invalid rtsp_path: {exc.message}")
        try:
            sub_raw = merged.get("substream_path")
            substream_path = sanitize_stream_path(str(sub_raw)) if sub_raw else None
        except ConnectivitySecurityError as exc:
            item_errors.append(f"Invalid substream_path: {exc.message}")
        try:
            ep_raw = merged.get("onvif_endpoint_path")
            if ep_raw:
                onvif_endpoint_path = sanitize_stream_path(str(ep_raw)) or "/onvif/device_service"
        except ConnectivitySecurityError as exc:
            item_errors.append(f"Invalid onvif_endpoint_path: {exc.message}")

        protocol_raw = str(merged.get("protocol_mode") or ProtocolMode.MANUAL_RTSP.value).strip().upper()
        try:
            protocol_mode = ProtocolMode(protocol_raw).value
        except ValueError:
            valid_modes = ", ".join(m.value for m in ProtocolMode)
            item_errors.append(f"Invalid protocol_mode '{protocol_raw}'. Allowed: {valid_modes}.")
            protocol_mode = ProtocolMode.MANUAL_RTSP.value

        transport_raw = str(merged.get("rtsp_transport") or RtspTransport.TCP.value).strip().lower()
        try:
            rtsp_transport = RtspTransport(transport_raw).value
        except ValueError:
            item_errors.append(f"Invalid rtsp_transport '{transport_raw}'. Allowed: tcp, udp.")
            rtsp_transport = RtspTransport.TCP.value

        mon_profile = str(merged.get("selected_monitoring_profile") or "substream").strip().lower()
        if mon_profile not in {"main", "substream"}:
            item_errors.append("selected_monitoring_profile must be 'substream' or 'main'.")
            mon_profile = "substream"

        if protocol_mode == ProtocolMode.MANUAL_RTSP.value and not rtsp_path and not substream_path:
            item_warnings.append(
                "No rtsp_path or substream_path supplied; camera will register without a default RTSP stream path."
            )

        # 5. Camera Type & Purpose enums
        cam_type_raw = str(merged.get("camera_type") or CameraType.FIXED.value).strip().upper()
        if cam_type_raw in {"DOME", "BULLET", "BOX", "TURRET", "STATIC"}:
            cam_type_raw = CameraType.FIXED.value
        try:
            camera_type = CameraType(cam_type_raw).value
        except ValueError:
            valid_types = ", ".join(t.value for t in CameraType)
            item_errors.append(f"Invalid camera_type '{cam_type_raw}'. Allowed: {valid_types} (or dome/bullet/turret).")
            camera_type = CameraType.UNKNOWN.value

        purpose_raw = str(merged.get("purpose") or CameraPurpose.GENERAL.value).strip().upper()
        try:
            purpose = CameraPurpose(purpose_raw).value
        except ValueError:
            valid_p = ", ".join(p.value for p in CameraPurpose)
            item_errors.append(f"Invalid purpose '{purpose_raw}'. Allowed: {valid_p}.")
            purpose = CameraPurpose.GENERAL.value

        # 6. Booleans & Wall Position
        enabled = True
        sync_runtime_camera = True
        onvif_use_tls = False
        tls_verify = True
        try:
            enabled = _coerce_bool(merged.get("enabled"), True)
            sync_runtime_camera = _coerce_bool(merged.get("sync_runtime_camera"), True)
            onvif_use_tls = _coerce_bool(merged.get("onvif_use_tls"), False)
            tls_verify = _coerce_bool(merged.get("tls_verify"), True)
        except ValueError as exc:
            item_errors.append(str(exc))

        wall_position: int | None = None
        try:
            wall_position = _coerce_int(merged.get("wall_position"), "wall_position")
            if wall_position is not None and (wall_position < 1 or wall_position > 64):
                item_errors.append("wall_position must be between 1 and 64.")
        except ValueError as exc:
            item_errors.append(str(exc))

        if wall_position is not None:
            if wall_position in seen_wall_positions:
                item_warnings.append(
                    f"wall_position {wall_position} duplicates entry #{seen_wall_positions[wall_position]}; next free slot will be assigned."
                )
            else:
                seen_wall_positions[wall_position] = idx

        if username or password:
            any_credentials_present = True
            if not vault_status["configured"]:
                item_errors.append(
                    "Credentials supplied, but device credential encryption key is not configured on this server."
                )

        # 7. Site / Area / Zone Hierarchy Resolution
        site_obj: Site | None = None
        site_id_in = str(merged.get("site_id") or "").strip()
        site_code_in = _normalize_code(str(merged.get("site_code") or ""))
        site_name_in = str(merged.get("site_name") or "").strip()
        site_type_raw = str(merged.get("site_type") or SiteType.OTHER.value).strip().upper()
        try:
            site_type = SiteType(site_type_raw).value
        except ValueError:
            item_errors.append(f"Invalid site_type '{site_type_raw}'.")
            site_type = SiteType.OTHER.value

        if site_id_in:
            site_obj = sites_by_id.get(site_id_in)
            if site_obj is None:
                item_errors.append(f"Referenced site_id '{site_id_in}' does not exist.")
        elif site_code_in:
            site_obj = sites_by_code.get(site_code_in) or sites_by_name.get(site_code_in.lower())
        elif site_name_in:
            site_obj = sites_by_name.get(site_name_in.lower())
        elif fallback_site is not None:
            site_obj = fallback_site

        site_exists = site_obj is not None
        if site_obj is not None:
            if site_obj.status != RecordStatus.ACTIVE.value:
                item_errors.append(f"Target site '{site_obj.name}' is archived.")
            resolved_site_id: str | None = site_obj.id
            resolved_site_code = site_obj.code or _normalize_code(site_obj.name) or "SITE"
            resolved_site_name = site_obj.name
        else:
            if site_code_in or site_name_in:
                resolved_site_code = site_code_in or _normalize_code(site_name_in) or "SITE-1"
                resolved_site_name = site_name_in or resolved_site_code
                resolved_site_id = None
                if not auto_create_hierarchy:
                    item_errors.append(
                        f"Site '{resolved_site_code}' does not exist (enable 'Auto-create missing sites/areas/zones' or select an existing target site)."
                    )
                else:
                    hierarchy_sites_new.setdefault(
                        resolved_site_code,
                        {"code": resolved_site_code, "name": resolved_site_name, "site_type": site_type},
                    )
            else:
                resolved_site_id = None
                resolved_site_code = ""
                resolved_site_name = ""
                item_errors.append(
                    "Missing target site: specify 'site_code' in the script or select a default Target Site above."
                )

        # Area resolution
        area_obj: SiteArea | None = None
        area_id_in = str(merged.get("area_id") or "").strip()
        area_code_in = _normalize_code(str(merged.get("area_code") or ""))
        area_name_in = str(merged.get("area_name") or "").strip()
        area_type_raw = str(merged.get("area_type") or AreaType.BUILDING.value).strip().upper()
        try:
            area_type = AreaType(area_type_raw).value
        except ValueError:
            item_errors.append(f"Invalid area_type '{area_type_raw}'.")
            area_type = AreaType.BUILDING.value

        if area_id_in:
            area_obj = areas_by_id.get(area_id_in)
            if area_obj is None:
                item_errors.append(f"Referenced area_id '{area_id_in}' does not exist.")
            elif resolved_site_id and area_obj.site_id != resolved_site_id:
                item_errors.append(f"Area '{area_obj.name}' belongs to a different site.")
        elif resolved_site_id and (area_name_in or area_code_in):
            lookup_label = (area_name_in or area_code_in).strip().lower()
            area_obj = areas_by_site_name.get((resolved_site_id, lookup_label))
            if area_obj is None and area_code_in:
                area_obj = areas_by_site_name.get((resolved_site_id, area_code_in.lower()))

        area_exists = area_obj is not None
        resolved_area_id = area_obj.id if area_obj else None
        resolved_area_name = area_obj.name if area_obj else (area_name_in or area_code_in or None)
        resolved_area_code = (
            _normalize_code(area_obj.name)
            if area_obj
            else (area_code_in or (_normalize_code(area_name_in) if area_name_in else None))
        )
        if resolved_area_code and not area_exists:
            if not auto_create_hierarchy:
                item_errors.append(f"Area '{resolved_area_code}' does not exist in site '{resolved_site_code}'.")
            elif resolved_site_code:
                hierarchy_areas_new.setdefault(
                    (resolved_site_code, resolved_area_code),
                    {
                        "site_code": resolved_site_code,
                        "code": resolved_area_code,
                        "name": resolved_area_name or resolved_area_code,
                        "area_type": area_type,
                    },
                )

        # Zone resolution
        zone_obj: SiteZone | None = None
        zone_id_in = str(merged.get("zone_id") or "").strip()
        zone_code_in = _normalize_code(str(merged.get("zone_code") or ""))
        zone_name_in = str(merged.get("zone_name") or "").strip()
        zone_type_raw = str(merged.get("zone_type") or ZoneType.OTHER.value).strip().upper()
        try:
            zone_type = ZoneType(zone_type_raw).value
        except ValueError:
            item_errors.append(f"Invalid zone_type '{zone_type_raw}'.")
            zone_type = ZoneType.OTHER.value

        if zone_id_in:
            zone_obj = zones_by_id.get(zone_id_in)
            if zone_obj is None:
                item_errors.append(f"Referenced zone_id '{zone_id_in}' does not exist.")
            elif resolved_site_id and zone_obj.site_id != resolved_site_id:
                item_errors.append(f"Zone '{zone_obj.name}' belongs to a different site.")
        elif zone_code_in and resolved_site_id:
            zone_obj = zones_by_site_code.get((resolved_site_id, zone_code_in))

        zone_exists = zone_obj is not None
        resolved_zone_id = zone_obj.id if zone_obj else None
        resolved_zone_code = zone_obj.code if zone_obj else (zone_code_in or (_normalize_code(zone_name_in) if zone_name_in else None))
        resolved_zone_name = zone_obj.name if zone_obj else (zone_name_in or resolved_zone_code)
        if resolved_zone_code and not zone_exists:
            if not auto_create_hierarchy:
                item_errors.append(f"Zone '{resolved_zone_code}' does not exist in site '{resolved_site_code}'.")
            elif resolved_site_code:
                hierarchy_zones_new.setdefault(
                    (resolved_site_code, resolved_zone_code),
                    {
                        "site_code": resolved_site_code,
                        "area_code": resolved_area_code,
                        "code": resolved_zone_code,
                        "name": resolved_zone_name or resolved_zone_code,
                        "zone_type": zone_type,
                    },
                )

        # 8. In-script Duplicate Detection
        if resolved_site_code and code:
            code_key = (resolved_site_code, code.upper())
            if code_key in seen_script_codes:
                item_errors.append(
                    f"Duplicate camera code '{code}' in site '{resolved_site_code}' (already defined at entry #{seen_script_codes[code_key]})."
                )
            else:
                seen_script_codes[code_key] = idx

        if validated_host:
            ep_key = (validated_host.lower(), rtsp_port, (rtsp_path or "").strip())
            if ep_key in seen_script_endpoints:
                item_errors.append(
                    f"Duplicate camera endpoint {validated_host}:{rtsp_port}{rtsp_path or ''} (already defined at entry #{seen_script_endpoints[ep_key]})."
                )
            else:
                seen_script_endpoints[ep_key] = idx

        # 9. Existing Database Duplicate & Conflict Classification
        existing_cam: CameraInventory | None = None
        if resolved_site_id and code:
            existing_cam = cams_by_site_code.get((resolved_site_id, code.upper()))

        if validated_host and existing_cam is None:
            ep_key = (validated_host.lower(), rtsp_port, (rtsp_path or "").strip())
            existing_conn = conns_by_endpoint.get(ep_key)
            if existing_conn is not None:
                other_cam = db.get(CameraInventory, existing_conn.camera_inventory_id)
                other_label = other_cam.code if other_cam else existing_conn.camera_inventory_id
                item_warnings.append(
                    f"Endpoint {validated_host}:{rtsp_port}{rtsp_path or ''} is already configured on existing camera '{other_label}'."
                )

        planned_action = "CREATE"
        if item_errors:
            planned_action = "ERROR"
        elif existing_cam is not None:
            if duplicate_strategy == "skip":
                planned_action = "SKIP"
                item_warnings.append(
                    f"Camera '{code}' already exists in site '{resolved_site_name}'; will be skipped."
                )
            elif duplicate_strategy == "update":
                planned_action = "UPDATE"
                item_warnings.append(
                    f"Camera '{code}' already exists in site '{resolved_site_name}'; settings will be updated."
                )
            else:
                planned_action = "ERROR"
                item_errors.append(
                    f"Duplicate camera '{code}' already exists in site '{resolved_site_name}'."
                )

        prepared.append(
            _PreparedCamera(
                index=idx,
                code=code,
                name=name,
                description=str(merged.get("description")).strip() if merged.get("description") else None,
                site_id=resolved_site_id,
                site_code=resolved_site_code,
                site_name=resolved_site_name,
                site_type=site_type,
                site_exists=site_exists,
                area_id=resolved_area_id,
                area_code=resolved_area_code,
                area_name=resolved_area_name,
                area_type=area_type,
                area_exists=area_exists,
                zone_id=resolved_zone_id,
                zone_code=resolved_zone_code,
                zone_name=resolved_zone_name,
                zone_type=zone_type,
                zone_exists=zone_exists,
                camera_type=camera_type,
                purpose=purpose,
                purpose_custom=str(merged.get("purpose_custom")).strip() if merged.get("purpose_custom") else None,
                view_direction=str(merged.get("view_direction")).strip() if merged.get("view_direction") else None,
                mounting_notes=str(merged.get("mounting_notes")).strip() if merged.get("mounting_notes") else None,
                manufacturer=str(merged.get("manufacturer")).strip() if merged.get("manufacturer") else None,
                device_model=str(merged.get("device_model")).strip() if merged.get("device_model") else None,
                firmware_version=str(merged.get("firmware_version")).strip() if merged.get("firmware_version") else None,
                recorder_channel_ref=str(merged.get("recorder_channel_ref")).strip() if merged.get("recorder_channel_ref") else None,
                protocol_mode=protocol_mode,
                host=validated_host,
                rtsp_scheme=rtsp_scheme,
                rtsp_port=rtsp_port,
                rtsp_path=rtsp_path,
                substream_path=substream_path,
                rtsp_transport=rtsp_transport,
                onvif_port=onvif_port,
                onvif_use_tls=onvif_use_tls,
                onvif_endpoint_path=onvif_endpoint_path,
                tls_verify=tls_verify,
                trusted_cert_sha256=str(merged.get("trusted_cert_sha256")).strip() if merged.get("trusted_cert_sha256") else None,
                selected_monitoring_profile=mon_profile,
                enabled=enabled,
                sync_runtime_camera=sync_runtime_camera,
                is_test_source=is_test_source,
                username=username,
                password=password,
                wall_position=wall_position,
                existing_camera_id=existing_cam.id if existing_cam else None,
                planned_action=planned_action,
                errors=item_errors,
                warnings=item_warnings,
            )
        )

    if any_credentials_present and not vault_status["configured"]:
        global_errors.append(
            vault_status["setup_hint"]
            or "Device credential encryption key is not configured on this server."
        )

    wall_plan = _assign_relative_positions(prepared)
    recommended_preset, recommended_cols = _recommended_wall_grid(len(wall_plan))

    meta_out = {
        "hierarchy_to_create": {
            "sites": list(hierarchy_sites_new.values()),
            "areas": list(hierarchy_areas_new.values()),
            "zones": list(hierarchy_zones_new.values()),
        },
        "wall_placement_plan": {
            "recommended_preset": recommended_preset,
            "recommended_columns": recommended_cols,
            "slots": wall_plan,
        },
        "credential_vault_configured": vault_status["configured"],
    }
    return fmt, prepared, global_errors, global_warnings, meta_out


def validate_bulk_camera_import(
    db: Session,
    content: str,
    *,
    format_hint: str = "auto",
    default_site_id: str | None = None,
    duplicate_strategy: str = "skip",
    auto_create_hierarchy: bool = True,
) -> dict[str, Any]:
    """Perform strict read-only validation of a bulk camera configuration script."""
    fmt, items, global_errors, global_warnings, meta_out = _prepare_and_validate(
        db,
        content,
        format_hint=format_hint,
        default_site_id=default_site_id,
        duplicate_strategy=duplicate_strategy,
        auto_create_hierarchy=auto_create_hierarchy,
    )

    to_create = sum(1 for it in items if it.planned_action == "CREATE")
    to_update = sum(1 for it in items if it.planned_action == "UPDATE")
    to_skip = sum(1 for it in items if it.planned_action == "SKIP")
    invalid = sum(1 for it in items if it.planned_action == "ERROR")
    valid_all = len(global_errors) == 0 and invalid == 0 and (to_create + to_update + to_skip) > 0
    can_import_valid = len(global_errors) == 0 and (to_create + to_update) > 0

    return {
        "valid": valid_all,
        "can_import_valid_only": can_import_valid,
        "format_detected": fmt,
        "duplicate_strategy": duplicate_strategy,
        "auto_create_hierarchy": auto_create_hierarchy,
        "summary": {
            "total": len(items),
            "to_create": to_create,
            "to_update": to_update,
            "to_skip": to_skip,
            "invalid": invalid,
        },
        "global_errors": global_errors,
        "warnings": global_warnings,
        "hierarchy_to_create": meta_out.get(
            "hierarchy_to_create", {"sites": [], "areas": [], "zones": []}
        ),
        "wall_placement_plan": meta_out.get(
            "wall_placement_plan",
            {"recommended_preset": "4", "recommended_columns": 2, "slots": []},
        ),
        "credential_vault_configured": meta_out.get("credential_vault_configured", False),
        "items": [it.to_public_dict() for it in items],
    }


def apply_bulk_camera_import(
    db: Session,
    user: User,
    content: str,
    *,
    format_hint: str = "auto",
    default_site_id: str | None = None,
    duplicate_strategy: str = "skip",
    auto_create_hierarchy: bool = True,
    skip_invalid: bool = False,
) -> dict[str, Any]:
    """Validate and apply a bulk camera configuration script with per-camera savepoints."""
    fmt, items, global_errors, global_warnings, meta_out = _prepare_and_validate(
        db,
        content,
        format_hint=format_hint,
        default_site_id=default_site_id,
        duplicate_strategy=duplicate_strategy,
        auto_create_hierarchy=auto_create_hierarchy,
    )

    invalid_items = [it for it in items if it.planned_action == "ERROR"]
    if global_errors:
        return {
            "applied": False,
            "format_detected": fmt,
            "summary": {
                "total": len(items),
                "created": 0,
                "updated": 0,
                "skipped": 0,
                "failed": len(invalid_items),
            },
            "global_errors": global_errors,
            "warnings": global_warnings,
            "hierarchy_created": {"sites": [], "areas": [], "zones": []},
            "wall_placement_plan": meta_out.get("wall_placement_plan", {}),
            "results": [
                {
                    **it.to_public_dict(),
                    "outcome": "FAILED" if it.planned_action == "ERROR" else "NOT_APPLIED",
                    "camera_inventory_id": it.existing_camera_id,
                    "runtime_camera_id": None,
                    "reason": "; ".join(it.errors) if it.errors else "Aborted due to script-level validation errors.",
                }
                for it in items
            ],
            "failed_indices": [it.index for it in invalid_items],
        }

    if invalid_items and not skip_invalid:
        return {
            "applied": False,
            "format_detected": fmt,
            "summary": {
                "total": len(items),
                "created": 0,
                "updated": 0,
                "skipped": 0,
                "failed": len(invalid_items),
            },
            "global_errors": [
                f"{len(invalid_items)} camera entry/entries failed validation. Fix the errors below or enable 'Import valid entries only' to proceed."
            ],
            "warnings": global_warnings,
            "hierarchy_created": {"sites": [], "areas": [], "zones": []},
            "wall_placement_plan": meta_out.get("wall_placement_plan", {}),
            "results": [
                {
                    **it.to_public_dict(),
                    "outcome": "FAILED" if it.planned_action == "ERROR" else "NOT_APPLIED",
                    "camera_inventory_id": it.existing_camera_id,
                    "runtime_camera_id": None,
                    "reason": "; ".join(it.errors) if it.errors else "Waiting for validation errors to be resolved.",
                }
                for it in items
            ],
            "failed_indices": [it.index for it in invalid_items],
        }

    # Resolve / provision hierarchy caches
    site_cache: dict[str, Site] = {
        (s.code or "").upper(): s for s in db.scalars(select(Site)).all() if s.code
    }
    area_cache: dict[tuple[str, str], SiteArea] = {
        (a.site_id, a.name.strip().lower()): a for a in db.scalars(select(SiteArea)).all()
    }
    zone_cache: dict[tuple[str, str], SiteZone] = {
        (z.site_id, z.code.strip().upper()): z
        for z in db.scalars(select(SiteZone)).all()
        if z.code and z.code.strip()
    }

    created_sites: list[dict[str, str]] = []
    created_areas: list[dict[str, str]] = []
    created_zones: list[dict[str, str]] = []
    results: list[dict[str, Any]] = []
    placed_slots: list[dict[str, Any]] = []

    created_count = 0
    updated_count = 0
    skipped_count = 0
    failed_count = 0
    failed_indices: list[int] = []

    now = utcnow()

    for it in items:
        if it.planned_action == "ERROR":
            failed_count += 1
            failed_indices.append(it.index)
            results.append(
                {
                    **it.to_public_dict(),
                    "outcome": "FAILED",
                    "camera_inventory_id": None,
                    "runtime_camera_id": None,
                    "reason": "; ".join(it.errors),
                }
            )
            continue

        if it.planned_action == "SKIP":
            skipped_count += 1
            results.append(
                {
                    **it.to_public_dict(),
                    "outcome": "SKIPPED",
                    "camera_inventory_id": it.existing_camera_id,
                    "runtime_camera_id": None,
                    "reason": f"Camera '{it.code}' already exists in site '{it.site_name}'.",
                }
            )
            continue

        try:
            pending_new_site: tuple[str, Site, dict[str, str]] | None = None
            pending_new_area: tuple[tuple[str, str], SiteArea, dict[str, str]] | None = None
            pending_new_zone: tuple[tuple[str, str], SiteZone, dict[str, str]] | None = None
            with db.begin_nested():
                # 1. Resolve or auto-create Site
                site_obj = db.get(Site, it.site_id) if it.site_id else site_cache.get(it.site_code.upper())
                if site_obj is None:
                    if not auto_create_hierarchy:
                        raise ValueError(f"Site '{it.site_code}' does not exist.")
                    site_obj = Site(
                        code=it.site_code,
                        name=it.site_name or it.site_code,
                        facility_type=it.site_type,
                        timezone="UTC",
                        status=RecordStatus.ACTIVE.value,
                        created_by_id=user.id,
                    )
                    db.add(site_obj)
                    db.flush()
                    pending_new_site = (
                        (site_obj.code or "").upper(),
                        site_obj,
                        {"id": site_obj.id, "code": site_obj.code or it.site_code, "name": site_obj.name},
                    )

                # 2. Resolve or auto-create Area
                area_obj: SiteArea | None = None
                if it.area_id:
                    area_obj = db.get(SiteArea, it.area_id)
                elif it.area_name or it.area_code:
                    area_label = (it.area_name or it.area_code or "").strip()
                    area_key = (site_obj.id, area_label.lower())
                    area_obj = area_cache.get(area_key)
                    if area_obj is None:
                        if not auto_create_hierarchy:
                            raise ValueError(f"Area '{area_label}' does not exist.")
                        area_obj = SiteArea(
                            site_id=site_obj.id,
                            name=area_label,
                            area_type=it.area_type,
                            status=RecordStatus.ACTIVE.value,
                            created_by_id=user.id,
                        )
                        db.add(area_obj)
                        db.flush()
                        pending_new_area = (
                            area_key,
                            area_obj,
                            {
                                "id": area_obj.id,
                                "site_code": site_obj.code or it.site_code,
                                "code": it.area_code or _normalize_code(area_obj.name),
                                "name": area_obj.name,
                            },
                        )

                # 3. Resolve or auto-create Zone
                zone_obj: SiteZone | None = None
                if it.zone_id:
                    zone_obj = db.get(SiteZone, it.zone_id)
                elif it.zone_code:
                    zone_obj = zone_cache.get((site_obj.id, it.zone_code.upper()))
                    if zone_obj is None:
                        if not auto_create_hierarchy:
                            raise ValueError(f"Zone '{it.zone_code}' does not exist.")
                        zone_obj = SiteZone(
                            site_id=site_obj.id,
                            area_id=area_obj.id if area_obj else None,
                            code=it.zone_code,
                            name=it.zone_name or it.zone_code,
                            zone_type=it.zone_type,
                            status=RecordStatus.ACTIVE.value,
                            created_by_id=user.id,
                        )
                        db.add(zone_obj)
                        db.flush()
                        pending_new_zone = (
                            (site_obj.id, (zone_obj.code or "").strip().upper()),
                            zone_obj,
                            {
                                "id": zone_obj.id,
                                "site_code": site_obj.code or it.site_code,
                                "code": zone_obj.code,
                                "name": zone_obj.name,
                            },
                        )

                # 4. Create or update F01 CameraInventory
                certainty = (
                    CapabilityCertainty.DECLARED_BY_OPERATOR.value
                    if it.camera_type != CameraType.UNKNOWN.value
                    else CapabilityCertainty.UNKNOWN.value
                )
                cam = (
                    db.get(CameraInventory, it.existing_camera_id)
                    if it.existing_camera_id
                    else db.scalar(
                        select(CameraInventory).where(
                            CameraInventory.site_id == site_obj.id,
                            func.upper(CameraInventory.code) == it.code.upper(),
                        )
                    )
                )

                is_update = cam is not None
                if cam is None:
                    cam = CameraInventory(
                        site_id=site_obj.id,
                        area_id=area_obj.id if area_obj else None,
                        zone_id=zone_obj.id if zone_obj else None,
                        code=it.code,
                        name=it.name,
                        description=it.description,
                        purpose=it.purpose,
                        purpose_custom=it.purpose_custom,
                        camera_type=it.camera_type,
                        capability_certainty=certainty,
                        connection_state=ConnectionState.UNVERIFIED.value,
                        view_direction=it.view_direction,
                        mounting_notes=it.mounting_notes,
                        manufacturer=it.manufacturer,
                        device_model=it.device_model,
                        firmware_version=it.firmware_version,
                        recorder_channel_ref=it.recorder_channel_ref,
                        status=RecordStatus.ACTIVE.value,
                        created_by_id=user.id,
                    )
                    db.add(cam)
                    db.flush()
                else:
                    cam.area_id = area_obj.id if area_obj else cam.area_id
                    cam.zone_id = zone_obj.id if zone_obj else cam.zone_id
                    cam.name = it.name
                    if it.description is not None:
                        cam.description = it.description
                    cam.purpose = it.purpose
                    cam.camera_type = it.camera_type
                    cam.capability_certainty = certainty
                    if it.view_direction is not None:
                        cam.view_direction = it.view_direction
                    if it.mounting_notes is not None:
                        cam.mounting_notes = it.mounting_notes
                    if it.manufacturer is not None:
                        cam.manufacturer = it.manufacturer
                    if it.device_model is not None:
                        cam.device_model = it.device_model
                    if it.firmware_version is not None:
                        cam.firmware_version = it.firmware_version
                    cam.updated_at = now
                    db.flush()

                # 5. Configure F03 CameraConnection + encrypted DeviceCredential + runtime Camera sync
                conn_payload: dict[str, Any] = {
                    "protocol_mode": it.protocol_mode,
                    "host": it.host,
                    "rtsp_port": it.rtsp_port,
                    "rtsp_scheme": it.rtsp_scheme,
                    "rtsp_path": it.rtsp_path,
                    "substream_path": it.substream_path,
                    "rtsp_transport": it.rtsp_transport,
                    "onvif_port": it.onvif_port,
                    "onvif_use_tls": it.onvif_use_tls,
                    "onvif_endpoint_path": it.onvif_endpoint_path,
                    "tls_verify": it.tls_verify,
                    "trusted_cert_sha256": it.trusted_cert_sha256,
                    "selected_monitoring_profile": it.selected_monitoring_profile,
                    "is_test_source": it.is_test_source,
                    "enabled": it.enabled,
                    "sync_runtime_camera": it.sync_runtime_camera,
                }
                if it.username is not None or it.password is not None:
                    conn_payload["username"] = it.username
                    conn_payload["password"] = it.password

                conn = upsert_camera_connection(
                    db,
                    camera_inventory_id=cam.id,
                    payload=conn_payload,
                    user=user,
                    commit=False,
                )

            # Savepoint succeeded — update caches, counts, and placement plan cleanly
            if pending_new_site is not None:
                site_cache[pending_new_site[0]] = pending_new_site[1]
                created_sites.append(pending_new_site[2])
            if pending_new_area is not None:
                area_cache[pending_new_area[0]] = pending_new_area[1]
                created_areas.append(pending_new_area[2])
            if pending_new_zone is not None:
                zone_cache[pending_new_zone[0]] = pending_new_zone[1]
                created_zones.append(pending_new_zone[2])

            outcome = "UPDATED" if is_update else "CREATED"
            if is_update:
                updated_count += 1
            else:
                created_count += 1

            placed_slots.append(
                {
                    "slot": it.assigned_slot or (len(placed_slots) + 1),
                    "camera_inventory_id": cam.id,
                    "runtime_camera_id": conn.runtime_camera_id,
                    "code": cam.code,
                    "name": cam.name,
                    "site_code": site_obj.code,
                    "site_name": site_obj.name,
                    "area_code": it.area_code or (_normalize_code(area_obj.name) if area_obj else None),
                    "zone_code": zone_obj.code if zone_obj else None,
                    "purpose": cam.purpose,
                    "camera_type": cam.camera_type,
                }
            )
            results.append(
                {
                    **it.to_public_dict(),
                    "site_id": site_obj.id,
                    "site_code": site_obj.code,
                    "site_name": site_obj.name,
                    "outcome": outcome,
                    "camera_inventory_id": cam.id,
                    "runtime_camera_id": conn.runtime_camera_id,
                    "reason": (
                        "Updated existing camera and connectivity profile."
                        if is_update
                        else "Registered camera, connectivity profile, and relative position."
                    ),
                }
            )
        except Exception as exc:
            failed_count += 1
            failed_indices.append(it.index)
            results.append(
                {
                    **it.to_public_dict(),
                    "outcome": "FAILED",
                    "camera_inventory_id": None,
                    "runtime_camera_id": None,
                    "reason": redact_secrets(str(exc), (it.username, it.password)),
                }
            )

    placed_slots.sort(key=lambda s: int(s["slot"]))
    rec_preset, rec_cols = _recommended_wall_grid(len(placed_slots))

    record_audit(
        db,
        user=user,
        action="connectivity.bulk_import.applied",
        entity_type="camera_inventory",
        entity_id="bulk_import",
        details={
            "format": fmt,
            "duplicate_strategy": duplicate_strategy,
            "auto_create_hierarchy": auto_create_hierarchy,
            "total": len(items),
            "created": created_count,
            "updated": updated_count,
            "skipped": skipped_count,
            "failed": failed_count,
            "sites_created": len(created_sites),
            "areas_created": len(created_areas),
            "zones_created": len(created_zones),
        },
    )
    db.commit()

    return {
        "applied": (created_count + updated_count) > 0,
        "format_detected": fmt,
        "summary": {
            "total": len(items),
            "created": created_count,
            "updated": updated_count,
            "skipped": skipped_count,
            "failed": failed_count,
        },
        "global_errors": [],
        "warnings": global_warnings,
        "hierarchy_created": {
            "sites": created_sites,
            "areas": created_areas,
            "zones": created_zones,
        },
        "wall_placement_plan": {
            "recommended_preset": rec_preset,
            "recommended_columns": rec_cols,
            "slots": placed_slots,
        },
        "results": results,
        "failed_indices": failed_indices,
    }


YAML_EXAMPLE_TEMPLATE = """# VIMAS Bulk Camera Configuration Script (YAML)
version: 1

defaults:
  site_code: HQ-MAIN
  site_name: Main Facility
  site_type: OFFICE
  protocol_mode: MANUAL_RTSP
  rtsp_port: 554
  rtsp_transport: tcp
  rtsp_path: /Streaming/Channels/101
  substream_path: /Streaming/Channels/102
  onvif_port: 80
  sync_runtime_camera: true
  enabled: true

cameras:
  - code: CAM-ENT-01
    name: Main Entrance North
    ip: 192.168.10.21
    camera_type: FIXED
    purpose: ENTRANCE
    area_code: BLDG-A
    area_name: Building A
    area_type: BUILDING
    zone_code: Z-ENTRANCE
    zone_name: Main Reception Entrance
    zone_type: ENTRANCE
    view_direction: North facing reception doors
    mounting_notes: Canopy mount, 3.2m height
    wall_position: 1
    username: vimas_cam
    password: ReplaceWithDevicePassword!

  - code: CAM-PRK-02
    name: East Parking PTZ
    ip: 192.168.10.22
    camera_type: PTZ
    purpose: PARKING
    protocol_mode: ONVIF
    area_code: PARK-EAST
    area_name: East Parking Lot
    area_type: PARKING
    zone_code: Z-PARK-BAYS
    zone_name: Visitor Parking Bays
    zone_type: PARKING
    rtsp_path: /h264Preview_01_main
    substream_path: /h264Preview_01_sub
    manufacturer: Hikvision
    device_model: DS-2DE4425IW
    wall_position: 2
    username: vimas_cam
    password: ReplaceWithDevicePassword!

  - code: CAM-WH-03
    name: Warehouse Aisle 3
    ip: 192.168.10.23
    camera_type: FIXED
    purpose: WAREHOUSE
    area_code: WH-MAIN
    area_name: Central Warehouse
    area_type: WAREHOUSE_SECTION
    zone_code: Z-AISLE-3
    zone_name: Restricted Storage Aisle 3
    zone_type: RESTRICTED_STORAGE
    view_direction: East down central rack aisle
    wall_position: 3
"""

JSON_EXAMPLE_TEMPLATE = """{
  "version": 1,
  "defaults": {
    "site_code": "HQ-MAIN",
    "site_name": "Main Facility",
    "site_type": "WAREHOUSE",
    "protocol_mode": "MANUAL_RTSP",
    "rtsp_port": 554,
    "rtsp_transport": "tcp",
    "rtsp_path": "/stream1",
    "substream_path": "/stream2",
    "sync_runtime_camera": true,
    "enabled": true
  },
  "cameras": [
    {
      "code": "CAM-GATE-01",
      "name": "North Gate Entry",
      "ip": "192.168.20.11",
      "camera_type": "FIXED",
      "purpose": "ENTRANCE",
      "area_code": "PERIMETER-N",
      "area_name": "North Perimeter",
      "zone_code": "Z-GATE-N",
      "zone_name": "Main Gate",
      "wall_position": 1,
      "username": "vimas_cam",
      "password": "ReplaceWithDevicePassword!"
    },
    {
      "code": "CAM-DOCK-02",
      "name": "Loading Dock Bay 1",
      "ip": "192.168.20.12",
      "camera_type": "PTZ",
      "purpose": "WAREHOUSE",
      "protocol_mode": "ONVIF",
      "area_code": "DOCK-W",
      "area_name": "West Loading Dock",
      "zone_code": "Z-BAY-1",
      "zone_name": "Bay 1 Apron",
      "wall_position": 2
    }
  ]
}
"""

CSV_EXAMPLE_TEMPLATE = """code,name,ip,camera_type,purpose,site_code,area_code,zone_code,protocol_mode,rtsp_port,rtsp_path,substream_path,username,password,view_direction,wall_position,enabled
CAM-ENT-01,Main Entrance,192.168.30.11,FIXED,ENTRANCE,HQ-MAIN,BLDG-A,Z-ENTRANCE,MANUAL_RTSP,554,/stream1,/stream2,vimas_cam,ReplaceWithDevicePassword!,Facing front doors,1,true
CAM-PRK-02,Parking Gate PTZ,192.168.30.12,PTZ,PARKING,HQ-MAIN,PARK-A,Z-GATE,ONVIF,554,/h264/ch1/main,/h264/ch1/sub,vimas_cam,ReplaceWithDevicePassword!,South barrier,2,true
CAM-COR-03,Ground Corridor,192.168.30.13,FIXED,CORRIDOR,HQ-MAIN,BLDG-A,Z-CORRIDOR,MANUAL_RTSP,554,/stream1,/stream2,,,East hallway,3,true
"""


def get_bulk_import_spec() -> dict[str, Any]:
    """Return authoritative schema spec, enums, and copyable templates for UI & docs."""
    return {
        "supported_formats": ["yaml", "json", "csv"],
        "max_cameras": MAX_BULK_IMPORT_CAMERAS,
        "max_script_bytes": MAX_SCRIPT_BYTES,
        "required_fields": [
            {"field": "name", "aliases": ["camera_name", "title"], "description": "Human-readable camera label (1–150 chars)."},
            {"field": "ip", "aliases": ["host", "ip_address", "stream_url", "rtsp_url"], "description": "Camera IPv4/IPv6 address, LAN hostname, or full rtsp:// URL."},
            {"field": "site_code", "aliases": ["site", "site_id"], "description": "Target site code/ID (can also be set in defaults or selected in the UI)."},
        ],
        "optional_fields": [
            {"field": "code", "default": "auto-generated", "description": "Unique camera code per site (letters, digits, '-', '_', '.')."},
            {"field": "camera_type", "default": "FIXED", "allowed": [t.value for t in CameraType]},
            {"field": "purpose", "default": "GENERAL", "allowed": [p.value for p in CameraPurpose]},
            {"field": "protocol_mode", "default": "MANUAL_RTSP", "allowed": [m.value for m in ProtocolMode]},
            {"field": "rtsp_port", "default": 554, "description": "RTSP TCP/UDP port (1–65535)."},
            {"field": "rtsp_path", "default": None, "description": "Main stream path, e.g. /Streaming/Channels/101."},
            {"field": "substream_path", "default": None, "description": "Sub-stream path used by Camera Wall preview, e.g. /Streaming/Channels/102."},
            {"field": "rtsp_transport", "default": "tcp", "allowed": [t.value for t in RtspTransport]},
            {"field": "onvif_port", "default": 80, "description": "ONVIF SOAP port (1–65535)."},
            {"field": "username", "default": None, "description": "Device username (encrypted in AES-256-GCM vault)."},
            {"field": "password", "default": None, "description": "Device password (encrypted at rest, never echoed back)."},
            {"field": "area_code", "default": None, "description": "Building/area code (auto-created if enabled)."},
            {"field": "zone_code", "default": None, "description": "Physical zone code (auto-created if enabled)."},
            {"field": "wall_position", "default": "auto-ordered", "description": "Relative Camera Wall slot (1–64); omitted entries auto-order by Site -> Area -> Zone -> Purpose."},
            {"field": "view_direction", "default": None, "description": "Camera facing direction notes."},
            {"field": "mounting_notes", "default": None, "description": "Mounting height/bracket notes."},
            {"field": "manufacturer", "default": None, "description": "Camera vendor / manufacturer."},
            {"field": "device_model", "default": None, "description": "Camera hardware model."},
            {"field": "enabled", "default": True, "description": "Whether the camera connection starts enabled."},
            {"field": "sync_runtime_camera", "default": True, "description": "Automatically sync a linked Live Monitoring runtime camera entry."},
        ],
        "duplicate_strategies": [
            {"id": "skip", "label": "Skip duplicates (Recommended)", "description": "Keep existing cameras untouched and import new cameras."},
            {"id": "update", "label": "Update existing cameras", "description": "Update inventory metadata and connectivity profiles for matching site+code cameras."},
            {"id": "fail_on_duplicate", "label": "Fail on duplicates", "description": "Flag existing cameras as blocking validation errors."},
        ],
        "examples": {
            "yaml": YAML_EXAMPLE_TEMPLATE,
            "json": JSON_EXAMPLE_TEMPLATE,
            "csv": CSV_EXAMPLE_TEMPLATE,
        },
        "credential_vault": vault_key_status(),
    }
