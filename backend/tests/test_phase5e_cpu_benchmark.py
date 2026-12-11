"""Automated tests for VIMAS Phase 5E Fire & Smoke FP32 ONNX CPU benchmarking CLI."""

from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path
import sys
import types

import cv2
import numpy as np
import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS_AI_DIR = REPO_ROOT / "scripts" / "ai"
if str(SCRIPTS_AI_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_AI_DIR))

import benchmark_fire_smoke_cpu as bench  # noqa: E402


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _create_grouped_val_dataset(
    root_dir: Path,
    *,
    both: int = 4,
    smoke_only: int = 4,
    negative: int = 4,
    fire_only: int = 0,
    image_hw: tuple[int, int] = (36, 64),
) -> Path:
    img_h, img_w = image_hw
    for sp in ("train", "val", "test"):
        (root_dir / "images" / sp).mkdir(parents=True, exist_ok=True)
        (root_dir / "labels" / sp).mkdir(parents=True, exist_ok=True)

    # Seed train/test so we also verify they are never touched
    for sp in ("train", "test"):
        img = np.full((img_h, img_w, 3), 50, dtype=np.uint8)
        cv2.imwrite(str(root_dir / "images" / sp / f"{sp}_000.jpg"), img)
        (root_dir / "labels" / sp / f"{sp}_000.txt").write_text("0 0.5 0.5 0.2 0.2\n", encoding="utf-8")

    specs = [
        ("both", both, "0 0.3 0.3 0.2 0.2\n1 0.7 0.7 0.2 0.2\n"),
        ("smoke_only", smoke_only, "1 0.4 0.4 0.3 0.3\n"),
        ("negative", negative, ""),
        ("fire_only", fire_only, "0 0.5 0.5 0.2 0.2\n"),
    ]
    idx = 0
    for cat, n, label_txt in specs:
        for i in range(n):
            idx += 1
            # Vary aspect ratios slightly on alternate images to test aspect_ratio_summary
            cur_h, cur_w = (img_h, img_w) if i % 2 == 0 else (48, 64)
            img = np.full((cur_h, cur_w, 3), (idx * 23 % 255, idx * 59 % 255, idx * 97 % 255), dtype=np.uint8)
            stem = f"val_{cat}_{i:03d}"
            cv2.imwrite(str(root_dir / "images" / "val" / f"{stem}.jpg"), img)
            (root_dir / "labels" / "val" / f"{stem}.txt").write_text(label_txt, encoding="utf-8")
    return root_dir


def _install_fake_ort(
    monkeypatch,
    *,
    available_providers: list[str] | None = None,
    active_providers: list[str] | None = None,
    input_shape: list | None = None,
    input_type: str = "tensor(float)",
    nan_output: bool = False,
    names_meta: str = "{0: 'fire', 1: 'smoke'}",
):
    avail = ["CPUExecutionProvider"] if available_providers is None else list(available_providers)
    active = ["CPUExecutionProvider"] if active_providers is None else list(active_providers)
    in_shape = [1, 3, 640, 640] if input_shape is None else list(input_shape)
    sessions_created: list[dict] = []

    fake_ort = types.ModuleType("onnxruntime")
    fake_ort.__version__ = "1.20.1"
    fake_ort.get_available_providers = lambda: list(avail)
    fake_ort.ExecutionMode = types.SimpleNamespace(ORT_SEQUENTIAL=0, ORT_PARALLEL=1)
    fake_ort.GraphOptimizationLevel = types.SimpleNamespace(ORT_ENABLE_ALL=99)

    class _SessionOptions:
        def __init__(self) -> None:
            self.intra_op_num_threads = 0
            self.inter_op_num_threads = 0
            self.execution_mode = 0
            self.graph_optimization_level = 99

    class _InferenceSession:
        def __init__(self, path: str, sess_options=None, providers=None) -> None:
            self.path = path
            self.sess_options = sess_options
            self._providers = list(active)
            sessions_created.append(
                {
                    "path": path,
                    "requested_providers": list(providers or []),
                    "intra_threads": getattr(sess_options, "intra_op_num_threads", None),
                    "inter_threads": getattr(sess_options, "inter_op_num_threads", None),
                }
            )

        def get_providers(self):
            return list(self._providers)

        def get_inputs(self):
            return [types.SimpleNamespace(name="images", shape=list(in_shape), type=input_type)]

        def get_outputs(self):
            return [types.SimpleNamespace(name="output0", shape=[1, 300, 6], type="tensor(float)")]

        def get_modelmeta(self):
            return types.SimpleNamespace(custom_metadata_map={"names": names_meta})

        def run(self, _output_names, feed):
            assert "images" in feed
            out = np.zeros((1, 300, 6), dtype=np.float32)
            # Populate two synthetic detections [x1, y1, x2, y2, conf, class_id] in 640x640 letterbox space
            out[0, 0] = [100.0, 180.0, 240.0, 320.0, 0.86, 0.0]
            out[0, 1] = [260.0, 160.0, 420.0, 360.0, 0.72, 1.0]
            if nan_output:
                out[0, 0, 0] = np.nan
            return [out]

    fake_ort.SessionOptions = _SessionOptions
    fake_ort.InferenceSession = _InferenceSession
    monkeypatch.setitem(sys.modules, "onnxruntime", fake_ort)
    return sessions_created


def test_onnx_preflight_missing_file_sha_mismatch_dims_and_provider_checks(monkeypatch, tmp_path: Path):
    _install_fake_ort(monkeypatch)

    # 1. Missing ONNX file
    with pytest.raises(FileNotFoundError, match="does not exist"):
        bench.verify_onnx_cpu_artifact(tmp_path / "missing.onnx")

    onnx_bytes = b"verified-phase5d-fp32-onnx-bytes"
    onnx_sha = _sha256_bytes(onnx_bytes)
    onnx_file = tmp_path / "fire_smoke_yolo26n_fp32_640.onnx"
    onnx_file.write_bytes(onnx_bytes)

    # 2. Checkpoint / ONNX SHA-256 mismatch & mandatory SHA-256 requirement
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        bench.verify_onnx_cpu_artifact(onnx_file, expected_sha256="f" * 64)
    with pytest.raises(ValueError, match="mandatory"):
        bench.verify_onnx_cpu_artifact(onnx_file, expected_sha256=None)
    with pytest.raises(ValueError, match="mandatory"):
        bench.verify_onnx_cpu_artifact(onnx_file, expected_sha256="")

    # 3. Refuse ONNX model located inside production models/weights/
    fake_prod_path = REPO_ROOT / "models" / "weights" / "yolo26n.pt"
    if fake_prod_path.is_file():
        with pytest.raises(ValueError, match="yolo26n.pt"):
            bench.verify_onnx_cpu_artifact(fake_prod_path, expected_sha256=None)

    # 4. Invalid ONNX input dimensions & dynamic shapes & non-FP32 input
    _install_fake_ort(monkeypatch, input_shape=[1, 3, 416, 416])
    with pytest.raises(ValueError, match="Expected static ONNX input shape"):
        bench.verify_onnx_cpu_artifact(onnx_file, expected_sha256=onnx_sha)

    _install_fake_ort(monkeypatch, input_shape=["batch", 3, 640, 640])
    with pytest.raises(ValueError, match="Expected static ONNX input shape"):
        bench.verify_onnx_cpu_artifact(onnx_file, expected_sha256=onnx_sha)

    _install_fake_ort(monkeypatch, input_type="tensor(float16)")
    with pytest.raises(ValueError, match="tensor\\(float\\)"):
        bench.verify_onnx_cpu_artifact(onnx_file, expected_sha256=onnx_sha)

    # 5. Non-finite output tensor rejected
    _install_fake_ort(monkeypatch, nan_output=True)
    with pytest.raises(ValueError, match="Non-finite"):
        bench.verify_onnx_cpu_artifact(onnx_file, expected_sha256=onnx_sha)

    # 6. Missing CPUExecutionProvider or silent CUDA selection rejected
    _install_fake_ort(monkeypatch, available_providers=["AzureExecutionProvider"])
    with pytest.raises(bench.BenchmarkPreflightError, match="CPUExecutionProvider is missing"):
        bench.verify_onnx_cpu_artifact(onnx_file, expected_sha256=onnx_sha)

    _install_fake_ort(
        monkeypatch,
        available_providers=["CUDAExecutionProvider", "CPUExecutionProvider"],
        active_providers=["CUDAExecutionProvider", "CPUExecutionProvider"],
    )
    with pytest.raises(bench.BenchmarkPreflightError, match="strictly \\['CPUExecutionProvider'\\]"):
        bench.verify_onnx_cpu_artifact(onnx_file, expected_sha256=onnx_sha)

    # 7. Valid CPUExecutionProvider-only static FP32 [1, 3, 640, 640] passes
    _install_fake_ort(monkeypatch)
    verified = bench.verify_onnx_cpu_artifact(onnx_file, expected_sha256=onnx_sha)
    assert verified["sha256"] == onnx_sha
    assert verified["input_shape"] == [1, 3, 640, 640]
    assert verified["active_providers"] == ["CPUExecutionProvider"]
    assert verified["finite_check_passed"] is True


def test_dataset_validation_and_deterministic_image_sampling(tmp_path: Path):
    # 1. Invalid dataset path
    with pytest.raises(FileNotFoundError, match="not found"):
        bench.select_benchmark_validation_samples(tmp_path / "nonexistent_ds")

    ds = _create_grouped_val_dataset(tmp_path / "dfire_grouped", both=5, smoke_only=5, negative=5, fire_only=0)

    # 2. Reject held-out test split and train split
    with pytest.raises(ValueError, match="val"):
        bench.select_benchmark_validation_samples(ds, split="test", both_count=2, smoke_only_count=2, negative_count=2)
    with pytest.raises(ValueError, match="val"):
        bench.select_benchmark_validation_samples(ds, split="train", both_count=2, smoke_only_count=2, negative_count=2)

    # 3. Deterministic sampling, aspect ratio recording, and 0 fire_only limitation note
    s1 = bench.select_benchmark_validation_samples(ds, both_count=3, smoke_only_count=3, negative_count=3)
    s2 = bench.select_benchmark_validation_samples(ds, both_count=3, smoke_only_count=3, negative_count=3)
    assert s1["selected_samples"] == s2["selected_samples"]
    assert s1["selected_counts"] == {"both": 3, "smoke_only": 3, "negative": 3, "fire_only": 0, "total": 9}
    assert s1["test_split_untouched"] is True
    assert any("0 standalone fire-only" in lim for lim in s1["limitations"])
    assert set(s1["aspect_ratio_summary"]["unique_resolutions"].keys()) == {"64x36", "64x48"}
    for item in s1["selected_samples"]:
        assert Path(item["image_path"]).is_file()
        assert item["width"] == 64
        assert item["height"] in {36, 48}
        assert item["aspect_ratio"] == round(item["width"] / item["height"], 4)


def test_thread_configuration_validation():
    # Simulate Intel Core i5-6300U (2 physical cores, 4 logical SMT threads)
    plan = bench.validate_and_plan_threads(
        [0, 1, 2, 2, 4, 8],
        physical_cores=2,
        logical_cores=4,
        allow_smt_threads=False,
    )
    assert plan["selected"] == [1, 2]
    skipped_map = {item["intra_op_threads"]: item["reason"] for item in plan["skipped"]}
    assert 0 in skipped_map and "< 1" in skipped_map[0]
    assert 2 in skipped_map and "Duplicate" in skipped_map[2]
    assert 4 in skipped_map and "physical CPU cores" in skipped_map[4]
    assert 8 in skipped_map and "logical CPU cores" in skipped_map[8]

    # Opt-in SMT allows 4 on 2C/4T, while still skipping 8 > 4 logical
    plan_smt = bench.validate_and_plan_threads(
        [1, 2, 4, 8],
        physical_cores=2,
        logical_cores=4,
        allow_smt_threads=True,
    )
    assert plan_smt["selected"] == [1, 2, 4]

    # All invalid -> raises ValueError
    with pytest.raises(ValueError, match="No valid intra-op thread"):
        bench.validate_and_plan_threads([8, 16], physical_cores=2, logical_cores=4)


def test_latency_percentiles_throughput_dispersion_and_memory_handling():
    # Deterministic 10-element latency vector: 10, 20, ..., 100 ms over 0.55 s wall clock
    lats = [float(i * 10) for i in range(1, 11)]
    stats = bench.compute_latency_statistics(lats, wall_duration_seconds=0.55)
    assert stats["images_measured"] == 10
    assert stats["mean_ms"] == pytest.approx(55.0)
    assert stats["median_ms"] == pytest.approx(55.0)
    assert stats["p90_ms"] == pytest.approx(float(np.percentile(lats, 90)), rel=1e-5)
    assert stats["p95_ms"] == pytest.approx(float(np.percentile(lats, 95)), rel=1e-5)
    assert stats["p99_ms"] == pytest.approx(float(np.percentile(lats, 99)), rel=1e-5)
    assert stats["min_ms"] == pytest.approx(10.0)
    assert stats["max_ms"] == pytest.approx(100.0)
    assert stats["throughput_images_per_sec"] == pytest.approx(10.0 / 0.55, rel=1e-4)

    with pytest.raises(ValueError, match="at least one"):
        bench.compute_latency_statistics([], wall_duration_seconds=1.0)
    with pytest.raises(ValueError, match="positive"):
        bench.compute_latency_statistics([10.0], wall_duration_seconds=0.0)

    # Multi-repetition dispersion summary
    rep1 = {
        "repetition": 1,
        "stats": bench.compute_latency_statistics([20.0, 30.0], wall_duration_seconds=0.05),
        "process_cpu_percent": 98.5,
        "system_cpu_percent": 52.0,
        "peak_rss_mb": 140.0,
        "per_image_latencies_ms": [20.0, 30.0],
    }
    rep2 = {
        "repetition": 2,
        "stats": bench.compute_latency_statistics([22.0, 32.0], wall_duration_seconds=0.054),
        "process_cpu_percent": 99.5,
        "system_cpu_percent": 54.0,
        "peak_rss_mb": 145.5,
        "per_image_latencies_ms": [22.0, 32.0],
    }
    agg = bench.summarize_repetitions([rep1, rep2])
    assert agg["repetitions_count"] == 2
    assert agg["pooled_stats"]["images_measured"] == 4
    assert agg["dispersion"]["rep_mean_min_ms"] == pytest.approx(25.0)
    assert agg["dispersion"]["rep_mean_max_ms"] == pytest.approx(27.0)
    assert agg["dispersion"]["rep_mean_std_ms"] == pytest.approx(1.0)
    assert agg["peak_process_rss_mb"] == pytest.approx(145.5)

    # Memory helpers return positive MiB values and respect sampled peaks
    cur_rss = bench.get_process_rss_mb()
    assert cur_rss > 1.0
    peak_rss = bench.get_process_peak_rss_mb(sampled_max_mb=cur_rss + 250.0)
    assert peak_rss >= cur_rss + 250.0


def test_end_to_end_benchmark_report_and_sha256_manifest_generation(monkeypatch, tmp_path: Path):
    sessions_created = _install_fake_ort(monkeypatch)
    # Force ultralytics absent so we also verify honest VIMAS interface limitation reporting
    monkeypatch.setitem(sys.modules, "ultralytics", None)

    ds = _create_grouped_val_dataset(tmp_path / "dfire_grouped", both=3, smoke_only=3, negative=3)
    onnx_bytes = b"phase5e-verified-static-onnx-graph"
    onnx_sha = _sha256_bytes(onnx_bytes)
    onnx_path = tmp_path / "fire_smoke_yolo26n_fp32_640.onnx"
    onnx_path.write_bytes(onnx_bytes)
    out_dir = tmp_path / "bench_out" / "run_001"

    # Refuse writing benchmark outputs inside models/
    with pytest.raises(bench.BenchmarkPreflightError, match="models directory"):
        bench.run_cpu_benchmark(
            bench.BenchmarkConfig(
                onnx_model=str(onnx_path),
                dataset_dir=str(ds),
                output_dir=str(REPO_ROOT / "models" / "weights" / "bad_out"),
                expected_sha256=onnx_sha,
                both_count=2,
                smoke_only_count=2,
                negative_count=2,
            )
        )

    cfg = bench.BenchmarkConfig(
        onnx_model=str(onnx_path),
        dataset_dir=str(ds),
        output_dir=str(out_dir),
        expected_sha256=onnx_sha,
        intra_threads=(1, 2, 4),
        inter_threads=1,
        both_count=2,
        smoke_only_count=2,
        negative_count=2,
        warmup_iterations=2,
        repetitions=2,
    )

    # Dry-run verifies everything without creating output files
    dry = bench.run_cpu_benchmark(cfg, dry_run=True)
    assert dry["status"] == "dry_run_ok"
    assert not out_dir.exists()

    # Full mocked benchmark run generates all required artifacts & SHA256SUMS.txt
    summary = bench.run_cpu_benchmark(cfg, dry_run=False)
    assert summary["status"] == "completed"
    assert summary["onnx_unmodified_post_run"] is True
    assert onnx_path.read_bytes() == onnx_bytes
    assert summary["vimas_interface"]["status"] == "skipped"
    assert summary["vimas_interface"]["benchmark_executed"] is False
    assert summary["vimas_interface"]["missing_module"] == "ultralytics"
    assert "required_environment" in summary["vimas_interface"]
    assert all(s["requested_providers"] == ["CPUExecutionProvider"] for s in sessions_created)

    expected_files = (
        "benchmark_summary.json",
        "benchmark_results.csv",
        "benchmark_report.md",
        "system_info.json",
        "benchmark_config.json",
        "latency_throughput_chart.png",
        "SHA256SUMS.txt",
    )
    for fname in expected_files:
        assert (out_dir / fname).is_file(), f"Missing generated benchmark artifact: {fname}"

    # Verify CSV identifies completed tiers AND skipped optional Tier 3
    with (out_dir / "benchmark_results.csv").open("r", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    tiers_seen = {r["tier"] for r in rows}
    assert tiers_seen == {"raw_ort_graph", "end_to_end_cpu_pipeline", "vimas_fire_smoke_detector"}
    vimas_rows = [r for r in rows if r["tier"] == "vimas_fire_smoke_detector"]
    assert len(vimas_rows) == 1
    assert vimas_rows[0]["status"] == "skipped"
    assert "Missing optional backend dependency" in vimas_rows[0]["notes"]

    # Verify Markdown report includes honest FPS disclaimer, skipped Tier 3 status, and Phase 5G section
    md_text = (out_dir / "benchmark_report.md").read_text(encoding="utf-8")
    assert "must never be interpreted as full VIMAS camera monitoring FPS" in md_text
    assert "`skipped`" in md_text
    assert "`ultralytics`" in md_text
    assert "Phase 5G Safe Integration Requirements" in md_text

    # Verify every entry in SHA256SUMS.txt matches exact file bytes on disk
    manifest_lines = (out_dir / "SHA256SUMS.txt").read_text(encoding="utf-8").strip().splitlines()
    assert len(manifest_lines) == len(expected_files) - 1
    for line in manifest_lines:
        rec_sha, rel_name = line.split("  ", 1)
        actual = hashlib.sha256((out_dir / rel_name).read_bytes()).hexdigest()
        assert actual == rec_sha, f"Checksum mismatch for {rel_name}"

    # Also verify Tier 3 FireSmokeDetector interface benchmark when ultralytics is available
    class _FakeUltraYOLO:
        names = {0: "fire", 1: "smoke"}

        def predict(self, **_kwargs):
            box = types.SimpleNamespace(cls=0, conf=0.81, xyxy=[8.0, 6.0, 24.0, 22.0])
            return [types.SimpleNamespace(boxes=[box])]

    fake_ultra = types.ModuleType("ultralytics")
    fake_ultra.YOLO = lambda _path, task=None: _FakeUltraYOLO()
    monkeypatch.setitem(sys.modules, "ultralytics", fake_ultra)

    out_dir_ultra = tmp_path / "bench_out" / "run_002"
    cfg_ultra = bench.BenchmarkConfig(
        onnx_model=str(onnx_path),
        dataset_dir=str(ds),
        output_dir=str(out_dir_ultra),
        expected_sha256=onnx_sha,
        intra_threads=(1, 2),
        both_count=2,
        smoke_only_count=2,
        negative_count=2,
        warmup_iterations=1,
        repetitions=2,
    )
    summary_ultra = bench.run_cpu_benchmark(cfg_ultra, dry_run=False)
    assert summary_ultra["vimas_interface"]["benchmark_executed"] is True
    assert summary_ultra["vimas_interface"]["static_image_size"] == 640
    assert summary_ultra["vimas_interface"]["classes"] == {0: "fire", 1: "smoke"}


def test_missing_pydantic_skips_vimas_interface_and_preserves_raw_and_e2e_benchmarks(monkeypatch, tmp_path: Path):
    """Simulate ~/.venvs/vimas-phase5e-bench where pydantic and backend packages are absent."""
    _install_fake_ort(monkeypatch)
    # Remove cached app.core / app.services.ai imports so importing app.services.ai.fire_smoke hits missing pydantic
    for mod_name in list(sys.modules.keys()):
        if mod_name == "app" or mod_name.startswith("app.") or mod_name == "pydantic" or mod_name.startswith("pydantic.") or mod_name.startswith("pydantic_settings"):
            monkeypatch.delitem(sys.modules, mod_name, raising=False)
    monkeypatch.setitem(sys.modules, "pydantic", None)
    monkeypatch.setitem(sys.modules, "pydantic_settings", None)

    ds = _create_grouped_val_dataset(tmp_path / "dfire_grouped", both=2, smoke_only=2, negative=2)
    onnx_bytes = b"verified-onnx-missing-pydantic"
    onnx_sha = _sha256_bytes(onnx_bytes)
    onnx_path = tmp_path / "fire_smoke_yolo26n_fp32_640.onnx"
    onnx_path.write_bytes(onnx_bytes)
    out_dir = tmp_path / "bench_no_pydantic"

    # Full run completes Tier 1 (raw_ort_graph) + Tier 2 (end_to_end_cpu_pipeline) and skips Tier 3 cleanly
    rc = bench.main(
        [
            "--onnx-model",
            str(onnx_path),
            "--dataset",
            str(ds),
            "--output-dir",
            str(out_dir),
            "--expected-sha256",
            onnx_sha,
            "--intra-threads",
            "1,2",
            "--both-count",
            "2",
            "--smoke-only-count",
            "2",
            "--negative-count",
            "2",
            "--warmup",
            "1",
            "--repetitions",
            "2",
        ]
    )
    assert rc == 0

    summary = json.loads((out_dir / "benchmark_summary.json").read_text(encoding="utf-8"))
    assert summary["status"] == "completed"
    assert len(summary["thread_benchmarks"]) == 2
    for tr in summary["thread_benchmarks"]:
        assert tr["raw_ort_graph"]["summary"]["pooled_stats"]["images_measured"] == 12
        assert tr["end_to_end_cpu_pipeline"]["summary"]["pooled_stats"]["images_measured"] == 12

    vimas_if = summary["vimas_interface"]
    assert vimas_if["status"] == "skipped"
    assert vimas_if["benchmark_executed"] is False
    assert vimas_if["missing_module"] in {"pydantic", "pydantic_settings"}
    assert "Missing optional backend dependency" in vimas_if["reason"]
    assert "pydantic" in vimas_if["required_environment"]

    md_text = (out_dir / "benchmark_report.md").read_text(encoding="utf-8")
    assert "Missing Optional Module" in md_text
    assert "`skipped`" in md_text
    assert (out_dir / "SHA256SUMS.txt").is_file()

    # --require-vimas-interface fails clearly when pydantic is missing
    with pytest.raises(bench.BenchmarkPreflightError, match="require-vimas-interface"):
        bench.main(
            [
                "--onnx-model",
                str(onnx_path),
                "--dataset",
                str(ds),
                "--output-dir",
                str(tmp_path / "bench_req_fail"),
                "--expected-sha256",
                onnx_sha,
                "--intra-threads",
                "1",
                "--both-count",
                "1",
                "--smoke-only-count",
                "1",
                "--negative-count",
                "1",
                "--warmup",
                "1",
                "--repetitions",
                "2",
                "--require-vimas-interface",
            ]
        )


def test_skip_vimas_interface_flag_and_sha256_mandatory_cli(monkeypatch, tmp_path: Path):
    """Verify --skip-vimas-interface avoids app.services.ai imports and --expected-sha256 '' is rejected."""
    _install_fake_ort(monkeypatch)
    ds = _create_grouped_val_dataset(tmp_path / "dfire_grouped", both=2, smoke_only=2, negative=2)
    onnx_bytes = b"verified-onnx-skip-flag"
    onnx_sha = _sha256_bytes(onnx_bytes)
    onnx_path = tmp_path / "fire_smoke_yolo26n_fp32_640.onnx"
    onnx_path.write_bytes(onnx_bytes)
    out_dir = tmp_path / "bench_skip_flag"

    # Empty SHA-256 via CLI must fail
    with pytest.raises(ValueError, match="expected_sha256 is mandatory"):
        bench.main(
            [
                "--onnx-model",
                str(onnx_path),
                "--dataset",
                str(ds),
                "--output-dir",
                str(out_dir),
                "--expected-sha256",
                "",
            ]
        )

    # Mutually exclusive flags must fail parser validation
    with pytest.raises(SystemExit):
        bench.main(
            [
                "--onnx-model",
                str(onnx_path),
                "--skip-vimas-interface",
                "--require-vimas-interface",
            ]
        )

    rc = bench.main(
        [
            "--onnx-model",
            str(onnx_path),
            "--dataset",
            str(ds),
            "--output-dir",
            str(out_dir),
            "--expected-sha256",
            onnx_sha,
            "--intra-threads",
            "1",
            "--both-count",
            "2",
            "--smoke-only-count",
            "2",
            "--negative-count",
            "2",
            "--warmup",
            "1",
            "--repetitions",
            "2",
            "--skip-vimas-interface",
        ]
    )
    assert rc == 0
    summary = json.loads((out_dir / "benchmark_summary.json").read_text(encoding="utf-8"))
    assert summary["vimas_interface"]["status"] == "skipped"
    assert summary["vimas_interface"]["missing_module"] is None
    assert "skip-vimas-interface" in summary["vimas_interface"]["reason"]


def test_real_vimas_inference_exceptions_are_not_hidden(monkeypatch, tmp_path: Path):
    """Ensure genuine FireSmokeDetector load/inference errors propagate instead of becoming 'skipped'."""
    _install_fake_ort(monkeypatch)
    ds = _create_grouped_val_dataset(tmp_path / "dfire_grouped", both=2, smoke_only=2, negative=2)
    onnx_bytes = b"verified-onnx-real-error"
    onnx_sha = _sha256_bytes(onnx_bytes)
    onnx_path = tmp_path / "fire_smoke_yolo26n_fp32_640.onnx"
    onnx_path.write_bytes(onnx_bytes)

    # Case 1: Model has wrong class names -> ModelLoadError must NOT be hidden as skipped
    class _WrongClassYOLO:
        names = {0: "person", 1: "bicycle"}

    fake_ultra_bad_cls = types.ModuleType("ultralytics")
    fake_ultra_bad_cls.YOLO = lambda _path, task=None: _WrongClassYOLO()
    monkeypatch.setitem(sys.modules, "ultralytics", fake_ultra_bad_cls)

    with pytest.raises(Exception, match="Incompatible Fire & Smoke model"):
        bench.run_cpu_benchmark(
            bench.BenchmarkConfig(
                onnx_model=str(onnx_path),
                dataset_dir=str(ds),
                output_dir=str(tmp_path / "out_bad_cls"),
                expected_sha256=onnx_sha,
                intra_threads=(1,),
                both_count=2,
                smoke_only_count=2,
                negative_count=2,
                warmup_iterations=1,
                repetitions=2,
            )
        )

    # Case 2: Inference raises RuntimeError during predict -> must propagate as InferenceError
    class _ExplodingYOLO:
        names = {0: "fire", 1: "smoke"}

        def predict(self, **_kwargs):
            raise RuntimeError("Simulated ORT kernel execution failure")

    fake_ultra_boom = types.ModuleType("ultralytics")
    fake_ultra_boom.YOLO = lambda _path, task=None: _ExplodingYOLO()
    monkeypatch.setitem(sys.modules, "ultralytics", fake_ultra_boom)

    with pytest.raises(Exception, match="Simulated ORT kernel execution failure"):
        bench.run_cpu_benchmark(
            bench.BenchmarkConfig(
                onnx_model=str(onnx_path),
                dataset_dir=str(ds),
                output_dir=str(tmp_path / "out_boom"),
                expected_sha256=onnx_sha,
                intra_threads=(1,),
                both_count=2,
                smoke_only_count=2,
                negative_count=2,
                warmup_iterations=1,
                repetitions=2,
            )
        )


