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
from agent.service_http import IDLE_EXIT_SECONDS, make_server, start_idle_exit_watchdog

logger = get_logger("agent.main")

_EXIT_OK = 0
_EXIT_BIND_FAILED = 3
_EXIT_REGISTER_FAILED = 4
_EXIT_BAD_TABLE = 5


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="PerWindow Core Service")
    parser.add_argument("--port", type=int, default=None)
    parser.add_argument("--instance", default=paths.DEFAULT_INSTANCE, choices=tuple(paths.INSTANCES))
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
    try:
        paths.load_instances()
    except PerWindowError as exc:
        # The table gates every instance: log under the default instance's dir
        # so frozen builds leave an actionable file behind.
        configure_logging(paths.logs_dir(paths.DEFAULT_INSTANCE))
        logger.error("instances.json is invalid: %s", exc, exc_info=True)
        return _EXIT_BAD_TABLE
    args = parse_args(argv)
    instance = paths.get_instance(args.instance)
    configure_logging(paths.logs_dir(instance.id))

    if args.unregister_hosts:
        native_registry.unregister_all()
        logger.info("native hosts unregistered via CLI, exiting")
        return _EXIT_OK
    # Registration always advertises the canonical ports: a service started on
    # a custom port (tests, experiments) must never repoint the wrappers that
    # browser-launched hosts rely on.
    if args.register_hosts:
        try:
            native_registry.register_all()
        except PerWindowError as exc:
            logger.error("native host registration failed: %s", exc, exc_info=True)
            return _EXIT_REGISTER_FAILED
        logger.info("native hosts registered via CLI, exiting")
        return _EXIT_OK
    if not args.no_register_hosts and paths.is_frozen():
        try:
            native_registry.register_all()
        except PerWindowError as exc:
            logger.warning("native host auto-registration skipped: %s", exc)

    service = CoreService(
        data_dir=args.data_dir or paths.data_dir(instance.id),
        xray_path=args.xray or paths.xray_path(),
        runtime_dir=args.runtime_dir or paths.runtime_dir(instance.id),
        browsers=(instance.browser,),
        inbound_ports={instance.browser: instance.socks_port},
    )
    killed = service.manager.cleanup_orphan_process()
    if killed:
        logger.warning("cleaned up %d orphan xray process(es)", killed)
    service.restore()

    try:
        server = make_server(service, port=args.port or instance.service_port)
        start_idle_exit_watchdog(server, service, idle_seconds=IDLE_EXIT_SECONDS, interval=2.0)
    except OSError as exc:
        logger.error(
            "cannot bind 127.0.0.1:%s (%s); another core service instance is "
            "probably already running",
            args.port or instance.service_port,
            exc,
        )
        service.close()
        return _EXIT_BIND_FAILED

    logger.info(
        "core service listening on 127.0.0.1:%s (instance=%s browser=%s)",
        args.port or instance.service_port,
        instance.id,
        instance.browser,
    )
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
