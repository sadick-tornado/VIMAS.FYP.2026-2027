"""F09 health hardening: worker_leases table, separate consecutive_degraded/streak/keyframe columns,
and partial unique open-incident index (VIMAS-AUD-FNC-011).

Revision ID: b7d2e8a4c915
Revises: f3c91a2e4b70
Create Date: 2026-12-30
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "b7d2e8a4c915"
down_revision = "f3c91a2e4b70"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "worker_leases",
        sa.Column("worker_name", sa.String(length=80), nullable=False),
        sa.Column("holder_id", sa.String(length=120), nullable=False),
        sa.Column("acquired_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_cycle_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cycles_completed", sa.Integer(), server_default="0", nullable=False),
        sa.Column("last_cycle_summary_json", sa.JSON(), nullable=False),
        sa.PrimaryKeyConstraint("worker_name"),
    )
    op.create_index("ix_worker_leases_expires", "worker_leases", ["expires_at"], unique=False)

    with op.batch_alter_table("device_health_states") as batch_op:
        batch_op.add_column(
            sa.Column("consecutive_degraded", sa.Integer(), server_default="0", nullable=False)
        )
        batch_op.add_column(
            sa.Column("failure_streak_started_at", sa.DateTime(timezone=True), nullable=True)
        )
        batch_op.add_column(
            sa.Column("last_keyframe_checked_at", sa.DateTime(timezone=True), nullable=True)
        )

    # Deduplicate any pre-existing duplicate OPEN incidents per device before enforcing partial unique index
    op.execute(
        """
        UPDATE device_health_incidents
        SET state = 'RESOLVED',
            resolved_at = COALESCE(resolved_at, updated_at),
            resolve_sanitized_reason = COALESCE(resolve_sanitized_reason, 'Deduplicated prior open incident during migration 0022.')
        WHERE state = 'OPEN'
          AND id NOT IN (
              SELECT keep_id FROM (
                  SELECT MAX(id) AS keep_id
                  FROM device_health_incidents
                  WHERE state = 'OPEN'
                  GROUP BY device_type, device_id
              ) AS latest_open
          )
        """
    )

    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_device_health_open_incident "
        "ON device_health_incidents (device_type, device_id) WHERE state = 'OPEN'"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS uq_device_health_open_incident")

    with op.batch_alter_table("device_health_states") as batch_op:
        batch_op.drop_column("last_keyframe_checked_at")
        batch_op.drop_column("failure_streak_started_at")
        batch_op.drop_column("consecutive_degraded")

    op.drop_index("ix_worker_leases_expires", table_name="worker_leases")
    op.drop_table("worker_leases")
