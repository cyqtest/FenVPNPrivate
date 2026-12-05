"""Build Xray configs: one instance, one inbound per browser, tag routing."""

from __future__ import annotations

from typing import Any, Sequence

from agent.errors import ErrorCode, PerWindowError
from agent.models import Node

ROUTE_MODES = ("global", "smart")

#: browser id -> (inboundTag, local SOCKS port); Firefox stays reserved in V1.0.
#: Production always passes explicit ports from the instance table; these
#: defaults only apply to callers that don't (legacy single-instance mode).
BROWSER_INBOUNDS: dict[str, tuple[str, int]] = {
    "chrome": ("chrome-in", 11888),
    "edge": ("edge-in", 11890),
    "firefox": ("firefox-in", 10828),
}


def _inbounds(port_map: dict[str, int], scope: Sequence[str]) -> list[dict[str, Any]]:
    return [
        {
            "tag": BROWSER_INBOUNDS[browser][0],
            "listen": "127.0.0.1",
            "port": port_map[browser],
            "protocol": "socks",
            "settings": {"auth": "noauth", "udp": True},
        }
        for browser in scope
    ]


def _base_outbounds() -> list[dict[str, Any]]:
    # "direct" must stay first: Xray sends unmatched traffic to the first
    # outbound, so unknown inbounds never fall through to a proxy node.
    return [
        {"tag": "direct", "protocol": "freedom"},
        {"tag": "block", "protocol": "blackhole"},
    ]


def _routing_rules(
    assignments: dict[str, str],
    nodes: list[Node],
    route_mode: str,
    scope: Sequence[str],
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
            raise PerWindowError(ErrorCode.INVALID_REQUEST, f"unsupported browser: {browser_id}")
        if browser_id not in scope:
            raise PerWindowError(
                ErrorCode.INVALID_REQUEST,
                f"browser outside this config's scope: {browser_id}",
            )
        node = by_id.get(node_id)
        if node is None:
            raise PerWindowError(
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
    ports: dict[str, int] | None = None,
    browsers: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Build a full Xray config for the given nodes and browser assignments.

    ``assignments`` maps browser id ("chrome"/"edge"/"firefox") to node id.
    ``ports`` optionally overrides the per-browser local SOCKS ports (used by
    tests to avoid colliding with real listeners). ``browsers`` limits the
    config to a subset of inbounds (multi-instance: one instance = one
    browser); ``None`` keeps every inbound. Pure function: raises
    :class:`PerWindowError` on invalid input, otherwise the returned dict is
    JSON-serializable and accepted by ``xray run -test``.
    """
    if route_mode not in ROUTE_MODES:
        raise PerWindowError(ErrorCode.INVALID_REQUEST, f"unsupported route mode: {route_mode}")

    scope = tuple(browsers) if browsers else tuple(BROWSER_INBOUNDS)
    unknown_scope = set(scope) - set(BROWSER_INBOUNDS)
    if unknown_scope:
        raise PerWindowError(
            ErrorCode.INVALID_REQUEST, f"unsupported browsers in scope: {sorted(unknown_scope)}"
        )

    resolved_ports = {
        browser: BROWSER_INBOUNDS[browser][1]
        for browser in scope
    }
    if ports:
        unknown = set(ports) - set(scope)
        if unknown:
            raise PerWindowError(ErrorCode.INVALID_REQUEST, f"unknown browsers: {sorted(unknown)}")
        resolved_ports.update(ports)
    if len(set(resolved_ports.values())) != len(resolved_ports):
        raise PerWindowError(ErrorCode.INVALID_REQUEST, "inbound ports must be unique")
    for port in resolved_ports.values():
        if not 1 <= int(port) <= 65535:
            raise PerWindowError(ErrorCode.INVALID_REQUEST, f"invalid inbound port: {port}")

    return {
        "inbounds": _inbounds(resolved_ports, scope),
        "outbounds": [*_base_outbounds(), *(node.outbound for node in nodes)],
        "routing": {
            "domainStrategy": "IPIfNonMatch",
            "rules": _routing_rules(assignments, nodes, route_mode, scope),
        },
    }


def build_speedtest_config(pairs: list[tuple[Node, int]]) -> dict[str, Any]:
    """Build a throwaway config to probe every node through its own inbound.

    One SOCKS inbound per node, each routed (by inboundTag) exclusively to that
    node's outbound, so all nodes can be probed in parallel through a single
    temporary Xray instance without touching the browser-serving instance.
    """
    if not pairs:
        raise PerWindowError(ErrorCode.INVALID_REQUEST, "no nodes to test")
    ports = [port for _node, port in pairs]
    if len(set(ports)) != len(ports):
        raise PerWindowError(ErrorCode.INVALID_REQUEST, "speed test ports must be unique")

    inbounds: list[dict[str, Any]] = []
    rules: list[dict[str, Any]] = []
    for idx, (node, port) in enumerate(pairs):
        inbound_tag = f"speedtest-{idx}"
        inbounds.append(
            {
                "tag": inbound_tag,
                "listen": "127.0.0.1",
                "port": port,
                "protocol": "socks",
                "settings": {"auth": "noauth", "udp": False},
            }
        )
        rules.append({"type": "field", "inboundTag": [inbound_tag], "outboundTag": node.outbound_tag})

    return {
        # "direct" stays first: unmatched traffic never falls into a node.
        "outbounds": [{"tag": "direct", "protocol": "freedom"}, *(node.outbound for node, _ in pairs)],
        "inbounds": inbounds,
        "routing": {"domainStrategy": "IPIfNonMatch", "rules": rules},
    }
