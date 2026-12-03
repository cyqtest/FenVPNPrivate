"""Tests for port probes and the SOCKS5 client (real Xray, offline-safe)."""

import socket
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from agent import connectivity
from agent.xray_manager import XrayManager

ROOT = Path(__file__).resolve().parents[1]
XRAY = ROOT / "Xray-windows-64" / "xray.exe"

pytestmark = [
    pytest.mark.skipif(sys.platform != "win32", reason="Windows-only"),
    pytest.mark.skipif(not XRAY.exists(), reason="bundled xray.exe not found"),
]


class _Handler204(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802
        self.send_response(204)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *args: object) -> None:
        pass


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@pytest.fixture
def http_target():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler204)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server.server_address[1]
    server.shutdown()
    server.server_close()


def _socks_config(port: int) -> dict:
    return {
        "inbounds": [
            {
                "tag": "probe-in",
                "listen": "127.0.0.1",
                "port": port,
                "protocol": "socks",
                "settings": {"auth": "noauth", "udp": True},
            }
        ],
        "outbounds": [{"tag": "direct", "protocol": "freedom"}],
        "routing": {
            "rules": [{"type": "field", "inboundTag": ["probe-in"], "outboundTag": "direct"}]
        },
    }


def test_is_port_open(http_target) -> None:
    assert connectivity.is_port_open(http_target) is True
    assert connectivity.is_port_open(_free_port()) is False


def test_probe_via_socks_reaches_target(tmp_path, http_target) -> None:
    socks_port = _free_port()
    manager = XrayManager(
        XRAY, tmp_path / "config.json", verify_ports=(socks_port,), start_timeout=15.0
    )
    assert manager.apply_config(_socks_config(socks_port)) is True
    manager.start()
    try:
        result = connectivity.probe_via_socks(socks_port, "127.0.0.1", http_target, path="/")
        assert result["ok"] is True
        assert "204" in result["status_line"]
        assert isinstance(result["latency_ms"], int)
    finally:
        manager.stop()


def test_probe_via_socks_reports_unreachable_target(tmp_path) -> None:
    socks_port = _free_port()
    manager = XrayManager(
        XRAY, tmp_path / "config.json", verify_ports=(socks_port,), start_timeout=15.0
    )
    assert manager.apply_config(_socks_config(socks_port)) is True
    manager.start()
    try:
        result = connectivity.probe_via_socks(
            socks_port, "127.0.0.1", _free_port(), path="/", timeout=3.0
        )
        assert result["ok"] is False
        assert result["detail"]
    finally:
        manager.stop()
