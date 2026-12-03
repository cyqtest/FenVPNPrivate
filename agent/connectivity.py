"""Local port and SOCKS proxy connectivity probes (stdlib only)."""

from __future__ import annotations

import socket
import struct
import time
from typing import Any

_SOCKS_ERRORS = {
    1: "general SOCKS server failure",
    2: "connection not allowed by ruleset",
    3: "network unreachable",
    4: "host unreachable",
    5: "connection refused",
    6: "TTL expired",
    7: "command not supported",
    8: "address type not supported",
}


class ConnectivityError(Exception):
    """Raised when a probe fails; messages are safe to show to clients."""


def is_port_open(port: int, host: str = "127.0.0.1", timeout: float = 0.5) -> bool:
    """True when a TCP listener accepts connections on host:port."""
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _read_exact(sock: socket.socket, size: int) -> bytes:
    data = b""
    while len(data) < size:
        chunk = sock.recv(size - len(data))
        if not chunk:
            raise ConnectivityError("connection closed by proxy")
        data += chunk
    return data


def _socks5_connect(sock: socket.socket, host: str, port: int) -> None:
    sock.sendall(b"\x05\x01\x00")  # version 5, one method, no auth
    greeting = _read_exact(sock, 2)
    if greeting[0] != 0x05 or greeting[1] != 0x00:
        raise ConnectivityError("proxy refused the SOCKS5 handshake")

    try:
        address, atyp = socket.inet_aton(host), 0x01
    except OSError:
        encoded = host.encode("utf-8")
        address, atyp = bytes([len(encoded)]) + encoded, 0x03
    sock.sendall(b"\x05\x01\x00" + bytes([atyp]) + address + struct.pack(">H", port))

    reply = _read_exact(sock, 4)
    if reply[0] != 0x05 or reply[1] != 0x00:
        raise ConnectivityError(
            f"proxy connect failed: {_SOCKS_ERRORS.get(reply[1], f'code {reply[1]}')}"
        )
    bound_atyp = reply[3]
    if bound_atyp == 0x01:
        _read_exact(sock, 6)
    elif bound_atyp == 0x03:
        length = _read_exact(sock, 1)[0]
        _read_exact(sock, length + 2)
    elif bound_atyp == 0x04:
        _read_exact(sock, 18)
    else:
        raise ConnectivityError(f"unknown bound address type: {bound_atyp}")


def probe_via_socks(
    socks_port: int,
    target_host: str,
    target_port: int = 80,
    path: str = "/",
    timeout: float = 5.0,
) -> dict[str, Any]:
    """Dial ``target_host`` through the local SOCKS5 port and fetch ``path``.

    Returns {"ok": bool, "latency_ms": int, "status_line": str, "detail": str}.
    Network failures are reported in the result, never raised.
    """
    started = time.perf_counter()
    status_line = ""
    detail = ""
    try:
        with socket.create_connection(("127.0.0.1", socks_port), timeout=timeout) as sock:
            sock.settimeout(timeout)
            _socks5_connect(sock, target_host, target_port)
            request = (
                f"GET {path} HTTP/1.1\r\nHost: {target_host}\r\n"
                "Connection: close\r\n\r\n"
            )
            sock.sendall(request.encode("ascii"))
            status = b""
            while b"\r\n" not in status and len(status) < 4096:
                chunk = sock.recv(256)
                if not chunk:
                    break
                status += chunk
        status_line = status.split(b"\r\n", 1)[0].decode("latin-1", errors="replace")
        ok = " 2" in status_line or " 3" in status_line
        if not ok:
            detail = f"unexpected response: {status_line or 'empty'}"
    except (OSError, ConnectivityError) as exc:
        return {
            "ok": False,
            "latency_ms": int((time.perf_counter() - started) * 1000),
            "status_line": "",
            "detail": str(exc),
        }
    return {
        "ok": ok,
        "latency_ms": int((time.perf_counter() - started) * 1000),
        "status_line": status_line,
        "detail": detail,
    }
