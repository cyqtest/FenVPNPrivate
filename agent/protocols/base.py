"""Protocol parser dispatch and shared URI helpers."""

from __future__ import annotations

import base64
import binascii
import uuid
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

from agent.errors import ErrorCode, FanVPNError
from agent.models import Node

SUPPORTED_NETWORKS = {"tcp", "ws", "grpc", "h2", "httpupgrade", "xhttp"}
SUPPORTED_SECURITY = {"none", "tls", "reality"}


def invalid(message: str) -> FanVPNError:
    """Return a node validation error."""
    return FanVPNError(ErrorCode.NODE_INVALID, message)


def require(value: str, field: str) -> str:
    """Return ``value`` or raise when a required field is empty."""
    if not value:
        raise invalid(f"missing required field: {field}")
    return value


def b64decode_text(value: str) -> str:
    """Decode standard or URL-safe base64, tolerating missing padding."""
    if not value:
        return ""
    padded = value + "=" * (-len(value) % 4)
    try:
        raw = base64.urlsafe_b64decode(padded)
    except (binascii.Error, ValueError) as exc:
        raise invalid("invalid base64 payload") from exc
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise invalid("base64 payload is not utf-8") from exc


def build_stream_settings(
    network: str, security: str, params: dict[str, str]
) -> dict[str, Any]:
    """Build the ``streamSettings`` object shared by VLESS and VMess."""
    network = (network or "tcp").lower()
    security = (security or "none").lower()
    if network not in SUPPORTED_NETWORKS:
        raise invalid(f"unsupported network: {network}")
    if security not in SUPPORTED_SECURITY:
        raise invalid(f"unsupported security: {security}")

    host = params.get("host", "")
    path = params.get("path", "")
    stream: dict[str, Any] = {"network": network, "security": security}

    if network == "ws":
        ws: dict[str, Any] = {"path": path or "/"}
        if host:
            ws["host"] = host
        stream["wsSettings"] = ws
    elif network == "grpc":
        stream["grpcSettings"] = {"serviceName": params.get("serviceName") or path}
    elif network == "h2":
        http: dict[str, Any] = {"path": path or "/"}
        if host:
            http["host"] = [host]
        stream["httpSettings"] = http
    elif network == "httpupgrade":
        upgrade: dict[str, Any] = {"path": path or "/"}
        if host:
            upgrade["host"] = host
        stream["httpupgradeSettings"] = upgrade
    elif network == "xhttp":
        xhttp: dict[str, Any] = {"path": path or "/"}
        if host:
            xhttp["host"] = host
        stream["xhttpSettings"] = xhttp
    elif network == "tcp" and params.get("headerType") == "http":
        request: dict[str, Any] = {"path": [path or "/"]}
        if host:
            request["headers"] = {"Host": [host]}
        stream["tcpSettings"] = {"header": {"type": "http", "request": request}}

    if security == "tls":
        tls: dict[str, Any] = {}
        server_name = params.get("sni") or host
        if server_name:
            tls["serverName"] = server_name
        fingerprint = params.get("fp")
        if fingerprint:
            tls["fingerprint"] = fingerprint
        alpn = params.get("alpn")
        if alpn:
            tls["alpn"] = [item for item in alpn.split(",") if item]
        stream["tlsSettings"] = tls
    elif security == "reality":
        public_key = require(params.get("pbk", ""), "pbk (reality public key)")
        reality: dict[str, Any] = {
            "serverName": params.get("sni") or host,
            "publicKey": public_key,
            "shortId": params.get("sid", ""),
            "fingerprint": params.get("fp") or "chrome",
        }
        spider = params.get("spx")
        if spider:
            reality["spiderX"] = spider
        stream["realitySettings"] = reality

    return stream


def parse_node_uri(
    uri: str, *, node_id: str | None = None, name: str | None = None
) -> Node:
    """Parse a supported node URI into a :class:`Node`."""
    if not isinstance(uri, str) or "://" not in uri:
        raise invalid("node URI must contain a scheme")
    scheme = uri.split("://", 1)[0].strip().lower()
    resolved_id = node_id or uuid.uuid4().hex

    if scheme == "vless":
        from agent.protocols.vless import parse_vless

        return parse_vless(uri, resolved_id, name=name)
    if scheme == "vmess":
        from agent.protocols.vmess import parse_vmess

        return parse_vmess(uri, resolved_id, name=name)
    raise invalid(f"unsupported protocol: {scheme}")
