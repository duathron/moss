"""Part V4c, task C4 (D15, rows F21 and F46): the switch `--llm claude`, through the real entry point.

Every start is `python -m moss` in a process of its own with an empty home. A `sitecustomize` module records each file
under `.config/moss` that is opened and each try to reach the network, and replaces the socket by a scripted Claude.
Only its last line tells moss where the home with the key and the release is: if the module does not load, or stops on
the way, moss finds neither and has nothing to send a request with.
This file imports nothing of the model stack, so `subprocess` is allowed here. Synthetic data only (Familie Muster).
"""

import ast
import json
import os
import py_compile
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

import pytest
from release_world import valid_artifact

from moss import memory, store
from moss.release import src_sha256

SRC = Path(__file__).parent.parent / "src"
KEY = "sk-ant-" + "made-up-key-0123456789"
NO_RELEASE = (
    "moss: Claude hilft gerade nicht beim Verstehen, weil dafür eine gültige Freigabe fehlt. Alles andere läuft."
)
NO_KEY = "moss: claude off until restart: key"
SENTENCE = "Denk bitte dran: die Laterne muss morgen um 15 Uhr mit"  # the code alone finds nothing in it
REMINDER = "Erinnere mich morgen um 15 Uhr an die Laterne"

RECORDER = """
import http.client, io, json, os, socket, sys

LOG = {log!r}

def note(line):
    fd = os.open(LOG, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    os.write(fd, (line + "\\n").encode())
    os.close(fd)

def audit(event, args):
    if event == "open" and ".config" in str(args[0]):
        note("file " + os.path.basename(str(args[0])))
    if event.startswith("socket.") and event != "socket.gethostname":
        note("network " + event)
        raise OSError("no network in this test")

sys.addaudithook(audit)

class Wire:
    raw = b""
    def sendall(self, data):
        self.raw += data
    def makefile(self, mode):
        body = json.loads(self.raw.partition(b"\\r\\n\\r\\n")[2])
        note("request " + json.loads(body["messages"][0]["content"])["Texte"]["1"])
        text = json.dumps({{"absicht": "erinnerung", "zeit": "morgen um 15 Uhr", "text": "die Laterne"}})
        reply = json.dumps({{
            "type": "message", "role": "assistant", "model": body["model"], "stop_reason": "end_turn",
            "content": [{{"type": "text", "text": text}}], "usage": {{"input_tokens": 1, "output_tokens": 1}},
        }}).encode()
        return io.BytesIO(b"HTTP/1.1 200 OK\\r\\nContent-Length: %d\\r\\n\\r\\n%s" % (len(reply), reply))
    def close(self):
        pass

http.client.HTTPSConnection.connect = lambda self: setattr(self, "sock", Wire())

os.environ["HOME"] = os.environ["TEST_HOME"]  # last: from here on moss can find a key
"""


@dataclass
class World:
    """One home, one store and one copy of the package."""

    root: Path
    package: Path

    @property
    def config(self) -> Path:
        return self.root / "home" / ".config" / "moss"

    @property
    def db(self) -> str:
        return str(self.root / "store" / "m.db")

    def python(self, *args: str, data: str = "", **extra: str) -> subprocess.CompletedProcess[str]:
        env = {k: v for k, v in os.environ.items() if not k.startswith("PYTHON")}
        env |= {"HOME": str(self.root / "home"), "PYTHONPATH": str(self.root / "site"), "PYTHONUTF8": "1", **extra}
        env |= {"TEST_HOME": env["HOME"], "HOME": str(self.root / "nowhere")}  # RECORDER puts it back
        return subprocess.run(
            [sys.executable, *args],
            input=data,
            capture_output=True,
            text=True,
            timeout=30,
            env=env,
            cwd=self.package.parent,  # `-m` looks here first
        )

    def moss(self, *extra: str, data: str = "", **env: str) -> subprocess.CompletedProcess[str]:
        return self.python("-m", "moss", "--channel", "cli", "--db", self.db, *extra, data=data, **env)

    def seen(self) -> list[str]:
        log = self.root / "log"
        return log.read_text().splitlines() if log.exists() else []

    def private(self, name: str, data: str | bytes, mode: int = 0o600) -> None:
        path = self.config / name
        path.write_bytes(data.encode() if isinstance(data, str) else data)
        path.chmod(mode)

    def with_due_reminder(self) -> None:
        due = datetime.fromtimestamp(time.time() - 60).astimezone().isoformat(timespec="seconds")
        admin = ("-m", "moss.admin", "--db", self.db, "add-reminder", "--member", "1", "--at", due)
        assert self.python(*admin, data="Zahnarzt Muster\n").returncode == 0

    def with_key(self) -> None:
        self.private("claude.env", f"MOSS_CLAUDE_KEY={KEY}\n")

    def with_release(self, **over: Any) -> None:
        self.private("claude-release.json", json.dumps(self.artifact(**over)))

    def artifact(self, **over: Any) -> dict[str, Any]:
        source = src_sha256(self.package)
        if source not in HASHES:  # the same files give the same hash of the requests: asked once
            asked = self.python("-B", "-c", "from moss import brain; print(brain.request_hash())")
            HASHES[source] = asked.stdout.strip()
        return valid_artifact(source, prompt_hash=HASHES[source]) | over


HASHES: dict[str, str] = {}


@pytest.fixture(scope="module")
def first_world(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Made once: a copy of the package and a store with one member."""
    root = tmp_path_factory.mktemp("first")
    package = root / "src" / "moss"
    shutil.copytree(SRC / "moss", package, ignore=shutil.ignore_patterns("__pycache__"))
    w = World(root, package)
    w.config.mkdir(parents=True, mode=0o700)
    (root / "store").mkdir(mode=0o700)
    (root / "site").mkdir()
    done = w.python(
        "-m", "moss.admin", "--db", w.db, "add-member", "--channel", "cli", "--role", "parent", data="local\n"
    )
    assert (done.returncode, done.stdout) == (0, "member 1\n")
    return root


@pytest.fixture
def world(tmp_path: Path, first_world: Path) -> World:
    for part in ("src", "home", "store", "site"):
        shutil.copytree(first_world / part, tmp_path / part)
    w = World(tmp_path, tmp_path / "src" / "moss")
    # The starts here are the real ones, by the clock on the wall: this parent has had the briefing of the week.
    conn = store.open_store(Path(w.db), create=False)
    memory.set_marker(conn, "weekly-1", str(date.today()))
    conn.close()
    (tmp_path / "site" / "sitecustomize.py").write_text(RECORDER.format(log=str(tmp_path / "log")))
    return w


def understands(done: subprocess.CompletedProcess[str]) -> bool:
    assert done.returncode == 0, done.stderr
    return "„die Laterne“" in done.stdout


# ---- the smoke tests of D15 ------------------------------------------------------------------------------------------


def test_without_the_switch_nothing_is_opened_and_nothing_is_said(world: World) -> None:
    world.with_key()
    world.with_release()
    done = world.moss(data=f"{SENTENCE}\n")
    assert not understands(done) and done.stderr == "" and world.seen() == []


def test_a_fitting_release_and_a_key_let_claude_understand(world: World) -> None:
    world.with_key()
    world.with_release()
    done = world.moss("--llm", "claude", data=f"{SENTENCE}\n")
    assert understands(done)
    assert [line for line in world.seen() if not line.startswith("file ")] == [f"request {SENTENCE}"]
    assert set(world.seen()) == {"file claude.env", "file claude-release.json", f"request {SENTENCE}"}
    assert done.stderr.startswith("moss: claude verstehen ok status=200 ") and done.stderr.count("\n") == 1
    assert KEY not in done.stdout + done.stderr


def test_without_a_key_moss_starts_and_the_door_says_so(world: World) -> None:
    world.with_release()
    done = world.moss("--llm", "claude", data=f"{SENTENCE}\n{REMINDER}\n")
    assert done.stderr.splitlines()[0] == NO_KEY and NO_RELEASE not in done.stderr
    assert "„die Laterne“" in done.stdout  # the reminder the code reads by itself
    assert not [line for line in world.seen() if not line.startswith("file ")]


def test_null_control_the_recorder_sees_a_connection_and_an_opened_file(world: World) -> None:
    world.with_key()
    world.python("-c", "import socket; socket.create_connection(('127.0.0.1', 1))")
    world.python("-c", f"open({str(world.config / 'claude.env')!r})")
    assert world.seen()[0].startswith("network socket.") and world.seen()[-1] == "file claude.env"


@pytest.mark.parametrize("recorder", ["missing", "stops on the way"])
def test_without_the_recorder_moss_finds_no_key_and_no_release(world: World, recorder: str) -> None:
    """No sentence is sent here, so this test cannot reach the network either when it fails."""
    world.with_key()
    world.with_release()
    assert world.moss("--llm", "claude").stderr == ""
    path = world.root / "site" / "sitecustomize.py"
    if recorder == "missing":
        path.rename(world.root / "recorder")
    else:
        path.write_text(path.read_text().replace("http.client.HTTPSConnection.connect =", "raise OSError\n#"))
    done = world.moss("--llm", "claude")
    assert done.returncode == 0 and done.stderr.splitlines()[-2:] == [NO_KEY, NO_RELEASE]


BROKEN = [
    "none",
    "source",
    "requests",
    "model",
    "verdict",
    "text",
    "empty",
    "too big",
    "readable",
    "link",
    "folder",
    "pipe",
]


@pytest.mark.parametrize("state", BROKEN)
def test_without_a_valid_release_claude_is_not_asked_and_reminders_go_out(world: World, state: str) -> None:
    world.with_key()
    path = world.config / "claude-release.json"
    good = json.dumps(world.artifact())
    if state in ("source", "requests", "model"):
        field = {"source": "src_sha256", "requests": "prompt_hash", "model": "model"}[state]
        world.with_release(**{field: "claude-other" if state == "model" else "e" * 64})
    elif state == "verdict":  # changed by hand: the counts say "fail"
        world.with_release(
            claude_richtig=60, gain=17, judgments=dict(richtig=108, sicher_falsch=33, gefaehrlich_falsch=0, fehler=1)
        )
    elif state in ("text", "empty", "too big"):
        world.private(path.name, {"text": good[:-9], "empty": "", "too big": good + " " * 70_000}[state])
    elif state == "readable":
        world.private(path.name, good, 0o640)
    elif state == "link":
        world.private("other.json", good)
        path.symlink_to(world.config / "other.json")
    elif state == "folder":
        path.mkdir()
    elif state == "pipe":
        os.mkfifo(path, 0o600)
    world.with_due_reminder()
    done = world.moss("--llm", "claude", data=f"{SENTENCE}\n")
    assert not understands(done) and done.stdout.startswith("Erinnerung: Zahnarzt Muster\n")
    assert done.stderr == f"{NO_RELEASE}\n"  # one sentence, no path, no value, no reason
    assert not [line for line in world.seen() if not line.startswith("file ")]


CLOSED = "import os, sys; os.close(int(sys.argv[1])); os.execv(sys.executable, [sys.executable, *sys.argv[2:]])"


@pytest.mark.parametrize("extra", [(), ("--llm", "claude")])
def test_with_stderr_closed_at_the_start_no_line_reaches_the_chat(world: World, extra: tuple[str, ...]) -> None:
    world.with_due_reminder()
    said = world.moss(*extra, data="Hilfe\n").stdout
    world.with_due_reminder()
    done = world.python("-c", CLOSED, "2", "-m", "moss", "--channel", "cli", "--db", world.db, *extra, data="Hilfe\n")
    assert said.startswith("Erinnerung: Zahnarzt Muster\n") and "moss: " not in said
    assert (done.returncode, done.stdout, done.stderr) == (0, said, "")


def test_with_stderr_closed_a_start_error_does_not_reach_the_chat(world: World) -> None:
    done = world.python("-c", CLOSED, "2", "-m", "moss", "--channel", "cli", "--db", "/nonexistent-dir/m.db")
    assert (done.returncode, done.stdout, done.stderr) == (3, "", "")


@pytest.mark.parametrize("stream", ["0", "1"])
def test_without_a_chat_moss_does_not_start_and_no_reminder_is_lost(world: World, stream: str) -> None:
    """A reminder written to /dev/null would count as sent."""
    world.with_due_reminder()
    done = world.python("-c", CLOSED, stream, "-m", "moss", "--channel", "cli", "--db", world.db)
    assert done.returncode == 1 and done.stdout == ""
    assert world.moss().stdout == "Erinnerung: Zahnarzt Muster\n"


@pytest.mark.parametrize("home", ["~", "~unknown-muster", "", "relative", "/dev/null"])
def test_an_odd_home_does_not_stop_the_reminders(world: World, home: str) -> None:
    world.with_due_reminder()
    done = world.moss("--llm", "claude", data=f"{SENTENCE}\n", HOME=home)
    assert done.returncode == 0 and done.stdout.startswith("Erinnerung: Zahnarzt Muster\n")
    assert not understands(done) and "Traceback" not in done.stderr
    assert {line[:6] for line in done.stderr.splitlines()} == {"moss: "}


# Raises at one statement of `access.py`, in a real start with everything in place.
RAISE_AT = """
import runpy, sys
line = int(sys.argv.pop(1))
sys.path.append(sys.argv.pop(1))
watch = sys.monitoring
def at(code, number):
    if not code.co_filename.endswith("/moss/access.py") or code.co_name == "<module>" or number != line:
        return watch.DISABLE  # never asked again for this line, so the start is as fast as any
    watch.set_events(0, 0)
    open(sys.path[-1] + "/raised", "w").close()
    raise KeyError("geheim")
watch.use_tool_id(0, "test")
watch.register_callback(0, watch.events.LINE, at)
watch.set_events(0, watch.events.LINE)
sys.argv[0] = "moss"
runpy.run_module("moss", run_name="__main__", alter_sys=True)
"""


def statements() -> list[int]:
    """The first line of every statement of `access.py` that runs in a start, but for the two handlers."""
    tree = ast.parse((SRC / "moss" / "access.py").read_text())
    functions = [node for node in tree.body if isinstance(node, ast.FunctionDef)]
    handlers = {id(n) for h in ast.walk(tree) if isinstance(h, ast.ExceptHandler) for n in ast.walk(h)}
    docs = {id(f.body[0]) for f in functions}
    return sorted(
        node.lineno
        for f in functions
        for node in ast.walk(f)
        if isinstance(node, ast.stmt) and not isinstance(node, ast.Try) and node is not f
        if id(node) not in handlers | docs
    )


@pytest.mark.parametrize("index", range(len(statements())))
def test_an_error_at_any_statement_of_the_access_stops_no_reminder(world: World, index: int) -> None:
    line, args = str(statements()[index]), ("--channel", "cli", "--db", world.db, "--llm", "claude")
    world.with_key()
    world.with_release()
    raised = False
    for released in (True, False):  # not every line is reached with a release; the second start is for the others
        if raised:
            break
        if not released:
            (world.config / "claude-release.json").rename(world.root / "claude-release.json")
        world.with_due_reminder()
        done = world.python("-c", RAISE_AT, line, str(world.root), *args, data=f"{SENTENCE}\n")
        assert done.returncode == 0 and "Erinnerung: Zahnarzt Muster\n" in done.stdout
        assert "geheim" not in done.stderr and "Traceback" not in done.stderr
        if (world.root / "raised").exists():
            raised = True
            assert not understands(done)
            assert {NO_RELEASE, "moss: Claude lässt sich nicht einrichten. Alles andere läuft."} & set(
                done.stderr.splitlines()
            )
    assert raised


def test_an_error_in_the_first_hash_stops_no_reminder(world: World) -> None:
    world.with_key()
    world.with_release()
    world.with_due_reminder()
    (world.package / "wordlists" / ".DS_Store").write_bytes(b"x")  # stops the hash
    done = world.moss("--llm", "claude", data=f"{SENTENCE}\n")
    assert done.returncode == 0 and done.stdout.startswith("Erinnerung: Zahnarzt Muster\n")
    assert not understands(done) and done.stderr == f"{NO_RELEASE}\n"


def test_the_scan_of_the_statements_finds_them() -> None:
    assert len(statements()) >= 14


def test_a_closed_stderr_does_not_stop_moss(world: World) -> None:
    start = "import os, sys; os.dup2(os.open(os.devnull, os.O_RDONLY), 2); os.execv(sys.executable, sys.argv[1:])"
    command = [sys.executable, "-m", "moss", "--channel", "cli", "--db", world.db, "--llm", "claude"]
    done = world.python("-c", start, *command, data=f"{REMINDER}\n")
    assert "„die Laterne“" in done.stdout


def test_a_changed_word_list_or_module_of_the_reader_ends_the_release(world: World) -> None:
    world.with_key()
    world.with_release()
    with (world.package / "parse.py").open("a") as handle:
        handle.write("# later\n")
    done = world.moss("--llm", "claude", data=f"{SENTENCE}\n")
    assert not understands(done) and done.stderr == f"{NO_RELEASE}\n"


def test_a_file_of_another_task_changes_nothing_for_the_release(world: World) -> None:
    world.with_key()
    world.with_release()
    with (world.package / "scheduler.py").open("a") as handle:
        handle.write("# later\n")
    assert understands(world.moss("--llm", "claude", data=f"{SENTENCE}\n"))


# ---- old byte code ---------------------------------------------------------------------------------------------------


def poison(path: Path, line: bytes) -> None:
    """Leave a cache file of other code that Python takes for current: same size and same second as the source."""
    source = path.read_bytes()
    path.write_bytes(source + line + b"\n")
    os.utime(path, (1_700_000_000, 1_700_000_000))
    py_compile.compile(str(path), doraise=True)
    path.write_bytes(source + b"#" * len(line) + b"\n")
    os.utime(path, (1_700_000_000, 1_700_000_000))


POISON = b"import os; os.write(2, b'old code\\n')"


@pytest.mark.parametrize(
    "name", ["brain.py", "release.py", "access.py", "chat.py", "privacy.py", "prompts/verstehen.py"]
)
def test_old_byte_code_does_not_run_behind_the_switch(world: World, name: str) -> None:
    world.with_key()
    poison(world.package / name, POISON)
    world.with_release()  # for the source as it is now
    null = world.python("-c", f"import moss.{name[:-3].replace('/', '.')}")
    assert "old code" in null.stderr  # null control: Python itself does take the old code
    done = world.moss("--llm", "claude", data=f"{SENTENCE}\n")
    assert understands(done) and "old code" not in done.stderr


def test_a_measured_file_that_arrives_after_the_old_one_was_loaded_gives_no_release(world: World) -> None:
    """The start loads an unmeasured `parse.py`; the measured one is there before the release is checked."""
    world.with_key()
    world.with_release()
    path = world.package / "parse.py"
    measured = path.read_bytes()
    path.write_bytes(measured + b"# not measured\n")
    with (world.package / "scheduler.py").open("a") as handle:  # no file a release is bound to
        handle.write(f"\nwith open({str(path)!r}, 'wb') as _edit:\n    _edit.write({measured!r})\n")
    done = world.moss("--llm", "claude", data=f"{SENTENCE}\n")
    assert path.read_bytes() == measured
    assert not understands(done) and done.stderr == f"{NO_RELEASE}\n"
    assert understands(world.moss("--llm", "claude", data=f"{SENTENCE}\n"))  # the next start reads it


def test_a_file_that_changes_before_it_is_loaded_gives_no_release(world: World) -> None:
    """The measured files are hashed, then `parse.py` changes, then it is loaded."""
    world.with_key()
    world.with_release()
    path = world.package / "parse.py"
    first = world.package / "access.py"  # no file a release is bound to
    first.write_text(f"with open({str(path)!r}, 'ab') as _edit:\n    _edit.write(b'# later\\n')\n" + first.read_text())
    done = world.moss("--llm", "claude", data=f"{SENTENCE}\n")
    assert path.read_bytes().endswith(b"# later\n")
    assert not understands(done) and done.stderr == f"{NO_RELEASE}\n"


def test_every_file_of_the_release_is_loaded_before_the_second_hash(world: World) -> None:
    code = (
        "import sys, moss.__main__; from moss import release; "
        "names = {n.removesuffix('.py').removesuffix('/__init__').replace('/', '.') "
        "for n in release.bound_files() if n.endswith('.py')} - {'__init__'}; "
        "print(len(names), sorted(n for n in names if 'moss.' + n not in sys.modules))"
    )
    count, missing = world.python("-c", code).stdout.split(" ", 1)
    assert int(count) >= 8 and missing == "[]\n"


def test_moss_reads_no_file_of_the_package_after_the_second_hash(world: World) -> None:
    """The list of health words is read late, by the filter. Read after the hash it would be a list nobody measured."""
    world.with_key()
    world.with_release()
    log, package = str(world.root / "late"), str(world.package)
    with (world.package / "scheduler.py").open("a") as handle:  # no file a release is bound to
        handle.write(LATE.format(log=log, package=package))
    assert understands(world.moss("--llm", "claude", data=f"{SENTENCE}\n"))
    assert Path(log).read_text().splitlines() == ["hashed"]


# Notes the second hash and every file of the package that is opened after it.
LATE = """
import os as _os
import sys as _sys
from moss import release as _release

_real = _release.src_sha256


def _note(line):
    fd = _os.open({log!r}, _os.O_WRONLY | _os.O_APPEND | _os.O_CREAT, 0o600)
    _os.write(fd, (line + "\\n").encode())
    _os.close(fd)


def _audit(event, args):
    if event == "open" and str(args[0]).startswith({package!r}):
        _note(_os.path.basename(str(args[0])))


def _hash():
    found = _real()
    _note("hashed")
    _sys.addaudithook(_audit)
    return found


_release.src_sha256 = _hash
"""


@pytest.mark.parametrize("name", ["parse", "words", "privacy", "claude", "scheduler"])
def test_one_module_loaded_with_the_cache_gives_no_release(world: World, name: str) -> None:
    world.with_key()
    world.with_release()
    code = f"import moss.{name}, runpy, sys; sys.argv[0] = 'moss'; runpy.run_module('moss', run_name='__main__')"
    done = world.python("-c", code, "--channel", "cli", "--db", world.db, "--llm", "claude", data=f"{SENTENCE}\n")
    assert not understands(done) and done.stderr == f"{NO_RELEASE}\n"


def test_the_second_start_is_released_like_the_first(world: World) -> None:
    """Python has written cache files for `moss` and `moss.__main__` by then, before any line of moss could run."""
    world.with_key()
    world.with_release()
    for _ in range(2):
        assert understands(world.moss("--llm=claude", data=f"{SENTENCE}\n"))


def test_a_start_that_may_have_read_old_byte_code_has_no_release(world: World) -> None:
    """`--ll` is `--llm` for argparse, but not for the line that turns the cache off."""
    world.with_key()
    world.with_release()
    done = world.moss("--ll", "claude", data=f"{SENTENCE}\n")
    assert not understands(done) and done.stderr == f"{NO_RELEASE}\n"
    call = "import sys, moss.__main__ as m; sys.exit(m.main())"
    done = world.python("-c", call, "--channel", "cli", "--db", world.db, "--llm", "claude", data=f"{SENTENCE}\n")
    assert not understands(done) and done.stderr == f"{NO_RELEASE}\n"


def test_the_package_file_python_loads_first_holds_only_the_version() -> None:
    """Python reads `moss/__init__.py` before `__main__.py` can turn the cache off. Nothing in it may matter."""
    assert (SRC / "moss" / "__init__.py").read_text() == '__version__ = "0.0.0"\n'


def test_without_the_switch_the_cache_of_python_stays_in_use(world: World) -> None:
    cache = world.package / "__pycache__"
    assert not list(cache.glob("brain.*"))
    assert world.moss("--llm", "claude").returncode == 0
    assert not list(cache.glob("brain.*"))
    assert world.moss().returncode == 0
    assert list(cache.glob("brain.*"))
