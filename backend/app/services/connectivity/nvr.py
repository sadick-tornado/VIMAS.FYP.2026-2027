"""F03 NVR/DVR vendor adapter boundary, channel discovery, recording search, and F02-integrated retrieval."""

from __future__ import annotations

from abc import ABC, abstractmethod
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import logging
from pathlib import Path
import shutil
import subprocess
import threading
import time
from typing import Callable
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.database.models import (
    CameraInventory,
    DeviceCredential,
    RecorderChannel,
    RecorderDevice,
    RecordingRetrievalTask,
)
from app.services.connectivity.onvif import OnvifClient, OnvifError, SoapTransportFn
from app.services.connectivity.rtsp_proxy import LoopbackRtspAuthProxy
from app.services.connectivity.security import (
    DeviceSecretPayload,
    build_sanitized_rtsp_uri,
    resolve_device_target,
    decrypt_device_secret,
    redact_secrets,
)
from app.services.connectivity.state_machine import (
    RecorderProtocolMode,
    SanitizedErrorCode,
    utcnow,
)
from app.services.observations.service import (
    EvidenceType,
    SourceType,
    register_evidence_asset,
    resolve_or_create_media_source,
)
from app.services.observations.timestamps import extract_stream_pts_timeline

logger = logging.getLogger(__name__)


class RecorderAdapterError(RuntimeError):
    def __init__(self, code: SanitizedErrorCode, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def format_onvif_replay_range(start_time_utc: datetime, end_time_utc: datetime) -> str:
    """Format an ONVIF Profile G RTSP ``Range: clock=...`` UTC interval."""
    s = (
        start_time_utc.replace(tzinfo=timezone.utc)
        if start_time_utc.tzinfo is None
        else start_time_utc.astimezone(timezone.utc)
    )
    e = (
        end_time_utc.replace(tzinfo=timezone.utc)
        if end_time_utc.tzinfo is None
        else end_time_utc.astimezone(timezone.utc)
    )
    return f"clock={s.strftime('%Y%m%dT%H%M%SZ')}-{e.strftime('%Y%m%dT%H%M%SZ')}"


def _drain_pipe_bounded(pipe, buf: list[bytes], *, max_bytes: int = 65536) -> None:
    """Drain subprocess stderr in a background thread so PIPE buffers never deadlock."""
    total = 0
    try:
        while True:
            chunk = pipe.read(4096)
            if not chunk:
                break
            if total < max_bytes:
                keep = chunk[: max_bytes - total]
                buf.append(keep)
                total += len(keep)
    except Exception:
        pass
    finally:
        try:
            pipe.close()
        except Exception:
            pass


def validate_recording_time_range(
    start_time: datetime,
    end_time: datetime,
    timezone_name: str = "UTC",
) -> tuple[datetime, datetime, str, float]:
    """Validate IANA timezone and bounded recording query/retrieval interval."""
    try:
        tz = ZoneInfo((timezone_name or "UTC").strip())
    except ZoneInfoNotFoundError as exc:
        raise RecorderAdapterError(
            SanitizedErrorCode.INVALID_ENDPOINT,
            f"Unknown IANA timezone '{timezone_name}'.",
        ) from exc

    start_aware = start_time.replace(tzinfo=tz) if start_time.tzinfo is None else start_time
    end_aware = end_time.replace(tzinfo=tz) if end_time.tzinfo is None else end_time
    start_utc = start_aware.astimezone(timezone.utc)
    end_utc = end_aware.astimezone(timezone.utc)
    duration_s = (end_utc - start_utc).total_seconds()
    if duration_s <= 0:
        raise RecorderAdapterError(
            SanitizedErrorCode.INVALID_ENDPOINT,
            "Recording end_time must be strictly after start_time.",
        )
    max_dur = float(settings.recording_max_duration_seconds)
    if duration_s > max_dur:
        raise RecorderAdapterError(
            SanitizedErrorCode.INVALID_ENDPOINT,
            f"Requested recording segment ({int(duration_s)}s) exceeds the safety limit of {int(max_dur)}s.",
        )
    return start_utc, end_utc, str(tz), duration_s


def _load_recorder_credentials(db: Session, recorder: RecorderDevice) -> DeviceSecretPayload | None:
    if not recorder.credential_id:
        return None
    cred = db.get(DeviceCredential, recorder.credential_id)
    if cred is None:
        return None
    return decrypt_device_secret(
        cred.nonce_b64,
        cred.ciphertext_b64,
        salt_b64=cred.salt_b64,
        scheme=cred.scheme,
    )


def _compute_file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


@dataclass(frozen=True, slots=True)
class DiscoveredChannelInfo:
    channel_number: int
    channel_id: str
    name: str
    rtsp_path: str | None = None
    substream_path: str | None = None
    recording_token: str | None = None
    profiles: list[dict] | None = None
    recording_support: str = "UNKNOWN"


class RecorderAdapter(ABC):
    """Vendor-aware abstraction for NVR/DVR inspection, channel discovery, and recording retrieval."""

    adapter_id: str = "base"

    @abstractmethod
    def inspect_recorder(
        self,
        recorder: RecorderDevice,
        credentials: DeviceSecretPayload | None,
        *,
        transport_fn: SoapTransportFn | None = None,
        timeout_seconds: float | None = None,
    ) -> dict:
        ...

    @abstractmethod
    def discover_channels(
        self,
        recorder: RecorderDevice,
        credentials: DeviceSecretPayload | None,
        *,
        transport_fn: SoapTransportFn | None = None,
        timeout_seconds: float | None = None,
    ) -> list[DiscoveredChannelInfo]:
        ...

    @abstractmethod
    def search_recordings(
        self,
        recorder: RecorderDevice,
        channel: RecorderChannel | None,
        credentials: DeviceSecretPayload | None,
        *,
        start_time_utc: datetime,
        end_time_utc: datetime,
        transport_fn: SoapTransportFn | None = None,
        timeout_seconds: float | None = None,
    ) -> list[dict]:
        ...

    @abstractmethod
    def resolve_retrieval_source(
        self,
        recorder: RecorderDevice,
        channel: RecorderChannel | None,
        credentials: DeviceSecretPayload | None,
        *,
        recording_token: str | None,
        start_time_utc: datetime,
        end_time_utc: datetime,
        transport_fn: SoapTransportFn | None = None,
        timeout_seconds: float | None = None,
    ) -> dict:
        ...


class OnvifProfileGRecorderAdapter(RecorderAdapter):
    """Standards-based ONVIF Profile G / Media NVR adapter."""

    adapter_id = "generic_onvif"

    def _client(
        self,
        recorder: RecorderDevice,
        credentials: DeviceSecretPayload | None,
        transport_fn: SoapTransportFn | None = None,
        timeout_seconds: float | None = None,
    ) -> OnvifClient:
        return OnvifClient(
            host=recorder.host,
            port=recorder.onvif_port or (443 if recorder.use_tls else 80),
            use_tls=recorder.use_tls,
            credentials=credentials,
            timeout_seconds=timeout_seconds,
            tls_verify=recorder.tls_verify,
            trusted_cert_sha256=recorder.trusted_cert_sha256,
            transport_fn=transport_fn,
        )

    def inspect_recorder(
        self,
        recorder: RecorderDevice,
        credentials: DeviceSecretPayload | None,
        *,
        transport_fn: SoapTransportFn | None = None,
        timeout_seconds: float | None = None,
    ) -> dict:
        client = self._client(recorder, credentials, transport_fn, timeout_seconds=timeout_seconds)
        return client.inspect_device()

    def discover_channels(
        self,
        recorder: RecorderDevice,
        credentials: DeviceSecretPayload | None,
        *,
        transport_fn: SoapTransportFn | None = None,
        timeout_seconds: float | None = None,
    ) -> list[DiscoveredChannelInfo]:
        client = self._client(recorder, credentials, transport_fn, timeout_seconds=timeout_seconds)
        info = client.inspect_device()
        services = info["services"]
        rec_caps = info["recording_capabilities"]
        rec_support = "SUPPORTED" if rec_caps.get("profile_g_supported") else "UNSUPPORTED"

        channels: list[DiscoveredChannelInfo] = []
        recordings: list[dict] = []
        if services.get("recording"):
            try:
                recordings = client.get_recordings(services["recording"])
            except OnvifError:
                recordings = []

        if recordings:
            for idx, rec in enumerate(recordings, start=1):
                channels.append(
                    DiscoveredChannelInfo(
                        channel_number=idx,
                        channel_id=str(rec["source_id"])[:80],
                        name=str(rec["name"])[:150],
                        recording_token=rec["recording_token"],
                        profiles=[],
                        recording_support=rec_support,
                    )
                )
            return channels

        media_profiles = info.get("media_profiles") or []
        for idx, prof in enumerate(media_profiles, start=1):
            channels.append(
                DiscoveredChannelInfo(
                    channel_number=idx,
                    channel_id=str(prof["token"])[:80],
                    name=str(prof.get("name") or f"Channel {idx}")[:150],
                    profiles=[prof],
                    recording_support=rec_support,
                )
            )
        return channels

    def search_recordings(
        self,
        recorder: RecorderDevice,
        channel: RecorderChannel | None,
        credentials: DeviceSecretPayload | None,
        *,
        start_time_utc: datetime,
        end_time_utc: datetime,
        transport_fn: SoapTransportFn | None = None,
        timeout_seconds: float | None = None,
    ) -> list[dict]:
        client = self._client(recorder, credentials, transport_fn, timeout_seconds=timeout_seconds)
        svc_info = client.get_services_and_capabilities()
        search_url = svc_info["services"].get("search")
        if not search_url:
            raise RecorderAdapterError(
                SanitizedErrorCode.RECORDING_RETRIEVAL_UNSUPPORTED,
                "Recorder does not advertise an ONVIF Profile G Search service. Use manual video import instead.",
            )
        token = channel.recording_token if channel else None
        return client.find_recordings(
            search_url,
            start_time_utc=start_time_utc,
            end_time_utc=end_time_utc,
            recording_token=token,
        )

    def resolve_retrieval_source(
        self,
        recorder: RecorderDevice,
        channel: RecorderChannel | None,
        credentials: DeviceSecretPayload | None,
        *,
        recording_token: str | None,
        start_time_utc: datetime,
        end_time_utc: datetime,
        transport_fn: SoapTransportFn | None = None,
        timeout_seconds: float | None = None,
    ) -> dict:
        client = self._client(recorder, credentials, transport_fn, timeout_seconds=timeout_seconds)
        svc_info = client.get_services_and_capabilities()
        replay_url = svc_info["services"].get("replay")
        if not replay_url:
            raise RecorderAdapterError(
                SanitizedErrorCode.RECORDING_RETRIEVAL_UNSUPPORTED,
                "Recorder does not advertise an ONVIF Profile G Replay service.",
            )
        tok = recording_token or (channel.recording_token if channel else None)
        if not tok:
            raise RecorderAdapterError(
                SanitizedErrorCode.PROFILE_NOT_FOUND,
                "A recording_token is required for ONVIF Profile G replay retrieval.",
            )
        replay = client.get_replay_uri(replay_url, tok)
        return {
            "sanitized_uri": replay["sanitized_uri"],
            "scheme": replay["scheme"],
            "host": replay["host"],
            "port": replay["port"],
            "path": replay["path"],
            "recording_token": tok,
            "replay_range_clock": format_onvif_replay_range(start_time_utc, end_time_utc),
            "onvif_replay": True,
        }


class RtspChannelOnlyRecorderAdapter(RecorderAdapter):
    """Adapter for NVR/DVR units that expose RTSP live channels only (no archive search API)."""

    adapter_id = "rtsp_channels_only"

    def inspect_recorder(
        self,
        recorder: RecorderDevice,
        credentials: DeviceSecretPayload | None,
        *,
        transport_fn: SoapTransportFn | None = None,
        timeout_seconds: float | None = None,
    ) -> dict:
        return {
            "certainty_level": "operator_declared",
            "verification_method": "rtsp_channels_only",
            "manufacturer": recorder.manufacturer,
            "device_model": recorder.device_model,
            "firmware_version": recorder.firmware_version,
            "serial_masked": None,
            "device_time_utc": None,
            "clock_offset_seconds": None,
            "services": {},
            "advertised_profiles": [],
            "conformance_verified_profiles": [],
            "media_profiles": [],
            "ptz_capabilities": {"supported": False},
            "recording_capabilities": {
                "recording_service": False,
                "search_service": False,
                "replay_service": False,
                "profile_g_supported": False,
            },
            "event_metadata_capabilities": {"event_service": False, "analytics_metadata_service": False},
            "feature_matrix": {
                "rtsp": {"supported": True, "certainty": "operator_declared"},
                "recording_search": {"supported": False, "certainty": "tested_by_vimas", "evidence": "RTSP-channel-only mode"},
                "recording_retrieval": {"supported": False, "certainty": "tested_by_vimas", "evidence": "Use manual video import"},
            },
        }

    def discover_channels(
        self,
        recorder: RecorderDevice,
        credentials: DeviceSecretPayload | None,
        *,
        transport_fn: SoapTransportFn | None = None,
        timeout_seconds: float | None = None,
    ) -> list[DiscoveredChannelInfo]:
        return []

    def search_recordings(
        self,
        recorder: RecorderDevice,
        channel: RecorderChannel | None,
        credentials: DeviceSecretPayload | None,
        *,
        start_time_utc: datetime,
        end_time_utc: datetime,
        transport_fn: SoapTransportFn | None = None,
        timeout_seconds: float | None = None,
    ) -> list[dict]:
        raise RecorderAdapterError(
            SanitizedErrorCode.RECORDING_RETRIEVAL_UNSUPPORTED,
            "This recorder is configured in RTSP-channels-only mode; archived recording search is unsupported. Export clips manually and upload via Video Analysis.",
        )

    def resolve_retrieval_source(
        self,
        recorder: RecorderDevice,
        channel: RecorderChannel | None,
        credentials: DeviceSecretPayload | None,
        *,
        recording_token: str | None,
        start_time_utc: datetime,
        end_time_utc: datetime,
        transport_fn: SoapTransportFn | None = None,
        timeout_seconds: float | None = None,
    ) -> dict:
        raise RecorderAdapterError(
            SanitizedErrorCode.RECORDING_RETRIEVAL_UNSUPPORTED,
            "This recorder does not support API-based recording retrieval. Use manual Video Analysis upload.",
        )


ADAPTER_REGISTRY: dict[str, RecorderAdapter] = {
    "generic_onvif": OnvifProfileGRecorderAdapter(),
    "rtsp_channels_only": RtspChannelOnlyRecorderAdapter(),
}


def get_recorder_adapter(recorder: RecorderDevice) -> RecorderAdapter:
    if recorder.protocol_mode == RecorderProtocolMode.RTSP_CHANNELS_ONLY.value:
        return ADAPTER_REGISTRY["rtsp_channels_only"]
    return ADAPTER_REGISTRY.get(recorder.vendor_adapter, ADAPTER_REGISTRY["generic_onvif"])


# ---------------------------------------------------------------------------
# Bounded Recording Retrieval & F02 Registration
# ---------------------------------------------------------------------------

DownloaderFn = Callable[[str, Path, float, threading.Event], None]


class RecordingRetrievalManager:
    """Manages bounded NVR recording download tasks with managed executor, restart recovery, cancellation, checksum, and F02 registration."""

    def __init__(self, *, max_workers: int | None = None) -> None:
        self._lock = threading.Lock()
        self._cancel_events: dict[str, threading.Event] = {}
        self._futures: dict[str, Future] = {}
        self._max_workers = max_workers
        self._executor: ThreadPoolExecutor | None = None
        self._shutting_down = False

    def _get_executor(self) -> ThreadPoolExecutor:
        with self._lock:
            if self._executor is None:
                workers = max(1, int(self._max_workers or settings.recording_download_max_workers))
                self._executor = ThreadPoolExecutor(
                    max_workers=workers,
                    thread_name_prefix="vimas-nvr-dl",
                )
                self._shutting_down = False
            return self._executor

    def active_future_count(self) -> int:
        with self._lock:
            return sum(1 for f in self._futures.values() if not f.done())

    def submit_task(
        self,
        task_id: str,
        *,
        session_factory=None,
        transport_fn: SoapTransportFn | None = None,
        downloader_fn: DownloaderFn | None = None,
    ) -> Future:
        """Schedule a queued retrieval task onto the bounded managed ThreadPoolExecutor."""
        from app.database.session import SessionLocal

        factory = session_factory or SessionLocal
        executor = self._get_executor()

        def _run() -> None:
            session = factory()
            try:
                t = session.get(RecordingRetrievalTask, task_id)
                if t is not None and t.state == "queued":
                    self.execute_task(
                        session,
                        t,
                        transport_fn=transport_fn,
                        downloader_fn=downloader_fn,
                    )
            finally:
                session.close()
                with self._lock:
                    self._futures.pop(task_id, None)

        fut = executor.submit(_run)
        with self._lock:
            self._futures[task_id] = fut
        return fut

    def recover_interrupted_tasks(
        self,
        db: Session | None = None,
        *,
        session_factory=None,
    ) -> dict[str, int]:
        """Reconcile stranded in-flight retrieval tasks and remove orphaned ``*.mp4.part`` files on startup."""
        from app.database.session import SessionLocal

        owns_session = db is None
        session = db if db is not None else (session_factory or SessionLocal)()
        failed_count = 0
        removed_parts = 0
        try:
            with self._lock:
                active_ids = set(self._cancel_events.keys())

            stranded = session.scalars(
                select(RecordingRetrievalTask).where(
                    RecordingRetrievalTask.state.in_(("queued", "downloading", "verifying"))
                )
            ).all()
            now = utcnow()
            for task in stranded:
                if task.id in active_ids:
                    continue
                task.state = "failed"
                task.error_code = SanitizedErrorCode.INTERNAL_ERROR.value
                task.error_message = "Recording retrieval interrupted by server restart."
                task.completed_at = now
                failed_count += 1
            if failed_count > 0:
                session.commit()

            rec_root = settings.storage_dir / "recordings"
            if rec_root.is_dir():
                for part_file in rec_root.rglob("*.mp4.part"):
                    task_stem = part_file.name[: -len(".mp4.part")]
                    if task_stem in active_ids:
                        continue
                    try:
                        part_file.unlink(missing_ok=True)
                        removed_parts += 1
                    except OSError:
                        logger.warning("Could not remove orphaned NVR partial file %s", part_file)
        finally:
            if owns_session:
                session.close()
        return {"failed_tasks": failed_count, "removed_part_files": removed_parts}

    def shutdown(self, timeout: float = 5.0) -> int:
        """Cancel active NVR downloads and cleanly shut down the managed executor."""
        with self._lock:
            self._shutting_down = True
            events = list(self._cancel_events.values())
            futures = list(self._futures.values())
            executor = self._executor
            self._executor = None
            self._futures.clear()

        for ev in events:
            ev.set()

        if executor is not None:
            for fut in futures:
                fut.cancel()
            deadline = time.monotonic() + max(0.2, float(timeout))
            for fut in futures:
                remaining = max(0.0, deadline - time.monotonic())
                try:
                    fut.result(timeout=remaining)
                except Exception:
                    pass
            executor.shutdown(wait=False, cancel_futures=True)
        return len(events)

    def cancel_task(self, db: Session, task_id: str) -> RecordingRetrievalTask:
        task = db.get(RecordingRetrievalTask, task_id)
        if task is None:
            raise LookupError("Recording retrieval task not found.")
        with self._lock:
            ev = self._cancel_events.get(task_id)
            if ev is not None:
                ev.set()
            fut = self._futures.get(task_id)
            if fut is not None:
                fut.cancel()
        if task.state in ("queued", "downloading", "verifying"):
            task.state = "cancelled"
            task.error_code = SanitizedErrorCode.CANCELLED.value
            task.error_message = "Recording retrieval cancelled by operator."
            task.completed_at = utcnow()
            db.commit()
            db.refresh(task)
        return task

    @staticmethod
    def _ensure_disk_space() -> None:
        target = settings.storage_dir
        target.mkdir(parents=True, exist_ok=True)
        free_mb = shutil.disk_usage(target).free / (1024 * 1024)
        if free_mb < float(settings.min_free_disk_mb):
            raise RecorderAdapterError(
                SanitizedErrorCode.INSUFFICIENT_STORAGE,
                f"Insufficient disk space for recording retrieval ({free_mb:.1f} MB free, need >= {settings.min_free_disk_mb} MB).",
            )

    @staticmethod
    def _build_ffmpeg_download_cmd(
        ffmpeg_bin: str,
        stream_uri: str,
        part_path: Path,
        duration_s: float,
        *,
        rw_timeout_seconds: float | None = None,
        max_bytes: int | None = None,
    ) -> list[str]:
        rw_us = int(max(5.0, float(rw_timeout_seconds or settings.stream_connect_timeout_seconds)) * 1_000_000)
        fs_limit = max(1024 * 1024, int(max_bytes or settings.recording_max_file_size_bytes))
        return [
            ffmpeg_bin,
            "-hide_banner",
            "-loglevel",
            "error",
            "-protocol_whitelist",
            "rtsp,rtsps,rtp,tcp,udp,crypto,tls",
            "-rtsp_transport",
            "tcp",
            "-rw_timeout",
            str(rw_us),
            "-timeout",
            str(rw_us),
            "-i",
            stream_uri,
            "-t",
            f"{duration_s:.3f}",
            "-c",
            "copy",
            "-movflags",
            "+faststart",
            "-fs",
            str(fs_limit),
            "-y",
            str(part_path),
        ]

    @staticmethod
    def _default_ffmpeg_downloader(
        stream_uri: str,
        part_path: Path,
        duration_s: float,
        cancel_event: threading.Event,
        *,
        max_bytes: int | None = None,
        wall_timeout_s: float | None = None,
    ) -> None:
        ffmpeg_bin = shutil.which("ffmpeg")
        if not ffmpeg_bin:
            raise RecorderAdapterError(
                SanitizedErrorCode.DECODER_ERROR,
                "ffmpeg binary is required for recording retrieval.",
            )
        cmd = RecordingRetrievalManager._build_ffmpeg_download_cmd(
            ffmpeg_bin,
            stream_uri,
            part_path,
            duration_s,
            max_bytes=max_bytes,
        )
        effective_wall_timeout = float(
            wall_timeout_s
            if wall_timeout_s is not None
            else max(float(settings.recording_download_min_timeout_seconds), float(duration_s) * 2.0 + 30.0)
        )
        proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        stderr_chunks: list[bytes] = []
        stderr_thread: threading.Thread | None = None
        if proc.stderr is not None:
            stderr_thread = threading.Thread(
                target=_drain_pipe_bounded,
                args=(proc.stderr, stderr_chunks),
                name="vimas-nvr-stderr",
                daemon=True,
            )
            stderr_thread.start()

        started_m = time.monotonic()
        try:
            while proc.poll() is None:
                if cancel_event.is_set():
                    proc.terminate()
                    try:
                        proc.wait(timeout=2.0)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=2.0)
                    raise RecorderAdapterError(SanitizedErrorCode.CANCELLED, "Recording download cancelled.")
                if (time.monotonic() - started_m) >= effective_wall_timeout:
                    proc.terminate()
                    try:
                        proc.wait(timeout=2.0)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=2.0)
                    raise RecorderAdapterError(
                        SanitizedErrorCode.STREAM_TIMEOUT,
                        f"Recording stream retrieval exceeded wall-clock timeout ({int(effective_wall_timeout)}s).",
                    )
                cancel_event.wait(timeout=0.2)
            if stderr_thread is not None:
                stderr_thread.join(timeout=1.0)
            if proc.returncode != 0:
                stderr = b"".join(stderr_chunks).decode("utf-8", errors="replace")
                raise RecorderAdapterError(
                    SanitizedErrorCode.DEVICE_UNREACHABLE,
                    f"Recording stream retrieval failed: {redact_secrets(stderr)[:200]}",
                )
        finally:
            if proc.poll() is None:
                proc.kill()
                try:
                    proc.wait(timeout=2.0)
                except subprocess.TimeoutExpired:
                    pass
            if stderr_thread is not None and stderr_thread.is_alive():
                stderr_thread.join(timeout=0.5)

    def execute_task(
        self,
        db: Session,
        task: RecordingRetrievalTask,
        *,
        transport_fn: SoapTransportFn | None = None,
        downloader_fn: DownloaderFn | None = None,
        cancel_event: threading.Event | None = None,
    ) -> RecordingRetrievalTask:
        """Execute a persisted retrieval task synchronously (or from a background worker) and register F02 records."""
        ev = cancel_event or threading.Event()
        with self._lock:
            self._cancel_events[task.id] = ev

        recorder = db.get(RecorderDevice, task.recorder_id)
        channel = db.get(RecorderChannel, task.recorder_channel_id) if task.recorder_channel_id else None
        cam_inv = db.get(CameraInventory, task.camera_inventory_id) if task.camera_inventory_id else None
        if recorder is None:
            task.state = "failed"
            task.error_code = SanitizedErrorCode.INVALID_ENDPOINT.value
            task.error_message = "Associated recorder device no longer exists."
            task.completed_at = utcnow()
            db.commit()
            return task

        dest_dir = settings.storage_dir / "recordings" / recorder.id
        dest_dir.mkdir(parents=True, exist_ok=True)
        part_path = dest_dir / f"{task.id}.mp4.part"
        final_path = dest_dir / f"{task.id}.mp4"
        creds: DeviceSecretPayload | None = None

        try:
            self._ensure_disk_space()
            creds = _load_recorder_credentials(db, recorder)
            adapter = get_recorder_adapter(recorder)

            task.state = "downloading"
            task.started_at = utcnow()
            task.progress = 10.0
            db.commit()

            src = adapter.resolve_retrieval_source(
                recorder,
                channel,
                creds,
                recording_token=task.recording_token,
                start_time_utc=task.start_time_utc,
                end_time_utc=task.end_time_utc,
                transport_fn=transport_fn,
            )
            # SEC-004 + SEC-013: re-validate and pin host, then inject auth strictly in-memory via loopback proxy
            dl_target = resolve_device_target(str(src["host"]), allow_loopback=settings.loopback_sources_allowed)
            dl_scheme = str(src["scheme"]).lower()
            dl_host = (
                dl_target.pinned_ip
                if (dl_target.pinned_ip and dl_scheme == "rtsp")
                else dl_target.host
            )
            dl_port = int(src["port"])
            dl_path = src["path"]
            direct_uri = build_sanitized_rtsp_uri(dl_scheme, dl_host, dl_port, dl_path)
            duration_s = max(1.0, (task.end_time_utc - task.start_time_utc).total_seconds())

            if ev.is_set():
                raise RecorderAdapterError(SanitizedErrorCode.CANCELLED, "Recording retrieval cancelled.")

            has_creds = bool(creds and (creds.username or creds.password))
            replay_range_clock = src.get("replay_range_clock") or format_onvif_replay_range(
                task.start_time_utc, task.end_time_utc
            )
            onvif_replay = bool(src.get("onvif_replay", True))
            use_proxy = dl_scheme in ("rtsp", "rtsps") and (has_creds or bool(replay_range_clock))
            proxy_cm = (
                LoopbackRtspAuthProxy(
                    upstream_scheme=dl_scheme,
                    dial_host=dl_host,
                    upstream_port=dl_port,
                    upstream_path=dl_path,
                    credentials=creds if has_creds else None,
                    uri_host=dl_target.host,
                    connect_timeout=float(settings.stream_connect_timeout_seconds),
                    tls_verify=recorder.tls_verify,
                    trusted_cert_sha256=recorder.trusted_cert_sha256,
                    replay_range_clock=replay_range_clock,
                    onvif_replay=onvif_replay,
                )
                if use_proxy
                else nullcontext(None)
            )
            dl = downloader_fn or self._default_ffmpeg_downloader
            with proxy_cm as proxy:
                target_uri = proxy.local_uri if proxy is not None else direct_uri
                try:
                    dl(target_uri, part_path, duration_s, ev)
                except RecorderAdapterError:
                    raise
                except Exception as exc:
                    if proxy is not None and proxy.last_upstream_error:
                        raise RecorderAdapterError(
                            SanitizedErrorCode.DEVICE_UNREACHABLE,
                            f"Recording stream retrieval failed: {proxy.last_upstream_error}",
                        ) from exc
                    raise

            if ev.is_set():
                raise RecorderAdapterError(SanitizedErrorCode.CANCELLED, "Recording retrieval cancelled.")
            if not part_path.is_file() or part_path.stat().st_size == 0:
                raise RecorderAdapterError(
                    SanitizedErrorCode.DECODER_ERROR,
                    "Retrieved recording file was empty or missing.",
                )

            task.state = "verifying"
            task.progress = 80.0
            db.commit()

            part_path.replace(final_path)
            sha256 = _compute_file_sha256(final_path)
            size_bytes = final_path.stat().st_size

            # Extract exact rational PTS / time-base metadata using F02 utility
            pts_timeline = extract_stream_pts_timeline(final_path) or {}
            ts_quality = str(pts_timeline.get("quality") or "UNKNOWN")
            tb_num = pts_timeline.get("time_base_num")
            tb_den = pts_timeline.get("time_base_den")
            start_pts = pts_timeline.get("start_pts")
            entries = pts_timeline.get("entries") or []
            dur_measured = (
                float(entries[-1]["timestamp_s"])
                if entries and entries[-1].get("timestamp_s")
                else duration_s
            )

            display_name = (
                f"{recorder.name} · {channel.name if channel else 'Channel'} "
                f"({task.start_time_utc.strftime('%Y-%m-%d %H:%M:%S')} UTC)"
            )
            media_source = resolve_or_create_media_source(
                db,
                source_type=SourceType.NVR_RECORDING.value,
                display_name=display_name,
                original_path=final_path,
                original_sha256=sha256,
                width=pts_timeline.get("width"),
                height=pts_timeline.get("height"),
                duration_seconds=dur_measured,
                nominal_fps=pts_timeline.get("nominal_fps"),
                video_codec=pts_timeline.get("video_codec"),
                time_base_num=tb_num,
                time_base_den=tb_den,
                start_pts=start_pts,
                timestamp_quality=ts_quality,
                recording_started_at=task.start_time_utc,
                source_timezone=task.timezone_name,
                site_id=cam_inv.site_id if cam_inv else recorder.site_id,
                area_id=cam_inv.area_id if cam_inv else None,
                site_zone_id=cam_inv.zone_id if cam_inv else None,
                camera_inventory_id=cam_inv.id if cam_inv else None,
                created_by_id=task.created_by_id,
                metadata_json={
                    "recorder_id": recorder.id,
                    "recorder_code": recorder.code,
                    "recorder_channel_id": channel.id if channel else None,
                    "channel_id": channel.channel_id if channel else None,
                    "recording_token": src.get("recording_token"),
                    "replay_range_clock": replay_range_clock,
                    "requested_start_utc": task.start_time_utc.isoformat(),
                    "requested_end_utc": task.end_time_utc.isoformat(),
                    "requested_timezone": task.timezone_name,
                    "source_uri_sanitized": src.get("sanitized_uri"),
                },
            )
            evidence = register_evidence_asset(
                db,
                asset_type=EvidenceType.ORIGINAL_VIDEO.value,
                file_path=final_path,
                source_id=media_source.id,
                sha256=sha256,
                is_original=True,
                start_timestamp_s=0.0,
                end_timestamp_s=dur_measured,
                provenance="nvr_retrieval",
                idempotency_key=f"nvr-retrieval:{task.id}",
                created_by_id=task.created_by_id,
                metadata_json={
                    "retrieval_task_id": task.id,
                    "recorder_id": recorder.id,
                    "recording_token": src.get("recording_token"),
                },
            )

            task.state = "completed"
            task.progress = 100.0
            task.bytes_downloaded = size_bytes
            task.expected_bytes = size_bytes
            task.sha256 = sha256
            task.relative_output_key = evidence.storage_key
            task.media_source_id = media_source.id
            task.evidence_asset_id = evidence.id
            task.error_code = None
            task.error_message = None
            task.completed_at = utcnow()
            task.metadata_json = {
                **(task.metadata_json or {}),
                "timestamp_quality": ts_quality,
                "time_base_num": tb_num,
                "time_base_den": tb_den,
                "start_pts": start_pts,
                "duration_seconds": dur_measured,
            }
            db.commit()
            db.refresh(task)
            return task
        except (RecorderAdapterError, OnvifError) as exc:
            if part_path.exists():
                part_path.unlink(missing_ok=True)
            task.state = "cancelled" if exc.code == SanitizedErrorCode.CANCELLED else "failed"
            task.error_code = exc.code.value
            task.error_message = redact_secrets(
                exc.message,
                (creds.username if creds else None, creds.password if creds else None),
            )
            task.completed_at = utcnow()
            db.commit()
            db.refresh(task)
            return task
        except Exception as exc:
            if part_path.exists():
                part_path.unlink(missing_ok=True)
            task.state = "failed"
            task.error_code = SanitizedErrorCode.INTERNAL_ERROR.value
            task.error_message = redact_secrets(
                str(exc),
                (creds.username if creds else None, creds.password if creds else None),
            )[:400]
            task.completed_at = utcnow()
            db.commit()
            db.refresh(task)
            return task
        finally:
            with self._lock:
                self._cancel_events.pop(task.id, None)


recording_retrieval_manager = RecordingRetrievalManager()
