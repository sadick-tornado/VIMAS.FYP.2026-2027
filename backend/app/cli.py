"""VIMAS backend offline maintenance CLI (``python -m app.cli ...``)."""

from __future__ import annotations

import argparse
import json
import sys
from typing import Sequence

from app.database.session import SessionLocal
from app.services.observations.integrity import backfill_evidence_asset_hashes
from app.services.retention_worker import run_retention_sweep
from app.services.storage_outbox import drain_file_deletion_outbox


def _cmd_backfill_evidence_hashes(args: argparse.Namespace) -> int:
    with SessionLocal() as db:
        summary = backfill_evidence_asset_hashes(
            db,
            dry_run=bool(args.dry_run),
            import_external=bool(args.import_external),
        )
    if args.json:
        print(json.dumps(summary, indent=2, sort_keys=True))
    else:
        mode = "DRY-RUN" if summary["dry_run"] else "APPLIED"
        print(
            f"[{mode}] evidence_assets scanned={summary['scanned']} "
            f"hashed={summary['hashed']} already_hashed={summary['already_hashed']} "
            f"mismatched={summary['mismatched']} missing={summary['missing']} "
            f"imported={summary['imported']} "
            f"model_snapshots_backfilled={summary['model_snapshots_backfilled']}"
        )
    return 0


def _cmd_drain_file_outbox(args: argparse.Namespace) -> int:
    stats = drain_file_deletion_outbox(limit=int(args.limit))
    if args.json:
        print(json.dumps(stats, indent=2, sort_keys=True))
    else:
        print(
            f"file_deletion_outbox processed={stats['processed']} "
            f"deleted={stats['deleted']} skipped={stats['skipped']} failed={stats['failed']}"
        )
    return 0


def _cmd_run_retention_sweep(args: argparse.Namespace) -> int:
    summary = run_retention_sweep(session_factory=SessionLocal, dry_run=bool(args.dry_run))
    if args.json:
        print(json.dumps(summary, indent=2, sort_keys=True))
    else:
        mode = "DRY-RUN" if summary["dry_run"] else "APPLIED"
        print(
            f"[{mode}] retention sweep: sightings_deleted={summary['sightings_deleted']} "
            f"events_deleted={summary['events_deleted']} jobs_deleted={summary['jobs_deleted']} "
            f"evidence_deleted={summary['evidence_deleted']} "
            f"legal_hold_skipped={summary['sightings_skipped_legal_hold'] + summary['events_skipped_legal_hold'] + summary['jobs_skipped_legal_hold']} "
            f"outbox_deleted={summary['outbox']['deleted']}"
        )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app.cli",
        description="VIMAS offline maintenance and integrity administration CLI.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_backfill = sub.add_parser(
        "backfill-evidence-hashes",
        help="Compute and persist SHA-256 digests for unhashed evidence_assets rows.",
    )
    p_backfill.add_argument(
        "--dry-run",
        action="store_true",
        help="Inspect and report changes without mutating database or files.",
    )
    p_backfill.add_argument(
        "--import-external",
        action="store_true",
        help="Copy external phase5f_dataset evidence files into managed storage/evidence/imported/.",
    )
    p_backfill.add_argument(
        "--json",
        action="store_true",
        help="Emit machine-readable JSON output.",
    )
    p_backfill.set_defaults(func=_cmd_backfill_evidence_hashes)

    p_outbox = sub.add_parser(
        "drain-file-outbox",
        help="Drain pending committed entries from file_deletion_outbox.",
    )
    p_outbox.add_argument("--limit", type=int, default=200, help="Max pending rows to drain.")
    p_outbox.add_argument("--json", action="store_true", help="Emit JSON output.")
    p_outbox.set_defaults(func=_cmd_drain_file_outbox)

    p_ret = sub.add_parser(
        "run-retention-sweep",
        help="Execute one dynamic data-retention sweep respecting F10 Legal Hold and file_deletion_outbox.",
    )
    p_ret.add_argument(
        "--dry-run",
        action="store_true",
        help="Report what would be pruned without modifying database or disk.",
    )
    p_ret.add_argument("--json", action="store_true", help="Emit JSON output.")
    p_ret.set_defaults(func=_cmd_run_retention_sweep)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
