"""Automated tests for VIMAS Phase 5C held-out test evaluation & Colab notebook.

Validates:
- Evaluation notebook JSON schema, pinned artifacts, and cross-cell AST variables
- Held-out split isolation, checksum verification, and small fire-only limitation alerts
- End-to-end mocked CUDA/Ultralytics evaluation, plots, previews, SHA256SUMS, and atomic export
- Local non-GPU execution of notebook Cells 4, 5, and 6 under simulated /content CWD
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

import cv2
import numpy as np
import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
EVAL_NOTEBOOK_PATH = REPO_ROOT / "notebooks" / "colab_fire_smoke_evaluation.ipynb"
SCRIPTS_AI_DIR = REPO_ROOT / "scripts" / "ai"
if str(SCRIPTS_AI_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_AI_DIR))

import evaluate_fire_smoke  # noqa: E402

EXPECTED_MODEL_SHA256 = "945fe8e652056d092746557827eb97f12abde45dc38465bc075d996c00556e06"
EXPECTED_BUNDLE_SHA256 = "b8b8b76a0605f43782d959c31dbfc692f9a9936a675c9a204f913c75fd1c5fcc"
EXPERIMENT_NAME = "vimas_fire_smoke_yolo26n_grouped_20261203_030150"


def _load_eval_notebook() -> dict:
    return json.loads(EVAL_NOTEBOOK_PATH.read_text(encoding="utf-8"))


def _cell_source(nb: dict, index: int) -> str:
    src = nb["cells"][index]["source"]
    return "".join(src) if isinstance(src, list) else str(src)


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _create_mini_eval_dataset(
    base_dir: Path,
    *,
    fire_only: int = 1,
    smoke_only: int = 2,
    both: int = 2,
    negative: int = 2,
) -> tuple[Path, dict[str, int]]:
    """Create a grouped YOLO dataset on disk with portable path: . and real JPEG images."""
    for sp in ("train", "val", "test"):
        (base_dir / "images" / sp).mkdir(parents=True, exist_ok=True)
        (base_dir / "labels" / sp).mkdir(parents=True, exist_ok=True)

    # Tiny train/val placeholders
    for sp, idx in (("train", 1), ("val", 2)):
        img = np.full((32, 32, 3), idx * 40, dtype=np.uint8)
        cv2.imwrite(str(base_dir / "images" / sp / f"{sp}_0001.jpg"), img)
        (base_dir / "labels" / sp / f"{sp}_0001.txt").write_text("0 0.5 0.5 0.2 0.2\n", encoding="utf-8")

    # Test split with controlled category breakdown (distinct pixels so SHA-256 duplicate check = 0)
    counter = 0
    categories = [
        ("fire_only", fire_only, "0 0.5 0.5 0.2 0.2\n"),
        ("smoke_only", smoke_only, "1 0.4 0.4 0.3 0.3\n"),
        ("both", both, "0 0.3 0.3 0.2 0.2\n1 0.7 0.7 0.2 0.2\n"),
        ("negative", negative, ""),
    ]
    for cat, count, lbl_content in categories:
        for i in range(count):
            counter += 1
            stem = f"test_{cat}_{i:03d}"
            img = np.full((32, 32, 3), (counter * 17 % 255, counter * 53 % 255, counter * 97 % 255), dtype=np.uint8)
            cv2.imwrite(str(base_dir / "images" / "test" / f"{stem}.jpg"), img)
            (base_dir / "labels" / "test" / f"{stem}.txt").write_text(lbl_content, encoding="utf-8")

    portable_yaml = base_dir / "data.yaml"
    portable_yaml.write_text(
        yaml.safe_dump(
            {
                "path": ".",
                "train": "images/train",
                "val": "images/val",
                "test": "images/test",
                "nc": 2,
                "names": {0: "fire", 1: "smoke"},
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    split_counts = {"train": 1, "val": 1, "test": fire_only + smoke_only + both + negative}
    return portable_yaml, split_counts


def _install_mocked_eval_ultralytics(monkeypatch, *, val_calls: list[dict] | None = None):
    fake_torch = types.ModuleType("torch")
    fake_torch.__version__ = "2.6.0+cu124"
    fake_torch.version = types.SimpleNamespace(cuda="12.4")

    class _FakeProps:
        total_memory = 16 * (1024 ** 3)

    fake_torch.cuda = types.SimpleNamespace(
        is_available=lambda: True,
        device_count=lambda: 1,
        get_device_name=lambda idx: "Tesla T4",
        get_device_properties=lambda idx: _FakeProps(),
        empty_cache=lambda: None,
    )

    calls = val_calls if val_calls is not None else []

    def _mock_check_det_dataset(dataset, autodownload: bool = True):
        yaml_path = Path(str(dataset))
        raw = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
        base_raw = str(raw.get("path", ""))
        base_candidate = Path(base_raw) if base_raw else yaml_path.parent
        if base_candidate.is_absolute():
            root_dir = base_candidate.resolve()
        elif (Path.cwd() / base_candidate).exists():
            root_dir = (Path.cwd() / base_candidate).resolve()
        else:
            root_dir = (yaml_path.parent / base_candidate).resolve()

        out = dict(raw)
        out["path"] = str(root_dir)
        for sp in ("train", "val", "test"):
            entry = raw.get(sp)
            if entry is None:
                continue
            sp_path = Path(str(entry))
            resolved = sp_path.resolve() if sp_path.is_absolute() else (root_dir / sp_path).resolve()
            if not resolved.exists():
                raise FileNotFoundError(f"Dataset '{yaml_path}' images not found, missing path '{resolved}'")
            out[sp] = str(resolved)
        return out

    class _FakePredResult:
        def __init__(self, img_path: str) -> None:
            self.path = img_path
            self.boxes = [
                types.SimpleNamespace(cls=np.array([0]), conf=np.array([0.88])),
            ]

        def plot(self) -> np.ndarray:
            return np.full((32, 32, 3), 128, dtype=np.uint8)

    class _FakeYOLO:
        def __init__(self, weights_path: str) -> None:
            self.weights_path = weights_path
            self.task = "detect"
            self.names = {0: "fire", 1: "smoke"}

        def train(self, **kwargs):
            raise AssertionError("YOLO.train() must NEVER be called during Phase 5C evaluation!")

        def tune(self, **kwargs):
            raise AssertionError("YOLO.tune() must NEVER be called during Phase 5C evaluation!")

        def export(self, **kwargs):
            raise AssertionError("YOLO.export() must NEVER be called during Phase 5C evaluation!")

        def val(self, **kwargs):
            calls.append(dict(kwargs))
            _mock_check_det_dataset(kwargs["data"], autodownload=False)
            save_dir = (Path(kwargs["project"]) / kwargs["name"]).resolve()
            save_dir.mkdir(parents=True, exist_ok=True)
            for fname in ("confusion_matrix.png", "BoxPR_curve.png", "BoxF1_curve.png"):
                cv2.imwrite(str(save_dir / fname), np.full((16, 16, 3), 200, dtype=np.uint8))

            box = types.SimpleNamespace(
                mp=0.8123,
                mr=0.7654,
                map50=0.8345,
                map=0.5678,
                ap_class_index=np.array([0, 1]),
                p=np.array([0.84, 0.7846]),
                r=np.array([0.79, 0.7408]),
                f1=np.array([0.8142, 0.7621]),
                ap50=np.array([0.86, 0.809]),
                ap=np.array([0.59, 0.5456]),
            )
            cm = types.SimpleNamespace(
                matrix=np.array(
                    [
                        [120.0, 2.0, 15.0],
                        [3.0, 400.0, 45.0],
                        [10.0, 22.0, 0.0],
                    ]
                )
            )
            x_axis = np.linspace(0.0, 1.0, 10)
            pr_y = np.vstack([np.linspace(1.0, 0.7, 10), np.linspace(1.0, 0.6, 10)])
            f1_y = np.vstack([np.linspace(0.5, 0.8, 10), np.linspace(0.4, 0.75, 10)])
            return types.SimpleNamespace(
                save_dir=save_dir,
                box=box,
                confusion_matrix=cm,
                curves_results=[
                    (x_axis, pr_y, "Recall", "Precision"),
                    (x_axis, f1_y, "Confidence", "F1"),
                ],
                speed={"preprocess": 0.4, "inference": 2.1, "postprocess": 0.9},
                results_dict={
                    "metrics/precision(B)": 0.8123,
                    "metrics/recall(B)": 0.7654,
                    "metrics/mAP50(B)": 0.8345,
                    "metrics/mAP50-95(B)": 0.5678,
                },
            )

        def predict(self, source, **kwargs):
            return [_FakePredResult(p) for p in source]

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


def test_eval_notebook_schema_syntax_and_variable_dependencies():
    nb = _load_eval_notebook()
    assert nb["nbformat"] == 4
    assert nb["nbformat_minor"] == 4
    assert nb["metadata"]["accelerator"] == "GPU"
    assert len(nb["cells"]) == 9
    assert nb["cells"][0]["cell_type"] == "markdown"

    full_text = "\n".join(_cell_source(nb, i) for i in range(len(nb["cells"])))
    assert EXPECTED_MODEL_SHA256 in full_text
    assert EXPECTED_BUNDLE_SHA256 in full_text
    assert EXPERIMENT_NAME in full_text
    for num_str in ("6", "1287", "685", "2733", "4711"):
        assert num_str in full_text
    assert "evaluate_fire_smoke.py" in full_text
    assert "--dry-run" in full_text
    assert "models/weights/fire_smoke.pt" in full_text

    defined_globals: set[str] = set(dir(builtins))

    def _collect_defs(tree: ast.Module) -> set[str]:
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

    def _collect_loads(tree: ast.Module) -> set[str]:
        loads: set[str] = set()

        class _V(ast.NodeVisitor):
            def visit_FunctionDef(self, node):
                for d in node.args.defaults + [x for x in node.args.kw_defaults if x is not None]:
                    self.visit(d)

            def visit_AsyncFunctionDef(self, node):
                self.visit_FunctionDef(node)

            def visit_ClassDef(self, node):
                for b in node.bases:
                    self.visit(b)

            def visit_ListComp(self, node):
                for gen in node.generators:
                    self.visit(gen.iter)

            def visit_SetComp(self, node):
                for gen in node.generators:
                    self.visit(gen.iter)

            def visit_DictComp(self, node):
                for gen in node.generators:
                    self.visit(gen.iter)

            def visit_GeneratorExp(self, node):
                for gen in node.generators:
                    self.visit(gen.iter)

            def visit_Lambda(self, node):
                pass

            def visit_Name(self, node):
                if isinstance(node.ctx, ast.Load):
                    loads.add(node.id)

        _V().visit(tree)
        return loads

    for idx in range(1, len(nb["cells"])):
        assert nb["cells"][idx]["cell_type"] == "code"
        tree = ast.parse(_cell_source(nb, idx), filename=f"eval_cell_{idx}")
        c_defs = _collect_defs(tree)
        c_loads = _collect_loads(tree)
        unresolved = c_loads - defined_globals - c_defs
        assert not unresolved, f"Eval cell {idx} references undefined globals: {sorted(unresolved)}"
        defined_globals |= c_defs


def test_evaluate_fire_smoke_guards_and_dry_run(monkeypatch, tmp_path: Path):
    content_dir = tmp_path / "content"
    dataset_dir = content_dir / "dfire_grouped"
    portable_yaml, _ = _create_mini_eval_dataset(dataset_dir, fire_only=2, smoke_only=2, both=2, negative=2)
    portable_text = portable_yaml.read_text(encoding="utf-8")

    best_pt = tmp_path / "best.pt"
    best_pt.write_bytes(b"trained-fire-smoke-weights")
    best_sha = _sha256_bytes(b"trained-fire-smoke-weights")

    monkeypatch.chdir(content_dir)

    # 1. Refuse train split
    with pytest.raises(ValueError, match="train"):
        evaluate_fire_smoke.validate_evaluation_config(
            evaluate_fire_smoke.EvaluationConfig(
                model=str(best_pt),
                data=str(portable_yaml),
                output_dir=str(tmp_path / "out1"),
                split="train",
            )
        )

    # 2. Refuse val split unless allow_val_split=True
    with pytest.raises(ValueError, match="test"):
        evaluate_fire_smoke.validate_evaluation_config(
            evaluate_fire_smoke.EvaluationConfig(
                model=str(best_pt),
                data=str(portable_yaml),
                output_dir=str(tmp_path / "out2"),
                split="val",
            )
        )

    # 3. Refuse protected yolo26n.pt
    protected = tmp_path / "yolo26n.pt"
    protected.write_bytes(b"general")
    with pytest.raises(ValueError, match="yolo26n.pt"):
        evaluate_fire_smoke.validate_evaluation_config(
            evaluate_fire_smoke.EvaluationConfig(
                model=str(protected),
                data=str(portable_yaml),
                output_dir=str(tmp_path / "out3"),
            )
        )

    # 4. Refuse SHA-256 mismatch
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        evaluate_fire_smoke.validate_evaluation_config(
            evaluate_fire_smoke.EvaluationConfig(
                model=str(best_pt),
                data=str(portable_yaml),
                output_dir=str(tmp_path / "out4"),
                expected_model_sha256="0" * 64,
            )
        )

    # 5. Refuse silent CPU fallback
    with pytest.raises(RuntimeError, match="CPU"):
        evaluate_fire_smoke.validate_evaluation_config(
            evaluate_fire_smoke.EvaluationConfig(
                model=str(best_pt),
                data=str(portable_yaml),
                output_dir=str(tmp_path / "out5"),
                device="cpu",
            )
        )

    # 6. Refuse non-empty output_dir without overwrite
    non_empty = tmp_path / "existing_eval"
    non_empty.mkdir()
    (non_empty / "prior.txt").write_text("keep", encoding="utf-8")
    with pytest.raises(FileExistsError, match="already exists"):
        evaluate_fire_smoke.validate_evaluation_config(
            evaluate_fire_smoke.EvaluationConfig(
                model=str(best_pt),
                data=str(portable_yaml),
                output_dir=str(non_empty),
            )
        )

    # 7. Reject mismatched expected test counts
    with pytest.raises(ValueError, match="mismatch"):
        evaluate_fire_smoke.run_ultralytics_evaluation(
            evaluate_fire_smoke.EvaluationConfig(
                model=str(best_pt),
                data=str(portable_yaml),
                output_dir=str(tmp_path / "out_bad_counts"),
                expected_model_sha256=best_sha,
                expected_test_counts={"fire_only": 999},
            ),
            dry_run=True,
        )

    # 8. Valid dry-run generates runtime YAML cleanly and flags small fire_only limitation
    out_dry = tmp_path / "out_dry"
    rt_yaml = content_dir / "eval_runtime.yaml"
    res = evaluate_fire_smoke.run_ultralytics_evaluation(
        evaluate_fire_smoke.EvaluationConfig(
            model=str(best_pt),
            data=str(portable_yaml),
            output_dir=str(out_dry),
            runtime_data_yaml=str(rt_yaml),
            expected_model_sha256=best_sha,
            expected_test_counts={"fire_only": 2, "smoke_only": 2, "both": 2, "negative": 2, "total": 8},
        ),
        dry_run=True,
    )
    assert res["status"] == "dry_run_ok"
    assert res["split"] == "test"
    assert res["test_split_isolated"] is True
    assert res["effective_data_yaml"] == str(rt_yaml.resolve())
    assert any("fire-only" in msg.lower() for msg in res["limitations"])
    assert portable_yaml.read_text(encoding="utf-8") == portable_text


def test_run_ultralytics_evaluation_end_to_end_mocked_gpu(monkeypatch, tmp_path: Path):
    content_dir = tmp_path / "content"
    dataset_dir = content_dir / "dfire_grouped"
    portable_yaml, _ = _create_mini_eval_dataset(dataset_dir, fire_only=2, smoke_only=2, both=2, negative=2)
    portable_text = portable_yaml.read_text(encoding="utf-8")

    best_pt = tmp_path / "best.pt"
    best_bytes = b"trained-yolo26n-fire-smoke-weights"
    best_pt.write_bytes(best_bytes)
    best_sha = _sha256_bytes(best_bytes)

    monkeypatch.chdir(content_dir)
    val_calls: list[dict] = []
    _install_mocked_eval_ultralytics(monkeypatch, val_calls=val_calls)

    eval_out = content_dir / "runs" / "eval_local"
    drive_export = tmp_path / "drive_eval"
    rt_yaml = content_dir / "vimas_fire_smoke_eval_runtime.yaml"
    summary_ptr = content_dir / "eval_ptr.json"

    summary = evaluate_fire_smoke.run_ultralytics_evaluation(
        evaluate_fire_smoke.EvaluationConfig(
            model=str(best_pt),
            data=str(portable_yaml),
            output_dir=str(eval_out),
            export_dir=str(drive_export),
            runtime_data_yaml=str(rt_yaml),
            expected_model_sha256=best_sha,
            expected_test_counts={"fire_only": 2, "smoke_only": 2, "both": 2, "negative": 2, "total": 8},
            samples_per_category=1,
            summary_out=str(summary_ptr),
        ),
        dry_run=False,
    )

    assert len(val_calls) == 1
    assert val_calls[0]["split"] == "test"
    assert val_calls[0]["plots"] is True
    assert Path(val_calls[0]["data"]).resolve() == rt_yaml.resolve()

    assert summary["status"] == "completed"
    assert summary["checkpoint_unmodified"] is True
    assert summary["deployed_to_production"] is False
    assert summary["model_sha256_pre"] == best_sha
    assert summary["model_sha256_post"] == best_sha
    assert portable_yaml.read_text(encoding="utf-8") == portable_text

    metrics = summary["metrics"]
    assert metrics["overall"]["map50"] == pytest.approx(0.8345)
    assert metrics["per_class"]["fire"]["map50"] == pytest.approx(0.86)
    assert metrics["per_class"]["smoke"]["map50"] == pytest.approx(0.809)
    assert len(metrics["confusion_matrix"]["matrix"]) == 3
    assert "pr_curve" in metrics["curves"]
    assert "f1_curve" in metrics["curves"]
    assert metrics["speed"]["fps"] > 0.0

    # Verify plots, previews, markdown report, SHA256SUMS, and Drive export verification
    assert (eval_out / "evaluation_report.md").is_file()
    assert "Small standalone fire-only sample size" in (eval_out / "evaluation_report.md").read_text(encoding="utf-8")
    assert (eval_out / "SHA256SUMS.txt").is_file()
    assert len(summary["sample_previews"]) == 4  # 1 per category
    for item in summary["sample_previews"]:
        assert (eval_out / item["preview_relpath"]).is_file()

    assert (drive_export / "export_verification.json").is_file()
    assert (drive_export / "SHA256SUMS.txt").is_file()
    assert (drive_export / "evaluation_summary.json").is_file()
    assert (drive_export / "plots" / "BoxPR_curve.png").is_file()
    assert summary_ptr.is_file()


def test_eval_notebook_cells_local_execution(monkeypatch, tmp_path: Path):
    """Execute evaluation notebook Cells 4, 5, and 6 locally against a mini dataset zip."""
    import shutil

    nb = _load_eval_notebook()
    cell4_code = _cell_source(nb, 4)
    cell5_code = _cell_source(nb, 5)
    cell6_code = _cell_source(nb, 6)

    drive_dir = tmp_path / "drive"
    local_dir = tmp_path / "content"
    raw_ds_dir = tmp_path / "raw_mini_ds"
    drive_dir.mkdir()
    local_dir.mkdir()

    _, split_counts = _create_mini_eval_dataset(raw_ds_dir, fire_only=1, smoke_only=2, both=2, negative=2)
    bundle_zip = drive_dir / "dfire_grouped_colab.zip"
    with zipfile.ZipFile(bundle_zip, "w", compression=zipfile.ZIP_STORED) as zf:
        for f in sorted(raw_ds_dir.rglob("*")):
            if f.is_file():
                zf.write(f, arcname=f.relative_to(raw_ds_dir).as_posix())
    bundle_sha = hashlib.sha256(bundle_zip.read_bytes()).hexdigest()
    sha_file = drive_dir / "dfire_grouped_colab.zip.sha256"
    sha_file.write_text(f"{bundle_sha}  dfire_grouped_colab.zip\n", encoding="utf-8")

    drive_exp = drive_dir / "runs" / "fire_smoke" / EXPERIMENT_NAME
    (drive_exp / "weights").mkdir(parents=True)
    drive_best = drive_exp / "weights" / "best.pt"
    drive_best.write_bytes(b"mini-best-pt")
    best_sha = _sha256_bytes(b"mini-best-pt")

    monkeypatch.setattr(
        shutil,
        "disk_usage",
        lambda _p: shutil._ntuple_diskusage(100 * 1024**3, 50 * 1024**3, 50 * 1024**3),
    )

    ns = {
        "DRIVE_BEST_PT": drive_best,
        "DRIVE_EVAL_DIR": drive_exp / "evaluation",
        "BUNDLE_ZIP": bundle_zip,
        "BUNDLE_SHA256_FILE": sha_file,
        "EXPECTED_MODEL_SHA256": best_sha,
        "EXPECTED_BUNDLE_SHA256": bundle_sha,
        "EXPECTED_CLASSES": {0: "fire", 1: "smoke"},
        "EXPECTED_SPLIT_COUNTS": split_counts,
        "EXPECTED_TOTAL_IMAGES": sum(split_counts.values()),
        "EXPECTED_TEST_CATEGORIES": {"fire_only": 1, "smoke_only": 2, "both": 2, "negative": 2, "total": 7},
        "LOCAL_SCRIPTS_DIR": SCRIPTS_AI_DIR,
        "LOCAL_MODEL_DIR": local_dir / "eval_weights",
        "LOCAL_MODEL_PATH": local_dir / "eval_weights" / "best.pt",
        "LOCAL_DATASET_DIR": local_dir / "dfire_grouped",
        "EXTRACTION_MARKER_PATH": local_dir / "dfire_grouped.extraction_complete.json",
        "RUNTIME_DATA_YAML_PATH": local_dir / "vimas_fire_smoke_eval_runtime.yaml",
        "LOCAL_BUNDLE_COPY_DIR": local_dir / "tmp_bundle",
        "CLEANUP_LOCAL_ZIP_AFTER_EXTRACT": True,
        "LOCAL_EVAL_DIR": local_dir / "runs" / "eval_out",
        "PREFLIGHT_DIR": local_dir / "tmp_eval_preflight",
        "EVAL_SUMMARY_POINTER_PATH": local_dir / "last_evaluation_summary.json",
        "OVERWRITE_EXISTING_EVAL": False,
        "IMGSZ": 640,
        "BATCH": 16,
        "VAL_CONF": 0.001,
        "NMS_IOU": 0.60,
        "VIS_CONF": 0.25,
        "SAMPLES_PER_CATEGORY": 2,
        "WORKERS": 2,
        "DEVICE": "0",
    }

    # 1. Wrong checkpoint SHA-256 fails loudly in Cell 4
    bad_ns = dict(ns, EXPECTED_MODEL_SHA256="f" * 64)
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        exec(compile(cell4_code, "eval_cell_4_bad_model", "exec"), bad_ns)

    # 2. Cell 4 succeeds cleanly
    exec(compile(cell4_code, "eval_cell_4_ok", "exec"), ns)
    assert ns["LOCAL_MODEL_PATH"].is_file()
    assert ns["EXTRACTION_MARKER_PATH"].is_file()

    # 3. Cell 5 runs under CWD=/content, validates test counts, and creates runtime YAML
    monkeypatch.chdir(local_dir)
    exec(compile(cell5_code, "eval_cell_5_ok", "exec"), ns)
    assert ns["DATASET_VALIDATION_REPORT"]["has_errors"] is False
    assert ns["RUNTIME_DATA_YAML_PATH"].is_file()
    rt_parsed = yaml.safe_load(ns["RUNTIME_DATA_YAML_PATH"].read_text(encoding="utf-8"))
    assert rt_parsed["path"] == str((local_dir / "dfire_grouped").resolve())
    orig_parsed = yaml.safe_load((local_dir / "dfire_grouped" / "data.yaml").read_text(encoding="utf-8"))
    assert orig_parsed["path"] == "."

    # 4. Cell 6 verifies Ultralytics check_det_dataset, model classes, and --dry-run
    _install_mocked_eval_ultralytics(monkeypatch)
    exec(compile(cell6_code, "eval_cell_6_ok", "exec"), ns)
    assert ns["EVAL_CMD"] is not None
    assert ns["EVAL_CMD"][ns["EVAL_CMD"].index("--data") + 1] == str(ns["RUNTIME_DATA_YAML_PATH"])
    assert ns["EVAL_CMD"][ns["EVAL_CMD"].index("--split") + 1] == "test"
