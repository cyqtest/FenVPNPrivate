"""Build Xray configs: one instance, one inbound per browser, tag routing."""

from __future__ import annotations

from typing import Any

from agent.errors import ErrorCode, FanVPNError
from agent.models import Node

ROUTE_MODES = ("global", "smart")

#: browser id -> (inboundTag, local SOCKS port); Firefox stays reserved in V1.0.
BROWSER_INBOUNDS: dict[str, tuple[str, int]] = {
    "chrome": ("chrome-in", 10808),
    "edge": ("edge-in", 10818),
    "firefox": ("firefox-in", 10828),
}


def _inbounds() -> list[dict[str, Any]]:
    return [
        {
            "tag": tag,
            "listen": "127.0.0.1",
            "port": port,
            "protocol": "socks",
            "settings": {"auth": "noauth", "udp": True},
        }
        for tag, port in BROWSER_INBOUNDS.values()
    ]


def _base_outbounds() -> list[dict[str, Any]]:
    # "direct" must stay first: Xray sends unmatched traffic to the first
    # outbound, so unknown inbounds never fall through to a proxy node.
    return [
        {"tag": "direct", "protocol": "freedom"},
        {"tag": "block", "protocol": "blackhole"},
    ]


def _routing_rules(
    assignments: dict[str, str], nodes: list[Node], route_mode: str
) -> list[dict[str, Any]]:
    rules: list[dict[str, Any]] = [
        {"type": "field", "ip": ["geoip:private"], "outboundTag": "direct"}
    ]
    if route_mode == "smart":
        rules.append({"type": "field", "domain": ["geosite:cn"], "outboundTag": "direct"})
        rules.append({"type": "field", "ip": ["geoip:cn"], "outboundTag": "direct"})

    by_id = {node.id: node for node in nodes}
    for browser_id, node_id in assignments.items():
        if browser_id not in BROWSER_INBOUNDS:
            raise FanVPNError(ErrorCode.INVALID_REQUEST, f"unsupported browser: {browser_id}")
        node = by_id.get(node_id)
        if node is None:
            raise FanVPNError(
                ErrorCode.NODE_NOT_FOUND, f"unknown node for {browser_id}: {node_id}"
            )
        inbound_tag, _port = BROWSER_INBOUNDS[browser_id]
        rules.append(
            {"type": "field", "inboundTag": [inbound_tag], "outboundTag": node.outbound_tag}
        )
    return rules


def build_config(
    nodes: list[Node],
    assignments: dict[str, str],
    *,
    route_mode: str = "global",
) -> dict[str, Any]:
    """Build a full Xray config for the given nodes and browser assignments.

    ``assignments`` maps browser id ("chrome"/"edge"/"firefox") to node id.
    Pure function: raises :class:`FanVPNError` on invalid input, otherwise the
    returned dict is JSON-serializable and accepted by ``xray run -test``.
    """
    if route_mode not in ROUTE_MODES:
        raise FanVPNError(ErrorCode.INVALID_REQUEST, f"unsupported route mode: {route_mode}")

    return {
        "inbounds": _inbounds(),
        "outbounds": [*_base_outbounds(), *(node.outbound for node in nodes)],
        "routing": {
            "domainStrategy": "IPIfNonMatch",
            "rules": _routing_rules(assignments, nodes, route_mode),
        },
    }
