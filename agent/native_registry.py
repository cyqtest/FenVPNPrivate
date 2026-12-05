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
import filecmp
import hashlib
import json
import shutil
from collections.abc import Iterable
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
    """(Re)generate every instance's extension folder, host manifests and HKCU
    entries.

    Per-instance folders (``extension/<id>``) are synced from the brand base
    folder (``extension/chrome`` / ``extension/edge``) and their ``config.js``
    is generated from the instance table, so the table stays the single source
    of truth for host name and SOCKS port. Idempotent: files are rewritten only
    when their content changed and registry values only when they differ.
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
    instances = list(paths.INSTANCES.values())
    _materialize_variants(root, instances)
    out.mkdir(parents=True, exist_ok=True)

    written: dict[str, Path] = {}
    for instance in instances:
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

    _drop_stale_hosts(
        backend,
        out,
        live_hosts={instance.host_name for instance in instances},
        live_wrappers={f"native-host-{instance.id}.cmd" for instance in instances},
        include_legacy=False,
    )
    return written


def unregister_all(
    *,
    registry: _RegistryBackend | None = None,
    out_dir: Path | None = None,
) -> None:
    """Remove every registration and generated host file this package wrote."""
    backend = registry or _WinregBackend()
    out = Path(out_dir) if out_dir else hosts_dir()
    _drop_stale_hosts(
        backend,
        out,
        live_hosts=set(),
        live_wrappers=set(),
        include_legacy=True,
    )


def _materialize_variants(root: Path, instances: Iterable[paths.Instance]) -> None:
    """Sync every instance's extension folder from its brand base folder.

    The brand base folders (``extension/chrome`` / ``extension/edge``) ship
    with the package; ``config.js`` is generated from the instance table so
    the table stays the single source of truth for host name and SOCKS port.
    A variant manifest that lost its key is repaired from the base folder,
    which keeps the extension ID stable.
    """
    for instance in instances:
        base = root / "extension" / instance.browser
        target = root / "extension" / instance.extension_dir
        if not (base / "manifest.json").exists():
            raise PerWindowError(
                ErrorCode.SERVICE_UNAVAILABLE,
                f"brand base folder is missing its manifest: {base}",
            )
        for source in sorted(base.rglob("*")):
            if source.is_dir():
                continue
            destination = target / source.relative_to(base)
            destination.parent.mkdir(parents=True, exist_ok=True)
            if not destination.exists() or not filecmp.cmp(source, destination, shallow=False):
                shutil.copy2(source, destination)
        _write_variant_config(target, instance)


def _write_variant_config(target: Path, instance: paths.Instance) -> None:
    config = target / "config.js"
    data = (
        "// Per-browser build configuration. Generated for the "
        f'"{instance.id}" variant; do not edit.\n'
        "// The instance table (instances.json) is the source of truth.\n"
        "export const PERWINDOW = {\n"
        f'  nativeHostName: "{instance.host_name}",\n'
        f'  browserId: "{instance.browser}",\n'
        f"  socksPort: {instance.socks_port},\n"
        "  requestTimeoutMs: 90000,\n"
        '  proxyHost: "127.0.0.1",\n'
        "};\n"
    ).encode("utf-8")
    if not config.exists() or config.read_bytes() != data:
        config.write_bytes(data)
        logger.info("wrote %s", config)


def _drop_stale_hosts(
    backend: _RegistryBackend,
    out: Path,
    *,
    live_hosts: set[str],
    live_wrappers: set[str],
    include_legacy: bool,
) -> None:
    """Remove generated files and HKCU entries of hosts that are no longer in
    the instance table (e.g. after a row was deleted). Only manifests inside
    ``out`` count as ours; other apps' entries are never touched.
    """
    removed: list[str] = []
    if out.exists():
        for file in sorted(out.glob("*.json")):
            try:
                name = json.loads(file.read_text(encoding="utf-8")).get("name")
            except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                name = None
            if isinstance(name, str) and name not in live_hosts:
                file.unlink(missing_ok=True)
                removed.append(name)
        for wrapper in sorted(out.glob("*.cmd")):
            if wrapper.name not in live_wrappers:
                wrapper.unlink(missing_ok=True)
    for name in removed:
        # The registry base is derived from the table, not the name, so try
        # both; deleting a missing key is skipped by the backend callers.
        for base in _REG_BASES.values():
            try:
                backend.delete(rf"{base}\{name}")
            except (OSError, KeyError):
                pass
    if include_legacy:
        for browser in _REG_BASES:
            _drop_legacy_host(backend, browser)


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
