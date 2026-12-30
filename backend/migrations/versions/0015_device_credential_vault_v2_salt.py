"""SEC-006: Add per-record random HKDF salt column (salt_b64) to device_credentials for aes256gcm-hkdf-v2.

Revision ID: e94c7a12f50d
Revises: d82a4f91e30b
Create Date: 2026-12-28
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "e94c7a12f50d"
down_revision = "d82a4f91e30b"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "device_credentials",
        sa.Column("salt_b64", sa.String(length=64), nullable=True),
    )


def downgrade() -> None:
    with op.batch_alter_table("device_credentials") as batch_op:
        batch_op.drop_column("salt_b64")
