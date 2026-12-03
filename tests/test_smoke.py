"""Smoke tests for the Stage 0 skeleton."""

import logging
from pathlib import Path

import agent
from agent.errors import ErrorCode, PerWindowError
from agent.logger import RedactionFilter, configure_logging


def test_package_importable() -> None:
    assert agent.__version__


def test_perwindow_error_carries_code() -> None:
    error = PerWindowError(ErrorCode.NODE_NOT_FOUND, "missing node")
    assert error.code is ErrorCode.NODE_NOT_FOUND
    assert str(error) == "missing node"


def test_redaction_filter_masks_secrets() -> None:
    record = logging.LogRecord(
        name="test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="connect uuid=1234 token: abc",
        args=(),
        exc_info=None,
    )
    RedactionFilter().filter(record)
    message = record.getMessage()
    assert "1234" not in message
    assert "abc" not in message


def test_configure_logging_creates_file_once(tmp_path: Path) -> None:
    root = logging.getLogger()
    original_handlers = root.handlers[:]
    original_level = root.level
    try:
        configure_logging(tmp_path)
        assert (tmp_path / "perwindow.log").exists()

        configure_logging(tmp_path)
        added = [handler for handler in root.handlers if handler not in original_handlers]
        assert len(added) == 2
    finally:
        for handler in root.handlers[:]:
            if handler not in original_handlers:
                root.removeHandler(handler)
                handler.close()
        root.setLevel(original_level)


def test_version_file_records_xray() -> None:
    version_file = Path(__file__).resolve().parents[1] / "build" / "version.txt"
    text = version_file.read_text(encoding="utf-8")
    assert "26.11.9" in text
    assert "SHA256" in text.upper()
