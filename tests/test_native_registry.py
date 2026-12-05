"""Tests for runtime native messaging host registration (agent.native_registry).

All registry access goes through an injectable fake backend; the real HKCU
hive is never touched.
"""

import json
import logging
import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agent import native_registry, paths  # noqa: E402
from agent.errors import PerWindowError  # noqa: E402
from agent.main import parse_args  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parent.parent
INSTANCE_IDS = ("chrome", "chrome-b", "edge", "edge-b")
HOST_NAMES = {
    "chrome": "com.perwindow.chrome",
    "chrome-b": "com.perwindow.chrome.b",
    "edge": "com.perwindow.edge",
    "edge-b": "com.perwindow.edge.b",
}
BROWSERS = {"chrome": "chrome", "chrome-b": "chrome", "edge": "edge", "edge-b": "edge"}
SERVICE_PORTS = {"chrome": 11988, "chrome-b": 11989, "edge": 11990, "edge-b": 11991}
SUBKEY_BASES = {
    "chrome": r"Software\Google\Chrome\NativeMessagingHosts",
    "edge": r"Software\Microsoft\Edge\NativeMessagingHosts",
}
SUBKEYS = {inst: rf"{SUBKEY_BASES[BROWSERS[inst]]}\{HOST_NAMES[inst]}" for inst in INSTANCE_IDS}
LEGACY_SUBKEYS = {
    "chrome": r"Software\Google\Chrome\NativeMessagingHosts\com.fanvpnprivate.chrome",
    "edge": r"Software\Microsoft\Edge\NativeMessagingHosts\com.fanvpnprivate.edge",
}
EXPECTED_IDS = {
    "chrome": "kpeebmgeingaflmmcahkfajhnnncmbfc",
    "edge": "fnoichlcijnfaggamomhciamjiebbpma",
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
        # Mirror winreg: deleting a missing key raises instead of passing.
        if subkey not in self.values:
            raise OSError(f"missing key: {subkey}")
        self.deletes.append(subkey)
        self.values.pop(subkey)


@pytest.fixture
def restore_instances():
    """load-instances style changes mutate the module table; restore it."""
    snapshot = dict(paths.INSTANCES)
    yield
    paths._install(list(snapshot.values()))  # noqa: SLF001


def make_app_root(tmp_path: Path) -> Path:
    """Fake portable root: NativeHost.exe + every variant's manifest (real keys)."""
    root = tmp_path / "portable"
    variants = {"chrome": "chrome", "chrome-b": "chrome", "edge": "edge", "edge-b": "edge"}
    for variant, base in variants.items():
        target = root / "extension" / variant
        target.mkdir(parents=True)
        source = json.loads(
            (REPO_ROOT / "extension" / base / "manifest.json").read_text(encoding="utf-8")
        )
        (target / "manifest.json").write_text(json.dumps(source), encoding="utf-8")
    (root / "NativeHost.exe").write_bytes(b"fake exe")
    return root


def test_register_all_generates_manifests_and_registry_entries(tmp_path) -> None:
    root = make_app_root(tmp_path)
    out = tmp_path / "native-host"
    fake = FakeRegistry()

    written = native_registry.register_all(app_root=root, out_dir=out, registry=fake)

    for inst_id in INSTANCE_IDS:
        manifest_path = out / f"{HOST_NAMES[inst_id]}.json"
        cmd_path = out / f"native-host-{inst_id}.cmd"
        assert written[inst_id] == manifest_path

        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        assert manifest["name"] == HOST_NAMES[inst_id]
        assert manifest["path"] == str(cmd_path)
        assert Path(manifest["path"]).is_absolute()
        assert manifest["allowed_origins"] == [
            f"chrome-extension://{EXPECTED_IDS[BROWSERS[inst_id]]}/"
        ]

        cmd_bytes = cmd_path.read_bytes()
        assert cmd_bytes.startswith(b"@echo off")
        assert cmd_bytes.count(b"\n") == cmd_bytes.count(b"\r\n")  # CRLF, no bare LF
        assert str(root / "NativeHost.exe").encode("utf-8", "surrogatepass") in cmd_bytes
        assert f"--browser {BROWSERS[inst_id]}".encode() in cmd_bytes
        assert f"--instance {inst_id}".encode() in cmd_bytes
        assert f"--service-url http://127.0.0.1:{SERVICE_PORTS[inst_id]}".encode() in cmd_bytes

        assert fake.values[SUBKEYS[inst_id]] == str(manifest_path)


def test_extension_id_derived_from_variant_manifest_key(tmp_path) -> None:
    root = make_app_root(tmp_path)
    for variant, base in {"chrome": "chrome", "chrome-b": "chrome", "edge": "edge"}.items():
        assert native_registry._extension_id(root, variant) == EXPECTED_IDS[base]  # noqa: SLF001


def test_register_all_is_idempotent(tmp_path) -> None:
    root = make_app_root(tmp_path)
    out = tmp_path / "native-host"
    fake = FakeRegistry()

    native_registry.register_all(app_root=root, out_dir=out, registry=fake)
    mtimes = {p: p.stat().st_mtime_ns for p in out.iterdir()}
    writes_after_first = len(fake.writes)

    native_registry.register_all(app_root=root, out_dir=out, registry=fake)

    assert len(fake.writes) == writes_after_first  # no registry rewrite
    for path, mtime in mtimes.items():
        assert path.stat().st_mtime_ns == mtime  # no file rewrite


def test_unregister_all_removes_only_our_entries(tmp_path) -> None:
    root = make_app_root(tmp_path)
    out = tmp_path / "native-host"
    fake = FakeRegistry()
    fake.set_default("Software\\SomeOtherApp\\Host", r"C:\elsewhere\host.json")

    native_registry.register_all(app_root=root, out_dir=out, registry=fake)
    native_registry.unregister_all(registry=fake, out_dir=out)

    assert all(subkey not in fake.values for subkey in SUBKEYS.values())
    assert fake.values["Software\\SomeOtherApp\\Host"] == r"C:\elsewhere\host.json"
    # 4 instance keys; the pre-rename legacy keys were never set here.
    assert len(fake.deletes) == 4


def test_register_all_removes_legacy_entries(tmp_path) -> None:
    """Entries from before the PerWindow rename must not survive a register."""
    root = make_app_root(tmp_path)
    fake = FakeRegistry()
    for subkey in LEGACY_SUBKEYS.values():
        fake.set_default(subkey, r"C:\old\FanVPNPrivate\native-host\host.json")

    native_registry.register_all(app_root=root, out_dir=tmp_path / "native-host", registry=fake)

    assert all(subkey not in fake.values for subkey in LEGACY_SUBKEYS.values())
    assert all(subkey in fake.values for subkey in SUBKEYS.values())


def test_unregister_all_removes_legacy_entries_too(tmp_path) -> None:
    root = make_app_root(tmp_path)
    out = tmp_path / "native-host"
    fake = FakeRegistry()
    for subkey in LEGACY_SUBKEYS.values():
        fake.set_default(subkey, r"C:\old\FanVPNPrivate\native-host\host.json")

    native_registry.register_all(app_root=root, out_dir=out, registry=fake)
    native_registry.unregister_all(registry=fake, out_dir=out)

    leftover = [k for k in list(SUBKEYS.values()) + list(LEGACY_SUBKEYS.values()) if k in fake.values]
    assert leftover == []


def test_register_all_requires_native_host_exe(tmp_path) -> None:
    root = make_app_root(tmp_path)
    (root / "NativeHost.exe").unlink()
    with pytest.raises(PerWindowError):
        native_registry.register_all(app_root=root, out_dir=tmp_path / "out", registry=FakeRegistry())


def test_register_all_requires_extension_key(tmp_path) -> None:
    root = make_app_root(tmp_path)
    # A brand base manifest without its key is a hard error: the extension ID
    # must stay stable. Variant manifests are repaired from the base instead.
    base = root / "extension" / "chrome" / "manifest.json"
    data = json.loads(base.read_text(encoding="utf-8"))
    del data["key"]
    base.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(PerWindowError):
        native_registry.register_all(app_root=root, out_dir=tmp_path / "out", registry=FakeRegistry())


def test_register_all_repairs_broken_variant_manifest(tmp_path) -> None:
    """A variant manifest that lost its key is repaired from the brand base."""
    root = make_app_root(tmp_path)
    manifest = root / "extension" / "chrome-b" / "manifest.json"
    data = json.loads(manifest.read_text(encoding="utf-8"))
    del data["key"]
    manifest.write_text(json.dumps(data), encoding="utf-8")

    native_registry.register_all(app_root=root, out_dir=tmp_path / "out", registry=FakeRegistry())

    repaired = json.loads(manifest.read_text(encoding="utf-8"))
    assert "key" in repaired


def test_register_all_materializes_new_variant_from_table(tmp_path, restore_instances) -> None:
    """A row added to the instance table gets its extension folder generated
    from the brand base folder at registration time."""
    root = make_app_root(tmp_path)
    shutil.rmtree(root / "extension" / "chrome-b")
    paths._install(  # noqa: SLF001
        [
            *paths.INSTANCES.values(),
            paths.Instance(
                id="chrome-c",
                browser="chrome",
                host_name="com.perwindow.chrome.c",
                socks_port=11892,
                service_port=11992,
                extension_dir="chrome-c",
            ),
        ]
    )

    written = native_registry.register_all(app_root=root, out_dir=tmp_path / "out", registry=FakeRegistry())

    assert set(written) == {"chrome", "chrome-b", "edge", "edge-b", "chrome-c"}
    assert (root / "extension" / "chrome-b" / "config.js").exists()
    config = (root / "extension" / "chrome-c" / "config.js").read_text(encoding="utf-8")
    assert 'nativeHostName: "com.perwindow.chrome.c"' in config
    assert 'browserId: "chrome"' in config
    assert "socksPort: 11892" in config
    manifest = json.loads((tmp_path / "out" / "com.perwindow.chrome.c.json").read_text(encoding="utf-8"))
    assert manifest["allowed_origins"] == ["chrome-extension://kpeebmgeingaflmmcahkfajhnnncmbfc/"]


def test_register_all_removes_stale_hosts(tmp_path) -> None:
    """Hosts no longer in the instance table lose their files and HKCU keys;
    other apps' entries are never touched."""
    root = make_app_root(tmp_path)
    out = tmp_path / "native-host"
    fake = FakeRegistry()
    out.mkdir(parents=True)
    stale_manifest = out / "com.perwindow.chrome.old.json"
    stale_manifest.write_text(
        json.dumps(
            {
                "name": "com.perwindow.chrome.old",
                "path": str(out / "native-host-chrome-old.cmd"),
            }
        ),
        encoding="utf-8",
    )
    (out / "native-host-chrome-old.cmd").write_bytes(b"@echo off")
    stale_key = r"Software\Google\Chrome\NativeMessagingHosts\com.perwindow.chrome.old"
    fake.set_default(stale_key, str(stale_manifest))
    other_key = r"Software\Google\Chrome\NativeMessagingHosts\com.other.tool"
    fake.set_default(other_key, r"C:\elsewhere\other.json")

    native_registry.register_all(app_root=root, out_dir=out, registry=fake)

    assert stale_key not in fake.values
    assert not stale_manifest.exists()
    assert not (out / "native-host-chrome-old.cmd").exists()
    assert fake.values[other_key] == r"C:\elsewhere\other.json"


def test_main_register_hosts_flag_fails_cleanly_in_dev(tmp_path, monkeypatch) -> None:
    """Dev tree has no NativeHost.exe: CLI registration must exit 4 without side effects."""
    monkeypatch.setattr(paths, "app_dir", lambda: tmp_path / "empty")
    monkeypatch.setattr(paths, "logs_dir", lambda instance_id=None: tmp_path / "logs")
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
    assert args.instance == "chrome"
    assert parse_args(["--no-register-hosts"]).no_register_hosts is True
    assert parse_args(["--instance", "chrome-b"]).instance == "chrome-b"
