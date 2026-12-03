"""SQLite storage for FanVPN Private.

The Core Service is the only writer; the Native Host forwards requests to it.
Node outbounds are stored DPAPI-encrypted.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from agent import security
from agent.errors import ErrorCode, FanVPNError
from agent.models import Node

_SCHEMA = """
CREATE TABLE IF NOT EXISTS app_settings (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    mode TEXT NOT NULL DEFAULT 'shared',
    shared_node_id TEXT,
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
        self._conn = sqlite3.connect(self._path)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.executescript(_SCHEMA)
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> "Storage":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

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
        )

    def add_node(self, node: Node) -> None:
        now = _now()
        try:
            self._conn.execute(
                "INSERT INTO nodes"
                " (id, name, protocol, server, port, outbound_json_encrypted, enabled, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?)",
                (
                    node.id,
                    node.name,
                    node.protocol,
                    node.server,
                    node.port,
                    self._encode_outbound(node),
                    now,
                    now,
                ),
            )
            self._conn.commit()
        except sqlite3.IntegrityError as exc:
            self._conn.rollback()
            raise FanVPNError(ErrorCode.NODE_INVALID, f"duplicate node id: {node.id}") from exc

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
            raise FanVPNError(ErrorCode.NODE_NOT_FOUND, f"node not found: {node.id}")
        self._conn.commit()

    def delete_node(self, node_id: str) -> None:
        cursor = self._conn.execute("DELETE FROM nodes WHERE id = ?", (node_id,))
        if cursor.rowcount == 0:
            self._conn.rollback()
            raise FanVPNError(ErrorCode.NODE_NOT_FOUND, f"node not found: {node_id}")
        self._conn.commit()

    def get_settings(self) -> dict[str, Any]:
        row = self._conn.execute(
            "SELECT mode, shared_node_id FROM app_settings WHERE id = 1"
        ).fetchone()
        if row is None:
            return {"mode": "shared", "shared_node_id": None}
        return {"mode": row["mode"], "shared_node_id": row["shared_node_id"]}

    def set_settings(self, *, mode: str, shared_node_id: str | None = None) -> None:
        if mode not in ("shared", "independent"):
            raise FanVPNError(ErrorCode.INVALID_REQUEST, f"unsupported mode: {mode}")
        now = _now()
        self._conn.execute(
            "INSERT INTO app_settings (id, mode, shared_node_id, created_at, updated_at)"
            " VALUES (1, ?, ?, ?, ?)"
            " ON CONFLICT(id) DO UPDATE SET"
            " mode = excluded.mode, shared_node_id = excluded.shared_node_id,"
            " updated_at = excluded.updated_at",
            (mode, shared_node_id, now, now),
        )
        self._conn.commit()
