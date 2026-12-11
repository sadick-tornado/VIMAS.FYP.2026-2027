import json
import subprocess
from pathlib import Path

import pytest

from app.services.analysis import media


def test_normalize_uploaded_video_probes_and_writes_h264_mp4(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "source.upload"
    destination = tmp_path / "normalized.mp4"
    source.write_bytes(b"uploaded video")
    calls: list[list[str]] = []

    monkeypatch.setattr(
        media,
        "require_media_tools",
        lambda: ("/usr/bin/ffmpeg", "/usr/bin/ffprobe", "libx264"),
    )

    def fake_run(command: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        calls.append(command)

        if command[0].endswith("ffprobe"):
            return subprocess.CompletedProcess(
                command,
                0,
                json.dumps({"streams": [{"codec_type": "video"}]}),
                "",
            )

        Path(command[-1]).write_bytes(b"normalized")
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(media.subprocess, "run", fake_run)

    media.normalize_uploaded_video(source, destination)

    assert destination.read_bytes() == b"normalized"
    assert source.is_file()
    assert len(calls) == 2
    assert "-map" in calls[1]
    assert "libx264" in calls[1]
    assert "+faststart" in calls[1]
    assert not list(tmp_path.glob("*.normalizing.mp4"))


def test_normalize_rejects_file_without_video_stream(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "audio-only.upload"
    destination = tmp_path / "normalized.mp4"
    source.write_bytes(b"uploaded media")

    monkeypatch.setattr(
        media,
        "require_media_tools",
        lambda: ("/usr/bin/ffmpeg", "/usr/bin/ffprobe", "libx264"),
    )
    monkeypatch.setattr(
        media.subprocess,
        "run",
        lambda command, **_kwargs: subprocess.CompletedProcess(
            command,
            0,
            json.dumps({"streams": [{"codec_type": "audio"}]}),
            "",
        ),
    )

    with pytest.raises(media.VideoNormalizationError, match="does not contain a video stream"):
        media.normalize_uploaded_video(source, destination)

    assert not destination.exists()


def test_require_media_tools_reports_missing_ffprobe(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        media.shutil,
        "which",
        lambda name: "/usr/bin/ffmpeg" if name == "ffmpeg" else None,
    )

    with pytest.raises(media.MediaToolUnavailable, match="FFprobe not found"):
        media.require_media_tools()
