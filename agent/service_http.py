"""Local-only HTTP layer for the Core Service (the Native Host is the client).

Security per the plan: bind 127.0.0.1 only, Bearer token auth, Host/Origin
checks, no CORS, fixed method/path, body size cap and per-client rate limit.
"""

from __future__ import annotations

import hmac
import json
import logging
import threading
import time
from collections import defaultdict, deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from agent.core_service import CoreService
from agent.envelope import fail
from agent.errors import ErrorCode

logger = logging.getLogger(__name__)

MAX_BODY_BYTES = 1_000_000
#: Idle self-exit: when no browser of this instance is connected and no request
#: has arrived for this long, the service exits — nothing depends on it while
#: disconnected, and the native host re-spawns it on demand (cold start about
#: 1.4 s, covered by the popup's progress label).
IDLE_EXIT_SECONDS = 30.0
_CHECK_INTERVAL_SECONDS = 2.0
_ALLOWED_HOST_PREFIXES = ("127.0.0.1:", "localhost:")
_ALLOWED_HOSTS = ("127.0.0.1", "localhost")


def should_exit_for_idle(
    *, connected: bool, in_flight: int, idle_for: float, idle_seconds: float
) -> bool:
    """True when the instance is disconnected, nothing is in flight and the
    service has been idle long enough to be shut down."""
    return (not connected) and in_flight == 0 and idle_for >= idle_seconds


class _RateLimiter:
    """Fixed-window per-client rate limiter."""

    def __init__(self, max_requests: int, window_seconds: float = 60.0) -> None:
        self._max = max_requests
        self._window = window_seconds
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        with self._lock:
            hits = self._hits[key]
            while hits and now - hits[0] > self._window:
                hits.popleft()
            if len(hits) >= self._max:
                return False
            hits.append(now)
            return True


class ServiceHTTPRequestHandler(BaseHTTPRequestHandler):
    """POST / with {"action": ..., "payload": {...}}; JSON envelopes only."""

    server_version = "PerWindowCore/0.1"
    timeout = 10
    _body_consumed = False

    def do_GET(self) -> None:  # noqa: N802 - http.server naming
        self._reject(405, ErrorCode.INVALID_REQUEST, "method not allowed")

    def do_PUT(self) -> None:  # noqa: N802
        self._reject(405, ErrorCode.INVALID_REQUEST, "method not allowed")

    def do_DELETE(self) -> None:  # noqa: N802
        self._reject(405, ErrorCode.INVALID_REQUEST, "method not allowed")

    def do_POST(self) -> None:  # noqa: N802
        token = getattr(self.server, "token", "")
        auth = self.headers.get("Authorization", "")
        presented = auth[7:] if auth.startswith("Bearer ") else ""
        if not presented or not hmac.compare_digest(presented, token):
            self._reject(401, ErrorCode.AUTH_FAILED, "missing or invalid bearer token")
            return
        if not self._host_allowed(self.headers.get("Host", "")):
            self._reject(400, ErrorCode.INVALID_REQUEST, "host not allowed")
            return
        origin = self.headers.get("Origin")
        allowed_origins: tuple[str, ...] = getattr(self.server, "allowed_origins", ())
        if origin is not None and allowed_origins and origin not in allowed_origins:
            self._reject(403, ErrorCode.AUTH_FAILED, "origin not allowed")
            return
        rate_limiter: _RateLimiter = getattr(self.server, "rate_limiter")
        if not rate_limiter.allow(self.client_address[0]):
            self._reject(429, ErrorCode.SERVICE_UNAVAILABLE, "too many requests")
            return

        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            self._reject(400, ErrorCode.INVALID_REQUEST, "invalid Content-Length")
            return
        if length > MAX_BODY_BYTES:
            self._reject(413, ErrorCode.INVALID_REQUEST, "request body too large")
            return

        raw = self.rfile.read(length) if length else b""
        self._body_consumed = True
        try:
            body = json.loads(raw.decode("utf-8") or "{}")
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._reject(400, ErrorCode.INVALID_REQUEST, "request body must be JSON")
            return
        if not isinstance(body, dict):
            self._reject(400, ErrorCode.INVALID_REQUEST, "request body must be an object")
            return
        action = str(body.get("action") or "")
        payload = body.get("payload")
        if payload is not None and not isinstance(payload, dict):
            self._reject(400, ErrorCode.INVALID_REQUEST, "payload must be an object")
            return

        service: CoreService = self.server.service  # type: ignore[attr-defined]
        server = self.server
        try:
            server.in_flight += 1  # type: ignore[attr-defined]
            envelope = service.handle(action, payload)
        except Exception:  # pragma: no cover - handle() wraps its own errors
            logger.exception("unhandled error for action %s", action)
            self._reject(500, ErrorCode.SERVICE_UNAVAILABLE, "internal error")
            return
        finally:
            server.in_flight -= 1  # type: ignore[attr-defined]
            server.last_activity = time.monotonic()  # type: ignore[attr-defined]

        status = 200 if envelope.get("success") else 422
        self._respond(status, envelope)
        if action == "shutdown" and envelope.get("success"):
            threading.Thread(target=self.server.shutdown, daemon=True).start()

    def _host_allowed(self, host: str) -> bool:
        host = host.strip().lower()
        return host in _ALLOWED_HOSTS or any(host.startswith(p) for p in _ALLOWED_HOST_PREFIXES)

    def _reject(self, status: int, code: ErrorCode, message: str) -> None:
        self._drain_body()
        self._respond(status, fail(code, message))

    def _drain_body(self) -> None:
        """Consume an unread request body so close() does not RST the client.

        Skipped when the body was already read, and for oversized declared
        lengths: those requests are rejected without reading and the client
        must not send the payload.
        """
        if self._body_consumed:
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return
        if not 0 < length <= MAX_BODY_BYTES:
            return
        remaining = length
        while remaining > 0:
            chunk = self.rfile.read(min(remaining, 65536))
            if not chunk:
                break
            remaining -= len(chunk)

    def _respond(self, status: int, envelope: dict[str, Any]) -> None:
        body = json.dumps(envelope, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt: str, *args: Any) -> None:  # silence default stderr noise
        logger.debug("http %s", fmt % args)


class _LockedThreadingHTTPServer(ThreadingHTTPServer):
    # HTTPServer sets allow_reuse_address = 1. On Windows that translates to
    # SO_REUSEADDR, which lets a SECOND core service bind 37651 successfully
    # instead of failing — silently defeating the port-as-single-instance-lock
    # design (two managers then fight over the same Xray child). This project
    # is Windows-only, so reuse must simply stay off.
    allow_reuse_address = False


def make_server(
    service: CoreService,
    *,
    host: str = "127.0.0.1",
    port: int = 11988,
    allowed_origins: tuple[str, ...] = (),
    requests_per_minute: int = 120,
) -> ThreadingHTTPServer:
    """Create (not start) the local API server bound to 127.0.0.1.

    The bearer token is created/loaded before binding so a client that sees the
    port open can immediately read the token file. The bind doubles as the
    single-instance lock: a second service gets WinError 10048 and exits.
    """
    if host not in ("127.0.0.1", "localhost"):
        raise ValueError("the Core Service API must bind to 127.0.0.1")
    token = service.get_token()
    server = _LockedThreadingHTTPServer((host, port), ServiceHTTPRequestHandler)
    server.service = service  # type: ignore[attr-defined]
    server.token = token  # type: ignore[attr-defined]
    server.allowed_origins = tuple(allowed_origins)  # type: ignore[attr-defined]
    server.rate_limiter = _RateLimiter(requests_per_minute)  # type: ignore[attr-defined]
    server.daemon_threads = True
    server.last_activity = time.monotonic()  # type: ignore[attr-defined]
    server.in_flight = 0  # type: ignore[attr-defined]
    return server


def start_idle_exit_watchdog(
    server: ThreadingHTTPServer,
    service: CoreService,
    *,
    idle_seconds: float = IDLE_EXIT_SECONDS,
    interval: float = _CHECK_INTERVAL_SECONDS,
    stop: threading.Event | None = None,
) -> None:
    """Watch for "disconnected and idle" and shut the server down.

    Connected instances stay resident so their browsers recover instantly;
    disconnected ones are re-spawned by the native host on demand (cold start
    about 1.4 s, covered by the popup's progress label). ``stop`` lets callers
    (tests) end the thread; production runs it as a daemon until the process
    exits.
    """
    stop_event = stop or threading.Event()

    def watchdog() -> None:
        while not stop_event.is_set():
            stop_event.wait(interval)
            if stop_event.is_set():
                return
            try:
                connected = service.has_enabled_browser()
            except Exception:
                logger.warning("idle-exit watchdog stops after an error", exc_info=True)
                return
            idle_for = time.monotonic() - server.last_activity  # type: ignore[attr-defined]
            if not should_exit_for_idle(
                connected=connected,
                in_flight=server.in_flight,  # type: ignore[attr-defined]
                idle_for=idle_for,
                idle_seconds=idle_seconds,
            ):
                continue
            logger.info("no connected browser and no request for %.0fs, exiting", idle_for)
            server.shutdown()
            return

    threading.Thread(target=watchdog, name="perwindow-idle-exit", daemon=True).start()
