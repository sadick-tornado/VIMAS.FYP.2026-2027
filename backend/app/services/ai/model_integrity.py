"""SEC-005: model artefact integrity and pickle-safety gate (standard library only).

This file is deliberately dependency-free so it can be imported by the FastAPI process **and** loaded by path
from the isolated ``pt_worker.py`` interpreter. Nothing here imports torch/ultralytics or executes pickle code.

Contract
--------
* A model file is hashed (SHA-256 of the raw bytes) and compared with the pinned digest BEFORE any ML library opens it.
* PyTorch/pickle artefacts (``.pt``, ``.pth``, ``.ckpt``, ``.pkl`` ...) are additionally opcode-scanned (static
  ``pickletools`` walk, never executed). Every ``GLOBAL``/``STACK_GLOBAL`` target must be on a strict allowlist;
  anything else (``os.system``, ``builtins.eval``, ``subprocess.*`` ...) is rejected. Unresolvable references fail closed.
"""

from __future__ import annotations

import hashlib
import json
import os
import pickletools
import re
import zipfile
from pathlib import Path

DEFAULT_MANIFEST_LOCK_PATH = Path(__file__).resolve().parents[4] / "models" / "manifest.lock.json"

PICKLE_SUFFIXES = frozenset({".pt", ".pth", ".ckpt", ".pkl", ".pickle"})
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_MAX_PICKLE_MEMBER_BYTES = 64 * 1024 * 1024

# Strict allowlist. Prefix matches are limited to *classes* (initial upper-case) of the torch.nn layer zoo and the
# Ultralytics network definitions; functions such as ``torch.storage._load_from_bytes``, ``torch.hub.load`` or
# ``ultralytics.utils.downloads.safe_download`` / ``ultralytics.utils.checks.check_requirements`` are NOT allowed.
_TORCH_ROOT_NAME_RE = re.compile(
    r"^(\w+Storage|Size|Tensor|device|float|double|half|bfloat16|float16|float32|float64|int|int8|int16|int32|int64|"
    r"uint8|uint16|uint32|uint64|long|short|bool|complex64|complex128|cfloat|cdouble)$"
)
_TORCH_UTILS_ALLOWED = frozenset(
    {"_rebuild_tensor_v2", "_rebuild_tensor", "_rebuild_parameter", "_rebuild_parameter_with_state"}
)
_CLASS_NAME_RE = re.compile(r"^[A-Z][A-Za-z0-9_]*$")
# Explicit (module, name) pairs that legitimate checkpoints rely on.
_ALLOWED_GLOBALS = frozenset(
    {
        ("collections", "OrderedDict"),
        ("collections", "defaultdict"),
        ("builtins", "set"),
        ("builtins", "frozenset"),
        ("builtins", "dict"),
        ("builtins", "list"),
        ("builtins", "tuple"),
        ("builtins", "int"),
        ("builtins", "float"),
        ("builtins", "complex"),
        ("builtins", "bytearray"),
        ("builtins", "slice"),
        ("builtins", "range"),
        ("__builtin__", "set"),
        ("copy_reg", "_reconstructor"),
        ("copyreg", "_reconstructor"),
        ("_codecs", "encode"),
        ("pathlib", "PosixPath"),
        ("pathlib", "WindowsPath"),
        ("pathlib", "PurePosixPath"),
        ("pathlib", "PureWindowsPath"),
        ("numpy", "dtype"),
        ("numpy", "ndarray"),
        ("numpy.core.multiarray", "_reconstruct"),
        ("numpy.core.multiarray", "scalar"),
        ("numpy._core.multiarray", "_reconstruct"),
        ("numpy._core.multiarray", "scalar"),
        ("numpy.core.numeric", "_frombuffer"),
        ("numpy._core.numeric", "_frombuffer"),
        ("torch.nn.parameter", "Parameter"),
        ("ultralytics.utils", "IterableSimpleNamespace"),
        ("ultralytics.utils", "SimpleClass"),
    }
)
# Names that are never acceptable even inside an otherwise-allowed prefix.
_FORBIDDEN_NAME_FRAGMENTS = (
    "system",
    "popen",
    "exec",
    "eval",
    "compile",
    "__import__",
    "getattr",
    "setattr",
    "open",
    "load_library",
    "cdll",
    "subprocess",
    "pickle",
    "loads",
    "run_path",
)


class ModelIntegrityError(Exception):
    """The artefact is missing a pinned digest, does not match it, or contains a disallowed pickle payload."""


class UnsafeModelFormatError(ModelIntegrityError):
    """The artefact format/payload is not permitted by policy."""


def normalize_sha256(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = str(value).strip().lower()
    return cleaned or None


def sha256_file(path: str | Path, *, chunk: int = 1024 * 1024) -> str:
    """Compute SHA-256 of raw bytes via an ``O_RDONLY`` file descriptor."""
    digest = hashlib.sha256()
    fd = os.open(str(path), os.O_RDONLY)
    with os.fdopen(fd, "rb") as fh:
        while True:
            block = fh.read(chunk)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest()


def load_manifest_lock(manifest_path: str | Path | None = None) -> dict[str, dict]:
    """Load pinned SHA-256 entries from ``models/manifest.lock.json`` (returns {} if absent)."""
    target = Path(manifest_path) if manifest_path is not None else DEFAULT_MANIFEST_LOCK_PATH
    if not target.is_file():
        return {}
    try:
        payload = json.loads(target.read_text(encoding="utf-8"))
        artifacts = payload.get("artifacts") if isinstance(payload, dict) else None
        return dict(artifacts) if isinstance(artifacts, dict) else {}
    except Exception:
        return {}


def manifest_allows_pickle_sha256(
    sha256_hex: str,
    *,
    manifest_path: str | Path | None = None,
) -> bool:
    """Return True only when ``sha256_hex`` matches an explicitly pinned manifest pickle artefact."""
    norm = normalize_sha256(sha256_hex)
    if not norm:
        return False
    for entry in load_manifest_lock(manifest_path).values():
        if not isinstance(entry, dict):
            continue
        if not entry.get("pickle_allowed_by_manifest"):
            continue
        if normalize_sha256(entry.get("sha256")) == norm:
            return True
    return False


def is_pickle_artifact(path: str | Path) -> bool:
    return Path(path).suffix.lower() in PICKLE_SUFFIXES


def verify_sha256(path: str | Path, expected_sha256: str | None, *, required: bool = True) -> str:
    """Hash raw bytes and compare with the pinned digest. Returns the actual digest."""
    p = Path(path)
    if not p.is_file():
        raise ModelIntegrityError(f"Model file does not exist: {p.name}")
    expected = normalize_sha256(expected_sha256)
    if expected is None:
        if required:
            raise ModelIntegrityError(
                f"No pinned SHA-256 digest is available for {p.name}; refusing to load an unverified model artefact."
            )
        return sha256_file(p)
    if not _SHA256_RE.match(expected):
        raise ModelIntegrityError("Pinned SHA-256 digest is malformed (expected 64 hex characters).")
    actual = sha256_file(p)
    if actual != expected:
        raise ModelIntegrityError(
            f"SHA-256 mismatch for {p.name}: pinned {expected[:12]}…, file {actual[:12]}…; refusing to load."
        )
    return actual


def _global_allowed(module: str, name: str) -> bool:
    if (module, name) in _ALLOWED_GLOBALS:
        return True
    lowered = name.lower()
    if any(frag in lowered for frag in _FORBIDDEN_NAME_FRAGMENTS):
        return False
    if module == "torch":
        return bool(_TORCH_ROOT_NAME_RE.match(name))
    if module == "torch._utils":
        return name in _TORCH_UTILS_ALLOWED
    if module.startswith("torch.nn.modules."):
        return bool(_CLASS_NAME_RE.match(name))
    if module.startswith("ultralytics.nn.modules."):
        return bool(_CLASS_NAME_RE.match(name))
    if module == "ultralytics.nn.tasks":
        return bool(_CLASS_NAME_RE.match(name)) and name.endswith("Model")
    return False


def scan_pickle_bytes(data: bytes) -> list[tuple[str, str]]:
    """Statically enumerate every global a pickle stream can import. Raises on unresolved references."""
    refs: list[tuple[str, str]] = []
    strings: list[str | None] = []  # recent string pushes (for STACK_GLOBAL)
    memo: dict[int, str | None] = {}
    memo_counter = 0
    try:
        for op, arg, _pos in pickletools.genops(data):
            name = op.name
            if name in {"SHORT_BINUNICODE", "BINUNICODE", "BINUNICODE8", "UNICODE"}:
                strings.append(arg if isinstance(arg, str) else None)
            elif name in {"SHORT_BINSTRING", "BINSTRING", "STRING"}:
                strings.append(arg.decode("latin-1") if isinstance(arg, (bytes, bytearray)) else (arg if isinstance(arg, str) else None))
            elif name == "MEMOIZE":
                memo[memo_counter] = strings[-1] if strings else None
                memo_counter += 1
            elif name in {"BINPUT", "LONG_BINPUT"}:
                memo[int(arg)] = strings[-1] if strings else None
            elif name == "PUT":
                memo[int(arg)] = strings[-1] if strings else None
            elif name in {"BINGET", "LONG_BINGET", "GET"}:
                strings.append(memo.get(int(arg)))
            elif name == "GLOBAL":
                module, _, attr = str(arg).partition(" ")
                refs.append((module, attr))
            elif name == "STACK_GLOBAL":
                if len(strings) < 2 or strings[-1] is None or strings[-2] is None:
                    raise UnsafeModelFormatError("Pickle contains an unresolvable STACK_GLOBAL reference; refusing.")
                refs.append((strings[-2], strings[-1]))  # type: ignore[arg-type]
            elif name == "INST":
                module, _, attr = str(arg).partition(" ")
                refs.append((module, attr))
            if len(strings) > 64:
                del strings[:-32]
    except UnsafeModelFormatError:
        raise
    except Exception as exc:  # malformed opcode stream
        raise UnsafeModelFormatError(f"Pickle stream could not be parsed safely ({type(exc).__name__}); refusing.") from exc
    return refs


def scan_pytorch_pickle(path: str | Path) -> list[tuple[str, str]]:
    """Statically validate a PyTorch zip checkpoint; never deserialises. Legacy (non-zip) pickles are refused."""
    p = Path(path)
    if not zipfile.is_zipfile(p):
        raise UnsafeModelFormatError(
            f"{p.name} is not a PyTorch zip checkpoint; legacy raw pickle artefacts are not accepted."
        )
    seen: list[tuple[str, str]] = []
    try:
        with zipfile.ZipFile(p) as zf:
            pickles = [i for i in zf.infolist() if i.filename.endswith((".pkl", ".pickle"))]
            if not pickles:
                raise UnsafeModelFormatError(f"{p.name} contains no pickle payload to validate; refusing.")
            for info in pickles:
                if info.file_size > _MAX_PICKLE_MEMBER_BYTES:
                    raise UnsafeModelFormatError(f"Pickle member in {p.name} is unreasonably large; refusing.")
                seen.extend(scan_pickle_bytes(zf.read(info)))
    except zipfile.BadZipFile as exc:
        raise UnsafeModelFormatError(f"{p.name} is a corrupt zip archive; refusing.") from exc
    bad = sorted({f"{m}.{n}" for m, n in seen if not _global_allowed(m, n)})
    if bad:
        raise UnsafeModelFormatError(
            f"{p.name} references disallowed pickle globals ({', '.join(bad[:6])}); refusing to deserialise."
        )
    return seen


def verify_before_load(
    path: str | Path,
    expected_sha256: str | None,
    *,
    allow_unsafe: bool = False,
    manifest_path: str | Path | None = None,
) -> str:
    """Single choke point called BEFORE ANY ML library opens a model file.

    1. Always verifies raw-byte SHA-256 against ``expected_sha256`` first (even when ``allow_unsafe=True``).
    2. For pickle-based artefacts (``.pt``/``.pth``/``.ckpt``/``.pkl``):
       - When ``allow_unsafe=False`` (default ``ALLOW_UNSAFE_PYTORCH_PICKLE=false``):
         requires a pinned ``expected_sha256``, requires the digest to match an entry explicitly approved in
         ``models/manifest.lock.json`` (blocking arbitrary/new ``.pt`` checkpoints by default), AND runs a
         static ``pickletools`` opcode scan rejecting any non-zip or disallowed global BEFORE deserialization.
       - When ``allow_unsafe=True`` (explicit dev/test opt-in):
         still enforces ``expected_sha256`` whenever supplied and still statically scans any zip pickle archive
         so malicious opcodes (``os.system``, ``eval``, ``subprocess``) are never deserialized.
    3. For non-pickle artefacts (``.onnx``, OpenVINO ``.xml``/``.bin``):
       verifies ``expected_sha256`` whenever pinned and returns the computed digest.
    """
    p = Path(path)
    actual = verify_sha256(p, expected_sha256, required=False)
    if is_pickle_artifact(p):
        pinned = normalize_sha256(expected_sha256)
        if not allow_unsafe:
            if pinned is None:
                raise UnsafeModelFormatError(
                    f"{p.name} is a pickle-based PyTorch artefact without a pinned SHA-256; "
                    "runtime .pt loading is disabled by default (ALLOW_UNSAFE_PYTORCH_PICKLE=false). "
                    "Convert to ONNX or supply a manifest-pinned SHA-256."
                )
            if not manifest_allows_pickle_sha256(actual, manifest_path=manifest_path):
                raise UnsafeModelFormatError(
                    f"{p.name} (sha256={actual[:12]}…) is not in models/manifest.lock.json and "
                    "ALLOW_UNSAFE_PYTORCH_PICKLE is false; convert to ONNX or opt in explicitly."
                )
            scan_pytorch_pickle(p)
        elif zipfile.is_zipfile(p):
            scan_pytorch_pickle(p)
    return actual
