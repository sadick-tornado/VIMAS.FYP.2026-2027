"""Bounded worker threads for continuous camera capture."""

from __future__ import annotations

from concurrent.futures import Future, ThreadPoolExecutor, TimeoutError as FutureTimeoutError
import queue
import threading
import time
from typing import Callable

from .source import CameraError, CameraSource, Frame

FrameCallback = Callable[[Frame], None]


class CameraWorkerError(RuntimeError):
    """Raised when camera worker capacity is exhausted or state is invalid."""


class CameraWorker:
    """One managed capture loop with bounded latest-frame buffering.

    A worker owns its source while running and always releases it on shutdown.
    Frames are delivered to an optional callback and made available via
    ``get_latest_frame``; at most one unconsumed frame is retained.
    """

    def __init__(self, source: CameraSource, callback: FrameCallback | None = None,
                 *, read_failure_limit: int = 5, retry_delay: float = 0.05) -> None:
        if read_failure_limit < 1:
            raise ValueError("read_failure_limit must be at least 1")
        if retry_delay < 0:
            raise ValueError("retry_delay cannot be negative")
        self.source = source
        self.callback = callback
        self.read_failure_limit = read_failure_limit
        self.retry_delay = retry_delay
        self._stop_event = threading.Event()
        self._frames: queue.Queue[Frame] = queue.Queue(maxsize=1)
        self._future: Future[None] | None = None
        self._last_error: Exception | None = None
        self._started = False
        self._lock = threading.Lock()

    @property
    def last_error(self) -> Exception | None:
        """Most recent fatal capture or callback exception, if any."""
        return self._last_error

    @property
    def is_running(self) -> bool:
        """Whether the submitted worker task is still active."""
        future = self._future
        return future is not None and not future.done()

    def stop(self) -> None:
        """Request prompt worker shutdown; safe to call repeatedly."""
        self._stop_event.set()

    def get_latest_frame(self, timeout: float | None = None) -> Frame:
        """Return the newest queued frame, discarding stale frames on publish."""
        return self._frames.get(timeout=timeout)

    def _publish(self, frame: Frame) -> None:
        try:
            self._frames.put_nowait(frame)
        except queue.Full:
            try:
                self._frames.get_nowait()
            except queue.Empty:
                pass
            try:
                self._frames.put_nowait(frame)
            except queue.Full:
                # A concurrent consumer/publisher won the race; dropping this
                # frame is preferable to blocking capture or growing memory.
                pass

    def _run(self) -> None:
        failures = 0
        try:
            if not self.source.open():
                raise CameraError("Camera worker could not open its source")
            while not self._stop_event.is_set():
                ok, frame = self.source.read()
                if not ok or frame is None:
                    failures += 1
                    if failures >= self.read_failure_limit:
                        raise CameraError(
                            f"Camera worker stopped after {failures} consecutive frame read failures"
                        )
                    self._stop_event.wait(self.retry_delay)
                    continue
                failures = 0
                self._publish(frame)
                if self.callback is not None:
                    self.callback(frame)
        except Exception as exc:
            self._last_error = exc
            self._stop_event.set()
        finally:
            try:
                self.source.release()
            except Exception as exc:
                if self._last_error is None:
                    self._last_error = exc

    def _submit(self, executor: ThreadPoolExecutor) -> Future[None]:
        with self._lock:
            if self._started:
                raise CameraWorkerError("This worker has already been started")
            self._started = True
            self._future = executor.submit(self._run)
            return self._future


class CameraWorkerPool:
    """Manage a fixed maximum number of camera capture threads.

    The pool rejects starts when full instead of silently accumulating queued
    workers. Call ``shutdown`` to signal all streams and wait for their cleanup.
    """

    def __init__(self, max_workers: int = 4, *, thread_name_prefix: str = "camera") -> None:
        if max_workers < 1:
            raise ValueError("max_workers must be at least 1")
        self.max_workers = max_workers
        self._executor = ThreadPoolExecutor(
            max_workers=max_workers, thread_name_prefix=thread_name_prefix
        )
        self._workers: set[CameraWorker] = set()
        self._lock = threading.Lock()
        self._closed = False

    @property
    def active_count(self) -> int:
        """Number of currently running managed camera workers."""
        with self._lock:
            done = {worker for worker in self._workers if not worker.is_running}
            self._workers.difference_update(done)
            return len(self._workers)

    def start(self, source: CameraSource, callback: FrameCallback | None = None,
              *, read_failure_limit: int = 5, retry_delay: float = 0.05) -> CameraWorker:
        """Start capture for a source or raise if the bounded pool is full."""
        worker = CameraWorker(
            source, callback, read_failure_limit=read_failure_limit,
            retry_delay=retry_delay,
        )
        with self._lock:
            if self._closed:
                raise CameraWorkerError("Camera worker pool has been shut down")
            self._workers = {item for item in self._workers if item.is_running}
            if len(self._workers) >= self.max_workers:
                raise CameraWorkerError(
                    f"Camera worker limit reached ({self.max_workers})"
                )
            self._workers.add(worker)
            try:
                worker._submit(self._executor)
            except Exception:
                self._workers.discard(worker)
                raise
        return worker

    def stop_all(self, *, wait: bool = True, timeout: float | None = None) -> None:
        """Signal all workers to stop; optionally wait up to ``timeout`` seconds."""
        with self._lock:
            workers = list(self._workers)
        for worker in workers:
            worker.stop()
        if wait:
            deadline = None if timeout is None else time.monotonic() + timeout
            for worker in workers:
                future = worker._future
                if future is None:
                    continue
                remaining = None if deadline is None else max(0.0, deadline - time.monotonic())
                try:
                    future.result(timeout=remaining)
                except FutureTimeoutError:
                    break
                except Exception:
                    # The worker captures runtime errors in last_error; retain
                    # cleanup of other workers even if an executor task fails.
                    pass

    def shutdown(self, *, wait: bool = True, timeout: float | None = None) -> None:
        """Stop managed streams and permanently close this pool."""
        with self._lock:
            if self._closed:
                return
            self._closed = True
        self.stop_all(wait=wait, timeout=timeout)
        # With a bounded wait, do not block indefinitely on an uninterruptible
        # backend read; Python cannot forcibly cancel a running capture thread.
        # shutdown(wait=False) still lets those cooperative tasks finish and
        # release their sources when the backend eventually returns.
        unfinished = any(worker.is_running for worker in self._workers)
        executor_wait = wait and (timeout is None or not unfinished)
        self._executor.shutdown(wait=executor_wait, cancel_futures=True)

    def __enter__(self) -> "CameraWorkerPool":
        """Return the pool for use as a context manager."""
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        """Shut down all workers when leaving a context manager."""
        self.shutdown()
