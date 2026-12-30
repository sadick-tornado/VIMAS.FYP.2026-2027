"""F06: Add events.analytics_region_id FK and composite search indexes.

Revision ID: e82a6f14b903
Revises: d41e7b209f18
Create Date: 2026-12-14
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "e82a6f14b903"
down_revision = "d41e7b209f18"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("events") as batch:
        batch.add_column(sa.Column("analytics_region_id", sa.String(length=36), nullable=True))
        batch.create_foreign_key(
            "fk_events_analytics_region_id",
            "camera_analytics_regions",
            ["analytics_region_id"],
            ["id"],
            ondelete="SET NULL",
        )
        batch.create_index("ix_events_analytics_region_id", ["analytics_region_id"])
        batch.create_index("ix_events_object_class", ["object_class"])
        batch.create_index(
            "ix_events_camera_inv_occurred",
            ["camera_inventory_id", "occurred_at"],
        )
        batch.create_index(
            "ix_events_type_occurred",
            ["event_type", "occurred_at"],
        )
        batch.create_index(
            "ix_events_review_occurred",
            ["effective_review_status", "occurred_at"],
        )


def downgrade() -> None:
    with op.batch_alter_table("events") as batch:
        batch.drop_index("ix_events_review_occurred")
        batch.drop_index("ix_events_type_occurred")
        batch.drop_index("ix_events_camera_inv_occurred")
        batch.drop_index("ix_events_object_class")
        batch.drop_index("ix_events_analytics_region_id")
        batch.drop_constraint("fk_events_analytics_region_id", type_="foreignkey")
        batch.drop_column("analytics_region_id")
