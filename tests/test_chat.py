import ast
import logging
import random
import re
import shutil
import sqlite3
import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from functools import cache
from pathlib import Path

import pytest
from confirm_world import (
    DUE,
    M1,
    NO_LITERALS,
    NOW,
    NOW_DT,
    SENTENCE,
    TEXT,
    YES_LITERALS,
    World,
)

import moss
import moss.app
import moss.scheduler
from moss import chat, cli_text, confirm
from moss.channel import Inbound, Outbound
from moss.channels.cli import CLI_LOCAL
from moss.cli_text import HELP_TEXT, UNKNOWN_TEXT
from moss.scheduler import TZ

WHEN = "Sa, 16.01.2027 um 15:00 Uhr"
ASK = f"Erinnerung am {WHEN}: „{TEXT}“\nRichtig? Antworte ja oder nein."
DROPPED = "Das war kein ja oder nein, also habe ich nichts gespeichert.\n"
NO_TIME = "Wann soll ich dich erinnern? Schreib zum Beispiel: Erinnere mich morgen um 15 Uhr an den Zahnarzt."
NO_TEXT = "Woran soll ich dich erinnern? Schreib zum Beispiel: Erinnere mich morgen um 15 Uhr an den Zahnarzt."


@pytest.fixture
def w(tmp_path: Path) -> Iterator[World]:
    world = World(tmp_path)
    yield world
    world.close()


def say(w: World, text: str, delay: int = 0, member: int = M1) -> str:
    out = chat.respond(w.conn, member, Inbound(CLI_LOCAL, text), NOW_DT + timedelta(seconds=delay))
    assert len(out) == 1
    assert out[0].recipient == CLI_LOCAL
    return out[0].text


def test_texts_are_exact() -> None:
    assert cli_text.ASK_TEXT == "Erinnerung am {when}: „{text}“\nRichtig? Antworte ja oder nein."
    assert cli_text.SAVED_TEXT == "Gespeichert: „{text}“. Ich erinnere dich am {when}."
    assert cli_text.DISCARDED_TEXT == "Verworfen. Es wurde nichts gespeichert."
    assert cli_text.EXPIRED_TEXT == (
        "Das ist mehr als 10 Minuten her. Es wurde nichts gespeichert. Bitte schreib die Erinnerung noch einmal."
    )
    assert cli_text.PAST_TEXT == "Der Zeitpunkt ist schon vorbei. Es wurde nichts gespeichert."
    assert cli_text.FAILED_TEXT == "Das konnte ich nicht speichern."
    assert cli_text.DROPPED_PREFIX == DROPPED
    assert cli_text.NO_TIME_TEXT == NO_TIME
    assert cli_text.NO_TEXT_TEXT == NO_TEXT
    assert cli_text.FIRST_CONTACT_TEXT == (
        "Hallo! Ich bin moss, ein Computerprogramm, kein Mensch. Neues gilt erst nach deinem Ja. "
        "Mit Fragen lerne ich eure Familie kennen.\n"
    )
    assert cli_text.PAUSED_TEXT == (
        "Pause bis {until} Uhr. Bis dahin schicke ich dir keine Erinnerungen. Mit Weiter geht es sofort weiter."
    )
    assert cli_text.PAUSE_NOTE == "Du hast Pause bis {until} Uhr. Die Erinnerung kommt erst dann."
    assert cli_text.RESUMED_TEXT == "Pause beendet. Wartende Erinnerungen schicke ich dir gleich."
    assert cli_text.NOT_PAUSED_TEXT == "Es läuft gerade keine Pause."
    assert cli_text.PAUSE_HINT_TEXT == "Wenn du eine Pause möchtest, schreibe nur: Pause"


# C1


def test_c1_proposal_shows_weekday_date_time_and_text(w: World) -> None:
    assert say(w, SENTENCE) == ASK
    assert w.pending() == [(M1, TEXT, DUE, NOW)]
    assert w.reminders() == []


@pytest.mark.parametrize("text", ["x Richtig? Antworte ja", "Zahnarzt am 3.4. um 9", "a“ um 09:00 Uhr: „b"])
def test_c1b_text_is_shown_verbatim_inside_the_quotes(w: World, text: str) -> None:
    assert (
        say(w, "Erinnere mich morgen um 15 Uhr an " + text)
        == f"Erinnerung am {WHEN}: „{text}“\nRichtig? Antworte ja oder nein."
    )
    assert w.pending() == [(M1, text, DUE, NOW)]


def test_c1_the_offer_time_is_the_clock_of_respond(w: World) -> None:
    say(w, SENTENCE, delay=45)
    assert w.pending() == [(M1, TEXT, DUE, NOW + 45)]


# C2


def test_c2_ja_saves_and_says_what_and_when(w: World) -> None:
    say(w, SENTENCE)
    assert say(w, "ja", delay=60) == f"Gespeichert: „{TEXT}“. Ich erinnere dich am {WHEN}."
    assert w.reminders() == [(M1, TEXT, DUE)]
    assert w.pending() == []


def test_c2_the_reply_does_not_depend_on_the_process_timezone(w: World, monkeypatch: pytest.MonkeyPatch) -> None:
    say(w, SENTENCE)
    monkeypatch.setenv("TZ", "Pacific/Auckland")
    time.tzset()
    try:
        assert say(w, "ja", delay=60) == f"Gespeichert: „{TEXT}“. Ich erinnere dich am {WHEN}."
    finally:
        monkeypatch.undo()
        time.tzset()


@pytest.mark.parametrize("text", ["jA", "jaa", "ｊａ", "Ja?", "jo"])
def test_c3b_lookalikes_do_not_save_through_respond(w: World, text: str) -> None:
    say(w, SENTENCE)
    assert say(w, text, delay=1) == DROPPED + UNKNOWN_TEXT
    assert w.reminders() == []


# C4


@pytest.mark.parametrize("text", ["nein", "Nein.", "NEIN!"])
def test_c4_nein_discards(w: World, text: str) -> None:
    say(w, SENTENCE)
    assert say(w, text, delay=5) == "Verworfen. Es wurde nichts gespeichert."
    assert w.pending() == []
    assert w.reminders() == []


# C5 at reply level


def test_c5_expired_reply(w: World) -> None:
    say(w, SENTENCE)
    assert say(w, "ja", delay=601) == cli_text.EXPIRED_TEXT
    assert w.reminders() == []
    assert w.pending() == []


# C6


def test_c6_second_ja_is_the_unknown_text(w: World) -> None:
    say(w, SENTENCE)
    assert say(w, "ja", delay=1).startswith("Gespeichert: ")
    assert say(w, "ja", delay=2) == UNKNOWN_TEXT
    assert len(w.reminders()) == 1


# C7


def test_c7_jo_drops_the_offer(w: World) -> None:
    say(w, SENTENCE)
    assert say(w, "jo", delay=1) == DROPPED + UNKNOWN_TEXT
    assert w.pending() == []
    assert w.reminders() == []
    assert say(w, "ja", delay=2) == UNKNOWN_TEXT
    assert w.reminders() == []


def test_c7b_a_new_sentence_replaces_the_offer(w: World) -> None:
    say(w, SENTENCE)
    new = "Erinnere mich heute um 18 Uhr an X"
    assert (
        say(w, new, delay=1)
        == DROPPED + "Erinnerung am Fr, 15.01.2027 um 18:00 Uhr: „X“\nRichtig? Antworte ja oder nein."
    )
    assert say(w, "ja", delay=2) == "Gespeichert: „X“. Ich erinnere dich am Fr, 15.01.2027 um 18:00 Uhr."
    assert len(w.reminders()) == 1
    assert w.reminders()[0][1] == "X"
    assert w.reminders()[0][2] == int(datetime(2027, 1, 15, 18, 0, tzinfo=TZ).timestamp())


def test_c7c_hilfe_drops_the_offer(w: World) -> None:
    say(w, SENTENCE)
    assert say(w, "Hilfe", delay=1) == DROPPED + HELP_TEXT
    assert w.pending() == []


@pytest.mark.parametrize(
    ("text", "want"),
    [
        ("Erinnere mich morgen an X", NO_TIME),
        ("Erinnere mich morgen um 9", NO_TEXT),
        ("Erinnere mich morgen um 15 Uhr", NO_TEXT),
    ],
)
def test_dropped_prefix_also_goes_before_the_ask_back(w: World, text: str, want: str) -> None:
    say(w, SENTENCE)
    assert say(w, text, delay=1) == DROPPED + want
    assert w.pending() == []


# C11


@pytest.mark.parametrize(
    ("text", "want"),
    [
        ("Erinnere mich morgen an X", NO_TIME),
        ("Erinnere mich morgen um 9", NO_TEXT),
        ("Wann kommt der Bus?", UNKNOWN_TEXT),
        ("Hilfe", HELP_TEXT),
    ],
)
def test_c11_no_pending(w: World, text: str, want: str) -> None:
    assert say(w, text) == want
    assert w.pending() == []
    assert w.reminders() == []


def test_unclear_replies_do_not_get_the_dropped_prefix_without_an_offer(w: World) -> None:
    assert not say(w, "Erinnere mich morgen um 9").startswith(DROPPED)


# C10 at reply level


def test_c10_past_reply(w: World) -> None:
    say(w, "Erinnere mich heute um 9:01 an X")
    assert say(w, "ja", delay=120) == cli_text.PAST_TEXT
    assert w.reminders() == []


# C15b


def test_c15b_deactivated_member(w: World) -> None:
    say(w, SENTENCE)
    w.conn.execute("UPDATE member SET active = 0 WHERE id = ?", (M1,))
    assert say(w, "ja", delay=1) == "Das konnte ich nicht speichern."
    assert w.pending() == []
    assert w.reminders() == []


# C16


@pytest.mark.parametrize(
    ("at", "want"),
    [
        (datetime(2027, 1, 16, 15, 0, tzinfo=TZ), "Sa, 16.01.2027 um 15:00 Uhr"),
        (datetime(2027, 3, 28, 3, 30, tzinfo=TZ), "So, 28.03.2027 um 03:30 Uhr"),
        (datetime(2027, 12, 31, 23, 59, tzinfo=TZ), "Fr, 31.12.2027 um 23:59 Uhr"),
        (datetime(2027, 1, 18, 9, 5, tzinfo=TZ), "Mo, 18.01.2027 um 09:05 Uhr"),
        (datetime(2027, 1, 19, 9, 5, tzinfo=TZ), "Di, 19.01.2027 um 09:05 Uhr"),
        (datetime(2027, 1, 20, 9, 5, tzinfo=TZ), "Mi, 20.01.2027 um 09:05 Uhr"),
        (datetime(2027, 1, 21, 9, 5, tzinfo=TZ), "Do, 21.01.2027 um 09:05 Uhr"),
        # an instant given in UTC is shown in Berlin time, also across midnight
        (datetime(2027, 1, 16, 14, 0, tzinfo=UTC), "Sa, 16.01.2027 um 15:00 Uhr"),
        (datetime(2027, 1, 16, 23, 30, tzinfo=UTC), "So, 17.01.2027 um 00:30 Uhr"),
        (datetime(2027, 7, 1, 10, 0, tzinfo=UTC), "Do, 01.07.2027 um 12:00 Uhr"),
    ],
)
def test_c16_when_text(at: datetime, want: str) -> None:
    assert chat.when_text(at) == want


# C13: the E6 property with an independent oracle

NFKC_JA = ["ｊａ", "Ｊａ", "ＪＡ", "ⓙⓐ", "𝐣𝐚", "𝗷𝗮", "ʲa", "ja​", "​ja", "ｊａ！", "ja﹗"]
GRAMMAR = [
    "Erinnere mich heute um 18 Uhr an X",
    "Erinnere mich morgen an X",
    "Erinnere mich morgen um 9",
    "Erinnerung in 2 Stunden an Y",
    "Erinnere mich am Montag um 7:30 Uhr an Z",
    "bitte erinnere mich in 3 Tagen daran, dass X",
    "Hilfe",
    "Wann kommt der Bus?",
]
ALPHABET = "jJaAnNeEiIoO !.\t\n 　​ｊａⓙⓐ?,:ä"
# written out here, not imported from the code under test
YES_ORACLE = {"ja", "Ja", "JA", "ja.", "Ja.", "JA.", "ja!", "Ja!", "JA!"}
PROPOSALS = [("Erinnere mich morgen um 15 Uhr an X", DUE - NOW), ("Erinnere mich in 5 Minuten an X", 300)]


def _message(rng: random.Random) -> str:
    kind = rng.randrange(6)
    if kind == 0:
        return rng.choice(YES_LITERALS)
    if kind == 1:
        return rng.choice(NO_LITERALS)
    if kind == 2:
        return rng.choice(NFKC_JA)
    if kind == 3:
        return rng.choice(GRAMMAR)
    if kind == 4:
        pad = "".join(rng.choice(" \t\n 　") for _ in range(rng.randrange(3)))
        return pad + rng.choice(YES_LITERALS) + pad[::-1]
    return "".join(rng.choice(ALPHABET) for _ in range(rng.randrange(1, 7)))


def test_c13_only_an_exact_ja_in_time_ever_saves(w: World) -> None:
    w.conn.execute("PRAGMA synchronous = OFF")  # speed only; the property does not touch durability
    rng = random.Random(20270115)  # noqa: S311 - a fixed seed for a reproducible test, no secret
    expected = 0
    saved = 0
    for _ in range(3000):
        w.conn.execute("DELETE FROM pending")
        w.conn.execute("DELETE FROM reminder")
        first, due_in = rng.choice(PROPOSALS)
        say(w, first)
        assert len(w.pending()) == 1
        msg = _message(rng)
        delay = rng.choice(
            [rng.randrange(0, 1201), rng.randrange(-1500, 0), 0, 600, 601, due_in - 1, due_in, due_in + 1]
        )
        out = say(w, msg, delay=delay)
        should_save = msg.strip() in YES_ORACLE and 0 <= delay <= 600 and delay < due_in
        got = len(w.reminders())
        assert got == (1 if should_save else 0), (msg, delay)
        assert out.startswith("Gespeichert: ") == should_save
        assert all(p[1] in ("X", "Y", "Z") for p in w.pending())  # only a fresh offer of a new sentence may remain
        expected += should_save
        saved += got
    assert expected == saved
    assert 100 < saved < 1500  # the generator reaches both outcomes often


# C14: the only chat path to a save is confirm.answer

SRC = Path(moss.__file__).parent
_INSERT = re.compile(r"(?i)(insert|replace)\s+(or\s+\w+\s+)?into\s+(main\.)?reminder\b")


def _fold(node: ast.AST) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        a, b = _fold(node.left), _fold(node.right)
        return None if a is None or b is None else a + b
    if isinstance(node, ast.JoinedStr):
        parts = [_fold(v) for v in node.values]
        return None if any(p is None for p in parts) else "".join(p for p in parts if p is not None)
    return None


def _enclosing(tree: ast.Module, line: int) -> str | None:
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.lineno <= line <= (node.end_lineno or node.lineno):
            return node.name
    return None


def scan(root: Path) -> list[str]:
    bad: list[str] = []
    for path in sorted(root.rglob("*.py")):
        bad += scan_file(path.relative_to(root).as_posix(), path.read_text())
    return bad


@cache
def scan_file(name: str, source: str) -> tuple[str, ...]:
    """A file with this text is read once in the whole run."""
    bad: list[str] = []
    tree = ast.parse(source)
    for node in ast.walk(tree):
        line = getattr(node, "lineno", 0)
        uses_add = (
            (isinstance(node, ast.Name) and node.id == "add_reminder")
            or (isinstance(node, ast.Attribute) and node.attr == "add_reminder")
            or (isinstance(node, ast.alias) and node.name.split(".")[-1] == "add_reminder")
        )
        if uses_add and name not in ("scheduler.py", "admin.py"):
            owner = _enclosing(tree, line)
            if not ((name == "confirm.py" and owner == "answer") or (name == "receipt.py" and owner == "settle")):
                bad.append(f"{name}:{line}: add_reminder outside its owners")
        if isinstance(node, ast.alias) and node.name == "add_reminder" and name in ("confirm.py", "receipt.py"):
            bad.append(f"{name}:{line}: add_reminder imported into {name}")
        folded = _fold(node) if isinstance(node, ast.Constant | ast.BinOp | ast.JoinedStr) else None
        if folded is not None:
            if _INSERT.search(folded) and name != "scheduler.py":
                bad.append(f"{name}:{line}: reminder insert outside scheduler")
            if name in ("chat.py", "confirm.py") and "reminder" in folded.lower():
                bad.append(f"{name}:{line}: string mentions reminder")
        if (
            isinstance(node, ast.ImportFrom)
            and (node.module or "").endswith("scheduler")
            and any(a.name == "*" for a in node.names)
            and name not in ("scheduler.py", "admin.py")
        ):
            bad.append(f"{name}:{line}: star import of scheduler")
        if (
            isinstance(node, ast.ImportFrom)
            and (node.module or "").endswith("receipt")
            and any(a.name == "*" for a in node.names)
            and name != "receipt.py"
        ):
            bad.append(f"{name}:{line}: star import of receipt")
        settles = (isinstance(node, ast.Attribute) and node.attr == "settle") or (
            isinstance(node, ast.ImportFrom) and any(a.name == "settle" for a in node.names)
        )
        if settles and not (name == "chat.py" and _enclosing(tree, line) in ("_new_text", "_crossed_text")):
            bad.append(f"{name}:{line}: receipt.settle used outside chat._new_text and chat._crossed_text")
        answers = (isinstance(node, ast.Attribute) and node.attr == "answer") or (
            isinstance(node, ast.ImportFrom) and any(a.name == "answer" for a in node.names)
        )
        if answers and not (name == "chat.py" and _enclosing(tree, line) == "respond"):
            bad.append(f"{name}:{line}: confirm.answer used outside chat.respond")
        offers = (isinstance(node, ast.Attribute) and node.attr == "offer") or (
            isinstance(node, ast.ImportFrom) and any(a.name == "offer" for a in node.names)
        )
        if offers and not (name == "chat.py" and _enclosing(tree, line) == "_understood_text"):
            bad.append(f"{name}:{line}: confirm.offer used outside chat._understood_text")
    return tuple(bad)


def test_c14_the_real_tree_is_clean() -> None:
    assert scan(SRC) == []


def test_c14_the_scan_sees_the_real_owners() -> None:
    text = (SRC / "confirm.py").read_text()
    assert "scheduler.add_reminder(" in text
    assert "confirm.answer(" in (SRC / "chat.py").read_text()
    assert "add_reminder" in (SRC / "admin.py").read_text()
    assert "INSERT INTO reminder" in (SRC / "scheduler.py").read_text()
    assert "scheduler.add_reminder(" in (SRC / "receipt.py").read_text()
    assert "receipt.settle(" in (SRC / "chat.py").read_text()
    assert "confirm.offer(" in (SRC / "chat.py").read_text()


def test_c14_offer_has_exactly_one_call_site() -> None:
    """Row S4: `confirm.offer` is called once in the whole tree, in `chat.respond`."""
    calls = []
    for path in sorted(SRC.rglob("*.py")):
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "offer":
                calls.append((path.relative_to(SRC).as_posix(), _enclosing(tree, node.lineno)))
    assert calls == [("chat.py", "_understood_text")]


PLANTS = {
    "call": ("chat.py", "\nfrom moss import scheduler\n\n\ndef _x(c):\n    scheduler.add_reminder(c, 1, 'x', None)\n"),
    "aliased import": ("chat.py", "\nfrom moss.scheduler import add_reminder as ar\n"),
    "plain import": ("app.py", "\nfrom moss.scheduler import add_reminder\n"),
    "raw insert": ("chat.py", "\nQ = 'INSERT INTO reminder (member_id) VALUES (1)'\n"),
    "replace into main": ("app.py", "\nQ = 'REPLACE INTO main.reminder (member_id) VALUES (1)'\n"),
    "insert or replace": ("app.py", "\nQ = 'insert or replace into reminder (member_id) VALUES (1)'\n"),
    "split string": ("chat.py", "\nQ = 'INSERT INTO ' + 'remind' + 'er'\n"),
    "fstring": ("confirm.py", "\nT = 'reminder'\nQ = f'INSERT INTO {T}'\nZ = f'INSERT INTO reminder'\n"),
    "getattr": ("chat.py", "\nQ = getattr(object, 'add_reminder')\n"),
    "second call in confirm": ("confirm.py", "\n\ndef _y(c):\n    return scheduler.add_reminder(c, 1, 'x', None)\n"),
    "channel adapter import": ("channels/cli.py", "\nfrom moss.scheduler import add_reminder\n"),
    "channel adapter call": (
        "channels/cli.py",
        "\nimport moss.scheduler\nmoss.scheduler.add_reminder(None, 1, 'x', None)\n",
    ),
    "star import and call": (
        "app.py",
        "\nfrom moss.scheduler import *\n\n\ndef _z(c):\n    return add_reminder(c, 1, 'x', None)\n",
    ),
    "answer elsewhere": ("app.py", "\nfrom moss.confirm import answer\n"),
    "offer in brain": ("brain.py", "\nimport moss.confirm\nmoss.confirm.offer(None, 1, None, 0)\n"),
    "offer imported elsewhere": ("app.py", "\nfrom moss.confirm import offer\n"),
    "offer in another chat function": ("chat.py", "\n\ndef other(c):\n    return confirm.offer(c, 1, None, 0)\n"),
    "answer attribute elsewhere": ("scheduler.py", "\nimport moss.confirm\nmoss.confirm.answer(None, 1, 'ja', 0)\n"),
    "answer in another chat function": ("chat.py", "\n\ndef other(c):\n    return confirm.answer(c, 1, 'ja', 0)\n"),
    "second add_reminder in receipt": (
        "receipt.py",
        "\n\ndef _other(c):\n    return scheduler.add_reminder(c, 1, 'x', None)\n",
    ),
    "add_reminder imported into receipt": ("receipt.py", "\nfrom moss.scheduler import add_reminder\n"),
    "settle from app": ("app.py", "\nfrom moss.receipt import settle\n"),
    "settle attribute elsewhere": ("scheduler.py", "\nimport moss.receipt\nmoss.receipt.settle(None, 1, 'done', 0)\n"),
    "settle in another chat function": ("chat.py", "\n\ndef other(c):\n    return receipt.settle(c, 1, 'done', 0)\n"),
    "star import of receipt": ("app.py", "\nfrom moss.receipt import *\n"),
}


@pytest.mark.parametrize("plant", list(PLANTS))
def test_c14_null_control_each_plant_fails_the_scan(tmp_path: Path, plant: str) -> None:
    copy = tmp_path / "moss"
    shutil.copytree(SRC, copy, ignore=shutil.ignore_patterns("__pycache__"))
    assert scan(copy) == []
    name, code = PLANTS[plant]
    with (copy / name).open("a") as f:
        f.write(code)
    assert scan(copy) != []


# C19: no log line carries a text, an address, a member id or a reminder id

SECRETS = ("Zahnarzt", "local", "7351", "424243")


def leaks(caplog: pytest.LogCaptureFixture) -> list[str]:
    found = []
    for r in caplog.records:
        blob = r.getMessage() + repr(r.args) + str(r.exc_text) + str(r.exc_info)
        if any(s in blob for s in SECRETS):
            found.append(blob)
    return found


def test_c19_logs_carry_nothing(w: World, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch) -> None:
    caplog.set_level(logging.DEBUG)
    w.conn.execute("INSERT INTO reminder (id, member_id, text, due_at) VALUES (424242, 7352, 'dummy', 1800009999)")
    for first, replies in [
        (SENTENCE, ["ja", "ja"]),
        (SENTENCE, ["nein"]),
        (SENTENCE, ["jo", "ja"]),
        (SENTENCE, ["Hilfe"]),
    ]:
        say(w, first)
        for i, r in enumerate(replies):
            say(w, r, delay=1 + i)
    say(w, SENTENCE)
    say(w, "ja", delay=700)
    say(w, "Erinnere mich heute um 9:01 an Zahnarzt")
    say(w, "ja", delay=300)
    say(w, SENTENCE)
    w.conn.execute("UPDATE member SET active = 0 WHERE id = ?", (M1,))
    say(w, "ja", delay=1)
    w.conn.execute("UPDATE member SET active = 1 WHERE id = ?", (M1,))
    say(w, SENTENCE)

    def boom(*a: object, **k: object) -> int:
        raise RuntimeError("Zahnarzt local 7351")

    monkeypatch.setattr(moss.scheduler, "add_reminder", boom)
    with pytest.raises(RuntimeError):
        say(w, "ja", delay=1)
    # the same failure through the real loop: only the exception type name may be logged
    say(w, SENTENCE)
    from moss.auth import Member

    class Chan:
        def __init__(self) -> None:
            self.sent: list[Outbound] = []

        def receive(self) -> Iterator[Inbound]:
            yield Inbound(CLI_LOCAL, "ja")

        def send(self, msg: Outbound) -> None:
            self.sent.append(msg)

    moss.app.run(
        Chan(),
        member_for=lambda s: Member(M1, "parent"),
        audit=lambda e, m: None,
        tick=lambda: None,
        interval=60,
        respond=lambda m, msg: chat.respond(w.conn, m.id, msg, NOW_DT),
    )
    assert any(r.getMessage().startswith("handler failed") for r in caplog.records)
    assert leaks(caplog) == []


def test_c19_null_control_a_planted_log_line_is_caught(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    logging.getLogger("moss.chat").info("saved %s", "den Zahnarzt")
    assert len(leaks(caplog)) == 1


def test_c19_the_modules_log_nothing_at_all(w: World, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    say(w, SENTENCE)
    say(w, "ja", delay=1)
    assert [r for r in caplog.records if r.name in ("moss.chat", "moss.confirm", "moss.brain", "moss.visible")] == []


def test_the_chat_module_does_not_touch_the_database_directly() -> None:
    src = (SRC / "chat.py").read_text()
    assert "execute(" not in src
    assert "sqlite3.connect" not in src


def test_confirm_connection_is_the_one_passed_in(w: World) -> None:
    other = sqlite3.connect(w.path, autocommit=True)
    try:
        say(w, SENTENCE)
        assert other.execute("SELECT count(*) FROM pending").fetchone() == (1,)
    finally:
        other.close()
    assert confirm.TTL_SECONDS == 600
