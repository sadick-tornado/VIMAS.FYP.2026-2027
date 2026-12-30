#!/usr/bin/env python3
"""Provision and verify VIMAS Vehicle Intelligence & ANPR pretrained weights.

Run with the dedicated Python 3.12 worker environment:
    ~/.venvs/vimas-vehicle-ai/bin/python scripts/ai/setup_vehicle_intelligence.py

Downloads and SHA-256-verifies:
1. FastALPR detector: yolo-v9-t-384-license-plate-end2end (MIT)
2. FastPlateOCR models: cct-s-v2-global-model (default) & cct-xs-v2-global-model (MIT)
3. OpenVINO vehicle-attributes-recognition-barrier-0039 FP32 (.xml + .bin) (Apache 2.0)
4. VehicleDINO INT8 ONNX (wms2537/VehicleDINO, Apache 2.0) + makes/models JSON maps

Never modifies existing models/weights/yolo26n.pt or fire_smoke_yolo26n_fp32_640.onnx.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sys
import time
import urllib.request
from typing import Any

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_WEIGHTS_DIR = ROOT / "models" / "weights" / "vehicle_intelligence"
MANIFEST_LOCK_PATH = ROOT / "models" / "manifest.lock.json"

# PRV-004: disable OpenVINO/Ultralytics/HF telemetry before importing ML packages.
sys.path.insert(0, str(ROOT / "backend"))
try:
    from app.services.ai.offline_env import apply_offline_telemetry_env

    apply_offline_telemetry_env(allow_downloads=True)
except Exception:
    os.environ["OPENVINO_TELEMETRY_ENABLED"] = "0"
    os.environ["ULTRALYTICS_SYNC"] = "False"
    os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"

OPENVINO_BASE = (
    "https://storage.openvinotoolkit.org/repositories/open_model_zoo/2023.0/models_bin/1/"
    "vehicle-attributes-recognition-barrier-0039/FP32"
)
OPENVINO_FILES = (
    "vehicle-attributes-recognition-barrier-0039.xml",
    "vehicle-attributes-recognition-barrier-0039.bin",
)
VEHICLEDINO_REPO = "wms2537/VehicleDINO"
VEHICLEDINO_FILES = (
    "vehicledino_dinov2_int8.onnx",
    "vehicledino_makes.json",
    "vehicledino_models.json",
)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def download_url(url: str, dest: Path) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.is_file() and dest.stat().st_size > 0:
        return dest
    tmp = dest.with_suffix(dest.suffix + ".tmp")
    req = urllib.request.Request(url, headers={"User-Agent": "VIMAS-Vehicle-Setup/1.0"})
    with urllib.request.urlopen(req, timeout=120) as resp, tmp.open("wb") as out:
        while True:
            chunk = resp.read(256 * 1024)
            if not chunk:
                break
            out.write(chunk)
    tmp.replace(dest)
    return dest


def _load_expected_hashes(lock_path: Path) -> dict[str, str]:
    if not lock_path.is_file():
        return {}
    raw = json.loads(lock_path.read_text(encoding="utf-8"))
    out: dict[str, str] = {}
    for fname, info in (raw.get("artifacts") or {}).items():
        sha = str((info or {}).get("sha256") or "").strip().lower()
        if len(sha) == 64:
            out[fname] = sha
    return out


def verify_pinned_sha256(path: Path, expected_hashes: dict[str, str], *, refresh_lock: bool = False) -> str:
    """Compute SHA-256 of ``path`` and verify against ``models/manifest.lock.json`` (PRV-004 / SEC-005)."""
    actual = sha256_file(path)
    expected = expected_hashes.get(path.name)
    if expected and not refresh_lock and actual != expected:
        raise RuntimeError(
            f"SHA-256 mismatch for {path.name}: expected {expected}, got {actual}. "
            "Refusing to accept unverified downloaded weights (pass --refresh-lock only for intentional upgrades)."
        )
    return actual


def main() -> int:
    parser = argparse.ArgumentParser(description="Provision VIMAS Vehicle Intelligence & ANPR weights")
    parser.add_argument("--weights-dir", type=Path, default=DEFAULT_WEIGHTS_DIR)
    parser.add_argument("--manifest-lock", type=Path, default=MANIFEST_LOCK_PATH)
    parser.add_argument("--refresh-lock", action="store_true", help="Skip pinned lock verification when intentionally upgrading models")
    parser.add_argument("--skip-vehicledino", action="store_true")
    parser.add_argument("--skip-benchmark", action="store_true")
    args = parser.parse_args()

    expected_hashes = _load_expected_hashes(args.manifest_lock.expanduser().resolve())

    weights_dir: Path = args.weights_dir.expanduser().resolve()
    weights_dir.mkdir(parents=True, exist_ok=True)

    manifest: dict[str, Any] = {
        "schema_version": "vimas.vehicle_intelligence.manifest.v1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "weights_dir": "models/weights/vehicle_intelligence",
        "components": {},
        "cpu_smoke_benchmark_ms": {},
    }

    # 1. FastALPR + FastPlateOCR (warm both cct-s-v2 default and cct-xs-v2 optional)
    print("[1/3] Provisioning FastALPR (yolo-v9-t-384 + cct-s-v2 & cct-xs-v2)...")
    from fast_alpr import ALPR
    import onnxruntime as ort

    sess_opts = ort.SessionOptions()
    sess_opts.intra_op_num_threads = 2
    sess_opts.inter_op_num_threads = 1

    alpr_instances: dict[str, ALPR] = {}
    for ocr_name in ("cct-s-v2-global-model", "cct-xs-v2-global-model"):
        t0 = time.perf_counter()
        alpr = ALPR(
            detector_model="yolo-v9-t-384-license-plate-end2end",
            ocr_model=ocr_name,
            detector_providers=["CPUExecutionProvider"],
            ocr_providers=["CPUExecutionProvider"],
            detector_sess_options=sess_opts,
            ocr_sess_options=sess_opts,
        )
        load_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        alpr_instances[ocr_name] = alpr
        print(f"  OK {ocr_name} ready in {load_ms} ms")

    manifest["components"]["fast_alpr"] = {
        "license": "MIT",
        "detector_model": "yolo-v9-t-384-license-plate-end2end",
        "ocr_models": ["cct-s-v2-global-model", "cct-xs-v2-global-model"],
        "default_ocr_model": "cct-s-v2-global-model",
        "status": "ready",
    }

    # 2. OpenVINO vehicle-attributes-recognition-barrier-0039
    print("[2/3] Provisioning OpenVINO vehicle-attributes-recognition-barrier-0039...")
    ov_dir = weights_dir / "openvino_vehicle_attributes"
    ov_records: dict[str, Any] = {}
    for fname in OPENVINO_FILES:
        dest = download_url(f"{OPENVINO_BASE}/{fname}", ov_dir / fname)
        verified_sha = verify_pinned_sha256(dest, expected_hashes, refresh_lock=args.refresh_lock)
        ov_records[fname] = {
            "path": dest.relative_to(weights_dir).as_posix(),
            "size_bytes": dest.stat().st_size,
            "sha256": verified_sha,
        }
        print(f"  OK {fname} ({dest.stat().st_size:,} bytes, sha256={verified_sha[:12]}…)")

    import openvino as ov

    ov_core = ov.Core()
    ov_compiled = ov_core.compile_model(
        ov_core.read_model(str(ov_dir / OPENVINO_FILES[0])),
        device_name="CPU",
    )
    ov_outputs = [
        {"name": out.any_name, "shape": [int(d) for d in out.shape]}
        for out in ov_compiled.outputs
    ]
    manifest["components"]["openvino_vehicle_attributes"] = {
        "license": "Apache-2.0",
        "model_name": "vehicle-attributes-recognition-barrier-0039",
        "files": ov_records,
        "outputs": ov_outputs,
        "status": "ready",
    }

    # 3. VehicleDINO INT8 ONNX (experimental make/model)
    dino_dir = weights_dir / "vehicledino"
    dino_dir.mkdir(parents=True, exist_ok=True)
    dino_session = None
    if not args.skip_vehicledino:
        print("[3/3] Provisioning VehicleDINO INT8 ONNX (~139 MB, experimental make/model)...")
        from huggingface_hub import hf_hub_download

        dino_records: dict[str, Any] = {}
        try:
            for fname in VEHICLEDINO_FILES:
                dest = dino_dir / fname
                if not dest.is_file() or dest.stat().st_size == 0:
                    hf_hub_download(
                        repo_id=VEHICLEDINO_REPO,
                        filename=fname,
                        local_dir=str(dino_dir),
                    )
                verified_sha = verify_pinned_sha256(dest, expected_hashes, refresh_lock=args.refresh_lock)
                dino_records[fname] = {
                    "path": dest.relative_to(weights_dir).as_posix(),
                    "size_bytes": dest.stat().st_size,
                    "sha256": verified_sha,
                }
                print(f"  OK {fname} ({dest.stat().st_size:,} bytes, sha256={verified_sha[:12]}…)")

            dino_session = ort.InferenceSession(
                str(dino_dir / "vehicledino_dinov2_int8.onnx"),
                sess_options=sess_opts,
                providers=["CPUExecutionProvider"],
            )
            dino_inputs = [{"name": i.name, "shape": list(i.shape)} for i in dino_session.get_inputs()]
            dino_outputs = [{"name": o.name, "shape": list(o.shape)} for o in dino_session.get_outputs()]
            manifest["components"]["vehicledino_int8"] = {
                "license": "Apache-2.0",
                "repo": VEHICLEDINO_REPO,
                "experimental": True,
                "files": dino_records,
                "inputs": dino_inputs,
                "outputs": dino_outputs,
                "status": "ready",
            }
        except Exception as exc:
            print(f"  WARN VehicleDINO download/load failed (non-fatal): {exc}")
            manifest["components"]["vehicledino_int8"] = {
                "license": "Apache-2.0",
                "repo": VEHICLEDINO_REPO,
                "experimental": True,
                "status": "unavailable",
                "error": str(exc),
            }
    else:
        manifest["components"]["vehicledino_int8"] = {"status": "skipped"}

    # Smoke benchmark on synthetic 320x240 vehicle crop with a drawn synthetic Tanzanian plate
    if not args.skip_benchmark:
        print("[Benchmark] Running CPU smoke inference benchmark on synthetic vehicle crop...")
        sample = np.full((240, 320, 3), 210, dtype=np.uint8)
        cv2.rectangle(sample, (40, 40), (280, 210), (235, 235, 235), -1)
        cv2.rectangle(sample, (95, 145), (225, 185), (255, 255, 255), -1)
        cv2.rectangle(sample, (95, 145), (225, 185), (20, 20, 20), 2)
        cv2.putText(sample, "T 123 ABC", (104, 173), cv2.FONT_HERSHEY_SIMPLEX, 0.65, (10, 10, 10), 2)

        for ocr_name, alpr in alpr_instances.items():
            # Warmup + timed run
            alpr.predict(sample)
            t0 = time.perf_counter()
            alpr.predict(sample)
            dt_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            manifest["cpu_smoke_benchmark_ms"][f"fast_alpr_{ocr_name}"] = dt_ms
            print(f"  FastALPR ({ocr_name}): {dt_ms} ms/crop")

        # OpenVINO vehicle attributes benchmark
        ov_in = cv2.resize(sample, (72, 72)).transpose(2, 0, 1)[None, ...].astype(np.float32)
        ov_compiled([ov_in])
        t0 = time.perf_counter()
        ov_compiled([ov_in])
        ov_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        manifest["cpu_smoke_benchmark_ms"]["openvino_vehicle_attributes"] = ov_ms
        print(f"  OpenVINO vehicle-attributes-0039: {ov_ms} ms/crop")

        if dino_session is not None:
            rgb = cv2.cvtColor(cv2.resize(sample, (560, 560)), cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
            mean = np.array([0.485, 0.456, 0.406], dtype=np.float32)
            std = np.array([0.229, 0.224, 0.225], dtype=np.float32)
            dino_in = ((rgb - mean) / std).transpose(2, 0, 1)[None, ...]
            in_name = dino_session.get_inputs()[0].name
            dino_session.run(None, {in_name: dino_in})
            t0 = time.perf_counter()
            dino_session.run(None, {in_name: dino_in})
            dino_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            manifest["cpu_smoke_benchmark_ms"]["vehicledino_int8"] = dino_ms
            print(f"  VehicleDINO INT8 ONNX: {dino_ms} ms/crop")

    manifest_path = weights_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(f"\nManifest saved to {manifest_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
