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

import json
import os
import re
import sys
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from agent.errors import ErrorCode, PerWindowError

APP_NAME = "PerWindow"
DEFAULT_INSTANCE = "chrome"
SUPPORTED_BROWSERS = ("chrome", "edge")

#: id is also a folder name and part of CLI arguments: keep it strict.
_ID_RE = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,30}[a-z0-9])?")
_HOST_NAME_RE = re.compile(r"[a-z0-9](?:[a-z0-9.-]{0,61}[a-z0-9])?")


@dataclass(frozen=True)
class Instance:
    """One isolated service instance (one browser, one port set, one data tree)."""

    id: str  # selector passed as --instance
    browser: str  # trusted browser identity injected into actions
    host_name: str  # native messaging host name
    socks_port: int  # local Xray SOCKS inbound
    service_port: int  # local HTTP API port (doubles as the instance lock)
    extension_dir: str  # folder under extension/ whose key yields the extension id


def default_instances() -> tuple[Instance, ...]:
    """Built-in fallback for ``instances.json``.

    SOCKS = 11888 + n and service = 11988 + n: both bands sit below the
    Windows dynamic (ephemeral) port range and clear of common proxy tools
    (v2rayN defaults to 10808/10809, Clash to 7890/7891).
    """
    return (
        Instance(
            id="chrome",
            browser="chrome",
            host_name="com.perwindow.chrome",
            socks_port=11888,
            service_port=11988,
            extension_dir="chrome",
        ),
        Instance(
            id="chrome-b",
            browser="chrome",
            host_name="com.perwindow.chrome.b",
            socks_port=11889,
            service_port=11989,
            extension_dir="chrome-b",
        ),
        Instance(
            id="edge",
            browser="edge",
            host_name="com.perwindow.edge",
            socks_port=11890,
            service_port=11990,
            extension_dir="edge",
        ),
        Instance(
            id="edge-b",
            browser="edge",
            host_name="com.perwindow.edge.b",
            socks_port=11891,
            service_port=11991,
            extension_dir="edge-b",
        ),
    )


#: Populated at startup by :func:`load_instances`; pre-filled with the built-in
#: defaults so imports never see an empty table (tests, tooling).
INSTANCES: dict[str, Instance] = {inst.id: inst for inst in default_instances()}


def get_instance(instance_id: str | None = None) -> Instance:
    """Resolve an instance id (default: chrome); ValueError when unknown."""
    resolved = instance_id or DEFAULT_INSTANCE
    try:
        return INSTANCES[resolved]
    except KeyError:
        raise ValueError(f"unknown instance: {resolved}") from None


def instances_file(app_root: Path | None = None) -> Path:
    """The editable instance table. Frozen: next to the exe; dev: data root."""
    if app_root is not None:
        return Path(app_root) / "instances.json"
    if is_frozen():
        return app_dir() / "instances.json"
    return data_root() / "instances.json"


def serialize_instances(instances: Iterable[Instance]) -> str:
    """Canonical ``instances.json`` text (also used to ship the default table)."""
    payload = {
        "instances": [
            {
                "id": inst.id,
                "browser": inst.browser,
                "host_name": inst.host_name,
                "socks_port": inst.socks_port,
                "service_port": inst.service_port,
            }
            for inst in instances
        ]
    }
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"


def load_instances(app_root: Path | None = None) -> None:
    """Load ``instances.json`` into :data:`INSTANCES`, writing the built-in
    defaults when the file is missing (frozen builds only, so customers can
    see and edit the table).

    A malformed table raises :class:`PerWindowError` instead of being ignored:
    a wrong table would route one browser's traffic and data into another
    instance's.
    """
    file = instances_file(app_root)
    if not file.exists():
        _install(default_instances())
        if is_frozen():
            _write_instances_file(file, default_instances())
        return

    try:
        raw = json.loads(file.read_text(encoding="utf-8"))
    except OSError as exc:
        raise PerWindowError(ErrorCode.INVALID_REQUEST, f"cannot read {file}: {exc}") from exc
    except UnicodeDecodeError as exc:
        raise PerWindowError(ErrorCode.INVALID_REQUEST, f"{file} must be UTF-8: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise PerWindowError(ErrorCode.INVALID_REQUEST, f"{file} is not valid JSON: {exc}") from exc
    _install(_parse_instances(raw, file))


def _write_instances_file(file: Path, instances: Iterable[Instance]) -> None:
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(serialize_instances(instances), encoding="utf-8")


def _install(instances: Iterable[Instance]) -> None:
    INSTANCES.clear()
    INSTANCES.update({inst.id: inst for inst in instances})


def _parse_instances(raw: object, file: Path) -> list[Instance]:
    def bad(message: str) -> PerWindowError:
        return PerWindowError(ErrorCode.INVALID_REQUEST, f"{file}: {message}")

    rows = raw.get("instances") if isinstance(raw, dict) else None
    if not isinstance(rows, list) or not rows:
        raise bad('"instances" must be a non-empty list')

    instances: list[Instance] = []
    ids: set[str] = set()
    hosts: set[str] = set()
    socks_ports: set[int] = set()
    service_ports: set[int] = set()
    for index, row in enumerate(rows, 1):
        where = f"instances[{index}]"
        if not isinstance(row, dict):
            raise bad(f"{where} must be an object")
        instance_id = row.get("id")
        browser = row.get("browser")
        host_name = row.get("host_name")
        socks_port = row.get("socks_port")
        service_port = row.get("service_port")
        if not isinstance(instance_id, str) or not _ID_RE.fullmatch(instance_id):
            raise bad(f"{where}.id must be lowercase letters, digits and hyphens: {instance_id!r}")
        if browser not in SUPPORTED_BROWSERS:
            raise bad(f"{where}.browser must be one of {SUPPORTED_BROWSERS}: {browser!r}")
        if not isinstance(host_name, str) or not _HOST_NAME_RE.fullmatch(host_name):
            raise bad(f"{where}.host_name must be a lowercase DNS-like name: {host_name!r}")
        for field, value in (("socks_port", socks_port), ("service_port", service_port)):
            if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 65535:
                raise bad(f"{where}.{field} must be an integer between 1 and 65535: {value!r}")
        if instance_id in ids:
            raise bad(f"{where}.id is not unique: {instance_id}")
        ids.add(instance_id)
        if host_name in hosts:
            raise bad(f"{where}.host_name is not unique: {host_name}")
        hosts.add(host_name)
        if socks_port in socks_ports:
            raise bad(f"{where}.socks_port is not unique: {socks_port}")
        socks_ports.add(socks_port)
        if service_port in service_ports:
            raise bad(f"{where}.service_port is not unique: {service_port}")
        service_ports.add(service_port)
        instances.append(
            Instance(
                id=instance_id,
                browser=browser,
                host_name=host_name,
                socks_port=socks_port,
                service_port=service_port,
                extension_dir=instance_id,
            )
        )
    return instances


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
