"""Add role support to model_configs for multiple active model roles.

Revision ID: e7c91a4b2f03
Revises: d3a85c1907be
Create Date: 2026-11-26
"""

from alembic import op
import sqlalchemy as sa


revision = "e7c91a4b2f03"
down_revision = "d3a85c1907be"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "model_configs",
        sa.Column(
            "role",
            sa.String(length=32),
            nullable=False,
            server_default="general",
        ),
    )
    op.create_index(
        "ix_model_configs_role",
        "model_configs",
        ["role"],
    )
    op.create_index(
        "uq_model_configs_active_role",
        "model_configs",
        ["role"],
        unique=True,
        sqlite_where=sa.text("is_active"),
        postgresql_where=sa.text("is_active"),
    )


def downgrade() -> None:
    op.drop_index("uq_model_configs_active_role", table_name="model_configs")
    op.drop_index("ix_model_configs_role", table_name="model_configs")
    op.drop_column("model_configs", "role")
