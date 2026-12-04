"""Protocol parser dispatch and shared URI helpers."""

from __future__ import annotations

import base64
import binascii
import uuid
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

from agent.errors import ErrorCode, PerWindowError
from agent.models import Node

SUPPORTED_NETWORKS = {"tcp", "ws", "grpc", "h2", "httpupgrade", "xhttp"}
SUPPORTED_SECURITY = {"none", "tls", "reality"}


def invalid(message: str) -> PerWindowError:
    """Return a node validation error."""
    return PerWindowError(ErrorCode.NODE_INVALID, message)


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


def build_node_from_fields(fields: dict[str, Any], node_id: str) -> Node:
    """Build a :class:`Node` from structured form fields (manual add flow)."""
    protocol = str(fields.get("protocol") or "").lower()
    server = require(str(fields.get("server") or ""), "server")
    try:
        port = int(fields.get("port"))
    except (TypeError, ValueError) as exc:
        raise invalid("invalid port") from exc

    params = {
        "host": str(fields.get("host") or ""),
        "path": str(fields.get("path") or ""),
        "sni": str(fields.get("sni") or ""),
        "alpn": str(fields.get("alpn") or ""),
        "fp": str(fields.get("fp") or ""),
        "headerType": str(fields.get("headerType") or ""),
        "serviceName": str(fields.get("serviceName") or ""),
        "sid": str(fields.get("sid") or ""),
        "spx": str(fields.get("spx") or ""),
        "pbk": str(fields.get("pbk") or ""),
    }
    stream = build_stream_settings(
        str(fields.get("network") or "tcp"),
        str(fields.get("security") or "none").lower(),
        params,
    )

    if protocol == "vless":
        user: dict[str, Any] = {
            "id": require(str(fields.get("uuid") or ""), "uuid"),
            "encryption": str(fields.get("encryption") or "none"),
        }
        if fields.get("flow"):
            user["flow"] = str(fields["flow"])
    elif protocol == "vmess":
        try:
            alter_id = int(fields.get("alterId") or 0)
        except (TypeError, ValueError) as exc:
            raise invalid("invalid alterId") from exc
        user = {
            "id": require(str(fields.get("uuid") or fields.get("id") or ""), "uuid"),
            "alterId": alter_id,
            "security": str(fields.get("cipher") or "auto"),
        }
    else:
        raise invalid(f"unsupported protocol: {protocol}")

    outbound: dict[str, Any] = {
        "tag": f"node-{node_id}",
        "protocol": protocol,
        "settings": {"vnext": [{"address": server, "port": port, "users": [user]}]},
        "streamSettings": stream,
    }
    return Node(
        id=node_id,
        name=str(fields.get("name") or "") or server,
        protocol=protocol,
        server=server,
        port=port,
        outbound=outbound,
    )
