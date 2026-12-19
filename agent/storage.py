"""SQLite storage for PerWindow.

The Core Service is the only writer; the Native Host forwards requests to it.
Node outbounds are stored DPAPI-encrypted. Schema changes go through the
``user_version`` migration in :meth:`Storage._migrate`.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from agent import security
from agent.errors import ErrorCode, PerWindowError
from agent.models import Node

_SCHEMA_VERSION = 2
_MODES = ("shared", "independent")
_ROUTE_MODES = ("global", "smart")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS app_settings (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    mode TEXT NOT NULL DEFAULT 'shared',
    shared_node_id TEXT,
    route_mode TEXT NOT NULL DEFAULT 'global',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS nodes (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    protocol TEXT NOT NULL,
    server TEXT NOT NULL,
    port INTEGER NOT NULL,
    outbound_json_encrypted BLOB NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    source TEXT NOT NULL DEFAULT 'manual',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS browser_profiles (
    browser_id TEXT PRIMARY KEY,
    enabled INTEGER NOT NULL DEFAULT 0,
    node_id TEXT,
    local_port INTEGER NOT NULL,
    last_status TEXT,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS subscriptions (
    source TEXT PRIMARY KEY,
    url_encrypted BLOB NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS operation_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    operation TEXT NOT NULL,
    browser_id TEXT,
    result TEXT NOT NULL,
    message TEXT,
    created_at TEXT NOT NULL
);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {key: row[key] for key in row.keys()}


class Storage:
    """Thin SQLite wrapper used by the Core Service."""

    def __init__(
        self,
        path: Path | str,
        *,
        protect: Callable[[bytes], bytes] = security.protect,
        unprotect: Callable[[bytes], bytes] = security.unprotect,
    ) -> None:
        self._path = Path(path)
        self._protect = protect
        self._unprotect = unprotect
        self._conn = sqlite3.connect(self._path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.executescript(_SCHEMA)
        self._conn.commit()
        self._migrate()

    def _migrate(self) -> None:
        version = self._conn.execute("PRAGMA user_version").fetchone()[0]
        if version >= _SCHEMA_VERSION:
            return
        if version < 1:
            # DBs created before route_mode existed get the column added; for
            # fresh DBs the column already exists and the ALTER is a no-op.
            try:
                self._conn.execute(
                    "ALTER TABLE app_settings ADD COLUMN route_mode TEXT"
                    " NOT NULL DEFAULT 'global'"
                )
            except sqlite3.OperationalError:
                pass
        if version < 2:
            # Node subscription origin (URL host or "manual"); same pattern.
            try:
                self._conn.execute(
                    "ALTER TABLE nodes ADD COLUMN source TEXT NOT NULL DEFAULT 'manual'"
                )
            except sqlite3.OperationalError:
                pass
        self._conn.execute(f"PRAGMA user_version = {_SCHEMA_VERSION}")
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> "Storage":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    # -- nodes -------------------------------------------------------------
    def _encode_outbound(self, node: Node) -> bytes:
        raw = json.dumps(node.outbound, ensure_ascii=False).encode("utf-8")
        return self._protect(raw)

    def _row_to_node(self, row: sqlite3.Row) -> Node:
        outbound = json.loads(self._unprotect(row["outbound_json_encrypted"]).decode("utf-8"))
        return Node(
            id=row["id"],
            name=row["name"],
            protocol=row["protocol"],
            server=row["server"],
            port=row["port"],
            outbound=outbound,
            source=row["source"],
        )

    def add_node(self, node: Node) -> None:
        now = _now()
        try:
            self._conn.execute(
                "INSERT INTO nodes"
                " (id, name, protocol, server, port, outbound_json_encrypted, enabled, source, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?, ?)",
                (
                    node.id,
                    node.name,
                    node.protocol,
                    node.server,
                    node.port,
                    self._encode_outbound(node),
                    node.source,
                    now,
                    now,
                ),
            )
            self._conn.commit()
        except sqlite3.IntegrityError as exc:
            self._conn.rollback()
            raise PerWindowError(ErrorCode.NODE_INVALID, f"duplicate node id: {node.id}") from exc

    def get_node(self, node_id: str) -> Node | None:
        row = self._conn.execute("SELECT * FROM nodes WHERE id = ?", (node_id,)).fetchone()
        return self._row_to_node(row) if row is not None else None

    def list_nodes(self) -> list[Node]:
        rows = self._conn.execute("SELECT * FROM nodes ORDER BY created_at, id").fetchall()
        return [self._row_to_node(row) for row in rows]

    def update_node(self, node: Node) -> None:
        cursor = self._conn.execute(
            "UPDATE nodes SET name = ?, protocol = ?, server = ?, port = ?,"
            " outbound_json_encrypted = ?, updated_at = ? WHERE id = ?",
            (
                node.name,
                node.protocol,
                node.server,
                node.port,
                self._encode_outbound(node),
                _now(),
                node.id,
            ),
        )
        if cursor.rowcount == 0:
            self._conn.rollback()
            raise PerWindowError(ErrorCode.NODE_NOT_FOUND, f"node not found: {node.id}")
        self._conn.commit()

    def delete_node(self, node_id: str) -> None:
        cursor = self._conn.execute("DELETE FROM nodes WHERE id = ?", (node_id,))
        if cursor.rowcount == 0:
            self._conn.rollback()
            raise PerWindowError(ErrorCode.NODE_NOT_FOUND, f"node not found: {node_id}")
        self._conn.commit()

    # -- settings ----------------------------------------------------------
    def get_settings(self) -> dict[str, Any]:
        row = self._conn.execute(
            "SELECT mode, shared_node_id, route_mode FROM app_settings WHERE id = 1"
        ).fetchone()
        if row is None:
            return {"mode": "shared", "shared_node_id": None, "route_mode": "global"}
        return _row_to_dict(row)

    def set_settings(
        self,
        *,
        mode: str,
        shared_node_id: str | None = None,
        route_mode: str = "global",
    ) -> None:
        if mode not in _MODES:
            raise PerWindowError(ErrorCode.INVALID_REQUEST, f"unsupported mode: {mode}")
        if route_mode not in _ROUTE_MODES:
            raise PerWindowError(ErrorCode.INVALID_REQUEST, f"unsupported route mode: {route_mode}")
        now = _now()
        self._conn.execute(
            "INSERT INTO app_settings (id, mode, shared_node_id, route_mode, created_at, updated_at)"
            " VALUES (1, ?, ?, ?, ?, ?)"
            " ON CONFLICT(id) DO UPDATE SET"
            " mode = excluded.mode, shared_node_id = excluded.shared_node_id,"
            " route_mode = excluded.route_mode, updated_at = excluded.updated_at",
            (mode, shared_node_id, route_mode, now, now),
        )
        self._conn.commit()

    # -- browser profiles ---------------------------------------------------
    def get_browser_profile(self, browser_id: str) -> dict[str, Any] | None:
        row = self._conn.execute(
            "SELECT * FROM browser_profiles WHERE browser_id = ?", (browser_id,)
        ).fetchone()
        return _row_to_dict(row) if row is not None else None

    def list_browser_profiles(self) -> list[dict[str, Any]]:
        rows = self._conn.execute("SELECT * FROM browser_profiles ORDER BY browser_id").fetchall()
        return [_row_to_dict(row) for row in rows]

    def set_browser_profile(
        self,
        browser_id: str,
        *,
        enabled: bool,
        node_id: str | None,
        local_port: int,
        last_status: str | None = None,
    ) -> None:
        self._conn.execute(
            "INSERT INTO browser_profiles"
            " (browser_id, enabled, node_id, local_port, last_status, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?)"
            " ON CONFLICT(browser_id) DO UPDATE SET"
            " enabled = excluded.enabled, node_id = excluded.node_id,"
            " local_port = excluded.local_port, last_status = excluded.last_status,"
            " updated_at = excluded.updated_at",
            (browser_id, int(enabled), node_id, local_port, last_status, _now()),
        )
        self._conn.commit()

    # -- subscriptions -------------------------------------------------------
    def upsert_subscription(self, source: str, *, url: str) -> None:
        """Store or replace the subscription URL behind a source label.

        The URL is encrypted like node outbounds: subscription paths embed
        credential tokens, so only ciphertext ever touches the disk.
        """
        now = _now()
        self._conn.execute(
            "INSERT INTO subscriptions (source, url_encrypted, created_at, updated_at)"
            " VALUES (?, ?, ?, ?)"
            " ON CONFLICT(source) DO UPDATE SET"
            " url_encrypted = excluded.url_encrypted, updated_at = excluded.updated_at",
            (source, self._protect(url.encode("utf-8")), now, now),
        )
        self._conn.commit()

    def get_subscription(self, source: str) -> str | None:
        row = self._conn.execute(
            "SELECT url_encrypted FROM subscriptions WHERE source = ?", (source,)
        ).fetchone()
        if row is None:
            return None
        return self._unprotect(row["url_encrypted"]).decode("utf-8")

    def list_subscription_sources(self) -> list[str]:
        rows = self._conn.execute("SELECT source FROM subscriptions ORDER BY source").fetchall()
        return [row["source"] for row in rows]

    def delete_subscription(self, source: str) -> None:
        self._conn.execute("DELETE FROM subscriptions WHERE source = ?", (source,))
        self._conn.commit()

    # -- operation logs ------------------------------------------------------
    def add_operation_log(
        self, *, operation: str, browser_id: str | None, result: str, message: str = ""
    ) -> None:
        self._conn.execute(
            "INSERT INTO operation_logs (operation, browser_id, result, message, created_at)"
            " VALUES (?, ?, ?, ?, ?)",
            (operation, browser_id, result, message, _now()),
        )
        self._conn.commit()

    def list_operation_logs(self, limit: int = 100) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            "SELECT * FROM operation_logs ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
        return [_row_to_dict(row) for row in rows]
