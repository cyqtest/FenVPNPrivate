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
