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
    assert all(process.parent_pid >= 0 for process in processes)


def test_current_process_parent_is_present() -> None:
    """The parent pid recorded by the snapshot must resolve to a live image."""
    processes = {process.pid: process for process in process_utils.list_processes()}
    parent_pid = processes[os.getpid()].parent_pid
    if parent_pid == 0:
        pytest.skip("current process has no recorded parent")
    assert process_utils.get_process_image(parent_pid) is not None


def test_get_process_image_of_current_process() -> None:
    image = process_utils.get_process_image(os.getpid())
    assert image is not None
    assert image.lower().endswith(".exe")


def test_get_process_image_of_invalid_pid() -> None:
    assert process_utils.get_process_image(999999) is None


def test_terminate_system_process_is_refused() -> None:
    # pid 4 is the Windows System process; opening it with TERMINATE fails.
    assert process_utils.terminate_process(4) is False
