"""The network guard of the test suite (plan rows N1-N9): a test cannot reach a network by accident."""

import ast
import socket
import threading
from collections.abc import Callable
from pathlib import Path

import netguard
import pytest
from netguard import NetworkBlocked

from moss.llm import LlmConfigError


@pytest.fixture(autouse=True)
def _guard_on() -> None:
    # Three tests of test_check_script plant their own tests/conftest.py in the copy, which replaces ours.
    # These tests must stay green there, so they switch the guard on themselves.
    netguard.install()


PUBLIC = ("8.8.8.8", 53)
ADDR = ("192.0.2.1", 80)


def _udp() -> socket.socket:
    return socket.socket(socket.AF_INET, socket.SOCK_DGRAM)


def _tcp() -> socket.socket:
    return socket.socket(socket.AF_INET, socket.SOCK_STREAM)


def call_connect() -> None:
    s = _tcp()
    try:
        s.connect(PUBLIC)
    finally:
        s.close()


def call_connect_ex() -> None:
    s = _tcp()
    try:
        s.connect_ex(PUBLIC)
    finally:
        s.close()


def call_sendto() -> None:
    s = _udp()
    try:
        s.sendto(b"x", PUBLIC)
    finally:
        s.close()


def call_sendto_flags() -> None:
    s = _udp()
    try:
        s.sendto(b"x", 0, PUBLIC)
    finally:
        s.close()


def call_sendmsg() -> None:
    s = _udp()
    try:
        s.sendmsg([b"x"], [], 0, PUBLIC)
    finally:
        s.close()


def call_sendmsg_kw() -> None:
    s = _udp()
    try:
        s.sendmsg([b"x"], [], 0, address=PUBLIC)
    finally:
        s.close()


def call_sendto_kw() -> None:
    s = _udp()
    try:
        s.sendto(b"x", address=PUBLIC)
    finally:
        s.close()


N1_CALLS: dict[str, Callable[[], object]] = {
    "connect": call_connect,
    "connect_ex": call_connect_ex,
    "sendto": call_sendto,
    "sendto_flags": call_sendto_flags,
    "sendto_kw": call_sendto_kw,
    "sendmsg": call_sendmsg,
    "sendmsg_kw": call_sendmsg_kw,
    "create_connection": lambda: socket.create_connection(ADDR, timeout=1),
    "getaddrinfo": lambda: socket.getaddrinfo("example.org", 80),
    "gethostbyname": lambda: socket.gethostbyname("example.org"),
    "gethostbyname_ex": lambda: socket.gethostbyname_ex("example.org"),
    "gethostbyaddr": lambda: socket.gethostbyaddr("8.8.8.8"),
}


def test_n1_every_guarded_function_has_a_case() -> None:
    covered = {
        "socket.connect": "connect",
        "socket.connect_ex": "connect_ex",
        "socket.sendto": "sendto",
        "socket.sendmsg": "sendmsg",
        "getaddrinfo": "getaddrinfo",
        "gethostbyname": "gethostbyname",
        "gethostbyname_ex": "gethostbyname_ex",
        "gethostbyaddr": "gethostbyaddr",
        "create_connection": "create_connection",
    }
    assert set(covered) == set(netguard.GUARDED)
    assert all(case in N1_CALLS for case in covered.values())


@pytest.mark.parametrize("name", list(N1_CALLS))
def test_n1_blocked(name: str) -> None:
    with pytest.raises(NetworkBlocked):
        N1_CALLS[name]()


class Recorder:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def __call__(self, name: str, args: tuple[object, ...], kwargs: dict[str, object]) -> None:
        self.calls.append(name)


def test_n2_null_control_the_same_calls_pass_when_the_guard_is_off() -> None:
    rec = Recorder()
    with netguard.disabled(rec):
        for call in N1_CALLS.values():
            call()  # reaches the recorder, never a packet
    assert len(rec.calls) == len(N1_CALLS)
    assert set(rec.calls) == set(netguard.GUARDED)
    # guard on: the same calls are blocked and the recorder sees none of them
    before = len(rec.calls)
    for call in N1_CALLS.values():
        with pytest.raises(NetworkBlocked):
            call()
    assert len(rec.calls) == before
    netguard.check_state()


class RawServer:
    def __init__(self) -> None:
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(1)
        self.port = self.sock.getsockname()[1]
        self.got = b""
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self) -> None:
        self.sock.settimeout(5)
        conn, _ = self.sock.accept()
        conn.settimeout(5)
        self.got = conn.recv(10)
        conn.sendall(b"pong")
        conn.close()

    def close(self) -> None:
        self.sock.close()
        self.thread.join(timeout=5)


def test_n3_loopback_is_allowed() -> None:
    srv = RawServer()
    try:
        with socket.create_connection(("127.0.0.1", srv.port), timeout=3) as c:
            c.sendall(b"ping")
            assert c.recv(10) == b"pong"
    finally:
        srv.close()
    assert srv.got == b"ping"


N4_BLOCKED = [
    (socket.AF_INET, ("0.0.0.0", 80)),  # noqa: S104
    (socket.AF_INET, ("::", 80)),
    (socket.AF_INET, ("::1", 80)),
    (socket.AF_INET, ("::ffff:127.0.0.1", 80)),
    (socket.AF_INET, (b"127.0.0.1", 80)),
    (socket.AF_INET, ("127.0.0.1", 80, 0, 0)),
    (socket.AF_INET, ("localhost", 80)),
    (socket.AF_INET, ("127.0.0.1.evil.example", 80)),
    (socket.AF_INET, ("127.0.0.1", "80")),
    (socket.AF_INET, ("127.1", 80)),
    (socket.AF_INET6, ("::1", 80, 0, 0)),
    (socket.AF_UNIX, "/tmp/x.sock"),  # noqa: S108
    (socket.AF_UNIX, b"/tmp/x.sock"),  # noqa: S108
    (socket.AF_UNIX, "\0abstract"),
    (socket.AF_UNIX, b"\0abstract"),
]


@pytest.mark.parametrize(("family", "addr"), N4_BLOCKED)
def test_n4_not_too_wide(family: int, addr: object) -> None:
    s = socket.socket(family, socket.SOCK_STREAM)
    try:
        with pytest.raises(NetworkBlocked):
            s.connect(addr)
        with pytest.raises(NetworkBlocked):
            s.connect_ex(addr)
    finally:
        s.close()


def test_n4_create_connection_checks_the_address() -> None:
    for host in ("localhost", "0.0.0.0", "::1"):  # noqa: S104
        with pytest.raises(NetworkBlocked):
            socket.create_connection((host, 80), timeout=1)


def test_n5_blocked_is_a_base_exception_only() -> None:
    assert issubclass(NetworkBlocked, BaseException)
    assert not issubclass(NetworkBlocked, Exception)
    assert not issubclass(NetworkBlocked, OSError)
    for exc_type in (Exception, OSError):
        with pytest.raises(NetworkBlocked):
            try:
                call_connect()
            except exc_type:  # pragma: no cover - must not catch it
                pytest.fail("caught NetworkBlocked")


def test_n6_check_state_repairs_and_reports() -> None:
    netguard.check_state()
    netguard.uninstall()
    with pytest.raises(AssertionError):
        netguard.check_state()
    netguard.check_state()  # repaired
    with pytest.raises(NetworkBlocked):
        call_connect()


def test_n6_check_state_reports_a_changed_original_and_a_leftover_allow() -> None:
    saved = dict(netguard.ORIGINALS)
    netguard.ORIGINALS["getaddrinfo"] = lambda *a, **k: None
    try:
        with pytest.raises(AssertionError):
            netguard.check_state()
    finally:
        netguard.ORIGINALS.update(saved)
    netguard.check_state()
    netguard._ALLOWED.append("10.0.0.9")
    with pytest.raises(AssertionError):
        netguard.check_state()
    netguard.check_state()
    with netguard.allow(("10.0.0.5", 11434)):
        pass
    netguard.check_state()
    assert netguard._ALLOWED == []


def test_n7_allow_one_address_inside_the_block_only() -> None:
    s = _tcp()
    s.settimeout(0.2)
    try:
        with pytest.raises(NetworkBlocked):
            s.connect(("10.0.0.5", 11434))
        with netguard.allow(("10.0.0.5", 11434)):
            # the guard lets it through; the original runs and fails on its own (no route/refused/timeout)
            try:
                s.connect(("10.0.0.5", 11434))
            except OSError:
                pass
            with pytest.raises(NetworkBlocked):
                s.connect(("10.0.0.6", 11434))
        with pytest.raises(NetworkBlocked):
            s.connect(("10.0.0.5", 11434))
    finally:
        s.close()


@pytest.mark.parametrize("bad", [("8.8.8.8", 80), ("localhost", 80), ("::1", 80), ("0.0.0.0", 80)])  # noqa: S104
def test_n7_allow_refuses_public_names_and_ipv6(bad: tuple[str, int]) -> None:
    with pytest.raises(LlmConfigError), netguard.allow(bad):
        pass
    assert netguard._ALLOWED == []


def test_n8_allow_from_env() -> None:
    with netguard.allow_from_env("http://10.0.0.5:11434"):
        assert netguard._ALLOWED == ["10.0.0.5"]
    assert netguard._ALLOWED == []
    for empty in (None, ""):
        with netguard.allow_from_env(empty):
            assert netguard._ALLOWED == []
    for bad in ("http://8.8.8.8", "http://localhost", "x", "http://[::1]"):
        with pytest.raises(LlmConfigError), netguard.allow_from_env(bad):
            pass
    assert netguard._ALLOWED == []


def test_n8_live_conftest_only_parses() -> None:
    live = Path(__file__).parent / "live" / "conftest.py"
    if live.exists():
        text = live.read_text()
        assert "allow_from_env" in text
        assert "netguard.allow(" not in text


# N9: the new test files themselves cannot reach around the guard


def _new_test_files() -> list[Path]:
    here = Path(__file__).parent
    found: set[Path] = set()
    for pattern in (
        "test_llm_*.py",
        "test_netguard.py",
        "netguard.py",
        "llm_world.py",
        "live/test_ollama_live.py",
        "live/conftest.py",
    ):
        found.update(here.glob(pattern))
    return sorted(found)


def reach_around(path: Path, text: str | None = None) -> list[str]:
    src = path.read_text() if text is None else text
    bad = []
    for node in ast.walk(ast.parse(src)):
        names: list[str] = []
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = [node.module or ""] + [f"{node.module}.{a.name}" for a in node.names]
        elif isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            names = [f"{node.value.id}.{node.attr}"]
        elif isinstance(node, ast.Name):
            names = [node.id]
        for n in names:
            root = n.split(".")[0]
            if root in ("_socket", "subprocess", "ctypes") or n == "os.system":
                bad.append(f"{path.name}:{getattr(node, 'lineno', 0)}: {n}")
    return bad


def test_n9_no_reach_around_in_the_new_test_files() -> None:
    files = _new_test_files()
    names = {p.name for p in files}
    assert {"netguard.py", "test_netguard.py"} <= names
    offenders = [b for p in files for b in reach_around(p)]
    assert offenders == []


@pytest.mark.parametrize(
    "plant",
    [
        "import _socket\n",
        "from _socket import socket\n",
        "import subprocess\n",
        "from subprocess import run\n",
        "import ctypes\n",
        "import os\nos.system('x')\n",
        "import _socket as s\n",
    ],
)
def test_n9_null_control_each_plant_is_found(plant: str) -> None:
    assert reach_around(Path("plant.py"), plant) != []
