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
