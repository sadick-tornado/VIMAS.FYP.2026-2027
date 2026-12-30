"""RT-DETR postprocessing and padded letterbox preprocessing for VehicleDINO INT8 ONNX.

Resolves ``VIMAS-AUD-AI-001`` (Phase 3 AI/CV):
1. Preserves vehicle crop aspect ratio with a neutral-gray context border instead of
   distorting tight YOLO crops via non-uniform ``cv2.resize(..., (560, 560))``.
2. Parses ``det_classes`` (``[B, 300, 5]`` pre-sigmoid logits) and ``det_boxes``
   (``[B, 300, 4]`` normalized ``[cx, cy, w, h]``) via sigmoid confidence filtering and
   IoU matching against the letterboxed target crop box — eliminating hardcoded
   ``arr[0, 0]`` query reads and background hallucinations on empty/non-vehicle frames.
3. Supports both multi-query attribute exports (``[B, 300, C]``, indexing the matched
   detection query ``best_q``) and pooled single-query exports such as
   ``wms2537/VehicleDINO`` ``vehicledino_dinov2_int8.onnx`` (``[B, 1, C]``), gating
   attribute emission strictly on RT-DETR vehicle detection confirmation and minimum
   target-box IoU.
4. Suppresses CompCars ``"Unknown"`` placeholder slots (index 0 in
   ``vehicledino_makes.json`` and 289 unnamed/``"Unknown"`` slots in
   ``vehicledino_models.json``) and abstains cleanly when softmax confidence is below
   threshold instead of emitting fabricated labels.

This module uses only NumPy and OpenCV so it can be imported directly by both the main
Python 3.15 backend and the isolated Python 3.12 Vehicle AI worker subprocess.
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence

import cv2
import numpy as np

VEHICLEDINO_DET_CLASSES: tuple[str, ...] = ("car", "suv", "truck", "bus", "van")
VEHICLEDINO_TYPES: tuple[str, ...] = ("car", "suv", "truck", "bus", "van", "pickup", "mpv", "other")

IMAGENET_MEAN = np.array([0.485, 0.456, 0.406], dtype=np.float32)
IMAGENET_STD = np.array([0.229, 0.224, 0.225], dtype=np.float32)

DEFAULT_DET_CONF_THRESHOLD = 0.35
DEFAULT_ATTR_CONF_THRESHOLD = 0.45
DEFAULT_MIN_TARGET_IOU = 0.10
DEFAULT_CONTEXT_PAD_RATIO = 0.25

_UNKNOWN_PLACEHOLDERS = frozenset(
    {"", "unknown", "none", "null", "n/a", "na", "unclassified", "other"}
)


def sigmoid(logits: np.ndarray) -> np.ndarray:
    """Numerically stable element-wise sigmoid over float32 arrays."""
    arr = np.asarray(logits, dtype=np.float32)
    clipped = np.clip(arr, -60.0, 60.0)
    return 1.0 / (1.0 + np.exp(-clipped))


def softmax(logits: np.ndarray) -> np.ndarray:
    """Numerically stable 1-D softmax returning probabilities summing to 1."""
    arr = np.asarray(logits, dtype=np.float32).reshape(-1)
    if arr.size == 0:
        return arr
    shifted = arr - float(np.max(arr))
    exps = np.exp(shifted)
    denom = float(np.sum(exps))
    return exps / denom if denom > 0.0 else np.zeros_like(arr)


def clean_vehicledino_label(label: str | None) -> str | None:
    """Suppress empty or CompCars ``'Unknown'`` placeholder labels to ``None``."""
    if label is None:
        return None
    cleaned = str(label).strip()
    if cleaned.lower() in _UNKNOWN_PLACEHOLDERS:
        return None
    return cleaned


def cxcywh_to_xyxy(box: Sequence[float] | np.ndarray) -> tuple[float, float, float, float]:
    """Convert normalized ``[cx, cy, w, h]`` into clamped ``(x1, y1, x2, y2)`` in ``[0, 1]``."""
    cx, cy, bw, bh = (float(box[0]), float(box[1]), float(box[2]), float(box[3]))
    bw = max(0.0, bw)
    bh = max(0.0, bh)
    x1 = max(0.0, min(1.0, cx - 0.5 * bw))
    y1 = max(0.0, min(1.0, cy - 0.5 * bh))
    x2 = max(x1, min(1.0, cx + 0.5 * bw))
    y2 = max(y1, min(1.0, cy + 0.5 * bh))
    return (x1, y1, x2, y2)


def box_iou_xyxy(
    box_a: tuple[float, float, float, float],
    box_b: tuple[float, float, float, float],
) -> float:
    """Compute Intersection-over-Union between two ``(x1, y1, x2, y2)`` boxes."""
    ix1 = max(box_a[0], box_b[0])
    iy1 = max(box_a[1], box_b[1])
    ix2 = min(box_a[2], box_b[2])
    iy2 = min(box_a[3], box_b[3])
    inter = max(0.0, ix2 - ix1) * max(0.0, iy2 - iy1)
    if inter <= 0.0:
        return 0.0
    area_a = max(0.0, box_a[2] - box_a[0]) * max(0.0, box_a[3] - box_a[1])
    area_b = max(0.0, box_b[2] - box_b[0]) * max(0.0, box_b[3] - box_b[1])
    denom = area_a + area_b - inter
    return float(inter / denom) if denom > 0.0 else 0.0


def prepare_vehicledino_letterbox(
    crop_bgr: np.ndarray,
    *,
    target_hw: tuple[int, int] = (560, 560),
    context_pad_ratio: float = DEFAULT_CONTEXT_PAD_RATIO,
    pad_bgr: tuple[int, int, int] = (114, 114, 114),
) -> tuple[np.ndarray, tuple[float, float, float, float]]:
    """Resize ``crop_bgr`` with preserved aspect ratio onto a padded ``target_hw`` canvas.

    Returns ``(blob_nchw_float32, expected_box_xyxy_norm)`` where:
    - ``blob_nchw_float32`` has shape ``(1, 3, target_h, target_w)`` in RGB ImageNet-normalized
      float32 format.
    - ``expected_box_xyxy_norm`` is the exact normalized ``(x1, y1, x2, y2)`` region occupied
      by the vehicle crop inside the canvas for RT-DETR query-to-target IoU disambiguation.
    """
    if crop_bgr is None or crop_bgr.size == 0 or crop_bgr.ndim < 2:
        raise ValueError("crop_bgr must be a non-empty image array")

    th, tw = int(target_hw[0]), int(target_hw[1])
    if th <= 0 or tw <= 0:
        raise ValueError(f"Invalid target_hw: {target_hw}")

    src_h, src_w = int(crop_bgr.shape[0]), int(crop_bgr.shape[1])
    pad_r = max(0.0, min(0.45, float(context_pad_ratio)))

    # Reserve symmetric context padding around the scaled crop so RT-DETR receives
    # realistic scene margins instead of edge-clipped full-frame distortion.
    inner_scale_budget = 1.0 / (1.0 + 2.0 * pad_r)
    max_inner_w = max(1, int(round(tw * inner_scale_budget)))
    max_inner_h = max(1, int(round(th * inner_scale_budget)))

    scale = min(max_inner_w / max(1, src_w), max_inner_h / max(1, src_h))
    new_w = max(1, min(tw, int(round(src_w * scale))))
    new_h = max(1, min(th, int(round(src_h * scale))))

    interp = cv2.INTER_AREA if scale < 1.0 else cv2.INTER_LINEAR
    resized = cv2.resize(crop_bgr, (new_w, new_h), interpolation=interp)

    canvas = np.full((th, tw, 3), pad_bgr, dtype=np.uint8)
    left = (tw - new_w) // 2
    top = (th - new_h) // 2
    canvas[top : top + new_h, left : left + new_w] = resized

    rgb = cv2.cvtColor(canvas, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
    norm = (rgb - IMAGENET_MEAN) / IMAGENET_STD
    blob = np.ascontiguousarray(norm.transpose(2, 0, 1)[None, ...], dtype=np.float32)

    expected_box_xyxy = (
        left / float(tw),
        top / float(th),
        (left + new_w) / float(tw),
        (top + new_h) / float(th),
    )
    return blob, expected_box_xyxy


def _select_attribute_vector(
    tensor: Any,
    *,
    best_query_idx: int,
    num_det_queries: int,
) -> tuple[np.ndarray | None, str]:
    """Select the attribute logit vector corresponding to ``best_query_idx``.

    Handles:
    - Multi-query attribute heads ``[B, N, C]`` where ``N == num_det_queries`` (aligned RT-DETR
      query indexing via ``arr[0, best_query_idx]``).
    - Pooled single-vehicle attribute heads ``[B, 1, C]`` (e.g. ``wms2537/VehicleDINO``
      ``vehicledino_dinov2_int8.onnx``), gated strictly by prior detection confirmation.
    - 2-D ``[B, C]`` or 1-D ``[C]`` single-vehicle heads.
    """
    arr = np.asarray(tensor, dtype=np.float32)
    if arr.size == 0:
        return None, "empty"
    if arr.ndim == 3:
        q_dim = int(arr.shape[1])
        if arr.shape[0] < 1 or q_dim < 1:
            return None, "empty"
        if num_det_queries > 0 and q_dim == num_det_queries:
            if 0 <= best_query_idx < q_dim:
                return arr[0, best_query_idx], "aligned_det_query"
            return None, "query_index_out_of_range"
        if q_dim == 1:
            return arr[0, 0], "pooled_single_query"
        if 0 <= best_query_idx < q_dim:
            return arr[0, best_query_idx], "indexed_partial_query"
        return None, "attribute_query_dimension_mismatch"
    if arr.ndim == 2 and arr.shape[0] >= 1:
        return arr[0], "pooled_single_query"
    if arr.ndim == 1:
        return arr, "pooled_single_query"
    return None, "unsupported_rank"


def _decode_class_head(
    logits_vec: np.ndarray | None,
    labels: Sequence[str],
    *,
    conf_threshold: float,
) -> tuple[str | None, float | None, str | None]:
    """Decode one classification head with softmax, ``Unknown`` filtering, and abstention.

    Returns ``(clean_label, confidence_if_emitted, abstain_reason)``.
    """
    if logits_vec is None or logits_vec.size == 0:
        return None, None, "missing_head_output"
    probs = softmax(logits_vec)
    if probs.size == 0:
        return None, None, "empty_probabilities"
    idx = int(np.argmax(probs))
    conf = round(float(probs[idx]), 4)
    raw_label = labels[idx] if idx < len(labels) else None
    clean_label = clean_vehicledino_label(raw_label)
    if clean_label is None:
        return None, None, "unknown_or_placeholder_label"
    if conf < conf_threshold:
        return None, None, f"confidence_{conf:.4f}_below_{conf_threshold:.2f}"
    return clean_label, conf, None


def decode_vehicledino_outputs(
    out_map: Mapping[str, Any],
    *,
    makes_labels: Sequence[str],
    models_labels: Sequence[str],
    types_labels: Sequence[str] = VEHICLEDINO_TYPES,
    expected_box_xyxy: tuple[float, float, float, float] | None = None,
    det_conf_threshold: float = DEFAULT_DET_CONF_THRESHOLD,
    attr_conf_threshold: float = DEFAULT_ATTR_CONF_THRESHOLD,
    min_target_iou: float = DEFAULT_MIN_TARGET_IOU,
    model_name: str = "vehicledino_dinov2_int8.onnx",
) -> dict[str, Any]:
    """Decode VehicleDINO RT-DETR outputs safely without hardcoded query-0 reads.

    1. Requires ``det_classes`` confirmation (sigmoid max score >= ``det_conf_threshold``).
    2. Selects the RT-DETR query matching the centered target crop via ``det_boxes`` IoU
       weighting (``det_score * (0.5 + 0.5 * iou)``) when ``det_boxes`` and
       ``expected_box_xyxy`` are available; rejects corner distractors below ``min_target_iou``.
    3. Indexes attribute heads by ``best_q`` (for multi-query heads) or uses the confirmed
       pooled head (for ``[1, 1, C]`` heads).
    4. Suppresses ``"Unknown"`` labels and low-confidence predictions (< ``attr_conf_threshold``).
    """
    base: dict[str, Any] = {
        "vehicle_make": None,
        "vehicle_make_confidence": None,
        "vehicle_model": None,
        "vehicle_model_confidence": None,
        "vehicle_dino_type": None,
        "vehicle_dino_type_confidence": None,
        "det_class": None,
        "det_confidence": None,
        "selected_query_index": None,
        "selected_box_xyxy": None,
        "target_iou": None,
        "attribute_head_mode": None,
        "abstained": False,
        "abstain_reason": None,
        "experimental": True,
        "model": model_name,
    }

    if "det_classes" not in out_map:
        base["abstained"] = True
        base["abstain_reason"] = "missing_det_classes_output"
        return base

    det_cls_arr = np.asarray(out_map["det_classes"], dtype=np.float32)
    if det_cls_arr.ndim != 3 or det_cls_arr.shape[0] < 1 or det_cls_arr.shape[1] < 1:
        base["abstained"] = True
        base["abstain_reason"] = "invalid_det_classes_shape"
        return base

    det_logits = det_cls_arr[0]  # (Q, C_det)
    num_queries = int(det_logits.shape[0])
    det_probs = sigmoid(det_logits)
    query_scores = np.max(det_probs, axis=-1)
    query_cls_ids = np.argmax(det_probs, axis=-1)

    max_det_score = float(np.max(query_scores)) if query_scores.size > 0 else 0.0
    base["det_confidence"] = round(max_det_score, 4)

    passing_indices = np.where(query_scores >= float(det_conf_threshold))[0]
    if passing_indices.size == 0:
        base["abstained"] = True
        base["abstain_reason"] = (
            f"no_vehicle_detected_above_threshold({max_det_score:.4f}<{det_conf_threshold:.2f})"
        )
        return base

    det_boxes_2d: np.ndarray | None = None
    if "det_boxes" in out_map:
        boxes_arr = np.asarray(out_map["det_boxes"], dtype=np.float32)
        if boxes_arr.ndim == 3 and boxes_arr.shape[0] >= 1 and boxes_arr.shape[1] == num_queries and boxes_arr.shape[2] >= 4:
            det_boxes_2d = boxes_arr[0]

    best_q = -1
    best_rank = -1.0
    best_iou: float | None = None
    best_box_xyxy: tuple[float, float, float, float] | None = None

    for q_raw in passing_indices:
        q = int(q_raw)
        score_q = float(query_scores[q])
        box_xyxy = cxcywh_to_xyxy(det_boxes_2d[q]) if det_boxes_2d is not None else None
        if box_xyxy is not None and expected_box_xyxy is not None:
            iou_q = box_iou_xyxy(box_xyxy, expected_box_xyxy)
            if iou_q < float(min_target_iou):
                continue
            # Prefer detections overlapping the centered target vehicle crop over corner distractors.
            rank_q = score_q * (0.25 + 0.75 * iou_q)
        else:
            iou_q = None
            rank_q = score_q

        if rank_q > best_rank:
            best_rank = rank_q
            best_q = q
            best_iou = iou_q
            best_box_xyxy = box_xyxy

    if best_q < 0:
        base["abstained"] = True
        base["abstain_reason"] = "no_detection_overlapping_target_crop"
        return base

    det_score = round(float(query_scores[best_q]), 4)
    det_cls_id = int(query_cls_ids[best_q])
    base["selected_query_index"] = best_q
    base["det_confidence"] = det_score
    base["det_class"] = (
        VEHICLEDINO_DET_CLASSES[det_cls_id]
        if 0 <= det_cls_id < len(VEHICLEDINO_DET_CLASSES)
        else f"det_class_{det_cls_id}"
    )
    if best_box_xyxy is not None:
        base["selected_box_xyxy"] = [round(v, 4) for v in best_box_xyxy]
    if best_iou is not None:
        base["target_iou"] = round(float(best_iou), 4)

    head_modes: set[str] = set()
    abstain_reasons: list[str] = []

    if "makes" in out_map:
        vec, mode = _select_attribute_vector(
            out_map["makes"], best_query_idx=best_q, num_det_queries=num_queries
        )
        head_modes.add(mode)
        make_lbl, make_conf, make_reason = _decode_class_head(
            vec, makes_labels, conf_threshold=float(attr_conf_threshold)
        )
        base["vehicle_make"] = make_lbl
        base["vehicle_make_confidence"] = make_conf
        if make_reason:
            abstain_reasons.append(f"make:{make_reason}")

    if "models" in out_map:
        vec, mode = _select_attribute_vector(
            out_map["models"], best_query_idx=best_q, num_det_queries=num_queries
        )
        head_modes.add(mode)
        model_lbl, model_conf, model_reason = _decode_class_head(
            vec, models_labels, conf_threshold=float(attr_conf_threshold)
        )
        base["vehicle_model"] = model_lbl
        base["vehicle_model_confidence"] = model_conf
        if model_reason:
            abstain_reasons.append(f"model:{model_reason}")

    if "vehicle_types" in out_map:
        vec, mode = _select_attribute_vector(
            out_map["vehicle_types"], best_query_idx=best_q, num_det_queries=num_queries
        )
        head_modes.add(mode)
        type_lbl, type_conf, type_reason = _decode_class_head(
            vec, types_labels, conf_threshold=float(attr_conf_threshold)
        )
        base["vehicle_dino_type"] = type_lbl
        base["vehicle_dino_type_confidence"] = type_conf
        if type_reason:
            abstain_reasons.append(f"type:{type_reason}")

    if head_modes:
        base["attribute_head_mode"] = (
            next(iter(head_modes)) if len(head_modes) == 1 else ",".join(sorted(head_modes))
        )

    if base["vehicle_make"] is None and base["vehicle_model"] is None:
        base["abstained"] = True
        base["abstain_reason"] = ";".join(abstain_reasons) if abstain_reasons else "no_confident_make_or_model"

    return base
