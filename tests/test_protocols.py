"""Tests for VLESS / VMess URI parsing."""

import base64
import json

import pytest

from agent.errors import ErrorCode, PerWindowError
from agent.protocols import parse_node_uri
from agent.protocols.base import build_node_from_fields

VLESS_WS_TLS = (
    "vless://11111111-1111-1111-1111-111111111111@example.com:443"
    "?encryption=none&security=tls&sni=example.com&type=ws"
    "&host=example.com&path=%2Fws&fp=chrome#US-Node"
)

VLESS_REALITY = (
    "vless://22222222-2222-2222-2222-222222222222@1.2.3.4:443"
    "?encryption=none&security=reality&sni=www.microsoft.com&fp=chrome"
    "&pbk=PUBLICKEY&sid=abcd&type=tcp&flow=xtls-rprx-vision#JP"
)


def test_parse_vless_ws_tls() -> None:
    node = parse_node_uri(VLESS_WS_TLS, node_id="n1")

    assert node.protocol == "vless"
    assert node.server == "example.com"
    assert node.port == 443
    assert node.name == "US-Node"
    assert node.outbound["tag"] == "node-n1"

    stream = node.outbound["streamSettings"]
    assert stream["network"] == "ws"
    assert stream["security"] == "tls"
    assert stream["wsSettings"] == {"path": "/ws", "host": "example.com"}
    assert stream["tlsSettings"]["serverName"] == "example.com"
    assert stream["tlsSettings"]["fingerprint"] == "chrome"

    user = node.outbound["settings"]["vnext"][0]["users"][0]
    assert user["id"] == "11111111-1111-1111-1111-111111111111"
    assert user["encryption"] == "none"


def test_parse_vless_reality() -> None:
    node = parse_node_uri(VLESS_REALITY, node_id="n2")

    stream = node.outbound["streamSettings"]
    assert stream["security"] == "reality"
    assert stream["realitySettings"]["publicKey"] == "PUBLICKEY"
    assert stream["realitySettings"]["shortId"] == "abcd"
    assert stream["realitySettings"]["serverName"] == "www.microsoft.com"
    assert node.outbound["settings"]["vnext"][0]["users"][0]["flow"] == "xtls-rprx-vision"


def test_parse_vmess_ws_tls() -> None:
    payload = {
        "v": "2",
        "ps": "HK-Node",
        "add": "hk.example.com",
        "port": "8443",
        "id": "33333333-3333-3333-3333-333333333333",
        "aid": "0",
        "scy": "auto",
        "net": "ws",
        "type": "none",
        "host": "hk.example.com",
        "path": "/vm",
        "tls": "tls",
        "sni": "hk.example.com",
    }
    encoded = base64.urlsafe_b64encode(json.dumps(payload).encode("utf-8")).decode("ascii")
    node = parse_node_uri(f"vmess://{encoded}", node_id="n3")

    assert node.protocol == "vmess"
    assert node.name == "HK-Node"
    assert node.server == "hk.example.com"
    assert node.port == 8443

    stream = node.outbound["streamSettings"]
    assert stream["network"] == "ws"
    assert stream["security"] == "tls"
    assert stream["wsSettings"]["path"] == "/vm"

    user = node.outbound["settings"]["vnext"][0]["users"][0]
    assert user["id"] == "33333333-3333-3333-3333-333333333333"
    assert user["alterId"] == 0
    assert user["security"] == "auto"


@pytest.mark.parametrize(
    "uri",
    [
        "vless://@example.com:443",
        "vless://uuid@:443",
        "vless://uuid@example.com",
        "trojan://uuid@example.com:443",
    ],
)
def test_invalid_uris_rejected(uri: str) -> None:
    with pytest.raises(PerWindowError) as exc:
        parse_node_uri(uri, node_id="bad")
    assert exc.value.code is ErrorCode.NODE_INVALID


def test_reality_requires_public_key() -> None:
    uri = (
        "vless://44444444-4444-4444-4444-444444444444@example.com:443"
        "?security=reality&sni=example.com&type=tcp"
    )
    with pytest.raises(PerWindowError) as exc:
        parse_node_uri(uri, node_id="bad")
    assert exc.value.code is ErrorCode.NODE_INVALID
    assert "pbk" in str(exc.value)


def test_build_vless_from_fields() -> None:
    node = build_node_from_fields(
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
        node_id="m1",
    )

    assert node.protocol == "vless"
    assert node.name == "Manual"
    stream = node.outbound["streamSettings"]
    assert stream["wsSettings"] == {"path": "/p", "host": "a.example.com"}
    assert stream["tlsSettings"]["serverName"] == "a.example.com"
    assert node.outbound["settings"]["vnext"][0]["users"][0]["id"] == (
        "aaaaaaaa-1111-1111-1111-111111111111"
    )


def test_build_vmess_from_fields() -> None:
    node = build_node_from_fields(
        {
            "protocol": "vmess",
            "server": "b.example.com",
            "port": 8443,
            "uuid": "bbbbbbbb-2222-2222-2222-222222222222",
            "alterId": 64,
            "cipher": "aes-128-gcm",
            "network": "tcp",
        },
        node_id="m2",
    )
    user = node.outbound["settings"]["vnext"][0]["users"][0]
    assert user == {
        "id": "bbbbbbbb-2222-2222-2222-222222222222",
        "alterId": 64,
        "security": "aes-128-gcm",
    }


@pytest.mark.parametrize(
    "fields",
    [
        {"protocol": "trojan", "server": "x", "port": 1, "uuid": "u"},
        {"protocol": "vless", "server": "x", "port": 1},
        {"protocol": "vless", "uuid": "u", "port": 1},
        {"protocol": "vless", "uuid": "u", "server": "x", "port": "abc"},
    ],
)
def test_build_node_from_fields_rejects_invalid(fields: dict) -> None:
    with pytest.raises(PerWindowError) as exc:
        build_node_from_fields(fields, node_id="bad")
    assert exc.value.code is ErrorCode.NODE_INVALID
