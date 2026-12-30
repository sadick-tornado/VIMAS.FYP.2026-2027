"""FFmpeg & FFprobe helpers for validating, probing, PTS-extracting, and encoding videos."""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import struct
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
    """Extract sorted presentation timestamps (PTS in seconds) via the unified F02 timeline extractor.

    Delegates to ``extract_stream_pts_timeline()`` so ``analysis/media.py`` and
    ``observations/timestamps.py`` always share identical start-time offset normalization
    (VIMAS-AUD-DB-005).
    """
    from app.services.observations.timestamps import extract_stream_pts_timeline

    timeline = extract_stream_pts_timeline(Path(path))
    entries = timeline.get("entries") or []
    pts_values: list[float] = []
    last_val = 0.0
    for item in entries:
        ts = item.get("timestamp_s")
        if ts is None:
            pts_values.append(last_val)
        else:
            val = max(last_val, float(ts))
            pts_values.append(val)
            last_val = val
    return pts_values


def _ebml_vint_size(n: int) -> bytes:
    if n < 0x7F:
        return bytes([0x80 | n])
    if n < 0x3FFF:
        return struct.pack(">H", 0x4000 | n)
    if n < 0x1FFFFF:
        return bytes([0x20 | (n >> 16), (n >> 8) & 0xFF, n & 0xFF])
    return struct.pack(">I", 0x10000000 | n)


def _ebml_element(eid: bytes, payload: bytes) -> bytes:
    return eid + _ebml_vint_size(len(payload)) + payload


def _ebml_uint(eid: bytes, val: int) -> bytes:
    raw = val.to_bytes(max(1, (val.bit_length() + 7) // 8), "big")
    return _ebml_element(eid, raw)


class VfrMjpegMkvWriter:
    """Streaming O(1)-memory Matroska (V_MJPEG) writer preserving exact 1-ms VFR timestamps.

    Eliminates constant-FPS OpenCV ``VideoWriter`` timing drift on variable-frame-rate (VFR)
    recordings before FFmpeg ``-fps_mode passthrough`` H.264 transcoding (VIMAS-AUD-DB-005).
    """

    def __init__(self, path: Path, width: int, height: int, *, jpeg_quality: int = 88) -> None:
        self.path = Path(path)
        self.width = int(width)
        self.height = int(height)
        self.jpeg_quality = int(jpeg_quality)
        self._frame_count = 0
        self._last_ts_ms = -1
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._fh = self.path.open("wb")

        ebml = _ebml_element(
            b"\x1A\x45\xDF\xA3",
            _ebml_uint(b"\x42\x86", 1)
            + _ebml_uint(b"\x42\xF7", 1)
            + _ebml_uint(b"\x42\xF2", 4)
            + _ebml_uint(b"\x42\xF3", 8)
            + _ebml_element(b"\x42\x82", b"matroska")
            + _ebml_uint(b"\x42\x87", 4)
            + _ebml_uint(b"\x42\x85", 2),
        )
        # Segment Info: TimestampScale = 1_000_000 ns (1 millisecond exact precision)
        info = _ebml_element(b"\x15\x49\xA9\x66", _ebml_uint(b"\x2A\xD7\xB1", 1_000_000))
        video = _ebml_element(
            b"\xE0", _ebml_uint(b"\xB0", self.width) + _ebml_uint(b"\xBA", self.height)
        )
        track_entry = _ebml_element(
            b"\xAE",
            _ebml_uint(b"\xD7", 1)
            + _ebml_uint(b"\x73\xC5", 1)
            + _ebml_uint(b"\x83", 1)
            + _ebml_element(b"\x86", b"V_MJPEG")
            + video,
        )
        tracks = _ebml_element(b"\x16\x54\xAE\x6B", track_entry)

        self._fh.write(ebml)
        # Segment with streaming unknown size (0x01FFFFFFFFFFFFFF)
        self._fh.write(b"\x18\x53\x80\x67\x01\xFF\xFF\xFF\xFF\xFF\xFF\xFF")
        self._fh.write(info)
        self._fh.write(tracks)

    def write(self, frame: Any, timestamp_s: float | None = None) -> None:
        if self._fh.closed:
            return
        import cv2

        ok, buf = cv2.imencode(
            ".jpg",
            frame,
            [int(cv2.IMWRITE_JPEG_QUALITY), self.jpeg_quality],
        )
        if not ok:
            return
        if timestamp_s is None:
            ts_ms = 0 if self._frame_count == 0 else self._last_ts_ms + 40
        else:
            ts_ms = max(0, int(round(float(timestamp_s) * 1000.0)))
        if self._frame_count > 0 and ts_ms <= self._last_ts_ms:
            ts_ms = self._last_ts_ms + 1
        self._last_ts_ms = ts_ms
        self._frame_count += 1
        # SimpleBlock: track=1 (0x81), relative_ts=0 (int16), flags=0x80 (keyframe)
        simple_block = _ebml_element(b"\xA3", b"\x81\x00\x00\x80" + buf.tobytes())
        cluster = _ebml_element(b"\x1F\x43\xB6\x75", _ebml_uint(b"\xE7", ts_ms) + simple_block)
        self._fh.write(cluster)

    def release(self) -> None:
        if not self._fh.closed:
            self._fh.flush()
            self._fh.close()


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
        command.extend(["-fps_mode", "passthrough", "-video_track_timescale", "10000"])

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
    preserve_pts: bool = True,
) -> None:
    """Convert an annotated working video to an atomically published H.264 MP4 preserving PTS/VFR."""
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
            preserve_pts=preserve_pts,
        )
        temporary_output.replace(destination)
    except VideoNormalizationError:
        if audio_source is not None:
            # Retry without audio muxing if source audio codec/duration caused mux error
            try:
                _transcode(
                    source,
                    temporary_output,
                    ffmpeg,
                    video_encoder,
                    audio_source=None,
                    preserve_pts=preserve_pts,
                )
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
