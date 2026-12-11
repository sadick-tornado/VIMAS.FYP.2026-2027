"""Evaluate a trained Fire & Smoke model on a held-out test dataset.

Supports two evaluation engines:
1. ``ultralytics`` (default for Phase 5C GPU/held-out evaluation):
   - Reuses ``train_fire_smoke`` runtime YAML generation & ``check_det_dataset`` checks
   - Verifies checkpoint SHA-256 before and after evaluation (never modifies weights)
   - Enforces held-out ``test`` split isolation (refuses ``train``; requires opt-in for ``val``)
   - Inspects category balance (including ``fire_only`` small-sample limitation reporting)
   - Runs ``YOLO.val(split="test", plots=True)`` to extract overall & per-class
     Precision, Recall, F1, mAP50, mAP50-95, 3x3 confusion matrix, PR/F1 curves, and speed
   - Generates representative annotated prediction previews across test categories
   - Writes Markdown + JSON reports, ``SHA256SUMS.txt``, and atomically verified Drive export
2. ``detector`` (VIMAS ``FireSmokeDetector`` frame-by-frame IoU evaluator):
   - Works with any ``FireSmokeDetector``-compatible checkpoint (``.pt`` or ``.onnx``)
"""

from __future__ import annotations

import argparse
from collections import defaultdict
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import json
from pathlib import Path
import platform
import shutil
import sys
from typing import Any

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

try:
    from .train_fire_smoke import (
        PROTECTED_WEIGHTS_NAME,
        _validate_resolved_splits_exist,
        atomic_copy_file,
        atomic_write_json,
        atomic_write_text,
        file_digest_info,
        prepare_effective_data_yaml,
        resolve_data_yaml_splits,
        sha256_file,
        verify_ultralytics_dataset,
    )
    from .validate_dataset import CANONICAL_CLASSES, IMAGE_EXTENSIONS, load_class_mapping_from_yaml
except ImportError:  # pragma: no cover - direct script execution
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from train_fire_smoke import (
        PROTECTED_WEIGHTS_NAME,
        _validate_resolved_splits_exist,
        atomic_copy_file,
        atomic_write_json,
        atomic_write_text,
        file_digest_info,
        prepare_effective_data_yaml,
        resolve_data_yaml_splits,
        sha256_file,
        verify_ultralytics_dataset,
    )
    from validate_dataset import CANONICAL_CLASSES, IMAGE_EXTENSIONS, load_class_mapping_from_yaml

CLASS_NAMES = ("fire", "smoke")
IOU_THRESHOLDS_50_95 = [round(0.50 + 0.05 * i, 2) for i in range(10)]
SMALL_FIRE_ONLY_THRESHOLD = 30
PLOT_EXTENSIONS: frozenset[str] = frozenset({".png", ".jpg", ".jpeg"})


@dataclass
class EvaluationConfig:
    model: str
    data: str
    output_dir: str
    split: str = "test"
    imgsz: int = 640
    batch: int = 16
    conf: float = 0.001
    iou: float = 0.60
    vis_conf: float = 0.25
    samples_per_category: int = 4
    device: str = "0"
    workers: int = 2
    expected_model_sha256: str | None = None
    expected_test_counts: dict[str, int] | None = None
    runtime_data_yaml: str | None = None
    export_dir: str | None = None
    summary_out: str | None = None
    allow_cpu: bool = False
    allow_val_split: bool = False
    overwrite: bool = False


def compute_iou_xyxy(box_a: tuple[float, float, float, float], box_b: tuple[float, float, float, float]) -> float:
    """Compute IoU between two normalized or pixel (x1, y1, x2, y2) boxes."""
    ax1, ay1, ax2, ay2 = box_a
    bx1, by1, bx2, by2 = box_b
    ix1 = max(ax1, bx1)
    iy1 = max(ay1, by1)
    ix2 = min(ax2, bx2)
    iy2 = min(ay2, by2)
    iw = max(0.0, ix2 - ix1)
    ih = max(0.0, iy2 - iy1)
    inter = iw * ih
    if inter <= 0.0:
        return 0.0
    area_a = max(0.0, ax2 - ax1) * max(0.0, ay2 - ay1)
    area_b = max(0.0, bx2 - bx1) * max(0.0, by2 - by1)
    union = area_a + area_b - inter
    return inter / union if union > 0.0 else 0.0


def load_yolo_ground_truth(label_path: Path) -> list[dict[str, Any]]:
    """Load canonical {0: fire, 1: smoke} normalized xyxy ground-truth boxes."""
    if not label_path.is_file():
        return []
    boxes: list[dict[str, Any]] = []
    for line in label_path.read_text(encoding="utf-8").splitlines():
        parts = line.strip().split()
        if len(parts) != 5:
            continue
        cls_id = int(float(parts[0]))
        if cls_id not in CANONICAL_CLASSES:
            continue
        xc, yc, w, h = (float(parts[1]), float(parts[2]), float(parts[3]), float(parts[4]))
        boxes.append(
            {
                "class_id": cls_id,
                "class_name": CANONICAL_CLASSES[cls_id],
                "bbox": (max(0.0, xc - w / 2.0), max(0.0, yc - h / 2.0), min(1.0, xc + w / 2.0), min(1.0, yc + h / 2.0)),
            }
        )
    return boxes


def _compute_ap(recalls: np.ndarray, precisions: np.ndarray) -> float:
    """Compute area under Precision-Recall curve using 101-point COCO interpolation."""
    if recalls.size == 0:
        return 0.0
    mrec = np.concatenate(([0.0], recalls, [1.0]))
    mpre = np.concatenate(([1.0], precisions, [0.0]))
    for i in range(mpre.size - 2, -1, -1):
        mpre[i] = max(mpre[i], mpre[i + 1])
    recall_grid = np.linspace(0.0, 1.0, 101)
    interp_prec = np.interp(recall_grid, mrec, mpre)
    return float(np.mean(interp_prec))


def evaluate_predictions(
    records: list[dict[str, Any]],
    *,
    iou_threshold: float = 0.50,
) -> dict[str, Any]:
    """Compute detection metrics, confusion matrix, PR curves, and FP/FN examples.

    Each record must contain:
        - image: str
        - ground_truth: list[{"class_name": str, "bbox": (x1, y1, x2, y2)}]
        - predictions: list[{"class_name": str, "confidence": float, "bbox": (x1, y1, x2, y2)}]
        - optional tags: list[str]
    """
    confusion_labels = ["fire", "smoke", "background"]
    cm_index = {name: idx for idx, name in enumerate(confusion_labels)}
    confusion_matrix = [[0, 0, 0] for _ in range(3)]  # rows=gt, cols=pred

    false_positives: list[dict[str, Any]] = []
    false_negatives: list[dict[str, Any]] = []

    per_class_metrics: dict[str, Any] = {}
    pr_curves: dict[str, list[dict[str, float]]] = {}

    for cls_name in CLASS_NAMES:
        # Gather all predictions of this class across all images sorted by descending confidence
        all_preds: list[tuple[float, int, tuple[float, float, float, float]]] = []
        gt_by_image: dict[int, list[tuple[float, float, float, float]]] = {}
        total_gt = 0

        for img_idx, rec in enumerate(records):
            gts = [g["bbox"] for g in rec["ground_truth"] if g["class_name"] == cls_name]
            gt_by_image[img_idx] = gts
            total_gt += len(gts)
            for pred in rec["predictions"]:
                if pred["class_name"] == cls_name:
                    all_preds.append((float(pred["confidence"]), img_idx, tuple(pred["bbox"])))

        all_preds.sort(key=lambda item: item[0], reverse=True)

        ap_per_iou: list[float] = []
        tp_at_base: np.ndarray | None = None
        fp_at_base: np.ndarray | None = None
        confs_at_base: list[float] = [p[0] for p in all_preds]

        for thr in IOU_THRESHOLDS_50_95:
            matched: dict[int, set[int]] = defaultdict(set)
            tp = np.zeros(len(all_preds), dtype=np.float64)
            fp = np.zeros(len(all_preds), dtype=np.float64)

            for idx, (conf, img_idx, pred_box) in enumerate(all_preds):
                best_iou = 0.0
                best_gt_idx = -1
                for gt_idx, gt_box in enumerate(gt_by_image[img_idx]):
                    if gt_idx in matched[img_idx]:
                        continue
                    iou = compute_iou_xyxy(pred_box, gt_box)
                    if iou > best_iou:
                        best_iou = iou
                        best_gt_idx = gt_idx
                if best_iou >= thr and best_gt_idx >= 0:
                    matched[img_idx].add(best_gt_idx)
                    tp[idx] = 1.0
                else:
                    fp[idx] = 1.0

            if abs(thr - iou_threshold) < 1e-6:
                tp_at_base = tp
                fp_at_base = fp

            if total_gt > 0 and len(all_preds) > 0:
                cum_tp = np.cumsum(tp)
                cum_fp = np.cumsum(fp)
                recalls = cum_tp / total_gt
                precisions = cum_tp / np.maximum(cum_tp + cum_fp, 1e-12)
                ap_per_iou.append(_compute_ap(recalls, precisions))
            else:
                ap_per_iou.append(0.0)

        tp_count = int(np.sum(tp_at_base)) if tp_at_base is not None else 0
        fp_count = int(np.sum(fp_at_base)) if fp_at_base is not None else 0
        fn_count = max(0, total_gt - tp_count)

        precision = tp_count / (tp_count + fp_count) if (tp_count + fp_count) > 0 else 0.0
        recall = tp_count / total_gt if total_gt > 0 else 0.0
        f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) > 0 else 0.0

        curve_points: list[dict[str, float]] = []
        if tp_at_base is not None and fp_at_base is not None and total_gt > 0 and len(all_preds) > 0:
            cum_tp = np.cumsum(tp_at_base)
            cum_fp = np.cumsum(fp_at_base)
            recalls = cum_tp / total_gt
            precisions = cum_tp / np.maximum(cum_tp + cum_fp, 1e-12)
            step = max(1, len(recalls) // 50)
            for i in range(0, len(recalls), step):
                curve_points.append(
                    {
                        "confidence": round(confs_at_base[i], 4),
                        "precision": round(float(precisions[i]), 4),
                        "recall": round(float(recalls[i]), 4),
                    }
                )
        pr_curves[cls_name] = curve_points

        per_class_metrics[cls_name] = {
            "support_gt": total_gt,
            "predictions": len(all_preds),
            "tp": tp_count,
            "fp": fp_count,
            "fn": fn_count,
            "precision": round(precision, 4),
            "recall": round(recall, 4),
            "f1": round(f1, 4),
            "ap50": round(ap_per_iou[0], 4) if ap_per_iou else 0.0,
            "ap50_95": round(float(np.mean(ap_per_iou)), 4) if ap_per_iou else 0.0,
        }

    # Image-level confusion matrix & FP/FN example extraction at iou_threshold
    for rec in records:
        gts = list(rec["ground_truth"])
        preds = sorted(rec["predictions"], key=lambda p: p["confidence"], reverse=True)
        matched_gt: set[int] = set()

        for pred in preds:
            best_iou = 0.0
            best_gt_idx = -1
            for gt_idx, gt in enumerate(gts):
                if gt_idx in matched_gt:
                    continue
                iou = compute_iou_xyxy(tuple(pred["bbox"]), tuple(gt["bbox"]))
                if iou > best_iou:
                    best_iou = iou
                    best_gt_idx = gt_idx

            if best_iou >= iou_threshold and best_gt_idx >= 0:
                matched_gt.add(best_gt_idx)
                gt_cls = gts[best_gt_idx]["class_name"]
                pred_cls = pred["class_name"]
                confusion_matrix[cm_index[gt_cls]][cm_index[pred_cls]] += 1
            else:
                confusion_matrix[cm_index["background"]][cm_index[pred["class_name"]]] += 1
                if len(false_positives) < 50:
                    false_positives.append(
                        {
                            "image": rec["image"],
                            "predicted_class": pred["class_name"],
                            "confidence": round(float(pred["confidence"]), 4),
                            "bbox": list(pred["bbox"]),
                            "tags": rec.get("tags", []),
                        }
                    )

        for gt_idx, gt in enumerate(gts):
            if gt_idx not in matched_gt:
                confusion_matrix[cm_index[gt["class_name"]]][cm_index["background"]] += 1
                if len(false_negatives) < 50:
                    false_negatives.append(
                        {
                            "image": rec["image"],
                            "missed_class": gt["class_name"],
                            "bbox": list(gt["bbox"]),
                            "tags": rec.get("tags", []),
                        }
                    )

    total_tp = sum(m["tp"] for m in per_class_metrics.values())
    total_fp = sum(m["fp"] for m in per_class_metrics.values())
    total_fn = sum(m["fn"] for m in per_class_metrics.values())
    overall_prec = total_tp / (total_tp + total_fp) if (total_tp + total_fp) > 0 else 0.0
    overall_rec = total_tp / (total_tp + total_fn) if (total_tp + total_fn) > 0 else 0.0
    map50 = float(np.mean([m["ap50"] for m in per_class_metrics.values()]))
    map50_95 = float(np.mean([m["ap50_95"] for m in per_class_metrics.values()]))

    # Subgroup breakdown if tags exist
    subgroup_records: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for rec in records:
        for tag in rec.get("tags", []):
            subgroup_records[tag].append(rec)

    subgroups: dict[str, Any] = {}
    for tag, sub_recs in sorted(subgroup_records.items()):
        sub_fp = sum(
            1
            for r in sub_recs
            if not r["ground_truth"] and len(r["predictions"]) > 0
        )
        sub_gt = sum(len(r["ground_truth"]) for r in sub_recs)
        sub_preds = sum(len(r["predictions"]) for r in sub_recs)
        subgroups[tag] = {
            "images": len(sub_recs),
            "ground_truth_boxes": sub_gt,
            "predicted_boxes": sub_preds,
            "negative_images_with_false_alarms": sub_fp,
        }

    return {
        "images_evaluated": len(records),
        "iou_threshold": iou_threshold,
        "overall": {
            "precision": round(overall_prec, 4),
            "recall": round(overall_rec, 4),
            "map50": round(map50, 4),
            "map50_95": round(map50_95, 4),
        },
        "per_class": per_class_metrics,
        "confusion_matrix": {
            "labels": confusion_labels,
            "matrix": confusion_matrix,
        },
        "pr_curves": pr_curves,
        "false_positives_sample": false_positives,
        "false_negatives_sample": false_negatives,
        "subgroups": subgroups,
    }


def evaluate_model_on_dataset(
    model_path: str | Path,
    dataset_root: str | Path,
    *,
    split: str = "test",
    confidence_threshold: float = 0.25,
    iou_threshold: float = 0.50,
    image_size: int = 640,
    allow_train_eval: bool = False,
) -> dict[str, Any]:
    """Run FireSmokeDetector on held-out split images and return full evaluation report."""
    if split == "train" and not allow_train_eval:
        raise ValueError("Refusing to evaluate final metrics on the 'train' split; use 'test' or 'val'.")

    import cv2

    from app.services.ai.fire_smoke import FireSmokeDetector

    root = Path(dataset_root).expanduser().resolve()
    img_dir = root / "images" / split
    lbl_dir = root / "labels" / split
    if not img_dir.is_dir():
        raise FileNotFoundError(f"Split images directory does not exist: {img_dir}")

    data_yaml = root / "data.yaml"
    if data_yaml.is_file():
        mapping = load_class_mapping_from_yaml(data_yaml)
        if mapping != CANONICAL_CLASSES:
            raise ValueError(f"Expected canonical classes {CANONICAL_CLASSES} in {data_yaml}, got {mapping}")

    detector = FireSmokeDetector(
        model_path,
        device="cpu",
        confidence_threshold=confidence_threshold,
        image_size=image_size,
    )
    detector.load()

    records: list[dict[str, Any]] = []
    try:
        for img_path in sorted(img_dir.rglob("*")):
            if not (img_path.is_file() and img_path.suffix.lower() in IMAGE_EXTENSIONS):
                continue
            frame = cv2.imread(str(img_path))
            if frame is None:
                continue
            rel = img_path.relative_to(img_dir)
            lbl_path = (lbl_dir / rel).with_suffix(".txt")
            gts = load_yolo_ground_truth(lbl_path)
            preds = detector.predict_frame(frame, confidence_threshold=confidence_threshold)

            tags: list[str] = []
            lower_name = img_path.stem.lower()
            for kw in ("night", "indoor", "outdoor", "small", "smoke", "hardneg", "steam", "fog", "dust"):
                if kw in lower_name:
                    tags.append(kw)

            records.append(
                {
                    "image": str(rel.as_posix()),
                    "ground_truth": gts,
                    "predictions": [
                        {
                            "class_name": p["class_name"],
                            "confidence": p["confidence"],
                            "bbox": (p["bbox"]["x1"], p["bbox"]["y1"], p["bbox"]["x2"], p["bbox"]["y2"]),
                        }
                        for p in preds
                    ],
                    "tags": tags,
                }
            )
    finally:
        detector.unload()

    report = evaluate_predictions(records, iou_threshold=iou_threshold)
    report["model_path"] = str(Path(model_path).expanduser().resolve())
    report["dataset_root"] = str(root)
    report["split"] = split
    report["confidence_threshold"] = confidence_threshold
    report["image_size"] = detector.image_size
    return report


def _save_bgr_image(image_bgr: np.ndarray, output_path: Path) -> None:
    """Save a BGR image array using OpenCV with Pillow fallback."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        import cv2

        ok = cv2.imwrite(str(output_path), image_bgr)
        if not ok:
            raise IOError(f"cv2.imwrite failed for {output_path}")
        return
    except ImportError:
        pass

    from PIL import Image  # type: ignore[import-not-found]

    rgb = image_bgr[..., ::-1] if image_bgr.ndim == 3 and image_bgr.shape[2] >= 3 else image_bgr
    Image.fromarray(rgb).save(output_path, quality=92)


def inspect_split_categories(img_dir: Path, lbl_dir: Path) -> dict[str, Any]:
    """Verify 1:1 image/label stem alignment and tally categories & statistical limitations."""
    if not img_dir.is_dir():
        raise FileNotFoundError(f"Split images directory does not exist: {img_dir}")
    if not lbl_dir.is_dir():
        raise FileNotFoundError(f"Split labels directory does not exist: {lbl_dir}")

    img_files = sorted(p for p in img_dir.iterdir() if p.is_file() and p.suffix.lower() in IMAGE_EXTENSIONS)
    lbl_files = sorted(p for p in lbl_dir.iterdir() if p.is_file() and p.suffix.lower() == ".txt")

    img_by_stem = {p.stem: p for p in img_files}
    lbl_by_stem = {p.stem: p for p in lbl_files}
    if len(img_files) != len(img_by_stem):
        raise ValueError(f"Duplicate image stems with different extensions detected in {img_dir}")
    if set(img_by_stem.keys()) != set(lbl_by_stem.keys()):
        missing_lbl = len(set(img_by_stem.keys()) - set(lbl_by_stem.keys()))
        orphan_lbl = len(set(lbl_by_stem.keys()) - set(img_by_stem.keys()))
        raise ValueError(
            f"Image/label stem mismatch in {img_dir}: missing_labels={missing_lbl}, orphan_labels={orphan_lbl}"
        )

    counts: dict[str, int] = {
        "fire_only": 0,
        "smoke_only": 0,
        "both": 0,
        "negative": 0,
        "other_only": 0,
        "total": len(img_files),
        "fire_boxes": 0,
        "smoke_boxes": 0,
    }
    samples_by_category: dict[str, list[dict[str, Any]]] = {
        "fire_only": [],
        "smoke_only": [],
        "both": [],
        "negative": [],
    }

    for stem in sorted(img_by_stem.keys()):
        img_path = img_by_stem[stem]
        lbl_path = lbl_by_stem[stem]
        lines = [ln.strip() for ln in lbl_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
        fire_cnt = 0
        smoke_cnt = 0
        other_cnt = 0
        for ln in lines:
            parts = ln.split()
            if len(parts) != 5:
                raise ValueError(f"Malformed YOLO label row in {lbl_path}: {ln!r}")
            cid = int(float(parts[0]))
            if cid == 0:
                fire_cnt += 1
            elif cid == 1:
                smoke_cnt += 1
            else:
                other_cnt += 1

        counts["fire_boxes"] += fire_cnt
        counts["smoke_boxes"] += smoke_cnt

        if fire_cnt > 0 and smoke_cnt > 0:
            cat = "both"
        elif fire_cnt > 0:
            cat = "fire_only"
        elif smoke_cnt > 0:
            cat = "smoke_only"
        elif other_cnt > 0:
            cat = "other_only"
        else:
            cat = "negative"

        counts[cat] += 1
        if cat in samples_by_category:
            samples_by_category[cat].append(
                {
                    "image_path": str(img_path),
                    "image_name": img_path.name,
                    "gt_fire": fire_cnt,
                    "gt_smoke": smoke_cnt,
                }
            )

    limitations: list[str] = []
    if counts["fire_only"] < SMALL_FIRE_ONLY_THRESHOLD:
        limitations.append(
            f"Small standalone fire-only sample size: the held-out split contains only "
            f"{counts['fire_only']} fire-only image(s) (while {counts['both']} images contain both "
            f"fire and smoke, totaling {counts['fire_boxes']} fire ground-truth boxes). "
            f"Interpret standalone fire-only precision/recall with caution and supplement evaluation "
            f"with unseen fire-only recorded videos in Phase 5F."
        )

    return {
        "counts": counts,
        "samples_by_category": samples_by_category,
        "limitations": limitations,
    }


def _labels_dir_for_split_images(resolved_splits: dict[str, str | None], split: str) -> Path:
    img_str = resolved_splits.get(split)
    if not img_str:
        raise KeyError(f"Split {split!r} is missing from data.yaml")
    img_path = Path(img_str).resolve()
    parts = list(img_path.parts)
    if "images" in parts:
        idx = len(parts) - 1 - parts[::-1].index("images")
        lbl_parts = list(parts)
        lbl_parts[idx] = "labels"
        candidate = Path(*lbl_parts)
        if candidate.is_dir():
            return candidate
    base_dir = Path(str(resolved_splits["path"])).resolve()
    return (base_dir / "labels" / split).resolve()


def validate_evaluation_config(config: EvaluationConfig) -> dict[str, Any]:
    """Validate model checksum, held-out split isolation, and evaluation arguments."""
    split = config.split.strip().lower()
    if split == "train":
        raise ValueError("Refusing to evaluate final metrics on the 'train' split; use 'test'.")
    if split != "test" and not (split == "val" and config.allow_val_split):
        raise ValueError(
            f"Refusing to evaluate split={config.split!r}. Held-out evaluation requires split='test' "
            "(or explicit allow_val_split=True for 'val')."
        )

    model_path = Path(config.model).expanduser().resolve()
    if not model_path.is_file():
        raise FileNotFoundError(f"Trained checkpoint does not exist: {model_path}")
    if model_path.name == PROTECTED_WEIGHTS_NAME:
        raise ValueError(f"Refusing to evaluate protected general model {PROTECTED_WEIGHTS_NAME} as Fire & Smoke")

    model_sha = sha256_file(model_path)
    if config.expected_model_sha256:
        expected_sha = config.expected_model_sha256.strip().lower()
        if model_sha.lower() != expected_sha:
            raise ValueError(
                f"Checkpoint SHA-256 mismatch for {model_path}!\n"
                f"  Expected: {expected_sha}\n"
                f"  Actual:   {model_sha}"
            )

    data_path = Path(config.data).expanduser().resolve()
    if not data_path.is_file():
        raise FileNotFoundError(f"Dataset YAML does not exist: {data_path}")
    class_mapping = load_class_mapping_from_yaml(data_path)
    if class_mapping != CANONICAL_CLASSES:
        raise ValueError(
            f"Dataset YAML {data_path} must use canonical VIMAS class mapping {CANONICAL_CLASSES}, "
            f"got {class_mapping}."
        )

    resolved_splits = resolve_data_yaml_splits(data_path)
    _validate_resolved_splits_exist(resolved_splits, require_all_splits=True)
    target_img_dir = Path(str(resolved_splits[split])).resolve()
    target_lbl_dir = _labels_dir_for_split_images(resolved_splits, split)
    if not target_lbl_dir.is_dir():
        raise FileNotFoundError(f"Labels directory for split {split!r} does not exist: {target_lbl_dir}")

    if isinstance(config.imgsz, bool) or not 128 <= config.imgsz <= 2048:
        raise ValueError("imgsz must be between 128 and 2048")
    if isinstance(config.batch, bool) or config.batch < 1:
        raise ValueError("batch must be >= 1")
    if not (0.0 < float(config.conf) <= 1.0):
        raise ValueError("conf must be in (0, 1]")
    if not (0.0 < float(config.iou) <= 1.0):
        raise ValueError("iou must be in (0, 1]")
    if not (0.0 < float(config.vis_conf) <= 1.0):
        raise ValueError("vis_conf must be in (0, 1]")
    if config.workers < 0:
        raise ValueError("workers must be >= 0")
    if config.samples_per_category < 0:
        raise ValueError("samples_per_category must be >= 0")

    if config.device.strip().lower() == "cpu" and not config.allow_cpu:
        raise RuntimeError(
            "Requested CPU evaluation without allow_cpu=True. Refusing silent CPU fallback."
        )

    output_dir = Path(config.output_dir).expanduser().resolve()
    if output_dir.exists() and any(output_dir.iterdir()) and not config.overwrite:
        raise FileExistsError(
            f"Evaluation output directory already exists and is non-empty: {output_dir}. "
            "Use a fresh output directory or pass --overwrite."
        )

    export_dir_resolved: Path | None = None
    if config.export_dir:
        export_dir_resolved = Path(config.export_dir).expanduser().resolve()
        if export_dir_resolved.exists() and any(export_dir_resolved.iterdir()) and not config.overwrite:
            raise FileExistsError(
                f"Evaluation export directory already exists and is non-empty: {export_dir_resolved}. "
                "Preserve existing outputs or pass --overwrite."
            )

    return {
        "model": str(model_path),
        "model_sha256_pre": model_sha,
        "model_size_bytes": model_path.stat().st_size,
        "data": str(data_path),
        "source_data_yaml": str(data_path),
        "split": split,
        "split_images_dir": str(target_img_dir),
        "split_labels_dir": str(target_lbl_dir),
        "resolved_splits": resolved_splits,
        "imgsz": int(config.imgsz),
        "batch": int(config.batch),
        "conf": float(config.conf),
        "iou": float(config.iou),
        "vis_conf": float(config.vis_conf),
        "samples_per_category": int(config.samples_per_category),
        "device": config.device.strip(),
        "workers": int(config.workers),
        "output_dir": str(output_dir),
        "export_dir": str(export_dir_resolved) if export_dir_resolved else None,
        "runtime_data_yaml": (
            str(Path(config.runtime_data_yaml).expanduser().resolve())
            if config.runtime_data_yaml
            else None
        ),
        "summary_out": (
            str(Path(config.summary_out).expanduser().resolve())
            if config.summary_out
            else None
        ),
        "class_names": CANONICAL_CLASSES,
    }


def write_sha256_manifest(directory: Path) -> dict[str, Any]:
    """Compute SHA-256 sums for all artifacts in ``directory`` and write manifests."""
    root = directory.expanduser().resolve()
    excluded = {"SHA256SUMS.txt", "evaluation_artifacts_sha256.json", "export_verification.json"}
    entries: list[dict[str, Any]] = []
    sum_lines: list[str] = []

    for file_path in sorted(root.rglob("*")):
        if not file_path.is_file():
            continue
        rel = file_path.relative_to(root).as_posix()
        if file_path.name.startswith(".") or rel in excluded:
            continue
        digest = sha256_file(file_path)
        size = file_path.stat().st_size
        entries.append({"relative_path": rel, "size_bytes": size, "sha256": digest})
        sum_lines.append(f"{digest}  {rel}")

    atomic_write_text(root / "SHA256SUMS.txt", ("\n".join(sum_lines) + ("\n" if sum_lines else "")))
    manifest = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "root": str(root),
        "file_count": len(entries),
        "files": entries,
    }
    atomic_write_json(root / "evaluation_artifacts_sha256.json", manifest)
    return manifest


def export_verified_evaluation_artifacts(src_dir: Path, dst_dir: Path) -> dict[str, Any]:
    """Atomically copy evaluation artifacts to ``dst_dir`` and verify SHA-256 at destination."""
    src_root = src_dir.expanduser().resolve()
    dst_root = dst_dir.expanduser().resolve()
    dst_root.mkdir(parents=True, exist_ok=True)

    verified_files: list[dict[str, Any]] = []
    for src_file in sorted(src_root.rglob("*")):
        if not src_file.is_file() or src_file.name.startswith("."):
            continue
        rel = src_file.relative_to(src_root)
        dst_file = dst_root / rel
        if src_root == dst_root:
            info = file_digest_info(dst_file)
            assert info is not None
            verified_files.append(
                {
                    "relative_path": rel.as_posix(),
                    "size_bytes": info["size_bytes"],
                    "sha256": info["sha256"],
                }
            )
            continue

        copy_info = atomic_copy_file(src_file, dst_file, verify_sha256=True)
        dest_sha = sha256_file(dst_file)
        dest_size = dst_file.stat().st_size
        if dest_sha != copy_info["sha256"] or dest_size != copy_info["size_bytes"]:
            raise IOError(
                f"Destination SHA-256 verification failed for {dst_file}: "
                f"expected={copy_info['sha256']}, actual={dest_sha}"
            )
        verified_files.append(
            {
                "relative_path": rel.as_posix(),
                "size_bytes": dest_size,
                "sha256": dest_sha,
            }
        )

    receipt = {
        "verified_at_utc": datetime.now(timezone.utc).isoformat(),
        "source_dir": str(src_root),
        "export_dir": str(dst_root),
        "files_verified": len(verified_files),
        "files": verified_files,
    }
    atomic_write_json(dst_root / "export_verification.json", receipt)
    return receipt


def _to_float_list(value: Any, *, max_points: int = 101) -> list[float]:
    if value is None:
        return []
    arr = np.asarray(value, dtype=np.float64).ravel()
    if arr.size == 0:
        return []
    if arr.size > max_points:
        indices = np.linspace(0, arr.size - 1, max_points, dtype=int)
        arr = arr[indices]
    return [round(float(x), 4) for x in arr]


def _extract_ultralytics_metrics(val_metrics: Any, class_names: dict[int, str]) -> dict[str, Any]:
    """Extract overall/per-class metrics, confusion matrix, curves, and speed from YOLO.val()."""
    box = getattr(val_metrics, "box", None)
    results_dict = dict(getattr(val_metrics, "results_dict", {}) or {})

    overall_precision = float(getattr(box, "mp", results_dict.get("metrics/precision(B)", 0.0)) or 0.0)
    overall_recall = float(getattr(box, "mr", results_dict.get("metrics/recall(B)", 0.0)) or 0.0)
    overall_map50 = float(getattr(box, "map50", results_dict.get("metrics/mAP50(B)", 0.0)) or 0.0)
    overall_map50_95 = float(getattr(box, "map", results_dict.get("metrics/mAP50-95(B)", 0.0)) or 0.0)

    f1_arr = np.asarray(getattr(box, "f1", []), dtype=np.float64).ravel() if box is not None else np.array([])
    p_arr = np.asarray(getattr(box, "p", []), dtype=np.float64).ravel() if box is not None else np.array([])
    r_arr = np.asarray(getattr(box, "r", []), dtype=np.float64).ravel() if box is not None else np.array([])
    ap50_arr = np.asarray(getattr(box, "ap50", []), dtype=np.float64).ravel() if box is not None else np.array([])
    ap_arr = np.asarray(getattr(box, "ap", []), dtype=np.float64).ravel() if box is not None else np.array([])
    ap_cls_idx = [int(x) for x in np.asarray(getattr(box, "ap_class_index", list(class_names.keys()))).ravel()] if box is not None else list(class_names.keys())

    per_class: dict[str, Any] = {}
    for cid, cname in class_names.items():
        pos = ap_cls_idx.index(cid) if cid in ap_cls_idx else None
        if pos is not None:
            c_p = float(p_arr[pos]) if pos < p_arr.size else 0.0
            c_r = float(r_arr[pos]) if pos < r_arr.size else 0.0
            c_f1 = float(f1_arr[pos]) if pos < f1_arr.size else (
                (2.0 * c_p * c_r / (c_p + c_r)) if (c_p + c_r) > 0.0 else 0.0
            )
            c_ap50 = float(ap50_arr[pos]) if pos < ap50_arr.size else 0.0
            c_ap = float(ap_arr[pos]) if pos < ap_arr.size else 0.0
        else:
            c_p = c_r = c_f1 = c_ap50 = c_ap = 0.0
        per_class[cname] = {
            "class_id": int(cid),
            "precision": round(c_p, 4),
            "recall": round(c_r, 4),
            "f1": round(c_f1, 4),
            "map50": round(c_ap50, 4),
            "map50_95": round(c_ap, 4),
        }

    overall_f1 = (
        float(np.mean(f1_arr))
        if f1_arr.size > 0
        else ((2.0 * overall_precision * overall_recall / (overall_precision + overall_recall))
              if (overall_precision + overall_recall) > 0.0 else 0.0)
    )

    cm_obj = getattr(val_metrics, "confusion_matrix", None)
    cm_raw = getattr(cm_obj, "matrix", None) if cm_obj is not None else None
    cm_matrix: list[list[float]] = []
    if cm_raw is not None:
        cm_arr = np.asarray(cm_raw, dtype=np.float64)
        cm_matrix = [[round(float(val), 4) for val in row] for row in cm_arr.tolist()]

    # Extract PR and F1 curve summaries when Ultralytics exposes curves_results
    curves_data: dict[str, Any] = {}
    curves_results = getattr(val_metrics, "curves_results", None)
    if isinstance(curves_results, (list, tuple)):
        # Standard Ultralytics detect order: [PR_curve, F1_curve, P_curve, R_curve]
        curve_keys = ("pr_curve", "f1_curve", "p_curve", "r_curve")
        for key, item in zip(curve_keys, curves_results):
            if isinstance(item, (list, tuple)) and len(item) >= 4:
                x_vals = _to_float_list(item[0], max_points=51)
                y_raw = np.asarray(item[1], dtype=np.float64)
                y_by_class: dict[str, list[float]] = {}
                if y_raw.ndim == 2:
                    for row_idx, cid in enumerate(ap_cls_idx):
                        if row_idx < y_raw.shape[0] and cid in class_names:
                            y_by_class[class_names[cid]] = _to_float_list(y_raw[row_idx], max_points=51)
                elif y_raw.ndim == 1:
                    y_by_class["all"] = _to_float_list(y_raw, max_points=51)
                curves_data[key] = {
                    "x_label": str(item[2]),
                    "y_label": str(item[3]),
                    "x": x_vals,
                    "y": y_by_class,
                }

    speed_raw = dict(getattr(val_metrics, "speed", {}) or {})
    pre_ms = float(speed_raw.get("preprocess", 0.0) or 0.0)
    inf_ms = float(speed_raw.get("inference", 0.0) or 0.0)
    post_ms = float(speed_raw.get("postprocess", 0.0) or 0.0)
    total_ms = pre_ms + inf_ms + post_ms
    fps = (1000.0 / total_ms) if total_ms > 0.0 else 0.0

    return {
        "overall": {
            "precision": round(overall_precision, 4),
            "recall": round(overall_recall, 4),
            "f1": round(overall_f1, 4),
            "map50": round(overall_map50, 4),
            "map50_95": round(overall_map50_95, 4),
        },
        "per_class": per_class,
        "confusion_matrix": {
            "labels": [class_names[cid] for cid in sorted(class_names)] + ["background"],
            "matrix": cm_matrix,
        },
        "curves": curves_data,
        "speed": {
            "preprocess_ms": round(pre_ms, 3),
            "inference_ms": round(inf_ms, 3),
            "postprocess_ms": round(post_ms, 3),
            "total_ms_per_image": round(total_ms, 3),
            "fps": round(fps, 2),
        },
        "raw_results_dict": {str(k): round(float(v), 6) if isinstance(v, (int, float)) else v for k, v in results_dict.items()},
    }


def format_evaluation_markdown(summary: dict[str, Any]) -> str:
    """Render a concise Markdown evaluation report from ``evaluation_summary.json``."""
    counts = summary.get("split_breakdown", {})
    metrics = summary.get("metrics") or {}
    overall = metrics.get("overall", {})
    per_class = metrics.get("per_class", {})
    speed = metrics.get("speed", {})
    cm = metrics.get("confusion_matrix", {})
    limitations = summary.get("limitations") or []

    lines = [
        "# VIMAS Fire & Smoke Held-Out Test Evaluation Report (Phase 5C)",
        "",
        f"- **Evaluated at (UTC):** `{summary.get('evaluated_at_utc')}`",
        f"- **Split evaluated:** `{summary.get('split')}` (`{counts.get('total', 0)}` images)",
        f"- **Checkpoint:** `{summary.get('model_path')}`",
        f"- **Checkpoint SHA-256 (pre):** `{summary.get('model_sha256_pre')}`",
        f"- **Checkpoint SHA-256 (post):** `{summary.get('model_sha256_post')}`",
        f"- **Unmodified checkpoint verified:** `{summary.get('checkpoint_unmodified')}`",
        f"- **Runtime YAML used:** `{summary.get('effective_data_yaml')}`",
        f"- **Deployment status:** Not deployed to `models/weights/fire_smoke.pt` (read-only evaluation)",
        "",
        "## Held-Out Test Split Composition",
        "",
        "| Category | Images |",
        "|---|---:|",
        f"| `fire_only` | {counts.get('fire_only', 0)} |",
        f"| `smoke_only` | {counts.get('smoke_only', 0)} |",
        f"| `both` (`fire` + `smoke`) | {counts.get('both', 0)} |",
        f"| `negative` (empty `.txt`) | {counts.get('negative', 0)} |",
        f"| **Total images** | **{counts.get('total', 0)}** |",
        f"| Ground-truth `fire` boxes | {counts.get('fire_boxes', 0)} |",
        f"| Ground-truth `smoke` boxes | {counts.get('smoke_boxes', 0)} |",
        "",
    ]

    if limitations:
        lines.append("## Known Dataset & Evaluation Limitations")
        lines.append("")
        for item in limitations:
            lines.append(f"> **Limitation:** {item}")
        lines.append("")

    if overall:
        lines.extend(
            [
                "## Overall & Per-Class Metrics",
                "",
                "| Scope | Precision | Recall | F1 | mAP50 | mAP50-95 |",
                "|---|---:|---:|---:|---:|---:|",
                f"| **Overall** | {overall.get('precision', 0):.4f} | {overall.get('recall', 0):.4f} | {overall.get('f1', 0):.4f} | {overall.get('map50', 0):.4f} | {overall.get('map50_95', 0):.4f} |",
            ]
        )
        for cls_name in CLASS_NAMES:
            m = per_class.get(cls_name, {})
            lines.append(
                f"| `{cls_name}` | {m.get('precision', 0):.4f} | {m.get('recall', 0):.4f} | {m.get('f1', 0):.4f} | {m.get('map50', 0):.4f} | {m.get('map50_95', 0):.4f} |"
            )
        lines.append("")

    if cm.get("matrix"):
        labels = cm.get("labels", [])
        lines.extend(["## Confusion Matrix", "", "| | " + " | ".join(str(x) for x in labels) + " |"])
        lines.append("|---|" + "|".join(["---:"] * len(labels)) + "|")
        for lbl, row in zip(labels, cm["matrix"]):
            lines.append(f"| `{lbl}` | " + " | ".join(str(v) for v in row) + " |")
        lines.append("")

    if speed:
        lines.extend(
            [
                "## Inference Speed (GPU `val` batch)",
                "",
                f"- **Preprocess:** {speed.get('preprocess_ms', 0)} ms/img",
                f"- **Inference:** {speed.get('inference_ms', 0)} ms/img",
                f"- **Postprocess:** {speed.get('postprocess_ms', 0)} ms/img",
                f"- **Total:** {speed.get('total_ms_per_image', 0)} ms/img (**{speed.get('fps', 0)} FPS**)",
                "",
            ]
        )

    plots = summary.get("plots") or {}
    if plots:
        lines.extend(["## Generated Plots", ""])
        for name, rel in sorted(plots.items()):
            lines.append(f"- `{name}`: `{rel}`")
        lines.append("")

    return "\n".join(lines)


def run_ultralytics_evaluation(config: EvaluationConfig, *, dry_run: bool = False) -> dict[str, Any]:
    """Run (or dry-run) held-out test split evaluation using Ultralytics ``YOLO.val()``."""
    validated = validate_evaluation_config(config)
    output_dir = Path(validated["output_dir"])
    source_data_yaml = Path(validated["source_data_yaml"])
    target_img_dir = Path(validated["split_images_dir"])
    target_lbl_dir = Path(validated["split_labels_dir"])
    runtime_yaml_opt = Path(validated["runtime_data_yaml"]) if validated["runtime_data_yaml"] else None
    summary_out = Path(validated["summary_out"]) if validated["summary_out"] else None
    export_dir = Path(validated["export_dir"]) if validated["export_dir"] else None

    split_inspection = inspect_split_categories(target_img_dir, target_lbl_dir)
    counts = split_inspection["counts"]
    if config.expected_test_counts:
        mismatches = {
            k: {"expected": int(v), "actual": counts.get(k)}
            for k, v in config.expected_test_counts.items()
            if counts.get(k) != int(v)
        }
        if mismatches:
            raise ValueError(f"Split category counts mismatch: {mismatches}")

    output_dir.mkdir(parents=True, exist_ok=True)
    effective_data_yaml, effective_splits = prepare_effective_data_yaml(
        source_data_yaml,
        fallback_dir=output_dir,
        runtime_data_yaml=runtime_yaml_opt,
        require_all_splits=True,
    )
    validated["data"] = str(effective_data_yaml)
    validated["effective_data_yaml"] = str(effective_data_yaml)
    validated["resolved_splits"] = effective_splits
    atomic_write_json(output_dir / "eval_config.json", validated)

    if dry_run:
        dry_summary: dict[str, Any] = {
            "status": "dry_run_ok",
            "evaluated_at_utc": datetime.now(timezone.utc).isoformat(),
            "split": validated["split"],
            "test_split_isolated": True,
            "model_path": validated["model"],
            "model_sha256_pre": validated["model_sha256_pre"],
            "model_size_bytes": validated["model_size_bytes"],
            "source_data_yaml": str(source_data_yaml),
            "effective_data_yaml": str(effective_data_yaml),
            "resolved_splits": effective_splits,
            "split_breakdown": counts,
            "limitations": split_inspection["limitations"],
            "config": validated,
        }
        atomic_write_json(output_dir / "evaluation_summary.json", dry_summary)
        if summary_out is not None:
            atomic_write_json(summary_out, dry_summary)
        return dry_summary

    try:
        import torch  # type: ignore[import-not-found]
        import ultralytics  # type: ignore[import-not-found]
        from ultralytics import YOLO  # type: ignore[import-not-found]
    except ImportError as exc:
        raise RuntimeError(
            "Ultralytics and PyTorch are required for GPU evaluation (`pip install ultralytics`)."
        ) from exc

    requested_gpu = validated["device"].lower() != "cpu"
    cuda_available = bool(torch.cuda.is_available())
    if requested_gpu and not cuda_available:
        raise RuntimeError(
            f"Requested GPU device={validated['device']!r}, but CUDA is unavailable. "
            "Refusing to silently fall back to CPU."
        )

    ultralytics_check = verify_ultralytics_dataset(effective_data_yaml, effective_splits)
    model = YOLO(validated["model"])
    task_name = getattr(model, "task", "detect")
    if task_name != "detect":
        raise ValueError(f"Expected detection checkpoint, got task={task_name!r}")

    raw_names = getattr(model, "names", None)
    if isinstance(raw_names, dict):
        loaded_classes = {int(k): str(v).strip().lower() for k, v in raw_names.items()}
    elif isinstance(raw_names, (list, tuple)):
        loaded_classes = {idx: str(v).strip().lower() for idx, v in enumerate(raw_names)}
    else:
        raise ValueError(f"Checkpoint did not expose class names: {raw_names!r}")
    if loaded_classes != CANONICAL_CLASSES:
        raise ValueError(f"Checkpoint classes {loaded_classes} != expected canonical {CANONICAL_CLASSES}")

    val_metrics = model.val(
        data=str(effective_data_yaml),
        split=validated["split"],
        imgsz=validated["imgsz"],
        batch=validated["batch"],
        conf=validated["conf"],
        iou=validated["iou"],
        device=validated["device"],
        workers=validated["workers"],
        plots=True,
        save_json=False,
        project=str(output_dir),
        name="ultralytics_val",
        exist_ok=config.overwrite,
        verbose=True,
    )

    extracted = _extract_ultralytics_metrics(val_metrics, CANONICAL_CLASSES)
    val_save_dir = Path(str(getattr(val_metrics, "save_dir", output_dir / "ultralytics_val"))).resolve()

    plots_dir = output_dir / "plots"
    plots_dir.mkdir(parents=True, exist_ok=True)
    saved_plots: dict[str, str] = {}
    if val_save_dir.is_dir():
        for plot_file in sorted(val_save_dir.iterdir()):
            if plot_file.is_file() and plot_file.suffix.lower() in PLOT_EXTENSIONS:
                dst_plot = plots_dir / plot_file.name
                shutil.copy2(plot_file, dst_plot)
                saved_plots[plot_file.stem] = dst_plot.relative_to(output_dir).as_posix()

    # Representative annotated test predictions
    sample_previews: list[dict[str, Any]] = []
    if config.samples_per_category > 0:
        previews_dir = output_dir / "test_sample_previews"
        previews_dir.mkdir(parents=True, exist_ok=True)
        selected: list[tuple[str, dict[str, Any]]] = []
        for cat in ("fire_only", "smoke_only", "both", "negative"):
            for entry in split_inspection["samples_by_category"].get(cat, [])[: config.samples_per_category]:
                selected.append((cat, entry))

        if selected:
            preds = model.predict(
                source=[entry["image_path"] for _, entry in selected],
                imgsz=validated["imgsz"],
                conf=validated["vis_conf"],
                device=validated["device"],
                verbose=False,
            )
            for (cat, entry), result in zip(selected, preds):
                pred_items: list[dict[str, Any]] = []
                boxes = getattr(result, "boxes", None)
                if boxes is not None:
                    for box in boxes:
                        cid_val = getattr(box.cls[0], "item", lambda: box.cls[0])() if hasattr(box.cls, "__getitem__") else box.cls
                        conf_val = getattr(box.conf[0], "item", lambda: box.conf[0])() if hasattr(box.conf, "__getitem__") else box.conf
                        cid_int = int(cid_val)
                        pred_items.append(
                            {
                                "class_name": CANONICAL_CLASSES.get(cid_int, str(cid_int)),
                                "confidence": round(float(conf_val), 4),
                            }
                        )
                out_preview = previews_dir / f"{cat}__{Path(entry['image_name']).stem}.jpg"
                annotated = result.plot()
                _save_bgr_image(annotated, out_preview)
                sample_previews.append(
                    {
                        "category": cat,
                        "image_name": entry["image_name"],
                        "gt_fire": entry["gt_fire"],
                        "gt_smoke": entry["gt_smoke"],
                        "predictions": pred_items,
                        "preview_relpath": out_preview.relative_to(output_dir).as_posix(),
                    }
                )

    post_sha = sha256_file(Path(validated["model"]))
    if post_sha != validated["model_sha256_pre"]:
        raise RuntimeError(
            f"Checkpoint SHA-256 changed during evaluation! pre={validated['model_sha256_pre']}, post={post_sha}"
        )

    gpu_model = torch.cuda.get_device_name(0) if cuda_available else None
    gpu_vram_gb = (
        round(torch.cuda.get_device_properties(0).total_memory / (1024 ** 3), 2)
        if cuda_available
        else None
    )

    summary: dict[str, Any] = {
        "status": "completed",
        "evaluated_at_utc": datetime.now(timezone.utc).isoformat(),
        "split": validated["split"],
        "test_split_isolated": True,
        "deployed_to_production": False,
        "model_path": validated["model"],
        "model_sha256_pre": validated["model_sha256_pre"],
        "model_sha256_post": post_sha,
        "checkpoint_unmodified": True,
        "model_size_bytes": validated["model_size_bytes"],
        "class_names": CANONICAL_CLASSES,
        "source_data_yaml": str(source_data_yaml),
        "effective_data_yaml": str(effective_data_yaml),
        "ultralytics_dataset_check": ultralytics_check,
        "split_breakdown": counts,
        "limitations": split_inspection["limitations"],
        "metrics": extracted,
        "plots": saved_plots,
        "sample_previews": sample_previews,
        "hardware": {
            "platform": platform.platform(),
            "python": platform.python_version(),
            "torch": getattr(torch, "__version__", None),
            "cuda": getattr(getattr(torch, "version", None), "cuda", None),
            "ultralytics": getattr(ultralytics, "__version__", None),
            "device": validated["device"],
            "gpu_model": gpu_model,
            "gpu_vram_gb": gpu_vram_gb,
        },
        "config": validated,
    }

    atomic_write_json(output_dir / "evaluation_summary.json", summary)
    atomic_write_text(output_dir / "evaluation_report.md", format_evaluation_markdown(summary))
    sha_manifest = write_sha256_manifest(output_dir)
    summary["artifact_sha256_count"] = sha_manifest["file_count"]
    atomic_write_json(output_dir / "evaluation_summary.json", summary)
    # Refresh manifest so evaluation_summary.json hash matches its final bytes
    sha_manifest = write_sha256_manifest(output_dir)

    if export_dir is not None:
        export_receipt = export_verified_evaluation_artifacts(output_dir, export_dir)
        summary["export_verification"] = {
            "export_dir": export_receipt["export_dir"],
            "files_verified": export_receipt["files_verified"],
            "verified_at_utc": export_receipt["verified_at_utc"],
        }

    if summary_out is not None:
        atomic_write_json(summary_out, summary)

    return summary


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Evaluate Fire & Smoke model on held-out test split.")
    parser.add_argument("--model", required=True, help="Path to trained checkpoint (.pt or .onnx)")
    parser.add_argument("--data", default=None, help="Path to data.yaml or runtime YAML (ultralytics engine)")
    parser.add_argument("--dataset", default=None, help="Prepared dataset root directory")
    parser.add_argument(
        "--engine",
        default="auto",
        choices=["auto", "ultralytics", "detector"],
        help="Evaluation engine (ultralytics YOLO.val vs FireSmokeDetector frame loop)",
    )
    parser.add_argument("--split", default="test", choices=["val", "test", "train"])
    parser.add_argument("--output-dir", default=None, help="Output directory for ultralytics evaluation artifacts")
    parser.add_argument("--export-dir", default=None, help="Optional verified export directory (e.g. Google Drive)")
    parser.add_argument("--runtime-data-yaml", default=None, help="Optional runtime data.yaml path with absolute root")
    parser.add_argument("--expected-model-sha256", default=None, help="Mandatory SHA-256 check on checkpoint")
    parser.add_argument("--expected-test-counts-json", default=None, help="JSON object of expected split counts")
    parser.add_argument("--conf", type=float, default=None, help="Confidence threshold (default 0.001 ultralytics, 0.25 detector)")
    parser.add_argument("--iou", type=float, default=None, help="IoU threshold (default 0.60 ultralytics, 0.50 detector)")
    parser.add_argument("--vis-conf", type=float, default=0.25, help="Confidence threshold for preview images")
    parser.add_argument("--samples-per-category", type=int, default=4)
    parser.add_argument("--imgsz", type=int, default=640)
    parser.add_argument("--batch", type=int, default=16)
    parser.add_argument("--device", default="0")
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--summary-out", default=None)
    parser.add_argument("--json-out", default=None)
    parser.add_argument("--allow-cpu", action="store_true")
    parser.add_argument("--allow-val-split", action="store_true")
    parser.add_argument("--allow-train-eval", action="store_true")
    parser.add_argument("--overwrite", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    use_ultralytics = (
        args.engine == "ultralytics"
        or (args.engine == "auto" and (args.data is not None or args.output_dir is not None))
    )

    if use_ultralytics:
        data_yaml_arg = args.data or (str(Path(args.dataset) / "data.yaml") if args.dataset else None)
        if not data_yaml_arg:
            parser.error("--data or --dataset is required for ultralytics evaluation")
        out_dir_arg = args.output_dir or str(REPO_ROOT / "runs" / "fire_smoke_eval" / Path(args.model).stem)
        expected_counts = json.loads(args.expected_test_counts_json) if args.expected_test_counts_json else None
        cfg = EvaluationConfig(
            model=args.model,
            data=data_yaml_arg,
            output_dir=out_dir_arg,
            split=args.split,
            imgsz=args.imgsz,
            batch=args.batch,
            conf=0.001 if args.conf is None else args.conf,
            iou=0.60 if args.iou is None else args.iou,
            vis_conf=args.vis_conf,
            samples_per_category=args.samples_per_category,
            device=args.device,
            workers=args.workers,
            expected_model_sha256=args.expected_model_sha256,
            expected_test_counts=expected_counts,
            runtime_data_yaml=args.runtime_data_yaml,
            export_dir=args.export_dir,
            summary_out=args.summary_out or args.json_out,
            allow_cpu=args.allow_cpu,
            allow_val_split=args.allow_val_split,
            overwrite=args.overwrite,
        )
        report = run_ultralytics_evaluation(cfg, dry_run=args.dry_run)
        print(json.dumps(report, indent=2))
        return 0

    if not args.dataset:
        parser.error("--dataset is required for detector evaluation")

    report = evaluate_model_on_dataset(
        args.model,
        args.dataset,
        split=args.split,
        confidence_threshold=0.25 if args.conf is None else args.conf,
        iou_threshold=0.50 if args.iou is None else args.iou,
        image_size=args.imgsz,
        allow_train_eval=args.allow_train_eval,
    )
    print(json.dumps(report, indent=2))
    out_json = args.json_out or args.summary_out
    if out_json:
        atomic_write_json(Path(out_json), report)
    return 0


if __name__ == "__main__":
    sys.exit(main())
