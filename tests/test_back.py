"""Part W8-0: `zurück`, a choice of several things, the receipt before the time, yes without "ja", and migration 14.

The answers go through `chat.respond`. What only a later part will start is started here by its function.
"""

import re
from collections.abc import Callable, Iterator
from datetime import date, datetime
from pathlib import Path
from typing import Any

import pytest
from confirm_world import M1, M2, NOW, SENTENCE, World, put_row
from llm_world import NO_MATCH
from memory_world import active, dump, plan, rhythm, step, stock
from test_chat_family import Talk
from test_keep import in_file, rows, steps_of, v12_store
from test_notify import Live

from moss import chat, cli_text, confirm, keep, memory, receipt, scheduler, store
from moss.memory import Option

SOON = NOW + 3 * 3600
TODAY = date(2027, 1, 15)
BUFFET = plan(
    "Sommerfest", steps=tuple(step(text, due_on=TODAY) for text in ("Buffet planen", "Kuchen backen", "Zelt leihen"))
)


@pytest.fixture
def t(tmp_path: Path) -> Iterator[Talk]:
    talk = Talk(tmp_path)
    yield talk
    talk.w.close()


def without_undo(talk: Talk) -> list[str]:
    """Every row but what only `zurück` needs and the counters: a number is never given twice."""
    kept = [line for line in dump(talk.conn) if line.startswith("INSERT")]
    return [line for line in kept if not re.search(r"\"(undo|nudge|sqlite_sequence)\"|'reminder-last'", line)]


def a_plan(talk: Talk) -> list[int]:
    number = active(talk.conn, BUFFET)
    return [one.id for one in steps_of(talk.conn, number) if one.id is not None]


def ask(talk: Talk, *options: Option, member: int = M1) -> None:
    """moss shows these things, as a later part will."""
    talk.now += 1
    assert confirm.ask_choice(talk.conn, member, options, NOW + talk.now)
    receipt.note_text(member, receipt.LastText("choice", NOW + talk.now))


# ---- every change and its way back -------------------------------------------------------------------------------


def through(change: Callable[[Any, int, int], object]) -> Callable[[Talk, list[int]], None]:
    """What a later part will do at once, inside one message."""

    def do(talk: Talk, steps: list[int]) -> None:
        talk.now += 1
        with memory.one_operation(talk.conn, M1):
            change(talk.conn, steps[0], NOW + talk.now)

    return do


def typed(*texts: str) -> Callable[[Talk, list[int]], None]:
    def do(talk: Talk, steps: list[int]) -> None:
        talk.all(*(text.format(steps[0]) for text in texts))

    return do


FEED, BIN, RANG, LATER = 101, 102, 1, 2
WAYS: dict[str, tuple[Callable[[Talk, list[int]], None], str]] = {
    "done": (typed("erledigt {}"), "ist wieder offen."),
    "dropped": (typed("streiche {}", "ja"), "ist wieder offen."),
    "moved": (typed("verschiebe {} auf 05.02.2027"), "liegt wieder auf"),
    "taken": (typed("ich {}"), "ist wieder"),
    "waits": (through(lambda c, s, now: keep.set_wait(c, M1, s, date(2027, 1, 20), "Oma", now)), "wartet nicht mehr."),
    "reminder done": (typed("erledigt"), "„Milch“ ist wieder offen."),
    "reminder later": (typed("später 30 min"), "die neue Erinnerung entfällt."),
    "reminder before its time": (
        through(lambda c, s, now: receipt.settle(c, M1, "done", now, only=LATER)),
        "„Brot“ ist wieder offen.",
    ),
    "for the other": (
        through(lambda c, s, now: keep.remind_other(c, M1, "Schuhe", SOON, now)),
        "Zurückgenommen, falls sie noch nicht draußen war.",
    ),
    "stock": (through(lambda c, s, now: keep.set_stock(c, M1, entry(c, "stock"), 1, now)), "gilt wieder"),
    "rhythm": (
        through(lambda c, s, now: keep.set_done_on(c, M1, entry(c, "rhythm"), date(2027, 1, 20), now)),
        "ist wieder offen.",
    ),
    "appointment": (
        through(lambda c, s, now: keep.say_date(c, M1, "Zoo", date(2027, 1, 22), now)),
        "gilt wieder",
    ),
}


def entry(conn: Any, kind: Any) -> int:
    [found] = memory.entries(conn, M1, kind, "active")
    return found.id


@pytest.mark.parametrize("way", WAYS)
def test_zurueck_brings_back_everything_as_it_was(t: Talk, way: str) -> None:
    steps = a_plan(t)
    active(t.conn, stock())
    active(t.conn, rhythm())
    t.conn.execute("INSERT INTO calendar (id, source_id, member_id, read_at) VALUES (1, 'familie', NULL, 5)")
    t.conn.execute("INSERT INTO appointment VALUES (1, '2027-01-22', NULL, '15:30', 'Zoo')")
    put_row(t.conn, RANG, NOW - 60, text="Milch")
    t.conn.execute("INSERT INTO reminder (id, member_id, text, due_at) VALUES (?, ?, 'Brot', ?)", (LATER, M1, SOON))
    before = without_undo(t)
    change, said = WAYS[way]
    change(t, steps)
    changed = without_undo(t)
    assert changed != before
    t.say("Hilfe")  # changes nothing, so it does not stand in the way
    assert t.say("zurück", member=M2) == cli_text.NOTHING_BACK_TEXT  # only the one who did it
    assert without_undo(t) == changed
    assert said in t.say("zurück")
    assert without_undo(t) == before
    assert t.say("zurück") == cli_text.NOTHING_BACK_TEXT


def test_zurueck_opens_the_plan_again_that_the_last_step_has_finished(t: Talk) -> None:
    number = active(t.conn, plan(steps=(step(due_on=TODAY),)))
    [only] = [one.id for one in steps_of(t.conn, number)]
    t.say(f"erledigt {only}")
    assert [e.id for e in memory.entries(t.conn, M1, "plan", "done")] == [number]
    t.say("zurück")
    assert [e.id for e in memory.entries(t.conn, M1, "plan", "active")] == [number]


def test_two_messages_in_one_second_are_two(t: Talk) -> None:
    first, second, third = a_plan(t)
    t.say(f"erledigt {first}")
    t.now -= 1
    t.say(f"erledigt {second} und {third}")
    t.say("zurück")
    assert [one.status for one in steps_of(t.conn, 1)] == ["done", "open", "open"]


def test_what_the_other_one_changed_since_stays(t: Talk) -> None:
    first, *_ = a_plan(t)
    t.say(f"verschiebe {first} auf 05.02.2027")
    t.say(f"verschiebe {first} auf 08.02.2027", member=M2)
    before = without_undo(t)
    assert t.say("zurück") == f"{first} „Buffet planen“ hat sich inzwischen geändert, ich lasse es so."
    assert without_undo(t) == before


def test_wrong_is_the_way_back_for_ten_minutes_only(t: Talk) -> None:
    first, *_ = a_plan(t)
    t.say(f"erledigt {first}")
    t.wait(601)
    t.say("stimmt nicht", *UNREAD, NO_MATCH)
    assert steps_of(t.conn, 1)[0].status == "done"
    t.all("zurück", f"erledigt {first}")
    assert t.say("stimmt nicht").startswith("Zurückgenommen.")
    assert steps_of(t.conn, 1)[0].status == "open"


def test_an_answer_to_a_plan_that_is_younger_goes_first(t: Talk) -> None:
    first, *_ = a_plan(t)
    asks = active(t.conn, plan("Fasching", questions=("Wer kommt?",)))
    t.say(f"erledigt {first}")
    t.say(f"antwort {asks} a: Oma")
    t.say("zurück")
    assert steps_of(t.conn, 1)[0].status == "done"


def test_the_other_parent_reads_that_it_is_open_again_only_if_they_read_it_was_done(t: Talk) -> None:
    first, second, _ = a_plan(t)
    for number, is_read in ((first, False), (second, True)):
        t.now += 1
        with memory.one_operation(t.conn, M1):
            memory.change_step(t.conn, M1, number, "done", NOW + t.now)
            assert keep.report(t.conn, M1, number, "done", NOW + t.now)
        if is_read:
            keep.reports_told(t.conn, M2, [number])
        t.say("zurück")
        assert [one.what for one in keep.reports(t.conn, M2)] == (["reopened"] if is_read else [])


def test_who_did_it_is_gone_after_a_day_and_after_a_week(world: World) -> None:
    live = Live(world)
    number = active(world.conn, BUFFET)
    first = steps_of(world.conn, number)[0].id
    assert first is not None
    began = int(datetime(2027, 1, 15, 12, tzinfo=scheduler.TZ).timestamp())
    memory.change_step(world.conn, M1, first, "done", began)
    assert keep.report(world.conn, M1, first, "done", began)
    world.conn.execute("UPDATE step SET status = 'dropped' WHERE id = ?", (first,))  # no briefing tells it
    live.go("01-16 11:59")
    assert [len(rows(live.w.conn, name)) for name in ("undo", "report")] == [1, 1]
    live.go("01-16 12:01")
    assert [len(rows(live.w.conn, name)) for name in ("undo", "report")] == [0, 1]
    live.go("01-22 12:01")
    assert [len(rows(live.w.conn, name)) for name in ("undo", "report")] == [0, 0]


@pytest.fixture
def world(tmp_path: Path) -> Iterator[World]:
    w = World(tmp_path)
    yield w
    w.close()


# ---- a choice ----------------------------------------------------------------------------------------------------

UNREAD = (chat.brain.Reading("unklar", None, None),)


@pytest.mark.parametrize(
    ("text", "done"),
    [("die 2", [1]), ("1 und 3", [0, 2]), ("alle", [0, 1, 2]), ("keins", [])],
)
def test_the_number_shown_wins_and_only_what_is_named_is_done(t: Talk, text: str, done: list[int]) -> None:
    steps = a_plan(t)
    ask(t, *(Option("done", step_id=n) for n in steps))
    t.say(text)
    assert [n for n, one in enumerate(steps_of(t.conn, 1)) if one.status == "done"] == done
    assert confirm.choice(t.conn, M1, NOW + t.now) is None
    if done:
        t.say("zurück")  # all of it together
        assert {one.status for one in steps_of(t.conn, 1)} == {"open"}


@pytest.mark.parametrize("between", ["ten minutes", "a reminder", "another message", "it never arrived"])
def test_a_number_after_that_strikes_nothing(t: Talk, between: str) -> None:
    steps = a_plan(t)
    ask(t, *(Option("drop", step_id=n) for n in steps))
    if between == "ten minutes":
        t.wait(601)
    elif between == "a reminder":
        t.now += 1
        t.conn.execute("INSERT INTO reminder (member_id, text, due_at) VALUES (?, 'Milch', ?)", (M1, NOW + t.now))
        scheduler.tick(t.conn, NOW + t.now, "cli", None, lambda msg: None)
    elif between == "it never arrived":
        confirm.drop_since(t.conn, M1, NOW + t.now)  # as `late.lost` does
        receipt.unsaid(M1, NOW + t.now)
    else:
        t.say("Hilfe")
    t.say("1", *(() if between == "ten minutes" else UNREAD))
    assert {one.status for one in steps_of(t.conn, 1)} == {"open"}


def test_a_thing_of_the_choice_that_is_done_meanwhile_is_named(t: Talk) -> None:
    first, second, _ = a_plan(t)
    ask(t, Option("done", step_id=first), Option("done", step_id=second))
    t.say(f"erledigt {first}", member=M2)
    said = t.say("beide")
    assert f"{first} „Buffet planen“ ist schon erledigt." in said and f"Erledigt: {second} „Kuchen backen“." in said


# ---- yes, no and `erledigt` --------------------------------------------------------------------------------------


def test_a_thumb_of_any_colour_is_a_yes_and_with_more_it_is_none(t: Talk) -> None:
    t.all(SENTENCE, "👍🏽")
    assert len(t.w.reminders()) == 1
    t.say(SENTENCE)
    t.say("👍🏽 aber später", *UNREAD)
    assert len(t.w.reminders()) == 1


def test_ok_after_something_moss_sent_by_itself_is_asked_about(t: Talk) -> None:
    t.say(SENTENCE)
    t.now += 1
    receipt.note_text(M1, receipt.LastText("daily", NOW + t.now))
    before = dump(t.conn)
    assert t.say("ok") == cli_text.UNSURE_ALARM_TEXT.format(text="den Zahnarzt")
    assert dump(t.conn) == before
    assert t.say("ja").startswith("Gespeichert: ")


def test_ok_forgets_nothing(t: Talk) -> None:
    first = active(t.conn, stock())
    t.now += 1
    assert confirm.ask(t.conn, M1, "forget", NOW + t.now, entry_id=first)
    assert t.say("ok") == cli_text.UNSURE_FORGET_TEXT
    assert memory.entry(t.conn, M1, first) is not None
    assert t.say("ja").startswith("Vergessen.")


def test_done_is_no_answer_to_an_offer_and_lets_it_stand(t: Talk) -> None:
    put_row(t.conn, 1, NOW - 60, text="Milch")
    t.say(SENTENCE)
    before = dump(t.conn)
    assert t.say("erledigt").startswith(cli_text.ASKED_ABOVE_TEXT)
    assert dump(t.conn) == before
    assert t.say("ja").startswith("Gespeichert: ")


def test_a_time_alone_answers_when_and_only_right_after_it(t: Talk) -> None:
    t.say("Erinnere mich an den Zahnarzt")
    assert t.say("morgen um 15 Uhr").startswith("Erinnerung am Sa, 16.01.2027 um 15:00 Uhr: „den Zahnarzt“")
    t.say("nein")
    assert t.say("morgen um 15 Uhr", *UNREAD) == cli_text.UNKNOWN_TEXT


# ---- reminders ---------------------------------------------------------------------------------------------------


def test_a_reminder_that_is_done_before_its_time_does_not_ring(world: World) -> None:
    live = Live(world)
    at = int(datetime(2027, 1, 15, 12, tzinfo=scheduler.TZ).timestamp())
    for number, text in ((1, "Milch"), (2, "Brot")):
        live.w.conn.execute(
            "INSERT INTO reminder (id, member_id, text, due_at) VALUES (?, ?, ?, ?)", (number, M1, text, at)
        )
    assert receipt.settle(live.w.conn, M1, "done", at - 60, only=1).outcome == "done"
    live.go("01-15 12:00")
    assert [text for _, _, text in live.sent if text.startswith("Erinnerung")] == ["Erinnerung: Brot"]


def test_the_other_parent_reads_whose_reminder_it_is_and_can_answer_it(t: Talk) -> None:
    t.now += 1
    due = datetime.fromtimestamp(NOW + 60, scheduler.TZ)
    confirm.offer(t.conn, M1, chat.brain.Proposal(due, "Schuhe"), NOW + t.now, for_member=M2)
    t.say("ja")
    sent: list[Any] = []
    t.now = 61
    scheduler.tick(t.conn, NOW + t.now, "cli", None, sent.append)
    [msg] = sent
    assert (msg.recipient.id, msg.text) == ("other", "Erinnerung vom anderen Elternteil: Schuhe")
    assert t.say("erledigt", member=M2) == "Erledigt: „Schuhe“.\nStimmt das nicht? Schreib: zurück"


# ---- nothing is left in the file ---------------------------------------------------------------------------------


def test_a_text_that_was_let_go_is_not_in_the_file_any_more(t: Talk) -> None:
    put_row(t.conn, 1, NOW - 60, text="Quastenflosser")
    t.all("später 30 min", "zurück")
    t.say("Erinnere mich morgen um 15 Uhr an Schlammspringer")
    assert in_file(t.w, "Schlammspringer")
    t.wait(601)
    t.say("ok")
    assert not in_file(t.w, "Schlammspringer")
    assert t.conn.execute("SELECT count(*) FROM reminder").fetchone() == (1,)


def test_forgetting_takes_the_open_undo_and_the_open_choice_with_it(t: Talk) -> None:
    first, *_ = a_plan(t)
    t.say(f"erledigt {first}")
    ask(t, Option("drop", step_id=first), member=M2)
    assert rows(t.conn, "undo") and rows(t.conn, "choice")
    memory.forget(t.conn, M1, entry_id=1)
    assert not rows(t.conn, "undo") and not rows(t.conn, "choice")
    assert t.say("zurück") == cli_text.NOTHING_BACK_TEXT


# ---- the migration -----------------------------------------------------------------------------------------------


def test_a_store_of_version_13_keeps_every_row_and_works(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path, _ = v12_store(tmp_path, monkeypatch)
    with monkeypatch.context() as m:
        m.setattr(store, "MIGRATIONS", store.MIGRATIONS[:13])
        c = store.open_store(path)
        tables = [name for (name,) in c.execute("SELECT name FROM sqlite_schema WHERE type = 'table'")]
        before = {name: rows(c, name) for name in tables}
        c.close()
    before |= {name: [(*row, None) for row in before[name]] for name in ("reminder", "pending", "absence")}
    c = store.open_store(path)
    assert {name: rows(c, name) for name in tables} == before
    assert [rows(c, name) for name in ("undo", "choice", "said_date", "report")] == [[]] * 4
    assert c.execute("PRAGMA foreign_key_check").fetchall() == []
    c.close()
