"""Part 1b: `erledigt` and `später` through `parse.snooze`, `state.command` and `chat.respond`.

Rows B6, B6c, B6d, B7, B8, B13-B13d, B14, B15, B18-B21, B34, B36, B37.
"""

import ast
import logging
import sqlite3
import time
from collections.abc import Callable, Iterator
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from confirm_world import M1, M2, MUSTER, NOW, NOW_DT, SENTENCE, World, proposal, put_row
from log_guard import leaks, watch

import moss
import moss.app
from moss import brain, chat, cli_text, confirm, protocol, receipt, scheduler, state
from moss.auth import Member
from moss.channel import Inbound, Outbound
from moss.channels.cli import CLI_LOCAL
from moss.cli_text import UNKNOWN_TEXT
from moss.parse import Unclear, parse, snooze
from moss.scheduler import TZ, tick

SRC = Path(moss.__file__).parent
DROPPED = "Das war kein ja und kein nein, darum ist nichts gespeichert.\n"
FIRST = (
    "Hallo! Ich bin moss, ein Computerprogramm, kein Mensch.\n"
    "Ich denke für euch voraus und erinnere euch. Ich bestelle nichts und schreibe nur euch beiden. "
    "Stimmt etwas nicht, schreib: zurück. Willst du zwei Stunden Ruhe, schreib: Pause\n"
    "Was dich an mir stört, schreib so: Feedback: …\n"
    "Neues gilt erst nach deinem Ja. Was alles geht, zeigt: Hilfe. Damit ich euch kennenlerne, schreib: Fragen\n"
)
BACK = "\nDoch nicht? Schreib: zurück"
RECEIPT = f"Danke, „{MUSTER}“ ist erledigt.{BACK}"
NOTHING = "Gerade wartet nichts auf dich."
FAILED = "Das Verschieben hat nicht geklappt, die Erinnerung bleibt offen."
UNCLEAR = (
    "Wie lange soll ich warten? Es geht von 5 Minuten bis 24 Stunden, zum Beispiel: später 2 Stunden. "
    "Sagst du nichts dazu, sind es 30 Minuten."
)


def later(when: str, text: str = MUSTER) -> str:
    return f"Gut, ich melde mich am {when} noch einmal: „{text}“."


@pytest.fixture(autouse=True)
def _logs_stay_clean(caplog: pytest.LogCaptureFixture) -> Iterator[None]:
    """B36: whatever a test does, nothing it logs carries a text, an address or an id."""
    watch(caplog)
    yield
    assert leaks(caplog) == []


@pytest.fixture
def w(tmp_path: Path) -> Iterator[World]:
    world = World(tmp_path)
    yield world
    world.close()


@pytest.fixture
def fresh(tmp_path: Path) -> Iterator[World]:
    world = World(tmp_path, greeted=False)
    yield world
    world.close()


def say(w: World, text: str, delay: int = 0, member: int = M1) -> str:
    out = chat.respond(w.conn, member, Inbound(CLI_LOCAL, text), NOW_DT + timedelta(seconds=delay))
    assert len(out) == 1
    assert out[0].recipient == CLI_LOCAL
    return out[0].text


def receipts(w: World) -> list[tuple[int, str, int]]:
    return w.reader.execute("SELECT reminder_id, kind, at FROM receipt ORDER BY reminder_id").fetchall()


def copies(w: World) -> list[tuple[int, int, str, int, int | None]]:
    """Every reminder row after the first one."""
    return w.reader.execute(
        "SELECT id, member_id, text, due_at, done_at FROM reminder WHERE id > 1 ORDER BY id"
    ).fetchall()


def all_reminders(w: World) -> int:
    return w.reader.execute("SELECT count(*) FROM reminder").fetchone()[0]


def sent_texts(w: World, now: int) -> list[str]:
    sent: list[Outbound] = []
    tick(w.conn, now, "cli", None, sent.append)
    return [m.text for m in sent]


# B6, B6c, B6d: the words

DONE_TEXTS = ["ERLEDIGT!", "okay", "Ｏｋ"]
UNCLEAR_TEXTS = ["später 0 min", "später um 15 Uhr", "später 1,5 h"]
NOT_WORDS = ["erledigt?", "Erinnere mich später an den Zahnarzt"]
CLOCK = NOW_DT + timedelta(seconds=59)


@pytest.mark.parametrize("text", DONE_TEXTS)
def test_b6_done_words_are_a_done_command_and_no_snooze(text: str) -> None:
    assert state.command(text) == "done"
    assert snooze(text, CLOCK) is None


@pytest.mark.parametrize("text", NOT_WORDS)
def test_b6c_neither_a_command_nor_a_snooze(text: str) -> None:
    assert state.command(text) is None
    assert snooze(text, CLOCK) is None


def test_b6c_a_sentence_with_later_inside_goes_to_the_parser() -> None:
    got = parse("Erinnere mich später an den Zahnarzt", CLOCK)
    assert isinstance(got, Unclear)


@pytest.mark.parametrize("text", ["später"])
def test_b6d_the_word_sets_are_disjoint(text: str) -> None:
    assert not (state.command(text) is not None and snooze(text, CLOCK) is not None)


def test_b6d_null_control_a_planted_later_word_in_the_done_set_is_caught(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(state, "_DONE_WORDS", frozenset({*state._DONE_WORDS, "später"}))
    assert state.command("später") == "done"
    assert snooze("später", CLOCK) is not None  # both at once: the disjointness test above would be red


# B7: linear time


def _inputs(n: int) -> list[str]:
    return [
        " " * (2 * n),
        "ok" + " ." * n + "x",
        "später" + " ." * n + "x",
        "," * (2 * n) + "laterx",
        "erledigt" + ", " * n + "bitte",
        "später" + ", " * n + "bitte",
    ]


def _both(text: str) -> object:
    return state.command(text), snooze(text, CLOCK)


def _best(inputs: list[str]) -> float:
    runs = []
    for _ in range(3):
        start = time.perf_counter()
        for _ in range(5):
            for text in inputs:
                _both(text)
        runs.append(time.perf_counter() - start)
    return min(runs)


def test_b7_long_inputs_are_linear() -> None:
    long_inputs, short_inputs = _inputs(2048), _inputs(204)
    got = [_both(t) for t in long_inputs]
    assert got[:4] == [(None, None)] * 4
    assert got[4][0] == "done"
    assert got[5][0] is None
    assert _best(long_inputs) < 40 * _best(short_inputs)


# B8: no word comparison outside state.py and parse.py

VOCAB = {"pause", "stopp", "stop", "weiter", "erledigt", "ok", "okay", "gemacht", "später", "spaeter"}
VOCAB_NAMES = {"_PAUSE_WORDS", "_DONE_WORDS", "_LATER_WORDS"}
INPUT_NAMES = {"text", "message", "reply"}
WRAPPERS = {"strip", "lower", "casefold", "lstrip", "rstrip", "upper"}


def _words_in(node: ast.AST) -> bool:
    for n in ast.walk(node):
        if isinstance(n, ast.Constant) and isinstance(n.value, str) and n.value in VOCAB:
            return True
        if isinstance(n, ast.Name) and n.id in VOCAB_NAMES:
            return True
    return False


def _is_input(node: ast.AST, strict: bool) -> bool:
    """A name `text`/`message`/`reply` or an attribute `.text`, also inside `.strip()` and the like (no data flow)."""
    if not strict:
        return True
    while isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in WRAPPERS:
        node = node.func.value
    return (isinstance(node, ast.Name) and node.id in INPUT_NAMES) or (
        isinstance(node, ast.Attribute) and node.attr == "text"
    )


def word_compares(source: str, strict: bool = True) -> list[int]:
    """Lines of comparisons (`==`, `in`, `match`) between a command word and an input operand."""
    hits = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Compare):
            sides = [node.left, *node.comparators]
            if any(_is_input(s, strict) for s in sides) and any(_words_in(s) for s in sides):
                hits.append(node.lineno)
        elif isinstance(node, ast.Match) and _is_input(node.subject, strict):
            if any(isinstance(c, ast.Constant) and c.value in VOCAB for p in node.cases for c in ast.walk(p.pattern)):
                hits.append(node.lineno)
    return hits


@pytest.mark.parametrize("name", ["chat.py", "app.py", "confirm.py", "receipt.py", "scheduler.py"])
def test_b8_no_word_comparison_of_the_input_outside_state_and_parse(name: str) -> None:
    assert word_compares((SRC / name).read_text()) == []


@pytest.mark.parametrize("name", ["state.py"])
def test_b8_positive_control_the_scan_sees_the_real_owners(name: str) -> None:
    assert len(word_compares((SRC / name).read_text(), strict=False)) >= 1


@pytest.mark.parametrize(
    "plant",
    ["x = reply.strip() in {'später'}\n", "match text:\n    case 'weiter':\n        pass\n"],
)
def test_b8_null_control_each_planted_comparison_is_caught(plant: str) -> None:
    assert word_compares(plant) != []


@pytest.mark.parametrize("fine", ["x = command == 'pause'\n"])
def test_b8_the_foreign_occurrences_are_no_hits(fine: str) -> None:
    assert word_compares(fine) == []


# B13b to B13d: the duration (the unit tests; the sentences through the chat follow below)

START = NOW  # 09:00:00: the minute start of CLOCK (09:00:59)


@pytest.mark.parametrize(
    ("text", "seconds"),
    [("später in 2 Stunden", 7200), ("später eine Stunde", 3600)],
)
def test_b13b_the_duration_counts_from_the_minute_start(text: str, seconds: int) -> None:
    got = snooze(text, CLOCK)
    assert isinstance(got, datetime)
    assert got.timestamp() == START + seconds
    assert got.second == 0
    assert got.utcoffset() is not None


@pytest.mark.parametrize("text", ["Später bitte"])
def test_b13_no_duration_is_thirty_minutes_from_the_minute_start(text: str) -> None:
    got = snooze(text, CLOCK)
    assert isinstance(got, datetime)
    assert got.timestamp() == START + 1800  # 09:30:00: rounded to the full minute, like the paths with a duration
    assert got.second == 0
    assert got.timestamp() == CLOCK.timestamp() - 59 + scheduler.SNOOZE_DEFAULT_SECONDS


@pytest.mark.parametrize("text", UNCLEAR_TEXTS)
def test_b13c_an_unusable_duration_is_unclear_never_guessed(text: str) -> None:
    assert snooze(text, CLOCK) == Unclear("time")


@pytest.mark.parametrize("text", ["später 1 Stunde"])
def test_b13c_null_control_the_valid_neighbours_are_not_unclear(text: str) -> None:
    assert isinstance(snooze(text, CLOCK), datetime)


@pytest.mark.parametrize(
    ("text", "seconds"),
    [("später 5 min", 300), ("später 24 h", 86400)],
)
def test_b13d_the_inclusive_bounds(text: str, seconds: int) -> None:
    got = snooze(text, CLOCK)
    assert isinstance(got, datetime)
    assert got.timestamp() == START + seconds


@pytest.mark.parametrize("text", ["später 4 min", "später 25 h"])
def test_b13d_outside_the_bounds(text: str) -> None:
    assert snooze(text, CLOCK) == Unclear("time")


def test_b13d_the_bound_is_measured_from_the_minute_start_not_from_now() -> None:
    # 5 min at 09:00:59 is 09:05:00: 241 s from now but 300 s from the minute start: valid
    got = snooze("später 5 min", CLOCK)
    assert isinstance(got, datetime)
    assert got.timestamp() - CLOCK.timestamp() == 241


def test_b13d_the_bounds_are_the_named_constants() -> None:
    assert (scheduler.SNOOZE_MIN_SECONDS, scheduler.SNOOZE_MAX_SECONDS, scheduler.SNOOZE_DEFAULT_SECONDS) == (
        300,
        86400,
        1800,
    )


def test_a_later_word_followed_by_a_long_rest_is_no_snooze_sentence() -> None:
    assert snooze("später " + "x" * 24, CLOCK) == Unclear("time")  # a rest of 24 characters still counts
    assert snooze("später " + "x" * 25, CLOCK) is None


def test_snooze_needs_an_aware_now() -> None:
    with pytest.raises(ValueError):
        snooze("später", datetime(2027, 1, 15, 9, 0))


def test_snooze_works_across_the_spring_gap() -> None:
    before_gap = datetime(2027, 3, 28, 1, 30, tzinfo=TZ)  # 00:30 UTC, half an hour before the clocks jump
    got = snooze("später 2 h", before_gap)
    assert isinstance(got, datetime)
    assert got.timestamp() == before_gap.timestamp() + 7200
    assert got.astimezone(TZ).hour == 4


# B13: the sentence through the chat


def test_b13_later_without_a_duration_makes_a_copy_in_thirty_minutes(w: World) -> None:
    put_row(w.conn, 1, NOW - 10)
    assert say(w, "später") == later("Fr, 15.01.2027 um 09:30 Uhr")
    assert receipts(w) == [(1, "later", NOW)]
    assert copies(w) == [(2, M1, MUSTER, NOW + 1800, None)]
    assert sent_texts(w, NOW + 1799) == []
    assert sent_texts(w, NOW + 1800) == [f"Erinnerung: {MUSTER}"]


def calls_of(w: World, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    log: list[str] = []
    for mod, name in (
        (state, "first_contact"),
        (state, "paused_until"),
        (state, "pause"),
        (state, "resume"),
        (confirm, "answer"),
        (confirm, "offer"),
        (receipt, "settle"),
    ):
        real = getattr(mod, name)

        def wrapped(*a: object, _real: Callable[..., object] = real, _name: str = name, **k: object) -> object:
            log.append(_name)
            return _real(*a, **k)

        monkeypatch.setattr(mod, name, wrapped)
    return log


@pytest.mark.parametrize(("text", "waiting"), [("später 0 min", True), ("später um 15 Uhr", False)])
def test_b13c_unclear_asks_back_and_touches_nothing(
    w: World, monkeypatch: pytest.MonkeyPatch, text: str, waiting: bool
) -> None:
    if waiting:
        put_row(w.conn, 1, NOW - 10)
    monkeypatch.setattr(protocol, "before", lambda *_: None)  # it only reads what is private, for the filter
    log = calls_of(w, monkeypatch)
    statements: list[str] = []
    w.conn.set_trace_callback(statements.append)
    assert say(w, text, delay=59) == UNCLEAR
    w.conn.set_trace_callback(None)
    assert log == ["first_contact", "paused_until", "answer"]
    assert receipts(w) == []
    assert all_reminders(w) == (1 if waiting else 0)
    assert [x for x in statements if "receipt" in x or "FROM reminder" in x or "INTO reminder" in x] == []


# erledigt through the chat


def test_b9_the_reply_names_what_is_still_open(w: World) -> None:
    put_row(w.conn, 1, NOW - 100, text="Brot Muster")
    put_row(w.conn, 2, NOW - 50)
    assert say(w, "erledigt") == RECEIPT
    assert say(w, "erledigt", delay=1) == "Ist „Brot Muster“ erledigt?"  # no longer the last text
    assert receipts(w) == [(2, "done", NOW)]
    assert say(w, "ja", delay=2) == f"Danke, „Brot Muster“ ist erledigt.{BACK}"


@pytest.mark.parametrize("text", ["erledigt", "später"])
def test_b10_b12_nothing_waiting_says_so(w: World, text: str) -> None:
    assert say(w, text) == NOTHING
    put_row(w.conn, 1, NOW - 10, member=M1)
    assert say(w, text, member=M2) == NOTHING
    assert receipts(w) == []
    assert all_reminders(w) == 1


# B14


def test_b14_a_copy_that_cannot_be_added_leaves_the_reminder_open(w: World) -> None:
    put_row(w.conn, 1, NOW - 10, text="Zahnarzt\nMuster")
    assert say(w, "später") == FAILED
    assert receipts(w) == []
    assert all_reminders(w) == 1
    assert say(w, "erledigt", delay=1) == "Ist „Zahnarzt\nMuster“ erledigt?"
    assert say(w, "ja", delay=2) == f"Danke, „Zahnarzt\nMuster“ ist erledigt.{BACK}"


def test_b14_a_failing_settle_propagates_without_a_reply(w: World, monkeypatch: pytest.MonkeyPatch) -> None:
    put_row(w.conn, 1, NOW - 10)

    def boom(*_a: object, **_k: object) -> object:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(receipt, "settle", boom)
    for text in ("erledigt", "später"):
        with pytest.raises(sqlite3.OperationalError):
            say(w, text)
    assert receipts(w) == []


# B15


def test_b15_two_laters_in_a_row_make_one_copy_and_a_chain_needs_a_sent_copy(w: World) -> None:
    put_row(w.conn, 1, NOW - 10)
    assert say(w, "später").startswith("Gut, ich melde mich")
    assert say(w, "später", delay=1) == NOTHING
    assert [c[0] for c in copies(w)] == [2]
    assert sent_texts(w, NOW + 1800) == [f"Erinnerung: {MUSTER}"]
    assert say(w, "später", delay=1801) == later("Fr, 15.01.2027 um 10:00 Uhr")
    assert [c[0] for c in copies(w)] == [2, 3]
    assert receipts(w) == [(1, "later", NOW), (2, "later", NOW + 1801)]


# B18: the pause


def test_b18_a_paused_member_can_answer_and_the_copy_waits_for_the_end(w: World) -> None:
    put_row(w.conn, 1, NOW - 10)
    say(w, "Pause")
    assert receipts(w) == []
    assert say(w, "später 2 h", delay=10).startswith("Gut, ich melde mich")
    assert say(w, "erledigt", delay=11) == NOTHING  # R1 is settled with the snooze
    assert w.state() == (NOW, 0)
    assert sent_texts(w, NOW + 7199) == []  # the copy is due at 11:00, but the pause lasts to 11:00
    assert sent_texts(w, NOW + 7200) == [f"Erinnerung: {MUSTER}"]


def test_b18_null_control_the_other_member_gets_the_copy_on_time(w: World) -> None:
    put_row(w.conn, 1, NOW - 10, member=M1)
    put_row(w.conn, 2, NOW - 10, member=M2, text="Brot Muster")
    say(w, "Pause", member=M1)
    say(w, "später 5 min", delay=1, member=M2)
    say(w, "später 5 min", delay=1, member=M1)
    sent: list[Outbound] = []
    tick(w.conn, NOW + 301, "cli", None, sent.append)
    assert [(m.recipient.id, m.text) for m in sent] == [("other", "Erinnerung: Brot Muster")]


# B19: an open offer is never answered by a receipt word


@pytest.mark.parametrize("text", ["später 2 h"])
def test_b19_a_receipt_word_after_an_offer_drops_it_and_does_nothing_else(w: World, text: str) -> None:
    put_row(w.conn, 1, NOW - 10)
    assert say(w, SENTENCE, delay=1).startswith("Soll ich dich am")
    assert say(w, text, delay=2) == DROPPED + UNKNOWN_TEXT
    assert w.pending() == []
    assert receipts(w) == []
    assert all_reminders(w) == 1


def test_b19_ok_is_the_yes_to_the_offer_and_leaves_the_reminder(w: World) -> None:
    put_row(w.conn, 1, NOW - 10)
    say(w, SENTENCE, delay=1)
    assert say(w, "ok", delay=2).startswith("Gut, ich erinnere dich am ")
    assert receipts(w) == []


def test_b19_an_old_offer_is_dropped_the_same_way(w: World) -> None:
    put_row(w.conn, 1, NOW - 10)
    say(w, SENTENCE)
    assert say(w, "erledigt", delay=601) == DROPPED + UNKNOWN_TEXT
    assert receipts(w) == []
    assert say(w, "erledigt", delay=602) == f"Ist „{MUSTER}“ erledigt?" and receipts(w) == []
    assert say(w, "ja", delay=603) == RECEIPT


def test_b19_null_control_the_same_word_without_an_offer_settles(w: World) -> None:
    put_row(w.conn, 1, NOW - 10)
    assert say(w, "ok", delay=2) == RECEIPT


# B20: order of the calls


def test_b20_the_order_of_the_calls_and_the_only_writes_after_answer(w: World, monkeypatch: pytest.MonkeyPatch) -> None:
    put_row(w.conn, 1, NOW - 10)
    log = calls_of(w, monkeypatch)
    statements: list[str] = []
    seen_parse: list[str] = []
    real_parse = brain.parse
    monkeypatch.setattr(brain, "parse", lambda t, n: seen_parse.append(t) or real_parse(t, n))
    w.conn.set_trace_callback(statements.append)
    say(w, "erledigt")
    w.conn.set_trace_callback(None)
    assert log == ["first_contact", "paused_until", "answer", "settle"]
    assert seen_parse == []
    after = statements[[i for i, s in enumerate(statements) if s.startswith("BEGIN")][1] :]
    verbs = [
        s.split(None, 3)[0:3] for s in after if s.split(None, 1)[0] in ("BEGIN", "INSERT", "UPDATE", "DELETE", "COMMIT")
    ]
    noted = [["DELETE", "FROM", "undo"], ["INSERT", "INTO", "undo"]]
    assert verbs == [["BEGIN", "IMMEDIATE"], ["INSERT", "INTO", "receipt"], *noted, ["COMMIT"]]


@pytest.mark.parametrize("setup", ["saved", "expired"])
def test_b20_an_early_outcome_of_answer_runs_no_settle(w: World, monkeypatch: pytest.MonkeyPatch, setup: str) -> None:
    put_row(w.conn, 1, NOW - 10)
    confirm.offer(w.conn, M1, proposal(), NOW)
    log = calls_of(w, monkeypatch)
    say(w, {"saved": "ja", "discarded": "nein", "expired": "ja"}[setup], delay=601 if setup == "expired" else 60)
    assert log == ["first_contact", "paused_until", "answer"]


# B21: a failing settle is audited by the loop


def test_b21_a_failing_settle_is_a_failed_handler_in_the_real_loop(
    w: World, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    put_row(w.conn, 1, NOW - 10)

    def boom(*_a: object, **_k: object) -> object:
        raise sqlite3.OperationalError("database is locked Zahnarzt local 7351")

    monkeypatch.setattr(receipt, "settle", boom)
    events: list[str] = []

    class Chan:
        def __init__(self) -> None:
            self.sent: list[Outbound] = []

        def receive(self) -> Iterator[Inbound]:
            yield Inbound(CLI_LOCAL, "erledigt")

        def send(self, msg: Outbound) -> None:
            self.sent.append(msg)

    chan = Chan()
    moss.app.run(
        chan,
        member_for=lambda s: Member(M1, "parent"),
        audit=lambda e, m: events.append(e),
        tick=lambda: None,
        interval=60,
        respond=lambda m, msg: chat.respond(w.conn, m.id, msg, NOW_DT),
    )
    assert events == ["accepted", "handler_failed"]
    assert chan.sent == []
    assert any(r.getMessage() == "handler failed: OperationalError" for r in caplog.records)


# B34: the texts


def test_b34_the_new_texts_are_exact() -> None:
    assert cli_text.RECEIPT_TEXT == "Danke, „{text}“ ist erledigt."
    assert cli_text.OPEN_NOTE == " Noch offen: {n}."
    assert cli_text.LATER_TEXT == "Gut, ich melde mich am {when} noch einmal: „{text}“."
    assert cli_text.SNOOZE_UNCLEAR_TEXT == UNCLEAR
    assert cli_text.NOTHING_OPEN_TEXT == NOTHING
    assert cli_text.LATER_FAILED_TEXT == FAILED


def test_b34_the_numbers_in_the_texts_come_from_the_constants() -> None:
    minutes = scheduler.SNOOZE_DEFAULT_SECONDS // 60
    low = scheduler.SNOOZE_MIN_SECONDS // 60
    high = scheduler.SNOOZE_MAX_SECONDS // 3600
    assert f"Sagst du nichts dazu, sind es {minutes} Minuten." in cli_text.SNOOZE_UNCLEAR_TEXT
    assert f"Es geht von {low} Minuten bis {high} Stunden, zum Beispiel" in cli_text.SNOOZE_UNCLEAR_TEXT
    assert f"nach {minutes} Minuten noch einmal" in cli_text.HELP_ALL_TEXT


def test_b34_null_control_the_derivation_sees_a_changed_constant(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(scheduler, "SNOOZE_DEFAULT_SECONDS", 1200)
    assert (
        f"Sagst du nichts dazu, sind es {scheduler.SNOOZE_DEFAULT_SECONDS // 60} Minuten."
        not in cli_text.SNOOZE_UNCLEAR_TEXT
    )


# B36: the guard fixture above works on every test of this file


def test_b36_null_control_a_planted_log_line_is_caught(caplog: pytest.LogCaptureFixture) -> None:
    logging.getLogger("moss.chat").info("receipt %s", "Zahnarzt Muster")
    assert len(leaks(caplog)) == 1
    caplog.clear()  # the autouse guard must not fail this very test


def test_b36_the_modules_log_nothing_in_the_receipt_path(w: World, caplog: pytest.LogCaptureFixture) -> None:
    put_row(w.conn, 1, NOW - 10)
    say(w, "später")
    say(w, "erledigt")
    say(w, "später 1 Tag")
    assert [r for r in caplog.records if r.name in ("moss.chat", "moss.receipt", "moss.parse")] == []


# B37: the text is only ever bound


@pytest.mark.parametrize("text", ["Zahnarzt'; DROP TABLE reminder; --"])
def test_b37_a_text_with_sql_characters_comes_back_unchanged(w: World, text: str) -> None:
    put_row(w.conn, 1, NOW - 10, text=text)
    assert say(w, "später 20 min", delay=59) == later("Fr, 15.01.2027 um 09:20 Uhr", text)
    assert say(w, "erledigt", delay=60) == NOTHING
    sent = sent_texts(w, NOW + 1200)
    assert sent == [f"Erinnerung: {text}"]
    assert say(w, "später", delay=1201) == later("Fr, 15.01.2027 um 09:50 Uhr", text)


def fstring_names(source: str) -> list[str]:
    """The names inside every f-string of `source`; an f-string over anything but a plain name reads `?`."""
    names = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.FormattedValue):
            names.append(node.value.id if isinstance(node.value, ast.Name) else "?")
    return names


def test_b37_receipt_formats_only_the_shared_condition_into_sql() -> None:
    names = fstring_names((SRC / "receipt.py").read_text())
    assert set(names) <= {"UNRECEIPTED", "NAMED_SECONDS"}
    assert "UNRECEIPTED" in names  # positive control: the scan sees the real f-string


def test_b37_null_control_a_planted_message_value_in_an_fstring_is_caught() -> None:
    assert fstring_names('q = f"SELECT {text} FROM t"\n') == ["text"]
    assert fstring_names('q = f"SELECT {msg.text}"\n') == ["?"]


# A snooze sentence is short: a long raw text is no snooze and is never normalised (NFKC can blow a text up)


def test_a_huge_text_is_cut_before_the_normalisation(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[int] = []
    real = state.normalize
    monkeypatch.setattr(state, "normalize", lambda t: seen.append(len(t)) or real(t))
    started = time.thread_time()
    assert snooze("ﷺ" * 1_000_000, CLOCK) is None  # one U+FDFA becomes 18 characters under NFKC
    assert time.thread_time() - started < 0.5
    assert seen == []


@pytest.mark.parametrize(("length", "is_snooze"), [(64, True), (65, False)])
def test_the_text_cap_is_64_characters(length: int, is_snooze: bool) -> None:
    text = "später 2 h".ljust(length)
    assert len(text) == length
    assert (snooze(text, CLOCK) is not None) is is_snooze


def test_a_comma_after_the_first_word_is_no_snooze_sentence() -> None:
    assert snooze("später, 2 h", CLOCK) is None  # kept as it is (pilot week: watch it)
    assert snooze("später. 2 h", CLOCK) is None
