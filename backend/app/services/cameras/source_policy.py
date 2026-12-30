"""SEC-004: egress and local-file policy for legacy ``/api/cameras`` and ``MonitoringService`` sources.

Legacy cameras store a free-form ``source_uri``. Before this policy existed the value was passed straight to
OpenCV/FFmpeg, allowing (a) SSRF to loopback/link-local/metadata/ULA targets and (b) opening arbitrary host files
through ``source_type="video"``. Every save *and* every runtime open now goes through the functions below.
"""

from __future__ import annotations

from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from app.core.config import settings
from app.services.connectivity.security import ConnectivitySecurityError, resolve_device_target
from app.services.connectivity.state_machine import SanitizedErrorCode

NETWORK_SCHEMES = {"rtsp", "rtsps", "http", "https"}


class SourcePolicyError(ValueError):
    """Raised when a legacy camera source violates egress or local-file policy."""


def video_allowed_roots() -> list[Path]:
    storage = Path(settings.storage_dir).expanduser().resolve()
    roots = [storage / "uploads", storage / "recordings"]
    roots.append(Path(settings.phase5f_dataset_dir).expanduser().resolve())
    if settings.media_samples_dir:
        roots.append(Path(settings.media_samples_dir).expanduser().resolve())
    return roots


def confine_video_path(raw: str) -> Path:
    """Resolve symlinks and require the file to live inside an approved read-only media root."""
    if not raw or "\x00" in raw:
        raise SourcePolicyError("Video source path is invalid.")
    try:
        resolved = Path(raw).expanduser().resolve(strict=True)
    except (OSError, RuntimeError):
        raise SourcePolicyError("Local video file does not exist.") from None
    if not resolved.is_file():
        raise SourcePolicyError("Local video file does not exist.")
    if resolved.suffix.lower() not in settings.allowed_video_extension_set:
        raise SourcePolicyError("Local video source must be a supported video file type.")
    for root in video_allowed_roots():
        if resolved == root or root in resolved.parents:
            return resolved
    raise SourcePolicyError(
        "Local video sources must be inside VIMAS managed media storage; arbitrary host paths are not permitted."
    )


def validate_network_source(uri: str, *, allow_unresolved: bool, pin: bool = False) -> str:
    """Validate an rtsp/rtsps/http/https URI target against SSRF rules; optionally return a pinned-IP dial URI."""
    parsed = urlsplit((uri or "").strip())
    scheme = (parsed.scheme or "").lower()
    if scheme not in NETWORK_SCHEMES:
        raise SourcePolicyError("Network camera sources must use rtsp://, rtsps://, http:// or https://.")
    host = parsed.hostname
    if not host:
        raise SourcePolicyError("Camera URL is missing a hostname.")
    try:
        target = resolve_device_target(host, allow_unresolved=allow_unresolved)
    except ConnectivitySecurityError as exc:
        raise SourcePolicyError(str(exc)) from exc
    if not pin or not target.pinned_ip or scheme in {"rtsps", "https"}:
        return uri
    pinned = target.pinned_ip
    host_part = f"[{pinned}]" if ":" in pinned else pinned
    if parsed.port:
        host_part = f"{host_part}:{parsed.port}"
    userinfo = ""
    if parsed.username is not None:
        userinfo = parsed.netloc.rsplit("@", 1)[0] + "@"
    return urlunsplit((scheme, f"{userinfo}{host_part}", parsed.path, parsed.query, parsed.fragment))


def runtime_address(source_type: str, source_uri: str, authenticated_uri: str | None = None) -> str | int:
    """Return the address that may be handed to OpenCV, re-validating at open time (fails closed)."""
    if source_type == "webcam":
        return int(source_uri)
    if source_type == "video":
        return str(confine_video_path(source_uri))
    # Validate the stored (credential-free) URI, then pin the credential-bearing one.
    validate_network_source(source_uri, allow_unresolved=False)
    return validate_network_source(authenticated_uri or source_uri, allow_unresolved=False, pin=True)
