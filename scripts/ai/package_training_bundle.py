"""Package a prepared VIMAS Fire & Smoke dataset into a portable cloud bundle.

- Sets ``path: .`` in ``data.yaml`` inside the archive so it works in Colab/Kaggle
  without modifying the local prepared dataset's ``data.yaml`` unless requested.
- Generates a SHA-256 checksum file (``.sha256``) and JSON manifest for integrity
  verification after upload to Google Drive / Kaggle.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys
from typing import Any
import zipfile

import yaml

try:
    from .validate_dataset import CANONICAL_CLASSES, load_class_mapping_from_yaml
except ImportError:  # pragma: no cover
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from validate_dataset import CANONICAL_CLASSES, load_class_mapping_from_yaml


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1048576), b""):
            digest.update(chunk)
    return digest.hexdigest()


def create_portable_bundle(
    dataset_dir: str | Path,
    output_zip: str | Path,
    *,
    compress: bool = False,
) -> dict[str, Any]:
    """Create a portable .zip archive and .sha256 manifest from a prepared dataset."""
    src = Path(dataset_dir).expanduser().resolve()
    out = Path(output_zip).expanduser().resolve()
    data_yaml = src / "data.yaml"
    if not data_yaml.is_file():
        raise FileNotFoundError(f"Missing data.yaml in prepared dataset: {data_yaml}")

    mapping = load_class_mapping_from_yaml(data_yaml)
    if mapping != CANONICAL_CLASSES:
        raise ValueError(f"Expected canonical classes {CANONICAL_CLASSES}, got {mapping}")

    raw_yaml = yaml.safe_load(data_yaml.read_text(encoding="utf-8"))
    portable_yaml = dict(raw_yaml)
    portable_yaml["path"] = "."
    portable_yaml_text = yaml.safe_dump(portable_yaml, sort_keys=False)

    out.parent.mkdir(parents=True, exist_ok=True)
    compression = zipfile.ZIP_DEFLATED if compress else zipfile.ZIP_STORED

    file_count = 0
    with zipfile.ZipFile(out, mode="w", compression=compression) as zf:
        zf.writestr("data.yaml", portable_yaml_text)
        file_count += 1
        for sub in ("images", "labels"):
            sub_dir = src / sub
            if not sub_dir.is_dir():
                raise FileNotFoundError(f"Missing expected directory: {sub_dir}")
            for file_path in sorted(sub_dir.rglob("*")):
                if file_path.is_file():
                    rel = file_path.relative_to(src).as_posix()
                    zf.write(file_path, arcname=rel)
                    file_count += 1
        for meta_name in ("preparation_metadata.json", "validation_report.json"):
            meta_path = src / meta_name
            if meta_path.is_file():
                zf.write(meta_path, arcname=meta_name)
                file_count += 1

    archive_sha256 = sha256_file(out)
    sha_file = out.with_suffix(out.suffix + ".sha256")
    sha_file.write_text(f"{archive_sha256}  {out.name}\n", encoding="utf-8")

    manifest = {
        "source_dataset": str(src),
        "archive_path": str(out),
        "archive_name": out.name,
        "archive_size_bytes": out.stat().st_size,
        "archive_sha256": archive_sha256,
        "sha256_file": str(sha_file),
        "files_archived": file_count,
        "portable_data_yaml_path": ".",
        "class_names": CANONICAL_CLASSES,
    }
    manifest_file = out.with_suffix(".manifest.json")
    manifest_file.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Package prepared D-Fire dataset for Colab/Kaggle.")
    parser.add_argument("--dataset", required=True, help="Path to prepared dataset directory")
    parser.add_argument("--output", required=True, help="Output .zip path")
    parser.add_argument("--compress", action="store_true", help="Use deflate compression (slower for JPEGs)")
    args = parser.parse_args(argv)

    manifest = create_portable_bundle(args.dataset, args.output, compress=args.compress)
    print(json.dumps(manifest, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
