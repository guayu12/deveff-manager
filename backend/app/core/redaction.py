from __future__ import annotations

import re
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

SENSITIVE_KEY_NAMES: frozenset[str] = frozenset(
    {
        "authorization",
        "proxy-authorization",
        "cookie",
        "set-cookie",
        "password",
        "passwd",
        "pwd",
        "secret",
        "token",
        "access_token",
        "refresh_token",
        "id_token",
        "api_key",
        "apikey",
        "x-api-key",
        "x-auth-token",
        "x-csrf-token",
        "csrf_token",
        "sessionid",
        "session_id",
        "jsessionid",
        "sso_ticket",
        "deveff_manager_token",
        "deveff_ingest_token",
        "playwright_mcp_extension_token",
        "mcprelayurl",
    }
)

# 1. Header lines (redact everything to end of line)
_HEADER_LINE_RE = re.compile(
    r"(?im)^(\s*(?:authorization|proxy-authorization|cookie|set-cookie|x-auth-token|x-api-key)\s*:\s*)(.+)$"
)
# 2. Inline Bearer/Basic authorization tokens anywhere in text
_BEARER_RE = re.compile(r"(?i)\b(Bearer|Basic)\s+[A-Za-z0-9._~+/=-]{6,}")
# 3. JSON quoted key/value pairs for sensitive keys
_JSON_SECRET_RE = re.compile(
    r'(?i)("(?:' + "|".join(map(re.escape, sorted(SENSITIVE_KEY_NAMES)))
    + r')"\s*:\s*")([^"\\]*(?:\\.[^"\\]*)*)(")'
)
# 4. Generic key=value / key: value pairs (including cookie segments and query strings)
_KV_SECRET_RE = re.compile(
    r"(?i)(?-i:(?<![A-Za-z0-9_]))("
    + "|".join(map(re.escape, sorted(SENSITIVE_KEY_NAMES)))
    + r")(?-i:(?![A-Za-z0-9_]))"
    r"""\s*([:=])\s*(?:\[REDACTED\]|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|[^\s&,;"'<>}\]]+)"""
)
# 5. Inline Cookie: ... headers embedded inside single-line messages
_INLINE_COOKIE_RE = re.compile(r"(?i)(?-i:(?<![A-Za-z0-9_]))((?:set-)?cookie\s*:\s*)([^\r\n]+)")
# The Playwright extension bridge puts a private relay identifier in its loopback URL.
_AMBIGUOUS_URL_SECRET_RE = re.compile(r"(?i)([?&](?:code|ticket|session|auth)=)[^\s&#\"'<>]+")
_AUTH_CONTEXT_RE = re.compile(r"(?i)(\b(?:SSO|OAuth)\s+(?:ticket|code|session|auth)[=:])[^\s&,;]+")
_WS_URL_RE = re.compile(r"(?i)\bwss?://[^\s\"'<>`)]+")


def sanitize_log_text(raw: str) -> str:
    """Redact credentials, headers, cookies, tokens, and secrets before logging or persistence."""
    if not raw:
        return ""
    text = _HEADER_LINE_RE.sub(r"\1[REDACTED]", raw)
    text = _INLINE_COOKIE_RE.sub(r"\1[REDACTED]", text)
    text = _BEARER_RE.sub(r"\1 [REDACTED]", text)
    text = _JSON_SECRET_RE.sub(r"\1[REDACTED]\3", text)
    text = _KV_SECRET_RE.sub(r"\1\2[REDACTED]", text)
    text = _AMBIGUOUS_URL_SECRET_RE.sub(r"\1[REDACTED]", text)
    text = _AUTH_CONTEXT_RE.sub(r"\1[REDACTED]", text)
    text = _WS_URL_RE.sub("[REDACTED]", text)
    return text


def sanitize_url(url: str, *, keep_query_keys: frozenset[str] | None = None) -> str:
    """Strip query params and fragments from URLs so auth tickets/tokens never persist."""
    cleaned = (url or "").strip()
    if not cleaned:
        return ""
    try:
        parts = urlsplit(cleaned)
    except ValueError:
        return sanitize_log_text(cleaned)

    if not parts.scheme and not parts.netloc:
        return sanitize_log_text(cleaned)

    safe_query = ""
    if keep_query_keys and parts.query:
        kept: list[tuple[str, str]] = []
        for k, v in parse_qsl(parts.query, keep_blank_values=False):
            if k.lower() in SENSITIVE_KEY_NAMES | {"code", "ticket", "session", "auth"}:
                continue
            if k in keep_query_keys:
                kept.append((k, v))
        safe_query = urlencode(kept)

    # Drop userinfo (username:password@host) if present
    netloc = parts.netloc
    if "@" in netloc:
        netloc = netloc.split("@", 1)[1]

    return urlunsplit((parts.scheme, netloc, parts.path, safe_query, ""))


def _is_sensitive_key(key: str) -> bool:
    lowered = key.strip().lower()
    if lowered in SENSITIVE_KEY_NAMES:
        return True
    return any(
        marker in lowered
        for marker in ("password", "passwd", "secret", "token", "cookie", "authorization")
    )


def sanitize_payload(obj: Any, *, max_depth: int = 8, preserve_text: bool = False) -> Any:
    """Recursively redact sensitive keys and credential strings from JSON-like payloads."""
    if not preserve_text and max_depth <= 0:
        return "[TRUNCATED]"
    if isinstance(obj, dict):
        sanitized: dict[str, Any] = {}
        for k, v in obj.items():
            key_str = str(k)
            if (key_str.casefold() in SENSITIVE_KEY_NAMES if preserve_text
                else _is_sensitive_key(key_str)):
                sanitized[key_str] = "[REDACTED]"
            else:
                sanitized[key_str] = sanitize_payload(
                    v, max_depth=max_depth - 1, preserve_text=preserve_text,
                )
        return sanitized
    if isinstance(obj, list):
        return [
            sanitize_payload(item, max_depth=max_depth - 1, preserve_text=preserve_text)
            for item in obj
        ]
    if isinstance(obj, str) and not preserve_text:
        if obj.startswith(("http://", "https://")) and ("?" in obj or "#" in obj or "@" in obj):
            return sanitize_url(obj)
        return sanitize_log_text(obj)
    return obj
