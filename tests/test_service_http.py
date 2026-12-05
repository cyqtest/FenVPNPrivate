"""HTTP layer tests: auth, host/origin checks, limits, envelopes."""

import http.client
import json as jsonlib
import secrets
import socket
import threading
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import pytest

from agent.core_service import CoreService
from agent.service_http import make_server, should_exit_for_idle, start_idle_exit_watchdog

ROOT = Path(__file__).resolve().parents[1]
XRAY = ROOT / "Xray-windows-64" / "xray.exe"


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@pytest.fixture
def service(tmp_path):
    svc = CoreService(data_dir=tmp_path / "data", xray_path=XRAY)
    yield svc
    svc.close()


@pytest.fixture
def server(service):
    srv = make_server(service, port=_free_port(), requests_per_minute=5)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    yield srv
    srv.shutdown()
    srv.server_close()


def _url(server) -> str:
    return f"http://127.0.0.1:{server.server_address[1]}/"


def _post(server, payload: dict[str, Any], token: str | None = None):
    request = urllib.request.Request(
        _url(server), data=jsonlib.dumps(payload).encode("utf-8"), method="POST"
    )
    if token is not None:
        request.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, jsonlib.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        return error.code, jsonlib.loads(error.read().decode("utf-8"))


def _raw_request(server, headers: dict[str, str], body: bytes = b"") -> tuple[int, dict]:
    conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=10)
    conn.putrequest("POST", "/", skip_host=True, skip_accept_encoding=True)
    default = {"Host": f"127.0.0.1:{server.server_address[1]}", "Content-Length": str(len(body))}
    default.update(headers)
    for key, value in default.items():
        conn.putheader(key, value)
    conn.endheaders()
    conn.send(body)
    response = conn.getresponse()
    status = response.status
    envelope = jsonlib.loads(response.read().decode("utf-8"))
    conn.close()
    return status, envelope


def test_missing_token_rejected(server) -> None:
    status, envelope = _post(server, {"action": "get_state"})
    assert status == 401
    assert envelope["code"] == "AUTH_FAILED"


def test_wrong_token_rejected(server) -> None:
    status, envelope = _post(server, {"action": "get_state"}, token="wrong")
    assert status == 401


def test_valid_token_reads_state(server, service) -> None:
    status, envelope = _post(server, {"action": "get_state"}, token=service.get_token())
    assert status == 200
    assert envelope["success"] is True
    assert envelope["data"]["browsers"]["chrome"]["enabled"] is False


def test_unknown_action_is_business_error(server, service) -> None:
    status, envelope = _post(server, {"action": "nope"}, token=service.get_token())
    assert status == 422
    assert envelope["code"] == "INVALID_REQUEST"


def test_get_method_rejected(server) -> None:
    with pytest.raises(urllib.error.HTTPError) as exc:
        urllib.request.urlopen(_url(server), timeout=10)
    assert exc.value.code == 405


def test_malformed_json_rejected(server, service) -> None:
    status, envelope = _raw_request(
        server, {"Authorization": f"Bearer {service.get_token()}"}, body=b"{not json"
    )
    assert status == 400
    assert envelope["code"] == "INVALID_REQUEST"


def test_foreign_host_header_rejected(server, service) -> None:
    status, envelope = _raw_request(
        server,
        {"Authorization": f"Bearer {service.get_token()}", "Host": "evil.example:9999"},
    )
    assert status == 400
    assert envelope["code"] == "INVALID_REQUEST"


def test_origin_allowlist_enforced(service) -> None:
    srv = make_server(
        service,
        port=_free_port(),
        allowed_origins=("chrome-extension://approved",),
    )
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        token = {"Authorization": f"Bearer {service.get_token()}"}

        status, envelope = _raw_request(
            srv, {**token, "Origin": "chrome-extension://unknown"}
        )
        assert status == 403
        assert envelope["code"] == "AUTH_FAILED"

        # an approved origin passes the security layer and reaches the business
        # layer (bogus action -> business error envelope)
        status, envelope = _raw_request(
            srv, {**token, "Origin": "chrome-extension://approved"}, body=b'{"action":"bogus"}'
        )
        assert status == 422
        assert envelope["code"] == "INVALID_REQUEST"
    finally:
        srv.shutdown()
        srv.server_close()


def test_oversized_body_rejected(server, service) -> None:
    status, envelope = _raw_request(
        server,
        {"Authorization": f"Bearer {service.get_token()}", "Content-Length": "2000000"},
    )
    assert status == 413
    assert envelope["code"] == "INVALID_REQUEST"


def test_rate_limit_returns_429(server, service) -> None:
    token = service.get_token()
    statuses = [_post(server, {"action": "get_state"}, token=token)[0] for _ in range(7)]
    assert statuses[-1] == 429
    assert statuses.count(200) >= 1


def test_shutdown_action_responds_ok(server, service) -> None:
    status, envelope = _post(server, {"action": "shutdown"}, token=service.get_token())
    assert status == 200
    assert envelope["success"] is True


def test_make_server_refuses_non_loopback_host(service) -> None:
    with pytest.raises(ValueError):
        make_server(service, host="0.0.0.0", port=_free_port())


def test_second_bind_fails_port_is_single_instance_lock(service) -> None:
    """A second core service must NOT be able to bind the same port.

    HTTPServer's allow_reuse_address=1 maps to SO_REUSEADDR on Windows, which
    lets two instances bind 37651 simultaneously; two managers then fight over
    one Xray child. The lock must fail loudly instead.
    """
    srv = make_server(service, port=_free_port(), requests_per_minute=5)
    try:
        with pytest.raises(OSError):
            make_server(service, port=srv.server_address[1], requests_per_minute=5)
    finally:
        srv.server_close()


def test_should_exit_for_idle_matrix() -> None:
    assert should_exit_for_idle(connected=False, in_flight=0, idle_for=30.0, idle_seconds=30.0)
    assert not should_exit_for_idle(connected=True, in_flight=0, idle_for=999.0, idle_seconds=30.0)
    assert not should_exit_for_idle(connected=False, in_flight=1, idle_for=999.0, idle_seconds=30.0)
    assert not should_exit_for_idle(connected=False, in_flight=0, idle_for=29.9, idle_seconds=30.0)


def test_idle_exit_shuts_down_disconnected_service(service) -> None:
    srv = make_server(service, port=_free_port())
    stop = threading.Event()
    start_idle_exit_watchdog(srv, service, idle_seconds=0.2, interval=0.05, stop=stop)
    exited = threading.Event()

    def serve() -> None:
        srv.serve_forever()
        exited.set()

    threading.Thread(target=serve, daemon=True).start()
    assert exited.wait(timeout=5), "disconnected idle service should exit by itself"
    srv.server_close()
    stop.set()


def test_idle_exit_keeps_connected_service_alive(service) -> None:
    service.storage.set_browser_profile(
        "chrome", enabled=True, node_id=None, local_port=_free_port(), last_status="connected"
    )
    srv = make_server(service, port=_free_port())
    stop = threading.Event()
    start_idle_exit_watchdog(srv, service, idle_seconds=0.2, interval=0.05, stop=stop)
    exited = threading.Event()

    def serve() -> None:
        srv.serve_forever()
        exited.set()

    threading.Thread(target=serve, daemon=True).start()
    assert not exited.wait(timeout=1.0), "connected service must stay resident"
    stop.set()
    srv.shutdown()
    srv.server_close()
