"""VIMAS database models.

Large media files remain on disk. The database stores metadata, paths,
monitoring events, configuration and persistent analysis-job results.
"""

from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    text,
)

from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base


def uid() -> str:
    """Generate a UUID string for database primary keys."""
    return str(uuid4())


def utcnow() -> datetime:
    """Return the current timezone-aware UTC timestamp."""
    return datetime.now(timezone.utc)


class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=uid,
    )

    name: Mapped[str] = mapped_column(
        String(120),
        nullable=False,
    )

    email: Mapped[str] = mapped_column(
        String(255),
        unique=True,
        index=True,
        nullable=False,
    )

    password_hash: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
    )

    role: Mapped[str] = mapped_column(
        String(32),
        default="operator",
        nullable=False,
    )

    is_active: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        nullable=False,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utcnow,
        nullable=False,
    )


class Site(Base):
    __tablename__ = "sites"

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=uid,
    )

    name: Mapped[str] = mapped_column(
        String(150),
        nullable=False,
    )

    facility_type: Mapped[str] = mapped_column(
        String(80),
        default="Other",
        nullable=False,
    )

    timezone: Mapped[str] = mapped_column(
        String(80),
        default="UTC",
        nullable=False,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utcnow,
        nullable=False,
    )


class Camera(Base):
    __tablename__ = "cameras"

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=uid,
    )

    name: Mapped[str] = mapped_column(
        String(120),
        nullable=False,
    )

    source_type: Mapped[str] = mapped_column(
        String(24),
        nullable=False,
    )

    source_uri: Mapped[str] = mapped_column(
        Text,
        nullable=False,
    )

    username: Mapped[str | None] = mapped_column(
        String(120),
        nullable=True,
    )

    password_encrypted: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    location: Mapped[str] = mapped_column(
        String(120),
        default="Unassigned",
        nullable=False,
    )

    description: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    enabled: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        nullable=False,
    )

    status: Mapped[str] = mapped_column(
        String(24),
        default="unknown",
        nullable=False,
    )

    last_connected_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    last_error: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utcnow,
        nullable=False,
    )


class ModelConfig(Base):
    __tablename__ = "model_configs"

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=uid,
    )

    name: Mapped[str] = mapped_column(
        String(120),
        nullable=False,
    )

    weights_path: Mapped[str] = mapped_column(
        Text,
        nullable=False,
    )

    model_type: Mapped[str] = mapped_column(
        String(40),
        default="ultralytics-yolo",
        nullable=False,
    )

    model_format: Mapped[str] = mapped_column(
        String(24),
        default="pt",
        server_default="pt",
        nullable=False,
    )

    architecture: Mapped[str | None] = mapped_column(
        String(48),
        nullable=True,
    )

    task: Mapped[str] = mapped_column(
        String(48),
        default="object detection",
        server_default="object detection",
        nullable=False,
    )

    input_shape: Mapped[list | None] = mapped_column(
        JSON,
        nullable=True,
    )

    batch_size: Mapped[int] = mapped_column(
        Integer,
        default=1,
        server_default="1",
        nullable=False,
    )

    precision: Mapped[str] = mapped_column(
        String(16),
        default="FP32",
        server_default="FP32",
        nullable=False,
    )

    sha256: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
    )

    metadata_json: Mapped[dict] = mapped_column(
        JSON,
        default=dict,
        nullable=False,
    )

    role: Mapped[str] = mapped_column(
        String(32),
        default="general",
        server_default="general",
        nullable=False,
        index=True,
    )

    confidence: Mapped[float] = mapped_column(
        Float,
        default=0.35,
        nullable=False,
    )

    iou: Mapped[float] = mapped_column(
        Float,
        default=0.45,
        nullable=False,
    )

    image_size: Mapped[int] = mapped_column(
        Integer,
        default=640,
        nullable=False,
    )

    device: Mapped[str] = mapped_column(
        String(30),
        default="cpu",
        nullable=False,
    )

    class_names: Mapped[list | None] = mapped_column(
        JSON,
        nullable=True,
    )

    is_active: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        nullable=False,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utcnow,
        nullable=False,
    )

    __table_args__ = (
        Index(
            "uq_model_configs_active_role",
            "role",
            unique=True,
            sqlite_where=text("is_active"),
            postgresql_where=text("is_active"),
        ),
    )


class MonitoringRule(Base):
    __tablename__ = "monitoring_rules"

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=uid,
    )

    name: Mapped[str] = mapped_column(
        String(120),
        nullable=False,
    )

    rule_type: Mapped[str] = mapped_column(
        String(40),
        nullable=False,
    )

    description: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    camera_ids: Mapped[list] = mapped_column(
        JSON,
        default=list,
        nullable=False,
    )

    zone_id: Mapped[str | None] = mapped_column(
        String(36),
        nullable=True,
    )

    target_classes: Mapped[list] = mapped_column(
        JSON,
        default=list,
        nullable=False,
    )

    conditions: Mapped[dict] = mapped_column(
        JSON,
        default=dict,
        nullable=False,
    )

    schedule: Mapped[dict] = mapped_column(
        JSON,
        default=dict,
        nullable=False,
    )

    severity: Mapped[str] = mapped_column(
        String(24),
        default="attention",
        nullable=False,
    )

    cooldown_seconds: Mapped[int] = mapped_column(
        Integer,
        default=60,
        nullable=False,
    )

    enabled: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        nullable=False,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utcnow,
        nullable=False,
    )


class Zone(Base):
    __tablename__ = "zones"

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=uid,
    )

    name: Mapped[str] = mapped_column(
        String(120),
        nullable=False,
    )

    camera_id: Mapped[str] = mapped_column(
        ForeignKey(
            "cameras.id",
            ondelete="CASCADE",
        ),
        nullable=False,
        index=True,
    )

    zone_type: Mapped[str] = mapped_column(
        String(32),
        default="restricted",
        nullable=False,
    )

    polygon: Mapped[list] = mapped_column(
        JSON,
        nullable=False,
    )

    description: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    enabled: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        nullable=False,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utcnow,
        nullable=False,
    )


class Event(Base):
    __tablename__ = "events"

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=uid,
    )

    camera_id: Mapped[str | None] = mapped_column(
        ForeignKey(
            "cameras.id",
            ondelete="SET NULL",
        ),
        nullable=True,
        index=True,
    )

    rule_id: Mapped[str | None] = mapped_column(
        ForeignKey(
            "monitoring_rules.id",
            ondelete="SET NULL",
        ),
        nullable=True,
        index=True,
    )

    object_class: Mapped[str | None] = mapped_column(
        String(100),
        nullable=True,
    )

    confidence: Mapped[float | None] = mapped_column(
        Float,
        nullable=True,
    )

    severity: Mapped[str] = mapped_column(
        String(24),
        default="informational",
        nullable=False,
        index=True,
    )

    title: Mapped[str] = mapped_column(
        String(200),
        nullable=False,
    )

    explanation: Mapped[str] = mapped_column(
        Text,
        default="",
        nullable=False,
    )

    status: Mapped[str] = mapped_column(
        String(24),
        default="new",
        nullable=False,
        index=True,
    )

    snapshot_path: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    clip_path: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    metadata_json: Mapped[dict] = mapped_column(
        JSON,
        default=dict,
        nullable=False,
    )

    is_demo: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        nullable=False,
    )

    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utcnow,
        nullable=False,
        index=True,
    )

    acknowledged_by: Mapped[str | None] = mapped_column(
        ForeignKey(
            "users.id",
            ondelete="SET NULL",
        ),
        nullable=True,
    )

    acknowledged_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )


class AppSetting(Base):
    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(
        String(120),
        primary_key=True,
    )

    value: Mapped[dict] = mapped_column(
        JSON,
        nullable=False,
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utcnow,
        onupdate=utcnow,
        nullable=False,
    )


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=uid,
    )

    user_id: Mapped[str | None] = mapped_column(
        ForeignKey(
            "users.id",
            ondelete="SET NULL",
        ),
        nullable=True,
    )

    action: Mapped[str] = mapped_column(
        String(120),
        nullable=False,
    )

    entity_type: Mapped[str] = mapped_column(
        String(80),
        nullable=False,
    )

    entity_id: Mapped[str | None] = mapped_column(
        String(36),
        nullable=True,
    )

    details: Mapped[dict] = mapped_column(
        JSON,
        default=dict,
        nullable=False,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utcnow,
        nullable=False,
        index=True,
    )


class SystemLog(Base):
    __tablename__ = "system_logs"

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=uid,
    )

    user_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    level: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        index=True,
    )

    source: Mapped[str] = mapped_column(
        String(120),
        nullable=False,
    )

    message: Mapped[str] = mapped_column(
        Text,
        nullable=False,
    )

    details: Mapped[dict] = mapped_column(
        JSON,
        default=dict,
        nullable=False,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utcnow,
        nullable=False,
        index=True,
    )


class VideoAnalysisBatch(Base):
    """Persistent batch container grouping one or more queued video analysis jobs."""

    __tablename__ = "video_analysis_batches"

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=uid,
    )

    user_id: Mapped[str] = mapped_column(
        ForeignKey(
            "users.id",
            ondelete="CASCADE",
        ),
        nullable=False,
        index=True,
    )

    name: Mapped[str | None] = mapped_column(
        String(255),
        nullable=True,
    )

    source_type: Mapped[str] = mapped_column(
        String(32),
        default="upload",
        server_default="upload",
        nullable=False,
    )

    model_id: Mapped[str | None] = mapped_column(
        String(36),
        nullable=True,
    )

    model_name: Mapped[str | None] = mapped_column(
        String(120),
        nullable=True,
    )

    model_role: Mapped[str | None] = mapped_column(
        String(32),
        nullable=True,
    )

    sampling_fps: Mapped[float | None] = mapped_column(
        Float,
        nullable=True,
    )

    total_videos: Mapped[int] = mapped_column(
        Integer,
        default=0,
        server_default="0",
        nullable=False,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utcnow,
        index=True,
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utcnow,
        onupdate=utcnow,
    )


class VideoAnalysisJob(Base):
    """Persistent metadata and result record for one uploaded or imported video job."""

    __tablename__ = "video_analysis_jobs"

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
    )

    user_id: Mapped[str] = mapped_column(
        ForeignKey(
            "users.id",
            ondelete="CASCADE",
        ),
        nullable=False,
        index=True,
    )

    batch_id: Mapped[str | None] = mapped_column(
        ForeignKey(
            "video_analysis_batches.id",
            ondelete="SET NULL",
        ),
        nullable=True,
        index=True,
    )

    source_type: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="upload",
        server_default="upload",
    )

    dataset_clip_id: Mapped[str | None] = mapped_column(
        String(160),
        nullable=True,
    )

    dataset_source_name: Mapped[str | None] = mapped_column(
        String(120),
        nullable=True,
    )

    source_recording_id: Mapped[str | None] = mapped_column(
        String(160),
        nullable=True,
    )

    source_group_id: Mapped[str | None] = mapped_column(
        String(160),
        nullable=True,
    )

    source_filename: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
    )

    video_path: Mapped[str] = mapped_column(
        Text,
        nullable=False,
    )

    original_video_path: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    effective_processing_path: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    original_sha256: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
    )

    model_id: Mapped[str | None] = mapped_column(
        String(36),
        nullable=True,
        index=True,
    )

    model_name: Mapped[str | None] = mapped_column(
        String(120),
        nullable=True,
    )

    model_role: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="general",
        server_default="general",
    )

    model_format: Mapped[str] = mapped_column(
        String(24),
        nullable=False,
        default="pt",
        server_default="pt",
    )

    model_sha256: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
    )

    model_path: Mapped[str] = mapped_column(
        Text,
        nullable=False,
    )

    confidence: Mapped[float] = mapped_column(
        Float,
        nullable=False,
        default=0.35,
    )

    sampling_fps: Mapped[float | None] = mapped_column(
        Float,
        nullable=True,
    )

    inference_config: Mapped[dict] = mapped_column(
        JSON,
        nullable=False,
        default=dict,
    )

    state: Mapped[str] = mapped_column(
        String(24),
        nullable=False,
        default="queued",
        index=True,
    )

    queue_position: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
    )

    progress: Mapped[float] = mapped_column(
        Float,
        nullable=False,
        default=0.0,
    )

    processed_frames: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
    )

    total_frames: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
    )

    analyzed_frames_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default="0",
    )

    skipped_frames_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default="0",
    )

    video_duration_s: Mapped[float | None] = mapped_column(
        Float,
        nullable=True,
    )

    source_fps: Mapped[float | None] = mapped_column(
        Float,
        nullable=True,
    )

    resolution_width: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
    )

    resolution_height: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
    )

    video_codec: Mapped[str | None] = mapped_column(
        String(48),
        nullable=True,
    )

    processing_fps: Mapped[float | None] = mapped_column(
        Float,
        nullable=True,
    )

    output_video_path: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    results_json_path: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    results: Mapped[list] = mapped_column(
        JSON,
        nullable=False,
        default=list,
    )

    detection_summary: Mapped[dict] = mapped_column(
        JSON,
        nullable=False,
        default=dict,
    )

    proposed_events: Mapped[dict] = mapped_column(
        JSON,
        nullable=False,
        default=dict,
    )

    human_review: Mapped[dict] = mapped_column(
        JSON,
        nullable=False,
        default=dict,
    )

    runtime_stats: Mapped[dict] = mapped_column(
        JSON,
        nullable=False,
        default=dict,
    )

    hidden_from_queue: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )

    error: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utcnow,
        index=True,
    )

    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utcnow,
        onupdate=utcnow,
    )

    finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    __table_args__ = (
        Index(
            "ix_video_analysis_jobs_user_created",
            "user_id",
            "created_at",
        ),
    )