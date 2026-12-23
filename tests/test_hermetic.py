"""The test suite itself: no test reaches the network (conftest `no_network`, T165)."""

import socket

import pytest


def test_a_test_cannot_reach_another_host() -> None:
    with pytest.raises(RuntimeError, match="tests stay off the network"):
        socket.create_connection(("192.0.2.1", 443), timeout=1)  # TEST-NET-1: never routed


def test_a_test_can_still_reach_its_own_machine() -> None:
    server = socket.create_server(("127.0.0.1", 0))
    with server, socket.create_connection(server.getsockname(), timeout=1):
        pass
