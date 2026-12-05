"""Native Messaging host: bridges browser extensions to the Core Service.

Wire format is Chrome Native Messaging (4-byte little-endian length + UTF-8
JSON). The host validates every message, injects its trusted browser identity
(from the ``--browser`` argument of the per-browser registration) into
browser-scoped actions, and forwards everything to the local HTTP API. It never
talks to SQLite or Xray directly.

stdout is the messaging pipe: logs go to file only.
"""

from __future__ import annotations

import argparse
import json
import os
import struct
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, BinaryIO

from agent import connectivity, paths
from agent.core_service import ACTIONS
from agent.envelope import fail
from agent.errors import ErrorCode, PerWindowError
from agent.logger import configure_logging, get_logger
from agent.security import unprotect

logger = get_logger(__name__)

#: Chrome Native Messaging hard limit for messages in either direction.
MAX_MESSAGE_BYTES = 1_048_576

#: Actions whose payload["browser"] is overwritten with the trusted identity.
BROWSER_ACTIONS = frozenset(
    {"connect_browser", "disconnect_browser", "test_browser", "set_browser_node"}
)

_CREATE_NO_WINDOW = 0x08000000


class NativeProtocolError(Exception):
    """Framing/encoding violation on the native messaging pipe."""


def read_message(stream: BinaryIO) -> dict[str, Any] | None:
    """Read one message; None on clean EOF, raise on framing violations."""
    header = stream.read(4)
    if len(header) < 4:
        return None
    (length,) = struct.unpack("<I", header)
    if not 0 < length <= MAX_MESSAGE_BYTES:
        raise NativeProtocolError(f"invalid message length: {length}")
    raw = stream.read(length)
    if len(raw) < length:
        return None  # truncated mid-message: treat as EOF
    try:
        message = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise NativeProtocolError(f"message is not valid UTF-8 JSON: {exc}") from exc
    if not isinstance(message, dict):
        raise NativeProtocolError("message must be a JSON object")
    return message


def write_message(stream: BinaryIO, message: dict[str, Any]) -> None:
    raw = json.dumps(message, ensure_ascii=False).encode("utf-8")
    if len(raw) > MAX_MESSAGE_BYTES:
        raise NativeProtocolError("response exceeds the native messaging size limit")
    stream.write(struct.pack("<I", len(raw)))
    stream.write(raw)
    stream.flush()


class NativeHost:
    """Stateless stdio bridge; one instance per browser registration."""

    def __init__(
        self,
        *,
        browser: str,
        service_url: str | None = None,
        request_timeout: float = 90.0,
        ensure_service: bool = True,
        service_command: list[str] | None = None,
        service_cwd: Path | str | None = None,
        data_dir: Path | str | None = None,
        instance: paths.Instance | None = None,
    ) -> None:
        if browser not in ("chrome", "edge"):
            raise PerWindowError(ErrorCode.INVALID_REQUEST, f"unsupported browser: {browser}")
        self.browser = browser
        self.instance = instance or paths.INSTANCES[paths.DEFAULT_INSTANCE]
        self.service_url = (
            service_url or f"http://127.0.0.1:{self.instance.service_port}"
        ).rstrip("/")
        self.request_timeout = request_timeout
        self.ensure_service = ensure_service
        self.service_cwd = Path(service_cwd) if service_cwd else paths.app_dir()
        self._data_dir = Path(data_dir) if data_dir else paths.data_dir(self.instance.id)
        self._spawn_command = service_command
        self._process: subprocess.Popen[bytes] | None = None

    # -- service availability ------------------------------------------------
    def _service_port(self) -> int:
        from urllib.parse import urlsplit

        port = urlsplit(self.service_url).port
        return port or 80

    def _service_reachable(self) -> bool:
        return connectivity.is_port_open(self._service_port(), timeout=0.5)

    def _service_spawn_command(self) -> list[str]:
        """Command that starts the Core Service (frozen exe or python -m)."""
        if self._spawn_command:
            return list(self._spawn_command)
        port = str(self._service_port())
        if paths.is_frozen():
            exe_dir = Path(sys.executable).resolve().parent
            return [
                str(exe_dir / "CoreService.exe"),
                "--port",
                port,
                "--instance",
                self.instance.id,
            ]
        return [sys.executable, "-m", "agent.main", "--port", port, "--instance", self.instance.id]

    def _ensure_service(self) -> None:
        if self._service_reachable():
            return
        if not self.ensure_service:
            raise PerWindowError(ErrorCode.SERVICE_UNAVAILABLE, "core service is not running")
        command = self._service_spawn_command()
        logger.info("core service not reachable, spawning: %s", command)
        # NativeHost itself is a PyInstaller onefile exe, so this process's
        # environment carries _MEIPASS2 pointing at ITS extraction dir. A child
        # CoreService.exe bootloader that sees _MEIPASS2 skips its own
        # extraction and freezes forever inside a directory that is not its
        # own (no socket, no logs, no Python). Always strip it.
        env = {key: value for key, value in os.environ.items() if key != "_MEIPASS2"}
        self._process = subprocess.Popen(
            command,
            cwd=str(self.service_cwd),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=_CREATE_NO_WINDOW,
            env=env,
        )
        deadline = time.monotonic() + 20.0
        while time.monotonic() < deadline:
            if self._service_reachable():
                logger.info("core service is up (pid=%s)", self._process.pid)
                return
            if self._process.poll() is not None:
                break
            time.sleep(0.3)
        raise PerWindowError(ErrorCode.SERVICE_UNAVAILABLE, "core service failed to start")

    def stop_spawned_service(self) -> None:
        """Terminate a service this host spawned (used by tests/cleanup)."""
        process = self._process
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
        self._process = None

    # -- token -----------------------------------------------------------------
    def _token(self) -> str:
        token_file = self._data_dir / "token.bin"
        if not token_file.exists():
            raise PerWindowError(ErrorCode.AUTH_FAILED, "core service token not found yet")
        try:
            return unprotect(token_file.read_bytes()).decode("utf-8")
        except Exception as exc:
            raise PerWindowError(ErrorCode.AUTH_FAILED, "cannot read the service token") from exc

    # -- forwarding ----------------------------------------------------------------
    def _post(self, action: str, payload: dict[str, Any]) -> dict[str, Any]:
        body = json.dumps({"action": action, "payload": payload}, ensure_ascii=False).encode(
            "utf-8"
        )
        request = urllib.request.Request(
            f"{self.service_url}/",
            data=body,
            method="POST",
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self._token()}",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=self.request_timeout) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as error:
            try:
                return json.loads(error.read().decode("utf-8"))
            except Exception:
                return fail(
                    ErrorCode.SERVICE_UNAVAILABLE, f"core service http error {error.code}"
                )
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            return fail(ErrorCode.SERVICE_UNAVAILABLE, f"core service unreachable: {exc}")

    @staticmethod
    def _with_request_id(envelope: dict[str, Any], request_id: Any) -> dict[str, Any]:
        """Echo the client's requestId back: native-client matches replies by it.

        Without the echo the client drops every response and waits out the full
        request timeout, which makes the popup appear to freeze.
        """
        if request_id is None:
            return envelope
        return {**envelope, "requestId": request_id}

    def handle_message(self, message: Any) -> dict[str, Any]:
        """Validate one decoded message and return the response envelope."""
        if not isinstance(message, dict):
            return fail(ErrorCode.INVALID_REQUEST, "message must be an object")
        action = str(message.get("action") or "")
        request_id = message.get("requestId")
        if action not in ACTIONS:
            return self._with_request_id(
                fail(ErrorCode.INVALID_REQUEST, f"unknown action: {action or 'missing'}"),
                request_id,
            )
        payload = message.get("payload")
        if payload is None:
            payload = {}
        if not isinstance(payload, dict):
            return self._with_request_id(
                fail(ErrorCode.INVALID_REQUEST, "payload must be an object"), request_id
            )
        if action in BROWSER_ACTIONS:
            # Identity comes from the per-browser registration, never from the
            # extension-supplied payload.
            payload = {**payload, "browser": self.browser}

        logger.info(
            "forwarding action=%s request_id=%s browser=%s", action, request_id, self.browser
        )
        try:
            self._ensure_service()
            return self._with_request_id(self._post(action, payload), request_id)
        except PerWindowError as exc:
            return self._with_request_id(fail(exc.code, exc.message), request_id)

    # -- stdio loop ------------------------------------------------------------------
    @staticmethod
    def _write_safe(stream: BinaryIO, message: dict[str, Any]) -> bool:
        """Write one message; False when the browser side is already gone."""
        try:
            write_message(stream, message)
        except (BrokenPipeError, OSError) as exc:
            logger.info("native messaging pipe closed during write: %s", exc)
            return False
        return True

    def serve(
        self,
        instream: BinaryIO | None = None,
        outstream: BinaryIO | None = None,
    ) -> int:
        """Serve native messages until EOF; return the process exit code."""
        instream = instream if instream is not None else sys.stdin.buffer
        outstream = outstream if outstream is not None else sys.stdout.buffer
        logger.info("native host started browser=%s service=%s", self.browser, self.service_url)
        while True:
            try:
                message = read_message(instream)
            except NativeProtocolError as exc:
                logger.error("protocol violation: %s", exc)
                if not self._write_safe(outstream, fail(ErrorCode.INVALID_REQUEST, str(exc))):
                    return 0
                return 1
            if message is None:
                logger.info("native host input closed, exiting")
                return 0
            response = self.handle_message(message)
            if not self._write_safe(outstream, response):
                # The browser closed the port while we were answering (popup
                # closed, extension reloaded). Harmless: exit quietly instead
                # of raising BrokenPipeError (PyInstaller would show a dialog).
                logger.info("browser closed the port during write, exiting")
                return 0


def main(argv: list[str] | None = None) -> int:
    try:
        paths.load_instances()
    except PerWindowError as exc:
        # Log under the default instance's dir so the failure is actionable.
        configure_logging(paths.logs_dir(paths.DEFAULT_INSTANCE), console=False)
        logger.error("instances.json is invalid: %s", exc, exc_info=True)
        return 1
    parser = argparse.ArgumentParser(description="PerWindow native messaging host")
    parser.add_argument("--browser", required=True, choices=["chrome", "edge"])
    parser.add_argument("--instance", default=paths.DEFAULT_INSTANCE, choices=tuple(paths.INSTANCES))
    parser.add_argument("--service-url", default=None)
    parser.add_argument("--request-timeout", type=float, default=90.0)
    parser.add_argument("--no-spawn", action="store_true")
    args = parser.parse_args(argv)

    instance = paths.get_instance(args.instance)
    service_url = args.service_url or f"http://127.0.0.1:{instance.service_port}"

    # stdout/stderr belong to the messaging pipe/debugger: log to file only.
    configure_logging(paths.logs_dir(instance.id), console=False)
    host = NativeHost(
        browser=args.browser,
        service_url=service_url,
        request_timeout=args.request_timeout,
        ensure_service=not args.no_spawn,
        instance=instance,
    )
    return host.serve()


if __name__ == "__main__":
    sys.exit(main())
