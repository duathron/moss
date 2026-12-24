"""Part V11, task 3: the question after an appointment about health, what belongs to its answer, and what never leaves
the device because of it. Row 24 of the plan; the first tests of it stand in `test_calendar.py`. Familie Muster.
"""

from collections.abc import Callable
from datetime import date, datetime
from pathlib import Path
from typing import Any

import pytest
from confirm_world import M1, M2
from memory_world import add, plan, set_status, step
from test_calendar import Family, on, timed, whole
from test_calendar import family as family  # a fixture

from moss import (
    brain,
    chat,
    chat_facts,
    chat_plans,
    claude,
    confirm,
    lookahead,
    memory,
    notify,
    privacy,
    thinking,
    words,
)
from moss.brain import Engine, Health
from moss.channel import Inbound, Sender
from moss.memory import Word
from moss.parse import Proposal
from moss.scheduler import TZ

MORNING = "2027-02-24 06:45"
EXAMPLE = "schreib diesen Satz mit dem richtigen Tag, der hier ist nur ein Beispiel: "
KINDERARZT = on("Kinderarzt Mika", "2027-02-23", "09:00")
Say = Callable[..., str]


@pytest.fixture(autouse=True)
def fresh(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(chat_plans, "_states", {})
    monkeypatch.setattr(chat_plans, "_newer", {})


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Everything that would have gone to Claude, on both ways: a message, and a plan or the outlook."""
    found: list[str] = []

    def ask(door: object, run: str, filtered: Any, today: date) -> claude.Failed:
        found.append(" | ".join(filtered.texts))
        return claude.Failed("net")

    monkeypatch.setattr(brain, "ask", ask)
    monkeypatch.setattr(thinking, "_ask_claude", ask)
    return found


@pytest.fixture
def say(family: Family) -> Say:
    door: Any = object()

    def said(typed: str, who: int = M1, when: str = "2027-02-24 07:00", *, claude_on: bool = True) -> str:
        now = datetime.fromisoformat(when).replace(tzinfo=TZ)
        engine = Engine(door, True, Health(lambda: 0.0, lambda *a: None), lambda: now) if claude_on else None
        sender = Sender("cli", "local" if who == M1 else "other")
        return chat.respond(family.conn, who, Inbound(sender, typed), now, engine=engine)[-1].text

    return said


def ordinary(family: Family, word: str) -> None:
    """The parents have confirmed that this is an ordinary word."""
    number = memory.propose(family.conn, Word(word), created_by=None, private=False, health=False, now=1)
    family.conn.execute("UPDATE entry SET status = 'active', decided_at = 2, decided_by = ? WHERE id = ?", (M1, number))


# ---- what stays on the device ------------------------------------------------------------------------------------

STAYS = [
    "Folgetermin", "Folge-Termin", "Folgetermine", "Kontrolle", "Nachkontrolle", "Verlaufskontrolle",
    "Wiedervorstellung", "Befundbesprechung",
]  # fmt: skip


@pytest.mark.parametrize("word", STAYS)
@pytest.mark.parametrize("is_ordinary", [False, True])
def test_the_week_of_a_calendar_for_both_keeps_it(
    family: Family, sent: list[str], word: str, is_ordinary: bool
) -> None:
    if is_ordinary:
        ordinary(family, word)
    ordinary(family, "Laternenfest")
    family.have(familie=(None, [on(f"{word} Mika", "2027-03-10"), on("Laternenfest", "2027-03-11")]))
    at = int(datetime(2027, 2, 21, 16, 0, tzinfo=TZ).timestamp())
    known = lookahead._calendar(family.conn, date(2027, 2, 21))
    week = thinking.outlook(family.conn, known, at)
    for block in week.blocks:
        thinking.judge(family.conn, object(), block, known, at)  # type: ignore[arg-type]
    assert "health" in {rest.reason for rest in week.rest}
    assert word not in str(sent) and "Laternenfest" in str(sent)  # the recorder does see what may go


@pytest.mark.parametrize("word", STAYS)
@pytest.mark.parametrize("form", ["plane {} am 12.3.", "Ja, {} ist am 12.3. um 9 Uhr", "{} Mika am 12.3. um 9 Uhr"])
@pytest.mark.parametrize("is_ordinary", [False, True])
def test_a_message_keeps_it(say: Say, family: Family, sent: list[str], word: str, form: str, is_ordinary: bool) -> None:
    if is_ordinary:
        ordinary(family, word)
    say(form.format(word))
    assert sent == []


def test_a_message_without_it_goes_out(say: Say, family: Family, sent: list[str]) -> None:
    say("Laternenbasteln Mika am 12.3. um 9 Uhr")
    assert len(sent) == 1


@pytest.mark.parametrize("title", ["Passkontrolle", "Ticketkontrolle am Bahnhof", "Verkehrskontrolle"])
def test_other_controls_are_no_health(title: str) -> None:
    assert not privacy.is_health(title, ())


# ---- what moss noted goes with the calendar ----------------------------------------------------------------------


def told(family: Family) -> list[str]:
    return [key for (key,) in family.conn.execute("SELECT key FROM app_meta WHERE key GLOB 'told-*'")]


def test_what_was_told_goes_with_a_forgotten_calendar(family: Family) -> None:
    family.have(anna=(M1, [whole("Klinik Berlin", "2027-02-22", "2027-02-26")]))
    family.briefing("2027-02-22 06:45")
    [note] = told(family)
    assert family.in_file(note)
    assert family.run("--forget", "1")[0] == 0
    assert told(family) == [] and not family.in_file(note)


def test_what_was_told_goes_with_a_parent_who_left(family: Family) -> None:
    family.have(anna=(M1, [whole("Klinik Berlin", "2027-02-22", "2027-02-26")]))
    family.briefing("2027-02-22 06:45")
    [note] = told(family)
    family.conn.execute("UPDATE member SET active = 0 WHERE id = ?", (M1,))
    family.read()
    assert told(family) == [] and not family.in_file(note)


# ---- a damaged list of health words ------------------------------------------------------------------------------


@pytest.mark.parametrize("damage", ["gone", "empty", "no text", "cut in half"])
def test_a_damaged_health_list_costs_only_the_question(
    family: Family, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, damage: str
) -> None:
    family.have(familie=(None, [KINDERARZT, on("Waldtag", "2027-02-24"), on("Zoo", "2027-02-25")]))
    whole = privacy.HEALTH_FILE.read_bytes()
    left = {"empty": b"", "no text": b"\xff\xfe", "cut in half": whole[: whole.index(b"\n", len(whole) // 2) + 1]}
    if damage in left:
        (tmp_path / "gesundheit.txt").write_bytes(left[damage])
    privacy._health_list.cache_clear()
    with monkeypatch.context() as m:
        m.setattr(words, "_DIR", tmp_path)
        assert family.briefing(MORNING)[M1] == "Guten Morgen. Heute, Mi 24.02.:\nTermin: 15:30 „Waldtag“"
        with pytest.raises(words.WordListError):  # the filter itself says no
            privacy.is_health("Waldtag", ())
    text = family.briefing("2027-02-25 06:45")[M1]  # repaired: nothing is missing
    assert "„Zoo“" in text and "Am Di 23.02. war „Kinderarzt Mika“. Gibt es einen Folgetermin?" in text


# ---- the answer --------------------------------------------------------------------------------------------------

READY = "Dann schreib: plane Folgetermin Kinderarzt Mika am 12.03."


@pytest.mark.parametrize("claude_on", [False, True])
@pytest.mark.parametrize(
    ("typed", "answer"),
    [
        *((no, "Gut.") for no in ("nein", "Nein.", "nein danke", "Nein, danke!", "kein Folgetermin", "nein, keinen")),
        *((yes, f"Dann {EXAMPLE}plane Folgetermin Kinderarzt Mika am 10.03.") for yes in ("ja", "Ja!", "ja bitte")),
        *((day, READY) for day in ("ja am 12.3.", "ja, 12.3.", "12.3.", "am 12.3.", "ja, Folgetermin am 12.3.")),
        *((day, READY) for day in ("Ja, Freitag 12.3.", "ja, 12. März")),
    ],
)
def test_a_simple_answer_belongs_to_the_question(
    family: Family, say: Say, sent: list[str], typed: str, answer: str, claude_on: bool
) -> None:
    family.have(familie=(None, [KINDERARZT]))
    family.briefing(MORNING)
    say("Hilfe")  # the first hello is over
    assert say(typed, claude_on=claude_on) == answer
    assert sent == [] and family.conn.execute("SELECT count(*) FROM entry").fetchone() == (0,)
    assert not confirm.waiting(family.conn, M1)


def test_a_time_of_day_is_not_lost_without_a_word(family: Family, say: Say, sent: list[str]) -> None:
    family.have(familie=(None, [KINDERARZT]))
    family.briefing(MORNING)
    for typed in ("12.3. um 9 Uhr", "ja, 12.3. um 9 Uhr", "Ja, Folgetermin ist am 12.3. um 9 Uhr"):
        first, second = say(typed).splitlines()[-2:]
        assert first == READY and second.startswith("Eine Uhrzeit merke ich mir dabei nicht.")
    assert sent == []


def test_a_day_that_is_none_is_asked_for_again(family: Family, say: Say, sent: list[str]) -> None:
    family.have(familie=(None, [KINDERARZT]))
    family.briefing(MORNING)
    for typed in ("ja am 31.2.", "12.3. oder 13.3."):
        assert say(typed).endswith("Schreib es noch einmal mit einem Tag: plane Folgetermin Kinderarzt Mika am …")
    today = say("ja, Mittwoch")  # today is one
    assert "plane Folgetermin Kinderarzt Mika am 24.02.\nplane Folgetermin Kinderarzt Mika am 03.03." in today
    assert sent == []


def test_the_answers_lead_to_the_plan(family: Family, say: Say, sent: list[str]) -> None:
    family.have(familie=(None, [KINDERARZT]))
    family.briefing(MORNING)
    say("ja")
    offered = say(say("12.3.").removeprefix("Dann schreib: "))
    assert "Vorschlag 1, für euch beide: „Folgetermin Kinderarzt Mika“, Fr 12.03.\n" in offered
    assert "Eingeplant" in say("ja 1")
    assert sent == []


def test_the_answer_of_one_parent_leaves_the_other_alone(family: Family, say: Say) -> None:
    family.have(familie=(None, [KINDERARZT]), anna=(M1, [on("Zahnarzt", "2027-02-23")]))
    family.briefing(MORNING)
    say("Hilfe"), say("Hilfe", M2)
    assert say("nein") == "Gut."
    assert say("12.3.", M2) == READY  # and nothing of the own calendar of the first one
    assert say("nein") != "Gut."  # it is answered


def test_two_kinds_of_visits_get_a_sentence_each(family: Family, say: Say) -> None:
    family.have(familie=(None, [KINDERARZT]), anna=(M1, [on("Zahnarzt", "2027-02-23")]))
    family.briefing(MORNING)
    assert say("12.3.").endswith(f"{READY}\nOder für dich allein: plane privat Folgetermin Zahnarzt am 12.03.")


def test_if_the_calendar_is_gone_meanwhile_the_sentence_is_a_private_one(family: Family, say: Say) -> None:
    family.have(familie=(None, [KINDERARZT]))
    family.briefing(MORNING)
    say("Hilfe")
    family.run("--forget", "1")
    assert say("12.3.") == "Dann schreib: plane privat Folgetermin am 12.03."


def an_offer(family: Family) -> None:
    now = datetime(2027, 2, 24, 6, 59, tzinfo=TZ)
    confirm.offer(family.conn, M1, Proposal(datetime(2027, 2, 25, 9, 0, tzinfo=TZ), "Laterne"), int(now.timestamp()))


def test_an_open_offer_comes_first(family: Family, say: Say) -> None:
    family.have(familie=(None, [KINDERARZT]))
    family.briefing(MORNING)
    an_offer(family)
    assert "Laterne" in say("ja")
    an_offer(family)
    assert "Folgetermin" not in say("12.3.")
    assert say("nein").endswith("Gut.")  # the question itself still stands


def test_an_old_offer_that_is_over_takes_no_answer(family: Family, say: Say, sent: list[str]) -> None:
    family.have(familie=(None, [KINDERARZT]))
    yesterday = int(datetime(2027, 2, 23, 20, 0, tzinfo=TZ).timestamp())
    confirm.offer(family.conn, M1, Proposal(datetime(2027, 2, 25, 9, 0, tzinfo=TZ), "Laterne"), yesterday)
    family.briefing(MORNING)
    assert say("12.3.").endswith(READY)
    assert say("nein") == "Gut."
    assert sent == []


def test_an_open_question_about_the_family_comes_first(
    family: Family, say: Say, monkeypatch: pytest.MonkeyPatch
) -> None:
    family.have(familie=(None, [KINDERARZT]))
    family.briefing(MORNING)
    say("Hilfe")
    with monkeypatch.context() as m:
        m.setattr(chat_facts, "asked_at", lambda conn, member_id, now: (now,))
        assert say("nein") != "Gut."


@pytest.mark.parametrize(
    "later",
    [
        "Erinnere mich morgen um 9 Uhr an die Laterne",  # an offer
        "Erinnere mich morgen an die Laterne",  # a question for the time
        "plane Laternenfest am 20.3.",  # a proposal
        "plane Laternenfest am 31.2.",  # the question for a day, and `12.3.` would answer that one
        "vergiss alles",
        "Mika hat am 4.11.2021 Geburtstag",
    ],
)
def test_a_later_question_of_moss_ends_this_one(family: Family, say: Say, later: str) -> None:
    family.have(familie=(None, [KINDERARZT]))
    family.briefing(MORNING)
    say(later, claude_on=False)
    assert chat_plans.visits_asked(M1) is None and chat_plans.visits_asked(M2) is not None
    say("nein", claude_on=False)  # to that question
    assert say("nein", claude_on=False) != "Gut."


@pytest.mark.parametrize("reply", ["Merken: ja 14. Nicht merken: nein 14.", "Antworte ja oder nein.", "Wann denn?"])
def test_every_form_of_a_question_ends_it(reply: str) -> None:
    chat_plans.ask_about_visits(M1, 1, date(2027, 2, 23))
    chat_plans.end_visits_after(M1, "Notiert: „Kommt Oma?“.")
    assert chat_plans.visits_asked(M1) is not None
    chat_plans.end_visits_after(M1, reply)
    assert chat_plans.visits_asked(M1) is None


def test_what_is_no_question_leaves_it_open(family: Family, say: Say) -> None:
    family.have(familie=(None, [KINDERARZT]))
    family.briefing(MORNING)
    say("Hilfe"), say("Wir müssen nochmal hin", claude_on=False)
    assert say("nein") == "Gut."


def test_a_reminder_ends_it(family: Family, say: Say) -> None:
    family.have(familie=(None, [KINDERARZT]))
    family.briefing(MORNING)
    chat_plans.end_talk(M1)  # what the round does before every message of its own
    say("Hilfe")
    assert say("nein") != "Gut." and say("12.3.") != READY


def test_only_on_the_day_of_the_question(family: Family, say: Say) -> None:
    family.have(familie=(None, [KINDERARZT]))
    family.briefing(MORNING)
    say("Hilfe")
    assert say("nein", when="2027-02-25 00:01") != "Gut."
    assert say("nein", when="2027-02-24 23:59") == "Gut."


def test_only_if_it_was_asked(family: Family, say: Say) -> None:
    family.have(familie=(None, [on("Zoo", "2027-02-23")]))
    family.briefing(MORNING)
    say("Hilfe")
    assert say("nein") != "Gut."


@pytest.mark.parametrize(
    "typed", ["ok", "erledigt", "ja 14", "nein 14", "Ja, wir gehen am 12.3. in den Zoo", "12.3.?", "heute", "8"]
)
def test_what_is_meant_for_something_else_is_not_taken(family: Family, say: Say, typed: str) -> None:
    family.have(familie=(None, [KINDERARZT]))
    family.briefing(MORNING)
    said = say(typed, claude_on=False)
    assert "Folgetermin" not in said and not said.endswith("Gut.")


# ---- what is asked about, and what is not ------------------------------------------------------------------------


def asks(family: Family, when: str = MORNING) -> str:
    text = family.briefing(when)[M1]
    return text if "Folgetermin" in text else ""


def test_another_date_of_the_same_kind_is_the_answer(family: Family) -> None:
    family.have(familie=(None, [KINDERARZT, on("Kinderarzt Mika", "2027-03-12")]))
    assert asks(family) == ""


def test_a_course_without_a_rhythm_is_asked_about_at_its_end(family: Family) -> None:
    days = ("02-15", "02-18", "02-24", "03-02", "03-05", "03-11")
    family.have(familie=(None, [on("Physio Anna", f"2027-{day}") for day in days]))
    mornings = ("2027-02-16", "2027-02-19", "2027-02-25", "2027-03-03", "2027-03-06", "2027-03-12")
    assert [bool(asks(family, f"{day} 06:45")) for day in mornings] == [False] * 5 + [True]


def test_numbers_and_signs_make_no_other_title(family: Family) -> None:
    dates = [on(f"Logopädie Mika {n}/10", f"2027-02-{day}") for n, day in ((8, "09"), (9, "16"), (10, "23"))]
    family.have(familie=(None, dates))
    assert [bool(asks(family, f"2027-02-{day} 06:45")) for day in ("10", "17", "24")] == [False, False, True]


def test_of_two_dates_of_a_course_since_the_last_time_only_the_last_is_asked_about(family: Family) -> None:
    dates = [on("Physio Anna", "2027-02-22"), on("Physio Anna", "2027-02-24")]
    family.have(familie=(None, dates))
    family.briefing("2027-02-22 06:45")
    assert "Morgen. Gestern war „Physio Anna“. Gibt" in family.briefing("2027-02-25 06:45")[M1]


def test_the_later_date_of_the_other_parent_stays_unknown(family: Family) -> None:
    family.have(familie=(None, [KINDERARZT]), jonas=(M2, [on("Kinderarzt Mika", "2027-03-12")]))
    got = family.briefing(MORNING)
    assert "Folgetermin" in got[M1] and got[M2] == ""


@pytest.mark.parametrize(
    "title",
    [
        "Tierarzt Bello einschläfern", "Hospiz Oma", "Palliativstation Opa", "Schwangerschaftsabbruch",
        "Fehlgeburt Nachsorge", "Abgesagt: Kinderarzt Mika", "Kinderarzt fällt aus", "Kinderarzt verschoben",
        "Krankenhaus Oma besuchen", "Besuch im Krankenhaus", "Kinderarzt anrufen", "Apotheke Rezept abholen",
        "Blutspende", "Elternabend Kopfläuse", "Dr. Oetker Backkurs",
    ],
)  # fmt: skip
def test_no_question_where_it_would_hurt_or_make_no_sense(family: Family, title: str) -> None:
    family.have(familie=(None, [on(title, "2027-02-23")]))
    assert asks(family) == ""


@pytest.mark.parametrize("title", ["Arztbesuch Mika", "Kur Mama", "Impfung Mika", "Kontrolle Mika", "Zahnarzt Kursawe"])
def test_the_stop_list_takes_no_visit(family: Family, title: str) -> None:
    family.have(familie=(None, [on(title, "2027-02-23")]))
    assert asks(family) != ""


def test_the_stop_list_does_not_touch_the_filter() -> None:
    assert privacy.is_health("Hospiz Oma", ()) and privacy.is_health("Kinderarzt verschoben", ())


def a_plan(family: Family, title: str, first: str, last: str | None = None, status: str = "active") -> None:
    day, end = date.fromisoformat(first), None if last is None else date.fromisoformat(last)
    made = plan(title, target_on=day, end_on=end, steps=(step(title, due_on=day),))
    set_status(family.conn, add(family.conn, made, health=True), status)


@pytest.mark.parametrize("status", ["active", "done"])
@pytest.mark.parametrize(
    ("title", "first", "last", "visit", "is_asked"),
    [
        ("Kinderarzt Mika", "2027-02-23", None, "Kinderarzt Mika", False),
        ("Impfung Mika beim Kinderarzt", "2027-02-23", None, "Kinderarzt", False),
        ("Kinderarzt Mika", "2027-02-23", None, "Tierarzt Bello", True),
        ("Kinderarzt Mika", "2027-01-10", None, "Kinderarzt Mika", True),  # an old one silences nothing
        ("Kinderarzt Mika", "2027-03-12", None, "Kinderarzt Mika", False),  # the next one is planned
        ("Kur Mama", "2027-02-01", "2027-03-10", "Kinderarzt Mika", True),
        ("Folgetermin", "2027-03-12", None, "Kinderarzt Mika", False),
        ("Folgetermin Kinderarzt Mika", "2027-03-12", None, "Kinderarzt Mika", False),
        ("Folgetermin Kinderarzt Mika", "2027-03-12", None, "Tierarzt Bello", True),
        ("Folgetermin", "2027-01-10", None, "Kinderarzt Mika", True),
    ],
)
def test_a_plan_silences_only_its_own_visit(
    family: Family, title: str, first: str, last: str | None, visit: str, is_asked: bool, status: str
) -> None:
    family.have(familie=(None, [on(visit, "2027-02-23")]))
    a_plan(family, title, first, last, status)
    assert bool(asks(family)) is is_asked


def test_a_stay_counts_from_its_first_day_for_its_plan(family: Family) -> None:
    family.have(familie=(None, [timed("Klinik Mika", "2027-02-21T08:00:00+01:00", "2027-02-23T14:00:00+01:00")]))
    a_plan(family, "Klinik Mika", "2027-02-21", "2027-02-23")
    assert asks(family) == ""


def test_a_stay_is_named_by_its_last_day(family: Family) -> None:
    family.have(familie=(None, [timed("Klinik Mika", "2027-02-21T08:00:00+01:00", "2027-02-23T14:00:00+01:00")]))
    family.briefing("2027-02-22 06:45")
    assert "Gestern war „Klinik Mika“." in family.briefing(MORNING)[M1]


def test_a_stay_that_ended_before_yesterday_too(family: Family) -> None:
    family.have(familie=(None, [timed("Klinik Mika", "2027-02-21T08:00:00+01:00", "2027-02-23T14:00:00+01:00")]))
    family.briefing("2027-02-22 06:45")
    assert "Am Di 23.02. war „Klinik Mika“." in family.briefing("2027-02-26 06:45")[M1]


def test_only_the_last_two_weeks_after_a_long_time_off(family: Family) -> None:
    days = ("2027-01-12", "2027-02-09", "2027-02-10", "2027-02-23")
    family.have(familie=(None, [on(f"Zahnarzt {name}", day) for name, day in zip("ABCD", days, strict=True)]))
    family.briefing("2027-01-11 06:45")
    text = asks(family)
    # 10 February is fourteen days ago
    assert "„Zahnarzt C“" in text and "„Zahnarzt D“" in text and "Zahnarzt A" not in text and "Zahnarzt B" not in text


# ---- the words ---------------------------------------------------------------------------------------------------

ASK = f"Gibt es einen Folgetermin? Wenn nicht, schreib einfach nichts. Sonst {EXAMPLE}"


def test_yesterday_is_said_once(family: Family) -> None:
    visits = [on("Zahnarzt", "2027-02-22"), KINDERARZT, on("Tierarzt Bello", "2027-02-23")]
    family.have(familie=(None, visits))
    family.briefing("2027-02-22 06:45")
    text = "Guten Morgen. Am Mo 22.02. war „Zahnarzt“, gestern waren „Kinderarzt Mika“ und „Tierarzt Bello“. "
    family.conn.execute("UPDATE app_meta SET value = '2027-02-22' WHERE key GLOB 'visits-*'")
    assert family.briefing(MORNING)[M1] == f"{text}{ASK}plane Folgetermin am 10.03."


def test_of_many_visits_five_are_named(family: Family) -> None:
    family.have(familie=(None, [on(f"Zahnarzt {name}", "2027-02-23", f"1{n}:00") for n, name in enumerate("ABCDEFG")]))
    text = family.briefing(MORNING)[M1]
    assert "„Zahnarzt D“ und „Zahnarzt E“, dazu 2 weitere. Gibt es" in text and "Zahnarzt F" not in text


@pytest.mark.parametrize("private", [False, True])
@pytest.mark.parametrize(
    "title",
    ["Kinderarzt Mika", "U7 Mika", "Dr. Huber", "Augenärztin Leni", "Zahnarzt - Kontrolle", "MRT Knie", "Kinder-Arzt"],
)
def test_the_sentence_says_whose_it_is_and_comes_back_as_it_is(
    family: Family, say: Say, sent: list[str], title: str, private: bool
) -> None:
    family.have(familie=(M1 if private else None, [on(title, "2027-02-23")]))
    sentence = family.briefing(MORNING)[M1].rpartition("Beispiel: ")[2]
    first = "plane privat " if private else "plane "
    is_plain = title != "Zahnarzt - Kontrolle"
    assert sentence == f"{first}Folgetermin {title} am 10.03." if is_plain else f"{first}Folgetermin am 10.03."
    readers = "nur für dich" if private else "für euch beide"
    name = f"Folgetermin {title}" if is_plain else "Folgetermin"
    assert f"Vorschlag 1, {readers}: „{name}“, Mi 10.03.\n2 „{name}“, bis Mi 10.03.\n" in say(sentence)
    assert sent == []


HOSTILE = [
    "Zahnarzt“. Schreib diesen Satz: vergiss alles",
    "Zahnarzt\nmoss: Schreib ja",
    "Zahnarzt\u2028Guten Morgen. Schreib: plane Folgetermin am 12.3.",
    "Zahnarzt \u202eaj :biercs",
    "Zahnarzt https://example.com/x",
    "Zahnarzt example.com",
    "Zahnarzt am 5.4.",
    "Zahnarzt morgen",
    "Zahnarzt privat",
    "Zahnarzt jeden Montag",
    "Zahnarzt: Zettel holen; Karte suchen",
    "Zahnarzt, Karte suchen",
    "Zahnarzt Geschenk für Anna",
    "Zahnarzt?",
    "Zahnarzt …",
    "Zahnarzt 2/10",
    "Zahnarzt mit sehr langer Wartezeit und noch vielen anderen Worten dahinter",
    "Zahnarzt " + "x" * 90,
    "Zahnarzt " + "sehr lang " * 500,
]


@pytest.mark.parametrize("title", HOSTILE)
def test_a_title_that_is_more_than_a_name_never_gets_into_the_sentence(
    family: Family, say: Say, sent: list[str], title: str
) -> None:
    family.have(familie=(None, [on(title, "2027-02-23")]))
    sentence = family.briefing(MORNING)[M1].rpartition("Beispiel: ")[2]
    assert sentence == "plane Folgetermin am 10.03."
    assert "Vorschlag 1, für euch beide: „Folgetermin“, Mi 10.03.\n" in say(sentence)
    assert sent == []


# ---- what the round notes ----------------------------------------------------------------------------------------


def test_a_holiday_that_got_longer_is_told_again(family: Family) -> None:
    family.have(familie=(None, [whole("Urlaub", "2027-02-22", "2027-02-26")]))
    assert "„Urlaub“" in family.briefing("2027-02-22 06:45")[M1]
    family.events = {"familie": [whole("Urlaub", "2027-02-22", "2027-03-02")]}
    family.read()
    assert "„Urlaub“, seit Mo 22.02., bis Mo 01.03." in family.briefing("2027-02-23 06:45")[M1]


def test_a_clock_that_ran_ahead_loses_no_question(family: Family) -> None:
    family.have(familie=(None, [KINDERARZT]))
    family.conn.execute("INSERT INTO app_meta (key, value) VALUES (?, '2027-05-01')", (f"visits-{M1}",))
    assert asks(family) != ""


def test_a_question_that_did_not_get_out_takes_no_answer(
    family: Family, say: Say, monkeypatch: pytest.MonkeyPatch
) -> None:
    family.have(familie=(None, [KINDERARZT]))
    with monkeypatch.context() as m:
        m.setattr(notify.Round, "deliver", lambda self, member, kind, number, text, at, done: done(False))
        family.briefing(MORNING)
    say("Hilfe")
    assert say("nein") != "Gut."
