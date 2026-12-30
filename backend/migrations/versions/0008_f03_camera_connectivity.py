"""F03: Camera connectivity, secure device credentials, capability snapshots, NVR/DVR & retrieval.

Revision ID: c94f1a8e5d21
Revises: b72e4d918c3a
Create Date: 2026-12-14
"""

from alembic import op
import sqlalchemy as sa


revision = "c94f1a8e5d21"
down_revision = "b72e4d918c3a"
branch_labels = None
depends_on = None


def _ts(name: str, *, nullable: bool = False) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=nullable)


def upgrade() -> None:
    # 1. Separate encrypted credential vault
    op.create_table(
        "device_credentials",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("label", sa.String(length=120), nullable=False),
        sa.Column("scheme", sa.String(length=32), nullable=False, server_default="aes256gcm-v1"),
        sa.Column("key_fingerprint", sa.String(length=32), nullable=False),
        sa.Column("nonce_b64", sa.String(length=64), nullable=False),
        sa.Column("ciphertext_b64", sa.Text(), nullable=False),
        sa.Column("has_username", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("has_password", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("created_by_id", sa.String(length=36), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        _ts("rotated_at", nullable=True),
        _ts("created_at"),
        _ts("updated_at"),
    )

    # 2. Camera connectivity configuration & health state (1:1 with F01 CameraInventory)
    op.create_table(
        "camera_connections",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column(
            "camera_inventory_id",
            sa.String(length=36),
            sa.ForeignKey("camera_inventory.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "runtime_camera_id",
            sa.String(length=36),
            sa.ForeignKey("cameras.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "credential_id",
            sa.String(length=36),
            sa.ForeignKey("device_credentials.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("protocol_mode", sa.String(length=24), nullable=False, server_default="MANUAL_RTSP"),
        sa.Column("host", sa.String(length=255), nullable=False),
        sa.Column("rtsp_port", sa.Integer(), nullable=False, server_default="554"),
        sa.Column("rtsp_scheme", sa.String(length=12), nullable=False, server_default="rtsp"),
        sa.Column("rtsp_path", sa.String(length=512), nullable=True),
        sa.Column("substream_path", sa.String(length=512), nullable=True),
        sa.Column("rtsp_transport", sa.String(length=12), nullable=False, server_default="tcp"),
        sa.Column("onvif_port", sa.Integer(), nullable=True),
        sa.Column("onvif_use_tls", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("onvif_endpoint_path", sa.String(length=255), nullable=True),
        sa.Column("tls_verify", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("trusted_cert_sha256", sa.String(length=96), nullable=True),
        sa.Column("selected_main_profile", sa.String(length=120), nullable=True),
        sa.Column("selected_sub_profile", sa.String(length=120), nullable=True),
        sa.Column(
            "selected_monitoring_profile",
            sa.String(length=16),
            nullable=False,
            server_default="substream",
        ),
        sa.Column("is_test_source", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("connection_state", sa.String(length=24), nullable=False, server_default="CONFIGURED"),
        _ts("state_updated_at"),
        _ts("last_attempt_at", nullable=True),
        _ts("last_success_at", nullable=True),
        _ts("last_seen_at", nullable=True),
        sa.Column("last_error_code", sa.String(length=48), nullable=True),
        sa.Column("last_error_message", sa.Text(), nullable=True),
        sa.Column("last_latency_ms", sa.Float(), nullable=True),
        sa.Column("stream_metadata_json", sa.JSON(), nullable=False),
        sa.Column("current_capability_snapshot_id", sa.String(length=36), nullable=True),
        sa.Column("created_by_id", sa.String(length=36), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        _ts("created_at"),
        _ts("updated_at"),
        sa.UniqueConstraint("camera_inventory_id", name="uq_camera_connections_inventory"),
    )
    op.create_index("ix_camera_connections_inventory", "camera_connections", ["camera_inventory_id"])
    op.create_index("ix_camera_connections_runtime", "camera_connections", ["runtime_camera_id"])
    op.create_index("ix_camera_connections_credential", "camera_connections", ["credential_id"])
    op.create_index(
        "ix_camera_connections_state_updated",
        "camera_connections",
        ["connection_state", "state_updated_at"],
    )

    # 3. NVR / DVR recorder devices
    op.create_table(
        "recorder_devices",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("site_id", sa.String(length=36), sa.ForeignKey("sites.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("code", sa.String(length=40), nullable=False),
        sa.Column("name", sa.String(length=150), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("host", sa.String(length=255), nullable=False),
        sa.Column("rtsp_port", sa.Integer(), nullable=False, server_default="554"),
        sa.Column("onvif_port", sa.Integer(), nullable=True),
        sa.Column("use_tls", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("tls_verify", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("trusted_cert_sha256", sa.String(length=96), nullable=True),
        sa.Column("protocol_mode", sa.String(length=32), nullable=False, server_default="ONVIF_PROFILE_G"),
        sa.Column("vendor_adapter", sa.String(length=48), nullable=False, server_default="generic_onvif"),
        sa.Column("manufacturer", sa.String(length=120), nullable=True),
        sa.Column("device_model", sa.String(length=120), nullable=True),
        sa.Column("firmware_version", sa.String(length=80), nullable=True),
        sa.Column(
            "credential_id",
            sa.String(length=36),
            sa.ForeignKey("device_credentials.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("connection_state", sa.String(length=24), nullable=False, server_default="CONFIGURED"),
        _ts("state_updated_at"),
        _ts("last_attempt_at", nullable=True),
        _ts("last_success_at", nullable=True),
        _ts("last_seen_at", nullable=True),
        sa.Column("last_error_code", sa.String(length=48), nullable=True),
        sa.Column("last_error_message", sa.Text(), nullable=True),
        sa.Column("capabilities_json", sa.JSON(), nullable=False),
        sa.Column("current_capability_snapshot_id", sa.String(length=36), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="ACTIVE"),
        _ts("archived_at", nullable=True),
        sa.Column("created_by_id", sa.String(length=36), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        _ts("created_at"),
        _ts("updated_at"),
        sa.UniqueConstraint("site_id", "code", name="uq_recorder_devices_site_code"),
    )
    op.create_index("ix_recorder_devices_site_id", "recorder_devices", ["site_id"])
    op.create_index("ix_recorder_devices_credential_id", "recorder_devices", ["credential_id"])
    op.create_index("ix_recorder_devices_connection_state", "recorder_devices", ["connection_state"])
    op.create_index("ix_recorder_devices_status", "recorder_devices", ["status"])

    # 4. NVR / DVR recording channels mapped to F01 CameraInventory
    op.create_table(
        "recorder_channels",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column(
            "recorder_id",
            sa.String(length=36),
            sa.ForeignKey("recorder_devices.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("channel_number", sa.Integer(), nullable=False),
        sa.Column("channel_id", sa.String(length=80), nullable=False),
        sa.Column("name", sa.String(length=150), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("rtsp_path", sa.String(length=512), nullable=True),
        sa.Column("substream_path", sa.String(length=512), nullable=True),
        sa.Column("recording_token", sa.String(length=120), nullable=True),
        sa.Column("profiles_json", sa.JSON(), nullable=False),
        sa.Column("recording_support", sa.String(length=24), nullable=False, server_default="UNKNOWN"),
        sa.Column(
            "camera_inventory_id",
            sa.String(length=36),
            sa.ForeignKey("camera_inventory.id", ondelete="SET NULL"),
            nullable=True,
        ),
        _ts("created_at"),
        _ts("updated_at"),
        sa.UniqueConstraint("recorder_id", "channel_id", name="uq_recorder_channels_rec_chan"),
        sa.UniqueConstraint("camera_inventory_id", name="uq_recorder_channels_camera_inventory"),
    )
    op.create_index("ix_recorder_channels_recorder_id", "recorder_channels", ["recorder_id"])
    op.create_index("ix_recorder_channels_camera_inventory_id", "recorder_channels", ["camera_inventory_id"])

    # 5. Timestamped device capability snapshots
    op.create_table(
        "device_capability_snapshots",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column(
            "camera_inventory_id",
            sa.String(length=36),
            sa.ForeignKey("camera_inventory.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column(
            "recorder_id",
            sa.String(length=36),
            sa.ForeignKey("recorder_devices.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column("certainty_level", sa.String(length=48), nullable=False, server_default="UNKNOWN"),
        sa.Column("verification_method", sa.String(length=48), nullable=False, server_default="none"),
        sa.Column("manufacturer", sa.String(length=120), nullable=True),
        sa.Column("device_model", sa.String(length=120), nullable=True),
        sa.Column("firmware_version", sa.String(length=80), nullable=True),
        sa.Column("serial_masked", sa.String(length=80), nullable=True),
        _ts("device_time_utc", nullable=True),
        sa.Column("clock_offset_seconds", sa.Float(), nullable=True),
        sa.Column("advertised_profiles_json", sa.JSON(), nullable=False),
        sa.Column("conformance_verified_profiles_json", sa.JSON(), nullable=False),
        sa.Column("services_json", sa.JSON(), nullable=False),
        sa.Column("media_profiles_json", sa.JSON(), nullable=False),
        sa.Column("ptz_capabilities_json", sa.JSON(), nullable=False),
        sa.Column("recording_capabilities_json", sa.JSON(), nullable=False),
        sa.Column("event_metadata_capabilities_json", sa.JSON(), nullable=False),
        sa.Column("feature_matrix_json", sa.JSON(), nullable=False),
        _ts("observed_at"),
    )
    op.create_index(
        "ix_capability_snapshots_cam_time",
        "device_capability_snapshots",
        ["camera_inventory_id", "observed_at"],
    )
    op.create_index(
        "ix_capability_snapshots_rec_time",
        "device_capability_snapshots",
        ["recorder_id", "observed_at"],
    )

    # 6. User-triggered ONVIF WS-Discovery observations
    op.create_table(
        "discovered_devices",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("discovery_run_id", sa.String(length=36), nullable=False),
        sa.Column("device_urn", sa.String(length=200), nullable=False),
        sa.Column("endpoint_address", sa.String(length=512), nullable=False),
        sa.Column("host", sa.String(length=255), nullable=False),
        sa.Column("port", sa.Integer(), nullable=False, server_default="80"),
        sa.Column("xaddrs_json", sa.JSON(), nullable=False),
        sa.Column("scopes_json", sa.JSON(), nullable=False),
        sa.Column("advertised_types_json", sa.JSON(), nullable=False),
        sa.Column("manufacturer", sa.String(length=120), nullable=True),
        sa.Column("device_model", sa.String(length=120), nullable=True),
        sa.Column("firmware_version", sa.String(length=80), nullable=True),
        sa.Column("interface_scope", sa.String(length=120), nullable=True),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="DISCOVERED"),
        sa.Column(
            "mapped_camera_inventory_id",
            sa.String(length=36),
            sa.ForeignKey("camera_inventory.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "mapped_recorder_id",
            sa.String(length=36),
            sa.ForeignKey("recorder_devices.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("discovered_by_id", sa.String(length=36), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        _ts("discovered_at"),
        _ts("last_seen_at"),
        sa.UniqueConstraint("device_urn", "host", "port", name="uq_discovered_devices_urn_endpoint"),
    )
    op.create_index("ix_discovered_devices_run_id", "discovered_devices", ["discovery_run_id"])
    op.create_index("ix_discovered_devices_host", "discovered_devices", ["host"])
    op.create_index("ix_discovered_devices_status", "discovered_devices", ["status"])

    # 7. Persisted background NVR/DVR recording retrieval tasks
    op.create_table(
        "recording_retrieval_tasks",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column(
            "recorder_id",
            sa.String(length=36),
            sa.ForeignKey("recorder_devices.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "recorder_channel_id",
            sa.String(length=36),
            sa.ForeignKey("recorder_channels.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "camera_inventory_id",
            sa.String(length=36),
            sa.ForeignKey("camera_inventory.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("recording_token", sa.String(length=160), nullable=True),
        _ts("start_time_utc"),
        _ts("end_time_utc"),
        sa.Column("timezone_name", sa.String(length=80), nullable=False, server_default="UTC"),
        sa.Column("state", sa.String(length=24), nullable=False, server_default="queued"),
        sa.Column("progress", sa.Float(), nullable=False, server_default="0.0"),
        sa.Column("bytes_downloaded", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("expected_bytes", sa.BigInteger(), nullable=True),
        sa.Column("sha256", sa.String(length=64), nullable=True),
        sa.Column("relative_output_key", sa.Text(), nullable=True),
        sa.Column("error_code", sa.String(length=48), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("metadata_json", sa.JSON(), nullable=False),
        sa.Column(
            "media_source_id",
            sa.String(length=36),
            sa.ForeignKey("media_sources.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "evidence_asset_id",
            sa.String(length=36),
            sa.ForeignKey("evidence_assets.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("created_by_id", sa.String(length=36), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        _ts("started_at", nullable=True),
        _ts("completed_at", nullable=True),
        _ts("created_at"),
        _ts("updated_at"),
    )
    op.create_index("ix_recording_retrieval_recorder_id", "recording_retrieval_tasks", ["recorder_id"])
    op.create_index("ix_recording_retrieval_channel_id", "recording_retrieval_tasks", ["recorder_channel_id"])
    op.create_index("ix_recording_retrieval_cam_id", "recording_retrieval_tasks", ["camera_inventory_id"])
    op.create_index("ix_recording_retrieval_media_source_id", "recording_retrieval_tasks", ["media_source_id"])
    op.create_index("ix_recording_retrieval_evidence_id", "recording_retrieval_tasks", ["evidence_asset_id"])
    op.create_index(
        "ix_recording_retrieval_state_time",
        "recording_retrieval_tasks",
        ["state", "created_at"],
    )


def downgrade() -> None:
    op.drop_table("recording_retrieval_tasks")
    op.drop_table("discovered_devices")
    op.drop_table("device_capability_snapshots")
    op.drop_table("recorder_channels")
    op.drop_table("recorder_devices")
    op.drop_table("camera_connections")
    op.drop_table("device_credentials")
