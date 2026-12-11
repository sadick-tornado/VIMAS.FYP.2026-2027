"""Automated tests for VIMAS Phase 5B Colab training notebook and train_fire_smoke.py upgrades.

Runs purely with stdlib + PyYAML + pytest (no GPU or OpenCV required) so it can
validate notebook integrity, variable dependencies, safety guards, atomic
checkpoint backup, resume logic, and end-to-end non-GPU notebook cells locally.
"""

from __future__ import annotations

import ast
import builtins
import hashlib
import json
from pathlib import Path
import sys
import types
import zipfile

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
NOTEBOOK_PATH = REPO_ROOT / "notebooks" / "colab_fire_smoke_training.ipynb"
SCRIPTS_AI_DIR = REPO_ROOT / "scripts" / "ai"
if str(SCRIPTS_AI_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_AI_DIR))

import train_fire_smoke  # noqa: E402
import validate_dataset  # noqa: E402

PINNED_SHA256 = "b8b8b76a0605f43782d959c31dbfc692f9a9936a675c9a204f913c75fd1c5fcc"


def _load_notebook() -> dict:
    return json.loads(NOTEBOOK_PATH.read_text(encoding="utf-8"))


def _cell_source(nb: dict, index: int) -> str:
    src = nb["cells"][index]["source"]
    return "".join(src) if isinstance(src, list) else str(src)


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _install_mocked_torch_and_ultralytics(
    monkeypatch,
    *,
    ckpt_store: dict[str, dict] | None = None,
    train_calls: list[dict] | None = None,
):
    """Install fake torch (CUDA) + Ultralytics 8.4.225 (including CWD-sensitive check_det_dataset)."""
    fake_torch = types.ModuleType("torch")
    fake_torch.__version__ = "2.6.0+cu124"
    fake_torch.version = types.SimpleNamespace(cuda="12.4")
    fake_torch.backends = types.SimpleNamespace(cudnn=types.SimpleNamespace(version=lambda: 90100))

    class _FakeProps:
        total_memory = 16 * (1024 ** 3)

    fake_torch.cuda = types.SimpleNamespace(
        is_available=lambda: True,
        device_count=lambda: 1,
        get_device_name=lambda idx: "Tesla T4",
        get_device_properties=lambda idx: _FakeProps(),
        empty_cache=lambda: None,
    )
    store = ckpt_store if ckpt_store is not None else {}
    fake_torch.load = lambda path, **kwargs: store[str(Path(path).resolve())]

    calls = train_calls if train_calls is not None else []

    def _mock_check_det_dataset(dataset, autodownload: bool = True):
        yaml_path = Path(str(dataset))
        raw = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
        base_raw = str(raw.get("path", ""))
        base_candidate = Path(base_raw) if base_raw else yaml_path.parent
        # Reproduce Ultralytics 8.4.225 bug: relative `path` that exists under CWD resolves against CWD!
        if base_candidate.is_absolute():
            root_dir = base_candidate.resolve()
        elif (Path.cwd() / base_candidate).exists():
            root_dir = (Path.cwd() / base_candidate).resolve()
        else:
            root_dir = (yaml_path.parent / base_candidate).resolve()

        out = dict(raw)
        out["path"] = str(root_dir)
        for split in ("train", "val", "test"):
            entry = raw.get(split)
            if entry is None:
                continue
            sp = Path(str(entry))
            resolved = sp.resolve() if sp.is_absolute() else (root_dir / sp).resolve()
            if not resolved.exists():
                raise FileNotFoundError(
                    f"Dataset '{yaml_path}' images not found, missing path '{resolved}'"
                )
            out[split] = str(resolved)
        return out

    class _FakeYOLO:
        def __init__(self, weights_arg: str) -> None:
            self.weights_arg = weights_arg
            self.callbacks: dict[str, list] = {}
            self.trainer = None
            self.task = "detect"
            self.names = {0: "fire", 1: "smoke"}

        def add_callback(self, event: str, fn) -> None:
            self.callbacks.setdefault(event, []).append(fn)

        def train(self, **kwargs):
            calls.append(dict(kwargs))
            _mock_check_det_dataset(kwargs["data"], autodownload=False)
            if kwargs.get("resume"):
                resolved_dir = Path(self.weights_arg).resolve().parents[1]
            else:
                resolved_dir = (Path(kwargs["project"]) / kwargs["name"]).resolve()
            (resolved_dir / "weights").mkdir(parents=True, exist_ok=True)
            trainer = types.SimpleNamespace(
                save_dir=resolved_dir,
                last=resolved_dir / "weights" / "last.pt",
                best=resolved_dir / "weights" / "best.pt",
                csv=resolved_dir / "results.csv",
                epoch=1,
                epochs=5,
                fitness=0.45,
                best_fitness=0.45,
            )
            self.trainer = trainer
            for fn in self.callbacks.get("on_train_start", []):
                fn(trainer)
            trainer.last.write_bytes(b"mock-last-pt")
            trainer.best.write_bytes(b"mock-best-pt")
            trainer.csv.write_text("epoch,metrics/mAP50(B),metrics/mAP50-95(B)\n2,0.5,0.4\n", encoding="utf-8")
            (resolved_dir / "args.yaml").write_text("epochs: 5\nimgsz: 640\n", encoding="utf-8")
            for fn in self.callbacks.get("on_model_save", []):
                fn(trainer)
            return types.SimpleNamespace(save_dir=resolved_dir, results_dict={"metrics/mAP50(B)": 0.5})

    fake_ultra = types.ModuleType("ultralytics")
    fake_ultra.__version__ = "8.4.225"
    fake_ultra.YOLO = _FakeYOLO
    fake_data = types.ModuleType("ultralytics.data")
    fake_utils = types.ModuleType("ultralytics.data.utils")
    fake_utils.check_det_dataset = _mock_check_det_dataset
    fake_data.utils = fake_utils
    fake_ultra.data = fake_data

    monkeypatch.setitem(sys.modules, "torch", fake_torch)
    monkeypatch.setitem(sys.modules, "ultralytics", fake_ultra)
    monkeypatch.setitem(sys.modules, "ultralytics.data", fake_data)
    monkeypatch.setitem(sys.modules, "ultralytics.data.utils", fake_utils)
    return fake_torch, _mock_check_det_dataset


def _create_mini_dataset_zip(
    tmp_path: Path,
    counts: dict[str, int] | None = None,
    *,
    extra_member: tuple[str, bytes] | None = None,
) -> tuple[Path, Path, str, dict[str, int]]:
    """Create a valid portable YOLO dataset zip + .sha256 file using tiny dummy JPEGs."""
    counts = counts or {"train": 2, "val": 2, "test": 1}
    zip_path = tmp_path / "dfire_grouped_colab.zip"
    data_yaml = {
        "path": ".",
        "train": "images/train",
        "val": "images/val",
        "test": "images/test",
        "nc": 2,
        "names": {0: "fire", 1: "smoke"},
    }
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_STORED) as zf:
        zf.writestr("data.yaml", yaml.safe_dump(data_yaml, sort_keys=False))
        idx = 0
        for split, n in counts.items():
            for i in range(n):
                idx += 1
                stem = f"{split}_{i:04d}"
                # Unique bytes per image so duplicate-image SHA-256 check stays at 0
                img_bytes = f"FAKEJPEG-{split}-{i}-{idx}".encode("utf-8")
                zf.writestr(f"images/{split}/{stem}.jpg", img_bytes)
                if i % 2 == 0:
                    zf.writestr(f"labels/{split}/{stem}.txt", "0 0.5 0.5 0.2 0.2\n1 0.3 0.3 0.2 0.2\n")
                else:
                    zf.writestr(f"labels/{split}/{stem}.txt", "")
        if extra_member is not None:
            zf.writestr(extra_member[0], extra_member[1])

    digest = hashlib.sha256(zip_path.read_bytes()).hexdigest()
    sha_path = tmp_path / "dfire_grouped_colab.zip.sha256"
    sha_path.write_text(f"{digest}  {zip_path.name}\n", encoding="utf-8")
    return zip_path, sha_path, digest, counts


def test_notebook_schema_syntax_and_variable_dependencies():
    nb = _load_notebook()
    assert nb["nbformat"] == 4
    assert nb["nbformat_minor"] == 4
    assert nb["metadata"]["accelerator"] == "GPU"
    assert len(nb["cells"]) == 10
    assert nb["cells"][0]["cell_type"] == "markdown"

    # Verify key pinned values are present in notebook
    full_text = "\n".join(_cell_source(nb, i) for i in range(len(nb["cells"])))
    assert PINNED_SHA256 in full_text
    assert "13227" in full_text and "3589" in full_text and "4711" in full_text
    assert "validate_dataset.py" in full_text
    assert "--strict" in full_text
    assert "--dry-run" in full_text
    assert "--resume-from" in full_text
    assert "--backup-dir" in full_text
    assert "models/weights/fire_smoke.pt" in full_text

    # AST syntax + top-level variable dependency verification across Cells 1..9
    defined_globals: set[str] = set(dir(builtins))

    def _collect_top_level_defs(tree: ast.Module) -> set[str]:
        names: set[str] = set()
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                names.add(node.name)
            elif isinstance(node, (ast.Import, ast.ImportFrom)):
                for alias in node.names:
                    names.add(alias.asname or alias.name.split(".")[0])
            else:
                for sub in ast.walk(node):
                    if isinstance(sub, ast.Name) and isinstance(sub.ctx, ast.Store):
                        names.add(sub.id)
                    elif isinstance(sub, ast.ExceptHandler) and sub.name:
                        names.add(sub.name)
                    elif isinstance(sub, (ast.Import, ast.ImportFrom)):
                        for alias in sub.names:
                            names.add(alias.asname or alias.name.split(".")[0])
        return names

    def _collect_top_level_loads_outside_defs(tree: ast.Module) -> set[str]:
        """Collect module-level Name loads (skipping local variables inside functions/comprehensions)."""
        loads: set[str] = set()

        class _ModuleVisitor(ast.NodeVisitor):
            def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
                # Only visit defaults/annotations at module level; function locals are scoped
                for d in node.args.defaults + [x for x in node.args.kw_defaults if x is not None]:
                    self.visit(d)

            def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
                self.visit_FunctionDef(node)  # type: ignore[arg-type]

            def visit_ClassDef(self, node: ast.ClassDef) -> None:
                for b in node.bases:
                    self.visit(b)

            def visit_ListComp(self, node: ast.ListComp) -> None:
                for gen in node.generators:
                    self.visit(gen.iter)

            def visit_SetComp(self, node: ast.SetComp) -> None:
                for gen in node.generators:
                    self.visit(gen.iter)

            def visit_DictComp(self, node: ast.DictComp) -> None:
                for gen in node.generators:
                    self.visit(gen.iter)

            def visit_GeneratorExp(self, node: ast.GeneratorExp) -> None:
                for gen in node.generators:
                    self.visit(gen.iter)

            def visit_Lambda(self, node: ast.Lambda) -> None:
                pass

            def visit_Name(self, node: ast.Name) -> None:
                if isinstance(node.ctx, ast.Load):
                    loads.add(node.id)

        _ModuleVisitor().visit(tree)
        return loads

    for idx in range(1, len(nb["cells"])):
        assert nb["cells"][idx]["cell_type"] == "code"
        src = _cell_source(nb, idx)
        tree = ast.parse(src, filename=f"cell_{idx}")
        cell_defs = _collect_top_level_defs(tree)
        cell_loads = _collect_top_level_loads_outside_defs(tree)
        unresolved = cell_loads - defined_globals - cell_defs
        assert not unresolved, f"Cell {idx} references undefined globals: {sorted(unresolved)}"
        defined_globals |= cell_defs


def test_train_fire_smoke_cli_split_guards_and_no_overwrite(tmp_path: Path):
    parser = train_fire_smoke.build_arg_parser()
    help_text = parser.format_help()
    for flag in (
        "--data",
        "--weights",
        "--epochs",
        "--imgsz",
        "--batch",
        "--device",
        "--workers",
        "--project",
        "--name",
        "--patience",
        "--seed",
        "--resume-from",
        "--backup-dir",
        "--backup-every",
        "--summary-out",
        "--dry-run",
    ):
        assert flag in help_text

    # Reject val pointing to test split
    ds = tmp_path / "ds_leak"
    (ds / "images" / "train").mkdir(parents=True)
    (ds / "images" / "test").mkdir(parents=True)
    bad_yaml = ds / "data.yaml"
    bad_yaml.write_text(
        yaml.safe_dump(
            {
                "path": ".",
                "train": "images/train",
                "val": "images/test",
                "test": "images/test",
                "nc": 2,
                "names": {0: "fire", 1: "smoke"},
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="held-out test split"):
        train_fire_smoke.validate_training_config(train_fire_smoke.TrainingConfig(data=str(bad_yaml)))

    # Reject overwriting an existing non-empty run directory on a fresh run
    (ds / "images" / "val").mkdir(parents=True)
    good_yaml = ds / "good_data.yaml"
    good_yaml.write_text(
        yaml.safe_dump(
            {
                "path": ".",
                "train": "images/train",
                "val": "images/val",
                "test": "images/test",
                "nc": 2,
                "names": {0: "fire", 1: "smoke"},
            }
        ),
        encoding="utf-8",
    )
    proj = tmp_path / "runs"
    existing_exp = proj / "prior_run"
    existing_exp.mkdir(parents=True)
    (existing_exp / "results.csv").write_text("epoch\n1\n", encoding="utf-8")

    with pytest.raises(FileExistsError, match="already exists"):
        train_fire_smoke.run_training(
            train_fire_smoke.TrainingConfig(
                data=str(good_yaml),
                project=str(proj),
                name="prior_run",
                device="0",
            ),
            dry_run=False,
        )

    # Reject resuming from yolo26n.pt
    fake_protected = tmp_path / "yolo26n.pt"
    fake_protected.write_bytes(b"weights")
    with pytest.raises(ValueError, match="yolo26n.pt"):
        train_fire_smoke.validate_training_config(
            train_fire_smoke.TrainingConfig(data=str(good_yaml), resume_from=str(fake_protected))
        )


def test_atomic_backup_callback_and_epoch_stats(tmp_path: Path):
    save_dir = tmp_path / "local_run"
    (save_dir / "weights").mkdir(parents=True)
    backup_dir = tmp_path / "drive_backup"

    cfg = {"name": "exp_test", "epochs": 10}
    mgr = train_fire_smoke.CheckpointBackupManager(cfg, backup_dir=backup_dir, backup_every=3)

    class _FakeTrainer:
        def __init__(self) -> None:
            self.save_dir = save_dir
            self.last = save_dir / "weights" / "last.pt"
            self.best = save_dir / "weights" / "best.pt"
            self.csv = save_dir / "results.csv"
            self.epoch = 0
            self.epochs = 10
            self.fitness = 0.1
            self.best_fitness = 0.1

    trainer = _FakeTrainer()
    mgr.on_train_start(trainer)
    assert (save_dir / "train_config.json").is_file()
    assert (backup_dir / "train_config.json").is_file()

    # Epoch 1 (index 0): initial save + best -> must sync
    trainer.last.write_bytes(b"last-ep1")
    trainer.best.write_bytes(b"best-ep1")
    trainer.csv.write_text(
        "                  epoch,   metrics/mAP50(B), metrics/mAP50-95(B)\n"
        "                      1,              0.20,               0.10\n",
        encoding="utf-8",
    )
    (save_dir / "args.yaml").write_text("epochs: 10\nimgsz: 640\n", encoding="utf-8")
    mgr.on_model_save(trainer)
    assert mgr.synced_epochs == [1]
    assert mgr.best_epoch == 1
    assert (backup_dir / "weights" / "last.pt").read_bytes() == b"last-ep1"
    assert (backup_dir / "weights" / "best.pt").read_bytes() == b"best-ep1"

    # Epoch 2 (index 1): no best improvement, not multiple of 3 -> skipped
    trainer.epoch = 1
    trainer.fitness = 0.05
    trainer.last.write_bytes(b"last-ep2")
    mgr.on_model_save(trainer)
    assert mgr.synced_epochs == [1]
    assert (backup_dir / "weights" / "last.pt").read_bytes() == b"last-ep1"

    # Epoch 3 (index 2): periodic sync (3 % 3 == 0) + new best!
    trainer.epoch = 2
    trainer.fitness = 0.5
    trainer.best_fitness = 0.5
    trainer.last.write_bytes(b"last-ep3")
    trainer.best.write_bytes(b"best-ep3-longer")
    trainer.csv.write_text(
        "                  epoch,   metrics/mAP50(B), metrics/mAP50-95(B)\n"
        "                      1,              0.20,               0.10\n"
        "                      2,              0.15,               0.05\n"
        "                      3,              0.60,               0.49\n",
        encoding="utf-8",
    )
    mgr.on_model_save(trainer)
    assert mgr.synced_epochs == [1, 3]
    assert mgr.best_epoch == 3
    assert (backup_dir / "weights" / "last.pt").read_bytes() == b"last-ep3"
    assert (backup_dir / "weights" / "best.pt").read_bytes() == b"best-ep3-longer"
    state = json.loads((backup_dir / "checkpoint_backup_state.json").read_text(encoding="utf-8"))
    assert state["last_backed_up_epoch"] == 3
    assert state["best_epoch"] == 3
    assert state["best_pt"]["sha256"] == _sha256_bytes(b"best-ep3-longer")
    assert state["last_pt"]["sha256"] == _sha256_bytes(b"last-ep3")

    # Verify results.csv fallback recovers best_epoch=3 and final_epoch=3 even if tracked values are None
    best_ep, final_ep = train_fire_smoke.extract_epoch_stats(save_dir, None, None)
    assert best_ep == 3
    assert final_ep == 3


def test_run_training_new_and_resume_with_mocked_cuda_ultralytics(monkeypatch, tmp_path: Path):
    ds = tmp_path / "ds"
    for sp in ("train", "val", "test"):
        (ds / "images" / sp).mkdir(parents=True)
    data_yaml = ds / "data.yaml"
    original_portable_text = yaml.safe_dump(
        {
            "path": ".",
            "train": "images/train",
            "val": "images/val",
            "test": "images/test",
            "nc": 2,
            "names": {0: "fire", 1: "smoke"},
        },
        sort_keys=False,
    )
    data_yaml.write_text(original_portable_text, encoding="utf-8")

    # Simulate Colab CWD=/content while dataset sits in a subdirectory
    monkeypatch.chdir(tmp_path)

    ckpt_store: dict[str, dict] = {}
    train_calls: list[dict] = []
    fake_torch, _ = _install_mocked_torch_and_ultralytics(
        monkeypatch,
        ckpt_store=ckpt_store,
        train_calls=train_calls,
    )

    # 1. Fresh run
    proj = tmp_path / "runs"
    backup_dir = tmp_path / "drive_runs" / "exp_unique_001"
    summary_ptr = tmp_path / "summary_ptr.json"
    summary = train_fire_smoke.run_training(
        train_fire_smoke.TrainingConfig(
            data=str(data_yaml),
            weights="yolo26n.pt",
            epochs=5,
            batch=-1,
            device="0",
            workers=2,
            project=str(proj),
            name="exp_unique_001",
            backup_dir=str(backup_dir),
            backup_every=1,
            summary_out=str(summary_ptr),
        ),
        dry_run=False,
    )
    assert train_calls[-1]["exist_ok"] is False
    assert Path(train_calls[-1]["data"]) != data_yaml.resolve()
    assert summary["status"] == "completed"
    assert summary["run_mode"] == "new"
    assert summary["best_epoch"] == 2
    assert summary["final_epoch"] == 2
    assert summary["hardware"]["cuda"] == "12.4"
    assert summary["hardware"]["gpu_model"] == "Tesla T4"
    assert summary["ultralytics_dataset_check"]["val"] == str((ds / "images" / "val").resolve())
    assert data_yaml.read_text(encoding="utf-8") == original_portable_text
    assert summary_ptr.is_file()
    assert (backup_dir / "weights" / "best.pt").is_file()
    assert (backup_dir / "training_summary.json").is_file()

    # 2. Resume run — reject finished checkpoint (epoch=-1), accept resumable checkpoint
    last_pt = (proj / "exp_unique_001" / "weights" / "last.pt").resolve()
    ckpt_store[str(last_pt)] = {"epoch": -1, "optimizer": {"state": {}}, "train_args": {"epochs": 5}}
    with pytest.raises(RuntimeError, match="already completed"):
        train_fire_smoke.inspect_resume_checkpoint(last_pt, fake_torch)

    ckpt_store[str(last_pt)] = {
        "epoch": 1,
        "optimizer": {"state": {}},
        "train_args": {"epochs": 5, "save_dir": str(proj / "exp_unique_001")},
    }
    resumed = train_fire_smoke.run_training(
        train_fire_smoke.TrainingConfig(
            data=str(data_yaml),
            device="0",
            workers=2,
            project=str(proj),
            name="exp_unique_001",
            resume_from=str(last_pt),
            backup_dir=str(backup_dir),
            backup_every=1,
            summary_out=str(summary_ptr),
        ),
        dry_run=False,
    )
    assert train_calls[-1]["resume"] is True
    assert Path(train_calls[-1]["data"]) != data_yaml.resolve()
    assert resumed["run_mode"] == "resume"
    assert resumed["resumed_from"]["last_completed_epoch"] == 2
    assert data_yaml.read_text(encoding="utf-8") == original_portable_text

    # 3. Refuse silent CPU fallback when CUDA is unavailable
    fake_torch.cuda.is_available = lambda: False
    with pytest.raises(RuntimeError, match="CUDA is unavailable"):
        train_fire_smoke.run_training(
            train_fire_smoke.TrainingConfig(
                data=str(data_yaml),
                project=str(proj),
                name="exp_no_cuda",
                device="0",
            ),
            dry_run=False,
        )


def test_portable_dot_yaml_from_parent_cwd_and_runtime_yaml_workflow(monkeypatch, tmp_path: Path):
    """Simulate CWD=/content with portable /content/dfire_grouped/data.yaml (path: .)."""
    content_dir = tmp_path / "content"
    dataset_dir = content_dir / "dfire_grouped"
    for sp in ("train", "val", "test"):
        (dataset_dir / "images" / sp).mkdir(parents=True)
        (dataset_dir / "labels" / sp).mkdir(parents=True)

    portable_yaml = dataset_dir / "data.yaml"
    portable_text = yaml.safe_dump(
        {
            "path": ".",
            "train": "images/train",
            "val": "images/val",
            "test": "images/test",
            "nc": 2,
            "names": {0: "fire", 1: "smoke"},
        },
        sort_keys=False,
    )
    portable_yaml.write_text(portable_text, encoding="utf-8")

    # CWD is parent directory (/content) where /content/images does NOT exist
    monkeypatch.chdir(content_dir)

    ckpt_store: dict[str, dict] = {}
    train_calls: list[dict] = []
    _, mock_check_det = _install_mocked_torch_and_ultralytics(
        monkeypatch,
        ckpt_store=ckpt_store,
        train_calls=train_calls,
    )

    # 1. Confirm resolve_data_yaml_splits resolves relative to portable_yaml.parent, never CWD
    resolved = train_fire_smoke.resolve_data_yaml_splits(portable_yaml)
    assert resolved["path"] == str(dataset_dir.resolve())
    assert resolved["train"] == str((dataset_dir / "images" / "train").resolve())
    assert resolved["val"] == str((dataset_dir / "images" / "val").resolve())
    assert resolved["test"] == str((dataset_dir / "images" / "test").resolve())

    # 2. Confirm raw portable YAML triggers the exact Ultralytics 8.4.225 bug under CWD=/content
    with pytest.raises(FileNotFoundError, match=r"images[/\\](train|val|test)"):
        mock_check_det(str(portable_yaml), autodownload=False)

    # 3. Generate runtime YAML outside dataset directory with absolute root
    runtime_yaml = content_dir / "vimas_fire_smoke_runtime.yaml"
    written_path, written_splits = train_fire_smoke.write_runtime_data_yaml(
        portable_yaml,
        runtime_yaml,
        dataset_root=dataset_dir,
        require_all_splits=True,
    )
    assert written_path == runtime_yaml.resolve()
    rt_parsed = yaml.safe_load(runtime_yaml.read_text(encoding="utf-8"))
    assert rt_parsed["path"] == str(dataset_dir.resolve())
    assert rt_parsed["train"] == "images/train"
    assert rt_parsed["val"] == "images/val"
    assert rt_parsed["test"] == "images/test"
    assert rt_parsed["names"] == {0: "fire", 1: "smoke"}
    assert portable_yaml.read_text(encoding="utf-8") == portable_text

    # 4. Ultralytics check_det_dataset accepts generated runtime YAML under CWD=/content
    ultra_info = train_fire_smoke.verify_ultralytics_dataset(runtime_yaml, written_splits)
    assert ultra_info["train"] == str((dataset_dir / "images" / "train").resolve())
    assert ultra_info["val"] == str((dataset_dir / "images" / "val").resolve())
    assert ultra_info["test"] == str((dataset_dir / "images" / "test").resolve())

    # 5. Dry-run, fresh training, and resume training all consume runtime YAML cleanly
    proj = content_dir / "runs" / "fire_smoke"
    dry = train_fire_smoke.run_training(
        train_fire_smoke.TrainingConfig(
            data=str(runtime_yaml),
            epochs=10,
            batch=-1,
            device="0",
            project=str(content_dir / "preflight"),
            name="pre_1",
        ),
        dry_run=True,
    )
    assert dry["effective_data_yaml"] == str(runtime_yaml.resolve())

    fresh = train_fire_smoke.run_training(
        train_fire_smoke.TrainingConfig(
            data=str(runtime_yaml),
            weights="yolo26n.pt",
            epochs=5,
            batch=-1,
            device="0",
            project=str(proj),
            name="exp_runtime",
        ),
        dry_run=False,
    )
    assert Path(train_calls[-1]["data"]).resolve() == runtime_yaml.resolve()
    assert fresh["effective_data_yaml"] == str(runtime_yaml.resolve())
    assert fresh["ultralytics_dataset_check"]["val"] == str((dataset_dir / "images" / "val").resolve())

    last_pt = (proj / "exp_runtime" / "weights" / "last.pt").resolve()
    ckpt_store[str(last_pt)] = {
        "epoch": 1,
        "optimizer": {"state": {}},
        "train_args": {"epochs": 5, "save_dir": str(proj / "exp_runtime")},
    }
    resumed = train_fire_smoke.run_training(
        train_fire_smoke.TrainingConfig(
            data=str(runtime_yaml),
            device="0",
            project=str(proj),
            name="exp_runtime",
            resume_from=str(last_pt),
        ),
        dry_run=False,
    )
    assert train_calls[-1]["resume"] is True
    assert Path(train_calls[-1]["data"]).resolve() == runtime_yaml.resolve()
    assert resumed["effective_data_yaml"] == str(runtime_yaml.resolve())
    assert portable_yaml.read_text(encoding="utf-8") == portable_text

    # 6. Missing declared split fails before training
    import shutil
    shutil.rmtree(dataset_dir / "images" / "test")
    with pytest.raises(FileNotFoundError, match="test"):
        train_fire_smoke.validate_training_config(train_fire_smoke.TrainingConfig(data=str(runtime_yaml)))


def test_notebook_non_gpu_cells_end_to_end_and_failure_guards(monkeypatch, tmp_path: Path):
    """Execute actual notebook Cell 4 (Phase B), Cell 5 (Phase C), Cell 6 (Phase D), and Cell 9 (Phase H) locally."""
    import shutil

    nb = _load_notebook()
    cell4_code = _cell_source(nb, 4)
    cell5_code = _cell_source(nb, 5)
    cell6_code = _cell_source(nb, 6)
    cell9_code = _cell_source(nb, 9)

    drive_dir = tmp_path / "drive"
    local_dir = tmp_path / "local"
    drive_dir.mkdir()
    local_dir.mkdir()

    zip_path, sha_path, digest, counts = _create_mini_dataset_zip(drive_dir)
    runtime_yaml_path = local_dir / "vimas_fire_smoke_runtime.yaml"

    base_ns = {
        "BUNDLE_ZIP": zip_path,
        "BUNDLE_SHA256_FILE": sha_path,
        "EXPECTED_BUNDLE_SHA256": digest,
        "EXPECTED_CLASSES": {0: "fire", 1: "smoke"},
        "EXPECTED_SPLIT_COUNTS": counts,
        "EXPECTED_TOTAL_IMAGES": sum(counts.values()),
        "LOCAL_DATASET_DIR": local_dir / "dfire_grouped",
        "EXTRACTION_MARKER_PATH": local_dir / "dfire_grouped.extraction_complete.json",
        "RUNTIME_DATA_YAML_PATH": runtime_yaml_path,
        "LOCAL_BUNDLE_COPY_DIR": local_dir / "tmp_bundle",
        "CLEANUP_LOCAL_ZIP_AFTER_EXTRACT": True,
        "LOCAL_SCRIPTS_DIR": SCRIPTS_AI_DIR,
    }

    # --- Failure guard 0: insufficient disk space fails loudly ---
    monkeypatch.setattr(
        shutil,
        "disk_usage",
        lambda _p: shutil._ntuple_diskusage(10 * 1024**3, 9 * 1024**3, 512 * 1024**2),
    )
    with pytest.raises(RuntimeError, match="Insufficient local disk space"):
        exec(compile(cell4_code, "cell_4_low_disk", "exec"), dict(base_ns))

    # Provide simulated Colab SSD headroom (50 GiB free) for remaining extraction checks
    monkeypatch.setattr(
        shutil,
        "disk_usage",
        lambda _p: shutil._ntuple_diskusage(100 * 1024**3, 50 * 1024**3, 50 * 1024**3),
    )

    # --- Failure guard 1: missing .sha256 file must fail (never skip) ---
    sha_backup = sha_path.read_text(encoding="utf-8")
    sha_path.unlink()
    with pytest.raises(FileNotFoundError, match="Mandatory SHA-256 file"):
        exec(compile(cell4_code, "cell_4_missing_sha", "exec"), dict(base_ns))

    # --- Failure guard 2: mismatched .sha256 vs pinned digest must fail ---
    sha_path.write_text("0" * 64 + "  dfire_grouped_colab.zip\n", encoding="utf-8")
    with pytest.raises(ValueError, match="pinned SHA-256"):
        exec(compile(cell4_code, "cell_4_wrong_sha_file", "exec"), dict(base_ns))
    sha_path.write_text(sha_backup, encoding="utf-8")

    # --- Failure guard 3: Zip Slip member rejected before extraction ---
    bad_dir = tmp_path / "bad_zip"
    bad_dir.mkdir()
    bad_zip, bad_sha, bad_digest, bad_counts = _create_mini_dataset_zip(
        bad_dir, extra_member=("../escape.txt", b"evil")
    )
    bad_ns = dict(base_ns)
    bad_ns.update(
        {
            "BUNDLE_ZIP": bad_zip,
            "BUNDLE_SHA256_FILE": bad_sha,
            "EXPECTED_BUNDLE_SHA256": bad_digest,
            "EXPECTED_SPLIT_COUNTS": bad_counts,
            "LOCAL_DATASET_DIR": local_dir / "bad_extract",
            "EXTRACTION_MARKER_PATH": local_dir / "bad_extract.marker.json",
        }
    )
    with pytest.raises(ValueError, match="Path traversal"):
        exec(compile(cell4_code, "cell_4_zipslip", "exec"), bad_ns)
    assert not (local_dir / "bad_extract").exists()

    # --- Recovery guard 4: partial directory with only data.yaml is NOT trusted & gets replaced ---
    partial_dir = base_ns["LOCAL_DATASET_DIR"]
    partial_dir.mkdir(parents=True)
    (partial_dir / "data.yaml").write_text("names:\n  0: fire\n  1: smoke\n", encoding="utf-8")

    # Execute Cell 4 -> cleans partial dir, verifies SHA-256, extracts atomically, writes marker
    ns = dict(base_ns)
    exec(compile(cell4_code, "cell_4_ok", "exec"), ns)
    assert ns["EXTRACTION_MARKER_PATH"].is_file()
    marker = json.loads(ns["EXTRACTION_MARKER_PATH"].read_text(encoding="utf-8"))
    assert marker["archive_sha256"] == digest

    # Re-running Cell 4 reuses verified extraction without error
    exec(compile(cell4_code, "cell_4_rerun", "exec"), ns)

    # Execute Cell 5 from CWD=local_dir (simulating /content) with stale runtime YAML pre-existing
    monkeypatch.chdir(local_dir)
    runtime_yaml_path.write_text("path: /stale/wrong/path\n", encoding="utf-8")
    exec(compile(cell5_code, "cell_5_ok", "exec"), ns)
    assert ns["DATASET_VALIDATION_REPORT"]["has_errors"] is False
    assert ns["DATASET_VALIDATION_REPORT"]["total_images"] == sum(counts.values())
    assert set(ns["RESOLVED_SPLITS"].keys()) == {"train", "val", "test"}

    # Verify runtime YAML generated outside dataset dir with absolute root & original portable YAML untouched
    assert runtime_yaml_path.is_file()
    rt_parsed = yaml.safe_load(runtime_yaml_path.read_text(encoding="utf-8"))
    assert rt_parsed["path"] == str((local_dir / "dfire_grouped").resolve())
    assert rt_parsed["train"] == "images/train"
    assert rt_parsed["val"] == "images/val"
    assert rt_parsed["test"] == "images/test"
    orig_parsed = yaml.safe_load((local_dir / "dfire_grouped" / "data.yaml").read_text(encoding="utf-8"))
    assert orig_parsed["path"] == "."

    # Execute Cell 6 (Phase D preflight) under mocked CUDA/Ultralytics for new & resume runs
    ckpt_store: dict[str, dict] = {}
    _install_mocked_torch_and_ultralytics(monkeypatch, ckpt_store=ckpt_store)
    ns.update(
        {
            "RUN_MODE": "new",
            "EXPERIMENT_NAME": "vimas_fire_smoke_yolo26n_grouped_20261203_000001",
            "PRETRAINED_WEIGHTS": "yolo26n.pt",
            "EPOCHS": 100,
            "IMGSZ": 640,
            "BATCH": -1,
            "DEVICE": "0",
            "WORKERS": 2,
            "LOCAL_RUNS_DIR": local_dir / "runs" / "fire_smoke",
            "ACTIVE_DRIVE_EXP_DIR": drive_dir / "runs" / "fire_smoke" / "vimas_fire_smoke_yolo26n_grouped_20261203_000001",
            "PREFLIGHT_DIR": local_dir / "tmp_preflight",
            "PATIENCE": 25,
            "SEED": 42,
            "BACKUP_EVERY_EPOCHS": 5,
            "SUMMARY_POINTER_PATH": local_dir / "last_training_summary.json",
        }
    )
    exec(compile(cell6_code, "cell_6_new", "exec"), ns)
    assert ns["TRAIN_CMD"][ns["TRAIN_CMD"].index("--data") + 1] == str(runtime_yaml_path)
    assert "--resume-from" not in ns["TRAIN_CMD"]

    # Resume mode in Cell 6 also uses RUNTIME_DATA_YAML_PATH
    resume_exp_name = "vimas_fire_smoke_yolo26n_grouped_20261203_000002"
    drive_resume_dir = drive_dir / "runs" / "fire_smoke" / resume_exp_name
    (drive_resume_dir / "weights").mkdir(parents=True)
    drive_last = drive_resume_dir / "weights" / "last.pt"
    drive_last.write_bytes(b"resume-last-pt")
    local_resume_last = (local_dir / "runs" / "fire_smoke" / resume_exp_name / "weights" / "last.pt").resolve()
    ckpt_store[str(drive_last.resolve())] = {
        "epoch": 9,
        "optimizer": {"state": {}},
        "train_args": {"epochs": 100, "save_dir": str(local_dir / "runs" / "fire_smoke" / resume_exp_name)},
    }
    ns_resume = dict(ns)
    ns_resume.update(
        {
            "RUN_MODE": "resume",
            "EXPERIMENT_NAME": resume_exp_name,
            "ACTIVE_DRIVE_EXP_DIR": drive_resume_dir,
        }
    )
    exec(compile(cell6_code, "cell_6_resume", "exec"), ns_resume)
    assert ns_resume["TRAIN_CMD"][ns_resume["TRAIN_CMD"].index("--data") + 1] == str(runtime_yaml_path)
    assert ns_resume["TRAIN_CMD"][ns_resume["TRAIN_CMD"].index("--resume-from") + 1] == str(local_resume_last)

    # Rerunning Cell 6 on a missing runtime YAML resets stale TRAIN_CMD to None before failing
    runtime_yaml_path.unlink()
    with pytest.raises(FileNotFoundError, match="runtime dataset YAML"):
        exec(compile(cell6_code, "cell_6_missing_rt", "exec"), ns_resume)
    assert ns_resume["TRAIN_CMD"] is None

    # Execute Cell 9 (Phase H verified atomic artifact export to Google Drive)
    fake_exp_dir = local_dir / "runs" / "fire_smoke" / "vimas_fire_smoke_yolo26n_grouped_20261202_210000"
    (fake_exp_dir / "weights").mkdir(parents=True)
    (fake_exp_dir / "val_sample_previews").mkdir(parents=True)
    (fake_exp_dir / "weights" / "best.pt").write_bytes(b"trained-best-weights-bytes")
    (fake_exp_dir / "weights" / "last.pt").write_bytes(b"trained-last-weights-bytes")
    (fake_exp_dir / "results.csv").write_text("epoch,metrics/mAP50(B)\n1,0.75\n", encoding="utf-8")
    (fake_exp_dir / "args.yaml").write_text("epochs: 100\nimgsz: 640\n", encoding="utf-8")
    (fake_exp_dir / "val_sample_previews" / "both__sample.jpg").write_bytes(b"preview-jpg")
    summary_payload = {
        "status": "completed",
        "experiment_dir": str(fake_exp_dir),
        "class_names": {0: "fire", 1: "smoke"},
    }
    (fake_exp_dir / "training_summary.json").write_text(json.dumps(summary_payload), encoding="utf-8")
    summary_ptr = local_dir / "last_training_summary.json"
    summary_ptr.write_text(json.dumps(summary_payload), encoding="utf-8")

    ns9 = {
        "SUMMARY_POINTER_PATH": summary_ptr,
        "OUTPUT_DRIVE_DIR": drive_dir / "runs" / "fire_smoke",
        "RUN_MODE": "new",
        "EXPECTED_CLASSES": {0: "fire", 1: "smoke"},
    }
    exec(compile(cell9_code, "cell_9_ok", "exec"), ns9)
    drive_exp = drive_dir / "runs" / "fire_smoke" / fake_exp_dir.name
    assert (drive_exp / "backup_verification.json").is_file()
    receipt = json.loads((drive_exp / "backup_verification.json").read_text(encoding="utf-8"))
    assert receipt["weights"]["weights/best.pt"]["sha256"] == _sha256_bytes(b"trained-best-weights-bytes")
    assert receipt["weights"]["weights/last.pt"]["sha256"] == _sha256_bytes(b"trained-last-weights-bytes")
    assert receipt["results_csv"]["epoch_rows"] == 1
