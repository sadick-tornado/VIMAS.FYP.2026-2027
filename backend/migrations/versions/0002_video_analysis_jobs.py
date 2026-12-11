"""Add persistent video analysis jobs.

Revision ID: a41d8c6f2b90
Revises: 59275fa45d0b
Create Date: 2026-11-02
"""

from alembic import op
import sqlalchemy as sa


# Revision identifiers used by Alembic.
revision = "a41d8c6f2b90"
down_revision = "59275fa45d0b"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create persistent video-analysis job storage."""

    op.create_table(
        "video_analysis_jobs",

        sa.Column(
            "id",
            sa.String(length=36),
            nullable=False,
        ),

        sa.Column(
            "user_id",
            sa.String(length=36),
            nullable=False,
        ),

        sa.Column(
            "source_filename",
            sa.String(length=255),
            nullable=False,
        ),

        sa.Column(
            "video_path",
            sa.Text(),
            nullable=False,
        ),

        sa.Column(
            "model_path",
            sa.Text(),
            nullable=False,
        ),

        sa.Column(
            "confidence",
            sa.Float(),
            nullable=False,
        ),

        sa.Column(
            "state",
            sa.String(length=24),
            nullable=False,
        ),

        sa.Column(
            "progress",
            sa.Float(),
            nullable=False,
        ),

        sa.Column(
            "processed_frames",
            sa.Integer(),
            nullable=False,
        ),

        sa.Column(
            "total_frames",
            sa.Integer(),
            nullable=False,
        ),

        sa.Column(
            "results",
            sa.JSON(),
            nullable=False,
        ),

        sa.Column(
            "error",
            sa.Text(),
            nullable=True,
        ),

        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
        ),

        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
        ),

        sa.Column(
            "finished_at",
            sa.DateTime(timezone=True),
            nullable=True,
        ),

        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name="fk_video_analysis_jobs_user_id_users",
            ondelete="CASCADE",
        ),

        sa.PrimaryKeyConstraint(
            "id",
            name="pk_video_analysis_jobs",
        ),
    )

    # Index for account-scoped history lookup.
    op.create_index(
        "ix_video_analysis_jobs_user_id",
        "video_analysis_jobs",
        ["user_id"],
        unique=False,
    )

    # Composite index for the user's newest jobs.
    op.create_index(
        "ix_video_analysis_jobs_user_created",
        "video_analysis_jobs",
        ["user_id", "created_at"],
        unique=False,
    )

    # Operational filtering and sorting.
    op.create_index(
        "ix_video_analysis_jobs_state",
        "video_analysis_jobs",
        ["state"],
        unique=False,
    )

    op.create_index(
        "ix_video_analysis_jobs_created_at",
        "video_analysis_jobs",
        ["created_at"],
        unique=False,
    )


def downgrade() -> None:
    """Remove persistent video-analysis job storage."""

    op.drop_index(
        "ix_video_analysis_jobs_created_at",
        table_name="video_analysis_jobs",
    )

    op.drop_index(
        "ix_video_analysis_jobs_state",
        table_name="video_analysis_jobs",
    )

    op.drop_index(
        "ix_video_analysis_jobs_user_created",
        table_name="video_analysis_jobs",
    )

    op.drop_index(
        "ix_video_analysis_jobs_user_id",
        table_name="video_analysis_jobs",
    )

    op.drop_table("video_analysis_jobs")