"""F03 secure credential vault, secret redaction, SSRF/endpoint validation, and TLS pinning."""

from __future__ import annotations

import base64
from dataclasses import dataclass
import hashlib
import http.client
import ipaddress
import json
import os
import re
import socket
import ssl
from typing import Iterable
from urllib.parse import quote, quote_plus, urlsplit, urlunsplit

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from app.core.config import settings, validate_strong_secret
from app.services.connectivity.state_machine import SanitizedErrorCode

DEFAULT_PLACEHOLDER_SECRET = "change-me-before-deployment"
VAULT_SCHEME_V1 = "aes256gcm-v1"
VAULT_SCHEME_V2 = "aes256gcm-hkdf-v2"
VAULT_SCHEME = VAULT_SCHEME_V2
VAULT_AAD_V1 = b"vimas:f03:device_credential:v1"
VAULT_AAD_V2 = b"vimas:f03:device_credential:v2"
VAULT_AAD = VAULT_AAD_V2
_VAULT_LEGACY_STATIC_SALT = b"vimas-f03-device-vault-salt-v1"

_HOSTNAME_RE = re.compile(
    r"^(?=.{1,253}$)(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)*[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?$"
)
_USERINFO_URI_RE = re.compile(r"((?:rtsp|rtsps|http|https)://)([^/@\s:]+):([^/@\s]*)@", re.IGNORECASE)
_QUERY_SECRET_RE = re.compile(
    r"([?&](?:password|passwd|pwd|pass|token|auth|secret|apikey|api_key)=)([^&\s]+)",
    re.IGNORECASE,
)
_KV_SECRET_RE = re.compile(
    r"(\b(?:password|passwd|pwd|secret|api_key|apikey)\s*[:=]\s*['\"]?)([^'\"\s,&;]+)",
    re.IGNORECASE,
)
_WSSE_PASSWORD_RE = re.compile(r"(<[^>]*Password[^>]*>)([^<]*)(</[^>]*Password>)", re.IGNORECASE)
_AUTH_HEADER_RE = re.compile(
    r"(Authorization\s*:\s*(?:Basic|Bearer|Digest)\s+)([^\r\n]+)",
    re.IGNORECASE,
)
_FINGERPRINT_RE = re.compile(r"^[0-9a-fA-F]{64}$")
LEGACY_CAMERA_VAULT_PREFIX = "v2gcm$"


class ConnectivitySecurityError(ValueError):
    """Structured security validation error with a sanitized error code."""

    def __init__(self, code: SanitizedErrorCode, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class CredentialVaultUnconfiguredError(ConnectivitySecurityError):
    """Raised when no non-default encryption secret has been configured outside source control."""

    def __init__(self, message: str | None = None) -> None:
        super().__init__(
            SanitizedErrorCode.CREDENTIAL_ENCRYPTION_UNCONFIGURED,
            message
            or (
                "Device credential encryption is not configured. Set DEVICE_CREDENTIAL_KEY "
                "(at least 24 random characters) in your host .env outside source control."
            ),
        )


@dataclass(frozen=True, slots=True)
class EncryptedCredentialBlob:
    scheme: str
    key_fingerprint: str
    nonce_b64: str
    ciphertext_b64: str
    has_username: bool
    has_password: bool
    salt_b64: str | None = None


@dataclass(frozen=True, slots=True)
class DeviceSecretPayload:
    username: str
    password: str


def _validate_vault_key_str(raw: str | None, *, env_var: str = "DEVICE_CREDENTIAL_KEY") -> bytes:
    """Validate a dedicated vault master key (never falls back to APP_SECRET; VIMAS-AUD-SEC-006)."""
    cleaned = (raw or "").strip()
    if not cleaned:
        raise CredentialVaultUnconfiguredError(
            f"Device credential encryption is not configured. Set a dedicated {env_var} "
            "(>= 32 high-entropy random characters, distinct from APP_SECRET) in .env (mode 0600)."
        )
    try:
        validated = validate_strong_secret(cleaned, name=env_var)
    except ValueError as exc:
        raise CredentialVaultUnconfiguredError(str(exc)) from exc
    app_sec = (settings.app_secret or "").strip()
    if env_var == "DEVICE_CREDENTIAL_KEY" and app_sec and validated == app_sec:
        raise CredentialVaultUnconfiguredError(
            "DEVICE_CREDENTIAL_KEY must be distinct from APP_SECRET (key separation required)."
        )
    return validated.encode("utf-8")


def _resolve_master_key_material() -> bytes:
    """Resolve dedicated DEVICE_CREDENTIAL_KEY material (APP_SECRET fallback removed per SEC-006)."""
    return _validate_vault_key_str(settings.device_credential_key, env_var="DEVICE_CREDENTIAL_KEY")


def _resolve_previous_key_material() -> bytes | None:
    """Resolve optional DEVICE_CREDENTIAL_KEY_PREVIOUS for zero-downtime key rotation."""
    raw = (settings.device_credential_key_previous or "").strip()
    if not raw:
        return None
    return raw.encode("utf-8")


def vault_key_status() -> dict:
    """Return non-secret status of credential encryption readiness."""
    try:
        material = _resolve_master_key_material()
        fp = hashlib.sha256(b"vimas-key-fp:" + material).hexdigest()[:16]
        has_prev = bool((settings.device_credential_key_previous or "").strip())
        return {
            "configured": True,
            "scheme": VAULT_SCHEME,
            "key_source": "DEVICE_CREDENTIAL_KEY",
            "key_fingerprint": fp,
            "previous_key_configured": has_prev,
            "setup_hint": None,
        }
    except CredentialVaultUnconfiguredError as exc:
        return {
            "configured": False,
            "scheme": VAULT_SCHEME,
            "key_source": None,
            "key_fingerprint": None,
            "previous_key_configured": False,
            "setup_hint": exc.message,
        }


def _derive_aes_key(
    material: bytes | None = None,
    *,
    salt: bytes | None = None,
    scheme: str = VAULT_SCHEME_V2,
) -> tuple[bytes, str]:
    mat = material if material is not None else _resolve_master_key_material()
    if scheme == VAULT_SCHEME_V1 or salt is None:
        eff_salt = _VAULT_LEGACY_STATIC_SALT
        info = b"vimas-f03-aes256gcm"
    else:
        eff_salt = salt
        info = b"vimas-f03-aes256gcm-v2"
    hkdf = HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=eff_salt,
        info=info,
    )
    key = hkdf.derive(mat)
    fingerprint = hashlib.sha256(b"vimas-key-fp:" + mat).hexdigest()[:16]
    return key, fingerprint


def encrypt_device_secret(username: str | None, password: str | None) -> EncryptedCredentialBlob:
    """Encrypt device username/password with AES-256-GCM + per-record random HKDF salt (v2)."""
    clean_user = (username or "").strip()
    clean_pass = password or ""
    if not clean_user and not clean_pass:
        raise ConnectivitySecurityError(
            SanitizedErrorCode.AUTHENTICATION_FAILED,
            "Provide at least a username or password when storing device credentials.",
        )
    salt = os.urandom(16)
    key, fingerprint = _derive_aes_key(salt=salt, scheme=VAULT_SCHEME_V2)
    nonce = os.urandom(12)
    payload = json.dumps({"u": clean_user, "p": clean_pass}, separators=(",", ":")).encode("utf-8")
    ciphertext = AESGCM(key).encrypt(nonce, payload, VAULT_AAD_V2)
    return EncryptedCredentialBlob(
        scheme=VAULT_SCHEME_V2,
        key_fingerprint=fingerprint,
        salt_b64=base64.urlsafe_b64encode(salt).decode("ascii"),
        nonce_b64=base64.urlsafe_b64encode(nonce).decode("ascii"),
        ciphertext_b64=base64.urlsafe_b64encode(ciphertext).decode("ascii"),
        has_username=bool(clean_user),
        has_password=bool(clean_pass),
    )


def decrypt_device_secret(
    nonce_b64: str,
    ciphertext_b64: str,
    *,
    salt_b64: str | None = None,
    scheme: str | None = None,
    extra_key_materials: Iterable[bytes] = (),
) -> DeviceSecretPayload:
    """Decrypt AES-256-GCM device credential payload (supports v2 random-salt, v1 legacy, and key rotation)."""
    eff_scheme = scheme or (VAULT_SCHEME_V2 if salt_b64 else VAULT_SCHEME_V1)
    try:
        nonce = base64.urlsafe_b64decode(nonce_b64.encode("ascii"))
        ciphertext = base64.urlsafe_b64decode(ciphertext_b64.encode("ascii"))
        salt = base64.urlsafe_b64decode(salt_b64.encode("ascii")) if salt_b64 else None
    except (ValueError, TypeError) as exc:
        raise ConnectivitySecurityError(
            SanitizedErrorCode.AUTHENTICATION_FAILED,
            "Stored device credential encoding is malformed.",
        ) from exc

    aad = VAULT_AAD_V2 if (eff_scheme == VAULT_SCHEME_V2 and salt is not None) else VAULT_AAD_V1
    candidate_materials: list[bytes] = [_resolve_master_key_material()]
    prev_material = _resolve_previous_key_material()
    if prev_material is not None:
        candidate_materials.append(prev_material)
    for extra in extra_key_materials:
        if extra and extra not in candidate_materials:
            candidate_materials.append(extra)

    last_err: Exception | None = None
    for mat in candidate_materials:
        try:
            key, _ = _derive_aes_key(mat, salt=salt, scheme=eff_scheme)
            plaintext = AESGCM(key).decrypt(nonce, ciphertext, aad)
            data = json.loads(plaintext.decode("utf-8"))
            return DeviceSecretPayload(username=str(data.get("u") or ""), password=str(data.get("p") or ""))
        except (InvalidTag, ValueError, KeyError, json.JSONDecodeError) as exc:
            last_err = exc
            continue

    raise ConnectivitySecurityError(
        SanitizedErrorCode.AUTHENTICATION_FAILED,
        "Stored device credential could not be decrypted with the active or previous encryption key.",
    ) from last_err


def decrypt_device_credential_row(
    cred_row,
    *,
    extra_key_materials: Iterable[bytes] = (),
) -> DeviceSecretPayload:
    """Decrypt a ``DeviceCredential`` ORM row transparently across v1/v2 and active/previous vault keys."""
    return decrypt_device_secret(
        cred_row.nonce_b64,
        cred_row.ciphertext_b64,
        salt_b64=getattr(cred_row, "salt_b64", None),
        scheme=getattr(cred_row, "scheme", None),
        extra_key_materials=extra_key_materials,
    )


def encrypt_legacy_camera_secret(password: str | None) -> str | None:
    """Encrypt a standalone legacy ``Camera.password_encrypted`` with AES-256-GCM + random HKDF salt.

    Uses ``DEVICE_CREDENTIAL_KEY`` exclusively (never ``APP_SECRET``; SEC-013).
    """
    if not password:
        return None
    blob = encrypt_device_secret("", password)
    return f"{LEGACY_CAMERA_VAULT_PREFIX}{blob.salt_b64}${blob.nonce_b64}${blob.ciphertext_b64}"


def decrypt_legacy_camera_secret(
    token: str | None,
    *,
    extra_key_materials: Iterable[bytes] = (),
) -> str | None:
    """Decrypt a ``v2gcm$`` AES-256-GCM legacy camera secret (supports active & previous vault keys)."""
    if not token:
        return None
    raw = str(token).strip()
    if not raw.startswith(LEGACY_CAMERA_VAULT_PREFIX):
        return None
    parts = raw[len(LEGACY_CAMERA_VAULT_PREFIX) :].split("$")
    if len(parts) != 3:
        return None
    salt_b64, nonce_b64, ciphertext_b64 = parts
    try:
        payload = decrypt_device_secret(
            nonce_b64,
            ciphertext_b64,
            salt_b64=salt_b64,
            scheme=VAULT_SCHEME_V2,
            extra_key_materials=extra_key_materials,
        )
        return payload.password or None
    except ConnectivitySecurityError:
        return None


def resolve_camera_credentials(db, camera) -> tuple[str | None, str | None]:
    """Resolve runtime credentials for a ``Camera`` row, preferring linked F03 ``DeviceCredential`` vault."""
    from sqlalchemy import select
    from app.database.models import CameraConnection, DeviceCredential

    conn = None
    if db is not None:
        if getattr(camera, "camera_inventory_id", None):
            conn = db.scalar(
                select(CameraConnection).where(
                    CameraConnection.camera_inventory_id == camera.camera_inventory_id
                )
            )
        if conn is None and getattr(camera, "id", None):
            conn = db.scalar(
                select(CameraConnection).where(CameraConnection.runtime_camera_id == camera.id)
            )
    if conn is not None and conn.credential_id:
        cred = db.get(DeviceCredential, conn.credential_id)
        if cred is not None:
            payload = decrypt_device_credential_row(cred)
            return (payload.username or None), (payload.password or None)

    return getattr(camera, "username", None), decrypt_legacy_camera_secret(
        getattr(camera, "password_encrypted", None)
    )


def rotate_device_credentials_in_db(
    db,
    *,
    allow_legacy_app_secret_source: bool = False,
) -> dict:
    """Re-encrypt all ``DeviceCredential`` and standalone ``Camera`` secrets under active ``DEVICE_CREDENTIAL_KEY``."""
    from sqlalchemy import select
    from app.database.models import Camera, DeviceCredential
    from app.services.connectivity.state_machine import utcnow

    active_material = _resolve_master_key_material()
    active_fp = hashlib.sha256(b"vimas-key-fp:" + active_material).hexdigest()[:16]
    extra: list[bytes] = []
    if allow_legacy_app_secret_source and (settings.app_secret or "").strip():
        extra.append(settings.app_secret.strip().encode("utf-8"))

    rows = list(db.scalars(select(DeviceCredential)).all())
    rotated = 0
    upgraded_v1 = 0
    already_current = 0
    now = utcnow()
    for row in rows:
        if row.scheme == VAULT_SCHEME_V2 and row.salt_b64 and row.key_fingerprint == active_fp:
            already_current += 1
            continue
        payload = decrypt_device_credential_row(row, extra_key_materials=extra)
        if row.scheme != VAULT_SCHEME_V2 or not row.salt_b64:
            upgraded_v1 += 1
        blob = encrypt_device_secret(payload.username, payload.password)
        row.scheme = blob.scheme
        row.key_fingerprint = blob.key_fingerprint
        row.salt_b64 = blob.salt_b64
        row.nonce_b64 = blob.nonce_b64
        row.ciphertext_b64 = blob.ciphertext_b64
        row.has_username = blob.has_username
        row.has_password = blob.has_password
        row.rotated_at = now
        row.updated_at = now
        rotated += 1

    cameras_rotated = 0
    for cam in db.scalars(select(Camera).where(Camera.password_encrypted.is_not(None))).all():
        plain_pw = decrypt_legacy_camera_secret(cam.password_encrypted, extra_key_materials=extra)
        if plain_pw:
            cam.password_encrypted = encrypt_legacy_camera_secret(plain_pw)
            cameras_rotated += 1

    db.commit()
    return {
        "total": len(rows),
        "rotated": rotated,
        "upgraded_from_v1": upgraded_v1,
        "already_current": already_current,
        "cameras_rotated": cameras_rotated,
        "active_key_fingerprint": active_fp,
        "scheme": VAULT_SCHEME_V2,
    }


def redact_secrets(text: str | None, extra_secrets: Iterable[str | None] = ()) -> str:
    """Scrub embedded URI credentials, query/KV secrets, auth headers, WSSE passwords, and known secrets."""
    if not text:
        return ""
    cleaned = str(text)
    cleaned = _USERINFO_URI_RE.sub(r"\1***:***@", cleaned)
    cleaned = _QUERY_SECRET_RE.sub(r"\1***", cleaned)
    cleaned = _KV_SECRET_RE.sub(r"\1***", cleaned)
    cleaned = _WSSE_PASSWORD_RE.sub(r"\1***\3", cleaned)
    cleaned = _AUTH_HEADER_RE.sub(r"\1***", cleaned)
    for secret in extra_secrets:
        if secret and len(secret) >= 3:
            cleaned = cleaned.replace(secret, "***")
            for encoded in (quote(secret, safe=""), quote_plus(secret)):
                if encoded and encoded != secret:
                    cleaned = cleaned.replace(encoded, "***")
    return cleaned


def mask_serial(serial: str | None) -> str | None:
    """Mask sensitive device serial identifiers while preserving trailing diagnostic characters."""
    if not serial:
        return None
    s = serial.strip()
    if len(s) <= 4:
        return "****"
    return f"{'*' * max(4, len(s) - 4)}{s[-4:]}"


_BLOCKED_NETWORKS = tuple(
    ipaddress.ip_network(n)
    for n in (
        "0.0.0.0/8",        # "this" network
        "100.64.0.0/10",    # CGNAT / some cloud metadata (e.g. Alibaba 100.100.100.200)
        "169.254.0.0/16",   # IPv4 link-local incl. cloud metadata 169.254.169.254
        "192.0.0.0/24",     # IETF protocol assignments
        "198.18.0.0/15",    # benchmarking
        "fc00::/7",         # IPv6 unique-local (ULA) incl. AWS IMDS fd00:ec2::254
        "fe80::/10",        # IPv6 link-local
        "64:ff9b::/96",     # NAT64 (embeds arbitrary IPv4)
    )
)


def _unwrap_ip(
    ip: ipaddress.IPv4Address | ipaddress.IPv6Address,
) -> ipaddress.IPv4Address | ipaddress.IPv6Address:
    """Return the embedded IPv4 for IPv4-mapped / 6to4 / Teredo IPv6 addresses so they cannot smuggle blocked targets."""
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            return ip.ipv4_mapped
        if ip.sixtofour is not None:
            return ip.sixtofour
        if ip.teredo is not None:
            return ip.teredo[1]
    return ip


def effective_allow_loopback(requested: bool | None = None) -> bool:
    """Loopback is permitted only when ALLOW_LOOPBACK_TEST_SOURCES is on AND never in production.

    A caller-supplied ``requested`` flag (e.g. a camera's ``is_test_source``) can only narrow, never widen, this.
    """
    base = settings.loopback_sources_allowed
    return base if requested is None else (base and bool(requested))


def _configured_allowlist() -> list[ipaddress.IPv4Network | ipaddress.IPv6Network]:
    nets: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
    for raw in settings.camera_allowed_cidr_list:
        try:
            nets.append(ipaddress.ip_network(raw, strict=False))
        except ValueError:
            raise ConnectivitySecurityError(
                SanitizedErrorCode.INVALID_ENDPOINT,
                "CAMERA_ALLOWED_CIDRS contains an invalid CIDR; refusing all camera targets until it is corrected.",
            ) from None
    return nets


def _check_ip_allowed(
    ip: ipaddress.IPv4Address | ipaddress.IPv6Address,
    *,
    allow_loopback: bool,
) -> None:
    ip = _unwrap_ip(ip)
    if ip.is_unspecified:
        raise ConnectivitySecurityError(
            SanitizedErrorCode.INVALID_ENDPOINT,
            "Unspecified address (0.0.0.0 / ::) is not a valid device target.",
        )
    if ip.is_multicast:
        raise ConnectivitySecurityError(
            SanitizedErrorCode.INVALID_ENDPOINT,
            "Multicast addresses cannot be configured as unicast camera/recorder endpoints.",
        )
    if ip.is_loopback:
        if not (allow_loopback and settings.loopback_sources_allowed):
            raise ConnectivitySecurityError(
                SanitizedErrorCode.INVALID_ENDPOINT,
                "Loopback targets (127.0.0.1 / ::1) are blocked unless ALLOW_LOOPBACK_TEST_SOURCES is enabled outside production.",
            )
        return
    if ip.is_link_local or any(ip in net for net in _BLOCKED_NETWORKS):
        raise ConnectivitySecurityError(
            SanitizedErrorCode.INVALID_ENDPOINT,
            "Link-local, unique-local (ULA), CGNAT and cloud-metadata addresses are blocked for SSRF safety.",
        )
    if ip.is_reserved:
        raise ConnectivitySecurityError(
            SanitizedErrorCode.INVALID_ENDPOINT,
            "Reserved IP ranges are not permitted as device endpoints.",
        )
    allowlist = _configured_allowlist()
    if allowlist and not any(ip in net for net in allowlist):
        raise ConnectivitySecurityError(
            SanitizedErrorCode.INVALID_ENDPOINT,
            "Target address is outside the administrator-configured CAMERA_ALLOWED_CIDRS.",
        )


@dataclass(frozen=True)
class ResolvedTarget:
    """Validated device target. ``pinned_ip`` is the address that MUST be dialled (never re-resolve the name)."""

    host: str
    pinned_ip: str | None
    is_loopback: bool
    resolved: bool


def resolve_device_target(
    host: str,
    *,
    allow_loopback: bool | None = None,
    allow_unresolved: bool = False,
) -> ResolvedTarget:
    """Validate a camera/recorder host, resolve DNS NOW, validate EVERY returned address and return a pinned IP.

    DNS failures fail closed unless ``allow_unresolved`` is set (offline inventory saves only).
    """
    allow_lb = effective_allow_loopback(allow_loopback)
    cleaned = (host or "").strip()
    if not cleaned:
        raise ConnectivitySecurityError(SanitizedErrorCode.INVALID_ENDPOINT, "Device host is required.")
    if any(ch in cleaned for ch in ("@", "/", "\\", "?", "#", " ", "\r", "\n", "\t")):
        raise ConnectivitySecurityError(
            SanitizedErrorCode.INVALID_ENDPOINT,
            "Device host must be a bare IP address or hostname without credentials, scheme, or path.",
        )
    bare = cleaned[1:-1] if cleaned.startswith("[") and cleaned.endswith("]") else cleaned
    try:
        parsed_ip: ipaddress.IPv4Address | ipaddress.IPv6Address | None = ipaddress.ip_address(bare)
    except ValueError:
        parsed_ip = None
    if parsed_ip is not None:
        _check_ip_allowed(parsed_ip, allow_loopback=allow_lb)
        eff = _unwrap_ip(parsed_ip)
        return ResolvedTarget(str(parsed_ip), str(eff), bool(eff.is_loopback), True)

    lower = bare.lower()
    if lower in {"localhost", "localhost.localdomain"} or lower.endswith(".localhost"):
        if not allow_lb:
            raise ConnectivitySecurityError(
                SanitizedErrorCode.INVALID_ENDPOINT,
                "Loopback hostnames (localhost) are blocked unless ALLOW_LOOPBACK_TEST_SOURCES is enabled outside production.",
            )
        return ResolvedTarget(lower, "127.0.0.1", True, True)
    if lower in {"metadata.google.internal", "metadata", "instance-data"}:
        raise ConnectivitySecurityError(
            SanitizedErrorCode.INVALID_ENDPOINT,
            "Cloud metadata hostnames are blocked for SSRF safety.",
        )
    if not _HOSTNAME_RE.match(bare):
        raise ConnectivitySecurityError(
            SanitizedErrorCode.INVALID_ENDPOINT,
            "Device host must be a valid IPv4/IPv6 address or DNS hostname.",
        )

    try:
        infos = socket.getaddrinfo(bare, None, proto=socket.IPPROTO_TCP)
    except socket.gaierror:
        if allow_unresolved:
            return ResolvedTarget(lower, None, False, False)
        raise ConnectivitySecurityError(
            SanitizedErrorCode.INVALID_ENDPOINT,
            "Device hostname could not be resolved; refusing to connect to an unvalidated target.",
        ) from None
    pinned: str | None = None
    is_lb = False
    for info in infos:
        addr = ipaddress.ip_address(info[4][0])
        _check_ip_allowed(addr, allow_loopback=allow_lb)  # EVERY answer must pass (defeats mixed-answer rebinding)
        eff = _unwrap_ip(addr)
        if pinned is None:
            pinned = str(eff)
        is_lb = is_lb or bool(eff.is_loopback)
    if pinned is None:
        raise ConnectivitySecurityError(SanitizedErrorCode.INVALID_ENDPOINT, "Device hostname returned no addresses.")
    return ResolvedTarget(lower, pinned, is_lb, True)


def validate_device_host(
    host: str,
    *,
    allow_loopback: bool | None = None,
    resolve_dns: bool = True,
    allow_unresolved: bool = False,
) -> tuple[str, bool]:
    """Validate a camera or recorder host/IP and enforce SSRF target restrictions (DNS resolved by default).

    Returns ``(normalized_host, is_loopback_target)``. ``resolve_dns=False`` validates syntax/literals only and
    must never be used on a path that opens a network connection.
    """
    if not resolve_dns:
        allow_unresolved = True
    target = resolve_device_target(host, allow_loopback=allow_loopback, allow_unresolved=allow_unresolved)
    return target.host, target.is_loopback


def _pinned_create_connection(pinned_ip: str, port: int, timeout: float | None):
    return socket.create_connection((pinned_ip, port), timeout=timeout)


class PinnedHTTPConnection(http.client.HTTPConnection):
    """HTTP connection that dials a pre-validated IP while keeping the original ``Host`` header."""

    def __init__(self, host: str, port: int, *, pinned_ip: str, timeout: float | None = None) -> None:
        super().__init__(host, port, timeout=timeout)
        self._pinned_ip = pinned_ip

    def connect(self) -> None:  # noqa: D401
        self.sock = _pinned_create_connection(self._pinned_ip, self.port, self.timeout)


class PinnedHTTPSConnection(http.client.HTTPSConnection):
    """HTTPS connection that dials a pre-validated IP and verifies TLS against the ORIGINAL hostname (SNI)."""

    def __init__(self, host: str, port: int, *, pinned_ip: str, timeout: float | None = None, context=None) -> None:
        super().__init__(host, port, timeout=timeout, context=context)
        self._pinned_ip = pinned_ip

    def connect(self) -> None:
        sock = _pinned_create_connection(self._pinned_ip, self.port, self.timeout)
        self.sock = self._context.wrap_socket(sock, server_hostname=self.host)


def validate_port(port: int, *, label: str = "port") -> int:
    if not isinstance(port, int) or isinstance(port, bool) or not (1 <= port <= 65535):
        raise ConnectivitySecurityError(
            SanitizedErrorCode.INVALID_ENDPOINT,
            f"Invalid {label}: must be an integer between 1 and 65535.",
        )
    return port


def sanitize_stream_path(path: str | None) -> str | None:
    """Ensure a stream path contains no embedded credentials, scheme, or control characters."""
    if path is None:
        return None
    cleaned = path.strip()
    if not cleaned:
        return None
    if any(ch in cleaned for ch in ("\r", "\n", "\x00")):
        raise ConnectivitySecurityError(
            SanitizedErrorCode.INVALID_ENDPOINT,
            "Stream path contains illegal control characters.",
        )
    if "://" in cleaned or "@" in cleaned:
        raise ConnectivitySecurityError(
            SanitizedErrorCode.INVALID_ENDPOINT,
            "Provide only the path portion (e.g. /Streaming/Channels/101), without scheme or credentials.",
        )
    if not cleaned.startswith("/"):
        cleaned = "/" + cleaned
    return cleaned


def parse_and_sanitize_rtsp_uri(
    uri: str,
    *,
    allow_loopback: bool | None = None,
) -> dict:
    """Parse an RTSP/RTSPS URI, reject embedded credentials, and return sanitized components."""
    cleaned = (uri or "").strip()
    if not cleaned:
        raise ConnectivitySecurityError(SanitizedErrorCode.INVALID_ENDPOINT, "RTSP URI is required.")
    parsed = urlsplit(cleaned)
    scheme = (parsed.scheme or "").lower()
    if scheme not in {"rtsp", "rtsps"}:
        raise ConnectivitySecurityError(
            SanitizedErrorCode.INVALID_ENDPOINT,
            "RTSP URI must use rtsp:// or rtsps://.",
        )
    if parsed.username is not None or parsed.password is not None:
        raise ConnectivitySecurityError(
            SanitizedErrorCode.INVALID_ENDPOINT,
            "Do not embed credentials in RTSP URIs; supply credentials via the secure credential fields.",
        )
    if not parsed.hostname:
        raise ConnectivitySecurityError(SanitizedErrorCode.INVALID_ENDPOINT, "RTSP URI is missing a hostname.")
    host, is_lb = validate_device_host(parsed.hostname, allow_loopback=allow_loopback)
    default_port = 322 if scheme == "rtsps" else 554
    port = validate_port(parsed.port or default_port, label="RTSP port")
    path_and_query = parsed.path or "/"
    if parsed.query:
        path_and_query = f"{path_and_query}?{parsed.query}"
    sanitized_uri = build_sanitized_rtsp_uri(scheme, host, port, path_and_query)
    return {
        "scheme": scheme,
        "host": host,
        "port": port,
        "path": path_and_query,
        "sanitized_uri": sanitized_uri,
        "is_loopback": is_lb,
    }


def strip_userinfo_from_uri(uri: str) -> str:
    """Remove any embedded username/password from a URI returned by an ONVIF device."""
    parsed = urlsplit((uri or "").strip())
    host = parsed.hostname or ""
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    netloc = f"{host}:{parsed.port}" if parsed.port else host
    return urlunsplit((parsed.scheme, netloc, parsed.path, parsed.query, ""))


def build_sanitized_rtsp_uri(scheme: str, host: str, port: int, path: str | None) -> str:
    """Construct a credential-free RTSP URI safe for persistence and API display."""
    norm_scheme = (scheme or "rtsp").lower()
    if norm_scheme not in {"rtsp", "rtsps"}:
        raise ConnectivitySecurityError(SanitizedErrorCode.INVALID_ENDPOINT, "Unsupported RTSP scheme.")
    formatted_host = f"[{host}]" if ":" in host and not host.startswith("[") else host
    norm_path = path if (path and path.startswith("/")) else (f"/{path}" if path else "/")
    return f"{norm_scheme}://{formatted_host}:{int(port)}{norm_path}"


def build_authenticated_rtsp_uri(
    scheme: str,
    host: str,
    port: int,
    path: str | None,
    credentials: DeviceSecretPayload | None,
) -> str:
    """Inject credentials ONLY at runtime connection execution time; never persist or log the result."""
    base = build_sanitized_rtsp_uri(scheme, host, port, path)
    if not credentials or (not credentials.username and not credentials.password):
        return base
    parsed = urlsplit(base)
    user = quote(credentials.username, safe="")
    pw = quote(credentials.password, safe="")
    host_part = parsed.hostname or ""
    if ":" in host_part and not host_part.startswith("["):
        host_part = f"[{host_part}]"
    if parsed.port:
        host_part = f"{host_part}:{parsed.port}"
    netloc = f"{user}:{pw}@{host_part}"
    return urlunsplit((parsed.scheme, netloc, parsed.path, parsed.query, parsed.fragment))


def validate_onvif_service_url(
    url: str,
    *,
    expected_host: str | None = None,
    allow_loopback: bool | None = None,
) -> str:
    """Validate an ONVIF HTTP/HTTPS service endpoint and guard against SSRF redirects/repointing."""
    cleaned = (url or "").strip()
    parsed = urlsplit(cleaned)
    scheme = (parsed.scheme or "").lower()
    if scheme not in {"http", "https"}:
        raise ConnectivitySecurityError(
            SanitizedErrorCode.INVALID_ENDPOINT,
            "ONVIF service endpoint must use http:// or https://.",
        )
    if parsed.username is not None or parsed.password is not None:
        raise ConnectivitySecurityError(
            SanitizedErrorCode.INVALID_ENDPOINT,
            "ONVIF service endpoint must not contain embedded credentials.",
        )
    if not parsed.hostname:
        raise ConnectivitySecurityError(SanitizedErrorCode.INVALID_ENDPOINT, "ONVIF endpoint missing hostname.")
    host, _ = validate_device_host(parsed.hostname, allow_loopback=allow_loopback)
    if expected_host:
        norm_expected, _ = validate_device_host(expected_host, allow_loopback=allow_loopback)
        if host != norm_expected:
            raise ConnectivitySecurityError(
                SanitizedErrorCode.INVALID_ENDPOINT,
                "Device advertised an ONVIF service URL pointing to a different host; blocked for SSRF safety.",
            )
    port = validate_port(parsed.port or (443 if scheme == "https" else 80), label="ONVIF port")
    formatted_host = f"[{host}]" if ":" in host and not host.startswith("[") else host
    path = parsed.path or "/onvif/device_service"
    return urlunsplit((scheme, f"{formatted_host}:{port}", path, parsed.query, ""))


def validate_discovery_scope(interface_or_subnet: str | None) -> tuple[str, str | None]:
    """Validate explicit user-selected discovery scope (WS-Discovery multicast or bounded RFC1918 subnet).

    Rejects broad LAN scans (< /24) or public Internet CIDRs.
    """
    raw = (interface_or_subnet or "multicast").strip()
    if not raw or raw.lower() == "multicast":
        return "multicast", None
    # Allow binding a specific local private IPv4 interface address for multicast WS-Discovery
    parsed_iface: ipaddress.IPv4Address | ipaddress.IPv6Address | None = None
    try:
        parsed_iface = ipaddress.ip_address(raw)
    except ValueError:
        parsed_iface = None
    if parsed_iface is not None:
        if (
            not isinstance(parsed_iface, ipaddress.IPv4Address)
            or not parsed_iface.is_private
            or parsed_iface.is_link_local
            or parsed_iface.is_loopback
        ):
            raise ConnectivitySecurityError(
                SanitizedErrorCode.INVALID_ENDPOINT,
                "Discovery interface address must be a private local IPv4 interface address.",
            )
        return "interface_multicast", str(parsed_iface)
    try:
        net = ipaddress.ip_network(raw, strict=False)
    except ValueError as exc:
        raise ConnectivitySecurityError(
            SanitizedErrorCode.INVALID_ENDPOINT,
            "Discovery scope must be 'multicast', a private local IPv4 address, or a private /24-/30 subnet.",
        ) from exc
    if not isinstance(net, ipaddress.IPv4Network) or not net.is_private or net.is_link_local or net.is_loopback:
        raise ConnectivitySecurityError(
            SanitizedErrorCode.INVALID_ENDPOINT,
            "Subnet discovery is strictly limited to private RFC1918 IPv4 networks.",
        )
    if net.prefixlen < 24:
        raise ConnectivitySecurityError(
            SanitizedErrorCode.INVALID_ENDPOINT,
            "Subnet discovery scope is too broad; minimum prefix length is /24 (max 254 hosts).",
        )
    return "subnet", str(net)


def normalize_cert_fingerprint(fingerprint: str | None) -> str | None:
    if fingerprint is None:
        return None
    cleaned = fingerprint.strip().replace(":", "").replace(" ", "").lower()
    if not cleaned:
        return None
    if not _FINGERPRINT_RE.match(cleaned):
        raise ConnectivitySecurityError(
            SanitizedErrorCode.TLS_VERIFICATION_FAILED,
            "Trusted certificate fingerprint must be a 64-character SHA-256 hex digest.",
        )
    return cleaned


def build_tls_context(
    *,
    tls_verify: bool = True,
    trusted_cert_sha256: str | None = None,
) -> ssl.SSLContext:
    """Build an explicit TLS SSLContext.

    Never silently disables TLS verification: disabling CA verification is only permitted
    when an explicit operator-approved ``trusted_cert_sha256`` fingerprint is pinned.
    """
    pinned = normalize_cert_fingerprint(trusted_cert_sha256)
    if tls_verify:
        ctx = ssl.create_default_context()
        ctx.check_hostname = True
        ctx.verify_mode = ssl.CERT_REQUIRED
        return ctx
    if not pinned:
        raise ConnectivitySecurityError(
            SanitizedErrorCode.TLS_VERIFICATION_FAILED,
            "Disabling TLS CA verification requires an explicitly trusted SHA-256 certificate fingerprint.",
        )
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


def verify_peer_cert_fingerprint(der_cert: bytes | None, expected_sha256: str | None) -> str | None:
    """Verify a peer TLS certificate's DER SHA-256 fingerprint when pinning is configured."""
    if not der_cert:
        if expected_sha256:
            raise ConnectivitySecurityError(
                SanitizedErrorCode.TLS_VERIFICATION_FAILED,
                "Device did not present a TLS certificate matching the trusted SHA-256 fingerprint.",
            )
        return None
    actual = hashlib.sha256(der_cert).hexdigest().lower()
    if expected_sha256:
        expected = normalize_cert_fingerprint(expected_sha256)
        if actual != expected:
            raise ConnectivitySecurityError(
                SanitizedErrorCode.TLS_VERIFICATION_FAILED,
                f"Device TLS certificate fingerprint mismatch (observed {actual[:16]}...).",
            )
    return actual
