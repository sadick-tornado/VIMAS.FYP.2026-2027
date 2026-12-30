"""Security primitives: parameterized scrypt passwords, NIST password policy, HMAC tokens, and RFC 6238 TOTP MFA."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import struct
import time
from typing import Any
from urllib.parse import quote
from uuid import uuid4

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from app.core.config import settings

SCRYPT_N = 2**14
SCRYPT_R = 8
SCRYPT_P = 1
SCRYPT_DKLEN = 64
SCRYPT_MAXMEM = 128 * 1024 * 1024  # 128 MiB cap against DoS from malformed hashes

MIN_PASSWORD_LENGTH = 10
MAX_PASSWORD_LENGTH = 256

# Curated high-frequency common passwords >= 10 chars (NIST SP 800-63B / OWASP Authentication Cheat Sheet).
_COMMON_WEAK_PASSWORDS = frozenset(
    {
        "1234567890",
        "12345678901",
        "123456789012",
        "0123456789",
        "9876543210",
        "0000000000",
        "1111111111",
        "password12",
        "password123",
        "password1234",
        "password123!",
        "password2024",
        "password2025",
        "password2026",
        "p@ssw0rd12",
        "p@ssw0rd123",
        "qwerty1234",
        "qwerty12345",
        "qwerty123456",
        "qwertyuiop",
        "qwertyuiop1",
        "admin12345",
        "admin123456",
        "administrator",
        "administrator1",
        "letmein123",
        "letmein1234",
        "welcome123",
        "welcome1234",
        "changeme12",
        "changeme123",
        "changeme1234",
        "iloveyou12",
        "iloveyou123",
        "trustno123",
        "abc1234567",
        "abcdef1234",
        "vimas12345",
        "vimas123456",
        "vimasadmin",
        "vimasadmin1",
        "surveillance",
        "security123",
        "monitoring1",
    }
)


def validate_user_password(
    password: str,
    *,
    email: str | None = None,
    name: str | None = None,
) -> None:
    """Enforce NIST SP 800-63B / OWASP password hygiene (VIMAS-AUD-SEC-009).

    Allows passphrases (no arbitrary symbol shackles) while blocking whitespace-only,
    padded-short, single-character repetition, common breached passwords, and
    identity-matching passwords.
    """
    if not isinstance(password, str) or len(password) < MIN_PASSWORD_LENGTH:
        raise ValueError(f"Password must be at least {MIN_PASSWORD_LENGTH} characters long.")
    if len(password) > MAX_PASSWORD_LENGTH:
        raise ValueError(f"Password must be at most {MAX_PASSWORD_LENGTH} characters long.")

    stripped = password.strip()
    if len(stripped) < MIN_PASSWORD_LENGTH:
        raise ValueError(
            f"Password must contain at least {MIN_PASSWORD_LENGTH} non-leading/trailing whitespace characters."
        )
    if len(set(stripped)) < 3:
        raise ValueError("Password is too repetitive; include at least 3 distinct characters.")

    lowered = stripped.lower()
    if lowered in _COMMON_WEAK_PASSWORDS:
        raise ValueError("Password is too common and easily guessed; choose a stronger passphrase.")
    if email and lowered == email.strip().lower():
        raise ValueError("Password must not be identical to your email address.")
    if name and len(name.strip()) >= 3 and lowered == name.strip().lower():
        raise ValueError("Password must not be identical to your name.")


def hash_password(password: str) -> str:
    """Hash a password with scrypt and encode (n, r, p) parameters in the stored format."""
    salt = os.urandom(16)
    digest = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=SCRYPT_N,
        r=SCRYPT_R,
        p=SCRYPT_P,
        dklen=SCRYPT_DKLEN,
    )
    salt_b64 = base64.urlsafe_b64encode(salt).decode("ascii")
    digest_b64 = base64.urlsafe_b64encode(digest).decode("ascii")
    return f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${salt_b64}${digest_b64}"


def is_legacy_password_hash(stored: str | None) -> bool:
    """Return True if stored hash uses the legacy 3-part scrypt$<salt>$<digest> format."""
    if not stored:
        return False
    parts = stored.split("$")
    return len(parts) == 3 and parts[0] == "scrypt"


def verify_password(password: str, stored: str) -> bool:
    """Verify password against parameterized 6-part or legacy 3-part scrypt hashes."""
    try:
        parts = stored.split("$")
        if len(parts) == 6 and parts[0] == "scrypt":
            n = int(parts[1])
            r = int(parts[2])
            p = int(parts[3])
            # Validate sane scrypt parameter bounds against crafted DoS records
            if n < 2**12 or n > 2**17 or (n & (n - 1)) != 0:
                return False
            if r < 1 or r > 32 or p < 1 or p > 16:
                return False
            salt = base64.urlsafe_b64decode(parts[4])
            expected = base64.urlsafe_b64decode(parts[5])
            if not salt or not expected:
                return False
            maxmem = min(SCRYPT_MAXMEM, max(32 * 1024 * 1024, 256 * r * n))
            actual = hashlib.scrypt(
                password.encode("utf-8"),
                salt=salt,
                n=n,
                r=r,
                p=p,
                dklen=len(expected),
                maxmem=maxmem,
            )
            return hmac.compare_digest(actual, expected)

        if len(parts) == 3 and parts[0] == "scrypt":
            salt = base64.urlsafe_b64decode(parts[1])
            expected = base64.urlsafe_b64decode(parts[2])
            actual = hashlib.scrypt(
                password.encode("utf-8"),
                salt=salt,
                n=SCRYPT_N,
                r=SCRYPT_R,
                p=SCRYPT_P,
                dklen=len(expected),
            )
            return hmac.compare_digest(actual, expected)

        return False
    except (ValueError, TypeError, OverflowError):
        return False


# Constant dummy hash evaluated when a login targets a nonexistent user so /login
# executes identical scrypt work and eliminates account-existence timing oracles.
_DUMMY_PASSWORD_HASH = hash_password("vimas-constant-time-dummy-guard-0a9f8e7d6c")


def dummy_verify_password(password: str) -> bool:
    """Execute full scrypt work against a constant dummy hash and always return False."""
    verify_password(password, _DUMMY_PASSWORD_HASH)
    return False


def hmac_email_identifier(email: str) -> str:
    """Return a non-reversible keyed HMAC-SHA256 hex digest for an email address."""
    normalized = (email or "").strip().lower()
    key = (settings.app_secret or "vimas-ephemeral-hmac-key").encode("utf-8")
    return hmac.new(key, f"auth-email:{normalized}".encode("utf-8"), hashlib.sha256).hexdigest()


# ---------------------------------------------------------------------------
# RFC 4226 / RFC 6238 TOTP MFA & encrypted secret storage (VIMAS-AUD-SEC-009)
# ---------------------------------------------------------------------------

MFA_CIPHER_VERSION = "mfa-aes256gcm-v1"
TOTP_PERIOD_SECONDS = 30
TOTP_DIGITS = 6


def _derive_mfa_key(salt: bytes) -> bytes:
    hkdf = HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=salt,
        info=b"vimas-mfa-totp-secret-v1",
    )
    return hkdf.derive(settings.app_secret.encode("utf-8"))


def generate_totp_secret() -> str:
    """Generate a 160-bit cryptographically random Base32 TOTP secret (RFC 6238)."""
    return base64.b32encode(secrets.token_bytes(20)).decode("ascii").rstrip("=")


def encrypt_mfa_secret(secret_b32: str) -> str:
    """Encrypt a TOTP Base32 secret with AES-256-GCM using a per-record HKDF salt."""
    salt = os.urandom(16)
    nonce = os.urandom(12)
    key = _derive_mfa_key(salt)
    ct = AESGCM(key).encrypt(nonce, secret_b32.encode("utf-8"), b"vimas-mfa-totp-v1")
    return "$".join(
        (
            MFA_CIPHER_VERSION,
            base64.urlsafe_b64encode(salt).decode("ascii"),
            base64.urlsafe_b64encode(nonce).decode("ascii"),
            base64.urlsafe_b64encode(ct).decode("ascii"),
        )
    )


def decrypt_mfa_secret(encrypted_blob: str | None) -> str | None:
    """Decrypt a stored AES-256-GCM TOTP secret."""
    if not encrypted_blob:
        return None
    try:
        version, salt_b64, nonce_b64, ct_b64 = encrypted_blob.split("$", 3)
        if version != MFA_CIPHER_VERSION:
            return None
        salt = base64.urlsafe_b64decode(salt_b64)
        nonce = base64.urlsafe_b64decode(nonce_b64)
        ct = base64.urlsafe_b64decode(ct_b64)
        key = _derive_mfa_key(salt)
        plaintext = AESGCM(key).decrypt(nonce, ct, b"vimas-mfa-totp-v1")
        return plaintext.decode("utf-8")
    except Exception:
        return None


def _decode_b32_secret(secret_b32: str) -> bytes:
    cleaned = secret_b32.strip().replace(" ", "").upper()
    padding = "=" * (-len(cleaned) % 8)
    return base64.b32decode(cleaned + padding, casefold=True)


def totp_code_for_timestamp(
    secret_b32: str,
    timestamp: float | None = None,
    *,
    period: int = TOTP_PERIOD_SECONDS,
    digits: int = TOTP_DIGITS,
) -> str:
    """Compute a 6-digit RFC 6238 HMAC-SHA1 TOTP code for the given Unix timestamp."""
    key = _decode_b32_secret(secret_b32)
    counter = int((time.time() if timestamp is None else timestamp) // period)
    msg = struct.pack(">Q", counter)
    digest = hmac.new(key, msg, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    truncated = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    return str(truncated % (10**digits)).zfill(digits)


def verify_totp_code(
    secret_b32: str,
    code: str,
    *,
    window: int = 1,
    now: float | None = None,
    period: int = TOTP_PERIOD_SECONDS,
    digits: int = TOTP_DIGITS,
) -> bool:
    """Verify a user-supplied TOTP code allowing ±window 30-second clock drift steps."""
    cleaned = "".join(ch for ch in (code or "") if ch.isdigit())
    if len(cleaned) != digits:
        return False
    ts = time.time() if now is None else now
    matched = False
    for step in range(-window, window + 1):
        expected = totp_code_for_timestamp(
            secret_b32,
            ts + (step * period),
            period=period,
            digits=digits,
        )
        if hmac.compare_digest(cleaned, expected):
            matched = True
    return matched


def totp_provisioning_uri(secret_b32: str, *, email: str, issuer: str = "VIMAS") -> str:
    """Build a standard otpauth:// URI compatible with standard authenticator apps."""
    label = quote(f"{issuer}:{email.strip().lower()}", safe=":")
    enc_issuer = quote(issuer, safe="")
    return (
        f"otpauth://totp/{label}?secret={secret_b32}"
        f"&issuer={enc_issuer}&algorithm=SHA1&digits={TOTP_DIGITS}&period={TOTP_PERIOD_SECONDS}"
    )


def _normalize_recovery_code(code: str) -> str:
    return "".join(ch for ch in (code or "").upper() if ch.isalnum())


def generate_recovery_codes(count: int = 8) -> tuple[list[str], list[str]]:
    """Generate one-time recovery codes and their scrypt hashes for storage."""
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # Unambiguous Crockford-like alphabet
    plain_codes: list[str] = []
    hashed_codes: list[str] = []
    for _ in range(count):
        raw = "".join(secrets.choice(alphabet) for _ in range(8))
        display = f"{raw[:4]}-{raw[4:]}"
        plain_codes.append(display)
        hashed_codes.append(hash_password(_normalize_recovery_code(display)))
    return plain_codes, hashed_codes


def consume_recovery_code(code: str, stored_hashes: list[str] | None) -> tuple[bool, list[str]]:
    """Verify a one-time recovery code and return (matched, remaining_hashes)."""
    if not code or not stored_hashes:
        return False, list(stored_hashes or [])
    normalized = _normalize_recovery_code(code)
    if len(normalized) < 8:
        return False, list(stored_hashes)

    matched_index: int | None = None
    for idx, stored in enumerate(stored_hashes):
        if verify_password(normalized, stored) and matched_index is None:
            matched_index = idx
    if matched_index is None:
        return False, list(stored_hashes)
    remaining = [h for idx, h in enumerate(stored_hashes) if idx != matched_index]
    return True, remaining


JWT_ISSUER = "vimas"
JWT_AUDIENCE = "vimas-api"


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64_decode(segment: str) -> bytes:
    padding = "=" * (-len(segment) % 4)
    return base64.urlsafe_b64decode(segment + padding)


def generate_opaque_token(nbytes: int = 32) -> str:
    """Return a cryptographically random URL-safe opaque token (default 256 bits)."""
    return secrets.token_urlsafe(nbytes)


def hash_opaque_token(raw_token: str) -> str:
    """Hash an opaque session refresh token or media ticket with SHA-256."""
    return hashlib.sha256((raw_token or "").encode("utf-8")).hexdigest()


def create_access_token(
    subject: str,
    expires_minutes: int | None = None,
    *,
    session_id: str | None = None,
    token_version: int = 1,
) -> str:
    """Issue a standard 3-part RFC 7519 HS256 JWT bound to a server session (VIMAS-AUD-SEC-010)."""
    now = int(time.time())
    ttl_minutes = expires_minutes if expires_minutes is not None else settings.access_token_minutes
    header = {"alg": "HS256", "typ": "JWT"}
    payload = {
        "iss": JWT_ISSUER,
        "aud": JWT_AUDIENCE,
        "sub": str(subject),
        "jti": str(session_id or uuid4()),
        "ver": int(token_version),
        "iat": now,
        "exp": now + max(1, int(ttl_minutes)) * 60,
    }
    header_b64 = _b64(json.dumps(header, separators=(",", ":")).encode("utf-8"))
    payload_b64 = _b64(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    signing_input = f"{header_b64}.{payload_b64}"
    signature = _b64(
        hmac.new(
            settings.app_secret.encode("utf-8"),
            signing_input.encode("ascii"),
            hashlib.sha256,
        ).digest()
    )
    return f"{signing_input}.{signature}"


def decode_access_token(token: str) -> dict[str, Any] | None:
    """Verify and decode a 3-part RFC 7519 HS256 JWT; returns claims dict or None."""
    if not token or not isinstance(token, str):
        return None
    try:
        parts = token.split(".")
        if len(parts) != 3:
            return None
        header_b64, payload_b64, sig_b64 = parts
        signing_input = f"{header_b64}.{payload_b64}"
        expected = _b64(
            hmac.new(
                settings.app_secret.encode("utf-8"),
                signing_input.encode("ascii"),
                hashlib.sha256,
            ).digest()
        )
        if not hmac.compare_digest(sig_b64, expected):
            return None

        header = json.loads(_b64_decode(header_b64))
        if not isinstance(header, dict) or header.get("alg") != "HS256" or header.get("typ") != "JWT":
            return None

        payload = json.loads(_b64_decode(payload_b64))
        if not isinstance(payload, dict):
            return None
        if payload.get("iss") != JWT_ISSUER or payload.get("aud") != JWT_AUDIENCE:
            return None
        now = int(time.time())
        if int(payload["exp"]) < now:
            return None
        sub = str(payload.get("sub") or "").strip()
        jti = str(payload.get("jti") or "").strip()
        ver = int(payload.get("ver", 0))
        if not sub or not jti or ver < 1:
            return None
        return {
            "sub": sub,
            "jti": jti,
            "ver": ver,
            "iat": int(payload.get("iat", 0)),
            "exp": int(payload["exp"]),
        }
    except (ValueError, KeyError, TypeError, json.JSONDecodeError):
        return None


def read_access_token(token: str) -> str | None:
    """Verify JWT signature/claims and return the subject (user_id) or None."""
    claims = decode_access_token(token)
    return claims["sub"] if claims is not None else None


def encrypt_secret(value: str | None) -> str | None:
    """Encrypt a standalone camera secret using AES-256-GCM + per-record HKDF salt (DEVICE_CREDENTIAL_KEY)."""
    if not value:
        return None
    from app.services.connectivity.security import encrypt_legacy_camera_secret

    return encrypt_legacy_camera_secret(value)


def decrypt_secret(value: str | None) -> str | None:
    """Decrypt a standalone camera secret using AES-256-GCM + DEVICE_CREDENTIAL_KEY."""
    if not value:
        return None
    from app.services.connectivity.security import decrypt_legacy_camera_secret

    return decrypt_legacy_camera_secret(value)
