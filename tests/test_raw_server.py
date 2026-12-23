"""Row X8 (part 1d-2 task 5): `llm_world.RawServer` takes a fixed port from `MOSS_FAKE_PORT`.

A sandbox profile of the mutation sweep can only name a port that is known before the server starts, so the
shard sets `MOSS_FAKE_PORT`. Without the variable the server keeps port 0 and every other test stays as it was.
"""

import os
import socket
import threading
from collections.abc import Iterator

import pytest
from llm_world import FAKE_PORT_BAD, FAKE_PORT_BUSY, FakePortError, RawServer

VAR = "MOSS_FAKE_PORT"


def _free_port() -> int:
    """Below the range the system picks from for port 0 (from 32768 on Linux, 49152 on macOS): this module keeps the
    port over many tests, and a test on another worker that binds port 0 must never get the same one."""
    for step in range(10_000):
        port = 20_000 + (os.getpid() + step) % 10_000  # workers have different pids
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", port))
            except OSError:
                continue
        return port
    raise RuntimeError("no free port")


def _own_port() -> int:
    """The shard port when a sandbox shard sets one (only that port is open there), else a free port."""
    value = os.environ.get(VAR, "")
    return int(value) if value.isascii() and value.isdigit() else _free_port()


PORT = _own_port()


@pytest.fixture
def port(monkeypatch: pytest.MonkeyPatch) -> int:
    monkeypatch.setenv(VAR, str(PORT))
    return PORT


@pytest.fixture
def listener() -> Iterator[list[socket.socket]]:
    made: list[socket.socket] = []
    yield made
    for s in made:
        s.close()


def _listen(made: list[socket.socket], family: int, host: str, port: int) -> None:
    s = socket.socket(family, socket.SOCK_STREAM)
    made.append(s)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)  # the earlier test left the port in TIME_WAIT
    s.bind((host, port))
    s.listen(1)


def test_x8_without_the_variable_the_port_is_free_and_different(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(VAR, raising=False)
    a, b = RawServer("reply"), RawServer("reply")
    try:
        assert a.port > 0
        assert b.port > 0
        assert a.port != b.port
    finally:
        a.close()
        b.close()


def test_x8_the_variable_picks_the_port(port: int) -> None:
    server = RawServer("reply")
    try:
        assert server.port == port
    finally:
        server.close()


def test_x8_two_servers_in_a_row_on_the_same_port_after_a_client_was_served(port: int) -> None:
    for _ in range(2):
        server = RawServer("reply", reply=b"HTTP/1.1 200 OK\r\n\r\n")
        try:
            assert server.port == port
            with socket.create_connection(("127.0.0.1", port), timeout=2) as client:
                client.sendall(b"ping")
                assert client.recv(64).startswith(b"HTTP/1.1 200")
        finally:
            server.close()


def test_x8_a_live_listener_on_the_port_is_an_error(port: int, listener: list[socket.socket]) -> None:
    _listen(listener, socket.AF_INET, "127.0.0.1", port)
    with pytest.raises(FakePortError) as caught:
        RawServer("reply")
    assert str(caught.value) == FAKE_PORT_BUSY


def test_x8_a_listener_on_ipv6_loopback_is_an_error(port: int, listener: list[socket.socket]) -> None:
    try:
        _listen(listener, socket.AF_INET6, "::1", port)
    except OSError as err:  # a host without IPv6 loopback cannot plant it
        pytest.skip(f"no IPv6 loopback here: {err}")
    with pytest.raises(FakePortError) as caught:
        RawServer("reply")
    assert str(caught.value) == FAKE_PORT_BUSY


def test_x8_a_listener_on_all_addresses_is_an_error(port: int, listener: list[socket.socket]) -> None:
    # macOS: SO_REUSEADDR only collides on the same address, so 0.0.0.0:P next to 127.0.0.1:P binds without error
    _listen(listener, socket.AF_INET, "0.0.0.0", port)  # noqa: S104
    with pytest.raises(FakePortError) as caught:
        RawServer("reply")
    assert str(caught.value) == FAKE_PORT_BUSY


BAD_VALUES = [
    "abc",
    "",
    "18201 ",
    " 18201",
    "18201\n",
    "+18201",
    "-1",
    "0x4659",
    "1e4",
    "18_201",
    "１８２０１",  # fullwidth digits: int() reads them, a port is ASCII
    "0",
    "80",
    "1023",
    "8080",
    "11434",
    "65536",
    "70000",
    "99999999999999999999",
]


@pytest.mark.parametrize("value", BAD_VALUES)
def test_x8_a_bad_value_is_an_error_with_a_fixed_message(value: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(VAR, value)
    threads = set(threading.enumerate())
    with pytest.raises(FakePortError) as caught:
        RawServer("reply")
    assert str(caught.value) == FAKE_PORT_BAD
    assert value.strip() == "" or value not in str(caught.value)
    assert set(threading.enumerate()) - threads == set()  # a thread of an earlier test may end meanwhile


@pytest.mark.parametrize("value", ["1024", "65535", "8079", "8081", "11433", "11435"])
def test_x8_the_edges_of_the_allowed_range_are_not_a_value_error(value: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(VAR, value)
    try:
        server = RawServer("reply")
    except FakePortError as err:
        assert str(err) == FAKE_PORT_BUSY  # the port is taken (or closed to this process), but the value was fine
    else:
        server.close()


def test_x8_the_two_messages_differ() -> None:
    assert FAKE_PORT_BAD != FAKE_PORT_BUSY
    assert VAR in FAKE_PORT_BAD
    assert VAR in FAKE_PORT_BUSY
