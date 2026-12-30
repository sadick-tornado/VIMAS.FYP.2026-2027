"""Opening-frame thumbnail extraction and caching for analyzed videos.

Generates compact JPEG previews from a video's representative opening frame so
Multi-Video Wall sidebars and priority alert cards display real visual video
identities without spawning dozens of browser `<video>` decoders on CPU-only
hardware.

Process-safety invariant:
Uses an isolated ``ffmpeg`` subprocess when available (bounded by a small
concurrency semaphore) so legacy AVI codecs, rotated mobile MP4s, or malformed
bitstreams can never corrupt or crash the in-process FastAPI server.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
import shutil
import subprocess
import threading
from typing import Literal

import cv2
import numpy as np

logger = logging.getLogger(__name__)

# Frame luminance threshold below which frame 0 is treated as a black fade-in
# and an early visible opening frame is probed instead.
_BLACK_FRAME_LUMA_THRESHOLD = 10.0
_FFMPEG_TIMEOUT_SECONDS = 12

# Bound concurrent uncached decodes to protect dual-core CPUs while keeping
# cached thumbnail hits completely lock-free.
_DECODE_SEMAPHORE = threading.BoundedSemaphore(value=2)
_OPENCV_FALLBACK_LOCK = threading.Lock()


def _frame_mean_luma(frame: np.ndarray) -> float:
    if frame.size == 0:
        return 0.0
    if frame.ndim == 2:
        return float(frame.mean())
    sample = frame[::4, ::4]
    return float(sample.mean())


def _jpeg_mean_luma(jpeg_path: Path) -> float | None:
    try:
        img = cv2.imread(str(jpeg_path), cv2.IMREAD_GRAYSCALE)
        if img is None or img.size == 0:
            return None
        return float(img[::4, ::4].mean())
    except Exception:
        return None


def _resize_preserving_aspect(frame: np.ndarray, max_width: int) -> np.ndarray:
    h, w = frame.shape[:2]
    if w <= 0 or h <= 0 or w <= max_width:
        return frame
    scale = max_width / float(w)
    new_w = max(1, int(round(w * scale)))
    new_h = max(1, int(round(h * scale)))
    return cv2.resize(frame, (new_w, new_h), interpolation=cv2.INTER_AREA)


def _extract_with_ffmpeg(
    ffmpeg_bin: str,
    src: Path,
    tmp_path: Path,
    *,
    max_width: int,
    quality: int,
) -> bool:
    """Extract an opening-frame JPEG via isolated ffmpeg subprocess."""
    # Map JPEG quality 40..95 onto ffmpeg mjpeg qscale 2..12 (lower = higher quality)
    qscale = str(max(2, min(12, int(round(2 + (100 - max(40, min(95, quality))) * 0.16)))))
    scale_filter = f"scale='min({max(64, int(max_width))},iw)':-2"

    def _run_extract(extra_input_args: list[str], vf_expr: str, out_file: Path) -> bool:
        cmd = [
            ffmpeg_bin,
            "-hide_banner",
            "-loglevel",
            "error",
            "-nostdin",
            "-protocol_whitelist",
            "file,pipe",
            "-y",
            *extra_input_args,
            "-i",
            str(src),
            "-an",
            "-sn",
            "-dn",
            "-frames:v",
            "1",
            "-vf",
            vf_expr,
            "-q:v",
            qscale,
            str(out_file),
        ]
        try:
            proc = subprocess.run(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                timeout=_FFMPEG_TIMEOUT_SECONDS,
                check=False,
            )
            return proc.returncode == 0 and out_file.is_file() and out_file.stat().st_size > 0
        except (OSError, subprocess.TimeoutExpired) as exc:
            logger.warning("ffmpeg thumbnail extraction failed for %s: %s", src.name, exc)
            return False

    # 1. Extract frame 0 (opening frame)
    if not _run_extract([], scale_filter, tmp_path):
        return False

    luma = _jpeg_mean_luma(tmp_path)
    if luma is not None and luma >= _BLACK_FRAME_LUMA_THRESHOLD:
        return True

    # 2. Frame 0 was near-black (fade-in); probe early opening frames cleanly
    probe_path = tmp_path.with_suffix(".probe.jpg")
    try:
        for seek_sec in ("0.8", "1.5"):
            if _run_extract(["-ss", seek_sec], scale_filter, probe_path):
                probe_luma = _jpeg_mean_luma(probe_path)
                if probe_luma is not None and probe_luma >= _BLACK_FRAME_LUMA_THRESHOLD:
                    os.replace(probe_path, tmp_path)
                    return True
        # Fall back to ffmpeg's early-frame thumbnail filter (first 30 frames)
        if _run_extract([], f"thumbnail=n=30,{scale_filter}", probe_path):
            probe_luma = _jpeg_mean_luma(probe_path)
            if probe_luma is not None and probe_luma >= _BLACK_FRAME_LUMA_THRESHOLD:
                os.replace(probe_path, tmp_path)
                return True
    finally:
        if probe_path.exists():
            try:
                probe_path.unlink()
            except OSError:
                pass

    # Keep frame 0 when the entire opening is legitimately dark (e.g. night CCTV)
    return tmp_path.is_file() and tmp_path.stat().st_size > 0


def _extract_with_opencv(
    src: Path,
    tmp_path: Path,
    *,
    max_width: int,
    quality: int,
) -> bool:
    """Fallback opening-frame extraction when ffmpeg CLI is unavailable."""
    with _OPENCV_FALLBACK_LOCK:
        cap = cv2.VideoCapture(str(src))
        if not cap.isOpened():
            return False

        selected_frame: np.ndarray | None = None
        first_valid_frame: np.ndarray | None = None
        try:
            total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
            ok, frame0 = cap.read()
            if ok and frame0 is not None and frame0.size > 0:
                first_valid_frame = frame0
                if _frame_mean_luma(frame0) >= _BLACK_FRAME_LUMA_THRESHOLD:
                    selected_frame = frame0

            if selected_frame is None:
                candidate_indices: list[int] = []
                if total_frames > 2:
                    for idx in (10, 24, min(48, total_frames - 1)):
                        clamped = min(idx, total_frames - 1)
                        if clamped > 0 and clamped not in candidate_indices:
                            candidate_indices.append(clamped)
                else:
                    candidate_indices = [5, 15]

                for frame_idx in candidate_indices:
                    cap.set(cv2.CAP_PROP_POS_FRAMES, frame_idx)
                    ok_probe, probe = cap.read()
                    if ok_probe and probe is not None and probe.size > 0:
                        if first_valid_frame is None:
                            first_valid_frame = probe
                        if _frame_mean_luma(probe) >= _BLACK_FRAME_LUMA_THRESHOLD:
                            selected_frame = probe
                            break

            if selected_frame is None:
                selected_frame = first_valid_frame
        finally:
            cap.release()

        if selected_frame is None:
            return False

        resized = _resize_preserving_aspect(selected_frame, max_width=max(64, int(max_width)))
        encoded_ok, buffer = cv2.imencode(
            ".jpg",
            resized,
            [int(cv2.IMWRITE_JPEG_QUALITY), max(40, min(95, int(quality)))],
        )
        if not encoded_ok:
            return False
        tmp_path.write_bytes(buffer.tobytes())
        return tmp_path.is_file() and tmp_path.stat().st_size > 0


def extract_video_opening_thumbnail(
    video_path: Path,
    cache_path: Path,
    *,
    max_width: int = 480,
    quality: int = 82,
) -> Path:
    """Extract and atomically cache a representative opening-frame JPEG thumbnail.

    Uses frame 0 whenever it is visually informative; if frame 0 is pure black
    (e.g., fade-in), probes early opening frames before falling back to frame 0
    so genuinely dark nighttime scenes still produce a valid opening thumbnail.
    """
    src = video_path.expanduser().resolve()
    if not src.is_file():
        raise FileNotFoundError(f"Video file not found: {src}")

    def _is_cache_fresh() -> bool:
        if not cache_path.is_file():
            return False
        try:
            cache_stat = cache_path.stat()
            src_stat = src.stat()
            return cache_stat.st_size > 0 and cache_stat.st_mtime >= src_stat.st_mtime
        except OSError:
            return False

    if _is_cache_fresh():
        return cache_path

    with _DECODE_SEMAPHORE:
        if _is_cache_fresh():
            return cache_path

        cache_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = cache_path.parent / f".{cache_path.name}.{os.getpid()}.{threading.get_ident()}.tmp.jpg"
        try:
            ffmpeg_bin = shutil.which("ffmpeg")
            extracted = False
            if ffmpeg_bin:
                extracted = _extract_with_ffmpeg(
                    ffmpeg_bin,
                    src,
                    tmp_path,
                    max_width=max_width,
                    quality=quality,
                )
            if not extracted:
                extracted = _extract_with_opencv(
                    src,
                    tmp_path,
                    max_width=max_width,
                    quality=quality,
                )
            if not extracted:
                raise RuntimeError(f"Video contains no decodable frames: {src.name}")

            os.replace(tmp_path, cache_path)
            return cache_path
        finally:
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass


def pick_job_video_for_thumbnail(
    *,
    original_path: Path | None,
    output_path: Path | None,
    variant: Literal["source", "annotated"] = "source",
) -> Path | None:
    """Choose the best available local video file for a thumbnail variant."""
    candidates = (
        [output_path, original_path]
        if variant == "annotated"
        else [original_path, output_path]
    )
    for candidate in candidates:
        if candidate is not None and candidate.is_file() and candidate.stat().st_size > 0:
            return candidate
    return None
