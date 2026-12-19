"""Core Service: the single control plane for nodes, Xray and browsers.

State transitions follow the plan's rule: compute assignments first, validate
the generated config, persist, apply, then verify. Any failure rolls the
affected state back so a browser is never left "connected but broken".
"""

from __future__ import annotations

import secrets
import shutil
import threading
import uuid as uuid_module
from dataclasses import replace
from pathlib import Path
from typing import Any, Sequence

from agent import __version__, connectivity
from agent.config_builder import BROWSER_INBOUNDS, build_config, build_speedtest_config
from agent.envelope import fail, ok
from agent.errors import ErrorCode, PerWindowError
from agent.logger import get_logger
from agent.models import Node
from agent.protocols import parse_node_uri
from agent.protocols.base import build_node_from_fields
from agent.security import protect, unprotect
from agent.storage import Storage
from agent.subscription import (
    MAX_SUBSCRIPTION_BYTES,
    fetch_subscription,
    is_subscription_url,
    parse_subscription,
    subscription_host,
)
from agent.xray_manager import XrayManager

logger = get_logger(__name__)

#: Firefox inbound is reserved in V1.0 and cannot be connected.
SUPPORTED_BROWSERS = ("chrome", "edge")
_READ_ONLY_ACTIONS = {"get_state", "get_logs"}
_DEFAULT_TEST_TARGET = ("www.gstatic.com", 80, "/generate_204")
_MAX_IMPORT_BATCH = 500
_MAX_SPEEDTEST_NODES = 200
_SPEEDTEST_PROBE_TIMEOUT = 5.0
#: Parallel probes per request. A dead node always waits out the whole probe
#: timeout, so one request only finishes in a single round when the pool
#: covers most of its nodes.
_SPEEDTEST_WORKERS = 64

#: Every action the Core Service accepts (also the Native Host allowlist).
ACTIONS = frozenset(
    {
        "get_state",
        "add_node",
        "update_node",
        "delete_node",
        "delete_nodes",
        "import_node",
        "import_nodes",
        "import_subscription",
        "delete_all_nodes",
        "delete_source_nodes",
        "update_subscription",
        "set_mode",
        "set_shared_node",
        "set_route_mode",
        "set_browser_node",
        "connect_browser",
        "disconnect_browser",
        "test_browser",
        "test_nodes",
        "get_logs",
        "shutdown",
    }
)


class CoreService:
    """Owns storage + XrayManager and exposes the action API."""

    def __init__(
        self,
        *,
        data_dir: Path | str,
        xray_path: Path | str,
        runtime_dir: Path | str | None = None,
        inbound_ports: dict[str, int] | None = None,
        browsers: Sequence[str] | None = None,
        test_target: tuple[str, int, str] = _DEFAULT_TEST_TARGET,
    ) -> None:
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.runtime_dir = (
            Path(runtime_dir) if runtime_dir is not None else self.data_dir.parent / "runtime"
        )
        self.inbound_ports = dict(inbound_ports) if inbound_ports else {}
        self.browsers = tuple(browsers) if browsers else tuple(BROWSER_INBOUNDS)
        unknown_browsers = set(self.browsers) - set(BROWSER_INBOUNDS)
        if unknown_browsers:
            raise PerWindowError(
                ErrorCode.INVALID_REQUEST, f"unsupported browsers: {sorted(unknown_browsers)}"
            )
        self.test_target = test_target

        verify_ports = tuple(
            self.inbound_ports.get(browser, BROWSER_INBOUNDS[browser][1])
            for browser in self.browsers
        )
        self.storage = Storage(self.data_dir / "perwindow.db")
        self.manager = XrayManager(
            xray_path, self.runtime_dir / "config.json", verify_ports=verify_ports
        )
        self._lock = threading.RLock()
        self._token_cache: str | None = None
        self._handlers: dict[str, Callable[[dict[str, Any]], Any]] = {
            "get_state": self._get_state,
            "add_node": self._add_node,
            "update_node": self._update_node,
            "delete_node": self._delete_node,
            "delete_nodes": self._delete_nodes,
            "import_node": self._import_node,
            "import_nodes": self._import_nodes,
            "import_subscription": self._import_subscription,
            "delete_all_nodes": self._delete_all_nodes,
            "delete_source_nodes": self._delete_source_nodes,
            "update_subscription": self._update_subscription,
            "set_mode": self._set_mode,
            "set_shared_node": self._set_shared_node,
            "set_route_mode": self._set_route_mode,
            "set_browser_node": self._set_browser_node,
            "connect_browser": self._connect_browser,
            "disconnect_browser": self._disconnect_browser,
            "test_browser": self._test_browser,
            "test_nodes": self._test_nodes,
            "get_logs": self._get_logs,
            "shutdown": self._shutdown,
        }

    # -- lifecycle ----------------------------------------------------------
    def restore(self) -> None:
        """Re-apply persisted assignments at startup (best effort)."""
        try:
            with self._lock:
                self._sync_xray()
        except PerWindowError as exc:
            logger.error("failed to restore proxy state: %s", exc.message)

    def close(self) -> None:
        """Stop Xray and release the database."""
        with self._lock:
            self.manager.stop()
            self.storage.close()

    def has_enabled_browser(self) -> bool:
        """True when any browser served by this instance is connected."""
        return any(
            profile.get("enabled")
            for profile in self.storage.list_browser_profiles()
            if profile["browser_id"] in self.browsers
        )

    def handle(self, action: str, payload: Any) -> dict[str, Any]:
        """Dispatch one action and wrap the outcome in a response envelope."""
        handler = self._handlers.get(action)
        if handler is None:
            return fail(ErrorCode.INVALID_REQUEST, f"unknown action: {action}")
        data: Any = None
        try:
            with self._lock:
                data = handler(payload if isinstance(payload, dict) else {})
        except PerWindowError as exc:
            self._record_op(action, payload, "failed", exc.message)
            return fail(exc.code, exc.message)
        except Exception as exc:  # unexpected; never leak internals
            logger.error("action %s crashed", action, exc_info=True)
            self._record_op(action, payload, "failed", "internal error")
            return fail(ErrorCode.SERVICE_UNAVAILABLE, "internal error")
        if action not in _READ_ONLY_ACTIONS:
            self._record_op(action, payload, "success", "")
        return ok(data)

    def _record_op(self, action: str, payload: Any, result: str, message: str) -> None:
        try:
            browser = payload.get("browser") if isinstance(payload, dict) else None
            self.storage.add_operation_log(
                operation=action, browser_id=browser, result=result, message=message[:200]
            )
        except Exception:
            logger.warning("failed to write operation log", exc_info=True)

    # -- token ---------------------------------------------------------------
    def get_token(self) -> str:
        """Return the DPAPI-protected bearer token, creating it on first use."""
        with self._lock:
            if self._token_cache:
                return self._token_cache
            token_path = self.data_dir / "token.bin"
            if token_path.exists():
                try:
                    self._token_cache = unprotect(token_path.read_bytes()).decode("utf-8")
                    return self._token_cache
                except Exception:
                    logger.warning("token file unreadable, rotating token")
            token = secrets.token_urlsafe(32)
            token_path.write_bytes(protect(token.encode("utf-8")))
            self._token_cache = token
            return token

    # -- helpers ---------------------------------------------------------------
    def _require_browser(self, payload: dict[str, Any]) -> str:
        browser = str(payload.get("browser") or "").strip().lower()
        if browser not in BROWSER_INBOUNDS:
            raise PerWindowError(
                ErrorCode.INVALID_REQUEST, f"unsupported browser: {browser or 'missing'}"
            )
        if browser not in SUPPORTED_BROWSERS:
            raise PerWindowError(
                ErrorCode.BROWSER_NOT_SUPPORTED, f"{browser} is reserved for a future release"
            )
        if browser not in self.browsers:
            raise PerWindowError(
                ErrorCode.INVALID_REQUEST, f"{browser} is not served by this instance"
            )
        return browser

    def _require_node_id(self, payload: dict[str, Any], key: str = "node_id") -> str:
        node_id = str(payload.get(key) or "").strip()
        if not node_id:
            raise PerWindowError(ErrorCode.INVALID_REQUEST, f"missing {key}")
        if self.storage.get_node(node_id) is None:
            raise PerWindowError(ErrorCode.NODE_NOT_FOUND, f"node not found: {node_id}")
        return node_id

    @staticmethod
    def _node_summary(node: Node) -> dict[str, Any]:
        # Deliberately excludes outbound/uuid: never ship secrets to clients.
        return {
            "id": node.id,
            "name": node.name,
            "protocol": node.protocol,
            "server": node.server,
            "port": node.port,
            "source": node.source,
        }

    def _resolve_node_for_browser(
        self, browser: str, profile: dict[str, Any] | None, settings: dict[str, Any]
    ) -> str | None:
        if settings["mode"] == "shared":
            return settings["shared_node_id"]
        return (profile or {}).get("node_id") or settings["shared_node_id"]

    def _resolve_assignments(
        self,
        settings: dict[str, Any],
        profiles: list[dict[str, Any]] | None = None,
    ) -> dict[str, str]:
        profiles = profiles if profiles is not None else self.storage.list_browser_profiles()
        assignments: dict[str, str] = {}
        for profile in profiles:
            if profile["browser_id"] not in self.browsers:
                continue
            if not profile.get("enabled"):
                continue
            node_id = self._resolve_node_for_browser(profile["browser_id"], profile, settings)
            if node_id:
                assignments[profile["browser_id"]] = node_id
        return assignments

    def _sync_xray(self) -> None:
        """Regenerate + validate + apply the config, then converge the process."""
        settings = self.storage.get_settings()
        nodes = self.storage.list_nodes()
        assignments = self._resolve_assignments(settings)
        config = build_config(
            nodes,
            assignments,
            route_mode=settings["route_mode"],
            ports=self.inbound_ports,
            browsers=self.browsers,
        )
        if not self.manager.apply_config(config):
            raise PerWindowError(
                ErrorCode.XRAY_CONFIG_INVALID, "generated config was rejected by xray"
            )
        if assignments:
            if self.manager.is_running():
                self.manager.restart()
            else:
                self.manager.start()
        elif self.manager.is_running():
            self.manager.stop()

    def _persist_settings_and_sync(self, **updates: Any) -> None:
        current = self.storage.get_settings()
        merged = {**current, **updates}
        self.storage.set_settings(**merged)
        try:
            self._sync_xray()
        except PerWindowError:
            self.storage.set_settings(**current)
            try:
                self._sync_xray()
            except PerWindowError:
                logger.error("rollback sync failed after settings change", exc_info=True)
            raise

    # -- actions ----------------------------------------------------------------
    def _get_state(self, _payload: dict[str, Any]) -> dict[str, Any]:
        settings = self.storage.get_settings()
        profiles = {p["browser_id"]: p for p in self.storage.list_browser_profiles()}
        nodes = self.storage.list_nodes()
        names = {node.id: node.name for node in nodes}
        browsers: dict[str, Any] = {}
        for browser_id in self.browsers:
            tag, default_port = BROWSER_INBOUNDS[browser_id]
            profile = profiles.get(browser_id)
            node_id = (profile or {}).get("node_id")
            browsers[browser_id] = {
                "inbound_tag": tag,
                "local_port": self.inbound_ports.get(browser_id, default_port),
                "enabled": bool(profile and profile["enabled"]),
                "node_id": node_id,
                "node_name": names.get(node_id) if node_id else None,
                "last_status": (profile or {}).get("last_status"),
            }
        return {
            "version": __version__,
            "xray": self.manager.get_process_info(),
            "settings": settings,
            "browsers": browsers,
            "nodes": [self._node_summary(node) for node in nodes],
            "subscription_sources": self.storage.list_subscription_sources(),
        }

    def _add_node(self, payload: dict[str, Any]) -> dict[str, Any]:
        node = build_node_from_fields(payload, uuid_module.uuid4().hex)
        return self._store_node(node)

    def _import_node(self, payload: dict[str, Any]) -> dict[str, Any]:
        uri = str(payload.get("uri") or "").strip()
        if not uri:
            raise PerWindowError(ErrorCode.INVALID_REQUEST, "missing uri")
        name = payload.get("name")
        node = parse_node_uri(uri, name=name if isinstance(name, str) and name else None)
        return self._store_node(node)

    @staticmethod
    def _node_identity(node: Node) -> tuple[str, str, int, str]:
        """Duplicate key across imports: protocol + server + port + user id."""
        settings = node.outbound.get("settings", {}).get("vnext", [{}])[0]
        user = (settings.get("users") or [{}])[0]
        return (node.protocol, node.server, node.port, str(user.get("id", "")))

    def _import_nodes(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Import many node URIs in one transaction (subscription paste).

        Invalid URIs count as ``failed``; duplicates (already stored or within
        the batch) count as ``skipped``. The config is regenerated once; on
        failure every node added by this call is removed again.
        """
        uris = payload.get("uris")
        if not isinstance(uris, list) or not uris:
            raise PerWindowError(ErrorCode.INVALID_REQUEST, "missing uris")
        if len(uris) > _MAX_IMPORT_BATCH:
            raise PerWindowError(ErrorCode.INVALID_REQUEST, f"too many uris: {len(uris)}")

        to_add: list[Node] = []
        failed = 0
        for uri in uris:
            text = str(uri or "").strip()
            if not text:
                continue
            try:
                to_add.append(parse_node_uri(text))
            except PerWindowError as exc:
                logger.info("batch import skipped invalid uri: %s", exc.message)
                failed += 1
        return self._commit_import(to_add, failed, source="uris")

    def _import_subscription(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Import pasted subscription content, or download a subscription URL.

        The format (Clash YAML / URI lines / base64) is detected by
        :func:`agent.subscription.parse_subscription`; a single http(s) URL is
        fetched first.
        """
        text = str(payload.get("text") or "").strip()
        if not text:
            raise PerWindowError(ErrorCode.INVALID_REQUEST, "missing text")
        if len(text.encode("utf-8")) > MAX_SUBSCRIPTION_BYTES:
            raise PerWindowError(
                ErrorCode.INVALID_REQUEST,
                f"subscription too large: over {MAX_SUBSCRIPTION_BYTES} bytes",
            )
        downloaded = is_subscription_url(text)
        origin = subscription_host(text) if downloaded else "manual"
        if downloaded:
            text = fetch_subscription(text)
            # Remember the URL so the group can be refreshed later. A host
            # that fails to parse (origin "manual") gets no record.
            if origin != "manual":
                self.storage.upsert_subscription(origin, url=str(payload.get("text") or "").strip())
        nodes, failed, source = parse_subscription(text)
        return self._commit_import(
            nodes, failed, source="url" if downloaded else source, origin=origin
        )

    def _commit_import(
        self, nodes: list[Node], failed: int, *, source: str, origin: str = "manual"
    ) -> dict[str, Any]:
        """Dedupe, store, sync the config once, and roll back on failure.

        ``origin`` is the subscription label stamped on every added node
        (URL host or "manual"); duplicates keep their original source.
        """
        existing = {self._node_identity(node) for node in self.storage.list_nodes()}
        seen: set[tuple[str, str, int, str]] = set()
        to_add: list[Node] = []
        skipped = 0
        for node in nodes:
            key = self._node_identity(node)
            if key in existing or key in seen:
                skipped += 1
                continue
            seen.add(key)
            to_add.append(node)

        if not to_add:
            logger.info(
                "batch import: no new nodes (skipped=%d failed=%d)", skipped, failed
            )
            return {"added": 0, "skipped": skipped, "failed": failed, "source": source}

        for node in to_add:
            self.storage.add_node(replace(node, source=origin))
        try:
            self._sync_xray()
        except PerWindowError:
            for node in to_add:
                self.storage.delete_node(node.id)
            try:
                self._sync_xray()
            except PerWindowError:
                logger.error("rollback sync failed after batch import", exc_info=True)
            raise
        logger.info(
            "batch import: added=%d skipped=%d failed=%d source=%s",
            len(to_add),
            skipped,
            failed,
            source,
        )
        return {"added": len(to_add), "skipped": skipped, "failed": failed, "source": source}

    def _store_node(self, node: Node) -> dict[str, Any]:
        self.storage.add_node(node)
        try:
            self._sync_xray()
        except PerWindowError:
            try:
                self.storage.delete_node(node.id)
                self._sync_xray()
            except PerWindowError:
                logger.error("rollback failed after node add", exc_info=True)
            raise
        return self._node_summary(node)

    def _update_node(self, payload: dict[str, Any]) -> dict[str, Any]:
        node_id = str(payload.get("id") or "").strip()
        if not node_id:
            raise PerWindowError(ErrorCode.INVALID_REQUEST, "missing id")
        node = self.storage.get_node(node_id)
        if node is None:
            raise PerWindowError(ErrorCode.NODE_NOT_FOUND, f"node not found: {node_id}")
        if "name" in payload:
            new_name = str(payload.get("name") or "").strip()
            if not new_name:
                raise PerWindowError(ErrorCode.INVALID_REQUEST, "name must not be empty")
            node = replace(node, name=new_name)
        self.storage.update_node(node)
        return self._node_summary(node)

    def _delete_node(self, payload: dict[str, Any]) -> dict[str, Any]:
        node_id = str(payload.get("id") or "").strip()
        if not node_id:
            raise PerWindowError(ErrorCode.INVALID_REQUEST, "missing id")
        settings = self.storage.get_settings()
        if settings["shared_node_id"] == node_id:
            raise PerWindowError(ErrorCode.NODE_IN_USE, "node is the shared node")
        for profile in self.storage.list_browser_profiles():
            if profile.get("node_id") == node_id:
                raise PerWindowError(
                    ErrorCode.NODE_IN_USE, f"node is assigned to {profile['browser_id']}"
                )
        self.storage.delete_node(node_id)
        self._sync_xray()
        return {"id": node_id, "deleted": True}

    def _delete_nodes(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Delete many nodes in one pass; Xray is re-synced at most once.

        Nodes still in use (the shared node or assigned to a browser) are
        skipped, never disconnected behind the user's back.
        """
        ids = payload.get("ids")
        if not isinstance(ids, list):
            raise PerWindowError(ErrorCode.INVALID_REQUEST, "ids must be a list")
        wanted = {str(item).strip() for item in ids if str(item).strip()}
        if not wanted:
            raise PerWindowError(ErrorCode.INVALID_REQUEST, "ids must not be empty")

        settings = self.storage.get_settings()
        in_use = {settings["shared_node_id"]} if settings["shared_node_id"] else set()
        for profile in self.storage.list_browser_profiles():
            if profile.get("node_id"):
                in_use.add(profile["node_id"])

        deleted: list[str] = []
        skipped: list[dict[str, str]] = []
        for node_id in sorted(wanted):
            if node_id in in_use:
                skipped.append({"id": node_id, "reason": "in_use"})
            elif self.storage.get_node(node_id) is None:
                skipped.append({"id": node_id, "reason": "missing"})
            else:
                self.storage.delete_node(node_id)
                deleted.append(node_id)
        if deleted:
            self._sync_xray()
            logger.info("deleted nodes in batch: %d (skipped %d)", len(deleted), len(skipped))
        return {"deleted": deleted, "skipped": skipped}

    def _delete_all_nodes(self, _payload: dict[str, Any]) -> dict[str, Any]:
        """Wipe every node; release all assignments so in-use nodes are free.

        Browsers are disconnected (profiles reset) and the shared node is
        cleared before the nodes go away, then the config is re-synced, which
        also stops Xray because nothing is assigned anymore.
        """
        settings = self.storage.get_settings()
        for profile in self.storage.list_browser_profiles():
            self.storage.set_browser_profile(
                profile["browser_id"],
                enabled=False,
                node_id=None,
                local_port=self.inbound_ports.get(
                    profile["browser_id"], BROWSER_INBOUNDS[profile["browser_id"]][1]
                ),
                last_status="disconnected",
            )
        self.storage.set_settings(
            mode=settings["mode"], shared_node_id=None, route_mode=settings["route_mode"]
        )
        nodes = self.storage.list_nodes()
        for node in nodes:
            self.storage.delete_node(node.id)
        self._sync_xray()
        logger.info("deleted all nodes: %d", len(nodes))
        return {"deleted": len(nodes)}

    def _release_nodes_usage(self, node_ids: set[str]) -> None:
        """Disconnect browsers and clear the shared node when they use node_ids.

        Used before wholesale removal (a whole source group) so the nodes can
        actually go away instead of being skipped as in-use. Browsers riding
        the shared node count as users too: when the shared node is in the
        group, every connected browser follows it down.
        """
        settings = self.storage.get_settings()
        shared_hit = settings["shared_node_id"] in node_ids
        if shared_hit:
            self.storage.set_settings(
                mode=settings["mode"], shared_node_id=None, route_mode=settings["route_mode"]
            )
        for profile in self.storage.list_browser_profiles():
            follows_shared = shared_hit and profile["enabled"]
            if profile.get("node_id") in node_ids or follows_shared:
                self.storage.set_browser_profile(
                    profile["browser_id"],
                    enabled=False,
                    node_id=None,
                    local_port=self.inbound_ports.get(
                        profile["browser_id"], BROWSER_INBOUNDS[profile["browser_id"]][1]
                    ),
                    last_status="disconnected",
                )

    def _delete_source_nodes(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Delete every node of one source group; releases in-use nodes first.

        Unlike delete_nodes, in-use nodes are released (browsers disconnected,
        shared node cleared) instead of skipped, matching delete_all_nodes.
        The saved subscription record, if any, is removed with the group.
        """
        source = str(payload.get("source") or "").strip()
        if not source:
            raise PerWindowError(ErrorCode.INVALID_REQUEST, "missing source")
        nodes = [node for node in self.storage.list_nodes() if node.source == source]
        if not nodes:
            return {"deleted": []}
        self._release_nodes_usage({node.id for node in nodes})
        for node in nodes:
            self.storage.delete_node(node.id)
        self.storage.delete_subscription(source)
        self._sync_xray()
        logger.info("deleted nodes of source %s: %d", source, len(nodes))
        return {"deleted": [node.id for node in nodes]}

    def _update_subscription(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Re-download one saved subscription and replace its nodes wholesale.

        The old group is only touched after the new body downloaded and
        parsed, so any fetch/parse failure leaves the existing nodes alone.
        """
        source = str(payload.get("source") or "").strip()
        if not source:
            raise PerWindowError(ErrorCode.INVALID_REQUEST, "missing source")
        url = self.storage.get_subscription(source)
        if url is None:
            raise PerWindowError(
                ErrorCode.INVALID_REQUEST, f"no saved subscription for source: {source}"
            )
        text = fetch_subscription(url)
        nodes, failed, _ = parse_subscription(text)
        old = [node for node in self.storage.list_nodes() if node.source == source]
        self._release_nodes_usage({node.id for node in old})
        for node in old:
            self.storage.delete_node(node.id)
        result = self._commit_import(nodes, failed, source="url", origin=source)
        logger.info(
            "subscription updated: source=%s added=%d removed=%d failed=%d",
            source,
            result["added"],
            len(old),
            result["failed"],
        )
        return {
            "added": result["added"],
            "removed": len(old),
            "failed": result["failed"],
            "skipped": result["skipped"],
        }

    def _set_mode(self, payload: dict[str, Any]) -> dict[str, Any]:
        mode = str(payload.get("mode") or "").strip().lower()
        if mode not in ("shared", "independent"):
            raise PerWindowError(ErrorCode.INVALID_REQUEST, f"unsupported mode: {mode or 'missing'}")
        self._persist_settings_and_sync(mode=mode)
        return {"mode": mode}

    def _set_shared_node(self, payload: dict[str, Any]) -> dict[str, Any]:
        node_id = self._require_node_id(payload)
        self._persist_settings_and_sync(shared_node_id=node_id)
        return {"shared_node_id": node_id}

    def _set_route_mode(self, payload: dict[str, Any]) -> dict[str, Any]:
        route_mode = str(payload.get("route_mode") or "").strip().lower()
        if route_mode not in ("global", "smart"):
            raise PerWindowError(
                ErrorCode.INVALID_REQUEST, f"unsupported route mode: {route_mode or 'missing'}"
            )
        self._persist_settings_and_sync(route_mode=route_mode)
        return {"route_mode": route_mode}

    def _set_browser_node(self, payload: dict[str, Any]) -> dict[str, Any]:
        browser = self._require_browser(payload)
        node_id = payload.get("node_id")
        if node_id is not None:
            node_id = self._require_node_id({"node_id": node_id})
        profile = self.storage.get_browser_profile(browser) or {}
        enabled = bool(profile.get("enabled"))
        self.storage.set_browser_profile(
            browser,
            enabled=enabled,
            node_id=node_id,
            local_port=self.inbound_ports.get(
                browser, BROWSER_INBOUNDS[browser][1]
            ),
            last_status=profile.get("last_status"),
        )
        if enabled and self.storage.get_settings()["mode"] == "independent":
            self._sync_xray()
        return {"browser": browser, "node_id": node_id}

    def _connect_browser(self, payload: dict[str, Any]) -> dict[str, Any]:
        browser = self._require_browser(payload)
        settings = self.storage.get_settings()
        profile = self.storage.get_browser_profile(browser)
        node_id = self._resolve_node_for_browser(browser, profile, settings)
        if not node_id:
            raise PerWindowError(ErrorCode.NODE_NOT_FOUND, f"no node available for {browser}")
        if self.storage.get_node(node_id) is None:
            raise PerWindowError(ErrorCode.NODE_NOT_FOUND, f"node not found: {node_id}")

        previous = dict(profile or {})
        stored_node_id = node_id if settings["mode"] == "independent" else previous.get("node_id")
        local_port = self.inbound_ports.get(browser, BROWSER_INBOUNDS[browser][1])
        self.storage.set_browser_profile(
            browser, enabled=True, node_id=stored_node_id, local_port=local_port,
            last_status="connecting",
        )
        try:
            self._sync_xray()
        except PerWindowError:
            self.storage.set_browser_profile(
                browser,
                enabled=bool(previous.get("enabled")),
                node_id=previous.get("node_id"),
                local_port=local_port,
                last_status="failed",
            )
            try:
                self._sync_xray()
            except PerWindowError:
                logger.error("rollback sync failed after connect", exc_info=True)
            raise
        self.storage.set_browser_profile(
            browser, enabled=True, node_id=stored_node_id, local_port=local_port,
            last_status="connected",
        )
        return {"browser": browser, "enabled": True, "node_id": node_id}

    def _disconnect_browser(self, payload: dict[str, Any]) -> dict[str, Any]:
        browser = self._require_browser(payload)
        profile = self.storage.get_browser_profile(browser)
        if not profile or not profile["enabled"]:
            return {"browser": browser, "enabled": False}
        self.storage.set_browser_profile(
            browser,
            enabled=False,
            node_id=profile.get("node_id"),
            local_port=self.inbound_ports.get(browser, BROWSER_INBOUNDS[browser][1]),
            last_status="disconnected",
        )
        self._sync_xray()
        return {"browser": browser, "enabled": False}

    def _test_browser(self, payload: dict[str, Any]) -> dict[str, Any]:
        browser = self._require_browser(payload)
        profile = self.storage.get_browser_profile(browser)
        if not profile or not profile["enabled"]:
            raise PerWindowError(ErrorCode.INVALID_REQUEST, f"{browser} is not connected")
        settings = self.storage.get_settings()
        node_id = self._resolve_node_for_browser(browser, profile, settings)
        if not node_id or self.storage.get_node(node_id) is None:
            raise PerWindowError(ErrorCode.NODE_NOT_FOUND, "no node assigned")

        local_port = self.inbound_ports.get(browser, BROWSER_INBOUNDS[browser][1])
        if not connectivity.is_port_open(local_port):
            raise PerWindowError(
                ErrorCode.PROXY_TEST_FAILED, f"local socks port {local_port} is not listening"
            )
        host, port, path = self.test_target
        result = connectivity.probe_via_socks(local_port, host, port, path=path)
        if not result["ok"]:
            detail = result.get("detail") or result.get("status_line") or "unknown"
            raise PerWindowError(ErrorCode.PROXY_TEST_FAILED, f"proxy probe failed: {detail}")
        return {
            "browser": browser,
            "node_id": node_id,
            "latency_ms": result["latency_ms"],
            "status_line": result.get("status_line", ""),
        }

    def _test_nodes(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Probe every (or selected) node through a throwaway Xray instance.

        The temp instance binds one SOCKS inbound per node on fresh loopback
        ports; probes run in parallel. The browser-serving instance is never
        touched.
        """
        nodes = self.storage.list_nodes()
        node_ids = payload.get("node_ids")
        if isinstance(node_ids, list) and node_ids:
            wanted = {str(item) for item in node_ids}
            nodes = [node for node in nodes if node.id in wanted]
        if not nodes:
            raise PerWindowError(ErrorCode.NODE_NOT_FOUND, "no nodes to test")
        if len(nodes) > _MAX_SPEEDTEST_NODES:
            raise PerWindowError(
                ErrorCode.INVALID_REQUEST, f"too many nodes to test: {len(nodes)}"
            )

        ports = connectivity.allocate_ports(len(nodes))
        pairs = list(zip(nodes, ports))
        config = build_speedtest_config(pairs)
        work_dir = self.runtime_dir / "speedtest"
        work_dir.mkdir(parents=True, exist_ok=True)
        manager = XrayManager(
            self.manager.xray_path,
            work_dir / "config.json",
            verify_ports=tuple(ports),
            start_timeout=20.0,
        )
        logger.info(
            "speed test start: %d node(s), workers=%d", len(nodes), _SPEEDTEST_WORKERS
        )
        try:
            if not manager.apply_config(config):
                raise PerWindowError(
                    ErrorCode.XRAY_CONFIG_INVALID, "speed test config rejected by xray"
                )
            manager.start()
            host, port, path = self.test_target
            results = connectivity.test_via_socks_parallel(
                [(node.id, socks_port) for node, socks_port in pairs],
                host,
                port,
                path=path,
                timeout=_SPEEDTEST_PROBE_TIMEOUT,
                max_workers=_SPEEDTEST_WORKERS,
            )
        finally:
            manager.stop()
        ok_count = sum(1 for result in results if result["ok"])
        logger.info("speed test done: ok=%d fail=%d", ok_count, len(results) - ok_count)
        shutil.rmtree(work_dir, ignore_errors=True)
        return {
            "results": [
                {
                    "node_id": result["node_id"],
                    "ok": result["ok"],
                    "latency_ms": result["latency_ms"],
                }
                for result in results
            ]
        }

    def _get_logs(self, payload: dict[str, Any]) -> dict[str, Any]:
        try:
            limit = int(payload.get("limit") or 100)
        except (TypeError, ValueError) as exc:
            raise PerWindowError(ErrorCode.INVALID_REQUEST, "invalid limit") from exc
        limit = max(1, min(limit, 500))
        return {"logs": self.storage.list_operation_logs(limit)}

    def _shutdown(self, _payload: dict[str, Any]) -> None:
        logger.info("shutdown requested via API")
        return None
