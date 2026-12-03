"""Tests for runtime native messaging host registration (agent.native_registry).

All registry access goes through an injectable fake backend; the real HKCU
hive is never touched.
"""

import json
import logging
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agent import native_registry, paths  # noqa: E402
from agent.errors import PerWindowError  # noqa: E402
from agent.main import parse_args  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parent.parent
EXPECTED_IDS = {
    "chrome": "kpeebmgeingaflmmcahkfajhnnncmbfc",
    "edge": "fnoichlcijnfaggamomhciamjiebbpma",
}
SUBKEYS = {
    "chrome": r"Software\Google\Chrome\NativeMessagingHosts\com.perwindow.chrome",
    "edge": r"Software\Microsoft\Edge\NativeMessagingHosts\com.perwindow.edge",
}
LEGACY_SUBKEYS = {
    "chrome": r"Software\Google\Chrome\NativeMessagingHosts\com.fanvpnprivate.chrome",
    "edge": r"Software\Microsoft\Edge\NativeMessagingHosts\com.fanvpnprivate.edge",
}


class FakeRegistry:
    def __init__(self) -> None:
        self.values: dict[str, str] = {}
        self.writes: list[str] = []
        self.deletes: list[str] = []

    def get_default(self, subkey: str) -> str | None:
        return self.values.get(subkey)

    def set_default(self, subkey: str, value: str) -> None:
        self.writes.append(subkey)
        self.values[subkey] = value

    def delete(self, subkey: str) -> None:
        self.deletes.append(subkey)
        self.values.pop(subkey)


def make_app_root(tmp_path: Path) -> Path:
    """Fake portable root: NativeHost.exe + both extension manifests (real keys)."""
    root = tmp_path / "portable"
    for browser in ("chrome", "edge"):
        target = root / "extension" / browser
        target.mkdir(parents=True)
        source = json.loads(
            (REPO_ROOT / "extension" / browser / "manifest.json").read_text(encoding="utf-8")
        )
        (target / "manifest.json").write_text(json.dumps(source), encoding="utf-8")
    (root / "NativeHost.exe").write_bytes(b"fake exe")
    return root


def test_register_generates_manifests_and_registry_entries(tmp_path) -> None:
    root = make_app_root(tmp_path)
    out = tmp_path / "native-host"
    fake = FakeRegistry()

    written = native_registry.register(app_root=root, out_dir=out, registry=fake)

    for browser in ("chrome", "edge"):
        manifest_path = out / f"com.perwindow.{browser}.json"
        cmd_path = out / f"native-host-{browser}.cmd"
        assert written[browser] == manifest_path

        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        assert manifest["name"] == f"com.perwindow.{browser}"
        assert manifest["path"] == str(cmd_path)
        assert Path(manifest["path"]).is_absolute()
        assert manifest["allowed_origins"] == [f"chrome-extension://{EXPECTED_IDS[browser]}/"]

        cmd_bytes = cmd_path.read_bytes()
        assert cmd_bytes.startswith(b"@echo off")
        assert cmd_bytes.count(b"\n") == cmd_bytes.count(b"\r\n")  # CRLF, no bare LF
        assert str(root / "NativeHost.exe").encode("utf-8", "surrogatepass") in cmd_bytes
        assert f"--browser {browser}".encode() in cmd_bytes
        assert b"--service-url http://127.0.0.1:37651" in cmd_bytes

        assert fake.values[SUBKEYS[browser]] == str(manifest_path)


def test_extension_id_derived_from_manifest_key(tmp_path) -> None:
    root = make_app_root(tmp_path)
    for browser in ("chrome", "edge"):
        assert native_registry._extension_id(root, browser) == EXPECTED_IDS[browser]


def test_register_is_idempotent(tmp_path) -> None:
    root = make_app_root(tmp_path)
    out = tmp_path / "native-host"
    fake = FakeRegistry()

    native_registry.register(app_root=root, out_dir=out, registry=fake)
    mtimes = {p: p.stat().st_mtime_ns for p in out.iterdir()}
    writes_after_first = len(fake.writes)

    native_registry.register(app_root=root, out_dir=out, registry=fake)

    assert len(fake.writes) == writes_after_first  # no registry rewrite
    for path, mtime in mtimes.items():
        assert path.stat().st_mtime_ns == mtime  # no file rewrite


def test_unregister_removes_only_our_entries(tmp_path) -> None:
    root = make_app_root(tmp_path)
    fake = FakeRegistry()
    fake.set_default("Software\\SomeOtherApp\\Host", r"C:\elsewhere\host.json")

    native_registry.register(app_root=root, out_dir=tmp_path / "native-host", registry=fake)
    native_registry.unregister(registry=fake)

    assert all(subkey not in fake.values for subkey in SUBKEYS.values())
    assert fake.values["Software\\SomeOtherApp\\Host"] == r"C:\elsewhere\host.json"
    assert len(fake.deletes) == 2


def test_register_removes_legacy_entries(tmp_path) -> None:
    """Entries from before the PerWindow rename must not survive a register."""
    root = make_app_root(tmp_path)
    fake = FakeRegistry()
    for subkey in LEGACY_SUBKEYS.values():
        fake.set_default(subkey, r"C:\old\FanVPNPrivate\native-host\host.json")

    native_registry.register(app_root=root, out_dir=tmp_path / "native-host", registry=fake)

    assert all(subkey not in fake.values for subkey in LEGACY_SUBKEYS.values())
    assert all(subkey in fake.values for subkey in SUBKEYS.values())


def test_unregister_removes_legacy_entries_too(tmp_path) -> None:
    root = make_app_root(tmp_path)
    fake = FakeRegistry()
    for subkey in LEGACY_SUBKEYS.values():
        fake.set_default(subkey, r"C:\old\FanVPNPrivate\native-host\host.json")

    native_registry.register(app_root=root, out_dir=tmp_path / "native-host", registry=fake)
    native_registry.unregister(registry=fake)

    leftover = [k for k in list(SUBKEYS.values()) + list(LEGACY_SUBKEYS.values()) if k in fake.values]
    assert leftover == []


def test_register_requires_native_host_exe(tmp_path) -> None:
    root = make_app_root(tmp_path)
    (root / "NativeHost.exe").unlink()
    with pytest.raises(PerWindowError):
        native_registry.register(app_root=root, out_dir=tmp_path / "out", registry=FakeRegistry())


def test_register_requires_extension_key(tmp_path) -> None:
    root = make_app_root(tmp_path)
    manifest = root / "extension" / "chrome" / "manifest.json"
    data = json.loads(manifest.read_text(encoding="utf-8"))
    del data["key"]
    manifest.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(PerWindowError):
        native_registry.register(app_root=root, out_dir=tmp_path / "out", registry=FakeRegistry())


def test_main_register_hosts_flag_fails_cleanly_in_dev(tmp_path, monkeypatch) -> None:
    """Dev tree has no NativeHost.exe: CLI registration must exit 4 without side effects."""
    monkeypatch.setattr(paths, "app_dir", lambda: tmp_path / "empty")
    monkeypatch.setattr(paths, "logs_dir", lambda: tmp_path / "logs")
    from agent import main as main_module

    root_logger = logging.getLogger()
    original_level = root_logger.level
    try:
        assert main_module.main(["--register-hosts"]) == 4
    finally:
        # configure_logging installs global handlers once; remove them again so
        # later tests (test_smoke) can configure their own log directory.
        for handler in root_logger.handlers[:]:
            if getattr(handler, "name", "") == "perwindow":
                root_logger.removeHandler(handler)
                handler.close()
        root_logger.setLevel(original_level)


def test_parse_args_registration_flags_default_off() -> None:
    args = parse_args([])
    assert args.register_hosts is False
    assert args.unregister_hosts is False
    assert args.no_register_hosts is False
    assert parse_args(["--no-register-hosts"]).no_register_hosts is True
