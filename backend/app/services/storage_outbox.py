"""Transactional file-deletion outbox service (VIMAS-AUD-DB-003).

Eliminates split-transaction filesystem mutations by recording pending file unlinks inside
the caller's active database transaction (``file_deletion_outbox``) and draining them strictly
AFTER ``COMMIT`` (and on backend startup recovery). Never deletes files outside managed
``settings.storage_dir`` or files still referenced by remaining database rows.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Callable

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.database.models import EvidenceAsset, FileDeletionOutbox, VideoAnalysisJob, utcnow
from app.database.session import SessionLocal
from app.services.analysis.dataset_import import is_contained_in_dataset_root
from app.services.observations.service import resolve_managed_file, validate_storage_key


logger = logging.getLogger("vimas.storage_outbox")


def enqueue_file_deletion(
    db: Session,
    *,
    storage_domain: str,
    storage_key: str,
    reason: str = "record_deleted",
) -> FileDeletionOutbox | None:
    """Enqueue a managed storage file for post-commit deletion inside ``db``'s transaction.

    Refuses non-``storage`` domains (such as read-only ``phase5f_dataset``) and traversal keys.
    Does NOT touch disk and does NOT commit the caller's session.
    """
    if storage_domain != "storage" or not storage_key:
        return None
    try:
        clean_key = validate_storage_key("storage", storage_key)
    except (PermissionError, ValueError) as exc:
        logger.warning("Refusing to enqueue invalid deletion key %r: %s", storage_key, exc)
        return None

    row = FileDeletionOutbox(
        storage_domain="storage",
        storage_key=clean_key,
        reason=(reason or "record_deleted")[:80],
        attempts=0,
        last_error=None,
    )
    db.add(row)
    return row


def enqueue_managed_path_deletion(
    db: Session,
    path: Path | str,
    *,
    reason: str = "record_deleted",
) -> FileDeletionOutbox | None:
    """Resolve ``path`` strictly inside ``settings.storage_dir`` and enqueue it in the outbox."""
    if not path:
        return None
    try:
        storage_root = Path(settings.storage_dir).expanduser().resolve()
        candidate = Path(path).expanduser().resolve()
    except OSError:
        return None

    if is_contained_in_dataset_root(candidate):
        logger.warning("Refusing to enqueue protected Phase 5F dataset file: %s", candidate)
        return None
    if candidate == storage_root or storage_root not in candidate.parents:
        return None

    rel_key = candidate.relative_to(storage_root).as_posix()
    return enqueue_file_deletion(
        db,
        storage_domain="storage",
        storage_key=rel_key,
        reason=reason,
    )


def _is_storage_key_still_referenced(db: Session, rel_key: str, resolved_path: Path) -> bool:
    """Confirm no remaining DB rows still point to ``rel_key`` or ``resolved_path``."""
    asset_ref = db.scalar(
        select(EvidenceAsset.id)
        .where(
            EvidenceAsset.storage_domain == "storage",
            EvidenceAsset.storage_key == rel_key,
        )
        .limit(1)
    )
    if asset_ref is not None:
        return True

    resolved_str = str(resolved_path)
    job_ref = db.scalar(
        select(VideoAnalysisJob.id)
        .where(
            or_(
                VideoAnalysisJob.video_path == resolved_str,
                VideoAnalysisJob.original_video_path == resolved_str,
                VideoAnalysisJob.effective_processing_path == resolved_str,
            )
        )
        .limit(1)
    )
    return job_ref is not None


def drain_file_deletion_outbox(
    *,
    session_factory: Callable[[], Session] | None = None,
    limit: int = 200,
    max_attempts: int = 25,
) -> dict[str, int]:
    """Drain committed pending ``file_deletion_outbox`` entries safely on disk.

    Safe to call post-commit and at application startup. Retries transient ``OSError`` failures
    up to ``max_attempts`` while marking completed or still-referenced items cleanly.
    """
    factory = session_factory or SessionLocal
    stats = {"processed": 0, "deleted": 0, "skipped": 0, "failed": 0}

    with factory() as db:
        rows = list(
            db.scalars(
                select(FileDeletionOutbox)
                .where(
                    FileDeletionOutbox.deleted_at.is_(None),
                    FileDeletionOutbox.attempts < int(max_attempts),
                )
                .order_by(FileDeletionOutbox.created_at.asc())
                .limit(int(limit))
            ).all()
        )
        if not rows:
            return stats

        storage_root = Path(settings.storage_dir).expanduser().resolve()

        for row in rows:
            stats["processed"] += 1
            if row.storage_domain != "storage" or not row.storage_key:
                row.deleted_at = utcnow()
                row.last_error = "skipped_non_storage_domain"
                stats["skipped"] += 1
                continue

            try:
                resolved = resolve_managed_file("storage", row.storage_key)
            except (PermissionError, ValueError) as exc:
                row.deleted_at = utcnow()
                row.last_error = f"skipped_unsafe_path: {exc}"[:500]
                stats["skipped"] += 1
                continue

            if is_contained_in_dataset_root(resolved) or storage_root not in resolved.parents:
                row.deleted_at = utcnow()
                row.last_error = "skipped_protected_root"
                stats["skipped"] += 1
                continue

            if _is_storage_key_still_referenced(db, row.storage_key, resolved):
                row.deleted_at = utcnow()
                row.last_error = "skipped_still_referenced"
                stats["skipped"] += 1
                continue

            try:
                if resolved.is_file():
                    resolved.unlink()
                row.deleted_at = utcnow()
                row.last_error = None
                stats["deleted"] += 1
            except OSError as exc:
                row.attempts = int(row.attempts or 0) + 1
                row.last_error = f"{type(exc).__name__}: {exc}"[:500]
                stats["failed"] += 1
                logger.warning(
                    "Outbox file deletion retry %s/%s failed for %s: %s",
                    row.attempts,
                    max_attempts,
                    row.storage_key,
                    exc,
                )

        db.commit()

    return stats
