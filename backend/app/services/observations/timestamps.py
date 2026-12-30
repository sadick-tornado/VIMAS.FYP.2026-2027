"""F02 Phase C — Media-time, PTS/time-base, and derivative-timeline alignment utilities.

Key invariants
--------------
* Never assume ``timestamp = frame_index / nominal_fps`` when container PTS or packet
  timestamps are available.
* Preserve integer ``pts`` and exact stream ``time_base`` (``num / den``) wherever FFprobe
  reports them, deriving ``timestamp_s = (pts - offset_pts) * (num / den)`` via exact
  rational arithmetic.
* Never label a ``dts`` / ``dts_time`` fallback as ``EXACT_PTS`` — explicitly classify it
  as ``DECODE_DTS_FALLBACK`` (VIMAS-AUD-DB-005).
* Never drop packets lacking PTS/DTS before ``enumerate()`` — preserve true ``frame_index``
  alignment by marking ``INTERPOLATED_FPS`` (when safely interpolated) or ``MISSING_PTS``.
* Use one shared ``normalize_stream_pts_offset()`` helper across both ``observations`` and
  ``analysis`` pipelines so start-time normalization never drifts.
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
    DECODE_DTS_FALLBACK = "DECODE_DTS_FALLBACK"
    INTERPOLATED_FPS = "INTERPOLATED_FPS"
    MISSING_PTS = "MISSING_PTS"
    DECODER_POS_MSEC = "DECODER_POS_MSEC"
    NOMINAL_FPS_FALLBACK = "NOMINAL_FPS_FALLBACK"
    LIVE_WALLCLOCK = "LIVE_WALLCLOCK"
    UNKNOWN = "UNKNOWN"


UNCERTAIN_TIMESTAMP_QUALITIES = frozenset(
    {
        TimestampQuality.DECODE_DTS_FALLBACK.value,
        TimestampQuality.INTERPOLATED_FPS.value,
        TimestampQuality.MISSING_PTS.value,
        TimestampQuality.DECODER_POS_MSEC.value,
        TimestampQuality.NOMINAL_FPS_FALLBACK.value,
        TimestampQuality.UNKNOWN.value,
    }
)

_QUALITY_SEVERITY_RANK: dict[str, int] = {
    TimestampQuality.EXACT_PTS.value: 0,
    TimestampQuality.LIVE_WALLCLOCK.value: 0,
    TimestampQuality.PACKET_PTS_TIME.value: 1,
    TimestampQuality.DECODE_DTS_FALLBACK.value: 2,
    TimestampQuality.INTERPOLATED_FPS.value: 3,
    TimestampQuality.DECODER_POS_MSEC.value: 3,
    TimestampQuality.NOMINAL_FPS_FALLBACK.value: 4,
    TimestampQuality.MISSING_PTS.value: 5,
    TimestampQuality.UNKNOWN.value: 6,
}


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


def normalize_stream_pts_offset(
    *,
    first_raw_s: float,
    first_pts: int | None = None,
    stream_start_pts: int | None = None,
    tb_num: int | None = None,
    tb_den: int | None = None,
) -> tuple[int, float]:
    """Unified non-zero stream start-time offset normalization shared across VIMAS pipelines.

    - If stream declares a positive ``start_pts`` matching/preceding the first packet, or
    - If the first packet starts > 0.5s (e.g. sliced MPEG-TS / broadcast recording) or < 0.0s,
    returns ``(applied_offset_pts, applied_offset_s)`` to normalize clip time to ``0.0s`` while
    preserving original integer ``pts`` and ``start_pts`` provenance.
    """
    if (
        stream_start_pts is not None
        and stream_start_pts > 0
        and first_pts is not None
        and first_pts >= stream_start_pts
        and tb_num is not None
        and tb_den is not None
    ):
        return (
            int(stream_start_pts),
            float(Fraction(int(stream_start_pts), 1) * Fraction(int(tb_num), int(tb_den))),
        )
    if first_raw_s > 0.5 or first_raw_s < 0.0:
        if first_pts is not None and tb_num is not None and tb_den is not None:
            off_pts = int(first_pts)
            return (
                off_pts,
                float(Fraction(off_pts, 1) * Fraction(int(tb_num), int(tb_den))),
            )
        return (0, float(first_raw_s))
    return (0, 0.0)


def _parse_optional_int(val: Any) -> int | None:
    if val in (None, "", "N/A"):
        return None
    try:
        return int(val)
    except (TypeError, ValueError):
        return None


def _parse_optional_float(val: Any) -> float | None:
    if val in (None, "", "N/A"):
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def parse_ffprobe_pts_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """Parse FFprobe JSON ``streams`` + ``packets`` output into an ordered PTS timeline.

    DB-005 invariants:
    - Distinguishes true ``pts``/``pts_time`` from ``dts``/``dts_time`` (``DECODE_DTS_FALLBACK``).
    - Preserves packets missing both PTS and DTS without shifting subsequent ``frame_index`` values,
      interpolating when neighbours or ``nominal_fps`` exist (``INTERPOLATED_FPS``) or keeping
      ``timestamp_s=None`` (``MISSING_PTS``).
    """
    streams = payload.get("streams") or []
    vs = streams[0] if streams and isinstance(streams[0], dict) else {}

    tb = parse_time_base(vs.get("time_base"))
    tb_num = tb[0] if tb else None
    tb_den = tb[1] if tb else None

    stream_start_pts = _parse_optional_int(vs.get("start_pts"))
    stream_start_time_s = _parse_optional_float(vs.get("start_time"))

    raw_nb = _parse_optional_int(vs.get("nb_frames"))
    declared_nb_frames = max(0, raw_nb) if raw_nb is not None else None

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

    width = _parse_optional_int(vs.get("width"))
    if width is not None and width <= 0:
        width = None
    height = _parse_optional_int(vs.get("height"))
    if height is not None and height <= 0:
        height = None

    packets = payload.get("packets") or []
    parsed_packets: list[dict[str, Any]] = []
    missing_pts_packets = 0
    dts_fallback_packets = 0

    for pkt_idx, pkt in enumerate(packets):
        if not isinstance(pkt, dict):
            continue

        pts_int = _parse_optional_int(pkt.get("pts"))
        pts_time_f = _parse_optional_float(pkt.get("pts_time"))
        dts_int = _parse_optional_int(pkt.get("dts"))
        dts_time_f = _parse_optional_float(pkt.get("dts_time"))

        if pts_int is not None and tb_num is not None and tb_den is not None:
            raw_sec = float(Fraction(pts_int, 1) * Fraction(tb_num, tb_den))
            parsed_packets.append(
                {
                    "pkt_idx": pkt_idx,
                    "pts": pts_int,
                    "raw_seconds": raw_sec,
                    "quality": TimestampQuality.EXACT_PTS.value,
                }
            )
        elif pts_time_f is not None:
            parsed_packets.append(
                {
                    "pkt_idx": pkt_idx,
                    "pts": pts_int,
                    "raw_seconds": pts_time_f,
                    "quality": TimestampQuality.PACKET_PTS_TIME.value,
                }
            )
        elif dts_int is not None and tb_num is not None and tb_den is not None:
            dts_fallback_packets += 1
            raw_sec = float(Fraction(dts_int, 1) * Fraction(tb_num, tb_den))
            parsed_packets.append(
                {
                    "pkt_idx": pkt_idx,
                    "pts": dts_int,
                    "raw_seconds": raw_sec,
                    "quality": TimestampQuality.DECODE_DTS_FALLBACK.value,
                }
            )
        elif dts_time_f is not None:
            dts_fallback_packets += 1
            parsed_packets.append(
                {
                    "pkt_idx": pkt_idx,
                    "pts": dts_int,
                    "raw_seconds": dts_time_f,
                    "quality": TimestampQuality.DECODE_DTS_FALLBACK.value,
                }
            )
        else:
            missing_pts_packets += 1
            parsed_packets.append(
                {
                    "pkt_idx": pkt_idx,
                    "pts": None,
                    "raw_seconds": None,
                    "quality": TimestampQuality.MISSING_PTS.value,
                }
            )

    if not parsed_packets:
        return {
            "time_base_num": tb_num,
            "time_base_den": tb_den,
            "start_pts": stream_start_pts,
            "start_time_s": stream_start_time_s,
            "applied_offset_pts": 0,
            "applied_offset_s": 0.0,
            "declared_frame_count": declared_nb_frames,
            "packet_count": 0,
            "missing_pts_packets": 0,
            "dts_fallback_packets": 0,
            "video_codec": video_codec,
            "nominal_fps": nominal_fps,
            "width": width,
            "height": height,
            "quality": TimestampQuality.UNKNOWN.value,
            "entries": [],
        }

    # Separate timestamped packets for presentation-order sorting while keeping missing-PTS
    # packets anchored at their original slot indices so subsequent frame_index never shifts!
    timed_indices = [i for i, item in enumerate(parsed_packets) if item["raw_seconds"] is not None]
    if not timed_indices:
        # Zero packets carried any timestamp at all: never fabricate timestamps without container evidence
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
            "dts_fallback_packets": dts_fallback_packets,
            "video_codec": video_codec,
            "nominal_fps": nominal_fps,
            "width": width,
            "height": height,
            "quality": TimestampQuality.UNKNOWN.value,
            "entries": [],
        }

    # Sort only the timed packets by (raw_seconds, pkt_idx) and place them back into timed_indices
    timed_items = sorted(
        (parsed_packets[i] for i in timed_indices),
        key=lambda item: (float(item["raw_seconds"]), int(item["pkt_idx"])),
    )
    ordered_packets = list(parsed_packets)
    for slot_idx, item in zip(timed_indices, timed_items):
        ordered_packets[slot_idx] = item

    first_timed = timed_items[0]
    first_raw_s = float(first_timed["raw_seconds"])
    first_pts = first_timed["pts"]
    applied_offset_pts, applied_offset_s = normalize_stream_pts_offset(
        first_raw_s=first_raw_s,
        first_pts=first_pts,
        stream_start_pts=stream_start_pts,
        tb_num=tb_num,
        tb_den=tb_den,
    )

    # First pass: compute exact/normalized relative seconds for all timed slots
    slot_ts: list[float | None] = [None] * len(ordered_packets)
    slot_qual: list[str] = [item["quality"] for item in ordered_packets]
    for idx, item in enumerate(ordered_packets):
        if item["raw_seconds"] is None:
            continue
        if (
            item["quality"] in {TimestampQuality.EXACT_PTS.value, TimestampQuality.DECODE_DTS_FALLBACK.value}
            and item["pts"] is not None
            and tb_num is not None
            and tb_den is not None
        ):
            ts_val = pts_to_seconds(
                item["pts"], tb_num, tb_den, start_pts=applied_offset_pts
            )
            ts_s = ts_val if ts_val is not None else max(0.0, float(item["raw_seconds"]) - applied_offset_s)
        else:
            ts_s = round(max(0.0, float(item["raw_seconds"]) - applied_offset_s), 6)
        slot_ts[idx] = round(ts_s, 6)

    # Second pass: explicitly interpolate missing-PTS slots without shifting any frame_index
    fps_step = (1.0 / nominal_fps) if (nominal_fps and nominal_fps > 0.0) else None
    n_total = len(ordered_packets)
    for idx in range(n_total):
        if slot_ts[idx] is not None:
            continue
        prev_idx = next((j for j in range(idx - 1, -1, -1) if slot_ts[j] is not None), None)
        next_idx = next((j for j in range(idx + 1, n_total) if slot_ts[j] is not None), None)
        if prev_idx is not None and next_idx is not None:
            frac = (idx - prev_idx) / float(next_idx - prev_idx)
            interp = float(slot_ts[prev_idx]) + frac * (float(slot_ts[next_idx]) - float(slot_ts[prev_idx]))
            slot_ts[idx] = round(max(0.0, interp), 6)
            slot_qual[idx] = TimestampQuality.INTERPOLATED_FPS.value
        elif prev_idx is not None and fps_step is not None:
            interp = float(slot_ts[prev_idx]) + (idx - prev_idx) * fps_step
            slot_ts[idx] = round(max(0.0, interp), 6)
            slot_qual[idx] = TimestampQuality.INTERPOLATED_FPS.value
        elif next_idx is not None and fps_step is not None:
            interp = max(0.0, float(slot_ts[next_idx]) - (next_idx - idx) * fps_step)
            slot_ts[idx] = round(interp, 6)
            slot_qual[idx] = TimestampQuality.INTERPOLATED_FPS.value
        else:
            slot_ts[idx] = None
            slot_qual[idx] = TimestampQuality.MISSING_PTS.value

    entries = []
    last_ts = 0.0
    worst_rank = -1
    overall_quality = TimestampQuality.EXACT_PTS.value

    for frame_idx, item in enumerate(ordered_packets):
        ts_opt = slot_ts[frame_idx]
        if ts_opt is not None:
            if frame_idx > 0 and ts_opt < last_ts:
                ts_opt = last_ts
            last_ts = ts_opt
            ts_opt = round(ts_opt, 6)
        qual = slot_qual[frame_idx]
        rank = _QUALITY_SEVERITY_RANK.get(qual, 6)
        if rank > worst_rank:
            worst_rank = rank
            overall_quality = qual
        entries.append(
            {
                "frame_index": frame_idx,
                "pts": item["pts"],
                "time_base_num": tb_num,
                "time_base_den": tb_den,
                "timestamp_s": ts_opt,
                "quality": qual,
            }
        )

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
        "dts_fallback_packets": dts_fallback_packets,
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
    orig_entries = [
        e for e in (orig_timeline.get("entries") or []) if e.get("timestamp_s") is not None
    ]
    if not is_derivative or proc_timeline is None:
        return {
            **orig_timeline,
            "mapping_mode": "identity",
            "max_drift_s": 0.0,
        }

    proc_entries = [
        e for e in (proc_timeline.get("entries") or []) if e.get("timestamp_s") is not None
    ]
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
