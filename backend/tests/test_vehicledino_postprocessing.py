"""Phase 3 AI/CV Regression Tests for VehicleDINO INT8 RT-DETR Postprocessing (VIMAS-AUD-AI-001).

Verifies:
1. Aspect-ratio-preserving padded letterbox preprocessing (``prepare_vehicledino_letterbox``)
   returns exact normalized target-box coordinates without stretching vehicle crops.
2. RT-DETR detection decoding (``decode_vehicledino_outputs``) filters ``det_classes`` via
   sigmoid confidence threshold and selects non-zero query indices (never hardcoded slot 0).
3. Target-box IoU disambiguation prefers the centered target vehicle over higher-scoring
   corner distractors and abstains when no detection overlaps the target crop.
4. Empty/non-vehicle frames with negative pre-sigmoid ``det_classes`` logits cleanly abstain.
5. Pooled single-query attribute exports (``[1, 1, C]``, matching ``wms2537/VehicleDINO``
   ``vehicledino_dinov2_int8.onnx``) gate behind confirmed detection, suppress CompCars
   ``"Unknown"`` placeholder slots, and abstain below attribute confidence threshold.
6. ``VehicleIntelligenceSession`` lazy ``ensure_stage_loaded`` IPC dynamically loads
   disabled stages only when ``ENABLE_EXPERIMENTAL_VEHICLEDINO`` allows it.
"""

from __future__ import annotations

import io
import json
from pathlib import Path

import numpy as np

from app.core.ai_containment import VEHICLEDINO_DISABLED_NOTICE
from app.core.config import settings
from app.services.ai.vehicle_runtime import VehicleIntelligenceSession
from app.services.ai.vehicledino_postprocess import (
    DEFAULT_ATTR_CONF_THRESHOLD,
    DEFAULT_DET_CONF_THRESHOLD,
    VEHICLEDINO_TYPES,
    clean_vehicledino_label,
    decode_vehicledino_outputs,
    prepare_vehicledino_letterbox,
)


def test_letterbox_preserves_aspect_ratio_and_context_padding():
    # Wide vehicle crop (400 x 120, aspect ~3.33:1)
    wide_crop = np.full((120, 400, 3), (30, 80, 210), dtype=np.uint8)
    blob, box = prepare_vehicledino_letterbox(wide_crop, target_hw=(560, 560), context_pad_ratio=0.25)

    assert blob.shape == (1, 3, 560, 560)
    assert blob.dtype == np.float32
    x1, y1, x2, y2 = box
    # Context padding guarantees margins around the crop (never full [0, 1] stretched frame)
    assert 0.10 <= x1 < x2 <= 0.90
    assert 0.10 <= y1 < y2 <= 0.90
    placed_aspect = (x2 - x1) / (y2 - y1)
    assert abs(placed_aspect - (400.0 / 120.0)) < 0.08

    # Tall crop (120 x 360, aspect ~0.33:1)
    tall_crop = np.full((360, 120, 3), (200, 100, 40), dtype=np.uint8)
    blob_t, box_t = prepare_vehicledino_letterbox(tall_crop, target_hw=(560, 560), context_pad_ratio=0.25)
    assert blob_t.shape == (1, 3, 560, 560)
    tx1, ty1, tx2, ty2 = box_t
    assert abs(((tx2 - tx1) / (ty2 - ty1)) - (120.0 / 360.0)) < 0.05


def test_decode_selects_non_zero_query_via_sigmoid_det_classes():
    num_q = 300
    det_classes = np.full((1, num_q, 5), -8.0, dtype=np.float32)
    det_boxes = np.full((1, num_q, 4), [0.05, 0.05, 0.05, 0.05], dtype=np.float32)
    makes = np.full((1, num_q, 5), -5.0, dtype=np.float32)
    models = np.full((1, num_q, 6), -5.0, dtype=np.float32)
    vtypes = np.full((1, num_q, 8), -5.0, dtype=np.float32)

    # Plant a deceptive decoy at query slot 0 (which old buggy arr[0, 0] code always read!)
    makes[0, 0, 1] = 12.0  # WrongMake
    models[0, 0, 1] = 12.0  # WrongModel

    # Real target detection lives at query index 137 centered in the letterboxed frame
    det_classes[0, 137, 2] = 4.0  # truck -> sigmoid ~0.9820
    det_boxes[0, 137] = [0.50, 0.50, 0.60, 0.50]
    makes[0, 137, 2] = 9.0  # Toyota
    models[0, 137, 3] = 9.5  # Hilux
    vtypes[0, 137, 5] = 8.0  # pickup

    res = decode_vehicledino_outputs(
        {
            "det_classes": det_classes,
            "det_boxes": det_boxes,
            "makes": makes,
            "models": models,
            "vehicle_types": vtypes,
        },
        makes_labels=["Unknown", "WrongMake", "Toyota", "Honda", "Isuzu"],
        models_labels=["Unknown", "WrongModel", "Corolla", "Hilux", "Civic", "Unknown"],
        types_labels=VEHICLEDINO_TYPES,
        expected_box_xyxy=(0.20, 0.25, 0.80, 0.75),
    )

    assert res["abstained"] is False
    assert res["selected_query_index"] == 137
    assert res["det_class"] == "truck"
    assert res["det_confidence"] >= 0.98
    assert res["target_iou"] == 1.0
    assert res["attribute_head_mode"] == "aligned_det_query"
    assert res["vehicle_make"] == "Toyota"
    assert res["vehicle_model"] == "Hilux"
    assert res["vehicle_dino_type"] == "pickup"
    assert res["experimental"] is True


def test_decode_prefers_centered_target_over_corner_distractor():
    num_q = 300
    det_classes = np.full((1, num_q, 5), -9.0, dtype=np.float32)
    det_boxes = np.full((1, num_q, 4), [0.05, 0.05, 0.05, 0.05], dtype=np.float32)
    makes = np.full((1, num_q, 4), -5.0, dtype=np.float32)
    models = np.full((1, num_q, 4), -5.0, dtype=np.float32)

    # Query 12: slightly higher det score, but located in far top-left corner (zero overlap with target)
    det_classes[0, 12, 0] = 3.5  # sigmoid 0.9707
    det_boxes[0, 12] = [0.05, 0.05, 0.08, 0.08]
    makes[0, 12, 1] = 10.0  # CornerDistractorMake
    models[0, 12, 1] = 10.0

    # Query 88: centered vehicle matching expected_box_xyxy
    det_classes[0, 88, 1] = 1.8  # sigmoid 0.8581
    det_boxes[0, 88] = [0.50, 0.50, 0.58, 0.48]
    makes[0, 88, 2] = 10.0  # Nissan
    models[0, 88, 2] = 10.0  # X-Trail

    res = decode_vehicledino_outputs(
        {"det_classes": det_classes, "det_boxes": det_boxes, "makes": makes, "models": models},
        makes_labels=["Unknown", "Distractor", "Nissan", "Suzuki"],
        models_labels=["Unknown", "DistractorM", "X-Trail", "Swift"],
        expected_box_xyxy=(0.20, 0.25, 0.80, 0.75),
    )
    assert res["abstained"] is False
    assert res["selected_query_index"] == 88
    assert res["vehicle_make"] == "Nissan"
    assert res["vehicle_model"] == "X-Trail"

    # If ONLY the corner distractor exists, abstain cleanly
    det_classes[0, 88, 1] = -9.0
    res_only_corner = decode_vehicledino_outputs(
        {"det_classes": det_classes, "det_boxes": det_boxes, "makes": makes, "models": models},
        makes_labels=["Unknown", "Distractor", "Nissan", "Suzuki"],
        models_labels=["Unknown", "DistractorM", "X-Trail", "Swift"],
        expected_box_xyxy=(0.20, 0.25, 0.80, 0.75),
    )
    assert res_only_corner["abstained"] is True
    assert res_only_corner["abstain_reason"] == "no_detection_overlapping_target_crop"
    assert res_only_corner["vehicle_make"] is None
    assert res_only_corner["vehicle_model"] is None


def test_decode_abstains_on_non_vehicle_negative_logits():
    # Matches observed real blank-frame output from vehicledino_dinov2_int8.onnx (max logit -1.697)
    det_classes = np.full((1, 300, 5), -11.0, dtype=np.float32)
    det_classes[0, 42, 0] = -1.697
    det_boxes = np.full((1, 300, 4), [0.5, 0.5, 0.5, 0.5], dtype=np.float32)
    # Even if pooled makes head has a sharp spike, det gate MUST abstain
    makes = np.full((1, 1, 4), -10.0, dtype=np.float32)
    makes[0, 0, 2] = 5.0
    models = np.full((1, 1, 4), -10.0, dtype=np.float32)
    models[0, 0, 2] = 5.0

    res = decode_vehicledino_outputs(
        {"det_classes": det_classes, "det_boxes": det_boxes, "makes": makes, "models": models},
        makes_labels=["Unknown", "Audi", "Toyota", "Honda"],
        models_labels=["Unknown", "A4", "Corolla", "Civic"],
        expected_box_xyxy=(0.2, 0.2, 0.8, 0.8),
        det_conf_threshold=DEFAULT_DET_CONF_THRESHOLD,
    )
    assert res["abstained"] is True
    assert res["selected_query_index"] is None
    assert res["vehicle_make"] is None
    assert res["vehicle_model"] is None
    assert res["det_confidence"] < DEFAULT_DET_CONF_THRESHOLD
    assert "no_vehicle_detected_above_threshold" in str(res["abstain_reason"])


def test_pooled_head_unknown_suppression_and_confidence_abstention():
    assert clean_vehicledino_label("Unknown") is None
    assert clean_vehicledino_label("  unknown  ") is None
    assert clean_vehicledino_label("other") is None
    assert clean_vehicledino_label("") is None
    assert clean_vehicledino_label("Toyota") == "Toyota"

    det_classes = np.full((1, 300, 5), -9.0, dtype=np.float32)
    det_classes[0, 55, 0] = 3.0  # confirmed car
    det_boxes = np.full((1, 300, 4), [0.5, 0.5, 0.6, 0.6], dtype=np.float32)

    # Case A: both make (index 0) and model (index 6) resolve to CompCars "Unknown" placeholders
    makes_unk = np.full((1, 1, 4), -5.0, dtype=np.float32)
    makes_unk[0, 0, 0] = 9.0
    models_unk = np.full((1, 1, 8), -5.0, dtype=np.float32)
    models_unk[0, 0, 6] = 9.0

    res_unk = decode_vehicledino_outputs(
        {"det_classes": det_classes, "det_boxes": det_boxes, "makes": makes_unk, "models": models_unk},
        makes_labels=["Unknown", "Toyota", "Honda", "Ford"],
        models_labels=["Unknown", "A3", "A4", "A6", "Q3", "Q5", "Unknown", "Civic"],
        expected_box_xyxy=(0.2, 0.2, 0.8, 0.8),
    )
    assert res_unk["attribute_head_mode"] == "pooled_single_query"
    assert res_unk["vehicle_make"] is None
    assert res_unk["vehicle_model"] is None
    assert res_unk["abstained"] is True
    assert "unknown_or_placeholder_label" in str(res_unk["abstain_reason"])

    # Case B: high-confidence make ("Honda") + low-confidence uniform model (< 0.45) -> make emitted, model abstains
    makes_ok = np.full((1, 1, 4), -5.0, dtype=np.float32)
    makes_ok[0, 0, 2] = 9.0  # Honda ~1.0
    models_flat = np.zeros((1, 1, 8), dtype=np.float32)
    models_flat[0, 0, 7] = 0.2  # softmax prob ~0.15 < 0.45

    res_partial = decode_vehicledino_outputs(
        {"det_classes": det_classes, "det_boxes": det_boxes, "makes": makes_ok, "models": models_flat},
        makes_labels=["Unknown", "Toyota", "Honda", "Ford"],
        models_labels=["Unknown", "A3", "A4", "A6", "Q3", "Q5", "Unknown", "Civic"],
        expected_box_xyxy=(0.2, 0.2, 0.8, 0.8),
        attr_conf_threshold=DEFAULT_ATTR_CONF_THRESHOLD,
    )
    assert res_partial["abstained"] is False
    assert res_partial["vehicle_make"] == "Honda"
    assert res_partial["vehicle_make_confidence"] >= 0.99
    assert res_partial["vehicle_model"] is None
    assert res_partial["vehicle_model_confidence"] is None


def test_runtime_lazy_ensure_stage_loaded_ipc_and_policy_gate(monkeypatch):
    # 1. Policy OFF (default): ensure_stage_loaded("vehicle_make_model") fails closed immediately
    monkeypatch.setattr(settings, "enable_experimental_vehicledino", False)
    sess_blocked = VehicleIntelligenceSession()
    resp_blocked = sess_blocked.ensure_stage_loaded("vehicle_make_model")
    assert resp_blocked["ok"] is False
    assert resp_blocked["error"] == VEHICLEDINO_DISABLED_NOTICE

    # 2. Policy ON + worker started with vehicle_make_model disabled -> lazy ensure_stage_loaded IPC fires before infer_crops
    monkeypatch.setattr(settings, "enable_experimental_vehicledino", True)
    sent_commands: list[dict] = []

    class _FakeStdin:
        def write(self, data: str) -> int:
            for line in data.splitlines():
                if line.strip():
                    sent_commands.append(json.loads(line))
            return len(data)

        def flush(self) -> None:
            pass

    class _FakeProc:
        def __init__(self) -> None:
            self.stdin = _FakeStdin()
            self.stdout = io.StringIO(
                json.dumps(
                    {
                        "ok": True,
                        "active_provider": "CPUExecutionProvider",
                        "stages": {
                            "anpr": {"enabled": True, "ready": True},
                            "vehicle_attributes": {"enabled": True, "ready": True},
                            "vehicle_make_model": {"enabled": False, "ready": False, "experimental": True},
                        },
                    }
                )
                + "\n"
                + json.dumps(
                    {
                        "ok": True,
                        "stage": "vehicle_make_model",
                        "already_loaded": False,
                        "stage_info": {"enabled": True, "ready": True, "experimental": True},
                        "stages": {
                            "anpr": {"enabled": True, "ready": True},
                            "vehicle_attributes": {"enabled": True, "ready": True},
                            "vehicle_make_model": {"enabled": True, "ready": True, "experimental": True},
                        },
                    }
                )
                + "\n"
                + json.dumps(
                    {
                        "ok": True,
                        "results": [
                            {
                                "ok": True,
                                "make_model": {
                                    "vehicle_make": "Toyota",
                                    "vehicle_model": "Hilux",
                                    "abstained": False,
                                    "experimental": True,
                                },
                            }
                        ],
                        "batch_latency_ms": {"make_model_ms": 120.0},
                    }
                )
                + "\n"
            )
            self.stderr = io.StringIO("")

        def poll(self):
            return None

        def terminate(self):
            pass

        def wait(self, timeout=None):
            return 0

    import subprocess

    monkeypatch.setattr(subprocess, "Popen", lambda *a, **kw: _FakeProc())
    sess = VehicleIntelligenceSession(
        python_executable=Path("/bin/sh"),
        anpr_enabled=True,
        attributes_enabled=True,
        make_model_enabled=False,
    )
    crop = np.full((120, 180, 3), 150, dtype=np.uint8)
    results = sess.infer_vehicle_crops([crop], run_anpr=False, run_attributes=False, run_make_model=True)

    assert len(sent_commands) == 2
    assert sent_commands[0] == {"cmd": "ensure_stage_loaded", "stage": "vehicle_make_model"}
    assert sent_commands[1]["cmd"] == "infer_crops"
    assert sent_commands[1]["run_make_model"] is True
    assert results[0]["make_model"]["vehicle_make"] == "Toyota"
    assert sess.status()["stages"]["vehicle_make_model"]["ready"] is True
    sess.unload()
