"""Validated application configuration loaded from environment and .env."""
from functools import lru_cache
from pathlib import Path
from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[3]

class Settings(BaseSettings):
    app_name: str = "VIMAS"
    environment: str = "development"
    host: str = "127.0.0.1"
    port: int = 8000
    database_url: str = "postgresql+psycopg://vimas:vimas@localhost:5432/vimas"
    app_secret: str = "change-me-before-deployment"
    access_token_minutes: int = 720
    demo_mode: bool = False
    storage_dir: Path = ROOT / "data"
    models_dir: Path = ROOT / "models" / "weights"
    phase5f_dataset_dir: Path = Path("/home/sadickgalole/datasets/vimas_fire_smoke_videos")
    onnx_python_executable: str = "/home/sadickgalole/.venvs/vimas-phase5e-bench/bin/python"
    yolo_python_executable: str = "/home/sadickgalole/.venvs/vimas-yolo-cpu/bin/python"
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
    model_config = SettingsConfigDict(env_file=ROOT / ".env", env_file_encoding="utf-8", extra="ignore")

    @field_validator("storage_dir", "models_dir", "phase5f_dataset_dir")
    @classmethod
    def resolve_project_paths(cls, value: Path) -> Path:
        return value if value.is_absolute() else (ROOT / value).resolve()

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
    def cors_origin_list(self) -> list[str]:
        return [item.strip() for item in self.cors_origins.split(",") if item.strip()]

@lru_cache
def get_settings() -> Settings:
    settings = Settings()
    if settings.app_secret == "change-me-before-deployment" and settings.environment == "production":
        raise ValueError("APP_SECRET must be changed in production")
    return settings

settings = get_settings()
