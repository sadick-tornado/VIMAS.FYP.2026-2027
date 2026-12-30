"""VIMAS F03 Credential Vault CLI — status and zero-downtime key rotation (VIMAS-AUD-SEC-006).

Usage:
    python -m app.services.connectivity.vault_cli status
    python -m app.services.connectivity.vault_cli rotate-key [--migrate-from-app-secret]
"""

from __future__ import annotations

import argparse
import json
import sys

from app.database.session import SessionLocal
from app.services.connectivity.security import (
    rotate_device_credentials_in_db,
    vault_key_status,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="VIMAS Device Credential Vault management CLI")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("status", help="Show non-secret vault key readiness and fingerprint")
    rot = sub.add_parser(
        "rotate-key",
        help="Re-encrypt all DeviceCredential rows under active DEVICE_CREDENTIAL_KEY (aes256gcm-hkdf-v2)",
    )
    rot.add_argument(
        "--migrate-from-app-secret",
        action="store_true",
        help="Also try legacy APP_SECRET decryption for pre-SEC-006 v1 rows during one-time migration",
    )
    args = parser.parse_args(argv)

    if args.command == "status":
        print(json.dumps(vault_key_status(), indent=2))
        return 0

    if args.command == "rotate-key":
        with SessionLocal() as db:
            summary = rotate_device_credentials_in_db(
                db,
                allow_legacy_app_secret_source=bool(args.migrate_from_app_secret),
            )
        print(json.dumps(summary, indent=2))
        return 0

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
