"""Subscription import: URL download plus content format detection.

Accepted content: Clash/Mihomo YAML, ``vless://``/``vmess://`` URI lines and
their base64-encoded form. A single ``http(s)://`` URL is downloaded by the
Core Service before detection. Log lines never contain the full URL because
subscription links embed credential tokens in the path.
"""

from __future__ import annotations

import logging
import re
import urllib.error
import urllib.parse
import urllib.request

from agent.errors import ErrorCode, PerWindowError
from agent.models import Node
from agent.protocols.base import b64decode_text, parse_node_uri
from agent.protocols.clash import parse_clash_nodes

logger = logging.getLogger("subscription")

#: Cap for pasted text and downloaded bodies; stays below the 1 MB HTTP API
#: body limit with room for JSON escaping.
MAX_SUBSCRIPTION_BYTES = 512_000
DOWNLOAD_TIMEOUT = 20.0
_MAX_NODES = 500
_USER_AGENT = "v2rayN/6.31"

_URL_RE = re.compile(r"^https?://\S+$", re.IGNORECASE)
_PROXIES_RE = re.compile(r"^proxies\s*:", re.MULTILINE)
_URI_PREFIXES = ("vless://", "vmess://")


def is_subscription_url(text: str) -> bool:
    """True when the whole (trimmed) text is a single http(s) URL."""
    return bool(_URL_RE.match(text.strip()))


def subscription_host(url: str) -> str:
    """Host[:port] used as the node source label in the UI.

    Deliberately not the full URL: subscription paths embed credential
    tokens, so only the host part is ever stored. Falls back to ``manual``
    when the URL cannot be parsed.
    """
    try:
        netloc = urllib.parse.urlsplit(url.strip()).netloc
    except ValueError:
        return "manual"
    return netloc.rsplit("@", 1)[-1] or "manual"


def fetch_subscription(url: str, *, timeout: float = DOWNLOAD_TIMEOUT) -> str:
    """Download a subscription body and decode it as utf-8 text."""
    logger.info("subscription download started: %s", _redact(url))
    request = urllib.request.Request(
        url, headers={"User-Agent": _USER_AGENT, "Accept": "*/*"}
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            data = response.read(MAX_SUBSCRIPTION_BYTES + 1)
    except urllib.error.HTTPError as exc:
        logger.error("subscription download failed: http %d (%s)", exc.code, _redact(url))
        raise PerWindowError(
            ErrorCode.SERVICE_UNAVAILABLE, f"subscription download failed: HTTP {exc.code}"
        ) from exc
    except (urllib.error.URLError, OSError, ValueError) as exc:
        logger.error("subscription download failed: %s (%s)", exc, _redact(url))
        raise PerWindowError(
            ErrorCode.SERVICE_UNAVAILABLE, f"subscription download failed: {exc}"
        ) from exc
    if len(data) > MAX_SUBSCRIPTION_BYTES:
        raise PerWindowError(
            ErrorCode.INVALID_REQUEST, f"subscription too large: over {MAX_SUBSCRIPTION_BYTES} bytes"
        )
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        logger.error("subscription download failed: not utf-8 (%s)", _redact(url))
        raise PerWindowError(ErrorCode.NODE_INVALID, "subscription is not utf-8 text") from exc
    logger.info("subscription download finished: %d bytes (%s)", len(data), _redact(url))
    return text


def parse_subscription(text: str) -> tuple[list[Node], int, str]:
    """Detect the subscription format and parse it into nodes.

    Returns ``(nodes, failed, source)``; ``source`` is ``clash``, ``uris`` or
    ``base64``. Unsupported proxy types and invalid URI lines count as
    ``failed`` instead of failing the whole import.
    """
    content = text.strip()
    if not content:
        raise PerWindowError(ErrorCode.NODE_INVALID, "subscription content is empty")

    if _PROXIES_RE.search(content):
        nodes, failed = parse_clash_nodes(content)
        _enforce_cap(nodes)
        return nodes, failed, "clash"

    nodes, failed = _parse_uri_lines(content)
    if nodes or failed:
        _enforce_cap(nodes)
        return nodes, failed, "uris"

    try:
        decoded = b64decode_text(content).strip()
    except PerWindowError:
        raise PerWindowError(ErrorCode.NODE_INVALID, "unrecognized subscription content") from None
    if _PROXIES_RE.search(decoded):
        nodes, failed = parse_clash_nodes(decoded)
        _enforce_cap(nodes)
        return nodes, failed, "base64"
    nodes, failed = _parse_uri_lines(decoded)
    if not nodes and not failed:
        raise PerWindowError(ErrorCode.NODE_INVALID, "unrecognized subscription content")
    _enforce_cap(nodes)
    return nodes, failed, "base64"


def _parse_uri_lines(text: str) -> tuple[list[Node], int]:
    """Parse ``vless://``/``vmess://`` lines; other lines are ignored."""
    nodes: list[Node] = []
    failed = 0
    for line in text.splitlines():
        line = line.strip()
        if not line.lower().startswith(_URI_PREFIXES):
            continue
        try:
            nodes.append(parse_node_uri(line))
        except PerWindowError:
            failed += 1
    return nodes, failed


def _enforce_cap(nodes: list[Node]) -> None:
    if len(nodes) > _MAX_NODES:
        raise PerWindowError(
            ErrorCode.INVALID_REQUEST, f"too many nodes: {len(nodes)} (max {_MAX_NODES})"
        )


def _redact(url: str) -> str:
    """Scheme + host only; subscription paths embed credential tokens."""
    try:
        parts = urllib.parse.urlsplit(url.strip())
    except ValueError:
        return "<unparsed url>"
    return f"{parts.scheme}://{parts.netloc.rsplit('@', 1)[-1]}"
