"""Tests for node CRUD and settings persistence."""

import sys

import pytest

from agent.errors import ErrorCode, FanVPNError
from agent.protocols import parse_node_uri
from agent.storage import Storage

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="DPAPI is Windows-only")

VLESS = "vless://uuid@example.com:443?security=tls&type=ws&path=%2Fws#Node"


def test_node_crud_and_persistence(tmp_path) -> None:
    db_path = tmp_path / "fanvpn.db"
    node = parse_node_uri(VLESS, node_id="n1")

    with Storage(db_path) as db:
        db.add_node(node)
        assert db.get_node("n1") == node
        assert db.list_nodes() == [node]

    with Storage(db_path) as db:
        assert db.get_node("n1") == node
        db.delete_node("n1")
        assert db.get_node("n1") is None
        assert db.list_nodes() == []


def test_duplicate_node_id_rejected(tmp_path) -> None:
    node = parse_node_uri(VLESS, node_id="n1")
    with Storage(tmp_path / "fanvpn.db") as db:
        db.add_node(node)
        with pytest.raises(FanVPNError) as exc:
            db.add_node(node)
    assert exc.value.code is ErrorCode.NODE_INVALID


def test_missing_node_operations_raise(tmp_path) -> None:
    node = parse_node_uri(VLESS, node_id="missing")
    with Storage(tmp_path / "fanvpn.db") as db:
        with pytest.raises(FanVPNError) as exc:
            db.update_node(node)
        assert exc.value.code is ErrorCode.NODE_NOT_FOUND

        with pytest.raises(FanVPNError) as exc:
            db.delete_node("missing")
        assert exc.value.code is ErrorCode.NODE_NOT_FOUND


def test_settings_default_and_update(tmp_path) -> None:
    with Storage(tmp_path / "fanvpn.db") as db:
        assert db.get_settings() == {"mode": "shared", "shared_node_id": None}

        db.set_settings(mode="independent", shared_node_id="n1")
        assert db.get_settings() == {"mode": "independent", "shared_node_id": "n1"}

        with pytest.raises(FanVPNError):
            db.set_settings(mode="bogus")
