"""Integration tests against the REAL bundled Xray Core (no mocks)."""

import json
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from agent.errors import ErrorCode, PerWindowError
from agent.xray_manager import XrayManager

ROOT = Path(__file__).resolve().parents[1]
XRAY = ROOT / "Xray-windows-64" / "xray.exe"

pytestmark = [
    pytest.mark.skipif(sys.platform != "win32", reason="Xray lifecycle is Windows-only"),
    pytest.mark.skipif(not XRAY.exists(), reason="bundled xray.exe not found"),
]


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class _FakeProcess:
    """Minimal Popen stand-in whose ctrl-break signal always blows up.

    Mirrors the frozen --noconsole service: GenerateConsoleCtrlEvent fails
    there, surfacing as SystemError (not plain OSError) in some runtimes.
    """

    def __init__(self) -> None:
        self.pid = 4242
        self.returncode = None
        self.terminate_called = False
        self.kill_called = False

    def poll(self):
        return self.returncode

    def send_signal(self, _sig):
        raise SystemError("<built-in function kill> returned a result with an exception set")

    def terminate(self):
        self.terminate_called = True
        self.returncode = 1

    def kill(self):
        self.kill_called = True
        self.returncode = 1

    def wait(self, timeout=None):
        return self.returncode


def test_stop_falls_back_to_terminate_when_signal_raises_system_error(tmp_path) -> None:
    manager = XrayManager(XRAY, tmp_path / "config.json")
    fake = _FakeProcess()
    manager._process = fake  # noqa: SLF001 - unit-level process handling test

    manager.stop()  # must not raise

    assert fake.terminate_called is True
    assert manager._process is None


class _BrokenProcess:
    """Every handle operation fails (vanished child, WinError 6 everywhere).

    Mirrors a real crash from the field: ctrl-break fails, terminate fails,
    and wait() raises SystemError wrapping the invalid handle. Cleanup must
    degrade to logs, never bubble into a business action.
    """

    def __init__(self) -> None:
        self.pid = 5150
        self.returncode = None

    def poll(self):
        return self.returncode

    def send_signal(self, _sig):
        raise OSError(6, "The handle is invalid")

    def terminate(self):
        raise SystemError("<built-in function monotonic> returned a result with an exception set")

    def kill(self):
        raise OSError(6, "The handle is invalid")

    def wait(self, timeout=None):
        raise SystemError("<built-in function monotonic> returned a result with an exception set")


def test_stop_survives_a_completely_broken_process_handle(tmp_path) -> None:
    manager = XrayManager(XRAY, tmp_path / "config.json")
    fake = _BrokenProcess()
    manager._process = fake  # noqa: SLF001 - unit-level process handling test

    manager.stop(timeout=0.01)  # must not raise

    assert manager._process is None
    assert fake.returncode is None


def _socks_config(port: int) -> dict[str, Any]:
    return {
        "inbounds": [
            {
                "tag": "test-in",
                "listen": "127.0.0.1",
                "port": port,
                "protocol": "socks",
                "settings": {"auth": "noauth", "udp": True},
            }
        ],
        "outbounds": [{"tag": "direct", "protocol": "freedom"}],
        "routing": {"domainStrategy": "IPIfNonMatch", "rules": []},
    }


def test_validate_config_accepts_and_rejects(tmp_path: Path) -> None:
    manager = XrayManager(XRAY, tmp_path / "config.json")
    assert manager.validate_config(_socks_config(_free_port())) is True
    assert manager.validate_config({"inbounds": "broken"}) is False
    assert not list(tmp_path.glob("*.test.json"))


def test_apply_config_atomic_and_rejects_invalid(tmp_path: Path) -> None:
    config_path = tmp_path / "config.json"
    manager = XrayManager(XRAY, config_path)

    assert manager.apply_config(_socks_config(_free_port())) is True
    original = config_path.read_text(encoding="utf-8")

    assert manager.apply_config({"inbounds": "broken"}) is False
    assert config_path.read_text(encoding="utf-8") == original
    assert not list(tmp_path.glob("*.new.json"))
    assert not list(tmp_path.glob("*.test.json"))


def test_start_rejects_invalid_runtime_config(tmp_path: Path) -> None:
    config_path = tmp_path / "config.json"
    config_path.write_text('{"inbounds": "broken"}', encoding="utf-8")
    manager = XrayManager(XRAY, config_path)

    with pytest.raises(PerWindowError) as exc:
        manager.start()
    assert exc.value.code is ErrorCode.XRAY_CONFIG_INVALID
    assert not manager.is_running()


def test_start_stop_lifecycle(tmp_path: Path) -> None:
    port = _free_port()
    manager = XrayManager(
        XRAY, tmp_path / "config.json", verify_ports=(port,), start_timeout=15.0
    )
    assert manager.apply_config(_socks_config(port)) is True

    pid = manager.start()
    assert manager.is_running()
    info = manager.get_process_info()
    assert info["running"] is True
    assert info["pid"] == pid

    with socket.create_connection(("127.0.0.1", port), timeout=2):
        pass

    manager.stop()
    assert not manager.is_running()
    assert manager.get_process_info()["running"] is False


def test_restart_changes_pid(tmp_path: Path) -> None:
    port = _free_port()
    manager = XrayManager(
        XRAY, tmp_path / "config.json", verify_ports=(port,), start_timeout=15.0
    )
    manager.apply_config(_socks_config(port))

    first = manager.start()
    second = manager.restart()
    assert second != first
    assert manager.is_running()

    manager.stop()
    assert not manager.is_running()


def test_cleanup_orphan_finds_nothing(tmp_path: Path) -> None:
    manager = XrayManager(XRAY, tmp_path / "config.json")
    assert manager.cleanup_orphan_process() == 0


def test_cleanup_skips_another_live_instance(tmp_path: Path) -> None:
    """Shared xray.exe path: another live instance's xray is NOT an orphan.

    Multi-instance builds run several core services from one folder, so every
    instance sees the same xray.exe image path. Cleanup must only kill xray
    processes whose launcher (parent) is gone.
    """
    port = _free_port()
    owner = XrayManager(
        XRAY, tmp_path / "a" / "config.json", verify_ports=(port,), start_timeout=15.0
    )
    assert owner.apply_config(_socks_config(port)) is True
    pid = owner.start()
    try:
        other = XrayManager(XRAY, tmp_path / "b" / "config.json")
        assert other.cleanup_orphan_process() == 0
        assert owner.is_running()
        assert owner.get_process_info()["pid"] == pid
    finally:
        owner.stop()


def test_cleanup_kills_orphan_with_dead_parent(tmp_path: Path) -> None:
    """A leftover xray whose launcher process is gone is a true orphan."""
    port = _free_port()
    work = tmp_path / "orphan"
    work.mkdir()
    config = work / "config.json"
    config.write_text(json.dumps(_socks_config(port)), encoding="utf-8")

    spawn = (
        "import subprocess, time\n"
        f"subprocess.Popen([{str(XRAY)!r}, 'run', '-c', {str(config)!r}],"
        " creationflags=0x08000000)\n"
        "time.sleep(0.3)\n"
    )
    # The intermediate process launches xray and exits, leaving a dead parent.
    subprocess.run(
        [sys.executable, "-c", spawn],
        check=True,
        timeout=15,
        creationflags=0x08000000,
    )
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        with socket.socket() as sock:
            sock.settimeout(0.2)
            if sock.connect_ex(("127.0.0.1", port)) == 0:
                break
        time.sleep(0.1)
    else:
        pytest.fail("orphan xray did not start listening")

    other = XrayManager(XRAY, tmp_path / "b" / "config.json")
    assert other.cleanup_orphan_process() == 1

    # TerminateProcess is asynchronous: poll until the socket is actually gone.
    deadline = time.monotonic() + 3
    closed = False
    while time.monotonic() < deadline:
        with socket.socket() as sock:
            sock.settimeout(0.2)
            if sock.connect_ex(("127.0.0.1", port)) != 0:
                closed = True
                break
        time.sleep(0.1)
    assert closed, "orphan xray port still open after cleanup"
