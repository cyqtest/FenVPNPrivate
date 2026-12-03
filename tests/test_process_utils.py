"""Tests for Windows process helpers."""

import os
import sys

import pytest

from agent import process_utils

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows-only")


def test_list_processes_includes_current() -> None:
    processes = process_utils.list_processes()
    pids = {process.pid for process in processes}
    assert os.getpid() in pids
    assert all(process.name for process in processes)


def test_get_process_image_of_current_process() -> None:
    image = process_utils.get_process_image(os.getpid())
    assert image is not None
    assert image.lower().endswith(".exe")


def test_get_process_image_of_invalid_pid() -> None:
    assert process_utils.get_process_image(999999) is None


def test_terminate_system_process_is_refused() -> None:
    # pid 4 is the Windows System process; opening it with TERMINATE fails.
    assert process_utils.terminate_process(4) is False
