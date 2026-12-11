"""Upgrade model_configs and persistent video analysis batches/queue/reviews.

Revision ID: f8a4c2d91b05
Revises: e7c91a4b2f03
Create Date: 2026-12-08
"""

from alembic import op
import sqlalchemy as sa


revision = "f8a4c2d91b05"
down_revision = "e7c91a4b2f03"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Extend model_configs, create video_analysis_batches, and extend video_analysis_jobs."""
    with op.batch_alter_table("model_configs") as batch_op:
        batch_op.add_column(
            sa.Column("model_format", sa.String(length=24), nullable=False, server_default="pt")
        )
        batch_op.add_column(
            sa.Column("architecture", sa.String(length=48), nullable=True)
        )
        batch_op.add_column(
            sa.Column("task", sa.String(length=48), nullable=False, server_default="object detection")
        )
        batch_op.add_column(
            sa.Column("input_shape", sa.JSON(), nullable=True)
        )
        batch_op.add_column(
            sa.Column("batch_size", sa.Integer(), nullable=False, server_default="1")
        )
        batch_op.add_column(
            sa.Column("precision", sa.String(length=16), nullable=False, server_default="FP32")
        )
        batch_op.add_column(
            sa.Column("sha256", sa.String(length=64), nullable=True)
        )
        batch_op.add_column(
            sa.Column("metadata_json", sa.JSON(), nullable=False, server_default="{}")
        )

    op.create_table(
        "video_analysis_batches",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=True),
        sa.Column("source_type", sa.String(length=32), nullable=False, server_default="upload"),
        sa.Column("model_id", sa.String(length=36), nullable=True),
        sa.Column("model_name", sa.String(length=120), nullable=True),
        sa.Column("model_role", sa.String(length=32), nullable=True),
        sa.Column("sampling_fps", sa.Float(), nullable=True),
        sa.Column("total_videos", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name="fk_video_analysis_batches_user_id_users",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_video_analysis_batches"),
    )
    op.create_index(
        "ix_video_analysis_batches_user_id",
        "video_analysis_batches",
        ["user_id"],
        unique=False,
    )
    op.create_index(
        "ix_video_analysis_batches_created_at",
        "video_analysis_batches",
        ["created_at"],
        unique=False,
    )

    with op.batch_alter_table("video_analysis_jobs") as batch_op:
        batch_op.add_column(sa.Column("batch_id", sa.String(length=36), nullable=True))
        batch_op.add_column(
            sa.Column("source_type", sa.String(length=32), nullable=False, server_default="upload")
        )
        batch_op.add_column(sa.Column("dataset_clip_id", sa.String(length=160), nullable=True))
        batch_op.add_column(sa.Column("dataset_source_name", sa.String(length=120), nullable=True))
        batch_op.add_column(sa.Column("source_recording_id", sa.String(length=160), nullable=True))
        batch_op.add_column(sa.Column("source_group_id", sa.String(length=160), nullable=True))
        batch_op.add_column(sa.Column("original_video_path", sa.Text(), nullable=True))
        batch_op.add_column(sa.Column("effective_processing_path", sa.Text(), nullable=True))
        batch_op.add_column(sa.Column("original_sha256", sa.String(length=64), nullable=True))
        batch_op.add_column(sa.Column("model_id", sa.String(length=36), nullable=True))
        batch_op.add_column(sa.Column("model_name", sa.String(length=120), nullable=True))
        batch_op.add_column(
            sa.Column("model_role", sa.String(length=32), nullable=False, server_default="general")
        )
        batch_op.add_column(
            sa.Column("model_format", sa.String(length=24), nullable=False, server_default="pt")
        )
        batch_op.add_column(sa.Column("model_sha256", sa.String(length=64), nullable=True))
        batch_op.add_column(sa.Column("sampling_fps", sa.Float(), nullable=True))
        batch_op.add_column(
            sa.Column("inference_config", sa.JSON(), nullable=False, server_default="{}")
        )
        batch_op.add_column(sa.Column("queue_position", sa.Integer(), nullable=True))
        batch_op.add_column(
            sa.Column("analyzed_frames_count", sa.Integer(), nullable=False, server_default="0")
        )
        batch_op.add_column(
            sa.Column("skipped_frames_count", sa.Integer(), nullable=False, server_default="0")
        )
        batch_op.add_column(sa.Column("video_duration_s", sa.Float(), nullable=True))
        batch_op.add_column(sa.Column("source_fps", sa.Float(), nullable=True))
        batch_op.add_column(sa.Column("resolution_width", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("resolution_height", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("video_codec", sa.String(length=48), nullable=True))
        batch_op.add_column(sa.Column("processing_fps", sa.Float(), nullable=True))
        batch_op.add_column(sa.Column("output_video_path", sa.Text(), nullable=True))
        batch_op.add_column(sa.Column("results_json_path", sa.Text(), nullable=True))
        batch_op.add_column(
            sa.Column("detection_summary", sa.JSON(), nullable=False, server_default="{}")
        )
        batch_op.add_column(
            sa.Column("proposed_events", sa.JSON(), nullable=False, server_default="{}")
        )
        batch_op.add_column(
            sa.Column("human_review", sa.JSON(), nullable=False, server_default="{}")
        )
        batch_op.add_column(
            sa.Column("runtime_stats", sa.JSON(), nullable=False, server_default="{}")
        )
        batch_op.add_column(
            sa.Column(
                "hidden_from_queue",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            )
        )
        batch_op.add_column(sa.Column("started_at", sa.DateTime(timezone=True), nullable=True))
        batch_op.create_foreign_key(
            "fk_video_analysis_jobs_batch_id",
            "video_analysis_batches",
            ["batch_id"],
            ["id"],
            ondelete="SET NULL",
        )
        batch_op.create_index("ix_video_analysis_jobs_batch_id", ["batch_id"], unique=False)
        batch_op.create_index("ix_video_analysis_jobs_model_id", ["model_id"], unique=False)

    op.execute(
        sa.text(
            "UPDATE video_analysis_jobs "
            "SET original_video_path = video_path, "
            "    effective_processing_path = video_path, "
            "    analyzed_frames_count = processed_frames "
            "WHERE original_video_path IS NULL"
        )
    )


def downgrade() -> None:
    """Revert video_analysis_jobs, video_analysis_batches, and model_configs extensions."""
    with op.batch_alter_table("video_analysis_jobs") as batch_op:
        batch_op.drop_index("ix_video_analysis_jobs_model_id")
        batch_op.drop_index("ix_video_analysis_jobs_batch_id")
        batch_op.drop_constraint("fk_video_analysis_jobs_batch_id", type_="foreignkey")
        for col_name in (
            "started_at",
            "hidden_from_queue",
            "runtime_stats",
            "human_review",
            "proposed_events",
            "detection_summary",
            "results_json_path",
            "output_video_path",
            "processing_fps",
            "video_codec",
            "resolution_height",
            "resolution_width",
            "source_fps",
            "video_duration_s",
            "skipped_frames_count",
            "analyzed_frames_count",
            "queue_position",
            "inference_config",
            "sampling_fps",
            "model_sha256",
            "model_format",
            "model_role",
            "model_name",
            "model_id",
            "original_sha256",
            "effective_processing_path",
            "original_video_path",
            "source_group_id",
            "source_recording_id",
            "dataset_source_name",
            "dataset_clip_id",
            "source_type",
            "batch_id",
        ):
            batch_op.drop_column(col_name)

    op.drop_index("ix_video_analysis_batches_created_at", table_name="video_analysis_batches")
    op.drop_index("ix_video_analysis_batches_user_id", table_name="video_analysis_batches")
    op.drop_table("video_analysis_batches")

    with op.batch_alter_table("model_configs") as batch_op:
        for col_name in (
            "metadata_json",
            "sha256",
            "precision",
            "batch_size",
            "input_shape",
            "task",
            "architecture",
            "model_format",
        ):
            batch_op.drop_column(col_name)
