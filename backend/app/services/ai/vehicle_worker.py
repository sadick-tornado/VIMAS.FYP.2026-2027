#!/usr/bin/env python3
"""Isolated Python 3.12 Vehicle Intelligence & ANPR worker for VIMAS.

Executes inside ``~/.venvs/vimas-vehicle-ai`` using line-delimited JSON over
stdin/stdout (exact same architectural isolation pattern as ``onnx_worker.py``).

Stages (each independently toggleable):
1. FastALPR + FastPlateOCR (MIT):
   - Plate detector: ``yolo-v9-t-384-license-plate-end2end``
   - Plate OCR: ``cct-s-v2-global-model`` (default) or ``cct-xs-v2-global-model``
2. OpenVINO ``vehicle-attributes-recognition-barrier-0039`` (Apache 2.0):
   - Colour (white, gray, yellow, red, green, blue, black)
   - Type (car, bus, truck, van)
   - Respects minimum crop width guard (default 72 px)
3. VehicleDINO INT8 ONNX (Apache 2.0, experimental CompCars make & model):
   - Never used as primary plate OCR; always tagged ``experimental: true``
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import sys
import time
from typing import Any

import cv2
import numpy as np

# PRV-004: disable OpenVINO/Ultralytics/HF telemetry BEFORE any ML imports inside the worker.
def _bootstrap_offline_env() -> None:
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "vimas_offline_env", Path(__file__).resolve().parent / "offline_env.py"
    )
    if spec is None or spec.loader is None:
        return
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    allow_dl = "--allow-downloads" in sys.argv
    module.apply_offline_telemetry_env(allow_downloads=allow_dl)


_bootstrap_offline_env()


def _load_vehicledino_postprocess():
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "vimas_vehicledino_postprocess",
        Path(__file__).resolve().parent / "vehicledino_postprocess.py",
    )
    if spec is None or spec.loader is None:
        raise RuntimeError("Could not load vehicledino_postprocess.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


_dino_pp = _load_vehicledino_postprocess()

ALLOWED_OCR_MODELS = frozenset({"cct-s-v2-global-model", "cct-xs-v2-global-model"})

OPENVINO_COLORS = ("white", "gray", "yellow", "red", "green", "blue", "black")
OPENVINO_TYPES = ("car", "bus", "truck", "van")
VEHICLEDINO_TYPES = ("car", "suv", "truck", "bus", "van", "pickup", "mpv", "other")


def _softmax(logits: np.ndarray) -> np.ndarray:
    arr = np.asarray(logits, dtype=np.float32).reshape(-1)
    if arr.size == 0:
        return arr
    shifted = arr - float(np.max(arr))
    exps = np.exp(shifted)
    denom = float(np.sum(exps))
    return exps / denom if denom > 0 else np.zeros_like(arr)


def _decode_crop(jpeg_b64: str) -> np.ndarray | None:
    try:
        raw = base64.b64decode(jpeg_b64)
        buf = np.frombuffer(raw, dtype=np.uint8)
        img = cv2.imdecode(buf, cv2.IMREAD_COLOR)
        return img
    except Exception:
        return None


def _laplacian_sharpness(img_bgr: np.ndarray | None) -> float:
    if img_bgr is None or img_bgr.size == 0:
        return 0.0
    try:
        gray = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY)
        return round(float(cv2.Laplacian(gray, cv2.CV_64F).var()), 2)
    except Exception:
        return 0.0


def _sha256_file_ro(path: Path) -> str:
    """Compute SHA-256 of raw file bytes via O_RDONLY file descriptor (SEC-005)."""
    digest = hashlib.sha256()
    fd = os.open(str(path), os.O_RDONLY)
    with os.fdopen(fd, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


class VehiclePipelineRuntime:
    def __init__(
        self,
        *,
        weights_dir: Path,
        ocr_model: str = "cct-s-v2-global-model",
        provider: str = "auto",
        intra_threads: int = 2,
        enable_anpr: bool = True,
        enable_attributes: bool = True,
        enable_make_model: bool = True,
        manifest_lock_path: Path | None = None,
        allow_downloads: bool = False,
    ) -> None:
        self.weights_dir = weights_dir
        if ocr_model not in ALLOWED_OCR_MODELS:
            raise ValueError(
                f"Unsupported vehicle OCR model {ocr_model!r}; allowed: {sorted(ALLOWED_OCR_MODELS)}"
            )
        self.ocr_model = ocr_model
        self.provider_pref = provider
        self.intra_threads = max(1, int(intra_threads))
        self.allow_downloads = bool(allow_downloads)
        self._pinned_hashes = self._load_pinned_hashes(manifest_lock_path)

        self.alpr = None
        self.ov_attrs = None
        self.ov_color_idx: int | None = None
        self.ov_type_idx: int | None = None
        self.dino_sess = None
        self.dino_input_name: str | None = None
        self.dino_input_hw: tuple[int, int] = (560, 560)
        self.dino_makes: list[str] = []
        self.dino_models: list[str] = []

        self.active_provider = "CPUExecutionProvider"
        self.stages: dict[str, dict[str, Any]] = {}

        if enable_anpr:
            self._load_alpr()
        else:
            self.stages["anpr"] = {"enabled": False, "ready": False}

        if enable_attributes:
            self._load_openvino_attributes()
        else:
            self.stages["vehicle_attributes"] = {"enabled": False, "ready": False}

        if enable_make_model:
            self._load_vehicledino()
        else:
            self.stages["vehicle_make_model"] = {"enabled": False, "ready": False, "experimental": True}

    def _load_pinned_hashes(self, explicit_lock: Path | None) -> dict[str, str]:
        """Collect pinned filename -> sha256 digests from manifest.lock.json and weights_dir/manifest.json."""
        pinned: dict[str, str] = {}
        local_manifest = self.weights_dir / "manifest.json"
        if local_manifest.is_file():
            try:
                raw = json.loads(local_manifest.read_text(encoding="utf-8"))
                for comp in (raw.get("components") or {}).values():
                    for fname, finfo in (comp.get("files") or {}).items():
                        sha = str((finfo or {}).get("sha256") or "").strip().lower()
                        if len(sha) == 64:
                            pinned[fname] = sha
            except Exception:
                pass
        candidates = [explicit_lock] if explicit_lock is not None else []
        if len(self.weights_dir.parents) >= 2:
            candidates.append(self.weights_dir.parents[1] / "manifest.lock.json")
        for lock_path in candidates:
            if lock_path and lock_path.is_file():
                try:
                    raw = json.loads(lock_path.read_text(encoding="utf-8"))
                    for fname, finfo in (raw.get("artifacts") or {}).items():
                        sha = str((finfo or {}).get("sha256") or "").strip().lower()
                        if len(sha) == 64:
                            pinned[fname] = sha
                    break
                except Exception:
                    pass
        return pinned

    def _verify_pinned_file(self, path: Path, *, required_in_manifest: bool = True) -> str:
        """Verify ``path`` exists and matches its pinned SHA-256 BEFORE any ML library reads it."""
        if not path.is_file():
            raise FileNotFoundError(f"Required model artefact missing: {path.name}")
        expected = self._pinned_hashes.get(path.name)
        if not expected:
            if required_in_manifest:
                raise ValueError(
                    f"Model integrity check failed: {path.name} has no pinned SHA-256 in manifest.lock.json."
                )
            return _sha256_file_ro(path)
        actual = _sha256_file_ro(path)
        if actual != expected:
            raise ValueError(
                f"Model integrity check failed: SHA-256 mismatch for {path.name} "
                f"(expected {expected[:12]}…, got {actual[:12]}…)."
            )
        return actual

    def _ort_session_options(self):
        import onnxruntime as ort

        opts = ort.SessionOptions()
        opts.intra_op_num_threads = self.intra_threads
        opts.inter_op_num_threads = 1
        opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        return opts

    def _load_alpr(self) -> None:
        try:
            # SEC-005: when runtime downloads are disabled (default), verify cached FastALPR / FastPlateOCR
            # ONNX + YAML files against manifest.lock.json BEFORE instantiating ALPR().
            if not self.allow_downloads:
                cache_root = Path.home() / ".cache"
                det_path = (
                    cache_root
                    / "open-image-models"
                    / "yolo-v9-t-384-license-plate-end2end"
                    / "yolo-v9-t-384-license-plates-end2end.onnx"
                )
                ocr_prefix = self.ocr_model.replace("-model", "").replace("-", "_")
                ocr_dir = cache_root / "fast-plate-ocr" / self.ocr_model
                ocr_onnx = ocr_dir / f"{ocr_prefix}.onnx"
                ocr_cfg = ocr_dir / f"{ocr_prefix}_plate_config.yaml"
                for artefact in (det_path, ocr_onnx, ocr_cfg):
                    if not artefact.is_file():
                        raise FileNotFoundError(
                            f"Cached ANPR artefact missing ({artefact.name}) and runtime downloads are "
                            "disabled (ALLOW_RUNTIME_MODEL_DOWNLOADS=false)."
                        )
                    self._verify_pinned_file(artefact, required_in_manifest=bool(self._pinned_hashes))

            from fast_alpr import ALPR
            import onnxruntime as ort

            avail = ort.get_available_providers()
            providers = (
                ["OpenVINOExecutionProvider", "CPUExecutionProvider"]
                if self.provider_pref in ("auto", "openvino") and "OpenVINOExecutionProvider" in avail
                else ["CPUExecutionProvider"]
            )
            opts = self._ort_session_options()
            self.alpr = ALPR(
                detector_model="yolo-v9-t-384-license-plate-end2end",
                ocr_model=self.ocr_model,
                detector_providers=providers,
                ocr_providers=providers,
                detector_sess_options=opts,
                ocr_sess_options=opts,
            )
            self.stages["anpr"] = {
                "enabled": True,
                "ready": True,
                "detector_model": "yolo-v9-t-384-license-plate-end2end",
                "ocr_model": self.ocr_model,
                "provider": providers[0],
            }
        except Exception as exc:
            self.alpr = None
            self.stages["anpr"] = {
                "enabled": True,
                "ready": False,
                "ocr_model": self.ocr_model,
                "error": str(exc),
            }

    def _load_openvino_attributes(self) -> None:
        ov_dir = self.weights_dir / "openvino_vehicle_attributes"
        xml_path = ov_dir / "vehicle-attributes-recognition-barrier-0039.xml"
        bin_path = ov_dir / "vehicle-attributes-recognition-barrier-0039.bin"
        if not xml_path.is_file() or not bin_path.is_file():
            self.stages["vehicle_attributes"] = {
                "enabled": True,
                "ready": False,
                "model": "vehicle-attributes-recognition-barrier-0039",
                "error": f"Model file not found: {xml_path if not xml_path.is_file() else bin_path}",
            }
            return
        try:
            # SEC-005: verify SHA-256 of both OpenVINO IR .xml and .bin BEFORE core.read_model().
            self._verify_pinned_file(xml_path, required_in_manifest=bool(self._pinned_hashes))
            self._verify_pinned_file(bin_path, required_in_manifest=bool(self._pinned_hashes))
            import openvino as ov

            core = ov.Core()
            model = core.read_model(str(xml_path))
            compiled = core.compile_model(model, device_name="CPU")
            self.ov_attrs = compiled
            self.active_provider = "OpenVINO(CPU)+ONNXRuntime(CPU)"
            for idx, out in enumerate(compiled.outputs):
                shape = [int(d) for d in out.shape]
                name = (out.any_name or "").lower()
                if "color" in name or (len(shape) >= 2 and shape[1] == 7):
                    self.ov_color_idx = idx
                elif "type" in name or (len(shape) >= 2 and shape[1] == 4):
                    self.ov_type_idx = idx
            self.stages["vehicle_attributes"] = {
                "enabled": True,
                "ready": True,
                "model": "vehicle-attributes-recognition-barrier-0039",
                "provider": "OpenVINO(CPU)",
            }
        except Exception as exc:
            self.ov_attrs = None
            self.stages["vehicle_attributes"] = {
                "enabled": True,
                "ready": False,
                "model": "vehicle-attributes-recognition-barrier-0039",
                "error": str(exc),
            }

    def _load_vehicledino(self) -> None:
        dino_dir = self.weights_dir / "vehicledino"
        onnx_path = dino_dir / "vehicledino_dinov2_int8.onnx"
        if not onnx_path.is_file():
            self.stages["vehicle_make_model"] = {
                "enabled": True,
                "ready": False,
                "experimental": True,
                "model": "vehicledino_dinov2_int8.onnx",
                "error": f"Model file not found: {onnx_path}",
            }
            return
        try:
            makes_path = dino_dir / "vehicledino_makes.json"
            models_path = dino_dir / "vehicledino_models.json"
            # SEC-005: verify SHA-256 of VehicleDINO ONNX + label maps BEFORE importing onnxruntime.
            self._verify_pinned_file(onnx_path, required_in_manifest=bool(self._pinned_hashes))
            if makes_path.is_file():
                self._verify_pinned_file(makes_path, required_in_manifest=bool(self._pinned_hashes))
            if models_path.is_file():
                self._verify_pinned_file(models_path, required_in_manifest=bool(self._pinned_hashes))

            import onnxruntime as ort

            self.dino_makes = self._load_label_list(makes_path)
            self.dino_models = self._load_label_list(models_path)

            opts = self._ort_session_options()
            sess = ort.InferenceSession(
                str(onnx_path),
                sess_options=opts,
                providers=["CPUExecutionProvider"],
            )
            self.dino_sess = sess
            inp = sess.get_inputs()[0]
            self.dino_input_name = inp.name
            if len(inp.shape) == 4 and isinstance(inp.shape[2], int) and isinstance(inp.shape[3], int):
                self.dino_input_hw = (int(inp.shape[2]), int(inp.shape[3]))
            self.stages["vehicle_make_model"] = {
                "enabled": True,
                "ready": True,
                "experimental": True,
                "model": "vehicledino_dinov2_int8.onnx",
                "makes_count": len(self.dino_makes),
                "models_count": len(self.dino_models),
                "provider": "CPUExecutionProvider",
            }
        except Exception as exc:
            self.dino_sess = None
            self.stages["vehicle_make_model"] = {
                "enabled": True,
                "ready": False,
                "experimental": True,
                "model": "vehicledino_dinov2_int8.onnx",
                "error": str(exc),
            }

    @staticmethod
    def _load_label_list(path: Path) -> list[str]:
        if not path.is_file():
            return []
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, list):
            return [str(x) for x in raw]
        if isinstance(raw, dict):
            # Handle {"0": "Toyota", ...} or {"Toyota": 0, ...}
            if all(str(k).isdigit() for k in raw.keys()):
                max_i = max(int(k) for k in raw.keys())
                arr = [""] * (max_i + 1)
                for k, v in raw.items():
                    arr[int(k)] = str(v)
                return arr
            if all(isinstance(v, int) for v in raw.values()):
                max_i = max(int(v) for v in raw.values())
                arr = [""] * (max_i + 1)
                for k, v in raw.items():
                    arr[int(v)] = str(k)
                return arr
        return []

    def ensure_stage_loaded(self, stage: str) -> dict[str, Any]:
        """Dynamically load a previously disabled stage without restarting live sessions (AI-001)."""
        key = str(stage or "").strip().lower()
        loaders = {
            "anpr": (lambda: self.alpr is not None, self._load_alpr),
            "vehicle_attributes": (lambda: self.ov_attrs is not None, self._load_openvino_attributes),
            "vehicle_make_model": (lambda: self.dino_sess is not None, self._load_vehicledino),
        }
        if key not in loaders:
            return {"ok": False, "stage": key, "error": f"Unknown vehicle stage: {stage}"}
        is_loaded_fn, load_fn = loaders[key]
        if is_loaded_fn() and bool((self.stages.get(key) or {}).get("ready")):
            return {
                "ok": True,
                "stage": key,
                "already_loaded": True,
                "stage_info": self.stages.get(key) or {},
                "stages": self.stages,
            }
        load_fn()
        stage_info = self.stages.get(key) or {}
        return {
            "ok": bool(stage_info.get("ready")),
            "stage": key,
            "already_loaded": False,
            "stage_info": stage_info,
            "stages": self.stages,
            "error": stage_info.get("error"),
        }

    def infer_single_crop(
        self,
        crop_bgr: np.ndarray,
        *,
        run_anpr: bool,
        run_attributes: bool,
        run_make_model: bool,
        min_crop_width: int,
    ) -> dict[str, Any]:
        h, w = crop_bgr.shape[:2]
        stage_statuses: dict[str, dict[str, Any]] = {
            "anpr": {"state": "DISABLED", "error": None},
            "vehicle_attributes": {"state": "DISABLED", "error": None},
            "vehicle_make_model": {"state": "DISABLED", "error": None},
        }
        stage_errors: dict[str, str] = {}
        out: dict[str, Any] = {
            "ok": True,
            "degraded": False,
            "crop_width": int(w),
            "crop_height": int(h),
            "vehicle_sharpness": _laplacian_sharpness(crop_bgr),
            "plate": None,
            "attributes": None,
            "make_model": None,
            "stage_statuses": stage_statuses,
            "stage_errors": stage_errors,
            "latency_ms": {},
        }

        t_total_0 = time.perf_counter()

        # 1. FastALPR + FastPlateOCR
        if run_anpr:
            if self.alpr is None:
                err_msg = str((self.stages.get("anpr") or {}).get("error") or "ANPR stage unavailable")
                out["plate_error"] = err_msg
                stage_errors["anpr"] = err_msg
                stage_statuses["anpr"] = {"state": "FAILED", "error": err_msg}
            else:
                t0 = time.perf_counter()
                try:
                    preds = self.alpr.predict(crop_bgr) or []
                    best_plate: dict[str, Any] | None = None
                    best_score = -1.0
                    for pred in preds:
                        det = getattr(pred, "detection", None)
                        ocr = getattr(pred, "ocr", None)
                        bbox_obj = getattr(det, "bounding_box", None) if det is not None else None
                        det_conf = float(getattr(det, "confidence", 0.0) or 0.0) if det is not None else 0.0
                        ocr_text = str(getattr(ocr, "text", "") or "").strip() if ocr is not None else ""
                        ocr_conf_raw = getattr(ocr, "confidence", 0.0) if ocr is not None else 0.0
                        if isinstance(ocr_conf_raw, (list, tuple, np.ndarray)):
                            arr = np.asarray(ocr_conf_raw, dtype=np.float32).reshape(-1)
                            ocr_conf = float(np.mean(arr)) if arr.size > 0 else 0.0
                        else:
                            ocr_conf = float(ocr_conf_raw or 0.0)

                        pbbox = None
                        p_sharp = 0.0
                        if bbox_obj is not None:
                            px1 = max(0, min(w - 1, int(getattr(bbox_obj, "x1", 0))))
                            py1 = max(0, min(h - 1, int(getattr(bbox_obj, "y1", 0))))
                            px2 = max(px1 + 1, min(w, int(getattr(bbox_obj, "x2", w))))
                            py2 = max(py1 + 1, min(h, int(getattr(bbox_obj, "y2", h))))
                            pbbox = {"x1": px1, "y1": py1, "x2": px2, "y2": py2}
                            p_sharp = _laplacian_sharpness(crop_bgr[py1:py2, px1:px2])

                        score = (ocr_conf * 0.7 + det_conf * 0.3) if ocr_text else det_conf * 0.2
                        if score > best_score:
                            best_score = score
                            best_plate = {
                                "raw_ocr_text": ocr_text or None,
                                "plate_confidence": round(ocr_conf, 4) if ocr_text else None,
                                "detector_confidence": round(det_conf, 4),
                                "plate_bbox_in_crop": pbbox,
                                "plate_sharpness": p_sharp,
                                "detector_model": "yolo-v9-t-384-license-plate-end2end",
                                "ocr_model": self.ocr_model,
                            }
                    out["plate"] = best_plate
                    stage_statuses["anpr"] = {"state": "ACTIVE", "error": None}
                except Exception as exc:
                    out["plate_error"] = str(exc)
                    stage_errors["anpr"] = str(exc)
                    stage_statuses["anpr"] = {"state": "FAILED", "error": str(exc)}
                out["latency_ms"]["alpr_ms"] = round((time.perf_counter() - t0) * 1000.0, 2)

        # 2. OpenVINO vehicle-attributes-recognition-barrier-0039
        if run_attributes:
            if self.ov_attrs is None:
                err_msg = str(
                    (self.stages.get("vehicle_attributes") or {}).get("error")
                    or "Vehicle attributes stage unavailable"
                )
                out["attributes_error"] = err_msg
                stage_errors["vehicle_attributes"] = err_msg
                stage_statuses["vehicle_attributes"] = {"state": "FAILED", "error": err_msg}
            elif w < min_crop_width:
                out["attributes"] = {
                    "skipped_reason": f"crop_width_{w}_below_min_{min_crop_width}",
                    "model": "vehicle-attributes-recognition-barrier-0039",
                }
                stage_statuses["vehicle_attributes"] = {
                    "state": "SKIPPED",
                    "error": None,
                    "reason": f"crop_width_{w}_below_min_{min_crop_width}",
                }
            else:
                t0 = time.perf_counter()
                try:
                    resized = cv2.resize(crop_bgr, (72, 72), interpolation=cv2.INTER_LINEAR)
                    blob = resized.transpose(2, 0, 1)[None, ...].astype(np.float32)
                    res = self.ov_attrs([blob])
                    outputs = list(res.values())
                    color_vec = (
                        np.asarray(outputs[self.ov_color_idx]).reshape(-1)
                        if self.ov_color_idx is not None and self.ov_color_idx < len(outputs)
                        else np.array([], dtype=np.float32)
                    )
                    type_vec = (
                        np.asarray(outputs[self.ov_type_idx]).reshape(-1)
                        if self.ov_type_idx is not None and self.ov_type_idx < len(outputs)
                        else np.array([], dtype=np.float32)
                    )
                    c_idx = int(np.argmax(color_vec)) if color_vec.size == len(OPENVINO_COLORS) else -1
                    t_idx = int(np.argmax(type_vec)) if type_vec.size == len(OPENVINO_TYPES) else -1
                    out["attributes"] = {
                        "vehicle_color": OPENVINO_COLORS[c_idx] if c_idx >= 0 else None,
                        "vehicle_color_confidence": round(float(color_vec[c_idx]), 4) if c_idx >= 0 else None,
                        "vehicle_type": OPENVINO_TYPES[t_idx] if t_idx >= 0 else None,
                        "vehicle_type_confidence": round(float(type_vec[t_idx]), 4) if t_idx >= 0 else None,
                        "model": "vehicle-attributes-recognition-barrier-0039",
                    }
                    stage_statuses["vehicle_attributes"] = {"state": "ACTIVE", "error": None}
                except Exception as exc:
                    out["attributes_error"] = str(exc)
                    stage_errors["vehicle_attributes"] = str(exc)
                    stage_statuses["vehicle_attributes"] = {"state": "FAILED", "error": str(exc)}
                out["latency_ms"]["attributes_ms"] = round((time.perf_counter() - t0) * 1000.0, 2)

        # 3. VehicleDINO INT8 ONNX (experimental make & model; AI-001 RT-DETR postprocessing)
        if run_make_model:
            if self.dino_sess is None or not self.dino_input_name:
                err_msg = str(
                    (self.stages.get("vehicle_make_model") or {}).get("error")
                    or "Vehicle make/model stage unavailable"
                )
                out["make_model_error"] = err_msg
                stage_errors["vehicle_make_model"] = err_msg
                stage_statuses["vehicle_make_model"] = {"state": "FAILED", "error": err_msg}
            elif w < min_crop_width:
                out["make_model"] = {
                    "skipped_reason": f"crop_width_{w}_below_min_{min_crop_width}",
                    "experimental": True,
                    "model": "vehicledino_dinov2_int8.onnx",
                }
                stage_statuses["vehicle_make_model"] = {
                    "state": "SKIPPED",
                    "error": None,
                    "reason": f"crop_width_{w}_below_min_{min_crop_width}",
                }
            else:
                t0 = time.perf_counter()
                try:
                    blob, expected_box_xyxy = _dino_pp.prepare_vehicledino_letterbox(
                        crop_bgr,
                        target_hw=self.dino_input_hw,
                    )
                    raw_outs = self.dino_sess.run(None, {self.dino_input_name: blob})
                    out_map = {
                        meta.name: raw_outs[i]
                        for i, meta in enumerate(self.dino_sess.get_outputs())
                    }
                    out["make_model"] = _dino_pp.decode_vehicledino_outputs(
                        out_map,
                        makes_labels=self.dino_makes,
                        models_labels=self.dino_models,
                        types_labels=VEHICLEDINO_TYPES,
                        expected_box_xyxy=expected_box_xyxy,
                        model_name="vehicledino_dinov2_int8.onnx",
                    )
                    stage_statuses["vehicle_make_model"] = {"state": "ACTIVE", "error": None}
                except Exception as exc:
                    out["make_model_error"] = str(exc)
                    stage_errors["vehicle_make_model"] = str(exc)
                    stage_statuses["vehicle_make_model"] = {"state": "FAILED", "error": str(exc)}
                out["latency_ms"]["make_model_ms"] = round((time.perf_counter() - t0) * 1000.0, 2)

        requested_stages = [
            name
            for name, flag in (
                ("anpr", run_anpr),
                ("vehicle_attributes", run_attributes),
                ("vehicle_make_model", run_make_model),
            )
            if flag
        ]
        failed_requested = [name for name in requested_stages if name in stage_errors]
        if failed_requested:
            out["degraded"] = True
            if len(failed_requested) >= len(requested_stages):
                out["ok"] = False
                out["error"] = "; ".join(f"{k}: {stage_errors[k]}" for k in failed_requested)

        out["latency_ms"]["total_ms"] = round((time.perf_counter() - t_total_0) * 1000.0, 2)
        return out


def run_inspect(weights_dir: Path, ocr_model: str, provider: str) -> dict[str, Any]:
    pkgs: dict[str, str] = {}
    for name in ("onnxruntime", "openvino", "fast_alpr", "fast_plate_ocr", "cv2", "numpy"):
        try:
            mod = __import__(name)
            pkgs[name] = str(getattr(mod, "__version__", "installed"))
        except Exception as exc:
            pkgs[name] = f"missing: {exc}"

    ov_xml = weights_dir / "openvino_vehicle_attributes" / "vehicle-attributes-recognition-barrier-0039.xml"
    dino_onnx = weights_dir / "vehicledino" / "vehicledino_dinov2_int8.onnx"
    return {
        "worker_available": True,
        "python_version": sys.version.split()[0],
        "packages": pkgs,
        "ocr_model_configured": ocr_model,
        "provider_preference": provider,
        "weights_present": {
            "openvino_vehicle_attributes": ov_xml.is_file(),
            "vehicledino_int8": dino_onnx.is_file(),
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="VIMAS isolated Vehicle Intelligence & ANPR worker")
    parser.add_argument("--inspect", action="store_true")
    parser.add_argument("--serve", action="store_true")
    parser.add_argument("--weights-dir", type=Path, required=True)
    parser.add_argument("--ocr-model", default="cct-s-v2-global-model")
    parser.add_argument("--provider", default="auto")
    parser.add_argument("--min-crop-width", type=int, default=72)
    parser.add_argument("--intra-threads", type=int, default=2)
    parser.add_argument("--enable-anpr", action="store_true")
    parser.add_argument("--enable-attributes", action="store_true")
    parser.add_argument("--enable-make-model", action="store_true")
    parser.add_argument("--manifest-lock", type=Path, default=None)
    parser.add_argument("--allow-downloads", action="store_true")
    args = parser.parse_args()

    if args.inspect:
        print(json.dumps(run_inspect(args.weights_dir, args.ocr_model, args.provider)), flush=True)
        return 0

    if not args.serve:
        print(json.dumps({"ok": False, "error": "Specify --inspect or --serve"}), flush=True)
        return 2

    try:
        rt = VehiclePipelineRuntime(
            weights_dir=args.weights_dir,
            ocr_model=args.ocr_model,
            provider=args.provider,
            intra_threads=args.intra_threads,
            enable_anpr=args.enable_anpr,
            enable_attributes=args.enable_attributes,
            enable_make_model=args.enable_make_model,
            manifest_lock_path=args.manifest_lock,
            allow_downloads=args.allow_downloads,
        )
        print(
            json.dumps(
                {
                    "ok": True,
                    "active_provider": rt.active_provider,
                    "ocr_model": rt.ocr_model,
                    "stages": rt.stages,
                }
            ),
            flush=True,
        )
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}), flush=True)
        return 1

    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError as exc:
            print(json.dumps({"ok": False, "error": f"Invalid JSON: {exc}"}), flush=True)
            continue

        cmd = req.get("cmd")
        if cmd == "shutdown":
            print(json.dumps({"ok": True, "shutdown": True}), flush=True)
            break

        if cmd == "ensure_stage_loaded":
            stage_resp = rt.ensure_stage_loaded(str(req.get("stage") or ""))
            print(json.dumps(stage_resp), flush=True)
            continue

        if cmd == "infer_crops":
            t_batch_0 = time.perf_counter()
            run_anpr = bool(req.get("run_anpr", True))
            run_attrs = bool(req.get("run_attributes", True))
            run_mm = bool(req.get("run_make_model", True))
            min_w = int(req.get("min_crop_width", args.min_crop_width))
            results: list[dict[str, Any]] = []
            alpr_sum = 0.0
            attr_sum = 0.0
            mm_sum = 0.0
            for item in req.get("crops") or []:
                if item.get("empty") or not item.get("jpeg_b64"):
                    results.append({"ok": False, "error": "empty_crop"})
                    continue
                img = _decode_crop(item["jpeg_b64"])
                if img is None:
                    results.append({"ok": False, "error": "decode_failed"})
                    continue
                r = rt.infer_single_crop(
                    img,
                    run_anpr=run_anpr,
                    run_attributes=run_attrs,
                    run_make_model=run_mm,
                    min_crop_width=min_w,
                )
                lat = r.get("latency_ms") or {}
                alpr_sum += float(lat.get("alpr_ms", 0.0))
                attr_sum += float(lat.get("attributes_ms", 0.0))
                mm_sum += float(lat.get("make_model_ms", 0.0))
                results.append(r)
            batch_total = round((time.perf_counter() - t_batch_0) * 1000.0, 2)
            print(
                json.dumps(
                    {
                        "ok": True,
                        "results": results,
                        "batch_latency_ms": {
                            "alpr_ms": round(alpr_sum, 2),
                            "attributes_ms": round(attr_sum, 2),
                            "make_model_ms": round(mm_sum, 2),
                            "total_ms": batch_total,
                        },
                    }
                ),
                flush=True,
            )
        else:
            print(json.dumps({"ok": False, "error": f"Unknown command: {cmd}"}), flush=True)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
