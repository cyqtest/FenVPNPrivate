"""Tests for the Xray config builder (pure functions, no process spawn)."""

import base64
import json

import pytest

from agent.config_builder import BROWSER_INBOUNDS, build_config, build_speedtest_config
from agent.errors import ErrorCode, PerWindowError
from agent.protocols import parse_node_uri

VLESS = "vless://uuid@us.example.com:443?security=tls&type=tcp#US"


def _vmess() -> str:
    payload = {
        "v": "2",
        "ps": "JP",
        "add": "jp.example.com",
        "port": "8443",
        "id": "11111111-2222-3333-4444-555555555555",
        "aid": "0",
        "scy": "auto",
        "net": "tcp",
        "tls": "tls",
    }
    encoded = base64.urlsafe_b64encode(json.dumps(payload).encode("utf-8")).decode("ascii")
    return f"vmess://{encoded}"


def _nodes() -> list:
    return [parse_node_uri(VLESS, node_id="n1"), parse_node_uri(_vmess(), node_id="n2")]


def test_inbounds_and_base_outbounds_are_fixed() -> None:
    config = build_config([], {})

    assert [(i["tag"], i["port"], i["listen"]) for i in config["inbounds"]] == [
        (tag, port, "127.0.0.1") for tag, port in BROWSER_INBOUNDS.values()
    ]
    assert config["outbounds"][0]["tag"] == "direct"
    assert config["outbounds"][1]["tag"] == "block"
    assert config["routing"]["domainStrategy"] == "IPIfNonMatch"


def test_shared_mode_maps_all_browsers_to_one_node() -> None:
    config = build_config(_nodes(), {"chrome": "n1", "edge": "n1"})
    tags = {(r["inboundTag"][0], r["outboundTag"]) for r in config["routing"]["rules"] if "inboundTag" in r}
    assert ("chrome-in", "node-n1") in tags
    assert ("edge-in", "node-n1") in tags
    assert config["outbounds"][-2]["tag"] == "node-n1"
    assert config["outbounds"][-1]["tag"] == "node-n2"


def test_independent_mode_maps_browsers_separately() -> None:
    config = build_config(_nodes(), {"chrome": "n1", "edge": "n2"})
    tags = {r["inboundTag"][0]: r["outboundTag"] for r in config["routing"]["rules"] if "inboundTag" in r}
    assert tags["chrome-in"] == "node-n1"
    assert tags["edge-in"] == "node-n2"


def test_speedtest_config_pairs_inbound_to_node() -> None:
    config = build_speedtest_config([(_nodes()[0], 40001), (_nodes()[1], 40002)])

    assert [(i["tag"], i["port"], i["listen"]) for i in config["inbounds"]] == [
        ("speedtest-0", 40001, "127.0.0.1"),
        ("speedtest-1", 40002, "127.0.0.1"),
    ]
    assert config["outbounds"][0]["tag"] == "direct"
    assert [o["tag"] for o in config["outbounds"][1:]] == ["node-n1", "node-n2"]
    rules = {r["inboundTag"][0]: r["outboundTag"] for r in config["routing"]["rules"]}
    assert rules == {"speedtest-0": "node-n1", "speedtest-1": "node-n2"}


def test_speedtest_config_rejects_duplicate_ports() -> None:
    with pytest.raises(PerWindowError) as exc:
        build_speedtest_config([(_nodes()[0], 40001), (_nodes()[1], 40001)])
    assert exc.value.code == ErrorCode.INVALID_REQUEST


def test_private_direct_rule_always_first() -> None:
    config = build_config([], {})
    first = config["routing"]["rules"][0]
    assert first["ip"] == ["geoip:private"]
    assert first["outboundTag"] == "direct"


def test_smart_mode_adds_cn_rules_before_browser_rules() -> None:
    config = build_config(_nodes(), {"chrome": "n1"}, route_mode="smart")
    rules = config["routing"]["rules"]
    assert rules[1]["domain"] == ["geosite:cn"]
    assert rules[2]["ip"] == ["geoip:cn"]
    assert rules[3]["inboundTag"] == ["chrome-in"]


def test_global_mode_has_no_cn_rules() -> None:
    config = build_config(_nodes(), {"chrome": "n1"}, route_mode="global")
    rules = config["routing"]["rules"]
    assert len(rules) == 2  # private direct + chrome-in


def test_unknown_node_raises() -> None:
    with pytest.raises(PerWindowError) as exc:
        build_config(_nodes(), {"chrome": "missing"})
    assert exc.value.code is ErrorCode.NODE_NOT_FOUND


def test_unknown_browser_raises() -> None:
    with pytest.raises(PerWindowError) as exc:
        build_config(_nodes(), {"safari": "n1"})
    assert exc.value.code is ErrorCode.INVALID_REQUEST


def test_unknown_route_mode_raises() -> None:
    with pytest.raises(PerWindowError) as exc:
        build_config([], {}, route_mode="bogus")
    assert exc.value.code is ErrorCode.INVALID_REQUEST


def test_ports_override_and_validation() -> None:
    config = build_config(
        [], {}, ports={"chrome": 20000, "edge": 20001, "firefox": 20002}
    )
    assert [(inbound["tag"], inbound["port"]) for inbound in config["inbounds"]] == [
        ("chrome-in", 20000),
        ("edge-in", 20001),
        ("firefox-in", 20002),
    ]

    with pytest.raises(PerWindowError) as exc:
        build_config([], {}, ports={"safari": 1})
    assert exc.value.code is ErrorCode.INVALID_REQUEST

    with pytest.raises(PerWindowError) as exc:
        build_config([], {}, ports={"chrome": 20000, "edge": 20000})
    assert exc.value.code is ErrorCode.INVALID_REQUEST


def test_browsers_scope_limits_inbounds() -> None:
    config = build_config([], {}, browsers=("chrome",), ports={"chrome": 20000})
    assert [(i["tag"], i["port"]) for i in config["inbounds"]] == [("chrome-in", 20000)]


def test_browsers_scope_rejects_unknown_browser() -> None:
    with pytest.raises(PerWindowError) as exc:
        build_config([], {}, browsers=("safari",))
    assert exc.value.code is ErrorCode.INVALID_REQUEST


def test_browsers_scope_rejects_ports_outside_scope() -> None:
    with pytest.raises(PerWindowError) as exc:
        build_config([], {}, browsers=("chrome",), ports={"edge": 20001})
    assert exc.value.code is ErrorCode.INVALID_REQUEST


def test_browsers_scope_rejects_out_of_scope_assignment() -> None:
    with pytest.raises(PerWindowError) as exc:
        build_config(_nodes(), {"edge": "n1"}, browsers=("chrome",))
    assert exc.value.code is ErrorCode.INVALID_REQUEST
