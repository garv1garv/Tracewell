"""Pytest fixtures for Tracewell tests."""

from __future__ import annotations

import socket
from collections.abc import Iterator
from typing import Any

import pytest


@pytest.fixture
def block_network(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Block all real network socket connections during unit/replay tests."""

    orig_socketpair = socket.socketpair
    orig_connect = socket.socket.connect
    in_socketpair = False

    def guarded_connect(self: socket.socket, address: Any) -> None:
        if in_socketpair:
            orig_connect(self, address)
            return
        raise RuntimeError("Network access is blocked in offline tests.")

    def guarded_socketpair(*args: Any, **kwargs: Any) -> tuple[socket.socket, socket.socket]:
        nonlocal in_socketpair
        in_socketpair = True
        try:
            return orig_socketpair(*args, **kwargs)
        finally:
            in_socketpair = False

    monkeypatch.setattr(socket.socket, "connect", guarded_connect)
    monkeypatch.setattr(socket, "socketpair", guarded_socketpair)
    yield
