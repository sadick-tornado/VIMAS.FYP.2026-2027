"""Prepare and remap D-Fire (or compatible YOLO fire/smoke datasets) for VIMAS.

Key guarantees:
1. Never assumes source class ID 0 == fire or 1 == smoke; reads source class names
   from data.yaml / classes.txt / --source-names and remaps to canonical:
       0: fire
       1: smoke
2. Never modifies or deletes the raw source dataset; writes to a separate output dir.
3. Prevents data leakage across train/val/test splits by grouping frames by
   video/sequence prefix before splitting.
4. Supports adding unlabeled or empty-label hard-negative images (steam, fog,
   clouds, dust, exhaust, sunlight reflections, bright lamps, cooking vapour)
   into evaluation splits without labeling them as fire or smoke.
"""

from __future__ import annotations

import argparse
from collections import defaultdict
import json
from pathlib import Path
import random
import re
import shutil
import sys
from typing import Any

import yaml

try:
    from .validate_dataset import (
        CANONICAL_CLASSES,
        IMAGE_EXTENSIONS,
        load_class_mapping_from_yaml,
        validate_yolo_dataset,
    )
except ImportError:  # pragma: no cover - direct script execution
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from validate_dataset import (
        CANONICAL_CLASSES,
        IMAGE_EXTENSIONS,
        load_class_mapping_from_yaml,
        validate_yolo_dataset,
    )

CANONICAL_NAME_TO_ID: dict[str, int] = {name: cid for cid, name in CANONICAL_CLASSES.items()}


def resolve_source_class_mapping(
    source_root: Path,
    *,
    source_yaml: Path | None = None,
    source_names_override: dict[int, str] | None = None,
) -> dict[int, str]:
    """Determine actual {source_class_id: normalized_name} from dataset config."""
    if source_names_override is not None:
        return {int(k): str(v).strip().lower() for k, v in source_names_override.items()}

    yaml_candidates = [source_yaml] if source_yaml else [source_root / "data.yaml", source_root / "dataset.yaml"]
    for candidate in yaml_candidates:
        if candidate and candidate.is_file():
            return load_class_mapping_from_yaml(candidate)

    classes_txt = source_root / "classes.txt"
    if classes_txt.is_file():
        names = [line.strip().lower() for line in classes_txt.read_text(encoding="utf-8").splitlines() if line.strip()]
        if names:
            return {idx: name for idx, name in enumerate(names)}

    raise FileNotFoundError(
        f"Could not find data.yaml, dataset.yaml, or classes.txt in {source_root}. "
        "Pass --source-yaml or --source-names explicitly so class IDs are never guessed."
    )


def build_canonical_remap(source_classes: dict[int, str]) -> dict[int, int]:
    """Build {source_id: canonical_id} verifying both 'fire' and 'smoke' are present."""
    remap: dict[int, int] = {}
    found_canonical: set[str] = set()
    for src_id, raw_name in source_classes.items():
        norm = str(raw_name).strip().lower()
        if norm in CANONICAL_NAME_TO_ID:
            remap[int(src_id)] = CANONICAL_NAME_TO_ID[norm]
            found_canonical.add(norm)

    missing = sorted(set(CANONICAL_NAME_TO_ID.keys()) - found_canonical)
    if missing:
        raise ValueError(
            f"Source dataset class mapping {source_classes} is missing required class(es): {missing}"
        )
    return remap


def extract_sequence_group(stem: str, pattern: str | None = None) -> str:
    """Extract a sequence/video group key from a frame filename stem to prevent data leakage.

    Examples:
        'AoF0012_00045' -> 'AoF0012'
        'video03_frame_120' -> 'video03'
        'cam1-2026-frame004' -> 'cam1-2026'
        'WEB00123' -> 'WEB00123'
    """
    if pattern:
        match = re.match(pattern, stem)
        if match:
            return match.group(1) if match.groups() else match.group(0)

    # Common video-frame naming: <seq>_frame_<idx>, <seq>_<digits>, <seq>-<digits>
    m = re.match(r"^(.+?)(?:[_-]frame)?[_-]\d+$", stem, flags=re.IGNORECASE)
    if m:
        return m.group(1)
    return stem


def remap_label_content(
    content: str,
    id_remap: dict[int, int],
    *,
    sanitize_bboxes: bool = False,
) -> tuple[str, list[int], int, int]:
    """Remap YOLO label text lines to canonical class IDs.

    Returns (remapped_text, unknown_ids, clamped_count, dropped_degenerate_count).
    """
    out_lines: list[str] = []
    unknown_ids: list[int] = []
    clamped_count = 0
    dropped_degenerate_count = 0
    for raw_line in content.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        parts = line.split()
        if len(parts) != 5:
            raise ValueError(f"Invalid YOLO label row (expected 5 fields): {line!r}")
        src_cls = int(float(parts[0]))
        if src_cls not in id_remap:
            unknown_ids.append(src_cls)
            continue
        canonical_cls = id_remap[src_cls]
        if sanitize_bboxes:
            xc, yc, w, h = (float(parts[1]), float(parts[2]), float(parts[3]), float(parts[4]))
            if w <= 0.0 or h <= 0.0:
                dropped_degenerate_count += 1
                continue
            x1 = xc - w / 2.0
            y1 = yc - h / 2.0
            x2 = xc + w / 2.0
            y2 = yc + h / 2.0
            cx1 = max(0.0, min(1.0, x1))
            cy1 = max(0.0, min(1.0, y1))
            cx2 = max(0.0, min(1.0, x2))
            cy2 = max(0.0, min(1.0, y2))
            if cx2 <= cx1 or cy2 <= cy1:
                dropped_degenerate_count += 1
                continue
            if (cx1, cy1, cx2, cy2) != (x1, y1, x2, y2):
                clamped_count += 1
                xc = (cx1 + cx2) / 2.0
                yc = (cy1 + cy2) / 2.0
                w = cx2 - cx1
                h = cy2 - cy1
                out_lines.append(f"{canonical_cls} {xc:.6f} {yc:.6f} {w:.6f} {h:.6f}")
                continue
        out_lines.append(f"{canonical_cls} {' '.join(parts[1:])}")
    return ("\n".join(out_lines) + ("\n" if out_lines else "")), unknown_ids, clamped_count, dropped_degenerate_count


def _collect_source_pairs(source_root: Path) -> list[tuple[Path, Path | None, str | None]]:
    """Collect (image_path, label_path_or_None, existing_split_or_None) from raw dataset."""
    pairs: list[tuple[Path, Path | None, str | None]] = []
    images_dir = source_root / "images"
    labels_dir = source_root / "labels"

    if images_dir.is_dir():
        for img_path in sorted(images_dir.rglob("*")):
            if not (img_path.is_file() and img_path.suffix.lower() in IMAGE_EXTENSIONS):
                continue
            rel = img_path.relative_to(images_dir)
            split = rel.parts[0] if len(rel.parts) > 1 and rel.parts[0] in {"train", "val", "valid", "test"} else None
            if split == "valid":
                split = "val"
            lbl_candidate = (labels_dir / rel).with_suffix(".txt") if labels_dir.is_dir() else None
            pairs.append((img_path, lbl_candidate if (lbl_candidate and lbl_candidate.is_file()) else None, split))
        return pairs

    # Flat or nested split layout: <split>/images/*.jpg or data/<split>/images/*.jpg
    for img_path in sorted(source_root.rglob("*")):
        if not (img_path.is_file() and img_path.suffix.lower() in IMAGE_EXTENSIONS):
            continue
        rel = img_path.relative_to(source_root)
        split = next((part for part in rel.parts[:-1] if part in {"train", "val", "valid", "test"}), None)
        if split == "valid":
            split = "val"
        # Look for sibling labels/ dir or same-dir .txt
        lbl_same = img_path.with_suffix(".txt")
        lbl_sibling = Path(str(img_path).replace("/images/", "/labels/")).with_suffix(".txt")
        lbl = lbl_sibling if lbl_sibling.is_file() else (lbl_same if lbl_same.is_file() else None)
        pairs.append((img_path, lbl, split))
    return pairs


def prepare_dfire_dataset(
    source_dir: str | Path,
    output_dir: str | Path,
    *,
    source_yaml: str | Path | None = None,
    source_names_override: dict[int, str] | None = None,
    train_ratio: float = 0.75,
    val_ratio: float = 0.15,
    test_ratio: float = 0.10,
    seed: int = 42,
    preserve_splits: bool = False,
    sequence_regex: str | None = None,
    hard_negatives_dir: str | Path | None = None,
    hard_negatives_split: str = "test",
    sanitize_bboxes: bool = False,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Prepare and remap dataset into canonical VIMAS YOLO layout with leakage-safe splits."""
    src = Path(source_dir).expanduser().resolve()
    dst = Path(output_dir).expanduser().resolve()

    if not src.is_dir():
        raise FileNotFoundError(f"Source dataset directory does not exist: {src}")
    if src == dst:
        raise ValueError("Output directory must be different from source directory to avoid overwriting raw data")
    if dst.exists():
        if not overwrite and any(dst.iterdir()):
            raise FileExistsError(f"Output directory {dst} is not empty; pass overwrite=True to replace")
        if overwrite:
            shutil.rmtree(dst)

    if abs((train_ratio + val_ratio + test_ratio) - 1.0) > 1e-6:
        raise ValueError("train_ratio + val_ratio + test_ratio must sum to 1.0")

    src_yaml_path = Path(source_yaml).expanduser().resolve() if source_yaml else None
    source_classes = resolve_source_class_mapping(
        src,
        source_yaml=src_yaml_path,
        source_names_override=source_names_override,
    )
    id_remap = build_canonical_remap(source_classes)

    pairs = _collect_source_pairs(src)
    if not pairs:
        raise ValueError(f"No images found in source dataset: {src}")

    # Group by sequence to prevent data leakage across splits
    groups: dict[str, list[tuple[Path, Path | None, str | None]]] = defaultdict(list)
    for item in pairs:
        group_key = extract_sequence_group(item[0].stem, pattern=sequence_regex)
        groups[group_key].append(item)

    split_assignments: dict[str, str] = {}
    if preserve_splits and all(item[2] in {"train", "val", "test"} for item in pairs):
        for group_key, items in groups.items():
            # Majority/first split for group to prevent cross-split leakage
            split_assignments[group_key] = items[0][2] or "train"
    else:
        rng = random.Random(seed)
        group_keys = sorted(groups.keys())
        rng.shuffle(group_keys)
        total_items = len(pairs)
        train_target = total_items * train_ratio
        val_target = total_items * (train_ratio + val_ratio)
        cumulative = 0
        for gkey in group_keys:
            if cumulative < train_target:
                split_assignments[gkey] = "train"
            elif cumulative < val_target:
                split_assignments[gkey] = "val"
            else:
                split_assignments[gkey] = "test"
            cumulative += len(groups[gkey])

    for split in ("train", "val", "test"):
        (dst / "images" / split).mkdir(parents=True, exist_ok=True)
        (dst / "labels" / split).mkdir(parents=True, exist_ok=True)

    remapped_count = 0
    skipped_unknown_boxes = 0
    clamped_boxes = 0
    dropped_degenerate_boxes = 0
    for group_key, items in groups.items():
        split = split_assignments[group_key]
        for img_path, lbl_path, _ in items:
            dst_img = dst / "images" / split / img_path.name
            dst_lbl = dst / "labels" / split / f"{img_path.stem}.txt"
            shutil.copy2(img_path, dst_img)
            if lbl_path is not None and lbl_path.is_file():
                raw_text = lbl_path.read_text(encoding="utf-8")
                remapped_text, unknowns, clamped, dropped = remap_label_content(
                    raw_text,
                    id_remap,
                    sanitize_bboxes=sanitize_bboxes,
                )
                skipped_unknown_boxes += len(unknowns)
                clamped_boxes += clamped
                dropped_degenerate_boxes += dropped
                dst_lbl.write_text(remapped_text, encoding="utf-8")
            else:
                dst_lbl.write_text("", encoding="utf-8")
            remapped_count += 1

    hard_negative_files: list[str] = []
    if hard_negatives_dir is not None:
        hn_src = Path(hard_negatives_dir).expanduser().resolve()
        if not hn_src.is_dir():
            raise FileNotFoundError(f"Hard-negatives directory does not exist: {hn_src}")
        if hard_negatives_split not in {"train", "val", "test"}:
            raise ValueError("hard_negatives_split must be 'train', 'val', or 'test'")
        for img_path in sorted(hn_src.rglob("*")):
            if img_path.is_file() and img_path.suffix.lower() in IMAGE_EXTENSIONS:
                out_name = f"hardneg_{img_path.name}"
                shutil.copy2(img_path, dst / "images" / hard_negatives_split / out_name)
                (dst / "labels" / hard_negatives_split / f"hardneg_{img_path.stem}.txt").write_text("", encoding="utf-8")
                hard_negative_files.append(out_name)

    data_yaml_obj = {
        "path": str(dst),
        "train": "images/train",
        "val": "images/val",
        "test": "images/test",
        "nc": 2,
        "names": {0: "fire", 1: "smoke"},
    }
    (dst / "data.yaml").write_text(yaml.safe_dump(data_yaml_obj, sort_keys=False), encoding="utf-8")

    validation = validate_yolo_dataset(dst, data_yaml=dst / "data.yaml")
    metadata = {
        "source_dir": str(src),
        "output_dir": str(dst),
        "source_classes": source_classes,
        "id_remap": {str(k): v for k, v in id_remap.items()},
        "canonical_classes": CANONICAL_CLASSES,
        "total_processed_images": remapped_count,
        "sequence_groups": len(groups),
        "skipped_unknown_boxes": skipped_unknown_boxes,
        "clamped_boxes": clamped_boxes,
        "dropped_degenerate_boxes": dropped_degenerate_boxes,
        "hard_negatives_added": len(hard_negative_files),
        "hard_negatives_split": hard_negatives_split if hard_negative_files else None,
        "validation": validation.to_dict(),
    }
    (dst / "preparation_metadata.json").write_text(json.dumps(metadata, indent=2), encoding="utf-8")
    return metadata


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Prepare and remap D-Fire dataset to canonical VIMAS format.")
    parser.add_argument("--source", required=True, help="Path to raw downloaded dataset")
    parser.add_argument("--output", required=True, help="Output directory for prepared dataset")
    parser.add_argument("--source-yaml", default=None, help="Explicit source data.yaml path")
    parser.add_argument("--train-ratio", type=float, default=0.75)
    parser.add_argument("--val-ratio", type=float, default=0.15)
    parser.add_argument("--test-ratio", type=float, default=0.10)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--preserve-splits", action="store_true")
    parser.add_argument("--sequence-regex", default=None, help="Optional regex with group 1 for sequence ID")
    parser.add_argument("--hard-negatives", default=None, help="Optional directory of hard-negative images")
    parser.add_argument("--hard-negatives-split", default="test", choices=["train", "val", "test"])
    parser.add_argument("--sanitize-bboxes", action="store_true", help="Clamp edge-overflowing boxes to [0,1] and drop zero-area boxes")
    parser.add_argument("--overwrite", action="store_true")
    args = parser.parse_args(argv)

    meta = prepare_dfire_dataset(
        args.source,
        args.output,
        source_yaml=args.source_yaml,
        train_ratio=args.train_ratio,
        val_ratio=args.val_ratio,
        test_ratio=args.test_ratio,
        seed=args.seed,
        preserve_splits=args.preserve_splits,
        sequence_regex=args.sequence_regex,
        hard_negatives_dir=args.hard_negatives,
        hard_negatives_split=args.hard_negatives_split,
        sanitize_bboxes=args.sanitize_bboxes,
        overwrite=args.overwrite,
    )
    print(json.dumps({k: v for k, v in meta.items() if k != "validation"}, indent=2))
    print(f"Prepared dataset validation has_errors={meta['validation']['has_errors']}")
    return 1 if meta["validation"]["has_errors"] else 0


if __name__ == "__main__":
    sys.exit(main())
