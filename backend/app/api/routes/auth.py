"""Authentication API (hardened for VIMAS-AUD-SEC-009)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hmac
import logging
import os
from pathlib import Path
import secrets
import threading

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.api.dependencies import _bearer, current_user, current_user_and_session
from app.core.config import settings
from app.core.permissions import require_admin
from app.core.security import (
    consume_recovery_code,
    decrypt_mfa_secret,
    dummy_verify_password,
    encrypt_mfa_secret,
    generate_recovery_codes,
    generate_totp_secret,
    hash_password,
    hmac_email_identifier,
    is_legacy_password_hash,
    totp_provisioning_uri,
    validate_user_password,
    verify_password,
    verify_totp_code,
)
from app.database.models import AuditLog, AuthLoginAttempt, User, UserSession
from app.database.session import get_db
from app.services.auth_sessions import (
    clear_session_cookies,
    create_media_ticket,
    create_user_session,
    extract_request_auth,
    revoke_all_user_sessions,
    revoke_session,
    rotate_refresh_session,
    set_session_cookies,
    validate_cookie_csrf,
)
from app.services.live_revocation import live_connection_registry

logger = logging.getLogger("vimas.auth")
router = APIRouter(prefix="/api/auth", tags=["authentication"])

# Fixed 64-bit PostgreSQL advisory lock key for initial-admin bootstrap serialization.
_BOOTSTRAP_ADVISORY_LOCK_KEY = 748291043
_REGISTER_LOCK = threading.Lock()
BOOTSTRAP_TOKEN_FILENAME = "bootstrap_admin.token"


class RegisterInput(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    email: EmailStr
    password: str = Field(min_length=10, max_length=256)
    bootstrap_token: str | None = Field(default=None, max_length=256)


class CheckAvailabilityInput(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    email: EmailStr


class LoginInput(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=256)
    totp_code: str | None = Field(default=None, max_length=16)
    recovery_code: str | None = Field(default=None, max_length=32)


class MfaEnableInput(BaseModel):
    code: str = Field(min_length=6, max_length=16)


class MfaDisableInput(BaseModel):
    password: str = Field(min_length=1, max_length=256)
    code: str | None = Field(default=None, max_length=16)
    recovery_code: str | None = Field(default=None, max_length=32)


class MediaTicketInput(BaseModel):
    resource_type: str = Field(min_length=1, max_length=48)
    resource_id: str = Field(min_length=1, max_length=128)


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _extract_client_ip(request: Request) -> str:
    if settings.auth_trust_proxy_headers:
        forwarded = request.headers.get("x-forwarded-for", "")
        if forwarded:
            first = forwarded.split(",", 1)[0].strip()
            if first:
                return first[:64]
    client = request.client
    if client and client.host:
        return str(client.host)[:64]
    return "unknown"


def _bootstrap_token_path(storage_dir: Path | None = None) -> Path:
    base = Path(storage_dir) if storage_dir is not None else Path(settings.storage_dir)
    return base / BOOTSTRAP_TOKEN_FILENAME


def ensure_bootstrap_token_file(storage_dir: Path | None = None) -> Path:
    """Create a one-time mode-0600 bootstrap token file if it does not already exist."""
    token_path = _bootstrap_token_path(storage_dir)
    token_path.parent.mkdir(parents=True, exist_ok=True)
    if token_path.exists():
        try:
            os.chmod(token_path, 0o600)
        except OSError:
            pass
        return token_path

    generated = secrets.token_urlsafe(32)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    try:
        fd = os.open(str(token_path), flags, 0o600)
        try:
            os.write(fd, (generated + "\n").encode("utf-8"))
        finally:
            os.close(fd)
        try:
            os.chmod(token_path, 0o600)
        except OSError:
            pass
    except FileExistsError:
        pass
    return token_path


def _resolve_bootstrap_requirement() -> tuple[str | None, Path | None]:
    """Return (expected_token, one_time_token_file_path) for empty-DB initial admin setup.

    - If VIMAS_BOOTSTRAP_TOKEN / BOOTSTRAP_TOKEN is configured, always enforce it.
    - Outside pytest (`VIMAS_TESTING != "1"`), always enforce an auto-generated
      one-time mode-0600 token file under storage_dir when no env token is set.
    - During automated pytest runs without an explicit bootstrap_token configured,
      return (None, None) so existing feature test fixtures remain ergonomic while
      dedicated SEC-009 tests verify both env-token and 0600-file enforcement.
    """
    configured = (settings.bootstrap_token or "").strip()
    if configured:
        return configured, None
    if os.getenv("VIMAS_TESTING") == "1":
        return None, None
    token_path = ensure_bootstrap_token_file()
    token_value = token_path.read_text(encoding="utf-8").strip()
    return token_value, token_path


def _acquire_bootstrap_db_lock(db: Session) -> None:
    bind = db.get_bind()
    if bind is not None and bind.dialect.name == "postgresql":
        db.execute(
            text("SELECT pg_advisory_xact_lock(:lock_key)"),
            {"lock_key": _BOOTSTRAP_ADVISORY_LOCK_KEY},
        )


def _check_login_rate_limit(
    db: Session,
    *,
    client_ip: str,
    email_hash: str,
) -> int | None:
    """Return Retry-After seconds if rate limit is exceeded, else None."""
    now = datetime.now(timezone.utc)
    window_seconds = max(60, int(settings.auth_rate_limit_window_seconds))
    max_pair_attempts = max(1, int(settings.auth_rate_limit_max_attempts))
    max_ip_attempts = max(max_pair_attempts, int(settings.auth_rate_limit_max_ip_attempts))
    cutoff = now - timedelta(seconds=window_seconds)

    # Reset per-(ip, email_hash) failure streak after the most recent successful login in window
    last_success = db.scalar(
        select(func.max(AuthLoginAttempt.created_at)).where(
            AuthLoginAttempt.ip_address == client_ip,
            AuthLoginAttempt.email_hash == email_hash,
            AuthLoginAttempt.succeeded.is_(True),
            AuthLoginAttempt.created_at >= cutoff,
        )
    )
    pair_cutoff = _as_utc(last_success) if last_success is not None else cutoff

    pair_failures = db.scalars(
        select(AuthLoginAttempt.created_at)
        .where(
            AuthLoginAttempt.ip_address == client_ip,
            AuthLoginAttempt.email_hash == email_hash,
            AuthLoginAttempt.succeeded.is_(False),
            AuthLoginAttempt.reason != "rate_limited",
            AuthLoginAttempt.created_at >= pair_cutoff,
        )
        .order_by(AuthLoginAttempt.created_at.asc())
    ).all()

    if len(pair_failures) >= max_pair_attempts:
        oldest = _as_utc(pair_failures[0])
        remaining = int((oldest + timedelta(seconds=window_seconds) - now).total_seconds())
        return max(1, min(window_seconds, remaining))

    ip_failures = db.scalars(
        select(AuthLoginAttempt.created_at)
        .where(
            AuthLoginAttempt.ip_address == client_ip,
            AuthLoginAttempt.succeeded.is_(False),
            AuthLoginAttempt.reason != "rate_limited",
            AuthLoginAttempt.created_at >= cutoff,
        )
        .order_by(AuthLoginAttempt.created_at.asc())
    ).all()

    if len(ip_failures) >= max_ip_attempts:
        oldest = _as_utc(ip_failures[0])
        remaining = int((oldest + timedelta(seconds=window_seconds) - now).total_seconds())
        return max(1, min(window_seconds, remaining))

    return None


def public_user(user: User) -> dict:
    return {
        "id": user.id,
        "name": user.name,
        "email": user.email,
        "role": user.role,
        "is_active": user.is_active,
        "mfa_enabled": bool(user.mfa_enabled),
    }


@router.post("/check-availability")
def check_availability(
    data: CheckAvailabilityInput,
    db: Session = Depends(get_db),
    _: User = Depends(require_admin),
):
    normalized_name = data.name.strip()
    normalized_email = str(data.email).strip().lower()

    name_exists = (
        bool(normalized_name)
        and db.scalar(
            select(User.id).where(
                func.lower(func.trim(User.name)) == normalized_name.lower()
            )
        )
        is not None
    )
    email_exists = (
        db.scalar(
            select(User.id).where(
                func.lower(func.trim(User.email)) == normalized_email
            )
        )
        is not None
    )

    return {
        "available": (not name_exists) and (not email_exists),
        "name_available": not name_exists,
        "email_available": not email_exists,
        "name_error": (
            "This name is already registered." if name_exists else None
        ),
        "email_error": (
            "This email is already registered." if email_exists else None
        ),
    }


@router.post("/register", status_code=201)
def register(
    data: RegisterInput,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
    x_bootstrap_token: str | None = Header(default=None, alias="X-Bootstrap-Token"),
):
    client_ip = _extract_client_ip(request)
    user_agent = request.headers.get("user-agent")
    token_file_to_consume: Path | None = None

    with _REGISTER_LOCK:
        _acquire_bootstrap_db_lock(db)

        users_exist = (db.scalar(select(func.count()).select_from(User)) or 0) > 0

        # Authorize BEFORE probing duplicate name/email so unauthenticated callers
        # cannot enumerate existing accounts via 409 responses (VIMAS-AUD-SEC-009).
        if users_exist:
            try:
                actor, _ = extract_request_auth(
                    request,
                    db,
                    bearer_token=credentials.credentials if credentials else None,
                    enforce_csrf=True,
                )
            except HTTPException:
                raise HTTPException(
                    status_code=403,
                    detail="Only an administrator can create accounts.",
                )
            if actor.role != "admin":
                raise HTTPException(
                    status_code=403,
                    detail="Only an administrator can create accounts.",
                )
            if settings.require_admin_mfa and not actor.mfa_enabled:
                raise HTTPException(
                    status_code=403,
                    detail="Administrator MFA must be enabled before accessing administrative endpoints.",
                    headers={"X-MFA-Setup-Required": "true"},
                )
            role = "operator"
            actor_id = actor.id
        else:
            expected_bootstrap, token_file = _resolve_bootstrap_requirement()
            if expected_bootstrap is not None:
                supplied = (x_bootstrap_token or data.bootstrap_token or "").strip()
                if not supplied or not hmac.compare_digest(supplied, expected_bootstrap):
                    db.add(
                        AuditLog(
                            user_id=None,
                            action="auth.bootstrap_rejected",
                            entity_type="authentication",
                            details={"ip_address": client_ip, "reason": "invalid_bootstrap_token"},
                        )
                    )
                    db.commit()
                    raise HTTPException(
                        status_code=403,
                        detail="A valid initial-setup bootstrap token is required to create the first administrator.",
                    )
                token_file_to_consume = token_file
            role = "admin"
            actor_id = None

        normalized_name = data.name.strip()
        if not normalized_name:
            raise HTTPException(422, "Full name is required")
        email = str(data.email).strip().lower()

        try:
            validate_user_password(data.password, email=email, name=normalized_name)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

        if db.scalar(
            select(User.id).where(
                func.lower(func.trim(User.name)) == normalized_name.lower()
            )
        ):
            raise HTTPException(409, "An account with this name already exists")
        if db.scalar(select(User.id).where(func.lower(func.trim(User.email)) == email)):
            raise HTTPException(409, "An account with this email already exists")

        user = User(
            name=normalized_name,
            email=email,
            password_hash=hash_password(data.password),
            role=role,
            is_active=True,
        )
        db.add(user)
        db.flush()
        db.add(
            AuditLog(
                user_id=actor_id or user.id,
                action="account.created",
                entity_type="user",
                entity_id=user.id,
                details={
                    "role": role,
                    "created_by_admin": actor_id is not None,
                    "bootstrap": actor_id is None,
                    "ip_address": client_ip,
                },
            )
        )

        # SEC-010: Only mint a session & token for first-run bootstrap self-setup.
        # When an admin creates another user, NEVER return the new user's session token
        # or overwrite the administrator's own session cookies.
        access_token: str | None = None
        if actor_id is None:
            _, access_token, refresh_token, csrf_token = create_user_session(
                db,
                user,
                ip_address=client_ip,
                user_agent=user_agent,
            )
            set_session_cookies(
                response,
                request,
                access_token=access_token,
                refresh_token=refresh_token,
                csrf_token=csrf_token,
            )

        db.commit()
        db.refresh(user)

        if token_file_to_consume is not None:
            try:
                token_file_to_consume.unlink(missing_ok=True)
            except OSError:
                logger.warning("Could not delete consumed bootstrap token file %s", token_file_to_consume)

    response.headers["Cache-Control"] = "no-store"
    if actor_id is None and access_token is not None:
        return {
            "access_token": access_token,
            "token_type": "bearer",
            "expires_in": int(settings.access_token_minutes) * 60,
            "user": public_user(user),
        }
    return {
        "user": public_user(user),
    }


@router.post("/login")
def login(data: LoginInput, request: Request, response: Response, db: Session = Depends(get_db)):
    client_ip = _extract_client_ip(request)
    user_agent = request.headers.get("user-agent")
    normalized_email = str(data.email).strip().lower()
    email_hash = hmac_email_identifier(normalized_email)

    retry_after = _check_login_rate_limit(
        db,
        client_ip=client_ip,
        email_hash=email_hash,
    )
    if retry_after is not None:
        db.add(
            AuditLog(
                user_id=None,
                action="auth.login_rate_limited",
                entity_type="authentication",
                details={
                    "ip_address": client_ip,
                    "email_hash": email_hash,
                    "retry_after_seconds": retry_after,
                },
            )
        )
        db.commit()
        raise HTTPException(
            status_code=429,
            detail="Too many failed login attempts. Please try again later.",
            headers={"Retry-After": str(retry_after)},
        )

    user = db.scalar(
        select(User).where(func.lower(User.email) == normalized_email)
    )

    # Always execute scrypt even when user is missing or inactive (closes timing oracle).
    if user is None:
        password_ok = dummy_verify_password(data.password)
    else:
        password_ok = verify_password(data.password, user.password_hash)

    if user is None or not user.is_active or not password_ok:
        db.add(
            AuthLoginAttempt(
                ip_address=client_ip,
                email_hash=email_hash,
                user_id=user.id if user is not None else None,
                succeeded=False,
                reason="invalid_credentials",
            )
        )
        db.add(
            AuditLog(
                user_id=user.id if user is not None else None,
                action="auth.login_failed",
                entity_type="authentication",
                details={
                    "reason": "invalid_credentials",
                    "ip_address": client_ip,
                    "email_hash": email_hash,
                },
            )
        )
        db.commit()
        raise HTTPException(401, "Invalid email or password")

    # Enforce TOTP MFA / recovery code when enabled on the user account.
    used_recovery_code = False
    if user.mfa_enabled:
        secret_b32 = decrypt_mfa_secret(user.mfa_secret_encrypted)
        supplied_totp = (data.totp_code or "").strip()
        supplied_recovery = (data.recovery_code or "").strip()

        if not supplied_totp and not supplied_recovery:
            db.add(
                AuthLoginAttempt(
                    ip_address=client_ip,
                    email_hash=email_hash,
                    user_id=user.id,
                    succeeded=False,
                    reason="mfa_required",
                )
            )
            db.add(
                AuditLog(
                    user_id=user.id,
                    action="auth.login_mfa_required",
                    entity_type="authentication",
                    entity_id=user.id,
                    details={"ip_address": client_ip, "email_hash": email_hash},
                )
            )
            db.commit()
            raise HTTPException(
                status_code=401,
                detail="MFA verification code required.",
                headers={"X-MFA-Required": "true"},
            )

        mfa_ok = False
        if supplied_totp and secret_b32:
            mfa_ok = verify_totp_code(secret_b32, supplied_totp)
        if not mfa_ok and supplied_recovery:
            matched, remaining = consume_recovery_code(
                supplied_recovery,
                list(user.mfa_recovery_codes_json or []),
            )
            if matched:
                mfa_ok = True
                used_recovery_code = True
                user.mfa_recovery_codes_json = remaining

        if not mfa_ok:
            db.add(
                AuthLoginAttempt(
                    ip_address=client_ip,
                    email_hash=email_hash,
                    user_id=user.id,
                    succeeded=False,
                    reason="invalid_mfa",
                )
            )
            db.add(
                AuditLog(
                    user_id=user.id,
                    action="auth.login_mfa_failed",
                    entity_type="authentication",
                    entity_id=user.id,
                    details={"ip_address": client_ip, "email_hash": email_hash},
                )
            )
            db.commit()
            raise HTTPException(
                status_code=401,
                detail="Invalid MFA verification code.",
                headers={"X-MFA-Required": "true"},
            )

    # Transparently upgrade legacy 3-part scrypt hashes to parameterized 6-part format.
    if is_legacy_password_hash(user.password_hash):
        user.password_hash = hash_password(data.password)

    session, access_token, refresh_token, csrf_token = create_user_session(
        db,
        user,
        ip_address=client_ip,
        user_agent=user_agent,
    )
    set_session_cookies(
        response,
        request,
        access_token=access_token,
        refresh_token=refresh_token,
        csrf_token=csrf_token,
    )
    response.headers["Cache-Control"] = "no-store"

    db.add(
        AuthLoginAttempt(
            ip_address=client_ip,
            email_hash=email_hash,
            user_id=user.id,
            succeeded=True,
            reason="ok",
        )
    )
    db.add(
        AuditLog(
            user_id=user.id,
            action="auth.login_succeeded",
            entity_type="authentication",
            entity_id=user.id,
            details={
                "ip_address": client_ip,
                "session_id": session.id,
                "mfa_verified": bool(user.mfa_enabled),
                "used_recovery_code": used_recovery_code,
            },
        )
    )
    db.commit()
    return {
        "access_token": access_token,
        "token_type": "bearer",
        "expires_in": int(settings.access_token_minutes) * 60,
        "user": public_user(user),
    }


@router.post("/mfa/setup")
def mfa_setup(
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
):
    if user.mfa_enabled:
        raise HTTPException(
            status_code=409,
            detail="MFA is already enabled on this account. Disable MFA before re-enrolling.",
        )
    secret_b32 = generate_totp_secret()
    user.mfa_secret_encrypted = encrypt_mfa_secret(secret_b32)
    user.mfa_enabled = False
    user.mfa_recovery_codes_json = []
    db.add(
        AuditLog(
            user_id=user.id,
            action="auth.mfa_setup_initiated",
            entity_type="user",
            entity_id=user.id,
            details={"ip_address": _extract_client_ip(request)},
        )
    )
    db.commit()
    return {
        "secret": secret_b32,
        "provisioning_uri": totp_provisioning_uri(secret_b32, email=user.email, issuer=settings.app_name),
        "issuer": settings.app_name,
        "mfa_enabled": False,
    }


@router.post("/mfa/enable")
def mfa_enable(
    data: MfaEnableInput,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
):
    if user.mfa_enabled:
        raise HTTPException(status_code=409, detail="MFA is already enabled on this account.")
    secret_b32 = decrypt_mfa_secret(user.mfa_secret_encrypted)
    if not secret_b32:
        raise HTTPException(status_code=400, detail="Run MFA setup before enabling MFA.")
    if not verify_totp_code(secret_b32, data.code):
        raise HTTPException(status_code=400, detail="Invalid TOTP verification code.")

    plain_codes, hashed_codes = generate_recovery_codes(count=8)
    user.mfa_enabled = True
    user.mfa_recovery_codes_json = hashed_codes
    db.add(
        AuditLog(
            user_id=user.id,
            action="auth.mfa_enabled",
            entity_type="user",
            entity_id=user.id,
            details={"ip_address": _extract_client_ip(request), "recovery_codes_issued": len(plain_codes)},
        )
    )
    db.commit()
    return {
        "mfa_enabled": True,
        "recovery_codes": plain_codes,
    }


@router.post("/mfa/disable")
def mfa_disable(
    data: MfaDisableInput,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
):
    if not user.mfa_enabled:
        raise HTTPException(status_code=400, detail="MFA is not currently enabled.")
    if not verify_password(data.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Invalid password.")

    secret_b32 = decrypt_mfa_secret(user.mfa_secret_encrypted)
    verified = False
    if data.code and secret_b32:
        verified = verify_totp_code(secret_b32, data.code)
    if not verified and data.recovery_code:
        matched, _ = consume_recovery_code(
            data.recovery_code,
            list(user.mfa_recovery_codes_json or []),
        )
        verified = matched
    if not verified:
        raise HTTPException(status_code=401, detail="A valid TOTP or recovery code is required to disable MFA.")

    user.mfa_enabled = False
    user.mfa_secret_encrypted = None
    user.mfa_recovery_codes_json = []
    db.add(
        AuditLog(
            user_id=user.id,
            action="auth.mfa_disabled",
            entity_type="user",
            entity_id=user.id,
            details={"ip_address": _extract_client_ip(request)},
        )
    )
    db.commit()
    return {"mfa_enabled": False}


@router.post("/refresh")
def refresh_session(
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
):
    """Rotate HttpOnly refresh session cookie and issue a fresh short-TTL access cookie."""
    validate_cookie_csrf(request)
    raw_refresh = (request.cookies.get(settings.refresh_cookie_name) or "").strip()
    if not raw_refresh:
        clear_session_cookies(response, request)
        raise HTTPException(status_code=401, detail="Refresh session cookie is required.")

    rotated = rotate_refresh_session(
        db,
        raw_refresh,
        ip_address=_extract_client_ip(request),
        user_agent=request.headers.get("user-agent"),
    )
    if rotated is None:
        clear_session_cookies(response, request)
        raise HTTPException(status_code=401, detail="Session expired or revoked. Please sign in again.")

    user, new_session, access_token, new_refresh, new_csrf = rotated
    db.add(
        AuditLog(
            user_id=user.id,
            action="auth.session_refreshed",
            entity_type="authentication",
            entity_id=new_session.id,
            details={"ip_address": _extract_client_ip(request)},
        )
    )
    db.commit()

    set_session_cookies(
        response,
        request,
        access_token=access_token,
        refresh_token=new_refresh,
        csrf_token=new_csrf,
    )
    response.headers["Cache-Control"] = "no-store"
    return {
        "ok": True,
        "expires_in": int(settings.access_token_minutes) * 60,
        "user": public_user(user),
    }


@router.post("/media-ticket")
def issue_media_ticket(
    data: MediaTicketInput,
    response: Response,
    db: Session = Depends(get_db),
    auth: tuple[User, UserSession] = Depends(current_user_and_session),
):
    """Mint a 60-second single-use ticket bound strictly to one media/WebSocket resource."""
    user, session = auth
    raw_ticket, ttl = create_media_ticket(
        db,
        user,
        session,
        resource_type=data.resource_type,
        resource_id=data.resource_id,
    )
    response.headers["Cache-Control"] = "no-store"
    return {
        "ticket": raw_ticket,
        "expires_in": ttl,
        "resource_type": data.resource_type,
        "resource_id": data.resource_id,
    }


@router.post("/logout")
def logout(
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
    auth: tuple[User, UserSession] = Depends(current_user_and_session),
):
    """Immediately revoke the current server-backed session and clear HttpOnly cookies."""
    user, session = auth
    revoke_session(db, session, reason="logout")
    db.add(
        AuditLog(
            user_id=user.id,
            action="auth.logout",
            entity_type="authentication",
            entity_id=session.id,
            details={"ip_address": _extract_client_ip(request)},
        )
    )
    db.commit()
    live_connection_registry.disconnect_session(
        session.id,
        reason="logout",
        code=4401,
    )
    clear_session_cookies(response, request)
    response.headers["Cache-Control"] = "no-store"
    return {"ok": True, "revoked": True, "message": "Session revoked on the server."}


@router.post("/logout-all")
def logout_all(
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
    auth: tuple[User, UserSession] = Depends(current_user_and_session),
):
    """Revoke every active session for the signed-in user across all devices."""
    user, _ = auth
    revoked_count = revoke_all_user_sessions(
        db,
        user,
        reason="logout_all",
        bump_token_version=True,
    )
    db.add(
        AuditLog(
            user_id=user.id,
            action="auth.logout_all",
            entity_type="authentication",
            entity_id=user.id,
            details={"ip_address": _extract_client_ip(request), "revoked_sessions": revoked_count},
        )
    )
    db.commit()
    live_connection_registry.disconnect_user(
        user.id,
        reason="logout_all",
        code=4401,
    )
    clear_session_cookies(response, request)
    response.headers["Cache-Control"] = "no-store"
    return {"ok": True, "revoked_sessions": revoked_count}


@router.get("/me")
def me(user: User = Depends(current_user)):
    return public_user(user)
