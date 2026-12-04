"""Clash/Mihomo YAML proxy parser producing Xray nodes.

Only the ``proxies`` list is consumed; the rest of the document (rules,
proxy-groups, DNS, ...) is ignored. Proxy types this app cannot connect
with (trojan, ss, hysteria2, ...) are counted as failures, not errors.
"""

from __future__ import annotations

import ipaddress
import uuid
from typing import Any

import yaml

from agent.errors import ErrorCode, PerWindowError
from agent.models import Node
from agent.protocols.base import build_node_from_fields

#: Clash proxy types this app can actually build Xray outbounds for.
SUPPORTED_PROXY_TYPES = {"vless", "vmess"}

#: RFC1918 + loopback + link-local; Xray 26.11.x accepts plain VLESS only to
#: these (or to domains) -- see :func:`_xray_rejects`.
_PRIVATE_V4 = (
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("169.254.0.0/16"),
)


def parse_clash_nodes(text: str) -> tuple[list[Node], int]:
    """Parse Clash/Mihomo YAML, returning ``(nodes, failed_count)``."""
    try:
        document = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise PerWindowError(
            ErrorCode.NODE_INVALID, f"invalid clash yaml: {str(exc)[:120]}"
        ) from exc
    proxies = document.get("proxies") if isinstance(document, dict) else None
    if not isinstance(proxies, list):
        raise PerWindowError(ErrorCode.NODE_INVALID, "clash yaml has no proxies list")

    nodes: list[Node] = []
    failed = 0
    for proxy in proxies:
        if not isinstance(proxy, dict):
            failed += 1
            continue
        proxy_type = str(proxy.get("type") or "").lower()
        if proxy_type not in SUPPORTED_PROXY_TYPES:
            failed += 1
            continue
        try:
            node = build_node_from_fields(_proxy_fields(proxy), uuid.uuid4().hex)
        except PerWindowError:
            failed += 1
            continue
        if _xray_rejects(node):
            failed += 1
            continue
        nodes.append(node)
    return nodes, failed


def _xray_rejects(node: Node) -> bool:
    """True for plain VLESS to a raw public IP.

    Xray 26.11.x refuses to build such outbounds ("vless without TLS or
    other encryption is prohibited unless the server address is a private
    IP or domain"); counting them as failures keeps the rest of the batch
    importable instead of losing everything to one config rejection.
    """
    if node.protocol != "vless":
        return False
    security = node.outbound.get("streamSettings", {}).get("security")
    if security not in (None, "", "none"):
        return False
    return _is_public_ip(node.server)


def _is_public_ip(server: str) -> bool:
    try:
        addr = ipaddress.ip_address(server)
    except ValueError:
        return False  # domains are always accepted
    if addr.version == 6:
        return not (addr.is_private or addr.is_loopback or addr.is_link_local)
    return not any(addr in net for net in _PRIVATE_V4)


def _text(value: Any) -> str:
    return str(value).strip() if value is not None else ""


def _list_first(value: Any) -> str:
    """First item of a YAML list field (or the scalar itself)."""
    if isinstance(value, list):
        return _text(value[0]) if value else ""
    return _text(value)


def _header_host(headers: Any) -> str:
    """Return the Host value from a transport ``headers`` mapping."""
    if not isinstance(headers, dict):
        return ""
    for key, value in headers.items():
        if str(key).lower() == "host":
            return _list_first(value)
    return ""


def _proxy_fields(proxy: dict[str, Any]) -> dict[str, Any]:
    """Map one Clash proxy entry to :func:`build_node_from_fields` fields."""
    network = _text(proxy.get("network") or "tcp").lower()
    fields: dict[str, Any] = {
        "protocol": str(proxy.get("type")).lower(),
        "name": _text(proxy.get("name")),
        "server": _text(proxy.get("server")),
        "port": proxy.get("port"),
        "uuid": _text(proxy.get("uuid")),
        "network": network,
        "security": "none",
        # skip-cert-verify is deliberately NOT mapped: Xray 26.11.9 removed
        # the allowInsecure feature entirely, and a config carrying it is
        # rejected by `xray -test`. Certificates are always verified here.
        "sni": _text(proxy.get("servername") or proxy.get("sni")),
        "fp": _text(proxy.get("client-fingerprint")),
        "path": "",
        "host": "",
    }

    if network == "ws":
        opts = proxy.get("ws-opts") or {}
        fields["path"] = _text(opts.get("path"))
        fields["host"] = _header_host(opts.get("headers"))
    elif network == "grpc":
        fields["serviceName"] = _text((proxy.get("grpc-opts") or {}).get("grpc-service-name"))
    elif network == "h2":
        opts = proxy.get("h2-opts") or {}
        fields["path"] = _text(opts.get("path"))
        fields["host"] = _list_first(opts.get("host"))
    elif network == "httpupgrade":
        opts = proxy.get("httpupgrade-opts") or {}
        fields["path"] = _text(opts.get("path"))
        fields["host"] = _header_host(opts.get("headers"))
    elif network == "xhttp":
        opts = proxy.get("xhttp-opts") or {}
        fields["path"] = _text(opts.get("path"))
        fields["host"] = _list_first(opts.get("host"))
    elif network == "http":
        # Clash "http" transport: HTTP/1.1 request obfuscation over TCP.
        fields["network"] = "tcp"
        fields["headerType"] = "http"
        opts = proxy.get("http-opts") or {}
        fields["path"] = _list_first(opts.get("path"))
        fields["host"] = _list_first((opts.get("headers") or {}).get("Host"))

    reality = proxy.get("reality-opts")
    if isinstance(reality, dict) and reality:
        fields["security"] = "reality"
        fields["pbk"] = _text(reality.get("public-key"))
        fields["sid"] = _text(reality.get("short-id"))
        fields["spx"] = _text(reality.get("spider-x"))
    elif proxy.get("tls"):
        fields["security"] = "tls"

    alpn = proxy.get("alpn")
    fields["alpn"] = (
        ",".join(_text(item) for item in alpn) if isinstance(alpn, list) else _text(alpn)
    )

    if proxy.get("flow"):
        fields["flow"] = _text(proxy.get("flow"))
    if fields["protocol"] == "vmess":
        fields["alterId"] = proxy.get("alterId") or 0
        fields["cipher"] = _text(proxy.get("cipher")) or "auto"
    return fields
