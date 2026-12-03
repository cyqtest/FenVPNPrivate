"""VMess URI parser producing an Xray outbound."""

from __future__ import annotations

import json
from typing import Any

from agent.models import Node
from agent.protocols.base import (
    b64decode_text,
    build_stream_settings,
    invalid,
    require,
)


def parse_vmess(uri: str, node_id: str, name: str | None = None) -> Node:
    """Parse a ``vmess://`` URI into a :class:`Node`."""
    payload = uri.split("://", 1)[1].strip()
    try:
        data = json.loads(b64decode_text(payload))
    except json.JSONDecodeError as exc:
        raise invalid("invalid vmess json") from exc
    if not isinstance(data, dict):
        raise invalid("invalid vmess payload")

    host = require(str(data.get("add") or ""), "add")
    user_id = require(str(data.get("id") or ""), "id")
    try:
        port = int(data.get("port"))
        alter_id = int(data.get("aid") or 0)
    except (TypeError, ValueError) as exc:
        raise invalid("invalid vmess port or alterId") from exc

    tls = str(data.get("tls") or "").lower()
    security = "tls" if tls in ("tls", "reality") else "none"
    params = {
        "host": str(data.get("host") or ""),
        "path": str(data.get("path") or ""),
        "sni": str(data.get("sni") or ""),
        "alpn": str(data.get("alpn") or ""),
        "fp": str(data.get("fp") or ""),
        "headerType": str(data.get("type") or ""),
    }
    stream = build_stream_settings(str(data.get("net") or "tcp"), security, params)

    outbound: dict[str, Any] = {
        "tag": f"node-{node_id}",
        "protocol": "vmess",
        "settings": {
            "vnext": [
                {
                    "address": host,
                    "port": port,
                    "users": [
                        {
                            "id": user_id,
                            "alterId": alter_id,
                            "security": str(data.get("scy") or "auto"),
                        }
                    ],
                }
            ]
        },
        "streamSettings": stream,
    }
    node_name = name if name is not None else (str(data.get("ps") or "") or host)
    return Node(
        id=node_id,
        name=node_name,
        protocol="vmess",
        server=host,
        port=port,
        outbound=outbound,
    )
