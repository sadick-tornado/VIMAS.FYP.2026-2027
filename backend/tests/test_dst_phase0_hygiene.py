"""Phase 0 Repo, Dependency & Path Hygiene Tests (VIMAS-AUD-DST-001 through DST-005 Containment).

Verifies:
1. Zero hardcoded developer home directory paths (``/home/sadickgalole``) exist anywhere in
   ``backend/app/``, ``frontend/src/``, ``scripts/``, ``.env.example``, ``README.md``, or
   ``models/weights/vehicle_intelligence/manifest.json``.
2. Every third-party core runtime import used by ``backend/app/`` (including ``PyYAML``,
   ``numpy``, and ``anyio``) is declared in BOTH ``backend/requirements.txt`` and
   ``backend/pyproject.toml`` ``[project].dependencies``.
3. ``Settings`` resolves portable user-home defaults dynamically and honors ``~`` expansion
   on configured path overrides.
4. ``models/weights/vehicle_intelligence/manifest.json`` stores strictly relative paths that
   resolve cleanly to existing local weights matching their recorded ``size_bytes`` and ``sha256``.
5. ``README.md`` contains the explicit Phase 0 External Distribution & Platform-Support Freeze
   notice (marking macOS, ARM64, clean-VM installs, and physical hardware unverified, and AI
   models as ``UNVALIDATED_PROTOTYPE``).
"""

from __future__ import annotations

import ast
import hashlib
import json
from pathlib import Path
import re
import sys
import tomllib

from app.core.config import Settings, _default_phase5f_dataset_dir, _default_venv_python

REPO_ROOT = Path(__file__).resolve().parents[2]
FORBIDDEN_DEV_PATH_TOKEN = "/home/" + "sadickgalole"

# Import module name -> normalized PyPI distribution name
IMPORT_TO_DIST = {
    "anyio": "anyio",
    "cryptography": "cryptography",
    "cv2": "opencv-python-headless",
    "fastapi": "fastapi",
    "numpy": "numpy",
    "psutil": "psutil",
    "pydantic": "pydantic",
    "pydantic_settings": "pydantic-settings",
    "sqlalchemy": "sqlalchemy",
    "starlette": "starlette",
    "yaml": "pyyaml",
}

# Optional AI packages that execute in optional/isolated worker environments
OPTIONAL_AI_IMPORTS = frozenset({
    "fast_alpr",
    "onnxruntime",
    "openvino",
    "torch",
    "ultralytics",
})


def _parse_dist_name(spec: str) -> str:
    cleaned = spec.split("#", 1)[0].strip()
    if not cleaned:
        return ""
    # Strip extras and version specifiers, normalize PEP 503
    base = re.split(r"[\[\s<>=!~;]", cleaned, maxsplit=1)[0]
    return re.sub(r"[-_.]+", "-", base).lower()


def test_zero_hardcoded_developer_home_paths_in_active_repo():
    targets: list[Path] = [
        REPO_ROOT / ".env.example",
        REPO_ROOT / "README.md",
        REPO_ROOT / "models" / "weights" / "vehicle_intelligence" / "manifest.json",
    ]
    for folder in (
        REPO_ROOT / "backend" / "app",
        REPO_ROOT / "frontend" / "src",
        REPO_ROOT / "scripts",
    ):
        if folder.is_dir():
            for p in folder.rglob("*"):
                if p.is_file() and p.suffix in {".py", ".ts", ".tsx", ".sh", ".ps1", ".json", ".yaml", ".yml", ".txt"}:
                    targets.append(p)

    offenders: list[str] = []
    for path in targets:
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        if FORBIDDEN_DEV_PATH_TOKEN in text:
            offenders.append(str(path.relative_to(REPO_ROOT)))

    assert offenders == [], f"Hardcoded developer home path found in: {offenders}"


def test_all_core_backend_third_party_imports_declared_in_both_manifests():
    stdlib = set(sys.stdlib_module_names)
    discovered: set[str] = set()
    for py_file in (REPO_ROOT / "backend" / "app").rglob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".")[0]
                    if top and top not in stdlib and top != "app":
                        discovered.add(top)
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                top = node.module.split(".")[0]
                if top and top not in stdlib and top != "app":
                    discovered.add(top)

    core_imports = discovered - OPTIONAL_AI_IMPORTS
    req_lines = (REPO_ROOT / "backend" / "requirements.txt").read_text(encoding="utf-8").splitlines()
    req_dists = {_parse_dist_name(line) for line in req_lines if line.strip() and not line.strip().startswith("#")}

    pyproject = tomllib.loads((REPO_ROOT / "backend" / "pyproject.toml").read_text(encoding="utf-8"))
    pyproj_dists = {_parse_dist_name(dep) for dep in pyproject["project"]["dependencies"]}

    # Explicit Phase 0 requirement checks
    for required in ("pyyaml", "numpy", "anyio"):
        assert required in req_dists, f"{required} missing from backend/requirements.txt"
        assert required in pyproj_dists, f"{required} missing from backend/pyproject.toml"

    # Full AST import parity check
    for mod in sorted(core_imports):
        dist = IMPORT_TO_DIST.get(mod, _parse_dist_name(mod))
        assert dist in req_dists, f"Direct import {mod!r} ({dist}) missing from backend/requirements.txt"
        assert dist in pyproj_dists, f"Direct import {mod!r} ({dist}) missing from backend/pyproject.toml"

    assert req_dists == pyproj_dists, (
        f"requirements.txt and pyproject.toml drifted: "
        f"only_in_req={req_dists - pyproj_dists}, only_in_pyproject={pyproj_dists - req_dists}"
    )


def test_portable_config_defaults_and_tilde_expansion(monkeypatch, tmp_path):
    fake_home = tmp_path / "portable-user"
    fake_home.mkdir()
    monkeypatch.setenv("HOME", str(fake_home))

    assert _default_phase5f_dataset_dir() == fake_home / "datasets" / "vimas_fire_smoke_videos"
    assert str(fake_home) in _default_venv_python("vimas-phase5e-bench")
    assert FORBIDDEN_DEV_PATH_TOKEN not in _default_venv_python("vimas-yolo-cpu")

    s = Settings(
        _env_file=None,
        app_secret="A9x!kL3#pQ8$mN2@vR7%zT4^wB6&cY1*",
        phase5f_dataset_dir=Path("~/custom_ds"),
    )
    assert s.phase5f_dataset_dir == fake_home / "custom_ds"
    assert FORBIDDEN_DEV_PATH_TOKEN not in s.onnx_python_executable
    assert FORBIDDEN_DEV_PATH_TOKEN not in s.yolo_python_executable
    assert FORBIDDEN_DEV_PATH_TOKEN not in s.vehicle_ai_python_executable


def test_vehicle_intelligence_manifest_uses_relative_paths_and_valid_hashes():
    weights_dir = REPO_ROOT / "models" / "weights" / "vehicle_intelligence"
    manifest_path = weights_dir / "manifest.json"
    assert manifest_path.is_file()
    data = json.loads(manifest_path.read_text(encoding="utf-8"))

    assert not Path(data["weights_dir"]).is_absolute()
    assert FORBIDDEN_DEV_PATH_TOKEN not in json.dumps(data)

    checked_files = 0
    for comp in (data.get("components") or {}).values():
        for fname, finfo in (comp.get("files") or {}).items():
            rel_path = str(finfo["path"])
            assert not Path(rel_path).is_absolute(), f"{fname} must use relative path, got {rel_path}"
            resolved = (weights_dir / rel_path).resolve()
            assert resolved.is_relative_to(weights_dir.resolve())
            assert resolved.is_file(), f"Missing weight referenced by manifest: {resolved}"
            assert resolved.stat().st_size == int(finfo["size_bytes"])
            digest = hashlib.sha256(resolved.read_bytes()).hexdigest()
            assert digest == finfo["sha256"].lower()
            checked_files += 1

    assert checked_files >= 5


def test_readme_contains_phase0_external_distribution_freeze_notice():
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    assert "EXTERNAL DISTRIBUTION & PLATFORM-SUPPORT FREEZE" in readme
    assert "VIMAS-AUD-DST-001" in readme
    assert "UNVALIDATED_PROTOTYPE" in readme
    assert "ENABLE_EXPERIMENTAL_VEHICLEDINO=false" in readme
    assert "UNVERIFIED" in readme

    cfg = Config(str(REPO_ROOT / "backend" / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "backend" / "migrations"))
    heads = ScriptDirectory.from_config(cfg).get_heads()
    assert len(heads) == 1
    assert heads[0] in readme
