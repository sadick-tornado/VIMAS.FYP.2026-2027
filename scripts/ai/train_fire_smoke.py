"""Reproducible Fire & Smoke YOLO training pipeline for VIMAS.

Designed to run on a GPU host (local GPU workstation, Google Colab, or Kaggle)
and safely transfer/deploy the validated checkpoint to ``models/weights/fire_smoke.pt``.
Training dependencies (``ultralytics``, ``torch``) are imported lazily only when
executing training, keeping VIMAS runtime dependencies decoupled.

Safety and reproducibility guarantees:
- Enforces canonical VIMAS class mapping ``{0: "fire", 1: "smoke"}``.
- Validates that ``data.yaml`` uses the ``val`` split for validation/early stopping
  and never points ``train`` or ``val`` to the held-out ``test`` split.
- Refuses silent CPU fallback when a CUDA GPU device is requested.
- Refuses to overwrite existing non-empty experiment directories on new runs
  (``exist_ok=False``) and supports explicit checkpoint resumption via
  ``--resume-from <path/to/last.pt>``.
- Supports atomic periodic checkpoint synchronization to persistent storage
  (e.g. Google Drive) via Ultralytics ``on_model_save`` callbacks so an
  interrupted session never corrupts backed-up checkpoints.
- Refuses to overwrite the protected general model ``yolo26n.pt``.
"""

from __future__ import annotations

import argparse
import csv
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import sys
import time
from typing import Any

import yaml

try:
    from .validate_dataset import CANONICAL_CLASSES, load_class_mapping_from_yaml
except ImportError:  # pragma: no cover - direct script execution
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from validate_dataset import CANONICAL_CLASSES, load_class_mapping_from_yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
PROTECTED_WEIGHTS_NAME = "yolo26n.pt"
HASH_CHUNK_SIZE = 1024 * 1024  # 1 MiB streaming reads


@dataclass
class TrainingConfig:
    data: str
    weights: str = str(REPO_ROOT / "models" / "weights" / "yolo26n.pt")
    epochs: int = 50
    imgsz: int = 640
    batch: int = 16
    device: str = "0"
    workers: int = 4
    project: str = str(REPO_ROOT / "runs" / "fire_smoke")
    name: str = "vimas_fire_smoke"
    patience: int = 15
    seed: int = 42
    deploy_to: str | None = None
    allow_cpu_training: bool = False
    resume_from: str | None = None
    backup_dir: str | None = None
    backup_every: int = 5
    summary_out: str | None = None
    runtime_data_yaml: str | None = None


def sha256_file(path: Path, *, chunk_size: int = HASH_CHUNK_SIZE) -> str:
    """Compute SHA-256 hex digest of a file using streaming reads."""
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(chunk_size), b""):
            digest.update(chunk)
    return digest.hexdigest()


def file_digest_info(path: Path) -> dict[str, Any] | None:
    """Return path, byte size, and streaming SHA-256 digest if file exists."""
    if not path.is_file():
        return None
    return {
        "path": str(path),
        "size_bytes": path.stat().st_size,
        "sha256": sha256_file(path),
    }


def atomic_copy_file(src: Path, dst: Path, *, verify_sha256: bool = True) -> dict[str, Any]:
    """Copy a file atomically via a temporary sibling file and ``os.replace``.

    Prevents partially written files from ever appearing at ``dst`` if the host
    or Google Drive mount is interrupted mid-copy.
    """
    src_resolved = src.expanduser().resolve()
    if not src_resolved.is_file():
        raise FileNotFoundError(f"Source file does not exist: {src_resolved}")

    dst_resolved = dst.expanduser().resolve()
    dst_resolved.parent.mkdir(parents=True, exist_ok=True)

    if src_resolved == dst_resolved:
        return {
            "path": str(dst_resolved),
            "size_bytes": dst_resolved.stat().st_size,
            "sha256": sha256_file(dst_resolved),
        }

    tmp_dst = dst_resolved.parent / f".{dst_resolved.name}.tmp.{os.getpid()}.{time.time_ns()}"
    src_digest = hashlib.sha256()
    bytes_written = 0
    try:
        with src_resolved.open("rb") as src_fh, tmp_dst.open("wb") as dst_fh:
            for chunk in iter(lambda: src_fh.read(HASH_CHUNK_SIZE), b""):
                src_digest.update(chunk)
                dst_fh.write(chunk)
                bytes_written += len(chunk)
            dst_fh.flush()
            try:
                os.fsync(dst_fh.fileno())
            except OSError:
                # Some FUSE mounts (e.g. Google Drive in Colab) may not support fsync
                pass

        expected_sha = src_digest.hexdigest()
        tmp_size = tmp_dst.stat().st_size
        if tmp_size != bytes_written:
            raise IOError(
                f"Atomic copy size mismatch for {dst_resolved.name}: "
                f"wrote {bytes_written} bytes, destination has {tmp_size} bytes"
            )
        if verify_sha256:
            actual_sha = sha256_file(tmp_dst)
            if actual_sha != expected_sha:
                raise IOError(
                    f"Atomic copy SHA-256 mismatch for {dst_resolved.name}: "
                    f"expected={expected_sha}, actual={actual_sha}"
                )

        os.replace(tmp_dst, dst_resolved)
        return {
            "path": str(dst_resolved),
            "size_bytes": tmp_size,
            "sha256": expected_sha,
        }
    finally:
        if tmp_dst.exists():
            try:
                tmp_dst.unlink()
            except OSError:
                pass


def atomic_write_text(path: Path, content: str) -> None:
    """Write UTF-8 text atomically using a temporary file and ``os.replace``."""
    resolved = path.expanduser().resolve()
    resolved.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = resolved.parent / f".{resolved.name}.tmp.{os.getpid()}.{time.time_ns()}"
    try:
        tmp_path.write_text(content, encoding="utf-8")
        os.replace(tmp_path, resolved)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


def atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    """Write JSON atomically using a temporary file and ``os.replace``."""
    atomic_write_text(path, json.dumps(payload, indent=2))


def resolve_data_yaml_splits(data_path: Path) -> dict[str, str | None]:
    """Resolve ``train``, ``val``, and ``test`` paths declared in ``data.yaml``.

    Relative ``path`` entries (such as ``.``) are resolved strictly against
    ``data_path.parent``, never against the current working directory.
    """
    raw = yaml.safe_load(data_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"Dataset YAML {data_path} must contain a mapping")

    base_entry = raw.get("path")
    base_str = str(base_entry).strip() if base_entry is not None else ""
    if base_str:
        base_candidate = Path(base_str).expanduser()
        base_dir = base_candidate.resolve() if base_candidate.is_absolute() else (data_path.parent / base_candidate).resolve()
    else:
        base_dir = data_path.parent.resolve()

    resolved: dict[str, str | None] = {"path": str(base_dir), "train": None, "val": None, "test": None}
    for split in ("train", "val", "test"):
        entry = raw.get(split)
        if entry is None:
            continue
        split_str = str(entry).strip()
        if not split_str:
            continue
        split_candidate = Path(split_str).expanduser()
        split_path = split_candidate.resolve() if split_candidate.is_absolute() else (base_dir / split_candidate).resolve()
        resolved[split] = str(split_path)
    return resolved


def _validate_resolved_splits_exist(
    resolved_splits: dict[str, str | None],
    *,
    require_all_splits: bool = False,
) -> None:
    """Verify declared split directories exist and ``val``/``train`` never point to ``test``."""
    if require_all_splits:
        missing_keys = [split for split in ("train", "val", "test") if not resolved_splits.get(split)]
        if missing_keys:
            raise KeyError(f"Dataset YAML is missing required split key(s): {missing_keys}")

    train_split = resolved_splits.get("train")
    val_split = resolved_splits.get("val")
    test_split = resolved_splits.get("test")

    if train_split is not None and not Path(train_split).exists():
        raise FileNotFoundError(f"data.yaml train path does not exist: {train_split}")
    if val_split is not None and not Path(val_split).exists():
        raise FileNotFoundError(f"data.yaml val path does not exist: {val_split}")
    if test_split is not None and not Path(test_split).exists():
        raise FileNotFoundError(f"data.yaml test path does not exist: {test_split}")

    if val_split is not None and test_split is not None and Path(val_split).resolve() == Path(test_split).resolve():
        raise ValueError(
            f"data.yaml val split ({val_split}) must not point to the held-out test split ({test_split}). "
            "Never use test metrics for early stopping or hyperparameter selection."
        )
    if train_split is not None and test_split is not None and Path(train_split).resolve() == Path(test_split).resolve():
        raise ValueError(
            f"data.yaml train split ({train_split}) must not point to the held-out test split ({test_split})."
        )


def write_runtime_data_yaml(
    source_yaml: Path,
    output_yaml: Path,
    *,
    dataset_root: Path | None = None,
    require_all_splits: bool = False,
) -> tuple[Path, dict[str, str | None]]:
    """Create a runtime dataset YAML with an absolute ``path`` without modifying ``source_yaml``."""
    src_resolved = source_yaml.expanduser().resolve()
    out_resolved = output_yaml.expanduser().resolve()
    if not src_resolved.is_file():
        raise FileNotFoundError(f"Source dataset YAML does not exist: {src_resolved}")
    if out_resolved == src_resolved:
        raise ValueError(
            f"Refusing to overwrite original dataset YAML {src_resolved}; provide a separate runtime YAML path."
        )

    class_mapping = load_class_mapping_from_yaml(src_resolved)
    if class_mapping != CANONICAL_CLASSES:
        raise ValueError(
            f"Dataset YAML {src_resolved} must use canonical VIMAS class mapping {CANONICAL_CLASSES}, "
            f"got {class_mapping}."
        )

    raw = yaml.safe_load(src_resolved.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"Dataset YAML {src_resolved} must contain a mapping")

    if dataset_root is not None:
        resolved_root = dataset_root.expanduser().resolve()
    else:
        resolved_root = Path(str(resolve_data_yaml_splits(src_resolved)["path"])).resolve()

    runtime_payload: dict[str, Any] = {"path": str(resolved_root)}
    resolved_splits: dict[str, str | None] = {
        "path": str(resolved_root),
        "train": None,
        "val": None,
        "test": None,
    }
    for split in ("train", "val", "test"):
        entry = raw.get(split)
        if entry is None:
            continue
        split_str = str(entry).strip()
        if not split_str:
            continue
        split_candidate = Path(split_str).expanduser()
        if split_candidate.is_absolute():
            abs_split = split_candidate.resolve()
            try:
                runtime_payload[split] = abs_split.relative_to(resolved_root).as_posix()
            except ValueError:
                runtime_payload[split] = str(abs_split)
        else:
            abs_split = (resolved_root / split_candidate).resolve()
            runtime_payload[split] = split_candidate.as_posix()
        resolved_splits[split] = str(abs_split)

    _validate_resolved_splits_exist(resolved_splits, require_all_splits=require_all_splits)

    runtime_payload["nc"] = int(raw.get("nc", len(CANONICAL_CLASSES)))
    runtime_payload["names"] = dict(CANONICAL_CLASSES)

    atomic_write_text(out_resolved, yaml.safe_dump(runtime_payload, sort_keys=False))
    return out_resolved, resolved_splits


def prepare_effective_data_yaml(
    source_yaml: Path,
    *,
    fallback_dir: Path,
    runtime_data_yaml: Path | None = None,
    require_all_splits: bool = False,
) -> tuple[Path, dict[str, str | None]]:
    """Return an Ultralytics-safe dataset YAML path with an absolute dataset root."""
    src_resolved = source_yaml.expanduser().resolve()
    if runtime_data_yaml is not None:
        return write_runtime_data_yaml(
            src_resolved,
            runtime_data_yaml,
            require_all_splits=require_all_splits,
        )

    raw = yaml.safe_load(src_resolved.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"Dataset YAML {src_resolved} must contain a mapping")
    raw_path = raw.get("path")
    has_abs_path = bool(raw_path is not None and str(raw_path).strip() and Path(str(raw_path).strip()).is_absolute())
    if has_abs_path:
        resolved_splits = resolve_data_yaml_splits(src_resolved)
        _validate_resolved_splits_exist(resolved_splits, require_all_splits=require_all_splits)
        return src_resolved, resolved_splits

    return write_runtime_data_yaml(
        src_resolved,
        fallback_dir.expanduser().resolve() / "runtime_data.yaml",
        require_all_splits=require_all_splits,
    )


def verify_ultralytics_dataset(
    data_yaml_path: Path,
    expected_splits: dict[str, str | None],
) -> dict[str, Any]:
    """Verify Ultralytics ``check_det_dataset`` resolves splits cleanly with autodownload disabled."""
    try:
        from ultralytics.data.utils import check_det_dataset  # type: ignore[import-not-found]
    except ImportError as exc:
        raise RuntimeError(
            "Ultralytics dataset utilities (ultralytics.data.utils.check_det_dataset) are required."
        ) from exc

    yaml_resolved = data_yaml_path.expanduser().resolve()
    checked = check_det_dataset(str(yaml_resolved), autodownload=False)
    if not isinstance(checked, dict):
        raise RuntimeError(f"check_det_dataset returned unexpected payload for {yaml_resolved}: {type(checked)}")

    verified_splits: dict[str, str | None] = {}
    for split in ("train", "val", "test"):
        expected = expected_splits.get(split)
        actual_raw = checked.get(split)
        if expected is not None:
            if not actual_raw:
                raise RuntimeError(f"Ultralytics check_det_dataset did not resolve {split!r} for {yaml_resolved}")
            expected_path = Path(expected).resolve()
            actual_path = Path(str(actual_raw)).resolve()
            if not actual_path.exists():
                raise FileNotFoundError(f"Ultralytics resolved {split!r} does not exist: {actual_path}")
            if actual_path != expected_path:
                raise RuntimeError(
                    f"Ultralytics resolved {split!r} to unexpected path {actual_path} (expected {expected_path})"
                )
            verified_splits[split] = str(actual_path)
        else:
            verified_splits[split] = str(Path(str(actual_raw)).resolve()) if actual_raw else None

    for req_split in ("train", "val"):
        if not verified_splits.get(req_split):
            raise RuntimeError(f"Ultralytics check_det_dataset missing required split {req_split!r}")
        if not Path(str(verified_splits[req_split])).exists():
            raise FileNotFoundError(f"Ultralytics {req_split!r} path does not exist: {verified_splits[req_split]}")

    if (
        verified_splits.get("val")
        and verified_splits.get("test")
        and Path(str(verified_splits["val"])).resolve() == Path(str(verified_splits["test"])).resolve()
    ):
        raise ValueError("Ultralytics resolved val split to the held-out test split")
    if (
        verified_splits.get("train")
        and verified_splits.get("test")
        and Path(str(verified_splits["train"])).resolve() == Path(str(verified_splits["test"])).resolve()
    ):
        raise ValueError("Ultralytics resolved train split to the held-out test split")

    return {
        "yaml_path": str(yaml_resolved),
        "path": str(checked.get("path", "")),
        "train": verified_splits["train"],
        "val": verified_splits["val"],
        "test": verified_splits["test"],
    }


def validate_training_config(config: TrainingConfig) -> dict[str, Any]:
    """Validate dataset YAML, split isolation, class mapping, weights, and safety constraints."""
    data_path = Path(config.data).expanduser().resolve()
    if not data_path.is_file():
        raise FileNotFoundError(f"Dataset YAML does not exist: {data_path}")

    class_mapping = load_class_mapping_from_yaml(data_path)
    if class_mapping != CANONICAL_CLASSES:
        raise ValueError(
            f"Dataset YAML {data_path} must use canonical VIMAS class mapping {CANONICAL_CLASSES}, "
            f"got {class_mapping}. Run scripts/ai/prepare_dfire.py first."
        )

    resolved_splits = resolve_data_yaml_splits(data_path)
    _validate_resolved_splits_exist(resolved_splits, require_all_splits=False)

    raw_yaml = yaml.safe_load(data_path.read_text(encoding="utf-8"))
    raw_path_entry = raw_yaml.get("path") if isinstance(raw_yaml, dict) else None
    has_abs_path = bool(
        raw_path_entry is not None
        and str(raw_path_entry).strip()
        and Path(str(raw_path_entry).strip()).is_absolute()
    )

    if config.epochs <= 0:
        raise ValueError("epochs must be positive")
    if config.imgsz < 128 or config.imgsz > 2048:
        raise ValueError("imgsz must be between 128 and 2048")
    if config.batch != -1 and config.batch <= 0:
        raise ValueError("batch must be positive or -1 for Ultralytics GPU auto-batch")
    if config.workers < 0:
        raise ValueError("workers must be >= 0")
    if config.patience < 0:
        raise ValueError("patience must be >= 0")
    if config.backup_every <= 0:
        raise ValueError("backup_every must be >= 1")

    if config.deploy_to:
        deploy_path = Path(config.deploy_to).expanduser().resolve()
        if deploy_path.name == PROTECTED_WEIGHTS_NAME:
            raise ValueError(f"Refusing to overwrite protected general model {PROTECTED_WEIGHTS_NAME}")

    if config.resume_from:
        resume_path = Path(config.resume_from).expanduser().resolve()
        if not resume_path.is_file():
            raise FileNotFoundError(f"Resume checkpoint does not exist: {resume_path}")
        if resume_path.name == PROTECTED_WEIGHTS_NAME:
            raise ValueError(
                f"Refusing to resume from protected pretrained weights {PROTECTED_WEIGHTS_NAME}. "
                "Provide an interrupted experiment's weights/last.pt instead."
            )

    protected_prod_weights = (REPO_ROOT / "models" / "weights" / PROTECTED_WEIGHTS_NAME).resolve()
    project_resolved = Path(config.project).expanduser().resolve()
    exp_dir_resolved = (project_resolved / config.name).resolve()
    if exp_dir_resolved == protected_prod_weights or exp_dir_resolved == protected_prod_weights.parent:
        raise ValueError(f"Refusing to use protected weights directory for training outputs: {exp_dir_resolved}")

    if config.device.strip().lower() == "cpu" and config.epochs > 5 and not config.allow_cpu_training:
        raise RuntimeError(
            "Refusing to launch a large (>5 epochs) training job on CPU without --allow-cpu-training. "
            "Use a GPU host (Colab/Kaggle) or pass --epochs <= 5 for sanity checks."
        )

    return {
        "data": str(data_path),
        "source_data_yaml": str(data_path),
        "data_yaml_has_absolute_path": has_abs_path,
        "runtime_data_yaml": str(Path(config.runtime_data_yaml).expanduser().resolve()) if config.runtime_data_yaml else None,
        "resolved_splits": resolved_splits,
        "validation_split_used": "val",
        "test_split_excluded_from_training": True,
        "weights": config.weights,
        "resume_from": str(Path(config.resume_from).expanduser().resolve()) if config.resume_from else None,
        "run_mode": "resume" if config.resume_from else "new",
        "epochs": config.epochs,
        "imgsz": config.imgsz,
        "batch": config.batch,
        "device": config.device,
        "workers": config.workers,
        "project": str(project_resolved),
        "name": config.name,
        "patience": config.patience,
        "seed": config.seed,
        "class_names": CANONICAL_CLASSES,
        "deploy_to": config.deploy_to,
        "backup_dir": str(Path(config.backup_dir).expanduser().resolve()) if config.backup_dir else None,
        "backup_every": config.backup_every,
        "summary_out": str(Path(config.summary_out).expanduser().resolve()) if config.summary_out else None,
    }


def inspect_resume_checkpoint(checkpoint_path: Path, torch_module: Any) -> dict[str, Any]:
    """Inspect a ``last.pt`` checkpoint to verify it is resumable (not already finished)."""
    ckpt = torch_module.load(str(checkpoint_path), map_location="cpu", weights_only=False)
    if not isinstance(ckpt, dict):
        raise ValueError(f"Resume checkpoint {checkpoint_path} is not a valid Ultralytics checkpoint dictionary.")

    saved_epoch = ckpt.get("epoch", -1)
    if saved_epoch is None or int(saved_epoch) < 0:
        raise RuntimeError(
            f"Checkpoint {checkpoint_path} has epoch={saved_epoch}, which indicates training already completed "
            "or the checkpoint was stripped. Start a new experiment instead of resuming."
        )

    train_args = ckpt.get("train_args") or {}
    target_epochs = train_args.get("epochs")
    has_optimizer = ckpt.get("optimizer") is not None
    if not has_optimizer:
        raise RuntimeError(
            f"Checkpoint {checkpoint_path} does not contain optimizer state and cannot safely resume "
            "optimizer/scheduler progress."
        )

    return {
        "checkpoint_path": str(checkpoint_path),
        "last_completed_epoch": int(saved_epoch) + 1,
        "target_epochs": int(target_epochs) if target_epochs is not None else None,
        "has_optimizer": has_optimizer,
        "saved_save_dir": train_args.get("save_dir"),
        "saved_data": train_args.get("data"),
    }


def extract_epoch_stats(save_dir: Path, tracked_best_epoch: int | None, tracked_final_epoch: int | None) -> tuple[int | None, int | None]:
    """Determine (best_epoch, final_epoch) using callback tracking with ``results.csv`` fallback."""
    best_epoch = tracked_best_epoch
    final_epoch = tracked_final_epoch
    results_csv = save_dir / "results.csv"

    if results_csv.is_file():
        best_fitness = float("-inf")
        csv_best_epoch: int | None = None
        csv_max_epoch: int | None = None
        try:
            with results_csv.open("r", encoding="utf-8", newline="") as fh:
                reader = csv.DictReader(fh)
                for row in reader:
                    cleaned = {str(k).strip(): str(v).strip() for k, v in row.items() if k is not None}
                    if "epoch" not in cleaned or not cleaned["epoch"]:
                        continue
                    try:
                        ep = int(float(cleaned["epoch"]))
                    except ValueError:
                        continue
                    if csv_max_epoch is None or ep > csv_max_epoch:
                        csv_max_epoch = ep

                    # Ultralytics default detection fitness: 0.1 * mAP50 + 0.9 * mAP50-95
                    map50_val = cleaned.get("metrics/mAP50(B)")
                    map95_val = cleaned.get("metrics/mAP50-95(B)")
                    if map50_val and map95_val:
                        try:
                            fit = 0.1 * float(map50_val) + 0.9 * float(map95_val)
                            if fit >= best_fitness:
                                best_fitness = fit
                                csv_best_epoch = ep
                        except ValueError:
                            pass
        except OSError:
            pass

        if final_epoch is None or (csv_max_epoch is not None and csv_max_epoch > final_epoch):
            final_epoch = csv_max_epoch
        if best_epoch is None:
            best_epoch = csv_best_epoch

    return best_epoch, final_epoch


class CheckpointBackupManager:
    """Ultralytics callback handler for tracking save_dir/epochs and atomic Drive backups."""

    def __init__(
        self,
        validated_config: dict[str, Any],
        *,
        backup_dir: Path | None = None,
        backup_every: int = 5,
    ) -> None:
        self.validated_config = validated_config
        self.backup_dir = backup_dir.expanduser().resolve() if backup_dir else None
        self.backup_every = max(1, int(backup_every))
        self.actual_save_dir: Path | None = None
        self.best_epoch: int | None = None
        self.last_epoch: int | None = None
        self._last_best_sig: tuple[int, int] | None = None
        self.synced_epochs: list[int] = []
        self.backup_errors: list[dict[str, Any]] = []
        self.last_backup_state: dict[str, Any] | None = None

    def on_train_start(self, trainer: Any) -> None:
        """Record actual resolved save_dir and write train_config.json."""
        save_dir_attr = getattr(trainer, "save_dir", None)
        if save_dir_attr is not None:
            self.actual_save_dir = Path(save_dir_attr).resolve()
            existing_best = self.actual_save_dir / "weights" / "best.pt"
            if existing_best.is_file():
                st = existing_best.stat()
                self._last_best_sig = (st.st_mtime_ns, st.st_size)
            atomic_write_json(self.actual_save_dir / "train_config.json", self.validated_config)
            if self.backup_dir is not None:
                try:
                    self.backup_dir.mkdir(parents=True, exist_ok=True)
                    atomic_write_json(self.backup_dir / "train_config.json", self.validated_config)
                except OSError as exc:
                    self.backup_errors.append({"stage": "on_train_start", "error": str(exc)})
                    print(f"[backup warning] Failed to write train_config.json to backup_dir: {exc}", flush=True)

    def on_model_save(self, trainer: Any) -> None:
        """Atomically sync completed checkpoints after Ultralytics ``save_model()`` finishes."""
        save_dir_attr = getattr(trainer, "save_dir", None)
        if save_dir_attr is not None:
            self.actual_save_dir = Path(save_dir_attr).resolve()

        epoch_0 = getattr(trainer, "epoch", None)
        epoch_1 = int(epoch_0) + 1 if epoch_0 is not None else None
        total_epochs = int(getattr(trainer, "epochs", 0) or 0)
        if epoch_1 is not None:
            self.last_epoch = epoch_1

        best_path = Path(getattr(trainer, "best", self.actual_save_dir / "weights" / "best.pt")) if self.actual_save_dir else None
        last_path = Path(getattr(trainer, "last", self.actual_save_dir / "weights" / "last.pt")) if self.actual_save_dir else None
        csv_path = Path(getattr(trainer, "csv", self.actual_save_dir / "results.csv")) if self.actual_save_dir else None

        # Detect whether best.pt was updated at this epoch
        best_updated = False
        fitness = getattr(trainer, "fitness", None)
        best_fitness = getattr(trainer, "best_fitness", None)
        if best_path is not None and best_path.is_file():
            st = best_path.stat()
            sig = (st.st_mtime_ns, st.st_size)
            if sig != self._last_best_sig:
                self._last_best_sig = sig
                best_updated = True
        if fitness is not None and best_fitness is not None and fitness == best_fitness and epoch_1 is not None:
            self.best_epoch = epoch_1
            best_updated = True
        elif best_updated and epoch_1 is not None and self.best_epoch is None:
            self.best_epoch = epoch_1

        if self.backup_dir is None or self.actual_save_dir is None:
            return

        should_sync_periodic = (
            epoch_1 is None
            or epoch_1 == 1
            or (epoch_1 % self.backup_every == 0)
            or (total_epochs > 0 and epoch_1 >= total_epochs)
            or best_updated
        )
        if not should_sync_periodic:
            return

        try:
            weights_backup_dir = self.backup_dir / "weights"
            weights_backup_dir.mkdir(parents=True, exist_ok=True)

            last_info: dict[str, Any] | None = None
            best_info: dict[str, Any] | None = None

            if last_path is not None and last_path.is_file():
                last_info = atomic_copy_file(last_path, weights_backup_dir / "last.pt", verify_sha256=True)
            if best_path is not None and best_path.is_file() and (best_updated or not (weights_backup_dir / "best.pt").is_file()):
                best_info = atomic_copy_file(best_path, weights_backup_dir / "best.pt", verify_sha256=True)
            elif (weights_backup_dir / "best.pt").is_file():
                best_info = file_digest_info(weights_backup_dir / "best.pt")

            if csv_path is not None and csv_path.is_file():
                atomic_copy_file(csv_path, self.backup_dir / "results.csv", verify_sha256=False)

            args_yaml = self.actual_save_dir / "args.yaml"
            if args_yaml.is_file():
                atomic_copy_file(args_yaml, self.backup_dir / "args.yaml", verify_sha256=False)

            train_cfg_path = self.actual_save_dir / "train_config.json"
            if train_cfg_path.is_file():
                atomic_copy_file(train_cfg_path, self.backup_dir / "train_config.json", verify_sha256=False)

            state = {
                "experiment_name": self.actual_save_dir.name,
                "experiment_dir": str(self.actual_save_dir),
                "backup_dir": str(self.backup_dir),
                "last_backed_up_epoch": epoch_1,
                "total_epochs": total_epochs or None,
                "best_epoch": self.best_epoch,
                "last_pt": last_info,
                "best_pt": best_info,
                "updated_at_utc": datetime.now(timezone.utc).isoformat(),
            }
            atomic_write_json(self.backup_dir / "checkpoint_backup_state.json", state)
            self.last_backup_state = state
            if epoch_1 is not None:
                self.synced_epochs.append(epoch_1)
            print(
                f"[backup] Synced epoch {epoch_1}/{total_epochs or '?'} to {self.backup_dir} "
                f"(best_updated={best_updated}, best_epoch={self.best_epoch})",
                flush=True,
            )
        except Exception as exc:  # pragma: no cover - defensive runtime Drive error guard
            self.backup_errors.append({"epoch": epoch_1, "error": str(exc)})
            print(
                f"[backup warning] Failed to sync epoch {epoch_1} to {self.backup_dir}: {exc}",
                flush=True,
            )


def deploy_validated_checkpoint(best_pt: Path, deploy_target: Path) -> Path:
    """Validate best.pt with FireSmokeDetector before copying to deployment path."""
    if deploy_target.name == PROTECTED_WEIGHTS_NAME:
        raise ValueError(f"Refusing to overwrite protected general model {PROTECTED_WEIGHTS_NAME}")
    if not best_pt.is_file():
        raise FileNotFoundError(f"Trained checkpoint not found: {best_pt}")

    backend_dir = REPO_ROOT / "backend"
    if str(backend_dir) not in sys.path:
        sys.path.insert(0, str(backend_dir))
    from app.services.ai.fire_smoke import FireSmokeDetector

    detector = FireSmokeDetector(best_pt)
    detector.load()
    try:
        _ = dict(detector.classes)
    finally:
        detector.unload()

    deploy_target.parent.mkdir(parents=True, exist_ok=True)
    atomic_copy_file(best_pt, deploy_target, verify_sha256=True)
    return deploy_target


def run_training(config: TrainingConfig, *, dry_run: bool = False) -> dict[str, Any]:
    """Run (or dry-run) Fire & Smoke transfer-learning training."""
    validated = validate_training_config(config)
    project_dir = Path(config.project).expanduser().resolve()
    exp_dir = project_dir / config.name
    backup_dir = Path(config.backup_dir).expanduser().resolve() if config.backup_dir else None
    summary_out = Path(config.summary_out).expanduser().resolve() if config.summary_out else None
    runtime_yaml_opt = Path(config.runtime_data_yaml).expanduser().resolve() if config.runtime_data_yaml else None
    source_data_yaml = Path(validated["source_data_yaml"])

    if dry_run:
        exp_dir.mkdir(parents=True, exist_ok=True)
        effective_data_yaml, effective_splits = prepare_effective_data_yaml(
            source_data_yaml,
            fallback_dir=exp_dir,
            runtime_data_yaml=runtime_yaml_opt,
            require_all_splits=False,
        )
        validated["data"] = str(effective_data_yaml)
        validated["effective_data_yaml"] = str(effective_data_yaml)
        validated["resolved_splits"] = effective_splits
        atomic_write_json(exp_dir / "train_config.json", validated)
        summary: dict[str, Any] = {
            "status": "dry_run_ok",
            "run_mode": validated["run_mode"],
            "experiment_dir": str(exp_dir),
            "experiment_name": exp_dir.name,
            "source_data_yaml": str(source_data_yaml),
            "effective_data_yaml": str(effective_data_yaml),
            "validation_split_used": "val",
            "test_split_excluded_from_training": True,
            "config": validated,
        }
        atomic_write_json(exp_dir / "training_summary.json", summary)
        if summary_out is not None:
            atomic_write_json(summary_out, summary)
        return summary

    # Guard against silently overwriting or mixing with a prior experiment on new runs
    if not config.resume_from and exp_dir.exists() and any(exp_dir.iterdir()):
        raise FileExistsError(
            f"Experiment output directory already exists and is non-empty: {exp_dir}. "
            "Use a unique --name for a new experiment, or pass --resume-from <path/to/last.pt> "
            "to resume an interrupted run."
        )

    try:
        import torch  # type: ignore[import-not-found]
        import ultralytics  # type: ignore[import-not-found]
        from ultralytics import YOLO  # type: ignore[import-not-found]
    except ImportError as exc:
        raise RuntimeError(
            "Ultralytics and PyTorch are required for training. Install training dependencies on your GPU host "
            "(e.g. `pip install ultralytics`)."
        ) from exc

    requested_gpu = config.device.strip().lower() != "cpu"
    cuda_available = bool(torch.cuda.is_available())
    if requested_gpu and not cuda_available:
        raise RuntimeError(
            f"Requested GPU device={config.device!r}, but CUDA is unavailable. "
            "Refusing to silently fall back to CPU."
        )

    gpu_count = int(torch.cuda.device_count()) if cuda_available else 0
    gpu_model = torch.cuda.get_device_name(0) if cuda_available else None
    gpu_vram_gb = (
        round(torch.cuda.get_device_properties(0).total_memory / (1024 ** 3), 2)
        if cuda_available
        else None
    )
    cuda_version = getattr(getattr(torch, "version", None), "cuda", None)
    cudnn_backend = getattr(getattr(torch, "backends", None), "cudnn", None)
    cudnn_version = cudnn_backend.version() if cudnn_backend is not None and hasattr(cudnn_backend, "version") else None

    fallback_yaml_dir = (
        Path(config.resume_from).expanduser().resolve().parents[1]
        if config.resume_from
        else exp_dir
    )
    effective_data_yaml, effective_splits = prepare_effective_data_yaml(
        source_data_yaml,
        fallback_dir=fallback_yaml_dir,
        runtime_data_yaml=runtime_yaml_opt,
        require_all_splits=True,
    )
    ultralytics_check = verify_ultralytics_dataset(effective_data_yaml, effective_splits)
    validated["data"] = str(effective_data_yaml)
    validated["effective_data_yaml"] = str(effective_data_yaml)
    validated["resolved_splits"] = effective_splits

    resume_info: dict[str, Any] | None = None
    if config.resume_from:
        resume_path = Path(config.resume_from).expanduser().resolve()
        resume_info = inspect_resume_checkpoint(resume_path, torch)
        model = YOLO(str(resume_path))
    else:
        model = YOLO(config.weights)

    backup_manager = CheckpointBackupManager(
        validated,
        backup_dir=backup_dir,
        backup_every=config.backup_every,
    )
    if hasattr(model, "add_callback"):
        model.add_callback("on_train_start", backup_manager.on_train_start)
        model.add_callback("on_model_save", backup_manager.on_model_save)

    start_utc = datetime.now(timezone.utc).isoformat()
    t0 = time.perf_counter()

    if config.resume_from:
        # Ultralytics check_resume restores saved train_args, optimizer, scheduler, and epoch progress
        # while allowing updated data path, device, and workers on a fresh Colab VM.
        results = model.train(
            resume=True,
            data=str(effective_data_yaml),
            device=config.device,
            workers=config.workers,
        )
    else:
        results = model.train(
            data=str(effective_data_yaml),
            epochs=config.epochs,
            imgsz=config.imgsz,
            batch=config.batch,
            device=config.device,
            workers=config.workers,
            project=str(project_dir),
            name=config.name,
            patience=config.patience,
            seed=config.seed,
            exist_ok=False,
        )

    duration_s = round(time.perf_counter() - t0, 2)
    end_utc = datetime.now(timezone.utc).isoformat()

    trainer = getattr(model, "trainer", None)
    resolved_save_dir = (
        getattr(trainer, "save_dir", None)
        or backup_manager.actual_save_dir
        or getattr(results, "save_dir", None)
        or exp_dir
    )
    save_dir = Path(resolved_save_dir).expanduser().resolve()
    save_dir.mkdir(parents=True, exist_ok=True)
    atomic_write_json(save_dir / "train_config.json", validated)

    best_pt = save_dir / "weights" / "best.pt"
    last_pt = save_dir / "weights" / "last.pt"
    args_yaml = save_dir / "args.yaml"
    results_csv = save_dir / "results.csv"
    metrics = dict(getattr(results, "results_dict", {}) or {})
    best_epoch, final_epoch = extract_epoch_stats(save_dir, backup_manager.best_epoch, backup_manager.last_epoch)

    deployed_path: str | None = None
    if config.deploy_to and best_pt.is_file():
        target = Path(config.deploy_to).expanduser().resolve()
        deploy_validated_checkpoint(best_pt, target)
        deployed_path = str(target)

    summary = {
        "status": "completed",
        "run_mode": validated["run_mode"],
        "resumed_from": resume_info,
        "start_time_utc": start_utc,
        "end_time_utc": end_utc,
        "duration_seconds": duration_s,
        "experiment_dir": str(save_dir),
        "experiment_name": save_dir.name,
        "source_data_yaml": str(source_data_yaml),
        "effective_data_yaml": str(effective_data_yaml),
        "ultralytics_dataset_check": ultralytics_check,
        "backup_dir": str(backup_dir) if backup_dir else None,
        "backup_summary": {
            "synced_epochs": backup_manager.synced_epochs,
            "error_count": len(backup_manager.backup_errors),
            "errors": backup_manager.backup_errors,
            "last_state": backup_manager.last_backup_state,
        },
        "validation_split_used": "val",
        "test_split_excluded_from_training": True,
        "best_epoch": best_epoch,
        "final_epoch": final_epoch,
        "target_epochs": (resume_info.get("target_epochs") if resume_info else None) or config.epochs,
        "args_yaml": {"path": str(args_yaml), "exists": args_yaml.is_file()},
        "results_csv": {"path": str(results_csv), "exists": results_csv.is_file()},
        "best_pt": file_digest_info(best_pt),
        "last_pt": file_digest_info(last_pt),
        "deployed_to": deployed_path,
        "class_names": CANONICAL_CLASSES,
        "metrics": {str(k): float(v) if isinstance(v, (int, float)) else v for k, v in metrics.items()},
        "hardware": {
            "platform": platform.platform(),
            "python": platform.python_version(),
            "torch": getattr(torch, "__version__", None),
            "cuda": cuda_version,
            "cudnn": cudnn_version,
            "ultralytics": getattr(ultralytics, "__version__", None),
            "device": config.device,
            "gpu_count": gpu_count,
            "gpu_model": gpu_model,
            "gpu_vram_gb": gpu_vram_gb,
        },
        "config": asdict(config),
    }
    atomic_write_json(save_dir / "training_summary.json", summary)
    if backup_dir is not None:
        try:
            atomic_write_json(backup_dir / "training_summary.json", summary)
        except OSError:
            pass
    if summary_out is not None:
        atomic_write_json(summary_out, summary)
    return summary


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Train VIMAS Fire & Smoke YOLO model.")
    parser.add_argument("--data", required=True, help="Path to prepared data.yaml")
    parser.add_argument("--weights", default=str(REPO_ROOT / "models" / "weights" / "yolo26n.pt"))
    parser.add_argument("--epochs", type=int, default=50)
    parser.add_argument("--imgsz", type=int, default=640)
    parser.add_argument("--batch", type=int, default=16)
    parser.add_argument("--device", default="0")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--project", default=str(REPO_ROOT / "runs" / "fire_smoke"))
    parser.add_argument("--name", default="vimas_fire_smoke")
    parser.add_argument("--patience", type=int, default=15)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument(
        "--resume-from",
        default=None,
        help="Path to interrupted run's weights/last.pt to resume optimizer/scheduler/epoch progress",
    )
    parser.add_argument(
        "--backup-dir",
        default=None,
        help="Optional persistent backup directory (e.g. Google Drive) for atomic periodic checkpoint sync",
    )
    parser.add_argument(
        "--backup-every",
        type=int,
        default=5,
        help="Sync last.pt and logs to --backup-dir every N epochs (best.pt syncs immediately on improvement)",
    )
    parser.add_argument(
        "--summary-out",
        default=None,
        help="Optional JSON output path recording the resolved save_dir and training summary",
    )
    parser.add_argument(
        "--runtime-data-yaml",
        default=None,
        help="Optional explicit output path for generated runtime data.yaml with an absolute dataset root",
    )
    parser.add_argument("--deploy-to", default=None, help="Optional validated deploy path (e.g. models/weights/fire_smoke.pt)")
    parser.add_argument("--allow-cpu-training", action="store_true")
    parser.add_argument("--dry-run", action="store_true", help="Validate config without running training")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    cfg = TrainingConfig(
        data=args.data,
        weights=args.weights,
        epochs=args.epochs,
        imgsz=args.imgsz,
        batch=args.batch,
        device=args.device,
        workers=args.workers,
        project=args.project,
        name=args.name,
        patience=args.patience,
        seed=args.seed,
        deploy_to=args.deploy_to,
        allow_cpu_training=args.allow_cpu_training,
        resume_from=args.resume_from,
        backup_dir=args.backup_dir,
        backup_every=args.backup_every,
        summary_out=args.summary_out,
        runtime_data_yaml=args.runtime_data_yaml,
    )
    summary = run_training(cfg, dry_run=args.dry_run)
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
