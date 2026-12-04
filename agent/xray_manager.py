"""Lifecycle management for the single PerWindow-managed Xray Core process.

Only this manager starts/stops Xray. Process identity is verified through the
full image path, so other applications' ``xray.exe`` processes are never killed.
"""

from __future__ import annotations

import json
import logging
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from agent import process_utils
from agent.errors import ErrorCode, PerWindowError
from agent.logger import get_logger

logger = get_logger(__name__)

_CREATE_NO_WINDOW = 0x08000000
_CREATE_NEW_PROCESS_GROUP = 0x200
# Xray 26.11.9 spawned with CREATE_NO_WINDOW does not consume console events;
# we still try the graceful signal first but bound the wait before killing.
_GRACEFUL_STOP_TIMEOUT = 2.0


def _write_json(path: Path, config: dict[str, Any]) -> None:
    """Write config as UTF-8 WITHOUT BOM (Xray rejects BOMs)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(config, ensure_ascii=False, indent=2))


def _ports_open(ports: tuple[int, ...]) -> bool:
    for port in ports:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(0.2)
            if sock.connect_ex(("127.0.0.1", port)) != 0:
                return False
    return True


def _same_path(left: str | Path, right: str | Path) -> bool:
    return os.path.normcase(str(Path(left).resolve())) == os.path.normcase(
        str(Path(right).resolve())
    )


class XrayManager:
    """Manage exactly one Xray Core process for this application."""

    def __init__(
        self,
        xray_path: Path | str,
        config_path: Path | str,
        *,
        verify_ports: tuple[int, ...] = (),
        start_timeout: float = 10.0,
    ) -> None:
        self.xray_path = Path(xray_path)
        self.config_path = Path(config_path)
        self.verify_ports = verify_ports
        self.start_timeout = start_timeout
        self._process: subprocess.Popen[bytes] | None = None

    # -- config -----------------------------------------------------------
    def validate_config(self, config: dict[str, Any]) -> bool:
        """Run ``xray run -test`` against ``config``; True when accepted."""
        temp_path = self.config_path.with_suffix(".test.json")
        try:
            _write_json(temp_path, config)
            completed = subprocess.run(
                [str(self.xray_path), "run", "-test", "-c", str(temp_path)],
                capture_output=True,
                text=True,
                timeout=30,
                creationflags=_CREATE_NO_WINDOW,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            logger.error("xray config test failed to run: %s", exc)
            return False
        finally:
            temp_path.unlink(missing_ok=True)

        if completed.returncode != 0:
            detail = (completed.stderr or completed.stdout or "").strip()[-500:]
            logger.error("xray rejected config (rc=%s): %s", completed.returncode, detail)
            return False
        return True

    def apply_config(self, config: dict[str, Any]) -> bool:
        """Validate first, then atomically replace the runtime config file."""
        if not self.validate_config(config):
            return False
        temp_path = self.config_path.with_suffix(".new.json")
        _write_json(temp_path, config)
        os.replace(temp_path, self.config_path)
        logger.info("xray config updated: %s", self.config_path)
        return True

    # -- process ----------------------------------------------------------
    def start(self) -> int:
        """Start Xray with the runtime config; return the child pid."""
        if self.is_running():
            assert self._process is not None
            return self._process.pid

        if not self.xray_path.exists():
            raise PerWindowError(ErrorCode.XRAY_NOT_FOUND, f"xray not found: {self.xray_path}")
        if not self.config_path.exists():
            raise PerWindowError(
                ErrorCode.XRAY_CONFIG_INVALID, f"config not found: {self.config_path}"
            )
        try:
            config = json.loads(self.config_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise PerWindowError(
                ErrorCode.XRAY_CONFIG_INVALID, f"unreadable config: {exc}"
            ) from exc
        if not self.validate_config(config):
            raise PerWindowError(ErrorCode.XRAY_CONFIG_INVALID, "xray rejected the runtime config")

        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        with (self.config_path.parent / "xray.log").open("ab") as log_handle:
            self._process = subprocess.Popen(
                [str(self.xray_path), "run", "-c", str(self.config_path)],
                stdout=log_handle,
                stderr=subprocess.STDOUT,
                creationflags=_CREATE_NO_WINDOW | _CREATE_NEW_PROCESS_GROUP,
            )

        if not self._wait_ready():
            self._terminate()
            raise PerWindowError(
                ErrorCode.XRAY_START_FAILED,
                f"xray exited during startup. log tail: {self._log_tail()}",
            )
        logger.info("xray started pid=%s", self._process.pid)
        return self._process.pid

    def stop(self, timeout: float = _GRACEFUL_STOP_TIMEOUT) -> None:
        """Stop gracefully (console event) first, then force-kill on timeout.

        Cleanup must never raise: a broken process handle here must not turn a
        speed test or a disconnect into an HTTP 500. Every step degrades to the
        next one and only logs.
        """
        process = self._process
        if process is None:
            return
        self._process = None
        if process.poll() is not None:
            logger.info("xray already stopped pid=%s rc=%s", process.pid, process.returncode)
            return
        graceful = True
        try:
            process.send_signal(signal.CTRL_BREAK_EVENT)
        except (OSError, ValueError, SystemError):
            # The frozen --noconsole service has no console, so
            # GenerateConsoleCtrlEvent always fails there; depending on the
            # failure mode it surfaces as OSError WinError 6 or as
            # SystemError wrapping it. TerminateProcess needs neither.
            graceful = False
            logger.warning("ctrl-break signal failed, terminating pid=%s", process.pid)
            self._force_stop(process)
        rc = self._reap(process, timeout)
        if rc is None and process.poll() is None:
            logger.warning("graceful stop timed out, killing pid=%s", process.pid)
            self._force_stop(process)
            rc = self._reap(process, timeout)
        logger.info("xray stopped pid=%s rc=%s", process.pid, rc)

    @staticmethod
    def _force_stop(process: subprocess.Popen) -> None:
        """terminate(), then kill() as the next notch; never raises."""
        for method_name in ("terminate", "kill"):
            try:
                if process.poll() is not None:
                    return
                getattr(process, method_name)()
                return
            except (OSError, ValueError, SystemError) as exc:
                logger.warning("xray %s failed for pid=%s: %s", method_name, process.pid, exc)
        # fallthrough: both attempts failed; _reap logs the outcome

    @staticmethod
    def _reap(process: subprocess.Popen, timeout: float) -> int | None:
        """Wait for exit; an unusable handle must not propagate (WinError 6).

        Returns the exit code, or None when the wait failed/timed out.
        """
        try:
            return process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            logger.warning("xray stop timed out after %.1fs pid=%s", timeout, process.pid)
        except (OSError, ValueError, SystemError) as exc:
            logger.warning("xray wait failed for pid=%s: %s", process.pid, exc)
        return None

    def restart(self) -> int:
        """Restart Xray and return the new child pid."""
        self.stop()
        return self.start()

    def is_running(self) -> bool:
        """True when our child is alive AND its image path matches ours."""
        process = self._process
        if process is None or process.poll() is not None:
            return False
        image = process_utils.get_process_image(process.pid)
        return bool(image) and _same_path(image, self.xray_path)

    def get_process_info(self) -> dict[str, Any]:
        """Return the current child identity (running, pid, exe)."""
        process = self._process
        if process is None or process.poll() is not None:
            return {"running": False, "pid": None, "exe": str(self.xray_path)}
        return {"running": True, "pid": process.pid, "exe": str(self.xray_path)}

    def cleanup_orphan_process(self) -> int:
        """Kill leftover Xray processes started from OUR xray path only.

        Never touches processes from other directories (e.g. v2rayN). Xray
        processes whose parent is still a live core service belong to another
        instance of THIS app (multi-instance builds share one xray.exe path),
        so they are skipped — only true orphans (parent gone or parent is not
        a core service image) get killed.
        Returns the number of killed orphans.
        """
        own_pid = self._process.pid if self._process is not None else None
        target = os.path.normcase(str(self.xray_path.resolve()))
        image_name = self.xray_path.name.lower()
        killed = 0
        for info in process_utils.list_processes():
            if info.name.lower() != image_name:
                continue
            if own_pid is not None and info.pid == own_pid:
                continue
            if self._parent_is_our_service(info):
                logger.debug("skipping live instance's xray pid=%s", info.pid)
                continue
            image = process_utils.get_process_image(info.pid)
            if not image or os.path.normcase(str(Path(image).resolve())) != target:
                continue
            if process_utils.terminate_process(info.pid):
                killed += 1
                logger.warning("terminated orphan xray pid=%s", info.pid)
        return killed

    @staticmethod
    def _parent_is_our_service(info: Any) -> bool:
        """True when info's parent looks like a live core service of this app.

        The check is image-name based (frozen: CoreService.exe, dev: the
        interpreter) so an unrelated process that merely reused the parent
        PID still counts as "orphaned".
        """
        if not info.parent_pid:
            return False
        parent_image = process_utils.get_process_image(info.parent_pid)
        if not parent_image:
            return False
        own_name = Path(sys.executable).name
        return os.path.normcase(Path(parent_image).name) == os.path.normcase(own_name)

    # -- internals ---------------------------------------------------------
    def _wait_ready(self) -> bool:
        deadline = time.monotonic() + self.start_timeout
        while time.monotonic() < deadline:
            process = self._process
            if process is None or process.poll() is not None:
                return False
            if self.verify_ports and _ports_open(self.verify_ports):
                return True
            time.sleep(0.1)
        if not self.verify_ports:
            process = self._process
            return process is not None and process.poll() is None
        return False

    def _terminate(self) -> None:
        process = self._process
        if process is None:
            return
        if process.poll() is None:
            process.kill()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                logger.error("failed to kill xray pid=%s", process.pid)
        self._process = None

    def _log_tail(self) -> str:
        log_path = self.config_path.parent / "xray.log"
        try:
            return log_path.read_bytes()[-500:].decode("utf-8", errors="replace")
        except OSError:
            return ""
