"""FFmpeg & FFprobe helpers for validating, probing, PTS-extracting, and encoding videos."""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
from typing import Any


class MediaToolUnavailable(RuntimeError):
    """Raised when FFmpeg or FFprobe is not installed."""


class VideoNormalizationError(RuntimeError):
    """Raised when an input cannot be validated or converted to browser-friendly MP4."""


BROWSER_NATIVE_CONTAINERS = {".mp4", ".m4v", ".webm"}
BROWSER_NATIVE_CODECS = {"h264", "vp8", "vp9", "av1"}


def require_media_tools() -> tuple[str, str, str]:
    """Return FFmpeg, FFprobe, and an available H.264 encoder."""
    ffmpeg = shutil.which("ffmpeg")
    ffprobe = shutil.which("ffprobe")

    if ffmpeg is None or ffprobe is None:
        missing = []
        if ffmpeg is None:
            missing.append("FFmpeg")
        if ffprobe is None:
            missing.append("FFprobe")
        raise MediaToolUnavailable(
            f"{' and '.join(missing)} not found on the backend PATH. "
            "Install FFmpeg (including FFprobe) and restart the backend."
        )

    result = subprocess.run(
        [ffmpeg, "-hide_banner", "-encoders"],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise MediaToolUnavailable(
            "FFmpeg could not list its available encoders. "
            "Install a complete FFmpeg build and restart the backend."
        )

    encoder_names = {
        line.split()[1]
        for line in result.stdout.splitlines()
        if len(line.split()) >= 2
    }
    video_encoder = next(
        (
            encoder
            for encoder in ("libx264", "libopenh264")
            if encoder in encoder_names
        ),
        None,
    )
    if video_encoder is None or "aac" not in encoder_names:
        raise MediaToolUnavailable(
            "The installed FFmpeg build must include an H.264 encoder "
            "(libx264 or libopenh264) and the AAC encoder."
        )

    return ffmpeg, ffprobe, video_encoder


def check_available_disk_space(target_dir: Path, *, min_free_mb: int = 512, extra_bytes: int = 0) -> None:
    """Verify target filesystem has at least ``min_free_mb`` + ``extra_bytes`` available."""
    probe_dir = target_dir
    while not probe_dir.exists() and probe_dir.parent != probe_dir:
        probe_dir = probe_dir.parent
    usage = shutil.disk_usage(probe_dir)
    required_bytes = int(min_free_mb) * 1024 * 1024 + max(0, int(extra_bytes))
    if usage.free < required_bytes:
        free_mb = usage.free / (1024 * 1024)
        req_mb = required_bytes / (1024 * 1024)
        raise VideoNormalizationError(
            f"Insufficient disk space in {probe_dir}: {free_mb:.1f} MB free, at least {req_mb:.1f} MB required."
        )


def _process_error(result: subprocess.CompletedProcess[str]) -> str:
    return (result.stderr or result.stdout or "").strip()[-2000:]


def _parse_rate(raw_rate: str | None) -> float:
    if not raw_rate or raw_rate in {"0/0", "N/A"}:
        return 0.0
    if "/" in raw_rate:
        num_s, den_s = raw_rate.split("/", 1)
        try:
            num = float(num_s)
            den = float(den_s)
            return (num / den) if den > 0.0 else 0.0
        except ValueError:
            return 0.0
    try:
        return float(raw_rate)
    except ValueError:
        return 0.0


def _probe_video(path: Path, ffprobe: str) -> None:
    result = subprocess.run(
        [
            ffprobe,
            "-v",
            "error",
            "-protocol_whitelist",
            "file,pipe",
            "-show_entries",
            "stream=codec_type",
            "-of",
            "json",
            str(path),
        ],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=False,
    )

    if result.returncode != 0:
        detail = _process_error(result)
        raise VideoNormalizationError(
            "FFprobe could not read this file as a video."
            + (f" {detail}" if detail else "")
        )

    try:
        streams = json.loads(result.stdout).get("streams", [])
    except (json.JSONDecodeError, AttributeError) as exc:
        raise VideoNormalizationError(
            "FFprobe returned invalid video metadata."
        ) from exc

    if not any(
        isinstance(stream, dict)
        and stream.get("codec_type") == "video"
        for stream in streams
    ):
        raise VideoNormalizationError(
            "The uploaded file does not contain a video stream."
        )


def probe_video_metadata(path: Path, *, verify_decode: bool = True) -> dict[str, Any]:
    """Validate and inspect video stream metadata with FFprobe (and optional OpenCV first-frame decode)."""
    path = Path(path).expanduser().resolve()
    if not path.is_file():
        raise VideoNormalizationError(f"Video file does not exist: {path.name}")
    size_bytes = path.stat().st_size
    if size_bytes <= 0:
        raise VideoNormalizationError(f"Video file is empty (0 bytes): {path.name}")

    ffprobe = shutil.which("ffprobe")
    if ffprobe is None:
        raise MediaToolUnavailable("FFprobe not found on the backend PATH.")

    result = subprocess.run(
        [
            ffprobe,
            "-v",
            "error",
            "-protocol_whitelist",
            "file,pipe",
            "-show_format",
            "-show_streams",
            "-of",
            "json",
            str(path),
        ],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        detail = _process_error(result)
        raise VideoNormalizationError(
            "FFprobe could not read this file as a valid video."
            + (f" {detail}" if detail else "")
        )

    try:
        payload = json.loads(result.stdout or "{}")
    except json.JSONDecodeError as exc:
        raise VideoNormalizationError("FFprobe returned invalid JSON metadata.") from exc

    streams = payload.get("streams") or []
    fmt = payload.get("format") or {}
    video_streams = [
        s for s in streams if isinstance(s, dict) and s.get("codec_type") == "video"
    ]
    if not video_streams:
        raise VideoNormalizationError("The file does not contain a decodable video stream.")

    audio_streams = [
        s for s in streams if isinstance(s, dict) and s.get("codec_type") == "audio"
    ]
    vs = video_streams[0]
    codec_name = str(vs.get("codec_name") or "unknown").lower()
    width = int(vs.get("width") or 0)
    height = int(vs.get("height") or 0)
    avg_fps = _parse_rate(vs.get("avg_frame_rate"))
    r_fps = _parse_rate(vs.get("r_frame_rate"))
    fps = avg_fps if 0.0 < avg_fps <= 240.0 else (r_fps if 0.0 < r_fps <= 240.0 else 0.0)

    dur = 0.0
    for raw_dur in (vs.get("duration"), fmt.get("duration")):
        if raw_dur not in (None, "", "N/A"):
            try:
                val = float(raw_dur)
                if val > 0.0:
                    dur = val
                    break
            except (TypeError, ValueError):
                continue

    nb_frames = 0
    raw_nb = vs.get("nb_frames")
    if raw_nb not in (None, "", "N/A"):
        try:
            nb_frames = max(0, int(raw_nb))
        except (TypeError, ValueError):
            nb_frames = 0

    if verify_decode:
        import cv2

        cap = cv2.VideoCapture(str(path))
        if not cap.isOpened():
            cap.release()
            raise VideoNormalizationError(
                f"OpenCV could not open video stream (codec={codec_name})."
            )
        try:
            if fps <= 0.0:
                cv_fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0)
                if 0.0 < cv_fps <= 240.0:
                    fps = cv_fps
            if nb_frames <= 0:
                nb_frames = max(0, int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0))
            ok, first_frame = cap.read()
            if not ok or first_frame is None or getattr(first_frame, "size", 0) <= 0:
                raise VideoNormalizationError(
                    f"Video stream opened (codec={codec_name}) but first frame failed to decode."
                )
            fh, fw = int(first_frame.shape[0]), int(first_frame.shape[1])
            if width <= 0:
                width = fw
            if height <= 0:
                height = fh
        finally:
            cap.release()

    if width <= 0 or height <= 0:
        raise VideoNormalizationError(f"Invalid video resolution ({width}x{height}).")
    if dur <= 0.0 and nb_frames > 0 and fps > 0.0:
        dur = nb_frames / fps

    ext = path.suffix.lower()
    browser_native = ext in BROWSER_NATIVE_CONTAINERS and codec_name in BROWSER_NATIVE_CODECS

    return {
        "has_video": True,
        "has_audio": len(audio_streams) > 0,
        "codec_name": codec_name,
        "container_format": str(fmt.get("format_name") or ext.lstrip(".") or "unknown"),
        "width": width,
        "height": height,
        "fps": round(fps, 4) if fps > 0.0 else 25.0,
        "duration_seconds": round(dur, 4) if dur > 0.0 else 0.0,
        "nb_frames": nb_frames,
        "file_size_bytes": size_bytes,
        "browser_native": browser_native,
    }


def extract_frame_pts_seconds(path: Path) -> list[float]:
    """Extract sorted presentation timestamps (PTS in seconds) via FFprobe packet inspection.

    Packet inspection does not decode pixels, running in <0.5s for typical videos while
    providing true container PTS for VFR, AVI, MJPEG, and Indeo5 streams.
    Returns an empty list if FFprobe is unavailable or timestamps are absent.
    """
    ffprobe = shutil.which("ffprobe")
    if ffprobe is None or not Path(path).is_file():
        return []

    try:
        result = subprocess.run(
            [
                ffprobe,
                "-v",
                "error",
                "-protocol_whitelist",
                "file,pipe",
                "-select_streams",
                "v:0",
                "-show_entries",
                "packet=pts_time,dts_time",
                "-of",
                "csv=p=0",
                str(path),
            ],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except Exception:
        return []

    if result.returncode != 0 or not result.stdout:
        return []

    pts_values: list[float] = []
    for raw_line in result.stdout.splitlines():
        parts = [p.strip() for p in raw_line.split(",") if p.strip() and p.strip() != "N/A"]
        if not parts:
            continue
        try:
            val = float(parts[0])
            if val >= 0.0:
                pts_values.append(val)
        except ValueError:
            continue

    if not pts_values:
        return []

    pts_values.sort()
    # Normalize non-zero start_time offset if stream begins slightly above 0
    if pts_values[0] > 0.5:
        offset = pts_values[0]
        pts_values = [max(0.0, v - offset) for v in pts_values]
    return pts_values


def _transcode(
    source: Path,
    destination: Path,
    ffmpeg: str,
    video_encoder: str,
    *,
    audio_source: Path | None = None,
    preserve_pts: bool = False,
) -> None:
    command = [
        ffmpeg,
        "-nostdin",
        "-hide_banner",
        "-loglevel",
        "error",
        "-protocol_whitelist",
        "file,pipe",
        "-y",
        "-i",
        str(source),
    ]
    if audio_source is not None and audio_source != source and audio_source.is_file():
        command.extend(["-i", str(audio_source), "-map", "0:v:0", "-map", "1:a:0?"])
    else:
        command.extend(["-map", "0:v:0", "-map", "0:a:0?"])

    if preserve_pts:
        command.extend(["-fps_mode", "passthrough"])

    command.extend(["-c:v", video_encoder])

    if video_encoder == "libx264":
        # Pad odd dimensions cleanly if any legacy codec has odd width/height so yuv420p never fails
        command.extend(
            [
                "-vf",
                "pad=ceil(iw/2)*2:ceil(ih/2)*2",
                "-preset",
                "veryfast",
                "-crf",
                "23",
            ]
        )
    else:
        command.extend(["-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2", "-b:v", "2M"])

    command.extend(
        [
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            "-movflags",
            "+faststart",
        ]
    )
    if audio_source is not None and audio_source != source:
        command.append("-shortest")
    command.append(str(destination))

    result = subprocess.run(
        command,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=False,
    )

    if (
        result.returncode != 0
        or not destination.is_file()
        or destination.stat().st_size == 0
    ):
        detail = _process_error(result)
        raise VideoNormalizationError(
            "FFmpeg could not decode and convert this video to H.264 MP4."
            + (f" {detail}" if detail else "")
        )


def normalize_uploaded_video(
    source: Path,
    destination: Path,
) -> None:
    """Probe an upload and atomically normalize it to H.264 MP4."""
    ffmpeg, ffprobe, video_encoder = require_media_tools()
    _probe_video(source, ffprobe)

    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary_output = destination.with_name(
        f"{destination.stem}.normalizing.mp4"
    )

    try:
        _transcode(source, temporary_output, ffmpeg, video_encoder)
        temporary_output.replace(destination)
    except OSError as exc:
        raise VideoNormalizationError(
            "The normalized video could not be saved to the upload storage."
        ) from exc
    finally:
        temporary_output.unlink(missing_ok=True)


def ensure_browser_playable_preview(
    source: Path,
    cache_destination: Path,
) -> Path:
    """Return ``source`` directly if browser-native H.264/WebM; otherwise cache a PTS-faithful H.264 stream copy.

    Never modifies ``source`` on disk and draws zero overlays.
    """
    source = Path(source).resolve()
    if cache_destination.is_file() and cache_destination.stat().st_size > 0:
        return cache_destination

    meta = probe_video_metadata(source, verify_decode=False)
    if meta.get("browser_native"):
        return source

    ffmpeg, _, video_encoder = require_media_tools()
    cache_destination.parent.mkdir(parents=True, exist_ok=True)
    temp_out = cache_destination.with_name(f"{cache_destination.stem}.preview_tmp.mp4")
    try:
        _transcode(
            source,
            temp_out,
            ffmpeg,
            video_encoder,
            preserve_pts=True,
        )
        temp_out.replace(cache_destination)
    finally:
        temp_out.unlink(missing_ok=True)
    return cache_destination


def transcode_annotated_video(
    source: Path,
    destination: Path,
    *,
    audio_source: Path | None = None,
) -> None:
    """Convert an OpenCV output file to an atomically published H.264 MP4 (retaining source audio when feasible)."""
    ffmpeg, _, video_encoder = require_media_tools()
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary_output = destination.with_name(
        f"{destination.stem}.encoding.mp4"
    )

    try:
        _transcode(
            source,
            temporary_output,
            ffmpeg,
            video_encoder,
            audio_source=audio_source,
        )
        temporary_output.replace(destination)
    except VideoNormalizationError:
        if audio_source is not None:
            # Retry without audio muxing if source audio codec/duration caused mux error
            try:
                _transcode(source, temporary_output, ffmpeg, video_encoder, audio_source=None)
                temporary_output.replace(destination)
                return
            finally:
                temporary_output.unlink(missing_ok=True)
        raise
    except OSError as exc:
        raise VideoNormalizationError(
            "The browser-compatible annotated video could not be saved."
        ) from exc
    finally:
        temporary_output.unlink(missing_ok=True)
