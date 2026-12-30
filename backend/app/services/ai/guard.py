"""SEC-005: application-side wrapper around :mod:`model_integrity` raising ``ModelLoadError`` subclasses."""

from __future__ import annotations

from pathlib import Path

from app.core.config import settings

from .base import ModelLoadError
from .model_integrity import (
    ModelIntegrityError,
    UnsafeModelFormatError,
    is_pickle_artifact,
    verify_before_load,
)


class ModelIntegrityViolation(ModelLoadError):
    """Raised when a model artefact fails pinned-digest verification (HTTP 422 / 400)."""


class UnsafeModelFormatViolation(ModelIntegrityViolation):
    """Raised when a pickle/format policy violation blocks loading (HTTP 403)."""


def guard_model_file(
    path: str | Path,
    expected_sha256: str | None,
    *,
    manifest_path: str | Path | None = None,
) -> str:
    """Verify (and for pickle artefacts, policy-check & opcode-scan) a model file BEFORE any ML library opens it."""
    try:
        return verify_before_load(
            path,
            expected_sha256,
            allow_unsafe=settings.allow_unsafe_pytorch_pickle,
            manifest_path=manifest_path,
        )
    except UnsafeModelFormatError as exc:
        raise UnsafeModelFormatViolation(str(exc)) from exc
    except ModelIntegrityError as exc:
        raise ModelIntegrityViolation(str(exc)) from exc


__all__ = [
    "ModelIntegrityViolation",
    "UnsafeModelFormatViolation",
    "guard_model_file",
    "is_pickle_artifact",
]
