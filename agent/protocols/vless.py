"""VLESS URI parser producing an Xray outbound."""

from __future__ import annotations

from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

from agent.models import Node
from agent.protocols.base import build_stream_settings, invalid, require


def parse_vless(uri: str, node_id: str, name: str | None = None) -> Node:
    """Parse a ``vless://`` URI into a :class:`Node`."""
    parts = urlsplit(uri)
    user_id = require(unquote(parts.username or ""), "uuid")
    host = require(parts.hostname or "", "address")
    try:
        port = parts.port
    except ValueError as exc:
        raise invalid("invalid port") from exc
    if port is None:
        raise invalid("missing port")

    query = parse_qs(parts.query, keep_blank_values=True)
    params = {key: values[0] for key, values in query.items()}
    stream = build_stream_settings(
        params.get("type", "tcp"), params.get("security", "none"), params
    )

    user: dict[str, Any] = {
        "id": user_id,
        "encryption": params.get("encryption") or "none",
    }
    flow = params.get("flow")
    if flow:
        user["flow"] = flow

    outbound: dict[str, Any] = {
        "tag": f"node-{node_id}",
        "protocol": "vless",
        "settings": {"vnext": [{"address": host, "port": port, "users": [user]}]},
        "streamSettings": stream,
    }
    node_name = name if name is not None else (unquote(parts.fragment) or host)
    return Node(
        id=node_id,
        name=node_name,
        protocol="vless",
        server=host,
        port=port,
        outbound=outbound,
    )
