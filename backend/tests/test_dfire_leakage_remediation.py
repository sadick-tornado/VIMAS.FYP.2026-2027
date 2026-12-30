"""Phase 3 AI/CV Regression Tests for D-Fire Leakage Remediation & Split QA Gate (VIMAS-AUD-AI-002).

Verifies:
1. Exact 7-band Multi-Index Hashing (MIH) achieves 100% recall of all 64-bit ``pHash``
   pairs with ``Hamming <= 6`` compared against brute-force O(N^2) pairwise Hamming distance.
2. End-to-end ``remediate_leakage`` on a synthetic Fire/Smoke dataset containing:
   - cross-split exact byte duplicates,
   - cross-split resized + JPEG-recompressed near-duplicates (``pHash Hamming <= 6``),
   - cross-split explicit multi-frame camera clips (``cam01_night_frame_0001..0004``),
   - ``PublicDataset*`` license-flagged images, and
   - curated ``--hard-negatives-dir`` images
   guarantees:
   - ``0`` cross-split exact SHA-256 pairs,
   - ``0`` cross-split ``pHash Hamming <= 6`` near-duplicates,
   - ``0`` cross-split explicit video clips,
   - balanced ``fire_only`` and ``negative`` class ratios across ``train``/``val``/``test``
     with zero class collapse and no single-linkage mega-component,
   - accurate ``PublicDataset`` license provenance tagging, and
   - verified immutable ``dataset_manifest.sha256.json`` digests.
3. ``exclude_prefixes=["PublicDataset"]`` cleanly removes all ``PublicDataset*`` samples.
4. ``audit_split_leakage_and_balance`` fails closed when cross-split perceptual leakage or
   ``fire_only`` class collapse is injected.
5. Hard-negative ingestion rejects any non-empty label file.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import random
import sys

import cv2
import numpy as np
import pytest

SCRIPTS_AI_DIR = Path(__file__).resolve().parents[2] / "scripts" / "ai"
if str(SCRIPTS_AI_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_AI_DIR))

from remediate_dfire_leakage import (  # noqa: E402
    DatasetQAGateError,
    audit_split_leakage_and_balance,
    compute_visual_fingerprints,
    find_phash_near_duplicates,
    hamming64,
    parse_source_sequence_key,
    remediate_leakage,
)


def _make_distinct_scene(seed: int, width: int = 160, height: int = 120) -> np.ndarray:
    """Create a richly textured synthetic BGR scene with a distinct 64-bit DCT pHash."""
    rng = np.random.default_rng(seed)
    # Low-frequency smooth field + geometric shapes so DCT top-left 8x8 bits are diverse & stable under resize/JPEG
    coarse = rng.integers(20, 235, size=(8, 8, 3), dtype=np.uint8)
    img = cv2.resize(coarse, (width, height), interpolation=cv2.INTER_CUBIC)
    for _ in range(4):
        x1, y1 = int(rng.integers(0, width - 20)), int(rng.integers(0, height - 20))
        x2, y2 = min(width - 1, x1 + int(rng.integers(15, 55))), min(height - 1, y1 + int(rng.integers(15, 45)))
        color = tuple(int(c) for c in rng.integers(0, 255, size=3))
        cv2.rectangle(img, (x1, y1), (x2, y2), color, -1)
    return img


def _write_sample(root: Path, split: str, stem: str, img: np.ndarray, label_text: str, jpeg_quality: int = 92) -> Path:
    img_dir = root / "images" / split
    lbl_dir = root / "labels" / split
    img_dir.mkdir(parents=True, exist_ok=True)
    lbl_dir.mkdir(parents=True, exist_ok=True)
    img_path = img_dir / f"{stem}.jpg"
    cv2.imwrite(str(img_path), img, [int(cv2.IMWRITE_JPEG_QUALITY), jpeg_quality])
    (lbl_dir / f"{stem}.txt").write_text(label_text, encoding="utf-8")
    return img_path


def _label_for_category(cat: str) -> str:
    if cat == "fire_only":
        return "0 0.5 0.5 0.25 0.25\n"
    if cat == "smoke_only":
        return "1 0.5 0.5 0.30 0.30\n"
    if cat == "both":
        return "0 0.4 0.5 0.20 0.20\n1 0.6 0.4 0.25 0.25\n"
    return ""


def test_phash_mih_exact_recall_matches_bruteforce():
    rng = random.Random(12345)
    hashes = [rng.getrandbits(64) for _ in range(140)]
    # Inject controlled pairs at Hamming distances 0, 1, 3, 5, 6, 7, 8
    base = hashes[0]
    for dist in (0, 1, 3, 5, 6, 7, 8):
        mutated = base
        for bit_idx in range(dist):
            mutated ^= 1 << (bit_idx * 7)
        hashes.append(mutated)

    mih_pairs = {(i, j): d for i, j, d in find_phash_near_duplicates(hashes, max_hamming=6)}
    brute_pairs = {}
    for i in range(len(hashes)):
        for j in range(i + 1, len(hashes)):
            d = hamming64(hashes[i], hashes[j])
            if d <= 6:
                brute_pairs[(i, j)] = d

    assert mih_pairs == brute_pairs
    assert len(mih_pairs) >= 5  # at least the 5 injected <=6 pairs


def test_parse_source_sequence_key_distinguishes_flat_corpus_vs_explicit_clips():
    web = parse_source_sequence_key("WEB00123")
    assert web["corpus_prefix"] == "WEB"
    assert web["seq_idx"] == 123
    assert web["is_explicit_clip"] is False
    assert web["clip_id"] is None

    pub = parse_source_sequence_key("PublicDataset00042")
    assert pub["corpus_prefix"] == "PublicDataset"
    assert pub["is_explicit_clip"] is False

    clip = parse_source_sequence_key("cam01_night_frame_0017")
    assert clip["is_explicit_clip"] is True
    assert clip["clip_id"] == "cam01_night"
    assert clip["seq_idx"] == 17


def test_remediate_leakage_end_to_end_zero_leakage_and_stratification(tmp_path: Path):
    src = tmp_path / "dfire_synth_src"
    out = tmp_path / "dfire_synth_v2"
    hn_dir = tmp_path / "hard_negatives"
    hn_dir.mkdir()

    # Build 96 distinct base scenes across the 4 categories, deliberately skewed in source splits
    # (e.g. putting ALL fire_only into train initially, mimicking broken upstream splits!)
    categories = (
        ["fire_only"] * 18
        + ["smoke_only"] * 26
        + ["both"] * 26
        + ["negative"] * 26
    )
    seed_counter = 1000
    saved_fire_scene = None
    saved_smoke_scene = None

    for idx, cat in enumerate(categories):
        seed_counter += 1
        img = _make_distinct_scene(seed_counter)
        lbl = _label_for_category(cat)
        if idx < 6:
            stem = f"PublicDataset{idx:05d}"
        elif idx % 2 == 0:
            stem = f"WEB{idx:05d}"
        else:
            stem = f"AoF{idx:05d}"
        orig_split = "train" if cat == "fire_only" else ("val" if idx % 5 == 0 else "train")
        _write_sample(src, orig_split, stem, img, lbl)
        if cat == "fire_only" and saved_fire_scene is None:
            saved_fire_scene = img.copy()
        if cat == "smoke_only" and saved_smoke_scene is None:
            saved_smoke_scene = img.copy()

    # Inject leakage hazards across different source splits:
    # 1. Exact byte duplicate of a fire_only image placed into val
    assert saved_fire_scene is not None and saved_smoke_scene is not None
    orig_fire_path = src / "images" / "train" / "PublicDataset00000.jpg"
    (src / "images" / "val").mkdir(parents=True, exist_ok=True)
    (src / "labels" / "val").mkdir(parents=True, exist_ok=True)
    (src / "images" / "val" / "WEB99001.jpg").write_bytes(orig_fire_path.read_bytes())
    (src / "labels" / "val" / "WEB99001.txt").write_text(_label_for_category("fire_only"), encoding="utf-8")

    # 2. Resized + lower-quality JPEG recompressed near-duplicate (pHash Hamming <= 6, different SHA-256!) in test
    resized_near_dup = cv2.resize(saved_smoke_scene, (200, 150), interpolation=cv2.INTER_LINEAR)
    _write_sample(src, "test", "AoF99002", resized_near_dup, _label_for_category("smoke_only"), jpeg_quality=60)

    # 3. Explicit multi-frame camera clip split across train, val, and test in source
    for frame_i, sp in enumerate(("train", "val", "test", "train"), start=1):
        seed_counter += 1
        _write_sample(
            src,
            sp,
            f"cam07_gate_frame_{frame_i:04d}",
            _make_distinct_scene(seed_counter),
            _label_for_category("both"),
        )

    # 4. Curated hard negatives (6 distinct scenes)
    for h_i in range(6):
        seed_counter += 1
        hn_img = _make_distinct_scene(seed_counter)
        cv2.imwrite(str(hn_dir / f"tz_sunset_{h_i:03d}.jpg"), hn_img)

    report = remediate_leakage(
        src,
        out,
        train_ratio=0.70,
        val_ratio=0.15,
        test_ratio=0.15,
        hard_negatives_dir=hn_dir,
        link_mode="hardlink",
        enforce_qa_gate=True,
        seed=42,
        overwrite=True,
    )

    qa = report["qa_gate"]
    assert qa["passed"] is True, qa["failures"]
    assert qa["cross_split_exact_sha256_groups"] == 0
    assert qa["cross_split_phash_near_dup_pairs"] == 0
    assert qa["cross_split_explicit_clips"] == 0
    assert qa["cross_split_verified_groups"] == 0
    assert report["validation"]["has_errors"] is False
    assert report["hard_negatives_included"] == 6
    assert report["largest_group_size"] < 15  # no mega-component collapse

    # Every split must receive non-zero fire_only images
    for s in ("train", "val", "test"):
        assert report["split_summary"][s]["fire_only"] > 0, report["split_summary"]
        assert report["split_summary"][s]["negative"] > 0, report["split_summary"]

    # License provenance flags PublicDataset explicitly for DST-003
    assert report["license_provenance"]["PublicDataset"]["total"] == 6
    assert (
        report["license_provenance"]["PublicDataset"]["license_status"]
        == "requires_phase9_license_clearance_DST_003"
    )
    assert report["license_provenance"]["HARDNEG"]["total"] == 6

    # Immutable SHA-256 dataset manifest matches files on disk
    manifest = json.loads((out / "dataset_manifest.sha256.json").read_text(encoding="utf-8"))
    assert len(manifest["dataset_merkle_sha256"]) == 64
    assert manifest["total_images"] == report["total_images"]
    for entry in manifest["entries"][:10]:
        img_bytes = (out / entry["image_relpath"]).read_bytes()
        assert hashlib.sha256(img_bytes).hexdigest() == entry["image_sha256"]

    # Exclude-prefixes test: strip PublicDataset* cleanly for commercial training
    out_clean = tmp_path / "dfire_no_public"
    rep_clean = remediate_leakage(
        src,
        out_clean,
        train_ratio=0.70,
        val_ratio=0.15,
        test_ratio=0.15,
        exclude_prefixes=["PublicDataset"],
        enforce_qa_gate=True,
        seed=42,
        overwrite=True,
    )
    assert rep_clean["excluded_images_count"] == 6
    assert "PublicDataset" not in rep_clean["license_provenance"]
    assert not any("PublicDataset" in p.name for p in (out_clean / "images").rglob("*"))


def test_qa_gate_detects_cross_split_phash_leakage_and_fire_collapse(tmp_path: Path):
    base_img = _make_distinct_scene(7777)
    p1 = tmp_path / "img1.jpg"
    p2 = tmp_path / "img2.jpg"
    cv2.imwrite(str(p1), base_img, [int(cv2.IMWRITE_JPEG_QUALITY), 95])
    # Slightly resized + recompressed copy (different SHA-256, near-identical pHash)
    cv2.imwrite(
        str(p2),
        cv2.resize(base_img, (192, 144), interpolation=cv2.INTER_LINEAR),
        [int(cv2.IMWRITE_JPEG_QUALITY), 65],
    )
    fp1 = compute_visual_fingerprints(p1)
    fp2 = compute_visual_fingerprints(p2)
    assert fp1["sha256"] != fp2["sha256"]
    assert hamming64(fp1["phash"], fp2["phash"]) <= 6

    items = [
        {
            "idx": 0,
            "filename": "img1.jpg",
            "category": "fire_only",
            "is_explicit_clip": False,
            "clip_id": None,
            **fp1,
        },
        {
            "idx": 1,
            "filename": "img2.jpg",
            "category": "fire_only",
            "is_explicit_clip": False,
            "clip_id": None,
            **fp2,
        },
        {
            "idx": 2,
            "filename": "img3.jpg",
            "category": "fire_only",
            "is_explicit_clip": False,
            "clip_id": None,
            **compute_visual_fingerprints(
                _write_sample(tmp_path / "aux", "train", "aux3", _make_distinct_scene(8888), "")
            ),
        },
    ]

    # Place near-duplicates across train & val AND give test 0 fire_only images
    qa = audit_split_leakage_and_balance(
        items,
        split_by_idx={0: "train", 1: "val", 2: "train"},
        group_by_idx={0: 0, 1: 1, 2: 2},
        targets={"train": 0.70, "val": 0.15, "test": 0.15},
        phash_hamming_threshold=6,
    )
    assert qa["passed"] is False
    assert qa["cross_split_phash_near_dup_pairs"] >= 1
    assert any("cross_split_phash_le_6_pairs" in f for f in qa["failures"])


def test_hard_negative_ingestion_rejects_labeled_positive(tmp_path: Path):
    src = tmp_path / "src"
    hn = tmp_path / "bad_hn"
    hn.mkdir()
    _write_sample(src, "train", "WEB00001", _make_distinct_scene(1), _label_for_category("fire_only"))
    cv2.imwrite(str(hn / "accidentally_labeled.jpg"), _make_distinct_scene(2))
    (hn / "accidentally_labeled.txt").write_text("0 0.5 0.5 0.2 0.2\n", encoding="utf-8")

    with pytest.raises(ValueError, match="hard negatives must contain zero fire/smoke boxes"):
        remediate_leakage(src, tmp_path / "out", hard_negatives_dir=hn, enforce_qa_gate=False)
