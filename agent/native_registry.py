r"""Runtime registration of the native messaging hosts (HKCU, per user).

Chrome and Edge only launch ``NativeHost.exe`` after finding a host manifest
via ``HKCU\Software\{vendor}\NativeMessagingHosts\<name>``. Writing that key
is therefore done by the core service itself: the manifest JSON and the cmd
wrapper are generated into ``<portable>\native-host\`` with absolute paths,
so starting the service once (from the portable folder) keeps the
registration correct even after the folder is moved.

The portable build is multi-instance: every entry in ``paths.INSTANCES``
gets its own host name, its own wrapper (carrying ``--instance`` and its
service port) and its own HKCU key, all from this one package folder.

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
from typing import Protocol

import winreg

from agent import paths
from agent.errors import ErrorCode, PerWindowError
from agent.logger import get_logger

logger = get_logger("agent.native_registry")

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
    """Generated manifests/wrappers: next to the exe (portable), else data root."""
    return paths.hosts_dir()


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


def register_all(
    *,
    app_root: Path | None = None,
    out_dir: Path | None = None,
    registry: _RegistryBackend | None = None,
) -> dict[str, Path]:
    """(Re)generate host manifests for every instance and point HKCU at them.

    Idempotent: files are rewritten only when their content changed and
    registry values only when they differ.
    """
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
    for instance in paths.INSTANCES.values():
        _drop_legacy_host(backend, instance.browser)
        extension_id = _extension_id(root, instance.extension_dir)
        cmd_path = out / f"native-host-{instance.id}.cmd"
        manifest_path = out / f"{instance.host_name}.json"
        _write_cmd(cmd_path, exe, instance)
        _write_manifest(manifest_path, instance.host_name, cmd_path, extension_id)

        subkey = rf"{_REG_BASES[instance.browser]}\{instance.host_name}"
        if backend.get_default(subkey) != str(manifest_path):
            backend.set_default(subkey, str(manifest_path))
            logger.info("registered %s -> %s", instance.host_name, manifest_path)
        else:
            logger.debug("registration unchanged for %s", instance.host_name)
        written[instance.id] = manifest_path
    return written


def unregister_all(*, registry: _RegistryBackend | None = None) -> None:
    """Remove the HKCU registration entries of every instance; missing are skipped."""
    backend = registry or _WinregBackend()
    seen: set[str] = set()
    for instance in paths.INSTANCES.values():
        for host_name in (instance.host_name, LEGACY_HOST_NAMES[instance.browser]):
            subkey = rf"{_REG_BASES[instance.browser]}\{host_name}"
            if subkey in seen:
                continue
            seen.add(subkey)
            if backend.get_default(subkey) is None:
                logger.debug("not registered: %s", host_name)
                continue
            try:
                backend.delete(subkey)
            except OSError as exc:
                logger.warning("cannot unregister %s: %s", host_name, exc)
                continue
            logger.info("unregistered %s", host_name)


def _extension_id(root: Path, extension_dir: str) -> str:
    """Derive the stable extension ID from the manifest's public ``key``."""
    manifest_path = root / "extension" / extension_dir / "manifest.json"
    try:
        key = json.loads(manifest_path.read_text(encoding="utf-8"))["key"]
        der = base64.b64decode(key)
    except (OSError, KeyError, json.JSONDecodeError) as exc:
        raise PerWindowError(
            ErrorCode.SERVICE_UNAVAILABLE,
            f"cannot read extension public key from {manifest_path}: {exc}",
        ) from exc
    return hashlib.sha256(der).hexdigest()[:32].translate(_HEX_TO_LETTER)


def _write_cmd(path: Path, exe: Path, instance: paths.Instance) -> None:
    lines = [
        "@echo off",
        "REM Auto-generated by PerWindow core service; do not edit.",
        f'"{exe}" --browser {instance.browser} --instance {instance.id}'
        f" --service-url http://127.0.0.1:{instance.service_port}",
    ]
    data = ("\r\n".join(lines) + "\r\n").encode(_CMD_ENCODING)
    if not path.exists() or path.read_bytes() != data:
        path.write_bytes(data)
        logger.info("wrote %s", path)


def _write_manifest(
    path: Path,
    host_name: str,
    cmd_path: Path,
    extension_id: str,
) -> None:
    manifest = {
        "name": host_name,
        "description": f"PerWindow native messaging host ({host_name})",
        "path": str(cmd_path),
        "type": "stdio",
        "allowed_origins": [f"chrome-extension://{extension_id}/"],
    }
    data = (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    if not path.exists() or path.read_bytes() != data:
        path.write_bytes(data)
        logger.info("wrote %s", path)
