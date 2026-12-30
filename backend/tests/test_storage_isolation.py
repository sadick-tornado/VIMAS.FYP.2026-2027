"""Regression tests guaranteeing pytest never reads or mutates live repository ./data/."""
from __future__ import annotations

from pathlib import Path

from app.core.config import ROOT, settings

_SEEN_DIRS: set[Path] = set()


def test_storage_dir_is_isolated_from_live_repo_data_first() -> None:
    live_data = (ROOT / "data").resolve()
    active_storage = Path(settings.storage_dir).expanduser().resolve()
    assert active_storage != live_data
    assert live_data not in active_storage.parents
    assert active_storage.is_dir()
    marker = active_storage / "snapshots" / "isolation_probe.jpg"
    marker.write_bytes(b"probe")
    assert not (live_data / "snapshots" / "isolation_probe.jpg").exists()
    _SEEN_DIRS.add(active_storage)


def test_storage_dir_is_unique_per_test_function() -> None:
    live_data = (ROOT / "data").resolve()
    active_storage = Path(settings.storage_dir).expanduser().resolve()
    assert active_storage != live_data
    assert live_data not in active_storage.parents
    assert active_storage not in _SEEN_DIRS
    assert not (active_storage / "snapshots" / "isolation_probe.jpg").exists()
