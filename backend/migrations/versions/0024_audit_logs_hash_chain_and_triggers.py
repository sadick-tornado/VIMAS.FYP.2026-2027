"""Audit log tamper-evident SHA-256 hash chain columns, backfill, and append-only DB triggers (VIMAS-AUD-PRV-005).

Revision ID: d4f8b2c6a931
Revises: c9e4a1f6b823
Create Date: 2026-12-30
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json

from alembic import op
import sqlalchemy as sa

revision = "d4f8b2c6a931"
down_revision = "c9e4a1f6b823"
branch_labels = None
depends_on = None

GENESIS_HASH = "0" * 64


def _canonical_utc_iso(dt: datetime | str | None) -> str:
    if dt is None:
        return ""
    if isinstance(dt, str):
        parsed = datetime.fromisoformat(dt.replace("Z", "+00:00"))
    else:
        parsed = dt
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    else:
        parsed = parsed.astimezone(timezone.utc)
    return parsed.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _canonical_details(details: object) -> str:
    if details is None:
        return "{}"
    if isinstance(details, str):
        try:
            details = json.loads(details)
        except Exception:
            pass
    return json.dumps(details, sort_keys=True, separators=(",", ":"), default=str)


def upgrade() -> None:
    bind = op.get_bind()
    dialect = bind.dialect.name

    with op.batch_alter_table("audit_logs") as batch_op:
        batch_op.add_column(sa.Column("chain_seq", sa.BigInteger(), nullable=True))
        batch_op.add_column(sa.Column("prev_hash", sa.String(length=64), nullable=True))
        batch_op.add_column(sa.Column("entry_hash", sa.String(length=64), nullable=True))
        batch_op.create_index("ix_audit_logs_chain_seq", ["chain_seq"], unique=False)
        batch_op.create_index("ix_audit_logs_entry_hash", ["entry_hash"], unique=False)

    # Backfill existing audit_logs rows with a continuous SHA-256 hash chain before attaching triggers.
    rows = bind.execute(
        sa.text(
            "SELECT id, user_id, action, entity_type, entity_id, details, created_at "
            "FROM audit_logs ORDER BY created_at ASC, id ASC"
        )
    ).fetchall()
    prev_hash = GENESIS_HASH
    for seq, (row_id, _uid, action, entity_type, entity_id, details, created_at) in enumerate(rows, start=1):
        payload = "|".join(
            [
                str(seq),
                prev_hash,
                str(row_id),
                str(action),
                str(entity_type),
                "" if entity_id is None else str(entity_id),
                _canonical_details(details),
                _canonical_utc_iso(created_at),
            ]
        )
        entry_hash = hashlib.sha256(payload.encode("utf-8")).hexdigest()
        bind.execute(
            sa.text(
                "UPDATE audit_logs SET chain_seq = :seq, prev_hash = :ph, entry_hash = :eh WHERE id = :id"
            ),
            {"seq": seq, "ph": prev_hash, "eh": entry_hash, "id": row_id},
        )
        prev_hash = entry_hash

    if dialect == "postgresql":
        op.execute(
            """
            CREATE OR REPLACE FUNCTION vimas_audit_logs_append_only()
            RETURNS TRIGGER AS $$
            BEGIN
                IF TG_OP = 'UPDATE' THEN
                    IF NEW.id = OLD.id
                       AND NEW.action = OLD.action
                       AND NEW.entity_type = OLD.entity_type
                       AND NEW.entity_id IS NOT DISTINCT FROM OLD.entity_id
                       AND NEW.details::text = OLD.details::text
                       AND NEW.created_at = OLD.created_at
                       AND NEW.chain_seq IS NOT DISTINCT FROM OLD.chain_seq
                       AND NEW.prev_hash IS NOT DISTINCT FROM OLD.prev_hash
                       AND NEW.entry_hash IS NOT DISTINCT FROM OLD.entry_hash
                       AND OLD.user_id IS NOT NULL
                       AND NEW.user_id IS NULL THEN
                        RETURN NEW;
                    END IF;
                    RAISE EXCEPTION 'audit_logs is append-only; UPDATE is prohibited';
                ELSIF TG_OP = 'DELETE' THEN
                    IF current_setting('vimas.allow_audit_retention_prune', true) = 'on' THEN
                        RETURN OLD;
                    END IF;
                    RAISE EXCEPTION 'audit_logs is append-only; DELETE is prohibited';
                END IF;
                RETURN NULL;
            END;
            $$ LANGUAGE plpgsql;
            """
        )
        op.execute("DROP TRIGGER IF EXISTS trg_audit_logs_append_only ON audit_logs")
        op.execute(
            """
            CREATE TRIGGER trg_audit_logs_append_only
            BEFORE UPDATE OR DELETE ON audit_logs
            FOR EACH ROW EXECUTE FUNCTION vimas_audit_logs_append_only();
            """
        )
    else:
        op.execute(
            """
            CREATE TRIGGER IF NOT EXISTS trg_audit_logs_no_update
            BEFORE UPDATE ON audit_logs
            WHEN NEW.id != OLD.id
              OR NEW.action != OLD.action
              OR NEW.entity_type != OLD.entity_type
              OR COALESCE(NEW.entity_id, '') != COALESCE(OLD.entity_id, '')
              OR COALESCE(NEW.details, '') != COALESCE(OLD.details, '')
              OR NEW.created_at != OLD.created_at
              OR COALESCE(NEW.chain_seq, -1) != COALESCE(OLD.chain_seq, -1)
              OR COALESCE(NEW.prev_hash, '') != COALESCE(OLD.prev_hash, '')
              OR COALESCE(NEW.entry_hash, '') != COALESCE(OLD.entry_hash, '')
              OR (NEW.user_id IS NOT NULL AND NEW.user_id != COALESCE(OLD.user_id, ''))
            BEGIN
                SELECT RAISE(ABORT, 'audit_logs is append-only; UPDATE is prohibited');
            END;
            """
        )
        op.execute(
            """
            CREATE TRIGGER IF NOT EXISTS trg_audit_logs_no_delete
            BEFORE DELETE ON audit_logs
            WHEN NOT EXISTS (
                SELECT 1 FROM app_settings
                WHERE key = '__audit_retention_ctx'
                  AND json_extract(value, '$.allow_prune') = 1
            )
            BEGIN
                SELECT RAISE(ABORT, 'audit_logs is append-only; DELETE is prohibited');
            END;
            """
        )


def downgrade() -> None:
    dialect = op.get_bind().dialect.name
    if dialect == "postgresql":
        op.execute("DROP TRIGGER IF EXISTS trg_audit_logs_append_only ON audit_logs")
        op.execute("DROP FUNCTION IF EXISTS vimas_audit_logs_append_only()")
    else:
        op.execute("DROP TRIGGER IF EXISTS trg_audit_logs_no_delete")
        op.execute("DROP TRIGGER IF EXISTS trg_audit_logs_no_update")

    with op.batch_alter_table("audit_logs") as batch_op:
        batch_op.drop_index("ix_audit_logs_entry_hash")
        batch_op.drop_index("ix_audit_logs_chain_seq")
        batch_op.drop_column("entry_hash")
        batch_op.drop_column("prev_hash")
        batch_op.drop_column("chain_seq")
