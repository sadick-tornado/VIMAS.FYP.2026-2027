"""Tamper-evident SHA-256 hash chaining & verification for ``audit_logs`` (VIMAS-AUD-PRV-005)."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from typing import Any
from uuid import uuid4

from sqlalchemy import event as sa_event, select, text
from sqlalchemy.orm import Session

GENESIS_AUDIT_HASH = "0" * 64
_PG_AUDIT_CHAIN_ADVISORY_LOCK_KEY = 884210937
_HOOK_INSTALLED = False


def _canonical_utc_iso(dt: datetime | None) -> str:
    if dt is None:
        return ""
    if dt.tzinfo is None:
        utc_dt = dt.replace(tzinfo=timezone.utc)
    else:
        utc_dt = dt.astimezone(timezone.utc)
    return utc_dt.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _canonical_details_json(details: Any) -> str:
    if details is None:
        return "{}"
    if isinstance(details, str):
        try:
            parsed = json.loads(details)
            return json.dumps(parsed, sort_keys=True, separators=(",", ":"), default=str)
        except Exception:
            return json.dumps(details, sort_keys=True, separators=(",", ":"), default=str)
    return json.dumps(details, sort_keys=True, separators=(",", ":"), default=str)


def compute_audit_entry_hash(
    *,
    chain_seq: int,
    prev_hash: str,
    entry_id: str,
    action: str,
    entity_type: str,
    entity_id: str | None,
    details: Any,
    created_at: datetime | None,
) -> str:
    """Compute canonical SHA-256 digest over immutable audit fields + previous chain link.

    Note: ``user_id`` FK is intentionally captured immutably inside ``details["_actor_id"]``
    at insert time rather than hashed from the mutable FK column so ``ON DELETE SET NULL``
    when removing a user never invalidates historical hash-chain verification.
    """
    payload = "|".join(
        [
            str(int(chain_seq)),
            str(prev_hash),
            str(entry_id),
            str(action),
            str(entity_type),
            "" if entity_id is None else str(entity_id),
            _canonical_details_json(details),
            _canonical_utc_iso(created_at),
        ]
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _before_flush_chain_audit_logs(session: Session, flush_context: Any, instances: Any) -> None:
    from app.database.models import AuditLog

    new_audits = [
        obj
        for obj in session.new
        if isinstance(obj, AuditLog) and not obj.entry_hash
    ]
    if not new_audits:
        return

    bind = session.get_bind()
    dialect_name = bind.dialect.name if bind is not None else ""
    if dialect_name == "postgresql":
        session.execute(
            text("SELECT pg_advisory_xact_lock(:k)"),
            {"k": _PG_AUDIT_CHAIN_ADVISORY_LOCK_KEY},
        )

    latest = session.execute(
        select(AuditLog.chain_seq, AuditLog.entry_hash)
        .where(AuditLog.entry_hash.is_not(None))
        .order_by(AuditLog.chain_seq.desc(), AuditLog.created_at.desc(), AuditLog.id.desc())
        .limit(1)
    ).first()

    prev_seq = int(latest[0]) if (latest is not None and latest[0] is not None) else 0
    prev_hash = str(latest[1]) if (latest is not None and latest[1]) else GENESIS_AUDIT_HASH

    for row in new_audits:
        if not row.id:
            row.id = str(uuid4())
        if row.created_at is None:
            row.created_at = datetime.now(timezone.utc)
        elif row.created_at.tzinfo is None:
            row.created_at = row.created_at.replace(tzinfo=timezone.utc)

        details_dict = dict(row.details or {}) if isinstance(row.details, dict) else {"value": row.details}
        if row.user_id and "_actor_id" not in details_dict:
            details_dict["_actor_id"] = str(row.user_id)
        row.details = details_dict

        prev_seq += 1
        row.chain_seq = prev_seq
        row.prev_hash = prev_hash
        row.entry_hash = compute_audit_entry_hash(
            chain_seq=prev_seq,
            prev_hash=prev_hash,
            entry_id=row.id,
            action=row.action,
            entity_type=row.entity_type,
            entity_id=row.entity_id,
            details=row.details,
            created_at=row.created_at,
        )
        prev_hash = row.entry_hash


def install_audit_hash_chain_hook() -> None:
    """Register the global SQLAlchemy Session ``before_flush`` audit-log chaining hook once."""
    global _HOOK_INSTALLED
    if _HOOK_INSTALLED:
        return
    sa_event.listen(Session, "before_flush", _before_flush_chain_audit_logs)
    _HOOK_INSTALLED = True


def verify_audit_log_hash_chain(db: Session) -> dict[str, Any]:
    """Verify cryptographic continuity and integrity of all persisted ``audit_logs`` rows."""
    from app.database.models import AuditLog

    rows = list(
        db.scalars(
            select(AuditLog).order_by(
                AuditLog.chain_seq.asc(),
                AuditLog.created_at.asc(),
                AuditLog.id.asc(),
            )
        ).all()
    )
    if not rows:
        return {
            "valid": True,
            "checked_entries": 0,
            "first_seq": None,
            "last_seq": None,
            "broken_entry_id": None,
            "reason": None,
        }

    expected_prev: str | None = None
    first_seq: int | None = None
    last_seq: int | None = None

    for idx, row in enumerate(rows):
        if row.chain_seq is None or not row.prev_hash or not row.entry_hash:
            return {
                "valid": False,
                "checked_entries": idx,
                "first_seq": first_seq,
                "last_seq": last_seq,
                "broken_entry_id": row.id,
                "reason": "Audit entry is missing chain_seq, prev_hash, or entry_hash.",
            }
        seq = int(row.chain_seq)
        if idx == 0:
            first_seq = seq
            if seq == 1 and row.prev_hash != GENESIS_AUDIT_HASH:
                return {
                    "valid": False,
                    "checked_entries": idx,
                    "first_seq": first_seq,
                    "last_seq": last_seq,
                    "broken_entry_id": row.id,
                    "reason": "Genesis audit entry prev_hash does not match genesis sentinel.",
                }
        else:
            if row.prev_hash != expected_prev:
                return {
                    "valid": False,
                    "checked_entries": idx,
                    "first_seq": first_seq,
                    "last_seq": last_seq,
                    "broken_entry_id": row.id,
                    "reason": "prev_hash linkage mismatch (entry deleted, reordered, or tampered).",
                }
            if last_seq is not None and seq != last_seq + 1:
                return {
                    "valid": False,
                    "checked_entries": idx,
                    "first_seq": first_seq,
                    "last_seq": last_seq,
                    "broken_entry_id": row.id,
                    "reason": f"Non-contiguous chain_seq gap ({last_seq} -> {seq}).",
                }

        recomputed = compute_audit_entry_hash(
            chain_seq=seq,
            prev_hash=row.prev_hash,
            entry_id=row.id,
            action=row.action,
            entity_type=row.entity_type,
            entity_id=row.entity_id,
            details=row.details,
            created_at=row.created_at,
        )
        if recomputed != row.entry_hash:
            return {
                "valid": False,
                "checked_entries": idx,
                "first_seq": first_seq,
                "last_seq": last_seq,
                "broken_entry_id": row.id,
                "reason": "entry_hash mismatch (audit record content was modified).",
            }
        expected_prev = row.entry_hash
        last_seq = seq

    return {
        "valid": True,
        "checked_entries": len(rows),
        "first_seq": first_seq,
        "last_seq": last_seq,
        "broken_entry_id": None,
        "reason": None,
    }
