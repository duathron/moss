"""Part V10, task 5: the replay of an invented week, and moss as a whole through the real entry point.

Rows Z1 to Z5 of the plan. The expected week is written down by hand. 7 February 2027 is a Sunday.
"""

import ast
import io
import runpy
import sqlite3
import subprocess
import sys
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from test_smoke import enrolled, env, run_admin, run_demo, run_moss

from moss import __main__ as entry
from moss import chat_plans, store
from moss.auth import Member
from moss.channel import Inbound
from moss.channels.cli import CLI_LOCAL, CliChannel
from moss.scheduler import TZ

ROOT = Path(__file__).parent.parent
SCRIPT = ROOT / "scripts" / "week_replay.py"
SRC = ROOT / "src" / "moss"

MORNING, WEEK, NEW = "Guten Morgen.", "Eure Woche,", "Vorschlag "
BIN, OPEN = "„Papiertonne rausstellen“, morgen", "Heute noch offen: "
HELLO = "Hallo! Ich bin moss"
BOTH_BEFORE = [
    *[("Anna", "02-01 06:45", HELLO), ("Jonas", "02-01 06:45", HELLO)],
    *[("Anna", "02-02 06:45", MORNING), ("Jonas", "02-02 06:45", MORNING), ("Anna", "02-02 18:00", OPEN)],
    *[("Anna", "02-02 19:00", BIN), ("Jonas", "02-02 19:00", BIN), ("Anna", "02-03 06:45", MORNING)],
    ("Jonas", "02-03 06:45", MORNING),  # what is still open after yesterday
    *[(who, f"02-0{day} 06:45", MORNING) for day in (4, 5, 6, 7) for who in ("Anna", "Jonas")],
]


def week_of(who: str, proposals: int) -> list[tuple[str, str, str]]:
    return [(who, "02-07 18:00", WEEK), *[(who, "02-07 18:00", NEW)] * proposals]


def played(tmp_path: Path, *, is_dead: bool) -> list[tuple[str, str, str]]:
    folder = tmp_path / "own"
    folder.mkdir(mode=0o700)
    sent = runpy.run_path(str(SCRIPT))["replay"](folder, is_dead=is_dead)
    return [(who, f"{datetime.fromtimestamp(now, TZ):%m-%d %H:%M}", text) for who, now, text in sent]


# ---- Z1 --------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("is_dead", "anna", "jonas", "total"), [(False, 4, 2, 25), (True, 1, 0, 20)])
def test_z1_the_week_message_by_message(tmp_path: Path, is_dead: bool, anna: int, jonas: int, total: int) -> None:
    sent = played(tmp_path, is_dead=is_dead)
    expected = [*BOTH_BEFORE, *week_of("Anna", anna), *week_of("Jonas", jonas)]
    assert len(expected) == total
    assert [(who, when) for who, when, _ in sent] == [(who, when) for who, when, _ in expected]
    assert all(text.startswith(start) for (_, _, text), (_, _, start) in zip(sent, expected, strict=True))
    assert ("Claude war nicht erreichbar" in "".join(text for _, _, text in sent)) is is_dead
    assert not any("Geschenk für Jonas" in text or "Kette" in text for who, _, text in sent if who == "Jonas")
    assert any("Geschenk für Jonas zum Hochzeitstag" in text for who, _, text in sent if who == "Anna")


# ---- Z2 --------------------------------------------------------------------------------------------------------------


def replay(folder: Path, *args: str) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(  # noqa: S603 - argv list of our own interpreter
        [sys.executable, str(SCRIPT), *args],
        input=b"",
        capture_output=True,
        timeout=30,
        cwd=folder,
        env=env(TMPDIR=str(folder)),
        check=False,
    )


def test_z2_the_script_takes_no_database_and_leaves_a_real_one_alone(tmp_path: Path) -> None:
    real = Path(enrolled(tmp_path))
    before = real.read_bytes()
    for args in (("--db", str(real)), (str(real),)):
        assert replay(real.parent, *args).returncode == 2
    done = replay(real.parent, "--dead-claude")
    assert (done.returncode, done.stderr) == (0, b"")
    assert done.stdout.decode().startswith(
        "Eine erfundene Woche. Auch die Ideen von Claude sind erfunden, niemand wird "
    )
    assert done.stdout.decode().endswith("\n20 Nachrichten: Anna 11, Jonas 9\n")
    assert real.read_bytes() == before
    assert [p.name for p in real.parent.iterdir()] == [real.name]


def names(source: str) -> set[str]:
    """Every name, attribute and imported module of this source."""
    found = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Name | ast.alias):
            found.add(node.id if isinstance(node, ast.Name) else node.name)
        elif isinstance(node, ast.Attribute):
            found.add(node.attr)
        elif isinstance(node, ast.ImportFrom):
            found.add(node.module or "")
    return found


def test_z2_the_script_knows_no_door_and_no_network() -> None:
    source = SCRIPT.read_text(encoding="utf-8")
    assert not names(source) & {"claude", "moss.claude", "access", "moss.access", "Door", "socket", "http", "urllib"}
    assert "--db" not in source and source.count("add_argument(") == 1


# ---- Z3 --------------------------------------------------------------------------------------------------------------


def openers() -> list[str]:
    """Who calls `Door(...)` or `open_engine(...)` in the package."""
    return sorted(
        f"{path.name}:{node.func.id if isinstance(node.func, ast.Name) else node.func.attr}"
        for path in SRC.rglob("*.py")
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name | ast.Attribute)
        and (node.func.id if isinstance(node.func, ast.Name) else node.func.attr) in ("Door", "open_engine")
    )


def test_z3_one_place_opens_the_one_door() -> None:
    assert openers() == ["__main__.py:open_engine", "access.py:Door"]


def test_z3_the_outlook_uses_the_door_of_the_chat_or_none(monkeypatch: pytest.MonkeyPatch) -> None:
    got: list[object] = []
    monkeypatch.setattr(entry.thinking, "judge", lambda conn, door, block, calendar, now: got.append(door))
    monkeypatch.setattr(entry.thinking, "think_pick", lambda conn, door, pick, calendar, now: got.append(door))
    engine: Any = SimpleNamespace(door=object())
    none: Any = None
    for ahead in (entry.ahead(engine), entry.ahead(None)):
        ahead.judge(none, none, (), 0)
        ahead.think_pick(none, none, (), 0)
    assert got == [engine.door, engine.door, None, None]
    assert (entry.ahead(engine).is_on, entry.ahead(None).is_on) == (True, False)


# ---- Z4 --------------------------------------------------------------------------------------------------------------


def family(tmp_path: Path) -> str:
    """Two parents, Anna at this terminal, and a plan of the family that runs."""
    path = enrolled(tmp_path)
    assert run_admin(["--db", path, "add-member", "--channel", "cli", "--role", "parent"], b"jonas\n").returncode == 0
    return path


def start(path: str, when: str, *texts: str) -> str:
    done = run_moss(["--channel", "cli", "--db", path], "".join(f"{t}\n" for t in texts).encode(), at=when)
    assert (done.returncode, done.stderr) == (0, b"")
    return done.stdout.decode()


def test_z4_a_morning_and_a_sunday_through_the_real_entry(tmp_path: Path) -> None:
    path = family(tmp_path)
    today = f"{datetime.now(TZ):%Y-%m-%d}"
    assert run_demo(path, 1).returncode == 0
    conn = sqlite3.connect(path)
    first = conn.execute("SELECT min(due_on) FROM step").fetchone()[0]
    number = conn.execute("SELECT id FROM entry WHERE kind = 'plan'").fetchone()[0]
    conn.close()
    assert "Eingeplant: „Laternenfest“." in start(path, f"{today} 12:00", f"zeig {number}", f"ja {number}")
    assert start(path, f"{first} 06:44") == ""
    morning = start(path, f"{first} 06:45")
    assert morning.startswith("Guten Morgen. Heute, ") and "„Laterne basteln“ („Laternenfest“), offen" in morning
    assert start(path, f"{first} 06:50") == ""  # once


def test_z4_the_sunday_evening_comes_without_a_door_and_without_a_release(tmp_path: Path) -> None:
    path = family(tmp_path)
    assert start(path, "2027-02-07 17:59").startswith(HELLO)
    week = start(path, "2027-02-07 18:30")
    assert week.startswith("Eure Woche, Mo 08.02. bis So 14.02.")
    assert week.count("Eure Woche") == 1  # Jonas is not at this terminal: nothing for him is printed here
    assert "Claude ist nicht eingeschaltet" in week and "nicht alles durchdenken" not in week  # nothing ran at 17:00
    assert week.endswith("War diese Woche etwas Nützliches dabei? Antworte: nützlich oder nichts dabei.\n")
    assert start(path, "2027-02-07 18:31") == ""


def test_z4_the_checkups_are_looked_at_before_a_message_is_answered(monkeypatch: pytest.MonkeyPatch) -> None:
    order: list[str] = []
    monkeypatch.setattr(entry.notify.Round, "before_message", lambda self, now: order.append(f"before {now}"))
    monkeypatch.setattr(entry.chat, "respond", lambda *a, **k: order.append("answer") or [])
    monkeypatch.setattr(entry, "wall_clock", lambda: datetime.fromtimestamp(1_800_000_000, TZ))
    none: Any = None
    _, respond = entry.connect(none, CliChannel(), None, "cli", "local")
    respond(Member(1, "parent"), Inbound(CLI_LOCAL, "ja 1"))
    assert order == ["before 1800000000", "answer"]


def test_z4_a_message_of_moss_ends_the_talk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A reminder comes while moss waits for an answer: the next text is no answer to the question before."""
    path = enrolled(tmp_path)
    clock = [datetime(2027, 2, 3, 12, tzinfo=TZ)]
    seen: list[object] = []

    def loop(cli: CliChannel, *, tick: Callable[[], None], respond: Callable[..., Any], **_: object) -> int:
        def look() -> None:
            tick()
            state, asking = chat_plans._states[1], store.asking(beside, 1)
            assert asking is not None
            seen.append((state.asked is not None, asking.mode != "stopped"))

        beside = store.open_store(Path(path), create=False)
        respond(Member(1, "parent"), Inbound(CLI_LOCAL, "Hallo"))  # begins the questions about the family
        chat_plans._talk_about(1, int(clock[0].timestamp()))
        clock[0] += timedelta(seconds=30)
        look()
        clock[0] += timedelta(seconds=30)
        look()
        beside.close()
        return 0

    conn = sqlite3.connect(path)
    conn.execute(
        "INSERT INTO reminder (member_id, text, due_at) VALUES (1, 'Zahnarzt Muster', ?)",
        (int(clock[0].timestamp()) + 60,),
    )
    conn.commit()
    conn.close()
    out = io.TextIOWrapper(io.BytesIO(), encoding="utf-8")
    monkeypatch.setattr(entry, "wall_clock", lambda: clock[0])
    monkeypatch.setattr(entry, "run", loop)
    monkeypatch.setattr(sys, "argv", ["moss", "--channel", "cli", "--db", path])
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(b"")))
    monkeypatch.setattr(sys, "stdout", out)
    assert entry.main() == 0
    assert seen == [(True, True), (False, False)]
    out.flush()
    assert "Erinnerung: Zahnarzt Muster" in out.buffer.getvalue().decode()  # type: ignore[attr-defined]


# ---- Z5 --------------------------------------------------------------------------------------------------------------


def starts(source: str) -> int:
    """How often a list or a call of this source starts `python -m moss`: a start by the clock on the wall."""
    found = 0
    for node in ast.walk(ast.parse(source)):
        parts = node.elts if isinstance(node, ast.List | ast.Tuple) else getattr(node, "args", None)
        words = [p.value if isinstance(p, ast.Constant) else None for p in parts] if isinstance(parts, list) else []
        found += any(a == "-m" and b == "moss" for a, b in zip(words, words[1:], strict=False))
    return found


def test_z5_no_test_starts_moss_with_a_parent_by_the_clock_on_the_wall() -> None:
    """On a Sunday evening the briefing would stand in what the test expects."""
    found = {p.name: starts(p.read_text(encoding="utf-8")) for p in sorted((ROOT / "tests").glob("*.py"))}
    # one start without a parent; and the starts of `test_access_start.py`, whose parent has had this week's briefing
    assert {name: n for name, n in found.items() if n} == {"test_smoke.py": 1, "test_access_start.py": 5}


def test_z5_the_scan_sees_a_start() -> None:
    assert starts("run([python, '-m', 'moss', *a])\nw.python('-m', 'moss')\nrun(['-m', 'moss.admin'])") == 2


def clocks(source: str) -> list[str]:
    """The functions of this source that read a clock."""
    return [
        getattr(top, "name", "<module>")
        for top in ast.parse(source).body
        for node in ast.walk(top)
        if isinstance(node, ast.Attribute) and node.attr in ("now", "time", "monotonic", "time_ns", "today", "utcnow")
    ]


def test_z5_one_clock_for_everything_and_no_switch_for_it() -> None:
    assert clocks((SRC / "__main__.py").read_text(encoding="utf-8")) == ["wall_clock"]
    assert clocks("def main():\n    x = lambda: tick(time.time())\n") == ["main"]
    assert not [p.name for p in SRC.rglob("*.py") if "run_at" in p.read_text(encoding="utf-8")]
