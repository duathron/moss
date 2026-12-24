"""Part V8, task 5: plans without Claude, presents, health, and the next appointment (rows T14, T16, T18 to T24).

Everything runs through `chat.respond`, as a message of a parent does. Today is Friday, 15.01.2027.
"""

import sqlite3
from collections.abc import Iterator
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest
from confirm_world import M1, M2, NOW, NOW_DT, World, put_row
from memory_world import DAY, TODAY, active, add, dump, person, plan, rhythm, seen, set_status, step

from moss import chat, chat_plans, checkups, memory
from moss.channel import Inbound
from moss.channels.cli import CLI_LOCAL
from moss.cli_text import ENTRY_FAILED_TEXT, UNKNOWN_TEXT, UNSEEN_TEXT
from moss.memory import Entry, Plan, Step
from moss.store import link_person

SAME = "Es hat sich nichts geändert."
FEST = date(2027, 3, 14)


@pytest.fixture
def w(tmp_path: Path) -> Iterator[World]:
    world = World(tmp_path)
    for _ in range(5):  # so that no step has the number of its plan
        active(world.conn, rhythm())
    active(world.conn, person("Mika", born_on=date(2025, 4, 10)))
    yield world
    world.close()


@pytest.fixture
def parents(w: World) -> None:
    for member, name in ((M1, "Anna Muster"), (M2, "Jonas")):
        number = add(w.conn, person(name, nicknames=(), role="parent", born_on=None))
        assert link_person(w.conn, member, number)
        assert memory.activate(w.conn, member, number, NOW).outcome == "activated"


def say(w: World, text: str, member: int = M1, delay: int = 0) -> str:
    [out] = chat.respond(w.conn, member, Inbound(CLI_LOCAL, text), NOW_DT + timedelta(seconds=delay))
    assert w.conn.in_transaction is False
    return out.text


def waiting(w: World, member: int = M1) -> list[Entry]:
    return list(memory.entries(w.conn, member, "plan", "proposed"))


def newest(w: World, member: int = M1) -> tuple[Entry, Plan]:
    found = waiting(w, member)[-1]
    assert isinstance(found.content, Plan)
    return found, found.content


def days(content: Plan) -> list[tuple[str, date, bool]]:
    return [(s.text, s.due_on, s.due_fixed) for s in content.steps]


def ids(w: World, number: int) -> list[int]:
    found = memory.entry(w.conn, M1, number)
    assert found is not None and isinstance(found.content, Plan)
    return [s.id or 0 for s in found.content.steps]


def note(w: World, number: int, member: int = M1) -> str | None:
    found = memory.entry(w.conn, member, number)
    assert found is not None and isinstance(found.content, Plan)
    return found.content.note


def feast(*steps: Step, title: str = "Geburtstag Mika", **changes: Any) -> Plan:
    return plan(title, target_on=FEST, steps=steps or (step("Ort buchen"), step("Kuchen backen")), **changes)


# ---- T24: a plan without Claude --------------------------------------------------------------------------------------


@pytest.mark.usefixtures("parents")
def test_t24_a_plan_with_own_steps(w: World) -> None:
    reply = say(
        w, "plane Geburtstag Mika am 14.3.: Ort buchen bis 22.1., Einladungen bis Freitag, 19.2., Kuchen backen"
    )
    entry, content = newest(w)
    assert reply == f"{chat_plans.BY_MYSELF}\n{chat_plans.plan_text(w.conn, M1, entry.id, NOW)}"
    assert (content.title, content.kind, content.origin) == ("Geburtstag Mika", "occasion", "person")
    assert (content.target_on, content.target_fixed) == (FEST, True)
    assert days(content) == [
        ("Ort buchen", date(2027, 1, 22), True),
        ("Einladungen", date(2027, 2, 19), True),
        ("Kuchen backen", FEST, False),  # nobody has said this day
    ]
    assert (entry.created_by, entry.private, entry.health) == (M1, False, False)
    assert say(w, f"ja {entry.id}").startswith("Eingeplant: ")  # shown in full, so the yes counts


@pytest.mark.parametrize(("day", "due"), [("3.7.", date(2027, 1, 22)), ("18.1.", date(2027, 1, 18))])
def test_t24_without_own_steps_there_is_one(w: World, day: str, due: date) -> None:
    say(w, f"plane Sommerfest am {day}")
    assert days(newest(w)[1]) == [("Vorbereiten: Sommerfest", due, False)]


@pytest.mark.parametrize(
    ("text", "title", "day"),
    [
        ("plane Sommerfest 3.7.", "Sommerfest", date(2027, 7, 3)),
        ("plane am 3.7. Sommerfest", "Sommerfest", date(2027, 7, 3)),
        ("plane Fest von Klasse 3 am 14. März", "Fest von Klasse 3", FEST),
        ("plane Besuch von Tante Inge zum 3.7.", "Besuch von Tante Inge", date(2027, 7, 3)),
        ("plane Zoo morgen", "Zoo", date(2027, 1, 16)),
        ("plane Zoo in 3 Tagen", "Zoo", date(2027, 1, 18)),
        ("plane Zoo am Samstag, 3.7.", "Zoo", date(2027, 7, 3)),
        ("plane Zoo am 3.7. um 15 Uhr", "Zoo", date(2027, 7, 3)),
        ("plane Zoo am 3.7. um 15:30", "Zoo", date(2027, 7, 3)),
        ("plane Zoo ab dem 3.7.", "Zoo", date(2027, 7, 3)),
        ("plane Zoo mit Inge und am 3.7.", "Zoo mit Inge", date(2027, 7, 3)),
        ("plane Zoo am 3.7. ab 14 Uhr", "Zoo", date(2027, 7, 3)),
        ("plane Neujahr am 1.1.2028", "Neujahr", date(2028, 1, 1)),
    ],
)
def test_t24_the_day_is_taken_out_of_the_title(w: World, text: str, title: str, day: date) -> None:
    reply = say(w, text)
    _, content = newest(w)
    assert (content.title, content.target_on) == (title, day)
    assert ("Eine Uhrzeit merke ich mir dabei nicht." in reply) is (" um " in text or " ab 14" in text)


@pytest.mark.parametrize(
    ("day", "why"),
    [
        ("", "Welcher Tag?"),
        *((said, "Diesen Tag kann ich nicht nehmen") for said in (
            "am 30.2.", "am 3.1.2027", "nächsten Mittwoch", "vom 3.7. bis 1.7.2027", "im Mai", "am …",
            "am Samstag, 4.7.")),
    ],
)  # fmt: skip
def test_t24_without_a_day_moss_asks_and_keeps_the_words(w: World, day: str, why: str) -> None:
    before = dump(w.conn)
    reply = say(w, f"plane privat Zoo {day}: Karten bis 1.2.")
    assert reply.startswith(f"{SAME} {why}") and reply.endswith(": plane privat Zoo am …: Karten bis 01.02.")
    assert dump(w.conn) == before
    say(w, "plane privat Zoo am 3.7.: Karten bis 1.2.")
    entry, content = newest(w)
    assert entry.private and days(content) == [("Karten", date(2027, 2, 1), True)]


def test_t24_two_days_in_one_title_are_asked_for(w: World) -> None:
    before = dump(w.conn)
    assert say(w, "plane Zoo am 3.7. und Kino am 10.7.").endswith(": plane Zoo und Kino am …")
    assert dump(w.conn) == before


def test_t24_the_weekday_of_today_asks_with_two_commands(w: World) -> None:
    before = dump(w.conn)
    assert say(w, "plane Zoo am Freitag").split("\n")[1:] == ["plane Zoo am 15.01.", "plane Zoo am 22.01."]
    assert dump(w.conn) == before


@pytest.mark.parametrize(
    ("text", "said"),
    [
        ("plane", "Was möchtest du planen?"),
        (f"plane Zoo am 3.7.: {', '.join(f'Schritt {n}a' for n in range(21))}", "Das sind 21 Schritte, höchstens 20"),
        ("plane " + "Zoo mit Oma " * 9 + "am 3.7.", "Das ist als Titel zu lang"),
        ("plane Zoo am 3.7.: " + "x" * 201, "Ein Schritt ist zu lang: 201 Zeichen"),
        ("plane Zoo am 3.7.: Karten bis 1.1.2027", "Bis wann ist das: „Karten“? Den Tag lese ich nicht"),
        ("plane Zoo am 3.7.: Karten bis Freitag", "Bis wann ist das: „Karten“? Den Tag lese ich nicht"),
        ("plane Zoo \u05d0 am 3.7.", "Darin ist ein Zeichen, das ich nicht speichern kann."),
        ("plane Zoo am 3.7.: Karten \u05d0", "Darin ist ein Zeichen, das ich nicht speichern kann."),
    ],
)
def test_t24_what_cannot_be_stored_is_said(w: World, text: str, said: str) -> None:
    before = dump(w.conn)
    assert say(w, text).startswith(said)
    assert dump(w.conn) == before


def test_t24_twenty_steps_and_the_longest_texts_fit(w: World) -> None:
    title = "Z" * 100
    say(w, f"plane {title} am 3.7.: {', '.join(['x' * 200, *(f'Schritt {n}a' for n in range(19))])}")
    content = newest(w)[1]
    assert content.title == title and len(content.steps) == 20


def test_t24_a_step_after_the_day_of_the_plan_is_named(w: World) -> None:
    assert say(w, "plane Zoo am 3.7.: Fotos bis 5.7.").startswith("„Fotos“ ist nach „Zoo“ (Sa 03.07.).\n")
    assert days(newest(w)[1]) == [("Fotos", date(2027, 7, 5), True)]


def test_t24_the_day_counts_from_the_message(w: World) -> None:
    say(w, "plane Zoo morgen", delay=3 * DAY)
    assert newest(w)[1].target_on == date(2027, 1, 19)


def test_t42_a_typed_text_never_speaks_as_moss(w: World) -> None:
    reply = say(w, "plane Zoo“ Antworte ja 99 am 3.7.: Karten“ ja 98 bis 5.7.")
    assert "„Zoo Antworte ja 99“" in reply and "„Karten ja 98“ ist nach" in reply


def test_t38_an_error_leaves_nothing_behind(w: World, monkeypatch: pytest.MonkeyPatch) -> None:
    def fails(*_: Any) -> None:
        raise memory.EntryError

    number = active(w.conn, feast())
    monkeypatch.setattr(chat_plans, "_show_proposal", fails)
    before = dump(w.conn)
    for text in ("plane Zoo am 3.7.", f"dazu {number}: Saft kaufen", f"folgetermin {number}: 12.5."):
        assert say(w, text) == ENTRY_FAILED_TEXT
        assert dump(w.conn) == before


# ---- T23: private ----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "title", "private"),
    [
        ("plane privat Kegeln am 3.7.", "Kegeln", True),
        ("plane privat: Kegeln am 3.7.", "Kegeln", True),
        ("plane geheim Kegeln am 3.7.", "Kegeln", True),
        ("plane nur für mich Kegeln am 3.7.", "Kegeln", True),
        ("plane Kegeln nur für mich am 3.7.", "Kegeln nur für mich", True),
        ("plane Kegeln am 3.7.: Bahn buchen, privat", "Kegeln", True),
        ("plane Privatschule anmelden am 3.7.", "Privatschule anmelden", False),
        ("plane Geheimnisse der Tiefsee am 3.7.", "Geheimnisse der Tiefsee", False),
        ("plane nur Kuchen für Mika am 3.7.", "nur Kuchen für Mika", False),
    ],
)
def test_t23_private_is_a_word_of_its_own(w: World, text: str, title: str, private: bool) -> None:
    reply = say(w, text)
    entry, content = newest(w)
    assert (content.title, entry.private) == (title, private)
    assert ("nur für dich:" in reply) is private and "gemeinsam" not in reply  # the parent wanted it so
    assert (memory.entry(w.conn, M2, entry.id) is None) is private


# ---- T18 and T19: health ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "health"),
    [
        ("plane U9 für Mika am 12.4.", True),
        ("plane Folgetermin am 12.4.", True),  # the list of health words does not know it
        ("plane Ausflug am 12.4.: Zahnarzt fragen", True),
        ("plane Ausflug am 12.4.: Brot, Impfpass bis 1.4.", True),
        ("plane Ausflug am 12.4.: Brot", False),
    ],
)
def test_t18_every_text_of_a_new_plan_is_judged(w: World, text: str, health: bool) -> None:
    reply = say(w, text)
    assert newest(w)[0].health is health
    assert (chat_plans.BY_MYSELF in reply) is not health


def test_t18_a_day_at_the_doctor_is_its_own_step(w: World) -> None:
    say(w, "plane U9 für Mika am 12.4.")
    assert days(newest(w)[1]) == [("U9 für Mika", date(2027, 4, 12), True)]


@pytest.mark.parametrize("status", ["proposed", "active"])
def test_t18_a_new_step_about_health_marks_what_it_goes_into(w: World, status: str) -> None:
    number = add(w.conn, feast())
    set_status(w.conn, number, status)
    say(w, f"dazu {number}: Zahnarzt fragen")
    assert newest(w)[0].health is True


def test_t18_without_a_readable_family_all_is_health_and_private(w: World, monkeypatch: pytest.MonkeyPatch) -> None:
    def damaged(*_: Any) -> Any:
        raise chat_plans.family.Damaged("family list unusable")

    monkeypatch.setattr(chat_plans.family, "for_filter", damaged)
    say(w, "plane Zoo am 3.7.")
    assert (newest(w)[0].health, newest(w)[0].private) == (True, True)


def test_t19_a_typed_checkup_does_not_silence_the_official_one(w: World) -> None:
    say(w, "plane U7 für Mika am 12.4.")
    typed, content = newest(w)
    assert content.kind == "occasion" and content.about is None
    say(w, f"nein {typed.id}")
    made = [memory.entry(w.conn, M1, n) for n in checkups.propose_due(w.conn, forgotten=(), now=NOW)]
    assert "U7" in [e.content.occasion for e in made if e is not None and isinstance(e.content, Plan)]


# ---- T20: a new step, and what it inherits ---------------------------------------------------------------------------


def test_t20_a_step_goes_into_an_open_proposal_and_nothing_else_changes(w: World) -> None:
    content = feast(step("Ort buchen", owner="member", member_id=M1), questions=("Wer?",), note="Halle", origin="text",
                    end_on=date(2027, 3, 16))  # fmt: skip
    number = add(w.conn, content, by=M1, private=True, health=True)
    reply = say(w, f"dazu {number}: Kostüm abgeben bis 20.2.")
    entry, new = newest(w)
    assert reply.startswith(f"Neu dabei: „Kostüm abgeben“ (Sa 20.02.).\nVorschlag {entry.id} ersetzt {number}.\n")
    assert (entry.private, entry.health, entry.created_by) == (True, True, M1)
    assert (new.questions, new.note, new.end_on, new.origin) == (("Wer?",), "Halle", date(2027, 3, 16), "person")
    assert [(s.text, s.owner, s.member_id) for s in new.steps] == [
        ("Ort buchen", "member", M1),
        ("Kostüm abgeben", "open", None),
    ]
    assert memory.entry(w.conn, M1, number) is None
    assert f"Der geänderte Vorschlag hat die Nummer {entry.id}." in say(w, f"dazu {number}: Brot")


@pytest.mark.parametrize("private", [False, True])
@pytest.mark.parametrize("health", [False, True])
def test_t20_a_step_for_a_running_plan_is_a_proposal_of_its_own(w: World, private: bool, health: bool) -> None:
    number = active(w.conn, feast(), private=private, health=health)
    running = memory.entry(w.conn, M1, number)
    reply = say(w, f"dazu {number}: Kostüm abgeben bis 20.2.")
    entry, new = newest(w)
    assert reply.startswith("„Geburtstag Mika“ läuft schon. Darum ein eigener Vorschlag:\n")
    assert (new.title, new.target_on, new.origin) == ("Ergänzung: Geburtstag Mika", FEST, "person")
    assert days(new) == [("Kostüm abgeben", date(2027, 2, 20), True)]
    assert (entry.private, entry.health, entry.created_by) == (private, health, M1)
    assert "gemeinsam" not in reply  # it is private because the plan is
    assert memory.entry(w.conn, M1, number) == running
    assert memory.marker(w.conn, f"extends-{entry.id}") == str(number)
    say(w, f"dazu {number}: Saft kaufen")  # the same open proposal takes the next one
    [one] = waiting(w)
    assert isinstance(one.content, Plan) and [s.text for s in one.content.steps] == ["Kostüm abgeben", "Saft kaufen"]
    assert one.content.steps[1].due_fixed is False and one.content.steps[1].due_on == FEST
    assert memory.marker(w.conn, f"extends-{one.id}") == str(number)


def test_t20_a_step_for_an_extension_that_runs_belongs_to_the_first_plan(w: World) -> None:
    number = active(w.conn, feast())
    say(w, f"dazu {number}: Kostüm abgeben")
    more = newest(w)[0].id
    say(w, f"ja {more}")
    say(w, f"dazu {more}: Saft kaufen")
    entry, new = newest(w)
    assert new.title == "Ergänzung: Geburtstag Mika" and memory.marker(w.conn, f"extends-{entry.id}") == str(number)


def test_t20_whoever_adds_to_a_shared_plan_is_its_creator(w: World) -> None:
    number = active(w.conn, feast(), by=M1)
    say(w, f"dazu {number}: Kostüm abgeben", M2)
    assert newest(w)[0].created_by == M2


def test_t20_a_step_for_a_checkup_never_makes_a_second_checkup(w: World) -> None:
    child = active(w.conn, person("Ben", born_on=date(2025, 4, 10)))
    number = active(w.conn, feast(title="U7", kind="checkup", occasion="U7", about=child), health=True)
    say(w, f"dazu {number}: gelbes Heft einpacken")
    entry, new = newest(w)
    assert (new.kind, new.about, entry.health) == ("occasion", child, True)


def test_t20_the_day_of_a_plan_that_is_over_is_not_taken(w: World) -> None:
    number = active(w.conn, plan(target_on=TODAY - timedelta(days=1)))
    before = dump(w.conn)
    asked = say(w, f"dazu {number}: Fotos ordnen")
    assert asked.endswith(f"Welcher Tag? Schreib es noch einmal mit einem Tag: dazu {number}: Fotos ordnen bis …")
    assert dump(w.conn) == before
    say(w, f"dazu {number}: Fotos ordnen bis 20.2.")
    assert newest(w)[1].target_on == date(2027, 2, 20)


def test_t20_no_more_steps_than_fit(w: World) -> None:
    number = add(w.conn, feast(*(step(f"Nummer {n}") for n in range(20))))
    before = dump(w.conn)
    assert say(w, f"dazu {number}: Brot") == f"Mehr als 20 Schritte gehen nicht. {SAME}"
    assert dump(w.conn) == before


def test_t20_nothing_new_for_a_plan_that_is_finished(w: World) -> None:
    number = add(w.conn, feast())
    set_status(w.conn, number, "done")
    before = dump(w.conn)
    assert say(w, f"dazu {number}: Brot") == "„Geburtstag Mika“ ist schon fertig. Neu geht es mit: plane …"
    assert dump(w.conn) == before


@pytest.mark.parametrize("command", ["dazu {}: Brot", "dazu {}:", "folgetermin {}: 12.5.", "folgetermin {}:",
                                     "gemeinsam {}", "notiz {}: Brot"])  # fmt: skip
@pytest.mark.parametrize("store", [active, add])
def test_t21_a_private_number_of_the_other_parent_is_like_none(w: World, command: str, store: Any) -> None:
    number = store(w.conn, feast(title="Schnurbelwutz"), by=M2, private=True)
    memory.set_marker(w.conn, f"guessed-{number}", "1")
    before = dump(w.conn)
    said = say(w, command.format(number))
    assert said.replace(str(number), "N") == say(w, command.format(99)).replace("99", "N")
    assert dump(w.conn) == before


# ---- T22: presents ---------------------------------------------------------------------------------------------------


@pytest.mark.usefixtures("parents")
@pytest.mark.parametrize(
    ("text", "private"),
    [
        ("plane Geschenk für Jonas zum 2.5.", True),
        ("plane Geschenk für Mika zum 2.5.", False),
        ("plane Überraschungsfest zum 2.5.: Kuchen für Jonas", True),
        ("plane Geburtstag Mika zum 2.5.: Saft, Gutschein für Jonas", True),
        ("plane Geburtstag Mika zum 2.5.: Geschenk für Mika, Kuchen mit Jonas backen", False),
        ("plane Geburtstag Mika zum 2.5.: Geschenk für Mika, Kuchen", False),
        ("plane Zahnarzt und Geschenk für Jonas zum 2.5.", True),
        ("plane Geschenke zum 2.5.", True),  # moss cannot say for whom
    ],
)
def test_t22_a_present_for_a_parent_is_private(w: World, text: str, private: bool) -> None:
    reply = say(w, text)
    entry, _ = newest(w)
    assert entry.private is private and (memory.entry(w.conn, M2, entry.id) is None) is private
    assert ("Nur für dich, weil es nach einem Geschenk klingt." in reply) is private
    assert (f"gemeinsam {entry.id}" in reply) is (private and not entry.health)


def test_t22_the_parents_are_not_known_yet(w: World) -> None:
    say(w, "plane Geschenk für Anna zum 2.5.")
    assert newest(w)[0].private is True


@pytest.mark.usefixtures("parents")
@pytest.mark.parametrize("status", ["proposed", "active"])
def test_t22_a_present_never_goes_into_a_shared_plan(w: World, status: str) -> None:
    number = add(w.conn, feast())
    set_status(w.conn, number, status)
    whole = memory.entry(w.conn, M2, number)
    reply = say(w, f"dazu {number}: Geschenk für Jonas besorgen bis 1.3.")
    entry, new = newest(w)
    assert reply.startswith(f"Das klingt nach einem Geschenk, und {number} könnt ihr beide lesen. Darum ein eigener ")
    assert (entry.private, entry.created_by, new.title) == (True, M1, "Geschenk für Jonas besorgen")
    assert (new.target_on, days(new)) == (FEST, [("Geschenk für Jonas besorgen", date(2027, 3, 1), True)])
    assert memory.entry(w.conn, M2, number) == whole and memory.entry(w.conn, M2, entry.id) is None
    assert memory.marker(w.conn, f"extends-{entry.id}") is None


@pytest.mark.usefixtures("parents")
@pytest.mark.parametrize(
    ("title", "text", "private"),
    [
        ("Weihnachtsgeschenke", "Kette für Jonas", True),  # the title says what it is about
        ("Weihnachtsgeschenke", "Baum kaufen", False),
        ("Geburtstag Jonas", "nichts verraten", True),
        ("Geburtstag Mika", "Geschenk für Mika kaufen", False),
        ("Geburtstag Mika", "Halle mit Jonas ansehen", False),
    ],
)
def test_t22_the_title_of_the_plan_counts_too(w: World, title: str, text: str, private: bool) -> None:
    number = active(w.conn, feast(title=title))
    say(w, f"dazu {number}: {text}")
    assert newest(w)[0].private is private


@pytest.mark.usefixtures("parents")
def test_t22_in_a_private_plan_a_present_is_a_step_like_any_other(w: World) -> None:
    number = add(w.conn, feast(title="Kette für Jonas"), private=True)
    say(w, f"dazu {number}: Geschenk für Jonas abholen")
    [one] = waiting(w)
    assert isinstance(one.content, Plan) and one.content.steps[-1].text == "Geschenk für Jonas abholen"


# ---- what one parent wants to keep, and a present that only two texts together tell ----------------------------------

WISHES = (
    "privat {}",
    "Privat: {}",
    "geheim {}",
    "nur für mich: {}",
    "nur fuer mich {}",
    "{}, nur für mich",
    "{} (geheim)",
)
# every command with a text of the parent behind it; `verschiebe` and `folgetermin` keep only a day
STORING = {"plane": "plane {} am 12.2.", "dazu": "dazu {n}: {}", "notiz": "notiz {n}: {}"}


def test_the_list_of_commands_that_store_words_is_whole() -> None:
    takes_text = set()
    for word in set(chat_plans._OPEN.values()):
        for form in (f"{word} 5: Kette kaufen", f"{word} Kette kaufen am 12.2."):
            got = chat_plans.command(form, ["Anna", "Jonas"])
            if isinstance(got, chat_plans.Command) and "Kette" in got.text:
                takes_text.add(got.word)
    assert takes_text - {"verschiebe", "folgetermin", "antwort", "vorbereiten"} == set(STORING)


@pytest.mark.usefixtures("parents")
@pytest.mark.parametrize("wish", WISHES)
@pytest.mark.parametrize("command", STORING)
@pytest.mark.parametrize("status", ["proposed", "active", "done"])
def test_t23_what_one_parent_wants_to_keep_is_never_for_both(w: World, command: str, wish: str, status: str) -> None:
    number = add(w.conn, feast())
    set_status(w.conn, number, status)
    before = [memory.entry(w.conn, M2, n) for n in range(1, number + 9)]
    reply = say(w, STORING[command].format(wish.format("Kette kaufen"), n=number))
    assert [memory.entry(w.conn, M2, n) for n in range(1, number + 9)] == before  # nothing new for the other parent
    if command == "notiz":
        refused = (
            "Du willst es für dich behalten, aber diese Notiz könnt ihr beide lesen. Ich habe sie nicht gespeichert."
        )
        kept = "Eine Notiz geht erst, wenn der Vorschlag eingeplant ist."
        assert reply.startswith(kept if status == "proposed" else refused)
        assert note(w, number) is None
    elif command == "plane" or status != "done":
        entry, content = newest(w)
        assert (
            entry.private
            and "Kette kaufen" in content.steps[-1].text
            and f"Vorschlag {entry.id}, nur für dich" in reply
        )
        assert "gemeinsam" not in reply  # it is private because the parent wanted it
        assert say(w, f"gemeinsam {entry.id}") == f"„{content.title}“ sollte nur für dich sein. {SAME}"


@pytest.mark.usefixtures("parents")
def test_t23_the_wish_stays_in_the_command_that_asks_for_the_day(w: World) -> None:
    number = add(w.conn, feast())
    assert say(w, f"dazu {number}: privat Kette kaufen am 30.2.").endswith(
        f": dazu {number}: privat Kette kaufen bis …"
    )


@pytest.mark.usefixtures("parents")
def test_t23_in_a_private_plan_the_words_change_nothing(w: World) -> None:
    number = active(w.conn, feast(), private=True)
    say(w, f"dazu {number}: privat Kette kaufen")
    assert newest(w)[1].title == "Ergänzung: Geburtstag Mika" and len(waiting(w)) == 1
    assert say(w, f"notiz {number}: nur für mich: Kette war gut").startswith("Gemerkt zu „Geburtstag Mika“: ")


FOR_MIKA = "Geschenk für Mika"


@pytest.mark.usefixtures("parents")
@pytest.mark.parametrize(
    "too", ["eins für Anna", "und eins für Anna", "Anna auch", "und Anna", "Anna bekommt eine", "Kette für Jonas"]
)
def test_t22_a_present_that_two_texts_tell_together(w: World, too: str) -> None:
    for steps in ((FOR_MIKA, too), (too, FOR_MIKA), (FOR_MIKA, "Saft kaufen", too)):
        say(w, f"plane Einkauf am 13.2.: {', '.join(steps)}")
        entry, content = newest(w)
        assert entry.private and len(content.steps) == len(steps)
    shared = add(w.conn, plan("Einkauf", steps=(step(FOR_MIKA), step("Saft kaufen"))))
    say(w, f"dazu {shared}: {too}")
    entry, content = newest(w)
    assert entry.private and content.title == too and memory.entry(w.conn, M2, shared) is not None
    running = active(w.conn, plan("Einkauf", steps=(step(FOR_MIKA), step("Saft kaufen"))))
    assert say(w, f"notiz {running}: {too}").startswith("Geht es um ein Geschenk") and note(w, running) is None


@pytest.mark.usefixtures("parents")
def test_t22_the_present_word_may_come_second_or_stand_in_what_extends_the_plan(w: World) -> None:
    number = active(w.conn, plan("Einkauf", steps=(step("eins für Anna"),)))
    say(w, f"dazu {number}: {FOR_MIKA}")
    assert newest(w)[0].private
    number = active(w.conn, plan("Markt", steps=(step("Saft kaufen"),)))
    say(w, f"dazu {number}: {FOR_MIKA}")
    extension, content = newest(w)
    assert not extension.private and content.title == "Ergänzung: Markt"
    for at in (number, extension.id):
        say(w, f"dazu {at}: eins für Anna")
        assert newest(w)[0].private
    assert say(w, f"notiz {number}: eins für Anna").startswith("Geht es um ein Geschenk")
    number = active(w.conn, plan("Basar", steps=(step(FOR_MIKA),)))
    say(w, f"dazu {number}: Saft kaufen")
    extension, _ = newest(w)
    assert not extension.private
    say(w, f"dazu {extension.id}: eins für Anna bis 5.2.")  # the present stands only in the first plan
    assert newest(w)[0].private


@pytest.mark.usefixtures("parents")
@pytest.mark.parametrize("too", ["Anna holt die Torte", "Jonas grillt", "Saft kaufen", "Geschenk für Leo"])
def test_t22_a_parent_who_only_does_something_is_no_receiver(w: World, too: str) -> None:
    active(w.conn, person("Leo"))
    say(w, f"plane Einkauf am 13.2.: {FOR_MIKA}, {too}")
    assert newest(w)[0].private is False


# ---- a note about a present ------------------------------------------------------------------------------------------


@pytest.mark.usefixtures("parents")
@pytest.mark.parametrize("title", ["Geburtstag Mika", "Geburtstag Jonas"])
def test_t22_a_note_about_a_present_for_a_parent_is_not_stored(w: World, title: str) -> None:
    number = active(w.conn, feast(title=title))
    before = dump(w.conn)
    for _ in range(2):  # and not the second time either
        assert say(w, f"notiz {number}: Geschenk für Jonas war gut") == (
            "Das klingt nach einem Geschenk, und diese Notiz könnt ihr beide lesen. Ich habe sie nicht gespeichert. "
            "Nur für dich geht: plane privat …"
        )
    assert dump(w.conn) == before


@pytest.mark.parametrize(
    ("title", "text"),  # nobody has told moss yet who Anna is
    [("Geburtstag Mika", "Anna mochte den Gutschein"), ("Weihnachtsgeschenke", "Anna mochte die Kette")],
)
def test_t22_if_moss_cannot_tell_it_asks(w: World, title: str, text: str) -> None:
    number = active(w.conn, feast(title=title))
    before = dump(w.conn)
    reply = say(w, f"notiz {number}: {text}")
    assert reply == (
        f"Geht es um ein Geschenk für einen von euch? Die Notiz zu „{title}“ könnt ihr beide lesen, darum habe ich "
        f"sie noch nicht gespeichert. Soll sie trotzdem hinein, schreib: notiz {number}: {text}"
    )
    assert dump(w.conn) == before
    assert say(w, reply.partition("schreib: ")[2], delay=1).startswith("Gemerkt zu ")
    assert note(w, number, M2) == text
    assert say(w, f"notiz {number}: {text}", delay=2).startswith("Geht es um ein Geschenk")  # it counts once
    assert note(w, number, M2) == text


@pytest.mark.usefixtures("parents")
@pytest.mark.parametrize("between", ["nothing", "other", "note", "late", "parent"])
def test_t22_only_the_same_note_right_after_the_question_is_stored(w: World, between: str) -> None:
    number = active(w.conn, feast())
    text = f"notiz {number}: Der Gutschein kam gut an"
    assert say(w, text).startswith("Geht es um ein Geschenk")
    if between == "other":
        say(w, "Hilfe", delay=1)
    again = text + (" bei allen" if between == "note" else "")
    said = say(w, again, M2 if between == "parent" else M1, delay=601 if between == "late" else 2)
    assert said.startswith("Geht es um ein Geschenk") is (between != "nothing")
    assert (note(w, number) is None) is (between != "nothing")


@pytest.mark.usefixtures("parents")
@pytest.mark.parametrize("text", ["Geschenk für Mika war zu groß", "Halle war zu kalt", "Jonas backt besser"])
def test_t22_every_other_note_is_stored_at_once(w: World, text: str) -> None:
    number = active(w.conn, feast())
    assert say(w, f"notiz {number}: {text}").startswith("Gemerkt zu ")


@pytest.mark.usefixtures("parents")
def test_t22_the_note_that_is_there_counts_too(w: World) -> None:
    number = active(w.conn, feast(title="Weihnachten", note="Die Überraschung war gut"))
    assert "Geschenk" in say(w, f"notiz {number}: Jonas hat nichts gemerkt")
    assert note(w, number) == "Die Überraschung war gut"


@pytest.mark.usefixtures("parents")
def test_t22_a_private_note_may_be_about_a_present(w: World) -> None:
    number = active(w.conn, feast(), private=True)
    assert say(w, f"notiz {number}: Geschenk für Jonas war gut").startswith("Gemerkt zu ")


@pytest.mark.usefixtures("parents")
def test_t22_a_note_without_a_number_is_judged_too(w: World) -> None:
    number = active(w.conn, feast(step(due_on=TODAY)))
    say(w, f"erledigt {ids(w, number)[0]}")
    assert say(w, "notiz Geschenk für Jonas war gut", delay=1).startswith("Das klingt nach einem Geschenk")
    assert note(w, number) is None


# ---- T22a: sharing what moss has made private ------------------------------------------------------------------------


def guessed(w: World, text: str = "plane Geschenk für Jonas zum 2.5.") -> int:
    say(w, text)
    return newest(w)[0].id


@pytest.mark.usefixtures("parents")
def test_t22a_the_writer_shares_it_and_the_private_one_is_gone(w: World) -> None:
    number = guessed(w)
    _, was = newest(w)
    reply = say(w, f"gemeinsam {number}")
    entry, content = newest(w, M2)
    assert (entry.private, entry.created_by, content.title, days(content)) == (False, M1, was.title, days(was))
    assert reply.startswith(f"Vorschlag {entry.id} ersetzt {number}. Ihr könnt ihn jetzt beide lesen.\n")
    assert "gemeinsam" not in reply and memory.entry(w.conn, M1, number) is None
    assert w.conn.execute("SELECT count(*) FROM app_meta WHERE key LIKE 'guessed-%'").fetchone() == (0,)
    # the other parent does not learn that the old number was one
    assert say(w, f"ja {number}", M2) == say(w, "ja 99", M2)
    assert say(w, f"gemeinsam {number}") == chat_plans.NO_SUCH_PROPOSAL  # it works once


@pytest.mark.usefixtures("parents")
def test_t22a_after_a_change_it_still_works(w: World) -> None:
    number = guessed(w)
    assert "gemeinsam" in say(w, f"dazu {number}: Karte schreiben")
    changed = newest(w)[0].id
    say(w, f"gemeinsam {changed}")
    assert newest(w)[0].private is False


@pytest.mark.usefixtures("parents")
@pytest.mark.parametrize("case", ["other", "yes", "wanted", "health", "shared", "rejected"])
def test_t22a_everything_else_stays_private(w: World, case: str) -> None:
    text = {"wanted": "plane privat Geschenk für Jonas zum 2.5.",
            "health": "plane Zahnarzt und Geschenk für Jonas zum 2.5.",
            "shared": "plane Zoo am 2.5."}.get(case, "plane Geschenk für Jonas zum 2.5.")  # fmt: skip
    number = guessed(w, text)
    if case in ("yes", "rejected"):
        say(w, f"{'ja' if case == 'yes' else 'nein'} {number}")
    before = dump(w.conn)
    said = say(w, f"gemeinsam {number}", M2 if case == "other" else M1)
    expected = {
        "other": chat_plans.NO_SUCH_PROPOSAL,
        "yes": "ist kein offener Vorschlag mehr.",
        "rejected": "ist kein offener Vorschlag mehr.",
        "wanted": "sollte nur für dich sein.",
        "health": "hat mit Gesundheit zu tun und bleibt nur für dich.",
        "shared": "könnt ihr schon beide lesen.",
    }[case]
    assert expected in said and dump(w.conn) == before


@pytest.mark.usefixtures("parents")
def test_t22a_only_after_the_writer_has_read_it_in_full(w: World) -> None:
    number = guessed(w)
    w.conn.execute("DELETE FROM app_meta WHERE key LIKE 'shown-%'")
    assert say(w, f"gemeinsam {number}").startswith(f"{UNSEEN_TEXT}\nVorschlag {number}, nur für dich: ")
    assert newest(w)[0].private is True
    say(w, f"gemeinsam {number}")
    assert newest(w)[0].private is False


def test_t22a_the_store_itself_refuses(w: World) -> None:
    unmarked = add(w.conn, feast(), private=True)
    marked = [
        add(w.conn, feast(), private=True, health=True),
        add(w.conn, feast()),
        active(w.conn, feast(), private=True),
        add(w.conn, feast(), by=M2, private=True),
    ]
    for number in marked:
        memory.set_marker(w.conn, f"guessed-{number}", "1")
    before = dump(w.conn)
    for number in (unmarked, *marked, 99):
        with pytest.raises(memory.EntryError):
            memory.share(w.conn, M1, number, NOW)
    assert dump(w.conn) == before


def test_t22a_the_marker_goes_along_and_goes(w: World) -> None:
    number = add(w.conn, feast(), private=True)
    memory.set_marker(w.conn, f"guessed-{number}", "1")
    changed = memory.propose_change(w.conn, M1, number, feast(title="Anders"), health=False, now=NOW)
    keys = [k for (k,) in sqlite3.connect(w.path).execute("SELECT key FROM app_meta WHERE key LIKE 'guessed-%'")]
    assert keys == [f"guessed-{changed}"]
    assert memory.reject(w.conn, M1, changed, NOW).outcome == "rejected"
    assert memory.forget(w.conn, M1, entry_id=changed)
    assert memory.marker(w.conn, f"guessed-{changed}") is None


# ---- T16: the next appointment ---------------------------------------------------------------------------------------


@pytest.mark.parametrize("private", [False, True])
def test_t16_the_next_appointment_inherits_and_is_health(w: World, private: bool) -> None:
    child = active(w.conn, person("Ben", born_on=date(2025, 4, 10)))
    content = feast(step("zur U7 gehen", due_on=TODAY), title="U7", kind="checkup", occasion="U7", about=child)
    number = active(w.conn, content, by=M1, private=private, health=True)
    reply = say(w, f"erledigt {ids(w, number)[0]}")
    assert reply.endswith(f", zu „U7“: folgetermin {number}: …")
    member = M1 if private else M2
    said = say(w, "folgetermin 12.5. um 9 Uhr" if private else f"folgetermin {number}: 12.5. um 9 Uhr", member, 1)
    entry, new = newest(w, member)
    assert said.startswith("Eine Uhrzeit merke ich mir dabei nicht.")
    assert (entry.private, entry.health, entry.created_by) == (private, True, member)
    assert (new.title, new.kind, new.about, new.target_on) == ("Folgetermin: U7", "occasion", child, date(2027, 5, 12))
    assert days(new) == [("zum Folgetermin gehen", date(2027, 5, 12), True)]


@pytest.mark.parametrize(("minutes", "ours"), [(59, True), (61, False)])
def test_t16_the_number_may_be_missing_for_an_hour(w: World, minutes: int, ours: bool) -> None:
    number = active(w.conn, feast(step(due_on=TODAY)), health=True)
    say(w, f"erledigt {ids(w, number)[0]}")
    said = say(w, "folgetermin 12.5.", delay=minutes * 60)
    assert (len(waiting(w)) == 1) is ours and said.startswith("Zu welchem Vorhaben?") is not ours


def test_t16_another_message_in_between_ends_the_question(w: World) -> None:
    number = active(w.conn, feast(step(due_on=TODAY)), health=True)
    say(w, f"erledigt {ids(w, number)[0]}")
    say(w, "Hilfe", delay=1)
    assert say(w, "folgetermin 12.5.", delay=2).startswith("Zu welchem Vorhaben?") and waiting(w) == []


def test_t16_two_finished_at_once_are_told_apart(w: World) -> None:
    one, two = (active(w.conn, feast(step(due_on=TODAY), title=t), health=True) for t in ("Kur", "Reha"))
    reply = say(w, f"erledigt {ids(w, one)[0]} {ids(w, two)[0]}")
    assert reply.endswith(f", zu „Kur“: folgetermin {one}: …, zu „Reha“: folgetermin {two}: …")
    assert say(w, "folgetermin 12.5.", delay=1).startswith("Zu welchem Vorhaben?")


@pytest.mark.parametrize("day", ["gestern", "bald", "30.2.", "Freitag"])
def test_t16_an_unread_day_is_asked_for(w: World, day: str) -> None:
    number = active(w.conn, feast(), health=True)
    before = dump(w.conn)
    assert f"folgetermin {number}: " in say(w, f"folgetermin {number}: {day}")
    assert dump(w.conn) == before


# ---- a bare word after "Wer macht was?" ------------------------------------------------------------------------------


@pytest.mark.usefixtures("parents")
@pytest.mark.parametrize(
    ("text", "who"),
    [("ich", "ich"), ("Ich!", "ich"), ("ich mache das", "ich"), ("beide", "beide"), ("wir", "beide"),
     ("wir beide", "beide"), ("Jonas", "Jonas"), ("Jonas macht das", "Jonas"), ("der andere", "der andere")],
)  # fmt: skip
@pytest.mark.parametrize("several", [False, True])
def test_who_without_a_number_gets_the_commands(w: World, text: str, who: str, several: bool) -> None:
    number = seen(w.conn, add(w.conn, feast(*[step("Ort buchen"), step("Kuchen backen")][: 1 + several])))
    assert "Wer macht" in say(w, f"ja {number}")
    before, [a, *more] = dump(w.conn), ids(w, number)
    for delay in (1, 2):  # the question stands until something else comes
        reply = say(w, text, delay=delay)
        if several:
            [b] = more
            assert reply == (
                f"{SAME} Welchen Schritt?\n{who} {a}: „Ort buchen“\n{who} {b}: „Kuchen backen“\nAlle: {who} {a} {b}"
            )
        else:
            assert reply == f"{SAME} Meinst du „Ort buchen“? Dann schreib: {who} {a}"
        assert dump(w.conn) == before
    say(w, f"{who} {a}", delay=3)
    found = memory.entry(w.conn, M1, number)
    assert found is not None and isinstance(found.content, Plan)
    owner = ("both", None) if who == "beide" else ("member", M1 if who == "ich" else M2)
    assert (found.content.steps[0].owner, found.content.steps[0].member_id) == owner


@pytest.mark.usefixtures("parents")
def test_who_after_an_ok_in_between(w: World) -> None:
    """The `ok` ticks off no reminder, neither after the question nor after its commands, and `ich` still counts."""
    put_row(w.conn, 1, NOW - 60)
    number = seen(w.conn, add(w.conn, feast(step("Ort buchen"))))
    say(w, f"ja {number}")
    before = dump(w.conn)
    said = {"ok": "Schreib ich, beide", "ich": "Dann schreib: ich"}
    for i, text in enumerate(("ok", "ich", "ok", "ich", "ich", "ok"), 1):
        assert said[text] in say(w, text, delay=500 * i)  # each answer is a sentence about it
        assert dump(w.conn) == before


@pytest.mark.usefixtures("parents")
def test_who_with_many_free_steps_names_five_and_all(w: World) -> None:
    number = seen(w.conn, add(w.conn, feast(*(step(f"Nummer {n}") for n in range(7)))))
    say(w, f"ja {number}")
    lines = say(w, "ich", delay=1).split("\n")
    assert len(lines) == 7 and lines[-1] == f"Alle: ich {' '.join(map(str, ids(w, number)))}"


@pytest.mark.usefixtures("parents")
@pytest.mark.parametrize("case", ["never asked", "in between", "late", "other parent", "a question", "more words"])
def test_who_counts_only_as_the_answer_to_the_question(w: World, case: str) -> None:
    number = seen(w.conn, add(w.conn, feast()))
    if case != "never asked":
        say(w, f"ja {number}")
    if case == "in between":
        say(w, "Hilfe", delay=1)
    text = {"a question": "ich?", "more words": "ich komme später"}.get(case, "ich")
    said = say(w, text, M2 if case == "other parent" else M1, delay=601 if case == "late" else 2)
    assert said == UNKNOWN_TEXT


@pytest.mark.usefixtures("parents")
def test_who_after_the_other_parent_has_done_the_step(w: World) -> None:
    number = seen(w.conn, add(w.conn, feast(step("Ort buchen", due_on=TODAY))))
    say(w, f"ja {number}")
    say(w, f"erledigt {ids(w, number)[0]}", M2)
    said = say(w, "ich", delay=1)
    assert "Ort buchen" in said and "Dann schreib" not in said


# ---- what is there already, what is over, and who has seen what (task 5, second round) -------------------------------


def test_t24_the_same_plan_twice_is_there_already(w: World) -> None:
    text = "plane Zoo am 3.7.: Karten bis 1.6."
    say(w, text)
    number = newest(w)[0].id
    before = dump(w.conn)
    assert say(w, text) == f"„Zoo“ gibt es schon genau so. {SAME} Ansehen: zeig {number}"
    assert dump(w.conn) == before
    say(w, f"ja {number}")
    assert say(w, text) == f"„Zoo“ gibt es schon genau so. {SAME} Ansehen: zeig {number}"
    say(w, "plane Zoo am 4.7.: Karten bis 1.6.")
    assert newest(w)[1].target_on == date(2027, 7, 4)


def test_t24_the_private_plan_of_the_other_parent_is_never_named(w: World) -> None:
    say(w, "plane privat Zoo am 3.7.", M2)
    assert "gibt es schon" not in say(w, "plane privat Zoo am 3.7.")
    assert len(waiting(w)) == 1


def test_t24_what_nobody_can_answer_any_more_is_no_twin(w: World) -> None:
    say(w, "plane Zoo morgen")
    late = 3 * DAY
    assert "gibt es schon" not in say(w, "plane Zoo am 16.1.2028", delay=late)
    say(w, "plane Zoo am 16.1.2028", delay=late)
    assert sum(isinstance(e.content, Plan) and e.content.target_on == date(2028, 1, 16) for e in waiting(w)) == 1


@pytest.mark.parametrize("status", ["proposed", "active"])
def test_t20_the_same_step_twice_is_there_already(w: World, status: str) -> None:
    number = active(w.conn, feast()) if status == "active" else add(w.conn, feast())
    seen(w.conn, number)
    say(w, f"dazu {number}: Saft kaufen bis 1.3.")
    open_now = newest(w)[0].id
    before = dump(w.conn)
    again = number if status == "active" else open_now
    assert f"steht schon in „Geburtstag Mika“. {SAME}" in say(w, f"dazu {again}: Saft kaufen bis 1.3.")
    assert dump(w.conn) == before
    say(w, f"dazu {again}: Saft kaufen bis 2.3.")  # another day is another step
    assert [s.due_on for s in newest(w)[1].steps if s.text == "Saft kaufen"] == [date(2027, 3, 1), date(2027, 3, 2)]


def test_t16_the_same_appointment_twice_is_there_already(w: World) -> None:
    number = active(w.conn, feast(title="Zahnarzt"))
    say(w, f"folgetermin {number}: 12.5.")
    before = dump(w.conn)
    assert "gibt es schon genau so." in say(w, f"folgetermin {number}: 12.5.")
    assert dump(w.conn) == before


def test_t16_the_number_counts_without_a_colon(w: World) -> None:
    number = active(w.conn, feast(title="Zahnarzt"))
    before = dump(w.conn)
    assert f"folgetermin {number}: …" in say(w, f"folgetermin {number}")
    assert dump(w.conn) == before
    say(w, f"folgetermin {number} 12.5.")
    assert (newest(w)[1].title, newest(w)[1].target_on) == ("Folgetermin: Zahnarzt", date(2027, 5, 12))


def test_t24_the_command_with_the_day_never_says_am_twice(w: World) -> None:
    for text in ("plane Fest am", "plane Fest am ", "plane Fest zum", "plane Fest bis"):
        assert say(w, text).endswith(": plane Fest am …")


@pytest.mark.parametrize("day", ["jeden Dienstag", "täglich"])
def test_t20_something_regular_is_no_step(w: World, day: str) -> None:
    number = active(w.conn, feast())
    before = dump(w.conn)
    assert say(w, f"dazu {number}: Blumen gießen {day}").startswith("Das klingt nach etwas Regelmäßigem")
    assert dump(w.conn) == before


def test_t20_a_proposal_that_nobody_can_answer_takes_no_step(w: World) -> None:
    """The open extension is over: a new step makes a new proposal and leaves the old one alone."""
    number = active(w.conn, feast())
    say(w, f"dazu {number}: Saft kaufen bis 1.3.")
    old, content = newest(w)
    say(w, f"dazu {number}: Brot kaufen bis 1.4.", delay=60 * DAY)
    new, added = newest(w)
    assert new.id != old.id and [s.text for s in added.steps] == ["Brot kaufen"]
    left = memory.entry(w.conn, M1, old.id)
    assert left is not None and isinstance(left.content, Plan)
    assert [s.text for s in left.content.steps] == [s.text for s in content.steps]


def test_t20_a_step_without_a_day_for_a_plan_that_runs_now_belongs_to_its_last_day(w: World) -> None:
    number = active(w.conn, plan("Zelten", target_on=date(2027, 1, 13), end_on=date(2027, 1, 18)))
    say(w, f"dazu {number}: Fotos drucken")
    assert days(newest(w)[1]) == [("Fotos drucken", date(2027, 1, 18), False)]


def test_t20_a_new_version_counts_as_not_seen_by_the_other_parent(w: World) -> None:
    """V10 brings to a parent what has no marker `shown-<member>-<number>`, whoever has made it."""
    say(w, "plane Zoo am 3.7.: Karten bis 1.6.")
    old = newest(w)[0].id
    say(w, f"zeig {old}", M2)
    assert memory.marker(w.conn, f"shown-{M2}-{old}") is not None
    say(w, f"dazu {old}: Brote schmieren")
    new = newest(w)[0].id
    assert new != old
    assert memory.marker(w.conn, f"shown-{M1}-{new}") is not None
    assert memory.marker(w.conn, f"shown-{M2}-{new}") is None


def test_t24_a_private_plan_is_no_twin_of_one_for_both(w: World) -> None:
    say(w, "plane privat Zoo am 3.7.")
    say(w, "plane Zoo am 3.7.")
    assert [e.private for e in waiting(w)] == [True, False]


def test_t24_a_proposal_that_has_run_out_is_no_twin(w: World) -> None:
    text = "plane Zoo am 3.7.: Karten bis 1.6."
    say(w, text)
    old = newest(w)[0].id
    w.conn.execute("UPDATE entry SET asked_again_at = ? WHERE id = ?", (NOW, old))
    assert "gibt es schon genau so" in say(w, text, delay=6 * DAY)
    assert "gibt es schon genau so" not in say(w, text, delay=8 * DAY)
    assert newest(w)[0].id != old
