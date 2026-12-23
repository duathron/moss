"""Part V8, task 2: the pure rules of the talk about plans (rows T4, T5, T10, T32, and the text part of T30)."""

import re
import unicodedata
from collections.abc import Sequence
from datetime import date, datetime
from time import process_time
from typing import Any

import pytest
from memory_world import plan, step
from plan_messages import FREE, ROWS

from moss import chat_plans, memory
from moss.chat_plans import AskBack, Bare, Command, DayAsk, Matches, Named, Part, Talk
from moss.scheduler import TZ

FRIDAY = date(2027, 1, 8)  # the day of the talks in the plan
PARENTS = ("Anna", "Jonas")


def at(day: date = FRIDAY, hour: int = 15, minute: int = 0) -> int:
    return int(datetime(day.year, day.month, day.day, hour, minute, tzinfo=TZ).timestamp())


NOW = at()


def entry(
    number: int, title: str, *steps: memory.Step, status: memory.Status = "active", questions: tuple[str, ...] = ()
) -> memory.Entry:
    content = plan(title, steps=steps, questions=questions)
    return memory.Entry(number, "plan", status, 1, False, False, 0, None, None, None, None, None, content)


ACTIVE = (
    entry(20, "Geburtstag Mika", step("Ort buchen", id=31), step("Einladungen verteilen", id=32)),
    entry(21, "Kita", step("Kostüm in der Kita abgeben", id=41), step("Kita-Beitrag überweisen", id=45)),
)
TALK = Talk(letters=("a", "b", "c"), since=NOW - 60)


def of_v9(text: str) -> bool:
    """Stands for `chat_facts.is_command`, which is on another branch."""
    return re.match(r"vergiss |struppi ist |nützlich", text.casefold()) is not None


def read(text: str, talk: Talk | None = None, **changes: Any) -> Any:
    options: dict[str, Any] = {"now": NOW, "parents": PARENTS, "active": ACTIVE, "is_other": of_v9, **changes}
    return chat_plans.reading(text, talk, **options)


def short(got: Any) -> str:
    """The reading in the form of the table."""
    if got is None:
        return FREE
    if isinstance(got, Command):
        return chat_plans.typed(got)
    if isinstance(got, Bare):
        return "?ja" if got.yes else "?nein"
    if isinstance(got, AskBack):
        end = " | ".join(got.offers) if got.missing == "unsure" else " ".join(map(str, (got.word, *got.numbers)))
        return f"?{got.missing} {end}".strip()
    if isinstance(got, Matches):
        return "~" + " ".join(str(hit.number) for hit in got.steps)
    return " | ".join(f"={part.letter or ''} {part.text}" for part in got)


# ---- the table (T5, T30, T32) ------------------------------------------------------------------------------------


def test_the_table_is_large_and_has_no_message_twice() -> None:
    messages = [row[0] for row in ROWS]
    assert len(messages) >= 200 and len(set(messages)) == len(messages)
    kinds = {re.sub(r"[ \w].*", "", cell, flags=re.DOTALL) for row in ROWS for cell in row[1:]}
    assert {"", "?", "=", "~", "-"} <= kinds


@pytest.mark.parametrize("row", ROWS, ids=lambda row: ascii(row[0]))
def test_t5_each_message_is_read_as_the_table_says(row: tuple[str, ...]) -> None:
    text, alone, *talking = row
    assert short(read(text)) == alone
    assert short(read(text, TALK)) == (talking[0] if talking else alone)


@pytest.mark.parametrize("row", ROWS, ids=lambda row: ascii(row[0]))
def test_t5_a_message_in_two_character_umlauts_is_read_the_same(row: tuple[str, ...]) -> None:
    assert short(read(unicodedata.normalize("NFD", row[0]), TALK)) == short(read(row[0], TALK))


def test_t5_what_moss_offers_is_a_command_when_it_is_typed() -> None:
    """Also what it writes for a command: the parent copies it."""
    seen = 0
    for text, *_ in ROWS:
        got = read(text)
        lines = got.offers if isinstance(got, AskBack) else (chat_plans.typed(got),) if isinstance(got, Command) else ()
        for line in lines:
            if re.fullmatch(r"(?:ja|nein) [0-9]+", line):  # that is for `confirm`
                continue
            again = read(line)
            assert isinstance(again, Command) and chat_plans.typed(again) == line
            seen += 1
    assert seen > 100


@pytest.mark.parametrize("name", ["Jörg", "Anna Lena", "René"])
def test_a_first_name_is_a_command_only_if_moss_knows_the_parent(name: str) -> None:
    got = read(unicodedata.normalize("NFD", name.lower()) + " 34", parents=(name,))
    assert isinstance(got, Command) and (got.word, got.numbers) == ("wer", (34,))
    assert got.who == chat_plans.key(name)
    assert read(f"{name} 34", parents=()) is None


def test_who_is_one_of_the_fixed_words_or_the_name() -> None:
    assert [read(f"{w} 3").who for w in ("ich", "beide", "offen", "der andere", "ANNA")] == [
        "ich",
        "beide",
        "offen",
        "der andere",
        "anna",
    ]


def test_the_text_of_a_command_keeps_what_the_parent_wrote() -> None:
    got = read("plane Fest: Ort bis 1.3.,\n  Kuchen „groß“ 🎂")
    assert got.text == "Fest: Ort bis 1.3.,\n  Kuchen „groß“ 🎂"


@pytest.mark.parametrize("count", [4096, 20000])
def test_a_very_long_message_is_read_quickly(count: int) -> None:
    entries = (entry(1, "Fest", *(step(f"Kuchen {i}", id=i) for i in range(1, 100))),)
    start = process_time()
    for piece in ("mal ", "37 ", "a: ", "erledigt ", "ich 3, ", "1.", "\u0308", "👍", "- "):
        text = (piece * count)[:count]
        for opening in ("", "erledigt ", "antwort 14: ", "a: ", "37 "):
            read(opening + text, TALK)
            chat_plans.read_day(opening + text, NOW)
        chat_plans.find_steps(text, entries)
    assert process_time() - start < 15  # of the processor, so a busy machine does not count


# ---- openings, for part V9 ---------------------------------------------------------------------------------------

# `chat_facts.PLAN_OPENINGS` on the branch of V9 (1aaae9d): V9 is to use `OPENINGS` instead
COPY_OF_V9 = """plane plan zeig zeige antwort fertig zurueck denk erledigt verschiebe streiche dazu vorbereiten notiz
folgetermin gemeinsam"""


def test_the_openings_hold_all_that_v9_leaves_to_this_part() -> None:
    assert set(COPY_OF_V9.split()) <= chat_plans.OPENINGS
    assert {chat_plans.key(word) for word in chat_plans.OPENINGS} == chat_plans.OPENINGS


def test_every_command_of_the_table_begins_with_an_opening_or_says_who() -> None:
    seen = set()
    for text, *_ in ROWS:
        got = read(text)
        if isinstance(got, Command) and got.word != "wer":
            words = [
                w
                for w in map(chat_plans.key, re.findall(r"[^\W\d]+", unicodedata.normalize("NFC", text)))
                if w not in ("bitte", "moss")
            ]
            words = [w for w in words if w != "hallo"]
            assert words[0] in chat_plans.OPENINGS, text
            seen.add(words[0])
    assert seen == chat_plans.OPENINGS - {"plan"}  # "plan ..." only asks back


# ---- days (T4) ---------------------------------------------------------------------------------------------------


def day(text: str, now: int = NOW) -> Any:
    got = chat_plans.read_day(text, now)
    return got if isinstance(got, DayAsk) else (got.day.isoformat(), got.clock)


@pytest.mark.parametrize(
    ("text", "wanted"),
    [
        ("morgen", "2027-01-09"),
        ("Übermorgen", "2027-01-10"),
        ("u\u0308bermorgen", "2027-01-10"),
        ("heute", "2027-01-08"),
        ("Samstag", "2027-01-09"),
        ("am donnerstag", "2027-01-14"),
        ("14.3.", "2027-03-14"),
        ("14.3", "2027-03-14"),
        ("den 14.3.", "2027-03-14"),
        ("am 14.03.2027", "2027-03-14"),
        ("14. März", "2027-03-14"),
        ("14. maerz 2028", "2028-03-14"),
        ("in 3 Tagen", "2027-01-11"),
        ("in einem Tag", "2027-01-09"),
        ("8.1.", "2027-01-08"),
        ("Fr 12.03.", "2027-03-12"),  # as moss itself writes a day
        ("Fr, 12.03.2027", "2027-03-12"),
        ("Freitag, den 12.3.", "2027-03-12"),
        ("am Freitag, 12. März", "2027-03-12"),
        ("Freitag 8.1.", "2027-01-08"),
        ("29.2.2028", "2028-02-29"),
        *(("14 märz", "2027-03-14"), ("14.März", "2027-03-14")),
        *(("24.8.27", "2027-08-24"), ("in 2 Wochen", "2027-01-22"), ("in einer Woche", "2027-01-15")),
        ("in drei Wochen", "2027-01-29"),
    ],
)
def test_t4_a_day_is_read(text: str, wanted: str) -> None:
    for hour, minute in ((0, 0), (3, 30), (12, 0), (23, 59)):  # the hour of the message changes no day
        assert day(text, at(hour=hour, minute=minute)) == (wanted, False)


@pytest.mark.parametrize(
    "text",
    [
        *("1.1.", "30.2.", "31.4.2027", "29.2.2027", "0.3.", "14.13.", "gestern", "7.1.2027", "1.1.2040"),
        *(
            "nächsten Freitag",
            "kommenden Freitag",
            "diesen Samstag",
            "übernächste Woche",
            "nächste Woche",
            "Wochenende",
        ),
        *(
            "Ende März",
            "März",
            "in 0 Wochen",
            "in 2 Monaten",
            "in 0 Tagen",
            "14.3. oder 15.3.",
            "Samstag oder Sonntag",
            "bald",
            "",
            "14",
        ),
        *("15 Uhr", "um 8", "in 2 Stunden", "abends", "Samstag 15", "Samstag, 12.3.", "Do 12.03.", "morgen 14.3."),
        *(
            "nicht Samstag",
            "nach Samstag",
            "auf nach Samstag",
            "vor Samstag",
            "Samstag nicht",
            "Freitag 8 Uhr oder 9 Uhr",
            "x" * 5000,
            "Samstag um 25 Uhr",
            "Samstag früh abends",
            "morgen" + " " * 60 + "oder Samstag",
        ),
        *("Samstag 8:75 Uhr"),
    ],
)
def test_t4_a_day_that_is_not_sure_is_asked_for(text: str) -> None:
    assert day(text) == DayAsk()


@pytest.mark.parametrize("text", ["Freitag", "am freitag", "Freitag 15 Uhr", "Freitag um 8", "freitag abend"])
def test_t4_the_weekday_of_today_is_today_or_in_a_week(text: str) -> None:
    for hour in (0, 9, 23):
        assert day(text, at(hour=hour)) == DayAsk((date(2027, 1, 8), date(2027, 1, 15)))
    assert day(text, at(date(2027, 1, 9))) == ("2027-01-15", text.split()[-1].lower() != "freitag")


@pytest.mark.parametrize(
    ("text", "wanted"),
    [
        ("Samstag 15 Uhr", "2027-01-09"),
        ("Samstag um 15 Uhr", "2027-01-09"),
        ("um 15 uhr am samstag", "2027-01-09"),
        ("samstag früh", "2027-01-09"),
        ("samstag nachmittag", "2027-01-09"),
        ("14.3. 9:30", "2027-03-14"),
        ("14. März um halb neun", "2027-03-14"),
        ("morgen früh um 8", "2027-01-09"),
        ("heute um 8 Uhr", "2027-01-08"),  # a step has no hour: that this one is over does not matter
        ("Sa 09.01. 15 Uhr", "2027-01-09"),
        *(("14.3. 19.30 Uhr", "2027-03-14"), ("14.3. ab 14 Uhr", "2027-03-14"), ("am Abend des 6.2.", "2027-02-06")),
        *(("14.3. von 14 bis 16 Uhr", "2027-03-14"), ("14 märz um 19.30 Uhr", "2027-03-14")),
    ],
)
def test_t4_the_day_counts_and_the_time_is_reported(text: str, wanted: str) -> None:
    assert day(text) == (wanted, True)


def test_t4_tomorrow_morning_in_the_small_hours_is_asked_for() -> None:
    assert day("morgen früh", at(hour=3, minute=59)) == DayAsk()
    assert day("morgen früh", at(hour=4)) == ("2027-01-09", True)
    assert day("morgen früh um 8", at(hour=2)) == DayAsk()
    assert day("morgen um 8 Uhr", at(hour=2)) == ("2027-01-09", True)


def test_t4_the_day_is_the_one_in_berlin() -> None:
    midnight = at(date(2027, 1, 9), hour=0)
    assert (day("morgen", midnight - 1)[0], day("morgen", midnight)[0]) == ("2027-01-09", "2027-01-10")


def test_t4_the_change_of_the_clocks_moves_no_day() -> None:
    assert day("morgen", at(date(2027, 3, 27), hour=2, minute=30))[0] == "2027-03-28"
    assert day("in 1 Tag", at(date(2027, 10, 30), hour=2, minute=30))[0] == "2027-10-31"


# ---- steps by words (T10) ----------------------------------------------------------------------------------------


def found(words: str, entries: Sequence[memory.Entry] = ACTIVE) -> list[int | None]:
    return [hit.number for hit in chat_plans.find_steps(words, entries).steps]


@pytest.mark.parametrize(
    ("words", "wanted"),
    [
        ("Die Einladungen sind raus", [32]),
        ("DIE EINLADUNG", [32]),
        ("das mit der Kita", [41, 45]),
        ("kitabeitrag ist erledigt", [45, 41]),
        ("Kostu\u0308m", [41]),
        ("kostuem fertig", [41]),
        ("Kostüm Kita", [41, 45]),  # more words in common stand first, the other one stays
        ("Schieb das Geschenk auf Freitag", []),
        ("das ist erledigt", []),
        ("Den Beitrag am Freitag", [45]),
        ("Kitt kaufen", []),
        ("", []),
        ("👍", []),
    ],
)
def test_t10_a_step_is_found_by_its_words(words: str, wanted: list[int]) -> None:
    assert found(words) == wanted


def test_t10_a_common_verb_alone_finds_nothing_if_there_is_another_word() -> None:
    plans = (entry(1, "Fest", step("Kerzen kaufen", id=1), step("Getränke kaufen", id=2), step("Packen", id=3)),)
    assert found("Schuhe kaufen", plans) == []
    assert found("Kerzen kaufen", plans) == [1]
    assert found("Kaufen erledigt", plans) == [1, 2]
    assert found("packen ist erledigt", plans) == [3]


def test_t10_at_most_five_and_moss_knows_that_there_are_more() -> None:
    def many(n: int) -> tuple[memory.Entry, ...]:
        return (entry(1, "Fest", *(step(f"Kuchen {i}", id=i) for i in range(1, n + 1))),)

    five, six = (chat_plans.find_steps("der Kuchen", many(n)) for n in (5, 6))
    assert ([h.number for h in five.steps], five.more) == ([1, 2, 3, 4, 5], False)
    assert ([h.number for h in six.steps], six.more) == ([1, 2, 3, 4, 5], True)


def test_t10_a_hit_names_step_and_plan() -> None:
    (hit,) = chat_plans.find_steps("einladungen", ACTIVE).steps
    assert hit == Named(32, "Einladungen verteilen", "Geburtstag Mika")


def test_t10_only_open_steps_count() -> None:
    done, dropped = step("Kuchen", id=1, status="done"), step("Kuchen", id=2, status="dropped")
    assert found("kuchen", (entry(1, "Fest", done, dropped, step("Kuchen", id=3)),)) == [3]


def test_t10_a_compound_word_and_its_part_find_each_other() -> None:
    plans = (entry(1, "Fest", step("Geburtstagskuchen", id=1), step("Kuchen", id=2), step("Rohr", id=3)),)
    assert found("kuchen", plans) == [1, 2]
    assert found("geburtstagskuchen", plans) == [1, 2]
    assert found("Ohr", plans) == []


def test_t10_a_short_word_keeps_its_ending() -> None:
    plans = (entry(1, "Fest", step("Ei kochen", id=1), step("Eis kaufen", id=2)),)
    assert found("das Eis", plans) == [2]


def test_t10_a_checkup_is_not_another_one() -> None:
    plans = (entry(1, "U", step("Termin für die U7 machen", id=1), step("Termin für die U7a machen", id=2)),)
    assert found("U7a", plans) == [2]


# ---- answers (T30, T32) ------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "wanted"),
    [
        ("b: 8", [("b", "8")]),
        ("B) 8", [("b", "8")]),
        ("z: 8", [(None, "z: 8")]),
        ("a: x b: y", [("a", "x"), ("b", "y")]),
        ("c: nein", [("c", "nein")]),
        ("8 Kinder", [(None, "8 Kinder")]),
        ("a: Halle, b: 8, c: nein.", [("a", "Halle"), ("b", "8"), ("c", "nein.")]),
        ("a: 1 a: 2", [("a", "1"), ("a", "2")]),
        ("a: z.B: Zoo", [("a", "z.B: Zoo")]),
        ("Kinder: a: x", [(None, "Kinder: a: x")]),
        ("a: um 8:30 Uhr", [("a", "um 8:30 Uhr")]),
    ],
)
def test_t32_an_answer_belongs_to_its_question(text: str, wanted: list[tuple[str | None, str]]) -> None:
    assert chat_plans.split_answer(text, ("a", "b", "c")) == tuple(Part(*pair) for pair in wanted)
    assert chat_plans.split_answer(text, ()) == (Part(None, text),)


@pytest.mark.parametrize("text", ["b:", "a: b: 8", "a: x b:", "", "  "])
def test_t32_an_empty_answer_is_none(text: str) -> None:
    assert chat_plans.split_answer(text, ("a", "b", "c")) is None


def test_t32_a_letter_counts_long_after_the_ten_minutes() -> None:
    old = Talk(letters=("a", "b"), since=None)
    assert read("b: 8", old) == (Part("b", "8"),)
    assert read("8", old) is None


def test_t32_after_a_restart_moss_asks_for_the_number() -> None:
    assert short(read("b: 8", None)) == "?number antwort"


@pytest.mark.parametrize(
    ("since", "is_answer"),
    [(NOW, True), (NOW - 540, True), (NOW - 600, True), (NOW - 601, False), (NOW + 1, False), (None, False)],
)
def test_t30_a_message_without_a_letter_counts_for_ten_minutes(since: int | None, is_answer: bool) -> None:
    talk = Talk(letters=("a",), since=since)
    assert (read("8 Kinder", talk) is not None) is is_answer
    assert (read("ok", talk) is not None) is is_answer


def test_t30_the_length_and_the_lines_of_an_answer() -> None:
    assert read("x" * 200, TALK) == (Part(None, "x" * 200),)
    assert read("x" * 201, TALK) is None
    assert read("8 Kinder\n", TALK) == (Part(None, "8 Kinder"),)
    assert read("8\u2028Kinder", TALK) is None


def test_t30_a_sentence_of_the_other_part_is_never_an_answer() -> None:
    assert read("Filou", TALK, is_other=lambda text: text == "Filou") is None
    assert read("Filou", TALK, is_other=lambda text: False) == (Part(None, "Filou"),)


def test_t30_only_a_step_of_an_active_plan_stops_an_answer() -> None:
    waiting = (entry(22, "Winterschuhe", step("Schuhe messen", id=50), status="proposed"),)
    assert read("Schuhe 26", TALK, active=waiting) == (Part(None, "Schuhe 26"),)
    assert short(read("Schuhe 26", TALK, active=(entry(22, "Winter", step("Schuhe messen", id=50)),))) == "~50"


def test_no_reading_shows_its_content() -> None:
    rare = "Quastenflosser"
    values = [
        read(f"plane {rare}"),
        read(f"antwrot 14: {rare}"),
        read(rare, TALK)[0],
        read(f"{rare} 34", parents=(rare,)),
        chat_plans.find_steps(rare, (entry(1, rare, step(rare, id=1)),)),
        chat_plans.find_steps(rare, (entry(1, rare, step(rare, id=1)),)).steps[0],
        TALK,
    ]
    assert all(value is not None and rare.lower() not in repr(value).lower() for value in values)
