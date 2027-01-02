"""Part V8, task 3: steps, `zeig`, and the question after the last step (rows T6 to T8, T11 to T14, T16).

Everything runs through `chat.respond`, as a message of a parent does. Today is Friday, 15.01.2027.
"""

import ast
import logging
import re
import sqlite3
from collections.abc import Iterator
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest
from confirm_world import M1, M2, NOW, NOW_DT, World
from llm_world import ScriptedClaude, make_engine
from memory_world import DAY, TODAY, active, add, dump, person, plan, rhythm, set_status, step

from moss import auth, chat, chat_plans, checkups, memory, parse, thinking
from moss.brain import Reading
from moss.channel import Inbound
from moss.channels.cli import CLI_LOCAL
from moss.cli_text import LAPSED_TEXT, UNDONE_TEXTS, UNKNOWN_AGAIN_TEXT, UNKNOWN_TEXT
from moss.memory import Plan, Step
from moss.store import Asking, link_person, set_asking

NOTE = (
    "Was wollt ihr euch zu „Geburtstag Mika“ fürs nächste Jahr merken? Wenn nichts, schreib einfach nichts. "
    "Sonst: notiz {}: …"
)
VISIT = (
    "Gibt es einen Folgetermin? Wenn nicht, schreib einfach nichts. Sonst den Tag dahinter, zu „{}“: folgetermin {}: …"
)
SAME = "Geändert habe ich nichts."
ALL = "Alles mit Nummer zeigt: zeig."
RUNNING = "Was läuft, zeigt mit Nummer: zeig."


@pytest.fixture
def w(tmp_path: Path) -> Iterator[World]:
    chat_plans._states.clear()  # as after a restart
    world = World(tmp_path)
    yield world
    world.close()
    chat_plans._states.clear()


def say(w: World, text: str, *script: Any, member: int = M1, delay: int = 0) -> str:
    """Without a script there is no access to Claude at all."""
    engine = make_engine(ScriptedClaude(*script), wall_start=NOW_DT).engine if script else None
    now = NOW_DT + timedelta(seconds=delay)
    [out] = chat.respond(w.conn, member, Inbound(CLI_LOCAL, text), now, engine=engine)
    assert w.conn.in_transaction is False
    return out.text


def party(*steps: Step, **changes: Any) -> Plan:
    base = {"target_on": date(2027, 3, 14), "steps": steps or (step("Ort buchen"), step("Kuchen backen"))}
    return plan("Geburtstag Mika", **{**base, **changes})


CAKE = date(2027, 3, 12)
BACK = "\nDoch nicht? Schreib: zurück"


def steps(w: World, number: int, viewer: int = M1) -> tuple[Step, ...]:
    found = memory.entry(w.conn, viewer, number)
    assert found is not None and isinstance(found.content, Plan)
    return found.content.steps


def ids(w: World, number: int, viewer: int = M1) -> list[int]:
    return [s.id or 0 for s in steps(w, number, viewer)]


def latest(w: World) -> int:
    return int(w.reader.execute("SELECT max(id) FROM entry").fetchone()[0])


def questions(w: World) -> int:
    return int(w.reader.execute("SELECT count(*) FROM question").fetchone()[0])


def spaced(w: World) -> None:
    """So that no step has the number of its place."""
    add(w.conn, plan("Ausflug", steps=tuple(step() for _ in range(5))))


def family(w: World, *, anna: str = "Anna Muster", jonas: str = "Jonas") -> None:
    for member, name in ((M1, anna), (M2, jonas)):
        number = add(w.conn, person(name, nicknames=(), role="parent", born_on=None))
        assert link_person(w.conn, member, number)
        assert memory.activate(w.conn, member, number, NOW).outcome == "activated"


def open_proposals(w: World) -> list[int]:
    return [e.id for e in memory.entries(w.conn, M1, "plan", "proposed")]


# ---- T6: several numbers --------------------------------------------------------------------------------------------


def test_t6_one_wrong_number_stops_all_and_is_named(w: World) -> None:
    spaced(w)
    a, b = ids(w, active(w.conn, party()))
    before = dump(w.conn)
    assert say(w, f"ich {a} 99") == f"Unter 99 finde ich keinen offenen Schritt. {SAME} {ALL}"
    assert say(w, f"ich 98 {a} 99").startswith("Unter 98 und 99 finde ich keinen offenen Schritt.")
    assert say(w, f"erledigt {b} 99").startswith("Unter 99 ")
    assert dump(w.conn) == before


def test_t6_two_steps_of_a_proposal_make_one_new_version(w: World) -> None:
    spaced(w)
    old = add(w.conn, party(questions=("Wo?",), end_on=date(2027, 3, 15), origin="text"))
    a, b = ids(w, old)
    before = open_proposals(w)
    reply = say(w, f"ich {a} {b}")
    new = latest(w)
    how = f"Einplanen: ja {new}. Weglassen: nein {new}"
    assert open_proposals(w) == [*before[:-1], new]
    c, d = ids(w, new)
    shown = chat_plans.plan_text(w.conn, M1, new, NOW, f"{chat_plans.ANSWER_FREELY} {chat_plans.BOTH_READ_ANSWERS}")
    assert shown is not None and shown.count("für dich") == 2
    assert reply == (
        "Gut, du machst „Ort buchen“ (Mo 01.02.), „Kuchen backen“ (Mo 01.02.).\n"
        f"Das ist jetzt Vorschlag {new}, vorher {old}.\n\n{shown.removesuffix(how)}Zurücknehmen: offen {c} {d}\n\n{how}"
    )
    found = memory.entry(w.conn, M1, new)
    assert found is not None and isinstance(found.content, Plan)
    assert (found.content.origin, found.content.end_on, found.content.questions) == (
        "person",
        date(2027, 3, 15),
        ("Wo?",),
    )
    assert memory.marker(w.conn, f"shown-{M1}-{new}") == "2027-01-15"
    assert memory.marker(w.conn, f"shown-{M2}-{new}") is None


def test_t6_an_active_plan_and_a_proposal_in_one_command(w: World) -> None:
    spaced(w)
    one, two = active(w.conn, party()), add(w.conn, plan("Fasching", steps=(step("Kostüm nähen"),)))
    [a, _], [c] = ids(w, one), ids(w, two)
    reply = say(w, f"beide {a} {c}")
    new = latest(w)
    [d] = ids(w, new)
    assert reply.startswith(
        f"Für euch beide: „Ort buchen“ (Mo 01.02.), „Kostüm nähen“ (Mo 01.02.).\n"
        f"Das ist jetzt Vorschlag {new}, vorher {two}.\n\n"
    )
    assert f"\n\nZurücknehmen: offen {a} {d}\n\nEinplanen: ja " in reply
    assert [s.owner for s in (*steps(w, one), *steps(w, new))] == ["both", "open", "both"]


@pytest.mark.parametrize("command", ["ich", "erledigt"])
def test_t6_an_error_at_the_second_step_undoes_the_first(
    w: World, monkeypatch: pytest.MonkeyPatch, command: str
) -> None:
    a, b = ids(w, active(w.conn, party(step(due_on=TODAY), step(due_on=TODAY))))
    before, real = dump(w.conn), memory.change_step

    def second_fails(conn: sqlite3.Connection, actor: int, number: int, *args: Any, **to: Any) -> memory.StepResult:
        return memory.StepResult("refused") if number == b else real(conn, actor, number, *args, **to)

    monkeypatch.setattr(memory, "change_step", second_fails)
    assert say(w, f"{command} {a} {b}") == "Das hat nicht geklappt, geändert hat sich nichts."
    assert dump(w.conn) == before


# ---- T7: a wrong number never ticks off something far away ----------------------------------------------------------


@pytest.mark.parametrize(
    ("days", "direct"),
    [
        (7, True),
        (8, False),
    ],
)
def test_t7_only_a_step_due_soon_is_done_at_once(w: World, days: int, direct: bool) -> None:
    due = TODAY + timedelta(days=days)
    number = active(w.conn, party(step("Kuchen backen", due_on=due), step()))
    a, _ = ids(w, number)
    reply = say(w, f"erledigt {a}")
    if direct:
        assert reply == "Danke, „Kuchen backen“ ist erledigt."
    else:
        assert reply == (
            f"„Kuchen backen“ („Geburtstag Mika“) ist erst am {chat_plans._day(due, TODAY)} dran. Schon erledigt?"
        )
    assert steps(w, number)[0].status == ("done" if direct else "open")
    assert questions(w) == (0 if direct else 1)
    if not direct:
        assert say(w, "ja", delay=1) == "Danke, „Kuchen backen“ ist erledigt."
        assert steps(w, number)[0].status == "done"


@pytest.mark.parametrize("answer", ["nein", "zeig"])
def test_t7_a_no_or_another_message_leaves_the_far_step_open(w: World, answer: str) -> None:
    number = active(w.conn, party(step("Kuchen backen", due_on=CAKE), step()))
    say(w, f"erledigt {ids(w, number)[0]}")
    assert say(w, answer, delay=1).startswith(UNDONE_TEXTS["done"] if answer == "nein" else LAPSED_TEXT)
    say(w, "ja", delay=2)
    assert questions(w) == 0 and steps(w, number)[0].status == "open"


def test_t7_several_with_a_far_one_change_nothing_and_name_it(w: World) -> None:
    spaced(w)
    number = active(w.conn, party(step(due_on=TODAY), step("Kuchen backen", due_on=CAKE), step(due_on=TODAY)))
    a, b, c = ids(w, number)
    before = dump(w.conn)
    assert say(w, f"erledigt {a} {b} {c}") == (
        f"„Kuchen backen“ („Geburtstag Mika“) ist erst am Fr 12.03. dran. {SAME}\n"
        f"Nur das andere: erledigt {a} {c}\nDoch schon erledigt: erledigt {b}"
    )
    assert dump(w.conn) == before
    assert say(w, f"erledigt {b}", delay=1) == "Danke, „Kuchen backen“ ist erledigt."


@pytest.mark.parametrize("far_first", [False, True])
def test_t7_both_printed_commands_count_one_after_the_other(w: World, far_first: bool) -> None:
    spaced(w)
    a, b, c = ids(w, active(w.conn, party(step("A", due_on=TODAY), step("B", due_on=CAKE), step("C", due_on=CAKE))))
    say(w, f"erledigt {a} {b}")
    first, second = (b, a) if far_first else (a, b)
    assert say(w, f"erledigt {first}", delay=1).startswith("Danke, ")
    assert say(w, f"erledigt {second}", delay=2).startswith("Danke, ")
    assert say(w, f"erledigt {c}", delay=3).endswith("Schon erledigt?")  # never named


def test_t8_a_command_instead_of_a_yes_does_not_say_that_nothing_changed(w: World) -> None:
    a, b = ids(w, active(w.conn, party()))
    say(w, f"streiche {a}")
    assert say(w, f"verschiebe {b} auf 12.3.", delay=1) == (
        "Die Frage von eben gilt nicht mehr.\nGut, verschoben auf Fr 12.03.: „Kuchen backen“ („Geburtstag Mika“)."
    )


def test_a_note_without_its_text_is_asked_for_with_the_title(w: World) -> None:
    number = active(w.conn, party())
    assert say(w, f"notiz {number}:") == (
        f"Was soll ich mir zu „Geburtstag Mika“ merken? Schreib es dahinter: notiz {number}: …"
    )


def test_t12_only_words_that_work_are_offered(w: World) -> None:
    family(w, anna="Kim", jonas="Kim")
    spaced(w)
    [own] = ids(w, active(w.conn, party(step("Kuchen backen")), private=True))
    [shared] = ids(w, active(w.conn, party(step("Ort buchen"))))
    assert say(w, f"Oma {own}") == "Dieser Schritt ist nur für dich. Schreib ich oder offen vor die Nummer."
    assert say(w, f"Oma {shared}").endswith("Schreib ich, beide oder offen vor die Nummer.")
    assert say(w, f"Kim {own}").endswith("Es geht mit: ich oder offen.")
    assert say(w, f"Kim {shared} {own}").endswith("Es geht mit: ich oder offen.")
    assert say(w, "das Kuchen und Ort", Reading("übergeben", None, None)).startswith(
        "Was davon? Schreib ich oder offen und dahinter die Nummer."
    )


@pytest.mark.parametrize(
    ("between", "delay", "direct"),
    [
        ((), 1, True),
        (("zeig",), 2, False),
        (("Pause", "Weiter"), 2, False),
        (("später 2 h",), 2, False),
        ((), 601, False),
    ],
)
def test_t7_a_command_moss_has_just_named_acts_once(
    w: World, between: tuple[str, ...], delay: int, direct: bool
) -> None:
    number = active(w.conn, party(step("Kuchen backen", due_on=CAKE), step("Ort buchen")))
    a, _ = ids(w, number)
    assert say(w, f"{a} erledigt").endswith(f"Meinst du „Kuchen backen“? Dann schreib: erledigt {a}")
    for text in between:
        say(w, text, delay=1)
    say(w, f"erledigt {a}", delay=delay)
    assert (steps(w, number)[0].status == "done") is direct


def test_t7_what_moss_named_to_one_parent_does_not_count_for_the_other(w: World) -> None:
    a, _ = ids(w, active(w.conn, party(step("Kuchen backen", due_on=CAKE), step())))
    say(w, f"{a} erledigt")
    assert "Schon erledigt?" in say(w, f"erledigt {a}", member=M2)


def test_t7_another_number_than_the_named_one_asks(w: World) -> None:
    a, b = ids(w, active(w.conn, party(step("Kuchen backen", due_on=CAKE), step("Ort buchen", due_on=CAKE))))
    say(w, f"{a} erledigt")
    assert "Schon erledigt?" in say(w, f"erledigt {b}")


# ---- T8: nothing is dropped without a yes ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("answer", "status", "reply"),
    [
        ("ja", "dropped", "Gestrichen: „Kuchen backen“."),
        ("nein", "open", UNDONE_TEXTS["drop"]),
        ("Na gut", "open", None),
    ],
)
def test_t8_an_active_step_is_dropped_only_after_a_yes(w: World, answer: str, status: str, reply: str | None) -> None:
    number = active(w.conn, party(step("Kuchen backen", due_on=CAKE), step()))
    a, _ = ids(w, number)
    assert say(w, f"streiche {a}") == ("„Kuchen backen“ („Geburtstag Mika“, bis Fr 12.03.) streichen?")
    assert steps(w, number)[0].status == "open"
    said = say(w, answer, delay=1)
    assert reply is None or said == reply
    assert steps(w, number)[0].status == status
    say(w, "ja", delay=2)
    assert steps(w, number)[0].status == status


def test_t8_a_step_of_a_proposal_goes_at_once(w: World) -> None:
    spaced(w)
    old = add(w.conn, party())
    a, _ = ids(w, old)
    reply = say(w, f"streiche {a}")
    assert reply.startswith(
        f"Gestrichen: „Ort buchen“.\nDas ist jetzt Vorschlag {latest(w)}, vorher {old}.\n\nVorschlag für euch beide:"
    )
    assert [s.text for s in steps(w, latest(w))] == ["Kuchen backen"]
    assert questions(w) == 0


# ---- T11: move ------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "day",
    [
        "14.1.2027",
        "nächsten Freitag",
    ],
)
def test_t11_the_past_and_an_unread_day_are_refused(w: World, day: str) -> None:
    number = active(w.conn, party(step("Kuchen backen"), step()))
    a, _ = ids(w, number)
    before = dump(w.conn)
    reply = say(w, f"verschiebe {a} auf {day}")
    assert reply == (
        "„Kuchen backen“ („Geburtstag Mika“): Der Tag ist vorbei, oder ich lese ihn "
        f"nicht. Schreib ihn dahinter: verschiebe {a} auf …"
    )
    assert dump(w.conn) == before


def test_t11_a_missing_day_is_asked_for(w: World) -> None:
    a, _ = ids(w, active(w.conn, party(step("Kuchen backen"), step())))
    before = dump(w.conn)
    assert say(w, f"verschiebe {a}") == (
        f"„Kuchen backen“ („Geburtstag Mika“): Welcher Tag? Schreib ihn dahinter: verschiebe {a} auf …"
    )
    assert dump(w.conn) == before


@pytest.mark.parametrize(("day", "late"), [("14.3.", False), ("15.3.", True)])
def test_t11_after_the_plan_moss_moves_and_says_so(w: World, day: str, late: bool) -> None:
    number = active(w.conn, party())
    a, _ = ids(w, number)
    reply = say(w, f"verschiebe {a} auf {day}")
    assert reply.startswith("Gut, verschoben auf ")
    assert ("Das ist nach „Geburtstag Mika“ (So 14.03.)." in reply) is late
    assert steps(w, number)[0].due_on.month == 3


def checkup(w: World, store: Any = active) -> int:
    child = active(w.conn, person("Mika", born_on=date(2025, 4, 10)))
    content = Plan(
        "U7", "checkup", "U7", TODAY, date(2027, 7, 9), True, "code",
        (Step("Termin für die U7 machen", TODAY, False, "open"), Step("zur U7 gehen", date(2027, 4, 9), True, "open")),
        about=child,
    )  # fmt: skip
    return int(store(w.conn, content, health=True, by=None))


@pytest.mark.parametrize(("day", "late"), [("9.7.2027", False), ("10.7.2027", True)])
def test_t11_after_the_latest_day_of_a_checkup(w: World, day: str, late: bool) -> None:
    number = checkup(w)
    _, b = ids(w, number)
    reply = say(w, f"verschiebe {b} auf {day}")
    assert reply.startswith("Gut, verschoben auf ")
    assert ("Das ist nach dem spätesten Tag für „U7“ (Fr 09.07.)." in reply) is late


def test_t11_a_time_of_day_is_named_and_the_sentence_for_a_reminder_works(w: World) -> None:
    number = active(w.conn, party(step("Kuchen backen"), step()))
    a, _ = ids(w, number)
    reply = say(w, f"verschiebe {a} auf 12.3. um 15 Uhr")
    assert reply.startswith("Gut, verschoben auf Fr 12.03.: ") and "Die Uhrzeit merke ich mir dabei nicht." in reply
    assert steps(w, number)[0].due_on == CAKE
    sentence = reply.partition("Dafür ist eine Erinnerung da: ")[2]
    assert sentence == "Erinnere mich am 12.03. um … Uhr an …"
    assert isinstance(parse.parse(sentence, NOW_DT), parse.Unclear)  # the hour is for the parent to say
    got = parse.parse(sentence.replace("…", "15", 1).replace("…", "Kuchen backen"), NOW_DT)
    assert isinstance(got, parse.Proposal) and (got.at.date(), got.text) == (CAKE, "Kuchen backen")


def test_t11_the_weekday_of_today_asks_with_two_commands_that_work(w: World) -> None:
    number = active(w.conn, party(step("Kuchen backen"), step()))
    a, _ = ids(w, number)
    reply = say(w, f"verschiebe {a} auf Freitag")
    first, second = re.findall(r"verschiebe \d+ auf \S+", reply)
    assert "heute oder in einer Woche" in reply
    say(w, first)
    assert steps(w, number)[0].due_on == TODAY
    say(w, second)
    assert steps(w, number)[0].due_on == TODAY + timedelta(days=7)


def test_t11_a_proposal_is_moved_in_a_new_version(w: World) -> None:
    old = add(w.conn, party(step("Kuchen backen"), step()))
    a, _ = ids(w, old)
    reply = say(w, f"verschiebe {a} auf 12.3.")
    assert f"Das ist jetzt Vorschlag {latest(w)}, vorher {old}." in reply and "Kuchen backen, bis Fr 12.03." in reply
    assert steps(w, latest(w))[0].due_on == CAKE


def test_t11_a_checkup_changed_as_a_proposal_keeps_its_latest_day(w: World) -> None:
    number = checkup(w, store=add)
    a, _ = ids(w, number)
    say(w, f"verschiebe {a} auf 1.3.")
    found = memory.entry(w.conn, M1, latest(w))
    assert found is not None and isinstance(found.content, Plan) and found.health
    assert (found.content.kind, found.content.end_on, found.content.origin) == ("checkup", date(2027, 7, 9), "person")


# ---- T12: who does it -----------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("who", "owner", "member", "said"),
    [
        ("ich", "member", M1, "Gut, du machst "),
        ("beide", "both", None, "Für euch beide: "),
        ("der andere", "member", M2, "Gut, Jonas übernimmt "),
        ("Jonas", "member", M2, "Gut, Jonas übernimmt "),
        ("Anna", "member", M1, "Gut, du machst "),
    ],
)
def test_t12_each_way_to_say_who(w: World, who: str, owner: str, member: int | None, said: str) -> None:
    family(w)
    spaced(w)
    number = active(w.conn, party(step("Kuchen backen", due_on=CAKE), step()))
    a, _ = ids(w, number)
    reply = say(w, f"{who} {a}")
    assert reply.startswith(f"{said}„Kuchen backen“ (Fr 12.03.).")
    assert reply.endswith(f"\nZurücknehmen: offen {a}")
    assert ("Das steht im nächsten Briefing." in reply) is (member == M2)
    assert (steps(w, number)[0].owner, steps(w, number)[0].member_id) == (owner, member)


def test_t12_a_parent_enrolled_again_is_found_by_the_same_name(w: World) -> None:
    family(w)
    old, new = M2, 7353
    w.conn.execute("UPDATE member SET active = 0 WHERE id = ?", (old,))
    w.conn.execute("INSERT INTO member (id, channel, address, role) VALUES (?, 'cli', 'new', 'parent')", (new,))
    number = add(w.conn, person("Jonas", nicknames=(), role="parent", born_on=None))
    assert link_person(w.conn, new, number)
    assert memory.activate(w.conn, M1, number, NOW).outcome == "activated"
    plan_ = active(w.conn, party())
    a, b = ids(w, plan_)
    assert say(w, f"Jonas {a}").startswith("Gut, Jonas übernimmt ")
    assert say(w, f"der andere {b}").startswith("Gut, Jonas übernimmt ")
    assert [s.member_id for s in steps(w, plan_)] == [new, new]


@pytest.mark.parametrize("text", ["beide {}", "verschiebe {} auf 12.3."])
def test_t12_a_change_that_changes_nothing_makes_no_new_version(w: World, text: str) -> None:
    number = add(w.conn, party(step("Kuchen backen", due_on=CAKE, due_fixed=True, owner="both"), step()))
    say(w, f"zeig {number}", member=M2)
    before = dump(w.conn)
    assert "ersetzt" not in say(w, text.format(ids(w, number)[0]))
    assert dump(w.conn) == before


@pytest.mark.parametrize("text", ["zurück {}", "nicht {}"])
def test_t12_a_word_that_is_no_person(w: World, text: str) -> None:
    a, _ = ids(w, active(w.conn, party()))
    assert "nur an euch beide" not in say(w, text.format(a))


def test_t8_the_yes_does_not_count_once_the_other_parent_has_changed_the_step(w: World) -> None:
    number = active(w.conn, party(step("Kuchen backen", due_on=CAKE), step()))
    a, _ = ids(w, number)
    say(w, f"streiche {a}")
    say(w, f"verschiebe {a} auf 10.3.", member=M2, delay=1)
    assert say(w, "ja", delay=2) == UNKNOWN_TEXT
    assert steps(w, number)[0].status == "open"


def test_t11_after_a_change_no_day_of_a_letter_is_called_named(w: World) -> None:
    fixed = (step("Kostüm abgeben", due_fixed=True), step("Krapfen bestellen", due_fixed=True), step("Schminke"))
    number = add(w.conn, party(*fixed, origin="text"))
    assert "laut Text bis" in say(w, f"zeig {number}")
    reply = say(w, f"verschiebe {ids(w, number)[0]} auf 12.3.")
    assert "• Kostüm abgeben, bis Fr 12.03." in reply and "• Krapfen bestellen, bis Mo 01.02." in reply
    assert "• Schminke, etwa bis" in reply and "fest" not in reply and "laut Text" not in reply


OWNERS: dict[str, tuple[str, int | None]] = {
    "ich": ("member", M1),
    "beide": ("both", None),
    "offen": ("open", None),
    "der andere": ("member", M2),
}


@pytest.mark.parametrize(
    ("before", "now", "proposed"),
    [
        ("ich", "beide", False),
        ("der andere", "ich", True),
    ],
)
def test_t12_the_undo_command_brings_back_who_did_it(w: World, before: str, now: str, proposed: bool) -> None:
    spaced(w)
    owner, member = OWNERS[before]
    content = party(step("Kuchen backen", due_on=CAKE, owner=owner, member_id=member), step())
    number = (add if proposed else active)(w.conn, content)
    reply = say(w, f"{now} {ids(w, number)[0]}")
    assert "„Kuchen backen“ (Fr 12.03.)" in reply
    undo = re.findall(r"^Zurücknehmen: (.+)$", reply, re.M)
    assert len(undo) == (now != before)
    if undo:
        say(w, undo[0], delay=1)
    [last] = [e for s in ("active", "proposed") for e in memory.entries(w.conn, M1, "plan", s) if e.id >= number]
    first = steps(w, last.id)[0]
    assert (first.owner, first.member_id) == (owner, member)


def test_t12_only_the_parents_can_do_it(w: World) -> None:
    family(w)
    spaced(w)
    number = active(w.conn, party())
    a, _ = ids(w, number)
    before = dump(w.conn)
    assert say(w, f"Oma {a}") == "Abgeben geht nur an euch beide. Schreib ich, beide oder offen vor die Nummer."
    assert say(w, f"Oma {a}.").startswith("Abgeben geht nur an euch beide.")
    for text in ("Gleis 99", f"Größe {a} und mehr", f"Nummer {a}", f"Oma {a} Kuchen"):
        assert say(w, text).startswith(UNKNOWN_TEXT)
        say(w, "nein")  # to the thought that may be offered
    assert dump(w.conn) == before


def test_t12_a_name_with_the_number_of_a_step_nobody_may_change_is_no_command(w: World) -> None:
    family(w)
    secret = active(w.conn, party(), by=M2, private=True)
    done = active(w.conn, party(step(), step()))
    w.conn.execute("UPDATE step SET status = 'done' WHERE id = ?", (ids(w, done)[0],))
    for number, said in ((ids(w, secret, M2)[0], UNKNOWN_TEXT), (ids(w, done)[0], UNKNOWN_AGAIN_TEXT)):
        assert say(w, f"Oma {number}") == said


@pytest.mark.parametrize(("ago", "mode", "ours"), [(5, "round", False), (601, "round", True), (5, "stopped", True)])
def test_t12_an_answer_to_a_question_of_the_facts_part_is_not_taken(w: World, ago: int, mode: Any, ours: bool) -> None:
    a, _ = ids(w, active(w.conn, party()))
    set_asking(w.conn, M1, Asking(mode, "shoe", None, None, NOW - ago, 0))
    assert say(w, f"Mika {a}").startswith("Abgeben geht nur an") is ours


@pytest.mark.parametrize("who", ["der andere", "Jonas"])
def test_t12_a_parent_who_was_switched_off(w: World, who: str) -> None:
    family(w)
    a, _ = ids(w, active(w.conn, party()))
    auth.disable_member(w.conn, M2)
    before = dump(w.conn)
    name = "„Jonas“" if who == "Jonas" else "Ein zweiter Elternteil"
    assert say(w, f"{who} {a}") == f"{name} ist bei mir gerade nicht dabei. {SAME}"
    assert dump(w.conn) == before


def test_t12_there_is_no_second_parent(w: World) -> None:
    w.conn.execute("DELETE FROM member_state WHERE member_id = ?", (M2,))
    w.conn.execute("DELETE FROM settling WHERE member_id = ?", (M2,))
    w.conn.execute("DELETE FROM member WHERE id = ?", (M2,))
    a, _ = ids(w, active(w.conn, party()))
    assert say(w, f"der andere {a}") == f"Ein zweiter Elternteil ist bei mir gerade nicht dabei. {SAME}"


@pytest.mark.parametrize(
    ("who", "proposed"), [("der andere", False), ("der andere", True), ("beide", False), ("Jonas", True)]
)
def test_t12_a_private_plan_is_never_handed_over(w: World, who: str, proposed: bool) -> None:
    family(w)
    a, _ = ids(w, (add if proposed else active)(w.conn, party(), private=True))
    before = dump(w.conn)
    assert say(w, f"{who} {a}") == (
        f"„Ort buchen“ gehört zu „Geburtstag Mika“, und das ist nur für dich. {SAME} Abgeben kann ich davon nichts."
    )
    assert dump(w.conn) == before
    assert say(w, f"ich {a}").startswith("Gut, du machst ")


def test_t12_a_step_of_a_parent_who_is_gone_becomes_open_and_moss_says_so(w: World) -> None:
    old = add(w.conn, party(step("Ort buchen", owner="member", member_id=M2), step("Kuchen backen")))
    _, b = ids(w, old)
    auth.disable_member(w.conn, M2)
    reply = say(w, f"verschiebe {b} auf 12.3.")
    assert "Wieder frei, weil der Elternteil dafür nicht mehr dabei ist: „Ort buchen“." in reply
    assert [s.owner for s in steps(w, latest(w))] == ["open", "open"]


def test_t12_nothing_is_offered_that_cannot_bring_back_who_did_it(w: World) -> None:
    number = active(w.conn, party(step("Ort buchen", owner="member", member_id=M2), step()))
    auth.disable_member(w.conn, M2)
    assert say(w, f"ich {ids(w, number)[0]}") == "Gut, du machst „Ort buchen“ (Mo 01.02.)."


def test_a_damaged_person_costs_only_the_name(
    w: World, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def broken(*_: Any) -> int:
        raise ValueError("Schnurbelwutz")

    a, _ = ids(w, active(w.conn, party()))
    monkeypatch.setattr(chat_plans, "person_of", broken)
    with caplog.at_level(logging.DEBUG):
        assert say(w, f"ich {a}").startswith("Gut, du machst ")
    assert "ValueError" in caplog.text and "Schnurbelwutz" not in caplog.text


# ---- T13: a step that cannot be changed -----------------------------------------------------------------------------

EVERY = ["erledigt {}", "streiche {}", "verschiebe {} auf 12.3.", "ich {}", "beide {}", "offen {}"]


@pytest.mark.parametrize(
    ("command", "status", "said"),
    [
        ("erledigt {}", "done", "„Ort buchen“ ist schon erledigt."),
        ("streiche {}", "dropped", "„Ort buchen“ ist schon gestrichen."),
        ("erledigt {}", "rejected", "„Ort buchen“ gehört zu keinem offenen Plan mehr."),
        ("erledigt {}", "over", "„Ort buchen“ gehört zu keinem offenen Plan mehr."),
    ],
)
def test_t13_a_closed_step_stays_as_it_is(w: World, command: str, status: str, said: str) -> None:
    changes = {"target_on": TODAY - timedelta(days=1)} if status == "over" else {}
    number = add(w.conn, party(**changes)) if status in ("rejected", "expired", "over") else active(w.conn, party())
    a, _ = ids(w, number)
    if status == "rejected":
        set_status(w.conn, number, "rejected")
    elif status == "expired":
        w.conn.execute("UPDATE entry SET asked_again_at = ? WHERE id = ?", (NOW - 8 * DAY, number))
    elif status != "over":
        w.conn.execute("UPDATE step SET status = ? WHERE id = ?", (status, a))
    before = dump(w.conn)
    assert say(w, command.format(a)) == said
    assert dump(w.conn) == before


@pytest.mark.parametrize("command", [*EVERY, "verschiebe {}", "zeig {}", "notiz {}: x", "Oma {}", "{} erledigt"])
def test_t13_a_private_step_of_the_other_parent_is_like_no_step(w: World, command: str) -> None:
    secret = active(w.conn, party(steps=(step("Schnurbelwutz"),)), by=M2, private=True)
    active(w.conn, party())
    [a] = ids(w, secret, M2)
    before = dump(w.conn)
    unknown = say(w, command.format(999)).replace("999", "N")
    for number in (secret, a):  # `zeig` and `notiz` ask for a plan, the others for a step
        say(w, "Hilfe")  # so that it is again the first one moss does not understand
        assert re.sub(rf"\b{number}\b", "N", say(w, command.format(number))) == unknown
    assert dump(w.conn) == before


def test_t13_a_step_of_a_proposal_cannot_be_done_yet(w: World) -> None:
    spaced(w)
    number = add(w.conn, party(step(due_on=TODAY)))
    [a] = ids(w, number)
    before = dump(w.conn)
    assert say(w, f"erledigt {a}") == (
        f"„Laterne basteln“ gehört zu Vorschlag {number}, der ist noch nicht eingeplant. {SAME} Einplanen: ja {number}."
    )
    assert dump(w.conn) == before


def test_t13_the_last_step_of_a_proposal_stays_and_moss_names_the_no(w: World) -> None:
    spaced(w)
    number = add(w.conn, party(step("Ort buchen")))
    before = dump(w.conn)
    assert say(w, f"streiche {ids(w, number)[0]}") == (
        f"„Ort buchen“ ist der letzte Schritt von Vorschlag {number}. Den ganzen Vorschlag weglassen: nein {number}."
    )
    assert dump(w.conn) == before


def test_t13_the_number_of_a_plan_is_not_the_one_of_a_step(w: World) -> None:
    active(w.conn, party(step()))
    number = active(w.conn, plan("Fasching", steps=(step(),)))
    w.conn.execute("DELETE FROM step WHERE id = 2")
    assert say(w, f"streiche {number}") == f"{number} ist ein ganzer Plan. Die Schritte zeigt: zeig {number}."


def test_t13_a_rejected_proposal_is_not_offered_to_be_shown(w: World) -> None:
    spaced(w)
    add(w.conn, person("Leni"))
    number = add(w.conn, party())
    set_status(w.conn, number, "rejected")
    w.conn.execute("DELETE FROM step WHERE id = ?", (number,))
    assert say(w, f"erledigt {number}") == f"Unter {number} finde ich keinen offenen Schritt. {ALL}"


def test_t13_g8_an_unknown_number(w: World) -> None:
    assert say(w, "erledigt 73") == f"Unter 73 finde ich keinen offenen Schritt. {ALL}"


# ---- questions back -------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("link", ["und lieber", "oder", "und nicht"])
def test_two_numbers_with_a_word_between_change_nothing(w: World, link: str) -> None:
    a, b = ids(w, active(w.conn, party(step(due_on=TODAY), step(due_on=TODAY))))
    before = dump(w.conn)
    assert SAME in say(w, f"erledigt {a} {link} {b}")
    assert dump(w.conn) == before and questions(w) == 0


@pytest.mark.parametrize(
    ("text", "reply"),
    [
        ("streiche", f"Welcher Schritt? Schreib streiche und dahinter die Nummer. {ALL}"),
        ("notiz", "Was soll ich mir merken? Schreib es dahinter: notiz …"),
        ("erledigt 37-39", chat_plans.UNSURE_TEXT),
        ("fertig", f"Du hast noch nichts geantwortet. Einen Schritt hakst du ab mit erledigt und seiner Nummer. {ALL}"),
    ],
)
def test_what_is_missing_is_asked_for(w: World, text: str, reply: str) -> None:
    before = dump(w.conn)
    assert say(w, text) == reply
    assert dump(w.conn) == before


def test_two_commands_to_choose_from_name_their_steps(w: World) -> None:
    a, b = ids(w, active(w.conn, party()))
    assert say(w, f"streiche {a} und {b}") == (
        f"{SAME} Was davon meinst du?\nstreiche {a}: „Ort buchen“\nstreiche {b}: „Kuchen backen“"
    )


@pytest.mark.parametrize(
    "word",
    [
        "ja",
        "nein",
    ],
)
def test_a_bare_word_never_hits_a_proposal(w: World, word: str) -> None:
    number = add(w.conn, party())
    say(w, f"zeig {number}")
    before = dump(w.conn)
    say(w, word, delay=1)
    assert dump(w.conn) == before


# ---- T14: the note --------------------------------------------------------------------------------------------------


def finish(w: World, **options: Any) -> int:
    spaced(w)
    number = active(w.conn, party(step("Kuchen backen", due_on=TODAY)), **options)
    say(w, f"erledigt {ids(w, number)[0]}")
    return number


def note(w: World, number: int) -> str | None:
    found = memory.entry(w.conn, M1, number)
    assert found is not None and isinstance(found.content, Plan)
    return found.content.note


def test_t14_the_question_stands_once_below_the_last_step(w: World) -> None:
    number = active(w.conn, party(step("Kuchen backen", due_on=TODAY), step("Ort buchen", due_on=CAKE)))
    a, b = ids(w, number)
    assert say(w, f"erledigt {a}") == "Danke, „Kuchen backen“ ist erledigt."
    say(w, f"erledigt {b}")
    assert (
        say(w, "ja", delay=1)
        == f"Danke, „Ort buchen“ ist erledigt. Damit ist „Geburtstag Mika“ fertig.\n{NOTE.format(number)}"
    )


def test_t14_the_same_question_without_a_yes(w: World) -> None:
    number = active(w.conn, party(step("Kuchen backen", due_on=TODAY)))
    assert say(w, f"erledigt {ids(w, number)[0]}") == (
        f"Danke, „Kuchen backen“ ist erledigt. Damit ist „Geburtstag Mika“ fertig. {NOTE.format(number)}"
    )


def test_t14_a_private_plan_asks_only_its_parent(w: World) -> None:
    number = active(w.conn, party(step(due_on=TODAY)), private=True)
    assert "Was willst du dir zu „Geburtstag Mika“ fürs nächste Jahr merken?" in say(w, f"erledigt {ids(w, number)[0]}")


def test_t14_a_note_without_a_number_never_takes_the_place_of_a_private_one(w: World) -> None:
    spaced(w)
    shared = active(w.conn, party(step(due_on=TODAY)))
    private = active(w.conn, plan("Untersuchung", steps=(step(due_on=TODAY),)), private=True, health=True)
    reply = say(w, f"erledigt {ids(w, shared)[0]} {ids(w, private)[0]}")
    assert reply.endswith(VISIT.format("Untersuchung", private))  # one question, and health comes first
    assert say(w, "notiz Befund erst in zwei Wochen", delay=1).startswith("Zu welchem Plan?")
    assert note(w, shared) is note(w, private) is None


def test_t14_after_an_error_no_note_finds_a_plan(w: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """The last write fails: the parent got no reply, so the question for a note was never read."""
    spaced(w)
    entry = active(w.conn, party(step(due_on=TODAY)))
    [number] = ids(w, entry)
    real = chat_plans._question_after

    def fails(*args: Any) -> None:
        real(*args)
        raise sqlite3.OperationalError("database or disk is full")

    with monkeypatch.context() as m:
        m.setattr(chat_plans, "_question_after", fails)
        with pytest.raises(sqlite3.OperationalError):
            say(w, f"erledigt {number}")
    assert steps(w, entry)[0].status == "open"
    assert say(w, "notiz Hallo", delay=1).startswith("Zu welchem Plan?")


@pytest.mark.parametrize("text", ["Danke", "Erinnere mich morgen um 15 Uhr an das Paket", "Mehr Kuchen"])
def test_t14_no_other_message_becomes_the_note(w: World, text: str) -> None:
    number = finish(w)
    say(w, text, delay=1)
    assert note(w, number) is None


@pytest.mark.parametrize(("minutes", "stored"), [(59, True), (60, True), (61, False)])
def test_t14_the_number_may_be_missing_for_an_hour(w: World, minutes: int, stored: bool) -> None:
    number = finish(w)
    reply = say(w, "notiz Ort schon im\nDezember buchen", delay=minutes * 60)
    if stored:
        assert reply == "Notiert zu „Geburtstag Mika“: „Ort schon im Dezember buchen“. Das lest ihr beide."
        assert note(w, number) == "Ort schon im Dezember buchen"
        return
    assert reply == f"Zu „Geburtstag Mika“? Dann schreib: notiz {number}: Ort schon im Dezember buchen"
    assert note(w, number) is None
    say(w, reply.partition("schreib: ")[2], delay=minutes * 60 + 1)
    assert note(w, number) == "Ort schon im Dezember buchen"


@pytest.mark.parametrize(
    "text",
    [
        "Danke",
        "zeig",
        "ja",
    ],
)
def test_t14_a_note_without_a_number_counts_only_as_the_very_next_message(w: World, text: str) -> None:
    number = finish(w)
    say(w, text, delay=1)
    assert say(w, "notiz Mehr Saft", delay=2) == f"Zu welchem Plan? Schreib hinter notiz auch seine Nummer. {RUNNING}"
    assert note(w, number) is None


def test_t14_a_message_moss_sends_by_itself_ends_it_too(w: World) -> None:
    number = finish(w)
    chat_plans.end_talk(M1)
    assert say(w, "notiz Mehr Saft", delay=1).startswith("Zu welchem Plan?")
    assert note(w, number) is None


@pytest.mark.parametrize("end", ["dropped", "two", "health"])
def test_t14_the_note_for_a_private_plan_never_goes_to_the_shared_one_before(w: World, end: str) -> None:
    """The way it was found: the shared plan was asked for, then a private one ends without such a question."""
    due = step("Kette kaufen", due_on=TODAY)
    secrets = [
        active(
            w.conn, plan("Kur" if end == "health" else "Brosche", steps=(due,)), private=True, health=end == "health"
        )
    ]
    secrets += [active(w.conn, plan("Überraschung", steps=(due,)), private=True)] if end == "two" else []
    number = finish(w)
    own = " ".join(str(ids(w, secret)[0]) for secret in secrets)
    say(w, f"streiche {own}" if end == "dropped" else f"erledigt {own}", delay=1)
    if end == "dropped":
        say(w, "ja", delay=2)
    assert say(w, "notiz Kette gibt es schon", delay=3).startswith("Zu welchem Plan?")
    assert note(w, number) is None


def test_t14_the_question_was_for_the_other_parent(w: World) -> None:
    number = finish(w)
    assert say(w, "notiz Mehr Saft", member=M2, delay=1).startswith("Zu welchem Plan?")
    assert note(w, number) is None


@pytest.mark.parametrize(("length", "stored"), [(500, True), (501, False)])
def test_t14_a_note_that_is_too_long_is_said(w: World, length: int, stored: bool) -> None:
    number = finish(w)
    reply = say(w, "notiz " + "a" * length, delay=1)
    assert (note(w, number) is not None) is stored
    if not stored:
        assert reply == "Die Notiz ist zu lang, 501 Zeichen, höchstens 500 gehen. Gespeichert ist sie nicht."


def test_t14_a_sign_that_cannot_be_stored_is_said(w: World) -> None:
    number = finish(w)
    assert say(w, "notiz Ort \u6771\u4eac", delay=1).startswith("Ein Zeichen darin kann ich nicht speichern")
    assert note(w, number) is None


def test_t14_a_second_note_is_added_and_nothing_is_lost(w: World) -> None:
    number = finish(w)
    say(w, "notiz Mehr Saft", delay=1)
    assert say(w, f"notiz {number}: Weniger „Saft“", delay=2) == (
        f"Notiert zu „Geburtstag Mika“: „{note(w, number)}“. Das lest ihr beide."
    )
    assert (note(w, number) or "").startswith("Mehr Saft; Weniger ") and "„" not in (note(w, number) or "")


def test_t14_two_notes_that_are_too_long_together_are_said(w: World) -> None:
    number = finish(w)
    say(w, "notiz " + "a" * 300, delay=1)
    assert say(w, f"notiz {number}: " + "b" * 199, delay=2) == (
        "Mit der Notiz, die schon da ist: Die Notiz ist zu lang, 501 Zeichen, höchstens 500 gehen. "
        "Gespeichert ist sie nicht."
    )
    assert note(w, number) == "a" * 300
    say(w, f"notiz {number}: " + "b" * 198, delay=3)
    assert len(note(w, number) or "") == 500


def test_t14_a_note_on_a_private_plan_is_read_by_nobody_else(w: World) -> None:
    finish(w, private=True)
    assert say(w, "notiz Mehr Saft", delay=1) == "Notiert zu „Geburtstag Mika“: „Mehr Saft“."


@pytest.mark.parametrize(("text", "health"), [("Impfung vorher machen", True), ("Mehr Saft", False)])
def test_t14_a_note_about_health_marks_the_plan(w: World, text: str, health: bool) -> None:
    number = finish(w)
    say(w, f"notiz {text}", delay=1)
    found = memory.entry(w.conn, M1, number)
    assert found is not None and found.health is health


def test_t14_without_a_readable_family_a_note_counts_as_health(w: World, monkeypatch: pytest.MonkeyPatch) -> None:
    def damaged(*_: Any) -> Any:
        raise chat_plans.family.Damaged("family list unusable")

    number = finish(w)
    monkeypatch.setattr(chat_plans.family, "for_filter", damaged)
    reply = say(w, "notiz Mehr Saft", delay=1)
    assert note(w, number) is None  # nobody can say either whether it is about a present
    say(w, reply.partition("schreib: ")[2], delay=2)
    found = memory.entry(w.conn, M1, number)
    assert found is not None and found.health is True and note(w, number) == "Mehr Saft"


def test_t14_a_note_needs_a_plan_that_runs_or_is_finished(w: World) -> None:
    proposed, other = add(w.conn, party()), active(w.conn, rhythm())
    before = dump(w.conn)
    assert say(w, f"notiz {proposed}: x") == (
        f"Eine Notiz geht erst, wenn der Vorschlag eingeplant ist. Einplanen: ja {proposed}."
    )
    for number in (other, 99):
        assert say(w, f"notiz {number}: x") == f"Unter {number} finde ich keinen Plan für eine Notiz. {RUNNING}"
    assert dump(w.conn) == before


# ---- T16: the next appointment --------------------------------------------------------------------------------------


def test_t16_the_steps_are_the_ones_of_the_checkup_part(w: World) -> None:
    child = active(w.conn, person("Mika", born_on=date(2025, 4, 10)))
    numbers = checkups.propose_due(w.conn, forgotten=(), now=NOW)
    found = [e for e in (memory.entry(w.conn, M1, n) for n in numbers) if e is not None]
    assert found and all(isinstance(e.content, Plan) and e.content.about == child for e in found)
    for e in found:
        assert isinstance(e.content, Plan)
        texts = [form.format(e.content.occasion) for form in (chat_plans._APPOINTMENT, chat_plans._VISIT)]
        assert [s.text for s in e.content.steps] == texts


@pytest.mark.parametrize("first_done", [False, True])
def test_t16_after_the_visit_moss_asks_for_the_next_appointment(w: World, first_done: bool) -> None:
    number = checkup(w)
    a, b = ids(w, number)
    if first_done:
        say(w, f"erledigt {a}")
    later = (date(2027, 4, 9) - TODAY).days * DAY
    assert say(w, f"erledigt {b}", delay=later) == f"Danke, „zur U7 gehen“ ist erledigt. {VISIT.format('U7', number)}"


def test_t16_after_the_yes_to_the_visit_too(w: World) -> None:
    number = checkup(w)
    _, b = ids(w, number)
    assert "Schon erledigt?" in say(w, f"erledigt {b}")
    assert say(w, "ja", delay=1) == f"Danke, „zur U7 gehen“ ist erledigt.\n{VISIT.format('U7', number)}"


def test_t16_a_dropped_visit_asks_nothing(w: World) -> None:
    number = checkup(w)
    a, b = ids(w, number)
    say(w, f"streiche {b}")
    assert say(w, "ja", delay=1) == "Gestrichen: „zur U7 gehen“."
    assert say(w, f"erledigt {a}", delay=2) == "Danke, „Termin für die U7 machen“ ist erledigt."


def test_t16_after_making_the_appointment_moss_asks_for_its_day(w: World) -> None:
    number = checkup(w)
    a, b = ids(w, number)
    reply = say(w, f"erledigt {a}")
    assert reply == (
        f"Danke, „Termin für die U7 machen“ ist erledigt. Wann ist er? Schreib den Tag dahinter: verschiebe {b} auf …"
    )
    say(w, reply.partition("dahinter: ")[2].replace("…", "9.4."), delay=1)
    assert steps(w, number)[1].due_on == date(2027, 4, 9)


def test_t16_another_plan_about_health(w: World) -> None:
    number = active(w.conn, plan("Reha", steps=(step(due_on=TODAY), step(due_on=TODAY))), health=True)
    a, b = ids(w, number)
    assert say(w, f"erledigt {a}") == "Danke, „Laterne basteln“ ist erledigt."
    assert say(w, f"erledigt {b}") == (
        f"Danke, „Laterne basteln“ ist erledigt. Damit ist „Reha“ fertig. {VISIT.format('Reha', number)}"
    )


@pytest.mark.parametrize("health", [False, True])
def test_t16_a_dropped_last_step_asks_nothing(w: World, health: bool) -> None:
    number = active(w.conn, party(step("Kuchen backen")), health=health)
    say(w, f"streiche {ids(w, number)[0]}")
    assert say(w, "ja", delay=1) == "Gestrichen: „Kuchen backen“. Damit ist „Geburtstag Mika“ fertig."


# ---- zeig -----------------------------------------------------------------------------------------------------------


def test_zeig_lists_what_runs_and_what_is_open(w: World) -> None:
    one = active(w.conn, party())
    two = add(w.conn, plan("Winterschuhe", target_on=date(2027, 1, 29)))
    assert say(w, "zeig") == (
        f"Geplant\n• Geburtstag Mika, So 14.03. ({one})\n\nNoch offen\n• Winterschuhe, Fr 29.01. ({two})\n\n"
        f"Mehr dazu: zeig {one}"
    )


def test_zeig_sorts_by_day_and_leaves_out_what_is_closed_or_not_for_this_parent(w: World) -> None:
    active(w.conn, party())
    active(w.conn, plan("Fasching", target_on=date(2027, 2, 26)), private=True)
    active(w.conn, plan("Schnurbelwutz"), by=M2, private=True)
    set_status(w.conn, add(w.conn, plan("Abgelehnt")), "rejected")
    set_status(w.conn, add(w.conn, plan("Fertig")), "done")
    add(w.conn, plan("Vorbei", target_on=TODAY - timedelta(days=1)))
    assert say(w, "zeig") == (
        "Geplant\n• Fasching, Fr 26.02., nur für dich (4)\n• Geburtstag Mika, So 14.03. (1)\n\nMehr dazu: zeig 4"
    )


def test_zeig_with_nothing_to_show(w: World) -> None:
    assert say(w, "zeig") == "Gerade ist nichts geplant, und offen ist auch nichts."


def test_zeig_a_running_plan_shows_every_step(w: World) -> None:
    family(w)
    spaced(w)
    content = party(
        step("Ort buchen", owner="member", member_id=M2),
        step("Kuchen backen", due_on=CAKE, due_fixed=True, owner="member", member_id=M1),
        step("Saft kaufen"),
        step("Spiele"),
        note="Früher anfangen",
    )
    number = active(w.conn, content)
    a, b, c, d = ids(w, number)
    w.conn.execute("UPDATE step SET status = 'done' WHERE id = ?", (c,))
    w.conn.execute("UPDATE step SET status = 'dropped' WHERE id = ?", (d,))
    assert say(w, f"zeig {number}").split("\n") == [
        f"Plan für euch beide: „Geburtstag Mika“, So 14.03. ({number})",
        "",
        "Schritte",
        f"• Ort buchen, etwa bis Mo 01.02., für Jonas ({a})",
        f"• Kuchen backen, bis Fr 12.03., für dich ({b})",
        "",
        "Erledigt",
        f"• Saft kaufen ({c})",
        f"• Spiele, gestrichen ({d})",
        "",
        "Notiz: „Früher anfangen“",
        "",
        "Ändern geht mit erledigt, verschiebe, streiche oder ich und der Nummer",
    ]
    assert memory.marker(w.conn, f"shown-{M1}-{number}") is None


def test_zeig_a_finished_and_a_rejected_plan(w: World) -> None:
    number = finish(w)
    assert say(w, f"zeig {number}").endswith("\nDer Plan ist fertig.")
    rejected = add(w.conn, plan("Fasching"))
    set_status(w.conn, rejected, "rejected")
    assert say(w, f"zeig {rejected}") == "„Fasching“ ist kein offener Vorschlag mehr."


def test_zeig_a_proposal_notes_that_this_parent_has_seen_it(w: World, monkeypatch: pytest.MonkeyPatch) -> None:
    stopped: list[tuple[int, int]] = []
    monkeypatch.setattr(chat_plans.chat_facts, "stop_asking", lambda _, member, now: stopped.append((member, now)))
    number = add(w.conn, party())
    assert say(w, f"zeig {number}", member=M2) == chat_plans.plan_text(w.conn, M2, number, NOW)
    assert memory.marks(w.conn, M2, "shown") == {number: "2027-01-15"} and memory.marks(w.conn, M1, "shown") == {}
    assert stopped == [(M2, NOW)]


def test_zeig_what_is_no_plan(w: World) -> None:
    number = active(w.conn, rhythm())
    for n in (number, 17):
        assert say(w, f"zeig {n}") == f"Unter {n} finde ich nichts."


# ---- words instead of a number (D12, G9) ----------------------------------------------------------------------------


def invitations(w: World) -> tuple[int, int]:
    spaced(w)
    number = active(w.conn, party(step("Einladungen verteilen", due_on=CAKE), step("Kuchen backen")))
    return number, ids(w, number)[0]


@pytest.mark.parametrize(
    ("text", "reply", "left"),
    [
        ("streiche die Einladungen", "„Einladungen verteilen“ ({}) streichen?", ("open", CAKE.isoformat())),
        (
            "verschiebe die Einladungen auf 12.2.",
            "„Einladungen verteilen“ ({}) liegt jetzt auf Fr 12.02." + BACK,
            ("open", "2027-02-12"),
        ),
    ],
)
def test_g9_a_command_without_a_number_finds_the_step_without_claude(
    w: World, text: str, reply: str, left: tuple[str, str]
) -> None:
    """Since W8-1 a sentence that names one step is carried out, or asked about if it would lose something."""
    _, a = invitations(w)
    assert say(w, text) == reply.format(a)
    assert w.reader.execute("SELECT status, due_on FROM step WHERE id = ?", (a,)).fetchone() == left


@pytest.mark.parametrize(
    ("text", "reply"),
    [
        ("Die Einladungen sind raus", "Danke, „Einladungen verteilen“ ({}) ist erledigt." + BACK),
        ("Einladungen auf 12.2.", "Soll ich „Einladungen verteilen“ ({}) auf Fr 12.02. verschieben?"),
        ("Einladung später", "Gut, „Einladungen verteilen“ ({}) bleibt offen bis Fr 12.03."),
        (
            "Die Einladungen macht Jonas",
            "Gut, „Einladungen verteilen“ ({}) übernimmt Jonas. Jonas liest es im nächsten Briefing." + BACK,
        ),
    ],
)
def test_g9_what_the_code_understands_is_not_sent_to_claude(w: World, text: str, reply: str) -> None:
    family(w)
    _, a = invitations(w)
    assert say(w, text) == reply.format(a)  # no script: Claude is not asked


def test_g9_the_named_command_acts_at_once_and_only_once(w: World) -> None:
    number, a = invitations(w)
    assert say(w, "Die Einladungen sind raus").startswith(f"Danke, „Einladungen verteilen“ ({a}) ist erledigt.")
    assert say(w, f"erledigt {a}", delay=1) == "„Einladungen verteilen“ ist schon erledigt."


def test_g9_several_steps_are_a_list_with_commands(w: World) -> None:
    number = active(w.conn, party(*(step(f"Kita-Beitrag {i}") for i in "ABCDEF")))
    a = ids(w, number)
    before = dump(w.conn)
    said = say(w, "streiche das mit dem Kita-Beitrag")
    assert said == "Da passt zu viel. Schreib bitte ein Wort mehr oder die Nummer."
    assert dump(w.conn) == before
    assert say(w, f"streiche {a[0]}", delay=1).startswith("„Kita-Beitrag A“")


@pytest.mark.parametrize("secret", [False, True])
def test_g9_nothing_found_says_nothing_about_the_other_parent(w: World, secret: bool) -> None:
    if secret:
        active(w.conn, party(step("Geschenk kaufen")), by=M2, private=True)
    assert say(w, "Schieb das Geschenk auf Freitag") == "Dazu finde ich nichts Offenes."
    said = say(w, "Das Geschenk ist da", Reading("erledigt", None, None))  # not "nothing is open": that may be untrue
    assert said == chat_plans.NOTHING_TEXT


def test_g9_words_find_a_step_of_a_proposal_too(w: World) -> None:
    spaced(w)
    number = add(w.conn, party(step("Krapfen bestellen"), step("Kostüm nähen")))
    a, _ = ids(w, number)
    before = dump(w.conn)
    not_yet = f"{a} gehört zu einem Vorschlag, der noch nicht eingeplant ist. Einplanen: ja {number}"
    named = f"Meinst du „Krapfen bestellen“ aus „Geburtstag Mika“ ({a})? Dann schreib: "
    assert say(w, "verschiebe die Krapfen auf 12.2.") == f"{named}verschiebe {a} auf 12.02."
    for text in ("erledigt: Krapfen", "Krapfen sind bestellt"):
        assert say(w, text) == not_yet
    assert dump(w.conn) == before
    active(w.conn, party(step("Krapfen abholen")))
    assert "„Krapfen abholen“" in say(w, "erledigt: Krapfen") and "bestellen" not in say(w, "erledigt: Krapfen")


def test_g9_an_expired_proposal_is_not_searched(w: World) -> None:
    add(w.conn, plan("Vorbei", target_on=TODAY - timedelta(days=1), steps=(step("Krapfen bestellen"),)))
    assert say(w, "streiche die Krapfen") == "Dazu finde ich nichts Offenes."


def test_g9_several_steps_without_a_day_or_a_person(w: World) -> None:
    a, b = ids(w, active(w.conn, party(step("Kuchen backen"), step("Kuchen holen"))))
    assert say(w, "Der Kuchen später", Reading("verschieben", None, None)) == (
        "Was davon? Schreib den Tag dahinter.\n"
        f"verschiebe {a} auf …: „Kuchen backen“\nverschiebe {b} auf …: „Kuchen holen“"
    )
    assert say(w, "Den Kuchen soll wer anders machen", Reading("übergeben", None, None)) == (
        f"Was davon? Schreib ich, beide oder offen und dahinter die Nummer.\n{a}: „Kuchen backen“\n{b}: „Kuchen holen“"
    )


@pytest.mark.parametrize("name", ["Notiz", "Plan", "🎂"])
def test_g9_a_parent_with_the_name_of_a_command(w: World, name: str) -> None:
    """moss never writes "Notiz 31" for a parent: that is the command for a note."""
    family(w, jonas=name)
    spaced(w)
    [number] = ids(w, active(w.conn, party(step("Kuchen backen"))))
    for member, who in ((M1, "der andere"), (M2, "ich")):
        reply = say(
            w,
            f"Den Kuchen macht {name}",
            *([Reading("übergeben", None, None)] if name == "🎂" or member == M2 else []),
            member=member,
        )
        if name == "🎂":  # nothing a message can name
            assert reply.endswith(f"schreib ich, beide oder offen und dahinter {number}.")
        elif member == M1:
            assert (
                reply.startswith(f"Gut, „Kuchen backen“ ({number}) übernimmt {name}. ")
                and f"{name} {number}" not in reply
            )
        else:
            assert reply == f"Meinst du „Kuchen backen“ aus „Geburtstag Mika“ ({number})? Dann schreib: {who} {number}."
    assert say(w, f"{number} macht {name}") == UNKNOWN_TEXT


def test_g9_a_sentence_that_only_begins_with_erledigt_goes_on(w: World) -> None:
    assert say(w, "erledigt sich von selbst") == UNKNOWN_TEXT


# ---- nothing of a talk shows, and who may change something ----------------------------------------------------------


def test_the_state_and_a_refusal_never_show_their_content(w: World) -> None:
    finish(w)
    for thing in (
        chat_plans._state(M1),
        chat_plans._state(M1).here,
        chat_plans._No("Schnurbelwutz"),
        *chat_plans._parents(w.conn, M1),
    ):
        assert "Schnurbelwutz" not in repr(thing) + str(thing) and "named" not in repr(thing)


MODULES = {name: Path(memory.__file__).with_name(f"{name}.py").read_text(encoding="utf-8")
           for name in ("auth", "chat_facts", "confirm", "family", "memory", "receipt",
                        "scheduler", "state", "store")}  # fmt: skip
WRITES = re.compile(r"\s*(?:INSERT|UPDATE|DELETE|REPLACE|CREATE|DROP|ALTER)\b")


def functions(source: str) -> dict[str, ast.FunctionDef]:
    return {f.name: f for f in ast.parse(source).body if isinstance(f, ast.FunctionDef)}


def texts(function: ast.AST) -> set[str]:
    return {n.value for n in ast.walk(function) if isinstance(n, ast.Constant) and isinstance(n.value, str)}


def named(function: ast.AST) -> set[str]:
    """Every name and every `module.name` in it."""
    found = set()
    for n in ast.walk(function):
        if isinstance(n, ast.Name):
            found.add(n.id)
        elif isinstance(n, ast.Attribute):
            found |= {n.attr, f"{n.value.id}.{n.attr}"} if isinstance(n.value, ast.Name) else {n.attr}
    return found


def writers(modules: dict[str, str] = MODULES) -> set[str]:
    """`module.function` for all that write to the store, directly or by another one. Nobody keeps this list."""
    known = {f"{m}.{name}": f for m, source in modules.items() for name, f in functions(source).items()}
    uses = {at: named(f) for at, f in known.items()}
    found = {at for at, f in known.items() if any(WRITES.match(text) for text in texts(f))}
    while True:
        more = {
            at
            for at, names in uses.items()
            if any(w in names or (w.split(".")[0] == at.split(".")[0] and w.split(".")[1] in names) for w in found)
        }
        if more <= found:
            return found
        found |= more


WRITERS = writers()


def reached(source: str, start: str) -> set[str]:
    """Every function of the file that `start` can get to, by any use of its name."""
    known = functions(source)
    seen, todo = set[str](), [start]
    while todo:
        name = todo.pop()
        if name not in seen:
            seen.add(name)
            todo += named(known[name]) & set(known)
    return seen


def changers(source: str, start: str) -> set[str]:
    known, bare = functions(source), {w.split(".")[1]: w for w in WRITERS}
    said = set().union(*(texts(known[name]) for name in reached(source, start)))
    used = set().union(*(named(known[name]) for name in reached(source, start)))
    attributes = {
        n.attr for name in reached(source, start) for n in ast.walk(known[name]) if isinstance(n, ast.Attribute)
    }
    # `getattr(memory, "...")`, and a module under another name; not a name that is put together from two strings
    return (used & WRITERS) | {bare[text] for text in (said | attributes) & set(bare)}


def test_only_the_first_way_in_changes_anything() -> None:
    source = Path(chat_plans.__file__).read_text(encoding="utf-8")
    assert {
        "memory.change_step",
        "memory.set_note",
        "memory.propose_change",
        "memory.set_marker",
        "confirm.ask",
        "memory.propose",
        "memory.share",
        "memory.let_wait",
        "memory.add_notes",
        "memory.keep_answers",
        "memory.drop_notes",
        "memory.strike_note",
        "memory.mark_stays",
    } == {c for c in changers(source, "claim") if not c.startswith("chat_facts.")}  # the scan sees the real calls
    # only that this person has seen it. What Claude has understood changes nothing: a plan is stored by `thinking`
    for start in ("show_unseen", "handle"):
        assert changers(source, start) == {"memory.set_marker"}
    ours = functions(source)
    called = {n for name in reached(source, "handle") for n in named(ours[name]) if n.startswith("thinking.")}
    assert called & {f"thinking.{name}" for name in functions(Path(thinking.__file__).read_text(encoding="utf-8"))} == {
        "thinking.think",
        "thinking.prepare",
        "thinking.gift_for",
        "thinking.gift_beside",
        "thinking.days_in",
        "thinking.day_text",
        "thinking.spans_in",
        "thinking.shared_calendar",
        "thinking.is_birthday",
        "thinking.is_about_a_present",
        "thinking._fold",  # only the spelling of a text
        "thinking.step_text",
        "thinking.is_ill",  # only looks at the words
    }
    for start in ("after", "plan_text", "reading", "in_talk", "end_talk", "heard", "_which_proposal"):
        assert changers(source, start) == set()
    imported = {a.name for n in ast.walk(ast.parse(source)) if isinstance(n, ast.ImportFrom) for a in n.names}
    assert not imported & {w.split(".")[1] for w in WRITERS}


def test_the_writers_are_the_real_ones() -> None:
    assert {"memory.propose", "memory.forget", "memory._supersede", "confirm.answer", "store.link_person"} <= WRITERS
    assert not {"memory.entry", "memory.entries", "memory.find_step", "auth.parents", "store.asking"} & WRITERS


@pytest.mark.parametrize(
    "plant",
    [
        "memory.change_step(conn, 1, 1, 'done', 0)",
        "getattr(confirm, 'ask')",
        "m = memory; m.change_step(conn, 1, 1, 'done', 0)",
        "scheduler.add_reminder(conn, 1, 'x', None)",
        "_done",
    ],
)
def test_null_control_a_change_behind_claude_is_found(plant: str) -> None:
    source = Path(chat_plans.__file__).read_text(encoding="utf-8")
    anchor = "def _writer("
    assert source.count(anchor) == 1
    planted = source.replace(anchor, f"def _planted(conn):\n    {plant}\n\n\n{anchor}")
    first = '    running = memory.entries(conn, member_id, "plan", "active")\n'
    assert planted.count(first) == 1
    assert changers(planted.replace(first, first + "    _planted(conn)\n"), "handle") != set()


# ---- one way out for a stored text, one builder for a command -------------------------------------------------------

STORED = {"text", "title", "note", "occasion", "label", "name", "questions"}
A_COMMAND = re.compile(
    r"(?<!\w)(?:erledigt|streiche|verschiebe|zeig|notiz|antwort|ja|nein|ich|beide|offen|der andere)\s+(?:\d|…|\Z)"
)


def by_hand(source: str) -> list[str]:
    """Where a message is put together past `quote` and `typed`, in any of the usual ways to put strings together.

    It does not follow a value through a variable (`t = step.text`, then `f"an {t}"`). For that the replies themselves
    are read: `check_text` in `test_chat_plans_printed.py`.
    """
    found = []
    for name, function in functions(source).items():
        for n in ast.walk(function):
            if isinstance(n, ast.Constant) and isinstance(n.value, str) and "„" in n.value:
                found.append(f"{name}: a quotation mark")
            sums = isinstance(n, ast.BinOp) and isinstance(n.op, ast.Add | ast.Mod)
            calls = isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr in ("format", "join")
            if not (isinstance(n, ast.JoinedStr) or sums or calls) or name == "typed":
                continue
            inside = {
                id(x)
                for call in ast.walk(n)
                if isinstance(call, ast.Call) and isinstance(call.func, ast.Name)
                and call.func.id in ("quote", "_quoted", "_words", "_cmd", "_dated", "_step_line", "_title", "_day",
                                     "_source", "_spoken", "in_a_list")
                for x in ast.walk(call)
            }  # fmt: skip
            found += [
                f"{name}: {x.attr}"
                for x in ast.walk(n)
                if isinstance(x, ast.Attribute) and x.attr in STORED and id(x) not in inside
            ]
            if not isinstance(n, ast.JoinedStr):
                found += [
                    f"{name}: {m[0]}" for text in texts(n) for m in A_COMMAND.finditer(text) if m.end() == len(text)
                ]
                continue
            for part, after in zip(n.values, [*n.values[1:], None], strict=True):
                if isinstance(part, ast.Constant) and isinstance(after, ast.FormattedValue):
                    found += [f"{name}: {m[0]}" for m in A_COMMAND.finditer(str(part.value))]
    return found


# No messages: the texts of the two steps of a check-up are only compared, and two notes become one before it is stored.
# What a parent has typed just now goes back into a command, and texts are put together to be judged or stored.
# In a list a title has its marks only if it sounds like moss.
# An answer stands bare behind its question in quotation marks. "Sonst frage ich Ende Januar
# noch einmal" is no command.
NO_MESSAGE = [
    "answer_text: text",
    "_title: title",
    "_title: label",
    "_asks: ich ",
    *["split_answer: text"] * 2,  # a line that goes on with the one above
    *["_question_after: occasion"] * 4,
    "asks_by_itself: occasion",
    "_note: text",
    "_note: note",
    *["_written: text"] * 2,
    "_plan_has_to_stay: title",
    "_plan_has_to_stay: text",
    "before_yes: ja ",  # a message to moss
    "_addition: text",
    "_plan_visit: title",
    "speaks_about: title",
    "speaks_about: occasion",
    "_about_steps: text",
    "_without_what_stays: text",
]


def test_no_message_is_put_together_by_hand() -> None:
    assert by_hand(Path(chat_plans.__file__).read_text(encoding="utf-8")) == NO_MESSAGE


@pytest.mark.parametrize(
    "plant",
    [
        '"an " + step.text',
        '"an {}".format(step.text)',
        '" ".join(["an", step.text])',
        'f"an {step.text}"',
        'f"Dann schreib: ja {number}"',
    ],
)
def test_null_control_a_message_by_hand_is_found(plant: str) -> None:
    source = Path(chat_plans.__file__).read_text(encoding="utf-8")
    assert by_hand(f"{source}\n\ndef _planted():\n    return {plant}\n") != NO_MESSAGE
