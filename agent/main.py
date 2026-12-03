"""Core Service entry point: single local HTTP server + Xray lifecycle.

Run with ``python -m agent.main``. The port bind acts as the single-instance
lock; a second instance exits with code 3.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from agent import native_registry, paths
from agent.core_service import CoreService
from agent.errors import PerWindowError
from agent.logger import configure_logging, get_logger
from agent.service_http import make_server

logger = get_logger("agent.main")

_EXIT_OK = 0
_EXIT_BIND_FAILED = 3
_EXIT_REGISTER_FAILED = 4


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="PerWindow Core Service")
    parser.add_argument("--port", type=int, default=paths.SERVICE_PORT)
    parser.add_argument("--data-dir", type=Path, default=None)
    parser.add_argument("--runtime-dir", type=Path, default=None)
    parser.add_argument("--xray", type=Path, default=None)
    parser.add_argument(
        "--register-hosts",
        action="store_true",
        help="register the native messaging hosts (HKCU), then exit",
    )
    parser.add_argument(
        "--unregister-hosts",
        action="store_true",
        help="unregister the native messaging hosts (HKCU), then exit",
    )
    parser.add_argument(
        "--no-register-hosts",
        action="store_true",
        help="skip automatic host registration at startup",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    configure_logging(paths.logs_dir())

    if args.unregister_hosts:
        native_registry.unregister()
        logger.info("native hosts unregistered via CLI, exiting")
        return _EXIT_OK
    # Registration always advertises the canonical port: a service started on
    # a custom port (tests, experiments) must never repoint the wrappers that
    # browser-launched hosts rely on.
    if args.register_hosts:
        try:
            native_registry.register()
        except PerWindowError as exc:
            logger.error("native host registration failed: %s", exc, exc_info=True)
            return _EXIT_REGISTER_FAILED
        logger.info("native hosts registered via CLI, exiting")
        return _EXIT_OK
    if not args.no_register_hosts and paths.is_frozen():
        try:
            native_registry.register()
        except PerWindowError as exc:
            logger.warning("native host auto-registration skipped: %s", exc)

    service = CoreService(
        data_dir=args.data_dir or paths.data_dir(),
        xray_path=args.xray or paths.xray_path(),
        runtime_dir=args.runtime_dir or paths.runtime_dir(),
    )
    killed = service.manager.cleanup_orphan_process()
    if killed:
        logger.warning("cleaned up %d orphan xray process(es)", killed)
    service.restore()

    try:
        server = make_server(service, port=args.port)
    except OSError as exc:
        logger.error(
            "cannot bind 127.0.0.1:%s (%s); another core service instance is "
            "probably already running",
            args.port,
            exc,
        )
        service.close()
        return _EXIT_BIND_FAILED

    logger.info("core service listening on 127.0.0.1:%s", args.port)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        logger.info("interrupted by console, shutting down")
    finally:
        server.server_close()
        service.close()
        logger.info("core service stopped")
    return _EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
