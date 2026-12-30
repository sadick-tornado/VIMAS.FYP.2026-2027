"""Reconcile all ORM-to-migration schema diffs, add 5 missing FKs, 24 CHECK constraints,
42 FK indexes, 8 missing ORM indexes, functional LOWER(email) unique index,
PostgreSQL JSONB + GIN indexes, and deterministic constraint/index names
(VIMAS-AUD-DB-002 & VIMAS-AUD-DB-004).

Revision ID: e7a3c9f1d452
Revises: d4f8b2c6a931
Create Date: 2026-12-30 10:10:00.000000
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "e7a3c9f1d452"
down_revision: Union[str, Sequence[str], None] = "d4f8b2c6a931"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


# All 66 JSON columns converted to native JSONB on PostgreSQL (with server defaults normalized)
# Tuple format: (table, column, server_default_literal_or_None)
_JSONB_COLUMNS: tuple[tuple[str, str, str | None], ...] = (
    ("app_settings", "value", None),
    ("audit_logs", "details", None),
    ("camera_analytics_regions", "geometry_json", None),
    ("camera_analytics_regions", "rule_config_json", None),
    ("camera_connections", "stream_metadata_json", None),
    ("case_activities", "details_json", None),
    ("detections", "transform_metadata", "'{}'"),
    ("device_capability_snapshots", "advertised_profiles_json", None),
    ("device_capability_snapshots", "conformance_verified_profiles_json", None),
    ("device_capability_snapshots", "services_json", None),
    ("device_capability_snapshots", "media_profiles_json", None),
    ("device_capability_snapshots", "ptz_capabilities_json", None),
    ("device_capability_snapshots", "recording_capabilities_json", None),
    ("device_capability_snapshots", "event_metadata_capabilities_json", None),
    ("device_capability_snapshots", "feature_matrix_json", None),
    ("device_health_observations", "details_json", None),
    ("device_health_states", "rtsp_status_json", None),
    ("device_health_states", "onvif_status_json", None),
    ("device_health_states", "recorder_status_json", None),
    ("device_health_states", "recording_details_json", None),
    ("discovered_devices", "xaddrs_json", None),
    ("discovered_devices", "scopes_json", None),
    ("discovered_devices", "advertised_types_json", None),
    ("events", "metadata_json", None),
    ("events", "original_proposal_json", "'{}'"),
    ("evidence_assets", "metadata_json", "'{}'"),
    ("incident_cases", "prior_resolutions_json", None),
    ("media_sources", "metadata_json", "'{}'"),
    ("model_configs", "input_shape", None),
    ("model_configs", "metadata_json", "'{}'"),
    ("model_configs", "class_names", None),
    ("model_snapshots", "class_map", "'{}'"),
    ("model_snapshots", "config_json", "'{}'"),
    ("monitoring_rules", "camera_ids", None),
    ("monitoring_rules", "target_classes", None),
    ("monitoring_rules", "conditions", None),
    ("monitoring_rules", "schedule", None),
    ("object_tracks", "summary_json", "'{}'"),
    ("recorder_channels", "profiles_json", None),
    ("recorder_devices", "capabilities_json", None),
    ("recording_retrieval_tasks", "metadata_json", None),
    ("review_records", "previous_state_json", "'{}'"),
    ("review_records", "new_state_json", "'{}'"),
    ("sites", "profile_use_cases", "'[]'"),
    ("system_logs", "details", None),
    ("track_observations", "velocity_json", None),
    ("users", "mfa_recovery_codes_json", "'[]'"),
    ("vehicle_sighting_observations", "plate_bbox_json", None),
    ("vehicle_sighting_observations", "vehicle_bbox_json", None),
    ("vehicle_sighting_observations", "attributes_json", None),
    ("vehicle_sighting_reviews", "before_json", None),
    ("vehicle_sighting_reviews", "after_json", None),
    ("vehicle_sightings", "plate_format_warnings_json", None),
    ("vehicle_sightings", "plate_candidates_json", None),
    ("vehicle_sightings", "plate_bbox_json", None),
    ("vehicle_sightings", "vehicle_bbox_json", None),
    ("vehicle_sightings", "inference_latency_json", None),
    ("video_analysis_jobs", "inference_config", "'{}'"),
    ("video_analysis_jobs", "results", None),
    ("video_analysis_jobs", "detection_summary", "'{}'"),
    ("video_analysis_jobs", "proposed_events", "'{}'"),
    ("video_analysis_jobs", "human_review", "'{}'"),
    ("video_analysis_jobs", "runtime_stats", "'{}'"),
    ("video_analysis_jobs", "model_provenance", "'{}'"),
    ("worker_leases", "last_cycle_summary_json", None),
    ("zones", "polygon", None),
)

# 4 searchable JSONB GIN indexes (PostgreSQL GIN; SQLite falls back cleanly when created via ORM)
_GIN_INDEXES: tuple[tuple[str, str, str], ...] = (
    ("ix_events_metadata_json_gin", "events", "metadata_json"),
    ("ix_model_configs_metadata_json_gin", "model_configs", "metadata_json"),
    ("ix_camera_analytics_regions_geometry_json_gin", "camera_analytics_regions", "geometry_json"),
    ("ix_audit_logs_details_gin", "audit_logs", "details"),
)

# 18 legacy-named indexes renamed to canonical ORM names (old_name, new_name, table, column)
_INDEX_RENAMES: tuple[tuple[str, str, str, str], ...] = (
    ("ix_analytics_regions_area", "ix_camera_analytics_regions_area_id", "camera_analytics_regions", "area_id"),
    ("ix_analytics_regions_camera", "ix_camera_analytics_regions_camera_inventory_id", "camera_analytics_regions", "camera_inventory_id"),
    ("ix_analytics_regions_geom_type", "ix_camera_analytics_regions_geometry_type", "camera_analytics_regions", "geometry_type"),
    ("ix_analytics_regions_site", "ix_camera_analytics_regions_site_id", "camera_analytics_regions", "site_id"),
    ("ix_analytics_regions_site_zone", "ix_camera_analytics_regions_site_zone_id", "camera_analytics_regions", "site_zone_id"),
    ("ix_camera_connections_credential", "ix_camera_connections_credential_id", "camera_connections", "credential_id"),
    ("ix_camera_connections_runtime", "ix_camera_connections_runtime_camera_id", "camera_connections", "runtime_camera_id"),
    ("ix_discovered_devices_run_id", "ix_discovered_devices_discovery_run_id", "discovered_devices", "discovery_run_id"),
    ("ix_plate_watchlist_category", "ix_plate_watchlist_entries_category", "plate_watchlist_entries", "category"),
    ("ix_plate_watchlist_enabled", "ix_plate_watchlist_entries_enabled", "plate_watchlist_entries", "enabled"),
    ("ix_plate_watchlist_plate_compact", "ix_plate_watchlist_entries_plate_compact", "plate_watchlist_entries", "plate_compact"),
    ("ix_plate_watchlist_site_id", "ix_plate_watchlist_entries_site_id", "plate_watchlist_entries", "site_id"),
    ("ix_recording_retrieval_cam_id", "ix_recording_retrieval_tasks_camera_inventory_id", "recording_retrieval_tasks", "camera_inventory_id"),
    ("ix_recording_retrieval_channel_id", "ix_recording_retrieval_tasks_recorder_channel_id", "recording_retrieval_tasks", "recorder_channel_id"),
    ("ix_recording_retrieval_evidence_id", "ix_recording_retrieval_tasks_evidence_asset_id", "recording_retrieval_tasks", "evidence_asset_id"),
    ("ix_recording_retrieval_media_source_id", "ix_recording_retrieval_tasks_media_source_id", "recording_retrieval_tasks", "media_source_id"),
    ("ix_recording_retrieval_recorder_id", "ix_recording_retrieval_tasks_recorder_id", "recording_retrieval_tasks", "recorder_id"),
    ("ix_vehicle_sighting_obs_sighting_id", "ix_vehicle_sighting_observations_sighting_id", "vehicle_sighting_observations", "sighting_id"),
)

# 3 redundant duplicate indexes backing columns already covered by UniqueConstraint
_REDUNDANT_INDEXES: tuple[tuple[str, str, str, bool], ...] = (
    ("ix_camera_connections_inventory", "camera_connections", "camera_inventory_id", False),
    ("ix_recorder_channels_camera_inventory_id", "recorder_channels", "camera_inventory_id", False),
    ("ix_incident_cases_reference_code", "incident_cases", "reference_code", True),
)

# 6 UniqueConstraints renamed on PostgreSQL to match deterministic NAMING_CONVENTION
_PG_UQ_RENAMES: tuple[tuple[str, str, str], ...] = (
    ("camera_connections", "uq_camera_connections_inventory", "uq_camera_connections_camera_inventory_id"),
    ("incident_cases", "incident_cases_reference_code_key", "uq_incident_cases_reference_code"),
    ("media_sources", "uq_media_sources_fingerprint", "uq_media_sources_source_fingerprint"),
    ("model_snapshots", "uq_model_snapshots_hash", "uq_model_snapshots_snapshot_hash"),
    ("recorder_channels", "uq_recorder_channels_camera_inventory", "uq_recorder_channels_camera_inventory_id"),
    ("vehicle_sightings", "vehicle_sightings_source_scope_key_key", "uq_vehicle_sightings_source_scope_key"),
)

# 8 missing ORM indexes + 41 unindexed/new FK indexes (49 total single-column indexes)
_NEW_INDEXES: tuple[tuple[str, str, str], ...] = (
    # 8 missing ORM indexes (DB-002)
    ("ix_camera_analytics_regions_enabled", "camera_analytics_regions", "enabled"),
    ("ix_camera_analytics_regions_status", "camera_analytics_regions", "status"),
    ("ix_camera_connections_connection_state", "camera_connections", "connection_state"),
    ("ix_device_capability_snapshots_camera_inventory_id", "device_capability_snapshots", "camera_inventory_id"),
    ("ix_device_capability_snapshots_observed_at", "device_capability_snapshots", "observed_at"),
    ("ix_device_capability_snapshots_recorder_id", "device_capability_snapshots", "recorder_id"),
    ("ix_recording_retrieval_tasks_created_at", "recording_retrieval_tasks", "created_at"),
    ("ix_recording_retrieval_tasks_state", "recording_retrieval_tasks", "state"),
    # 37 previously unindexed FKs + 4 new FK columns (video_analysis_jobs.model_id already indexed) (DB-004)
    ("ix_audit_logs_user_id", "audit_logs", "user_id"),
    ("ix_camera_analytics_regions_created_by_id", "camera_analytics_regions", "created_by_id"),
    ("ix_camera_analytics_regions_updated_by_id", "camera_analytics_regions", "updated_by_id"),
    ("ix_camera_connections_created_by_id", "camera_connections", "created_by_id"),
    ("ix_camera_connections_current_capability_snapshot_id", "camera_connections", "current_capability_snapshot_id"),
    ("ix_camera_inventory_created_by_id", "camera_inventory", "created_by_id"),
    ("ix_case_source_links_linked_by_id", "case_source_links", "linked_by_id"),
    ("ix_device_credentials_created_by_id", "device_credentials", "created_by_id"),
    ("ix_device_health_incidents_area_id", "device_health_incidents", "area_id"),
    ("ix_device_health_observations_area_id", "device_health_observations", "area_id"),
    ("ix_discovered_devices_discovered_by_id", "discovered_devices", "discovered_by_id"),
    ("ix_discovered_devices_mapped_camera_inventory_id", "discovered_devices", "mapped_camera_inventory_id"),
    ("ix_discovered_devices_mapped_recorder_id", "discovered_devices", "mapped_recorder_id"),
    ("ix_events_acknowledged_by", "events", "acknowledged_by"),
    ("ix_events_created_by_id", "events", "created_by_id"),
    ("ix_events_model_snapshot_id", "events", "model_snapshot_id"),
    ("ix_events_runtime_zone_id", "events", "runtime_zone_id"),
    ("ix_evidence_assets_created_by_id", "evidence_assets", "created_by_id"),
    ("ix_incident_cases_acknowledged_by_id", "incident_cases", "acknowledged_by_id"),
    ("ix_incident_cases_escalated_by_id", "incident_cases", "escalated_by_id"),
    ("ix_incident_cases_resolved_by_id", "incident_cases", "resolved_by_id"),
    ("ix_monitoring_rules_zone_id", "monitoring_rules", "zone_id"),
    ("ix_object_tracks_model_id", "object_tracks", "model_id"),
    ("ix_object_tracks_model_snapshot_id", "object_tracks", "model_snapshot_id"),
    ("ix_plate_watchlist_entries_created_by_id", "plate_watchlist_entries", "created_by_id"),
    ("ix_recorder_devices_created_by_id", "recorder_devices", "created_by_id"),
    ("ix_recorder_devices_current_capability_snapshot_id", "recorder_devices", "current_capability_snapshot_id"),
    ("ix_recording_retrieval_tasks_created_by_id", "recording_retrieval_tasks", "created_by_id"),
    ("ix_review_records_audit_log_id", "review_records", "audit_log_id"),
    ("ix_site_areas_created_by_id", "site_areas", "created_by_id"),
    ("ix_site_zones_created_by_id", "site_zones", "created_by_id"),
    ("ix_sites_created_by_id", "sites", "created_by_id"),
    ("ix_user_site_memberships_created_by_id", "user_site_memberships", "created_by_id"),
    ("ix_vehicle_sighting_reviews_actor_id", "vehicle_sighting_reviews", "actor_id"),
    ("ix_vehicle_sightings_created_by_id", "vehicle_sightings", "created_by_id"),
    ("ix_vehicle_sightings_full_frame_evidence_id", "vehicle_sightings", "full_frame_evidence_id"),
    ("ix_vehicle_sightings_plate_crop_evidence_id", "vehicle_sightings", "plate_crop_evidence_id"),
    ("ix_vehicle_sightings_reviewed_by_id", "vehicle_sightings", "reviewed_by_id"),
    ("ix_vehicle_sightings_vehicle_crop_evidence_id", "vehicle_sightings", "vehicle_crop_evidence_id"),
    ("ix_vehicle_sightings_watchlist_entry_id", "vehicle_sightings", "watchlist_entry_id"),
    ("ix_video_analysis_batches_model_id", "video_analysis_batches", "model_id"),
)

# 5 missing Foreign Keys (DB-004)
_NEW_FKS: tuple[tuple[str, str, str, str, str], ...] = (
    ("fk_monitoring_rules_zone_id_zones", "monitoring_rules", "zones", "zone_id", "RESTRICT"),
    (
        "fk_camera_connections_curr_cap_snap_id",
        "camera_connections",
        "device_capability_snapshots",
        "current_capability_snapshot_id",
        "SET NULL",
    ),
    (
        "fk_recorder_devices_curr_cap_snap_id",
        "recorder_devices",
        "device_capability_snapshots",
        "current_capability_snapshot_id",
        "SET NULL",
    ),
    ("fk_video_analysis_batches_model_id_model_configs", "video_analysis_batches", "model_configs", "model_id", "RESTRICT"),
    ("fk_video_analysis_jobs_model_id_model_configs", "video_analysis_jobs", "model_configs", "model_id", "RESTRICT"),
)

# Full domain, numeric, temporal & polymorphic XOR CHECK constraints grouped by table (DB-004)
_CHECK_CONSTRAINTS: dict[str, list[tuple[str, str]]] = {
    "users": [
        ("ck_users_role", "role IN ('admin', 'operator', 'viewer')"),
    ],
    "user_site_memberships": [
        ("ck_user_site_memberships_site_role", "site_role IN ('site_admin', 'operator', 'viewer')"),
    ],
    "video_analysis_jobs": [
        (
            "ck_video_analysis_jobs_state",
            "state IN ('PENDING', 'VALIDATING', 'QUEUED', 'PROCESSING', 'CANCELLING', 'COMPLETED', 'FAILED', 'CANCELLED')",
        ),
        ("ck_video_analysis_jobs_progress", "progress >= 0.0 AND progress <= 100.0"),
        ("ck_video_analysis_jobs_confidence", "confidence >= 0.0 AND confidence <= 1.0"),
    ],
    "events": [
        (
            "ck_events_severity",
            "lower(severity) IN ('low', 'medium', 'high', 'critical', 'info', 'informational', 'warning', 'attention')",
        ),
        (
            "ck_events_status",
            "lower(status) IN ('new', 'proposed', 'acknowledged', 'reviewed', 'confirmed', 'rejected', 'resolved', 'closed', 'archived')",
        ),
        (
            "ck_events_effective_review_status",
            "effective_review_status IN ('UNREVIEWED', 'CONFIRMED', 'REJECTED', 'CORRECTED', 'UNCERTAIN', 'MANUAL')",
        ),
        ("ck_events_visibility_scope", "visibility_scope IN ('PRIVATE_JOB', 'SHARED_SITE')"),
        ("ck_events_confidence", "confidence IS NULL OR (confidence >= 0.0 AND confidence <= 1.0)"),
    ],
    "detections": [
        ("ck_detections_confidence", "confidence >= 0.0 AND confidence <= 1.0"),
        (
            "ck_detections_bbox_bounds",
            "bbox_x1 >= 0.0 AND bbox_y1 >= 0.0 AND bbox_x2 <= 1.0 AND bbox_y2 <= 1.0 AND bbox_x2 >= bbox_x1 AND bbox_y2 >= bbox_y1",
        ),
        ("ck_detections_visibility_scope", "visibility_scope IN ('PRIVATE_JOB', 'SHARED_SITE')"),
    ],
    "object_tracks": [
        ("ck_object_tracks_visibility_scope", "visibility_scope IN ('PRIVATE_JOB', 'SHARED_SITE')"),
    ],
    "evidence_assets": [
        ("ck_evidence_assets_visibility_scope", "visibility_scope IN ('PRIVATE_JOB', 'SHARED_SITE')"),
    ],
    "review_records": [
        ("ck_review_records_visibility_scope", "visibility_scope IN ('PRIVATE_JOB', 'SHARED_SITE')"),
    ],
    "vehicle_sightings": [
        ("ck_vehicle_sightings_visibility_scope", "visibility_scope IN ('PRIVATE_JOB', 'SHARED_SITE')"),
        (
            "ck_vehicle_sightings_review_status",
            "review_status IN ('UNREVIEWED', 'CONFIRMED', 'CORRECTED', 'REJECTED', 'UNCERTAIN')",
        ),
        (
            "ck_vehicle_sightings_plate_confidence",
            "plate_confidence IS NULL OR (plate_confidence >= 0.0 AND plate_confidence <= 1.0)",
        ),
    ],
    "incident_cases": [
        (
            "ck_incident_cases_status",
            "status IN ('OPEN', 'ACKNOWLEDGED', 'IN_PROGRESS', 'ESCALATED', 'RESOLVED')",
        ),
        ("ck_incident_cases_priority", "priority IN ('LOW', 'NORMAL', 'HIGH', 'CRITICAL')"),
        (
            "ck_incident_cases_resolution_category",
            "resolution_category IS NULL OR resolution_category IN "
            "('CONFIRMED_ACTION_TAKEN', 'FALSE_ALARM_OR_BENIGN', 'DEVICE_MAINTENANCE_COMPLETE', "
            "'DUPLICATE_OR_MERGED', 'NO_ACTION_REQUIRED', 'OTHER')",
        ),
        ("ck_incident_cases_visibility_scope", "visibility_scope IN ('PRIVATE_JOB', 'SHARED_SITE')"),
        ("ck_incident_cases_escalation_level", "escalation_level >= 0"),
        ("ck_incident_cases_reopen_count", "reopen_count >= 0"),
    ],
    "case_source_links": [
        (
            "ck_case_source_links_single_target_xor",
            "(CASE WHEN event_id IS NOT NULL THEN 1 ELSE 0 END + "
            "CASE WHEN health_incident_id IS NOT NULL THEN 1 ELSE 0 END + "
            "CASE WHEN vehicle_sighting_id IS NOT NULL THEN 1 ELSE 0 END) = 1",
        ),
    ],
    "device_health_states": [
        (
            "ck_device_health_states_health_status",
            "health_status IN ('HEALTHY', 'DEGRADED', 'OFFLINE', 'UNKNOWN', 'DISABLED')",
        ),
        (
            "ck_device_health_states_single_device_xor",
            "(CASE WHEN camera_inventory_id IS NOT NULL THEN 1 ELSE 0 END + "
            "CASE WHEN recorder_id IS NOT NULL THEN 1 ELSE 0 END) = 1",
        ),
    ],
    "device_health_observations": [
        (
            "ck_device_health_observations_single_device_xor",
            "(CASE WHEN camera_inventory_id IS NOT NULL THEN 1 ELSE 0 END + "
            "CASE WHEN recorder_id IS NOT NULL THEN 1 ELSE 0 END) = 1",
        ),
    ],
    "device_health_incidents": [
        (
            "ck_device_health_incidents_single_device_xor",
            "(CASE WHEN camera_inventory_id IS NOT NULL THEN 1 ELSE 0 END + "
            "CASE WHEN recorder_id IS NOT NULL THEN 1 ELSE 0 END) = 1",
        ),
    ],
    "recording_retrieval_tasks": [
        ("ck_recording_retrieval_tasks_time_range", "end_time_utc >= start_time_utc"),
        ("ck_recording_retrieval_tasks_progress", "progress >= 0.0 AND progress <= 100.0"),
    ],
}


def _existing_index_names(bind: sa.engine.Connection, table_name: str) -> set[str]:
    insp = sa.inspect(bind)
    return {ix["name"] for ix in insp.get_indexes(table_name) if ix.get("name")}


def _pg_constraint_exists(bind: sa.engine.Connection, table_name: str, constraint_name: str) -> bool:
    return bool(
        bind.execute(
            sa.text(
                "SELECT 1 FROM pg_constraint c "
                "JOIN pg_class t ON t.oid = c.conrelid "
                "WHERE t.relname = :tbl AND c.conname = :cname"
            ),
            {"tbl": table_name, "cname": constraint_name},
        ).scalar()
    )


_SQLITE_CASE_ACTIVITY_NO_DELETE_SQL = """
CREATE TRIGGER IF NOT EXISTS trg_case_activities_no_delete
BEFORE DELETE ON case_activities
WHEN EXISTS (SELECT 1 FROM incident_cases WHERE id = OLD.case_id)
BEGIN
    SELECT RAISE(ABORT, 'case_activities is append-only; DELETE is prohibited');
END;
"""


def _ensure_sqlite_expression_indexes() -> None:
    """Recreate functional/partial indexes and triggers on SQLite after batch_alter_table rebuilds."""
    op.execute(sa.text("CREATE UNIQUE INDEX IF NOT EXISTS uq_users_email_lower ON users (lower(email))"))
    op.execute(sa.text("CREATE INDEX IF NOT EXISTS idx_events_object_class_lower ON events (lower(object_class))"))
    op.execute(sa.text("CREATE INDEX IF NOT EXISTS idx_events_event_type_lower ON events (lower(event_type))"))
    op.execute(sa.text("CREATE INDEX IF NOT EXISTS idx_events_severity_lower ON events (lower(severity))"))
    op.execute(
        sa.text(
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_device_health_open_incident "
            "ON device_health_incidents (device_type, device_id) WHERE state = 'OPEN'"
        )
    )
    op.execute(sa.text(_SQLITE_CASE_ACTIVITY_NO_DELETE_SQL))


def upgrade() -> None:
    bind = op.get_bind()
    dialect = bind.dialect.name

    # 1. Normalize pre-existing mixed-case video_analysis_jobs.state before attaching CHECK constraint
    op.execute(
        sa.text(
            "UPDATE video_analysis_jobs SET state = UPPER(state) "
            "WHERE state IS NOT NULL AND state != UPPER(state)"
        )
    )
    op.execute(
        sa.text("UPDATE video_analysis_jobs SET state = 'PROCESSING' WHERE state = 'RUNNING'")
    )

    # 2. PostgreSQL: convert all 66 JSON columns -> native JSONB + normalize server_default
    if dialect == "postgresql":
        for table_name, col_name, default_lit in _JSONB_COLUMNS:
            op.execute(
                sa.text(f'ALTER TABLE "{table_name}" ALTER COLUMN "{col_name}" DROP DEFAULT')
            )
            op.execute(
                sa.text(
                    f'ALTER TABLE "{table_name}" ALTER COLUMN "{col_name}" '
                    f'TYPE jsonb USING "{col_name}"::jsonb'
                )
            )
            if default_lit is not None:
                op.execute(
                    sa.text(
                        f'ALTER TABLE "{table_name}" ALTER COLUMN "{col_name}" '
                        f"SET DEFAULT {default_lit}::jsonb"
                    )
                )

        # Rename 6 UniqueConstraints to match deterministic NAMING_CONVENTION
        for table_name, old_uq, new_uq in _PG_UQ_RENAMES:
            if _pg_constraint_exists(bind, table_name, old_uq) and not _pg_constraint_exists(
                bind, table_name, new_uq
            ):
                op.execute(
                    sa.text(f'ALTER TABLE "{table_name}" RENAME CONSTRAINT "{old_uq}" TO "{new_uq}"')
                )

    # 3. Drop 3 redundant duplicate indexes already covered by UniqueConstraints
    for ix_name, table_name, _col_name, _is_unique in _REDUNDANT_INDEXES:
        if ix_name in _existing_index_names(bind, table_name):
            op.drop_index(ix_name, table_name=table_name)

    # 4. Rename 18 legacy-named indexes to canonical ORM names
    for old_name, new_name, table_name, col_name in _INDEX_RENAMES:
        existing = _existing_index_names(bind, table_name)
        if dialect == "postgresql":
            if old_name in existing and new_name not in existing:
                op.execute(sa.text(f'ALTER INDEX "{old_name}" RENAME TO "{new_name}"'))
            elif new_name not in existing:
                op.create_index(new_name, table_name, [col_name])
        else:
            if old_name in existing:
                op.drop_index(old_name, table_name=table_name)
            if new_name not in existing:
                op.create_index(new_name, table_name, [col_name])

    # 5. Create all 8 missing ORM indexes + 41 unindexed/new FK indexes
    for ix_name, table_name, col_name in _NEW_INDEXES:
        if ix_name not in _existing_index_names(bind, table_name):
            op.create_index(ix_name, table_name, [col_name])

    # 6. Create 4 JSONB GIN indexes (PostgreSQL GIN)
    if dialect == "postgresql":
        for ix_name, table_name, col_name in _GIN_INDEXES:
            if ix_name not in _existing_index_names(bind, table_name):
                op.create_index(ix_name, table_name, [col_name], postgresql_using="gin")

    # 7. Create functional case-insensitive unique index on users(lower(email))
    op.execute(
        sa.text("CREATE UNIQUE INDEX IF NOT EXISTS uq_users_email_lower ON users (lower(email))")
    )

    # 8. Add 5 missing Foreign Keys + 24 CHECK constraints
    if dialect == "postgresql":
        for fk_name, table_name, ref_table, col_name, ondelete in _NEW_FKS:
            if not _pg_constraint_exists(bind, table_name, fk_name):
                op.create_foreign_key(
                    fk_name,
                    table_name,
                    ref_table,
                    [col_name],
                    ["id"],
                    ondelete=ondelete,
                )
        for table_name, checks in _CHECK_CONSTRAINTS.items():
            for ck_name, ck_sql in checks:
                if not _pg_constraint_exists(bind, table_name, ck_name):
                    op.create_check_constraint(ck_name, table_name, ck_sql)
    else:
        # SQLite: temporarily suspend trigger referencing incident_cases during batch table recreate
        op.execute(sa.text("DROP TRIGGER IF EXISTS trg_case_activities_no_delete"))
        fk_by_table: dict[str, list[tuple[str, str, str, str]]] = {}
        for fk_name, table_name, ref_table, col_name, ondelete in _NEW_FKS:
            fk_by_table.setdefault(table_name, []).append((fk_name, ref_table, col_name, ondelete))

        affected_tables = sorted(set(fk_by_table.keys()) | set(_CHECK_CONSTRAINTS.keys()))
        for table_name in affected_tables:
            with op.batch_alter_table(table_name, recreate="always") as batch_op:
                for fk_name, ref_table, col_name, ondelete in fk_by_table.get(table_name, []):
                    batch_op.create_foreign_key(
                        fk_name, ref_table, [col_name], ["id"], ondelete=ondelete
                    )
                for ck_name, ck_sql in _CHECK_CONSTRAINTS.get(table_name, []):
                    batch_op.create_check_constraint(ck_name, ck_sql)
        _ensure_sqlite_expression_indexes()


def downgrade() -> None:
    bind = op.get_bind()
    dialect = bind.dialect.name

    # 1. Drop CHECK constraints + 5 new Foreign Keys
    if dialect == "postgresql":
        for table_name, checks in _CHECK_CONSTRAINTS.items():
            for ck_name, _ck_sql in checks:
                if _pg_constraint_exists(bind, table_name, ck_name):
                    op.drop_constraint(ck_name, table_name, type_="check")
        for fk_name, table_name, _ref_table, _col_name, _ondelete in _NEW_FKS:
            if _pg_constraint_exists(bind, table_name, fk_name):
                op.drop_constraint(fk_name, table_name, type_="foreignkey")
    else:
        op.execute(sa.text("DROP TRIGGER IF EXISTS trg_case_activities_no_delete"))
        fk_by_table: dict[str, list[str]] = {}
        for fk_name, table_name, _ref_table, _col_name, _ondelete in _NEW_FKS:
            fk_by_table.setdefault(table_name, []).append(fk_name)
        affected_tables = sorted(set(fk_by_table.keys()) | set(_CHECK_CONSTRAINTS.keys()))
        for table_name in affected_tables:
            with op.batch_alter_table(table_name, recreate="always") as batch_op:
                for ck_name, _ck_sql in _CHECK_CONSTRAINTS.get(table_name, []):
                    batch_op.drop_constraint(ck_name, type_="check")
                for fk_name in fk_by_table.get(table_name, []):
                    batch_op.drop_constraint(fk_name, type_="foreignkey")
        # Recreate the expression/partial indexes and trigger that existed before 0025
        op.execute(sa.text("CREATE INDEX IF NOT EXISTS idx_events_object_class_lower ON events (lower(object_class))"))
        op.execute(sa.text("CREATE INDEX IF NOT EXISTS idx_events_event_type_lower ON events (lower(event_type))"))
        op.execute(sa.text("CREATE INDEX IF NOT EXISTS idx_events_severity_lower ON events (lower(severity))"))
        op.execute(
            sa.text(
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_device_health_open_incident "
                "ON device_health_incidents (device_type, device_id) WHERE state = 'OPEN'"
            )
        )
        op.execute(sa.text(_SQLITE_CASE_ACTIVITY_NO_DELETE_SQL))

    # 2. Drop functional LOWER(email) unique index
    op.execute(sa.text("DROP INDEX IF EXISTS uq_users_email_lower"))

    # 3. Drop 4 GIN indexes (PostgreSQL)
    if dialect == "postgresql":
        for ix_name, table_name, _col_name in _GIN_INDEXES:
            if ix_name in _existing_index_names(bind, table_name):
                op.drop_index(ix_name, table_name=table_name)

    # 4. Drop 49 newly created indexes
    for ix_name, table_name, _col_name in reversed(_NEW_INDEXES):
        if ix_name in _existing_index_names(bind, table_name):
            op.drop_index(ix_name, table_name=table_name)

    # 5. Restore 18 legacy index names
    for old_name, new_name, table_name, col_name in _INDEX_RENAMES:
        existing = _existing_index_names(bind, table_name)
        if dialect == "postgresql":
            if new_name in existing and old_name not in existing:
                op.execute(sa.text(f'ALTER INDEX "{new_name}" RENAME TO "{old_name}"'))
        else:
            if new_name in existing:
                op.drop_index(new_name, table_name=table_name)
            if old_name not in existing:
                op.create_index(old_name, table_name, [col_name])

    # 6. Restore 3 dropped redundant indexes
    for ix_name, table_name, col_name, is_unique in _REDUNDANT_INDEXES:
        if ix_name not in _existing_index_names(bind, table_name):
            op.create_index(ix_name, table_name, [col_name], unique=is_unique)

    # 7. Restore PostgreSQL UniqueConstraint names & JSONB -> JSON column types
    if dialect == "postgresql":
        for table_name, old_uq, new_uq in _PG_UQ_RENAMES:
            if _pg_constraint_exists(bind, table_name, new_uq) and not _pg_constraint_exists(
                bind, table_name, old_uq
            ):
                op.execute(
                    sa.text(f'ALTER TABLE "{table_name}" RENAME CONSTRAINT "{new_uq}" TO "{old_uq}"')
                )
        for table_name, col_name, default_lit in _JSONB_COLUMNS:
            op.execute(
                sa.text(f'ALTER TABLE "{table_name}" ALTER COLUMN "{col_name}" DROP DEFAULT')
            )
            op.execute(
                sa.text(
                    f'ALTER TABLE "{table_name}" ALTER COLUMN "{col_name}" '
                    f'TYPE json USING "{col_name}"::json'
                )
            )
            if default_lit is not None:
                op.execute(
                    sa.text(
                        f'ALTER TABLE "{table_name}" ALTER COLUMN "{col_name}" '
                        f"SET DEFAULT {default_lit}::json"
                    )
                )
