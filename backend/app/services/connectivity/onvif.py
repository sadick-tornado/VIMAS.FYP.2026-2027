"""Standards-compliant ONVIF WS-Discovery and SOAP 1.2 client (Device, Media, PTZ, Profile G).

Security & honesty guarantees:
- Strictly rejects XML DTD / ENTITY declarations (XXE defense).
- Validates all service XAddrs against the configured device host (SSRF defense).
- Never logs or returns WS-Security credentials or raw authenticated SOAP XML.
- Explicitly distinguishes device-advertised ONVIF profile strings
  (``profile_reported_by_device``) from authoritative ONVIF conformance verification.
"""

from __future__ import annotations

import base64
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import hashlib
import http.client
import ipaddress
import logging
import os
import re
import socket
import threading
import time
from typing import Callable
from urllib.parse import unquote, urlsplit
from uuid import uuid4
import xml.etree.ElementTree as ET
from defusedxml import DefusedXmlException, ElementTree as DefusedET

from app.core.config import settings
from app.services.connectivity.security import (
    ConnectivitySecurityError,
    DeviceSecretPayload,
    build_tls_context,
    mask_serial,
    redact_secrets,
    strip_userinfo_from_uri,
    PinnedHTTPConnection,
    PinnedHTTPSConnection,
    resolve_device_target,
    validate_device_host,
    validate_discovery_scope,
    validate_onvif_service_url,
    validate_port,
    verify_peer_cert_fingerprint,
)
from app.services.connectivity.state_machine import (
    CapabilityEvidenceLevel,
    SanitizedErrorCode,
)

WS_DISCOVERY_MULTICAST = "239.255.255.250"
WS_DISCOVERY_PORT = 3702

NS_SOAP = "http://www.w3.org/2003/05/soap-envelope"
NS_TDS = "http://www.onvif.org/ver10/device/wsdl"
NS_TRT = "http://www.onvif.org/ver10/media/wsdl"
NS_TR2 = "http://www.onvif.org/ver20/media/wsdl"
NS_TPTZ = "http://www.onvif.org/ver20/ptz/wsdl"
NS_TSE = "http://www.onvif.org/ver10/search/wsdl"
NS_TRP = "http://www.onvif.org/ver10/replay/wsdl"
NS_TRC = "http://www.onvif.org/ver10/recording/wsdl"
NS_TT = "http://www.onvif.org/ver10/schema"

_DTD_OR_ENTITY_RE = re.compile(rb"<!\s*(?:DOCTYPE|ENTITY)\b", re.IGNORECASE)
_XML_ESCAPE = str.maketrans({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&apos;"})

_DISCOVERY_RATE_LOCK = threading.Lock()
_LAST_DISCOVERY_AT: float = 0.0

logger = logging.getLogger(__name__)


def _parse_iso_utc(raw: str | None) -> datetime | None:
    if not raw or not isinstance(raw, str):
        return None
    cleaned = raw.strip()
    if not cleaned:
        return None
    if cleaned.endswith("Z") or cleaned.endswith("z"):
        cleaned = cleaned[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(cleaned)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _format_utc_iso_z(dt: datetime) -> str:
    utc_dt = dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
    return utc_dt.strftime("%Y-%m-%dT%H:%M:%SZ")


class OnvifError(RuntimeError):
    """Structured ONVIF protocol failure with sanitized error code."""

    def __init__(self, code: SanitizedErrorCode, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _xml_escape(value: str) -> str:
    return str(value).translate(_XML_ESCAPE)


def _local_name(tag: str) -> str:
    if "}" in tag:
        return tag.split("}", 1)[1]
    return tag


def _find_first(elem: ET.Element | None, *local_names: str) -> ET.Element | None:
    if elem is None:
        return None
    wanted = set(local_names)
    for node in elem.iter():
        if _local_name(node.tag) in wanted:
            return node
    return None


def _find_all(elem: ET.Element | None, *local_names: str) -> list[ET.Element]:
    if elem is None:
        return []
    wanted = set(local_names)
    return [node for node in elem.iter() if _local_name(node.tag) in wanted]


def _child_text(elem: ET.Element | None, *local_names: str) -> str | None:
    node = _find_first(elem, *local_names)
    if node is None or node.text is None:
        return None
    val = node.text.strip()
    return val or None


MAX_ONVIF_XML_BYTES = 2 * 1024 * 1024  # 2 MiB hard cap (VIMAS-AUD-SEC-016)
MAX_ONVIF_XML_DEPTH = 32


def _assert_xml_depth(root: ET.Element, *, max_depth: int = MAX_ONVIF_XML_DEPTH) -> None:
    """Iteratively enforce a maximum XML nesting depth without Python recursion limits."""
    stack: list[tuple[ET.Element, int]] = [(root, 1)]
    while stack:
        elem, depth = stack.pop()
        if depth > max_depth:
            raise OnvifError(
                SanitizedErrorCode.MALFORMED_DEVICE_RESPONSE,
                f"Rejected XML response exceeding maximum allowed nesting depth ({max_depth}).",
            )
        next_depth = depth + 1
        for child in elem:
            stack.append((child, next_depth))


def parse_xml_safe(xml_bytes: bytes) -> ET.Element:
    """Parse XML via ``defusedxml`` strictly rejecting DTD/ENTITY/XXE, oversized payloads, and deep nesting."""
    if not xml_bytes or not xml_bytes.strip():
        raise OnvifError(
            SanitizedErrorCode.MALFORMED_DEVICE_RESPONSE,
            "Device returned an empty XML/SOAP response.",
        )
    if len(xml_bytes) > MAX_ONVIF_XML_BYTES:
        raise OnvifError(
            SanitizedErrorCode.MALFORMED_DEVICE_RESPONSE,
            f"Rejected oversized XML/SOAP payload ({len(xml_bytes)} bytes > {MAX_ONVIF_XML_BYTES} byte limit).",
        )
    if _DTD_OR_ENTITY_RE.search(xml_bytes):
        raise OnvifError(
            SanitizedErrorCode.MALFORMED_DEVICE_RESPONSE,
            "Rejected XML response containing disallowed DOCTYPE or ENTITY declarations.",
        )
    try:
        root = DefusedET.fromstring(
            xml_bytes,
            forbid_dtd=True,
            forbid_entities=True,
            forbid_external=True,
        )
    except DefusedXmlException as exc:
        raise OnvifError(
            SanitizedErrorCode.MALFORMED_DEVICE_RESPONSE,
            f"Rejected unsafe XML/SOAP payload (DTD/entity/external ref forbidden): {exc}",
        ) from exc
    except ET.ParseError as exc:
        raise OnvifError(
            SanitizedErrorCode.MALFORMED_DEVICE_RESPONSE,
            f"Device returned malformed XML/SOAP payload: {exc}",
        ) from exc
    _assert_xml_depth(root, max_depth=MAX_ONVIF_XML_DEPTH)
    return root


def build_wsse_header(
    credentials: DeviceSecretPayload | None,
    *,
    clock_offset_seconds: float = 0.0,
) -> str:
    """Build an ONVIF WS-Security UsernameToken PasswordDigest SOAP Header.

    Applies optional ``clock_offset_seconds`` (device_utc - host_utc) so devices with
    drifted internal clocks validate ``wsu:Created`` and ``PasswordDigest``.
    """
    if not credentials or not credentials.username:
        return ""
    nonce_raw = os.urandom(16)
    created_dt = datetime.now(timezone.utc) + timedelta(seconds=float(clock_offset_seconds or 0.0))
    created = created_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    digest_bytes = hashlib.sha1(nonce_raw + created.encode("utf-8") + credentials.password.encode("utf-8")).digest()
    nonce_b64 = base64.b64encode(nonce_raw).decode("ascii")
    digest_b64 = base64.b64encode(digest_bytes).decode("ascii")
    return (
        "<s:Header>"
        '<wsse:Security s:mustUnderstand="1" '
        'xmlns:wsse="http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-secext-1.0.xsd" '
        'xmlns:wsu="http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-utility-1.0.xsd">'
        "<wsse:UsernameToken>"
        f"<wsse:Username>{_xml_escape(credentials.username)}</wsse:Username>"
        '<wsse:Password Type="http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-username-token-profile-1.0#PasswordDigest">'
        f"{digest_b64}</wsse:Password>"
        '<wsse:Nonce EncodingType="http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-soap-message-security-1.0#Base64Binary">'
        f"{nonce_b64}</wsse:Nonce>"
        f"<wsu:Created>{created}</wsu:Created>"
        "</wsse:UsernameToken>"
        "</wsse:Security>"
        "</s:Header>"
    )


def build_soap_envelope(
    body_xml: str,
    credentials: DeviceSecretPayload | None = None,
    *,
    clock_offset_seconds: float = 0.0,
) -> bytes:
    header_xml = build_wsse_header(credentials, clock_offset_seconds=clock_offset_seconds)
    envelope = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<s:Envelope xmlns:s="{NS_SOAP}" '
        f'xmlns:tds="{NS_TDS}" '
        f'xmlns:trt="{NS_TRT}" '
        f'xmlns:tr2="{NS_TR2}" '
        f'xmlns:tptz="{NS_TPTZ}" '
        f'xmlns:tse="{NS_TSE}" '
        f'xmlns:trp="{NS_TRP}" '
        f'xmlns:trc="{NS_TRC}" '
        f'xmlns:tt="{NS_TT}">'
        f"{header_xml}"
        f"<s:Body>{body_xml}</s:Body>"
        "</s:Envelope>"
    )
    return envelope.encode("utf-8")


# ---------------------------------------------------------------------------
# WS-Discovery (UDP 239.255.255.250:3702)
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class DiscoveredOnvifObservation:
    device_urn: str
    endpoint_address: str
    host: str
    port: int
    xaddrs: list[str]
    scopes: list[str]
    advertised_types: list[str]
    manufacturer: str | None = None
    device_model: str | None = None
    advertised_profiles: list[str] = field(default_factory=list)


def build_ws_discovery_probe(message_id: str | None = None) -> bytes:
    msg_id = message_id or f"urn:uuid:{uuid4()}"
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<e:Envelope xmlns:e="http://www.w3.org/2003/05/soap-envelope" '
        'xmlns:w="http://schemas.xmlsoap.org/ws/2004/08/addressing" '
        'xmlns:d="http://schemas.xmlsoap.org/ws/2005/04/discovery" '
        'xmlns:dn="http://www.onvif.org/ver10/network/wsdl">'
        "<e:Header>"
        f"<w:MessageID>{msg_id}</w:MessageID>"
        "<w:To>urn:schemas-xmlsoap-org:ws:2005:04:discovery</w:To>"
        "<w:Action>http://schemas.xmlsoap.org/ws/2005/04/discovery/Probe</w:Action>"
        "</e:Header>"
        "<e:Body>"
        "<d:Probe><d:Types>dn:NetworkVideoTransmitter</d:Types></d:Probe>"
        "</e:Body>"
        "</e:Envelope>"
    )
    return xml.encode("utf-8")


def parse_ws_discovery_response(
    xml_bytes: bytes,
    *,
    allow_loopback: bool | None = None,
) -> list[DiscoveredOnvifObservation]:
    """Parse WS-Discovery ProbeMatches XML safely and filter endpoints against SSRF rules."""
    root = parse_xml_safe(xml_bytes)
    matches = _find_all(root, "ProbeMatch")
    results: list[DiscoveredOnvifObservation] = []
    for match in matches:
        urn = _child_text(match, "Address") or f"urn:unknown:{uuid4()}"
        types_raw = _child_text(match, "Types") or ""
        scopes_raw = _child_text(match, "Scopes") or ""
        xaddrs_raw = _child_text(match, "XAddrs") or ""

        types = [t for t in types_raw.split() if t]
        scopes = [s for s in scopes_raw.split() if s]
        raw_xaddrs = [x for x in xaddrs_raw.split() if x]

        valid_xaddrs: list[str] = []
        primary_host: str | None = None
        primary_port = 80
        for xaddr in raw_xaddrs:
            try:
                clean_url = validate_onvif_service_url(xaddr, allow_loopback=allow_loopback)
                valid_xaddrs.append(clean_url)
                if primary_host is None:
                    parsed = urlsplit(clean_url)
                    primary_host = parsed.hostname
                    primary_port = parsed.port or (443 if parsed.scheme == "https" else 80)
            except ConnectivitySecurityError:
                continue
        if not valid_xaddrs or not primary_host:
            continue

        manufacturer: str | None = None
        model: str | None = None
        profiles: list[str] = []
        for scope in scopes:
            low = scope.lower()
            hw_marker = "onvif://www.onvif.org/hardware/"
            name_marker = "onvif://www.onvif.org/name/"
            prof_marker = "onvif://www.onvif.org/profile/"
            if hw_marker in low:
                idx = low.index(hw_marker) + len(hw_marker)
                model = unquote(scope[idx:]).strip() or model
            elif name_marker in low:
                idx = low.index(name_marker) + len(name_marker)
                name_val = unquote(scope[idx:]).strip()
                if name_val and not manufacturer:
                    manufacturer = name_val
            elif prof_marker in low:
                idx = low.index(prof_marker) + len(prof_marker)
                prof = unquote(scope[idx:]).strip()
                if prof and prof not in profiles:
                    profiles.append(prof)

        results.append(
            DiscoveredOnvifObservation(
                device_urn=urn[:200],
                endpoint_address=valid_xaddrs[0],
                host=primary_host,
                port=primary_port,
                xaddrs=valid_xaddrs,
                scopes=scopes,
                advertised_types=types,
                manufacturer=manufacturer,
                device_model=model,
                advertised_profiles=profiles,
            )
        )
    return results


def deduplicate_discoveries(items: list[DiscoveredOnvifObservation]) -> list[DiscoveredOnvifObservation]:
    seen: dict[tuple[str, str, int], DiscoveredOnvifObservation] = {}
    for item in items:
        key = (item.device_urn, item.host, item.port)
        if key not in seen:
            seen[key] = item
    return list(seen.values())


def discover_onvif_devices(
    *,
    interface_or_subnet: str = "multicast",
    timeout_seconds: float | None = None,
    allow_loopback: bool | None = None,
    enforce_rate_limit: bool = True,
    datagram_exchange: Callable[[bytes, str, str | None, float], list[bytes]] | None = None,
) -> dict:
    """Explicit, user-triggered, rate-limited ONVIF WS-Discovery.

    Never performs indiscriminate LAN port scanning.
    """
    global _LAST_DISCOVERY_AT
    scope_kind, scope_value = validate_discovery_scope(interface_or_subnet)
    timeout = min(10.0, max(0.5, float(timeout_seconds or settings.onvif_discovery_timeout_seconds)))

    if enforce_rate_limit:
        with _DISCOVERY_RATE_LOCK:
            now_m = time.monotonic()
            min_gap = float(settings.onvif_discovery_min_interval_seconds)
            if _LAST_DISCOVERY_AT and (now_m - _LAST_DISCOVERY_AT) < min_gap:
                raise OnvifError(
                    SanitizedErrorCode.RATE_LIMITED,
                    f"Discovery is rate-limited; wait {min_gap:.1f}s between discovery runs.",
                )
            _LAST_DISCOVERY_AT = now_m

    probe_bytes = build_ws_discovery_probe()
    raw_packets: list[bytes] = []

    if datagram_exchange is not None:
        raw_packets = datagram_exchange(probe_bytes, scope_kind, scope_value, timeout)
    else:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        try:
            sock.settimeout(0.4)
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
            if scope_kind == "interface_multicast" and scope_value:
                sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(scope_value))
                sock.bind((scope_value, 0))
            if scope_kind == "subnet" and scope_value:
                net = ipaddress.IPv4Network(scope_value, strict=False)
                for host_ip in net.hosts():
                    try:
                        sock.sendto(probe_bytes, (str(host_ip), WS_DISCOVERY_PORT))
                    except OSError:
                        continue
            else:
                sock.sendto(probe_bytes, (WS_DISCOVERY_MULTICAST, WS_DISCOVERY_PORT))

            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                try:
                    data, _ = sock.recvfrom(65535)
                    if data:
                        raw_packets.append(data)
                except socket.timeout:
                    continue
                except OSError:
                    break
        finally:
            sock.close()

    parsed_all: list[DiscoveredOnvifObservation] = []
    for pkt in raw_packets:
        try:
            parsed_all.extend(parse_ws_discovery_response(pkt, allow_loopback=allow_loopback))
        except OnvifError:
            continue

    deduped = deduplicate_discoveries(parsed_all)
    return {
        "scope_kind": scope_kind,
        "scope_value": scope_value or "multicast",
        "timeout_seconds": timeout,
        "raw_response_count": len(raw_packets),
        "devices": deduped,
    }


# ---------------------------------------------------------------------------
# ONVIF SOAP 1.2 Client
# ---------------------------------------------------------------------------

SoapTransportFn = Callable[[str, bytes, dict[str, str], float], tuple[int, bytes]]


class OnvifClient:
    """Standards-compliant ONVIF SOAP 1.2 client with SSRF, XXE, and TLS fingerprint protection."""

    def __init__(
        self,
        *,
        host: str,
        port: int = 80,
        use_tls: bool = False,
        endpoint_path: str | None = "/onvif/device_service",
        credentials: DeviceSecretPayload | None = None,
        tls_verify: bool = True,
        trusted_cert_sha256: str | None = None,
        timeout_seconds: float | None = None,
        allow_loopback: bool | None = None,
        transport_fn: SoapTransportFn | None = None,
    ) -> None:
        self.host, self.is_loopback = validate_device_host(host, allow_loopback=allow_loopback)
        self.port = validate_port(port, label="ONVIF port")
        self.use_tls = bool(use_tls)
        self.tls_verify = bool(tls_verify)
        self.trusted_cert_sha256 = trusted_cert_sha256
        self.timeout = float(timeout_seconds or settings.stream_connect_timeout_seconds)
        self.allow_loopback = allow_loopback
        self._credentials = credentials
        self._transport_fn = transport_fn
        self._clock_offset_seconds: float = 0.0
        self._clock_synced: bool = False
        scheme = "https" if self.use_tls else "http"
        path = endpoint_path or "/onvif/device_service"
        if not path.startswith("/"):
            path = "/" + path
        formatted_host = f"[{self.host}]" if ":" in self.host else self.host
        self.device_service_url = validate_onvif_service_url(
            f"{scheme}://{formatted_host}:{self.port}{path}",
            expected_host=self.host,
            allow_loopback=allow_loopback,
        )

    def _default_transport(self, url: str, body: bytes, headers: dict[str, str], timeout: float) -> tuple[int, bytes]:
        parsed = urlsplit(url)
        conn_host = parsed.hostname or self.host
        conn_port = parsed.port or (443 if parsed.scheme == "https" else 80)
        path_q = parsed.path or "/"
        if parsed.query:
            path_q = f"{path_q}?{parsed.query}"

        # SEC-004: resolve + validate immediately before dialling and connect to the PINNED IP only
        # (original hostname kept for the Host header / TLS SNI); redirects are never followed.
        target = resolve_device_target(conn_host, allow_loopback=self.allow_loopback)
        pinned_ip = target.pinned_ip or conn_host
        conn: http.client.HTTPConnection
        if parsed.scheme == "https":
            ctx = build_tls_context(
                tls_verify=self.tls_verify,
                trusted_cert_sha256=self.trusted_cert_sha256,
            )
            conn = PinnedHTTPSConnection(conn_host, conn_port, pinned_ip=pinned_ip, timeout=timeout, context=ctx)
        else:
            conn = PinnedHTTPConnection(conn_host, conn_port, pinned_ip=pinned_ip, timeout=timeout)

        try:
            conn.connect()
            if parsed.scheme == "https" and self.trusted_cert_sha256:
                der = conn.sock.getpeercert(binary_form=True) if conn.sock else None
                verify_peer_cert_fingerprint(der, self.trusted_cert_sha256)
            conn.request("POST", path_q, body=body, headers=headers)
            resp = conn.getresponse()
            if 300 <= resp.status < 400:
                raise OnvifError(
                    SanitizedErrorCode.INVALID_ENDPOINT,
                    "ONVIF device answered with an HTTP redirect; redirects are never followed (SSRF safety).",
                )
            data = resp.read(2 * 1024 * 1024)
            return resp.status, data
        except ConnectivitySecurityError:
            raise
        except socket.timeout as exc:
            raise OnvifError(
                SanitizedErrorCode.STREAM_TIMEOUT,
                "Timed out waiting for ONVIF device SOAP response.",
            ) from exc
        except (OSError, http.client.HTTPException) as exc:
            msg = redact_secrets(
                str(exc),
                (
                    self._credentials.username if self._credentials else None,
                    self._credentials.password if self._credentials else None,
                ),
            )
            if "certificate" in msg.lower() or "ssl" in msg.lower():
                raise OnvifError(
                    SanitizedErrorCode.TLS_VERIFICATION_FAILED,
                    "ONVIF TLS certificate validation failed. Pin the device SHA-256 fingerprint explicitly to trust a local self-signed certificate.",
                ) from exc
            raise OnvifError(
                SanitizedErrorCode.DEVICE_UNREACHABLE,
                "Could not connect to ONVIF device endpoint.",
            ) from exc
        finally:
            try:
                conn.close()
            except Exception:
                pass

    def _dispatch_soap(
        self,
        safe_url: str,
        body_xml: str,
        *,
        soap_action: str | None = None,
        authenticated: bool = True,
    ) -> ET.Element:
        creds = self._credentials if authenticated else None
        payload = build_soap_envelope(
            body_xml,
            creds,
            clock_offset_seconds=self._clock_offset_seconds if authenticated else 0.0,
        )
        content_type = 'application/soap+xml; charset=utf-8'
        if soap_action:
            content_type += f'; action="{soap_action}"'
        headers = {
            "Content-Type": content_type,
            "Accept": "application/soap+xml, text/xml",
        }
        transport = self._transport_fn or self._default_transport
        status_code, resp_bytes = transport(safe_url, payload, headers, self.timeout)

        if status_code in (401, 403):
            raise OnvifError(
                SanitizedErrorCode.AUTHENTICATION_FAILED,
                "ONVIF device rejected credentials (HTTP 401/403).",
            )
        if status_code == 404:
            raise OnvifError(
                SanitizedErrorCode.ONVIF_UNSUPPORTED,
                "ONVIF service path was not found on this device (HTTP 404).",
            )

        root = parse_xml_safe(resp_bytes)
        fault = _find_first(root, "Fault")
        if fault is not None or status_code >= 400:
            reason = _child_text(fault, "Text", "faultstring") or f"SOAP fault (HTTP {status_code})"
            subcode = _child_text(fault, "Value", "faultcode") or ""
            low = f"{subcode} {reason}".lower()
            if any(tok in low for tok in ("notauthorized", "failedauthentication", "unauthorized", "invalidsecurity")):
                raise OnvifError(
                    SanitizedErrorCode.AUTHENTICATION_FAILED,
                    "ONVIF device rejected WS-Security credentials.",
                )
            if any(tok in low for tok in ("actionnotsupported", "notimplemented", "unsupported", "notsupported")):
                raise OnvifError(
                    SanitizedErrorCode.ONVIF_UNSUPPORTED,
                    f"Device reported ONVIF operation unsupported: {redact_secrets(reason)[:160]}",
                )
            if "invalidargval" in low or "noprofile" in low or "invalidtoken" in low:
                raise OnvifError(
                    SanitizedErrorCode.PROFILE_NOT_FOUND,
                    f"Device rejected profile or token argument: {redact_secrets(reason)[:160]}",
                )
            raise OnvifError(
                SanitizedErrorCode.MALFORMED_DEVICE_RESPONSE,
                f"ONVIF device returned an error: {redact_secrets(reason)[:160]}",
            )
        return root

    def call(self, service_url: str, body_xml: str, *, soap_action: str | None = None, authenticated: bool = True) -> ET.Element:
        safe_url = validate_onvif_service_url(
            service_url,
            expected_host=self.host,
            allow_loopback=self.allow_loopback,
        )
        try:
            return self._dispatch_soap(safe_url, body_xml, soap_action=soap_action, authenticated=authenticated)
        except OnvifError as exc:
            # FNC-007: Compensate for drifted device RTC clocks once before failing WS-Security auth
            if (
                exc.code == SanitizedErrorCode.AUTHENTICATION_FAILED
                and authenticated
                and self._credentials is not None
                and not self._clock_synced
            ):
                self._clock_synced = True
                try:
                    t_info = self.get_system_date_and_time()
                    offset = t_info.get("clock_offset_seconds")
                except Exception:
                    offset = None
                if offset is not None and abs(float(offset)) >= 5.0:
                    return self._dispatch_soap(
                        safe_url,
                        body_xml,
                        soap_action=soap_action,
                        authenticated=authenticated,
                    )
            raise

    # ---- Device Information & Time ----

    def get_device_information(self) -> dict:
        root = self.call(self.device_service_url, "<tds:GetDeviceInformation/>")
        return {
            "manufacturer": _child_text(root, "Manufacturer"),
            "device_model": _child_text(root, "Model"),
            "firmware_version": _child_text(root, "FirmwareVersion"),
            "serial_masked": mask_serial(_child_text(root, "SerialNumber")),
            "hardware_id": _child_text(root, "HardwareId"),
        }

    def get_system_date_and_time(self) -> dict:
        root = self.call(self.device_service_url, "<tds:GetSystemDateAndTime/>", authenticated=False)
        utc_node = _find_first(root, "UTCDateTime")
        if utc_node is None:
            return {"device_time_utc": None, "clock_offset_seconds": None}
        try:
            year = int(_child_text(utc_node, "Year") or 0)
            month = int(_child_text(utc_node, "Month") or 0)
            day = int(_child_text(utc_node, "Day") or 0)
            hour = int(_child_text(utc_node, "Hour") or 0)
            minute = int(_child_text(utc_node, "Minute") or 0)
            second = int(_child_text(utc_node, "Second") or 0)
            device_dt = datetime(year, month, day, hour, minute, second, tzinfo=timezone.utc)
            offset = round((device_dt - datetime.now(timezone.utc)).total_seconds(), 2)
            self._clock_offset_seconds = offset
            self._clock_synced = True
            return {"device_time_utc": device_dt, "clock_offset_seconds": offset}
        except (ValueError, TypeError):
            return {"device_time_utc": None, "clock_offset_seconds": None}

    def get_services_and_capabilities(self) -> dict:
        services: dict[str, str] = {"device": self.device_service_url}
        advertised_profiles: list[str] = []
        service_flags = {
            "media": False,
            "media2": False,
            "ptz": False,
            "events": False,
            "recording": False,
            "search": False,
            "replay": False,
            "analytics": False,
        }

        # Try GetServices first
        try:
            root = self.call(
                self.device_service_url,
                "<tds:GetServices><tds:IncludeCapability>true</tds:IncludeCapability></tds:GetServices>",
            )
            for svc in _find_all(root, "Service"):
                ns = (_child_text(svc, "Namespace") or "").lower()
                xaddr = _child_text(svc, "XAddr")
                if not xaddr:
                    continue
                try:
                    safe_xaddr = validate_onvif_service_url(
                        xaddr, expected_host=self.host, allow_loopback=self.allow_loopback
                    )
                except ConnectivitySecurityError:
                    continue
                if "ver10/media" in ns:
                    services["media"] = safe_xaddr
                    service_flags["media"] = True
                elif "ver20/media" in ns:
                    services["media2"] = safe_xaddr
                    service_flags["media2"] = True
                    if "Profile T (device-reported)" not in advertised_profiles:
                        advertised_profiles.append("Profile T (device-reported)")
                elif "ptz" in ns:
                    services["ptz"] = safe_xaddr
                    service_flags["ptz"] = True
                elif "events" in ns:
                    services["events"] = safe_xaddr
                    service_flags["events"] = True
                elif "recording" in ns:
                    services["recording"] = safe_xaddr
                    service_flags["recording"] = True
                elif "search" in ns:
                    services["search"] = safe_xaddr
                    service_flags["search"] = True
                elif "replay" in ns:
                    services["replay"] = safe_xaddr
                    service_flags["replay"] = True
                elif "analytics" in ns:
                    services["analytics"] = safe_xaddr
                    service_flags["analytics"] = True
        except OnvifError:
            pass

        # Fallback / supplement with GetCapabilities
        try:
            cap_root = self.call(
                self.device_service_url,
                "<tds:GetCapabilities><tds:Category>All</tds:Category></tds:GetCapabilities>",
            )
            for key, tag in (
                ("media", "Media"),
                ("ptz", "PTZ"),
                ("events", "Events"),
                ("analytics", "Analytics"),
                ("recording", "Recording"),
                ("search", "Search"),
                ("replay", "Replay"),
            ):
                node = _find_first(cap_root, tag)
                xaddr = _child_text(node, "XAddr")
                if xaddr and key not in services:
                    try:
                        services[key] = validate_onvif_service_url(
                            xaddr, expected_host=self.host, allow_loopback=self.allow_loopback
                        )
                        service_flags[key] = True
                    except ConnectivitySecurityError:
                        pass
        except OnvifError:
            if not any(service_flags.values()):
                raise

        if service_flags["recording"] or service_flags["search"] or service_flags["replay"]:
            if "Profile G (device-reported)" not in advertised_profiles:
                advertised_profiles.append("Profile G (device-reported)")
        if service_flags["analytics"]:
            if "Profile M (device-reported)" not in advertised_profiles:
                advertised_profiles.append("Profile M (device-reported)")
        if service_flags["media"] and not advertised_profiles:
            advertised_profiles.append("Profile S (device-reported)")

        return {
            "services": services,
            "service_flags": service_flags,
            "advertised_profiles": advertised_profiles,
            "conformance_verified_profiles": [],  # Never set without authoritative ONVIF DB check
        }

    # ---- Media Profiles & RTSP Stream URI ----

    def get_media_profiles(self, media_url: str, *, use_media2: bool = False) -> list[dict]:
        body = "<tr2:GetProfiles/>" if use_media2 else "<trt:GetProfiles/>"
        root = self.call(media_url, body)
        profiles: list[dict] = []
        for node in _find_all(root, "Profiles"):
            token = node.attrib.get("token")
            if not token:
                continue
            name = _child_text(node, "Name") or token
            venc = _find_first(node, "VideoEncoderConfiguration", "VideoEncoder")
            encoding = _child_text(venc, "Encoding")
            width_s = _child_text(venc, "Width")
            height_s = _child_text(venc, "Height")
            fps_s = _child_text(venc, "FrameRateLimit")
            bitrate_s = _child_text(venc, "BitrateLimit")
            ptz_cfg = _find_first(node, "PTZConfiguration")
            profiles.append(
                {
                    "token": token,
                    "name": name,
                    "encoding": encoding,
                    "width": int(width_s) if width_s and width_s.isdigit() else None,
                    "height": int(height_s) if height_s and height_s.isdigit() else None,
                    "fps": float(fps_s) if fps_s else None,
                    "bitrate_kbps": int(bitrate_s) if bitrate_s and bitrate_s.isdigit() else None,
                    "ptz_configuration_token": ptz_cfg.attrib.get("token") if ptz_cfg is not None else None,
                    "media_version": "media2" if use_media2 else "media1",
                }
            )
        return profiles

    def get_stream_uri(
        self,
        media_url: str,
        profile_token: str,
        *,
        transport: str = "TCP",
        use_media2: bool = False,
    ) -> dict:
        esc_token = _xml_escape(profile_token)
        if use_media2:
            body = (
                "<tr2:GetStreamUri>"
                "<tr2:Protocol>RTSP</tr2:Protocol>"
                f"<tr2:ProfileToken>{esc_token}</tr2:ProfileToken>"
                "</tr2:GetStreamUri>"
            )
        else:
            proto = "TCP" if str(transport).upper() != "UDP" else "UDP"
            body = (
                "<trt:GetStreamUri>"
                "<trt:StreamSetup>"
                "<tt:Stream>RTP-Unicast</tt:Stream>"
                f"<tt:Transport><tt:Protocol>{proto}</tt:Protocol></tt:Transport>"
                "</trt:StreamSetup>"
                f"<trt:ProfileToken>{esc_token}</trt:ProfileToken>"
                "</trt:GetStreamUri>"
            )
        root = self.call(media_url, body)
        raw_uri = _child_text(root, "Uri")
        if not raw_uri:
            raise OnvifError(
                SanitizedErrorCode.RTSP_UNSUPPORTED,
                "ONVIF media service did not return a stream URI for this profile.",
            )
        clean_uri = strip_userinfo_from_uri(raw_uri)
        parsed = urlsplit(clean_uri)
        if (parsed.scheme or "").lower() not in {"rtsp", "rtsps"}:
            raise OnvifError(
                SanitizedErrorCode.RTSP_UNSUPPORTED,
                f"Device returned non-RTSP stream scheme '{parsed.scheme}'.",
            )
        host, _ = validate_device_host(parsed.hostname or "", allow_loopback=self.allow_loopback)
        if host != self.host:
            raise OnvifError(
                SanitizedErrorCode.INVALID_ENDPOINT,
                "ONVIF media service returned a stream URI pointing to a different host; blocked for SSRF safety.",
            )
        path_q = parsed.path or "/"
        if parsed.query:
            path_q = f"{path_q}?{parsed.query}"
        return {
            "sanitized_uri": clean_uri,
            "scheme": parsed.scheme.lower(),
            "host": host,
            "port": parsed.port or (322 if parsed.scheme.lower() == "rtsps" else 554),
            "path": path_q,
            "profile_token": profile_token,
        }

    # ---- PTZ Capabilities & Commands ----

    def get_ptz_capabilities(self, ptz_url: str, profile_token: str | None = None) -> dict:
        nodes_root = self.call(ptz_url, "<tptz:GetNodes/>")
        nodes = []
        supports_continuous = False
        supports_relative = False
        supports_absolute = False
        supports_zoom = False
        max_presets = 0

        for node in _find_all(nodes_root, "PTZNode"):
            token = node.attrib.get("token")
            name = _child_text(node, "Name") or token
            spaces = _find_first(node, "SupportedPTZSpaces")
            c_pan = _find_first(spaces, "ContinuousPanTiltVelocitySpace") is not None
            c_zoom = _find_first(spaces, "ContinuousZoomVelocitySpace") is not None
            r_pan = _find_first(spaces, "RelativePanTiltTranslationSpace") is not None
            a_pan = _find_first(spaces, "AbsolutePanTiltPositionSpace") is not None
            a_zoom = _find_first(spaces, "AbsoluteZoomPositionSpace") is not None
            presets_s = _child_text(node, "MaximumNumberOfPresets")
            n_presets = int(presets_s) if presets_s and presets_s.isdigit() else 0

            supports_continuous = supports_continuous or c_pan
            supports_relative = supports_relative or r_pan
            supports_absolute = supports_absolute or a_pan
            supports_zoom = supports_zoom or c_zoom or a_zoom
            max_presets = max(max_presets, n_presets)
            nodes.append(
                {
                    "token": token,
                    "name": name,
                    "continuous_pan_tilt": c_pan,
                    "continuous_zoom": c_zoom,
                    "relative_pan_tilt": r_pan,
                    "absolute_pan_tilt": a_pan,
                    "max_presets": n_presets,
                }
            )

        presets: list[dict] = []
        if profile_token:
            try:
                p_root = self.call(
                    ptz_url,
                    f"<tptz:GetPresets><tptz:ProfileToken>{_xml_escape(profile_token)}</tptz:ProfileToken></tptz:GetPresets>",
                )
                for p in _find_all(p_root, "Preset"):
                    tok = p.attrib.get("token")
                    if tok:
                        presets.append({"token": tok, "name": _child_text(p, "Name") or tok})
            except OnvifError:
                pass

        return {
            "supported": bool(nodes and (supports_continuous or supports_relative or supports_absolute or presets)),
            "nodes": nodes,
            "continuous_move": supports_continuous,
            "relative_move": supports_relative,
            "absolute_move": supports_absolute,
            "zoom": supports_zoom,
            "focus": False,
            "presets_supported": max_presets > 0 or bool(presets),
            "max_presets": max_presets,
            "presets": presets,
        }

    def ptz_continuous_move(
        self,
        ptz_url: str,
        profile_token: str,
        *,
        pan: float = 0.0,
        tilt: float = 0.0,
        zoom: float = 0.0,
        timeout_seconds: float = 1.0,
    ) -> None:
        body = (
            "<tptz:ContinuousMove>"
            f"<tptz:ProfileToken>{_xml_escape(profile_token)}</tptz:ProfileToken>"
            "<tptz:Velocity>"
            f'<tt:PanTilt x="{pan:.3f}" y="{tilt:.3f}"/>'
            f'<tt:Zoom x="{zoom:.3f}"/>'
            "</tptz:Velocity>"
            f"<tptz:Timeout>PT{timeout_seconds:.1f}S</tptz:Timeout>"
            "</tptz:ContinuousMove>"
        )
        self.call(ptz_url, body)

    def ptz_relative_move(
        self,
        ptz_url: str,
        profile_token: str,
        *,
        pan: float = 0.0,
        tilt: float = 0.0,
        zoom: float = 0.0,
    ) -> None:
        body = (
            "<tptz:RelativeMove>"
            f"<tptz:ProfileToken>{_xml_escape(profile_token)}</tptz:ProfileToken>"
            "<tptz:Translation>"
            f'<tt:PanTilt x="{pan:.3f}" y="{tilt:.3f}"/>'
            f'<tt:Zoom x="{zoom:.3f}"/>'
            "</tptz:Translation>"
            "</tptz:RelativeMove>"
        )
        self.call(ptz_url, body)

    def ptz_goto_preset(self, ptz_url: str, profile_token: str, preset_token: str) -> None:
        body = (
            "<tptz:GotoPreset>"
            f"<tptz:ProfileToken>{_xml_escape(profile_token)}</tptz:ProfileToken>"
            f"<tptz:PresetToken>{_xml_escape(preset_token)}</tptz:PresetToken>"
            "</tptz:GotoPreset>"
        )
        self.call(ptz_url, body)

    def ptz_stop(self, ptz_url: str, profile_token: str, *, pan_tilt: bool = True, zoom: bool = True) -> None:
        body = (
            "<tptz:Stop>"
            f"<tptz:ProfileToken>{_xml_escape(profile_token)}</tptz:ProfileToken>"
            f"<tptz:PanTilt>{'true' if pan_tilt else 'false'}</tptz:PanTilt>"
            f"<tptz:Zoom>{'true' if zoom else 'false'}</tptz:Zoom>"
            "</tptz:Stop>"
        )
        self.call(ptz_url, body)

    # ---- Profile G Recording Search & Replay ----

    def get_recordings(self, recording_url: str) -> list[dict]:
        root = self.call(recording_url, "<trc:GetRecordings/>")
        items: list[dict] = []
        for rec in _find_all(root, "RecordingItem"):
            token = _child_text(rec, "RecordingToken")
            if not token:
                continue
            source_id = _child_text(rec, "SourceId") or token
            name = _child_text(rec, "Name") or _child_text(rec, "Content") or token
            tracks = [
                {
                    "track_token": _child_text(tr, "TrackToken"),
                    "track_type": _child_text(tr, "TrackType"),
                }
                for tr in _find_all(rec, "Track")
            ]
            items.append({"recording_token": token, "source_id": source_id, "name": name, "tracks": tracks})
        return items

    def end_search(self, search_url: str, search_token: str) -> str | None:
        """Terminate an ONVIF Profile G search session so the recorder releases its SearchToken."""
        body = (
            "<tse:EndSearch>"
            f"<tse:SearchToken>{_xml_escape(search_token)}</tse:SearchToken>"
            "</tse:EndSearch>"
        )
        root = self.call(search_url, body)
        return _child_text(root, "Endpoint", "EndPoint")

    @staticmethod
    def _build_search_scope_xml(recording_token: str | None) -> str:
        inner: list[str] = []
        if recording_token:
            esc = _xml_escape(recording_token)
            inner.append(f"<tt:IncludedSources><tt:Token>{esc}</tt:Token></tt:IncludedSources>")
            inner.append(f"<tt:IncludedRecordings>{esc}</tt:IncludedRecordings>")
        return f"<tse:Scope>{''.join(inner)}</tse:Scope>"

    def find_recordings(
        self,
        search_url: str,
        *,
        start_time_utc: datetime,
        end_time_utc: datetime,
        recording_token: str | None = None,
        max_matches: int = 50,
    ) -> list[dict]:
        """Search Profile G recordings overlapping ``[start_time_utc, end_time_utc]`` and always invoke ``EndSearch``."""
        start_utc = (
            start_time_utc.replace(tzinfo=timezone.utc)
            if start_time_utc.tzinfo is None
            else start_time_utc.astimezone(timezone.utc)
        )
        end_utc = (
            end_time_utc.replace(tzinfo=timezone.utc)
            if end_time_utc.tzinfo is None
            else end_time_utc.astimezone(timezone.utc)
        )
        max_m = max(1, int(max_matches))
        scope_xml = self._build_search_scope_xml(recording_token)
        find_body = (
            "<tse:FindRecordings>"
            f"{scope_xml}"
            f"<tse:MaxMatches>{max_m}</tse:MaxMatches>"
            "<tse:KeepAliveTime>PT30S</tse:KeepAliveTime>"
            "</tse:FindRecordings>"
        )
        find_root = self.call(search_url, find_body)
        search_token = _child_text(find_root, "SearchToken")
        if not search_token:
            return []

        segments: list[dict] = []
        seen_keys: set[tuple[str | None, str, str]] = set()
        try:
            for _round in range(5):
                remaining = max(1, max_m - len(segments))
                res_body = (
                    "<tse:GetRecordingSearchResults>"
                    f"<tse:SearchToken>{_xml_escape(search_token)}</tse:SearchToken>"
                    "<tse:MinResults>1</tse:MinResults>"
                    f"<tse:MaxResults>{remaining}</tse:MaxResults>"
                    "<tse:WaitTime>PT5S</tse:WaitTime>"
                    "</tse:GetRecordingSearchResults>"
                )
                res_root = self.call(search_url, res_body)
                rec_nodes = _find_all(res_root, "RecordingInformation")
                for rec in rec_nodes:
                    tok = _child_text(rec, "RecordingToken") or recording_token
                    raw_earliest = _child_text(rec, "EarliestRecording")
                    raw_latest = _child_text(rec, "LatestRecording")
                    earliest_dt = _parse_iso_utc(raw_earliest)
                    latest_dt = _parse_iso_utc(raw_latest)
                    if earliest_dt is not None and latest_dt is not None:
                        # Exclude recordings completely outside the requested UTC window
                        if latest_dt < start_utc or earliest_dt > end_utc:
                            continue
                        eff_start_dt = max(earliest_dt, start_utc)
                        eff_end_dt = min(latest_dt, end_utc)
                        eff_start_str = eff_start_dt.isoformat()
                        eff_end_str = eff_end_dt.isoformat()
                    else:
                        eff_start_str = raw_earliest or start_utc.isoformat()
                        eff_end_str = raw_latest or end_utc.isoformat()
                    key = (tok, eff_start_str, eff_end_str)
                    if key in seen_keys:
                        continue
                    seen_keys.add(key)
                    content = _child_text(rec, "Content") or "ONVIF Profile G recording"
                    segments.append(
                        {
                            "recording_token": tok,
                            "start_time_utc": eff_start_str,
                            "end_time_utc": eff_end_str,
                            "recording_earliest_utc": raw_earliest,
                            "recording_latest_utc": raw_latest,
                            "content": content,
                            "retrieval_supported": True,
                        }
                    )
                    if len(segments) >= max_m:
                        break
                search_state = (_child_text(res_root, "SearchState") or "Completed").strip().lower()
                if len(segments) >= max_m or search_state not in ("searching", "queued"):
                    break
        finally:
            try:
                self.end_search(search_url, search_token)
            except OnvifError as exc:
                logger.debug(
                    "ONVIF EndSearch cleanup warning for host=%s token=%s: %s",
                    self.host,
                    search_token,
                    exc.code.value,
                )
        return segments

    def find_events(
        self,
        search_url: str,
        *,
        start_time_utc: datetime,
        end_time_utc: datetime,
        recording_token: str | None = None,
        max_matches: int = 50,
    ) -> list[dict]:
        """Time-bounded ONVIF Profile G ``FindEvents`` with explicit ``StartPoint``/``EndPoint`` and ``EndSearch``."""
        start_iso = _format_utc_iso_z(start_time_utc)
        end_iso = _format_utc_iso_z(end_time_utc)
        max_m = max(1, int(max_matches))
        scope_xml = self._build_search_scope_xml(recording_token)
        find_body = (
            "<tse:FindEvents>"
            f"<tse:StartPoint>{start_iso}</tse:StartPoint>"
            f"<tse:EndPoint>{end_iso}</tse:EndPoint>"
            f"{scope_xml}"
            "<tse:IncludeStartState>false</tse:IncludeStartState>"
            f"<tse:MaxMatches>{max_m}</tse:MaxMatches>"
            "<tse:KeepAliveTime>PT30S</tse:KeepAliveTime>"
            "</tse:FindEvents>"
        )
        find_root = self.call(search_url, find_body)
        search_token = _child_text(find_root, "SearchToken")
        if not search_token:
            return []

        events: list[dict] = []
        try:
            res_body = (
                "<tse:GetEventSearchResults>"
                f"<tse:SearchToken>{_xml_escape(search_token)}</tse:SearchToken>"
                "<tse:MinResults>1</tse:MinResults>"
                f"<tse:MaxResults>{max_m}</tse:MaxResults>"
                "<tse:WaitTime>PT5S</tse:WaitTime>"
                "</tse:GetEventSearchResults>"
            )
            res_root = self.call(search_url, res_body)
            for item in _find_all(res_root, "Result"):
                events.append(
                    {
                        "recording_token": _child_text(item, "RecordingToken") or recording_token,
                        "track_token": _child_text(item, "TrackToken"),
                        "time_utc": _child_text(item, "Time"),
                    }
                )
        finally:
            try:
                self.end_search(search_url, search_token)
            except OnvifError as exc:
                logger.debug(
                    "ONVIF FindEvents EndSearch cleanup warning for host=%s token=%s: %s",
                    self.host,
                    search_token,
                    exc.code.value,
                )
        return events

    def get_replay_uri(self, replay_url: str, recording_token: str, *, transport: str = "TCP") -> dict:
        proto = "TCP" if str(transport).upper() != "UDP" else "UDP"
        body = (
            "<trp:GetReplayUri>"
            "<trp:StreamSetup>"
            "<tt:Stream>RTP-Unicast</tt:Stream>"
            f"<tt:Transport><tt:Protocol>{proto}</tt:Protocol></tt:Transport>"
            "</trp:StreamSetup>"
            f"<trp:RecordingToken>{_xml_escape(recording_token)}</trp:RecordingToken>"
            "</trp:GetReplayUri>"
        )
        root = self.call(replay_url, body)
        raw_uri = _child_text(root, "Uri")
        if not raw_uri:
            raise OnvifError(
                SanitizedErrorCode.RECORDING_RETRIEVAL_UNSUPPORTED,
                "Device did not return a Profile G replay URI for the selected recording.",
            )
        clean_uri = strip_userinfo_from_uri(raw_uri)
        parsed = urlsplit(clean_uri)
        host, _ = validate_device_host(parsed.hostname or "", allow_loopback=self.allow_loopback)
        if host != self.host:
            raise OnvifError(
                SanitizedErrorCode.INVALID_ENDPOINT,
                "Replay URI pointed to a different host; blocked for SSRF safety.",
            )
        path_q = parsed.path or "/"
        if parsed.query:
            path_q = f"{path_q}?{parsed.query}"
        return {
            "sanitized_uri": clean_uri,
            "scheme": (parsed.scheme or "rtsp").lower(),
            "host": host,
            "port": parsed.port or 554,
            "path": path_q,
        }

    # ---- Full Inspection Helper ----

    def inspect_device(self) -> dict:
        """Query device info, clock, services, media profiles, PTZ, and recording/event capabilities."""
        device_info = self.get_device_information()
        time_info = self.get_system_date_and_time()
        svc_info = self.get_services_and_capabilities()
        services = svc_info["services"]
        flags = svc_info["service_flags"]

        media_profiles: list[dict] = []
        media_url = services.get("media2") or services.get("media")
        use_media2 = bool(services.get("media2"))
        if media_url:
            try:
                media_profiles = self.get_media_profiles(media_url, use_media2=use_media2)
            except OnvifError:
                if use_media2 and services.get("media"):
                    try:
                        media_profiles = self.get_media_profiles(services["media"], use_media2=False)
                        use_media2 = False
                    except OnvifError:
                        media_profiles = []

        ptz_caps: dict = {
            "supported": False,
            "nodes": [],
            "continuous_move": False,
            "relative_move": False,
            "absolute_move": False,
            "zoom": False,
            "focus": False,
            "presets_supported": False,
            "max_presets": 0,
            "presets": [],
        }
        if services.get("ptz"):
            first_token = media_profiles[0]["token"] if media_profiles else None
            try:
                ptz_caps = self.get_ptz_capabilities(services["ptz"], profile_token=first_token)
            except OnvifError:
                ptz_caps["supported"] = False

        recording_caps = {
            "recording_service": bool(flags["recording"]),
            "search_service": bool(flags["search"]),
            "replay_service": bool(flags["replay"]),
            "profile_g_supported": bool(flags["search"] and flags["replay"]),
        }
        event_meta_caps = {
            "event_service": bool(flags["events"]),
            "analytics_metadata_service": bool(flags["analytics"]),
            "profile_m_advertised": "Profile M (device-reported)" in svc_info["advertised_profiles"],
            "analytics_ingestion_enabled": False,
            "note": "Device event/analytics services are capability-inspected only in F03; camera-native analytics are never labeled as VIMAS AI detections.",
        }

        codecs = sorted({str(p.get("encoding") or "").upper() for p in media_profiles if p.get("encoding")})
        feature_matrix = {
            "onvif": {
                "supported": True,
                "certainty": CapabilityEvidenceLevel.SERVICE_RESPONDED.value,
                "evidence": "Device responded to ONVIF GetDeviceInformation/GetCapabilities.",
            },
            "rtsp": {
                "supported": bool(media_profiles),
                "certainty": CapabilityEvidenceLevel.SERVICE_RESPONDED.value if media_profiles else CapabilityEvidenceLevel.UNKNOWN.value,
                "evidence": f"{len(media_profiles)} media profile(s) enumerated; run separate RTSP stream test to verify media delivery.",
            },
            "h264": {
                "supported": any("264" in c for c in codecs),
                "certainty": CapabilityEvidenceLevel.PROFILE_REPORTED_BY_DEVICE.value if codecs else CapabilityEvidenceLevel.UNKNOWN.value,
            },
            "h265": {
                "supported": any(("265" in c or "HEVC" in c) for c in codecs),
                "certainty": CapabilityEvidenceLevel.PROFILE_REPORTED_BY_DEVICE.value if codecs else CapabilityEvidenceLevel.UNKNOWN.value,
            },
            "ptz": {
                "supported": bool(ptz_caps["supported"]),
                "certainty": CapabilityEvidenceLevel.SERVICE_RESPONDED.value if ptz_caps["supported"] else CapabilityEvidenceLevel.UNKNOWN.value,
            },
            "presets": {
                "supported": bool(ptz_caps["presets_supported"]),
                "certainty": CapabilityEvidenceLevel.SERVICE_RESPONDED.value if ptz_caps["presets_supported"] else CapabilityEvidenceLevel.UNKNOWN.value,
            },
            "recording_search": {
                "supported": bool(recording_caps["search_service"]),
                "certainty": CapabilityEvidenceLevel.SERVICE_RESPONDED.value if recording_caps["search_service"] else CapabilityEvidenceLevel.UNKNOWN.value,
            },
            "recording_retrieval": {
                "supported": bool(recording_caps["profile_g_supported"]),
                "certainty": CapabilityEvidenceLevel.SERVICE_RESPONDED.value if recording_caps["profile_g_supported"] else CapabilityEvidenceLevel.UNKNOWN.value,
            },
            "event_service": {
                "supported": bool(event_meta_caps["event_service"]),
                "certainty": CapabilityEvidenceLevel.SERVICE_RESPONDED.value if event_meta_caps["event_service"] else CapabilityEvidenceLevel.UNKNOWN.value,
            },
            "metadata_stream": {
                "supported": bool(event_meta_caps["analytics_metadata_service"]),
                "certainty": CapabilityEvidenceLevel.PROFILE_REPORTED_BY_DEVICE.value if event_meta_caps["analytics_metadata_service"] else CapabilityEvidenceLevel.UNKNOWN.value,
            },
        }

        certainty = (
            CapabilityEvidenceLevel.PROFILE_REPORTED_BY_DEVICE.value
            if svc_info["advertised_profiles"]
            else CapabilityEvidenceLevel.SERVICE_RESPONDED.value
        )

        return {
            "certainty_level": certainty,
            "verification_method": "onvif_soap_inspect",
            **device_info,
            **time_info,
            "services": services,
            "advertised_profiles": svc_info["advertised_profiles"],
            "conformance_verified_profiles": [],
            "media_profiles": media_profiles,
            "ptz_capabilities": ptz_caps,
            "recording_capabilities": recording_caps,
            "event_metadata_capabilities": event_meta_caps,
            "feature_matrix": feature_matrix,
        }
