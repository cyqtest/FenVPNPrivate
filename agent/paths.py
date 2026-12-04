r"""Filesystem locations for PerWindow (env-overridable, testable).

Production layout (per the dev plan): one data tree per instance inside the
portable folder, so several browser instances can run side by side:

    <portable>\perwindow-data\<instance>\data\      database + token
    <portable>\perwindow-data\<instance>\runtime\   generated xray config
    <portable>\perwindow-data\<instance>\logs\      service + xray logs
    <portable>\native-host\                          host manifests + wrappers

Frozen (PyInstaller) builds resolve everything relative to the executable so
the portable layout works from any directory. Development runs keep the
historical single-instance location under %LOCALAPPDATA%.
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path

APP_NAME = "PerWindow"
SERVICE_PORT = 37651
DEFAULT_INSTANCE = "chrome"


@dataclass(frozen=True)
class Instance:
    """One isolated service instance (one browser, one port set, one data tree)."""

    id: str  # selector passed as --instance
    browser: str  # trusted browser identity injected into actions
    host_name: str  # native messaging host name
    socks_port: int  # local Xray SOCKS inbound
    service_port: int  # local HTTP API port (doubles as the instance lock)
    extension_dir: str  # folder under extension/ whose key yields the extension id


#: Browsers of the same brand share one NativeMessagingHosts registry base, so
#: a second instance of the same browser needs its own host name AND ports.
INSTANCES: dict[str, Instance] = {
    inst.id: inst
    for inst in (
        Instance(
            id="chrome",
            browser="chrome",
            host_name="com.perwindow.chrome",
            socks_port=10808,
            service_port=37651,
            extension_dir="chrome",
        ),
        Instance(
            id="chrome-b",
            browser="chrome",
            host_name="com.perwindow.chrome.b",
            socks_port=10809,
            service_port=37652,
            extension_dir="chrome-b",
        ),
        Instance(
            id="edge",
            browser="edge",
            host_name="com.perwindow.edge",
            socks_port=10818,
            service_port=37653,
            extension_dir="edge",
        ),
        Instance(
            id="edge-b",
            browser="edge",
            host_name="com.perwindow.edge.b",
            socks_port=10819,
            service_port=37654,
            extension_dir="edge-b",
        ),
    )
}


def get_instance(instance_id: str | None = None) -> Instance:
    """Resolve an instance id (default: chrome); ValueError when unknown."""
    resolved = instance_id or DEFAULT_INSTANCE
    try:
        return INSTANCES[resolved]
    except KeyError:
        raise ValueError(f"unknown instance: {resolved}") from None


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


def data_root(instance_id: str | None = None) -> Path:
    """``%LOCALAPPDATA%\\PerWindow`` (or ``PERWINDOW_DATA_ROOT``).

    Frozen builds use one data tree per instance inside the portable folder;
    ``PERWINDOW_DATA_ROOT`` still wins when set (single shared tree).
    """
    override = os.environ.get("PERWINDOW_DATA_ROOT")
    if override:
        return Path(override)
    if is_frozen():
        return app_dir() / "perwindow-data" / (instance_id or DEFAULT_INSTANCE)
    local = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(local) / APP_NAME


def data_dir(instance_id: str | None = None) -> Path:
    return Path(os.environ.get("PERWINDOW_DATA_DIR") or data_root(instance_id) / "data")


def runtime_dir(instance_id: str | None = None) -> Path:
    return Path(os.environ.get("PERWINDOW_RUNTIME_DIR") or data_root(instance_id) / "runtime")


def logs_dir(instance_id: str | None = None) -> Path:
    return Path(os.environ.get("PERWINDOW_LOGS_DIR") or data_root(instance_id) / "logs")


def hosts_dir() -> Path:
    """Generated manifests/wrappers: next to the exe (portable), else data root."""
    if is_frozen():
        return app_dir() / "native-host"
    return data_root() / "native-host"


def xray_path() -> Path:
    """Locate xray.exe: env, install dir, portable root, then the dev bundle."""
    override = os.environ.get("PERWINDOW_XRAY_PATH")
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
