"""Unified node model shared by protocol parsers and config generation."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class Node:
    """A normalized proxy node."""

    id: str
    name: str
    protocol: str
    server: str
    port: int
    outbound: dict[str, Any] = field(default_factory=dict)
    #: Subscription origin shown in the UI: URL host, or "manual" for
    # single-node imports and pasted content (never the full URL, which
    # embeds credential tokens).
    source: str = "manual"

    def __post_init__(self) -> None:
        if not self.id:
            raise ValueError("node id is required")
        if not self.server:
            raise ValueError("node server is required")
        if not 1 <= self.port <= 65535:
            raise ValueError(f"invalid port: {self.port}")

    @property
    def outbound_tag(self) -> str:
        """Outbound tag used in generated Xray routing rules."""
        return f"node-{self.id}"
