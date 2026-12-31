"""Part W6-3: questions about what moss has stored. Rows 3-1 to 3-11; every expected text is written by hand.

All through `chat.respond` with a real door whose transport is a script: a request that no script expects is red.
The clock stands at Friday, 15.01.2027, 09:00.
"""

import ast
import logging
import re
from collections.abc import Iterator
from dataclasses import replace
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from confirm_world import M1, M2, NOW, NOW_DT, World
from llm_world import NO_MATCH, ScriptedClaude, make_engine
from memory_world import TODAY, active, add, dump, person, plan, rhythm, set_status, step, stock

from moss import chat, chat_ask, chat_match, chat_plans, cli_text, keep, memory, store
from moss.brain import Reading
from moss.channel import Inbound
from moss.channels.cli import CLI_LOCAL
from moss.memory import Fact
from moss.scheduler import TZ

UNCLEAR = Reading("unklar", None, None)
NO_CALENDAR = "Einen Kalender lese ich noch nicht."
STATE = "Den Kalender kenne ich nur von Do 16.07.2026 bis So 16.07.2028."
MORE = "Mehr weiß ich dazu nicht."
ZOO = date(2027, 1, 16)  # the Saturday
NL = "\n"

type Row = tuple[str, str | None, str | None, str]
ROWS: list[Row] = [
    ("2026-11-03", None, "08:30", "Zahnarzt Mika"),
    ("2027-01-06", None, "17:00", "Turnen"),
    ("2027-01-14", "2027-01-20", None, "Besuch aus Lindenhof"),
    ("2027-01-16", None, "10:00", "Turnen"),
    ("2027-01-16", None, "15:00", "Geburtstag bei Ben"),
    ("2027-02-03", None, "19:30", "Elternabend Kita"),
]


class Family:
    def __init__(self, path: Path) -> None:
        self.w = World(path)
        self.conn = self.w.conn
        self.at = NOW_DT

    def say(self, text: str, *script: Any, me: int = M1) -> str:
        """As many requests to Claude as the script has, not one more or less."""
        claude = ScriptedClaude(*script)
        engine = make_engine(claude, wall_start=self.at).engine
        [out] = chat.respond(self.conn, me, Inbound(CLI_LOCAL, text), self.at, engine=engine)
        assert claude.reads == len(script), f"{claude.reads} requests for {text!r}"
        return out.text

    def calendar(self, rows: list[Row], member: int | None = None) -> None:
        number = len(store.calendars(self.conn)) + 1
        store.allow_calendar(self.conn, number, f"calendar-{number}", member)
        store.replace_appointments(self.conn, store.calendars(self.conn)[-1], rows, int(self.at.timestamp()))

    def steps(self, number: int) -> list[int]:
        found = memory.entry(self.conn, M1, number)
        assert found is not None and isinstance(found.content, memory.Plan)
        return [one.id or 0 for one in found.content.steps]


@pytest.fixture
def empty(tmp_path: Path) -> Iterator[Family]:
    family = Family(tmp_path)
    yield family
    family.w.close()


@pytest.fixture
def family(empty: Family) -> Family:
    """Anna asks (M1), Jonas is the other parent (M2)."""
    conn = empty.conn
    active(conn, person("Mika", nicknames=("Miki",), shoe_size=26, measured_on=TODAY))
    jonas = add(conn, Fact("person", "Jonas Muster", role="parent"))
    assert store.link_person(conn, M2, jonas)
    set_status(conn, jonas, "active")
    active(conn, stock(counted_on=date(2027, 1, 13)))
    active(conn, rhythm())
    steps = (step("Geschenk besorgen", due_on=ZOO), step("Kuchen backen", due_on=ZOO, owner="member", member_id=M2))
    active(conn, plan("Geburtstag bei Ben", target_on=ZOO, steps=steps))
    empty.calendar(ROWS)
    return empty


SATURDAY = (
    "Samstag, 16.01.{gap}\n• 10:00 Turnen\n• 15:00 Geburtstag bei Ben{more}\n"
    "• Geschenk besorgen, Geburtstag bei Ben (6)\n"
    "• Kuchen backen, Geburtstag bei Ben, offen, für Jonas (7)\n"
)
VISIT = "\n• Besuch aus Lindenhof, seit Do 14.01., bis Mi 20.01."


# ---- 3-1, 3-11: the forms, and nothing for Claude --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("question", "answer"),
    [
        ("Was ist am Samstag?", f"{SATURDAY.format(gap=NL, more=VISIT)}\n{MORE}"),
        (
            "Was ist nächste Woche",
            "18. bis 24. Januar\n\n"
            "Montag, 18.01.\n• Besuch aus Lindenhof, seit Do 14.01., bis Mi 20.01.\n\n"
            f"Mittwoch, 20.01.\n• Papiertonne\n\n{MORE}",
        ),
        ("Wann ist Turnen?", "„Turnen“: morgen, Sa 16.01., 10:00 Uhr"),
        ("Wann war der letzte Zahnarzttermin?", "„Zahnarzt Mika“: zuletzt Di 03.11., 08:30 Uhr"),
        ("Wann hat Miki Geburtstag?", "Geburtstag von „Mika“: Sa 01.05., wird 5"),
        (
            "Wer macht den Kuchen?",
            "Kuchen backen, Geburtstag bei Ben, bis Sa 16.01., offen, für Jonas (7)",
        ),
        ("Wie lange reicht das Futter?", "Katzenfutter reicht noch etwa 4 Tage, heute bestellen."),
        (
            "Wie viel Katzenfutter haben wir noch?",
            "Katzenfutter reicht noch etwa 4 Tage, heute bestellen. "
            "Etwa 7 müssten noch da sein, gezählt am Mi 13.01.: 10.",
        ),
        (
            "Was ist mit Mika?",
            "Geburtstag von „Mika“: Sa 01.05., wird 5\n"
            "Mika ist euer Kind, auch „Miki“, geboren am 01.05.2022, Schuhgröße 26 (gemessen am 15.01.2027) (1).\n"
            "„Zahnarzt Mika“: zuletzt Di 03.11., 08:30 Uhr",
        ),
        ("Was steht bei Mika an?", "Geburtstag von „Mika“: Sa 01.05., wird 5"),
        ("Welche Schuhgröße hat Mika?", "„Mika“: Schuhgröße 26 (gemessen am 15.01.2027)"),
    ],
)
def test_3_1_every_form_is_answered_and_nothing_is_stored(family: Family, question: str, answer: str) -> None:
    before = dump(family.conn)
    assert family.say(question) == answer
    assert dump(family.conn) == before


@pytest.mark.parametrize(
    "message",
    [
        "Was brauchen wir für Samstag?",
        "Was ist mit Turnen, wer fährt?",
        "Was ist am 31.2.?",
        "Wann soll ich losfahren?",
        "Wer holt Mika ab?",
        "Wie lange kocht der Reis?",
        "Kannst du mir das Turnen heraussuchen?",
        "Was ist mit Turnen und Schwimmen?",
        "Was ist am Samstag?\nBitte Kuchen mitbringen.",
        "Was ist mit " + "sehr " * 25 + "Turnen?",
    ],
)
def test_3_1_a_sentence_like_it_goes_on_as_before(
    family: Family, message: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    is_once = chat_match._is_letter(message) or chat_match._is_a_number(message)
    script = (UNCLEAR,) if is_once else (UNCLEAR, NO_MATCH)
    said = family.say(message, *script)
    family.say("Hilfe")  # so that it is again the first one moss does not understand
    monkeypatch.setattr(chat_ask, "claim", lambda *_: None)
    assert family.say(message, *script) == said


def test_3_1_the_days_a_question_can_name() -> None:
    def days(words: str, is_past: bool = False) -> str:
        found = chat_ask._periods(words, NOW, is_past)
        return " ".join(f"{a:%d.%m.%y}" if a == b else f"{a:%d.%m.%y}-{b:%d.%m.%y}" for a, b in found)

    assert days("heute") == "15.01.27" and days("morgen Abend") == "16.01.27" and days("am So") == "17.01.27"
    assert days("am Freitag") == "15.01.27 22.01.27" and days("am Freitag", True) == "08.01.27"
    assert days("übernächsten Freitag") == "29.01.27" and days("übernächsten Samstag") == "23.01.27"
    assert days("dieses Jahr") == "15.01.27-31.12.27" and days("bis Samstag") == ""
    assert days("nächsten Freitag") == "22.01.27" and days("letzten Montag") == "11.01.27"
    assert days("diese Woche") == "15.01.27-17.01.27" and days("diese Woche", True) == "11.01.27-15.01.27"
    assert days("am Wochenende") == "16.01.27-17.01.27" and days("am Wochenende", True) == "09.01.27-10.01.27"
    assert days("im Mai") == "01.05.27-31.05.27" and days("im Mai", True) == "01.05.26-31.05.26"
    assert days("im Januar") == "15.01.27-31.01.27" and days("letzten Monat") == "01.12.26-31.12.26"
    assert days("am 3. Mai") == "03.05.27" and days("am 3. Mai", True) == "03.05.26"
    assert days("am 10.1.") == "10.01.27" and days("am 1.12.") == "01.12.27"  # a few days ago is meant, no year is
    assert days("am 29.2.") == "29.02.28" and days("am 3.5.26") == "03.05.26" and days("am 20.") == "20.01.27"
    assert days("Samstag 16.1.") == "16.01.27" and days("Sonntag 16.1.") == ""
    assert days("in 3 Wochen") == "05.02.27" and days("vor einem Jahr", True) == "15.01.26"
    assert days("so") == days("Ostern") == days("am 31.2.") == ""


def test_3_1_nothing_hidden_comes_back_with_the_question(empty: Family) -> None:
    assert empty.say("Was ist mit \u2066Zoo\u200bx\u0007?") == empty.say("Was ist mit Zoox?")


def test_3_1_the_weekday_of_today_shows_both_days(empty: Family) -> None:
    empty.calendar([("2027-01-22", None, None, "Zeugnis")])
    assert empty.say("Was ist am Freitag?") == f"Am Fr 15.01. steht bei mir nichts.\nFr 22.01.: „Zeugnis“\n{MORE}"


def test_3_1_a_name_and_a_time_together(family: Family) -> None:
    assert family.say("Was steht bei Ben am Samstag an?") == (
        f"{SATURDAY.format(gap=NL, more='').replace('• 10:00 Turnen' + NL, '')}\n{MORE}"
    )


def test_3_1_what_has_only_some_of_the_words_is_named_as_similar(family: Family) -> None:
    assert family.say("Wann hat Mika Turnen?") == (
        "Zu „Mika Turnen“ steht bei mir nichts. Ähnlich klingt:\n„Turnen“: morgen, Sa 16.01., 10:00 Uhr"
    )
    assert family.say("Wann hat Mika Schwimmen?") == f"Zu „Mika Schwimmen“ steht bei mir nichts.\n{STATE}"


def test_3_1_thirty_things_at_most(empty: Family) -> None:
    empty.calendar(
        [(f"2027-03-{day:02}", None, None, f"Probe {19 * n + day}") for n in range(2) for day in range(1, 20)]
    )
    said = empty.say("Was steht im März an?")
    assert said.count("• ") == 30 and said.endswith("Montag, 15.03.\n• Probe 15\n• Probe 34\n\nund 8 weitere")
    assert empty.say("Wann ist Probe?").splitlines()[-1] == "• und 33 weitere"


def test_3_1_one_full_stop_behind_the_day_to_order(empty: Family) -> None:
    active(empty.conn, stock(amount=40, per_day=3, counted_on=TODAY))  # three days to deliver and seven to spare
    assert empty.say("Wie lange reicht das Futter?") == (
        "Katzenfutter reicht noch etwa 13 Tage, bestellen bis Mo 18.01."
    )


def test_3_1_journeys_and_closing_times(family: Family) -> None:
    family.conn.execute(
        "INSERT INTO absence (id, member_id, first_on, last_on, note) VALUES (90, ?, '2027-01-19', '2027-01-21', ?)",
        (M2, "Schlüssel liegt bei Ben"),
    )
    family.conn.execute(
        "INSERT INTO closure (id, name, first_on, last_on) VALUES (91, 'Kita', '2027-01-21', '2027-01-24')"
    )
    assert family.say("Was ist am 21.1.?") == (
        "Donnerstag, 21.01.\n\n• Jonas ist weg, seit Di 19.01.\n"
        f"• „Kita“ zu, bis So 24.01., noch niemand eingetragen\n\n{MORE}"
    )
    assert family.say("Was ist am 21.1.?", me=M2).startswith("Donnerstag, 21.01.\n\n• du bist weg, seit Di 19.01.\n")
    assert family.say("Wann hat die Kita geschlossen?") == (
        "„Kita“ zu: Do 21.01. bis So 24.01., an 2 Tagen noch niemand eingetragen"
    )


def test_3_1_who_is_entered_but_away_is_not_there(family: Family) -> None:
    """Else one line says "du bist weg" and "da ist" the same parent."""
    family.conn.execute(
        "INSERT INTO closure (id, name, first_on, last_on) VALUES "
        "(91, 'Kita', '2027-01-21', '2027-01-21'), (92, 'Hort', '2027-01-21', '2027-01-22')"
    )
    family.conn.execute(
        "INSERT INTO cover (closure_id, day, who) VALUES "
        "(91, '2027-01-21', 'Jonas'), (92, '2027-01-21', 'Jonas'), (92, '2027-01-22', 'Oma')"
    )
    assert "da ist „Jonas“" in family.say("Was ist am 21.1.?")
    family.conn.execute(
        "INSERT INTO absence (id, member_id, first_on, last_on) VALUES (90, ?, '2027-01-21', '2027-01-21')", (M2,)
    )
    for me in (M1, M2):
        said = family.say("Was ist am 21.1.?", me=me)
        assert "„Kita“ zu, bei mir steht niemand, der da ist" in said and "da ist „" not in said
        assert family.say("Wann hat der Hort geschlossen?", me=me).endswith(
            "Fr 22.01., an 1 Tag steht bei mir niemand, der da ist"
        )


# ---- "nichts" only for a question that is understood as a whole ------------------------------------------------------

WHOLE_SATURDAY = f"{SATURDAY.format(gap=NL, more=VISIT)}\n{MORE}"
BIRTHDAY = f"{SATURDAY.format(gap=NL, more='').replace('• 10:00 Turnen' + NL, '')}\n{MORE}"
TURNEN = f"Sa 16.01.: 10:00 „Turnen“\n{MORE}"
CAKE = "Kuchen backen, Geburtstag bei Ben, bis Sa 16.01., offen, für Jonas (7)"


def test_a_time_anywhere_in_the_question_is_taken_as_a_time(family: Family) -> None:
    answers = {
        "Was ist für Samstag geplant?": WHOLE_SATURDAY,
        "Was ist am Samstag geplant?": WHOLE_SATURDAY,
        "Was ist für den 16.1. geplant?": WHOLE_SATURDAY,
        "Was steht für morgen auf dem Plan?": WHOLE_SATURDAY,
        "Was ist bei uns am Samstag?": WHOLE_SATURDAY,
        "Haben wir am Samstag schon was vor?": WHOLE_SATURDAY,
        "Ist am Samstag was?": WHOLE_SATURDAY,
        "Was muss ich morgen noch machen?": WHOLE_SATURDAY,
        "Was ist bei Ben morgen geplant?": BIRTHDAY,
        "Hat Ben morgen was?": BIRTHDAY,
        "Wann ist am Samstag Turnen?": TURNEN,
        "Um wie viel Uhr ist morgen Turnen?": TURNEN,
        "Wann ist im Februar Turnen?": "Von Mo 01.02. bis So 28.02. steht bei mir zu „Turnen“ nichts.",
        "Wann hat Mika morgen Turnen?": (
            "Am Sa 16.01. steht bei mir zu „Mika Turnen“ nichts. Ähnlich klingt:\n"
            "„Turnen“: morgen, Sa 16.01., 10:00 Uhr"
        ),
        "Was ist mit Mika nächste Woche?": "Von Mo 18.01. bis So 24.01. steht bei mir zu „Mika“ nichts.",
        "Wer kümmert sich um den Kuchen?": CAKE,
        "Wer macht am Samstag den Kuchen?": CAKE,
        "Um wie viel Uhr ist Turnen?": "„Turnen“: morgen, Sa 16.01., 10:00 Uhr",
        "Wann ist der Besuch zu Ende?": "„Besuch aus Lindenhof“: Do 14.01. bis Mi 20.01.",
        "Was steht an?": (
            "15. bis 16. Januar\n\n"
            "Freitag, 15.01.\n• Besuch aus Lindenhof, seit Do 14.01., bis Mi 20.01.\n• „Katzenfutter“ bestellen\n\n"
            f"{SATURDAY.format(gap='', more='')}\n{MORE}"
        ),
    }
    assert {question: family.say(question) for question in answers} == answers


@pytest.mark.parametrize(
    "questions",
    [
        ("Was steht für Ende Januar an?", "Was ist bis Samstag?", "Was muss ich für Samstag machen?"),
        ("Wann ist an Ostern Turnen?", "Wann ist Turnen am Vormittag?", "Wann ist die zweite Impfung?"),
        ("Wann hat er Turnen?", "Wann ist nicht Turnen?", "Wann haben wir Zeit?", "Wann ist mein Geburtstag?"),
        (
            "Wann ist Turnen abgesagt?",
            "Wann ist am Samstag Turnen abgesagt?",
            "Was ist bei Ben am Samstag Schönes geplant?",
            "Wann ist Turnen zu Ende?",
        ),
        (
            "Wann ist Turnen erinnere mich morgen um 9 Uhr daran",
            "Wann ist Kita Schließtag am 3.3. bitte merken",
            "Wie viele Kinder haben wir?",
            "Wie viel Uhr haben wir?",
        ),
    ],
)
def test_what_is_not_understood_as_a_whole_goes_on(family: Family, questions: tuple[str, ...]) -> None:
    claimed = [chat_ask.claim(family.conn, M1, question, NOW, None, None) for question in questions]
    assert claimed == [None] * len(questions)


def test_of_the_same_name_what_is_over_does_not_hide_the_next(empty: Family) -> None:
    empty.at = NOW_DT.replace(hour=14)
    days = [("2027-01-15", "10:00"), ("2027-01-15", "16:00"), ("2027-01-15", "17:00"), ("2027-01-22", "10:00")]
    empty.calendar([(day, None, at, "Turnen") for day, at in days])
    assert empty.say("Wann ist Turnen?") == (
        "„Turnen“: heute, Fr 15.01., 16:00 Uhr\n„Turnen“: heute, Fr 15.01., 17:00 Uhr, dann Fr 22.01., 10:00 Uhr"
    )
    assert empty.say("Wann war Turnen?") == "„Turnen“: zuletzt heute, Fr 15.01., 10:00 Uhr"


def test_plans_and_steps_by_what_became_of_them(empty: Family) -> None:
    before = TODAY - timedelta(days=2)
    steps = (step("Zelt leihen", due_on=before), step("Ofen putzen", due_on=TODAY), step("Kerzen holen", due_on=TODAY))
    number = active(empty.conn, plan("Sommerfest", target_on=ZOO, steps=steps))
    tent, oven, candles = empty.steps(number)
    memory.change_step(empty.conn, M1, oven, "drop", NOW)
    memory.change_step(empty.conn, M1, candles, "done", NOW)
    late = f"Zelt leihen, Sommerfest, offen seit Mi 13.01. ({tent})"
    today = f"Freitag, 15.01.\n\n• {late}\n• Kerzen holen, Sommerfest, erledigt am Fr 15.01. ({candles})"
    assert empty.say("Was ist heute?") == f"{today}\n\n{MORE}\n{NO_CALENDAR}"
    assert empty.say("Was ist noch offen?") == late
    none = "Bei mir ist nichts überfällig."  # moss has guessed that day
    still = "1 Schritt ist noch von früher da, alle zeigt: Was ist offen?"
    assert empty.say("Was ist überfällig?") == f"{none}\n{still}"
    fixed = (step("Zelt abholen", due_on=before, due_fixed=True),)
    [pick_up] = empty.steps(active(empty.conn, plan("Zeltlager", target_on=ZOO + timedelta(days=9), steps=fixed)))
    assert empty.say("Was ist überfällig?") == (f"Zelt abholen, Zeltlager, offen seit Mi 13.01. ({pick_up})\n{still}")
    memory.change_step(empty.conn, M1, pick_up, "drop", NOW)
    memory.change_step(empty.conn, M1, tent, "done", NOW)
    assert empty.say("Was muss ich noch machen?") == "Bei mir ist gerade nichts offen."
    assert empty.say("Was ist überfällig?") == "Bei mir ist nichts überfällig."
    done = f"Sa 16.01.: Plan „Sommerfest“ ({number}), alles erledigt"
    assert empty.say("Was ist morgen?") == f"{done}\n{MORE}\n{NO_CALENDAR}"


def test_a_proposal_is_on_its_day_and_says_that_it_is_one(empty: Family) -> None:
    number = add(empty.conn, plan("Laternenfest", target_on=ZOO), by=M2)
    line = f"Plan „Laternenfest“ ({number})"
    assert empty.say("Was ist morgen?") == (f"Sa 16.01.: {line}, noch nicht bestätigt\n{MORE}\n{NO_CALENDAR}")


def test_an_open_step_is_found_by_who_does_it_and_a_finished_one_is_not(family: Family) -> None:
    [_, cake] = family.steps(5)
    line = "Kuchen backen, Geburtstag bei Ben"
    assert family.say("Hat Jonas morgen was?") == f"Sa 16.01.: {line}, offen, für Jonas ({cake})\n{MORE}"
    assert family.say("Was ist überfällig?") == "Bei mir ist nichts überfällig."
    memory.change_step(family.conn, M2, cake, "done", NOW)
    assert family.say("Hat Jonas morgen was?") == "Am Sa 16.01. steht bei mir zu „Jonas“ nichts."


# ---- 3-2: no sentence that exists gets another meaning ---------------------------------------------------------------


def test_3_2_of_all_sentences_in_the_tests_only_questions_are_taken(family: Family) -> None:
    sentences = {
        node.value
        for path in Path(__file__).parent.glob("test_*.py")
        if path.name.startswith(("test_brain", "test_chat_plans", "test_chat_facts", "test_parse", "test_receipt"))
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    }
    taken = {s for s in sentences if chat_ask.claim(family.conn, M1, s, NOW, None, None) is not None}
    assert len(sentences) > 3000 and "Wann ist das Theater?" in taken
    question = re.compile(
        r"(?:und )?(?:was (?:ist|war|steht|haben)|wann|wer (?:macht|übernimmt|kümmert sich)|wie (?:lange|viel))\b"
    )
    assert [s for s in taken if question.match(s.casefold()) is None] == []


# ---- 3-3, 3-4: what is private to the other parent ------------------------------------------------------------------


@pytest.mark.parametrize(
    "question",
    [
        "Was ist am Samstag?",
        "Was steht im Februar an?",
        "Wann ist Theater?",
        "Wer macht das Theater?",
        "Was ist mit Theater?",
        "Was ist mit Mika?",
    ],
)
def test_3_3_what_is_private_to_the_other_changes_no_letter(family: Family, question: str) -> None:
    for day in range(1, 20):  # "und 5 weitere" counts for this person
        family.conn.execute(
            "INSERT INTO appointment (calendar_id, day, title) VALUES (1, ?, ?)", (f"2027-02-{day:02}", f"Probe {day}")
        )
    before, open_before = family.say(question), family.say("Was ist noch offen?")
    everything = plan(
        "Theater mit Mika",
        target_on=date(2027, 2, 20),
        note="Theater war schön",
        steps=(
            step("Theater buchen für Mika", due_on=ZOO),
            step("Theater absagen", due_on=date(2027, 2, 2)),
            step("Theaterkarten holen", due_on=date(2027, 1, 11)),
        ),
    )
    active(family.conn, everything, by=M2, private=True)
    add(family.conn, replace(everything, title="Theater für Mika"), by=M2, private=True)
    keep._add_thought(family.conn, "Theater für Mika", M2, NOW)
    family.conn.execute(
        "INSERT INTO reminder (member_id, text, due_at) VALUES (?, 'Theater mit Mika', ?)", (M2, NOW + 86400)
    )
    assert family.say(question) == before and "Theater b" not in before
    assert family.say("Was ist noch offen?") == open_before
    theirs = family.say(question, me=M2)
    assert any(one in theirs for one in ("Theater buchen für Mika, ", "Theater absagen, ", "„Theater mit Mika“"))


@pytest.mark.parametrize("question", ["Was ist am Samstag?", "Wann ist Konzert?"])
def test_3_4_neither_does_a_calendar_of_the_other(family: Family, question: str) -> None:
    before = family.say(question)
    family.at -= timedelta(days=9)  # read long ago: that is said to its owner only
    family.calendar([("2027-01-16", None, "20:00", "Konzert")], M2)
    family.at += timedelta(days=9)
    assert family.say(question) == before
    theirs = family.say(question, me=M2)
    assert "Konzert" in theirs and "20:00" in theirs and "Den Kalender konnte ich seit Mi 06.01. nicht lesen" in theirs


def test_3_4b_who_sees_no_calendar_reads_that_there_is_none(empty: Family) -> None:
    empty.calendar([], M1)
    nothing = "Am Sa 15.07.2028 steht bei mir nichts."
    assert empty.say("Was ist am 15.7.2028?", me=M2) == f"{nothing}\n{NO_CALENDAR}"
    assert empty.say("Was ist am 17.7.2028?") == f"Am Mo 17.07.2028 steht bei mir nichts.\n{STATE}"
    empty.calendar([])
    assert empty.say("Was ist am 15.7.2028?", me=M2) == nothing


# ---- 3-5 to 3-8 ----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("question", "answer"),
    [
        ("Was haben wir am Dienstag?", f"Am Di 19.01. steht bei mir nichts.\n{NO_CALENDAR}"),
        ("Was ist am Wochenende?", f"Von Sa 16.01. bis So 17.01. steht bei mir nichts.\n{NO_CALENDAR}"),
        ("Wann ist die Impfung von Mia?", f"Zu „Impfung von Mia“ steht bei mir nichts.\n{NO_CALENDAR}"),
        ("Wer macht den Salat?", "Zu „Salat“ ist bei mir nichts offen."),
    ],
)
def test_3_5_nothing_there_is_never_free(empty: Family, question: str, answer: str) -> None:
    assert empty.say(question) == answer


def test_3_6_backwards(family: Family) -> None:
    assert family.say("Was war letzte Woche?") == f"Mo 04.01. bis So 10.01.:\nMi 06.01.: 17:00 „Turnen“\n{MORE}"
    assert family.say("Was war vor einem Jahr?") == f"Am Do 15.01.2026 steht bei mir nichts.\n{STATE}"


def test_3_7_the_middle_of_a_long_appointment(empty: Family) -> None:
    empty.calendar([("2027-01-18", "2027-01-20", "08:00", "Ausflug")])
    assert empty.say("Was ist am 19.1.?") == f"Di 19.01.: „Ausflug“, seit Mo 18.01., bis Mi 20.01.\n{MORE}"
    assert empty.say("Was ist am 21.1.?") == "Am Do 21.01. steht bei mir nichts."


def test_3_7_the_night_in_which_the_clocks_change(empty: Family) -> None:
    empty.at = datetime(2027, 3, 27, 23, 30, tzinfo=TZ)
    empty.calendar([("2027-03-28", None, None, "Ostern"), ("2027-03-29", None, None, "Zoo")])
    due = datetime(2027, 3, 28, 23, 30, tzinfo=TZ)
    empty.conn.execute("INSERT INTO reminder (member_id, text, due_at) VALUES (?, 'Uhr', ?)", (M1, due.timestamp()))
    assert empty.say("Was ist morgen?") == f"Sonntag, 28.03.\n\n• 23:30 Erinnerung „Uhr“\n• Ostern\n\n{MORE}"


def test_3_8_never_who_has_done_it(family: Family) -> None:
    gift, cake = family.steps(5)
    for number, who in ((gift, M1), (cake, M2)):
        memory.change_step(family.conn, who, number, "done", NOW - 2 * 86400)
    done = "{}, Geburtstag bei Ben, erledigt am Mi 13.01. ({})"
    lines = [done.format("Geschenk besorgen", gift), done.format("Kuchen backen", cake)]
    for me in (M1, M2):
        assert family.say("Wer macht das Geschenk?", me=me) == lines[0]
        assert family.say("Wer macht den Kuchen?", me=me) == lines[1]
        assert family.say("Was war am Mittwoch?", me=me) == f"Mittwoch, 13.01.\n\n• {lines[0]}\n• {lines[1]}\n\n{MORE}"
    family.conn.execute("DELETE FROM step_event")
    assert family.say("Wer macht das Geschenk?").endswith(f", erledigt, den Tag weiß ich nicht ({gift})")


# ---- 3-9, 3-10: something else is going on --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "question",
    [
        "Was steht morgen an",
        "Was haben wir nächste Woche",
        "Wann ist Turnen",
        "Wer macht den Kuchen",
        "Wie lange reicht das Futter",
        "Was ist mit Mika",
        "Welche Schuhgröße hat Mika",
    ],
)
def test_3_9_a_question_in_a_talk_about_a_proposal_is_no_answer(family: Family, question: str) -> None:
    number = add(family.conn, plan("Sommerfest", questions=("Wo feiert ihr?",)))
    assert "Wo feiert ihr?" in family.say(f"zeig {number}")
    said = family.say(question)
    assert "Notiert" not in said and "komme ich nicht mit" not in said
    assert chat_plans.in_talk(M1, NOW)
    assert family.say("Zu Hause").startswith("Notiert für „Sommerfest“: „Zu Hause“.")


def test_3_10_while_moss_asks_about_the_family_everything_is_as_before(
    family: Family, monkeypatch: pytest.MonkeyPatch
) -> None:
    said = []
    for _ in range(2):
        assert "?" in family.say("Fragen")
        said.append(family.say("Wann ist Turnen"))
        monkeypatch.setattr(chat_ask, "claim", lambda *_: None)
    assert said[0] == said[1] != "„Turnen“: morgen, Sa 16.01., 10:00 Uhr"


def test_3_11_no_text_of_a_parent_in_the_log(family: Family, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.DEBUG):
        family.say("Was ist mit Schnurbelwutz?")
    assert "Schnurbelwutz" not in caplog.text and cli_text.UNKNOWN_TEXT not in caplog.text


def test_what_is_ordered_is_not_to_order(empty: Family) -> None:
    for name in ("Katzenfutter", "Windeln"):  # both are used up
        active(empty.conn, stock(name, amount=10, counted_on=date(2027, 1, 1)))
    questions = ("Was ist heute?", "Was steht an?", "gestern nix geschafft. was hab ich verpasst")
    for me in (M1, M2):
        for question in questions:
            said = empty.say(question, me=me)
            assert "„Katzenfutter“ bestellen" in said and "„Windeln“ bestellen" in said, said
    empty.say("Katzenfutter ist bestellt", me=M2)
    for me in (M1, M2):
        for question in questions:
            said = empty.say(question, me=me)
            assert "Katzenfutter" not in said and "„Windeln“ bestellen" in said, said
        said = empty.say("Was steht nächste Woche an?", me=me)  # a briefing asks after seven days
        assert "Fr 22.01.: „Katzenfutter“: ist es da?" in said, said
    empty.at = NOW_DT + timedelta(days=9)
    for me in (M1, M2):
        for question in questions:
            said = empty.say(question, me=me)
            assert "„Katzenfutter“: ist es da?" in said and "„Katzenfutter“ bestellen" not in said, said
