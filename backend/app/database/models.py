"""VIMAS database models.

Large media files remain on disk. The database stores metadata, paths,
monitoring events, configuration and persistent analysis-job results.
"""

from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DDL,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    event as sa_event,
    text,
)

from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base, JSONBType as JSON


def uid() -> str:
    """Generate a UUID string for database primary keys."""
    return str(uuid4())


def utcnow() -> datetime:
    """Return the current timezone-aware UTC timestamp."""
    return datetime.now(timezone.utc)


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        Index("uq_users_email_lower", text("lower(email)"), unique=True),
        CheckConstraint("role IN ('admin', 'operator', 'viewer')", name="role"),
    )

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
        server_default=text("true"),
        nullable=False,
    )

    mfa_enabled: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default=text("false"),
        nullable=False,
    )

    mfa_secret_encrypted: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    mfa_recovery_codes_json: Mapped[list] = mapped_column(
        JSON,
        default=list,
        server_default="[]",
        nullable=False,
    )

    token_version: Mapped[int] = mapped_column(
        Integer,
        default=1,
        server_default="1",
        nullable=False,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utcnow,
        nullable=False,
    )


class UserSession(Base):
    """Server-backed revocable authentication session (VIMAS-AUD-SEC-010)."""

    __tablename__ = "user_sessions"
    __table_args__ = (
        Index("ix_user_sessions_user_active", "user_id", "revoked_at", "expires_at"),
    )

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=uid,
    )

    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    token_hash: Mapped[str] = mapped_column(
        String(64),
        unique=True,
        index=True,
        nullable=False,
    )

    token_version: Mapped[int] = mapped_column(
        Integer,
        default=1,
        server_default="1",
        nullable=False,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utcnow,
        nullable=False,
    )

    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        index=True,
    )

    last_seen_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        index=True,
    )

    revoked_reason: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
    )

    ip_address: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
    )

    user_agent: Mapped[str | None] = mapped_column(
        String(256),
        nullable=True,
    )


class MediaTicket(Base):
    """Short-lived (60s), single-use, resource-bound ticket for media/WS endpoints (VIMAS-AUD-SEC-010)."""

    __tablename__ = "media_tickets"

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=uid,
    )

    ticket_hash: Mapped[str] = mapped_column(
        String(64),
        unique=True,
        index=True,
        nullable=False,
    )

    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    session_id: Mapped[str | None] = mapped_column(
        ForeignKey("user_sessions.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )

    resource_type: Mapped[str] = mapped_column(
        String(48),
        nullable=False,
    )

    resource_id: Mapped[str] = mapped_column(
        String(128),
        nullable=False,
    )

    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        index=True,
    )

    consumed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utcnow,
        nullable=False,
    )


class UserSiteMembership(Base):
    """Multi-site tenancy assignment mapping non-admin users to authorized sites (VIMAS-AUD-SEC-012)."""

    __tablename__ = "user_site_memberships"
    __table_args__ = (
        UniqueConstraint("user_id", "site_id", name="uq_user_site_membership"),
        Index("ix_user_site_memberships_user_site", "user_id", "site_id"),
        CheckConstraint("site_role IN ('site_admin', 'operator', 'viewer')", name="site_role"),
    )

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=uid,
    )

    user_id: Mapped[str] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    site_id: Mapped[str] = mapped_column(
        ForeignKey("sites.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    site_role: Mapped[str] = mapped_column(
        String(32),
        default="operator",
        server_default="operator",
        nullable=False,
    )

    created_by_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utcnow,
        nullable=False,
    )


class AuthLoginAttempt(Base):
    """DB-backed authentication attempt log for login rate limiting and auditability (VIMAS-AUD-SEC-009)."""

    __tablename__ = "auth_login_attempts"
    __table_args__ = (
        Index("ix_auth_login_attempts_ip_email_created", "ip_address", "email_hash", "created_at"),
        Index("ix_auth_login_attempts_ip_created", "ip_address", "created_at"),
    )

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=uid,
    )

    ip_address: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        index=True,
    )

    email_hash: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        index=True,
    )

    user_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    succeeded: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default=text("false"),
        nullable=False,
    )

    reason: Mapped[str] = mapped_column(
        String(64),
        default="invalid_credentials",
        nullable=False,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utcnow,
        nullable=False,
        index=True,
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

    # F01: stable machine value (HOME, OFFICE, ...). Legacy column name is kept
    # so the pre-existing unused ``sites`` table is extended, not duplicated.
    facility_type: Mapped[str] = mapped_column(
        String(80),
        default="OTHER",
        nullable=False,
    )

    timezone: Mapped[str] = mapped_column(
        String(80),
        default="UTC",
        nullable=False,
    )

    code: Mapped[str] = mapped_column(String(40), nullable=False, unique=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    address: Mapped[str | None] = mapped_column(String(300), nullable=True)
    status: Mapped[str] = mapped_column(
        String(16), default="ACTIVE", server_default="ACTIVE", nullable=False, index=True
    )
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )

    # Installation profile (one-to-one, stored inline: it has no lifecycle of its own).
    profile_environment: Mapped[str | None] = mapped_column(String(40), nullable=True)
    profile_description: Mapped[str | None] = mapped_column(Text, nullable=True)
    profile_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    profile_use_cases: Mapped[list] = mapped_column(
        JSON, default=list, server_default=text("'[]'"), nullable=False
    )
    profile_version: Mapped[int] = mapped_column(
        Integer, default=1, server_default="1", nullable=False
    )
    profile_updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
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

    # Optional F01 hierarchy links (nullable so standalone local/webcam cameras remain valid).
    site_id: Mapped[str | None] = mapped_column(
        ForeignKey("sites.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    area_id: Mapped[str | None] = mapped_column(
        ForeignKey("site_areas.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    site_zone_id: Mapped[str | None] = mapped_column(
        ForeignKey("site_zones.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    camera_inventory_id: Mapped[str | None] = mapped_column(
        ForeignKey("camera_inventory.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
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
        server_default=text("'{}'"),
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
        Index("ix_model_configs_metadata_json_gin", "metadata_json", postgresql_using="gin"),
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
        ForeignKey("zones.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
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

    occurred_at_is_synthetic: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default=text("false"),
        nullable=False,
    )

    legal_hold: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default=text("false"),
        nullable=False,
        index=True,
    )

    acknowledged_by: Mapped[str | None] = mapped_column(
        ForeignKey(
            "users.id",
            ondelete="SET NULL",
        ),
        nullable=True,
        index=True,
    )

    acknowledged_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    # F02 canonical candidate-event extensions (backward-compatible with legacy rule alerts)
    event_type: Mapped[str] = mapped_column(
        String(64),
        default="rule_alert",
        server_default="rule_alert",
        nullable=False,
        index=True,
    )
    origin: Mapped[str] = mapped_column(
        String(32),
        default="rule_engine",
        server_default="rule_engine",
        nullable=False,
        index=True,
    )
    provenance_status: Mapped[str] = mapped_column(
        String(32),
        default="MODEL_PROPOSED",
        server_default="MODEL_PROPOSED",
        nullable=False,
        index=True,
    )
    effective_review_status: Mapped[str] = mapped_column(
        String(32),
        default="UNREVIEWED",
        server_default="UNREVIEWED",
        nullable=False,
        index=True,
    )
    source_id: Mapped[str | None] = mapped_column(
        ForeignKey("media_sources.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    job_id: Mapped[str | None] = mapped_column(
        ForeignKey("video_analysis_jobs.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    visibility_scope: Mapped[str] = mapped_column(
        String(16),
        default="SHARED_SITE",
        server_default="SHARED_SITE",
        nullable=False,
        index=True,
    )
    owner_user_id: Mapped[str | None] = mapped_column(
        String(36),
        nullable=True,
        index=True,
    )
    site_id: Mapped[str | None] = mapped_column(
        ForeignKey("sites.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    area_id: Mapped[str | None] = mapped_column(
        ForeignKey("site_areas.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    site_zone_id: Mapped[str | None] = mapped_column(
        ForeignKey("site_zones.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    camera_inventory_id: Mapped[str | None] = mapped_column(
        ForeignKey("camera_inventory.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    runtime_zone_id: Mapped[str | None] = mapped_column(
        ForeignKey("zones.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    analytics_region_id: Mapped[str | None] = mapped_column(
        ForeignKey("camera_analytics_regions.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    model_id: Mapped[str | None] = mapped_column(
        ForeignKey("model_configs.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    model_snapshot_id: Mapped[str | None] = mapped_column(
        ForeignKey("model_snapshots.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    start_pts: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    end_pts: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    time_base_num: Mapped[int | None] = mapped_column(Integer, nullable=True)
    time_base_den: Mapped[int | None] = mapped_column(Integer, nullable=True)
    start_timestamp_s: Mapped[float | None] = mapped_column(Float, nullable=True)
    end_timestamp_s: Mapped[float | None] = mapped_column(Float, nullable=True)
    start_frame_index: Mapped[int | None] = mapped_column(Integer, nullable=True)
    end_frame_index: Mapped[int | None] = mapped_column(Integer, nullable=True)
    timestamp_quality: Mapped[str] = mapped_column(
        String(32),
        default="LIVE_WALLCLOCK",
        server_default="LIVE_WALLCLOCK",
        nullable=False,
    )
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    original_proposal_json: Mapped[dict] = mapped_column(
        JSON,
        default=dict,
        server_default=text("'{}'"),
        nullable=False,
    )
    idempotency_key: Mapped[str | None] = mapped_column(
        String(180),
        nullable=True,
        unique=True,
    )
    created_by_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utcnow,
        onupdate=utcnow,
        nullable=False,
    )

    __table_args__ = (
        Index("ix_events_status_occurred", "status", "occurred_at"),
        Index("ix_events_site_occurred", "site_id", "occurred_at"),
        Index("ix_events_zone_occurred", "site_zone_id", "occurred_at"),
        Index("ix_events_object_class", "object_class"),
        Index("ix_events_camera_inv_occurred", "camera_inventory_id", "occurred_at"),
        Index("ix_events_type_occurred", "event_type", "occurred_at"),
        Index("ix_events_review_occurred", "effective_review_status", "occurred_at"),
        Index("idx_events_object_class_lower", text("lower(object_class)")),
        Index("idx_events_event_type_lower", text("lower(event_type)")),
        Index("idx_events_severity_lower", text("lower(severity)")),
        Index("ix_events_metadata_json_gin", "metadata_json", postgresql_using="gin"),
        CheckConstraint(
            "lower(severity) IN ('low', 'medium', 'high', 'critical', 'info', 'informational', 'warning', 'attention')",
            name="severity",
        ),
        CheckConstraint(
            "lower(status) IN ('new', 'proposed', 'acknowledged', 'reviewed', 'confirmed', 'rejected', 'resolved', 'closed', 'archived')",
            name="status",
        ),
        CheckConstraint(
            "effective_review_status IN ('UNREVIEWED', 'CONFIRMED', 'REJECTED', 'CORRECTED', 'UNCERTAIN', 'MANUAL')",
            name="effective_review_status",
        ),
        CheckConstraint(
            "visibility_scope IN ('PRIVATE_JOB', 'SHARED_SITE')",
            name="visibility_scope",
        ),
        CheckConstraint(
            "confidence IS NULL OR (confidence >= 0.0 AND confidence <= 1.0)",
            name="confidence",
        ),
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
    __table_args__ = (
        Index("ix_audit_logs_details_gin", "details", postgresql_using="gin"),
    )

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
        index=True,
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

    chain_seq: Mapped[int | None] = mapped_column(
        BigInteger,
        nullable=True,
        index=True,
    )

    prev_hash: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
    )

    entry_hash: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
        index=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utcnow,
        nullable=False,
        index=True,
    )


_SQLITE_AUDIT_LOGS_NO_UPDATE_DDL = DDL(
    """
    CREATE TRIGGER IF NOT EXISTS trg_audit_logs_no_update
    BEFORE UPDATE ON audit_logs
    WHEN NEW.id != OLD.id
      OR NEW.action != OLD.action
      OR NEW.entity_type != OLD.entity_type
      OR COALESCE(NEW.entity_id, '') != COALESCE(OLD.entity_id, '')
      OR COALESCE(NEW.details, '') != COALESCE(OLD.details, '')
      OR NEW.created_at != OLD.created_at
      OR COALESCE(NEW.chain_seq, -1) != COALESCE(OLD.chain_seq, -1)
      OR COALESCE(NEW.prev_hash, '') != COALESCE(OLD.prev_hash, '')
      OR COALESCE(NEW.entry_hash, '') != COALESCE(OLD.entry_hash, '')
      OR (NEW.user_id IS NOT NULL AND NEW.user_id != COALESCE(OLD.user_id, ''))
    BEGIN
        SELECT RAISE(ABORT, 'audit_logs is append-only; UPDATE is prohibited');
    END;
    """
)
_SQLITE_AUDIT_LOGS_NO_DELETE_DDL = DDL(
    """
    CREATE TRIGGER IF NOT EXISTS trg_audit_logs_no_delete
    BEFORE DELETE ON audit_logs
    WHEN NOT EXISTS (
        SELECT 1 FROM app_settings
        WHERE key = '__audit_retention_ctx'
          AND json_extract(value, '$.allow_prune') = 1
    )
    BEGIN
        SELECT RAISE(ABORT, 'audit_logs is append-only; DELETE is prohibited');
    END;
    """
)
_PG_AUDIT_LOGS_APPEND_ONLY_FN_DDL = DDL(
    """
    CREATE OR REPLACE FUNCTION vimas_audit_logs_append_only()
    RETURNS TRIGGER AS $$
    BEGIN
        IF TG_OP = 'UPDATE' THEN
            IF NEW.id = OLD.id
               AND NEW.action = OLD.action
               AND NEW.entity_type = OLD.entity_type
               AND NEW.entity_id IS NOT DISTINCT FROM OLD.entity_id
               AND NEW.details::text = OLD.details::text
               AND NEW.created_at = OLD.created_at
               AND NEW.chain_seq IS NOT DISTINCT FROM OLD.chain_seq
               AND NEW.prev_hash IS NOT DISTINCT FROM OLD.prev_hash
               AND NEW.entry_hash IS NOT DISTINCT FROM OLD.entry_hash
               AND OLD.user_id IS NOT NULL
               AND NEW.user_id IS NULL THEN
                RETURN NEW;
            END IF;
            RAISE EXCEPTION 'audit_logs is append-only; UPDATE is prohibited';
        ELSIF TG_OP = 'DELETE' THEN
            IF current_setting('vimas.allow_audit_retention_prune', true) = 'on' THEN
                RETURN OLD;
            END IF;
            RAISE EXCEPTION 'audit_logs is append-only; DELETE is prohibited';
        END IF;
        RETURN NULL;
    END;
    $$ LANGUAGE plpgsql;
    """
)
_PG_AUDIT_LOGS_APPEND_ONLY_TRG_DDL = DDL(
    """
    DROP TRIGGER IF EXISTS trg_audit_logs_append_only ON audit_logs;
    CREATE TRIGGER trg_audit_logs_append_only
    BEFORE UPDATE OR DELETE ON audit_logs
    FOR EACH ROW EXECUTE FUNCTION vimas_audit_logs_append_only();
    """
)

sa_event.listen(
    AuditLog.__table__,
    "after_create",
    _SQLITE_AUDIT_LOGS_NO_UPDATE_DDL.execute_if(dialect="sqlite"),
)
sa_event.listen(
    AuditLog.__table__,
    "after_create",
    _SQLITE_AUDIT_LOGS_NO_DELETE_DDL.execute_if(dialect="sqlite"),
)
sa_event.listen(
    AuditLog.__table__,
    "after_create",
    _PG_AUDIT_LOGS_APPEND_ONLY_FN_DDL.execute_if(dialect="postgresql"),
)
sa_event.listen(
    AuditLog.__table__,
    "after_create",
    _PG_AUDIT_LOGS_APPEND_ONLY_TRG_DDL.execute_if(dialect="postgresql"),
)

from app.services.audit_integrity import install_audit_hash_chain_hook as _install_audit_chain_hook

_install_audit_chain_hook()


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
            ondelete="RESTRICT",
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
        ForeignKey("model_configs.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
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
            ondelete="RESTRICT",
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
        ForeignKey("model_configs.id", ondelete="RESTRICT"),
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
        server_default=text("'{}'"),
    )

    state: Mapped[str] = mapped_column(
        String(24),
        nullable=False,
        default="QUEUED",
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
        server_default=text("'{}'"),
    )

    proposed_events: Mapped[dict] = mapped_column(
        JSON,
        nullable=False,
        default=dict,
        server_default=text("'{}'"),
    )

    human_review: Mapped[dict] = mapped_column(
        JSON,
        nullable=False,
        default=dict,
        server_default=text("'{}'"),
    )

    runtime_stats: Mapped[dict] = mapped_column(
        JSON,
        nullable=False,
        default=dict,
        server_default=text("'{}'"),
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

    # F02 canonical provenance & optional F01 site/camera linkage
    source_id: Mapped[str | None] = mapped_column(
        ForeignKey("media_sources.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    site_id: Mapped[str | None] = mapped_column(
        ForeignKey("sites.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    area_id: Mapped[str | None] = mapped_column(
        ForeignKey("site_areas.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    site_zone_id: Mapped[str | None] = mapped_column(
        ForeignKey("site_zones.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    camera_inventory_id: Mapped[str | None] = mapped_column(
        ForeignKey("camera_inventory.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    camera_id: Mapped[str | None] = mapped_column(
        ForeignKey("cameras.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    model_provenance: Mapped[dict] = mapped_column(
        JSON,
        nullable=False,
        default=dict,
        server_default=text("'{}'"),
    )
    f02_ingested_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    f02_ingest_status: Mapped[str | None] = mapped_column(
        String(24),
        nullable=True,
    )
    f02_ingest_error: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )
    f05_evaluation_status: Mapped[str | None] = mapped_column(
        String(24),
        nullable=True,
    )
    f05_evaluation_error: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    __table_args__ = (
        Index(
            "ix_video_analysis_jobs_user_created",
            "user_id",
            "created_at",
        ),
        CheckConstraint(
            "state IN ('PENDING', 'VALIDATING', 'QUEUED', 'PROCESSING', 'CANCELLING', 'COMPLETED', 'FAILED', 'CANCELLED')",
            name="state",
        ),
        CheckConstraint("progress >= 0.0 AND progress <= 100.0", name="progress"),
        CheckConstraint("confidence >= 0.0 AND confidence <= 1.0", name="confidence"),
    )

# ---------------------------------------------------------------------------
# F01 — Site structure and camera inventory (metadata only, no credentials)
# ---------------------------------------------------------------------------


class SiteArea(Base):
    """Building / floor / outdoor area inside a site. Supports optional nesting."""

    __tablename__ = "site_areas"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    site_id: Mapped[str] = mapped_column(
        ForeignKey("sites.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    parent_area_id: Mapped[str | None] = mapped_column(
        ForeignKey("site_areas.id", ondelete="RESTRICT"), nullable=True, index=True
    )
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    area_type: Mapped[str] = mapped_column(String(32), default="OTHER", nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(
        String(16), default="ACTIVE", server_default="ACTIVE", nullable=False, index=True
    )
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )


class SiteZone(Base):
    """Named monitoring sub-area. Geometry is intentionally deferred."""

    __tablename__ = "site_zones"
    __table_args__ = (UniqueConstraint("site_id", "code", name="uq_site_zones_site_code"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    site_id: Mapped[str] = mapped_column(
        ForeignKey("sites.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    area_id: Mapped[str | None] = mapped_column(
        ForeignKey("site_areas.id", ondelete="RESTRICT"), nullable=True, index=True
    )
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    code: Mapped[str | None] = mapped_column(String(40), nullable=True)
    zone_type: Mapped[str] = mapped_column(String(32), default="OTHER", nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Operator-assigned label. This is NOT an AI-generated risk score.
    operator_priority: Mapped[str] = mapped_column(
        String(16), default="NORMAL", server_default="NORMAL", nullable=False
    )
    status: Mapped[str] = mapped_column(
        String(16), default="ACTIVE", server_default="ACTIVE", nullable=False, index=True
    )
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )


class CameraInventory(Base):
    """Camera inventory record. Metadata only: no stream URL, no credentials."""

    __tablename__ = "camera_inventory"
    __table_args__ = (UniqueConstraint("site_id", "code", name="uq_camera_inventory_site_code"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    site_id: Mapped[str] = mapped_column(
        ForeignKey("sites.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    area_id: Mapped[str | None] = mapped_column(
        ForeignKey("site_areas.id", ondelete="RESTRICT"), nullable=True, index=True
    )
    zone_id: Mapped[str | None] = mapped_column(
        ForeignKey("site_zones.id", ondelete="RESTRICT"), nullable=True, index=True
    )
    code: Mapped[str] = mapped_column(String(40), nullable=False)
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    purpose: Mapped[str] = mapped_column(
        String(32), default="GENERAL", server_default="GENERAL", nullable=False, index=True
    )
    purpose_custom: Mapped[str | None] = mapped_column(String(120), nullable=True)
    camera_type: Mapped[str] = mapped_column(
        String(16), default="UNKNOWN", server_default="UNKNOWN", nullable=False, index=True
    )
    # UNKNOWN | DECLARED_BY_OPERATOR. DISCOVERED / VERIFIED are reserved for later
    # real device-capability workflows and are never set by F01.
    capability_certainty: Mapped[str] = mapped_column(
        String(24), default="UNKNOWN", server_default="UNKNOWN", nullable=False
    )
    # Always NOT_CONFIGURED in F01: no stream is connected, nothing is health-checked.
    connection_state: Mapped[str] = mapped_column(
        String(24), default="NOT_CONFIGURED", server_default="NOT_CONFIGURED", nullable=False
    )
    view_direction: Mapped[str | None] = mapped_column(String(200), nullable=True)
    mounting_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    manufacturer: Mapped[str | None] = mapped_column(String(120), nullable=True)
    device_model: Mapped[str | None] = mapped_column(String(120), nullable=True)
    firmware_version: Mapped[str | None] = mapped_column(String(80), nullable=True)
    recorder_channel_ref: Mapped[str | None] = mapped_column(String(120), nullable=True)
    status: Mapped[str] = mapped_column(
        String(16), default="ACTIVE", server_default="ACTIVE", nullable=False, index=True
    )
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )


# ---------------------------------------------------------------------------
# F02 — Unified Sources, Model Snapshots, Detections, Tracks, Evidence & Reviews
# ---------------------------------------------------------------------------


class MediaSource(Base):
    """Canonical origin record for uploaded videos, Phase 5F dataset clips, or live cameras."""

    __tablename__ = "media_sources"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    source_fingerprint: Mapped[str] = mapped_column(String(180), nullable=False, unique=True)
    source_type: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    display_name: Mapped[str] = mapped_column(String(255), nullable=False)

    # Managed storage references (never unrestricted user filesystem paths).
    storage_domain: Mapped[str] = mapped_column(String(32), nullable=False)
    original_key: Mapped[str] = mapped_column(Text, nullable=False)
    processing_domain: Mapped[str | None] = mapped_column(String(32), nullable=True)
    processing_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_normalized_derivative: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false"), nullable=False
    )
    derivative_relationship: Mapped[str | None] = mapped_column(String(80), nullable=True)

    original_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    processing_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    file_size_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    mime_type: Mapped[str | None] = mapped_column(String(80), nullable=True)
    container_format: Mapped[str | None] = mapped_column(String(48), nullable=True)
    video_codec: Mapped[str | None] = mapped_column(String(48), nullable=True)
    duration_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    nominal_fps: Mapped[float | None] = mapped_column(Float, nullable=True)
    declared_frame_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    decoded_frame_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    width: Mapped[int | None] = mapped_column(Integer, nullable=True)
    height: Mapped[int | None] = mapped_column(Integer, nullable=True)

    time_base_num: Mapped[int | None] = mapped_column(Integer, nullable=True)
    time_base_den: Mapped[int | None] = mapped_column(Integer, nullable=True)
    start_pts: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    start_time_s: Mapped[float | None] = mapped_column(Float, nullable=True)
    timestamp_quality: Mapped[str] = mapped_column(
        String(32), default="UNKNOWN", server_default="UNKNOWN", nullable=False
    )
    recording_started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    source_timezone: Mapped[str | None] = mapped_column(String(80), nullable=True)

    dataset_clip_id: Mapped[str | None] = mapped_column(String(160), nullable=True, index=True)
    dataset_source_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    source_recording_id: Mapped[str | None] = mapped_column(String(160), nullable=True, index=True)
    source_group_id: Mapped[str | None] = mapped_column(String(160), nullable=True, index=True)

    site_id: Mapped[str | None] = mapped_column(
        ForeignKey("sites.id", ondelete="SET NULL"), nullable=True, index=True
    )
    area_id: Mapped[str | None] = mapped_column(
        ForeignKey("site_areas.id", ondelete="SET NULL"), nullable=True, index=True
    )
    site_zone_id: Mapped[str | None] = mapped_column(
        ForeignKey("site_zones.id", ondelete="SET NULL"), nullable=True, index=True
    )
    camera_inventory_id: Mapped[str | None] = mapped_column(
        ForeignKey("camera_inventory.id", ondelete="SET NULL"), nullable=True, index=True
    )
    camera_id: Mapped[str | None] = mapped_column(
        ForeignKey("cameras.id", ondelete="SET NULL"), nullable=True, index=True
    )
    created_by_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    metadata_json: Mapped[dict] = mapped_column(
        JSON, default=dict, server_default=text("'{}'"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False, index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )


class ModelSnapshot(Base):
    """Immutable, content-addressed model & inference configuration snapshot."""

    __tablename__ = "model_snapshots"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    snapshot_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    model_id: Mapped[str | None] = mapped_column(
        ForeignKey("model_configs.id", ondelete="SET NULL"), nullable=True, index=True
    )
    model_name: Mapped[str] = mapped_column(String(120), nullable=False)
    model_role: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    task: Mapped[str] = mapped_column(
        String(48), default="object detection", server_default="object detection", nullable=False
    )
    model_format: Mapped[str] = mapped_column(String(24), nullable=False)
    architecture: Mapped[str | None] = mapped_column(String(48), nullable=True)
    precision: Mapped[str] = mapped_column(
        String(16), default="FP32", server_default="FP32", nullable=False
    )
    model_version: Mapped[str | None] = mapped_column(String(80), nullable=True)
    model_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    class_map: Mapped[dict] = mapped_column(
        JSON, default=dict, server_default=text("'{}'"), nullable=False
    )
    input_size: Mapped[int] = mapped_column(
        Integer, default=640, server_default="640", nullable=False
    )
    confidence_threshold: Mapped[float] = mapped_column(Float, nullable=False)
    iou_threshold: Mapped[float] = mapped_column(Float, nullable=False)
    sampling_fps: Mapped[float | None] = mapped_column(Float, nullable=True)
    preprocessing_version: Mapped[str] = mapped_column(
        String(64),
        default="letterbox_640_v1",
        server_default="letterbox_640_v1",
        nullable=False,
    )
    postprocessing_version: Mapped[str] = mapped_column(
        String(64),
        default="class_aware_nms_v1",
        server_default="class_aware_nms_v1",
        nullable=False,
    )
    config_json: Mapped[dict] = mapped_column(
        JSON, default=dict, server_default=text("'{}'"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )


class Detection(Base):
    """Canonical frame-level model observation with exact model & PTS provenance."""

    __tablename__ = "detections"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    idempotency_key: Mapped[str] = mapped_column(String(180), nullable=False, unique=True)

    source_id: Mapped[str] = mapped_column(
        ForeignKey("media_sources.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    job_id: Mapped[str | None] = mapped_column(
        ForeignKey("video_analysis_jobs.id", ondelete="SET NULL"), nullable=True, index=True
    )
    visibility_scope: Mapped[str] = mapped_column(
        String(16), default="SHARED_SITE", server_default="SHARED_SITE", nullable=False, index=True
    )
    owner_user_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)

    site_id: Mapped[str | None] = mapped_column(
        ForeignKey("sites.id", ondelete="SET NULL"), nullable=True, index=True
    )
    area_id: Mapped[str | None] = mapped_column(
        ForeignKey("site_areas.id", ondelete="SET NULL"), nullable=True, index=True
    )
    site_zone_id: Mapped[str | None] = mapped_column(
        ForeignKey("site_zones.id", ondelete="SET NULL"), nullable=True, index=True
    )
    camera_inventory_id: Mapped[str | None] = mapped_column(
        ForeignKey("camera_inventory.id", ondelete="SET NULL"), nullable=True, index=True
    )
    camera_id: Mapped[str | None] = mapped_column(
        ForeignKey("cameras.id", ondelete="SET NULL"), nullable=True, index=True
    )

    model_id: Mapped[str | None] = mapped_column(
        ForeignKey("model_configs.id", ondelete="SET NULL"), nullable=True, index=True
    )
    model_snapshot_id: Mapped[str] = mapped_column(
        ForeignKey("model_snapshots.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    model_role: Mapped[str] = mapped_column(String(32), nullable=False, index=True)

    class_id: Mapped[int] = mapped_column(Integer, nullable=False)
    class_name: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    confidence: Mapped[float] = mapped_column(Float, nullable=False)

    bbox_format: Mapped[str] = mapped_column(
        String(32),
        default="normalized_xyxy",
        server_default="normalized_xyxy",
        nullable=False,
    )
    bbox_x1: Mapped[float] = mapped_column(Float, nullable=False)
    bbox_y1: Mapped[float] = mapped_column(Float, nullable=False)
    bbox_x2: Mapped[float] = mapped_column(Float, nullable=False)
    bbox_y2: Mapped[float] = mapped_column(Float, nullable=False)
    bbox_px_x1: Mapped[float | None] = mapped_column(Float, nullable=True)
    bbox_px_y1: Mapped[float | None] = mapped_column(Float, nullable=True)
    bbox_px_x2: Mapped[float | None] = mapped_column(Float, nullable=True)
    bbox_px_y2: Mapped[float | None] = mapped_column(Float, nullable=True)
    frame_width: Mapped[int] = mapped_column(Integer, nullable=False)
    frame_height: Mapped[int] = mapped_column(Integer, nullable=False)
    transform_metadata: Mapped[dict] = mapped_column(
        JSON, default=dict, server_default=text("'{}'"), nullable=False
    )

    source_frame_index: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source_pts: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    time_base_num: Mapped[int | None] = mapped_column(Integer, nullable=True)
    time_base_den: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source_timestamp_s: Mapped[float | None] = mapped_column(Float, nullable=True)
    timestamp_quality: Mapped[str] = mapped_column(
        String(32), default="UNKNOWN", server_default="UNKNOWN", nullable=False
    )

    observed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False, index=True
    )
    occurred_at_is_synthetic: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false"), nullable=False
    )
    processing_timestamp: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
    inference_status: Mapped[str] = mapped_column(
        String(32), default="ANALYSED", server_default="ANALYSED", nullable=False
    )
    is_superseded: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false"), nullable=False
    )

    __table_args__ = (
        Index("ix_detections_source_ts", "source_id", "source_timestamp_s"),
        Index("ix_detections_camera_obs", "camera_id", "observed_at"),
        Index("ix_detections_site_obs", "site_id", "observed_at"),
        Index("ix_detections_zone_obs", "site_zone_id", "observed_at"),
        Index("ix_detections_class_obs", "class_name", "observed_at"),
        Index("ix_detections_model_obs", "model_id", "observed_at"),
        Index("ix_detections_job_frame", "job_id", "source_frame_index"),
        CheckConstraint("confidence >= 0.0 AND confidence <= 1.0", name="confidence"),
        CheckConstraint(
            "bbox_x1 >= 0.0 AND bbox_y1 >= 0.0 AND bbox_x2 <= 1.0 AND bbox_y2 <= 1.0 AND bbox_x2 >= bbox_x1 AND bbox_y2 >= bbox_y1",
            name="bbox_bounds",
        ),
        CheckConstraint(
            "visibility_scope IN ('PRIVATE_JOB', 'SHARED_SITE')",
            name="visibility_scope",
        ),
    )


class ObjectTrack(Base):
    """Session-scoped object track emitted by an existing tracker (never cross-camera identity)."""

    __tablename__ = "object_tracks"
    __table_args__ = (
        UniqueConstraint(
            "track_scope",
            "model_role",
            "tracker_track_id",
            name="uq_object_tracks_scope_role_tid",
        ),
        Index("ix_object_tracks_source_time", "source_id", "first_timestamp_s"),
        CheckConstraint(
            "visibility_scope IN ('PRIVATE_JOB', 'SHARED_SITE')",
            name="visibility_scope",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    track_scope: Mapped[str] = mapped_column(String(160), nullable=False, index=True)
    tracker_track_id: Mapped[str] = mapped_column(String(64), nullable=False)
    tracker_type: Mapped[str] = mapped_column(String(48), nullable=False)

    source_id: Mapped[str] = mapped_column(
        ForeignKey("media_sources.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    job_id: Mapped[str | None] = mapped_column(
        ForeignKey("video_analysis_jobs.id", ondelete="SET NULL"), nullable=True, index=True
    )
    visibility_scope: Mapped[str] = mapped_column(
        String(16), default="SHARED_SITE", server_default="SHARED_SITE", nullable=False, index=True
    )
    owner_user_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    site_id: Mapped[str | None] = mapped_column(
        ForeignKey("sites.id", ondelete="SET NULL"), nullable=True, index=True
    )
    area_id: Mapped[str | None] = mapped_column(
        ForeignKey("site_areas.id", ondelete="SET NULL"), nullable=True, index=True
    )
    site_zone_id: Mapped[str | None] = mapped_column(
        ForeignKey("site_zones.id", ondelete="SET NULL"), nullable=True, index=True
    )
    camera_inventory_id: Mapped[str | None] = mapped_column(
        ForeignKey("camera_inventory.id", ondelete="SET NULL"), nullable=True, index=True
    )
    camera_id: Mapped[str | None] = mapped_column(
        ForeignKey("cameras.id", ondelete="SET NULL"), nullable=True, index=True
    )

    model_id: Mapped[str | None] = mapped_column(
        ForeignKey("model_configs.id", ondelete="SET NULL"), nullable=True, index=True
    )
    model_snapshot_id: Mapped[str | None] = mapped_column(
        ForeignKey("model_snapshots.id", ondelete="SET NULL"), nullable=True, index=True
    )
    model_role: Mapped[str] = mapped_column(String(32), nullable=False)
    class_id: Mapped[int] = mapped_column(Integer, nullable=False)
    class_name: Mapped[str] = mapped_column(String(100), nullable=False, index=True)

    lifecycle_state: Mapped[str] = mapped_column(
        String(24), default="COMPLETED", server_default="COMPLETED", nullable=False
    )
    first_frame_index: Mapped[int | None] = mapped_column(Integer, nullable=True)
    last_frame_index: Mapped[int | None] = mapped_column(Integer, nullable=True)
    first_pts: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    last_pts: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    first_timestamp_s: Mapped[float | None] = mapped_column(Float, nullable=True)
    last_timestamp_s: Mapped[float | None] = mapped_column(Float, nullable=True)
    first_observed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
    last_observed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
    observation_count: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", nullable=False
    )
    max_confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    mean_confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    summary_json: Mapped[dict] = mapped_column(
        JSON, default=dict, server_default=text("'{}'"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )


class TrackObservation(Base):
    """Ordered per-frame/timestamp link between an ObjectTrack and a Detection."""

    __tablename__ = "track_observations"
    __table_args__ = (
        UniqueConstraint("track_id", "detection_id", name="uq_track_observations_track_det"),
        Index("ix_track_observations_track_time", "track_id", "sequence_index", "source_timestamp_s"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    track_id: Mapped[str] = mapped_column(
        ForeignKey("object_tracks.id", ondelete="CASCADE"), nullable=False
    )
    detection_id: Mapped[str] = mapped_column(
        ForeignKey("detections.id", ondelete="CASCADE"), nullable=False, index=True
    )
    sequence_index: Mapped[int] = mapped_column(Integer, nullable=False)
    source_frame_index: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source_pts: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    source_timestamp_s: Mapped[float | None] = mapped_column(Float, nullable=True)
    observed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
    bbox_x1: Mapped[float] = mapped_column(Float, nullable=False)
    bbox_y1: Mapped[float] = mapped_column(Float, nullable=False)
    bbox_x2: Mapped[float] = mapped_column(Float, nullable=False)
    bbox_y2: Mapped[float] = mapped_column(Float, nullable=False)
    centroid_x: Mapped[float] = mapped_column(Float, nullable=False)
    centroid_y: Mapped[float] = mapped_column(Float, nullable=False)
    confidence: Mapped[float] = mapped_column(Float, nullable=False)
    velocity_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)


class EventDetection(Base):
    """Explicit many-to-many association between an Event and its supporting Detections."""

    __tablename__ = "event_detections"
    __table_args__ = (Index("ix_event_detections_detection_id", "detection_id"),)

    event_id: Mapped[str] = mapped_column(
        ForeignKey("events.id", ondelete="CASCADE"), primary_key=True
    )
    detection_id: Mapped[str] = mapped_column(
        ForeignKey("detections.id", ondelete="CASCADE"), primary_key=True
    )
    link_role: Mapped[str] = mapped_column(
        String(32), default="member", server_default="member", nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )


class EventTrack(Base):
    """Explicit many-to-many association between an Event and its supporting ObjectTracks."""

    __tablename__ = "event_tracks"
    __table_args__ = (Index("ix_event_tracks_track_id", "track_id"),)

    event_id: Mapped[str] = mapped_column(
        ForeignKey("events.id", ondelete="CASCADE"), primary_key=True
    )
    track_id: Mapped[str] = mapped_column(
        ForeignKey("object_tracks.id", ondelete="CASCADE"), primary_key=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )


class EvidenceAsset(Base):
    """Managed media reference supporting a source, job, event, or detection (never a DB blob)."""

    __tablename__ = "evidence_assets"
    __table_args__ = (
        CheckConstraint(
            "visibility_scope IN ('PRIVATE_JOB', 'SHARED_SITE')",
            name="visibility_scope",
        ),
        CheckConstraint(
            "integrity_status IN ('VERIFIED_AT_WRITE', 'HASHED_RETROACTIVELY', 'HASH_MISMATCH', 'FILE_MISSING', 'UNVERIFIED')",
            name="integrity_status",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    idempotency_key: Mapped[str | None] = mapped_column(String(180), nullable=True, unique=True)
    asset_type: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    mime_type: Mapped[str] = mapped_column(String(80), nullable=False)
    display_name: Mapped[str] = mapped_column(String(255), nullable=False)

    storage_domain: Mapped[str] = mapped_column(String(32), nullable=False)
    storage_key: Mapped[str] = mapped_column(Text, nullable=False)
    file_size_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    sha256: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    integrity_status: Mapped[str] = mapped_column(
        String(32),
        default="UNVERIFIED",
        server_default="UNVERIFIED",
        nullable=False,
        index=True,
    )
    integrity_verified_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    is_original: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false"), nullable=False
    )
    parent_asset_id: Mapped[str | None] = mapped_column(
        ForeignKey("evidence_assets.id", ondelete="SET NULL"), nullable=True, index=True
    )

    source_id: Mapped[str | None] = mapped_column(
        ForeignKey("media_sources.id", ondelete="SET NULL"), nullable=True, index=True
    )
    job_id: Mapped[str | None] = mapped_column(
        ForeignKey("video_analysis_jobs.id", ondelete="SET NULL"), nullable=True, index=True
    )
    visibility_scope: Mapped[str] = mapped_column(
        String(16), default="SHARED_SITE", server_default="SHARED_SITE", nullable=False, index=True
    )
    owner_user_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    event_id: Mapped[str | None] = mapped_column(
        ForeignKey("events.id", ondelete="SET NULL"), nullable=True, index=True
    )
    detection_id: Mapped[str | None] = mapped_column(
        ForeignKey("detections.id", ondelete="SET NULL"), nullable=True, index=True
    )

    start_timestamp_s: Mapped[float | None] = mapped_column(Float, nullable=True)
    end_timestamp_s: Mapped[float | None] = mapped_column(Float, nullable=True)
    frame_index: Mapped[int | None] = mapped_column(Integer, nullable=True)
    provenance: Mapped[str] = mapped_column(
        String(32), default="system", server_default="system", nullable=False
    )
    contains_plate_pii: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false"), nullable=False, index=True
    )
    legal_hold: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false"), nullable=False, index=True
    )
    metadata_json: Mapped[dict] = mapped_column(
        JSON, default=dict, server_default=text("'{}'"), nullable=False
    )
    created_by_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False, index=True
    )


class ReviewRecord(Base):
    """Append-only human review/annotation decision; preserves original model predictions."""

    __tablename__ = "review_records"
    __table_args__ = (
        Index("ix_review_records_target", "target_type", "target_id", "created_at"),
        CheckConstraint(
            "visibility_scope IN ('PRIVATE_JOB', 'SHARED_SITE')",
            name="visibility_scope",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    target_type: Mapped[str] = mapped_column(String(24), nullable=False)
    target_id: Mapped[str] = mapped_column(String(36), nullable=False)

    event_id: Mapped[str | None] = mapped_column(
        ForeignKey("events.id", ondelete="SET NULL"), nullable=True, index=True
    )
    detection_id: Mapped[str | None] = mapped_column(
        ForeignKey("detections.id", ondelete="SET NULL"), nullable=True, index=True
    )
    track_id: Mapped[str | None] = mapped_column(
        ForeignKey("object_tracks.id", ondelete="SET NULL"), nullable=True, index=True
    )
    job_id: Mapped[str | None] = mapped_column(
        ForeignKey("video_analysis_jobs.id", ondelete="SET NULL"), nullable=True, index=True
    )
    visibility_scope: Mapped[str] = mapped_column(
        String(16), default="SHARED_SITE", server_default="SHARED_SITE", nullable=False, index=True
    )
    owner_user_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    source_id: Mapped[str | None] = mapped_column(
        ForeignKey("media_sources.id", ondelete="SET NULL"), nullable=True, index=True
    )

    reviewer_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    action: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    previous_state_json: Mapped[dict] = mapped_column(
        JSON, default=dict, server_default=text("'{}'"), nullable=False
    )
    new_state_json: Mapped[dict] = mapped_column(
        JSON, default=dict, server_default=text("'{}'"), nullable=False
    )
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    audit_log_id: Mapped[str | None] = mapped_column(
        ForeignKey("audit_logs.id", ondelete="SET NULL"), nullable=True, index=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False, index=True
    )


# ---------------------------------------------------------------------------
# F03 — Camera Connectivity, Credentials, Capability Snapshots, NVR/DVR & Retrieval
# ---------------------------------------------------------------------------


class DeviceCredential(Base):
    """Authenticated-encrypted device credentials stored separately from camera metadata.

    Plaintext credentials are never persisted, logged, or returned through any API.
    """

    __tablename__ = "device_credentials"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    label: Mapped[str] = mapped_column(String(120), nullable=False)
    scheme: Mapped[str] = mapped_column(
        String(32), default="aes256gcm-hkdf-v2", server_default="aes256gcm-v1", nullable=False
    )
    key_fingerprint: Mapped[str] = mapped_column(String(32), nullable=False)
    salt_b64: Mapped[str | None] = mapped_column(String(64), nullable=True)
    nonce_b64: Mapped[str] = mapped_column(String(64), nullable=False)
    ciphertext_b64: Mapped[str] = mapped_column(Text, nullable=False)
    has_username: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false"), nullable=False
    )
    has_password: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false"), nullable=False
    )
    created_by_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    rotated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )


class CameraConnection(Base):
    """Connectivity configuration, health state, and stream metadata for an F01 CameraInventory."""

    __tablename__ = "camera_connections"
    __table_args__ = (
        Index("ix_camera_connections_state_updated", "connection_state", "state_updated_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    camera_inventory_id: Mapped[str] = mapped_column(
        ForeignKey("camera_inventory.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    )
    runtime_camera_id: Mapped[str | None] = mapped_column(
        ForeignKey("cameras.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    credential_id: Mapped[str | None] = mapped_column(
        ForeignKey("device_credentials.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    protocol_mode: Mapped[str] = mapped_column(
        String(24), default="MANUAL_RTSP", server_default="MANUAL_RTSP", nullable=False
    )
    host: Mapped[str] = mapped_column(String(255), nullable=False)
    rtsp_port: Mapped[int] = mapped_column(Integer, default=554, server_default="554", nullable=False)
    rtsp_scheme: Mapped[str] = mapped_column(
        String(12), default="rtsp", server_default="rtsp", nullable=False
    )
    rtsp_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    substream_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    rtsp_transport: Mapped[str] = mapped_column(
        String(12), default="tcp", server_default="tcp", nullable=False
    )

    onvif_port: Mapped[int | None] = mapped_column(Integer, nullable=True)
    onvif_use_tls: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false"), nullable=False
    )
    onvif_endpoint_path: Mapped[str | None] = mapped_column(String(255), nullable=True)
    tls_verify: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=text("true"), nullable=False
    )
    trusted_cert_sha256: Mapped[str | None] = mapped_column(String(96), nullable=True)

    selected_main_profile: Mapped[str | None] = mapped_column(String(120), nullable=True)
    selected_sub_profile: Mapped[str | None] = mapped_column(String(120), nullable=True)
    selected_monitoring_profile: Mapped[str] = mapped_column(
        String(16), default="substream", server_default="substream", nullable=False
    )
    is_test_source: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false"), nullable=False
    )
    enabled: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=text("true"), nullable=False
    )

    connection_state: Mapped[str] = mapped_column(
        String(24), default="CONFIGURED", server_default="CONFIGURED", nullable=False, index=True
    )
    state_updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
    last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error_code: Mapped[str | None] = mapped_column(String(48), nullable=True)
    last_error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_latency_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    stream_metadata_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    current_capability_snapshot_id: Mapped[str | None] = mapped_column(
        ForeignKey(
            "device_capability_snapshots.id",
            ondelete="SET NULL",
            use_alter=True,
            name="fk_camera_connections_curr_cap_snap_id",
        ),
        nullable=True,
        index=True,
    )

    created_by_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )


class RecorderDevice(Base):
    """NVR/DVR recorder device registered to an F01 Site."""

    __tablename__ = "recorder_devices"
    __table_args__ = (
        UniqueConstraint("site_id", "code", name="uq_recorder_devices_site_code"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    site_id: Mapped[str] = mapped_column(
        ForeignKey("sites.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    code: Mapped[str] = mapped_column(String(40), nullable=False)
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)

    host: Mapped[str] = mapped_column(String(255), nullable=False)
    rtsp_port: Mapped[int] = mapped_column(Integer, default=554, server_default="554", nullable=False)
    onvif_port: Mapped[int | None] = mapped_column(Integer, default=80, nullable=True)
    use_tls: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false"), nullable=False
    )
    tls_verify: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=text("true"), nullable=False
    )
    trusted_cert_sha256: Mapped[str | None] = mapped_column(String(96), nullable=True)

    protocol_mode: Mapped[str] = mapped_column(
        String(32), default="ONVIF_PROFILE_G", server_default="ONVIF_PROFILE_G", nullable=False
    )
    vendor_adapter: Mapped[str] = mapped_column(
        String(48), default="generic_onvif", server_default="generic_onvif", nullable=False
    )
    manufacturer: Mapped[str | None] = mapped_column(String(120), nullable=True)
    device_model: Mapped[str | None] = mapped_column(String(120), nullable=True)
    firmware_version: Mapped[str | None] = mapped_column(String(80), nullable=True)

    credential_id: Mapped[str | None] = mapped_column(
        ForeignKey("device_credentials.id", ondelete="SET NULL"), nullable=True, index=True
    )

    connection_state: Mapped[str] = mapped_column(
        String(24), default="CONFIGURED", server_default="CONFIGURED", nullable=False, index=True
    )
    state_updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
    last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error_code: Mapped[str | None] = mapped_column(String(48), nullable=True)
    last_error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    capabilities_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    current_capability_snapshot_id: Mapped[str | None] = mapped_column(
        ForeignKey(
            "device_capability_snapshots.id",
            ondelete="SET NULL",
            use_alter=True,
            name="fk_recorder_devices_curr_cap_snap_id",
        ),
        nullable=True,
        index=True,
    )

    status: Mapped[str] = mapped_column(
        String(16), default="ACTIVE", server_default="ACTIVE", nullable=False, index=True
    )
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )


class RecorderChannel(Base):
    """Physical NVR/DVR recording channel mapped to a logical F01 CameraInventory."""

    __tablename__ = "recorder_channels"
    __table_args__ = (
        UniqueConstraint("recorder_id", "channel_id", name="uq_recorder_channels_rec_chan"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    recorder_id: Mapped[str] = mapped_column(
        ForeignKey("recorder_devices.id", ondelete="CASCADE"), nullable=False, index=True
    )
    channel_number: Mapped[int] = mapped_column(Integer, nullable=False)
    channel_id: Mapped[str] = mapped_column(String(80), nullable=False)
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    enabled: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=text("true"), nullable=False
    )
    rtsp_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    substream_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    recording_token: Mapped[str | None] = mapped_column(String(120), nullable=True)
    profiles_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    recording_support: Mapped[str] = mapped_column(
        String(24), default="UNKNOWN", server_default="UNKNOWN", nullable=False
    )
    camera_inventory_id: Mapped[str | None] = mapped_column(
        ForeignKey("camera_inventory.id", ondelete="SET NULL"),
        nullable=True,
        unique=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )


class DeviceCapabilitySnapshot(Base):
    """Timestamped device capability observation separate from operator declarations."""

    __tablename__ = "device_capability_snapshots"
    __table_args__ = (
        Index("ix_capability_snapshots_cam_time", "camera_inventory_id", "observed_at"),
        Index("ix_capability_snapshots_rec_time", "recorder_id", "observed_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    camera_inventory_id: Mapped[str | None] = mapped_column(
        ForeignKey("camera_inventory.id", ondelete="RESTRICT"), nullable=True, index=True
    )
    recorder_id: Mapped[str | None] = mapped_column(
        ForeignKey("recorder_devices.id", ondelete="RESTRICT"), nullable=True, index=True
    )

    certainty_level: Mapped[str] = mapped_column(
        String(48), default="UNKNOWN", server_default="UNKNOWN", nullable=False
    )
    verification_method: Mapped[str] = mapped_column(
        String(48), default="none", server_default="none", nullable=False
    )
    manufacturer: Mapped[str | None] = mapped_column(String(120), nullable=True)
    device_model: Mapped[str | None] = mapped_column(String(120), nullable=True)
    firmware_version: Mapped[str | None] = mapped_column(String(80), nullable=True)
    serial_masked: Mapped[str | None] = mapped_column(String(80), nullable=True)
    device_time_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    clock_offset_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)

    advertised_profiles_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    conformance_verified_profiles_json: Mapped[list] = mapped_column(
        JSON, default=list, nullable=False
    )
    services_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    media_profiles_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    ptz_capabilities_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    recording_capabilities_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    event_metadata_capabilities_json: Mapped[dict] = mapped_column(
        JSON, default=dict, nullable=False
    )
    feature_matrix_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)

    observed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False, index=True
    )


class DiscoveredDevice(Base):
    """User-triggered ONVIF WS-Discovery observation; never auto-activates a camera."""

    __tablename__ = "discovered_devices"
    __table_args__ = (
        UniqueConstraint("device_urn", "host", "port", name="uq_discovered_devices_urn_endpoint"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    discovery_run_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    device_urn: Mapped[str] = mapped_column(String(200), nullable=False)
    endpoint_address: Mapped[str] = mapped_column(String(512), nullable=False)
    host: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    port: Mapped[int] = mapped_column(Integer, default=80, server_default="80", nullable=False)
    xaddrs_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    scopes_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    advertised_types_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    manufacturer: Mapped[str | None] = mapped_column(String(120), nullable=True)
    device_model: Mapped[str | None] = mapped_column(String(120), nullable=True)
    firmware_version: Mapped[str | None] = mapped_column(String(80), nullable=True)
    interface_scope: Mapped[str | None] = mapped_column(String(120), nullable=True)

    status: Mapped[str] = mapped_column(
        String(24), default="DISCOVERED", server_default="DISCOVERED", nullable=False, index=True
    )
    mapped_camera_inventory_id: Mapped[str | None] = mapped_column(
        ForeignKey("camera_inventory.id", ondelete="SET NULL"), nullable=True, index=True
    )
    mapped_recorder_id: Mapped[str | None] = mapped_column(
        ForeignKey("recorder_devices.id", ondelete="SET NULL"), nullable=True, index=True
    )
    discovered_by_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    discovered_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )


class RecordingRetrievalTask(Base):
    """Persisted background retrieval task for bounded NVR/DVR recording downloads.

    Kept separate from VideoAnalysisJob so recorder download lifecycles do not
    pollute AI video-analysis job semantics; completed downloads register as F02
    MediaSource + EvidenceAsset records that can be explicitly queued for analysis.
    """

    __tablename__ = "recording_retrieval_tasks"
    __table_args__ = (
        Index("ix_recording_retrieval_state_time", "state", "created_at"),
        CheckConstraint("end_time_utc >= start_time_utc", name="time_range"),
        CheckConstraint("progress >= 0.0 AND progress <= 100.0", name="progress"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    recorder_id: Mapped[str] = mapped_column(
        ForeignKey("recorder_devices.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    recorder_channel_id: Mapped[str | None] = mapped_column(
        ForeignKey("recorder_channels.id", ondelete="SET NULL"), nullable=True, index=True
    )
    camera_inventory_id: Mapped[str | None] = mapped_column(
        ForeignKey("camera_inventory.id", ondelete="SET NULL"), nullable=True, index=True
    )
    recording_token: Mapped[str | None] = mapped_column(String(160), nullable=True)
    start_time_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    end_time_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    timezone_name: Mapped[str] = mapped_column(
        String(80), default="UTC", server_default="UTC", nullable=False
    )
    state: Mapped[str] = mapped_column(
        String(24), default="queued", server_default="queued", nullable=False, index=True
    )
    progress: Mapped[float] = mapped_column(Float, default=0.0, server_default="0.0", nullable=False)
    bytes_downloaded: Mapped[int] = mapped_column(
        BigInteger, default=0, server_default="0", nullable=False
    )
    expected_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    relative_output_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(48), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    metadata_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)

    media_source_id: Mapped[str | None] = mapped_column(
        ForeignKey("media_sources.id", ondelete="SET NULL"), nullable=True, index=True
    )
    evidence_asset_id: Mapped[str | None] = mapped_column(
        ForeignKey("evidence_assets.id", ondelete="SET NULL"), nullable=True, index=True
    )
    created_by_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False, index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )


# ---------------------------------------------------------------------------
# F05 — Camera-Relative Analytics Regions (Polygons & Virtual Lines)
# ---------------------------------------------------------------------------


class CameraAnalyticsRegion(Base):
    """Camera-relative normalized polygon region or virtual line with versioned rule config.

    Kept strictly separate from F01 SiteZone (organizational/physical sub-area) and legacy
    Zone so F01 physical hierarchy and backward-compatible legacy rules remain untouched.
    """

    __tablename__ = "camera_analytics_regions"
    __table_args__ = (
        Index("ix_analytics_regions_cam_status", "camera_inventory_id", "status", "enabled"),
        Index("ix_analytics_regions_site_status", "site_id", "status"),
        Index("ix_camera_analytics_regions_geometry_json_gin", "geometry_json", postgresql_using="gin"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    camera_inventory_id: Mapped[str] = mapped_column(
        ForeignKey("camera_inventory.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    site_id: Mapped[str] = mapped_column(
        ForeignKey("sites.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    area_id: Mapped[str | None] = mapped_column(
        ForeignKey("site_areas.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    site_zone_id: Mapped[str | None] = mapped_column(
        ForeignKey("site_zones.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    name: Mapped[str] = mapped_column(String(150), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    geometry_type: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    geometry_schema_version: Mapped[str] = mapped_column(
        String(40),
        default="vimas.f05.geometry.v1",
        server_default="vimas.f05.geometry.v1",
        nullable=False,
    )
    geometry_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    rule_config_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    config_version: Mapped[int] = mapped_column(
        Integer, default=1, server_default="1", nullable=False
    )

    enabled: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=text("true"), nullable=False, index=True
    )
    status: Mapped[str] = mapped_column(
        String(16), default="ACTIVE", server_default="ACTIVE", nullable=False, index=True
    )
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    created_by_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    updated_by_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )



# ---------------------------------------------------------------------------
# F09 — Camera & Recorder Health, Reliability History & Debounced Incidents
# ---------------------------------------------------------------------------


class DeviceHealthState(Base):
    """Current normalized health status, freshness, and streak counters per registered device."""

    __tablename__ = "device_health_states"
    __table_args__ = (
        UniqueConstraint("device_type", "device_id", name="uq_device_health_states_type_id"),
        Index("ix_device_health_states_site_status", "site_id", "health_status"),
        Index("ix_device_health_states_checked", "checked_at"),
        CheckConstraint(
            "health_status IN ('HEALTHY', 'DEGRADED', 'OFFLINE', 'UNKNOWN', 'DISABLED')",
            name="health_status",
        ),
        CheckConstraint(
            "(CASE WHEN camera_inventory_id IS NOT NULL THEN 1 ELSE 0 END + "
            "CASE WHEN recorder_id IS NOT NULL THEN 1 ELSE 0 END) = 1",
            name="single_device_xor",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    device_type: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    device_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)

    site_id: Mapped[str | None] = mapped_column(
        ForeignKey("sites.id", ondelete="SET NULL"), nullable=True, index=True
    )
    area_id: Mapped[str | None] = mapped_column(
        ForeignKey("site_areas.id", ondelete="SET NULL"), nullable=True, index=True
    )
    camera_inventory_id: Mapped[str | None] = mapped_column(
        ForeignKey("camera_inventory.id", ondelete="CASCADE"), nullable=True, index=True
    )
    recorder_id: Mapped[str | None] = mapped_column(
        ForeignKey("recorder_devices.id", ondelete="CASCADE"), nullable=True, index=True
    )

    health_status: Mapped[str] = mapped_column(
        String(16), default="UNKNOWN", server_default="UNKNOWN", nullable=False, index=True
    )
    evidence_certainty: Mapped[str] = mapped_column(
        String(16), default="NONE", server_default="NONE", nullable=False
    )
    check_source: Mapped[str] = mapped_column(
        String(24), default="COMBINED", server_default="COMBINED", nullable=False
    )
    reason_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    sanitized_reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    consecutive_successes: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", nullable=False
    )
    consecutive_failures: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", nullable=False
    )
    consecutive_degraded: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", nullable=False
    )
    deferred_count: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", nullable=False
    )
    last_latency_ms: Mapped[float | None] = mapped_column(Float, nullable=True)

    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_failure_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    failure_streak_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_keyframe_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_transition_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_manual_check_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_heartbeat_persisted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    backoff_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    rtsp_status_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    onvif_status_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    recorder_status_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)

    recording_availability_status: Mapped[str] = mapped_column(
        String(24), default="NOT_CHECKED", server_default="NOT_CHECKED", nullable=False
    )
    recording_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    recording_details_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )


class DeviceHealthObservation(Base):
    """Bounded, retention-pruned health check & state transition observation log."""

    __tablename__ = "device_health_observations"
    __table_args__ = (
        Index("ix_device_health_obs_dev_time", "device_type", "device_id", "checked_at"),
        Index("ix_device_health_obs_site_time", "site_id", "checked_at"),
        CheckConstraint(
            "(CASE WHEN camera_inventory_id IS NOT NULL THEN 1 ELSE 0 END + "
            "CASE WHEN recorder_id IS NOT NULL THEN 1 ELSE 0 END) = 1",
            name="single_device_xor",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    device_type: Mapped[str] = mapped_column(String(16), nullable=False)
    device_id: Mapped[str] = mapped_column(String(36), nullable=False)

    site_id: Mapped[str | None] = mapped_column(
        ForeignKey("sites.id", ondelete="SET NULL"), nullable=True, index=True
    )
    area_id: Mapped[str | None] = mapped_column(
        ForeignKey("site_areas.id", ondelete="SET NULL"), nullable=True, index=True
    )
    camera_inventory_id: Mapped[str | None] = mapped_column(
        ForeignKey("camera_inventory.id", ondelete="RESTRICT"), nullable=True, index=True
    )
    recorder_id: Mapped[str | None] = mapped_column(
        ForeignKey("recorder_devices.id", ondelete="RESTRICT"), nullable=True, index=True
    )

    check_type: Mapped[str] = mapped_column(String(24), nullable=False)
    trigger: Mapped[str] = mapped_column(
        String(16), default="scheduled", server_default="scheduled", nullable=False
    )
    health_status: Mapped[str] = mapped_column(String(16), nullable=False)
    previous_status: Mapped[str | None] = mapped_column(String(16), nullable=True)
    is_transition: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false"), nullable=False
    )
    evidence_certainty: Mapped[str] = mapped_column(
        String(16), default="DEFINITIVE", server_default="DEFINITIVE", nullable=False
    )
    reason_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    sanitized_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    latency_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    details_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    checked_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False, index=True
    )


class DeviceHealthIncident(Base):
    """Debounced operational outage/degradation incident with automatic recovery closure.

    Strictly separate from F02 AI detection / rule safety events.
    """

    __tablename__ = "device_health_incidents"
    __table_args__ = (
        Index("ix_device_health_inc_dev_state", "device_type", "device_id", "state"),
        Index("ix_device_health_inc_site_opened", "site_id", "opened_at"),
        Index(
            "uq_device_health_open_incident",
            "device_type",
            "device_id",
            unique=True,
            sqlite_where=text("state = 'OPEN'"),
            postgresql_where=text("state = 'OPEN'"),
        ),
        CheckConstraint(
            "(CASE WHEN camera_inventory_id IS NOT NULL THEN 1 ELSE 0 END + "
            "CASE WHEN recorder_id IS NOT NULL THEN 1 ELSE 0 END) = 1",
            name="single_device_xor",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    device_type: Mapped[str] = mapped_column(String(16), nullable=False)
    device_id: Mapped[str] = mapped_column(String(36), nullable=False)

    site_id: Mapped[str | None] = mapped_column(
        ForeignKey("sites.id", ondelete="SET NULL"), nullable=True, index=True
    )
    area_id: Mapped[str | None] = mapped_column(
        ForeignKey("site_areas.id", ondelete="SET NULL"), nullable=True, index=True
    )
    camera_inventory_id: Mapped[str | None] = mapped_column(
        ForeignKey("camera_inventory.id", ondelete="RESTRICT"), nullable=True, index=True
    )
    recorder_id: Mapped[str | None] = mapped_column(
        ForeignKey("recorder_devices.id", ondelete="RESTRICT"), nullable=True, index=True
    )

    check_type: Mapped[str] = mapped_column(String(24), nullable=False)
    severity: Mapped[str] = mapped_column(
        String(16), default="high", server_default="high", nullable=False
    )
    state: Mapped[str] = mapped_column(
        String(16), default="OPEN", server_default="OPEN", nullable=False, index=True
    )

    opened_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False, index=True
    )
    first_failure_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    duration_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    duration_uncertain: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false"), nullable=False
    )

    failure_count: Mapped[int] = mapped_column(
        Integer, default=1, server_default="1", nullable=False
    )
    recovery_count: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", nullable=False
    )
    open_reason_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    open_sanitized_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    resolve_sanitized_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )


class WorkerLease(Base):
    """Cross-platform database leader lease for singleton background workers (replaces Unix fcntl.flock)."""

    __tablename__ = "worker_leases"
    __table_args__ = (
        Index("ix_worker_leases_expires", "expires_at"),
    )

    worker_name: Mapped[str] = mapped_column(String(80), primary_key=True)
    holder_id: Mapped[str] = mapped_column(String(120), nullable=False)
    acquired_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    heartbeat_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_cycle_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cycles_completed: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", nullable=False
    )
    last_cycle_summary_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)



# ---------------------------------------------------------------------------
# F10 — Incident & Case Management (Workflow & Accountability Layer)
# ---------------------------------------------------------------------------


class IncidentCase(Base):
    """Operator-managed investigation/accountability case referencing F02 events or F09 incidents.

    A case never duplicates source payloads or rewrites F02 provenance/review state.
    """

    __tablename__ = "incident_cases"
    __table_args__ = (
        Index("ix_incident_cases_status_updated", "status", "updated_at"),
        Index("ix_incident_cases_site_status", "site_id", "status"),
        Index("ix_incident_cases_assignee_status", "assignee_id", "status"),
        CheckConstraint(
            "status IN ('OPEN', 'ACKNOWLEDGED', 'IN_PROGRESS', 'ESCALATED', 'RESOLVED')",
            name="status",
        ),
        CheckConstraint(
            "priority IN ('LOW', 'NORMAL', 'HIGH', 'CRITICAL')",
            name="priority",
        ),
        CheckConstraint(
            "resolution_category IS NULL OR resolution_category IN "
            "('CONFIRMED_ACTION_TAKEN', 'FALSE_ALARM_OR_BENIGN', 'DEVICE_MAINTENANCE_COMPLETE', "
            "'DUPLICATE_OR_MERGED', 'NO_ACTION_REQUIRED', 'OTHER')",
            name="resolution_category",
        ),
        CheckConstraint(
            "visibility_scope IN ('PRIVATE_JOB', 'SHARED_SITE')",
            name="visibility_scope",
        ),
        CheckConstraint("escalation_level >= 0", name="escalation_level"),
        CheckConstraint("reopen_count >= 0", name="reopen_count"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    reference_code: Mapped[str] = mapped_column(String(32), nullable=False, unique=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)

    category: Mapped[str] = mapped_column(
        String(32), default="SECURITY_REVIEW", server_default="SECURITY_REVIEW", nullable=False
    )
    priority: Mapped[str] = mapped_column(
        String(16), default="NORMAL", server_default="NORMAL", nullable=False, index=True
    )
    status: Mapped[str] = mapped_column(
        String(24), default="OPEN", server_default="OPEN", nullable=False, index=True
    )
    version: Mapped[int] = mapped_column(
        Integer, default=1, server_default="1", nullable=False
    )

    __mapper_args__ = {"version_id_col": version}

    site_id: Mapped[str | None] = mapped_column(
        ForeignKey("sites.id", ondelete="SET NULL"), nullable=True, index=True
    )
    area_id: Mapped[str | None] = mapped_column(
        ForeignKey("site_areas.id", ondelete="SET NULL"), nullable=True, index=True
    )
    camera_inventory_id: Mapped[str | None] = mapped_column(
        ForeignKey("camera_inventory.id", ondelete="SET NULL"), nullable=True, index=True
    )

    created_by_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    visibility_scope: Mapped[str] = mapped_column(
        String(16), default="SHARED_SITE", server_default="SHARED_SITE", nullable=False, index=True
    )
    owner_user_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    assignee_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    assigned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    acknowledged_by_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    escalation_level: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", nullable=False
    )
    escalated_by_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    escalated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    escalation_target_role: Mapped[str | None] = mapped_column(String(32), nullable=True)
    escalation_reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    resolved_by_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resolution_category: Mapped[str | None] = mapped_column(String(48), nullable=True)
    resolution_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    reopen_count: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", nullable=False
    )
    prior_resolutions_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False, index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False, index=True
    )


class CaseSourceLink(Base):
    """Typed association linking an IncidentCase to an F02 Event, F09 DeviceHealthIncident, or F11 VehicleSighting."""

    __tablename__ = "case_source_links"
    __table_args__ = (
        UniqueConstraint("case_id", "event_id", name="uq_case_source_links_case_event"),
        UniqueConstraint("case_id", "health_incident_id", name="uq_case_source_links_case_health"),
        UniqueConstraint("case_id", "vehicle_sighting_id", name="uq_case_source_links_case_sighting"),
        Index("ix_case_source_links_case_type", "case_id", "source_type"),
        CheckConstraint(
            "(CASE WHEN event_id IS NOT NULL THEN 1 ELSE 0 END + "
            "CASE WHEN health_incident_id IS NOT NULL THEN 1 ELSE 0 END + "
            "CASE WHEN vehicle_sighting_id IS NOT NULL THEN 1 ELSE 0 END) = 1",
            name="single_target_xor",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    case_id: Mapped[str] = mapped_column(
        ForeignKey("incident_cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    source_type: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    event_id: Mapped[str | None] = mapped_column(
        ForeignKey("events.id", ondelete="RESTRICT"), nullable=True, index=True
    )
    health_incident_id: Mapped[str | None] = mapped_column(
        ForeignKey("device_health_incidents.id", ondelete="RESTRICT"), nullable=True, index=True
    )
    vehicle_sighting_id: Mapped[str | None] = mapped_column(
        ForeignKey("vehicle_sightings.id", ondelete="RESTRICT"), nullable=True, index=True
    )
    linked_by_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    linked_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )


class CaseActivity(Base):
    """Append-only operator-visible chronology & investigation notes for an IncidentCase."""

    __tablename__ = "case_activities"
    __table_args__ = (
        Index("ix_case_activities_case_created", "case_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    case_id: Mapped[str] = mapped_column(
        ForeignKey("incident_cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    actor_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    action: Mapped[str] = mapped_column(String(48), nullable=False, index=True)
    is_note: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false"), nullable=False
    )
    body: Mapped[str | None] = mapped_column(Text, nullable=True)
    details_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False, index=True
    )


_SQLITE_CASE_ACTIVITY_NO_UPDATE_DDL = DDL(
    """
    CREATE TRIGGER IF NOT EXISTS trg_case_activities_no_update
    BEFORE UPDATE ON case_activities
    WHEN NEW.id != OLD.id
      OR NEW.case_id != OLD.case_id
      OR NEW.action != OLD.action
      OR NEW.is_note != OLD.is_note
      OR COALESCE(NEW.body, '') != COALESCE(OLD.body, '')
      OR COALESCE(NEW.details_json, '') != COALESCE(OLD.details_json, '')
      OR NEW.created_at != OLD.created_at
      OR (NEW.actor_id IS NOT NULL AND NEW.actor_id != COALESCE(OLD.actor_id, ''))
    BEGIN
        SELECT RAISE(ABORT, 'case_activities is append-only; UPDATE is prohibited');
    END;
    """
)
_SQLITE_CASE_ACTIVITY_NO_DELETE_DDL = DDL(
    """
    CREATE TRIGGER IF NOT EXISTS trg_case_activities_no_delete
    BEFORE DELETE ON case_activities
    WHEN EXISTS (SELECT 1 FROM incident_cases WHERE id = OLD.case_id)
    BEGIN
        SELECT RAISE(ABORT, 'case_activities is append-only; DELETE is prohibited');
    END;
    """
)
_PG_CASE_ACTIVITY_APPEND_ONLY_FN_DDL = DDL(
    """
    CREATE OR REPLACE FUNCTION vimas_case_activities_append_only()
    RETURNS TRIGGER AS $$
    BEGIN
        IF TG_OP = 'UPDATE' THEN
            IF NEW.id = OLD.id
               AND NEW.case_id = OLD.case_id
               AND NEW.action = OLD.action
               AND NEW.is_note = OLD.is_note
               AND NEW.body IS NOT DISTINCT FROM OLD.body
               AND NEW.details_json::text = OLD.details_json::text
               AND NEW.created_at = OLD.created_at
               AND OLD.actor_id IS NOT NULL
               AND NEW.actor_id IS NULL THEN
                RETURN NEW;
            END IF;
            RAISE EXCEPTION 'case_activities is append-only; UPDATE is prohibited';
        ELSIF TG_OP = 'DELETE' THEN
            IF NOT EXISTS (SELECT 1 FROM incident_cases WHERE id = OLD.case_id) THEN
                RETURN OLD;
            END IF;
            RAISE EXCEPTION 'case_activities is append-only; DELETE is prohibited';
        END IF;
        RETURN NULL;
    END;
    $$ LANGUAGE plpgsql;
    """
)
_PG_CASE_ACTIVITY_APPEND_ONLY_TRG_DDL = DDL(
    """
    DROP TRIGGER IF EXISTS trg_case_activities_append_only ON case_activities;
    CREATE TRIGGER trg_case_activities_append_only
    BEFORE UPDATE OR DELETE ON case_activities
    FOR EACH ROW EXECUTE FUNCTION vimas_case_activities_append_only();
    """
)

sa_event.listen(
    CaseActivity.__table__,
    "after_create",
    _SQLITE_CASE_ACTIVITY_NO_UPDATE_DDL.execute_if(dialect="sqlite"),
)
sa_event.listen(
    CaseActivity.__table__,
    "after_create",
    _SQLITE_CASE_ACTIVITY_NO_DELETE_DDL.execute_if(dialect="sqlite"),
)
sa_event.listen(
    CaseActivity.__table__,
    "after_create",
    _PG_CASE_ACTIVITY_APPEND_ONLY_FN_DDL.execute_if(dialect="postgresql"),
)
sa_event.listen(
    CaseActivity.__table__,
    "after_create",
    _PG_CASE_ACTIVITY_APPEND_ONLY_TRG_DDL.execute_if(dialect="postgresql"),
)


# ---------------------------------------------------------------------------
# F11 — Vehicle Intelligence, ANPR, Track Consensus & Plate Watchlist
# ---------------------------------------------------------------------------


class PlateWatchlistEntry(Base):
    """Operator-managed license plate watchlist entry for explainable attention alerts."""

    __tablename__ = "plate_watchlist_entries"
    __table_args__ = (
        Index("ix_plate_watchlist_compact_enabled", "plate_compact", "enabled"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    plate_compact: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    plate_display: Mapped[str] = mapped_column(String(40), nullable=False)
    category: Mapped[str] = mapped_column(
        String(24), default="ATTENTION_ALERT", server_default="ATTENTION_ALERT", nullable=False, index=True
    )
    label: Mapped[str] = mapped_column(String(140), nullable=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    site_id: Mapped[str | None] = mapped_column(
        ForeignKey("sites.id", ondelete="SET NULL"), nullable=True, index=True
    )
    enabled: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=text("true"), nullable=False, index=True
    )
    created_by_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )


class VehicleSighting(Base):
    """Canonical track-level vehicle & license plate recognition record.

    Preserves raw model-proposed OCR and appearance predictions immutably alongside
    optional human-verified overrides. Never represents proof of vehicle ownership.
    """

    __tablename__ = "vehicle_sightings"
    __table_args__ = (
        Index("ix_vehicle_sightings_site_seen", "site_id", "first_seen_at"),
        Index("ix_vehicle_sightings_plate_seen", "plate_compact", "first_seen_at"),
        CheckConstraint(
            "visibility_scope IN ('PRIVATE_JOB', 'SHARED_SITE')",
            name="visibility_scope",
        ),
        CheckConstraint(
            "review_status IN ('UNREVIEWED', 'CONFIRMED', 'CORRECTED', 'REJECTED', 'UNCERTAIN')",
            name="review_status",
        ),
        CheckConstraint(
            "plate_confidence IS NULL OR (plate_confidence >= 0.0 AND plate_confidence <= 1.0)",
            name="plate_confidence",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    source_scope_key: Mapped[str] = mapped_column(String(200), nullable=False, unique=True)

    site_id: Mapped[str | None] = mapped_column(
        ForeignKey("sites.id", ondelete="SET NULL"), nullable=True, index=True
    )
    area_id: Mapped[str | None] = mapped_column(
        ForeignKey("site_areas.id", ondelete="SET NULL"), nullable=True, index=True
    )
    site_zone_id: Mapped[str | None] = mapped_column(
        ForeignKey("site_zones.id", ondelete="SET NULL"), nullable=True, index=True
    )
    camera_inventory_id: Mapped[str | None] = mapped_column(
        ForeignKey("camera_inventory.id", ondelete="SET NULL"), nullable=True, index=True
    )
    camera_id: Mapped[str | None] = mapped_column(
        ForeignKey("cameras.id", ondelete="SET NULL"), nullable=True, index=True
    )
    source_id: Mapped[str | None] = mapped_column(
        ForeignKey("media_sources.id", ondelete="SET NULL"), nullable=True, index=True
    )
    job_id: Mapped[str | None] = mapped_column(
        ForeignKey("video_analysis_jobs.id", ondelete="SET NULL"), nullable=True, index=True
    )
    visibility_scope: Mapped[str] = mapped_column(
        String(16), default="SHARED_SITE", server_default="SHARED_SITE", nullable=False, index=True
    )
    owner_user_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    track_id: Mapped[str | None] = mapped_column(
        ForeignKey("object_tracks.id", ondelete="SET NULL"), nullable=True, index=True
    )
    local_track_label: Mapped[str | None] = mapped_column(String(64), nullable=True)
    event_id: Mapped[str | None] = mapped_column(
        ForeignKey("events.id", ondelete="SET NULL"), nullable=True, index=True
    )
    created_by_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )

    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False, index=True
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
    best_frame_pts_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    timestamp_quality: Mapped[str] = mapped_column(
        String(32), default="UNKNOWN", server_default="UNKNOWN", nullable=False
    )
    frames_evaluated: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", nullable=False
    )
    frames_with_plate: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", nullable=False
    )

    # Immutable model-proposed ANPR fields
    raw_ocr_text: Mapped[str | None] = mapped_column(String(64), nullable=True)
    normalized_plate: Mapped[str | None] = mapped_column(String(40), nullable=True)
    plate_compact: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    plate_format_class: Mapped[str] = mapped_column(
        String(32), default="NO_PLATE_READ", server_default="NO_PLATE_READ", nullable=False, index=True
    )
    plate_country: Mapped[str | None] = mapped_column(String(32), nullable=True)
    plate_format_valid: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false"), nullable=False
    )
    plate_format_warnings_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    plate_confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    plate_detector_confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    plate_candidates_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    plate_bbox_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    vehicle_bbox_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    plate_detector_model: Mapped[str | None] = mapped_column(String(120), nullable=True)
    plate_ocr_model: Mapped[str | None] = mapped_column(String(120), nullable=True)

    # OpenVINO vehicle colour & body type
    vehicle_color: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    vehicle_color_confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    vehicle_type: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    vehicle_type_confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    vehicle_detector_class: Mapped[str | None] = mapped_column(String(48), nullable=True)
    vehicle_attributes_model: Mapped[str | None] = mapped_column(String(120), nullable=True)

    # Experimental VehicleDINO make & model
    vehicle_make: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    vehicle_make_confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    vehicle_model: Mapped[str | None] = mapped_column(String(96), nullable=True)
    vehicle_model_confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    vehicle_dino_type: Mapped[str | None] = mapped_column(String(48), nullable=True)
    make_model_experimental: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=text("true"), nullable=False
    )
    vehicle_make_model_name: Mapped[str | None] = mapped_column(String(120), nullable=True)

    # Evidence references (F02 EvidenceAsset)
    vehicle_crop_evidence_id: Mapped[str | None] = mapped_column(
        ForeignKey("evidence_assets.id", ondelete="SET NULL"), nullable=True, index=True
    )
    plate_crop_evidence_id: Mapped[str | None] = mapped_column(
        ForeignKey("evidence_assets.id", ondelete="SET NULL"), nullable=True, index=True
    )
    full_frame_evidence_id: Mapped[str | None] = mapped_column(
        ForeignKey("evidence_assets.id", ondelete="SET NULL"), nullable=True, index=True
    )

    # Watchlist match snapshot
    watchlist_entry_id: Mapped[str | None] = mapped_column(
        ForeignKey("plate_watchlist_entries.id", ondelete="SET NULL"), nullable=True, index=True
    )
    watchlist_category: Mapped[str | None] = mapped_column(String(24), nullable=True)
    watchlist_label: Mapped[str | None] = mapped_column(String(140), nullable=True)

    # Human verification overlay (never alters raw model outputs)
    provenance_status: Mapped[str] = mapped_column(
        String(24), default="MODEL_PROPOSED", server_default="MODEL_PROPOSED", nullable=False
    )
    review_status: Mapped[str] = mapped_column(
        String(24), default="UNREVIEWED", server_default="UNREVIEWED", nullable=False, index=True
    )
    verified_plate: Mapped[str | None] = mapped_column(String(40), nullable=True)
    verified_plate_compact: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    verified_color: Mapped[str | None] = mapped_column(String(32), nullable=True)
    verified_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    verified_make: Mapped[str | None] = mapped_column(String(64), nullable=True)
    verified_model: Mapped[str | None] = mapped_column(String(96), nullable=True)
    reviewed_by_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    review_notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Telemetry & Retention
    inference_latency_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    legal_hold: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false"), nullable=False, index=True
    )
    expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )


class VehicleSightingObservation(Base):
    """Bounded per-frame reading snapshot contributing to a track's consensus sighting."""

    __tablename__ = "vehicle_sighting_observations"
    __table_args__ = (
        Index("ix_vehicle_sighting_obs_sighting_pts", "sighting_id", "frame_pts_seconds"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    sighting_id: Mapped[str] = mapped_column(
        ForeignKey("vehicle_sightings.id", ondelete="CASCADE"), nullable=False, index=True
    )
    frame_index: Mapped[int | None] = mapped_column(Integer, nullable=True)
    frame_pts_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    observed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
    raw_ocr_text: Mapped[str | None] = mapped_column(String(64), nullable=True)
    normalized_plate: Mapped[str | None] = mapped_column(String(40), nullable=True)
    plate_confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    plate_detector_confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    sharpness_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    plate_bbox_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    vehicle_bbox_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    attributes_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )


class VehicleSightingReview(Base):
    """Append-only operator verification / correction log for a VehicleSighting."""

    __tablename__ = "vehicle_sighting_reviews"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    sighting_id: Mapped[str] = mapped_column(
        ForeignKey("vehicle_sightings.id", ondelete="CASCADE"), nullable=False, index=True
    )
    actor_id: Mapped[str | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    action: Mapped[str] = mapped_column(String(32), nullable=False)
    before_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    after_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False, index=True
    )


class FileDeletionOutbox(Base):
    """Transactional outbox ensuring managed storage files are unlinked only after DB COMMIT."""

    __tablename__ = "file_deletion_outbox"
    __table_args__ = (
        Index("ix_file_deletion_outbox_pending", "deleted_at", "created_at"),
        CheckConstraint("attempts >= 0", name="attempts"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    storage_domain: Mapped[str] = mapped_column(String(32), nullable=False)
    storage_key: Mapped[str] = mapped_column(Text, nullable=False)
    reason: Mapped[str] = mapped_column(
        String(80), default="record_deleted", server_default="record_deleted", nullable=False
    )
    attempts: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", nullable=False
    )
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
    deleted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
