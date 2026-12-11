"""Validate YOLO-format Fire & Smoke datasets for VIMAS.

Checks:
- Missing images (orphan label files) and missing label files
- Empty vs. malformed annotation files
- Invalid YOLO annotation rows (column count != 5, non-numeric, NaN/Inf)
- Invalid bounding-box coordinates (out of [0, 1], non-positive w/h, edge overflow)
- Unknown class IDs relative to canonical VIMAS mapping {0: "fire", 1: "smoke"} or data.yaml
- Duplicate images (SHA-256 content digest)
- Class distribution and image-level breakdown (fire only, smoke only, both, negative)

Usage:
    python scripts/ai/validate_dataset.py --dataset /path/to/dfire_prepared
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field
import hashlib
import json
import math
from pathlib import Path
import sys
from typing import Any

import yaml

IMAGE_EXTENSIONS: frozenset[str] = frozenset({".jpg", ".jpeg", ".png", ".bmp", ".webp", ".tif", ".tiff"})
CANONICAL_CLASSES: dict[int, str] = {0: "fire", 1: "smoke"}


@dataclass
class ValidationReport:
    dataset_root: str
    class_mapping: dict[int, str]
    total_images: int = 0
    total_labels: int = 0
    missing_images: list[str] = field(default_factory=list)
    missing_labels: list[str] = field(default_factory=list)
    empty_label_files: list[str] = field(default_factory=list)
    malformed_label_files: list[dict[str, Any]] = field(default_factory=list)
    invalid_annotations: list[dict[str, Any]] = field(default_factory=list)
    invalid_bboxes: list[dict[str, Any]] = field(default_factory=list)
    unknown_class_ids: list[dict[str, Any]] = field(default_factory=list)
    duplicate_images: list[list[str]] = field(default_factory=list)
    class_distribution: dict[str, int] = field(default_factory=dict)
    image_breakdown: dict[str, int] = field(
        default_factory=lambda: {
            "fire_only": 0,
            "smoke_only": 0,
            "both": 0,
            "negative": 0,
            "other_only": 0,
        }
    )
    splits_checked: dict[str, int] = field(default_factory=dict)

    @property
    def has_errors(self) -> bool:
        return bool(
            self.missing_images
            or self.malformed_label_files
            or self.invalid_annotations
            or self.invalid_bboxes
            or self.unknown_class_ids
        )

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["has_errors"] = self.has_errors
        return data


def load_class_mapping_from_yaml(yaml_path: Path) -> dict[int, str]:
    """Load and normalize {class_id: class_name} from a YOLO data.yaml file."""
    raw = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or "names" not in raw:
        raise ValueError(f"YAML file {yaml_path} does not contain a 'names' field")
    names = raw["names"]
    mapping: dict[int, str] = {}
    if isinstance(names, dict):
        for k, v in names.items():
            mapping[int(k)] = str(v).strip().lower()
    elif isinstance(names, list):
        for idx, v in enumerate(names):
            mapping[int(idx)] = str(v).strip().lower()
    else:
        raise ValueError(f"Unsupported 'names' format in {yaml_path}: {type(names).__name__}")
    return mapping


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _discover_image_label_pairs(dataset_root: Path) -> tuple[dict[str, Path], dict[str, Path], dict[str, int]]:
    """Find images and labels under standard YOLO layouts (images/<split> or flat)."""
    images: dict[str, Path] = {}
    labels: dict[str, Path] = {}
    split_counts: dict[str, int] = Counter()

    images_dir = dataset_root / "images"
    labels_dir = dataset_root / "labels"

    if images_dir.is_dir():
        for img_path in sorted(images_dir.rglob("*")):
            if img_path.is_file() and img_path.suffix.lower() in IMAGE_EXTENSIONS:
                rel = img_path.relative_to(images_dir)
                key = rel.with_suffix("").as_posix()
                images[key] = img_path
                split_name = rel.parts[0] if len(rel.parts) > 1 else "all"
                split_counts[split_name] += 1
    else:
        for img_path in sorted(dataset_root.rglob("*")):
            if img_path.is_file() and img_path.suffix.lower() in IMAGE_EXTENSIONS:
                rel = img_path.relative_to(dataset_root)
                key = rel.with_suffix("").as_posix()
                images[key] = img_path
                split_counts["all"] += 1

    if labels_dir.is_dir():
        for lbl_path in sorted(labels_dir.rglob("*.txt")):
            if lbl_path.is_file():
                rel = lbl_path.relative_to(labels_dir)
                key = rel.with_suffix("").as_posix()
                labels[key] = lbl_path
    else:
        for lbl_path in sorted(dataset_root.rglob("*.txt")):
            if lbl_path.is_file() and lbl_path.name.lower() not in {"classes.txt", "readme.txt"}:
                rel = lbl_path.relative_to(dataset_root)
                key = rel.with_suffix("").as_posix()
                labels[key] = lbl_path

    return images, labels, dict(split_counts)


def validate_yolo_dataset(
    dataset_root: str | Path,
    *,
    expected_classes: dict[int, str] | None = None,
    data_yaml: str | Path | None = None,
    check_duplicates: bool = True,
) -> ValidationReport:
    """Validate a YOLO dataset directory and return a structured ValidationReport."""
    root = Path(dataset_root).expanduser().resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"Dataset directory does not exist: {root}")

    if expected_classes is not None:
        class_mapping = {int(k): str(v).strip().lower() for k, v in expected_classes.items()}
    elif data_yaml is not None:
        class_mapping = load_class_mapping_from_yaml(Path(data_yaml))
    elif (root / "data.yaml").is_file():
        class_mapping = load_class_mapping_from_yaml(root / "data.yaml")
    else:
        class_mapping = dict(CANONICAL_CLASSES)

    report = ValidationReport(dataset_root=str(root), class_mapping=class_mapping)
    images, labels, split_counts = _discover_image_label_pairs(root)
    report.total_images = len(images)
    report.total_labels = len(labels)
    report.splits_checked = split_counts

    for key, lbl_path in sorted(labels.items()):
        if key not in images:
            report.missing_images.append(str(lbl_path.relative_to(root)))

    for key, img_path in sorted(images.items()):
        if key not in labels:
            report.missing_labels.append(str(img_path.relative_to(root)))

    if check_duplicates:
        hash_map: dict[str, list[str]] = defaultdict(list)
        for key, img_path in sorted(images.items()):
            digest = _sha256_file(img_path)
            hash_map[digest].append(str(img_path.relative_to(root)))
        report.duplicate_images = [paths for paths in hash_map.values() if len(paths) > 1]

    class_counts: Counter[str] = Counter()
    for key, img_path in sorted(images.items()):
        lbl_path = labels.get(key)
        if lbl_path is None:
            continue

        rel_lbl = str(lbl_path.relative_to(root))
        try:
            content = lbl_path.read_text(encoding="utf-8")
        except UnicodeDecodeError as exc:
            report.malformed_label_files.append({"file": rel_lbl, "error": f"UTF-8 decode error: {exc}"})
            continue

        lines = [line.strip() for line in content.splitlines() if line.strip()]
        if not lines:
            report.empty_label_files.append(rel_lbl)
            report.image_breakdown["negative"] += 1
            continue

        image_classes: set[str] = set()
        file_has_malformed = False
        for line_no, line in enumerate(lines, start=1):
            parts = line.split()
            if len(parts) != 5:
                report.invalid_annotations.append(
                    {"file": rel_lbl, "line": line_no, "error": f"Expected 5 columns, got {len(parts)}"}
                )
                file_has_malformed = True
                continue

            try:
                cls_float = float(parts[0])
                cls_id = int(cls_float)
                if cls_float != cls_id:
                    raise ValueError("Class ID must be an integer")
                xc, yc, w, h = (float(parts[1]), float(parts[2]), float(parts[3]), float(parts[4]))
            except ValueError as exc:
                report.invalid_annotations.append({"file": rel_lbl, "line": line_no, "error": str(exc)})
                file_has_malformed = True
                continue

            if not all(math.isfinite(val) for val in (xc, yc, w, h)):
                report.invalid_bboxes.append(
                    {"file": rel_lbl, "line": line_no, "error": "Non-finite coordinate (NaN/Inf)"}
                )
                continue

            if cls_id not in class_mapping:
                report.unknown_class_ids.append(
                    {"file": rel_lbl, "line": line_no, "class_id": cls_id}
                )
            else:
                cls_name = class_mapping[cls_id]
                class_counts[cls_name] += 1
                image_classes.add(cls_name)

            if not (0.0 <= xc <= 1.0 and 0.0 <= yc <= 1.0 and 0.0 < w <= 1.0 and 0.0 < h <= 1.0):
                report.invalid_bboxes.append(
                    {
                        "file": rel_lbl,
                        "line": line_no,
                        "bbox": [xc, yc, w, h],
                        "error": "Normalized coordinates must satisfy 0<=xc,yc<=1 and 0<w,h<=1",
                    }
                )
                continue

            x1 = xc - w / 2.0
            y1 = yc - h / 2.0
            x2 = xc + w / 2.0
            y2 = yc + h / 2.0
            if x1 < -1e-4 or y1 < -1e-4 or x2 > 1.0 + 1e-4 or y2 > 1.0 + 1e-4:
                report.invalid_bboxes.append(
                    {
                        "file": rel_lbl,
                        "line": line_no,
                        "bbox": [xc, yc, w, h],
                        "error": "Bounding box extends outside normalized [0, 1] image bounds",
                    }
                )

        if file_has_malformed:
            report.malformed_label_files.append({"file": rel_lbl, "error": "Contains invalid annotation line(s)"})

        has_fire = "fire" in image_classes
        has_smoke = "smoke" in image_classes
        if has_fire and has_smoke:
            report.image_breakdown["both"] += 1
        elif has_fire:
            report.image_breakdown["fire_only"] += 1
        elif has_smoke:
            report.image_breakdown["smoke_only"] += 1
        elif image_classes:
            report.image_breakdown["other_only"] += 1

    report.class_distribution = dict(sorted(class_counts.items()))
    return report


def format_report(report: ValidationReport) -> str:
    lines = [
        f"Dataset root: {report.dataset_root}",
        f"Class mapping: {report.class_mapping}",
        f"Images: {report.total_images} | Labels: {report.total_labels} | Splits: {report.splits_checked}",
        f"Class distribution: {report.class_distribution}",
        f"Image breakdown: {report.image_breakdown}",
        f"Missing images: {len(report.missing_images)}",
        f"Missing labels: {len(report.missing_labels)}",
        f"Empty label files (negatives): {len(report.empty_label_files)}",
        f"Malformed label files: {len(report.malformed_label_files)}",
        f"Invalid annotations: {len(report.invalid_annotations)}",
        f"Invalid bounding boxes: {len(report.invalid_bboxes)}",
        f"Unknown class IDs: {len(report.unknown_class_ids)}",
        f"Duplicate image groups: {len(report.duplicate_images)}",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate a YOLO Fire & Smoke dataset.")
    parser.add_argument("--dataset", required=True, help="Path to dataset root directory")
    parser.add_argument("--data-yaml", default=None, help="Optional path to data.yaml")
    parser.add_argument("--no-duplicates", action="store_true", help="Skip SHA-256 duplicate image check")
    parser.add_argument("--json-out", default=None, help="Optional path to write JSON validation report")
    parser.add_argument("--strict", action="store_true", help="Exit non-zero if any validation errors are found")
    args = parser.parse_args(argv)

    report = validate_yolo_dataset(
        args.dataset,
        data_yaml=args.data_yaml,
        check_duplicates=not args.no_duplicates,
    )
    print(format_report(report))
    if args.json_out:
        out_path = Path(args.json_out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(report.to_dict(), indent=2), encoding="utf-8")

    if args.strict and report.has_errors:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
