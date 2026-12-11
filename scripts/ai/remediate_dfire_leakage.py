"""Create a leakage-aware grouped split from a prepared D-Fire dataset.

Preserves the source dataset completely untouched and writes a new dataset
where:
1. Verified visual-duplicate / same-camera dHash matches (exact 64-bit dHash
   AND same aspect ratio AND 64x36 RGB thumbnail MAE <= mae_dhash_threshold)
   are grouped into the same split.
2. Verified consecutive frames within the same filename prefix (adjacent
   numeric IDs with identical dimensions and RGB MAE <= mae_seq_threshold)
   are chained into one source-sequence group via Union-Find.
3. Unrelated images that happen to collide on dHash (MAE > mae_dhash_threshold)
   are NOT merged and are logged for audit transparency.
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import random
import re
import shutil
import sys
from typing import Any

import cv2
import numpy as np
import yaml

try:
    from .validate_dataset import CANONICAL_CLASSES, IMAGE_EXTENSIONS, validate_yolo_dataset
except ImportError:  # pragma: no cover
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from validate_dataset import CANONICAL_CLASSES, IMAGE_EXTENSIONS, validate_yolo_dataset


class UnionFind:
    def __init__(self, n: int) -> None:
        self.parent = list(range(n))
        self.rank = [0] * n

    def find(self, x: int) -> int:
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a: int, b: int) -> bool:
        ra, rb = self.find(a), self.find(b)
        if ra == rb:
            return False
        if self.rank[ra] < self.rank[rb]:
            ra, rb = rb, ra
        self.parent[rb] = ra
        if self.rank[ra] == self.rank[rb]:
            self.rank[ra] += 1
        return True


def compute_dhash64_and_thumb(img_path: Path) -> tuple[int, np.ndarray, tuple[int, int]]:
    """Return (64-bit dHash, 64x36 BGR thumbnail, (width, height))."""
    im = cv2.imread(str(img_path))
    if im is None:
        raise ValueError(f"Could not read image: {img_path}")
    h, w = im.shape[:2]
    thumb = cv2.resize(im, (64, 36), interpolation=cv2.INTER_AREA)
    gray = cv2.cvtColor(cv2.resize(im, (9, 8), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
    diff = gray[:, 1:] > gray[:, :-1]
    val = 0
    for bit in diff.flatten():
        val = (val << 1) | int(bit)
    return val, thumb, (w, h)


def parse_prefix_and_index(stem: str) -> tuple[str, int | None]:
    m = re.match(r"^([A-Za-z]+)(\d+)$", stem)
    if m:
        return m.group(1), int(m.group(2))
    return stem, None


def thumb_mae(thumb_a: np.ndarray, thumb_b: np.ndarray) -> float:
    return float(np.mean(np.abs(thumb_a.astype(np.float32) - thumb_b.astype(np.float32))))


def _label_stats(lbl_path: Path) -> tuple[str, int, int]:
    """Return (category, fire_boxes, smoke_boxes) from canonical YOLO label."""
    if not lbl_path.is_file():
        return "negative", 0, 0
    fire_cnt = 0
    smoke_cnt = 0
    for line in lbl_path.read_text(encoding="utf-8").splitlines():
        parts = line.strip().split()
        if len(parts) != 5:
            continue
        cid = int(float(parts[0]))
        if cid == 0:
            fire_cnt += 1
        elif cid == 1:
            smoke_cnt += 1
    if fire_cnt > 0 and smoke_cnt > 0:
        return "both", fire_cnt, smoke_cnt
    if fire_cnt > 0:
        return "fire_only", fire_cnt, smoke_cnt
    if smoke_cnt > 0:
        return "smoke_only", fire_cnt, smoke_cnt
    return "negative", 0, 0


def remediate_leakage(
    source_dir: str | Path,
    output_dir: str | Path,
    *,
    train_ratio: float = 0.65,
    val_ratio: float = 0.15,
    test_ratio: float = 0.20,
    mae_dhash_threshold: float = 18.0,
    mae_seq_threshold: float = 22.0,
    seed: int = 42,
    overwrite: bool = False,
) -> dict[str, Any]:
    src = Path(source_dir).expanduser().resolve()
    dst = Path(output_dir).expanduser().resolve()

    if not src.is_dir():
        raise FileNotFoundError(f"Source dataset does not exist: {src}")
    if src == dst:
        raise ValueError("Output directory must differ from source directory")
    if abs((train_ratio + val_ratio + test_ratio) - 1.0) > 1e-6:
        raise ValueError("Split ratios must sum to 1.0")
    if dst.exists():
        if not overwrite and any(dst.iterdir()):
            raise FileExistsError(f"Output directory {dst} is not empty; pass overwrite=True")
        if overwrite:
            shutil.rmtree(dst)

    items: list[dict[str, Any]] = []
    for orig_split in ("train", "val", "test"):
        img_dir = src / "images" / orig_split
        lbl_dir = src / "labels" / orig_split
        if not img_dir.is_dir():
            continue
        for img_path in sorted(img_dir.iterdir()):
            if not (img_path.is_file() and img_path.suffix.lower() in IMAGE_EXTENSIONS):
                continue
            lbl_path = lbl_dir / f"{img_path.stem}.txt"
            dhash, thumb, dims = compute_dhash64_and_thumb(img_path)
            prefix, seq_idx = parse_prefix_and_index(img_path.stem)
            cat, fire_cnt, smoke_cnt = _label_stats(lbl_path)
            items.append(
                {
                    "idx": len(items),
                    "filename": img_path.name,
                    "stem": img_path.stem,
                    "img_path": img_path,
                    "lbl_path": lbl_path,
                    "original_split": orig_split,
                    "dhash": dhash,
                    "thumb": thumb,
                    "dims": dims,
                    "prefix": prefix,
                    "seq_idx": seq_idx,
                    "category": cat,
                    "fire_boxes": fire_cnt,
                    "smoke_boxes": smoke_cnt,
                }
            )

    if not items:
        raise ValueError(f"No images found under {src / 'images'}")

    n = len(items)
    uf = UnionFind(n)

    # 1. Union verified dHash visual matches
    dhash_buckets: dict[int, list[int]] = defaultdict(list)
    for it in items:
        dhash_buckets[it["dhash"]].append(it["idx"])

    verified_dhash_edges = 0
    unresolved_dhash_pairs: list[dict[str, Any]] = []
    for dhash_val, idxs in dhash_buckets.items():
        if len(idxs) < 2:
            continue
        # Compare against cluster representatives in the bucket
        reps: list[int] = [idxs[0]]
        for cand in idxs[1:]:
            w_c, h_c = items[cand]["dims"]
            ar_c = w_c / max(1, h_c)
            matched = False
            for rep in reps:
                w_r, h_r = items[rep]["dims"]
                ar_r = w_r / max(1, h_r)
                if abs(ar_c - ar_r) <= 0.05:
                    mae = thumb_mae(items[cand]["thumb"], items[rep]["thumb"])
                    if mae <= mae_dhash_threshold:
                        uf.union(rep, cand)
                        verified_dhash_edges += 1
                        matched = True
                        break
            if not matched:
                rep0 = reps[0]
                mae0 = thumb_mae(items[cand]["thumb"], items[rep0]["thumb"])
                unresolved_dhash_pairs.append(
                    {
                        "dhash": hex(dhash_val),
                        "a": f"{items[rep0]['original_split']}/{items[rep0]['filename']}",
                        "b": f"{items[cand]['original_split']}/{items[cand]['filename']}",
                        "mae": round(mae0, 2),
                    }
                )
                reps.append(cand)

    # 2. Union verified consecutive frames within the same filename prefix
    by_prefix: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for it in items:
        if it["seq_idx"] is not None:
            by_prefix[it["prefix"]].append(it)

    verified_seq_edges = 0
    for prefix, plist in by_prefix.items():
        plist.sort(key=lambda x: x["seq_idx"])
        for i in range(len(plist) - 1):
            a, b = plist[i], plist[i + 1]
            if b["seq_idx"] - a["seq_idx"] <= 2 and a["dims"] == b["dims"]:
                if thumb_mae(a["thumb"], b["thumb"]) <= mae_seq_threshold:
                    if uf.union(a["idx"], b["idx"]):
                        verified_seq_edges += 1

    # 3. Collect connected components (verified source/duplicate groups)
    comp_map: dict[int, list[int]] = defaultdict(list)
    for it in items:
        comp_map[uf.find(it["idx"])].append(it["idx"])

    groups = list(comp_map.values())
    rng = random.Random(seed)
    rng.shuffle(groups)
    # Assign largest groups first so giant sequences don't skew split ratios at the end
    groups.sort(key=len, reverse=True)

    splits = ("train", "val", "test")
    targets = {"train": train_ratio, "val": val_ratio, "test": test_ratio}
    total_cats = Counter(it["category"] for it in items)
    split_counts = {s: 0 for s in splits}
    split_cats = {s: Counter() for s in splits}

    group_assignments: list[tuple[int, str, list[int]]] = []
    for g_id, g_idxs in enumerate(groups):
        g_size = len(g_idxs)
        g_cats = Counter(items[idx]["category"] for idx in g_idxs)

        best_split = "train"
        best_score = float("inf")
        for s in splits:
            # Minimize relative fill (count / target_count) so each split grows
            # proportionally toward its target ratio and class distribution.
            new_total_fill = (split_counts[s] + g_size) / (targets[s] * n)
            cat_fill = 0.0
            active_cats = 0
            for cat, cat_total in total_cats.items():
                if cat_total > 0:
                    cat_fill += (split_cats[s][cat] + g_cats[cat]) / (targets[s] * cat_total)
                    active_cats += 1
            avg_cat_fill = cat_fill / max(1, active_cats)
            score = new_total_fill * 2.0 + avg_cat_fill
            if score < best_score:
                best_score = score
                best_split = s

        split_counts[best_split] += g_size
        split_cats[best_split].update(g_cats)
        group_assignments.append((g_id, best_split, g_idxs))

    # 4. Write new dataset and provenance manifest
    for s in splits:
        (dst / "images" / s).mkdir(parents=True, exist_ok=True)
        (dst / "labels" / s).mkdir(parents=True, exist_ok=True)

    provenance: list[dict[str, Any]] = []
    split_summary: dict[str, dict[str, int]] = {
        s: {"images": 0, "fire_only": 0, "smoke_only": 0, "both": 0, "negative": 0, "fire_boxes": 0, "smoke_boxes": 0}
        for s in splits
    }

    for g_id, assigned_split, g_idxs in group_assignments:
        for idx in g_idxs:
            it = items[idx]
            shutil.copy2(it["img_path"], dst / "images" / assigned_split / it["filename"])
            dst_lbl = dst / "labels" / assigned_split / f"{it['stem']}.txt"
            if it["lbl_path"].is_file():
                shutil.copy2(it["lbl_path"], dst_lbl)
            else:
                dst_lbl.write_text("", encoding="utf-8")

            split_summary[assigned_split]["images"] += 1
            split_summary[assigned_split][it["category"]] += 1
            split_summary[assigned_split]["fire_boxes"] += it["fire_boxes"]
            split_summary[assigned_split]["smoke_boxes"] += it["smoke_boxes"]

            provenance.append(
                {
                    "filename": it["filename"],
                    "original_split": it["original_split"],
                    "new_split": assigned_split,
                    "group_id": g_id,
                    "group_size": len(g_idxs),
                    "category": it["category"],
                }
            )

    data_yaml_obj = {
        "path": ".",
        "train": "images/train",
        "val": "images/val",
        "test": "images/test",
        "nc": 2,
        "names": {0: "fire", 1: "smoke"},
    }
    (dst / "data.yaml").write_text(yaml.safe_dump(data_yaml_obj, sort_keys=False), encoding="utf-8")
    (dst / "provenance_manifest.json").write_text(json.dumps(provenance, indent=2), encoding="utf-8")

    # Verify zero verified groups cross splits
    group_splits: dict[int, set[str]] = defaultdict(set)
    for row in provenance:
        group_splits[row["group_id"]].add(row["new_split"])
    cross_split_verified_groups = sum(1 for sp_set in group_splits.values() if len(sp_set) > 1)

    validation = validate_yolo_dataset(dst, data_yaml=dst / "data.yaml", check_duplicates=True)
    multi_groups = [g for g in groups if len(g) > 1]

    report = {
        "source_dataset": str(src),
        "output_dataset": str(dst),
        "total_images": n,
        "total_verified_groups": len(groups),
        "multi_image_groups": len(multi_groups),
        "largest_group_size": max(len(g) for g in groups),
        "verified_dhash_edges": verified_dhash_edges,
        "verified_consecutive_sequence_edges": verified_seq_edges,
        "unresolved_dhash_collisions_count": len(unresolved_dhash_pairs),
        "unresolved_dhash_collisions_sample": unresolved_dhash_pairs[:25],
        "cross_split_verified_groups": cross_split_verified_groups,
        "split_summary": split_summary,
        "validation": validation.to_dict(),
    }
    (dst / "leakage_remediation_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build a leakage-aware grouped D-Fire split.")
    parser.add_argument("--source", required=True, help="Prepared source dataset directory")
    parser.add_argument("--output", required=True, help="Output grouped dataset directory")
    parser.add_argument("--train-ratio", type=float, default=0.65)
    parser.add_argument("--val-ratio", type=float, default=0.15)
    parser.add_argument("--test-ratio", type=float, default=0.20)
    parser.add_argument("--mae-dhash-threshold", type=float, default=18.0)
    parser.add_argument("--mae-seq-threshold", type=float, default=22.0)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--overwrite", action="store_true")
    args = parser.parse_args(argv)

    rep = remediate_leakage(
        args.source,
        args.output,
        train_ratio=args.train_ratio,
        val_ratio=args.val_ratio,
        test_ratio=args.test_ratio,
        mae_dhash_threshold=args.mae_dhash_threshold,
        mae_seq_threshold=args.mae_seq_threshold,
        seed=args.seed,
        overwrite=args.overwrite,
    )
    summary = {k: v for k, v in rep.items() if k not in {"unresolved_dhash_collisions_sample", "validation"}}
    summary["validation_has_errors"] = rep["validation"]["has_errors"]
    print(json.dumps(summary, indent=2))
    return 1 if rep["validation"]["has_errors"] or rep["cross_split_verified_groups"] > 0 else 0


if __name__ == "__main__":
    sys.exit(main())
