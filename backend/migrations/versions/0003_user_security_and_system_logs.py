"""Add user activation and separate system logs.

Revision ID: d3a85c1907be
Revises: a41d8c6f2b90
Create Date: 2026-11-16
"""

from alembic import op
import sqlalchemy as sa


revision = "d3a85c1907be"
down_revision = "a41d8c6f2b90"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column(
            "is_active",
            sa.Boolean(),
            nullable=False,
            server_default=sa.true(),
        ),
    )
    op.create_table(
        "system_logs",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=True),
        sa.Column("level", sa.String(length=16), nullable=False),
        sa.Column("source", sa.String(length=120), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("details", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_system_logs_created_at",
        "system_logs",
        ["created_at"],
    )
    op.create_index(
        "ix_system_logs_level",
        "system_logs",
        ["level"],
    )
    op.create_index(
        "ix_system_logs_user_id",
        "system_logs",
        ["user_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_system_logs_user_id", table_name="system_logs")
    op.drop_index("ix_system_logs_level", table_name="system_logs")
    op.drop_index("ix_system_logs_created_at", table_name="system_logs")
    op.drop_table("system_logs")
    op.drop_column("users", "is_active")
