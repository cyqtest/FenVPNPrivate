"""Tests for node CRUD and settings persistence."""

import sys

import pytest

from agent.errors import ErrorCode, PerWindowError
from agent.protocols import parse_node_uri
from agent.storage import Storage

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="DPAPI is Windows-only")

VLESS = "vless://uuid@example.com:443?security=tls&type=ws&path=%2Fws#Node"


def test_node_crud_and_persistence(tmp_path) -> None:
    db_path = tmp_path / "perwindow.db"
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
    with Storage(tmp_path / "perwindow.db") as db:
        db.add_node(node)
        with pytest.raises(PerWindowError) as exc:
            db.add_node(node)
    assert exc.value.code is ErrorCode.NODE_INVALID


def test_missing_node_operations_raise(tmp_path) -> None:
    node = parse_node_uri(VLESS, node_id="missing")
    with Storage(tmp_path / "perwindow.db") as db:
        with pytest.raises(PerWindowError) as exc:
            db.update_node(node)
        assert exc.value.code is ErrorCode.NODE_NOT_FOUND

        with pytest.raises(PerWindowError) as exc:
            db.delete_node("missing")
        assert exc.value.code is ErrorCode.NODE_NOT_FOUND


def test_settings_default_and_update(tmp_path) -> None:
    with Storage(tmp_path / "perwindow.db") as db:
        assert db.get_settings() == {
            "mode": "shared",
            "shared_node_id": None,
            "route_mode": "global",
        }

        db.set_settings(mode="independent", shared_node_id="n1")
        assert db.get_settings() == {
            "mode": "independent",
            "shared_node_id": "n1",
            "route_mode": "global",
        }

        db.set_settings(mode="shared", shared_node_id=None, route_mode="smart")
        assert db.get_settings()["route_mode"] == "smart"

        with pytest.raises(PerWindowError):
            db.set_settings(mode="bogus")
        with pytest.raises(PerWindowError):
            db.set_settings(mode="shared", route_mode="bogus")


def test_migration_adds_route_mode_to_legacy_db(tmp_path) -> None:
    import sqlite3

    db_path = tmp_path / "legacy.db"
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE app_settings (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            mode TEXT NOT NULL DEFAULT 'shared',
            shared_node_id TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        INSERT INTO app_settings (id, mode, shared_node_id, created_at, updated_at)
        VALUES (1, 'shared', NULL, 't0', 't0');
        """
    )
    conn.commit()
    conn.close()

    with Storage(db_path) as db:
        assert db.get_settings() == {
            "mode": "shared",
            "shared_node_id": None,
            "route_mode": "global",
        }


def test_node_source_roundtrip(tmp_path) -> None:
    import dataclasses

    node = dataclasses.replace(
        parse_node_uri(VLESS, node_id="n1"), source="sub.example.com"
    )
    with Storage(tmp_path / "perwindow.db") as db:
        db.add_node(node)
        assert db.get_node("n1") == node
        assert db.list_nodes() == [node]


def test_migration_adds_source_to_v1_db(tmp_path) -> None:
    import json
    import sqlite3

    db_path = tmp_path / "v1.db"
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE app_settings (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            mode TEXT NOT NULL DEFAULT 'shared',
            shared_node_id TEXT,
            route_mode TEXT NOT NULL DEFAULT 'global',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        INSERT INTO app_settings (id, mode, shared_node_id, route_mode, created_at, updated_at)
        VALUES (1, 'shared', NULL, 'global', 't0', 't0');
        CREATE TABLE nodes (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            protocol TEXT NOT NULL,
            server TEXT NOT NULL,
            port INTEGER NOT NULL,
            outbound_json_encrypted BLOB NOT NULL,
            enabled INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        INSERT INTO nodes (
            id, name, protocol, server, port, outbound_json_encrypted,
            enabled, created_at, updated_at
        ) VALUES (
            'n1', 'Legacy', 'vless', '203.0.113.10', 443, x'7b7d', 1, 't0', 't0'
        );
        """
    )
    conn.execute("PRAGMA user_version = 1")
    conn.commit()
    conn.close()

    # Identity protect/unprotect: the hand-inserted outbound stays plaintext.
    with Storage(db_path, protect=lambda b: b, unprotect=lambda b: b) as db:
        node = db.get_node("n1")
        assert node is not None
        assert node.source == "manual"
        assert node.outbound == {}


def test_browser_profile_upsert(tmp_path) -> None:
    with Storage(tmp_path / "perwindow.db") as db:
        assert db.list_browser_profiles() == []

        db.set_browser_profile(
            "chrome", enabled=True, node_id="n1", local_port=10808, last_status="connected"
        )
        profile = db.get_browser_profile("chrome")
        assert profile is not None
        assert set(profile) == {
            "browser_id",
            "enabled",
            "node_id",
            "local_port",
            "last_status",
            "updated_at",
        }
        assert (profile["browser_id"], profile["enabled"], profile["node_id"]) == (
            "chrome",
            1,
            "n1",
        )
        assert (profile["local_port"], profile["last_status"]) == (10808, "connected")

        db.set_browser_profile(
            "chrome", enabled=False, node_id=None, local_port=10808, last_status="disconnected"
        )
        assert db.get_browser_profile("chrome")["enabled"] == 0
        assert db.get_browser_profile("edge") is None


def test_operation_logs_order_and_fields(tmp_path) -> None:
    with Storage(tmp_path / "perwindow.db") as db:
        db.add_operation_log(
            operation="connect_browser", browser_id="chrome", result="success"
        )
        db.add_operation_log(
            operation="set_mode", browser_id=None, result="failed", message="bad mode"
        )
        logs = db.list_operation_logs(10)
        assert logs[0]["operation"] == "set_mode"
        assert logs[0]["message"] == "bad mode"
        assert logs[-1]["operation"] == "connect_browser"


def test_subscription_crud_upsert_and_persistence(tmp_path) -> None:
    url = "https://sub.example.com/token/abcdef"
    db_path = tmp_path / "perwindow.db"

    with Storage(db_path) as db:
        assert db.list_subscription_sources() == []
        assert db.get_subscription("sub.example.com") is None

        db.upsert_subscription("sub.example.com", url=url)
        assert db.get_subscription("sub.example.com") == url
        assert db.list_subscription_sources() == ["sub.example.com"]

        # Same source label replaces the URL instead of adding a row.
        db.upsert_subscription("sub.example.com", url=url + "2")
        assert db.get_subscription("sub.example.com") == url + "2"
        assert db.list_subscription_sources() == ["sub.example.com"]

        db.upsert_subscription("other.example.com", url=url)
        assert db.list_subscription_sources() == ["other.example.com", "sub.example.com"]

    # The URL survives restarts but only as ciphertext on disk.
    with Storage(db_path) as db:
        assert db.get_subscription("sub.example.com") == url + "2"
        assert url.encode("utf-8") not in db_path.read_bytes()

        db.delete_subscription("sub.example.com")
        assert db.get_subscription("sub.example.com") is None
        assert db.list_subscription_sources() == ["other.example.com"]
