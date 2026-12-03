"""Stable error codes and the base exception for FanVPN Private."""

from __future__ import annotations

from enum import StrEnum


class ErrorCode(StrEnum):
    """Error codes shared by Core Service responses and logs."""

    OK = "OK"
    INVALID_REQUEST = "INVALID_REQUEST"
    NODE_NOT_FOUND = "NODE_NOT_FOUND"
    NODE_INVALID = "NODE_INVALID"
    NODE_IN_USE = "NODE_IN_USE"
    XRAY_NOT_FOUND = "XRAY_NOT_FOUND"
    XRAY_CONFIG_INVALID = "XRAY_CONFIG_INVALID"
    XRAY_START_FAILED = "XRAY_START_FAILED"
    PROXY_TEST_FAILED = "PROXY_TEST_FAILED"
    BROWSER_NOT_SUPPORTED = "BROWSER_NOT_SUPPORTED"
    SERVICE_UNAVAILABLE = "SERVICE_UNAVAILABLE"
    AUTH_FAILED = "AUTH_FAILED"


class FanVPNError(Exception):
    """Base exception carrying a stable :class:`ErrorCode`."""

    def __init__(self, code: ErrorCode, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
