"""Logging setup for PerWindow.

All modules use ``logging.getLogger(__name__)``. :func:`configure_logging`
wires console + rotating file handlers once and applies a redaction filter that
masks common secret fields.
"""

from __future__ import annotations

import logging
import re
from logging.handlers import RotatingFileHandler
from pathlib import Path

LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s %(message)s"
LOG_FILE_NAME = "perwindow.log"
_LOGGER_MARKER = "perwindow"

_REDACTION = re.compile(
    r"(?i)\b(uuid|password|passwd|token|private[_ ]?key)\b(\s*[=:]\s*)\S+"
)


class RedactionFilter(logging.Filter):
    """Mask common secret keys in log messages."""

    def filter(self, record: logging.LogRecord) -> bool:
        message = _REDACTION.sub(r"\1\2***", record.getMessage())
        record.msg = message
        record.args = ()
        return True


def get_logger(name: str) -> logging.Logger:
    """Return the module-level logger for ``name``."""
    return logging.getLogger(name)


def configure_logging(log_dir: Path, level: int = logging.INFO, console: bool = True) -> None:
    """Configure console + rotating file logging exactly once.

    ``console=False`` keeps stdout/stderr clean for stdio-based hosts.
    """
    root = logging.getLogger()
    if any(getattr(handler, "name", "") == _LOGGER_MARKER for handler in root.handlers):
        return

    log_dir.mkdir(parents=True, exist_ok=True)
    formatter = logging.Formatter(LOG_FORMAT)
    redaction = RedactionFilter()

    file_handler = RotatingFileHandler(
        log_dir / LOG_FILE_NAME,
        maxBytes=5 * 1024 * 1024,
        backupCount=5,
        encoding="utf-8",
    )
    file_handler.set_name(_LOGGER_MARKER)
    file_handler.setFormatter(formatter)
    file_handler.addFilter(redaction)

    root.setLevel(level)
    root.addHandler(file_handler)

    if console:
        console_handler = logging.StreamHandler()
        console_handler.set_name(_LOGGER_MARKER)
        console_handler.setFormatter(formatter)
        console_handler.addFilter(redaction)
        root.addHandler(console_handler)
