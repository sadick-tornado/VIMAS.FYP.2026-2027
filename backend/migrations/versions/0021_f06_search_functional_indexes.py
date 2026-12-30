"""Add functional lowercase indexes on events for F06 search performance (VIMAS-AUD-FNC-008).

Revision ID: f3c91a2e4b70
Revises: e2b47c9d1a63
Create Date: 2026-12-29
"""

from __future__ import annotations

from alembic import op

revision = "f3c91a2e4b70"
down_revision = "e2b47c9d1a63"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_events_object_class_lower ON events (lower(object_class))"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_events_event_type_lower ON events (lower(event_type))"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS idx_events_severity_lower ON events (lower(severity))"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS idx_events_severity_lower")
    op.execute("DROP INDEX IF EXISTS idx_events_event_type_lower")
    op.execute("DROP INDEX IF EXISTS idx_events_object_class_lower")
