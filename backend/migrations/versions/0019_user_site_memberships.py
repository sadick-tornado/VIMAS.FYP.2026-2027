"""SEC-012: Add user_site_memberships table for multi-site tenancy isolation.

Revision ID: d7a83f1c9e42
Revises: c6f20e9b4a17
Create Date: 2026-12-28
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "d7a83f1c9e42"
down_revision = "c6f20e9b4a17"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "user_site_memberships",
        sa.Column("id", sa.String(length=36), primary_key=True, nullable=False),
        sa.Column(
            "user_id",
            sa.String(length=36),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "site_id",
            sa.String(length=36),
            sa.ForeignKey("sites.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "site_role",
            sa.String(length=32),
            nullable=False,
            server_default="operator",
        ),
        sa.Column(
            "created_by_id",
            sa.String(length=36),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("user_id", "site_id", name="uq_user_site_membership"),
    )
    op.create_index("ix_user_site_memberships_user_id", "user_site_memberships", ["user_id"])
    op.create_index("ix_user_site_memberships_site_id", "user_site_memberships", ["site_id"])
    op.create_index(
        "ix_user_site_memberships_user_site",
        "user_site_memberships",
        ["user_id", "site_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_user_site_memberships_user_site", table_name="user_site_memberships")
    op.drop_index("ix_user_site_memberships_site_id", table_name="user_site_memberships")
    op.drop_index("ix_user_site_memberships_user_id", table_name="user_site_memberships")
    op.drop_table("user_site_memberships")
