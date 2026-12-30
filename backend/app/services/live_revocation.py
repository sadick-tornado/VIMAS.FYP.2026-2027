"""Thread-safe registry for immediate revocation of active WebSocket and MJPEG streams (VIMAS-AUD-SEC-011)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
import logging
import threading
from uuid import uuid4

logger = logging.getLogger("vimas.live_revocation")


@dataclass
class LiveStreamHandle:
    """Cancellation token for one active HTTP MJPEG stream consumer."""

    stream_id: str = field(default_factory=lambda: str(uuid4()))
    user_id: str | None = None
    session_id: str | None = None
    wake_condition: threading.Condition | None = None
    wake_callback: Callable[[], None] | None = None
    cancel_event: threading.Event = field(default_factory=threading.Event)
    revoke_reason: str | None = None

    @property
    def is_cancelled(self) -> bool:
        return self.cancel_event.is_set()

    def cancel(self, *, reason: str = "revoked") -> None:
        self.revoke_reason = reason
        self.cancel_event.set()
        cond = self.wake_condition
        if cond is not None:
            try:
                with cond:
                    cond.notify_all()
            except Exception:
                logger.debug("Could not notify wake condition for stream %s", self.stream_id)
        cb = self.wake_callback
        if cb is not None:
            try:
                cb()
            except Exception:
                logger.debug("Could not invoke wake callback for stream %s", self.stream_id)


class LiveConnectionRegistry:
    """Coordinates immediate disconnect of live MJPEG consumers and WebSocket hubs."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._streams: dict[str, LiveStreamHandle] = {}
        self._ws_disconnect_user_hooks: list[Callable[[str, int, str], int]] = []
        self._ws_disconnect_session_hooks: list[Callable[[str, int, str], int]] = []

    def register_ws_hooks(
        self,
        *,
        disconnect_user: Callable[[str, int, str], int],
        disconnect_session: Callable[[str, int, str], int],
    ) -> None:
        with self._lock:
            if disconnect_user not in self._ws_disconnect_user_hooks:
                self._ws_disconnect_user_hooks.append(disconnect_user)
            if disconnect_session not in self._ws_disconnect_session_hooks:
                self._ws_disconnect_session_hooks.append(disconnect_session)

    def register_stream(
        self,
        *,
        user_id: str | None,
        session_id: str | None = None,
        wake_condition: threading.Condition | None = None,
        wake_callback: Callable[[], None] | None = None,
    ) -> LiveStreamHandle:
        handle = LiveStreamHandle(
            user_id=str(user_id) if user_id else None,
            session_id=str(session_id) if session_id else None,
            wake_condition=wake_condition,
            wake_callback=wake_callback,
        )
        with self._lock:
            self._streams[handle.stream_id] = handle
        return handle

    def unregister_stream(self, handle: LiveStreamHandle) -> None:
        with self._lock:
            self._streams.pop(handle.stream_id, None)

    def active_stream_count(self, *, user_id: str | None = None) -> int:
        with self._lock:
            if user_id is None:
                return len(self._streams)
            target = str(user_id)
            return sum(1 for h in self._streams.values() if h.user_id == target)

    def disconnect_user_streams(self, user_id: str, *, reason: str = "revoked") -> int:
        target = str(user_id)
        with self._lock:
            matched = [h for h in self._streams.values() if h.user_id == target]
        for handle in matched:
            handle.cancel(reason=reason)
        return len(matched)

    def disconnect_session_streams(self, session_id: str, *, reason: str = "logout") -> int:
        target = str(session_id)
        with self._lock:
            matched = [h for h in self._streams.values() if h.session_id == target]
        for handle in matched:
            handle.cancel(reason=reason)
        return len(matched)

    def disconnect_user(
        self,
        user_id: str,
        *,
        reason: str = "Account deactivated or session revoked",
        code: int = 4401,
    ) -> dict[str, int]:
        """Forcibly close every live WebSocket and MJPEG stream owned by ``user_id``."""
        target = str(user_id)
        streams_closed = self.disconnect_user_streams(target, reason=reason)
        ws_closed = 0
        with self._lock:
            hooks = list(self._ws_disconnect_user_hooks)
        for hook in hooks:
            try:
                ws_closed += int(hook(target, code, reason) or 0)
            except Exception:
                logger.exception("WebSocket disconnect_user hook failed for user %s", target)
        return {"websockets": ws_closed, "streams": streams_closed}

    def disconnect_session(
        self,
        session_id: str,
        *,
        reason: str = "Session revoked",
        code: int = 4401,
    ) -> dict[str, int]:
        """Forcibly close every live WebSocket and MJPEG stream bound to ``session_id``."""
        target = str(session_id)
        streams_closed = self.disconnect_session_streams(target, reason=reason)
        ws_closed = 0
        with self._lock:
            hooks = list(self._ws_disconnect_session_hooks)
        for hook in hooks:
            try:
                ws_closed += int(hook(target, code, reason) or 0)
            except Exception:
                logger.exception("WebSocket disconnect_session hook failed for session %s", target)
        return {"websockets": ws_closed, "streams": streams_closed}


live_connection_registry = LiveConnectionRegistry()
