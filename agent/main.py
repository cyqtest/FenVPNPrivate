"""Core Service entry point: single local HTTP server + Xray lifecycle.

Run with ``python -m agent.main``. The port bind acts as the single-instance
lock; a second instance exits with code 3.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from agent import paths
from agent.core_service import CoreService
from agent.logger import configure_logging, get_logger
from agent.service_http import make_server

logger = get_logger("agent.main")

_EXIT_OK = 0
_EXIT_BIND_FAILED = 3


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="FanVPN Private Core Service")
    parser.add_argument("--port", type=int, default=paths.SERVICE_PORT)
    parser.add_argument("--data-dir", type=Path, default=None)
    parser.add_argument("--runtime-dir", type=Path, default=None)
    parser.add_argument("--xray", type=Path, default=None)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    configure_logging(paths.logs_dir())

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
