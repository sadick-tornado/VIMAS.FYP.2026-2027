"""F11: Add vehicle_sightings, vehicle_sighting_observations, vehicle_sighting_reviews,
and plate_watchlist_entries tables for Vehicle Intelligence & ANPR.

Revision ID: c41b9e2d8a73
Revises: a93d4e7c2b15
Create Date: 2026-12-21
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "c41b9e2d8a73"
down_revision = "a93d4e7c2b15"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "plate_watchlist_entries",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("plate_compact", sa.String(length=32), nullable=False),
        sa.Column("plate_display", sa.String(length=40), nullable=False),
        sa.Column("category", sa.String(length=24), nullable=False, server_default="ATTENTION_ALERT"),
        sa.Column("label", sa.String(length=140), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("site_id", sa.String(length=36), sa.ForeignKey("sites.id", ondelete="SET NULL"), nullable=True),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("created_by_id", sa.String(length=36), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_plate_watchlist_plate_compact", "plate_watchlist_entries", ["plate_compact"])
    op.create_index("ix_plate_watchlist_category", "plate_watchlist_entries", ["category"])
    op.create_index("ix_plate_watchlist_site_id", "plate_watchlist_entries", ["site_id"])
    op.create_index("ix_plate_watchlist_enabled", "plate_watchlist_entries", ["enabled"])
    op.create_index(
        "ix_plate_watchlist_compact_enabled",
        "plate_watchlist_entries",
        ["plate_compact", "enabled"],
    )

    op.create_table(
        "vehicle_sightings",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("source_scope_key", sa.String(length=200), nullable=False, unique=True),
        sa.Column("site_id", sa.String(length=36), sa.ForeignKey("sites.id", ondelete="SET NULL"), nullable=True),
        sa.Column("area_id", sa.String(length=36), sa.ForeignKey("site_areas.id", ondelete="SET NULL"), nullable=True),
        sa.Column("site_zone_id", sa.String(length=36), sa.ForeignKey("site_zones.id", ondelete="SET NULL"), nullable=True),
        sa.Column("camera_inventory_id", sa.String(length=36), sa.ForeignKey("camera_inventory.id", ondelete="SET NULL"), nullable=True),
        sa.Column("camera_id", sa.String(length=36), sa.ForeignKey("cameras.id", ondelete="SET NULL"), nullable=True),
        sa.Column("source_id", sa.String(length=36), sa.ForeignKey("media_sources.id", ondelete="SET NULL"), nullable=True),
        sa.Column("job_id", sa.String(length=36), sa.ForeignKey("video_analysis_jobs.id", ondelete="SET NULL"), nullable=True),
        sa.Column("track_id", sa.String(length=36), sa.ForeignKey("object_tracks.id", ondelete="SET NULL"), nullable=True),
        sa.Column("local_track_label", sa.String(length=64), nullable=True),
        sa.Column("event_id", sa.String(length=36), sa.ForeignKey("events.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_by_id", sa.String(length=36), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("best_frame_pts_seconds", sa.Float(), nullable=True),
        sa.Column("timestamp_quality", sa.String(length=32), nullable=False, server_default="UNKNOWN"),
        sa.Column("frames_evaluated", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("frames_with_plate", sa.Integer(), nullable=False, server_default="0"),
        # Immutable model-proposed ANPR fields
        sa.Column("raw_ocr_text", sa.String(length=64), nullable=True),
        sa.Column("normalized_plate", sa.String(length=40), nullable=True),
        sa.Column("plate_compact", sa.String(length=32), nullable=True),
        sa.Column("plate_format_class", sa.String(length=32), nullable=False, server_default="NO_PLATE_READ"),
        sa.Column("plate_country", sa.String(length=32), nullable=True),
        sa.Column("plate_format_valid", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("plate_format_warnings_json", sa.JSON(), nullable=False),
        sa.Column("plate_confidence", sa.Float(), nullable=True),
        sa.Column("plate_detector_confidence", sa.Float(), nullable=True),
        sa.Column("plate_candidates_json", sa.JSON(), nullable=False),
        sa.Column("plate_bbox_json", sa.JSON(), nullable=True),
        sa.Column("vehicle_bbox_json", sa.JSON(), nullable=True),
        sa.Column("plate_detector_model", sa.String(length=120), nullable=True),
        sa.Column("plate_ocr_model", sa.String(length=120), nullable=True),
        # OpenVINO vehicle colour & body type
        sa.Column("vehicle_color", sa.String(length=32), nullable=True),
        sa.Column("vehicle_color_confidence", sa.Float(), nullable=True),
        sa.Column("vehicle_type", sa.String(length=32), nullable=True),
        sa.Column("vehicle_type_confidence", sa.Float(), nullable=True),
        sa.Column("vehicle_detector_class", sa.String(length=48), nullable=True),
        sa.Column("vehicle_attributes_model", sa.String(length=120), nullable=True),
        # Experimental VehicleDINO make & model
        sa.Column("vehicle_make", sa.String(length=64), nullable=True),
        sa.Column("vehicle_make_confidence", sa.Float(), nullable=True),
        sa.Column("vehicle_model", sa.String(length=96), nullable=True),
        sa.Column("vehicle_model_confidence", sa.Float(), nullable=True),
        sa.Column("vehicle_dino_type", sa.String(length=48), nullable=True),
        sa.Column("make_model_experimental", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("vehicle_make_model_name", sa.String(length=120), nullable=True),
        # Evidence references (F02 EvidenceAsset)
        sa.Column("vehicle_crop_evidence_id", sa.String(length=36), sa.ForeignKey("evidence_assets.id", ondelete="SET NULL"), nullable=True),
        sa.Column("plate_crop_evidence_id", sa.String(length=36), sa.ForeignKey("evidence_assets.id", ondelete="SET NULL"), nullable=True),
        sa.Column("full_frame_evidence_id", sa.String(length=36), sa.ForeignKey("evidence_assets.id", ondelete="SET NULL"), nullable=True),
        # Watchlist match snapshot
        sa.Column("watchlist_entry_id", sa.String(length=36), sa.ForeignKey("plate_watchlist_entries.id", ondelete="SET NULL"), nullable=True),
        sa.Column("watchlist_category", sa.String(length=24), nullable=True),
        sa.Column("watchlist_label", sa.String(length=140), nullable=True),
        # Human verification overlay (never overwrites raw model predictions)
        sa.Column("provenance_status", sa.String(length=24), nullable=False, server_default="MODEL_PROPOSED"),
        sa.Column("review_status", sa.String(length=24), nullable=False, server_default="UNREVIEWED"),
        sa.Column("verified_plate", sa.String(length=40), nullable=True),
        sa.Column("verified_plate_compact", sa.String(length=32), nullable=True),
        sa.Column("verified_color", sa.String(length=32), nullable=True),
        sa.Column("verified_type", sa.String(length=32), nullable=True),
        sa.Column("verified_make", sa.String(length=64), nullable=True),
        sa.Column("verified_model", sa.String(length=96), nullable=True),
        sa.Column("reviewed_by_id", sa.String(length=36), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("review_notes", sa.Text(), nullable=True),
        # Telemetry & Retention
        sa.Column("inference_latency_json", sa.JSON(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_vehicle_sightings_site_id", "vehicle_sightings", ["site_id"])
    op.create_index("ix_vehicle_sightings_area_id", "vehicle_sightings", ["area_id"])
    op.create_index("ix_vehicle_sightings_site_zone_id", "vehicle_sightings", ["site_zone_id"])
    op.create_index("ix_vehicle_sightings_camera_inventory_id", "vehicle_sightings", ["camera_inventory_id"])
    op.create_index("ix_vehicle_sightings_camera_id", "vehicle_sightings", ["camera_id"])
    op.create_index("ix_vehicle_sightings_source_id", "vehicle_sightings", ["source_id"])
    op.create_index("ix_vehicle_sightings_job_id", "vehicle_sightings", ["job_id"])
    op.create_index("ix_vehicle_sightings_track_id", "vehicle_sightings", ["track_id"])
    op.create_index("ix_vehicle_sightings_event_id", "vehicle_sightings", ["event_id"])
    op.create_index("ix_vehicle_sightings_first_seen_at", "vehicle_sightings", ["first_seen_at"])
    op.create_index("ix_vehicle_sightings_plate_compact", "vehicle_sightings", ["plate_compact"])
    op.create_index("ix_vehicle_sightings_verified_plate_compact", "vehicle_sightings", ["verified_plate_compact"])
    op.create_index("ix_vehicle_sightings_plate_format_class", "vehicle_sightings", ["plate_format_class"])
    op.create_index("ix_vehicle_sightings_vehicle_color", "vehicle_sightings", ["vehicle_color"])
    op.create_index("ix_vehicle_sightings_vehicle_type", "vehicle_sightings", ["vehicle_type"])
    op.create_index("ix_vehicle_sightings_vehicle_make", "vehicle_sightings", ["vehicle_make"])
    op.create_index("ix_vehicle_sightings_review_status", "vehicle_sightings", ["review_status"])
    op.create_index("ix_vehicle_sightings_expires_at", "vehicle_sightings", ["expires_at"])
    op.create_index("ix_vehicle_sightings_site_seen", "vehicle_sightings", ["site_id", "first_seen_at"])
    op.create_index("ix_vehicle_sightings_plate_seen", "vehicle_sightings", ["plate_compact", "first_seen_at"])

    op.create_table(
        "vehicle_sighting_observations",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("sighting_id", sa.String(length=36), sa.ForeignKey("vehicle_sightings.id", ondelete="CASCADE"), nullable=False),
        sa.Column("frame_index", sa.Integer(), nullable=True),
        sa.Column("frame_pts_seconds", sa.Float(), nullable=True),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("raw_ocr_text", sa.String(length=64), nullable=True),
        sa.Column("normalized_plate", sa.String(length=40), nullable=True),
        sa.Column("plate_confidence", sa.Float(), nullable=True),
        sa.Column("plate_detector_confidence", sa.Float(), nullable=True),
        sa.Column("sharpness_score", sa.Float(), nullable=True),
        sa.Column("plate_bbox_json", sa.JSON(), nullable=True),
        sa.Column("vehicle_bbox_json", sa.JSON(), nullable=True),
        sa.Column("attributes_json", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_vehicle_sighting_obs_sighting_id", "vehicle_sighting_observations", ["sighting_id"])
    op.create_index("ix_vehicle_sighting_obs_sighting_pts", "vehicle_sighting_observations", ["sighting_id", "frame_pts_seconds"])

    op.create_table(
        "vehicle_sighting_reviews",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("sighting_id", sa.String(length=36), sa.ForeignKey("vehicle_sightings.id", ondelete="CASCADE"), nullable=False),
        sa.Column("actor_id", sa.String(length=36), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("action", sa.String(length=32), nullable=False),
        sa.Column("before_json", sa.JSON(), nullable=False),
        sa.Column("after_json", sa.JSON(), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_vehicle_sighting_reviews_sighting_id", "vehicle_sighting_reviews", ["sighting_id"])
    op.create_index("ix_vehicle_sighting_reviews_created_at", "vehicle_sighting_reviews", ["created_at"])


def downgrade() -> None:
    op.drop_table("vehicle_sighting_reviews")
    op.drop_table("vehicle_sighting_observations")
    op.drop_table("vehicle_sightings")
    op.drop_table("plate_watchlist_entries")
