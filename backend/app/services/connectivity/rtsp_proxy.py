"""Ephemeral loopback RTSP/RTSPS authentication-injecting proxy (VIMAS-AUD-SEC-013).

Eliminates plaintext camera/NVR credentials from ``ffmpeg`` and ``ffprobe`` subprocess
command lines (``/proc/<pid>/cmdline``) while preserving:
- SEC-004 pinned-IP dialing (DNS cannot rebind between validation and connect),
- RFC 2617 / RFC 7616 Digest (MD5 / SHA-256, ``qop=auth`` & legacy) and Basic RTSP auth,
- TCP interleaved ``$`` RTP/RTCP binary framing,
- ``rtsps://`` TLS certificate verification / SHA-256 pinning, and
- truthful ``401 Unauthorized`` propagation when credentials are actually invalid.
"""

from __future__ import annotations

import base64
from dataclasses import dataclass, replace
import hashlib
import logging
import re
import secrets
import socket
import struct
import threading
from urllib.parse import urlsplit, urlunsplit

from app.services.connectivity.security import (
    DeviceSecretPayload,
    build_tls_context,
    redact_secrets,
    verify_peer_cert_fingerprint,
)

logger = logging.getLogger(__name__)

_MAX_HEADER_BYTES = 64 * 1024
_MAX_BODY_BYTES = 2 * 1024 * 1024
_DIGEST_PARAM_RE = re.compile(r'([A-Za-z0-9_-]+)\s*=\s*(?:"([^"]*)"|([^,\s]+))')
_SDP_CONTROL_RE = re.compile(r"(?im)^(a=control:\s*)(rtsp[s]?://\S+)(\r?)$")


def _parse_digest_params(raw_challenge: str) -> dict[str, str]:
    params: dict[str, str] = {}
    for m in _DIGEST_PARAM_RE.finditer(raw_challenge):
        key = m.group(1).strip().lower()
        val = m.group(2) if m.group(2) is not None else (m.group(3) or "")
        params[key] = val
    return params


def _hash_digest(algorithm: str, data: str) -> str:
    alg = (algorithm or "MD5").strip().upper()
    if alg in ("SHA-256", "SHA256", "SHA-256-SESS"):
        return hashlib.sha256(data.encode("utf-8")).hexdigest()
    return hashlib.md5(data.encode("utf-8")).hexdigest()


class _RtspAuthState:
    """In-memory RTSP Basic / Digest authentication state for a single proxied connection."""

    def __init__(self, credentials: DeviceSecretPayload) -> None:
        self._creds = credentials
        self._lock = threading.Lock()
        self._scheme: str | None = None
        self._realm: str = ""
        self._nonce: str = ""
        self._opaque: str | None = None
        self._qop: str | None = None
        self._algorithm: str = "MD5"
        self._nc: int = 0

    def update_from_challenges(self, www_auth_headers: list[str]) -> bool:
        """Parse ``WWW-Authenticate`` headers (preferring Digest over Basic)."""
        digest_hdr: str | None = None
        basic_hdr: str | None = None
        for hdr in www_auth_headers:
            stripped = hdr.strip()
            low = stripped.lower()
            if low.startswith("digest ") and digest_hdr is None:
                digest_hdr = stripped[7:].strip()
            elif low.startswith("basic") and basic_hdr is None:
                basic_hdr = stripped[5:].strip()

        with self._lock:
            if digest_hdr is not None:
                params = _parse_digest_params(digest_hdr)
                if "nonce" not in params:
                    return False
                self._scheme = "digest"
                self._realm = params.get("realm", "")
                self._nonce = params.get("nonce", "")
                self._opaque = params.get("opaque")
                self._algorithm = params.get("algorithm", "MD5")
                raw_qop = params.get("qop", "")
                qop_tokens = [tok.strip().lower() for tok in raw_qop.split(",") if tok.strip()]
                self._qop = "auth" if "auth" in qop_tokens else (qop_tokens[0] if qop_tokens else None)
                self._nc = 0
                return True
            if basic_hdr is not None:
                self._scheme = "basic"
                return True
            return False

    def build_header(self, method: str, uri: str) -> str | None:
        with self._lock:
            if self._scheme is None:
                return None
            user = self._creds.username or ""
            pwd = self._creds.password or ""
            if self._scheme == "basic":
                token = base64.b64encode(f"{user}:{pwd}".encode("utf-8")).decode("ascii")
                return f"Basic {token}"
            if self._scheme == "digest":
                ha1 = _hash_digest(self._algorithm, f"{user}:{self._realm}:{pwd}")
                ha2 = _hash_digest(self._algorithm, f"{method}:{uri}")
                parts = [
                    f'username="{user}"',
                    f'realm="{self._realm}"',
                    f'nonce="{self._nonce}"',
                    f'uri="{uri}"',
                ]
                if self._qop:
                    self._nc += 1
                    nc_hex = f"{self._nc:08x}"
                    cnonce = secrets.token_hex(8)
                    resp = _hash_digest(
                        self._algorithm,
                        f"{ha1}:{self._nonce}:{nc_hex}:{cnonce}:{self._qop}:{ha2}",
                    )
                    parts.extend(
                        [
                            f"qop={self._qop}",
                            f"nc={nc_hex}",
                            f'cnonce="{cnonce}"',
                            f'response="{resp}"',
                        ]
                    )
                else:
                    resp = _hash_digest(self._algorithm, f"{ha1}:{self._nonce}:{ha2}")
                    parts.append(f'response="{resp}"')
                if self._algorithm and self._algorithm.upper() != "MD5":
                    parts.append(f"algorithm={self._algorithm}")
                if self._opaque is not None:
                    parts.append(f'opaque="{self._opaque}"')
                return "Digest " + ", ".join(parts)
            return None


class _BufferedSocket:
    """Exact-boundary buffered reader for multiplexed RTSP messages & ``$`` RTP packets."""

    def __init__(self, sock: socket.socket) -> None:
        self.sock = sock
        self._buf = bytearray()

    def _fill(self) -> bool:
        chunk = self.sock.recv(16384)
        if not chunk:
            return False
        self._buf.extend(chunk)
        return True

    def peek_byte(self) -> bytes:
        while not self._buf:
            if not self._fill():
                return b""
        return bytes(self._buf[:1])

    def read_exact(self, n: int) -> bytes:
        while len(self._buf) < n:
            if not self._fill():
                raise EOFError("Unexpected EOF while reading framed stream data.")
        data = bytes(self._buf[:n])
        del self._buf[:n]
        return data

    def read_interleaved_packet(self) -> bytes:
        hdr = self.read_exact(4)
        if hdr[0:1] != b"$":
            raise ValueError("Expected interleaved '$' marker.")
        length = struct.unpack("!H", hdr[2:4])[0]
        payload = self.read_exact(length) if length > 0 else b""
        return hdr + payload

    def read_rtsp_message(self) -> tuple[str, list[tuple[str, str]], bytes]:
        while True:
            idx = self._buf.find(b"\r\n\r\n")
            if idx >= 0:
                raw_head = bytes(self._buf[:idx])
                del self._buf[: idx + 4]
                break
            if len(self._buf) > _MAX_HEADER_BYTES:
                raise ValueError("RTSP header exceeded safety limit.")
            if not self._fill():
                raise EOFError("Connection closed before completing RTSP headers.")

        lines = raw_head.decode("iso-8859-1", errors="replace").split("\r\n")
        start_line = lines[0] if lines else ""
        headers: list[tuple[str, str]] = []
        content_length = 0
        for line in lines[1:]:
            if not line:
                continue
            if ":" in line:
                k, v = line.split(":", 1)
                key = k.strip()
                val = v.strip()
                headers.append((key, val))
                if key.lower() == "content-length":
                    try:
                        content_length = max(0, int(val))
                    except ValueError:
                        content_length = 0
        if content_length > _MAX_BODY_BYTES:
            raise ValueError("RTSP body exceeded safety limit.")
        body = self.read_exact(content_length) if content_length > 0 else b""
        return start_line, headers, body


@dataclass
class _PendingRequest:
    client_cseq: str
    method: str
    upstream_uri: str
    version: str
    filtered_headers: list[tuple[str, str]]
    body: bytes
    auth_retried: bool = False


def _serialize_rtsp_message(
    start_line: str,
    headers: list[tuple[str, str]],
    body: bytes,
) -> bytes:
    lines = [start_line]
    has_content_len = False
    for k, v in headers:
        if k.lower() == "content-length":
            has_content_len = True
            lines.append(f"Content-Length: {len(body)}")
        else:
            lines.append(f"{k}: {v}")
    if body and not has_content_len:
        lines.append(f"Content-Length: {len(body)}")
    head = ("\r\n".join(lines) + "\r\n\r\n").encode("iso-8859-1", errors="replace")
    return head + body


def _format_host_for_uri(host: str) -> str:
    return f"[{host}]" if ":" in host and not host.startswith("[") else host


class LoopbackRtspAuthProxy:
    """Ephemeral ``127.0.0.1`` RTSP/RTSPS proxy injecting credentials strictly in backend memory."""

    def __init__(
        self,
        *,
        upstream_scheme: str,
        dial_host: str,
        upstream_port: int,
        upstream_path: str | None,
        credentials: DeviceSecretPayload | None = None,
        uri_host: str | None = None,
        connect_timeout: float = 10.0,
        tls_verify: bool = True,
        trusted_cert_sha256: str | None = None,
        max_connections: int = 16,
        replay_range_clock: str | None = None,
        onvif_replay: bool = False,
    ) -> None:
        self.upstream_scheme = (upstream_scheme or "rtsp").lower()
        self.dial_host = dial_host
        self.uri_host = uri_host or dial_host
        self.upstream_port = int(upstream_port)
        raw_path = upstream_path or "/"
        self.upstream_path = raw_path if raw_path.startswith("/") else f"/{raw_path}"
        self._credentials = credentials
        self._extra_secrets = (
            (credentials.username, credentials.password)
            if credentials is not None
            else (None, None)
        )
        self.connect_timeout = float(connect_timeout)
        self.tls_verify = bool(tls_verify)
        self.trusted_cert_sha256 = trusted_cert_sha256
        self.max_connections = max(1, int(max_connections))
        self.replay_range_clock = (replay_range_clock or "").strip() or None
        self.onvif_replay = bool(onvif_replay or self.replay_range_clock)

        self._session_token = secrets.token_urlsafe(18)
        self._token_prefix = f"/{self._session_token}"
        self._stop_event = threading.Event()
        self._lock = threading.Lock()
        self._server_sock: socket.socket | None = None
        self._active_sockets: set[socket.socket] = set()
        self._threads: list[threading.Thread] = []
        self._accepted_count = 0
        self.port: int = 0
        self.last_upstream_error: str | None = None

    @property
    def local_uri(self) -> str:
        if not self.port:
            raise RuntimeError("LoopbackRtspAuthProxy must be started before reading local_uri.")
        return f"rtsp://127.0.0.1:{self.port}{self._token_prefix}{self.upstream_path}"

    def _upstream_base_uri(self, path_and_query: str) -> str:
        norm = path_and_query if path_and_query.startswith("/") else f"/{path_and_query}"
        host_fmt = _format_host_for_uri(self.uri_host)
        return f"{self.upstream_scheme}://{host_fmt}:{self.upstream_port}{norm}"

    def _proxy_base_uri(self, path_and_query: str) -> str:
        norm = path_and_query if path_and_query.startswith("/") else f"/{path_and_query}"
        return f"rtsp://127.0.0.1:{self.port}{self._token_prefix}{norm}"

    def _rewrite_client_uri_to_upstream(self, raw_uri: str) -> str | None:
        """Validate ephemeral proxy session token and map client URI -> upstream URI."""
        if raw_uri == "*":
            return "*"
        parsed = urlsplit(raw_uri)
        path = parsed.path or "/"
        if path == self._token_prefix:
            rest_path = "/"
        elif path.startswith(self._token_prefix + "/"):
            rest_path = path[len(self._token_prefix) :]
        else:
            return None
        if parsed.query:
            rest_path = f"{rest_path}?{parsed.query}"
        return self._upstream_base_uri(rest_path)

    def _rewrite_upstream_uri_to_proxy(self, raw_uri: str) -> str:
        """Map an upstream ``rtsp(s)://...`` URL in headers/SDP back through this loopback proxy."""
        try:
            parsed = urlsplit(raw_uri.strip())
        except ValueError:
            return redact_secrets(raw_uri, self._extra_secrets)
        if (parsed.scheme or "").lower() not in ("rtsp", "rtsps"):
            return redact_secrets(raw_uri, self._extra_secrets)
        path = parsed.path or "/"
        if parsed.query:
            path = f"{path}?{parsed.query}"
        # Strip any accidental double token prefix
        if path.startswith(self._token_prefix + "/"):
            path = path[len(self._token_prefix) :]
        return self._proxy_base_uri(path)

    def start(self) -> "LoopbackRtspAuthProxy":
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind(("127.0.0.1", 0))
        srv.listen(8)
        srv.settimeout(0.25)
        self._server_sock = srv
        self.port = int(srv.getsockname()[1])
        t = threading.Thread(
            target=self._accept_loop,
            name=f"vimas-rtsp-proxy-{self.port}",
            daemon=True,
        )
        self._threads.append(t)
        t.start()
        return self

    def close(self) -> None:
        self._stop_event.set()
        srv = self._server_sock
        self._server_sock = None
        if srv is not None:
            try:
                srv.close()
            except OSError:
                pass
        with self._lock:
            sockets = list(self._active_sockets)
            self._active_sockets.clear()
        for s in sockets:
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                s.close()
            except OSError:
                pass
        for t in list(self._threads):
            if t.is_alive() and t is not threading.current_thread():
                t.join(timeout=1.0)
        self._threads.clear()

    def __enter__(self) -> "LoopbackRtspAuthProxy":
        return self.start()

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def _track_socket(self, sock: socket.socket) -> None:
        with self._lock:
            self._active_sockets.add(sock)

    def _untrack_socket(self, sock: socket.socket) -> None:
        with self._lock:
            self._active_sockets.discard(sock)
        try:
            sock.close()
        except OSError:
            pass

    def _accept_loop(self) -> None:
        while not self._stop_event.is_set():
            srv = self._server_sock
            if srv is None:
                break
            try:
                client_sock, peer = srv.accept()
            except socket.timeout:
                continue
            except OSError:
                break

            peer_ip = peer[0] if peer else ""
            with self._lock:
                over_limit = self._accepted_count >= self.max_connections
                if not over_limit and peer_ip == "127.0.0.1":
                    self._accepted_count += 1
                    self._active_sockets.add(client_sock)
                else:
                    over_limit = True
            if over_limit:
                try:
                    client_sock.close()
                except OSError:
                    pass
                continue

            handler = threading.Thread(
                target=self._handle_client,
                args=(client_sock,),
                name=f"vimas-rtsp-conn-{self.port}",
                daemon=True,
            )
            self._threads.append(handler)
            handler.start()

    def _open_upstream(self) -> socket.socket:
        raw_sock = socket.create_connection(
            (self.dial_host, self.upstream_port),
            timeout=self.connect_timeout,
        )
        if self.upstream_scheme == "rtsps":
            ctx = build_tls_context(
                tls_verify=self.tls_verify,
                trusted_cert_sha256=self.trusted_cert_sha256,
            )
            tls_sock = ctx.wrap_socket(raw_sock, server_hostname=self.uri_host)
            if self.trusted_cert_sha256:
                verify_peer_cert_fingerprint(
                    tls_sock.getpeercert(binary_form=True),
                    self.trusted_cert_sha256,
                )
            tls_sock.settimeout(None)
            return tls_sock
        raw_sock.settimeout(None)
        return raw_sock

    def _handle_client(self, client_sock: socket.socket) -> None:
        upstream_sock: socket.socket | None = None
        try:
            try:
                upstream_sock = self._open_upstream()
            except Exception as exc:
                self.last_upstream_error = redact_secrets(str(exc), self._extra_secrets)
                return
            self._track_socket(upstream_sock)

            client_buf = _BufferedSocket(client_sock)
            upstream_buf = _BufferedSocket(upstream_sock)
            auth_state = _RtspAuthState(self._credentials) if self._credentials is not None else None
            upstream_send_lock = threading.Lock()
            cseq_lock = threading.Lock()
            upstream_cseq = 0
            pending: dict[int, _PendingRequest] = {}
            conn_done = threading.Event()

            def send_request_upstream(req: _PendingRequest, *, auth_header: str | None) -> int:
                nonlocal upstream_cseq
                with cseq_lock:
                    upstream_cseq += 1
                    my_cseq = upstream_cseq
                    pending[my_cseq] = req
                hdrs = [("CSeq", str(my_cseq))]
                hdrs.extend(req.filtered_headers)
                if auth_header:
                    hdrs.append(("Authorization", auth_header))
                wire = _serialize_rtsp_message(
                    f"{req.method} {req.upstream_uri} {req.version}",
                    hdrs,
                    req.body,
                )
                with upstream_send_lock:
                    upstream_sock.sendall(wire)
                return my_cseq

            def upstream_to_client() -> None:
                try:
                    while not self._stop_event.is_set() and not conn_done.is_set():
                        first = upstream_buf.peek_byte()
                        if not first:
                            break
                        if first == b"$":
                            pkt = upstream_buf.read_interleaved_packet()
                            client_sock.sendall(pkt)
                            continue
                        start_line, headers, body = upstream_buf.read_rtsp_message()
                        parts = start_line.split(" ", 2)
                        status_code = 0
                        if len(parts) >= 2:
                            try:
                                status_code = int(parts[1])
                            except ValueError:
                                status_code = 0

                        up_cseq_val: int | None = None
                        www_auths: list[str] = []
                        content_type = ""
                        for k, v in headers:
                            kl = k.lower()
                            if kl == "cseq":
                                try:
                                    up_cseq_val = int(v.strip())
                                except ValueError:
                                    up_cseq_val = None
                            elif kl == "www-authenticate":
                                www_auths.append(v)
                            elif kl == "content-type":
                                content_type = v.lower()

                        req: _PendingRequest | None = None
                        if up_cseq_val is not None:
                            with cseq_lock:
                                req = pending.pop(up_cseq_val, None)

                        # Transparently satisfy 401 Digest/Basic challenge in backend memory
                        if (
                            status_code == 401
                            and www_auths
                            and auth_state is not None
                            and req is not None
                            and not req.auth_retried
                        ):
                            if auth_state.update_from_challenges(www_auths):
                                auth_hdr = auth_state.build_header(req.method, req.upstream_uri)
                                if auth_hdr:
                                    retried = replace(req, auth_retried=True)
                                    send_request_upstream(retried, auth_header=auth_hdr)
                                    continue

                        # Rewrite SDP absolute control URLs so SETUP returns via this proxy
                        out_body = body
                        if "application/sdp" in content_type and body:
                            sdp_text = body.decode("iso-8859-1", errors="replace")
                            sdp_rewritten = _SDP_CONTROL_RE.sub(
                                lambda m: f"{m.group(1)}{self._rewrite_upstream_uri_to_proxy(m.group(2))}{m.group(3)}",
                                sdp_text,
                            )
                            out_body = sdp_rewritten.encode("iso-8859-1", errors="replace")

                        out_headers: list[tuple[str, str]] = []
                        for k, v in headers:
                            kl = k.lower()
                            if kl == "cseq" and req is not None:
                                out_headers.append((k, req.client_cseq))
                            elif kl in ("content-base", "location"):
                                out_headers.append((k, self._rewrite_upstream_uri_to_proxy(v)))
                            elif kl == "www-authenticate" and status_code == 401:
                                out_headers.append((k, redact_secrets(v, self._extra_secrets)))
                            else:
                                out_headers.append((k, v))

                        client_sock.sendall(_serialize_rtsp_message(start_line, out_headers, out_body))
                except (EOFError, OSError, ValueError):
                    pass
                finally:
                    conn_done.set()
                    try:
                        client_sock.shutdown(socket.SHUT_RDWR)
                    except OSError:
                        pass

            u2c = threading.Thread(
                target=upstream_to_client,
                name=f"vimas-rtsp-u2c-{self.port}",
                daemon=True,
            )
            u2c.start()

            try:
                while not self._stop_event.is_set() and not conn_done.is_set():
                    first = client_buf.peek_byte()
                    if not first:
                        break
                    if first == b"$":
                        pkt = client_buf.read_interleaved_packet()
                        with upstream_send_lock:
                            upstream_sock.sendall(pkt)
                        continue
                    start_line, headers, body = client_buf.read_rtsp_message()
                    parts = start_line.split(" ", 2)
                    if len(parts) != 3:
                        break
                    method, req_uri, version = parts

                    client_cseq = "1"
                    method_upper = method.upper()
                    filtered_headers: list[tuple[str, str]] = []
                    has_require_replay = False
                    has_rate_control = False
                    for k, v in headers:
                        kl = k.lower()
                        if kl == "cseq":
                            client_cseq = v.strip()
                        elif kl == "authorization":
                            continue
                        elif kl == "range" and method_upper == "PLAY" and self.replay_range_clock:
                            # Replace client default NPT range with exact ONVIF Profile G UTC clock range
                            continue
                        else:
                            if kl == "require" and "onvif-replay" in v.lower():
                                has_require_replay = True
                            if kl == "rate-control":
                                has_rate_control = True
                            filtered_headers.append((k, v))

                    if self.onvif_replay and method_upper in ("SETUP", "PLAY") and not has_require_replay:
                        filtered_headers.append(("Require", "onvif-replay"))
                    if self.replay_range_clock and method_upper == "PLAY":
                        filtered_headers.append(("Range", self.replay_range_clock))
                        if not has_rate_control:
                            filtered_headers.append(("Rate-Control", "no"))

                    upstream_uri = self._rewrite_client_uri_to_upstream(req_uri)
                    if upstream_uri is None:
                        deny = (
                            f"RTSP/1.0 403 Forbidden\r\nCSeq: {client_cseq}\r\n\r\n"
                        ).encode("ascii")
                        client_sock.sendall(deny)
                        break

                    req = _PendingRequest(
                        client_cseq=client_cseq,
                        method=method,
                        upstream_uri=upstream_uri,
                        version=version,
                        filtered_headers=filtered_headers,
                        body=body,
                        auth_retried=False,
                    )
                    auth_hdr = auth_state.build_header(method, upstream_uri) if auth_state is not None else None
                    send_request_upstream(req, auth_header=auth_hdr)
            except (EOFError, OSError, ValueError):
                pass
            finally:
                conn_done.set()
                try:
                    upstream_sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                u2c.join(timeout=1.0)
        finally:
            if upstream_sock is not None:
                self._untrack_socket(upstream_sock)
            self._untrack_socket(client_sock)
