"""Filesystem locations for FanVPN Private (env-overridable, testable).

Production layout (per the dev plan):
    %LOCALAPPDATA%\\FanVPNPrivate\\data\\      database + token
    %LOCALAPPDATA%\\FanVPNPrivate\\runtime\\   generated xray config
    %LOCALAPPDATA%\\FanVPNPrivate\\logs\\      service + xray logs

Frozen (PyInstaller) builds resolve everything relative to the executable so
the portable layout works from any directory.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

APP_NAME = "FanVPNPrivate"
SERVICE_PORT = 37651


def is_frozen() -> bool:
    """True when running inside a PyInstaller executable."""
    return bool(getattr(sys, "frozen", False))


def app_dir() -> Path:
    """Portable root: the directory of the running executable."""
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return package_root()


def package_root() -> Path:
    """Repository/package root (parent of the ``agent`` package), dev only."""
    return Path(__file__).resolve().parent.parent


def data_root() -> Path:
    """``%LOCALAPPDATA%\\FanVPNPrivate`` (or ``FANVPN_DATA_ROOT``)."""
    override = os.environ.get("FANVPN_DATA_ROOT")
    if override:
        return Path(override)
    local = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(local) / APP_NAME


def data_dir() -> Path:
    return Path(os.environ.get("FANVPN_DATA_DIR") or data_root() / "data")


def runtime_dir() -> Path:
    return Path(os.environ.get("FANVPN_RUNTIME_DIR") or data_root() / "runtime")


def logs_dir() -> Path:
    return Path(os.environ.get("FANVPN_LOGS_DIR") or data_root() / "logs")


def xray_path() -> Path:
    """Locate xray.exe: env, install dir, portable root, then the dev bundle."""
    override = os.environ.get("FANVPN_XRAY_PATH")
    if override:
        return Path(override)
    installed = Path(os.environ.get("LOCALAPPDATA") or "") / "Programs" / APP_NAME / "xray.exe"
    if installed.exists():
        return installed
    candidates = [app_dir() / "xray.exe"]
    if not is_frozen():
        candidates.append(package_root() / "Xray-windows-64" / "xray.exe")
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return candidates[0]
