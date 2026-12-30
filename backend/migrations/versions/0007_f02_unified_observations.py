"""F02: Unified detection, track, event, evidence, and human-review data foundation.

Revision ID: b72e4d918c3a
Revises: a1f3c9d27e64
Create Date: 2026-12-13
"""

from alembic import op
import sqlalchemy as sa


revision = "b72e4d918c3a"
down_revision = "a1f3c9d27e64"
branch_labels = None
depends_on = None


def _ts(name: str, *, nullable: bool = False) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=nullable)


def upgrade() -> None:
    # 1. Canonical media/observation origin registry
    op.create_table(
        "media_sources",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("source_fingerprint", sa.String(length=180), nullable=False),
        sa.Column("source_type", sa.String(length=32), nullable=False),
        sa.Column("display_name", sa.String(length=255), nullable=False),
        sa.Column("storage_domain", sa.String(length=32), nullable=False),
        sa.Column("original_key", sa.Text(), nullable=False),
        sa.Column("processing_domain", sa.String(length=32), nullable=True),
        sa.Column("processing_key", sa.Text(), nullable=True),
        sa.Column(
            "is_normalized_derivative",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column("derivative_relationship", sa.String(length=80), nullable=True),
        sa.Column("original_sha256", sa.String(length=64), nullable=True),
        sa.Column("processing_sha256", sa.String(length=64), nullable=True),
        sa.Column("file_size_bytes", sa.BigInteger(), nullable=True),
        sa.Column("mime_type", sa.String(length=80), nullable=True),
        sa.Column("container_format", sa.String(length=48), nullable=True),
        sa.Column("video_codec", sa.String(length=48), nullable=True),
        sa.Column("duration_seconds", sa.Float(), nullable=True),
        sa.Column("nominal_fps", sa.Float(), nullable=True),
        sa.Column("declared_frame_count", sa.Integer(), nullable=True),
        sa.Column("decoded_frame_count", sa.Integer(), nullable=True),
        sa.Column("width", sa.Integer(), nullable=True),
        sa.Column("height", sa.Integer(), nullable=True),
        sa.Column("time_base_num", sa.Integer(), nullable=True),
        sa.Column("time_base_den", sa.Integer(), nullable=True),
        sa.Column("start_pts", sa.BigInteger(), nullable=True),
        sa.Column("start_time_s", sa.Float(), nullable=True),
        sa.Column(
            "timestamp_quality",
            sa.String(length=32),
            nullable=False,
            server_default="UNKNOWN",
        ),
        sa.Column("recording_started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("source_timezone", sa.String(length=80), nullable=True),
        sa.Column("dataset_clip_id", sa.String(length=160), nullable=True),
        sa.Column("dataset_source_name", sa.String(length=120), nullable=True),
        sa.Column("source_recording_id", sa.String(length=160), nullable=True),
        sa.Column("source_group_id", sa.String(length=160), nullable=True),
        sa.Column("site_id", sa.String(length=36), nullable=True),
        sa.Column("area_id", sa.String(length=36), nullable=True),
        sa.Column("site_zone_id", sa.String(length=36), nullable=True),
        sa.Column("camera_inventory_id", sa.String(length=36), nullable=True),
        sa.Column("camera_id", sa.String(length=36), nullable=True),
        sa.Column("created_by_id", sa.String(length=36), nullable=True),
        sa.Column("metadata_json", sa.JSON(), nullable=False, server_default="{}"),
        _ts("created_at"),
        _ts("updated_at"),
        sa.UniqueConstraint("source_fingerprint", name="uq_media_sources_fingerprint"),
        sa.ForeignKeyConstraint(["site_id"], ["sites.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["area_id"], ["site_areas.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["site_zone_id"], ["site_zones.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(
            ["camera_inventory_id"], ["camera_inventory.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(["camera_id"], ["cameras.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["created_by_id"], ["users.id"], ondelete="SET NULL"),
    )
    for col in (
        "source_type",
        "original_sha256",
        "dataset_clip_id",
        "source_recording_id",
        "source_group_id",
        "site_id",
        "area_id",
        "site_zone_id",
        "camera_inventory_id",
        "camera_id",
        "created_by_id",
        "created_at",
    ):
        op.create_index(f"ix_media_sources_{col}", "media_sources", [col])

    # 2. Content-addressed immutable model & inference configuration snapshots
    op.create_table(
        "model_snapshots",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("snapshot_hash", sa.String(length=64), nullable=False),
        sa.Column("model_id", sa.String(length=36), nullable=True),
        sa.Column("model_name", sa.String(length=120), nullable=False),
        sa.Column("model_role", sa.String(length=32), nullable=False),
        sa.Column(
            "task",
            sa.String(length=48),
            nullable=False,
            server_default="object detection",
        ),
        sa.Column("model_format", sa.String(length=24), nullable=False),
        sa.Column("architecture", sa.String(length=48), nullable=True),
        sa.Column("precision", sa.String(length=16), nullable=False, server_default="FP32"),
        sa.Column("model_version", sa.String(length=80), nullable=True),
        sa.Column("model_sha256", sa.String(length=64), nullable=True),
        sa.Column("class_map", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("input_size", sa.Integer(), nullable=False, server_default="640"),
        sa.Column("confidence_threshold", sa.Float(), nullable=False),
        sa.Column("iou_threshold", sa.Float(), nullable=False),
        sa.Column("sampling_fps", sa.Float(), nullable=True),
        sa.Column(
            "preprocessing_version",
            sa.String(length=64),
            nullable=False,
            server_default="letterbox_640_v1",
        ),
        sa.Column(
            "postprocessing_version",
            sa.String(length=64),
            nullable=False,
            server_default="class_aware_nms_v1",
        ),
        sa.Column("config_json", sa.JSON(), nullable=False, server_default="{}"),
        _ts("created_at"),
        sa.UniqueConstraint("snapshot_hash", name="uq_model_snapshots_hash"),
        sa.ForeignKeyConstraint(["model_id"], ["model_configs.id"], ondelete="SET NULL"),
    )
    for col in ("model_id", "model_role", "model_sha256"):
        op.create_index(f"ix_model_snapshots_{col}", "model_snapshots", [col])

    # 3. Extend runtime ``cameras`` with optional F01 site/area/zone/inventory links
    with op.batch_alter_table("cameras") as batch:
        batch.add_column(sa.Column("site_id", sa.String(length=36), nullable=True))
        batch.add_column(sa.Column("area_id", sa.String(length=36), nullable=True))
        batch.add_column(sa.Column("site_zone_id", sa.String(length=36), nullable=True))
        batch.add_column(sa.Column("camera_inventory_id", sa.String(length=36), nullable=True))
        batch.create_foreign_key(
            "fk_cameras_site_id", "sites", ["site_id"], ["id"], ondelete="SET NULL"
        )
        batch.create_foreign_key(
            "fk_cameras_area_id", "site_areas", ["area_id"], ["id"], ondelete="SET NULL"
        )
        batch.create_foreign_key(
            "fk_cameras_site_zone_id",
            "site_zones",
            ["site_zone_id"],
            ["id"],
            ondelete="SET NULL",
        )
        batch.create_foreign_key(
            "fk_cameras_camera_inventory_id",
            "camera_inventory",
            ["camera_inventory_id"],
            ["id"],
            ondelete="SET NULL",
        )
        batch.create_index("ix_cameras_site_id", ["site_id"])
        batch.create_index("ix_cameras_area_id", ["area_id"])
        batch.create_index("ix_cameras_site_zone_id", ["site_zone_id"])
        batch.create_index("ix_cameras_camera_inventory_id", ["camera_inventory_id"])

    # 4. Extend ``video_analysis_jobs`` with canonical source/F01 links and model_provenance
    with op.batch_alter_table("video_analysis_jobs") as batch:
        batch.add_column(sa.Column("source_id", sa.String(length=36), nullable=True))
        batch.add_column(sa.Column("site_id", sa.String(length=36), nullable=True))
        batch.add_column(sa.Column("area_id", sa.String(length=36), nullable=True))
        batch.add_column(sa.Column("site_zone_id", sa.String(length=36), nullable=True))
        batch.add_column(sa.Column("camera_inventory_id", sa.String(length=36), nullable=True))
        batch.add_column(sa.Column("camera_id", sa.String(length=36), nullable=True))
        batch.add_column(
            sa.Column("model_provenance", sa.JSON(), nullable=False, server_default="{}")
        )
        batch.add_column(sa.Column("f02_ingested_at", sa.DateTime(timezone=True), nullable=True))
        batch.create_foreign_key(
            "fk_vaj_source_id", "media_sources", ["source_id"], ["id"], ondelete="SET NULL"
        )
        batch.create_foreign_key(
            "fk_vaj_site_id", "sites", ["site_id"], ["id"], ondelete="SET NULL"
        )
        batch.create_foreign_key(
            "fk_vaj_area_id", "site_areas", ["area_id"], ["id"], ondelete="SET NULL"
        )
        batch.create_foreign_key(
            "fk_vaj_site_zone_id",
            "site_zones",
            ["site_zone_id"],
            ["id"],
            ondelete="SET NULL",
        )
        batch.create_foreign_key(
            "fk_vaj_camera_inventory_id",
            "camera_inventory",
            ["camera_inventory_id"],
            ["id"],
            ondelete="SET NULL",
        )
        batch.create_foreign_key(
            "fk_vaj_camera_id", "cameras", ["camera_id"], ["id"], ondelete="SET NULL"
        )
        for col in (
            "source_id",
            "site_id",
            "area_id",
            "site_zone_id",
            "camera_inventory_id",
            "camera_id",
        ):
            batch.create_index(f"ix_video_analysis_jobs_{col}", [col])

    # 5. Extend ``events`` into canonical candidate events
    with op.batch_alter_table("events") as batch:
        batch.add_column(
            sa.Column("event_type", sa.String(length=64), nullable=False, server_default="rule_alert")
        )
        batch.add_column(
            sa.Column("origin", sa.String(length=32), nullable=False, server_default="rule_engine")
        )
        batch.add_column(
            sa.Column(
                "provenance_status",
                sa.String(length=32),
                nullable=False,
                server_default="MODEL_PROPOSED",
            )
        )
        batch.add_column(
            sa.Column(
                "effective_review_status",
                sa.String(length=32),
                nullable=False,
                server_default="UNREVIEWED",
            )
        )
        batch.add_column(sa.Column("source_id", sa.String(length=36), nullable=True))
        batch.add_column(sa.Column("job_id", sa.String(length=36), nullable=True))
        batch.add_column(sa.Column("site_id", sa.String(length=36), nullable=True))
        batch.add_column(sa.Column("area_id", sa.String(length=36), nullable=True))
        batch.add_column(sa.Column("site_zone_id", sa.String(length=36), nullable=True))
        batch.add_column(sa.Column("camera_inventory_id", sa.String(length=36), nullable=True))
        batch.add_column(sa.Column("runtime_zone_id", sa.String(length=36), nullable=True))
        batch.add_column(sa.Column("model_id", sa.String(length=36), nullable=True))
        batch.add_column(sa.Column("model_snapshot_id", sa.String(length=36), nullable=True))
        batch.add_column(sa.Column("start_pts", sa.BigInteger(), nullable=True))
        batch.add_column(sa.Column("end_pts", sa.BigInteger(), nullable=True))
        batch.add_column(sa.Column("time_base_num", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("time_base_den", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("start_timestamp_s", sa.Float(), nullable=True))
        batch.add_column(sa.Column("end_timestamp_s", sa.Float(), nullable=True))
        batch.add_column(sa.Column("start_frame_index", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("end_frame_index", sa.Integer(), nullable=True))
        batch.add_column(
            sa.Column(
                "timestamp_quality",
                sa.String(length=32),
                nullable=False,
                server_default="LIVE_WALLCLOCK",
            )
        )
        batch.add_column(sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True))
        batch.add_column(
            sa.Column("original_proposal_json", sa.JSON(), nullable=False, server_default="{}")
        )
        batch.add_column(sa.Column("idempotency_key", sa.String(length=180), nullable=True))
        batch.add_column(sa.Column("created_by_id", sa.String(length=36), nullable=True))
        batch.add_column(sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True))

    op.execute("UPDATE events SET updated_at = occurred_at WHERE updated_at IS NULL")

    with op.batch_alter_table("events") as batch:
        batch.alter_column(
            "updated_at", existing_type=sa.DateTime(timezone=True), nullable=False
        )
        batch.create_unique_constraint("uq_events_idempotency_key", ["idempotency_key"])
        batch.create_foreign_key(
            "fk_events_source_id", "media_sources", ["source_id"], ["id"], ondelete="SET NULL"
        )
        batch.create_foreign_key(
            "fk_events_job_id",
            "video_analysis_jobs",
            ["job_id"],
            ["id"],
            ondelete="SET NULL",
        )
        batch.create_foreign_key(
            "fk_events_site_id", "sites", ["site_id"], ["id"], ondelete="SET NULL"
        )
        batch.create_foreign_key(
            "fk_events_area_id", "site_areas", ["area_id"], ["id"], ondelete="SET NULL"
        )
        batch.create_foreign_key(
            "fk_events_site_zone_id",
            "site_zones",
            ["site_zone_id"],
            ["id"],
            ondelete="SET NULL",
        )
        batch.create_foreign_key(
            "fk_events_camera_inventory_id",
            "camera_inventory",
            ["camera_inventory_id"],
            ["id"],
            ondelete="SET NULL",
        )
        batch.create_foreign_key(
            "fk_events_runtime_zone_id",
            "zones",
            ["runtime_zone_id"],
            ["id"],
            ondelete="SET NULL",
        )
        batch.create_foreign_key(
            "fk_events_model_id", "model_configs", ["model_id"], ["id"], ondelete="SET NULL"
        )
        batch.create_foreign_key(
            "fk_events_model_snapshot_id",
            "model_snapshots",
            ["model_snapshot_id"],
            ["id"],
            ondelete="SET NULL",
        )
        batch.create_foreign_key(
            "fk_events_created_by_id", "users", ["created_by_id"], ["id"], ondelete="SET NULL"
        )
        for col in (
            "event_type",
            "origin",
            "provenance_status",
            "effective_review_status",
            "source_id",
            "job_id",
            "site_id",
            "area_id",
            "site_zone_id",
            "camera_inventory_id",
            "model_id",
        ):
            batch.create_index(f"ix_events_{col}", [col])
        batch.create_index("ix_events_status_occurred", ["status", "occurred_at"])
        batch.create_index("ix_events_site_occurred", ["site_id", "occurred_at"])
        batch.create_index("ix_events_zone_occurred", ["site_zone_id", "occurred_at"])

    # 6. Canonical frame-level detections
    op.create_table(
        "detections",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("idempotency_key", sa.String(length=180), nullable=False),
        sa.Column("source_id", sa.String(length=36), nullable=False),
        sa.Column("job_id", sa.String(length=36), nullable=True),
        sa.Column("site_id", sa.String(length=36), nullable=True),
        sa.Column("area_id", sa.String(length=36), nullable=True),
        sa.Column("site_zone_id", sa.String(length=36), nullable=True),
        sa.Column("camera_inventory_id", sa.String(length=36), nullable=True),
        sa.Column("camera_id", sa.String(length=36), nullable=True),
        sa.Column("model_id", sa.String(length=36), nullable=True),
        sa.Column("model_snapshot_id", sa.String(length=36), nullable=False),
        sa.Column("model_role", sa.String(length=32), nullable=False),
        sa.Column("class_id", sa.Integer(), nullable=False),
        sa.Column("class_name", sa.String(length=100), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column(
            "bbox_format",
            sa.String(length=32),
            nullable=False,
            server_default="normalized_xyxy",
        ),
        sa.Column("bbox_x1", sa.Float(), nullable=False),
        sa.Column("bbox_y1", sa.Float(), nullable=False),
        sa.Column("bbox_x2", sa.Float(), nullable=False),
        sa.Column("bbox_y2", sa.Float(), nullable=False),
        sa.Column("bbox_px_x1", sa.Float(), nullable=True),
        sa.Column("bbox_px_y1", sa.Float(), nullable=True),
        sa.Column("bbox_px_x2", sa.Float(), nullable=True),
        sa.Column("bbox_px_y2", sa.Float(), nullable=True),
        sa.Column("frame_width", sa.Integer(), nullable=False),
        sa.Column("frame_height", sa.Integer(), nullable=False),
        sa.Column("transform_metadata", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("source_frame_index", sa.Integer(), nullable=True),
        sa.Column("source_pts", sa.BigInteger(), nullable=True),
        sa.Column("time_base_num", sa.Integer(), nullable=True),
        sa.Column("time_base_den", sa.Integer(), nullable=True),
        sa.Column("source_timestamp_s", sa.Float(), nullable=True),
        sa.Column(
            "timestamp_quality",
            sa.String(length=32),
            nullable=False,
            server_default="UNKNOWN",
        ),
        _ts("observed_at"),
        _ts("processing_timestamp"),
        sa.Column(
            "inference_status",
            sa.String(length=32),
            nullable=False,
            server_default="ANALYSED",
        ),
        sa.Column(
            "is_superseded",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.UniqueConstraint("idempotency_key", name="uq_detections_idempotency_key"),
        sa.ForeignKeyConstraint(["source_id"], ["media_sources.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["job_id"], ["video_analysis_jobs.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["site_id"], ["sites.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["area_id"], ["site_areas.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["site_zone_id"], ["site_zones.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(
            ["camera_inventory_id"], ["camera_inventory.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(["camera_id"], ["cameras.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["model_id"], ["model_configs.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(
            ["model_snapshot_id"], ["model_snapshots.id"], ondelete="RESTRICT"
        ),
    )
    for col in (
        "source_id",
        "job_id",
        "site_id",
        "area_id",
        "site_zone_id",
        "camera_inventory_id",
        "camera_id",
        "model_id",
        "model_snapshot_id",
        "model_role",
        "class_name",
        "observed_at",
    ):
        op.create_index(f"ix_detections_{col}", "detections", [col])
    op.create_index("ix_detections_source_ts", "detections", ["source_id", "source_timestamp_s"])
    op.create_index("ix_detections_camera_obs", "detections", ["camera_id", "observed_at"])
    op.create_index("ix_detections_site_obs", "detections", ["site_id", "observed_at"])
    op.create_index("ix_detections_zone_obs", "detections", ["site_zone_id", "observed_at"])
    op.create_index("ix_detections_class_obs", "detections", ["class_name", "observed_at"])
    op.create_index("ix_detections_model_obs", "detections", ["model_id", "observed_at"])
    op.create_index("ix_detections_job_frame", "detections", ["job_id", "source_frame_index"])

    # 7. Session-scoped object tracks & ordered track observations
    op.create_table(
        "object_tracks",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("track_scope", sa.String(length=160), nullable=False),
        sa.Column("tracker_track_id", sa.String(length=64), nullable=False),
        sa.Column("tracker_type", sa.String(length=48), nullable=False),
        sa.Column("source_id", sa.String(length=36), nullable=False),
        sa.Column("job_id", sa.String(length=36), nullable=True),
        sa.Column("site_id", sa.String(length=36), nullable=True),
        sa.Column("area_id", sa.String(length=36), nullable=True),
        sa.Column("site_zone_id", sa.String(length=36), nullable=True),
        sa.Column("camera_inventory_id", sa.String(length=36), nullable=True),
        sa.Column("camera_id", sa.String(length=36), nullable=True),
        sa.Column("model_id", sa.String(length=36), nullable=True),
        sa.Column("model_snapshot_id", sa.String(length=36), nullable=True),
        sa.Column("model_role", sa.String(length=32), nullable=False),
        sa.Column("class_id", sa.Integer(), nullable=False),
        sa.Column("class_name", sa.String(length=100), nullable=False),
        sa.Column(
            "lifecycle_state",
            sa.String(length=24),
            nullable=False,
            server_default="COMPLETED",
        ),
        sa.Column("first_frame_index", sa.Integer(), nullable=True),
        sa.Column("last_frame_index", sa.Integer(), nullable=True),
        sa.Column("first_pts", sa.BigInteger(), nullable=True),
        sa.Column("last_pts", sa.BigInteger(), nullable=True),
        sa.Column("first_timestamp_s", sa.Float(), nullable=True),
        sa.Column("last_timestamp_s", sa.Float(), nullable=True),
        _ts("first_observed_at"),
        _ts("last_observed_at"),
        sa.Column("observation_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("max_confidence", sa.Float(), nullable=True),
        sa.Column("mean_confidence", sa.Float(), nullable=True),
        sa.Column("summary_json", sa.JSON(), nullable=False, server_default="{}"),
        _ts("created_at"),
        _ts("updated_at"),
        sa.UniqueConstraint(
            "track_scope",
            "model_role",
            "tracker_track_id",
            name="uq_object_tracks_scope_role_tid",
        ),
        sa.ForeignKeyConstraint(["source_id"], ["media_sources.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["job_id"], ["video_analysis_jobs.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["site_id"], ["sites.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["area_id"], ["site_areas.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["site_zone_id"], ["site_zones.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(
            ["camera_inventory_id"], ["camera_inventory.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(["camera_id"], ["cameras.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["model_id"], ["model_configs.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(
            ["model_snapshot_id"], ["model_snapshots.id"], ondelete="SET NULL"
        ),
    )
    for col in (
        "track_scope",
        "source_id",
        "job_id",
        "site_id",
        "area_id",
        "site_zone_id",
        "camera_inventory_id",
        "camera_id",
        "class_name",
    ):
        op.create_index(f"ix_object_tracks_{col}", "object_tracks", [col])
    op.create_index(
        "ix_object_tracks_source_time", "object_tracks", ["source_id", "first_timestamp_s"]
    )

    op.create_table(
        "track_observations",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("track_id", sa.String(length=36), nullable=False),
        sa.Column("detection_id", sa.String(length=36), nullable=False),
        sa.Column("sequence_index", sa.Integer(), nullable=False),
        sa.Column("source_frame_index", sa.Integer(), nullable=True),
        sa.Column("source_pts", sa.BigInteger(), nullable=True),
        sa.Column("source_timestamp_s", sa.Float(), nullable=True),
        _ts("observed_at"),
        sa.Column("bbox_x1", sa.Float(), nullable=False),
        sa.Column("bbox_y1", sa.Float(), nullable=False),
        sa.Column("bbox_x2", sa.Float(), nullable=False),
        sa.Column("bbox_y2", sa.Float(), nullable=False),
        sa.Column("centroid_x", sa.Float(), nullable=False),
        sa.Column("centroid_y", sa.Float(), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("velocity_json", sa.JSON(), nullable=True),
        sa.UniqueConstraint("track_id", "detection_id", name="uq_track_observations_track_det"),
        sa.ForeignKeyConstraint(["track_id"], ["object_tracks.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["detection_id"], ["detections.id"], ondelete="CASCADE"),
    )
    op.create_index("ix_track_observations_detection_id", "track_observations", ["detection_id"])
    op.create_index(
        "ix_track_observations_track_time",
        "track_observations",
        ["track_id", "sequence_index", "source_timestamp_s"],
    )

    # 8. Event <-> Detection and Event <-> Track association tables
    op.create_table(
        "event_detections",
        sa.Column("event_id", sa.String(length=36), primary_key=True),
        sa.Column("detection_id", sa.String(length=36), primary_key=True),
        sa.Column("link_role", sa.String(length=32), nullable=False, server_default="member"),
        _ts("created_at"),
        sa.ForeignKeyConstraint(["event_id"], ["events.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["detection_id"], ["detections.id"], ondelete="CASCADE"),
    )
    op.create_index("ix_event_detections_detection_id", "event_detections", ["detection_id"])

    op.create_table(
        "event_tracks",
        sa.Column("event_id", sa.String(length=36), primary_key=True),
        sa.Column("track_id", sa.String(length=36), primary_key=True),
        _ts("created_at"),
        sa.ForeignKeyConstraint(["event_id"], ["events.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["track_id"], ["object_tracks.id"], ondelete="CASCADE"),
    )
    op.create_index("ix_event_tracks_track_id", "event_tracks", ["track_id"])

    # 9. Evidence asset references (managed relative storage keys, never DB blobs)
    op.create_table(
        "evidence_assets",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("idempotency_key", sa.String(length=180), nullable=True),
        sa.Column("asset_type", sa.String(length=40), nullable=False),
        sa.Column("mime_type", sa.String(length=80), nullable=False),
        sa.Column("display_name", sa.String(length=255), nullable=False),
        sa.Column("storage_domain", sa.String(length=32), nullable=False),
        sa.Column("storage_key", sa.Text(), nullable=False),
        sa.Column("file_size_bytes", sa.BigInteger(), nullable=True),
        sa.Column("sha256", sa.String(length=64), nullable=True),
        sa.Column("is_original", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("parent_asset_id", sa.String(length=36), nullable=True),
        sa.Column("source_id", sa.String(length=36), nullable=True),
        sa.Column("job_id", sa.String(length=36), nullable=True),
        sa.Column("event_id", sa.String(length=36), nullable=True),
        sa.Column("detection_id", sa.String(length=36), nullable=True),
        sa.Column("start_timestamp_s", sa.Float(), nullable=True),
        sa.Column("end_timestamp_s", sa.Float(), nullable=True),
        sa.Column("frame_index", sa.Integer(), nullable=True),
        sa.Column("provenance", sa.String(length=32), nullable=False, server_default="system"),
        sa.Column("metadata_json", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("created_by_id", sa.String(length=36), nullable=True),
        _ts("created_at"),
        sa.UniqueConstraint("idempotency_key", name="uq_evidence_assets_idempotency_key"),
        sa.ForeignKeyConstraint(
            ["parent_asset_id"], ["evidence_assets.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(["source_id"], ["media_sources.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["job_id"], ["video_analysis_jobs.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["event_id"], ["events.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["detection_id"], ["detections.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["created_by_id"], ["users.id"], ondelete="SET NULL"),
    )
    for col in (
        "asset_type",
        "sha256",
        "parent_asset_id",
        "source_id",
        "job_id",
        "event_id",
        "detection_id",
        "created_at",
    ):
        op.create_index(f"ix_evidence_assets_{col}", "evidence_assets", [col])

    # 10. Append-only human review and annotation history
    op.create_table(
        "review_records",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("target_type", sa.String(length=24), nullable=False),
        sa.Column("target_id", sa.String(length=36), nullable=False),
        sa.Column("event_id", sa.String(length=36), nullable=True),
        sa.Column("detection_id", sa.String(length=36), nullable=True),
        sa.Column("track_id", sa.String(length=36), nullable=True),
        sa.Column("job_id", sa.String(length=36), nullable=True),
        sa.Column("source_id", sa.String(length=36), nullable=True),
        sa.Column("reviewer_id", sa.String(length=36), nullable=True),
        sa.Column("action", sa.String(length=40), nullable=False),
        sa.Column("previous_state_json", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("new_state_json", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("audit_log_id", sa.String(length=36), nullable=True),
        _ts("created_at"),
        sa.ForeignKeyConstraint(["event_id"], ["events.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["detection_id"], ["detections.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["track_id"], ["object_tracks.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["job_id"], ["video_analysis_jobs.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["source_id"], ["media_sources.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["reviewer_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["audit_log_id"], ["audit_logs.id"], ondelete="SET NULL"),
    )
    for col in (
        "event_id",
        "detection_id",
        "track_id",
        "job_id",
        "source_id",
        "reviewer_id",
        "action",
        "created_at",
    ):
        op.create_index(f"ix_review_records_{col}", "review_records", [col])
    op.create_index(
        "ix_review_records_target",
        "review_records",
        ["target_type", "target_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_table("review_records")
    op.drop_table("evidence_assets")
    op.drop_table("event_tracks")
    op.drop_table("event_detections")
    op.drop_table("track_observations")
    op.drop_table("object_tracks")
    op.drop_table("detections")

    with op.batch_alter_table("events") as batch:
        batch.drop_index("ix_events_zone_occurred")
        batch.drop_index("ix_events_site_occurred")
        batch.drop_index("ix_events_status_occurred")
        for col in (
            "model_id",
            "camera_inventory_id",
            "site_zone_id",
            "area_id",
            "site_id",
            "job_id",
            "source_id",
            "effective_review_status",
            "provenance_status",
            "origin",
            "event_type",
        ):
            batch.drop_index(f"ix_events_{col}")
        batch.drop_constraint("uq_events_idempotency_key", type_="unique")
        for fk in (
            "fk_events_created_by_id",
            "fk_events_model_snapshot_id",
            "fk_events_model_id",
            "fk_events_runtime_zone_id",
            "fk_events_camera_inventory_id",
            "fk_events_site_zone_id",
            "fk_events_area_id",
            "fk_events_site_id",
            "fk_events_job_id",
            "fk_events_source_id",
        ):
            batch.drop_constraint(fk, type_="foreignkey")
        for col in (
            "updated_at",
            "created_by_id",
            "idempotency_key",
            "original_proposal_json",
            "ended_at",
            "timestamp_quality",
            "end_frame_index",
            "start_frame_index",
            "end_timestamp_s",
            "start_timestamp_s",
            "time_base_den",
            "time_base_num",
            "end_pts",
            "start_pts",
            "model_snapshot_id",
            "model_id",
            "runtime_zone_id",
            "camera_inventory_id",
            "site_zone_id",
            "area_id",
            "site_id",
            "job_id",
            "source_id",
            "effective_review_status",
            "provenance_status",
            "origin",
            "event_type",
        ):
            batch.drop_column(col)

    with op.batch_alter_table("video_analysis_jobs") as batch:
        for col in (
            "camera_id",
            "camera_inventory_id",
            "site_zone_id",
            "area_id",
            "site_id",
            "source_id",
        ):
            batch.drop_index(f"ix_video_analysis_jobs_{col}")
        for fk in (
            "fk_vaj_camera_id",
            "fk_vaj_camera_inventory_id",
            "fk_vaj_site_zone_id",
            "fk_vaj_area_id",
            "fk_vaj_site_id",
            "fk_vaj_source_id",
        ):
            batch.drop_constraint(fk, type_="foreignkey")
        for col in (
            "f02_ingested_at",
            "model_provenance",
            "camera_id",
            "camera_inventory_id",
            "site_zone_id",
            "area_id",
            "site_id",
            "source_id",
        ):
            batch.drop_column(col)

    with op.batch_alter_table("cameras") as batch:
        for col in ("camera_inventory_id", "site_zone_id", "area_id", "site_id"):
            batch.drop_index(f"ix_cameras_{col}")
        for fk in (
            "fk_cameras_camera_inventory_id",
            "fk_cameras_site_zone_id",
            "fk_cameras_area_id",
            "fk_cameras_site_id",
        ):
            batch.drop_constraint(fk, type_="foreignkey")
        for col in ("camera_inventory_id", "site_zone_id", "area_id", "site_id"):
            batch.drop_column(col)

    op.drop_table("model_snapshots")
    op.drop_table("media_sources")
