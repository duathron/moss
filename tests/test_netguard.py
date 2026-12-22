"""The network guard of the test suite (plan rows N1-N9): a test cannot reach a network by accident."""

import ast
import socket
import threading
from collections.abc import Callable, Iterator
from pathlib import Path

import netguard
import pytest
from netguard import NetworkBlocked

from moss.llm import LlmConfigError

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
    "getnameinfo": lambda: socket.getnameinfo(("8.8.8.8", 53), 0),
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
        "getnameinfo": "getnameinfo",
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


# N9: the new test files themselves cannot reach around the guard


# Exempt, with the reason: the container test of an older part starts docker through subprocess on purpose; it never
# reaches an LLM host. Every other file under tests/live (a future one too) is scanned.
N9_EXEMPT = ("live/test_container_live.py",)

_STACK = ("moss.llm", "moss.claude", "moss.brain", "moss.visible", "llm_world", "tests.llm_world")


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
    assert "test_container_live.py" not in names
    assert all((Path(__file__).parent / name).is_file() for name in N9_EXEMPT)
    offenders = [b for p in files for b in reach_around(p)]
    assert offenders == []


def test_s9_the_import_graph_adds_files_without_a_plan_change() -> None:
    here = Path(__file__).parent
    names = {p.name for p in _new_test_files()}
    assert {"test_visible.py", "llm_world.py", "test_claude.py"} <= names
    assert "test_smoke.py" not in names
    assert all((here / name).is_file() for name in N9_EXEMPT)


@pytest.mark.parametrize(
    ("src", "found"),
    [
        ("import moss.visible\n", True),
        ("from moss.visible import is_visible\n", True),
        ("from moss import visible\n", True),
        ("from moss import brain as b\n", True),
        ("import moss.llm\n", True),
        ("from llm_world import FakeClock\n", True),
        ("from tests.llm_world import FakeClock\n", True),
        ("from moss import llm\n", True),
        ("from . import llm_world\n", True),
        ("from .llm_world import FakeClock\n", True),
        ("from . import brain\n", True),
        ("import importlib\nimportlib.import_module('moss.brain')\n", True),
        ("from importlib import import_module\nimport_module('moss.llm')\n", True),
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
        "from moss import llm\nimport ctypes\n",
        "import importlib\nimportlib.import_module('moss.brain')\nimport subprocess\n",
        "__import__('moss.llm')\nimport subprocess\n",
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


def test_s9_null_control_a_new_file_under_live_is_scanned_whatever_it_imports(tmp_path: Path) -> None:
    (tmp_path / "live").mkdir()
    for name in ("test_zz.py", "conftest.py", "test_container_live.py"):
        (tmp_path / "live" / name).write_text("import subprocess\n")
    files = _new_test_files(tmp_path)
    assert [p.name for p in files] == ["conftest.py", "test_zz.py"]  # only the exempt file is left out
    assert len([b for p in files for b in reach_around(p)]) == 2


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
    assert imports_any("import moss.llm\nfrom . import chat\n", ("moss.brain",)) is False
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
    ],
)
def test_n9_null_control_each_plant_is_found(plant: str) -> None:
    assert reach_around(Path("plant.py"), plant) != []


# ---- the guard works in every test without a local install (root conftest wiring), and its arms are pinned


def _passes_the_guard(call: Callable[[], object]) -> None:
    """The guard lets the call through; whatever the real function does afterwards (OSError, TypeError) is fine."""
    try:
        call()
    except NetworkBlocked:
        pytest.fail("the guard blocked a loopback call")
    except Exception:  # noqa: S110 - the original function failed on its own, after the guard
        pass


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


def test_check_state_repairs_a_changed_original_and_a_leftover_allow_without_help() -> None:
    netguard.ORIGINALS["getaddrinfo"] = lambda *a, **k: None
    netguard._ALLOWED.append("10.0.0.9")
    with pytest.raises(AssertionError, match="ORIGINALS changed.*allow"):
        netguard.check_state()
    assert netguard.ORIGINALS["getaddrinfo"] is netguard._PRISTINE["getaddrinfo"]
    assert netguard._ALLOWED == []
    netguard.check_state()


def test_allow_closes_the_address_again_after_an_exception_in_the_block() -> None:
    with pytest.raises(RuntimeError), netguard.allow(("10.0.0.5", 11434)):
        raise RuntimeError("boom")
    assert netguard._ALLOWED == []
    s = _tcp()
    try:
        with pytest.raises(NetworkBlocked):
            s.connect(("10.0.0.5", 11434))
    finally:
        s.close()


@pytest.mark.parametrize("host", ["126.255.255.255", "128.0.0.0", "128.0.0.1", "0.0.0.0", "255.255.255.255"])  # noqa: S104
def test_the_loopback_range_is_exactly_127_slash_8(host: str) -> None:
    with pytest.raises(NetworkBlocked):
        socket.gethostbyname(host)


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
