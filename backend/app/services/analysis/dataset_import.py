"""Controlled local Phase 5F 87-video dataset catalogue & strict path containment.

Reads the validated compatibility inventory from ``settings.phase5f_dataset_dir``:
  - ``reports/final_video_compatibility.csv``
  - ``reports/video_metadata.csv``
  - ``reports/rawvideo_normalization.csv``

Security guarantees:
  - No arbitrary filesystem paths or user-supplied paths outside ``dataset_root`` are permitted.
  - All resolved original and effective processing paths must reside strictly under ``dataset_root``.
  - For the 6 normalized MJPEG videos, ``original_video_path`` points to ``raw/...`` and
    ``effective_processing_path`` points to ``normalized/mjpeg_rawvideo/...`` without modifying
    or copying any dataset files.
"""

from __future__ import annotations

import csv
from pathlib import Path
import re
from typing import Any

from app.core.config import settings

CLIP_ID_SANITIZE_RE = re.compile(r"[^A-Za-z0-9._-]+")


class DatasetImportError(RuntimeError):
    """Raised when the configured Phase 5F dataset or requested entry is invalid."""


class DatasetPathSecurityError(PermissionError):
    """Raised when a path escapes the configured Phase 5F dataset root."""


def resolve_contained_dataset_path(dataset_root: Path, relative_subpath: str | Path) -> Path:
    """Resolve ``relative_subpath`` strictly inside ``dataset_root``; reject traversal."""
    root = dataset_root.expanduser().resolve()
    raw_str = str(relative_subpath).strip().replace("\\", "/")
    if not raw_str or "\x00" in raw_str:
        raise DatasetPathSecurityError("Empty or malformed dataset relative path")
    rel_obj = Path(raw_str)
    if rel_obj.is_absolute() or ".." in rel_obj.parts:
        raise DatasetPathSecurityError(
            f"Path traversal or absolute path outside dataset root rejected: {relative_subpath!r}"
        )
    resolved = (root / rel_obj).resolve()
    if resolved == root or root not in resolved.parents:
        raise DatasetPathSecurityError(
            f"Resolved path {resolved} escapes configured dataset root {root}"
        )
    return resolved


def is_contained_in_dataset_root(candidate: Path, dataset_root: Path | None = None) -> bool:
    """Return True iff ``candidate`` resolves strictly inside the configured Phase 5F dataset root."""
    root = (dataset_root or settings.phase5f_dataset_dir).expanduser().resolve()
    try:
        resolved = candidate.expanduser().resolve()
    except OSError:
        return False
    return resolved != root and root in resolved.parents


def _make_clip_id(source_rel: str) -> str:
    stem_no_ext = source_rel.rsplit(".", 1)[0] if "." in source_rel else source_rel
    cleaned = stem_no_ext.replace("/", "__")
    cleaned = CLIP_ID_SANITIZE_RE.sub("_", cleaned).strip("_")
    return cleaned or "clip"


def _infer_category_hint(source_rel: str) -> str:
    lowered = source_rel.lower()
    if "hard_negative" in lowered:
        return "hard_negative"
    if "/neg/" in lowered or lowered.startswith("neg"):
        return "negative"
    if "firesense_fire/pos" in lowered or "short_distance_flame" in lowered:
        return "positive_fire"
    if "firesense_smoke/pos" in lowered or "smoke" in lowered:
        return "positive_smoke"
    return "unclassified"


def _derive_recording_and_group_ids(source_rel: str) -> tuple[str, str]:
    """Derive deterministic anti-leakage ``(source_recording_id, source_group_id)``."""
    parts = [p for p in source_rel.replace("\\", "/").split("/") if p]
    dataset_prefix = parts[0] if parts else "phase5f"
    stem = Path(source_rel).stem
    rec_id = CLIP_ID_SANITIZE_RE.sub("_", f"{dataset_prefix}__{stem}").strip("_")

    # Group multi-segment recordings sharing base scene prefix (e.g. indoor_night_20m_heptane_CCD_001/002)
    grp_stem = re.sub(r"[_-]?\d{3}$", "", stem)
    grp_id = CLIP_ID_SANITIZE_RE.sub("_", f"{dataset_prefix}__{grp_stem}").strip("_")
    return rec_id, (grp_id or rec_id)


def load_phase5f_catalogue(dataset_dir: Path | None = None) -> dict[str, Any]:
    """Load and validate the 87-video Phase 5F catalogue from authoritative CSV reports."""
    root = (dataset_dir or settings.phase5f_dataset_dir).expanduser().resolve()
    if not root.is_dir():
        raise DatasetImportError(f"Configured Phase 5F dataset directory not found: {root}")

    comp_csv = resolve_contained_dataset_path(root, "reports/final_video_compatibility.csv")
    meta_csv = resolve_contained_dataset_path(root, "reports/video_metadata.csv")
    norm_csv = resolve_contained_dataset_path(root, "reports/rawvideo_normalization.csv")

    if not comp_csv.is_file():
        raise DatasetImportError(f"Authoritative compatibility report missing: {comp_csv}")

    meta_by_rel: dict[str, dict[str, str]] = {}
    if meta_csv.is_file():
        with meta_csv.open("r", encoding="utf-8", newline="") as f:
            for row in csv.DictReader(f):
                rel = (row.get("relative_path") or "").strip()
                if rel:
                    meta_by_rel[rel] = row

    norm_by_source: dict[str, dict[str, str]] = {}
    if norm_csv.is_file():
        with norm_csv.open("r", encoding="utf-8", newline="") as f:
            for row in csv.DictReader(f):
                src = (row.get("source") or "").strip()
                if src:
                    norm_by_source[src] = row

    entries: list[dict[str, Any]] = []
    normalized_count = 0
    dataset_sources: set[str] = set()

    with comp_csv.open("r", encoding="utf-8", newline="") as f:
        for idx, row in enumerate(csv.DictReader(f), start=1):
            source_rel = (row.get("source") or "").strip()
            effective_rel = (row.get("effective_path") or "").strip()
            status = (row.get("status") or "").strip().upper()
            input_type = (row.get("input_type") or "original").strip()
            if not source_rel or not effective_rel:
                continue

            original_rel = f"raw/{source_rel}" if not source_rel.startswith("raw/") else source_rel
            orig_abs = resolve_contained_dataset_path(root, original_rel)
            eff_abs = resolve_contained_dataset_path(root, effective_rel)

            meta_row = meta_by_rel.get(source_rel, {})
            norm_row = norm_by_source.get(source_rel)
            is_normalized = input_type == "normalized_mjpeg" or norm_row is not None
            if is_normalized:
                normalized_count += 1

            ds_source = (
                (meta_row.get("source") or "").strip()
                or source_rel.split("/", 1)[0]
            )
            dataset_sources.add(ds_source)

            clip_id = _make_clip_id(source_rel)
            rec_id, grp_id = _derive_recording_and_group_ids(source_rel)

            width = int(float(meta_row.get("width") or 0))
            height = int(float(meta_row.get("height") or 0))
            fps = round(float(meta_row.get("fps") or 0.0), 4)
            duration_s = round(float(meta_row.get("duration_seconds") or 0.0), 4)
            frames = int(float(row.get("opencv_decoded_frames") or meta_row.get("frame_count") or 0))
            size_mb = round(float(meta_row.get("file_size_mb") or 0.0), 3)
            raw_codec = (meta_row.get("codec") or row.get("ffprobe_codec") or "unknown").strip()
            proc_codec = (row.get("ffprobe_codec") or raw_codec).strip()

            entries.append(
                {
                    "index": idx,
                    "clip_id": clip_id,
                    "source": source_rel,
                    "filename": Path(source_rel).name,
                    "dataset_source_name": ds_source,
                    "category_hint": _infer_category_hint(source_rel),
                    "input_type": input_type,
                    "is_normalized": is_normalized,
                    "original_relative_path": original_rel,
                    "effective_relative_path": effective_rel,
                    "original_video_path": str(orig_abs),
                    "effective_processing_path": str(eff_abs),
                    "original_exists": orig_abs.is_file(),
                    "effective_exists": eff_abs.is_file(),
                    "raw_codec": raw_codec,
                    "processing_codec": proc_codec,
                    "width": width,
                    "height": height,
                    "fps": fps,
                    "duration_seconds": duration_s,
                    "frame_count": frames,
                    "file_size_mb": size_mb,
                    "compatibility_status": status,
                    "compatibility_detail": (row.get("detail") or "").strip(),
                    "source_recording_id": rec_id,
                    "source_group_id": grp_id,
                }
            )

    return {
        "dataset_root": str(root),
        "total_videos": len(entries),
        "normalized_videos_count": normalized_count,
        "dataset_sources": sorted(dataset_sources),
        "videos": entries,
    }


def resolve_catalogue_selection(
    selectors: list[str],
    *,
    dataset_dir: Path | None = None,
) -> list[dict[str, Any]]:
    """Resolve one or more selected catalogue ``clip_id`` or ``source`` identifiers safely."""
    if not selectors:
        raise DatasetImportError("Select at least one dataset video to import.")

    catalogue = load_phase5f_catalogue(dataset_dir)
    by_clip: dict[str, dict[str, Any]] = {}
    by_source: dict[str, dict[str, Any]] = {}
    for item in catalogue["videos"]:
        by_clip[item["clip_id"]] = item
        by_source[item["source"]] = item
        by_source[item["original_relative_path"]] = item

    resolved: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for raw_sel in selectors:
        key = str(raw_sel or "").strip().replace("\\", "/")
        if not key or ".." in Path(key).parts or "\x00" in key:
            raise DatasetPathSecurityError(f"Invalid dataset selector rejected: {raw_sel!r}")
        entry = by_clip.get(key) or by_source.get(key)
        if entry is None:
            raise DatasetImportError(
                f"Video {raw_sel!r} is not in the approved Phase 5F compatibility catalogue."
            )
        if entry["compatibility_status"] != "PASS":
            raise DatasetImportError(
                f"Video {raw_sel!r} did not pass compatibility audit ({entry['compatibility_status']})."
            )
        if not entry["original_exists"] or not entry["effective_exists"]:
            raise DatasetImportError(
                f"Dataset video file missing on disk for {entry['source']}."
            )
        if entry["clip_id"] not in seen_ids:
            seen_ids.add(entry["clip_id"])
            resolved.append(entry)

    return resolved
