"""FNC-002: Persist F02 ingestion & F05 post-ingestion evaluation status/error on video_analysis_jobs.

Revision ID: e2b47c9d1a63
Revises: d7a83f1c9e42
Create Date: 2026-12-29
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "e2b47c9d1a63"
down_revision = "d7a83f1c9e42"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("video_analysis_jobs") as batch_op:
        batch_op.add_column(sa.Column("f02_ingest_status", sa.String(length=24), nullable=True))
        batch_op.add_column(sa.Column("f02_ingest_error", sa.Text(), nullable=True))
        batch_op.add_column(sa.Column("f05_evaluation_status", sa.String(length=24), nullable=True))
        batch_op.add_column(sa.Column("f05_evaluation_error", sa.Text(), nullable=True))

    # Backfill existing already-ingested jobs cleanly as SUCCEEDED
    op.execute(
        sa.text(
            "UPDATE video_analysis_jobs "
            "SET f02_ingest_status = 'SUCCEEDED' "
            "WHERE f02_ingested_at IS NOT NULL AND f02_ingest_status IS NULL"
        )
    )


def downgrade() -> None:
    with op.batch_alter_table("video_analysis_jobs") as batch_op:
        batch_op.drop_column("f05_evaluation_error")
        batch_op.drop_column("f05_evaluation_status")
        batch_op.drop_column("f02_ingest_error")
        batch_op.drop_column("f02_ingest_status")
