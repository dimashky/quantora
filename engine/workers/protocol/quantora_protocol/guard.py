"""Refuse any socket that is not loopback or a Unix socket."""

import socket
from typing import Any


class NetworkAttempt(Exception):
    """The worker tried to open a network connection."""


_installed = False


def _host(address: Any) -> str | None:
    if isinstance(address, (str, bytes)):
        return None  # a Unix socket path
    if isinstance(address, tuple) and address:
        host = address[0]
        return host.decode() if isinstance(host, bytes) else str(host)
    return ""


def _check(address: Any) -> None:
    host = _host(address)
    # Literal loopback only. "localhost" would resolve, which is a network attempt.
    if host is None or host in {"127.0.0.1", "::1"}:
        return
    raise NetworkAttempt(f"Refusing a connection to {host or 'that address'}.")


def install() -> None:
    """Patch connect once. Loopback and Unix sockets still work."""
    global _installed
    if _installed:
        return
    _installed = True
    original_connect = socket.socket.connect
    original_create = socket.create_connection

    def connect(self: socket.socket, address: Any) -> None:
        _check(address)
        original_connect(self, address)

    def create_connection(address: Any, *args: Any, **kwargs: Any) -> socket.socket:
        _check(address)
        return original_create(address, *args, **kwargs)

    socket.socket.connect = connect  # type: ignore[method-assign, assignment]
    socket.create_connection = create_connection
