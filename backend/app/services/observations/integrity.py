"""Cryptographic SHA-256 evidence integrity verification & backfill (VIMAS-AUD-DB-001)."""

from __future__ import annotations

import hashlib
import logging
from pathlib import Path
import shutil
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.database.models import AuditLog, EvidenceAsset, ModelConfig, ModelSnapshot, SystemLog, User, utcnow


logger = logging.getLogger("vimas.evidence_integrity")

INTEGRITY_VERIFIED_AT_WRITE = "VERIFIED_AT_WRITE"
INTEGRITY_HASHED_RETROACTIVELY = "HASHED_RETROACTIVELY"
INTEGRITY_HASH_MISMATCH = "HASH_MISMATCH"
INTEGRITY_FILE_MISSING = "FILE_MISSING"
INTEGRITY_UNVERIFIED = "UNVERIFIED"

ALLOWED_INTEGRITY_STATUSES: frozenset[str] = frozenset(
    {
        INTEGRITY_VERIFIED_AT_WRITE,
        INTEGRITY_HASHED_RETROACTIVELY,
        INTEGRITY_HASH_MISMATCH,
        INTEGRITY_FILE_MISSING,
        INTEGRITY_UNVERIFIED,
    }
)

# Files <= 25 MiB are SHA-256 verified inline on every read; larger files verify on download/export.
INLINE_VERIFY_MAX_BYTES = 25 * 1024 * 1024


class EvidenceTamperError(RuntimeError):
    """Raised when an evidence file on disk does not match its persisted SHA-256 digest."""

    def __init__(
        self,
        *,
        evidence_id: str,
        expected_sha256: str,
        actual_sha256: str,
    ) -> None:
        self.evidence_id = str(evidence_id)
        self.expected_sha256 = str(expected_sha256)
        self.actual_sha256 = str(actual_sha256)
        super().__init__(
            f"Evidence integrity verification failed for asset {self.evidence_id}: "
            "on-disk SHA-256 digest does not match persisted record."
        )


def compute_file_sha256(path: Path) -> tuple[str, int]:
    """Stream-hash a file on disk and return ``(lowercase_hex_sha256, file_size_bytes)``."""
    resolved = Path(path)
    size = resolved.stat().st_size
    with resolved.open("rb") as fh:
        digest = hashlib.file_digest(fh, "sha256").hexdigest().lower()
    return digest, int(size)


def build_integrity_headers(
    asset: EvidenceAsset | None = None,
    *,
    sha256: str | None = None,
    integrity_status: str | None = None,
) -> dict[str, str]:
    """Build deterministic HTTP integrity headers for evidence media responses."""
    digest = (sha256 or (asset.sha256 if asset is not None else None) or "").strip().lower()
    status = (
        integrity_status
        or (getattr(asset, "integrity_status", None) if asset is not None else None)
        or INTEGRITY_UNVERIFIED
    )
    headers: dict[str, str] = {"X-VIMAS-Integrity-Status": status}
    if digest:
        headers["ETag"] = f'"sha256-{digest}"'
        headers["X-VIMAS-Evidence-SHA256"] = digest
    return headers


def verify_evidence_asset_integrity(
    db: Session,
    asset: EvidenceAsset,
    resolved_path: Path,
    *,
    actor: User | None = None,
    verify_always: bool = False,
) -> str:
    """Verify an ``EvidenceAsset`` against its on-disk file, failing closed on tamper.

    On digest mismatch:
      - Marks ``asset.integrity_status = 'HASH_MISMATCH'`` & updates ``integrity_verified_at``
      - Writes a ``critical`` ``SystemLog`` AND an ``AuditLog`` tamper event
      - Commits immediately so tamper evidence persists even as the API returns HTTP 409
      - Raises ``EvidenceTamperError``
    """
    if not resolved_path.is_file():
        asset.integrity_status = INTEGRITY_FILE_MISSING
        asset.integrity_verified_at = utcnow()
        db.commit()
        raise FileNotFoundError(f"Evidence asset {asset.id} file is missing on disk.")

    size_bytes = int(resolved_path.stat().st_size)
    expected = (asset.sha256 or "").strip().lower()

    if not expected:
        actual_sha, actual_size = compute_file_sha256(resolved_path)
        asset.sha256 = actual_sha
        asset.file_size_bytes = actual_size
        asset.integrity_status = INTEGRITY_HASHED_RETROACTIVELY
        asset.integrity_verified_at = utcnow()
        db.flush()
        return actual_sha

    should_hash = (
        verify_always
        or size_bytes <= INLINE_VERIFY_MAX_BYTES
        or asset.integrity_status in {INTEGRITY_HASH_MISMATCH, INTEGRITY_UNVERIFIED, INTEGRITY_FILE_MISSING}
    )
    if not should_hash:
        return expected

    actual_sha, actual_size = compute_file_sha256(resolved_path)
    if actual_sha != expected:
        now = utcnow()
        asset.integrity_status = INTEGRITY_HASH_MISMATCH
        asset.integrity_verified_at = now

        tamper_details = {
            "evidence_id": asset.id,
            "event_id": asset.event_id,
            "job_id": asset.job_id,
            "storage_domain": asset.storage_domain,
            "storage_key": asset.storage_key,
            "expected_sha256": expected,
            "actual_sha256": actual_sha,
            "expected_size_bytes": asset.file_size_bytes,
            "actual_size_bytes": actual_size,
        }
        db.add(
            SystemLog(
                level="critical",
                source="evidence.integrity",
                message=(
                    f"Evidence integrity mismatch detected for asset {asset.id} "
                    f"(expected {expected[:12]}..., actual {actual_sha[:12]}...)."
                ),
                details=tamper_details,
            )
        )
        db.add(
            AuditLog(
                user_id=actor.id if actor is not None else None,
                action="evidence.integrity.hash_mismatch",
                entity_type="evidence_asset",
                entity_id=asset.id,
                details=tamper_details,
            )
        )
        db.commit()
        logger.critical(
            "Evidence tamper detected: evidence_id=%s expected=%s actual=%s",
            asset.id,
            expected,
            actual_sha,
        )
        raise EvidenceTamperError(
            evidence_id=asset.id,
            expected_sha256=expected,
            actual_sha256=actual_sha,
        )

    asset.file_size_bytes = actual_size
    if asset.integrity_status not in {INTEGRITY_VERIFIED_AT_WRITE, INTEGRITY_HASHED_RETROACTIVELY}:
        asset.integrity_status = INTEGRITY_VERIFIED_AT_WRITE
    asset.integrity_verified_at = utcnow()
    db.flush()
    return actual_sha


def backfill_evidence_asset_hashes(
    db: Session,
    *,
    dry_run: bool = False,
    import_external: bool = False,
) -> dict[str, Any]:
    """Idempotently compute & persist missing SHA-256 digests across ``evidence_assets``.

    - Files present on disk with ``sha256 IS NULL`` are hashed and marked ``HASHED_RETROACTIVELY``.
    - Missing files are marked ``FILE_MISSING``.
    - Already-hashed rows are verified on disk (marking ``HASH_MISMATCH`` if altered).
    - When ``import_external=True``, ``phase5f_dataset`` assets are copied into managed
      ``settings.storage_dir / 'evidence' / 'imported'`` and re-pointed to domain ``'storage'``.
    - Also backfills missing ``model_snapshots.model_sha256`` from linked ``model_configs`` weights
      when present on disk.
    """
    summary: dict[str, Any] = {
        "scanned": 0,
        "hashed": 0,
        "already_hashed": 0,
        "mismatched": 0,
        "missing": 0,
        "imported": 0,
        "model_snapshots_backfilled": 0,
        "dry_run": bool(dry_run),
    }

    from app.services.observations.service import resolve_managed_file

    assets = list(db.scalars(select(EvidenceAsset).order_by(EvidenceAsset.created_at.asc())).all())
    imported_dir = Path(settings.storage_dir).expanduser().resolve() / "evidence" / "imported"
    now = utcnow()

    for asset in assets:
        summary["scanned"] += 1
        try:
            resolved = resolve_managed_file(asset.storage_domain, asset.storage_key)
        except (PermissionError, ValueError):
            summary["missing"] += 1
            if not dry_run:
                asset.integrity_status = INTEGRITY_FILE_MISSING
                asset.integrity_verified_at = now
            continue

        if not resolved.is_file():
            summary["missing"] += 1
            if not dry_run:
                asset.integrity_status = INTEGRITY_FILE_MISSING
                asset.integrity_verified_at = now
            continue

        if import_external and asset.storage_domain == "phase5f_dataset":
            safe_name = Path(asset.storage_key).name
            dest_rel = f"evidence/imported/{asset.id}_{safe_name}"
            dest_path = imported_dir / f"{asset.id}_{safe_name}"
            if not dry_run:
                imported_dir.mkdir(parents=True, exist_ok=True)
                if not dest_path.exists():
                    shutil.copy2(resolved, dest_path)
                asset.storage_domain = "storage"
                asset.storage_key = dest_rel
                resolved = dest_path
            summary["imported"] += 1

        digest, size_bytes = compute_file_sha256(resolved)
        existing_sha = (asset.sha256 or "").strip().lower()
        if not existing_sha:
            summary["hashed"] += 1
            if not dry_run:
                asset.sha256 = digest
                asset.file_size_bytes = size_bytes
                asset.integrity_status = INTEGRITY_HASHED_RETROACTIVELY
                asset.integrity_verified_at = now
        elif existing_sha != digest:
            summary["mismatched"] += 1
            if not dry_run:
                asset.integrity_status = INTEGRITY_HASH_MISMATCH
                asset.integrity_verified_at = now
        else:
            summary["already_hashed"] += 1
            if not dry_run:
                if asset.file_size_bytes is None:
                    asset.file_size_bytes = size_bytes
                if asset.integrity_status == INTEGRITY_UNVERIFIED:
                    asset.integrity_status = INTEGRITY_VERIFIED_AT_WRITE
                if asset.integrity_verified_at is None:
                    asset.integrity_verified_at = now

    # Backfill missing model_snapshots.model_sha256 when linked weights exist on disk
    unhashed_snaps = list(
        db.scalars(select(ModelSnapshot).where(ModelSnapshot.model_sha256.is_(None))).all()
    )
    for snap in unhashed_snaps:
        resolved_sha: str | None = None
        if snap.model_id:
            mcfg = db.get(ModelConfig, snap.model_id)
            if mcfg is not None:
                if mcfg.sha256:
                    resolved_sha = str(mcfg.sha256).strip().lower()
                elif mcfg.weights_path:
                    wpath = Path(mcfg.weights_path).expanduser()
                    if wpath.is_file():
                        resolved_sha, _ = compute_file_sha256(wpath)
                        if not dry_run:
                            mcfg.sha256 = resolved_sha
        if resolved_sha:
            summary["model_snapshots_backfilled"] += 1
            if not dry_run:
                snap.model_sha256 = resolved_sha

    if not dry_run:
        db.commit()

    return summary
