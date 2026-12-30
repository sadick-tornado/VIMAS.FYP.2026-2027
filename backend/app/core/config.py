"""Validated application configuration loaded from environment and .env."""
from collections import Counter
from functools import lru_cache
import math
import os
from pathlib import Path
from pydantic import AliasChoices, Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[3]


def _default_venv_python(venv_name: str) -> str:
    """Return a portable per-user virtual-environment Python path (overridable via env vars)."""
    subdir = "Scripts" if os.name == "nt" else "bin"
    exe = "python.exe" if os.name == "nt" else "python"
    return str(Path.home() / ".venvs" / venv_name / subdir / exe)


def _default_phase5f_dataset_dir() -> Path:
    """Return a portable per-user Phase 5F dataset path (overridable via PHASE5F_DATASET_DIR)."""
    return Path.home() / "datasets" / "vimas_fire_smoke_videos"

MIN_SECRET_LENGTH = 32
MIN_SECRET_ENTROPY_BITS = 3.5

ALLOWED_VEHICLE_OCR_MODELS: tuple[str, ...] = (
    "cct-s-v2-global-model",
    "cct-xs-v2-global-model",
)

FORBIDDEN_SECRET_VALUES = frozenset(
    {
        "",
        "change-me-before-deployment",
        "replace-with-a-random-secret-at-least-32-characters-long",
        "vimas-local-change-me",
        "dev-secret",
        "secret",
        "password",
        "changeme",
        "test-secret",
        "vimas",
    }
)
FORBIDDEN_SECRET_SUBSTRINGS = (
    "change-me",
    "replace-with",
    "placeholder",
)


def shannon_entropy_bits(value: str) -> float:
    """Compute Shannon entropy in bits per character."""
    if not value:
        return 0.0
    length = len(value)
    counts = Counter(value)
    return -sum((count / length) * math.log2(count / length) for count in counts.values())


def validate_strong_secret(value: str | None, *, name: str) -> str:
    """Reject empty, known-placeholder, short (< 32 bytes), or low-entropy secrets (VIMAS-AUD-SEC-006)."""
    cleaned = (value or "").strip()
    lowered = cleaned.lower()
    if not cleaned or lowered in FORBIDDEN_SECRET_VALUES or any(
        token in lowered for token in FORBIDDEN_SECRET_SUBSTRINGS
    ):
        raise ValueError(
            f"{name} is missing or uses a known placeholder value. Generate a cryptographically "
            "random secret (>= 32 chars, e.g. `python3 -c 'import secrets; print(secrets.token_urlsafe(48))'`) "
            "and store it in .env with mode 0600."
        )
    if len(cleaned.encode("utf-8")) < MIN_SECRET_LENGTH:
        raise ValueError(
            f"{name} must be at least {MIN_SECRET_LENGTH} bytes long (got {len(cleaned.encode('utf-8'))})."
        )
    entropy = shannon_entropy_bits(cleaned)
    if entropy < MIN_SECRET_ENTROPY_BITS:
        raise ValueError(
            f"{name} has insufficient entropy ({entropy:.2f} bits/char < {MIN_SECRET_ENTROPY_BITS:.1f}); "
            "generate a high-entropy random secret."
        )
    return cleaned

class Settings(BaseSettings):
    app_name: str = "VIMAS"
    environment: str = "development"
    host: str = "127.0.0.1"
    port: int = 8000
    database_url: str = "postgresql+psycopg://vimas:vimas@localhost:5432/vimas"
    # DB-004: Production PostgreSQL connection pooling & statement/lock/idle timeouts
    db_pool_size: int = 10
    db_max_overflow: int = 10
    db_pool_timeout: int = 30
    db_pool_recycle: int = 1800
    db_statement_timeout_ms: int = 30000
    db_lock_timeout_ms: int = 10000
    db_idle_in_transaction_timeout_ms: int = 60000
    app_secret: str = ""
    # SEC-010: Short-TTL RFC 7519 access token (30m) + rotating HttpOnly refresh session (12h) + 60s media tickets
    access_token_minutes: int = 30
    refresh_token_minutes: int = 720
    media_ticket_ttl_seconds: int = 60
    session_cookie_name: str = "vimas_session"
    refresh_cookie_name: str = "vimas_refresh"
    csrf_cookie_name: str = "vimas_csrf"
    session_cookie_secure: bool | None = None
    # SEC-011: Periodic DB session/is_active revalidation interval for long-lived WS and MJPEG streams
    live_session_heartbeat_seconds: float = 60.0
    # SEC-012: When True (or automatically whenever any user_site_memberships row exists),
    # non-admin users are strictly scoped to their assigned sites (fail-closed if unassigned).
    enforce_strict_site_tenancy: bool = False
    # SEC-009: Initial-admin bootstrap secret, DB-backed login rate limiting, and optional admin MFA enforcement
    bootstrap_token: str | None = Field(
        default=None,
        validation_alias=AliasChoices("VIMAS_BOOTSTRAP_TOKEN", "BOOTSTRAP_TOKEN"),
    )
    auth_rate_limit_max_attempts: int = 5
    auth_rate_limit_max_ip_attempts: int = 20
    auth_rate_limit_window_seconds: int = 900
    auth_trust_proxy_headers: bool = False
    require_admin_mfa: bool = False
    demo_mode: bool = False
    # SEC-015: OpenAPI docs (/docs, /redoc, /openapi.json) are disabled in production unless
    # explicitly enabled via ENABLE_OPENAPI_DOCS=true (and require administrator authentication).
    enable_openapi_docs: bool = False
    storage_dir: Path = ROOT / "data"
    models_dir: Path = ROOT / "models" / "weights"
    serve_frontend_dist: bool = False
    frontend_dist_dir: Path = ROOT / "frontend" / "dist"
    phase5f_dataset_dir: Path = Field(default_factory=_default_phase5f_dataset_dir)
    onnx_python_executable: str = Field(
        default_factory=lambda: _default_venv_python("vimas-phase5e-bench")
    )
    yolo_python_executable: str = Field(
        default_factory=lambda: _default_venv_python("vimas-yolo-cpu")
    )
    vehicle_ai_python_executable: str = Field(
        default_factory=lambda: _default_venv_python("vimas-vehicle-ai")
    )
    vehicle_weights_dir: Path = ROOT / "models" / "weights" / "vehicle_intelligence"
    vehicle_intelligence_enabled: bool = True
    vehicle_anpr_enabled: bool = True
    vehicle_ocr_model: str = "cct-s-v2-global-model"
    vehicle_attributes_enabled: bool = True
    # AI-001 Phase 0 containment: hard feature gate disabling broken VehicleDINO DETR INT8 postprocessing by default.
    enable_experimental_vehicledino: bool = False
    vehicle_make_model_enabled: bool = False
    vehicle_execution_provider: str = "auto"
    vehicle_min_crop_width: int = 72
    vehicle_retention_days: int = 90
    onnx_intra_op_threads: int = 2
    onnx_inter_op_threads: int = 1
    analysis_default_sampling_fps: float = 2.0
    analysis_worker_concurrency: int = 1
    max_upload_mb: int = 500
    max_batch_upload_mb: int = 2000
    max_batch_videos: int = 32
    min_free_disk_mb: int = 512
    allowed_video_extensions: str = ".mp4,.avi,.mov,.mkv,.webm,.m4v,.mpg,.mpeg"
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    inference_device: str = "cpu"
    confidence_threshold: float = 0.35
    frame_interval: float = 1.0
    fire_smoke_enabled: bool = True
    fire_smoke_interval: float = 2.0
    fire_smoke_confidence: float | None = None
    fire_smoke_image_size: int | None = None
    camera_reconnect_seconds: int = 5
    pre_event_seconds: int = 5
    post_event_seconds: int = 8
    retention_days: int = 30
    retention_sweep_interval_seconds: int = 3600
    # F03 — Camera connectivity, credential vault, preview, discovery & PTZ limits
    device_credential_key: str | None = None
    device_credential_key_previous: str | None = None
    max_active_preview_streams: int = 4
    stream_idle_timeout_seconds: int = 30
    stream_preview_max_fps: float = 8.0
    stream_connect_timeout_seconds: float = 8.0
    allow_loopback_test_sources: bool = False
    # SEC-004: optional comma-separated CIDR allowlist for camera/recorder targets (empty = any non-blocked unicast address).
    camera_allowed_cidrs: str = ""
    # SEC-005: dev-only escape hatch. False (default) = pickle-based .pt/.pth artefacts must carry a pinned SHA-256
    # AND pass a static opcode scan before any ML library opens them. True skips the pin/scan requirements.
    allow_unsafe_pytorch_pickle: bool = False
    # SEC-005: when False (default) model identifiers that are not existing local files are never downloaded at runtime.
    allow_runtime_model_downloads: bool = False
    # SEC-004: optional extra read-only directory from which legacy `video` camera sources may be opened.
    media_samples_dir: Path | None = None
    onvif_discovery_timeout_seconds: float = 4.0
    onvif_discovery_min_interval_seconds: float = 2.0
    ptz_max_move_seconds: float = 5.0
    ptz_min_command_interval_ms: int = 250
    recording_max_duration_seconds: int = 3600
    recording_max_file_size_bytes: int = 512 * 1024 * 1024
    recording_download_max_workers: int = 2
    recording_download_min_timeout_seconds: float = 30.0
    # F09 — Camera & recorder health monitoring defaults (never consumes preview slots)
    health_monitoring_enabled: bool = True
    health_lightweight_interval_seconds: int = 120
    health_recorder_search_interval_seconds: int = 900
    health_probe_timeout_seconds: float = 6.0
    health_max_concurrency: int = 2
    health_cycle_budget_seconds: float = 30.0
    model_config = SettingsConfigDict(env_file=ROOT / ".env", env_file_encoding="utf-8", extra="ignore")

    @field_validator("vehicle_ocr_model", mode="before")
    @classmethod
    def validate_vehicle_ocr_model_setting(cls, value: object) -> str:
        if value is None or not str(value).strip():
            return ALLOWED_VEHICLE_OCR_MODELS[0]
        cleaned = str(value).strip()
        if cleaned not in ALLOWED_VEHICLE_OCR_MODELS:
            raise ValueError(
                f"Unsupported vehicle_ocr_model {cleaned!r}. "
                f"Only verified local OCR models are permitted: {', '.join(ALLOWED_VEHICLE_OCR_MODELS)}."
            )
        return cleaned

    @field_validator("environment")
    @classmethod
    def normalize_environment(cls, value: str) -> str:
        return (value or "development").strip().lower()

    @field_validator("storage_dir", "models_dir", "frontend_dist_dir", "phase5f_dataset_dir", "vehicle_weights_dir")
    @classmethod
    def resolve_project_paths(cls, value: Path) -> Path:
        expanded = value.expanduser()
        return expanded if expanded.is_absolute() else (ROOT / expanded).resolve()

    @model_validator(mode="after")
    def validate_runtime_secrets(self) -> "Settings":
        """Fail closed on placeholder, empty, short, or low-entropy secrets (VIMAS-AUD-SEC-006)."""
        is_pytest = os.getenv("VIMAS_TESTING") == "1"
        if self.environment == "production" or not is_pytest:
            self.app_secret = validate_strong_secret(self.app_secret, name="APP_SECRET")
        elif (self.app_secret or "").strip():
            # Even during tests, reject committed template placeholders if explicitly supplied
            validate_strong_secret(self.app_secret, name="APP_SECRET")

        if (self.device_credential_key or "").strip():
            clean_vk = validate_strong_secret(self.device_credential_key, name="DEVICE_CREDENTIAL_KEY")
            if self.app_secret and clean_vk == self.app_secret.strip():
                raise ValueError(
                    "DEVICE_CREDENTIAL_KEY must be distinct from APP_SECRET (key separation required)."
                )
            self.device_credential_key = clean_vk
        return self

    @property
    def allowed_video_extension_set(self) -> set[str]:
        exts: set[str] = set()
        for item in self.allowed_video_extensions.split(","):
            cleaned = item.strip().lower()
            if not cleaned:
                continue
            if not cleaned.startswith("."):
                cleaned = f".{cleaned}"
            exts.add(cleaned)
        return exts

    @property
    def loopback_sources_allowed(self) -> bool:
        """Loopback camera targets are a test-only affordance and are never honoured in production."""
        return bool(self.allow_loopback_test_sources) and str(self.environment).strip().lower() != "production"

    @property
    def camera_allowed_cidr_list(self) -> list[str]:
        return [c.strip() for c in self.camera_allowed_cidrs.split(",") if c.strip()]

    @property
    def cors_origin_list(self) -> list[str]:
        return [item.strip() for item in self.cors_origins.split(",") if item.strip()]

def check_env_file_permissions(
    env_path: Path | None = None,
    *,
    environment: str | None = None,
) -> tuple[bool, int | None, str | None]:
    """Verify POSIX ``.env`` permissions are not group/world readable (mode ``0600``) (VIMAS-AUD-SEC-015).

    Returns ``(ok, octal_mode, warning_or_error_message)``.
    In ``production``, raises ``RuntimeError`` when ``.env`` has group/world permission bits set.
    """
    target = (env_path or (ROOT / ".env")).expanduser()
    if os.name != "posix" or not target.is_file():
        return True, None, None
    mode = target.stat().st_mode & 0o777
    if (mode & 0o077) == 0:
        return True, mode, None
    env_name = (environment if environment is not None else settings.environment).strip().lower()
    msg = (
        f"Configuration file {target} has overly permissive mode {oct(mode)}; "
        "secrets in .env must be restricted to owner read/write only (`chmod 0600 .env`)."
    )
    if env_name == "production":
        raise RuntimeError(msg)
    return False, mode, msg


@lru_cache
def get_settings() -> Settings:
    return Settings()

settings = get_settings()
