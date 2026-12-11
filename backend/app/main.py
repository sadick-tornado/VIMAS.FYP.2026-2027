"""VIMAS FastAPI application entrypoint."""

from contextlib import asynccontextmanager
import logging
from pathlib import Path

from fastapi import (
    FastAPI,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.middleware.cors import CORSMiddleware
from fastapi import Request

from app.api.routes import (
    analysis,
    auth,
    cameras,
    events,
    models,
    monitoring,
    rules,
    security,
    system,
)

from app.core.config import settings
from app.core.security import read_access_token
from app.database.models import AuditLog
from app.database.session import SessionLocal, engine

from app.services.analysis.jobs import analysis_manager
from app.services.monitoring.manager import monitoring_service
from app.services.security_logs import (
    prune_expired_security_logs,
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


# ---------------------------------------------------------------------------
# WebSocket connection manager
# ---------------------------------------------------------------------------

class WebSocketHub:
    """In-process WebSocket broadcaster for a single backend instance."""

    def __init__(self) -> None:
        self.connections: set[WebSocket] = set()

    async def connect(self, websocket: WebSocket) -> None:
        await websocket.accept()
        self.connections.add(websocket)

    def disconnect(self, websocket: WebSocket) -> None:
        self.connections.discard(websocket)

    async def broadcast(self, payload: dict) -> None:
        """Send a message to connected clients and discard stale sockets."""
        stale_connections: list[WebSocket] = []

        for websocket in list(self.connections):
            try:
                await websocket.send_json(payload)
            except Exception:
                stale_connections.append(websocket)

        for websocket in stale_connections:
            self.disconnect(websocket)


hub = WebSocketHub()


# ---------------------------------------------------------------------------
# Application lifespan
# ---------------------------------------------------------------------------

@asynccontextmanager
async def lifespan(app: FastAPI):
    """Initialize persistent services and cleanly shut them down."""

    logger.info("Starting VIMAS API")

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

    logger.info("VIMAS startup completed")

    try:
        yield

    finally:
        logger.info("Shutting down VIMAS services")

        try:
            monitoring_service.shutdown()
        except Exception:
            logger.exception(
                "Monitoring service shutdown failed"
            )

        try:
            analysis_manager.shutdown()
        except Exception:
            logger.exception(
                "Analysis manager shutdown failed"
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
    lifespan=lifespan,
)
app.state.security_log_session_factory = SessionLocal


# ---------------------------------------------------------------------------
# CORS
# ---------------------------------------------------------------------------

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def capture_security_activity(request: Request, call_next):
    """Audit authenticated write actions and persist backend 5xx failures."""
    path = request.url.path
    actor_id = read_access_token(
        request.headers.get("authorization", "").removeprefix("Bearer ").strip()
    )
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
        and path != "/api/security/activity"
        and path not in {"/api/auth/login", "/api/auth/register"}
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
                db.add(
                    AuditLog(
                        user_id=actor_id,
                        action=f"api.{entity_type}.{method.lower()}",
                        entity_type=entity_type,
                        entity_id=entity_id,
                        details={
                            "method": method,
                            "path": path,
                            "status_code": response.status_code,
                        },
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
    models.router,
    rules.router,
    events.router,
    monitoring.router,
    analysis.router,
    system.router,
    security.router,
)

for router in api_routers:
    app.include_router(router)


# ---------------------------------------------------------------------------
# Root endpoint
# ---------------------------------------------------------------------------

@app.get("/")
def root() -> dict:
    return {
        "name": "VIMAS",
        "version": "1.0.0",
        "api": "/docs",
        "health": "/api/health",
    }


# ---------------------------------------------------------------------------
# Authenticated WebSocket endpoint
# ---------------------------------------------------------------------------

@app.websocket("/api/ws")
async def websocket_endpoint(
    websocket: WebSocket,
    token: str = "",
) -> None:
    """Accept authenticated clients for live monitoring telemetry."""

    if not read_access_token(token):
        await websocket.close(
            code=1008,
            reason="Valid bearer token required",
        )
        return

    await hub.connect(websocket)

    try:
        while True:
            # Keep the connection open and detect client disconnects.
            await websocket.receive_text()

    except WebSocketDisconnect:
        hub.disconnect(websocket)

    except Exception:
        logger.exception(
            "Unexpected WebSocket connection error"
        )

        hub.disconnect(websocket)