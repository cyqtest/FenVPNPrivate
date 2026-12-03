"""Tests for default filesystem locations (env overrides)."""

import sys
from pathlib import Path

import pytest

from agent import paths

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows-only")


def test_data_root_override(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("FANVPN_DATA_ROOT", str(tmp_path / "root"))
    assert paths.data_dir() == tmp_path / "root" / "data"
    assert paths.runtime_dir() == tmp_path / "root" / "runtime"
    assert paths.logs_dir() == tmp_path / "root" / "logs"


def test_direct_env_overrides(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("FANVPN_DATA_DIR", str(tmp_path / "d"))
    monkeypatch.setenv("FANVPN_RUNTIME_DIR", str(tmp_path / "r"))
    monkeypatch.setenv("FANVPN_LOGS_DIR", str(tmp_path / "l"))
    assert paths.data_dir() == tmp_path / "d"
    assert paths.runtime_dir() == tmp_path / "r"
    assert paths.logs_dir() == tmp_path / "l"


def test_xray_path_env_override(tmp_path, monkeypatch) -> None:
    fake = tmp_path / "xray.exe"
    monkeypatch.setenv("FANVPN_XRAY_PATH", str(fake))
    assert paths.xray_path() == fake


def test_xray_path_falls_back_to_bundle(monkeypatch) -> None:
    monkeypatch.delenv("FANVPN_XRAY_PATH", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(Path("Z:/no-such-place")))
    assert paths.xray_path() == paths.package_root() / "Xray-windows-64" / "xray.exe"
