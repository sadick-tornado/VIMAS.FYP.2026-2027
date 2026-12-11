"""Automated tests for VIMAS Phase 5D ONNX export, structural validation, CPU parity & Colab notebook."""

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
EXPORT_NOTEBOOK_PATH = REPO_ROOT / "notebooks" / "colab_fire_smoke_export.ipynb"
SCRIPTS_AI_DIR = REPO_ROOT / "scripts" / "ai"
if str(SCRIPTS_AI_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_AI_DIR))

import export_fire_smoke  # noqa: E402

EXPECTED_MODEL_SHA256 = "945fe8e652056d092746557827eb97f12abde45dc38465bc075d996c00556e06"
EXPECTED_BUNDLE_SHA256 = "b8b8b76a0605f43782d959c31dbfc692f9a9936a675c9a204f913c75fd1c5fcc"
EXPERIMENT_NAME = "vimas_fire_smoke_yolo26n_grouped_20261203_030150"


def _load_export_notebook() -> dict:
    return json.loads(EXPORT_NOTEBOOK_PATH.read_text(encoding="utf-8"))


def _cell_source(nb: dict, index: int) -> str:
    src = nb["cells"][index]["source"]
    return "".join(src) if isinstance(src, list) else str(src)


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _create_mini_val_dataset(
    base_dir: Path,
    *,
    both: int = 2,
    smoke_only: int = 2,
    negative: int = 2,
    fire_only: int = 0,
    image_hw: tuple[int, int] = (36, 64),
) -> tuple[Path, dict[str, int]]:
    """Create a grouped YOLO dataset with controlled validation split categories and real JPEGs."""
    img_h, img_w = int(image_hw[0]), int(image_hw[1])
    for sp in ("train", "val", "test"):
        (base_dir / "images" / sp).mkdir(parents=True, exist_ok=True)
        (base_dir / "labels" / sp).mkdir(parents=True, exist_ok=True)

    for sp, seed_val in (("train", 30), ("test", 90)):
        img = np.full((img_h, img_w, 3), seed_val, dtype=np.uint8)
        cv2.imwrite(str(base_dir / "images" / sp / f"{sp}_0001.jpg"), img)
        (base_dir / "labels" / sp / f"{sp}_0001.txt").write_text("0 0.5 0.5 0.2 0.2\n", encoding="utf-8")

    counter = 0
    categories = [
        ("both", both, "0 0.3 0.3 0.2 0.2\n1 0.7 0.7 0.2 0.2\n"),
        ("smoke_only", smoke_only, "1 0.4 0.4 0.3 0.3\n"),
        ("negative", negative, ""),
        ("fire_only", fire_only, "0 0.5 0.5 0.2 0.2\n"),
    ]
    for cat, count, lbl_content in categories:
        for i in range(count):
            counter += 1
            stem = f"val_{cat}_{i:03d}"
            img = np.full((img_h, img_w, 3), (counter * 19 % 255, counter * 61 % 255, counter * 103 % 255), dtype=np.uint8)
            cv2.imwrite(str(base_dir / "images" / "val" / f"{stem}.jpg"), img)
            (base_dir / "labels" / "val" / f"{stem}.txt").write_text(lbl_content, encoding="utf-8")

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
    split_counts = {"train": 1, "val": both + smoke_only + negative + fire_only, "test": 1}
    return portable_yaml, split_counts


def _install_mocked_export_stack(
    monkeypatch,
    *,
    names_meta: str | None = "{0: 'fire', 1: 'smoke'}",
    input_shape: list | None = None,
    input_type: str = "tensor(float)",
    fail_checker: bool = False,
    nan_output: bool = False,
    onnx_conf_offset: float = 0.002,
    drop_onnx_box_on_both: bool = False,
):
    """Install mocked CUDA torch, Ultralytics 8.4.225, onnx, and CPU onnxruntime."""
    in_shape = [1, 3, 640, 640] if input_shape is None else input_shape
    call_tracker: dict[str, list] = {"export_calls": [], "predict_calls": []}

    fake_torch = types.ModuleType("torch")
    fake_torch.__version__ = "2.6.0+cu124"
    fake_torch.version = types.SimpleNamespace(cuda="12.4")
    fake_torch.cuda = types.SimpleNamespace(
        is_available=lambda: True,
        device_count=lambda: 1,
        get_device_name=lambda idx: "Tesla T4",
        get_device_properties=lambda idx: types.SimpleNamespace(total_memory=16 * (1024 ** 3)),
        empty_cache=lambda: None,
    )

    fake_onnx = types.ModuleType("onnx")
    fake_onnx.__version__ = "1.17.0"

    def _mock_load(path: str):
        props = []
        if names_meta is not None:
            props.append(types.SimpleNamespace(key="names", value=names_meta))
        props.append(types.SimpleNamespace(key="stride", value="32"))
        return types.SimpleNamespace(
            ir_version=9,
            producer_name="pytorch",
            producer_version="2.6.0",
            opset_import=[types.SimpleNamespace(domain="", version=19)],
            metadata_props=props,
        )

    def _mock_check_model(model):
        if fail_checker:
            raise ValueError("Simulated corrupted ONNX graph")

    fake_onnx.load = _mock_load
    fake_onnx.checker = types.SimpleNamespace(check_model=_mock_check_model)

    fake_ort = types.ModuleType("onnxruntime")
    fake_ort.__version__ = "1.20.1"
    fake_ort.get_available_providers = lambda: ["CPUExecutionProvider"]

    class _FakeSession:
        def __init__(self, path: str, providers=None) -> None:
            self.path = path
            self._providers = list(providers or ["CPUExecutionProvider"])

        def get_providers(self):
            return list(self._providers)

        def get_inputs(self):
            return [types.SimpleNamespace(name="images", shape=list(in_shape), type=input_type)]

        def get_outputs(self):
            return [types.SimpleNamespace(name="output0", shape=[1, 300, 6], type="tensor(float)")]

        def run(self, output_names, feed):
            arr = np.zeros((1, 300, 6), dtype=np.float32)
            if nan_output:
                arr[0, 0, 0] = np.nan
            return [arr]

    fake_ort.InferenceSession = _FakeSession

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
                raise FileNotFoundError(f"Missing split directory: {resolved}")
            out[sp] = str(resolved)
        return out

    class _FakeYOLO:
        def __init__(self, weights_path: str, task: str | None = None) -> None:
            self.weights_path = str(weights_path)
            self.is_onnx = self.weights_path.lower().endswith(".onnx")
            self.task = task or "detect"
            self.names = {0: "fire", 1: "smoke"}

        def export(self, **kwargs):
            call_tracker["export_calls"].append({"weights": self.weights_path, "kwargs": dict(kwargs)})
            out_onnx = Path(self.weights_path).with_suffix(".onnx")
            out_onnx.write_bytes(b"FAKE-ONNX-FP32-GRAPH-BYTES")
            return str(out_onnx)

        def predict(self, **kwargs):
            call_tracker["predict_calls"].append({"is_onnx": self.is_onnx, "kwargs": dict(kwargs)})
            src = Path(str(kwargs["source"]))
            arr = cv2.imread(str(src))
            orig_hw = (int(arr.shape[0]), int(arr.shape[1])) if arr is not None else (36, 64)
            is_non_square = orig_hw[0] != orig_hw[1]
            # Reproduce Ultralytics rect=True default mismatch on native PyTorch vs static 640x640 ONNX:
            # if rect is omitted or True on PyTorch for a non-square image, PyTorch uses minimum-rectangle
            # padding (e.g. 384x640) and produces shifted/extra border activations vs square 640x640 ONNX.
            rect_arg = kwargs.get("rect", True)
            pt_rect_mismatch = (not self.is_onnx) and bool(rect_arg) and is_non_square

            is_neg = "negative" in src.stem
            boxes = []
            if not is_neg:
                delta = onnx_conf_offset if self.is_onnx else 0.0
                shift = 12.0 if pt_rect_mismatch else 0.0
                boxes = [
                    types.SimpleNamespace(
                        cls=np.array([0]),
                        conf=np.array([0.85 + delta]),
                        xyxy=np.array([[4.0 + shift, 4.0, 20.0 + shift, 20.0]]),
                    ),
                    types.SimpleNamespace(
                        cls=np.array([1]),
                        conf=np.array([0.74 + delta]),
                        xyxy=np.array([[10.0, 8.0 + shift, 28.0, 26.0 + shift]]),
                    ),
                ]
                if pt_rect_mismatch:
                    boxes.append(
                        types.SimpleNamespace(
                            cls=np.array([1]),
                            conf=np.array([0.29]),
                            xyxy=np.array([[1.0, 1.0, 12.0, 12.0]]),
                        )
                    )
                if self.is_onnx and drop_onnx_box_on_both and "both" in src.stem:
                    boxes = boxes[:1]
            res = types.SimpleNamespace(
                boxes=boxes,
                orig_shape=orig_hw,
                plot=lambda: np.full((orig_hw[0], orig_hw[1], 3), 90 if not self.is_onnx else 110, dtype=np.uint8),
            )
            return [res]

    fake_ultra = types.ModuleType("ultralytics")
    fake_ultra.__version__ = "8.4.225"
    fake_ultra.YOLO = _FakeYOLO
    fake_data = types.ModuleType("ultralytics.data")
    fake_utils = types.ModuleType("ultralytics.data.utils")
    fake_utils.check_det_dataset = _mock_check_det_dataset
    fake_data.utils = fake_utils
    fake_ultra.data = fake_data

    monkeypatch.setitem(sys.modules, "torch", fake_torch)
    monkeypatch.setitem(sys.modules, "onnx", fake_onnx)
    monkeypatch.setitem(sys.modules, "onnxruntime", fake_ort)
    monkeypatch.setitem(sys.modules, "ultralytics", fake_ultra)
    monkeypatch.setitem(sys.modules, "ultralytics.data", fake_data)
    monkeypatch.setitem(sys.modules, "ultralytics.data.utils", fake_utils)
    return call_tracker


def test_export_notebook_schema_syntax_and_cell_dependencies():
    nb = _load_export_notebook()
    assert nb["nbformat"] == 4
    assert nb["nbformat_minor"] == 4
    assert nb["metadata"]["accelerator"] == "GPU"
    assert len(nb["cells"]) == 10
    assert nb["cells"][0]["cell_type"] == "markdown"

    full_text = "\n".join(_cell_source(nb, i) for i in range(len(nb["cells"])))
    assert EXPECTED_MODEL_SHA256 in full_text
    assert EXPECTED_BUNDLE_SHA256 in full_text
    assert EXPERIMENT_NAME in full_text
    assert "fire_smoke_yolo26n_fp32_640.onnx" in full_text
    assert "export/onnx" in full_text
    assert "82" in full_text
    assert "ultralytics==8.4.225" in full_text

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
        tree = ast.parse(_cell_source(nb, idx), filename=f"export_cell_{idx}")
        c_defs = _collect_defs(tree)
        c_loads = _collect_loads(tree)
        unresolved = c_loads - defined_globals - c_defs
        assert not unresolved, f"Export cell {idx} references undefined globals: {sorted(unresolved)}"
        defined_globals |= c_defs


def test_export_config_validation_and_checkpoint_guards(monkeypatch, tmp_path: Path):
    content_dir = tmp_path / "content"
    ds_dir = content_dir / "dfire_grouped"
    portable_yaml, _ = _create_mini_val_dataset(ds_dir, both=2, smoke_only=2, negative=2)
    portable_text = portable_yaml.read_text(encoding="utf-8")

    best_pt = tmp_path / "best.pt"
    best_pt.write_bytes(b"fire-smoke-best-weights")
    best_sha = _sha256_bytes(b"fire-smoke-best-weights")

    monkeypatch.chdir(content_dir)

    base_kwargs = {
        "weights": str(best_pt),
        "data": str(portable_yaml),
        "output_dir": str(tmp_path / "out_ok"),
        "parity_both_count": 2,
        "parity_smoke_only_count": 2,
        "parity_negative_count": 2,
    }

    # Reject TensorRT, INT8, FP16, dynamic shapes, batch != 1
    with pytest.raises(ValueError, match="Only 'onnx'"):
        export_fire_smoke.validate_export_config(export_fire_smoke.ExportConfig(**base_kwargs, format="engine"))
    with pytest.raises(ValueError, match="INT8"):
        export_fire_smoke.validate_export_config(export_fire_smoke.ExportConfig(**base_kwargs, int8=True))
    with pytest.raises(ValueError, match="FP16"):
        export_fire_smoke.validate_export_config(export_fire_smoke.ExportConfig(**base_kwargs, half=True))
    with pytest.raises(ValueError, match="Dynamic"):
        export_fire_smoke.validate_export_config(export_fire_smoke.ExportConfig(**base_kwargs, dynamic=True))
    with pytest.raises(ValueError, match="batch=1"):
        export_fire_smoke.validate_export_config(export_fire_smoke.ExportConfig(**base_kwargs, batch=4))

    # Reject test or train split for parity
    with pytest.raises(ValueError, match="val"):
        export_fire_smoke.validate_export_config(export_fire_smoke.ExportConfig(**base_kwargs, parity_split="test"))
    with pytest.raises(ValueError, match="cpu"):
        export_fire_smoke.validate_export_config(export_fire_smoke.ExportConfig(**base_kwargs, parity_device="0"))

    # Missing checkpoint, protected yolo26n.pt, and SHA-256 mismatch
    with pytest.raises(FileNotFoundError, match="does not exist"):
        export_fire_smoke.validate_export_config(
            export_fire_smoke.ExportConfig(**{**base_kwargs, "weights": str(tmp_path / "missing.pt")})
        )
    protected = tmp_path / "yolo26n.pt"
    protected.write_bytes(b"general")
    with pytest.raises(ValueError, match="yolo26n.pt"):
        export_fire_smoke.validate_export_config(
            export_fire_smoke.ExportConfig(**{**base_kwargs, "weights": str(protected)})
        )
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        export_fire_smoke.validate_export_config(
            export_fire_smoke.ExportConfig(**base_kwargs, expected_weights_sha256="a" * 64)
        )

    # Valid dry-run generates runtime YAML and records 0 fire_only limitation without touching portable YAML
    dry = export_fire_smoke.run_export_and_validation(
        export_fire_smoke.ExportConfig(**base_kwargs, expected_weights_sha256=best_sha),
        dry_run=True,
    )
    assert dry["status"] == "dry_run_ok"
    assert dry["parity_split"] == "val"
    assert dry["test_split_untouched"] is True
    assert any("0 standalone fire-only" in lim for lim in dry["limitations"])
    assert portable_yaml.read_text(encoding="utf-8") == portable_text


def test_onnx_structural_validation_checks_and_failures(monkeypatch, tmp_path: Path):
    onnx_file = tmp_path / "fire_smoke_yolo26n_fp32_640.onnx"
    onnx_file.write_bytes(b"dummy-onnx")

    # 1. Missing onnxruntime
    _install_mocked_export_stack(monkeypatch)
    monkeypatch.setitem(sys.modules, "onnxruntime", None)
    with pytest.raises(RuntimeError, match="onnxruntime"):
        export_fire_smoke.validate_onnx_artifact(onnx_file)

    # 2. Failed onnx.checker.check_model
    _install_mocked_export_stack(monkeypatch, fail_checker=True)
    with pytest.raises(RuntimeError, match="check_model failed"):
        export_fire_smoke.validate_onnx_artifact(onnx_file)

    # 3. Invalid class metadata
    _install_mocked_export_stack(monkeypatch, names_meta="{0: 'person', 1: 'car'}")
    with pytest.raises(ValueError, match="canonical VIMAS classes"):
        export_fire_smoke.validate_onnx_artifact(onnx_file)

    # 4. Wrong spatial dimensions & dynamic dimensions & non-FP32 input
    _install_mocked_export_stack(monkeypatch, input_shape=[1, 3, 416, 416])
    with pytest.raises(ValueError, match="shape mismatch"):
        export_fire_smoke.validate_onnx_artifact(onnx_file, expected_imgsz=640)

    _install_mocked_export_stack(monkeypatch, input_shape=["batch", 3, 640, 640])
    with pytest.raises(ValueError, match="static 4D integer"):
        export_fire_smoke.validate_onnx_artifact(onnx_file, expected_imgsz=640)

    _install_mocked_export_stack(monkeypatch, input_type="tensor(float16)")
    with pytest.raises(ValueError, match="tensor\\(float\\)"):
        export_fire_smoke.validate_onnx_artifact(onnx_file)

    # 5. Non-finite output tensor
    _install_mocked_export_stack(monkeypatch, nan_output=True)
    with pytest.raises(RuntimeError, match="Non-finite"):
        export_fire_smoke.validate_onnx_artifact(onnx_file)

    # 6. Valid FP32 1x3x640x640 model passes
    _install_mocked_export_stack(monkeypatch)
    val_ok = export_fire_smoke.validate_onnx_artifact(onnx_file, expected_imgsz=640, expected_batch=1)
    assert val_ok["valid"] is True
    assert val_ok["opset_version"] == 19
    assert val_ok["input"]["shape"] == [1, 3, 640, 640]
    assert val_ok["classes"] == {0: "fire", 1: "smoke"}


def test_prediction_matching_and_parity_tolerance_logic():
    # 1. Class-aware matching: identical box with class 0 vs class 1 must NOT match
    pt_dets = [{"class_id": 0, "class_name": "fire", "confidence": 0.90, "bbox": [10.0, 10.0, 50.0, 50.0]}]
    onnx_wrong_cls = [{"class_id": 1, "class_name": "smoke", "confidence": 0.90, "bbox": [10.0, 10.0, 50.0, 50.0]}]
    m_wrong = export_fire_smoke.match_image_detections(pt_dets, onnx_wrong_cls, iou_threshold=0.95)
    assert len(m_wrong["matches"]) == 0
    assert len(m_wrong["missing_in_onnx"]) == 1
    assert len(m_wrong["additional_in_onnx"]) == 1

    # 2. Passing parity within tolerances
    good_records = [
        {
            "image_name": "val_both_001.jpg",
            "category": "both",
            "pt_detections": [
                {"class_id": 0, "class_name": "fire", "confidence": 0.85, "bbox": [10.0, 10.0, 50.0, 50.0]},
                {"class_id": 1, "class_name": "smoke", "confidence": 0.75, "bbox": [60.0, 60.0, 120.0, 120.0]},
            ],
            "onnx_detections": [
                {"class_id": 0, "class_name": "fire", "confidence": 0.855, "bbox": [10.1, 10.0, 50.0, 50.0]},
                {"class_id": 1, "class_name": "smoke", "confidence": 0.745, "bbox": [60.0, 60.1, 120.0, 120.0]},
            ],
        },
        {
            "image_name": "val_neg_001.jpg",
            "category": "negative",
            "pt_detections": [],
            "onnx_detections": [],
        },
    ]
    rep_ok = export_fire_smoke.evaluate_prediction_parity(good_records)
    assert rep_ok["passed"] is True
    assert rep_ok["overall"]["matched_detection_rate"] == 1.0
    assert rep_ok["overall"]["mean_abs_conf_diff"] == pytest.approx(0.005)

    # 3. Failing parity on excessive confidence drift (> 0.02)
    drift_records = [
        {
            "image_name": "val_001.jpg",
            "category": "smoke_only",
            "pt_detections": [{"class_id": 1, "class_name": "smoke", "confidence": 0.80, "bbox": [10.0, 10.0, 50.0, 50.0]}],
            "onnx_detections": [{"class_id": 1, "class_name": "smoke", "confidence": 0.70, "bbox": [10.0, 10.0, 50.0, 50.0]}],
        }
    ]
    rep_drift = export_fire_smoke.evaluate_prediction_parity(drift_records, max_mean_conf_diff=0.02)
    assert rep_drift["passed"] is False
    assert any("mean_abs_conf_diff" in f for f in rep_drift["failures"])

    # 4. Failing parity on missing/unmatched boxes (< 0.98)
    miss_records = [
        {
            "image_name": "val_002.jpg",
            "category": "both",
            "pt_detections": [{"class_id": 0, "class_name": "fire", "confidence": 0.90, "bbox": [10.0, 10.0, 50.0, 50.0]}],
            "onnx_detections": [],
        }
    ]
    rep_miss = export_fire_smoke.evaluate_prediction_parity(miss_records, min_matched_rate=0.98)
    assert rep_miss["passed"] is False
    assert any("matched_detection_rate" in f for f in rep_miss["failures"])


def test_end_to_end_export_immutability_and_drive_sha_verification(monkeypatch, tmp_path: Path):
    content_dir = tmp_path / "content"
    ds_dir = content_dir / "dfire_grouped"
    portable_yaml, _ = _create_mini_val_dataset(ds_dir, both=2, smoke_only=2, negative=2)

    weights_dir = tmp_path / "source_weights"
    weights_dir.mkdir()
    best_pt = weights_dir / "best.pt"
    best_bytes = b"immutable-phase5b-best-pt-bytes"
    best_pt.write_bytes(best_bytes)
    best_sha = _sha256_bytes(best_bytes)

    monkeypatch.chdir(content_dir)
    _install_mocked_export_stack(monkeypatch)

    local_out = content_dir / "runs" / "export_out"
    drive_out = tmp_path / "drive_export" / "onnx"
    summary_ptr = content_dir / "export_summary_ptr.json"

    summary = export_fire_smoke.run_export_and_validation(
        export_fire_smoke.ExportConfig(
            weights=str(best_pt),
            data=str(portable_yaml),
            output_dir=str(local_out),
            drive_export_dir=str(drive_out),
            expected_weights_sha256=best_sha,
            expected_val_counts={"both": 2, "smoke_only": 2, "negative": 2, "fire_only": 0, "total": 6},
            parity_both_count=2,
            parity_smoke_only_count=2,
            parity_negative_count=2,
            parity_preview_count=3,
            summary_out=str(summary_ptr),
        ),
        dry_run=False,
    )

    # Source checkpoint unmodified & no stray .onnx created beside best.pt
    assert best_pt.read_bytes() == best_bytes
    assert not (weights_dir / "best.onnx").exists()
    assert summary["status"] == "completed"
    assert summary["parity_passed"] is True
    assert summary_ptr.is_file()

    required_files = (
        "fire_smoke_yolo26n_fp32_640.onnx",
        "export_config.json",
        "model_metadata.json",
        "onnx_validation.json",
        "prediction_parity.json",
        "prediction_parity_report.md",
        "SHA256SUMS.txt",
        "export_verification.json",
    )
    for fname in required_files:
        assert (drive_out / fname).is_file(), f"Missing {fname} in drive_out"
    assert (drive_out / "parity_previews").is_dir()

    # Verify every checksum recorded in SHA256SUMS.txt matches actual Drive file bytes
    for line in (drive_out / "SHA256SUMS.txt").read_text(encoding="utf-8").splitlines():
        rec_sha, rel_path = line.strip().split("  ", 1)
        actual_sha = hashlib.sha256((drive_out / rel_path).read_bytes()).hexdigest()
        assert actual_sha == rec_sha, f"Checksum mismatch for {rel_path}"

    # Verify ParityCheckError is raised when confidence drift exceeds tolerance
    _install_mocked_export_stack(monkeypatch, onnx_conf_offset=0.12)
    with pytest.raises(export_fire_smoke.ParityCheckError, match="FAILED"):
        export_fire_smoke.run_export_and_validation(
            export_fire_smoke.ExportConfig(
                weights=str(best_pt),
                data=str(portable_yaml),
                output_dir=str(content_dir / "runs" / "export_fail"),
                parity_both_count=2,
                parity_smoke_only_count=2,
                parity_negative_count=2,
                max_mean_conf_diff=0.02,
            ),
            dry_run=False,
        )


def test_export_notebook_cells_local_execution(monkeypatch, tmp_path: Path):
    """Execute Colab export notebook Cells 4 through 9 locally under simulated /content CWD."""
    import shutil

    nb = _load_export_notebook()
    drive_dir = tmp_path / "drive"
    local_dir = tmp_path / "content"
    raw_ds = tmp_path / "raw_ds"
    drive_dir.mkdir()
    local_dir.mkdir()

    _, split_counts = _create_mini_val_dataset(raw_ds, both=2, smoke_only=2, negative=2, fire_only=0)
    bundle_zip = drive_dir / "dfire_grouped_colab.zip"
    with zipfile.ZipFile(bundle_zip, "w", compression=zipfile.ZIP_STORED) as zf:
        for f in sorted(raw_ds.rglob("*")):
            if f.is_file():
                zf.write(f, arcname=f.relative_to(raw_ds).as_posix())
    bundle_sha = hashlib.sha256(bundle_zip.read_bytes()).hexdigest()
    sha_file = drive_dir / "dfire_grouped_colab.zip.sha256"
    sha_file.write_text(f"{bundle_sha}  dfire_grouped_colab.zip\n", encoding="utf-8")

    drive_exp = drive_dir / "runs" / "fire_smoke" / EXPERIMENT_NAME
    (drive_exp / "weights").mkdir(parents=True)
    drive_best = drive_exp / "weights" / "best.pt"
    drive_best.write_bytes(b"notebook-best-pt")
    best_sha = _sha256_bytes(b"notebook-best-pt")

    monkeypatch.setattr(
        shutil,
        "disk_usage",
        lambda _p: shutil._ntuple_diskusage(100 * 1024**3, 50 * 1024**3, 50 * 1024**3),
    )
    monkeypatch.chdir(local_dir)
    _install_mocked_export_stack(monkeypatch)

    ns = {
        "EXPERIMENT_NAME": EXPERIMENT_NAME,
        "TOTAL_TRAINED_EPOCHS": 100,
        "BEST_VALIDATION_EPOCH": 82,
        "DRIVE_EXP_DIR": drive_exp,
        "DRIVE_BEST_PT": drive_best,
        "DRIVE_ONNX_EXPORT_DIR": drive_exp / "export" / "onnx",
        "BUNDLE_ZIP": bundle_zip,
        "BUNDLE_SHA256_FILE": sha_file,
        "EXPECTED_MODEL_SHA256": best_sha,
        "EXPECTED_BUNDLE_SHA256": bundle_sha,
        "EXPECTED_CLASSES": {0: "fire", 1: "smoke"},
        "EXPECTED_SPLIT_COUNTS": split_counts,
        "EXPECTED_TOTAL_IMAGES": sum(split_counts.values()),
        "EXPECTED_VAL_CATEGORIES": {"both": 2, "smoke_only": 2, "negative": 2, "fire_only": 0, "total": 6},
        "LOCAL_SCRIPTS_DIR": SCRIPTS_AI_DIR,
        "LOCAL_MODEL_DIR": local_dir / "export_weights",
        "LOCAL_MODEL_PATH": local_dir / "export_weights" / "best.pt",
        "LOCAL_DATASET_DIR": local_dir / "dfire_grouped",
        "EXTRACTION_MARKER_PATH": local_dir / "dfire_grouped.extraction_complete.json",
        "RUNTIME_DATA_YAML_PATH": local_dir / "vimas_fire_smoke_export_runtime.yaml",
        "LOCAL_BUNDLE_COPY_DIR": local_dir / "tmp_bundle",
        "CLEANUP_LOCAL_ZIP_AFTER_EXTRACT": True,
        "LOCAL_EXPORT_DIR": local_dir / "runs" / "fire_smoke_export" / EXPERIMENT_NAME / "onnx",
        "ONNX_FILENAME": "fire_smoke_yolo26n_fp32_640.onnx",
        "LOCAL_ONNX_PATH": local_dir / "runs" / "fire_smoke_export" / EXPERIMENT_NAME / "onnx" / "fire_smoke_yolo26n_fp32_640.onnx",
        "OVERWRITE_EXISTING_EXPORT": False,
        "EXPORT_FORMAT": "onnx",
        "IMGSZ": 640,
        "EXPORT_BATCH": 1,
        "DYNAMIC": False,
        "SIMPLIFY": True,
        "OPSET": None,
        "EXPORT_DEVICE": "0",
        "PARITY_BOTH_COUNT": 2,
        "PARITY_SMOKE_ONLY_COUNT": 2,
        "PARITY_NEGATIVE_COUNT": 2,
        "PARITY_PREVIEW_COUNT": 3,
        "PARITY_RECT": False,
        "PARITY_CONF": 0.25,
        "PARITY_IOU": 0.60,
        "PARITY_MAX_DET": 300,
        "MATCH_IOU_THRESHOLD": 0.95,
        "MIN_MATCHED_RATE": 0.98,
        "MAX_MEAN_CONF_DIFF": 0.02,
    }

    for cell_idx in (4, 5, 6, 7, 8, 9):
        exec(compile(_cell_source(nb, cell_idx), f"export_cell_{cell_idx}", "exec"), ns)

    assert (drive_exp / "export" / "onnx" / "fire_smoke_yolo26n_fp32_640.onnx").is_file()
    assert (drive_exp / "export" / "onnx" / "export_verification.json").is_file()
    assert drive_best.read_bytes() == b"notebook-best-pt"


def test_acceptance_criteria_unchanged_and_rect_false_enforced(monkeypatch, tmp_path: Path):
    """Verify acceptance thresholds remain untouched and static ONNX parity enforces rect=False on non-square images."""
    default_cfg = export_fire_smoke.ExportConfig(weights="w.pt", data="d.yaml", output_dir="out")
    assert default_cfg.parity_rect is False
    assert default_cfg.parity_conf == 0.25
    assert default_cfg.parity_iou == 0.60
    assert default_cfg.parity_max_det == 300
    assert default_cfg.parity_both_count == 12
    assert default_cfg.parity_smoke_only_count == 12
    assert default_cfg.parity_negative_count == 8
    assert default_cfg.match_iou_threshold == 0.95
    assert default_cfg.min_matched_rate == 0.98
    assert default_cfg.max_mean_conf_diff == 0.02
    assert default_cfg.allow_parity_failure is False

    nb = _load_export_notebook()
    cell2 = _cell_source(nb, 2)
    assert "PARITY_RECT = False" in cell2
    assert "MATCH_IOU_THRESHOLD = 0.95" in cell2
    assert "MIN_MATCHED_RATE = 0.98" in cell2
    assert "MAX_MEAN_CONF_DIFF = 0.02" in cell2

    # Non-square 16:9 (36x64) dataset
    ds_dir = tmp_path / "dfire_grouped"
    portable_yaml, _ = _create_mini_val_dataset(ds_dir, both=2, smoke_only=2, negative=2, image_hw=(36, 64))
    best_pt = tmp_path / "best.pt"
    best_pt.write_bytes(b"pt-weights")
    onnx_file = tmp_path / "fire_smoke_yolo26n_fp32_640.onnx"
    onnx_file.write_bytes(b"onnx-weights")

    # Reject parity_rect=True in ExportConfig and rect=True in run_pytorch_onnx_parity
    with pytest.raises(ValueError, match="parity_rect=False"):
        export_fire_smoke.validate_export_config(
            export_fire_smoke.ExportConfig(
                weights=str(best_pt),
                data=str(portable_yaml),
                output_dir=str(tmp_path / "out_bad"),
                parity_rect=True,
                parity_both_count=2,
                parity_smoke_only_count=2,
                parity_negative_count=2,
            )
        )
    with pytest.raises(ValueError, match="rect=False"):
        export_fire_smoke.run_pytorch_onnx_parity(best_pt, onnx_file, [], tmp_path / "out_bad2", rect=True)

    tracker = _install_mocked_export_stack(monkeypatch)
    val_insp = export_fire_smoke.inspect_split_categories(ds_dir / "images" / "val", ds_dir / "labels" / "val")
    sel = export_fire_smoke.select_parity_validation_samples(
        val_insp, both_count=2, smoke_only_count=2, negative_count=2
    )

    out_dir = tmp_path / "parity_non_square_ok"
    report = export_fire_smoke.run_pytorch_onnx_parity(
        best_pt,
        onnx_file,
        sel["selected_samples"],
        out_dir,
        imgsz=640,
        rect=False,
        conf=0.25,
        iou=0.60,
        max_det=300,
    )
    assert report["passed"] is True
    assert report["inference_settings"]["rect"] is False
    assert report["inference_settings"]["matching_algorithm"] == "hungarian_max_iou"
    assert len(tracker["predict_calls"]) == 12  # 6 images x (1 PyTorch + 1 ONNX)

    # Every PyTorch/ONNX pair must have received the exact same kwargs with rect=False
    for i in range(0, len(tracker["predict_calls"]), 2):
        pt_call = tracker["predict_calls"][i]
        ox_call = tracker["predict_calls"][i + 1]
        assert pt_call["is_onnx"] is False
        assert ox_call["is_onnx"] is True
        assert pt_call["kwargs"]["rect"] is False
        assert pt_call["kwargs"] == ox_call["kwargs"]

    for row in report["per_image"]:
        assert row["image_dimensions"] == {"height": 36, "width": 64}


def test_hungarian_maximum_iou_matching_beats_suboptimal_greedy():
    """Verify optimal bipartite matching maximizes valid matches and total IoU where greedy fails."""
    # Case A: Greedy picks (P0, O0) [IoU=0.98], leaving P1 & O1 unmatched [IoU=0.9412 < 0.95] -> 1 match (50%).
    # Optimal assignment picks (P0, O1) [IoU=0.96] and (P1, O0) [IoU=0.96] -> 2 matches (100%, total IoU=1.92).
    pt_case_a = [
        {"class_id": 0, "class_name": "fire", "confidence": 0.90, "bbox": [0.0, 0.0, 100.0, 100.0]},
        {"class_id": 0, "class_name": "fire", "confidence": 0.88, "bbox": [0.0, 0.0, 96.0, 98.0]},
    ]
    onnx_case_a = [
        {"class_id": 0, "class_name": "fire", "confidence": 0.89, "bbox": [0.0, 0.0, 100.0, 98.0]},
        {"class_id": 0, "class_name": "fire", "confidence": 0.87, "bbox": [0.0, 0.0, 100.0, 96.0]},
    ]
    res_a = export_fire_smoke.match_image_detections(pt_case_a, onnx_case_a, iou_threshold=0.95)
    assert res_a["matching_algorithm"] == "hungarian_max_iou"
    assert len(res_a["matches"]) == 2
    assert len(res_a["missing_in_onnx"]) == 0
    assert len(res_a["additional_in_onnx"]) == 0
    matched_pairs_a = [(m["pt_index"], m["onnx_index"]) for m in res_a["matches"]]
    assert matched_pairs_a == [(0, 1), (1, 0)]

    # Case B: Equal cardinality (2 matches), but greedy picks (P0, O0)=0.9900 + (P1, O1)=0.9600 -> sum=1.9500,
    # while optimal assignment picks (P0, O1)=0.9850 + (P1, O0)=0.984848 -> sum=1.969848 > 1.9500.
    pt_case_b = [
        {"class_id": 1, "class_name": "smoke", "confidence": 0.85, "bbox": [0.0, 0.0, 100.0, 100.0]},
        {"class_id": 1, "class_name": "smoke", "confidence": 0.82, "bbox": [2.5, 0.0, 100.0, 100.0]},
    ]
    onnx_case_b = [
        {"class_id": 1, "class_name": "smoke", "confidence": 0.85, "bbox": [1.0, 0.0, 100.0, 100.0]},
        {"class_id": 1, "class_name": "smoke", "confidence": 0.82, "bbox": [0.0, 0.0, 98.5, 100.0]},
    ]
    res_b = export_fire_smoke.match_image_detections(pt_case_b, onnx_case_b, iou_threshold=0.95)
    assert len(res_b["matches"]) == 2
    matched_pairs_b = [(m["pt_index"], m["onnx_index"]) for m in res_b["matches"]]
    assert matched_pairs_b == [(0, 1), (1, 0)]
    assert sum(m["iou"] for m in res_b["matches"]) == pytest.approx(0.985 + (97.5 / 99.0), rel=1e-5)


def test_failed_parity_report_persistence_cell8_reload_and_cell9_gate(monkeypatch, tmp_path: Path):
    """Verify failed parity persists JSON/MD reports, Cell 8 reloads Drive script without re-export, and Cell 9 blocks."""
    import shutil

    nb = _load_export_notebook()
    drive_dir = tmp_path / "drive"
    local_dir = tmp_path / "content"
    raw_ds = tmp_path / "raw_ds"
    drive_scripts = drive_dir / "scripts" / "ai"
    local_scripts = local_dir / "vimas_scripts" / "ai"
    drive_scripts.mkdir(parents=True)
    local_scripts.mkdir(parents=True)

    # Populate DRIVE_SCRIPTS_DIR with real VIMAS AI scripts, and seed LOCAL_SCRIPTS_DIR with an older marker
    for sname in ("export_fire_smoke.py", "evaluate_fire_smoke.py", "train_fire_smoke.py", "validate_dataset.py", "__init__.py"):
        src_p = SCRIPTS_AI_DIR / sname
        if src_p.is_file():
            shutil.copy2(src_p, drive_scripts / sname)
            shutil.copy2(src_p, local_scripts / sname)
    # Add a benign comment to DRIVE_SCRIPTS_DIR/export_fire_smoke.py so we can prove Cell 8 re-stages & reloads it
    updated_text = (drive_scripts / "export_fire_smoke.py").read_text(encoding="utf-8") + "\n# RELOADED_FROM_DRIVE_MARKER = True\n"
    (drive_scripts / "export_fire_smoke.py").write_text(updated_text, encoding="utf-8")

    _, split_counts = _create_mini_val_dataset(raw_ds, both=2, smoke_only=2, negative=2, image_hw=(36, 64))
    bundle_zip = drive_dir / "dfire_grouped_colab.zip"
    with zipfile.ZipFile(bundle_zip, "w", compression=zipfile.ZIP_STORED) as zf:
        for f in sorted(raw_ds.rglob("*")):
            if f.is_file():
                zf.write(f, arcname=f.relative_to(raw_ds).as_posix())
    bundle_sha = hashlib.sha256(bundle_zip.read_bytes()).hexdigest()
    sha_file = drive_dir / "dfire_grouped_colab.zip.sha256"
    sha_file.write_text(f"{bundle_sha}  dfire_grouped_colab.zip\n", encoding="utf-8")

    drive_exp = drive_dir / "runs" / "fire_smoke" / EXPERIMENT_NAME
    (drive_exp / "weights").mkdir(parents=True)
    drive_best = drive_exp / "weights" / "best.pt"
    drive_best.write_bytes(b"notebook-best-pt")
    best_sha = _sha256_bytes(b"notebook-best-pt")

    monkeypatch.setattr(
        shutil,
        "disk_usage",
        lambda _p: shutil._ntuple_diskusage(100 * 1024**3, 50 * 1024**3, 50 * 1024**3),
    )
    monkeypatch.chdir(local_dir)

    # First simulate a parity failure (ONNX drops smoke box on 'both' images -> matched=6/8 = 0.75 < 0.98)
    tracker_fail = _install_mocked_export_stack(monkeypatch, drop_onnx_box_on_both=True)

    ns = {
        "EXPERIMENT_NAME": EXPERIMENT_NAME,
        "TOTAL_TRAINED_EPOCHS": 100,
        "BEST_VALIDATION_EPOCH": 82,
        "DRIVE_EXP_DIR": drive_exp,
        "DRIVE_BEST_PT": drive_best,
        "DRIVE_ONNX_EXPORT_DIR": drive_exp / "export" / "onnx",
        "DRIVE_SCRIPTS_DIR": drive_scripts,
        "BUNDLE_ZIP": bundle_zip,
        "BUNDLE_SHA256_FILE": sha_file,
        "EXPECTED_MODEL_SHA256": best_sha,
        "EXPECTED_BUNDLE_SHA256": bundle_sha,
        "EXPECTED_CLASSES": {0: "fire", 1: "smoke"},
        "EXPECTED_SPLIT_COUNTS": split_counts,
        "EXPECTED_TOTAL_IMAGES": sum(split_counts.values()),
        "EXPECTED_VAL_CATEGORIES": {"both": 2, "smoke_only": 2, "negative": 2, "fire_only": 0, "total": 6},
        "LOCAL_SCRIPTS_DIR": local_scripts,
        "LOCAL_MODEL_DIR": local_dir / "export_weights",
        "LOCAL_MODEL_PATH": local_dir / "export_weights" / "best.pt",
        "LOCAL_DATASET_DIR": local_dir / "dfire_grouped",
        "EXTRACTION_MARKER_PATH": local_dir / "dfire_grouped.extraction_complete.json",
        "RUNTIME_DATA_YAML_PATH": local_dir / "vimas_fire_smoke_export_runtime.yaml",
        "LOCAL_BUNDLE_COPY_DIR": local_dir / "tmp_bundle",
        "CLEANUP_LOCAL_ZIP_AFTER_EXTRACT": True,
        "LOCAL_EXPORT_DIR": local_dir / "runs" / "fire_smoke_export" / EXPERIMENT_NAME / "onnx",
        "ONNX_FILENAME": "fire_smoke_yolo26n_fp32_640.onnx",
        "LOCAL_ONNX_PATH": local_dir / "runs" / "fire_smoke_export" / EXPERIMENT_NAME / "onnx" / "fire_smoke_yolo26n_fp32_640.onnx",
        "OVERWRITE_EXISTING_EXPORT": False,
        "EXPORT_FORMAT": "onnx",
        "IMGSZ": 640,
        "EXPORT_BATCH": 1,
        "DYNAMIC": False,
        "SIMPLIFY": True,
        "OPSET": None,
        "EXPORT_DEVICE": "0",
        "PARITY_BOTH_COUNT": 2,
        "PARITY_SMOKE_ONLY_COUNT": 2,
        "PARITY_NEGATIVE_COUNT": 2,
        "PARITY_PREVIEW_COUNT": 2,
        "PARITY_RECT": False,
        "PARITY_CONF": 0.25,
        "PARITY_IOU": 0.60,
        "PARITY_MAX_DET": 300,
        "MATCH_IOU_THRESHOLD": 0.95,
        "MIN_MATCHED_RATE": 0.98,
        "MAX_MEAN_CONF_DIFF": 0.02,
    }

    for cell_idx in (4, 5, 6, 7):
        exec(compile(_cell_source(nb, cell_idx), f"export_cell_{cell_idx}", "exec"), ns)
    assert len(tracker_fail["export_calls"]) == 1

    # Cell 8 fails parity, persists JSON + Markdown reports, and reports per-image mismatches + report path
    with pytest.raises(Exception) as exc_info:
        exec(compile(_cell_source(nb, 8), "export_cell_8", "exec"), ns)
    err_msg = str(exc_info.value)
    assert "prediction_parity.json" in err_msg
    assert "prediction_parity_report.md" in err_msg
    assert "val_both_000.jpg" in err_msg
    assert "unmatched_pt=1" in err_msg

    # Updated script from DRIVE_SCRIPTS_DIR was re-staged into LOCAL_SCRIPTS_DIR
    assert "RELOADED_FROM_DRIVE_MARKER = True" in (local_scripts / "export_fire_smoke.py").read_text(encoding="utf-8")

    # Reports exist on disk even after failure
    parity_json_path = ns["LOCAL_EXPORT_DIR"] / "prediction_parity.json"
    parity_md_path = ns["LOCAL_EXPORT_DIR"] / "prediction_parity_report.md"
    assert parity_json_path.is_file()
    assert parity_md_path.is_file()
    failed_payload = json.loads(parity_json_path.read_text(encoding="utf-8"))
    assert failed_payload["passed"] is False
    assert failed_payload["mismatched_images_count"] == 2
    both_row = next(r for r in failed_payload["per_image"] if r["image_name"] == "val_both_000.jpg")
    assert both_row["pt_count"] == 2
    assert both_row["onnx_count"] == 1
    assert both_row["matched_count"] == 1
    assert len(both_row["unmatched_pt_detections"]) == 1
    assert "## Per-Image Mismatch Details" in parity_md_path.read_text(encoding="utf-8")

    # PARITY_REPORT remains None, and Cell 9 strictly refuses to export verification receipt
    assert ns["PARITY_REPORT"] is None
    with pytest.raises(RuntimeError, match="Refusing to export verification receipt"):
        exec(compile(_cell_source(nb, 9), "export_cell_9", "exec"), ns)
    assert not (ns["DRIVE_ONNX_EXPORT_DIR"] / "export_verification.json").exists()

    # Even if someone forged in-memory PARITY_REPORT={'passed': True}, disk prediction_parity.json blocks Cell 9
    ns["PARITY_REPORT"] = {"passed": True}
    with pytest.raises(RuntimeError, match="records passed=False"):
        exec(compile(_cell_source(nb, 9), "export_cell_9", "exec"), ns)
    assert not (ns["DRIVE_ONNX_EXPORT_DIR"] / "export_verification.json").exists()

    # Now fix parity and rerun Cell 8 directly WITHOUT re-running Cell 6 ONNX export
    tracker_pass = _install_mocked_export_stack(monkeypatch, drop_onnx_box_on_both=False)
    exec(compile(_cell_source(nb, 8), "export_cell_8_rerun", "exec"), ns)
    assert len(tracker_pass["export_calls"]) == 0  # ONNX export was NOT repeated
    assert ns["PARITY_REPORT"]["passed"] is True

    # Cell 9 now succeeds and writes verified export receipt
    exec(compile(_cell_source(nb, 9), "export_cell_9_after_pass", "exec"), ns)
    assert (ns["DRIVE_ONNX_EXPORT_DIR"] / "export_verification.json").is_file()
