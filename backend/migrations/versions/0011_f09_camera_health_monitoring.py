"""F09: Add camera & recorder health state, observation history, and incident tables.

Revision ID: f19c8e3a7b42
Revises: e82a6f14b903
Create Date: 2026-12-14
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "f19c8e3a7b42"
down_revision = "e82a6f14b903"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "device_health_states",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("device_type", sa.String(length=16), nullable=False),
        sa.Column("device_id", sa.String(length=36), nullable=False),
        sa.Column("site_id", sa.String(length=36), sa.ForeignKey("sites.id", ondelete="SET NULL"), nullable=True),
        sa.Column("area_id", sa.String(length=36), sa.ForeignKey("site_areas.id", ondelete="SET NULL"), nullable=True),
        sa.Column("camera_inventory_id", sa.String(length=36), sa.ForeignKey("camera_inventory.id", ondelete="CASCADE"), nullable=True),
        sa.Column("recorder_id", sa.String(length=36), sa.ForeignKey("recorder_devices.id", ondelete="CASCADE"), nullable=True),
        sa.Column("health_status", sa.String(length=16), nullable=False, server_default="UNKNOWN"),
        sa.Column("evidence_certainty", sa.String(length=16), nullable=False, server_default="NONE"),
        sa.Column("check_source", sa.String(length=24), nullable=False, server_default="COMBINED"),
        sa.Column("reason_code", sa.String(length=64), nullable=True),
        sa.Column("sanitized_reason", sa.Text(), nullable=True),
        sa.Column("consecutive_successes", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("consecutive_failures", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("deferred_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_latency_ms", sa.Float(), nullable=True),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_success_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_failure_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_transition_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_manual_check_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_heartbeat_persisted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("backoff_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("rtsp_status_json", sa.JSON(), nullable=False),
        sa.Column("onvif_status_json", sa.JSON(), nullable=False),
        sa.Column("recorder_status_json", sa.JSON(), nullable=False),
        sa.Column("recording_availability_status", sa.String(length=24), nullable=False, server_default="NOT_CHECKED"),
        sa.Column("recording_checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("recording_details_json", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("device_type", "device_id", name="uq_device_health_states_type_id"),
    )
    op.create_index("ix_device_health_states_device_type", "device_health_states", ["device_type"])
    op.create_index("ix_device_health_states_device_id", "device_health_states", ["device_id"])
    op.create_index("ix_device_health_states_site_id", "device_health_states", ["site_id"])
    op.create_index("ix_device_health_states_area_id", "device_health_states", ["area_id"])
    op.create_index("ix_device_health_states_camera_inventory_id", "device_health_states", ["camera_inventory_id"])
    op.create_index("ix_device_health_states_recorder_id", "device_health_states", ["recorder_id"])
    op.create_index("ix_device_health_states_health_status", "device_health_states", ["health_status"])
    op.create_index("ix_device_health_states_site_status", "device_health_states", ["site_id", "health_status"])
    op.create_index("ix_device_health_states_checked", "device_health_states", ["checked_at"])

    op.create_table(
        "device_health_observations",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("device_type", sa.String(length=16), nullable=False),
        sa.Column("device_id", sa.String(length=36), nullable=False),
        sa.Column("site_id", sa.String(length=36), sa.ForeignKey("sites.id", ondelete="SET NULL"), nullable=True),
        sa.Column("area_id", sa.String(length=36), sa.ForeignKey("site_areas.id", ondelete="SET NULL"), nullable=True),
        sa.Column("camera_inventory_id", sa.String(length=36), sa.ForeignKey("camera_inventory.id", ondelete="CASCADE"), nullable=True),
        sa.Column("recorder_id", sa.String(length=36), sa.ForeignKey("recorder_devices.id", ondelete="CASCADE"), nullable=True),
        sa.Column("check_type", sa.String(length=24), nullable=False),
        sa.Column("trigger", sa.String(length=16), nullable=False, server_default="scheduled"),
        sa.Column("health_status", sa.String(length=16), nullable=False),
        sa.Column("previous_status", sa.String(length=16), nullable=True),
        sa.Column("is_transition", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("evidence_certainty", sa.String(length=16), nullable=False, server_default="DEFINITIVE"),
        sa.Column("reason_code", sa.String(length=64), nullable=True),
        sa.Column("sanitized_reason", sa.Text(), nullable=True),
        sa.Column("latency_ms", sa.Float(), nullable=True),
        sa.Column("details_json", sa.JSON(), nullable=False),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_device_health_observations_site_id", "device_health_observations", ["site_id"])
    op.create_index("ix_device_health_observations_camera_inventory_id", "device_health_observations", ["camera_inventory_id"])
    op.create_index("ix_device_health_observations_recorder_id", "device_health_observations", ["recorder_id"])
    op.create_index("ix_device_health_observations_checked_at", "device_health_observations", ["checked_at"])
    op.create_index("ix_device_health_obs_dev_time", "device_health_observations", ["device_type", "device_id", "checked_at"])
    op.create_index("ix_device_health_obs_site_time", "device_health_observations", ["site_id", "checked_at"])

    op.create_table(
        "device_health_incidents",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("device_type", sa.String(length=16), nullable=False),
        sa.Column("device_id", sa.String(length=36), nullable=False),
        sa.Column("site_id", sa.String(length=36), sa.ForeignKey("sites.id", ondelete="SET NULL"), nullable=True),
        sa.Column("area_id", sa.String(length=36), sa.ForeignKey("site_areas.id", ondelete="SET NULL"), nullable=True),
        sa.Column("camera_inventory_id", sa.String(length=36), sa.ForeignKey("camera_inventory.id", ondelete="CASCADE"), nullable=True),
        sa.Column("recorder_id", sa.String(length=36), sa.ForeignKey("recorder_devices.id", ondelete="CASCADE"), nullable=True),
        sa.Column("check_type", sa.String(length=24), nullable=False),
        sa.Column("severity", sa.String(length=16), nullable=False, server_default="high"),
        sa.Column("state", sa.String(length=16), nullable=False, server_default="OPEN"),
        sa.Column("opened_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("first_failure_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("duration_seconds", sa.Float(), nullable=True),
        sa.Column("duration_uncertain", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("failure_count", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("recovery_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("open_reason_code", sa.String(length=64), nullable=True),
        sa.Column("open_sanitized_reason", sa.Text(), nullable=True),
        sa.Column("resolve_sanitized_reason", sa.Text(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_device_health_incidents_site_id", "device_health_incidents", ["site_id"])
    op.create_index("ix_device_health_incidents_camera_inventory_id", "device_health_incidents", ["camera_inventory_id"])
    op.create_index("ix_device_health_incidents_recorder_id", "device_health_incidents", ["recorder_id"])
    op.create_index("ix_device_health_incidents_state", "device_health_incidents", ["state"])
    op.create_index("ix_device_health_incidents_opened_at", "device_health_incidents", ["opened_at"])
    op.create_index("ix_device_health_inc_dev_state", "device_health_incidents", ["device_type", "device_id", "state"])
    op.create_index("ix_device_health_inc_site_opened", "device_health_incidents", ["site_id", "opened_at"])


def downgrade() -> None:
    op.drop_table("device_health_incidents")
    op.drop_table("device_health_observations")
    op.drop_table("device_health_states")
