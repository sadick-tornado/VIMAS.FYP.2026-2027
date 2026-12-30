"""Server-backed revocable sessions, HttpOnly cookies, CSRF guard, and 60s single-use media tickets (VIMAS-AUD-SEC-010)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hmac
from urllib.parse import urlparse

from fastapi import HTTPException, Request, Response, WebSocket
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.security import (
    create_access_token,
    decode_access_token,
    generate_opaque_token,
    hash_opaque_token,
)
from app.database.models import MediaTicket, User, UserSession, utcnow
from app.services.live_revocation import live_connection_registry


@dataclass
class LivePrincipal:
    """Resolved DB-backed principal for live WebSocket and MJPEG endpoints (VIMAS-AUD-SEC-011)."""

    user: User
    user_id: str
    session_id: str | None
    token_version: int
    role: str
    can_read_full_plate: bool
    is_admin: bool


def _build_live_principal(user: User, session_id: str | None) -> LivePrincipal:
    from app.core.permissions import has_permission

    role = str(user.role or "")
    return LivePrincipal(
        user=user,
        user_id=str(user.id),
        session_id=str(session_id) if session_id else None,
        token_version=int(user.token_version or 1),
        role=role,
        can_read_full_plate=has_permission(user, "vehicles.read_full"),
        is_admin=role == "admin",
    )


def is_live_principal_active(
    db: Session,
    *,
    user_id: str,
    session_id: str | None,
    token_version: int,
) -> bool:
    """Re-verify User.is_active, token_version, and UserSession status against the DB."""
    user = db.get(User, user_id)
    if user is None or not user.is_active:
        return False
    if int(user.token_version or 1) != int(token_version):
        return False
    if session_id is not None:
        session = db.get(UserSession, session_id)
        if (
            session is None
            or session.user_id != user.id
            or session.revoked_at is not None
            or _as_utc(session.expires_at) <= utcnow()
            or int(session.token_version) != int(token_version)
        ):
            return False
    return True

MEDIA_TICKET_RESOURCE_TYPES = frozenset(
    {
        "evidence_asset",
        "event_evidence",
        "monitoring_stream",
        "camera_preview",
        "analysis_media",
        "websocket",
    }
)

_SAFE_HTTP_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _should_use_secure_cookies(request: Request | None = None) -> bool:
    if settings.session_cookie_secure is not None:
        return bool(settings.session_cookie_secure)
    if settings.environment == "production":
        return True
    if request is not None:
        scheme = request.headers.get("x-forwarded-proto") or request.url.scheme
        return str(scheme).lower() == "https"
    return False


def _origin_matches_allowed(origin: str, request_host: str | None) -> bool:
    cleaned = (origin or "").strip().rstrip("/")
    if not cleaned:
        return True
    allowed = {o.strip().rstrip("/") for o in settings.cors_origin_list}
    if cleaned in allowed:
        return True
    if request_host:
        parsed = urlparse(cleaned)
        if parsed.netloc and parsed.netloc.lower() == request_host.lower():
            return True
    return False


def create_user_session(
    db: Session,
    user: User,
    *,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> tuple[UserSession, str, str, str]:
    """Create a persistent UserSession and mint a short-TTL RFC 7519 access token + refresh + CSRF tokens."""
    now = utcnow()
    refresh_raw = generate_opaque_token(32)
    csrf_token = generate_opaque_token(24)
    refresh_minutes = max(int(settings.access_token_minutes), int(settings.refresh_token_minutes))
    session = UserSession(
        user_id=user.id,
        token_hash=hash_opaque_token(refresh_raw),
        token_version=int(user.token_version or 1),
        created_at=now,
        expires_at=now + timedelta(minutes=refresh_minutes),
        last_seen_at=now,
        ip_address=(ip_address or "")[:64] or None,
        user_agent=(user_agent or "")[:256] or None,
    )
    db.add(session)
    db.flush()
    access_token = create_access_token(
        user.id,
        expires_minutes=settings.access_token_minutes,
        session_id=session.id,
        token_version=int(user.token_version or 1),
    )
    return session, access_token, refresh_raw, csrf_token


def set_session_cookies(
    response: Response,
    request: Request | None,
    *,
    access_token: str,
    refresh_token: str,
    csrf_token: str,
) -> None:
    """Attach HttpOnly; SameSite=Strict session/refresh cookies and SameSite=Strict CSRF cookie."""
    secure = _should_use_secure_cookies(request)
    access_max_age = max(60, int(settings.access_token_minutes) * 60)
    refresh_max_age = max(access_max_age, int(settings.refresh_token_minutes) * 60)

    response.set_cookie(
        key=settings.session_cookie_name,
        value=access_token,
        max_age=access_max_age,
        httponly=True,
        secure=secure,
        samesite="strict",
        path="/",
    )
    response.set_cookie(
        key=settings.refresh_cookie_name,
        value=refresh_token,
        max_age=refresh_max_age,
        httponly=True,
        secure=secure,
        samesite="strict",
        path="/api/auth",
    )
    response.set_cookie(
        key=settings.csrf_cookie_name,
        value=csrf_token,
        max_age=refresh_max_age,
        httponly=False,
        secure=secure,
        samesite="strict",
        path="/",
    )


def clear_session_cookies(response: Response, request: Request | None = None) -> None:
    """Expire all authentication and CSRF cookies on the client."""
    secure = _should_use_secure_cookies(request)
    response.delete_cookie(
        key=settings.session_cookie_name,
        path="/",
        httponly=True,
        secure=secure,
        samesite="strict",
    )
    response.delete_cookie(
        key=settings.refresh_cookie_name,
        path="/api/auth",
        httponly=True,
        secure=secure,
        samesite="strict",
    )
    response.delete_cookie(
        key=settings.csrf_cookie_name,
        path="/",
        httponly=False,
        secure=secure,
        samesite="strict",
    )


def resolve_authenticated_session(
    db: Session,
    raw_token: str,
) -> tuple[User, UserSession] | None:
    """Validate an RFC 7519 access token against DB user_sessions, token_version, and User.is_active."""
    claims = decode_access_token(raw_token)
    if claims is None:
        return None
    user = db.get(User, claims["sub"])
    if user is None or not user.is_active:
        return None
    if int(claims["ver"]) != int(user.token_version or 1):
        return None

    session = db.get(UserSession, claims["jti"])
    if session is None or session.user_id != user.id:
        return None
    if session.revoked_at is not None:
        return None
    if int(session.token_version) != int(user.token_version or 1):
        return None

    now = utcnow()
    if _as_utc(session.expires_at) <= now:
        return None

    return user, session


def revoke_session(db: Session, session: UserSession, *, reason: str = "logout") -> None:
    """Immediately revoke a single server session and invalidate its unconsumed media tickets."""
    now = utcnow()
    if session.revoked_at is None:
        session.revoked_at = now
        session.revoked_reason = reason[:64]
    db.execute(
        update(MediaTicket)
        .where(
            MediaTicket.session_id == session.id,
            MediaTicket.consumed_at.is_(None),
        )
        .values(consumed_at=now)
    )


def revoke_all_user_sessions(
    db: Session,
    user: User,
    *,
    reason: str = "revoked",
    bump_token_version: bool = True,
) -> int:
    """Revoke every active session and ticket for a user (logout-all, password reset, role change, deactivation)."""
    now = utcnow()
    if bump_token_version:
        user.token_version = int(user.token_version or 1) + 1
    res = db.execute(
        update(UserSession)
        .where(
            UserSession.user_id == user.id,
            UserSession.revoked_at.is_(None),
        )
        .values(revoked_at=now, revoked_reason=reason[:64])
    )
    db.execute(
        update(MediaTicket)
        .where(
            MediaTicket.user_id == user.id,
            MediaTicket.consumed_at.is_(None),
        )
        .values(consumed_at=now)
    )
    return res.rowcount or 0


def rotate_refresh_session(
    db: Session,
    refresh_token: str,
    *,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> tuple[User, UserSession, str, str, str] | None:
    """Rotate a server-backed refresh session; revoke all user sessions if token replay is detected."""
    if not refresh_token:
        return None
    token_hash = hash_opaque_token(refresh_token)
    session = db.scalar(select(UserSession).where(UserSession.token_hash == token_hash))
    if session is None:
        return None

    user = db.get(User, session.user_id)
    if user is None or not user.is_active:
        return None

    # Replay detection: a previously rotated/revoked refresh token was presented again.
    if session.revoked_at is not None:
        revoke_all_user_sessions(db, user, reason="refresh_reuse_detected", bump_token_version=True)
        db.commit()
        live_connection_registry.disconnect_user(
            user.id,
            reason="Refresh token reuse detected",
            code=4401,
        )
        return None

    now = utcnow()
    if _as_utc(session.expires_at) <= now or int(session.token_version) != int(user.token_version or 1):
        revoke_session(db, session, reason="expired_or_version_mismatch")
        db.commit()
        return None

    revoke_session(db, session, reason="rotated")
    new_session, access_token, new_refresh, new_csrf = create_user_session(
        db,
        user,
        ip_address=ip_address,
        user_agent=user_agent,
    )
    return user, new_session, access_token, new_refresh, new_csrf


def validate_cookie_csrf(request: Request) -> None:
    """Enforce double-submit CSRF token and Origin validation on cookie-authenticated mutations."""
    if request.method.upper() in _SAFE_HTTP_METHODS:
        return
    origin = request.headers.get("origin")
    if origin and not _origin_matches_allowed(origin, request.headers.get("host")):
        raise HTTPException(status_code=403, detail="Cross-origin request rejected.")

    cookie_csrf = (request.cookies.get(settings.csrf_cookie_name) or "").strip()
    header_csrf = (request.headers.get("x-csrf-token") or "").strip()
    if not cookie_csrf or not header_csrf or not hmac.compare_digest(cookie_csrf, header_csrf):
        raise HTTPException(
            status_code=403,
            detail="Missing or invalid CSRF token for cookie-authenticated request.",
        )


def extract_request_auth(
    request: Request,
    db: Session,
    *,
    bearer_token: str | None = None,
    enforce_csrf: bool = True,
) -> tuple[User, UserSession]:
    """Authenticate an HTTP request via Authorization Bearer header OR HttpOnly session cookie."""
    raw_bearer = (bearer_token or "").strip()
    if not raw_bearer:
        auth_header = request.headers.get("authorization", "")
        if auth_header.lower().startswith("bearer "):
            raw_bearer = auth_header[7:].strip()

    if raw_bearer:
        resolved = resolve_authenticated_session(db, raw_bearer)
        if resolved is None:
            raise HTTPException(status_code=401, detail="Invalid, expired, or revoked access token.")
        return resolved

    cookie_token = (request.cookies.get(settings.session_cookie_name) or "").strip()
    if cookie_token:
        if enforce_csrf:
            validate_cookie_csrf(request)
        resolved = resolve_authenticated_session(db, cookie_token)
        if resolved is None:
            raise HTTPException(status_code=401, detail="Invalid, expired, or revoked session.")
        return resolved

    raise HTTPException(status_code=401, detail="Authentication required")


def create_media_ticket(
    db: Session,
    user: User,
    session: UserSession | None,
    *,
    resource_type: str,
    resource_id: str,
) -> tuple[str, int]:
    """Mint a 60-second single-use ticket bound strictly to (user_id, resource_type, resource_id)."""
    if resource_type not in MEDIA_TICKET_RESOURCE_TYPES:
        raise HTTPException(status_code=422, detail=f"Unsupported media ticket resource_type '{resource_type}'.")
    clean_id = (resource_id or "").strip()
    if not clean_id or len(clean_id) > 128:
        raise HTTPException(status_code=422, detail="resource_id must be between 1 and 128 characters.")

    ttl = max(5, min(300, int(settings.media_ticket_ttl_seconds)))
    raw_ticket = generate_opaque_token(32)
    now = utcnow()
    row = MediaTicket(
        ticket_hash=hash_opaque_token(raw_ticket),
        user_id=user.id,
        session_id=session.id if session is not None else None,
        resource_type=resource_type,
        resource_id=clean_id,
        expires_at=now + timedelta(seconds=ttl),
        created_at=now,
    )
    db.add(row)
    db.commit()
    return raw_ticket, ttl


def consume_media_ticket_principal(
    db: Session,
    raw_ticket: str,
    *,
    expected_resource_type: str,
    expected_resource_id: str,
) -> LivePrincipal:
    """Validate and atomically consume a single-use resource-bound ticket, returning LivePrincipal."""
    cleaned = (raw_ticket or "").strip()
    if not cleaned:
        raise HTTPException(status_code=401, detail="Authentication or media ticket required.")

    ticket = db.scalar(
        select(MediaTicket).where(MediaTicket.ticket_hash == hash_opaque_token(cleaned))
    )
    now = utcnow()
    if ticket is None or ticket.consumed_at is not None or _as_utc(ticket.expires_at) <= now:
        raise HTTPException(status_code=401, detail="Invalid, expired, or already-used media ticket.")

    user = db.get(User, ticket.user_id)
    if user is None or not user.is_active:
        raise HTTPException(status_code=401, detail="Account is inactive or unavailable.")

    if ticket.session_id is not None:
        parent_session = db.get(UserSession, ticket.session_id)
        if (
            parent_session is None
            or parent_session.revoked_at is not None
            or _as_utc(parent_session.expires_at) <= now
            or int(parent_session.token_version) != int(user.token_version or 1)
        ):
            raise HTTPException(status_code=401, detail="Parent session has been revoked or expired.")

    if (
        ticket.resource_type != expected_resource_type
        or ticket.resource_id != expected_resource_id
    ):
        raise HTTPException(
            status_code=403,
            detail="Media ticket is not valid for the requested resource.",
        )

    # Atomic single-use consumption (race-safe even under concurrent requests).
    updated = db.execute(
        update(MediaTicket)
        .where(
            MediaTicket.id == ticket.id,
            MediaTicket.consumed_at.is_(None),
        )
        .values(consumed_at=now)
    )
    db.commit()
    if (updated.rowcount or 0) != 1:
        raise HTTPException(status_code=401, detail="Media ticket has already been consumed.")
    return _build_live_principal(user, ticket.session_id)


def consume_media_ticket(
    db: Session,
    raw_ticket: str,
    *,
    expected_resource_type: str,
    expected_resource_id: str,
) -> User:
    """Validate and atomically consume a single-use resource-bound media/WS ticket."""
    return consume_media_ticket_principal(
        db,
        raw_ticket,
        expected_resource_type=expected_resource_type,
        expected_resource_id=expected_resource_id,
    ).user


def authenticate_live_principal(
    request: Request,
    db: Session,
    *,
    resource_type: str,
    resource_id: str,
    ticket: str = "",
) -> LivePrincipal:
    """Authenticate media/stream endpoints via Bearer, HttpOnly cookie, or single-use ?ticket=.

    Verifies active DB user + unrevoked UserSession + token_version and unconditionally
    rejects query-string access tokens (?token=) (VIMAS-AUD-SEC-010 & SEC-011).
    """
    if "token" in request.query_params and (request.query_params.get("token") or "").strip():
        raise HTTPException(
            status_code=401,
            detail=(
                "Query-string access tokens (?token=) are disabled for security. "
                "Use HttpOnly session cookies, Authorization header, or a 60s single-use ?ticket=."
            ),
        )

    auth_header = request.headers.get("authorization", "")
    if auth_header.lower().startswith("bearer "):
        resolved = resolve_authenticated_session(db, auth_header[7:].strip())
        if resolved is None:
            raise HTTPException(status_code=401, detail="Invalid, expired, or revoked access token.")
        return _build_live_principal(resolved[0], resolved[1].id)

    cookie_token = (request.cookies.get(settings.session_cookie_name) or "").strip()
    if cookie_token:
        resolved = resolve_authenticated_session(db, cookie_token)
        if resolved is None:
            raise HTTPException(status_code=401, detail="Invalid, expired, or revoked session.")
        return _build_live_principal(resolved[0], resolved[1].id)

    clean_ticket = (ticket or request.query_params.get("ticket") or "").strip()
    if clean_ticket:
        return consume_media_ticket_principal(
            db,
            clean_ticket,
            expected_resource_type=resource_type,
            expected_resource_id=resource_id,
        )

    raise HTTPException(status_code=401, detail="Authentication or media ticket is required.")


def authenticate_media_request(
    request: Request,
    db: Session,
    *,
    resource_type: str,
    resource_id: str,
    ticket: str = "",
) -> User:
    """Authenticate media/stream endpoints and return the verified active User."""
    return authenticate_live_principal(
        request,
        db,
        resource_type=resource_type,
        resource_id=resource_id,
        ticket=ticket,
    ).user


def authenticate_websocket_principal(
    websocket: WebSocket,
    db: Session,
) -> tuple[LivePrincipal | None, str, int]:
    """Authenticate /api/ws returning (LivePrincipal | None, reason, close_code).

    Policy violations (?token=, disallowed Origin) return WS 1008;
    authentication/session/deactivation failures return WS 4401 (VIMAS-AUD-SEC-011).
    """
    if "token" in websocket.query_params and (websocket.query_params.get("token") or "").strip():
        return None, "Query-string access tokens (?token=) are disabled", 1008

    origin = websocket.headers.get("origin")
    if origin and not _origin_matches_allowed(origin, websocket.headers.get("host")):
        return None, "WebSocket origin not allowed", 1008

    auth_header = websocket.headers.get("authorization", "")
    if auth_header.lower().startswith("bearer "):
        resolved = resolve_authenticated_session(db, auth_header[7:].strip())
        if resolved is None:
            return None, "Invalid, expired, or revoked access token", 4401
        return _build_live_principal(resolved[0], resolved[1].id), "ok", 1000

    cookie_token = (websocket.cookies.get(settings.session_cookie_name) or "").strip()
    if cookie_token:
        resolved = resolve_authenticated_session(db, cookie_token)
        if resolved is None:
            return None, "Invalid, expired, or revoked session", 4401
        return _build_live_principal(resolved[0], resolved[1].id), "ok", 1000

    ticket = (websocket.query_params.get("ticket") or "").strip()
    if ticket:
        try:
            principal = consume_media_ticket_principal(
                db,
                ticket,
                expected_resource_type="websocket",
                expected_resource_id="live",
            )
            return principal, "ok", 1000
        except HTTPException as exc:
            return None, str(exc.detail), 4401

    return None, "Valid session cookie, bearer token, or websocket ticket required", 4401


def authenticate_websocket_connection(
    websocket: WebSocket,
    db: Session,
) -> tuple[User | None, str]:
    """Backward-compatible wrapper returning (User | None, reason)."""
    principal, reason, _ = authenticate_websocket_principal(websocket, db)
    return (principal.user if principal is not None else None), reason
