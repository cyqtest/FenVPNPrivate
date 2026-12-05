"""Native host tests: framing, identity injection, forwarding, auto-spawn."""

import io
import json
import socket
import struct
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from agent import paths
from agent.core_service import CoreService
from agent.errors import ErrorCode
from agent.native_host import (
    MAX_MESSAGE_BYTES,
    NativeHost,
    NativeProtocolError,
    read_message,
    write_message,
)
from agent.security import protect
from agent.service_http import make_server

ROOT = Path(__file__).resolve().parents[1]
XRAY = ROOT / "Xray-windows-64" / "xray.exe"

pytestmark = [
    pytest.mark.skipif(sys.platform != "win32", reason="Windows-only"),
    pytest.mark.skipif(not XRAY.exists(), reason="bundled xray.exe not found"),
]

VLESS_US = (
    "vless://11111111-1111-1111-1111-111111111111@203.0.113.10:443"
    "?encryption=none&security=tls&type=tcp#US"
)


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


# -- framing -------------------------------------------------------------------


def test_framing_roundtrip() -> None:
    stream = io.BytesIO()
    write_message(stream, {"action": "get_state", "requestId": "r1"})
    stream.seek(0)
    assert read_message(stream) == {"action": "get_state", "requestId": "r1"}


def test_read_message_eof_returns_none() -> None:
    assert read_message(io.BytesIO(b"")) is None


def test_read_message_truncated_returns_none() -> None:
    raw = json.dumps({"a": 1}).encode("utf-8")
    stream = io.BytesIO(struct.pack("<I", len(raw)) + raw[:3])
    assert read_message(stream) is None


def test_read_message_rejects_oversize() -> None:
    stream = io.BytesIO(struct.pack("<I", MAX_MESSAGE_BYTES + 1))
    with pytest.raises(NativeProtocolError):
        read_message(stream)


def test_read_message_rejects_zero_length() -> None:
    with pytest.raises(NativeProtocolError):
        read_message(io.BytesIO(struct.pack("<I", 0)))


def test_read_message_rejects_bad_json() -> None:
    raw = b"{not json"
    stream = io.BytesIO(struct.pack("<I", len(raw)) + raw)
    with pytest.raises(NativeProtocolError):
        read_message(stream)


def test_read_message_rejects_non_object() -> None:
    raw = b"[1,2]"
    stream = io.BytesIO(struct.pack("<I", len(raw)) + raw)
    with pytest.raises(NativeProtocolError):
        read_message(stream)


def test_write_message_rejects_oversize() -> None:
    with pytest.raises(NativeProtocolError):
        write_message(io.BytesIO(), {"blob": "x" * (MAX_MESSAGE_BYTES + 1)})


# -- forwarding against the real Core Service -----------------------------------


@pytest.fixture
def service(tmp_path):
    svc = CoreService(
        data_dir=tmp_path / "data",
        xray_path=XRAY,
        runtime_dir=tmp_path / "runtime",
        inbound_ports={
            "chrome": _free_port(),
            "edge": _free_port(),
            "firefox": _free_port(),
        },
    )
    yield svc
    svc.close()


@pytest.fixture
def service_url(service):
    server = make_server(service, port=_free_port())
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


def _host(service_url: str, service: CoreService | None = None, **kwargs) -> NativeHost:
    return NativeHost(
        browser="chrome",
        service_url=service_url,
        ensure_service=False,
        request_timeout=10.0,
        data_dir=service.data_dir if service is not None else None,
        **kwargs,
    )


def test_get_state_forwarded(service_url, service) -> None:
    envelope = _host(service_url, service).handle_message(
        {"action": "get_state", "requestId": "r1"}
    )
    assert envelope["success"] is True, envelope
    assert envelope["data"]["version"]
    assert envelope["requestId"] == "r1"


def test_unknown_action_rejected(service_url, service) -> None:
    envelope = _host(service_url, service).handle_message(
        {"action": "self_destruct", "requestId": "r2"}
    )
    assert envelope["success"] is False
    assert envelope["code"] == ErrorCode.INVALID_REQUEST
    assert envelope["requestId"] == "r2"


def test_bad_payload_echoes_request_id(service_url, service) -> None:
    envelope = _host(service_url, service).handle_message(
        {"action": "get_state", "payload": "nope", "requestId": "r3"}
    )
    assert envelope["success"] is False
    assert envelope["requestId"] == "r3"


def test_non_dict_message_rejected(service_url, service) -> None:
    assert _host(service_url, service).handle_message("hi")["code"] == ErrorCode.INVALID_REQUEST


def test_browser_identity_comes_from_registration(service_url, service) -> None:
    node = service.handle("import_node", {"uri": VLESS_US})["data"]
    assert service.handle("set_mode", {"mode": "independent"})["success"] is True

    # The payload claims "edge", but this host registration is chrome's:
    # the trusted identity must override the client-supplied value.
    envelope = _host(service_url, service).handle_message(
        {"action": "set_browser_node", "payload": {"browser": "edge", "node_id": node["id"]}}
    )
    assert envelope["success"] is True, envelope

    state = service.handle("get_state", {})["data"]
    assert state["browsers"]["chrome"]["node_id"] == node["id"]
    assert state["browsers"]["edge"]["node_id"] is None


def test_service_unreachable_without_spawn() -> None:
    port = _free_port()
    host = NativeHost(
        browser="chrome",
        service_url=f"http://127.0.0.1:{port}",
        ensure_service=False,
    )
    envelope = host.handle_message({"action": "get_state"})
    assert envelope["success"] is False
    assert envelope["code"] == ErrorCode.SERVICE_UNAVAILABLE


def test_request_timeout_returns_envelope(tmp_path) -> None:
    class SlowHandler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            time.sleep(0.4)
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, *args: object) -> None:
            pass

    token_file = tmp_path / "token.bin"
    token_file.write_bytes(protect(b"test-token"))

    server = ThreadingHTTPServer(("127.0.0.1", 0), SlowHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        host = NativeHost(
            browser="chrome",
            service_url=f"http://127.0.0.1:{server.server_address[1]}",
            ensure_service=False,
            request_timeout=0.05,
            data_dir=tmp_path,
        )
        envelope = host.handle_message({"action": "get_state"})
        assert envelope["success"] is False
        assert envelope["code"] == ErrorCode.SERVICE_UNAVAILABLE
    finally:
        server.shutdown()
        server.server_close()


def test_stdio_session_serves_until_eof(service_url, service) -> None:
    instream = io.BytesIO()
    write_message(instream, {"action": "get_state", "requestId": "a"})
    write_message(instream, {"action": "bogus", "requestId": "b"})
    instream.seek(0)
    outstream = io.BytesIO()

    exit_code = _host(service_url, service).serve(instream, outstream)

    assert exit_code == 0
    outstream.seek(0)
    first = read_message(outstream)
    second = read_message(outstream)
    assert first["success"] is True
    assert second["success"] is False
    assert second["code"] == ErrorCode.INVALID_REQUEST


# -- auto-spawn of the real Core Service (agent.main) ---------------------------


def test_frozen_spawn_command_uses_core_service_exe(monkeypatch) -> None:
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    host = NativeHost(browser="chrome", ensure_service=False)
    expected = [
        str(Path(sys.executable).resolve().parent / "CoreService.exe"),
        "--port",
        "11988",
        "--instance",
        "chrome",
    ]
    assert host._service_spawn_command() == expected


def test_spawn_command_carries_instance_id(monkeypatch) -> None:
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    host = NativeHost(
        browser="chrome", ensure_service=False, instance=paths.INSTANCES["chrome-b"]
    )
    assert host._service_spawn_command() == [
        str(Path(sys.executable).resolve().parent / "CoreService.exe"),
        "--port",
        "11989",
        "--instance",
        "chrome-b",
    ]


def test_instance_data_dir_is_per_instance(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "CoreService.exe"))
    monkeypatch.delenv("PERWINDOW_DATA_DIR", raising=False)
    host = NativeHost(
        browser="chrome", ensure_service=False, instance=paths.INSTANCES["chrome-b"]
    )
    assert host._data_dir == tmp_path / "perwindow-data" / "chrome-b" / "data"


def test_dev_spawn_command_uses_python_module() -> None:
    host = NativeHost(
        browser="chrome",
        ensure_service=False,
        service_url="http://127.0.0.1:12345",
    )
    assert host._service_spawn_command() == [
        sys.executable,
        "-m",
        "agent.main",
        "--port",
        "12345",
        "--instance",
        "chrome",
    ]


def test_serve_exits_quietly_when_pipe_breaks(service_url, service) -> None:
    instream = io.BytesIO()
    write_message(instream, {"action": "get_state", "requestId": "r1"})
    instream.seek(0)

    class BrokenStream:
        def write(self, _data):
            raise BrokenPipeError(32, "Broken pipe")

        def flush(self):
            raise BrokenPipeError(32, "Broken pipe")

    rc = _host(service_url, service).serve(instream=instream, outstream=BrokenStream())
    assert rc == 0


def test_ensure_service_strips_meipass2_from_child_env(monkeypatch, tmp_path) -> None:
    """A spawned CoreService must never inherit NativeHost's _MEIPASS2.

    NativeHost is itself a onefile exe; its _MEIPASS2 points at its own
    extraction dir, and a child bootloader seeing it skips its own extraction
    and hangs forever with no socket and no logs.
    """
    host = NativeHost(
        browser="chrome",
        service_url=f"http://127.0.0.1:{_free_port()}",
        ensure_service=True,
        service_cwd=tmp_path,
    )
    monkeypatch.setenv("_MEIPASS2", r"C:\fake\_MEI1234")

    captured: dict = {}

    class _InstantExit:
        pid = 1

        def poll(self):
            return 1

    def fake_popen(command, **kwargs):
        captured["command"] = command
        captured["env"] = kwargs.get("env")
        return _InstantExit()

    monkeypatch.setattr("agent.native_host.subprocess.Popen", fake_popen)

    from agent.errors import PerWindowError

    with pytest.raises(PerWindowError):
        host._ensure_service()

    assert captured["env"] is not None
    assert "_MEIPASS2" not in captured["env"]
    assert "PATH" in captured["env"]


def test_spawns_core_service_on_demand(tmp_path, monkeypatch) -> None:
    port = _free_port()
    monkeypatch.setenv("PERWINDOW_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("PERWINDOW_RUNTIME_DIR", str(tmp_path / "runtime"))
    monkeypatch.setenv("PERWINDOW_LOGS_DIR", str(tmp_path / "logs"))
    monkeypatch.setenv("PERWINDOW_XRAY_PATH", str(XRAY))

    host = NativeHost(
        browser="chrome",
        service_url=f"http://127.0.0.1:{port}",
        request_timeout=30.0,
        ensure_service=True,
        service_command=[sys.executable, "-m", "agent.main", "--port", str(port)],
        service_cwd=ROOT,
        data_dir=tmp_path / "data",
    )
    try:
        envelope = host.handle_message({"action": "get_state"})
        assert envelope["success"] is True, envelope
        assert envelope["data"]["xray"]["running"] is False
    finally:
        host.stop_spawned_service()
