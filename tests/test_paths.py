"""Tests for default filesystem locations (env overrides)."""

import json
import sys
from pathlib import Path

import pytest

from agent import paths
from agent.errors import PerWindowError

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows-only")


def test_data_root_override(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("PERWINDOW_DATA_ROOT", str(tmp_path / "root"))
    assert paths.data_dir() == tmp_path / "root" / "data"
    assert paths.runtime_dir() == tmp_path / "root" / "runtime"
    assert paths.logs_dir() == tmp_path / "root" / "logs"


def test_direct_env_overrides(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("PERWINDOW_DATA_DIR", str(tmp_path / "d"))
    monkeypatch.setenv("PERWINDOW_RUNTIME_DIR", str(tmp_path / "r"))
    monkeypatch.setenv("PERWINDOW_LOGS_DIR", str(tmp_path / "l"))
    assert paths.data_dir() == tmp_path / "d"
    assert paths.runtime_dir() == tmp_path / "r"
    assert paths.logs_dir() == tmp_path / "l"


def test_xray_path_env_override(tmp_path, monkeypatch) -> None:
    fake = tmp_path / "xray.exe"
    monkeypatch.setenv("PERWINDOW_XRAY_PATH", str(fake))
    assert paths.xray_path() == fake


def test_xray_path_falls_back_to_bundle(monkeypatch) -> None:
    monkeypatch.delenv("PERWINDOW_XRAY_PATH", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(Path("Z:/no-such-place")))
    assert paths.xray_path() == paths.package_root() / "Xray-windows-64" / "xray.exe"


def test_frozen_resolves_relative_to_executable(monkeypatch) -> None:
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert paths.is_frozen() is True
    assert paths.app_dir() == Path(sys.executable).resolve().parent


def test_xray_path_frozen_prefers_app_dir(tmp_path, monkeypatch) -> None:
    fake_exe = tmp_path / "CoreService.exe"
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(fake_exe))
    monkeypatch.delenv("PERWINDOW_XRAY_PATH", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(Path("Z:/no-such-place")))
    assert paths.xray_path() == tmp_path / "xray.exe"


def test_instance_table_is_complete_and_unique() -> None:
    assert set(paths.INSTANCES) == {"chrome", "chrome-b", "edge", "edge-b"}
    service_ports = [inst.service_port for inst in paths.INSTANCES.values()]
    socks_ports = [inst.socks_port for inst in paths.INSTANCES.values()]
    host_names = [inst.host_name for inst in paths.INSTANCES.values()]
    assert len(set(service_ports)) == len(service_ports)
    assert len(set(socks_ports)) == len(socks_ports)
    assert len(set(host_names)) == len(host_names)
    assert paths.INSTANCES["chrome"].browser == "chrome"
    assert paths.INSTANCES["chrome-b"].browser == "chrome"
    assert paths.INSTANCES["edge"].browser == "edge"
    assert paths.INSTANCES["edge-b"].host_name == "com.perwindow.edge.b"
    # The bands start at 11888/11988: clear of v2rayN's 10808/10809 defaults
    # and below the Windows dynamic (ephemeral) port range.
    assert sorted(socks_ports) == [11888, 11889, 11890, 11891]
    assert sorted(service_ports) == [11988, 11989, 11990, 11991]


def test_get_instance_resolves_and_rejects() -> None:
    assert paths.get_instance().id == "chrome"
    assert paths.get_instance("edge-b") is paths.INSTANCES["edge-b"]
    with pytest.raises(ValueError):
        paths.get_instance("nope")


@pytest.fixture
def restore_instances():
    """load_instances() mutates the module table; restore it after the test."""
    snapshot = dict(paths.INSTANCES)
    yield
    paths._install(list(snapshot.values()))  # noqa: SLF001


def test_instances_file_location(tmp_path, monkeypatch) -> None:
    assert paths.instances_file(tmp_path) == tmp_path / "instances.json"
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "CoreService.exe"))
    assert paths.instances_file() == tmp_path / "instances.json"
    monkeypatch.setattr(sys, "frozen", False, raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(Path("Z:/no-such-place")))
    assert paths.instances_file() == Path("Z:/no-such-place") / "PerWindow" / "instances.json"


def test_load_instances_missing_file_installs_defaults(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(sys, "frozen", False, raising=False)  # dev: no file written
    paths.load_instances(tmp_path)
    assert set(paths.INSTANCES) == {"chrome", "chrome-b", "edge", "edge-b"}
    assert not (tmp_path / "instances.json").exists()


def test_load_instances_missing_file_frozen_writes_defaults(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "CoreService.exe"))
    monkeypatch.delenv("PERWINDOW_DATA_ROOT", raising=False)
    paths.load_instances()
    written = json.loads((tmp_path / "instances.json").read_text(encoding="utf-8"))
    assert [row["id"] for row in written["instances"]] == [
        "chrome",
        "chrome-b",
        "edge",
        "edge-b",
    ]
    assert written["instances"][0]["socks_port"] == 11888


def test_load_instances_reads_custom_table(tmp_path, restore_instances) -> None:
    custom = {
        "instances": [
            {
                "id": "chrome",
                "browser": "chrome",
                "host_name": "com.perwindow.chrome",
                "socks_port": 11888,
                "service_port": 11988,
            },
            {
                "id": "chrome-c",
                "browser": "chrome",
                "host_name": "com.perwindow.chrome.c",
                "socks_port": 11892,
                "service_port": 11992,
            },
        ]
    }
    (tmp_path / "instances.json").write_text(json.dumps(custom), encoding="utf-8")
    paths.load_instances(tmp_path)
    assert set(paths.INSTANCES) == {"chrome", "chrome-c"}
    assert paths.INSTANCES["chrome-c"].extension_dir == "chrome-c"
    assert paths.get_instance("chrome-c").socks_port == 11892


def test_load_instances_rejects_invalid_tables(tmp_path, restore_instances) -> None:
    chrome = {
        "id": "chrome",
        "browser": "chrome",
        "host_name": "com.perwindow.chrome",
        "socks_port": 11888,
        "service_port": 11988,
    }
    cases = {
        "duplicate socks port": (
            {
                "instances": [
                    chrome,
                    {**chrome, "id": "chrome-b", "host_name": "com.perwindow.chrome.b"},
                ]
            },
            "socks_port is not unique",
        ),
        "unknown browser": (
            {"instances": [{**chrome, "id": "x", "browser": "brave", "host_name": "com.perwindow.x"}]},
            "browser must be one of",
        ),
        "bad id": (
            {"instances": [{**chrome, "id": "Chrome_C", "host_name": "com.perwindow.x"}]},
            "must be lowercase letters, digits and hyphens",
        ),
        "port out of range": (
            {"instances": [{**chrome, "id": "x", "host_name": "com.perwindow.x", "socks_port": 0}]},
            "must be an integer between 1 and 65535",
        ),
        "port as string": (
            {"instances": [{**chrome, "id": "x", "host_name": "com.perwindow.x", "socks_port": "11888"}]},
            "must be an integer between 1 and 65535",
        ),
        "empty list": ({"instances": []}, "must be a non-empty list"),
        "rows not a list": ({"instances": {}}, "must be a non-empty list"),
        "row not an object": ({"instances": ["chrome"]}, "must be an object"),
        "missing field": (
            {"instances": [{"id": "x", "browser": "chrome", "host_name": "com.perwindow.x", "socks_port": 1}]},
            "must be an integer between 1 and 65535",
        ),
        "duplicate host name": (
            {"instances": [chrome, {**chrome, "id": "y"}]},
            "host_name is not unique",
        ),
    }
    table = tmp_path / "instances.json"
    for name, (payload, expected) in cases.items():
        table.write_text(json.dumps(payload), encoding="utf-8")
        with pytest.raises(PerWindowError) as exc:
            paths.load_instances(tmp_path)
        assert expected in str(exc.value), f"{name}: {exc.value}"

    table.write_text("[]", encoding="utf-8")
    with pytest.raises(PerWindowError):
        paths.load_instances(tmp_path)
    table.write_text("{not json", encoding="utf-8")
    with pytest.raises(PerWindowError):
        paths.load_instances(tmp_path)


def test_frozen_data_root_is_per_instance(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "CoreService.exe"))
    monkeypatch.delenv("PERWINDOW_DATA_ROOT", raising=False)
    assert paths.data_root("chrome-b") == tmp_path / "perwindow-data" / "chrome-b"
    assert paths.data_dir("chrome-b") == tmp_path / "perwindow-data" / "chrome-b" / "data"
    assert paths.runtime_dir("edge") == tmp_path / "perwindow-data" / "edge" / "runtime"
    assert paths.logs_dir() == tmp_path / "perwindow-data" / "chrome" / "logs"
    assert paths.hosts_dir() == tmp_path / "native-host"


def test_frozen_data_root_env_override_wins(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setenv("PERWINDOW_DATA_ROOT", str(tmp_path / "shared"))
    assert paths.data_root("chrome") == tmp_path / "shared"
    assert paths.data_root("edge-b") == tmp_path / "shared"


def test_dev_data_root_ignores_instance(monkeypatch) -> None:
    monkeypatch.setattr(sys, "frozen", False, raising=False)
    monkeypatch.delenv("PERWINDOW_DATA_ROOT", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(Path("Z:/no-such-place")))
    assert paths.data_root("chrome-b") == Path("Z:/no-such-place") / "PerWindow"
    assert paths.hosts_dir() == Path("Z:/no-such-place") / "PerWindow" / "native-host"
