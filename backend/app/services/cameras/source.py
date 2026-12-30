"""Camera acquisition abstractions and an optional OpenCV-backed source.

Neither OpenCV nor NumPy is imported until camera operations are requested, so
this module remains importable in environments without vision dependencies.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
import threading
from typing import Any, TypeAlias

from app.services.connectivity.security import redact_secrets


Frame: TypeAlias = Any
CameraAddress: TypeAlias = int | str


class CameraError(RuntimeError):
    """Base exception for camera acquisition failures."""


class CameraDependencyError(CameraError):
    """Raised when OpenCV is required but is not installed."""


@dataclass(frozen=True, slots=True)
class CameraConnectionResult:
    """Outcome of a real camera open-and-read connection check."""

    connected: bool
    message: str
    width: int | None = None
    height: int | None = None


class CameraSource(ABC):
    """Typed lifecycle contract for a camera, stream, or local video source.

    Implementations should make ``open`` and ``release`` idempotent and return
    ``(False, None)`` from ``read`` when no frame can be acquired.
    """

    @abstractmethod
    def open(self) -> bool:
        """Open the source and return whether it is ready for frame reads."""

    @abstractmethod
    def read(self) -> tuple[bool, Frame | None]:
        """Read one frame, returning ``(success, frame)``."""

    @abstractmethod
    def release(self) -> None:
        """Release source resources; safe to call more than once."""

    @property
    @abstractmethod
    def is_open(self) -> bool:
        """Whether the underlying source is currently open."""

    def test_connection(self) -> CameraConnectionResult:
        """Actually open and read one frame to test connectivity.

        If this method opens a previously closed source, it releases that
        temporary connection before returning. A source that was already open
        remains open. Connection failures are returned as data rather than
        allowed to interrupt callers doing health checks.
        """
        was_open = self.is_open
        try:
            if not was_open and not self.open():
                return CameraConnectionResult(False, "Could not open camera source")
            ok, frame = self.read()
            if not ok or frame is None:
                return CameraConnectionResult(False, "Source opened but no frame was received")
            height, width = _frame_dimensions(frame)
            return CameraConnectionResult(True, "Camera source opened and returned a frame", width, height)
        except Exception as exc:
            return CameraConnectionResult(
                False,
                f"Camera connection check failed: {redact_secrets(str(exc))}",
            )
        finally:
            if not was_open:
                try:
                    self.release()
                except Exception:
                    # Keep health-check cleanup best-effort; concrete release
                    # methods should suppress backend cleanup errors themselves.
                    pass


def _frame_dimensions(frame: Frame) -> tuple[int | None, int | None]:
    """Read image dimensions from array-like frames without importing NumPy."""
    shape = getattr(frame, "shape", None)
    if shape is None or len(shape) < 2:
        return None, None
    try:
        return int(shape[0]), int(shape[1])
    except (TypeError, ValueError, IndexError):
        return None, None


class OpenCVCameraSource(CameraSource):
    """OpenCV source for webcam indices, RTSP/HTTP URLs, or local video files.

    OpenCV is resolved lazily on the first operation. ``read`` does not open
    implicitly; call ``open`` first, or use ``test_connection`` to check it.
    """

    def __init__(self, address: CameraAddress, *, backend: int | None = None) -> None:
        if isinstance(address, bool) or not isinstance(address, (int, str)):
            raise TypeError("address must be an integer webcam index or a string URL/path")
        if isinstance(address, int) and address < 0:
            raise ValueError("webcam index cannot be negative")
        if isinstance(address, str) and not address.strip():
            raise ValueError("camera URL or file path cannot be empty")
        self.address = address
        self.backend = backend
        self._capture: Any | None = None
        self._lock = threading.RLock()

    @staticmethod
    def _opencv() -> Any:
        """Import OpenCV only when an operation needs it."""
        try:
            import cv2  # type: ignore[import-not-found]
        except ImportError as exc:
            raise CameraDependencyError(
                "OpenCV is required for camera acquisition; install the 'opencv-python' package"
            ) from exc
        return cv2

    def open(self) -> bool:
        """Open the configured input; repeated calls do not leak captures."""
        with self._lock:
            if self._capture is not None:
                try:
                    if self._capture.isOpened():
                        return True
                except Exception:
                    pass
                self._release_locked()

            cv2 = self._opencv()
            try:
                if self.backend is None:
                    capture = cv2.VideoCapture(self.address)
                else:
                    capture = cv2.VideoCapture(self.address, self.backend)
                if capture is None or not capture.isOpened():
                    if capture is not None:
                        capture.release()
                    self._capture = None
                    return False
                self._capture = capture
                return True
            except CameraDependencyError:
                raise
            except Exception as exc:
                self._capture = None
                safe_addr = redact_secrets(str(self.address))
                safe_err = redact_secrets(str(exc))
                raise CameraError(f"Failed to open camera source {safe_addr!r}: {safe_err}") from exc

    def read(self) -> tuple[bool, Frame | None]:
        """Read one frame from an open source; failed reads never fabricate data."""
        with self._lock:
            capture = self._capture
            if capture is None:
                return False, None
            try:
                if not capture.isOpened():
                    return False, None
                ok, frame = capture.read()
                if not ok or frame is None:
                    return False, None
                return True, frame
            except Exception:
                return False, None

    def _release_locked(self) -> None:
        capture, self._capture = self._capture, None
        if capture is not None:
            try:
                capture.release()
            except Exception:
                pass

    def release(self) -> None:
        """Release the underlying VideoCapture, safely and idempotently."""
        with self._lock:
            self._release_locked()

    @property
    def is_open(self) -> bool:
        """Return the backend's current open state, handling backend errors."""
        with self._lock:
            if self._capture is None:
                return False
            try:
                return bool(self._capture.isOpened())
            except Exception:
                return False

    def __enter__(self) -> "OpenCVCameraSource":
        """Open this source as a context manager or raise on failure."""
        if not self.open():
            safe_addr = redact_secrets(str(self.address))
            raise CameraError(f"Could not open camera source {safe_addr!r}")
        return self

    def __exit__(self, exc_type: Any, exc: Any, traceback: Any) -> None:
        """Release the source when leaving a context manager."""
        self.release()
