"""F02 Phase C — Media-time, PTS/time-base, and derivative-timeline alignment utilities.

Key invariants
--------------
* Never assume ``timestamp = frame_index / nominal_fps`` when container PTS or packet
  timestamps are available.
* Preserve integer ``pts`` and exact stream ``time_base`` (``num / den``) wherever FFprobe
  reports them, deriving ``timestamp_s = (pts - offset_pts) * (num / den)`` via exact
  rational arithmetic.
* Explicitly classify timestamp quality/uncertainty (``EXACT_PTS``, ``PACKET_PTS_TIME``,
  ``DECODER_POS_MSEC``, ``NOMINAL_FPS_FALLBACK``, ``LIVE_WALLCLOCK``, ``UNKNOWN``).
* Verify original-versus-normalized-processing-copy frame/timestamp correspondence before
  relying on frame-index equality.
"""

from __future__ import annotations

from bisect import bisect_left
from enum import StrEnum
from fractions import Fraction
import json
from pathlib import Path
import shutil
import subprocess
from typing import Any


class TimestampQuality(StrEnum):
    EXACT_PTS = "EXACT_PTS"
    PACKET_PTS_TIME = "PACKET_PTS_TIME"
    DECODER_POS_MSEC = "DECODER_POS_MSEC"
    NOMINAL_FPS_FALLBACK = "NOMINAL_FPS_FALLBACK"
    LIVE_WALLCLOCK = "LIVE_WALLCLOCK"
    UNKNOWN = "UNKNOWN"


UNCERTAIN_TIMESTAMP_QUALITIES = frozenset(
    {
        TimestampQuality.DECODER_POS_MSEC.value,
        TimestampQuality.NOMINAL_FPS_FALLBACK.value,
        TimestampQuality.UNKNOWN.value,
    }
)


def is_timestamp_uncertain(quality: str | None) -> bool:
    return (quality or TimestampQuality.UNKNOWN.value) in UNCERTAIN_TIMESTAMP_QUALITIES


def parse_time_base(raw: str | None) -> tuple[int, int] | None:
    """Parse an FFprobe ``num/den`` stream time_base into positive integers."""
    if not raw or not isinstance(raw, str):
        return None
    cleaned = raw.strip()
    if not cleaned or cleaned in {"0/0", "N/A"} or "/" not in cleaned:
        return None
    num_s, den_s = cleaned.split("/", 1)
    try:
        num = int(num_s.strip())
        den = int(den_s.strip())
    except ValueError:
        return None
    if num <= 0 or den <= 0:
        return None
    return num, den


def pts_to_seconds(
    pts: int | None,
    time_base_num: int | None,
    time_base_den: int | None,
    *,
    start_pts: int | None = None,
) -> float | None:
    """Convert integer ``pts`` and ``time_base`` to exact seconds without float drift."""
    if pts is None or time_base_num is None or time_base_den is None:
        return None
    if int(time_base_num) <= 0 or int(time_base_den) <= 0:
        return None
    offset = int(start_pts) if start_pts is not None else 0
    exact = Fraction(int(pts) - offset, 1) * Fraction(int(time_base_num), int(time_base_den))
    return round(max(0.0, float(exact)), 6)


def parse_ffprobe_pts_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """Parse FFprobe JSON ``streams`` + ``packets`` output into an ordered PTS timeline."""
    streams = payload.get("streams") or []
    vs = streams[0] if streams and isinstance(streams[0], dict) else {}

    tb = parse_time_base(vs.get("time_base"))
    tb_num = tb[0] if tb else None
    tb_den = tb[1] if tb else None

    stream_start_pts: int | None = None
    raw_start_pts = vs.get("start_pts")
    if raw_start_pts not in (None, "", "N/A"):
        try:
            stream_start_pts = int(raw_start_pts)
        except (TypeError, ValueError):
            stream_start_pts = None

    stream_start_time_s: float | None = None
    raw_start_time = vs.get("start_time")
    if raw_start_time not in (None, "", "N/A"):
        try:
            stream_start_time_s = float(raw_start_time)
        except (TypeError, ValueError):
            stream_start_time_s = None

    declared_nb_frames: int | None = None
    raw_nb = vs.get("nb_frames")
    if raw_nb not in (None, "", "N/A"):
        try:
            declared_nb_frames = max(0, int(raw_nb))
        except (TypeError, ValueError):
            declared_nb_frames = None

    video_codec: str | None = None
    raw_codec = vs.get("codec_name")
    if isinstance(raw_codec, str) and raw_codec.strip() and raw_codec.strip() != "N/A":
        video_codec = raw_codec.strip()

    nominal_fps: float | None = None
    for rate_key in ("avg_frame_rate", "r_frame_rate"):
        rate_pair = parse_time_base(vs.get(rate_key))
        if rate_pair is not None:
            fps_val = float(Fraction(rate_pair[0], rate_pair[1]))
            if 0.0 < fps_val <= 1000.0:
                nominal_fps = round(fps_val, 4)
                break

    width: int | None = None
    height: int | None = None
    for dim_key, target_name in (("width", "w"), ("height", "h")):
        raw_dim = vs.get(dim_key)
        if raw_dim not in (None, "", "N/A"):
            try:
                v = int(raw_dim)
                if v > 0:
                    if target_name == "w":
                        width = v
                    else:
                        height = v
            except (TypeError, ValueError):
                pass

    packets = payload.get("packets") or []
    raw_entries: list[dict[str, Any]] = []
    missing_pts_packets = 0

    for pkt_idx, pkt in enumerate(packets):
        if not isinstance(pkt, dict):
            continue
        pts_int: int | None = None
        for key in ("pts", "dts"):
            val = pkt.get(key)
            if val not in (None, "", "N/A"):
                try:
                    pts_int = int(val)
                    break
                except (TypeError, ValueError):
                    continue

        pts_time_f: float | None = None
        for key in ("pts_time", "dts_time"):
            val = pkt.get(key)
            if val not in (None, "", "N/A"):
                try:
                    pts_time_f = float(val)
                    break
                except (TypeError, ValueError):
                    continue

        if pts_int is not None and tb_num is not None and tb_den is not None:
            raw_sec = float(Fraction(pts_int, 1) * Fraction(tb_num, tb_den))
            raw_entries.append(
                {
                    "pkt_idx": pkt_idx,
                    "pts": pts_int,
                    "raw_seconds": raw_sec,
                    "quality": TimestampQuality.EXACT_PTS.value,
                }
            )
        elif pts_time_f is not None:
            raw_entries.append(
                {
                    "pkt_idx": pkt_idx,
                    "pts": pts_int,
                    "raw_seconds": pts_time_f,
                    "quality": TimestampQuality.PACKET_PTS_TIME.value,
                }
            )
        else:
            missing_pts_packets += 1

    if not raw_entries:
        return {
            "time_base_num": tb_num,
            "time_base_den": tb_den,
            "start_pts": stream_start_pts,
            "start_time_s": stream_start_time_s,
            "applied_offset_pts": 0,
            "applied_offset_s": 0.0,
            "declared_frame_count": declared_nb_frames,
            "packet_count": 0,
            "missing_pts_packets": missing_pts_packets,
            "video_codec": video_codec,
            "nominal_fps": nominal_fps,
            "width": width,
            "height": height,
            "quality": TimestampQuality.UNKNOWN.value,
            "entries": [],
        }

    # Presentation order sort (preserving packet index tie-breaker)
    raw_entries.sort(key=lambda item: (item["raw_seconds"], item["pkt_idx"]))

    first_raw_s = float(raw_entries[0]["raw_seconds"])
    first_pts = raw_entries[0]["pts"]
    applied_offset_pts = 0
    applied_offset_s = 0.0

    # Handle non-zero stream start time cleanly:
    # - If stream declares a positive start_pts matching/preceding first packet, or
    # - First packet starts > 0.5s (e.g. sliced MPEG-TS / broadcast recording),
    # normalize relative clip timeline to 0.0 while retaining raw integer ``pts`` and ``start_pts``.
    if (
        stream_start_pts is not None
        and stream_start_pts > 0
        and first_pts is not None
        and first_pts >= stream_start_pts
        and tb_num is not None
        and tb_den is not None
    ):
        applied_offset_pts = stream_start_pts
        applied_offset_s = float(Fraction(stream_start_pts, 1) * Fraction(tb_num, tb_den))
    elif first_raw_s > 0.5 or first_raw_s < 0.0:
        if first_pts is not None and tb_num is not None and tb_den is not None:
            applied_offset_pts = int(first_pts)
            applied_offset_s = float(Fraction(applied_offset_pts, 1) * Fraction(tb_num, tb_den))
        else:
            applied_offset_s = first_raw_s

    entries: list[dict[str, Any]] = []
    last_ts = 0.0
    has_packet_only = False
    for frame_idx, item in enumerate(raw_entries):
        if (
            item["quality"] == TimestampQuality.EXACT_PTS.value
            and item["pts"] is not None
            and tb_num is not None
            and tb_den is not None
        ):
            ts_val = pts_to_seconds(
                item["pts"], tb_num, tb_den, start_pts=applied_offset_pts
            )
            ts_s = ts_val if ts_val is not None else max(0.0, item["raw_seconds"] - applied_offset_s)
        else:
            has_packet_only = True
            ts_s = round(max(0.0, float(item["raw_seconds"]) - applied_offset_s), 6)

        if frame_idx > 0 and ts_s < last_ts:
            ts_s = last_ts
        last_ts = ts_s

        entries.append(
            {
                "frame_index": frame_idx,
                "pts": item["pts"],
                "time_base_num": tb_num,
                "time_base_den": tb_den,
                "timestamp_s": round(ts_s, 6),
                "quality": item["quality"],
            }
        )

    overall_quality = (
        TimestampQuality.PACKET_PTS_TIME.value
        if has_packet_only
        else TimestampQuality.EXACT_PTS.value
    )
    if missing_pts_packets > 0 and overall_quality == TimestampQuality.EXACT_PTS.value:
        overall_quality = TimestampQuality.PACKET_PTS_TIME.value

    return {
        "time_base_num": tb_num,
        "time_base_den": tb_den,
        "start_pts": stream_start_pts if stream_start_pts is not None else first_pts,
        "start_time_s": (
            round(stream_start_time_s, 6)
            if stream_start_time_s is not None
            else round(first_raw_s, 6)
        ),
        "applied_offset_pts": applied_offset_pts,
        "applied_offset_s": round(applied_offset_s, 6),
        "declared_frame_count": declared_nb_frames,
        "packet_count": len(entries),
        "missing_pts_packets": missing_pts_packets,
        "video_codec": video_codec,
        "nominal_fps": nominal_fps,
        "width": width,
        "height": height,
        "quality": overall_quality,
        "entries": entries,
    }


def extract_stream_pts_timeline(path: Path) -> dict[str, Any]:
    """Extract exact stream ``time_base`` and packet ``pts`` timeline via FFprobe."""
    ffprobe = shutil.which("ffprobe")
    resolved = Path(path).expanduser()
    if ffprobe is None or not resolved.is_file():
        return parse_ffprobe_pts_payload({})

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
                "stream=time_base,start_pts,start_time,nb_frames,codec_name,avg_frame_rate,r_frame_rate,width,height:packet=pts,pts_time,dts,dts_time",
                "-of",
                "json",
                str(resolved),
            ],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except Exception:
        return parse_ffprobe_pts_payload({})

    if result.returncode != 0 or not result.stdout:
        return parse_ffprobe_pts_payload({})

    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError:
        return parse_ffprobe_pts_payload({})

    return parse_ffprobe_pts_payload(payload)


def align_original_and_derivative_timelines(
    orig_timeline: dict[str, Any],
    proc_timeline: dict[str, Any] | None = None,
    *,
    is_derivative: bool = False,
    max_drift_s: float = 0.12,
) -> dict[str, Any]:
    """Verify and align timestamps between an original source and a normalized processing copy.

    Never blindly assumes frame-index equality when a normalized derivative is used:
      1. If not a derivative, returns ``orig_timeline`` (``mapping_mode="identity"``).
      2. If frame counts match and max per-frame drift <= ``max_drift_s``, preserves
         original PTS/time_base (``mapping_mode="verified_1to1_original_pts"``).
      3. If frame counts differ or drift exceeds tolerance, maps each processing frame
         to the nearest original timestamp by time rather than frame index
         (``mapping_mode="timestamp_nearest_alignment"``).
      4. If original lacks packet timestamps, uses processing PTS
         (``mapping_mode="processing_pts_fallback"``).
    """
    orig_entries = list(orig_timeline.get("entries") or [])
    if not is_derivative or proc_timeline is None:
        return {
            **orig_timeline,
            "mapping_mode": "identity",
            "max_drift_s": 0.0,
        }

    proc_entries = list(proc_timeline.get("entries") or [])
    if orig_entries and proc_entries and len(orig_entries) == len(proc_entries):
        max_drift = max(
            abs(float(o["timestamp_s"]) - float(p["timestamp_s"]))
            for o, p in zip(orig_entries, proc_entries)
        )
        if max_drift <= max_drift_s:
            return {
                **orig_timeline,
                "mapping_mode": "verified_1to1_original_pts",
                "max_drift_s": round(max_drift, 6),
            }

    if orig_entries and proc_entries:
        orig_ts = [float(o["timestamp_s"]) for o in orig_entries]
        aligned: list[dict[str, Any]] = []
        max_drift = 0.0
        for p in proc_entries:
            pts_s = float(p["timestamp_s"])
            pos = bisect_left(orig_ts, pts_s)
            candidates = []
            if pos < len(orig_entries):
                candidates.append(orig_entries[pos])
            if pos > 0:
                candidates.append(orig_entries[pos - 1])
            nearest = min(candidates, key=lambda c: abs(float(c["timestamp_s"]) - pts_s))
            drift = abs(float(nearest["timestamp_s"]) - pts_s)
            max_drift = max(max_drift, drift)
            aligned.append(
                {
                    "frame_index": p["frame_index"],
                    "original_frame_index": nearest["frame_index"],
                    "pts": nearest["pts"] if drift <= max_drift_s else p["pts"],
                    "time_base_num": (
                        nearest["time_base_num"] if drift <= max_drift_s else p["time_base_num"]
                    ),
                    "time_base_den": (
                        nearest["time_base_den"] if drift <= max_drift_s else p["time_base_den"]
                    ),
                    "timestamp_s": round(pts_s, 6),
                    "quality": TimestampQuality.PACKET_PTS_TIME.value,
                }
            )
        return {
            **proc_timeline,
            "quality": TimestampQuality.PACKET_PTS_TIME.value,
            "entries": aligned,
            "mapping_mode": "timestamp_nearest_alignment",
            "max_drift_s": round(max_drift, 6),
        }

    if proc_entries:
        return {
            **proc_timeline,
            "mapping_mode": "processing_pts_fallback",
            "max_drift_s": None,
        }

    if orig_entries:
        return {
            **orig_timeline,
            "mapping_mode": "original_pts_unverified_proc",
            "max_drift_s": None,
        }

    return {
        **orig_timeline,
        "quality": TimestampQuality.UNKNOWN.value,
        "entries": [],
        "mapping_mode": "unavailable",
        "max_drift_s": None,
    }
