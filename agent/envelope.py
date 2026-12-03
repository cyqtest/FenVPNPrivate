"""Unified JSON response envelopes for the Core Service."""

from __future__ import annotations

from typing import Any

from agent.errors import ErrorCode


def ok(data: Any = None) -> dict[str, Any]:
    """Success envelope."""
    return {"success": True, "code": str(ErrorCode.OK), "message": "OK", "data": data}


def fail(code: str, message: str) -> dict[str, Any]:
    """Failure envelope; ``code`` is one of :class:`ErrorCode`."""
    return {"success": False, "code": str(code), "message": message, "data": None}
