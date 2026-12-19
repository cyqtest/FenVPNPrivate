"""Core Service integration tests (real Xray, offline-safe targets)."""

import json
import socket
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from agent import connectivity, core_service
from agent.core_service import CoreService
from agent.errors import ErrorCode

ROOT = Path(__file__).resolve().parents[1]
XRAY = ROOT / "Xray-windows-64" / "xray.exe"

pytestmark = [
    pytest.mark.skipif(sys.platform != "win32", reason="Windows-only"),
    pytest.mark.skipif(not XRAY.exists(), reason="bundled xray.exe not found"),
]

# TEST-NET addresses: syntactically valid, guaranteed unroutable.
VLESS_US = (
    "vless://11111111-1111-1111-1111-111111111111@203.0.113.10:443"
    "?encryption=none&security=tls&type=tcp#US"
)
VLESS_JP = (
    "vless://22222222-2222-2222-2222-222222222222@203.0.113.20:443"
    "?encryption=none&security=tls&type=tcp#JP"
)
VLESS_DE = (
    "vless://33333333-3333-3333-3333-333333333333@203.0.113.30:443"
    "?encryption=none&security=tls&type=tcp#DE"
)

CLASH_SUB = """\
proxies:
  - name: "A"
    type: vless
    server: 203.0.113.10
    port: 443
    uuid: 11111111-1111-1111-1111-111111111111
    network: ws
    tls: true
    skip-cert-verify: true
    servername: example.com
    ws-opts:
      path: /p
      headers:
        Host: example.com
  - name: "B"
    type: vless
    server: 203.0.113.20
    port: 443
    uuid: 22222222-2222-2222-2222-222222222222
    network: tcp
    tls: true
    servername: two.example.com
"""

#: Second refresh of the same subscription: B keeps its identity (normal
#: refresh), A is gone, C is new. Servers/uuids stay clear of VLESS_DE so the
#: manual group never collides on the dedupe identity.
CLASH_SUB_V2 = """\
proxies:
  - name: "B2"
    type: vless
    server: 203.0.113.20
    port: 443
    uuid: 22222222-2222-2222-2222-222222222222
    network: ws
    tls: true
    skip-cert-verify: true
    servername: example.com
    ws-opts:
      path: /p
      headers:
        Host: example.com
  - name: "C"
    type: vless
    server: 203.0.113.40
    port: 443
    uuid: 44444444-4444-4444-4444-444444444444
    network: tcp
    tls: true
    servername: four.example.com
"""


class _Target204(BaseHTTPRequestHandler):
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
def target_port():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Target204)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server.server_address[1]
    server.shutdown()
    server.server_close()


@pytest.fixture
def service(tmp_path, target_port):
    svc = CoreService(
        data_dir=tmp_path / "data",
        xray_path=XRAY,
        runtime_dir=tmp_path / "runtime",
        inbound_ports={
            "chrome": _free_port(),
            "edge": _free_port(),
            "firefox": _free_port(),
        },
        test_target=("127.0.0.1", target_port, "/"),
    )
    yield svc
    svc.close()


class _SubHandler(BaseHTTPRequestHandler):
    body = b""

    def do_GET(self) -> None:  # noqa: N802
        self.send_response(200)
        self.send_header("Content-Length", str(len(self.body)))
        self.end_headers()
        self.wfile.write(self.body)

    def log_message(self, *args: object) -> None:
        pass


@pytest.fixture
def sub_port():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _SubHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server.server_address[1]
    server.shutdown()
    server.server_close()


def test_token_persists_across_instances(tmp_path) -> None:
    first = CoreService(data_dir=tmp_path / "d1", xray_path=XRAY)
    token = first.get_token()
    first.close()

    second = CoreService(data_dir=tmp_path / "d1", xray_path=XRAY)
    assert second.get_token() == token
    second.close()


def test_import_node_and_state_shape(service) -> None:
    envelope = service.handle("import_node", {"uri": VLESS_US})
    assert envelope["success"] is True, envelope
    assert envelope["data"]["protocol"] == "vless"

    state = service.handle("get_state", {})["data"]
    assert len(state["nodes"]) == 1
    assert set(state["nodes"][0]) == {"id", "name", "protocol", "server", "port", "source"}
    assert state["nodes"][0]["source"] == "manual"
    assert state["browsers"]["chrome"]["enabled"] is False
    assert state["settings"]["route_mode"] == "global"
    assert state["xray"]["running"] is False


def test_add_node_from_fields(service) -> None:
    envelope = service.handle(
        "add_node",
        {
            "protocol": "vless",
            "name": "Manual",
            "server": "a.example.com",
            "port": 443,
            "uuid": "aaaaaaaa-1111-1111-1111-111111111111",
            "network": "ws",
            "security": "tls",
            "sni": "a.example.com",
            "host": "a.example.com",
            "path": "/p",
        },
    )
    assert envelope["success"] is True, envelope
    assert envelope["data"]["name"] == "Manual"


def test_delete_node_in_use_rejected(service) -> None:
    node = service.handle("import_node", {"uri": VLESS_US})["data"]
    assert service.handle("set_shared_node", {"node_id": node["id"]})["success"] is True

    envelope = service.handle("delete_node", {"id": node["id"]})
    assert envelope["success"] is False
    assert envelope["code"] == ErrorCode.NODE_IN_USE


def test_unknown_action_and_browsers(service) -> None:
    assert service.handle("bogus", {})["code"] == ErrorCode.INVALID_REQUEST
    assert (
        service.handle("connect_browser", {"browser": "firefox"})["code"]
        == ErrorCode.BROWSER_NOT_SUPPORTED
    )
    assert (
        service.handle("connect_browser", {"browser": "safari"})["code"]
        == ErrorCode.INVALID_REQUEST
    )


def test_connect_requires_a_node(service) -> None:
    envelope = service.handle("connect_browser", {"browser": "chrome"})
    assert envelope["success"] is False
    assert envelope["code"] == ErrorCode.NODE_NOT_FOUND


def test_connect_disconnect_lifecycle(service) -> None:
    node = service.handle("import_node", {"uri": VLESS_US})["data"]
    assert service.handle("set_shared_node", {"node_id": node["id"]})["success"] is True

    envelope = service.handle("connect_browser", {"browser": "chrome"})
    assert envelope["success"] is True, envelope
    state = service.handle("get_state", {})["data"]
    assert state["browsers"]["chrome"]["enabled"] is True
    assert state["xray"]["running"] is True
    assert connectivity.is_port_open(service.inbound_ports["chrome"])

    envelope = service.handle("disconnect_browser", {"browser": "chrome"})
    assert envelope["data"]["enabled"] is False
    state = service.handle("get_state", {})["data"]
    assert state["xray"]["running"] is False
    assert state["browsers"]["chrome"]["last_status"] == "disconnected"


def test_connect_rolls_back_on_sync_failure(service, monkeypatch) -> None:
    node = service.handle("import_node", {"uri": VLESS_US})["data"]
    assert service.handle("set_shared_node", {"node_id": node["id"]})["success"] is True
    monkeypatch.setattr(service.manager, "apply_config", lambda config: False)

    envelope = service.handle("connect_browser", {"browser": "chrome"})
    assert envelope["success"] is False
    assert envelope["code"] == ErrorCode.XRAY_CONFIG_INVALID

    state = service.handle("get_state", {})["data"]
    assert state["browsers"]["chrome"]["enabled"] is False
    assert state["browsers"]["chrome"]["last_status"] == "failed"


def test_independent_mode_maps_two_browsers(service) -> None:
    us = service.handle("import_node", {"uri": VLESS_US})["data"]
    jp = service.handle("import_node", {"uri": VLESS_JP})["data"]

    assert service.handle("set_mode", {"mode": "independent"})["success"] is True
    assert service.handle("set_browser_node", {"browser": "chrome", "node_id": us["id"]})["success"]
    assert service.handle("set_browser_node", {"browser": "edge", "node_id": jp["id"]})["success"]
    assert service.handle("connect_browser", {"browser": "chrome"})["success"] is True
    assert service.handle("connect_browser", {"browser": "edge"})["success"] is True

    state = service.handle("get_state", {})["data"]
    assert state["browsers"]["chrome"]["node_name"] == "US"
    assert state["browsers"]["edge"]["node_name"] == "JP"

    service.handle("disconnect_browser", {"browser": "chrome"})
    service.handle("disconnect_browser", {"browser": "edge"})


def test_smart_and_global_route_modes(service) -> None:
    service.handle("import_node", {"uri": VLESS_US})
    assert service.handle("set_route_mode", {"route_mode": "smart"})["success"] is True
    assert service.handle("get_state", {})["data"]["settings"]["route_mode"] == "smart"
    assert service.handle("set_route_mode", {"route_mode": "bogus"})["success"] is False


def test_test_browser_requires_connection(service) -> None:
    envelope = service.handle("test_browser", {"browser": "chrome"})
    assert envelope["code"] == ErrorCode.INVALID_REQUEST


def test_test_browser_reports_dead_node(service) -> None:
    node = service.handle("import_node", {"uri": VLESS_US})["data"]
    assert service.handle("set_shared_node", {"node_id": node["id"]})["success"] is True
    assert service.handle("connect_browser", {"browser": "chrome"})["success"] is True

    # A public target is routed through the node (private targets match the
    # geoip:private -> direct rule first and would bypass the node entirely).
    service.test_target = ("203.0.113.99", 80, "/")
    envelope = service.handle("test_browser", {"browser": "chrome"})
    assert envelope["success"] is False
    assert envelope["code"] == ErrorCode.PROXY_TEST_FAILED

    service.handle("disconnect_browser", {"browser": "chrome"})


def test_get_logs_records_operations(service) -> None:
    service.handle("import_node", {"uri": VLESS_US})
    logs = service.handle("get_logs", {"limit": 10})["data"]["logs"]
    assert logs and logs[0]["operation"] == "import_node"
    assert logs[0]["result"] == "success"


def test_import_nodes_batch(service) -> None:
    envelope = service.handle(
        "import_nodes", {"uris": [VLESS_US, VLESS_JP, "not-a-uri", VLESS_US, ""]}
    )
    assert envelope["success"] is True, envelope
    assert envelope["data"] == {"added": 2, "skipped": 1, "failed": 1, "source": "uris"}

    state = service.handle("get_state", {})["data"]
    assert {node["name"] for node in state["nodes"]} == {"US", "JP"}


def test_import_nodes_skips_already_stored(service) -> None:
    service.handle("import_node", {"uri": VLESS_US})
    envelope = service.handle("import_nodes", {"uris": [VLESS_US, VLESS_JP]})
    assert envelope["success"] is True
    assert envelope["data"] == {"added": 1, "skipped": 1, "failed": 0, "source": "uris"}
    assert len(service.handle("get_state", {})["data"]["nodes"]) == 2


def test_import_nodes_requires_uri_list(service) -> None:
    envelope = service.handle("import_nodes", {"uris": []})
    assert envelope["success"] is False
    assert envelope["code"] == ErrorCode.INVALID_REQUEST
    assert service.handle("import_nodes", {})["code"] == ErrorCode.INVALID_REQUEST


def test_import_subscription_clash(service) -> None:
    envelope = service.handle("import_subscription", {"text": CLASH_SUB})
    assert envelope["success"] is True, envelope
    assert envelope["data"] == {"added": 2, "skipped": 0, "failed": 0, "source": "clash"}

    state = service.handle("get_state", {})["data"]
    assert {node["name"] for node in state["nodes"]} == {"A", "B"}
    assert {node["source"] for node in state["nodes"]} == {"manual"}
    stored = {node.name: node for node in service.storage.list_nodes()}
    stream = stored["A"].outbound["streamSettings"]
    assert stream["security"] == "tls"
    assert "allowInsecure" not in stream["tlsSettings"]
    assert stream["wsSettings"] == {"path": "/p", "host": "example.com"}


def test_import_subscription_dedupes_on_reimport(service) -> None:
    service.handle("import_subscription", {"text": CLASH_SUB})
    again = service.handle("import_subscription", {"text": CLASH_SUB})
    assert again["success"] is True
    assert again["data"] == {"added": 0, "skipped": 2, "failed": 0, "source": "clash"}
    assert len(service.handle("get_state", {})["data"]["nodes"]) == 2


def test_import_subscription_from_url(service, sub_port) -> None:
    _SubHandler.body = CLASH_SUB.encode()
    envelope = service.handle(
        "import_subscription", {"text": f"http://127.0.0.1:{sub_port}/sub"}
    )
    assert envelope["success"] is True, envelope
    assert envelope["data"]["added"] == 2
    assert envelope["data"]["source"] == "url"
    state = service.handle("get_state", {})["data"]
    assert len(state["nodes"]) == 2
    # The source label is the URL host only: paths may embed credential tokens.
    assert {node["source"] for node in state["nodes"]} == {f"127.0.0.1:{sub_port}"}


def test_import_sources_distinguish_subscriptions(service, sub_port) -> None:
    _SubHandler.body = CLASH_SUB.encode()
    service.handle(
        "import_subscription", {"text": f"http://127.0.0.1:{sub_port}/sub"}
    )
    service.handle("import_node", {"uri": VLESS_DE})
    state = service.handle("get_state", {})["data"]
    sources = {node["name"]: node["source"] for node in state["nodes"]}
    assert sources == {
        "A": f"127.0.0.1:{sub_port}",
        "B": f"127.0.0.1:{sub_port}",
        "DE": "manual",
    }


def test_import_subscription_validates_payload(service) -> None:
    assert service.handle("import_subscription", {})["code"] == ErrorCode.INVALID_REQUEST
    assert (
        service.handle("import_subscription", {"text": "   "})["code"]
        == ErrorCode.INVALID_REQUEST
    )
    assert (
        service.handle("import_subscription", {"text": "x" * 600_000})["code"]
        == ErrorCode.INVALID_REQUEST
    )
    assert (
        service.handle("import_subscription", {"text": "not a subscription"})["code"]
        == ErrorCode.NODE_INVALID
    )


def test_test_nodes_probes_through_temp_instance(service, monkeypatch) -> None:
    us = service.handle("import_node", {"uri": VLESS_US})["data"]
    jp = service.handle("import_node", {"uri": VLESS_JP})["data"]

    # A dead node waits out the whole probe timeout, so the whole request must
    # probe in parallel: the probe pool has to receive the speed-test cap.
    seen: dict[str, object] = {}
    real_parallel = connectivity.test_via_socks_parallel

    def spy(targets, *args, **kwargs):
        seen["max_workers"] = kwargs.get("max_workers")
        return real_parallel(targets, *args, **kwargs)

    monkeypatch.setattr(connectivity, "test_via_socks_parallel", spy)

    envelope = service.handle("test_nodes", {})
    assert envelope["success"] is True, envelope
    assert seen["max_workers"] == core_service._SPEEDTEST_WORKERS  # noqa: SLF001
    results = {r["node_id"]: r for r in envelope["data"]["results"]}
    assert set(results) == {us["id"], jp["id"]}
    # TEST-NET addresses are guaranteed unroutable: probes must fail, not hang.
    assert all(r["ok"] is False for r in results.values())

    subset = service.handle("test_nodes", {"node_ids": [us["id"]]})
    assert [r["node_id"] for r in subset["data"]["results"]] == [us["id"]]


def test_test_nodes_requires_nodes(service) -> None:
    envelope = service.handle("test_nodes", {})
    assert envelope["success"] is False
    assert envelope["code"] == ErrorCode.NODE_NOT_FOUND


def test_delete_nodes_skips_in_use_and_missing(service) -> None:
    free = service.handle("import_node", {"uri": VLESS_US})["data"]
    used = service.handle("import_node", {"uri": VLESS_JP})["data"]
    service.handle("set_shared_node", {"node_id": used["id"]})

    envelope = service.handle(
        "delete_nodes", {"ids": [free["id"], used["id"], "no-such-node"]}
    )
    assert envelope["success"] is True, envelope
    assert envelope["data"]["deleted"] == [free["id"]]
    assert {"id": used["id"], "reason": "in_use"} in envelope["data"]["skipped"]
    assert {"id": "no-such-node", "reason": "missing"} in envelope["data"]["skipped"]

    state = service.handle("get_state", {})["data"]
    remaining = {node["id"] for node in state["nodes"]}
    assert used["id"] in remaining
    assert free["id"] not in remaining


def test_delete_nodes_never_touches_browser_assignment(service) -> None:
    node = service.handle("import_node", {"uri": VLESS_US})["data"]
    service.handle("set_shared_node", {"node_id": node["id"]})
    assert service.handle("connect_browser", {"browser": "chrome"})["success"] is True

    envelope = service.handle("delete_nodes", {"ids": [node["id"]]})
    assert envelope["success"] is True
    assert envelope["data"]["deleted"] == []
    assert envelope["data"]["skipped"] == [{"id": node["id"], "reason": "in_use"}]

    state = service.handle("get_state", {})["data"]
    assert state["browsers"]["chrome"]["enabled"] is True
    assert node["id"] in {item["id"] for item in state["nodes"]}


def test_delete_nodes_validates_payload(service) -> None:
    assert service.handle("delete_nodes", {})["code"] == ErrorCode.INVALID_REQUEST
    assert service.handle("delete_nodes", {"ids": "not-a-list"})["code"] == ErrorCode.INVALID_REQUEST
    assert service.handle("delete_nodes", {"ids": []})["code"] == ErrorCode.INVALID_REQUEST
    assert service.handle("delete_nodes", {"ids": ["", "  "]})["code"] == ErrorCode.INVALID_REQUEST


def test_delete_all_nodes_releases_assignments(service) -> None:
    node = service.handle("import_node", {"uri": VLESS_US})["data"]
    service.handle("set_shared_node", {"node_id": node["id"]})
    assert service.handle("connect_browser", {"browser": "chrome"})["success"] is True
    assert service.handle("get_state", {})["data"]["browsers"]["chrome"]["enabled"] is True

    envelope = service.handle("delete_all_nodes", {})
    assert envelope["success"] is True, envelope
    assert envelope["data"]["deleted"] == 1

    state = service.handle("get_state", {})["data"]
    assert state["nodes"] == []
    assert state["browsers"]["chrome"]["enabled"] is False
    assert state["browsers"]["chrome"]["node_id"] is None
    assert state["settings"]["shared_node_id"] is None
    assert state["xray"]["running"] is False

    # Nothing left: deleting again reports zero, not an error.
    again = service.handle("delete_all_nodes", {})
    assert again["data"]["deleted"] == 0


def test_delete_source_nodes_releases_usage_and_keeps_other_groups(
    service, sub_port
) -> None:
    source = f"127.0.0.1:{sub_port}"
    _SubHandler.body = CLASH_SUB.encode()
    service.handle("import_subscription", {"text": f"http://127.0.0.1:{sub_port}/sub"})
    de = service.handle("import_node", {"uri": VLESS_DE})["data"]
    state = service.handle("get_state", {})["data"]
    sub_ids = {node["id"] for node in state["nodes"] if node["source"] == source}
    service.handle("set_shared_node", {"node_id": sorted(sub_ids)[0]})
    assert service.handle("connect_browser", {"browser": "chrome"})["success"] is True

    envelope = service.handle("delete_source_nodes", {"source": source})
    assert envelope["success"] is True, envelope
    assert set(envelope["data"]["deleted"]) == sub_ids

    state = service.handle("get_state", {})["data"]
    assert {node["id"] for node in state["nodes"]} == {de["id"]}
    # In-use nodes were released, not preserved.
    assert state["browsers"]["chrome"]["enabled"] is False
    assert state["browsers"]["chrome"]["node_id"] is None
    assert state["settings"]["shared_node_id"] is None


def test_delete_source_nodes_removes_subscription_record(service, sub_port) -> None:
    source = f"127.0.0.1:{sub_port}"
    _SubHandler.body = CLASH_SUB.encode()
    service.handle("import_subscription", {"text": f"http://127.0.0.1:{sub_port}/sub"})
    assert service.handle("get_state", {})["data"]["subscription_sources"] == [source]

    assert service.handle("delete_source_nodes", {"source": source})["success"] is True
    state = service.handle("get_state", {})["data"]
    assert state["nodes"] == []
    assert state["subscription_sources"] == []


def test_delete_source_nodes_validates_payload(service) -> None:
    assert service.handle("delete_source_nodes", {})["code"] == ErrorCode.INVALID_REQUEST
    assert (
        service.handle("delete_source_nodes", {"source": "   "})["code"]
        == ErrorCode.INVALID_REQUEST
    )
    # Unknown source: empty result, not an error.
    envelope = service.handle("delete_source_nodes", {"source": "no-such.example.com"})
    assert envelope["success"] is True
    assert envelope["data"]["deleted"] == []


def test_import_subscription_saves_url_but_not_paste(service, sub_port) -> None:
    source = f"127.0.0.1:{sub_port}"
    _SubHandler.body = CLASH_SUB.encode()
    url = f"http://127.0.0.1:{sub_port}/sub?token=secret"
    assert service.handle("import_subscription", {"text": url})["success"] is True
    assert service.handle("get_state", {})["data"]["subscription_sources"] == [source]

    # Re-importing the same URL replaces the record, never duplicates it.
    assert service.handle("import_subscription", {"text": url})["success"] is True
    assert service.handle("get_state", {})["data"]["subscription_sources"] == [source]

    # Pasted content has no URL to remember.
    assert service.handle("import_subscription", {"text": CLASH_SUB})["success"] is True
    assert service.handle("get_state", {})["data"]["subscription_sources"] == [source]


def test_update_subscription_replaces_group(service, sub_port) -> None:
    source = f"127.0.0.1:{sub_port}"
    _SubHandler.body = CLASH_SUB.encode()
    service.handle("import_subscription", {"text": f"http://127.0.0.1:{sub_port}/sub"})
    de = service.handle("import_node", {"uri": VLESS_DE})["data"]

    _SubHandler.body = CLASH_SUB_V2.encode()
    envelope = service.handle("update_subscription", {"source": source})
    assert envelope["success"] is True, envelope
    assert envelope["data"]["added"] == 2
    assert envelope["data"]["removed"] == 2
    assert envelope["data"]["failed"] == 0

    state = service.handle("get_state", {})["data"]
    assert {node["name"] for node in state["nodes"] if node["source"] == source} == {
        "B2",
        "C",
    }
    # Other groups untouched; the saved URL survives the refresh.
    assert de["id"] in {node["id"] for node in state["nodes"]}
    assert state["subscription_sources"] == [source]


def test_update_subscription_failure_keeps_old_nodes(service, sub_port) -> None:
    source = f"127.0.0.1:{sub_port}"
    _SubHandler.body = CLASH_SUB.encode()
    service.handle("import_subscription", {"text": f"http://127.0.0.1:{sub_port}/sub"})
    before = service.handle("get_state", {})["data"]

    _SubHandler.body = b"not a subscription"
    envelope = service.handle("update_subscription", {"source": source})
    assert envelope["success"] is False

    after = service.handle("get_state", {})["data"]
    assert {node["id"] for node in after["nodes"]} == {node["id"] for node in before["nodes"]}
    assert after["subscription_sources"] == [source]


def test_update_subscription_without_saved_url(service) -> None:
    envelope = service.handle("update_subscription", {"source": "no-such.example.com"})
    assert envelope["success"] is False
    assert envelope["code"] == ErrorCode.INVALID_REQUEST


# -- multi-instance scope (one service instance = one browser) ------------------


@pytest.fixture
def scoped_service(tmp_path, target_port):
    svc = CoreService(
        data_dir=tmp_path / "scoped-data",
        xray_path=XRAY,
        runtime_dir=tmp_path / "scoped-runtime",
        inbound_ports={"chrome": _free_port()},
        browsers=("chrome",),
        test_target=("127.0.0.1", target_port, "/"),
    )
    yield svc
    svc.close()


def test_instance_scope_limits_state_and_ports(scoped_service) -> None:
    state = scoped_service.handle("get_state", {})["data"]
    assert set(state["browsers"]) == {"chrome"}
    port = scoped_service.inbound_ports["chrome"]
    assert state["browsers"]["chrome"]["local_port"] == port


def test_instance_scope_rejects_out_of_scope_browser(scoped_service) -> None:
    envelope = scoped_service.handle("connect_browser", {"browser": "edge"})
    assert envelope["success"] is False
    assert envelope["code"] == ErrorCode.INVALID_REQUEST
    assert "not served by this instance" in envelope["message"]


def test_instance_scope_config_has_single_inbound(scoped_service) -> None:
    node = scoped_service.handle("import_node", {"uri": VLESS_US})["data"]
    scoped_service.handle("set_mode", {"mode": "independent"})
    scoped_service.handle("set_browser_node", {"browser": "chrome", "node_id": node["id"]})
    result = scoped_service.handle("connect_browser", {"browser": "chrome"})
    assert result["success"] is True, result

    config = json.loads(
        (scoped_service.runtime_dir / "config.json").read_text(encoding="utf-8")
    )
    assert [(i["tag"], i["port"]) for i in config["inbounds"]] == [
        ("chrome-in", scoped_service.inbound_ports["chrome"])
    ]
