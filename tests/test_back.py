"""Part W8-0: `zurück`, a choice of several things, the receipt before the time, yes without "ja", and migration 14.

The answers go through `chat.respond`. What only a later part will start is started here by its function.
"""

import re
from collections.abc import Callable, Iterator
from datetime import date, datetime, time
from pathlib import Path
from typing import Any

import pytest
from confirm_world import M1, M2, NOW, SENTENCE, World, put_row
from llm_world import NO_MATCH
from memory_world import active, dump, plan, rhythm, step, stock
from test_chat_family import Talk
from test_keep import in_file, rows, steps_of, v12_store
from test_notify import Live

from moss import audit, backup, chat, chat_choice, cli_text, confirm, keep, memory, receipt, scheduler, store
from moss.channel import Inbound
from moss.channels.cli import CLI_LOCAL
from moss.late import Knew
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
    "moved": (typed("verschiebe {} auf 05.02.2027"), "ist wieder am"),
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
    # offers of other steps stay, whatever happens to the first
    t.conn.execute(
        "INSERT INTO absence (id, member_id, first_on, last_on) VALUES (900, ?, '2027-01-14', '2027-01-31')", (M1,)
    )
    for number, to in ((steps[1], M2), (steps[2], M1)):
        t.conn.execute("INSERT INTO step_offer VALUES (?, ?, 900)", (number, to))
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
    assert t.say("zurück", member=M2) == cli_text.NOT_BACK_TEXT  # only the one who did it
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
    assert t.say("zurück") == f"„Buffet planen“ ({first}) hat sich inzwischen geändert, ich lasse es so."
    assert without_undo(t) == before
    # the same for a stock, a routine and a date; of the second one of each nobody has said anything since
    food, flour = active(t.conn, stock()), active(t.conn, stock("Mehl"))
    bin_, bed = active(t.conn, rhythm()), active(t.conn, rhythm("Betten"))
    t.conn.execute("INSERT INTO calendar (id, source_id, member_id, read_at) VALUES (1, 'familie', NULL, 5)")
    for title in ("Zoo", "Zirkus"):
        t.conn.execute("INSERT INTO appointment VALUES (1, '2027-01-22', NULL, '15:30', ?)", (title,))
    c, day = t.conn, date(2027, 1, 22)
    for one, two, change in (
        (food, flour, lambda who, n, later: keep.set_stock(c, who, n, 3 if later else 1, NOW + t.now)),
        (bin_, bed, lambda who, n, later: keep.set_done_on(c, who, n, date(2027, 1, 20 + later), NOW + t.now)),
        (
            "Zoo",
            "Zirkus",
            lambda who, n, later: keep.say_date(c, who, n, day, NOW + t.now, new_on=date(2027, 1, 23 + later)),
        ),
    ):
        for me, other in ((M1, M2), (M2, M1)):
            t.now += 1
            with memory.one_operation(c, me):
                assert change(me, one, False) and change(me, two, False), one
            t.now += 1
            assert change(other, one, True), one
            before = without_undo(t)
            assert sorted(b.outcome for b in keep.take_back(c, me, NOW + t.now)) == ["back", "changed"], one
            left = without_undo(t)
            assert left != before and set(left) <= set(before), one  # only the second is as it was


def test_wrong_is_the_way_back_for_ten_minutes_and_only_right_after_the_change(t: Talk) -> None:
    first, *_ = a_plan(t)
    for between, script in (("Hilfe", (*UNREAD, NO_MATCH)), (SENTENCE, ())):  # then it is about that
        t.all(f"erledigt {first}", between)
        said = t.say("stimmt nicht", *script)
        assert (said == cli_text.DISCARDED_TEXT) is (between == SENTENCE)
        assert steps_of(t.conn, 1)[0].status == "done"
        t.say("zurück")
    t.say(f"erledigt {first}")
    t.wait(601)
    t.say("stimmt nicht", *UNREAD, NO_MATCH)
    assert steps_of(t.conn, 1)[0].status == "done"
    for wrong in ("stimmt nicht", "doch nicht"):
        t.all("zurück", f"erledigt {first}")
        assert t.say(wrong).startswith("Zurückgenommen.")
        assert steps_of(t.conn, 1)[0].status == "open"


def crossed(talk: Talk, text: str, sent_at: int) -> str:
    """It was written in this second, and every text of moss is out in the second in which it was made."""
    talk.now += 1
    knew = Knew(NOW + sent_at, lambda at: at, lambda number: None)
    at = datetime.fromtimestamp(NOW + talk.now, scheduler.TZ)
    [out] = chat.respond(talk.conn, M1, Inbound(CLI_LOCAL, text), at, knew=knew)
    return out.text


def test_what_its_writer_had_not_read_is_not_taken_back_and_does_not_count(t: Talk) -> None:
    first, *_ = a_plan(t)
    t.say(f"erledigt {first}")
    done_at = t.now
    assert crossed(t, "zurück", done_at) == cli_text.CROSSED_TEXT.format(text="„zurück“")
    assert steps_of(t.conn, 1)[0].status == "done"
    receipt.note_text(M1, receipt.LastText("daily", NOW + t.now))  # out after "stimmt nicht" was written
    receipt._texts[M1] = [one for one in receipt._texts[M1] if one.kind != "info"]
    assert crossed(t, "stimmt nicht", t.now).startswith("Zurückgenommen.")


def test_zurueck_names_the_way_out_where_it_cannot_help(t: Talk) -> None:
    t.all(SENTENCE, "ja")
    said = t.say("zurück")
    assert said == f"{cli_text.NOT_BACK_TEXT} Soll es weg, schreib: Vergiss Erinnerung 1"
    t.all(said.partition("schreib: ")[2], "ja")
    assert t.w.reminders() == []


def test_a_moved_step_waits_again_and_moss_says_what_it_has_lost(t: Talk) -> None:
    first, *_ = a_plan(t)
    assert keep.set_wait(t.conn, M1, first, date(2027, 1, 20), "Quastenflosser", NOW)
    t.say(f"verschiebe {first} auf 05.02.2027")
    assert t.say("zurück").endswith("und wartet bis Mi 20.01. Worauf, weiß ich nicht mehr.")
    assert keep.waits(t.conn, M1)[first].until == date(2027, 1, 20)


def test_what_is_open_again_is_not_asked_at_once_and_a_copy_that_was_sent_stays(world: World) -> None:
    live = Live(world)
    at = int(datetime(2027, 1, 15, 9, tzinfo=scheduler.TZ).timestamp())
    for number, text in ((1, "Milch"), (2, "Brot")):
        live.w.conn.execute(
            "INSERT INTO reminder (id, member_id, text, due_at) VALUES (?, ?, ?, ?)", (number, M1, text, at)
        )
    live.go("01-15 09:00")
    receipt.settle(live.w.conn, M1, "done", at + 60, only=1)
    keep.take_back(live.w.conn, M1, at + 120)
    receipt.settle(live.w.conn, M1, "later", at + 180, at + 600, only=2)
    live.go("01-15 09:10")
    before = rows(live.w.conn, "reminder")
    assert [one.outcome for one in keep.take_back(live.w.conn, M1, at + 660)] == ["gone"]
    assert rows(live.w.conn, "reminder") == before and len(before) == 3
    # nor one for the other parent that is out, or just going out, while another one for them waits
    c = live.w.conn
    goes_out = "UPDATE reminder SET claimed_at = 5, done_at = ?1, outcome = iif(?1, 'sent', NULL) WHERE text = 'Eier'"
    for sent_at in (None, 5):
        with memory.one_operation(c, M1):
            assert keep.remind_other(c, M1, "Eier", at + 90000, at + 700)
        c.execute(goes_out, (sent_at,))
        c.execute("INSERT INTO reminder (member_id, text, due_at) VALUES (?, 'Mehl', ?)", (M2, at + 90000))
        kept = rows(c, "reminder")
        assert [one.outcome for one in keep.take_back(c, M1, at + 710)] == ["maybe"]
        assert rows(c, "reminder") == kept, sent_at
    c.execute("DELETE FROM reminder WHERE member_id = ?", (M2,))
    live.sent.clear()
    live.go("01-15 09:35")  # only now, before the gap after the question about the copy hides it
    assert "Milch" not in str(live.sent)


def test_an_answer_to_a_plan_that_is_younger_goes_first(t: Talk) -> None:
    first, *_ = a_plan(t)
    asks = active(t.conn, plan("Fasching", questions=("Wer kommt?",)))
    t.say(f"erledigt {first}")
    t.say(f"antwort {asks} a: Oma")
    t.say("zurück")
    assert steps_of(t.conn, 1)[0].status == "done"


def test_after_a_journey_nothing_older_comes_back(t: Talk) -> None:
    first, second, _ = a_plan(t)
    for me, number, day in ((M1, first, "02-01"), (M2, second, "02-08")):
        t.say(f"erledigt {number}", member=me)
        t.now += 1
        journey = memory.Journey(date.fromisoformat(f"2027-{day}"), date(2027, 2, 12), (), ())
        with memory.one_operation(t.conn, me):
            assert confirm.gather(t.conn, me, memory.Gathered("away", journey), NOW + t.now)
        with memory.one_operation(t.conn, me):
            assert confirm.answer(t.conn, me, "ja bitte", NOW + t.now).outcome == "carried_out"
        assert keep.take_back(t.conn, me, NOW + t.now) == ()
    assert [one.status for one in steps_of(t.conn, 1)] == ["done", "done", "open"]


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
    assert keep.reopen(t.conn, M2, second, NOW + t.now).outcome == "refused"  # it is open
    assert keep.report(t.conn, M1, second, "moved", NOW + t.now) and keep.report(t.conn, M2, second, "moved", NOW)
    assert [one.what for one in keep.reports(t.conn, M2)] == ["moved"]  # the newer one counts
    keep.reports_told(t.conn, M1, [second])
    assert [len(keep.reports(t.conn, who)) for who in (M1, M2)] == [0, 1]  # only what this one has read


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
    assert not store.scrub_is_due(live.w.conn)
    live.go("01-16 12:01")
    assert store.scrub_is_due(live.w.conn)  # not a byte of it stays in the file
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
    [("die 2", [1]), ("die erste und 3\ufe0f\u20e3", [0, 2]), ("1-3", [0, 1, 2]), ("keins", [])],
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


def test_what_does_not_name_one_of_them_clearly_is_asked_again(t: Talk) -> None:
    steps = a_plan(t)
    ask(t, Option("done", step_id=steps[0]), *(Option("drop", step_id=n) for n in steps[1:]))
    before = dump(t.conn)
    for text, said in (
        ("ja", chat_choice.WHICH_TEXT),
        ("2 erledigt", chat_choice.WHICH_TEXT),
        ("4", chat_choice.RANGE_TEXT.format(numbers="1, 2 und 3")),
    ):
        assert t.say(text) == said and dump(t.conn) == before
    t.say("alle")
    assert [one.status for one in steps_of(t.conn, 1)] == ["done", "dropped", "dropped"]


def test_to_wait_moves_no_day_and_the_choice_of_the_other_one_stands(t: Talk) -> None:
    steps, until = a_plan(t), date(2027, 1, 20)
    for me, number in ((M1, steps[0]), (M2, steps[1])):
        ask(t, *(Option("wait", step_id=n, due_on=until) for n in (number, steps[2])), member=me)
    before = steps_of(t.conn, 1)
    t.say("1")
    assert confirm.choice(t.conn, M1, NOW + t.now) is None is not confirm.choice(t.conn, M2, NOW + t.now)
    t.say("1", member=M2)
    assert steps_of(t.conn, 1) == before  # the same days, and none is fixed
    assert {n: one.until for n, one in keep.waits(t.conn, M1).items()} == dict.fromkeys(steps[:2], until)


def test_only_ja_forgets_in_a_choice_of_one(t: Talk) -> None:
    number = active(t.conn, stock())
    ask(t, Option("forget", entry_id=number))
    for text in ("ok", "1", "die 1", "alle"):
        assert t.say(text) == cli_text.UNSURE_FORGET_TEXT
        assert memory.entry(t.conn, M1, number) is not None
    t.say("ja")
    assert memory.entry(t.conn, M1, number) is None


def test_a_reminder_that_was_sent_goes_to_the_other_one_at_the_time_that_was_asked(t: Talk) -> None:
    put_row(t.conn, 1, NOW - 60, text="Milch")
    ask(t, Option("give", reminder_id=1, due_on=date(2027, 1, 16), at=time(8)))
    assert "Sa 16.01. um 08:00 Uhr. Dich erinnere ich nicht mehr." in t.say("ja")
    due = int(datetime(2027, 1, 16, 8, tzinfo=scheduler.TZ).timestamp())
    assert t.conn.execute("SELECT member_id, due_at FROM reminder WHERE from_member = ?", (M1,)).fetchall() == [
        (M2, due)
    ]
    assert receipt.waiting(t.conn, M1, NOW + t.now) == ()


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
    first, second, third = a_plan(t)
    ask(t, *(Option("done", step_id=n) for n in (first, second, third)))
    t.all(f"erledigt {first}", f"streiche {third}", "ja", member=M2)
    said = t.say("alle 3")
    assert f"„Zelt leihen“ ({third}) ist schon gestrichen." in said
    assert (
        f"„Buffet planen“ ({first}) ist schon erledigt." in said
        and f"Danke, „Kuchen backen“ ({second}) ist erledigt." in said
    )


# ---- yes, no and `erledigt` --------------------------------------------------------------------------------------


def test_a_thumb_of_any_colour_is_a_yes_and_with_more_it_is_none(t: Talk) -> None:
    t.all(SENTENCE, "👍🏽")
    assert len(t.w.reminders()) == 1
    t.say(SENTENCE)
    t.say("👍🏽 aber später", *UNREAD)
    assert len(t.w.reminders()) == 1


@pytest.mark.parametrize("what", ["a briefing", "a restart"])
def test_ok_after_something_moss_sent_by_itself_is_asked_about(t: Talk, what: str) -> None:
    t.say(SENTENCE)
    t.now += 1
    if what == "a restart":  # nobody knows what was sent
        receipt.begin(NOW + t.now)
    else:
        receipt.note_text(M1, receipt.LastText("daily", NOW + t.now))
    before = dump(t.conn)
    assert t.say("ok") == cli_text.UNSURE_ALARM_TEXT.format(text="den Zahnarzt")
    assert dump(t.conn) == before
    assert t.say("ja").startswith("Gut, ich erinnere dich am ")


def test_a_reminder_takes_the_question_of_its_parent_away_and_no_other(t: Talk) -> None:
    numbers = {M1: active(t.conn, stock()), M2: active(t.conn, stock("Mehl"))}
    put_row(t.conn, 1, NOW + 9000, member=M2, text="Müll")  # the first row is not the one that rings
    for me, other in ((M1, M2), (M2, M1)):
        t.now += 1
        for who, number in numbers.items():
            assert confirm.ask(t.conn, who, "forget", NOW + t.now, entry_id=number)
        t.conn.execute("INSERT INTO reminder (member_id, text, due_at) VALUES (?, 'Milch', ?)", (me, NOW + t.now + 1))
        t.now += 1
        scheduler.tick(t.conn, NOW + t.now, "cli", None, lambda msg: None)
        assert confirm.answer(t.conn, me, "ja", NOW + t.now).outcome == "none"
        assert memory.entry(t.conn, M1, numbers[me]) is not None
        assert confirm.answer(t.conn, other, "nein", NOW + t.now).outcome != "none"


def test_a_late_ok_settles_nothing_else_but_what_came_since(t: Talk) -> None:
    first, *_ = a_plan(t)
    active(t.conn, stock())
    put_row(t.conn, 1, NOW - 60, text="Milch")
    for asked in (SENTENCE, f"streiche {first}", "vergiss Katzenfutter"):
        t.say(asked)
        t.wait(601)
        assert t.say("ok").startswith("Das ist mehr als 10 Minuten her")
    assert not rows(t.conn, "receipt")
    t.say(SENTENCE)
    t.wait(601)
    put_row(t.conn, 2, NOW + t.now, text="Brot")
    assert t.say("ok").startswith("Danke, „Brot“ ist erledigt.")


def test_who_passes_over_the_offer_to_keep_a_thought_reads_nothing_about_it(
    t: Talk, monkeypatch: pytest.MonkeyPatch
) -> None:
    def offer(conn: Any, member_id: int, text: str, now: int, reason: str) -> str:
        assert confirm.gather(conn, member_id, memory.Gathered("thoughts", (text,)), now)
        return "Als Gedanken festhalten?"

    monkeypatch.setattr(chat.chat_over, "offer", offer)
    t.say("Gartenzwerg", *UNREAD)
    assert t.say(SENTENCE).startswith("Soll ich dich am")
    t.say("Kopf leeren: Quastenflosser")  # this list the parent wanted to have kept
    assert t.say(SENTENCE).startswith(cli_text.UNDONE_TEXTS["thoughts"])


def test_ok_forgets_nothing(t: Talk) -> None:
    first = active(t.conn, stock())
    t.now += 1
    assert confirm.ask(t.conn, M1, "forget", NOW + t.now, entry_id=first)
    assert t.say("ok") == cli_text.UNSURE_FORGET_TEXT
    assert memory.entry(t.conn, M1, first) is not None
    assert t.say("ja").startswith("Vergessen und gelöscht.")


def test_done_is_no_answer_to_an_offer_and_lets_it_stand(t: Talk) -> None:
    put_row(t.conn, 1, NOW - 60, text="Oma anrufen")
    t.say(SENTENCE)
    before = dump(t.conn)
    # the whole text: "Oma erledigt" would find nothing
    assert t.say("erledigt").endswith(" Wenn du „Oma anrufen“ meinst, schreib: Oma anrufen erledigt")
    assert dump(t.conn) == before
    assert t.say("ja").startswith("Gut, ich erinnere dich am ")


def test_a_time_alone_answers_when_and_only_right_after_it(t: Talk) -> None:
    t.say("Erinnere mich an den Zahnarzt")
    assert t.say("morgen um 15 Uhr").startswith(
        "Soll ich dich am Sa, 16.01.2027 um 15:00 Uhr an „den Zahnarzt“ erinnern?"
    )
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
    assert t.say("erledigt", member=M2) == "Danke, „Schuhe“ ist erledigt.\nDoch nicht? Schreib: zurück"


# ---- the other parent --------------------------------------------------------------------------------------------


def test_nothing_private_is_reported_shown_or_offered_to_the_other_one(t: Talk) -> None:
    number = active(t.conn, BUFFET, private=True, by=M1)
    first = steps_of(t.conn, number)[0].id
    assert first is not None
    # the store has no private stock today; whoever allows one must find it hidden here
    t.conn.execute("PRAGMA ignore_check_constraints = ON")
    t.conn.execute(
        "INSERT INTO entry (id, kind, private, created_by, health, status, created_at) VALUES "
        "(900, 'stock', 1, ?, 0, 'proposed', 5), (901, 'rhythm', 1, ?, 0, 'proposed', 5)",
        (M1, M1),
    )
    t.conn.execute("UPDATE entry SET status = 'active', decided_by = ?, decided_at = 6 WHERE id >= 900", (M1,))
    t.conn.execute("PRAGMA ignore_check_constraints = OFF")
    memory.set_marker(t.conn, "stock-900", "1-2027-01-15")
    memory.set_marker(t.conn, "did-901", "2027-01-15")
    assert keep.stock_states(t.conn, M1).keys() == {900} and keep.done_on(t.conn, M1).keys() == {901}
    assert not keep.stock_states(t.conn, M2) and not keep.done_on(t.conn, M2)
    assert not keep.report(t.conn, M1, first, "done", NOW) and not rows(t.conn, "report")
    t.conn.execute("INSERT INTO reminder (id, member_id, text, due_at) VALUES (1, ?, 'Uhr', ?)", (M1, SOON))
    for one in (Option("done", step_id=first), Option("forget", entry_id=number), Option("done", reminder_id=1)):
        assert not confirm.ask_choice(t.conn, M2, [one], NOW)
        assert confirm.ask_choice(t.conn, M1, [one], NOW)
    assert receipt.settle(t.conn, M2, "done", NOW, only=1).outcome == "none"
    assert receipt.settle(t.conn, M1, "done", NOW, only=1).outcome == "done"


def test_only_who_sees_the_calendar_can_say_that_a_date_is_off(t: Talk) -> None:
    t.conn.execute("INSERT INTO calendar (id, source_id, member_id, read_at) VALUES (1, 'own', ?, 5)", (M1,))
    t.conn.execute("INSERT INTO appointment VALUES (1, '2027-01-22', NULL, '15:30', 'Quastenflosser')")
    assert not keep.say_date(t.conn, M2, "Quastenflosser", date(2027, 1, 22), NOW)
    assert keep.say_date(t.conn, M1, "Quastenflosser", date(2027, 1, 22), NOW)
    [said] = keep.said_dates(t.conn, M1)
    assert keep.said_dates(t.conn, M2) == () and not keep.forget_said(t.conn, M2, said.number)
    assert keep.forget_said(t.conn, M1, said.number) and keep.said_dates(t.conn, M1) == ()


# ---- nothing is left in the file ---------------------------------------------------------------------------------


def test_an_offer_leaves_the_file_however_it_ends(t: Talk) -> None:
    for end in ("nein", "Hilfe", "late nein", "late Hilfe", "lost", SENTENCE):
        t.say("Erinnere mich morgen um 15 Uhr an Schlammspringer")
        assert not store.scrub_is_due(t.conn)
        if end == "lost":
            confirm.drop_since(t.conn, M1, NOW)
        else:
            t.wait(700 if end.startswith("late") else 0)
            t.say(end.removeprefix("late "))
        assert store.scrub_is_due(t.conn) or not in_file(t.w, "Schlammspringer"), end
        store.scrub(t.conn)
        assert not in_file(t.w, "Schlammspringer")


def test_no_backup_says_who_has_done_something(t: Talk) -> None:
    first, second, _ = a_plan(t)
    t.say(f"erledigt {first}")
    assert keep.report(t.conn, M1, first, "done", NOW)
    ask(t, Option("done", step_id=second))
    audit.record(t.conn, "accepted", M1)
    with backup._opened(backup.image_of(t.w.path)) as copy:
        assert [rows(copy, name) for name in ("undo", "report", "choice", "audit")] == [[]] * 4
        assert rows(copy, "step") == rows(t.conn, "step")
    assert all(rows(t.conn, name) for name in ("undo", "report", "choice", "audit"))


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
    assert t.say("zurück") == cli_text.NOT_BACK_TEXT


# ---- the migration -----------------------------------------------------------------------------------------------


def test_a_store_of_version_13_keeps_every_row_and_works(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path, _ = v12_store(tmp_path, monkeypatch)
    with monkeypatch.context() as m:
        m.setattr(store, "MIGRATIONS", store.MIGRATIONS[:13])
        c = store.open_store(path)
        tables = [name for (name,) in c.execute("SELECT name FROM sqlite_schema WHERE type = 'table'")]
        before = {name: rows(c, name) for name in tables}
        c.close()
    before |= {name: [(*row, None, 0) for row in before[name]] for name in ("reminder", "pending")}
    before["absence"] = [(*row, None) for row in before["absence"]]
    c = store.open_store(path)
    assert {name: rows(c, name) for name in tables} == before
    assert [rows(c, name) for name in ("undo", "choice", "said_date", "report")] == [[]] * 4
    assert c.execute("PRAGMA foreign_key_check").fetchall() == []
    c.close()
