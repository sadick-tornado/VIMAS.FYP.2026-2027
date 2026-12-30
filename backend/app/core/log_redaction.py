"""Log redaction filter preventing tokens, tickets, and camera/NVR credentials from leaking into logs (SEC-010, SEC-013)."""

from __future__ import annotations

import logging
import re

_QUERY_SECRET_RE = re.compile(
    r"(?i)(\b(?:token|ticket|access_token|refresh_token|bootstrap_token|password|passwd|pwd|pass|secret|api_key|apikey)\s*=\s*)([^&\s\"'<>]+)"
)
_USERINFO_URI_RE = re.compile(
    r"((?:rtsp|rtsps|http|https)://)([^/@\s:]+):([^/@\s]*)@",
    re.IGNORECASE,
)
_AUTH_HEADER_RE = re.compile(
    r"(?i)(\b(?:Authorization\s*:\s*)?(?:Bearer|Basic|Digest)\s+)([^\r\n]+)"
)
_WSSE_PASSWORD_RE = re.compile(
    r"(<[^>]*Password[^>]*>)([^<]*)(</[^>]*Password>)",
    re.IGNORECASE,
)


def redact_sensitive_tokens(value: str) -> str:
    """Mask query-string tokens/tickets, embedded URI credentials, WSSE passwords, and Auth headers in logs."""
    if not value:
        return value
    cleaned = _USERINFO_URI_RE.sub(r"\1***:***@", value)
    cleaned = _QUERY_SECRET_RE.sub(r"\1[REDACTED]", cleaned)
    cleaned = _WSSE_PASSWORD_RE.sub(r"\1[REDACTED]\3", cleaned)
    cleaned = _AUTH_HEADER_RE.sub(r"\1[REDACTED]", cleaned)
    return cleaned


class SensitiveQueryRedactionFilter(logging.Filter):
    """Logging filter that strips tokens/tickets from formatted messages and args."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = redact_sensitive_tokens(record.msg)
        if record.args:
            if isinstance(record.args, dict):
                record.args = {
                    k: (redact_sensitive_tokens(v) if isinstance(v, str) else v)
                    for k, v in record.args.items()
                }
            elif isinstance(record.args, tuple):
                record.args = tuple(
                    redact_sensitive_tokens(arg) if isinstance(arg, str) else arg
                    for arg in record.args
                )
            elif isinstance(record.args, str):
                record.args = redact_sensitive_tokens(record.args)
        return True


def install_log_redaction_filters() -> None:
    """Attach SensitiveQueryRedactionFilter to root, vimas, and uvicorn loggers."""
    filt = SensitiveQueryRedactionFilter()
    for logger_name in ("", "vimas", "uvicorn", "uvicorn.access", "uvicorn.error"):
        target = logging.getLogger(logger_name)
        if not any(isinstance(existing, SensitiveQueryRedactionFilter) for existing in target.filters):
            target.addFilter(filt)
        for handler in target.handlers:
            if not any(isinstance(existing, SensitiveQueryRedactionFilter) for existing in handler.filters):
                handler.addFilter(filt)
