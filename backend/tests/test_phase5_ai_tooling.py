"""Phase 5 automated tests for dataset prep/validation, training config, evaluation,
optional ONNX loading, benchmarking, temporal validation, and optional real weights.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
import sys
import types

import cv2
import numpy as np
import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS_AI_DIR = REPO_ROOT / "scripts" / "ai"
if str(SCRIPTS_AI_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_AI_DIR))

import benchmark_detection  # noqa: E402
import evaluate_fire_smoke  # noqa: E402
import export_fire_smoke  # noqa: E402
import package_training_bundle  # noqa: E402
import prepare_dfire  # noqa: E402
import remediate_dfire_leakage  # noqa: E402
import train_fire_smoke  # noqa: E402
import validate_dataset  # noqa: E402
import validate_temporal  # noqa: E402

from app.services.ai import (  # noqa: E402
    FireSmokeDetector,
    ModelDependencyError,
    YOLODetectionModel,
)

FIRE_SMOKE_WEIGHTS = REPO_ROOT / "models" / "weights" / "fire_smoke.pt"
GENERAL_WEIGHTS = REPO_ROOT / "models" / "weights" / "yolo26n.pt"
HAS_ULTRALYTICS = importlib.util.find_spec("ultralytics") is not None


def _write_dummy_image(path: Path, color: tuple[int, int, int] = (10, 20, 30)) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    img = np.full((64, 64, 3), color, dtype=np.uint8)
    cv2.imwrite(str(path), img)


def test_dataset_validation_detects_all_issue_types_and_breakdown(tmp_path: Path):
    ds = tmp_path / "ds"
    (ds / "images" / "train").mkdir(parents=True)
    (ds / "labels" / "train").mkdir(parents=True)
    (ds / "data.yaml").write_text(yaml.safe_dump({"nc": 2, "names": {0: "fire", 1: "smoke"}}))

    # 1. fire only
    _write_dummy_image(ds / "images" / "train" / "img_fire.jpg", (0, 0, 200))
    (ds / "labels" / "train" / "img_fire.txt").write_text("0 0.5 0.5 0.2 0.2\n")

    # 2. smoke only
    _write_dummy_image(ds / "images" / "train" / "img_smoke.jpg", (120, 120, 120))
    (ds / "labels" / "train" / "img_smoke.txt").write_text("1 0.4 0.4 0.3 0.3\n")

    # 3. both fire and smoke
    _write_dummy_image(ds / "images" / "train" / "img_both.jpg", (50, 80, 180))
    (ds / "labels" / "train" / "img_both.txt").write_text("0 0.3 0.3 0.2 0.2\n1 0.7 0.7 0.2 0.2\n")

    # 4. negative (empty label)
    _write_dummy_image(ds / "images" / "train" / "img_neg.jpg", (200, 200, 200))
    (ds / "labels" / "train" / "img_neg.txt").write_text("")

    # 5. duplicate image of img_neg + missing label
    _write_dummy_image(ds / "images" / "train" / "img_neg_dup.jpg", (200, 200, 200))

    # 6. orphan label (missing image)
    (ds / "labels" / "train" / "orphan.txt").write_text("0 0.5 0.5 0.1 0.1\n")

    # 7. invalid annotation + out-of-bounds bbox + unknown class ID
    _write_dummy_image(ds / "images" / "train" / "img_bad.jpg", (1, 2, 3))
    (ds / "labels" / "train" / "img_bad.txt").write_text(
        "0 0.5 0.5\n"          # invalid column count
        "9 0.5 0.5 0.2 0.2\n"  # unknown class ID
        "0 0.95 0.5 0.5 0.2\n" # box overflows image edge
    )

    report = validate_dataset.validate_yolo_dataset(ds)
    assert report.has_errors is True
    assert report.missing_images == ["labels/train/orphan.txt"]
    assert report.missing_labels == ["images/train/img_neg_dup.jpg"]
    assert report.empty_label_files == ["labels/train/img_neg.txt"]
    assert len(report.invalid_annotations) == 1
    assert len(report.unknown_class_ids) == 1
    assert len(report.invalid_bboxes) == 1
    assert len(report.duplicate_images) == 1
    assert report.image_breakdown["fire_only"] == 2  # img_fire + img_bad (which has class 0)
    assert report.image_breakdown["smoke_only"] == 1
    assert report.image_breakdown["both"] == 1
    assert report.image_breakdown["negative"] == 1
    assert report.class_distribution == {"fire": 3, "smoke": 2}


def test_prepare_dfire_remaps_swapped_classes_and_prevents_sequence_leakage(tmp_path: Path):
    raw = tmp_path / "raw_dfire"
    out = tmp_path / "prepared_dfire"
    hn = tmp_path / "hard_negatives"
    (raw / "images").mkdir(parents=True)
    (raw / "labels").mkdir(parents=True)
    hn.mkdir(parents=True)

    # Deliberately swapped source IDs: 0=Smoke, 1=Fire
    (raw / "data.yaml").write_text(yaml.safe_dump({"nc": 2, "names": {0: "Smoke", 1: "Fire"}}))

    # Create 4 sequences with 3 frames each -> frames from same sequence must stay in same split
    for seq_idx in range(4):
        for frame_idx in range(3):
            stem = f"AoF{seq_idx:03d}_{frame_idx:04d}"
            _write_dummy_image(raw / "images" / f"{stem}.jpg", (seq_idx * 30, frame_idx * 40, 100))
            # Label with source ID 0 (Smoke) and 1 (Fire)
            (raw / "labels" / f"{stem}.txt").write_text("0 0.5 0.5 0.2 0.2\n1 0.2 0.2 0.1 0.1\n")

    _write_dummy_image(hn / "steam_01.jpg", (240, 240, 240))

    meta = prepare_dfire.prepare_dfire_dataset(
        raw,
        out,
        train_ratio=0.5,
        val_ratio=0.25,
        test_ratio=0.25,
        seed=42,
        hard_negatives_dir=hn,
        hard_negatives_split="test",
    )

    assert meta["canonical_classes"] == {0: "fire", 1: "smoke"}
    assert meta["validation"]["has_errors"] is False
    assert meta["hard_negatives_added"] == 1

    # Verify remapped label content: source 0 (Smoke) -> 1, source 1 (Fire) -> 0
    sample_lbl = next((out / "labels").rglob("AoF000_0000.txt"))
    lines = sample_lbl.read_text().splitlines()
    assert lines[0].startswith("1 ")
    assert lines[1].startswith("0 ")

    # Verify hard negative has empty label file in test split
    hn_lbl = out / "labels" / "test" / "hardneg_steam_01.txt"
    assert hn_lbl.is_file()
    assert hn_lbl.read_text() == ""

    # Verify no sequence appears in more than one split
    seq_splits: dict[str, set[str]] = {}
    for img_file in (out / "images").rglob("AoF*.jpg"):
        split = img_file.relative_to(out / "images").parts[0]
        seq = img_file.stem.split("_")[0]
        seq_splits.setdefault(seq, set()).add(split)
    assert all(len(splits) == 1 for splits in seq_splits.values())


def test_training_config_dry_run_and_safety_guards(tmp_path: Path):
    data_yaml = tmp_path / "data.yaml"
    data_yaml.write_text(yaml.safe_dump({"nc": 2, "names": {0: "fire", 1: "smoke"}}))

    # Refuses large CPU training without --allow-cpu-training
    with pytest.raises(RuntimeError, match="CPU"):
        train_fire_smoke.run_training(
            train_fire_smoke.TrainingConfig(data=str(data_yaml), epochs=20, device="cpu"),
            dry_run=True,
        )

    # Refuses overwriting yolo26n.pt
    with pytest.raises(ValueError, match="yolo26n.pt"):
        train_fire_smoke.run_training(
            train_fire_smoke.TrainingConfig(
                data=str(data_yaml),
                epochs=5,
                device="0",
                deploy_to=str(REPO_ROOT / "models" / "weights" / "yolo26n.pt"),
            ),
            dry_run=True,
        )

    # Valid dry run with GPU auto-batch (-1) writes config + summary
    proj = tmp_path / "runs"
    res = train_fire_smoke.run_training(
        train_fire_smoke.TrainingConfig(
            data=str(data_yaml),
            epochs=100,
            batch=-1,
            patience=25,
            device="0",
            project=str(proj),
            name="exp1",
        ),
        dry_run=True,
    )
    assert res["status"] == "dry_run_ok"
    assert res["config"]["batch"] == -1
    assert (proj / "exp1" / "train_config.json").is_file()
    assert (proj / "exp1" / "training_summary.json").is_file()

    # Invalid batch (0 or -2) is rejected
    with pytest.raises(ValueError, match="batch"):
        train_fire_smoke.validate_training_config(
            train_fire_smoke.TrainingConfig(data=str(data_yaml), batch=0, device="0")
        )


def test_portable_bundle_and_colab_notebook_structure(tmp_path: Path):
    import json
    import zipfile

    ds = tmp_path / "ds_prep"
    (ds / "images" / "train").mkdir(parents=True)
    (ds / "labels" / "train").mkdir(parents=True)
    _write_dummy_image(ds / "images" / "train" / "sample.jpg")
    (ds / "labels" / "train" / "sample.txt").write_text("0 0.5 0.5 0.2 0.2\n")
    (ds / "data.yaml").write_text(
        yaml.safe_dump({"path": str(ds), "train": "images/train", "val": "images/train", "nc": 2, "names": {0: "fire", 1: "smoke"}})
    )

    out_zip = tmp_path / "bundle.zip"
    manifest = package_training_bundle.create_portable_bundle(ds, out_zip)
    assert out_zip.is_file()
    assert (tmp_path / "bundle.zip.sha256").is_file()
    assert (tmp_path / "bundle.manifest.json").is_file()
    assert manifest["portable_data_yaml_path"] == "."

    with zipfile.ZipFile(out_zip) as zf:
        bundled_yaml = yaml.safe_load(zf.read("data.yaml").decode("utf-8"))
        assert bundled_yaml["path"] == "."
        assert bundled_yaml["names"] == {0: "fire", 1: "smoke"}

    nb_path = REPO_ROOT / "notebooks" / "colab_fire_smoke_training.ipynb"
    assert nb_path.is_file()
    nb = json.loads(nb_path.read_text(encoding="utf-8"))
    assert nb["nbformat"] == 4
    assert len(nb["cells"]) >= 8


def test_leakage_remediation_groups_consecutive_and_visual_matches(tmp_path: Path):
    src = tmp_path / "dfire_prep"
    out = tmp_path / "dfire_grp"
    for sp in ("train", "val", "test"):
        (src / "images" / sp).mkdir(parents=True)
        (src / "labels" / sp).mkdir(parents=True)

    # Identical visual scene placed in train and test -> must end up in the same new split
    _write_dummy_image(src / "images" / "train" / "AoF0001.jpg", (10, 40, 200))
    (src / "labels" / "train" / "AoF0001.txt").write_text("0 0.5 0.5 0.2 0.2\n")
    _write_dummy_image(src / "images" / "test" / "AoF0002.jpg", (11, 41, 201))
    (src / "labels" / "test" / "AoF0002.txt").write_text("0 0.5 0.5 0.2 0.2\n")

    # Distinct unrelated scenes
    for idx in range(6):
        sp = ("train", "val", "test")[idx % 3]
        _write_dummy_image(src / "images" / sp / f"WEB{idx:04d}.jpg", (idx * 35, 255 - idx * 30, 80))
        (src / "labels" / sp / f"WEB{idx:04d}.txt").write_text("1 0.4 0.4 0.3 0.3\n" if idx % 2 == 0 else "")

    rep = remediate_dfire_leakage.remediate_leakage(src, out, seed=42)
    assert rep["cross_split_verified_groups"] == 0
    assert rep["validation"]["has_errors"] is False

    # Verify AoF0001.jpg and AoF0002.jpg landed in the same new_split
    import json
    prov = json.loads((out / "provenance_manifest.json").read_text())
    by_name = {row["filename"]: row for row in prov}
    assert by_name["AoF0001.jpg"]["new_split"] == by_name["AoF0002.jpg"]["new_split"]
    assert by_name["AoF0001.jpg"]["group_id"] == by_name["AoF0002.jpg"]["group_id"]


def test_evaluation_metrics_confusion_matrix_and_train_split_guard(tmp_path: Path):
    records = [
        {
            "image": "fire_night_01.jpg",
            "ground_truth": [{"class_name": "fire", "bbox": (0.1, 0.1, 0.4, 0.4)}],
            "predictions": [{"class_name": "fire", "confidence": 0.9, "bbox": (0.1, 0.1, 0.4, 0.4)}],
            "tags": ["night"],
        },
        {
            "image": "smoke_outdoor_01.jpg",
            "ground_truth": [{"class_name": "smoke", "bbox": (0.2, 0.2, 0.6, 0.6)}],
            "predictions": [],
            "tags": ["outdoor"],
        },
        {
            "image": "hardneg_steam.jpg",
            "ground_truth": [],
            "predictions": [{"class_name": "smoke", "confidence": 0.6, "bbox": (0.3, 0.3, 0.5, 0.5)}],
            "tags": ["hardneg"],
        },
    ]

    report = evaluate_fire_smoke.evaluate_predictions(records, iou_threshold=0.50)
    assert report["images_evaluated"] == 3
    assert report["per_class"]["fire"]["precision"] == 1.0
    assert report["per_class"]["fire"]["recall"] == 1.0
    assert report["per_class"]["smoke"]["fp"] == 1
    assert report["per_class"]["smoke"]["fn"] == 1
    assert len(report["false_positives_sample"]) == 1
    assert len(report["false_negatives_sample"]) == 1
    assert report["subgroups"]["hardneg"]["negative_images_with_false_alarms"] == 1

    with pytest.raises(ValueError, match="train"):
        evaluate_fire_smoke.evaluate_model_on_dataset(
            tmp_path / "fake.pt",
            tmp_path,
            split="train",
        )


def test_optional_onnx_loading_missing_runtime_and_static_imgsz(monkeypatch, tmp_path: Path):
    onnx_file = tmp_path / "fire_smoke.onnx"
    onnx_file.write_bytes(b"fake-onnx")

    # 1. Missing onnxruntime raises ModelDependencyError cleanly
    monkeypatch.setitem(sys.modules, "onnxruntime", None)
    detector = FireSmokeDetector(onnx_file)
    with pytest.raises(ModelDependencyError, match="onnxruntime"):
        detector.load()

    # 2. Mocked onnxruntime + ultralytics detects static 416x416 input shape
    class _FakeInput:
        name = "images"
        shape = [1, 3, 416, 416]

    class _FakeSession:
        def __init__(self, path, providers=None):
            self.path = path

        def get_inputs(self):
            return [_FakeInput()]

    fake_ort = types.ModuleType("onnxruntime")
    fake_ort.InferenceSession = _FakeSession
    monkeypatch.setitem(sys.modules, "onnxruntime", fake_ort)

    class _FakeYOLO:
        names = {0: "fire", 1: "smoke"}

        def predict(self, **kwargs):
            return []

    fake_ultra = types.ModuleType("ultralytics")
    fake_ultra.YOLO = lambda path, task=None: _FakeYOLO()
    monkeypatch.setitem(sys.modules, "ultralytics", fake_ultra)

    detector2 = FireSmokeDetector(onnx_file, image_size=640)
    detector2.load()
    assert detector2.static_image_size == 416
    assert detector2.image_size == 416
    assert detector2.predict_frame(np.zeros((100, 100, 3), dtype=np.uint8)) == []

    # Direct YOLODetectionModel rejects mismatched explicit image_size on static ONNX
    yolo = YOLODetectionModel(str(onnx_file))
    yolo.load()
    with pytest.raises(ValueError, match="Static ONNX model requires image_size=416"):
        yolo.predict(np.zeros((100, 100, 3), dtype=np.uint8), image_size=640)

    # export_to_onnx refuses yolo26n.pt
    if GENERAL_WEIGHTS.is_file():
        with pytest.raises(ValueError, match="yolo26n.pt"):
            export_fire_smoke.export_to_onnx(GENERAL_WEIGHTS)


def test_benchmark_and_temporal_validation_utilities():
    frames = [np.zeros((64, 64, 3), dtype=np.uint8) for _ in range(5)]
    summary = benchmark_detection.run_benchmark_loop(
        frames,
        lambda f, i: [],
        load_time_ms=12.5,
        warmup_frames=1,
        cameras=2,
        max_seconds=5.0,
    )
    assert summary["cameras_simulated"] == 2
    assert summary["frames_processed"] == 10
    assert summary["avg_latency_ms"] >= 0.0
    assert summary["p95_latency_ms"] >= summary["median_latency_ms"]
    assert summary["ram_rss_mb"] > 0.0

    # Temporal validation: 1 isolated single-frame spike + 1 sustained 3-frame detection
    seq = [
        [],
        [{"class_name": "smoke"}],  # isolated flicker (filtered out when min_consecutive=2)
        [],
        [{"class_name": "fire"}],
        [{"class_name": "fire"}],
        [{"class_name": "fire"}],
    ]
    t_res = validate_temporal.analyze_temporal_sequence(
        seq,
        fps=1.0,
        min_consecutive=2,
        is_negative_video=True,
    )
    assert t_res["raw_trigger_events"] == 2
    assert t_res["filtered_trigger_events"] == 1
    assert t_res["flicker_transitions"] == 3
    assert t_res["first_detection_frame"] == 1
    assert t_res["first_filtered_trigger_frame"] == 4
    assert t_res["operator_verification_required"] is True


@pytest.mark.skipif(
    not (FIRE_SMOKE_WEIGHTS.is_file() and HAS_ULTRALYTICS),
    reason="Real fire_smoke.pt weights or ultralytics runtime not available",
)
def test_real_fire_smoke_model_loads_and_runs_with_general_model():
    general = YOLODetectionModel(str(GENERAL_WEIGHTS), device="cpu")
    fire_smoke = FireSmokeDetector(FIRE_SMOKE_WEIGHTS, device="cpu")
    general.load()
    fire_smoke.load()
    try:
        frame = np.zeros((320, 320, 3), dtype=np.uint8)
        _ = general.predict(frame)
        dets = fire_smoke.predict_frame(frame)
        assert isinstance(dets, list)
    finally:
        general.unload()
        fire_smoke.unload()
