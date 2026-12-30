"""Security regression tests for VIMAS-AUD-SEC-005 (PyTorch pickle RCE before SHA-256 & runtime integrity)."""
from __future__ import annotations

import hashlib
import json
import pickle
import sys
import types
import zipfile
from pathlib import Path

import pytest

from app.api.routes import models as models_route
from app.core.config import settings
from app.services.ai import model_integrity as mi
from app.services.ai.guard import ModelIntegrityViolation, UnsafeModelFormatViolation, guard_model_file
from app.services.ai.onnx_runtime import ONNXDetectionSession
from app.services.ai.onnx_worker import run_worker_server as run_onnx_worker_server
from app.services.ai.pt_worker import inspect_pt_artifact
from app.services.ai.vehicle_worker import VehiclePipelineRuntime
from app.services.ai.yolo import YOLODetectionModel

REPO_ROOT = Path(__file__).resolve().parents[2]
MANIFEST_LOCK = REPO_ROOT / "models" / "manifest.lock.json"


def _register_admin(client) -> dict[str, str]:
    res = client.post(
        "/api/auth/register",
        json={"name": "Sec005 Admin", "email": "sec005@example.com", "password": "Sec005Pass!2026"},
    )
    assert res.status_code == 201, res.text
    return {"Authorization": f"Bearer {res.json()['access_token']}"}


def _create_pickle_sentinel_pt(dest: Path, marker_file: Path) -> str:
    """Create a zip-format .pt archive whose pickle payload creates ``marker_file`` if deserialized."""

    class _Sentinel:
        def __reduce__(self):
            # Benign marker creation via builtins.eval — never runs if SEC-005 blocks deserialization
            return (eval, (f"open({str(marker_file)!r}, 'w').write('PWNED')",))

    payload = pickle.dumps(_Sentinel(), protocol=4)
    with zipfile.ZipFile(dest, "w") as zf:
        zf.writestr("archive/data.pkl", payload)
    return hashlib.sha256(dest.read_bytes()).hexdigest()


def _install_unpickling_yolo(monkeypatch):
    """Simulate Ultralytics' ``torch.load(..., weights_only=False)`` behaviour."""
    calls: list[str] = []

    def _unsafe_yolo(path: str, *args, **kwargs):
        calls.append(str(path))
        with zipfile.ZipFile(path, "r") as zf:
            pickle.loads(zf.read("archive/data.pkl"))
        obj = types.SimpleNamespace(names={0: "person"})
        return obj

    fake_mod = types.ModuleType("ultralytics")
    fake_mod.YOLO = _unsafe_yolo
    monkeypatch.setitem(sys.modules, "ultralytics", fake_mod)
    return calls


def test_sec005_malicious_pt_with_wrong_sha256_blocks_before_deserialization(client, monkeypatch, tmp_path):
    headers = _register_admin(client)
    weights_dir = tmp_path / "weights"
    weights_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(settings, "models_dir", weights_dir)

    marker = tmp_path / "sentinel_wrong_sha.txt"
    evil_pt = weights_dir / "evil_wrong_sha.pt"
    _create_pickle_sentinel_pt(evil_pt, marker)
    yolo_calls = _install_unpickling_yolo(monkeypatch)

    res = client.post(
        "/api/models/register",
        headers=headers,
        json={
            "name": "Evil Wrong SHA",
            "weights_path": evil_pt.name,
            "expected_sha256": "0" * 64,
        },
    )
    assert res.status_code in (400, 422), res.text
    assert not marker.exists(), "Pickle payload executed before SHA-256 verification!"
    assert yolo_calls == [], "YOLO() must never be invoked on SHA-256 mismatch!"


def test_sec005_malicious_pt_with_matching_sha256_blocked_by_default_policy_and_opcode_scan(
    client, monkeypatch, tmp_path
):
    headers = _register_admin(client)
    weights_dir = tmp_path / "weights"
    weights_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(settings, "models_dir", weights_dir)

    marker = tmp_path / "sentinel_matching_sha.txt"
    evil_pt = weights_dir / "evil_matching_sha.pt"
    actual_sha = _create_pickle_sentinel_pt(evil_pt, marker)
    yolo_calls = _install_unpickling_yolo(monkeypatch)

    # 1. Default ALLOW_UNSAFE_PYTORCH_PICKLE=false rejects non-manifest .pt with HTTP 403
    assert settings.allow_unsafe_pytorch_pickle is False
    res_default = client.post(
        "/api/models/register",
        headers=headers,
        json={
            "name": "Evil Matching SHA",
            "weights_path": evil_pt.name,
            "expected_sha256": actual_sha,
        },
    )
    assert res_default.status_code == 403, res_default.text
    assert not marker.exists()
    assert yolo_calls == []

    # 2. Even with ALLOW_UNSAFE_PYTORCH_PICKLE=true, static pickletools opcode scanner still blocks eval/system
    monkeypatch.setattr(settings, "allow_unsafe_pytorch_pickle", True)
    res_optin = client.post(
        "/api/models/register",
        headers=headers,
        json={
            "name": "Evil Matching SHA Opt-in",
            "weights_path": evil_pt.name,
            "expected_sha256": actual_sha,
        },
    )
    assert res_optin.status_code == 403, res_optin.text
    assert not marker.exists(), "Malicious pickle executed despite static opcode scan!"
    assert yolo_calls == []


def test_sec005_tampered_onnx_post_registration_refuses_to_load(client, monkeypatch, tmp_path):
    headers = _register_admin(client)
    weights_dir = tmp_path / "weights"
    weights_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(settings, "models_dir", weights_dir)

    onnx_file = weights_dir / "fire_smoke_test.onnx"
    original_bytes = b"ONNX-STUB-PAYLOAD-ORIGINAL-BYTES-1234567890"
    onnx_file.write_bytes(original_bytes)
    original_sha = hashlib.sha256(original_bytes).hexdigest()

    monkeypatch.setattr(
        models_route,
        "inspect_onnx_weights",
        lambda path, expected_sha256=None: {
            "weights_path": str(path),
            "format": "onnx",
            "architecture": "yolo26n",
            "task": "object detection",
            "input_shape": [1, 3, 640, 640],
            "image_size": 640,
            "batch_size": 1,
            "precision": "FP32",
            "classes": {0: "fire", 1: "smoke"},
            "sha256": original_sha,
        },
    )

    reg = client.post(
        "/api/models/register",
        headers=headers,
        json={
            "name": "Fire Smoke ONNX",
            "weights_path": onnx_file.name,
            "role": "fire_smoke",
            "expected_sha256": original_sha,
        },
    )
    assert reg.status_code == 201, reg.text
    model_id = reg.json()["id"]
    assert reg.json()["sha256"] == original_sha

    # Tamper with 1 byte on disk post-registration
    tampered = bytearray(original_bytes)
    tampered[-1] ^= 0x01
    onnx_file.write_bytes(bytes(tampered))

    # 1. POST /api/models/{id}/load must reject with 422
    load_res = client.post(f"/api/models/{model_id}/load", headers=headers)
    assert load_res.status_code == 422, load_res.text
    assert "SHA-256 mismatch" in load_res.text

    # 2. ONNXDetectionSession.load() must raise ModelIntegrityViolation BEFORE creating ORT session
    sess = ONNXDetectionSession(onnx_file, expected_sha256=original_sha)
    with pytest.raises(ModelIntegrityViolation, match="SHA-256 mismatch"):
        sess.load()

    # 3. onnx_worker.run_worker_server() must fail closed before ORT session creation
    rc = run_onnx_worker_server(str(onnx_file), expected_sha256=original_sha)
    assert rc == 1


def test_sec005_pt_worker_and_yolo_download_guards(monkeypatch, tmp_path):
    # 1. Unverified bare model name cannot trigger runtime downloads when ALLOW_RUNTIME_MODEL_DOWNLOADS=false
    assert settings.allow_runtime_model_downloads is False
    model = YOLODetectionModel("yolov8n.pt")
    with pytest.raises(Exception, match="runtime model downloads are disabled"):
        model.load()

    # 2. pt_worker.inspect_pt_artifact rejects malicious .pt BEFORE importing torch/ultralytics
    marker = tmp_path / "worker_sentinel.txt"
    evil_pt = tmp_path / "worker_evil.pt"
    evil_sha = _create_pickle_sentinel_pt(evil_pt, marker)
    with pytest.raises(Exception, match="manifest|disallowed pickle|integrity"):
        inspect_pt_artifact(evil_pt, expected_sha256=evil_sha, allow_unsafe=False)
    assert not marker.exists()

    # 3. Legacy non-zip raw pickle .pt is rejected
    raw_pkl = tmp_path / "legacy_raw.pt"
    raw_pkl.write_bytes(pickle.dumps({"weights": [1, 2, 3]}))
    with pytest.raises(UnsafeModelFormatViolation):
        guard_model_file(raw_pkl, hashlib.sha256(raw_pkl.read_bytes()).hexdigest())


def test_sec005_vehicle_worker_enforces_manifest_sha256_and_blocks_downloads(tmp_path, monkeypatch):
    weights_dir = tmp_path / "vehicle_intelligence"
    ov_dir = weights_dir / "openvino_vehicle_attributes"
    dino_dir = weights_dir / "vehicledino"
    ov_dir.mkdir(parents=True)
    dino_dir.mkdir(parents=True)

    xml_p = ov_dir / "vehicle-attributes-recognition-barrier-0039.xml"
    bin_p = ov_dir / "vehicle-attributes-recognition-barrier-0039.bin"
    dino_p = dino_dir / "vehicledino_dinov2_int8.onnx"
    xml_p.write_bytes(b"<net/>")
    bin_p.write_bytes(b"BIN-DATA")
    dino_p.write_bytes(b"DINO-ONNX")

    manifest = {
        "components": {
            "openvino_vehicle_attributes": {
                "files": {
                    xml_p.name: {"sha256": hashlib.sha256(b"<net/>").hexdigest()},
                    bin_p.name: {"sha256": "a" * 64},  # tampered .bin digest
                }
            },
            "vehicledino_int8": {
                "files": {
                    dino_p.name: {"sha256": "b" * 64},  # tampered .onnx digest
                }
            },
        }
    }
    (weights_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    # Point HOME to an empty cache so ANPR cannot find cached models and must not download
    monkeypatch.setenv("HOME", str(tmp_path))
    rt = VehiclePipelineRuntime(
        weights_dir=weights_dir,
        enable_anpr=True,
        enable_attributes=True,
        enable_make_model=True,
        manifest_lock_path=tmp_path / "nonexistent_lock.json",
        allow_downloads=False,
    )
    assert rt.stages["anpr"]["ready"] is False
    assert "downloads are disabled" in rt.stages["anpr"]["error"]
    assert rt.stages["vehicle_attributes"]["ready"] is False
    assert "SHA-256 mismatch" in rt.stages["vehicle_attributes"]["error"]
    assert rt.stages["vehicle_make_model"]["ready"] is False
    assert "SHA-256 mismatch" in rt.stages["vehicle_make_model"]["error"]


def test_sec005_live_manifest_lock_matches_all_bundled_models():
    assert MANIFEST_LOCK.is_file(), "models/manifest.lock.json must exist"
    artifacts = mi.load_manifest_lock(MANIFEST_LOCK)
    assert "yolo26n.pt" in artifacts
    assert "fire_smoke_yolo26n_fp32_640.onnx" in artifacts

    checked = 0
    for name, entry in artifacts.items():
        rel = entry.get("relative_path")
        if not rel:
            continue
        p = REPO_ROOT / rel
        if not p.is_file():
            continue
        actual = mi.verify_before_load(p, entry["sha256"], allow_unsafe=False, manifest_path=MANIFEST_LOCK)
        assert actual == entry["sha256"], f"Bundled model digest mismatch for {name}"
        checked += 1
    assert checked >= 2, "Expected bundled yolo26n.pt and fire_smoke_yolo26n_fp32_640.onnx to be verified"
