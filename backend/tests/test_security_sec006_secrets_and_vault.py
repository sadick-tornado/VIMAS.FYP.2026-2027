"""Security regression tests for VIMAS-AUD-SEC-006 (placeholder APP_SECRET, vault key separation & rotation)."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from sqlalchemy import create_engine, inspect

from app.core.config import Settings, settings
from app.database.models import DeviceCredential
from app.database.session import get_db
from app.services.connectivity.security import (
    VAULT_AAD_V1,
    VAULT_SCHEME_V1,
    VAULT_SCHEME_V2,
    ConnectivitySecurityError,
    CredentialVaultUnconfiguredError,
    DeviceSecretPayload,
    _VAULT_LEGACY_STATIC_SALT,
    decrypt_device_credential_row,
    decrypt_device_secret,
    encrypt_device_secret,
    rotate_device_credentials_in_db,
    vault_key_status,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = Path(__file__).resolve().parents[1]


def test_sec006_env_example_contains_no_hardcoded_secrets():
    env_example = (REPO_ROOT / ".env.example").read_text(encoding="utf-8")
    values: dict[str, str] = {}
    for line in env_example.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        k, v = stripped.split("=", 1)
        values[k.strip()] = v.strip()

    assert values.get("APP_SECRET") == "", ".env.example must leave APP_SECRET empty"
    assert values.get("DEVICE_CREDENTIAL_KEY") == "", ".env.example must leave DEVICE_CREDENTIAL_KEY empty"
    assert values.get("POSTGRES_PASSWORD") == "", ".env.example must leave POSTGRES_PASSWORD empty"
    assert "replace-with-a-random-secret" not in env_example
    assert "vimas-local-change-me" not in env_example


@pytest.mark.parametrize(
    "env_name,bad_secret",
    [
        ("development", "replace-with-a-random-secret-at-least-32-characters-long"),
        ("PRODUCTION", "replace-with-a-random-secret-at-least-32-characters-long"),
        ("Production", "change-me-before-deployment"),
        ("development", "change-me-before-deployment"),
        ("development", ""),
        ("PRODUCTION", ""),
        ("development", "short-secret-16c"),
        ("development", "a" * 64),
        ("development", "01234567" * 8),
        ("PRODUCTION", "01234567" * 8),
    ],
)
def test_sec006_settings_rejects_placeholder_empty_short_and_low_entropy_secrets(
    monkeypatch, env_name, bad_secret
):
    monkeypatch.delenv("VIMAS_TESTING", raising=False)
    monkeypatch.delenv("APP_SECRET", raising=False)
    monkeypatch.delenv("DEVICE_CREDENTIAL_KEY", raising=False)
    with pytest.raises(ValueError, match="APP_SECRET"):
        Settings(
            _env_file=None,
            environment=env_name,
            app_secret=bad_secret,
        )


def test_sec006_settings_normalizes_environment_and_enforces_key_separation(monkeypatch):
    monkeypatch.delenv("VIMAS_TESTING", raising=False)
    strong = secrets.token_urlsafe(48)
    s = Settings(_env_file=None, environment="  PRODUCTION  ", app_secret=strong)
    assert s.environment == "production"

    # Reusing APP_SECRET as DEVICE_CREDENTIAL_KEY must be rejected
    with pytest.raises(ValueError, match="distinct from APP_SECRET"):
        Settings(
            _env_file=None,
            environment="production",
            app_secret=strong,
            device_credential_key=strong,
        )

    # Distinct strong keys succeed
    strong_vault = secrets.token_urlsafe(48)
    s2 = Settings(
        _env_file=None,
        environment="PRODUCTION",
        app_secret=strong,
        device_credential_key=strong_vault,
    )
    assert s2.device_credential_key == strong_vault


def test_sec006_vault_never_falls_back_to_app_secret_and_uses_per_record_salt(monkeypatch):
    strong_app = secrets.token_urlsafe(48)
    monkeypatch.setattr(settings, "app_secret", strong_app)
    monkeypatch.setattr(settings, "device_credential_key", None)
    monkeypatch.setattr(settings, "device_credential_key_previous", None)

    status = vault_key_status()
    assert status["configured"] is False
    assert status["key_source"] is None
    with pytest.raises(CredentialVaultUnconfiguredError):
        encrypt_device_secret("admin", "CamPass!99")

    # Equal to APP_SECRET must also be rejected
    monkeypatch.setattr(settings, "device_credential_key", strong_app)
    with pytest.raises(CredentialVaultUnconfiguredError, match="distinct from APP_SECRET"):
        encrypt_device_secret("admin", "CamPass!99")

    # Dedicated random key encrypts under aes256gcm-hkdf-v2 with unique random salt & nonce per record
    vault_k1 = secrets.token_urlsafe(48)
    monkeypatch.setattr(settings, "device_credential_key", vault_k1)
    assert vault_key_status()["configured"] is True
    assert vault_key_status()["key_source"] == "DEVICE_CREDENTIAL_KEY"

    b1 = encrypt_device_secret("admin", "CamPass!99")
    b2 = encrypt_device_secret("admin", "CamPass!99")
    assert b1.scheme == VAULT_SCHEME_V2
    assert b1.salt_b64 and b2.salt_b64 and b1.salt_b64 != b2.salt_b64
    assert b1.nonce_b64 != b2.nonce_b64
    assert b1.ciphertext_b64 != b2.ciphertext_b64
    assert decrypt_device_secret(b1.nonce_b64, b1.ciphertext_b64, salt_b64=b1.salt_b64, scheme=b1.scheme) == DeviceSecretPayload("admin", "CamPass!99")


def test_sec006_zero_downtime_vault_key_rotation_v1_and_v2(client, monkeypatch):
    old_key = secrets.token_urlsafe(48)
    new_key = secrets.token_urlsafe(48)
    monkeypatch.setattr(settings, "device_credential_key", old_key)
    monkeypatch.setattr(settings, "device_credential_key_previous", None)

    # Craft a legacy v1 row encrypted with static salt under old_key
    hkdf_v1 = HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=_VAULT_LEGACY_STATIC_SALT,
        info=b"vimas-f03-aes256gcm",
    )
    v1_aes = hkdf_v1.derive(old_key.encode("utf-8"))
    v1_nonce = os.urandom(12)
    v1_ct = AESGCM(v1_aes).encrypt(
        v1_nonce,
        json.dumps({"u": "legacy_u", "p": "legacy_p"}, separators=(",", ":")).encode("utf-8"),
        VAULT_AAD_V1,
    )
    old_fp = hashlib.sha256(b"vimas-key-fp:" + old_key.encode("utf-8")).hexdigest()[:16]

    # Craft a v2 row under old_key
    v2_blob = encrypt_device_secret("v2_user", "v2_pass")

    db_gen = client.app.dependency_overrides[get_db]()
    db = next(db_gen)
    try:
        r_v1 = DeviceCredential(
            label="Legacy V1 Cam",
            scheme=VAULT_SCHEME_V1,
            key_fingerprint=old_fp,
            salt_b64=None,
            nonce_b64=base64.urlsafe_b64encode(v1_nonce).decode("ascii"),
            ciphertext_b64=base64.urlsafe_b64encode(v1_ct).decode("ascii"),
            has_username=True,
            has_password=True,
        )
        r_v2 = DeviceCredential(
            label="V2 Old-Key Cam",
            scheme=v2_blob.scheme,
            key_fingerprint=v2_blob.key_fingerprint,
            salt_b64=v2_blob.salt_b64,
            nonce_b64=v2_blob.nonce_b64,
            ciphertext_b64=v2_blob.ciphertext_b64,
            has_username=True,
            has_password=True,
        )
        db.add_all([r_v1, r_v2])
        db.commit()

        # Switch to new_key with DEVICE_CREDENTIAL_KEY_PREVIOUS=old_key: decryption works seamlessly
        monkeypatch.setattr(settings, "device_credential_key", new_key)
        monkeypatch.setattr(settings, "device_credential_key_previous", old_key)
        assert decrypt_device_credential_row(r_v1) == DeviceSecretPayload("legacy_u", "legacy_p")
        assert decrypt_device_credential_row(r_v2) == DeviceSecretPayload("v2_user", "v2_pass")

        # Run rotation helper -> both rows upgraded to v2 under new_key
        summary = rotate_device_credentials_in_db(db)
        assert summary["total"] == 2
        assert summary["rotated"] == 2
        assert summary["upgraded_from_v1"] == 1
        assert summary["already_current"] == 0

        # Remove previous key completely -> both rows MUST still decrypt cleanly under new_key only
        monkeypatch.setattr(settings, "device_credential_key_previous", None)
        db.refresh(r_v1)
        db.refresh(r_v2)
        assert r_v1.scheme == VAULT_SCHEME_V2 and r_v1.salt_b64 is not None
        assert r_v2.scheme == VAULT_SCHEME_V2 and r_v2.salt_b64 is not None
        assert r_v1.key_fingerprint == summary["active_key_fingerprint"]
        assert decrypt_device_credential_row(r_v1) == DeviceSecretPayload("legacy_u", "legacy_p")
        assert decrypt_device_credential_row(r_v2) == DeviceSecretPayload("v2_user", "v2_pass")

        # Re-running rotation is idempotent
        summary2 = rotate_device_credentials_in_db(db)
        assert summary2["rotated"] == 0 and summary2["already_current"] == 2

        # Wrong key fails decryption cleanly
        monkeypatch.setattr(settings, "device_credential_key", secrets.token_urlsafe(48))
        with pytest.raises(ConnectivitySecurityError):
            decrypt_device_credential_row(r_v1)
    finally:
        db_gen.close()


def test_sec006_alembic_0015_upgrade_downgrade_reupgrade(monkeypatch, tmp_path):
    db_path = tmp_path / "sec006_mig0015.sqlite3"
    db_url = f"sqlite:///{db_path}"
    monkeypatch.setattr(settings, "database_url", db_url)

    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    cfg.set_main_option("sqlalchemy.url", db_url)

    command.upgrade(cfg, "d82a4f91e30b")
    eng = create_engine(db_url)
    try:
        cols_before = {c["name"] for c in inspect(eng).get_columns("device_credentials")}
        assert "salt_b64" not in cols_before

        command.upgrade(cfg, "head")
        cols_after = {c["name"] for c in inspect(eng).get_columns("device_credentials")}
        assert "salt_b64" in cols_after

        command.downgrade(cfg, "d82a4f91e30b")
        cols_down = {c["name"] for c in inspect(eng).get_columns("device_credentials")}
        assert "salt_b64" not in cols_down

        command.upgrade(cfg, "head")
        cols_reup = {c["name"] for c in inspect(eng).get_columns("device_credentials")}
        assert "salt_b64" in cols_reup
    finally:
        eng.dispose()
