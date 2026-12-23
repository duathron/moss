"""The network guard of the test suite (plan rows N1-N9): a test cannot reach a network by accident."""

import ast
import importlib.util
import re
import socket
import sys
import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import netguard
import pytest
from netguard import NetworkBlocked

PUBLIC = ("192.0.2.1", 53)  # an address reserved for documents, and names under `.invalid`: nobody is there
ADDR = ("192.0.2.1", 80)
# `conftest.py` turns the lock on before pytest reads the first test file
ON_AT_IMPORT = [getattr(o, attr) is netguard._WRAPPERS.get(name) for name, (o, attr) in netguard.GUARDED.items()]


# ---- the net under the lock: if the lock breaks (a mutation run), a test turns red and still nothing is sent


class Escaped(BaseException):
    """A call got past the lock. It ends here, the real function is never reached. No `Exception`, like the block."""


# written out, not taken from `netguard.GUARDED`: an entry that gets lost there must not take its net away
UNDER: dict[str, tuple[Any, str]] = {
    "socket.connect": (socket.socket, "connect"),
    "socket.connect_ex": (socket.socket, "connect_ex"),
    "socket.sendto": (socket.socket, "sendto"),
    "socket.sendmsg": (socket.socket, "sendmsg"),
    "socket.bind": (socket.socket, "bind"),
    "getaddrinfo": (socket, "getaddrinfo"),
    "gethostbyname": (socket, "gethostbyname"),
    "gethostbyname_ex": (socket, "gethostbyname_ex"),
    "gethostbyaddr": (socket, "gethostbyaddr"),
    "getnameinfo": (socket, "getnameinfo"),
    "create_connection": (socket, "create_connection"),
}
LOOKUPS = ("getaddrinfo", "gethostbyname", "gethostbyname_ex", "gethostbyaddr")
REAL = {name: netguard._PRISTINE.get(name, getattr(owner, attr)) for name, (owner, attr) in UNDER.items()}
_LOOPBACK_TEXT = re.compile(r"127(\.(0|[1-9][0-9]{0,2})){3}", re.ASCII)


def stays_here(name: str, args: tuple[Any, ...], kwargs: dict[str, Any]) -> bool:
    """Its own strict reading of a call, without the lock's code: does it stay on 127.x.x.x?"""
    values = [*args, *kwargs.values()]
    if name in LOOKUPS:
        hosts = [v for v in values if isinstance(v, str | bytes)]
        return len(hosts) == 1 and isinstance(hosts[0], str) and _LOOPBACK_TEXT.fullmatch(hosts[0]) is not None
    if name.startswith("socket.") and args[0].family != socket.AF_INET:
        return False
    addresses = [v for v in values if isinstance(v, tuple)]
    if name == "socket.sendmsg" and not addresses:
        return True  # a connected socket: `connect` was asked before
    if len(addresses) != 1 or len(addresses[0]) != 2:
        return False
    host, port = addresses[0]
    return type(host) is str and type(port) is int and _LOOPBACK_TEXT.fullmatch(host) is not None


def net(name: str, real: Callable[..., Any]) -> Callable[..., Any]:
    def caught(*args: Any, **kwargs: Any) -> Any:
        if not stays_here(name, args, kwargs):
            raise Escaped(f"got past the lock ({name}), nothing was sent")
        return real(*args, **kwargs)

    return caught


@pytest.fixture(autouse=True)
def _net_under_the_lock(_network_guard: None) -> Iterator[None]:
    """Under every test of this file, below the lock, and in its place where it is not installed at all."""
    under = {name: net(name, real) for name, real in REAL.items()}
    before = dict(netguard.ORIGINALS), dict(netguard._PRISTINE)
    for name, (owner, attr) in UNDER.items():
        if getattr(owner, attr) is REAL[name]:
            setattr(owner, attr, under[name])
    for table in (netguard.ORIGINALS, netguard._PRISTINE):
        table.update({name: under[name] for name in table if name in under})
    yield
    for table, old in zip((netguard.ORIGINALS, netguard._PRISTINE), before, strict=True):
        table.clear()
        table.update(old)
    for name, (owner, attr) in UNDER.items():
        if getattr(owner, attr) is under[name]:
            setattr(owner, attr, REAL[name])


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


def call_bind_a_name() -> None:
    s = _udp()
    try:
        s.bind(("x.invalid", 0))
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
    "getaddrinfo": lambda: socket.getaddrinfo("x.invalid", 80),
    "gethostbyname": lambda: socket.gethostbyname("x.invalid"),
    "gethostbyname_ex": lambda: socket.gethostbyname_ex("x.invalid"),
    "gethostbyaddr": lambda: socket.gethostbyaddr(PUBLIC[0]),
    "getnameinfo": lambda: socket.getnameinfo(PUBLIC, 0),
    "bind": call_bind_a_name,
}


def test_n1_every_guarded_function_has_a_case() -> None:
    covered = {
        "socket.connect": "connect",
        "socket.connect_ex": "connect_ex",
        "socket.sendto": "sendto",
        "socket.sendmsg": "sendmsg",
        "socket.bind": "bind",
        "getaddrinfo": "getaddrinfo",
        "gethostbyname": "gethostbyname",
        "gethostbyname_ex": "gethostbyname_ex",
        "gethostbyaddr": "gethostbyaddr",
        "getnameinfo": "getnameinfo",
        "create_connection": "create_connection",
    }
    assert set(covered) == set(netguard.GUARDED)
    assert all(case in N1_CALLS for case in covered.values())


@pytest.mark.parametrize("name", list(N1_CALLS))
def test_n1_blocked(name: str) -> None:
    with pytest.raises(NetworkBlocked):
        N1_CALLS[name]()


@pytest.mark.parametrize("name", list(N1_CALLS))
def test_m2_the_net_alone_stops_every_call_the_lock_would_stop(name: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """The lock is taken away; below the net sits a fake, so not even a hole in the net sends something."""
    sent: list[str] = []
    for key, (owner, attr) in UNDER.items():
        monkeypatch.setattr(owner, attr, net(key, lambda *a, _key=key, **k: sent.append(_key)))
    with pytest.raises(Escaped):
        N1_CALLS[name]()
    assert sent == []


@pytest.mark.parametrize("name", list(N1_CALLS))
def test_m2_a_broken_lock_ends_in_the_net(name: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(netguard, "_check", lambda *a: None)
    with pytest.raises(Escaped):
        N1_CALLS[name]()


def test_m2_the_net_is_there_for_every_guarded_function() -> None:
    assert UNDER == netguard.GUARDED
    assert all(netguard.ORIGINALS[name] is not REAL[name] for name in UNDER)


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
    (socket.AF_INET, ("127.0.0.1.invalid", 80)),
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


def test_n6_check_state_reports_a_changed_original() -> None:
    saved = dict(netguard.ORIGINALS)
    netguard.ORIGINALS["getaddrinfo"] = lambda *a, **k: None
    try:
        with pytest.raises(AssertionError):
            netguard.check_state()
    finally:
        netguard.ORIGINALS.update(saved)
    netguard.check_state()


# N8: the guard stands on nothing of moss, so no change in `src` can take it away

GUARD_SOURCES = ("netguard.py", "conftest.py")


def foreign_imports(src: str) -> list[str]:
    """What a guard file imports besides the standard library, pytest and the guard itself."""
    absolute, relative = _imported_names(src)
    known = sys.stdlib_module_names | {"pytest", "netguard"}
    return [n for n in absolute if n.split(".")[0] not in known] + ["." + n for n in relative]


@pytest.mark.parametrize("name", GUARD_SOURCES)
def test_n8_the_guard_imports_nothing_from_moss(name: str) -> None:
    src = (Path(__file__).parent / name).read_text()
    assert _imported_names(src)[0] != []
    assert foreign_imports(src) == []


@pytest.mark.parametrize(
    "plant",
    [
        "from moss.claude import ask\n",
        "from moss import claude\n",
        "import moss\n",
        "def f():\n    import moss.claude\n",
        "import importlib\nimportlib.import_module('moss.claude')\n",
        "import llm_world\n",
        "from . import llm_world\n",
    ],
)
def test_n8_null_control_a_planted_import_is_found(plant: str) -> None:
    assert foreign_imports((Path(__file__).parent / "netguard.py").read_text() + plant) != []


def test_n8_the_guard_blocks_when_moss_cannot_be_imported(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in [n for n in sys.modules if n.split(".")[0] == "moss"]:
        monkeypatch.delitem(sys.modules, name)
    monkeypatch.setitem(sys.modules, "moss", None)  # every `import moss...` now raises ImportError
    with pytest.raises(ImportError):
        importlib.import_module("moss.claude")
    spec = importlib.util.spec_from_file_location("fresh_netguard", Path(netguard.__file__))
    assert spec is not None and spec.loader is not None
    fresh = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fresh)
    fresh.install()
    try:
        with pytest.raises(fresh.NetworkBlocked):  # its own class: the outer guard did not do the work
            call_connect()
    finally:
        fresh.uninstall()  # puts back what it found: the guard of the suite
    netguard.check_state()


# N9: the new test files themselves cannot reach around the guard


# Exempt, with the reason: the container test of an older part starts docker through subprocess on purpose; it never
# reaches an LLM host. Every other file under tests/live (a future one too) is scanned.
N9_EXEMPT = ("live/test_container_live.py",)

_STACK = ("moss.claude", "moss.brain", "moss.visible", "llm_world", "tests.llm_world")


def _imported_names(src: str) -> tuple[list[str], list[str]]:
    """Names a source imports: (absolute dotted names, relative candidates without the leading dots)."""
    absolute: list[str] = []
    relative: list[str] = []
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, ast.Import):
            absolute += [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            into = relative if node.level else absolute
            into += [mod] if mod else []
            into += [f"{mod}.{a.name}" if mod else a.name for a in node.names]
        elif isinstance(node, ast.Call) and node.args:
            f = node.func
            called = f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else ""
            first = node.args[0]
            if called in ("import_module", "__import__") and isinstance(first, ast.Constant):
                if isinstance(first.value, str):
                    absolute.append(first.value)
    return absolute, relative


def imports_any(src: str, targets: tuple[str, ...]) -> bool:
    """Does this source import one of the dotted `targets` (or below it)? One decision for S9 and the port rule.

    Seen: `import x`, `from x import y`, `from x import y` where `x.y` is a target, relative forms (`from . import y`,
    `from .y import z`, `from .y.sub import z`, matched by name against the last parts of a target), and the two
    dynamic forms `importlib.import_module("x")` / `__import__("x")` with a plain string. The relative rule checks the
    name only: the dots and the package of the file are not resolved, so `from .brain import x` in an unrelated package
    also counts (a false positive is the safe side). Not seen: strings that are put together, an f-string or a bytes
    argument, a keyword argument (`import_module(name="x")`), `getattr` or `exec` tricks, and a hop through a helper
    module (the helper is scanned only when it imports the stack itself).
    """
    absolute, relative = _imported_names(src)
    for t in targets:
        parts = t.split(".")
        tails = [".".join(parts[i:]) for i in range(len(parts))]
        for n in absolute:
            if n == t or n.startswith(t + "."):
                return True
        for n in relative:
            if n and (n.startswith(t + ".") or any(n == s or n.startswith(s + ".") for s in tails)):
                return True
    return False


def imports_the_llm_stack(src: str) -> bool:
    """Does this source import a module of `_STACK` (the import graph, row S9)?"""
    return imports_any(src, _STACK)


def _new_test_files(here: Path = Path(__file__).parent) -> list[Path]:
    found: set[Path] = set()
    for pattern in (
        "test_llm_*.py",
        "test_netguard.py",
        "netguard.py",
        "llm_world.py",
        "live/*.py",
    ):
        found.update(here.glob(pattern))
    # derived from the import graph: every test file that reaches the adapter stack is scanned without a plan change
    found.update(p for p in here.rglob("*.py") if imports_the_llm_stack(p.read_text()))
    return sorted(found - {here / name for name in N9_EXEMPT})


PROGRAM_MODULES = ("_socket", "subprocess", "ctypes", "multiprocessing", "pty", "webbrowser")
OS_STARTS = ("system", "popen", "posix_spawn", "spawn", "exec", "fork", "*")  # beginnings: `spawnv`, `forkpty`
# the C socket class and the ways of asyncio to a program, whatever object they are read from
ANYWHERE = ("SocketType", "create_subprocess_exec", "create_subprocess_shell", "subprocess_exec", "subprocess_shell")


def goes_around(name: str) -> bool:
    parts = name.split(".")
    if parts[0] in PROGRAM_MODULES or parts[-1] in ANYWHERE or name.startswith("asyncio.subprocess"):
        return True
    return parts[0] in ("os", "posix") and len(parts) > 1 and parts[1].startswith(OS_STARTS)


def reach_around(path: Path, text: str | None = None) -> list[str]:
    src = path.read_text() if text is None else text
    tree = ast.parse(src)
    alias = {a.asname: a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names if a.asname}
    # modules named in a string: `import_module("subprocess")`
    bad = [f"{path.name}: {n}" for n in _imported_names(src)[0] if goes_around(n)]
    for node in ast.walk(tree):
        names: list[str] = []
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = [node.module or ""] + [f"{node.module}.{a.name}" for a in node.names]
        elif isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            names = [f"{alias.get(node.value.id, node.value.id)}.{node.attr}"]
        elif isinstance(node, ast.Attribute):
            # `__import__('os').system` is read as `os.system`
            names = [re.sub(r"^(\w+\.)*(__import__|import_module)\('([\w.]+)'\)", r"\3", ast.unparse(node))]
        elif isinstance(node, ast.Name):
            names = [node.id]
        for n in names:
            if goes_around(n):
                bad.append(f"{path.name}:{getattr(node, 'lineno', 0)}: {n}")
    return bad


def test_n9_no_reach_around_in_the_new_test_files() -> None:
    files = _new_test_files()
    names = {p.name for p in files}
    assert {"netguard.py", "test_netguard.py"} <= names
    assert "test_container_live.py" not in names
    assert all((Path(__file__).parent / name).is_file() for name in N9_EXEMPT)
    offenders = [b for p in files for b in reach_around(p)]
    assert offenders == []


def test_s9_the_import_graph_adds_files_without_a_plan_change() -> None:
    here = Path(__file__).parent
    names = {p.name for p in _new_test_files()}
    assert {"test_visible.py", "llm_world.py", "test_claude.py"} <= names
    assert {"test_door.py", "test_door_check.py", "test_claude_call.py", "test_prompts.py"} <= names
    assert "test_smoke.py" not in names
    assert all((here / name).is_file() for name in N9_EXEMPT)


@pytest.mark.parametrize(
    ("src", "found"),
    [
        ("import moss.visible\n", True),
        ("from moss.visible import is_visible\n", True),
        ("from moss import visible\n", True),
        ("from moss import brain as b\n", True),
        ("import moss.llm\n", False),  # gone since part V4a
        ("from llm_world import FakeClock\n", True),
        ("from tests.llm_world import FakeClock\n", True),
        ("from . import llm_world\n", True),
        ("from .llm_world import FakeClock\n", True),
        ("from . import brain\n", True),
        ("import importlib\nimportlib.import_module('moss.brain')\n", True),
        ("from importlib import import_module\nimport_module('moss.claude')\n", True),
        ("__import__('moss.visible')\n", True),
        ("import importlib\nimportlib.import_module('os')\n", False),
        ("from . import chat\n", False),
        ("import os\nfrom moss import chat\n", False),
        ("from .brain.sub import x\n", True),
        ("import moss.brainstorm\n", False),
        ("from moss import brainstorm\n", False),
        ("import moss.claude\n", True),
        ("from moss import claude\n", True),
        ("from moss.claude import Answer\n", True),
        ("import moss.claudette\n", False),
    ],
)
def test_s9_null_control_the_import_graph_reader(src: str, found: bool) -> None:
    assert imports_the_llm_stack(src) is found


@pytest.mark.parametrize(
    "plant",
    [
        "import moss.visible\nimport subprocess\n",
        "from tests.llm_world import X\nimport ctypes\n",
        "from . import llm_world\nimport subprocess\n",
        "from .llm_world import X\nimport subprocess\n",
        "from moss import brain\nimport subprocess\n",
        "import importlib\nimportlib.import_module('moss.brain')\nimport subprocess\n",
        "__import__('moss.claude')\nimport subprocess\n",
        "from moss import claude\nimport subprocess\n",
        "from moss import claude\nimport ctypes\n",
        "from moss.claude import Answer\nfrom subprocess import run\n",
    ],
)
def test_s9_null_control_a_new_file_that_reaches_around_is_found(tmp_path: Path, plant: str) -> None:
    (tmp_path / "test_zz.py").write_text(plant)
    files = _new_test_files(tmp_path)
    assert [p.name for p in files] == ["test_zz.py"]
    assert [b for p in files for b in reach_around(p)] != []


_BAD_PORTS = (11434, 8080)


def port_literals(src: str) -> list[int]:
    return [
        n.value
        for n in ast.walk(ast.parse(src))
        if isinstance(n, ast.Constant) and n.value in _BAD_PORTS and type(n.value) is int
    ]


def bind_ports_other_than_zero(src: str) -> list[int]:
    """Literal ports of `.bind((host, port))` calls that are not 0 (port 0 or an environment value is allowed)."""
    bad: list[int] = []
    for n in ast.walk(ast.parse(src)):
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "bind" and n.args:
            arg = n.args[0]
            if isinstance(arg, ast.Tuple) and len(arg.elts) == 2:
                port = arg.elts[1]
                if isinstance(port, ast.Constant) and port.value != 0:
                    bad.append(port.value)
    return bad


def test_s9_port_rule_in_the_files_that_import_the_brain_and_in_llm_world() -> None:
    here = Path(__file__).parent
    for p in here.rglob("*.py"):
        text = p.read_text()
        if p != Path(__file__) and imports_any(text, ("moss.brain",)):
            assert port_literals(text) == [], p.name
    assert bind_ports_other_than_zero((here / "llm_world.py").read_text()) == []


@pytest.mark.parametrize("plant", ["import moss.brain\nPORT = 11434\n", "from moss.brain import x\nY = ('h', 8080)\n"])
def test_s9_null_control_the_port_literal_is_found(plant: str) -> None:
    assert port_literals(plant) != []


@pytest.mark.parametrize(
    "plant",
    [
        "import moss.brain\n",
        "from moss.brain import x\n",
        "from moss import brain\n",
        "from moss import brain as b\n",
        "from . import brain\n",
        "from .brain import x\n",
        "from .brain.sub import x\n",
        "import importlib\nimportlib.import_module('moss.brain')\n",
        "__import__('moss.brain')\n",
    ],
)
def test_s9_null_control_the_port_rule_selects_every_form_of_the_brain_import(plant: str) -> None:
    assert imports_any(plant, ("moss.brain",)) is True
    assert imports_any("import moss.claude\nfrom . import chat\n", ("moss.brain",)) is False
    assert imports_any("import moss.brainstorm\n", ("moss.brain",)) is False
    assert imports_any("from moss import brainstorm\n", ("moss.brain",)) is False


def test_s9_null_control_a_default_port_other_than_zero_is_found() -> None:
    assert bind_ports_other_than_zero("s.bind(('127.0.0.1', 18201))\n") == [18201]
    assert bind_ports_other_than_zero("s.bind(('127.0.0.1', 0))\n") == []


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
        "import socket\nsocket.SocketType()\n",
        "from socket import SocketType\n",
        "import os\nos.popen('x')\n",
        "import os\nos.posix_spawn('/x', ['x'], {})\n",
        "import os\nos.spawnv(os.P_WAIT, '/x', ['x'])\n",
        "import os\nos.execv('/x', ['x'])\n",
        "from os import popen\n",
        "import os as o\no.system('x')\n",
        "import multiprocessing\n",
        "from multiprocessing import Process\n",
        "import pty\n",
        "import asyncio\nasyncio.create_subprocess_exec('x')\n",
        "from asyncio import create_subprocess_shell\n",
        "import asyncio.subprocess\n",
        "import asyncio\nasyncio.new_event_loop().subprocess_exec(None, 'x')\n",
        "import importlib\nimportlib.import_module('subprocess')\n",
        "__import__('os').system('x')\n",
        "import importlib\nimportlib.import_module('os').popen('x')\n",
        "from os import *\n",
        "import webbrowser\n",
    ],
)
def test_n9_null_control_each_plant_is_found(plant: str) -> None:
    assert reach_around(Path("plant.py"), plant) != []


# ---- the guard works in every test without a local install (root conftest wiring), and its arms are pinned


def test_n9_harmless_names_are_not_found() -> None:
    plant = "import os\nimport socket\nimport asyncio\nos.path.join('a')\nos.environ\nsocket.socket()\nasyncio.run(x)\n"
    assert reach_around(Path("plant.py"), plant) == []


def _passes_the_guard(call: Callable[[], object]) -> None:
    """The guard lets the call through; whatever the real function does afterwards (OSError, TypeError) is fine."""
    try:
        call()
    except NetworkBlocked:
        pytest.fail("the guard blocked a loopback call")
    except Exception:  # noqa: S110 - the original function failed on its own, after the guard
        pass


def test_the_guard_was_on_while_this_file_was_read() -> None:
    assert ON_AT_IMPORT and all(ON_AT_IMPORT)


@pytest.mark.parametrize("host", ["x.invalid", "localhost", "<broadcast>", b"127.0.0.1", None])
@pytest.mark.parametrize("family", [socket.AF_INET, socket.AF_INET6])
def test_bind_with_a_name_is_blocked(family: int, host: object) -> None:
    with socket.socket(family, socket.SOCK_DGRAM) as s, pytest.raises(NetworkBlocked):
        s.bind((host, 0))


@pytest.mark.parametrize(
    ("family", "address"),
    [
        (socket.AF_INET, ("127.0.0.1", 0)),
        (socket.AF_INET, ("0.0.0.0", 0)),  # noqa: S104
        (socket.AF_INET, ("", 0)),
        (socket.AF_INET6, ("::1", 0)),
        (socket.AF_UNIX, "/tmp/x.sock"),  # noqa: S108
    ],
)
def test_bind_with_a_number_or_a_path_is_not_the_locks_business(family: int, address: object) -> None:
    with socket.socket(family, socket.SOCK_DGRAM) as s:
        netguard._check("socket.bind", (s, address), {})  # no exception; nothing is bound


def test_the_guard_is_active_without_an_install_in_this_module() -> None:
    for name, (owner, attr) in netguard.GUARDED.items():
        assert getattr(owner, attr) is netguard._WRAPPERS[name], name
    assert netguard._ENABLED[0] is True
    with pytest.raises(NetworkBlocked):
        call_connect()


def guard_fixture_problems(source: str) -> list[str]:
    """What is wrong with the autouse guard fixture of a conftest (install before, check after the yield)."""
    found: list[str] = []
    for node in ast.parse(source).body:
        if not isinstance(node, ast.FunctionDef):
            continue
        # exactly `@pytest.fixture(autouse=True)`: no other keyword (scope="session" runs check_state once), no argument
        autouse = any(
            isinstance(d, ast.Call)
            and not d.args
            and len(d.keywords) == 1
            and d.keywords[0].arg == "autouse"
            and isinstance(d.keywords[0].value, ast.Constant)
            and d.keywords[0].value.value is True
            for d in node.decorator_list
        )
        yields = [i for i, s in enumerate(node.body) if isinstance(s, ast.Expr) and isinstance(s.value, ast.Yield)]
        calls = [
            (i, s.value.func.attr)
            for i, s in enumerate(node.body)
            if isinstance(s, ast.Expr)
            and isinstance(s.value, ast.Call)
            and isinstance(s.value.func, ast.Attribute)
            and isinstance(s.value.func.value, ast.Name)
            and s.value.func.value.id == "netguard"
        ]
        if not autouse or len(yields) != 1:
            continue
        before = [name for i, name in calls if i < yields[0]]
        after = [name for i, name in calls if i > yields[0]]
        if before != ["install"]:
            found.append("install is not the only guard call before the yield")
        if after != ["check_state"]:
            found.append("check_state is not the only guard call after the yield")
        return found
    return ["no autouse fixture with one yield"]


CONFTEST = Path(__file__).parent / "conftest.py"


def test_the_root_conftest_installs_before_and_checks_after_the_yield() -> None:
    assert guard_fixture_problems(CONFTEST.read_text()) == []


@pytest.mark.parametrize(
    "mutation",
    [
        ("autouse=True", "autouse=False"),
        ("autouse=True", ""),
        ("autouse=True", 'scope="session", autouse=True'),
        ("autouse=True", 'autouse=True, scope="session"'),
        ("autouse=True", 'autouse=True, scope="module"'),
        ("autouse=True", 'scope="module", autouse=True'),
        ("autouse=True", "autouse=True, params=[1]"),
        ("autouse=True", "True, autouse=True"),
        ("    netguard.install()\n    yield", "    yield"),
        ("    netguard.check_state()", "    pass"),
        ("    netguard.install()\n    yield\n", "    yield\n    netguard.install()\n"),
    ],
)
def test_the_conftest_pin_null_control_each_plant_is_found(mutation: tuple[str, str]) -> None:
    text = CONFTEST.read_text()
    old, new = mutation
    assert old in text
    assert guard_fixture_problems(text.replace(old, new, 1)) != []


def test_check_state_switched_off_is_reported_and_repaired() -> None:
    netguard._ENABLED[0] = False
    with pytest.raises(AssertionError, match="switched off"):
        netguard.check_state()
    assert netguard._ENABLED[0] is True
    assert netguard.ORIGINALS == netguard._PRISTINE
    assert all(netguard.ORIGINALS[n] is netguard._PRISTINE[n] for n in netguard.GUARDED)
    with pytest.raises(NetworkBlocked):
        call_connect()


def test_check_state_repairs_a_changed_original_without_help() -> None:
    netguard.ORIGINALS["getaddrinfo"] = lambda *a, **k: None
    with pytest.raises(AssertionError, match="ORIGINALS changed"):
        netguard.check_state()
    assert netguard.ORIGINALS["getaddrinfo"] is netguard._PRISTINE["getaddrinfo"]
    netguard.check_state()


# private addresses too: the lock has no way to free one
OUTSIDE = ["126.255.255.255", "128.0.0.0", "128.0.0.1", "0.0.0.0", "255.255.255.255", "10.0.0.5", "192.168.0.9"]  # noqa: S104


@pytest.mark.parametrize("host", OUTSIDE)
def test_the_loopback_range_is_exactly_127_slash_8(host: str) -> None:
    with pytest.raises(NetworkBlocked):
        socket.gethostbyname(host)
    address = (host, 80)
    assert netguard._addr_ok(address) is False
    with _tcp() as tcp, _udp() as udp:
        forms: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = [
            ("socket.connect", (tcp, address), {}),
            ("socket.connect_ex", (tcp, address), {}),
            ("create_connection", (address,), {}),
            ("socket.connect", (udp, address), {}),
            ("socket.sendto", (udp, b"x", address), {}),
            ("socket.sendto", (udp, b"x", 0, address), {}),
            ("socket.sendmsg", (udp, [b"x"], [], 0, address), {}),
            ("socket.sendmsg", (udp, [b"x"]), {"address": address}),
        ]
        for name, args, kwargs in forms:  # the question of the lock only: nothing is called that could send
            with pytest.raises(NetworkBlocked):
                netguard._check(name, args, kwargs)


@pytest.mark.parametrize("host", ["127.0.0.0", "127.0.0.1", "127.255.255.255"])
def test_the_loopback_range_edges_are_inside(host: str) -> None:
    assert socket.gethostbyname(host) == host


class UdpSink:
    def __init__(self) -> None:
        self.sock = _udp()
        self.sock.bind(("127.0.0.1", 0))
        self.addr = ("127.0.0.1", self.sock.getsockname()[1])

    def close(self) -> None:
        self.sock.close()


@pytest.fixture
def sink() -> Iterator[UdpSink]:
    s = UdpSink()
    yield s
    s.close()


def test_every_call_form_lets_loopback_through(sink: UdpSink) -> None:
    udp = _udp()
    tcp = _tcp()
    try:
        # forms the real function accepts: the datagram really arrives
        udp.sendto(b"a", sink.addr)
        udp.sendto(b"b", 0, sink.addr)
        udp.sendmsg([b"c"], [], 0, sink.addr)
        sink.sock.settimeout(2)
        assert [sink.sock.recv(8) for _ in range(3)] == [b"a", b"b", b"c"]
        # keyword forms: the guard passes them (the C functions then refuse keywords on their own)
        _passes_the_guard(lambda: udp.sendto(b"x", address=sink.addr))
        _passes_the_guard(lambda: udp.sendmsg([b"x"], address=sink.addr))
        _passes_the_guard(lambda: tcp.connect_ex(("127.0.0.1", 9)))
        _passes_the_guard(lambda: socket.create_connection(address=("127.0.0.1", 9), timeout=1))
        _passes_the_guard(lambda: socket.getaddrinfo(host="127.0.0.1", port=80))
        _passes_the_guard(lambda: socket.gethostbyname(hostname="127.0.0.1"))
        _passes_the_guard(lambda: socket.gethostbyname_ex(hostname="127.0.0.1"))
        _passes_the_guard(lambda: socket.gethostbyaddr(ip_address="127.0.0.1"))
        _passes_the_guard(lambda: socket.getnameinfo(sockaddr=("127.0.0.1", 80), flags=0))
        _passes_the_guard(lambda: socket.getnameinfo(("127.0.0.1", 80), 0))
    finally:
        udp.close()
        tcp.close()


def test_sendmsg_without_an_address_follows_the_socket_family(sink: UdpSink) -> None:
    udp = _udp()
    pair = socket.socketpair()
    try:
        udp.connect(sink.addr)
        udp.sendmsg([b"z"])  # no address on an INET socket: allowed
        sink.sock.settimeout(2)
        assert sink.sock.recv(8) == b"z"
        with pytest.raises(NetworkBlocked):
            pair[0].sendmsg([b"z"])  # no address on a non-INET socket: blocked
    finally:
        udp.close()
        pair[0].close()
        pair[1].close()


def test_a_raw_connect_to_loopback_works() -> None:
    srv = RawServer()
    s = _tcp()
    try:
        s.settimeout(3)
        s.connect(("127.0.0.1", srv.port))
        s.sendall(b"ping")
        assert s.recv(10) == b"pong"
    finally:
        s.close()
        srv.close()


def test_create_connection_refuses_a_port_given_as_text() -> None:
    with pytest.raises(NetworkBlocked):
        socket.create_connection(("127.0.0.1", "80"), timeout=1)


def test_n9_a_future_file_under_live_is_scanned_and_only_the_exempt_one_is_not(tmp_path: Path) -> None:
    (tmp_path / "live").mkdir()
    for name in ("live/test_future.py", "live/helper.py", *N9_EXEMPT, "test_llm_new.py"):
        (tmp_path / name).write_text("")
    found = {p.relative_to(tmp_path).as_posix() for p in _new_test_files(tmp_path)}
    assert found == {"live/test_future.py", "live/helper.py", "test_llm_new.py"}


@pytest.mark.parametrize(
    "host",
    [
        "127.1",
        "127.0.1",
        "0177.0.0.1",
        "0127.0.0.1",
        "127.000.000.001",
        "0x7f.0.0.1",
        "0x7f000001",
        "2130706433",
        "127.0.0.1\n",
        " 127.0.0.1",
        "127.0.0.1 ",
        "\t127.0.0.1",
        "127.0.0.1\x00",
        "\uff11\uff12\uff17.0.0.1",
        "127.0.0.1.",
        "+127.0.0.1",
    ],
)
def test_a_host_that_is_not_the_canonical_dotted_quad_is_blocked(host: str) -> None:
    for call in (
        lambda: socket.gethostbyname(host),
        lambda: socket.getaddrinfo(host, 80),
        lambda: socket.create_connection((host, 80), timeout=1),
    ):
        with pytest.raises(NetworkBlocked):
            call()
