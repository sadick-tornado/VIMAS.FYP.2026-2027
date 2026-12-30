"""SEC-009: Add auth_login_attempts table and users MFA columns.

Revision ID: a4d91c7e2b58
Revises: f31e8b40c92a
Create Date: 2026-12-28
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "a4d91c7e2b58"
down_revision = "f31e8b40c92a"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column(
            "mfa_enabled",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
    )
    op.add_column(
        "users",
        sa.Column("mfa_secret_encrypted", sa.Text(), nullable=True),
    )
    op.add_column(
        "users",
        sa.Column(
            "mfa_recovery_codes_json",
            sa.JSON(),
            nullable=False,
            server_default="[]",
        ),
    )

    op.create_table(
        "auth_login_attempts",
        sa.Column("id", sa.String(length=36), primary_key=True, nullable=False),
        sa.Column("ip_address", sa.String(length=64), nullable=False),
        sa.Column("email_hash", sa.String(length=64), nullable=False),
        sa.Column(
            "user_id",
            sa.String(length=36),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "succeeded",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column("reason", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_auth_login_attempts_ip_address", "auth_login_attempts", ["ip_address"])
    op.create_index("ix_auth_login_attempts_email_hash", "auth_login_attempts", ["email_hash"])
    op.create_index("ix_auth_login_attempts_user_id", "auth_login_attempts", ["user_id"])
    op.create_index("ix_auth_login_attempts_created_at", "auth_login_attempts", ["created_at"])
    op.create_index(
        "ix_auth_login_attempts_ip_email_created",
        "auth_login_attempts",
        ["ip_address", "email_hash", "created_at"],
    )
    op.create_index(
        "ix_auth_login_attempts_ip_created",
        "auth_login_attempts",
        ["ip_address", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_auth_login_attempts_ip_created", table_name="auth_login_attempts")
    op.drop_index("ix_auth_login_attempts_ip_email_created", table_name="auth_login_attempts")
    op.drop_index("ix_auth_login_attempts_created_at", table_name="auth_login_attempts")
    op.drop_index("ix_auth_login_attempts_user_id", table_name="auth_login_attempts")
    op.drop_index("ix_auth_login_attempts_email_hash", table_name="auth_login_attempts")
    op.drop_index("ix_auth_login_attempts_ip_address", table_name="auth_login_attempts")
    op.drop_table("auth_login_attempts")

    with op.batch_alter_table("users") as batch_op:
        batch_op.drop_column("mfa_recovery_codes_json")
        batch_op.drop_column("mfa_secret_encrypted")
        batch_op.drop_column("mfa_enabled")
