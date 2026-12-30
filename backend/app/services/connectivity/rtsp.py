"""F03 RTSP stream probing, bounded stream-session lifecycle manager, and MJPEG preview bridge."""

from __future__ import annotations

import asyncio
from contextlib import nullcontext
from dataclasses import dataclass, field
from datetime import datetime, timezone
from fractions import Fraction
import hashlib
import json
import logging
import random
import shutil
import subprocess
import threading
import time
from typing import AsyncIterator, Callable, Iterator

import anyio

from app.core.config import settings
from app.services.connectivity.rtsp_proxy import LoopbackRtspAuthProxy
from app.services.connectivity.security import (
    DeviceSecretPayload,
    build_sanitized_rtsp_uri,
    redact_secrets,
    resolve_device_target,
    validate_device_host,
    validate_port,
)
from app.services.connectivity.state_machine import (
    DeviceConnectionState,
    RtspTransport,
    SanitizedErrorCode,
)

logger = logging.getLogger(__name__)

SUPPORTED_VIDEO_CODECS = frozenset({"h264", "hevc", "h265", "mjpeg", "mpeg4", "vp8", "vp9"})
JPEG_SOI = b"\xff\xd8"
JPEG_EOI = b"\xff\xd9"


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _parse_fraction(raw: str | None) -> tuple[int | None, int | None, float | None]:
    if not raw or "/" not in str(raw):
        return None, None, None
    try:
        num_s, den_s = str(raw).split("/", 1)
        num, den = int(num_s), int(den_s)
        if den <= 0:
            return None, None, None
        val = float(Fraction(num, den))
        return num, den, val
    except (ValueError, ZeroDivisionError):
        return None, None, None


def classify_rtsp_error(stderr_text: str, *, timed_out: bool = False) -> tuple[DeviceConnectionState, SanitizedErrorCode, str]:
    """Map sanitized FFmpeg/FFprobe failure text to F03 connection state and error code."""
    if timed_out:
        return (
            DeviceConnectionState.OFFLINE,
            SanitizedErrorCode.STREAM_TIMEOUT,
            "Timed out waiting for RTSP stream response from device.",
        )
    low = (stderr_text or "").lower()
    if any(tok in low for tok in ("401 unauthorized", "403 forbidden", "authorization failed", "authentication failed")):
        return (
            DeviceConnectionState.AUTH_FAILED,
            SanitizedErrorCode.AUTHENTICATION_FAILED,
            "RTSP device rejected authentication credentials.",
        )
    if any(tok in low for tok in ("404 not found", "454 session not found", "stream not found")):
        return (
            DeviceConnectionState.ERROR,
            SanitizedErrorCode.PROFILE_NOT_FOUND,
            "Requested RTSP stream path/profile was not found on the device.",
        )
    if any(tok in low for tok in ("461 unsupported transport", "unsupported transport")):
        return (
            DeviceConnectionState.UNSUPPORTED,
            SanitizedErrorCode.RTSP_UNSUPPORTED,
            "Device rejected the selected RTSP transport mode (try switching TCP/UDP).",
        )
    if any(tok in low for tok in ("connection refused", "no route to host", "network is unreachable", "name or service not known", "failed to resolve")):
        return (
            DeviceConnectionState.OFFLINE,
            SanitizedErrorCode.DEVICE_UNREACHABLE,
            "RTSP endpoint is unreachable or refused the network connection.",
        )
    if any(tok in low for tok in ("timed out", "timeout", "i/o error")):
        return (
            DeviceConnectionState.OFFLINE,
            SanitizedErrorCode.STREAM_TIMEOUT,
            "RTSP connection timed out before receiving stream headers.",
        )
    if any(tok in low for tok in ("unsupported codec", "decoder not found", "could not find codec")):
        return (
            DeviceConnectionState.UNSUPPORTED,
            SanitizedErrorCode.CODEC_UNSUPPORTED,
            "Stream video codec is unsupported by the local decoder.",
        )
    return (
        DeviceConnectionState.ERROR,
        SanitizedErrorCode.DECODER_ERROR,
        "Could not open or decode the RTSP stream.",
    )


@dataclass(frozen=True, slots=True)
class RtspProbeResult:
    success: bool
    connection_state: DeviceConnectionState
    sanitized_uri: str
    transport_used: str | None = None
    latency_ms: float | None = None
    video_codec: str | None = None
    width: int | None = None
    height: int | None = None
    nominal_fps: float | None = None
    avg_fps: float | None = None
    time_base_num: int | None = None
    time_base_den: int | None = None
    start_pts: int | None = None
    pix_fmt: str | None = None
    has_audio: bool = False
    audio_codec: str | None = None
    codec_supported: bool = True
    error_code: SanitizedErrorCode | None = None
    error_message: str | None = None
    timestamp_quality: str = "UNKNOWN"
    keyframe_verified: bool | None = None

    def to_metadata_dict(self) -> dict:
        return {
            "sanitized_uri": self.sanitized_uri,
            "transport_used": self.transport_used,
            "latency_ms": self.latency_ms,
            "video_codec": self.video_codec,
            "width": self.width,
            "height": self.height,
            "nominal_fps": self.nominal_fps,
            "avg_fps": self.avg_fps,
            "time_base_num": self.time_base_num,
            "time_base_den": self.time_base_den,
            "start_pts": self.start_pts,
            "pix_fmt": self.pix_fmt,
            "has_audio": self.has_audio,
            "audio_codec": self.audio_codec,
            "codec_supported": self.codec_supported,
            "timestamp_quality": self.timestamp_quality,
            "keyframe_verified": self.keyframe_verified,
        }


def _parse_ffprobe_json(
    payload: dict,
    *,
    sanitized_uri: str,
    transport_used: str,
    latency_ms: float,
) -> RtspProbeResult:
    streams = payload.get("streams") or []
    video_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)
    if video_stream is None:
        return RtspProbeResult(
            success=False,
            connection_state=DeviceConnectionState.UNSUPPORTED,
            sanitized_uri=sanitized_uri,
            transport_used=transport_used,
            latency_ms=round(latency_ms, 2),
            codec_supported=False,
            error_code=SanitizedErrorCode.RTSP_UNSUPPORTED,
            error_message="RTSP endpoint responded without a readable video stream.",
        )

    codec = str(video_stream.get("codec_name") or "").lower() or None
    width = int(video_stream["width"]) if video_stream.get("width") else None
    height = int(video_stream["height"]) if video_stream.get("height") else None
    _, _, r_fps = _parse_fraction(video_stream.get("r_frame_rate"))
    _, _, avg_fps = _parse_fraction(video_stream.get("avg_frame_rate"))
    tb_num, tb_den, _ = _parse_fraction(video_stream.get("time_base"))
    start_pts = None
    if video_stream.get("start_pts") is not None:
        try:
            start_pts = int(video_stream["start_pts"])
        except (TypeError, ValueError):
            start_pts = None
    pix_fmt = str(video_stream.get("pix_fmt") or "") or None
    audio_codec = str(audio_stream.get("codec_name") or "").lower() if audio_stream else None
    codec_ok = bool(codec and codec in SUPPORTED_VIDEO_CODECS)
    ts_quality = "EXACT_PTS" if (tb_num and tb_den) else "LIVE_WALLCLOCK"

    if not codec_ok:
        return RtspProbeResult(
            success=False,
            connection_state=DeviceConnectionState.UNSUPPORTED,
            sanitized_uri=sanitized_uri,
            transport_used=transport_used,
            latency_ms=round(latency_ms, 2),
            video_codec=codec,
            width=width,
            height=height,
            nominal_fps=round(r_fps, 3) if r_fps else None,
            avg_fps=round(avg_fps, 3) if avg_fps else None,
            time_base_num=tb_num,
            time_base_den=tb_den,
            start_pts=start_pts,
            pix_fmt=pix_fmt,
            has_audio=audio_stream is not None,
            audio_codec=audio_codec,
            codec_supported=False,
            error_code=SanitizedErrorCode.CODEC_UNSUPPORTED,
            error_message=f"Video codec '{codec or 'unknown'}' is not supported for VIMAS decoding.",
            timestamp_quality=ts_quality,
        )

    return RtspProbeResult(
        success=True,
        connection_state=DeviceConnectionState.ONLINE,
        sanitized_uri=sanitized_uri,
        transport_used=transport_used,
        latency_ms=round(latency_ms, 2),
        video_codec=codec,
        width=width,
        height=height,
        nominal_fps=round(r_fps, 3) if r_fps else None,
        avg_fps=round(avg_fps, 3) if avg_fps else None,
        time_base_num=tb_num,
        time_base_den=tb_den,
        start_pts=start_pts,
        pix_fmt=pix_fmt,
        has_audio=audio_stream is not None,
        audio_codec=audio_codec,
        codec_supported=True,
        timestamp_quality=ts_quality,
    )


def _verify_single_keyframe_decode(
    *,
    probe_uri: str,
    transport: str,
    timeout: float,
    extra_secrets: tuple[str | None, ...],
    runner: Callable[..., subprocess.CompletedProcess],
) -> tuple[bool, SanitizedErrorCode | None, str | None]:
    """Decode exactly one JPEG keyframe via FFmpeg (-frames:v 1) to catch frozen/stalled RTSP streams."""
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        return False, SanitizedErrorCode.DECODER_ERROR, "ffmpeg binary is not installed for keyframe decode verification."
    cmd = [
        ffmpeg_bin,
        "-hide_banner",
        "-v",
        "error",
        "-protocol_whitelist",
        "rtsp,rtsps,rtp,tcp,udp,crypto,tls",
        "-rtsp_transport",
        transport,
        "-rw_timeout",
        str(int(timeout * 1_000_000)),
        "-timeout",
        str(int(timeout * 1_000_000)),
        "-i",
        probe_uri,
        "-an",
        "-frames:v",
        "1",
        "-f",
        "image2pipe",
        "-vcodec",
        "mjpeg",
        "-",
    ]
    try:
        proc = runner(
            cmd,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=timeout + 2.0,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return (
            False,
            SanitizedErrorCode.STREAM_TIMEOUT,
            "RTSP SDP responded, but single-keyframe decode timed out (stream may be frozen or stalled).",
        )
    except OSError as exc:
        return False, SanitizedErrorCode.DECODER_ERROR, redact_secrets(str(exc), extra_secrets)

    out_bytes = proc.stdout if isinstance(proc.stdout, (bytes, bytearray)) else b""
    if proc.returncode != 0 or len(out_bytes) < 64 or JPEG_SOI not in out_bytes or JPEG_EOI not in out_bytes:
        raw_err = proc.stderr.decode("utf-8", errors="ignore") if isinstance(proc.stderr, (bytes, bytearray)) else str(proc.stderr or "")
        clean = redact_secrets(raw_err, extra_secrets).strip()
        msg = (
            "RTSP endpoint answered SDP probe but failed single-keyframe video decode (frozen or unreadable stream)."
            if not clean
            else f"RTSP single-keyframe decode failed: {clean[:220]}"
        )
        return False, SanitizedErrorCode.DECODER_ERROR, msg
    return True, None, None


def probe_rtsp_stream(
    *,
    scheme: str,
    host: str,
    port: int,
    path: str | None,
    credentials: DeviceSecretPayload | None = None,
    transport: str | RtspTransport = RtspTransport.TCP,
    timeout_seconds: float | None = None,
    allow_loopback: bool | None = None,
    tls_verify: bool = True,
    trusted_cert_sha256: str | None = None,
    verify_keyframe: bool = False,
    runner: Callable[..., subprocess.CompletedProcess] = subprocess.run,
) -> RtspProbeResult:
    """Probe an RTSP endpoint using FFprobe without placing credentials on subprocess argv (SEC-013)."""
    target = resolve_device_target(host, allow_loopback=allow_loopback)
    norm_host = target.host
    norm_port = validate_port(port, label="RTSP port")
    sanitized_uri = build_sanitized_rtsp_uri(scheme, norm_host, norm_port, path)
    # SEC-004: dial the validated pinned IP (plain rtsp) so DNS cannot change between validation and connect.
    dial_host = target.pinned_ip if (target.pinned_ip and str(scheme).lower() == "rtsp") else norm_host
    dial_uri = build_sanitized_rtsp_uri(scheme, dial_host, norm_port, path)
    has_creds = bool(credentials and (credentials.username or credentials.password))
    extra_secrets = (
        credentials.username if credentials else None,
        credentials.password if credentials else None,
    )

    ffprobe_bin = shutil.which("ffprobe")
    if not ffprobe_bin:
        return RtspProbeResult(
            success=False,
            connection_state=DeviceConnectionState.ERROR,
            sanitized_uri=sanitized_uri,
            error_code=SanitizedErrorCode.DECODER_ERROR,
            error_message="ffprobe binary is not installed on this host.",
        )

    timeout = float(timeout_seconds or settings.stream_connect_timeout_seconds)
    mode = RtspTransport(str(transport).lower())
    transports = ["tcp", "udp"] if mode == RtspTransport.AUTO else [mode.value]

    last_result: RtspProbeResult | None = None
    for chosen in transports:
        proxy_cm = (
            LoopbackRtspAuthProxy(
                upstream_scheme=scheme,
                dial_host=dial_host,
                upstream_port=norm_port,
                upstream_path=path,
                credentials=credentials,
                uri_host=norm_host,
                connect_timeout=timeout,
                tls_verify=tls_verify,
                trusted_cert_sha256=trusted_cert_sha256,
            )
            if (has_creds and credentials is not None)
            else nullcontext(None)
        )
        with proxy_cm as proxy:
            probe_uri = proxy.local_uri if proxy is not None else dial_uri
            cmd = [
                ffprobe_bin,
                "-hide_banner",
                "-v",
                "error",
                "-protocol_whitelist",
                "rtsp,rtsps,rtp,tcp,udp,crypto,tls",
                "-rtsp_transport",
                chosen,
                "-rw_timeout",
                str(int(timeout * 1_000_000)),
                "-timeout",
                str(int(timeout * 1_000_000)),
                "-show_format",
                "-show_streams",
                "-of",
                "json",
                probe_uri,
            ]
            t0 = time.monotonic()
            try:
                proc = runner(
                    cmd,
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    timeout=timeout + 2.0,
                    check=False,
                )
                elapsed_ms = (time.monotonic() - t0) * 1000.0
            except subprocess.TimeoutExpired:
                elapsed_ms = (time.monotonic() - t0) * 1000.0
                state, code, msg = classify_rtsp_error("", timed_out=True)
                last_result = RtspProbeResult(
                    success=False,
                    connection_state=state,
                    sanitized_uri=sanitized_uri,
                    transport_used=chosen,
                    latency_ms=round(elapsed_ms, 2),
                    error_code=code,
                    error_message=msg,
                )
                continue
            except OSError as exc:
                elapsed_ms = (time.monotonic() - t0) * 1000.0
                return RtspProbeResult(
                    success=False,
                    connection_state=DeviceConnectionState.ERROR,
                    sanitized_uri=sanitized_uri,
                    transport_used=chosen,
                    latency_ms=round(elapsed_ms, 2),
                    error_code=SanitizedErrorCode.DECODER_ERROR,
                    error_message=redact_secrets(str(exc), extra_secrets),
                )

            if proc.returncode != 0:
                raw_err = proc.stderr or proc.stdout or ""
                if proxy is not None and proxy.last_upstream_error:
                    raw_err = f"{proxy.last_upstream_error}\n{raw_err}"
                clean_err = redact_secrets(raw_err, extra_secrets)
                state, code, msg = classify_rtsp_error(clean_err)
                last_result = RtspProbeResult(
                    success=False,
                    connection_state=state,
                    sanitized_uri=sanitized_uri,
                    transport_used=chosen,
                    latency_ms=round(elapsed_ms, 2),
                    error_code=code,
                    error_message=msg,
                )
                # Do not retry UDP on auth failure or 404 profile error
                if code in (
                    SanitizedErrorCode.AUTHENTICATION_FAILED,
                    SanitizedErrorCode.PROFILE_NOT_FOUND,
                    SanitizedErrorCode.CODEC_UNSUPPORTED,
                ):
                    return last_result
                continue

            try:
                payload = json.loads(proc.stdout or "{}")
            except json.JSONDecodeError:
                last_result = RtspProbeResult(
                    success=False,
                    connection_state=DeviceConnectionState.ERROR,
                    sanitized_uri=sanitized_uri,
                    transport_used=chosen,
                    latency_ms=round(elapsed_ms, 2),
                    error_code=SanitizedErrorCode.MALFORMED_DEVICE_RESPONSE,
                    error_message="FFprobe returned invalid JSON stream metadata.",
                )
                continue

            parsed = _parse_ffprobe_json(
                payload,
                sanitized_uri=sanitized_uri,
                transport_used=chosen,
                latency_ms=elapsed_ms,
            )
            if not parsed.success or not verify_keyframe:
                return parsed

            # FNC-011: Periodic single-keyframe decode check catches frozen/stalled streams that pass SDP-only ffprobe
            kf_ok, kf_code, kf_msg = _verify_single_keyframe_decode(
                probe_uri=probe_uri,
                transport=chosen,
                timeout=timeout,
                extra_secrets=extra_secrets,
                runner=runner,
            )
            total_ms = round((time.monotonic() - t0) * 1000.0, 2)
            if not kf_ok:
                return RtspProbeResult(
                    success=False,
                    connection_state=DeviceConnectionState.OFFLINE
                    if kf_code == SanitizedErrorCode.STREAM_TIMEOUT
                    else DeviceConnectionState.ERROR,
                    sanitized_uri=parsed.sanitized_uri,
                    transport_used=parsed.transport_used,
                    latency_ms=total_ms,
                    video_codec=parsed.video_codec,
                    width=parsed.width,
                    height=parsed.height,
                    nominal_fps=parsed.nominal_fps,
                    avg_fps=parsed.avg_fps,
                    time_base_num=parsed.time_base_num,
                    time_base_den=parsed.time_base_den,
                    start_pts=parsed.start_pts,
                    pix_fmt=parsed.pix_fmt,
                    has_audio=parsed.has_audio,
                    audio_codec=parsed.audio_codec,
                    codec_supported=parsed.codec_supported,
                    error_code=kf_code or SanitizedErrorCode.DECODER_ERROR,
                    error_message=kf_msg,
                    timestamp_quality=parsed.timestamp_quality,
                    keyframe_verified=False,
                )

            return RtspProbeResult(
                success=True,
                connection_state=parsed.connection_state,
                sanitized_uri=parsed.sanitized_uri,
                transport_used=parsed.transport_used,
                latency_ms=total_ms,
                video_codec=parsed.video_codec,
                width=parsed.width,
                height=parsed.height,
                nominal_fps=parsed.nominal_fps,
                avg_fps=parsed.avg_fps,
                time_base_num=parsed.time_base_num,
                time_base_den=parsed.time_base_den,
                start_pts=parsed.start_pts,
                pix_fmt=parsed.pix_fmt,
                has_audio=parsed.has_audio,
                audio_codec=parsed.audio_codec,
                codec_supported=parsed.codec_supported,
                timestamp_quality=parsed.timestamp_quality,
                keyframe_verified=True,
            )

    assert last_result is not None
    return last_result


def compute_backoff_seconds(
    attempt: int,
    *,
    base_seconds: float = 1.0,
    max_seconds: float = 15.0,
    jitter_ratio: float = 0.2,
    rng: Callable[[], float] = random.random,
) -> float:
    """Compute capped exponential reconnect backoff with bounded jitter."""
    exp = min(max_seconds, base_seconds * (2 ** max(0, attempt - 1)))
    jitter = exp * jitter_ratio * (2.0 * rng() - 1.0)
    return round(max(0.25, min(max_seconds, exp + jitter)), 3)


def extract_jpeg_frames_from_stream(stream, stop_event: threading.Event, *, chunk_size: int = 16384) -> Iterator[bytes]:
    """Incrementally extract complete JPEG frames from an FFmpeg image2pipe stdout stream."""
    buf = bytearray()
    max_buffer = 4 * 1024 * 1024  # 4 MiB safety cap against corrupted unbounded streams
    while not stop_event.is_set():
        chunk = stream.read(chunk_size)
        if not chunk:
            break
        buf.extend(chunk)
        if len(buf) > max_buffer:
            del buf[: len(buf) - max_buffer]
        while True:
            start = buf.find(JPEG_SOI)
            if start < 0:
                if len(buf) > 2:
                    del buf[:-2]
                break
            end = buf.find(JPEG_EOI, start + 2)
            if end < 0:
                if start > 0:
                    del buf[:start]
                break
            frame = bytes(buf[start : end + 2])
            del buf[: end + 2]
            yield frame


def _compute_session_config_fingerprint(
    *,
    scheme: str,
    host: str,
    port: int,
    path: str | None,
    transport: str,
    max_fps: float,
    tls_verify: bool,
    trusted_cert_sha256: str | None,
    credentials: DeviceSecretPayload | None,
) -> str:
    """Non-reversible SHA-256 fingerprint of stream endpoint & credentials for change detection."""
    payload = "\x00".join(
        [
            str(scheme).lower(),
            str(host),
            str(int(port)),
            str(path or ""),
            str(transport).lower(),
            f"{float(max_fps):.2f}",
            "1" if tls_verify else "0",
            str(trusted_cert_sha256 or ""),
            str(credentials.username if credentials else ""),
            str(credentials.password if credentials else ""),
        ]
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _drain_stream_stderr(pipe, chunks: list[bytes], *, max_bytes: int = 32768) -> None:
    total = 0
    try:
        while True:
            data = pipe.read(4096)
            if not data:
                break
            if total < max_bytes:
                keep = data[: max_bytes - total]
                chunks.append(keep)
                total += len(keep)
    except Exception:
        pass
    finally:
        try:
            pipe.close()
        except Exception:
            pass


@dataclass
class ManagedStreamSession:
    session_key: str
    camera_inventory_id: str
    profile_name: str
    sanitized_uri: str
    transport: str
    max_fps: float
    config_fingerprint: str = ""
    is_test_source: bool = False
    state: DeviceConnectionState = DeviceConnectionState.CONNECTING
    last_error_code: str | None = None
    last_error_message: str | None = None
    consumer_count: int = 0
    monitoring_owned: bool = False
    frames_received: int = 0
    reconnect_attempts: int = 0
    measured_fps: float = 0.0
    started_at: datetime = field(default_factory=_utcnow)
    last_frame_at: datetime | None = None
    # FNC-007: Initialize to creation monotonic time so unattached /stream/start sessions auto-reap on idle TTL
    last_consumer_released_at: float | None = field(default_factory=time.monotonic)
    latest_jpeg: bytes | None = None
    frame_sequence: int = 0
    stop_event: threading.Event = field(default_factory=threading.Event)
    condition: threading.Condition = field(default_factory=threading.Condition)
    async_waiters: set[tuple[asyncio.AbstractEventLoop, asyncio.Event]] = field(default_factory=set)
    idle_timer: threading.Timer | None = None
    thread: threading.Thread | None = None
    process: subprocess.Popen | None = None

    def public_status(self) -> dict:
        return {
            "session_key": self.session_key,
            "camera_inventory_id": self.camera_inventory_id,
            "profile_name": self.profile_name,
            "sanitized_uri": self.sanitized_uri,
            "transport": self.transport,
            "max_fps": self.max_fps,
            "is_test_source": self.is_test_source,
            "state": self.state.value,
            "last_error_code": self.last_error_code,
            "last_error_message": self.last_error_message,
            "consumer_count": self.consumer_count,
            "monitoring_owned": self.monitoring_owned,
            "frames_received": self.frames_received,
            "reconnect_attempts": self.reconnect_attempts,
            "measured_fps": round(self.measured_fps, 2),
            "started_at": self.started_at.isoformat(),
            "last_frame_at": self.last_frame_at.isoformat() if self.last_frame_at else None,
        }


@dataclass(frozen=True, slots=True)
class _RtspDialTarget:
    scheme: str
    dial_host: str
    uri_host: str
    port: int
    path: str | None
    credentials: DeviceSecretPayload | None
    tls_verify: bool = True
    trusted_cert_sha256: str | None = None


FrameProducerFactory = Callable[[ManagedStreamSession, str, tuple[str | None, ...]], Iterator[bytes]]


class StreamSessionManager:
    """Bounded, reference-counted RTSP stream manager with cooperative cleanup and MJPEG preview.

    - Opens at most one RTSP connection per ``(camera_inventory_id, profile_name)``.
    - Enforces ``max_active_streams`` to protect dual-core CPU hardware (i5-6300U).
    - Auto-stops idle unwatched streams after ``idle_timeout_seconds`` unless Monitoring owns them.
    """

    def __init__(
        self,
        *,
        max_active_streams: int | None = None,
        idle_timeout_seconds: float | None = None,
        default_max_fps: float | None = None,
        producer_factory: FrameProducerFactory | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self._sessions: dict[str, ManagedStreamSession] = {}
        self._max_active_streams = max_active_streams or settings.max_active_preview_streams
        self._idle_timeout_seconds = (
            float(idle_timeout_seconds)
            if idle_timeout_seconds is not None
            else float(settings.stream_idle_timeout_seconds)
        )
        self._default_max_fps = float(default_max_fps or settings.stream_preview_max_fps)
        self._producer_factory = producer_factory

    @staticmethod
    def key_for(camera_inventory_id: str, profile_name: str = "substream") -> str:
        return f"{camera_inventory_id}:{profile_name}"

    def active_count(self) -> int:
        with self._lock:
            return len(self._sessions)

    def list_sessions(self) -> list[dict]:
        with self._lock:
            return [s.public_status() for s in self._sessions.values()]

    def get_status(self, camera_inventory_id: str, profile_name: str = "substream") -> dict | None:
        key = self.key_for(camera_inventory_id, profile_name)
        with self._lock:
            session = self._sessions.get(key)
            return session.public_status() if session else None

    @staticmethod
    def _notify_waiters(session: ManagedStreamSession) -> None:
        """Notify all synchronous and async MJPEG consumers (caller holds ``session.condition``)."""
        session.condition.notify_all()
        for loop, ev in list(session.async_waiters):
            try:
                if not loop.is_closed():
                    loop.call_soon_threadsafe(ev.set)
            except RuntimeError:
                pass

    def _cancel_idle_timer(self, session: ManagedStreamSession) -> None:
        t = session.idle_timer
        session.idle_timer = None
        if t is not None:
            t.cancel()

    def _schedule_idle_timer(self, session: ManagedStreamSession) -> None:
        """Guarantee unattached non-monitoring preview sessions reap after idle TTL even if FFmpeg stalls."""
        self._cancel_idle_timer(session)
        if session.monitoring_owned or session.consumer_count > 0 or session.stop_event.is_set():
            return
        delay = max(0.05, float(self._idle_timeout_seconds) + 0.02)
        timer = threading.Timer(delay, self.reap_idle_sessions)
        timer.daemon = True
        session.idle_timer = timer
        timer.start()

    def start_or_attach(
        self,
        *,
        camera_inventory_id: str,
        profile_name: str,
        scheme: str,
        host: str,
        port: int,
        path: str | None,
        credentials: DeviceSecretPayload | None = None,
        transport: str = "tcp",
        max_fps: float | None = None,
        is_test_source: bool = False,
        monitoring_owned: bool = False,
        allow_loopback: bool | None = None,
        tls_verify: bool = True,
        trusted_cert_sha256: str | None = None,
    ) -> dict:
        target = resolve_device_target(host, allow_loopback=allow_loopback)
        norm_host, is_lb = target.host, target.is_loopback
        norm_port = validate_port(port, label="RTSP port")
        sanitized_uri = build_sanitized_rtsp_uri(scheme, norm_host, norm_port, path)
        eff_max_fps = min(15.0, max(1.0, float(max_fps or self._default_max_fps)))
        eff_transport = str(transport).lower()
        dial_host = target.pinned_ip if (target.pinned_ip and str(scheme).lower() == "rtsp") else norm_host
        dial_target = _RtspDialTarget(
            scheme=str(scheme).lower(),
            dial_host=dial_host,
            uri_host=norm_host,
            port=norm_port,
            path=path,
            credentials=credentials,
            tls_verify=tls_verify,
            trusted_cert_sha256=trusted_cert_sha256,
        )
        cfg_fingerprint = _compute_session_config_fingerprint(
            scheme=dial_target.scheme,
            host=norm_host,
            port=norm_port,
            path=path,
            transport=eff_transport,
            max_fps=eff_max_fps,
            tls_verify=tls_verify,
            trusted_cert_sha256=trusted_cert_sha256,
            credentials=credentials,
        )
        extra_secrets = (
            credentials.username if credentials else None,
            credentials.password if credentials else None,
        )
        key = self.key_for(camera_inventory_id, profile_name)

        # Reap idle sessions before inspecting existing slot / enforcing active limit
        self.reap_idle_sessions()

        restart_needed = False
        effective_monitoring_owned = monitoring_owned
        with self._lock:
            existing = self._sessions.get(key)
            if existing is not None and not existing.stop_event.is_set():
                if existing.config_fingerprint == cfg_fingerprint:
                    if monitoring_owned:
                        existing.monitoring_owned = True
                        existing.last_consumer_released_at = None
                        self._cancel_idle_timer(existing)
                    return existing.public_status()
                # FNC-007: Endpoint, transport, TLS, FPS, or credentials changed -> restart cleanly
                restart_needed = True
                effective_monitoring_owned = existing.monitoring_owned or monitoring_owned

        if restart_needed:
            self.stop_session(camera_inventory_id, profile_name, release_monitoring=not effective_monitoring_owned)

        with self._lock:
            existing = self._sessions.get(key)
            if existing is not None and not existing.stop_event.is_set() and existing.config_fingerprint == cfg_fingerprint:
                if effective_monitoring_owned:
                    existing.monitoring_owned = True
                    existing.last_consumer_released_at = None
                    self._cancel_idle_timer(existing)
                return existing.public_status()

            if len(self._sessions) >= self._max_active_streams:
                raise RuntimeError(
                    f"{SanitizedErrorCode.STREAM_LIMIT_REACHED.value}: Maximum active preview streams "
                    f"({self._max_active_streams}) reached to protect CPU resources."
                )

            session = ManagedStreamSession(
                session_key=key,
                camera_inventory_id=camera_inventory_id,
                profile_name=profile_name,
                sanitized_uri=sanitized_uri,
                transport=eff_transport,
                max_fps=eff_max_fps,
                config_fingerprint=cfg_fingerprint,
                is_test_source=is_test_source or is_lb,
                monitoring_owned=effective_monitoring_owned,
                last_consumer_released_at=None if effective_monitoring_owned else time.monotonic(),
            )
            self._sessions[key] = session
            self._schedule_idle_timer(session)
            worker = threading.Thread(
                target=self._run_session_loop,
                args=(session, dial_target, extra_secrets),
                name=f"vimas-rtsp-{camera_inventory_id[:8]}",
                daemon=True,
            )
            session.thread = worker
            worker.start()
            return session.public_status()

    def stop_session(
        self,
        camera_inventory_id: str,
        profile_name: str = "substream",
        *,
        release_monitoring: bool = True,
    ) -> bool:
        key = self.key_for(camera_inventory_id, profile_name)
        with self._lock:
            session = self._sessions.get(key)
            if session is None:
                return False
            if release_monitoring:
                session.monitoring_owned = False
            self._cancel_idle_timer(session)
            session.stop_event.set()
            self._terminate_process(session)
            with session.condition:
                session.latest_jpeg = None
                self._notify_waiters(session)
            self._sessions.pop(key, None)

        if session.thread and session.thread.is_alive() and session.thread is not threading.current_thread():
            session.thread.join(timeout=2.0)
        return True

    def stop_all(self) -> int:
        with self._lock:
            keys = list(self._sessions.keys())
        stopped = 0
        for key in keys:
            cam_id, prof = key.split(":", 1)
            if self.stop_session(cam_id, prof):
                stopped += 1
        return stopped

    def acquire_consumer(self, camera_inventory_id: str, profile_name: str = "substream") -> ManagedStreamSession | None:
        key = self.key_for(camera_inventory_id, profile_name)
        with self._lock:
            session = self._sessions.get(key)
            if session is None or session.stop_event.is_set():
                return None
            session.consumer_count += 1
            session.last_consumer_released_at = None
            self._cancel_idle_timer(session)
            return session

    def release_consumer(self, camera_inventory_id: str, profile_name: str = "substream") -> None:
        key = self.key_for(camera_inventory_id, profile_name)
        with self._lock:
            session = self._sessions.get(key)
            if session is None:
                return
            session.consumer_count = max(0, session.consumer_count - 1)
            if session.consumer_count == 0 and not session.monitoring_owned:
                session.last_consumer_released_at = time.monotonic()
                self._schedule_idle_timer(session)

    def reap_idle_sessions(self) -> int:
        now_m = time.monotonic()
        to_stop: list[tuple[str, str]] = []
        with self._lock:
            for session in self._sessions.values():
                if (
                    session.consumer_count == 0
                    and not session.monitoring_owned
                    and session.last_consumer_released_at is not None
                    and (now_m - session.last_consumer_released_at) >= self._idle_timeout_seconds
                ):
                    to_stop.append((session.camera_inventory_id, session.profile_name))
        for cam_id, prof in to_stop:
            self.stop_session(cam_id, prof)
        return len(to_stop)

    def disconnect_user_streams(self, user_id: str, *, reason: str = "revoked") -> int:
        from app.services.live_revocation import live_connection_registry

        return live_connection_registry.disconnect_user_streams(user_id, reason=reason)

    def disconnect_session_streams(self, session_id: str, *, reason: str = "logout") -> int:
        from app.services.live_revocation import live_connection_registry

        return live_connection_registry.disconnect_session_streams(session_id, reason=reason)

    def iter_mjpeg(
        self,
        camera_inventory_id: str,
        profile_name: str = "substream",
        *,
        max_frames: int | None = None,
        wait_timeout_seconds: float = 5.0,
        user_id: str | None = None,
        session_id: str | None = None,
        token_version: int | None = None,
        session_factory=None,
    ) -> Iterator[bytes]:
        """Yield multipart MJPEG preview frames while reference-counting this browser viewer."""
        from app.services.auth_sessions import is_live_principal_active
        from app.services.live_revocation import live_connection_registry

        session = self.acquire_consumer(camera_inventory_id, profile_name)
        if session is None:
            return
        stream_handle = live_connection_registry.register_stream(
            user_id=user_id,
            session_id=session_id,
            wake_condition=session.condition,
        )
        last_seq = -1
        emitted = 0
        last_check = time.monotonic()
        try:
            while not session.stop_event.is_set() and not stream_handle.is_cancelled:
                heartbeat = max(0.05, float(settings.live_session_heartbeat_seconds))
                wait_slice = min(wait_timeout_seconds, heartbeat)
                with session.condition:
                    if session.frame_sequence == last_seq and not stream_handle.is_cancelled:
                        session.condition.wait(timeout=wait_slice)
                    if session.stop_event.is_set() or stream_handle.is_cancelled:
                        break
                    frame = session.latest_jpeg if session.frame_sequence != last_seq else None
                    if frame is not None:
                        last_seq = session.frame_sequence

                if user_id and token_version is not None and session_factory is not None:
                    now_m = time.monotonic()
                    if (now_m - last_check) >= heartbeat:
                        last_check = now_m
                        with session_factory() as check_db:
                            if not is_live_principal_active(
                                check_db,
                                user_id=user_id,
                                session_id=session_id,
                                token_version=token_version,
                            ):
                                break

                if frame is None:
                    continue
                yield (
                    b"--frame\r\n"
                    b"Content-Type: image/jpeg\r\n"
                    + f"Content-Length: {len(frame)}\r\n\r\n".encode("ascii")
                    + frame
                    + b"\r\n"
                )
                emitted += 1
                if max_frames is not None and emitted >= max_frames:
                    break
        finally:
            live_connection_registry.unregister_stream(stream_handle)
            self.release_consumer(camera_inventory_id, profile_name)

    async def aiter_mjpeg(
        self,
        camera_inventory_id: str,
        profile_name: str = "substream",
        *,
        max_frames: int | None = None,
        wait_timeout_seconds: float = 5.0,
        user_id: str | None = None,
        session_id: str | None = None,
        token_version: int | None = None,
        session_factory=None,
    ) -> AsyncIterator[bytes]:
        """Non-blocking async MJPEG generator (avoids occupying AnyIO worker threads between frames)."""
        from app.services.auth_sessions import is_live_principal_active
        from app.services.live_revocation import live_connection_registry

        session = self.acquire_consumer(camera_inventory_id, profile_name)
        if session is None:
            return
        loop = asyncio.get_running_loop()
        wake_event = asyncio.Event()
        waiter_entry = (loop, wake_event)

        def _wake() -> None:
            try:
                if not loop.is_closed():
                    loop.call_soon_threadsafe(wake_event.set)
            except RuntimeError:
                pass

        with session.condition:
            session.async_waiters.add(waiter_entry)

        stream_handle = live_connection_registry.register_stream(
            user_id=user_id,
            session_id=session_id,
            wake_condition=session.condition,
            wake_callback=_wake,
        )
        last_seq = -1
        emitted = 0
        last_check = time.monotonic()
        try:
            while not session.stop_event.is_set() and not stream_handle.is_cancelled:
                heartbeat = max(0.05, float(settings.live_session_heartbeat_seconds))
                wait_slice = min(wait_timeout_seconds, heartbeat)

                frame: bytes | None = None
                with session.condition:
                    if session.frame_sequence != last_seq and session.latest_jpeg is not None:
                        frame = session.latest_jpeg
                        last_seq = session.frame_sequence
                    else:
                        wake_event.clear()

                if frame is None:
                    try:
                        await asyncio.wait_for(wake_event.wait(), timeout=wait_slice)
                    except asyncio.TimeoutError:
                        pass
                    if session.stop_event.is_set() or stream_handle.is_cancelled:
                        break
                    with session.condition:
                        if session.frame_sequence != last_seq and session.latest_jpeg is not None:
                            frame = session.latest_jpeg
                            last_seq = session.frame_sequence

                if user_id and token_version is not None and session_factory is not None:
                    now_m = time.monotonic()
                    if (now_m - last_check) >= heartbeat:
                        last_check = now_m

                        def _check_active() -> bool:
                            with session_factory() as check_db:
                                return is_live_principal_active(
                                    check_db,
                                    user_id=user_id,
                                    session_id=session_id,
                                    token_version=token_version,
                                )

                        if not await anyio.to_thread.run_sync(_check_active):
                            break

                if frame is None:
                    continue
                yield (
                    b"--frame\r\n"
                    b"Content-Type: image/jpeg\r\n"
                    + f"Content-Length: {len(frame)}\r\n\r\n".encode("ascii")
                    + frame
                    + b"\r\n"
                )
                emitted += 1
                if max_frames is not None and emitted >= max_frames:
                    break
        finally:
            with session.condition:
                session.async_waiters.discard(waiter_entry)
            live_connection_registry.unregister_stream(stream_handle)
            self.release_consumer(camera_inventory_id, profile_name)

    @staticmethod
    def _terminate_process(session: ManagedStreamSession) -> None:
        proc = session.process
        if proc is None:
            return
        try:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=1.5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=1.5)
        except Exception:
            pass
        finally:
            session.process = None

    def _ffmpeg_frame_producer(
        self,
        session: ManagedStreamSession,
        stream_uri: str,
        extra_secrets: tuple[str | None, ...],
    ) -> Iterator[bytes]:
        ffmpeg_bin = shutil.which("ffmpeg")
        if not ffmpeg_bin:
            raise RuntimeError("ffmpeg binary is not installed on this host.")
        transport = "tcp" if session.transport == "auto" else session.transport
        rw_us = str(int(settings.stream_connect_timeout_seconds * 1_000_000))
        cmd = [
            ffmpeg_bin,
            "-hide_banner",
            "-loglevel",
            "error",
            "-protocol_whitelist",
            "rtsp,rtsps,rtp,tcp,udp,crypto,tls",
            "-rtsp_transport",
            transport,
            "-rw_timeout",
            rw_us,
            "-timeout",
            rw_us,
            "-i",
            stream_uri,
            "-an",
            "-threads",
            "1",
            "-vf",
            f"fps={session.max_fps}",
            "-f",
            "image2pipe",
            "-vcodec",
            "mjpeg",
            "-q:v",
            "6",
            "pipe:1",
        ]
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        session.process = proc
        stderr_chunks: list[bytes] = []
        stderr_thread: threading.Thread | None = None
        if proc.stderr is not None:
            stderr_thread = threading.Thread(
                target=_drain_stream_stderr,
                args=(proc.stderr, stderr_chunks),
                name=f"vimas-rtsp-err-{session.camera_inventory_id[:8]}",
                daemon=True,
            )
            stderr_thread.start()
        try:
            assert proc.stdout is not None
            yield from extract_jpeg_frames_from_stream(proc.stdout, session.stop_event)
        finally:
            self._terminate_process(session)
            if stderr_thread is not None:
                stderr_thread.join(timeout=0.5)
            stderr_raw = b"".join(stderr_chunks).decode("utf-8", errors="replace")
            if not session.stop_event.is_set() and stderr_raw.strip():
                raise RuntimeError(redact_secrets(stderr_raw, extra_secrets))

    def _run_session_loop(
        self,
        session: ManagedStreamSession,
        dial_target: _RtspDialTarget,
        extra_secrets: tuple[str | None, ...],
    ) -> None:
        producer_fn = self._producer_factory or self._ffmpeg_frame_producer
        fps_window_start = time.monotonic()
        fps_window_frames = 0
        has_creds = bool(
            dial_target.credentials
            and (dial_target.credentials.username or dial_target.credentials.password)
        )
        direct_uri = build_sanitized_rtsp_uri(
            dial_target.scheme, dial_target.dial_host, dial_target.port, dial_target.path
        )
        try:
            while not session.stop_event.is_set():
                # Check idle shutdown
                if (
                    session.consumer_count == 0
                    and not session.monitoring_owned
                    and session.last_consumer_released_at is not None
                    and (time.monotonic() - session.last_consumer_released_at) >= self._idle_timeout_seconds
                ):
                    break

                session.state = DeviceConnectionState.CONNECTING
                proxy_cm = (
                    LoopbackRtspAuthProxy(
                        upstream_scheme=dial_target.scheme,
                        dial_host=dial_target.dial_host,
                        upstream_port=dial_target.port,
                        upstream_path=dial_target.path,
                        credentials=dial_target.credentials,
                        uri_host=dial_target.uri_host,
                        connect_timeout=float(settings.stream_connect_timeout_seconds),
                        tls_verify=dial_target.tls_verify,
                        trusted_cert_sha256=dial_target.trusted_cert_sha256,
                    )
                    if (has_creds and dial_target.credentials is not None)
                    else nullcontext(None)
                )
                try:
                    received_any = False
                    upstream_err: str | None = None
                    with proxy_cm as proxy:
                        target_uri = proxy.local_uri if proxy is not None else direct_uri
                        for jpeg_bytes in producer_fn(session, target_uri, extra_secrets):
                            if session.stop_event.is_set():
                                break
                            received_any = True
                            now = _utcnow()
                            fps_window_frames += 1
                            elapsed = time.monotonic() - fps_window_start
                            if elapsed >= 1.0:
                                session.measured_fps = fps_window_frames / elapsed
                                fps_window_frames = 0
                                fps_window_start = time.monotonic()
                            with session.condition:
                                session.latest_jpeg = jpeg_bytes
                                session.frame_sequence += 1
                                session.frames_received += 1
                                session.last_frame_at = now
                                session.state = DeviceConnectionState.ONLINE
                                session.last_error_code = None
                                session.last_error_message = None
                                session.reconnect_attempts = 0
                                self._notify_waiters(session)
                            # Check idle release between frames
                            if (
                                session.consumer_count == 0
                                and not session.monitoring_owned
                                and session.last_consumer_released_at is not None
                                and (time.monotonic() - session.last_consumer_released_at) >= self._idle_timeout_seconds
                            ):
                                session.stop_event.set()
                                break
                        if proxy is not None and proxy.last_upstream_error:
                            upstream_err = proxy.last_upstream_error

                    if session.stop_event.is_set():
                        break
                    if not received_any:
                        if upstream_err:
                            raise RuntimeError(upstream_err)
                        session.reconnect_attempts += 1
                        with session.condition:
                            session.latest_jpeg = None
                            session.measured_fps = 0.0
                            session.state = DeviceConnectionState.OFFLINE
                            session.last_error_code = SanitizedErrorCode.STREAM_TIMEOUT.value
                            session.last_error_message = "Stream ended without delivering video frames."
                            self._notify_waiters(session)
                    else:
                        # Stream disconnected after delivering frames: clear stale JPEG immediately
                        with session.condition:
                            session.latest_jpeg = None
                            session.measured_fps = 0.0
                            session.state = DeviceConnectionState.OFFLINE
                            self._notify_waiters(session)
                except Exception as exc:
                    if session.stop_event.is_set():
                        break
                    clean_err = redact_secrets(str(exc), extra_secrets)
                    state, code, msg = classify_rtsp_error(clean_err)
                    session.reconnect_attempts += 1
                    with session.condition:
                        session.latest_jpeg = None
                        session.measured_fps = 0.0
                        session.state = state
                        session.last_error_code = code.value
                        session.last_error_message = msg
                        self._notify_waiters(session)
                    if code == SanitizedErrorCode.AUTHENTICATION_FAILED:
                        # Stop retrying invalid credentials to avoid locking out camera accounts
                        break

                delay = compute_backoff_seconds(session.reconnect_attempts)
                if (
                    session.consumer_count == 0
                    and not session.monitoring_owned
                    and session.last_consumer_released_at is not None
                ):
                    remaining_idle = self._idle_timeout_seconds - (
                        time.monotonic() - session.last_consumer_released_at
                    )
                    if remaining_idle <= 0:
                        break
                    delay = min(delay, remaining_idle)
                session.stop_event.wait(timeout=delay)
        finally:
            self._cancel_idle_timer(session)
            self._terminate_process(session)
            with session.condition:
                session.latest_jpeg = None
                self._notify_waiters(session)
            with self._lock:
                if self._sessions.get(session.session_key) is session:
                    self._sessions.pop(session.session_key, None)


stream_session_manager = StreamSessionManager()
