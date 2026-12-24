"""Part V14, task 0: moss runs without anybody watching. A crash prints no text of the family, a file says that moss
works, and a stop by the system is a normal end.

Signals go only to a child that the test has started itself.
"""

import io
import logging
import re
import runpy
import signal as signals
import sqlite3
import stat
import sys
import threading
import time
from collections.abc import Callable, Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from signal_world import JONAS, MIKA, Bridge, text
from test_agenda import at
from test_signal import home as home  # a fixture
from test_signal import listen
from test_signal_chat import SENTENCE, Chat, J, M
from test_signal_chat import chat as chat  # a fixture
from test_signal_failures import minutes, poll
from test_smoke import enrolled, run_admin, start_code
from test_week_replay import SCRIPT

from moss import __main__ as entry
from moss import alive, auth, confirm, notify, receipt, state, store
from moss.app import run
from moss.auth import member_for
from moss.channel import Inbound, Outbound, Sender
from moss.channels.signal import BridgeError, SignalChannel

WORD = "Quastenflosser"

# ---- a crash -----------------------------------------------------------------------------------------------------

BOOM = f"""
import runpy, sys, threading
class Odd:
    def __del__(self):
        boom()
def boom(*a, **k):
    text = "{WORD}"
    try:
        raise ValueError(text)
    except ValueError as cause:
        error = KeyError(text, {{text: text}})
        error.add_note(text)
        raise error from cause
def in_a_thread(*a, **k):
    one = threading.Thread(target=boom, name="{WORD}")
    one.start()
    one.join()
    return 0
def while_cleaning_up(*a, **k):
    Odd()
    return 0
"""
RUN = "\nsys.argv = [{module!r}, *sys.argv[1:]]\nrunpy.run_module({module!r}, run_name='__main__', alter_sys=True)\n"


def child(patch: str, module: str, *args: str) -> tuple[int, str]:
    """The exit code and everything it has written."""
    with start_code(BOOM + patch + RUN.format(module=module), *args) as moss:
        out, err = moss.communicate(timeout=30)
    assert WORD.encode() not in out
    return moss.returncode, err.decode()


@pytest.mark.parametrize(
    ("patch", "module", "args", "code"),
    [
        ("import moss.app\nmoss.app.run = boom", "moss", ("--channel", "cli"), 1),
        ("import moss.app\nmoss.app.run = in_a_thread", "moss", ("--channel", "cli"), 0),
        ("import moss.app\nmoss.app.run = while_cleaning_up", "moss", ("--channel", "cli"), 0),
        ("import moss.channels.cli as c\nc.CliChannel.receive = boom", "moss", ("--channel", "cli"), 1),
        ("import moss.store\nmoss.store.open_store = boom", "moss.calendar", ("--show",), 1),
        ("import moss.store\nmoss.store._check_dir = boom", "moss.backup", ("swap", "--new", "x"), 1),
        ("import moss.store\nmoss.store.open_store = boom", "moss.admin", ("disable-member", "--id", "1"), 1),
    ],
)
def test_a_crash_says_only_its_kind_and_the_place(
    tmp_path: Path, patch: str, module: str, args: tuple[str, ...], code: int
) -> None:
    db = ("--db", enrolled(tmp_path))
    given = (*db, *args) if module == "moss.admin" else (*args, *db)
    ended, said = child(patch, module, *given)
    assert ended == code
    assert WORD not in said
    assert re.fullmatch(r"moss: Unerwarteter Fehler: KeyError \(<string>:[0-9]+ boom(?: < [^\n]+)?\)\n", said)


LOG = """
import logging
class Full:
    writes = 0
    def write(self, line):
        Full.writes += 1
        if Full.writes == 1:
            raise OSError(28, "No space left on device")
        return sys.__stderr__.write(line)
    def flush(self): pass
def log_line(*a, **k):
    try:
        boom()
    except KeyError:
        sys.stderr = Full()
        logging.getLogger("moss").warning("x")
    return 0
import moss.app
moss.app.run = log_line
"""
CTRL_C = """
import builtins
real = print
def stopped(*a, **k):
    builtins.print = real
    raise KeyboardInterrupt
def then_ctrl_c(*a, **k):
    builtins.print = stopped
    boom()
import moss.app
moss.app.run = then_ctrl_c
"""


@pytest.mark.parametrize(("patch", "code"), [(LOG, 0), (CTRL_C, 1)])
def test_what_goes_wrong_while_an_error_is_written_prints_no_text_either(tmp_path: Path, patch: str, code: int) -> None:
    """The disk is full for one line of the log; Ctrl-C comes while the line of the crash is written."""
    ended, said = child(patch, "moss", "--channel", "cli", "--db", enrolled(tmp_path))
    assert ended == code
    assert WORD not in said


def test_nothing_of_the_family_is_in_the_log_of_an_ordinary_week(
    chat: Chat, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, capfd: Any
) -> None:
    """The invented week, with a planted word in every text that is stored, and every fifth send fails."""
    caplog.set_level(logging.DEBUG)
    week = runpy.run_path(str(SCRIPT))
    real_put, real_send, count = week["Family"].put, week["Family"].send, iter(range(10**6))

    def planted(content: Any) -> Any:
        """Every free text in it, also in the steps of a plan."""
        for name in ("title", "text", "label", "item", "note"):
            if isinstance(value := getattr(content, name, None), str) and WORD not in value:
                object.__setattr__(content, name, f"{value} {WORD}")
        for step in getattr(content, "steps", ()):
            planted(step)
        return content

    def send(family: Any, msg: Any) -> None:
        if next(count) % 5 == 4:
            raise BridgeError(msg.text)
        real_send(family, msg)

    monkeypatch.setattr(week["Family"], "put", lambda self, content, *a, **k: real_put(self, planted(content), *a, **k))
    monkeypatch.setattr(week["Family"], "send", send)
    folder = tmp_path / "own"
    folder.mkdir(mode=0o700)
    sent = week["replay"](folder, is_dead=False)
    assert sum(WORD in message for _, _, message in sent) > 5

    class Typed:
        """The chat: what a parent types, among it a message whose answer fails."""

        def receive(self) -> Iterator[Inbound]:
            for line in (SENTENCE, "ja", "plane", "notiz 1:", "Fragen", "Vergiss", "Papiermüll jeden Mittwoch", "zeig"):
                yield Inbound(Sender("signal", MIKA), f"{line} {WORD}")

        def send(self, msg: Any) -> None:
            if next(count) % 3 == 0:
                raise BridgeError(msg.text)

    def broken() -> None:
        raise RuntimeError(WORD)

    known: dict[str, Any] = {"member_for": lambda who: member_for(chat.conn, who), "audit": lambda *_: None}
    assert run(Typed(), tick=lambda: None, interval=60, respond=chat.respond, **known) == 0
    assert run(Typed(), tick=broken, interval=0, respond=chat.respond, **known) == 6
    kinds = {record.name for record in caplog.records}
    assert {"moss.app", "moss.notify"} <= kinds  # the errors above are in it
    told = caplog.text + capfd.readouterr().err
    assert not [word for word in (WORD, "Zahnarzt", "Muster", "Fasching", "Katzenfutter") if word in told]


# ---- the file that says "moss works" -----------------------------------------------------------------------------


class Life:
    """The file beside a chat, with a clock for the time since the start."""

    def __init__(self, chat: Chat, path: Path) -> None:
        self.chat, self.path, self.seconds, self.is_connected = chat, path, 0.0, True
        self.round: Callable[[], None] = lambda: chat.tick()
        self.tick = alive.after(
            lambda: self.round(),
            chat.conn,
            lambda: self.is_connected,
            path,
            lambda: chat.clock,
            clock=lambda: self.seconds,
        )

    def writes(self) -> bool:
        """Is there a new sign after one more round?"""
        self.path.unlink(missing_ok=True)
        self.tick()
        return self.path.exists()


@pytest.fixture
def life(chat: Chat, tmp_path: Path) -> Life:
    made = Life(chat, tmp_path / "alive")
    made.seconds = 120
    return made


def test_the_file_holds_the_time_and_nothing_else(life: Life) -> None:
    life.path.write_text("alt, und viel länger")
    life.path.chmod(0o644)
    with life.path.open() as reader:  # whoever has begun to read gets the old one to its end
        life.tick()
        assert reader.read() == "alt, und viel länger"
    assert life.path.read_text() == f"{int(at('01-15 09:00').timestamp())}\n"
    assert stat.S_IMODE(life.path.stat().st_mode) == 0o600
    assert [p.name for p in life.path.parent.iterdir() if p.is_file()] == ["alive"]


def test_no_sign_in_the_first_two_minutes(life: Life) -> None:
    life.seconds = 119
    assert not life.writes()
    life.seconds = 120
    assert life.writes()


def test_no_sign_while_signal_is_gone(life: Life) -> None:
    life.is_connected = False
    assert not life.writes()


def test_no_sign_if_the_round_fails(life: Life) -> None:
    def fails() -> None:
        raise ZeroDivisionError

    life.round = fails
    life.path.unlink(missing_ok=True)
    with pytest.raises(ZeroDivisionError):  # the loop counts it, as before
        life.tick()
    assert not life.path.exists()


def test_no_sign_if_the_database_cannot_be_written(life: Life) -> None:
    life.chat.conn.execute("PRAGMA query_only = ON")
    assert not life.writes()  # and the round itself had nothing to write, so it did not notice
    life.chat.conn.execute("PRAGMA query_only = OFF")
    assert life.writes()


def test_a_write_that_fails_half_way_leaves_nothing_open(life: Life) -> None:
    """Else every later write waits for it."""
    is_version = {sqlite3.SQLITE_PRAGMA}
    life.chat.conn.set_authorizer(lambda what, *_: sqlite3.SQLITE_DENY if what in is_version else sqlite3.SQLITE_OK)
    assert not life.writes()
    assert not life.chat.conn.in_transaction
    life.chat.conn.set_authorizer(None)
    assert life.writes()


def test_a_round_without_work_still_writes_to_the_disk(life: Life) -> None:
    """Else a full disk is noticed only with the next message."""
    name = life.chat.rows("PRAGMA database_list")[0][2]
    life.tick()
    before = Path(f"{name}-wal").stat().st_size
    life.tick()
    assert Path(f"{name}-wal").stat().st_size > before


def test_one_message_that_is_stuck_and_one_step_that_fails_are_no_death(
    life: Life, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def damaged(*_: object) -> None:
        raise KeyError

    monkeypatch.setattr(notify.Round, "_singles", damaged)
    life.chat.bridge.unreachable = MIKA
    life.chat.reminder(M, "Laterne", "01-15 09:00")
    assert life.writes()
    assert life.chat.rows("SELECT done_at FROM reminder") == [(None,)]
    assert "follow-up or rhythm failed: KeyError" in caplog.text


def test_an_error_with_the_file_stops_nothing(life: Life, tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    life.path.mkdir()
    life.tick()
    life.tick()
    assert [record.getMessage() for record in caplog.records] == ["no sign of life: IsADirectoryError"]  # said once
    life.path.rmdir()
    assert life.writes()


def test_a_link_in_the_place_of_the_file_is_not_followed(life: Life, tmp_path: Path) -> None:
    other = tmp_path / "other"
    other.write_text("x")
    life.path.symlink_to(other)
    life.path.with_name("alive.new").symlink_to(other)
    life.tick()
    assert other.read_text() == "x"


def test_connected_means_that_signal_has_answered_lately() -> None:
    now = [0.0]
    bridge = Bridge([], [], None, [], [], [])
    channel = SignalChannel(bridge.connect, lambda line: None, sleep=bridge.sleep, clock=lambda: now[0])
    assert not channel.is_connected()  # nothing is known yet
    channel._fetch()
    assert channel.is_connected()
    now[0] = 91  # `receive` hangs, as without a network
    assert not channel.is_connected()
    channel._fetch()
    assert channel.is_connected()
    seen: list[bool] = []
    real = bridge.sleep
    channel._sleep = lambda seconds: (seen.append(channel.is_connected()), real(seconds))[1]
    channel._fetch()  # the bridge is gone, then back
    assert seen[0] is False and channel.is_connected()
    bridge.has_net = False  # the bridge answers, but Signal does not
    channel._unsure = True
    channel._fetch()
    assert not channel.is_connected()


def test_signal_is_asked_now_and_then_also_if_nothing_is_sent() -> None:
    """An empty `receive` proves nothing: the bridge also ends it while it is still connecting."""
    now = [0.0]
    bridge = Bridge(*[[]] * 40, [text("Hilfe")])
    channel = SignalChannel(bridge.connect, lambda line: None, sleep=bridge.sleep, clock=lambda: now[0])
    bridge.has_net = False
    seen = []
    for minute in range(1, 21):
        now[0] = minute * 60
        channel._fetch()
        seen.append(channel.is_connected())
    assert seen == [True] * 10 + [False] * 10
    bridge.has_net = True
    channel._fetch()
    assert channel.is_connected() and channel.back.is_set()


# What moss may say when nothing gets out, or only something. The minute of the last sign before the first gap.
@pytest.mark.parametrize(
    ("how", "due", "last"),
    [
        ("nobody", (M, J), 59),  # nothing has reached anybody for an hour
        ("one new phone", (M, J), None),  # the other one gets theirs
        ("one new phone", (M,), None),  # one message that is stuck, and nothing else to send
        ("nobody", (), None),  # a day without anything to send
    ],
)
def test_no_sign_if_for_an_hour_nothing_has_reached_anybody(
    life: Life, monkeypatch: pytest.MonkeyPatch, how: str, due: tuple[int, ...], last: int | None
) -> None:
    chat, start = life.chat, life.chat.clock
    monkeypatch.setattr(chat.channel, "_clock", lambda: (chat.clock - start).total_seconds())
    limit = {"code": -5, "message": "Failed to send message due to rate limiting", "data": None}
    chat.bridge.refuse = limit if how == "nobody" else None
    chat.bridge.unreachable = MIKA if how != "nobody" else None
    for member in due:
        chat.reminder(member, "Laterne", "01-15 09:00")
    signs = []
    for minute in range(300):
        chat.clock = start + timedelta(minutes=minute)
        poll(chat)
        life.is_connected = chat.channel.is_connected()
        signs.append(life.writes())
    assert (signs.index(False) - 1 if False in signs else None) == last
    if last is not None:
        assert not any(signs[last + 1 :])  # as long as it lasts
        chat.bridge.refuse = None
        minutes(chat, "01-15 14:00", "01-15 15:10")
        poll(chat)
        assert chat.channel.is_connected() and chat.to(MIKA) and chat.to(JONAS)


def test_a_new_failure_after_a_quiet_time_begins_a_new_hour() -> None:
    now = [0.0]
    bridge = Bridge()
    bridge.refuse = {"code": -5, "message": "x", "data": None}
    channel = SignalChannel(bridge.connect, lambda line: None, sleep=bridge.sleep, clock=lambda: now[0])
    seen = []
    for now[0] in (0, 1800, 100_000, 101_800, 103_600):
        for who in (MIKA, JONAS):
            with pytest.raises(BridgeError):
                channel.send(Outbound(Sender("signal", who), "x"))
        seen.append(channel._is_mute())
    assert seen == [False, False, False, False, True]
    now[0] += 5000  # given up, and nothing more to send
    assert not channel._is_mute()
    now[0] -= 5000
    assert channel._is_mute()
    bridge.refuse = None
    channel.send(Outbound(Sender("signal", JONAS), "x"))  # one has got something
    assert not channel._is_mute()


@pytest.mark.parametrize(
    "name", ["m.db", "m.db-wal", "m.db-shm", "m.db.lock", "M.DB-WAL", "m.db.alt-1", "notes", "folder"]
)
def test_the_file_may_not_be_the_database_or_anything_else(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], name: str
) -> None:
    path = Path(enrolled(tmp_path))
    (path.parent / "notes").write_text("Milch\n")
    (path.parent / "folder").mkdir()
    before = path.read_bytes()
    file = path.parent / ".." / path.parent.name / name
    monkeypatch.setattr(sys, "argv", ["moss", "--channel", "signal", "--db", str(path), "--alive", str(file)])
    with pytest.raises(SystemExit) as info:
        entry.main()
    assert info.value.code == 2 and "--alive" in capsys.readouterr().err
    assert path.read_bytes() == before


def test_the_file_beside_it_is_looked_at_too(tmp_path: Path) -> None:
    """moss writes FILE.new first."""
    db = tmp_path / "x.new"
    assert alive.is_taken(tmp_path / "x", db)
    assert not alive.is_taken(tmp_path / "y", db)
    (tmp_path / "y").write_text("1800000000\n")  # its own, of the last start
    (tmp_path / "y.new").write_text("180")  # a stop in the middle
    assert not alive.is_taken(tmp_path / "y", db)
    (tmp_path / "y.new").write_text("Milch\n")
    assert alive.is_taken(tmp_path / "y", db)


@pytest.mark.parametrize(("given", "is_connected"), [(True, True), (True, False), (False, True)])
def test_the_option_turns_it_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, given: bool, is_connected: bool
) -> None:
    path, file = enrolled(tmp_path), tmp_path / "alive"
    assert run_admin(["--db", path, "move-member", "--id", "1"], f"{MIKA}\n".encode()).returncode == 0
    monkeypatch.setattr(sys, "argv", ["moss", "--channel", "signal", "--db", path, *(["--alive", str(file)] * given)])
    monkeypatch.setattr(entry, "open_bridge", lambda _: Bridge().connect())
    monkeypatch.setattr(entry, "wall_clock", lambda: at("01-15 09:00"))
    monkeypatch.setattr(SignalChannel, "is_connected", lambda self: is_connected)
    monkeypatch.setattr(alive, "SETTLED_SECONDS", 0)
    monkeypatch.setattr(entry, "run", lambda channel, *, tick, **_: tick() or 0)
    assert entry.main() == 0
    assert file.exists() is (given and is_connected)


def test_the_option_belongs_to_signal(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "stderr", io.StringIO())
    for more in (["--channel", "cli"], ["--channel", "signal", "--echo"]):
        monkeypatch.setattr(sys, "argv", ["moss", "--db", "x", "--alive", "y", *more])
        with pytest.raises(SystemExit) as info:
            entry.main()
        assert info.value.code == 2


# ---- a stop by the system ----------------------------------------------------------------------------------------

# In the place of the answer: a call to Claude that never comes back, through all that catches errors on its way.
THINKING = """
import math, socket
import moss.chat, moss.claude
class Silent:
    def __init__(self, *a): pass
    def set_debuglevel(self, level): pass
    def close(self): pass
    def connect(self):
        self.ours, self.theirs = socket.socketpair()
        print("denkt", file=sys.stderr, flush=True)
        self.ours.recv(1)
moss.chat.respond = lambda *a, **k: moss.claude._Transport("KEY", connection_factory=Silent).send(b"{}", 1e9)
"""


@pytest.mark.parametrize("sign", [signals.SIGTERM, signals.SIGINT])
@pytest.mark.parametrize("busy", ["waiting", "send hangs", "claude thinks"])
def test_a_stop_is_a_normal_end(home: Path, tmp_path: Path, sign: signals.Signals, busy: str) -> None:
    path = enrolled(tmp_path)
    assert run_admin(["--db", path, "move-member", "--id", "1"], f"{MIKA}\n".encode()).returncode == 0
    if busy == "send hangs":
        due = ["add-reminder", "--member", "1", "--at", "2026-01-15T10:00:00+01:00"]
        assert run_admin(["--db", path, *due], b"Laterne\n").returncode == 0
    is_there, end = threading.Event(), threading.Event()
    received = text("Hilfe")
    received["envelope"]["serverReceivedTimestamp"] = int(time.time() * 1000)
    bridge = Bridge(received) if busy == "claude thinks" else Bridge()

    def hangs(params: dict[str, Any]) -> None:
        is_there.set()
        end.wait(60)

    real_receive = bridge._receive
    if busy == "send hangs":
        bridge._send = hangs  # type: ignore[method-assign]
    bridge._receive = lambda params: (
        real_receive(params)
        if bridge.script
        else (  # type: ignore[method-assign]
            end.wait(60) if busy != "waiting" else hangs(params)
        )
        and None
    )
    key = "sk-ant-" + "api03-" + "x" * 95
    patch = THINKING.replace("KEY", key) if busy == "claude thinks" else ""
    code = "import runpy, sys\n" + patch + RUN.format(module="moss")
    with listen(home / ".config" / "moss" / "signal" / "socket") as server:

        def accept() -> None:
            while True:
                try:
                    connection = server.accept()[0]
                except OSError:
                    return
                threading.Thread(target=bridge.serve, args=(connection,), daemon=True).start()

        threading.Thread(target=accept, daemon=True).start()
        with start_code(code, "--channel", "signal", "--db", path, HOME=str(home)) as moss:
            assert moss.stderr is not None
            try:
                assert moss.stderr.readline().decode() == f"{entry.RUNNING}\n"
                if busy == "claude thinks":
                    assert moss.stderr.readline() == b"denkt\n"
                else:
                    assert is_there.wait(20)
                moss.send_signal(sign)
                assert moss.wait(5) == 0
                assert moss.stderr.read() == b""
            finally:
                end.set()
                if moss.poll() is None:
                    moss.kill()
    assert not Path(f"{path}-wal").exists()  # the database was closed, as at every normal end
    conn = sqlite3.connect(path)
    owed = conn.execute("SELECT count(*) FROM app_meta WHERE key = 'owed-1'").fetchone()[0]
    claimed = conn.execute("SELECT claimed_at IS NOT NULL, done_at FROM reminder").fetchall()
    conn.close()
    assert owed == (busy == "claude thinks")  # the parent hears after the start that the answer is missing
    assert claimed == ([(1, None)] if busy == "send hangs" else [])  # it comes after the start


class Commits:
    """A connection on which the stop comes right after a COMMIT, as when SQLite was still writing it."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn

    def __getattr__(self, name: str) -> Any:
        return getattr(self.conn, name)

    def execute(self, sql: str, *more: Any) -> Any:
        done = self.conn.execute(sql, *more)
        if sql == "COMMIT":
            raise SystemExit(0)
        return done


@pytest.mark.parametrize("which", ["confirm", "receipt", "state", "store", "auth"])
def test_a_stop_while_something_is_stored_is_not_lost(chat: Chat, which: str) -> None:
    conn: Any = Commits(chat.conn)
    now = int(at("01-15 09:00").timestamp())
    calls: dict[str, Callable[[], object]] = {
        "confirm": lambda: confirm.answer(conn, M, "ja", now),
        "receipt": lambda: receipt.settle(conn, M, "done", now),
        "state": lambda: state.resume(conn, M, now),
        "store": lambda: store.migrate(conn),
        "auth": lambda: auth.swap_members(conn, M, J),
    }
    with pytest.raises(SystemExit):
        calls[which]()


def test_a_stop_in_the_terminal_is_a_normal_end_too(tmp_path: Path) -> None:
    code = "import runpy, sys\n" + RUN.format(module="moss")
    with start_code(code, "--channel", "cli", "--db", enrolled(tmp_path)) as moss:
        assert moss.stdin is not None and moss.stdout is not None and moss.stderr is not None
        moss.stdin.write(b"Hilfe\n")
        moss.stdin.flush()
        assert moss.stdout.readline() != b""
        moss.send_signal(signals.SIGTERM)
        assert moss.wait(5) == 0
        assert moss.stderr.read() == b""


INHERITED = {
    "blocked": "import signal\nsignal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGINT, signal.SIGTERM})\n",
    "ignored": "import signal\nsignal.signal(signal.SIGINT, signal.SIG_IGN)\n",
}
WAITS = (
    'import runpy, sys, time\ndef waits(*a, **k):\n    print("da", file=sys.stderr, flush=True)\n    time.sleep(60)\n'
)


@pytest.mark.parametrize("how", ["blocked", "ignored"])
@pytest.mark.parametrize(
    ("patch", "module", "args"),
    [
        ("import moss.app\nmoss.app.run = waits\n", "moss", ("--channel", "cli")),
        ("import moss.store\nmoss.store.open_store = waits\n", "moss.calendar", ("--show",)),
        ("import moss.store\nmoss.store._check_dir = waits\n", "moss.backup", ("swap", "--new", "x")),
    ],
)
def test_a_stop_is_heard_whatever_the_starting_program_did_with_it(
    tmp_path: Path, how: str, patch: str, module: str, args: tuple[str, ...]
) -> None:
    """A process inherits which signals are blocked and which are ignored."""
    code = INHERITED[how] + WAITS + patch + RUN.format(module=module)
    with start_code(code, *args, "--db", enrolled(tmp_path)) as started:
        assert started.stderr is not None
        try:
            assert started.stderr.readline() == b"da\n"
            started.send_signal(signals.SIGINT)
            assert started.wait(5) == -signals.SIGINT  # so the system sees that Ctrl-C has ended it
            assert started.stderr.read() == b""
        finally:
            if started.poll() is None:
                started.kill()
