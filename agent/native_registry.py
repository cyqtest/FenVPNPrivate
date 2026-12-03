r"""Runtime registration of the native messaging hosts (HKCU, per user).

Chrome and Edge only launch ``NativeHost.exe`` after finding a host manifest
via ``HKCU\Software\{vendor}\NativeMessagingHosts\<name>``. Writing that key
is therefore done by the core service itself: the manifest JSON and the cmd
wrapper are generated into ``%LOCALAPPDATA%\PerWindow\native-host\`` with
absolute paths, so starting the service once (from the portable folder) keeps
the registration correct even after the folder is moved.

Dev builds (``python -m agent.main``) have no ``NativeHost.exe`` next to them
and are never registered; the development wrappers under
``installer/native-host/`` stay in charge there.
"""

from __future__ import annotations

import base64
import codecs
import hashlib
import json
from pathlib import Path
from typing import Protocol, Sequence

import winreg

from agent import paths
from agent.errors import ErrorCode, PerWindowError
from agent.logger import get_logger

logger = get_logger("agent.native_registry")

BROWSERS = ("chrome", "edge")
HOST_NAMES = {"chrome": "com.perwindow.chrome", "edge": "com.perwindow.edge"}
# Host ids used before the PerWindow rename. Dropped from HKCU on every
# register/unregister so stale entries can never launch the old build's
# wrapper from the old data directory.
LEGACY_HOST_NAMES = {"chrome": "com.fanvpnprivate.chrome", "edge": "com.fanvpnprivate.edge"}
_REG_BASES = {
    "chrome": r"Software\Google\Chrome\NativeMessagingHosts",
    "edge": r"Software\Microsoft\Edge\NativeMessagingHosts",
}

# cmd.exe interprets batch files in the ANSI code page; JSON manifests must
# stay UTF-8 (Chrome reads them as UTF-8).
_CMD_ENCODING = "mbcs" if codecs.lookup("mbcs") else "utf-8"

_HEX_TO_LETTER = str.maketrans("0123456789abcdef", "abcdefghijklmnop")


class _RegistryBackend(Protocol):
    """Minimal HKCU surface, injectable for tests."""

    def get_default(self, subkey: str) -> str | None: ...

    def set_default(self, subkey: str, value: str) -> None: ...

    def delete(self, subkey: str) -> None: ...


class _WinregBackend:
    def get_default(self, subkey: str) -> str | None:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, subkey, 0, winreg.KEY_READ) as key:
                value, _type = winreg.QueryValueEx(key, "")
        except OSError:
            return None
        return value if isinstance(value, str) else None

    def set_default(self, subkey: str, value: str) -> None:
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, subkey, 0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, "", 0, winreg.REG_SZ, value)

    def delete(self, subkey: str) -> None:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, subkey)


def hosts_dir() -> Path:
    """Generated manifests/wrappers live under the data root."""
    return paths.data_root() / "native-host"


def _drop_legacy_host(backend: _RegistryBackend, browser: str) -> None:
    """Remove the pre-rename HKCU entry for one browser; missing keys are skipped."""
    subkey = rf"{_REG_BASES[browser]}\{LEGACY_HOST_NAMES[browser]}"
    if backend.get_default(subkey) is None:
        logger.debug("no legacy registration: %s", subkey)
        return
    try:
        backend.delete(subkey)
    except OSError as exc:
        logger.warning("cannot remove legacy registration %s: %s", subkey, exc)
        return
    logger.info("removed legacy registration %s", subkey)


def register(
    browsers: Sequence[str] = BROWSERS,
    *,
    app_root: Path | None = None,
    out_dir: Path | None = None,
    service_port: int = paths.SERVICE_PORT,
    registry: _RegistryBackend | None = None,
) -> dict[str, Path]:
    """(Re)generate host manifests and point HKCU at them. Idempotent."""
    backend = registry or _WinregBackend()
    root = Path(app_root) if app_root else paths.app_dir()
    out = Path(out_dir) if out_dir else hosts_dir()

    exe = root / "NativeHost.exe"
    if not exe.exists():
        raise PerWindowError(
            ErrorCode.SERVICE_UNAVAILABLE,
            f"NativeHost.exe not found next to the service: {exe}",
        )
    out.mkdir(parents=True, exist_ok=True)

    written: dict[str, Path] = {}
    for browser in browsers:
        _drop_legacy_host(backend, browser)
        host_name = HOST_NAMES[browser]
        extension_id = _extension_id(root, browser)
        cmd_path = out / f"native-host-{browser}.cmd"
        manifest_path = out / f"{host_name}.json"
        _write_cmd(cmd_path, exe, browser, service_port)
        _write_manifest(manifest_path, host_name, browser, cmd_path, extension_id)

        subkey = rf"{_REG_BASES[browser]}\{host_name}"
        if backend.get_default(subkey) != str(manifest_path):
            backend.set_default(subkey, str(manifest_path))
            logger.info("registered %s -> %s", host_name, manifest_path)
        else:
            logger.debug("registration unchanged for %s", host_name)
        written[browser] = manifest_path
    return written


def unregister(browsers: Sequence[str] = BROWSERS, *, registry: _RegistryBackend | None = None) -> None:
    """Remove the HKCU registration entries; missing entries are skipped."""
    backend = registry or _WinregBackend()
    for browser in browsers:
        for host_name in (HOST_NAMES[browser], LEGACY_HOST_NAMES[browser]):
            subkey = rf"{_REG_BASES[browser]}\{host_name}"
            if backend.get_default(subkey) is None:
                logger.debug("not registered: %s", host_name)
                continue
            try:
                backend.delete(subkey)
            except OSError as exc:
                logger.warning("cannot unregister %s: %s", host_name, exc)
                continue
            logger.info("unregistered %s", host_name)


def _extension_id(root: Path, browser: str) -> str:
    """Derive the stable extension ID from the manifest's public ``key``."""
    manifest_path = root / "extension" / browser / "manifest.json"
    try:
        key = json.loads(manifest_path.read_text(encoding="utf-8"))["key"]
        der = base64.b64decode(key)
    except (OSError, KeyError, json.JSONDecodeError) as exc:
        raise PerWindowError(
            ErrorCode.SERVICE_UNAVAILABLE,
            f"cannot read extension public key from {manifest_path}: {exc}",
        ) from exc
    return hashlib.sha256(der).hexdigest()[:32].translate(_HEX_TO_LETTER)


def _write_cmd(path: Path, exe: Path, browser: str, port: int) -> None:
    lines = [
        "@echo off",
        "REM Auto-generated by PerWindow core service; do not edit.",
        f'"{exe}" --browser {browser} --service-url http://127.0.0.1:{port}',
    ]
    data = ("\r\n".join(lines) + "\r\n").encode(_CMD_ENCODING)
    if not path.exists() or path.read_bytes() != data:
        path.write_bytes(data)
        logger.info("wrote %s", path)


def _write_manifest(
    path: Path,
    host_name: str,
    browser: str,
    cmd_path: Path,
    extension_id: str,
) -> None:
    manifest = {
        "name": host_name,
        "description": f"PerWindow native messaging host ({browser})",
        "path": str(cmd_path),
        "type": "stdio",
        "allowed_origins": [f"chrome-extension://{extension_id}/"],
    }
    data = (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    if not path.exists() or path.read_bytes() != data:
        path.write_bytes(data)
        logger.info("wrote %s", path)
