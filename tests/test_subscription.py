"""Subscription parsing and download tests (offline, local HTTP only)."""

import base64
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from agent.errors import ErrorCode, PerWindowError
from agent.subscription import (
    MAX_SUBSCRIPTION_BYTES,
    fetch_subscription,
    is_subscription_url,
    parse_subscription,
    subscription_host,
)

CLASH_YAML = """\
proxies:
  - name: "ws-tls"
    type: vless
    server: 203.0.113.10
    port: 443
    uuid: 11111111-1111-1111-1111-111111111111
    network: ws
    udp: true
    tls: true
    skip-cert-verify: true
    alpn: [http/1.1]
    servername: example.com
    client-fingerprint: chrome
    ws-opts:
      path: "/p?ed=2048"
      headers:
        Host: example.com
  - name: "reality"
    type: vless
    server: 203.0.113.20
    port: 443
    uuid: 22222222-2222-2222-2222-222222222222
    network: tcp
    flow: xtls-rprx-vision
    tls: true
    servername: www.microsoft.com
    client-fingerprint: chrome
    reality-opts:
      public-key: pbk-public-key
      short-id: "0123"
  - name: "vmess-ws"
    type: vmess
    server: 203.0.113.30
    port: 80
    uuid: 33333333-3333-3333-3333-333333333333
    alterId: 0
    cipher: auto
    network: ws
    ws-opts:
      path: /v
  - name: "trojan-unsupported"
    type: trojan
    server: 203.0.113.40
    port: 443
    password: hunter2
"""

VLESS_LINE = (
    "vless://11111111-1111-1111-1111-111111111111@203.0.113.10:443"
    "?encryption=none&security=tls&type=tcp#US"
)
VMESS_LINE = (
    "vmess://"
    + base64.b64encode(
        b'{"add":"203.0.113.30","port":"80","id":"33333333-3333-3333-3333-333333333333",'
        b'"aid":"0","net":"ws","path":"/v","ps":"JP","tls":""}'
    ).decode()
)


class _SubHandler(BaseHTTPRequestHandler):
    body = b"proxies: []"
    status = 200

    def do_GET(self) -> None:  # noqa: N802
        self.send_response(self.status)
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


def test_parse_clash_yaml_maps_fields() -> None:
    nodes, failed, source = parse_subscription(CLASH_YAML)
    assert source == "clash"
    assert failed == 1  # trojan is not supported here
    assert [node.name for node in nodes] == ["ws-tls", "reality", "vmess-ws"]

    ws = nodes[0].outbound
    stream = ws["streamSettings"]
    assert stream["network"] == "ws"
    assert stream["wsSettings"] == {"path": "/p?ed=2048", "host": "example.com"}
    assert stream["security"] == "tls"
    assert stream["tlsSettings"]["serverName"] == "example.com"
    assert stream["tlsSettings"]["fingerprint"] == "chrome"
    assert stream["tlsSettings"]["alpn"] == ["http/1.1"]
    # Xray 26.11.9 removed allowInsecure; skip-cert-verify stays unmapped.
    assert "allowInsecure" not in stream["tlsSettings"]
    assert ws["settings"]["vnext"][0]["users"][0]["id"] == "11111111-1111-1111-1111-111111111111"

    reality = nodes[1].outbound["streamSettings"]
    assert reality["security"] == "reality"
    assert reality["realitySettings"]["publicKey"] == "pbk-public-key"
    assert reality["realitySettings"]["shortId"] == "0123"
    assert reality["realitySettings"]["serverName"] == "www.microsoft.com"
    assert nodes[1].outbound["settings"]["vnext"][0]["users"][0]["flow"] == "xtls-rprx-vision"

    vmess = nodes[2].outbound
    user = vmess["settings"]["vnext"][0]["users"][0]
    assert vmess["protocol"] == "vmess"
    assert user["alterId"] == 0
    assert user["security"] == "auto"
    assert vmess["streamSettings"]["wsSettings"]["path"] == "/v"


def test_parse_base64_uri_list() -> None:
    blob = base64.b64encode(f"{VLESS_LINE}\n{VMESS_LINE}\n".encode()).decode()
    nodes, failed, source = parse_subscription(blob)
    assert source == "base64"
    assert failed == 0
    assert [node.name for node in nodes] == ["US", "JP"]


def test_parse_plain_uri_lines() -> None:
    nodes, failed, source = parse_subscription(f"# comment\n{VLESS_LINE}\n{VMESS_LINE}\n")
    assert source == "uris"
    assert failed == 0
    assert len(nodes) == 2


def test_parse_invalid_uri_line_counts_as_failed() -> None:
    bad = "vless://not-a-valid-uri"
    nodes, failed, source = parse_subscription(bad)
    assert source == "uris"
    assert nodes == []
    assert failed == 1


def test_parse_unrecognized_content_rejected() -> None:
    with pytest.raises(PerWindowError) as exc:
        parse_subscription("hello world, not a subscription")
    assert exc.value.code == ErrorCode.NODE_INVALID


def test_parse_empty_content_rejected() -> None:
    with pytest.raises(PerWindowError) as exc:
        parse_subscription("   \n  ")
    assert exc.value.code == ErrorCode.NODE_INVALID


def test_parse_node_cap() -> None:
    proxies = "\n".join(
        f'  - {{name: "n{i}", type: vless, server: 203.0.113.{i // 250 + 1},'
        f" port: 443, uuid: 11111111-1111-1111-1111-111111111111, network: tcp,"
        f" tls: true}}"
        for i in range(501)
    )
    with pytest.raises(PerWindowError) as exc:
        parse_subscription(f"proxies:\n{proxies}\n")
    assert exc.value.code == ErrorCode.INVALID_REQUEST


def test_parse_clash_plain_vless_ip_policy() -> None:
    yaml_text = """\
proxies:
  - name: "plain-public-ip"
    type: vless
    server: 203.0.113.50
    port: 443
    uuid: 11111111-1111-1111-1111-111111111111
    network: tcp
  - name: "plain-domain"
    type: vless
    server: plain.example.com
    port: 443
    uuid: 22222222-2222-2222-2222-222222222222
    network: tcp
  - name: "plain-private-ip"
    type: vless
    server: 192.168.1.10
    port: 443
    uuid: 33333333-3333-3333-3333-333333333333
    network: tcp
"""
    nodes, failed, source = parse_subscription(yaml_text)
    assert source == "clash"
    # Xray 26.11.x refuses plain VLESS to raw public IPs; it still accepts
    # domains and private IPs, so only the first entry counts as failed.
    assert failed == 1
    assert [node.name for node in nodes] == ["plain-domain", "plain-private-ip"]


def test_is_subscription_url() -> None:
    assert is_subscription_url("https://example.com/sub?token=abc")
    assert is_subscription_url("  http://example.com/sub \n")
    assert not is_subscription_url("https://example.com/a\nhttps://example.com/b")
    assert not is_subscription_url("ftp://example.com/sub")
    assert not is_subscription_url(CLASH_YAML)


def test_subscription_host_strips_token_paths() -> None:
    assert subscription_host("http://sub.example.com/sub/SECRET-TOKEN") == "sub.example.com"
    assert subscription_host("http://sub.example.com:8443/token") == "sub.example.com:8443"
    assert subscription_host("http://user:pass@sub.example.com/p") == "sub.example.com"
    assert subscription_host("  https://example.com/sub \n") == "example.com"
    assert subscription_host("http://[::1") == "manual"


def test_fetch_subscription_ok(sub_port) -> None:
    _SubHandler.body = CLASH_YAML.encode()
    text = fetch_subscription(f"http://127.0.0.1:{sub_port}/sub")
    assert text.startswith("proxies:")


def test_fetch_subscription_http_error(sub_port) -> None:
    _SubHandler.status = 404
    _SubHandler.body = b"nope"
    with pytest.raises(PerWindowError) as exc:
        fetch_subscription(f"http://127.0.0.1:{sub_port}/sub")
    assert exc.value.code == ErrorCode.SERVICE_UNAVAILABLE
    assert "HTTP 404" in exc.value.message


def test_fetch_subscription_too_large(sub_port) -> None:
    _SubHandler.status = 200
    _SubHandler.body = b"x" * (MAX_SUBSCRIPTION_BYTES + 10)
    with pytest.raises(PerWindowError) as exc:
        fetch_subscription(f"http://127.0.0.1:{sub_port}/sub")
    assert exc.value.code == ErrorCode.INVALID_REQUEST


def test_fetch_subscription_bad_url() -> None:
    with pytest.raises(PerWindowError) as exc:
        fetch_subscription("http://127.0.0.1:1/sub", timeout=1.0)
    assert exc.value.code == ErrorCode.SERVICE_UNAVAILABLE
