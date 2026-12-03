"""Tests for DPAPI protect / unprotect."""

import sys

import pytest

from agent import security

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="DPAPI is Windows-only")


def test_protect_roundtrip() -> None:
    data = b'{"uuid":"secret","token":"abc"}'
    protected = security.protect(data)

    assert protected != data
    assert security.unprotect(protected) == data


def test_empty_bytes_roundtrip() -> None:
    assert security.protect(b"") == b""
    assert security.unprotect(b"") == b""
