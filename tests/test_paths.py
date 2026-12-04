"""Tests for default filesystem locations (env overrides)."""

import sys
from pathlib import Path

import pytest

from agent import paths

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


def test_get_instance_resolves_and_rejects() -> None:
    assert paths.get_instance().id == "chrome"
    assert paths.get_instance("edge-b") is paths.INSTANCES["edge-b"]
    with pytest.raises(ValueError):
        paths.get_instance("nope")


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
