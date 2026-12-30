"""VIMAS FastAPI application entrypoint."""

import asyncio
from contextlib import asynccontextmanager
import logging
import os
from pathlib import Path
import threading
from sqlalchemy import func, select

from fastapi import (
    FastAPI,
    HTTPException,
    Request,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.docs import get_redoc_html, get_swagger_ui_html
from fastapi.responses import FileResponse, JSONResponse

from app.api.routes import (
    analysis,
    analytics,
    auth,
    cameras,
    cases,
    connectivity,
    events,
    health_monitoring,
    models,
    monitoring,
    observations,
    reports,
    rules,
    search,
    security,
    sites,
    system,
    tracks,
    vehicles,
    wall,
)

from app.core.config import check_env_file_permissions, settings
from app.core.log_redaction import install_log_redaction_filters
from app.core.permissions import has_permission
from app.core.security import read_access_token
from app.database.models import AuditLog, User
from app.database.session import SessionLocal, engine
from app.services.ai.offline_env import apply_offline_telemetry_env
from app.services.auth_sessions import (
    authenticate_websocket_principal,
    extract_request_auth,
    is_live_principal_active,
)
from app.services.live_revocation import live_connection_registry
from app.services.vehicles.privacy import redact_ws_payload_for_user

from app.services.analysis.jobs import analysis_manager
from app.services.analytics.service import live_spatial_analytics
from app.services.connectivity.nvr import recording_retrieval_manager
from app.services.connectivity.ptz import manual_ptz_controller
from app.services.connectivity.rtsp import stream_session_manager
from app.services.health_monitoring.worker import health_monitor_worker
from app.services.retention_worker import retention_worker
from app.services.ai.vehicle_runtime import vehicle_intelligence_session
from app.services.monitoring.manager import monitoring_service
from app.services.security_logs import (
    prune_expired_security_logs,
    prune_expired_vehicle_sightings,
    record_system_error,
)


# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------

logging.basicConfig(
    level=logging.INFO,
    format=(
        "%(asctime)s "
        "%(levelname)s "
        "%(name)s "
        "%(message)s"
    ),
)

logger = logging.getLogger("vimas")
install_log_redaction_filters()


# ---------------------------------------------------------------------------
# WebSocket connection manager
# ---------------------------------------------------------------------------

class WebSocketHub:
    """In-process role-aware WebSocket broadcaster with instant revocation (PRV-001 & SEC-011)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.connections: set[WebSocket] = set()
        self._client_meta: dict[WebSocket, dict[str, object]] = {}

    async def connect(
        self,
        websocket: WebSocket,
        *,
        user_id: str | None = None,
        session_id: str | None = None,
        token_version: int = 1,
        role: str | None = None,
        can_read_full_plate: bool = False,
        is_admin: bool = False,
    ) -> asyncio.Event:
        await websocket.accept()
        loop = asyncio.get_running_loop()
        revoke_event = asyncio.Event()
        with self._lock:
            self.connections.add(websocket)
            self._client_meta[websocket] = {
                "user_id": str(user_id) if user_id else None,
                "session_id": str(session_id) if session_id else None,
                "token_version": int(token_version),
                "role": role,
                "can_read_full_plate": bool(can_read_full_plate),
                "is_admin": bool(is_admin),
                "loop": loop,
                "revoke_event": revoke_event,
                "revoke_code": 4401,
                "revoke_reason": "Session revoked",
            }
        return revoke_event

    def disconnect(self, websocket: WebSocket) -> None:
        with self._lock:
            self.connections.discard(websocket)
            self._client_meta.pop(websocket, None)

    def get_revoke_info(self, websocket: WebSocket) -> tuple[int, str]:
        with self._lock:
            meta = self._client_meta.get(websocket) or {}
            return (
                int(meta.get("revoke_code", 4401)),
                str(meta.get("revoke_reason", "Session revoked")),
            )

    def _signal_revoke(
        self,
        targets: list[tuple[WebSocket, dict[str, object]]],
        *,
        code: int,
        reason: str,
    ) -> int:
        signaled = 0
        for _, meta in targets:
            meta["revoke_code"] = int(code)
            meta["revoke_reason"] = reason
            loop = meta.get("loop")
            event = meta.get("revoke_event")
            if isinstance(loop, asyncio.AbstractEventLoop) and isinstance(event, asyncio.Event):
                try:
                    if not loop.is_closed():
                        loop.call_soon_threadsafe(event.set)
                        signaled += 1
                except RuntimeError:
                    pass
        return signaled

    def disconnect_user(
        self,
        user_id: str,
        code: int = 4401,
        reason: str = "Account deactivated or session revoked",
    ) -> int:
        """Thread-safely signal all open WebSockets for ``user_id`` to close immediately."""
        target = str(user_id)
        with self._lock:
            matched = [
                (ws, meta)
                for ws, meta in self._client_meta.items()
                if meta.get("user_id") == target
            ]
        return self._signal_revoke(matched, code=code, reason=reason)

    def disconnect_session(
        self,
        session_id: str,
        code: int = 4401,
        reason: str = "Session revoked",
    ) -> int:
        """Thread-safely signal all open WebSockets bound to ``session_id`` to close immediately."""
        target = str(session_id)
        with self._lock:
            matched = [
                (ws, meta)
                for ws, meta in self._client_meta.items()
                if meta.get("session_id") == target
            ]
        return self._signal_revoke(matched, code=code, reason=reason)

    async def broadcast(self, payload: dict) -> None:
        """Send role-redacted messages to connected clients and discard stale sockets."""
        stale_connections: list[WebSocket] = []

        with self._lock:
            snapshot = [(ws, dict(self._client_meta.get(ws) or {})) for ws in list(self.connections)]

        for websocket, meta in snapshot:
            deliverable = redact_ws_payload_for_user(
                payload,
                can_full_plate=bool(meta.get("can_read_full_plate", False)),
                viewer_user_id=meta.get("user_id") if isinstance(meta.get("user_id"), str) else None,
                is_admin=bool(meta.get("is_admin", False)),
            )
            if deliverable is None:
                continue
            try:
                await websocket.send_json(deliverable)
            except Exception:
                stale_connections.append(websocket)

        for websocket in stale_connections:
            self.disconnect(websocket)


hub = WebSocketHub()
live_connection_registry.register_ws_hooks(
    disconnect_user=hub.disconnect_user,
    disconnect_session=hub.disconnect_session,
)


# ---------------------------------------------------------------------------
# Application lifespan
# ---------------------------------------------------------------------------

@asynccontextmanager
async def lifespan(app: FastAPI):
    """Initialize persistent services and cleanly shut them down."""

    logger.info("Starting VIMAS API")

    # PRV-004: disable ML framework telemetry & runtime hub downloads across backend and workers.
    apply_offline_telemetry_env(allow_downloads=settings.allow_runtime_model_downloads)

    # SEC-015: verify POSIX .env file permissions (fail closed in production if group/world-readable).
    if os.getenv("VIMAS_TESTING") != "1":
        env_ok, _env_mode, env_msg = check_env_file_permissions()
        if not env_ok and env_msg:
            logger.warning("%s", env_msg)

    # Create required storage directories.
    storage_directories = (
        settings.storage_dir,
        settings.models_dir,
        settings.storage_dir / "recordings",
        settings.storage_dir / "snapshots",
        settings.storage_dir / "uploads",
        settings.storage_dir / "logs",
    )

    for directory in storage_directories:
        Path(directory).mkdir(
            parents=True,
            exist_ok=True,
        )

    # Verify database connectivity.
    try:
        with engine.connect() as connection:
            connection.exec_driver_sql("SELECT 1")

        logger.info("Database connection verified")

    except Exception as exc:
        logger.exception(
            "Database connection failed during startup"
        )

        raise RuntimeError(
            "VIMAS could not connect to the database. "
            "Verify DATABASE_URL, PostgreSQL availability "
            "and database credentials."
        ) from exc

    try:
        deleted_audit, deleted_system = prune_expired_security_logs()
        if deleted_audit or deleted_system:
            logger.info(
                "Expired security logs removed: audit=%s system=%s",
                deleted_audit,
                deleted_system,
            )
    except Exception:
        logger.exception("Could not prune expired security logs")

    try:
        deleted_sightings = prune_expired_vehicle_sightings()
        if deleted_sightings:
            logger.info(
                "Expired vehicle sightings removed: count=%s",
                deleted_sightings,
            )
    except Exception:
        logger.exception("Could not prune expired vehicle sightings")

    # SEC-009: When starting against an empty user table outside pytest without an
    # explicit VIMAS_BOOTSTRAP_TOKEN, provision a one-time mode-0600 bootstrap token file
    # and log ONLY its path (never the secret value).
    if os.getenv("VIMAS_TESTING") != "1" and not (settings.bootstrap_token or "").strip():
        try:
            with SessionLocal() as _boot_db:
                user_count = _boot_db.scalar(select(func.count()).select_from(User)) or 0
            if user_count == 0:
                token_path = auth.ensure_bootstrap_token_file()
                logger.warning(
                    "Initial administrator setup required. Read the one-time bootstrap token "
                    "from %s (mode 0600) and supply it via X-Bootstrap-Token on POST /api/auth/register.",
                    token_path,
                )
        except Exception:
            logger.exception("Could not verify initial-admin bootstrap state")

    # Do not create application tables here.
    # Schema changes are managed through Alembic migrations.
    #
    # Run `alembic upgrade head` before starting VIMAS.

    # Restore eligible analysis jobs after a backend restart.
    try:
        recovered_jobs = analysis_manager.recover_pending()

        logger.info(
            "Analysis recovery complete: %s job(s) restarted",
            recovered_jobs,
        )

    except Exception as exc:
        logger.exception(
            "Analysis job recovery failed"
        )

        raise RuntimeError(
            "VIMAS could not recover persisted analysis jobs. "
            "Check that Alembic migrations have been applied "
            "and that the video_analysis_jobs table exists."
        ) from exc

    # DB-003: Drain any committed file_deletion_outbox entries left after an earlier crash
    try:
        from app.services.storage_outbox import drain_file_deletion_outbox

        outbox_factory = getattr(app.state, "security_log_session_factory", None) or SessionLocal
        outbox_stats = drain_file_deletion_outbox(session_factory=outbox_factory)
        if outbox_stats["processed"]:
            logger.info(
                "File deletion outbox drained on startup: processed=%s deleted=%s skipped=%s failed=%s",
                outbox_stats["processed"],
                outbox_stats["deleted"],
                outbox_stats["skipped"],
                outbox_stats["failed"],
            )
    except Exception:
        logger.exception("File deletion outbox startup drain failed")

    # FNC-007: Reconcile interrupted NVR recording retrieval tasks & orphaned .mp4.part files
    try:
        nvr_factory = getattr(app.state, "security_log_session_factory", None) or SessionLocal
        nvr_rec = recording_retrieval_manager.recover_interrupted_tasks(session_factory=nvr_factory)
        if nvr_rec["failed_tasks"] or nvr_rec["removed_part_files"]:
            logger.info(
                "F03 NVR recovery complete: failed_tasks=%s removed_part_files=%s",
                nvr_rec["failed_tasks"],
                nvr_rec["removed_part_files"],
            )
    except Exception:
        logger.exception("F03 NVR interrupted-task recovery failed")

    # FNC-011: Cross-platform DB-leased F09 worker runs on BOTH PostgreSQL and SQLite (skipped only during pytest)
    if os.getenv("VIMAS_TESTING") != "1":
        try:
            started = health_monitor_worker.start(standby_failover=True)
            logger.info("F09 health monitoring worker leader_started=%s", started)
        except Exception:
            logger.exception("F09 health monitoring worker failed to start")

        # PRV-002: Cross-platform DB-leased retention scheduler enforcing dynamic retention & Legal Hold
        try:
            ret_started = retention_worker.start(standby_failover=True)
            logger.info("PRV-002 retention worker leader_started=%s", ret_started)
        except Exception:
            logger.exception("PRV-002 retention worker failed to start")

    app.state.event_loop = asyncio.get_running_loop()

    logger.info("VIMAS startup completed")

    try:
        yield

    finally:
        logger.info("Shutting down VIMAS services")

        # FNC-007: Immediately issue ONVIF PTZ Stop to any camera actively moving
        try:
            ptz_stop_res = manual_ptz_controller.stop_all_active_moves()
            if ptz_stop_res["attempted"]:
                logger.info(
                    "F03 PTZ shutdown stop: attempted=%s stopped=%s failed=%s",
                    ptz_stop_res["attempted"],
                    ptz_stop_res["stopped"],
                    ptz_stop_res["failed"],
                )
        except Exception:
            logger.exception("F03 PTZ shutdown stop_all_active_moves failed")

        try:
            monitoring_service.shutdown()
        except Exception:
            logger.exception(
                "Monitoring service shutdown failed"
            )
        app.state.event_loop = None

        try:
            live_spatial_analytics.clear_all()
        except Exception:
            logger.exception(
                "F05 spatial analytics shutdown cleanup failed"
            )

        try:
            shutdown_ms = health_monitor_worker.stop(timeout=3.0)
            logger.info("F09 health monitoring worker stopped in %.2f ms", shutdown_ms)
        except Exception:
            logger.exception("F09 health monitoring worker shutdown failed")

        try:
            retention_worker.stop(timeout=3.0)
        except Exception:
            logger.exception("PRV-002 retention worker shutdown failed")

        try:
            stream_session_manager.stop_all()
        except Exception:
            logger.exception(
                "Stream session manager shutdown failed"
            )

        try:
            nvr_cancelled = recording_retrieval_manager.shutdown(timeout=5.0)
            if nvr_cancelled:
                logger.info("F03 NVR retrieval shutdown cancelled %s active task(s)", nvr_cancelled)
        except Exception:
            logger.exception(
                "F03 NVR retrieval manager shutdown failed"
            )

        try:
            analysis_manager.shutdown()
        except Exception:
            logger.exception(
                "Analysis manager shutdown failed"
            )

        try:
            vehicle_intelligence_session.unload()
        except Exception:
            logger.exception(
                "Vehicle intelligence worker shutdown failed"
            )

        try:
            engine.dispose()
        except Exception:
            logger.exception(
                "Database engine shutdown failed"
            )

        logger.info("VIMAS shutdown completed")


# ---------------------------------------------------------------------------
# FastAPI application
# ---------------------------------------------------------------------------

app = FastAPI(
    title="VIMAS API",
    version="1.0.0",
    description=(
        "Local Vision-Based Intelligent Monitoring "
        "and Alert System"
    ),
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
    lifespan=lifespan,
)
app.state.security_log_session_factory = SessionLocal


# ---------------------------------------------------------------------------
# HTTP Security Headers Middleware (SEC-015: strict CSP + defense-in-depth headers)
# ---------------------------------------------------------------------------

_STRICT_CSP_HEADER = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob:; "
    "media-src 'self' blob:; "
    "connect-src 'self' ws: wss:; "
    "font-src 'self' data:; "
    "object-src 'none'; "
    "frame-ancestors 'none'; "
    "base-uri 'self'; "
    "form-action 'self'"
)

_SECURITY_RESPONSE_HEADERS: tuple[tuple[bytes, bytes], ...] = (
    (b"content-security-policy", _STRICT_CSP_HEADER.encode("ascii")),
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"no-referrer"),
    (b"permissions-policy", b"camera=(), microphone=(), geolocation=()"),
    (b"cross-origin-opener-policy", b"same-origin"),
    (b"x-permitted-cross-domain-policies", b"none"),
)


class SecurityHeadersMiddleware:
    """Attach OWASP ASVS HTTP defense-in-depth security headers to every HTTP response."""

    def __init__(self, app_inner) -> None:
        self.app = app_inner

    async def __call__(self, scope, receive, send) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        is_https = str(scope.get("scheme") or "").lower() == "https"

        async def send_with_security_headers(message):
            if message.get("type") == "http.response.start":
                headers = list(message.get("headers") or ())
                existing_names = {k.lower() for k, _ in headers}
                for h_name, h_val in _SECURITY_RESPONSE_HEADERS:
                    if h_name not in existing_names:
                        headers.append((h_name, h_val))
                        existing_names.add(h_name)
                if is_https and b"strict-transport-security" not in existing_names:
                    headers.append(
                        (
                            b"strict-transport-security",
                            b"max-age=31536000; includeSubDomains",
                        )
                    )
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_with_security_headers)


# ---------------------------------------------------------------------------
# ASGI Multipart Charset Guard (SEC-008: blocks CVE-2026-155725 punycode DoS)
# ---------------------------------------------------------------------------

_ALLOWED_MULTIPART_CHARSETS = frozenset({"utf-8", "utf8", "us-ascii", "ascii", "latin-1", "iso-8859-1"})


class MultipartCharsetGuardMiddleware:
    """Reject non-UTF-8/ASCII multipart Content-Type charsets at the ASGI layer before body parsing."""

    def __init__(self, app_inner) -> None:
        self.app = app_inner

    async def __call__(self, scope, receive, send) -> None:
        if scope.get("type") == "http":
            content_type = ""
            for raw_k, raw_v in scope.get("headers") or ():
                if raw_k.lower() == b"content-type":
                    content_type = raw_v.decode("latin-1", errors="ignore")
                    break
            ct_lower = content_type.strip().lower()
            if ct_lower.startswith("multipart/"):
                if len(content_type) > 512:
                    resp = JSONResponse(
                        {"detail": "Multipart Content-Type header exceeds maximum allowed length."},
                        status_code=400,
                    )
                    await resp(scope, receive, send)
                    return
                for segment in content_type.split(";")[1:]:
                    if "=" not in segment:
                        continue
                    k, v = segment.split("=", 1)
                    if k.strip().lower() == "charset":
                        charset = v.strip().strip('"').strip("'").strip().lower()
                        if charset not in _ALLOWED_MULTIPART_CHARSETS:
                            resp = JSONResponse(
                                {
                                    "detail": (
                                        f"Unsupported multipart charset {charset!r}; "
                                        "only UTF-8 or ASCII is permitted."
                                    )
                                },
                                status_code=415,
                            )
                            await resp(scope, receive, send)
                            return
        await self.app(scope, receive, send)


# ---------------------------------------------------------------------------
# CORS
# ---------------------------------------------------------------------------

app.add_middleware(MultipartCharsetGuardMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.add_middleware(SecurityHeadersMiddleware)


_MIDDLEWARE_SKIP_AUDIT_PATHS = frozenset(
    {
        "/api/security/activity",
        "/api/security/logs/expired",
        "/api/auth/login",
        "/api/auth/register",
        "/api/search/events",
        "/api/search/parse",
        "/api/search/export.csv",
        "/api/reports/dashboard",
        "/api/reports/generate",
        "/api/reports/export.csv",
        "/api/tracks/search",
        "/api/tracks/stats",
        "/api/tracks/proximity",
        "/api/vehicles/sightings/search",
        "/api/vehicles/sightings/export.csv",
    }
)


@app.middleware("http")
async def capture_security_activity(request: Request, call_next):
    """Audit authenticated write actions and persist backend 5xx failures."""
    path = request.url.path
    auth_header = request.headers.get("authorization", "")
    raw_token = (
        auth_header[7:].strip()
        if auth_header.lower().startswith("bearer ")
        else ""
    )
    if not raw_token:
        raw_token = (request.cookies.get(settings.session_cookie_name) or "").strip()
    actor_id = read_access_token(raw_token) if raw_token else None
    method = request.method.upper()

    try:
        response = await call_next(request)
    except Exception as exc:
        record_system_error(
            message="Unhandled backend exception",
            source="api.request",
            user_id=actor_id,
            details={
                "method": method,
                "path": path,
                "exception_type": type(exc).__name__,
            },
            session_factory=request.app.state.security_log_session_factory,
        )
        raise

    if response.status_code >= 500:
        record_system_error(
            message="Backend request failed",
            source="api.request",
            user_id=actor_id,
            details={
                "method": method,
                "path": path,
                "status_code": response.status_code,
            },
            session_factory=request.app.state.security_log_session_factory,
        )

    if (
        method in {"POST", "PUT", "PATCH", "DELETE"}
        and path.startswith("/api/")
        and path not in _MIDDLEWARE_SKIP_AUDIT_PATHS
        and not path.startswith("/api/security/users")
    ):
        parts = path.strip("/").split("/")
        entity_type = parts[1] if len(parts) > 1 else "api"
        entity_id = next(
            (
                part
                for part in parts[2:]
                if len(part) == 36 and part.count("-") == 4
            ),
            None,
        )
        try:
            session_factory = request.app.state.security_log_session_factory
            with session_factory() as db:
                resolved_user_id: str | None = actor_id
                extra_details: dict[str, object] = {
                    "method": method,
                    "path": path,
                    "status_code": response.status_code,
                }
                # PRV-005: Guard against deleted-user FK failure dropping audit entries
                if resolved_user_id and db.get(User, resolved_user_id) is None:
                    extra_details["deleted_actor_id"] = resolved_user_id
                    resolved_user_id = None
                db.add(
                    AuditLog(
                        user_id=resolved_user_id,
                        action=f"api.{entity_type}.{method.lower()}",
                        entity_type=entity_type,
                        entity_id=entity_id,
                        details=extra_details,
                    )
                )
                db.commit()
        except Exception:
            logger.exception(
                "Could not persist API activity for %s %s",
                method,
                path,
            )

    return response


# ---------------------------------------------------------------------------
# Application state
# ---------------------------------------------------------------------------

app.state.ws_hub = hub


# ---------------------------------------------------------------------------
# API routers
# ---------------------------------------------------------------------------

api_routers = (
    auth.router,
    cameras.router,
    connectivity.router,
    models.router,
    rules.router,
    events.router,
    monitoring.router,
    analysis.router,
    observations.router,
    system.router,
    security.router,
    wall.router,
    analytics.router,
    search.router,
    reports.router,
    tracks.router,
    health_monitoring.router,
    cases.router,
    vehicles.router,
    *sites.routers,
)

for router in api_routers:
    app.include_router(router)


# ---------------------------------------------------------------------------
# Controlled OpenAPI / Swagger / ReDoc Endpoints (SEC-015)
# ---------------------------------------------------------------------------


def _authorize_openapi_access(request: Request) -> None:
    """Block unauthenticated OpenAPI/docs exposure in production (404 by default, admin-only when enabled)."""
    if str(settings.environment).strip().lower() != "production":
        return
    if not settings.enable_openapi_docs:
        raise HTTPException(status_code=404, detail="Not found")
    session_factory = getattr(request.app.state, "security_log_session_factory", SessionLocal)
    with session_factory() as db:
        user, _sess = extract_request_auth(request, db, enforce_csrf=False)
        if user.role != "admin":
            raise HTTPException(status_code=403, detail="Administrator access is required.")
        if settings.require_admin_mfa and not user.mfa_enabled:
            raise HTTPException(
                status_code=403,
                detail="Administrator MFA must be enabled before accessing administrative endpoints.",
                headers={"X-MFA-Setup-Required": "true"},
            )


@app.get("/openapi.json", include_in_schema=False)
def guarded_openapi_json(request: Request):
    _authorize_openapi_access(request)
    return JSONResponse(content=app.openapi())


@app.get("/docs", include_in_schema=False)
def guarded_swagger_docs(request: Request):
    _authorize_openapi_access(request)
    return get_swagger_ui_html(openapi_url="/openapi.json", title=f"{app.title} - Swagger UI")


@app.get("/redoc", include_in_schema=False)
def guarded_redoc_docs(request: Request):
    _authorize_openapi_access(request)
    return get_redoc_html(openapi_url="/openapi.json", title=f"{app.title} - ReDoc")


# ---------------------------------------------------------------------------
# Root & Compiled SPA Static Serving (SEC-007: eliminates Vite dev server in runtime)
# ---------------------------------------------------------------------------

_SPA_RESERVED_PREFIXES = ("api", "docs", "redoc", "openapi.json")


def _resolve_spa_dist_file(full_path: str) -> Path | None:
    """Resolve a static file strictly inside ``settings.frontend_dist_dir`` or return ``index.html``."""
    dist_root = settings.frontend_dist_dir.expanduser().resolve()
    index_file = dist_root / "index.html"
    if not index_file.is_file():
        return None
    rel = (full_path or "").lstrip("/")
    if rel:
        try:
            candidate = (dist_root / rel).resolve()
        except (OSError, ValueError):
            return None
        if candidate != dist_root and dist_root in candidate.parents and candidate.is_file():
            return candidate
    return index_file


@app.get("/")
def root():
    if settings.serve_frontend_dist:
        index_file = _resolve_spa_dist_file("")
        if index_file is not None:
            return FileResponse(index_file)
    return {
        "name": "VIMAS",
        "version": "1.0.0",
        "api": "/docs",
        "health": "/api/health",
    }


@app.get("/{full_path:path}", include_in_schema=False)
def serve_spa_fallback(full_path: str):
    """Serve compiled frontend static assets / SPA routes without shadowing ``/api/*`` or docs."""
    first_segment = full_path.lstrip("/").split("/", 1)[0].lower()
    if first_segment in _SPA_RESERVED_PREFIXES:
        raise HTTPException(status_code=404, detail="Not Found")
    if not settings.serve_frontend_dist:
        raise HTTPException(status_code=404, detail="Not Found")
    # Reject explicit path-traversal segments before falling back to SPA routes
    raw_parts = Path(full_path).parts
    if ".." in raw_parts:
        raise HTTPException(status_code=400, detail="Invalid path")
    target = _resolve_spa_dist_file(full_path)
    if target is None:
        raise HTTPException(status_code=404, detail="Compiled frontend bundle not found")
    return FileResponse(target)


# ---------------------------------------------------------------------------
# Authenticated WebSocket endpoint
# ---------------------------------------------------------------------------

@app.websocket("/api/ws")
async def websocket_endpoint(
    websocket: WebSocket,
) -> None:
    """Accept authenticated active clients with immediate revocation & 60s heartbeat (SEC-010/011)."""

    session_factory = getattr(
        websocket.app.state,
        "security_log_session_factory",
        SessionLocal,
    )
    with session_factory() as db:
        principal, reason, close_code = authenticate_websocket_principal(websocket, db)
        if principal is None:
            await websocket.close(
                code=close_code,
                reason=reason[:120],
            )
            return

    revoke_event = await hub.connect(
        websocket,
        user_id=principal.user_id,
        session_id=principal.session_id,
        token_version=principal.token_version,
        role=principal.role,
        can_read_full_plate=principal.can_read_full_plate,
        is_admin=principal.is_admin,
    )

    receive_task = asyncio.create_task(websocket.receive_text())
    revoke_task = asyncio.create_task(revoke_event.wait())
    try:
        while True:
            heartbeat = max(0.05, float(settings.live_session_heartbeat_seconds))
            done, _ = await asyncio.wait(
                {receive_task, revoke_task},
                timeout=heartbeat,
                return_when=asyncio.FIRST_COMPLETED,
            )
            if revoke_task in done:
                if revoke_task.cancelled():
                    break
                code, rev_reason = hub.get_revoke_info(websocket)
                try:
                    await websocket.close(code=code, reason=rev_reason[:120])
                except Exception:
                    pass
                break
            if receive_task in done:
                if receive_task.cancelled():
                    break
                exc = receive_task.exception()
                if exc is not None:
                    if isinstance(exc, WebSocketDisconnect):
                        break
                    raise exc
                receive_task = asyncio.create_task(websocket.receive_text())
                continue
            # Periodic heartbeat: re-verify DB User.is_active + session revocation + token_version.
            with session_factory() as db:
                still_active = is_live_principal_active(
                    db,
                    user_id=principal.user_id,
                    session_id=principal.session_id,
                    token_version=principal.token_version,
                )
            if not still_active:
                try:
                    await websocket.close(
                        code=4401,
                        reason="Session expired, revoked, or account deactivated",
                    )
                except Exception:
                    pass
                break

    except (WebSocketDisconnect, asyncio.CancelledError):
        pass

    except Exception:
        logger.exception(
            "Unexpected WebSocket connection error"
        )

    finally:
        try:
            for task in (receive_task, revoke_task):
                if not task.done():
                    task.cancel()
            await asyncio.gather(receive_task, revoke_task, return_exceptions=True)
        except asyncio.CancelledError:
            pass
        finally:
            hub.disconnect(websocket)