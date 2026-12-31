"""Part W6-2, "Land unter" (plan section 3.2, rows 2-1 to 2-6 and 2-13). NOW is Friday, 15 January 2027, 09:00."""

import re
from collections.abc import Iterator
from datetime import datetime, time, timedelta
from pathlib import Path
from typing import Any

import pytest
from confirm_world import M1, M2, NOW_DT, World
from llm_world import ScriptedClaude, make_engine
from memory_world import person, plan, step
from test_agenda import MINE, YOURS, add, at, d, propose, todo

from moss import chat, chat_load, keep, memory, store
from moss.brain import Reading
from moss.channel import Inbound
from moss.channels.cli import CLI_LOCAL
from moss.claude import Failed

NOTHING = (
    "Heute und morgen steht bei mir kein Schritt und kein Termin. Erinnerungen kommen wie immer. "
    "Termine, die ich nicht kenne, sehe ich nicht."
)
ASKS = "Soll ich diesen Schritt verschieben?"


@pytest.fixture
def w(tmp_path: Path) -> Iterator[World]:
    world = World(tmp_path)
    parents(world)
    yield world
    world.close()


def parents(w: World) -> None:
    for member, name in ((M1, "Anna Muster"), (M2, "Jonas Muster")):
        number = propose(w, person(name, nicknames=(), role="parent", born_on=None), by=member)
        assert store.link_person(w.conn, member, number)
        assert memory.activate(w.conn, member, number, int(at("01-15 08:00").timestamp())).outcome == "activated"


def say(w: World, text: str, *, member: int = M1, when: datetime = NOW_DT) -> str:
    """No access to Claude at all."""
    [out] = chat.respond(w.conn, member, Inbound(CLI_LOCAL, text), when)
    return out.text


def one(w: World, text: str, due: str, target: str = "02-11", *, title: str = "Fest", **who: Any) -> int:
    """A step of a plan on this day; a second one keeps the plan open."""
    options = {name: who.pop(name) for name in ("private", "end_on") if name in who}
    content = plan(title, target_on=d(target), end_on=options.get("end_on"), steps=(step(text, due_on=d(due), **who),))
    entry = memory.entry(w.conn, M1, add(w, content, yes=at("01-09 09:00"), private=options.get("private", False)))
    assert entry is not None and isinstance(entry.content, memory.Plan)
    return entry.content.steps[0].id or 0


def stored(w: World, number: int, member: int = M1) -> memory.Step:
    found = memory.find_step(w.conn, member, number)
    assert found is not None
    return found[2]


def calendar(w: World, *rows: tuple[str, str | None, str | None, str], member: int | None = None) -> None:
    number = 1 if member is None else member
    w.conn.execute(
        "INSERT INTO calendar (id, source_id, member_id, read_at) VALUES (?, ?, ?, ?)",
        (number, str(number), member, int(NOW_DT.timestamp())),
    )
    w.conn.executemany(
        f"INSERT INTO appointment (calendar_id, day, last_day, at, title) VALUES ({number}, ?, ?, ?, ?)",  # noqa: S608
        [(d(day).isoformat(), last and d(last).isoformat(), clock, title) for day, last, clock, title in rows],
    )


def test_2_1_deadline_appointment_and_proposal_stand_apart(w: World) -> None:
    fixed = one(w, "Anmeldung abgeben", "01-16", title="Ausflug", due_fixed=True, **MINE)
    today = one(w, "Kuchenform suchen", "01-15", **MINE)
    tomorrow = one(w, "Deko sichten", "01-16", "01-19", title="Geburtstag", owner="both")
    one(w, "Übermorgen erst", "01-17", **MINE)
    calendar(w, ("01-15", None, "15:30", "Turnen"), ("01-15", None, "08:00", "Frühstück"), ("01-17", None, None, "Zoo"))
    assert say(w, "Land unter!") == (
        "Das muss bleiben\n"
        f"• Anmeldung abgeben, Ausflug, morgen, du ({fixed})\n\n"
        "Termine, die ihr selbst absagen müsstet\n"
        "• heute 15:30 Turnen\n\n"
        "Das habe nur ich vorgeschlagen, es kann warten\n"
        f"• Kuchenform suchen, heute, dann Fr 22.01. ({today})\n"
        f"• Deko sichten, morgen, dann Di 19.01., das ist der Tag von „Geburtstag“, ihr beide ({tomorrow})\n\n"
        "Soll ich diese 2 verschieben?"
    )
    assert say(w, "ja") == f"Verschoben: {today}, {tomorrow}. Es bleiben Vorschläge, keine Fristen."
    assert (stored(w, fixed).due_on, stored(w, today).due_on) == (d("01-16"), d("01-22"))


def test_a_deadline_that_nobody_has_is_asked_for_there_too(w: World) -> None:
    one(w, "Anmeldung abgeben", "01-16", due_fixed=True, **MINE)
    assert "Wer übernimmt" not in say(w, "Land unter")
    free = one(w, "Antrag", "01-16", due_fixed=True)
    assert f"({free})\n• Wer übernimmt {free}? Zum Beispiel: ich {free} oder " in say(w, "Land unter")


def test_2_1_an_appointment_of_several_days(w: World) -> None:
    calendar(w, ("01-13", "01-18", None, "Messe"))
    assert "• heute Messe, bis Mo 18.01.\n" in say(w, "Land unter") + "\n"


def test_2_1_nothing_known_and_nothing_to_move(w: World) -> None:
    assert say(w, "land unter") == NOTHING
    one(w, "Anmeldung", "01-15", due_fixed=True, **MINE)
    assert "Soll ich" not in say(w, "Land unter")
    say(w, "ja")
    assert stored(w, 1 + max(e.id for e in memory.entries(w.conn, M1, "plan", "active"))).due_on == d("01-15")


@pytest.mark.parametrize(
    ("text", "is_ours", "rest"),
    [
        ("land unter hier. ben daheim und zwei calls, schieb alles was nicht brennt", True, True),
        ("Landunter heute!", True, False),
        ("land unter bei uns, total", True, False),
        ("land unter, ben abholen", True, True),
        ("land unter ist vorbei", False, False),
        ("land unter war gestern", False, False),
        ("Land unter?", False, False),
        ("land unter was heißt das", False, False),
        ("hier ist land unter", False, False),
        ("Land", False, False),
    ],
)
def test_the_message_begins_with_it_and_claude_reads_nothing_of_it(
    w: World, text: str, is_ours: bool, rest: bool
) -> None:
    one(w, "Kuchenform suchen", "01-15", **MINE)
    claude = ScriptedClaude(*([] if is_ours else [Reading("unklar", None, None), Failed("net")]))
    engine = make_engine(claude, wall_start=NOW_DT).engine
    [out] = chat.respond(w.conn, M1, Inbound(CLI_LOCAL, text), NOW_DT, engine=engine)
    assert ("Kuchenform" in out.text, chat_load.REST_TEXT in out.text) == (is_ours, rest)
    assert (claude.reads > 0) is not is_ours


def test_2_2_a_step_of_the_other_parent_stands_in_no_line_and_no_number(w: World) -> None:
    own = [one(w, text, "01-15", **who) for text, who in (("Meins", MINE), ("Beide", {"owner": "both"}), ("Offen", {}))]
    before = say(w, "Land unter")
    assert all(f"({number})\n" in before for number in own) and "diese 3 " in before
    for text, day, fixed in (("Seins", "01-15", False), ("Seine Frist", "01-16", True), ("Altes", "01-10", False)):
        one(w, text, day, due_fixed=fixed, **YOURS)
    say(w, "nein")
    assert say(w, "Land unter") == before


def test_2_2_what_is_overdue_is_only_counted(w: World) -> None:
    old = one(w, "Alt", "01-10", **MINE)  # moss has guessed that day
    assert say(w, "Land unter") == f"{NOTHING}\nDazu ist 1 Schritt noch offen, den habe ich nicht angefasst."
    one(w, "Älter", "01-09", owner="both", due_fixed=True)
    assert "\nDazu sind 1 überfällig und 1 noch offen, die habe ich nicht angefasst." in say(w, "Land unter")
    one(w, "Am ältesten", "01-08", owner="both", due_fixed=True)
    one(w, "Kuchenform suchen", "01-15", **MINE)
    assert f"\nDazu sind 2 überfällig und 1 noch offen, die habe ich nicht angefasst.\n\n{ASKS}" in say(w, "Land unter")
    say(w, "ja")
    assert stored(w, old).due_on == d("01-10")


def test_2_3_what_was_moved_stays_a_proposal_and_can_be_moved_again(w: World) -> None:
    number = one(w, "Kuchenform suchen", "01-15", **MINE)
    say(w, "Land unter")
    assert say(w, "ja") == f"Verschoben: {number}. Es bleibt ein Vorschlag, keine Frist."
    assert (stored(w, number).due_on, stored(w, number).due_fixed) == (d("01-22"), False)
    later = NOW_DT + timedelta(days=7)
    say(w, "Land unter", when=later)
    say(w, "ja", when=later)
    assert (stored(w, number).due_on, stored(w, number).due_fixed) == (d("01-29"), False)
    entry = memory.find_step(w.conn, M1, number)
    assert entry is not None
    assert [e.kind for e in keep.history(w.conn, M1, entry[0].id)] == ["put_off", "put_off"]


@pytest.mark.parametrize(
    ("target", "end", "line"),
    [
        ("02-19", None, "heute, dann Fr 22.01."),  # null control: five weeks away
        ("01-18", "01-30", "heute, dann Mo 18.01., das ist der erste Tag von „Fest“"),  # not into the holiday
        ("01-14", "01-20", "heute, dann Mi 20.01., das ist der letzte Tag von „Fest“"),  # due while it runs
        ("01-15", "01-20", "Fest, heute, du, weil „Fest“ heute beginnt"),
        ("01-15", None, "Fest, heute, du, weil „Fest“ heute ist"),
        ("01-14", "01-16", "Fest, heute, du, weil „Fest“ nur bis morgen geht"),
        ("01-14", None, "Fest, heute, du, weil „Fest“ schon vorbei ist"),
    ],
)
def test_2_4_never_beyond_the_day_of_the_plan(w: World, target: str, end: str | None, line: str) -> None:
    number = one(w, "Kuchenform suchen", "01-15", target, end_on=end and d(end), **MINE)
    [found] = [one for one in say(w, "Land unter").splitlines() if one.endswith(f" ({number})")]
    assert found.removeprefix("• Kuchenform suchen, ").removesuffix(f" ({number})") == line
    say(w, "ja")
    last = d(end if end and target < "01-15" else target)
    assert stored(w, number).due_on == (min(d("01-22"), last) if last > d("01-16") else d("01-15"))


def test_2_4_a_check_up_goes_to_its_last_day_and_names_the_child(w: World) -> None:
    child = add(w, person("Mika", nicknames=(), born_on=None))
    make = step("Termin für die U7 machen", due_on=d("01-15"))
    checkup = plan("U7", kind="checkup", occasion="U7", target_on=d("01-17"), end_on=d("01-19"), about=child)
    add(w, plan(**{**vars(checkup), "steps": (make,), "origin": "code"}), by=None)
    said = say(w, "Land unter")
    assert "• Termin für die U7 machen, Mika, heute, dann Di 19.01., das ist der letzte Tag von „U7“ (" in said


@pytest.mark.parametrize("reply", ["nein", "Hallo"])
def test_2_5_without_a_yes_nothing_moves(w: World, reply: str) -> None:
    number = one(w, "Kuchenform suchen", "01-15", **MINE)
    say(w, "Land unter")
    say(w, reply)
    say(w, "ja")
    assert stored(w, number).due_on == d("01-15")


def test_2_6_a_private_step_only_for_its_owner(w: World) -> None:
    calendar(w, ("01-16", None, "10:00", "Geheimtreff"), member=M1)
    number = one(w, "Kette kaufen", "01-15", private=True, owner="open")
    one(w, "Gravur abholen", "01-10", private=True, owner="open")
    assert say(w, "Land unter", member=M2) == NOTHING
    mine = say(w, "Land unter")
    assert (
        f"Kette kaufen, heute, dann Fr 22.01. ({number})" in mine
        and "Geheimtreff" in mine
        and "1 Schritt noch offen" in mine
    )


def test_a_step_changed_before_the_yes_is_left_alone(w: World) -> None:
    number, other = (todo(w, text, "01-15", owner="both") for text in ("Eins", "Zwei"))
    say(w, "Land unter")
    say(w, f"erledigt {number}", member=M2)
    left = f"Das hat sich inzwischen geändert, ich lasse es so: {number}."
    assert say(w, "ja") == f"Verschoben: {other}. Es bleibt ein Vorschlag, keine Frist.\n{left}"
    third = todo(w, "Drei", "01-15", owner="both")
    say(w, "Land unter")
    say(w, f"ich {third}", member=M2)
    assert say(w, "ja").startswith("Nichts geändert.\nDas hat sich inzwischen geändert")


def test_an_unread_calendar_is_told(w: World) -> None:
    calendar(w)
    assert time(9) == NOW_DT.time() and say(w, "Land unter") == NOTHING
    assert "Den Kalender konnte ich seit Fr 15.01. nicht lesen" in say(w, "Land unter", when=at("01-18 09:00"))


@pytest.mark.parametrize("text", ["Land unter", "Ich bin morgen weg"])
def test_an_open_question_about_the_family_does_not_take_it(w: World, text: str) -> None:
    say(w, "Fragen")
    number = one(w, "Kuchenform suchen", "01-16", **MINE)
    assert re.search(rf"Kuchenform suchen, .*\({number}\)\n", say(w, text))
    assert say(w, "ja").startswith(("Verschoben: ", "Notiert."))
