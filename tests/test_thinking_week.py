"""Part V5, task 4: the week. Nothing here was recorded: every answer of Claude is written by hand."""

import sqlite3
from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest
from confirm_world import M1, M2, NOW
from memory_world import active, add, dump, set_status
from thinking_store import (
    DOOR,
    TODAY,
    Fake,
    answer,
    content,
    family_store,
    link,
    plan,
    proposals,
    put_in_place,
    stored,
    tag,
)
from thinking_world import ERIKA, ERNA, MIKA, idea, outlook_answer, step

from moss import memory, thinking
from moss.memory import SHARED, Fact, Word
from moss.privacy import Filtered, Name
from moss.thinking import Block, CalendarEntry, Choice, Event, Judged, Leftover, Week

SOON = date(2027, 2, 1)
SONNE = Name("person", "Sonne Muster", (), "kind", None)
YES, NO = "vorbereiten", "nichts nötig"


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    yield from family_store(tmp_path)


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> Fake:
    return put_in_place(monkeypatch)


@pytest.fixture
def linked(conn: sqlite3.Connection) -> None:
    link(conn, "Erika Muster", "Jonas Muster")


def on(title: str, day: date = SOON, last: date | None = None) -> CalendarEntry:
    return CalendarEntry(day, last, title)


def many(count: int) -> list[CalendarEntry]:
    """So many different entries, one after the other, all within the eight weeks."""
    return [on(f"Treffen {n}", TODAY + timedelta(days=1 + n // 2)) for n in range(count)]


def week(conn: sqlite3.Connection, *calendar: CalendarEntry) -> Week:
    return thinking.outlook(conn, calendar, NOW)


def judge(conn: sqlite3.Connection, block: Block, *calendar: CalendarEntry) -> Judged:
    return thinking.judge(conn, DOOR, block, calendar, NOW)


def pick(conn: sqlite3.Connection, what: thinking.Pick, *calendar: CalendarEntry) -> thinking.Result:
    return thinking.think_pick(conn, DOOR, what, calendar, NOW)


def verdicts(*said: tuple[str, str], ideas: tuple[dict[str, Any], ...] = ()) -> Callable[[Filtered], dict[str, Any]]:
    """Claude answers with the number of the text that has this word, as it reads the texts."""

    def made(sent: Filtered) -> dict[str, Any]:
        def number(word: str) -> int:
            return next(n for n, t in enumerate(sent.texts, 1) if word in t) if not word.isdigit() else int(word)

        return outlook_answer(*ideas, urteile=[{"termin": number(word), "urteil": what} for word, what in said])

    return made


def titles(found: Any) -> list[str]:
    return [one.title for one in found]


def reasons(found: Any) -> list[tuple[str, str]]:
    return [(one.title, one.reason) for one in found]


# ---- F38: blocks


@pytest.mark.parametrize(
    ("count", "sizes", "left"),
    [(31, [30, 1], 0), (91, [30, 30, 30], 1)],
)
def test_f38_blocks_of_thirty_and_the_rest_with_its_title(
    conn: sqlite3.Connection, count: int, sizes: list[int], left: int
) -> None:
    calendar = many(count)
    found = week(conn, *calendar)
    assert [len(b.events) for b in found.blocks] == sizes
    assert [b.with_ideas for b in found.blocks] == [True, False, False][: len(sizes)]
    assert reasons(found.rest) == [(e.title, "unjudged") for e in calendar[count - left :]]
    assert titles(e for b in found.blocks for e in b.events) == [e.title for e in calendar[: count - left]]


def test_f38_a_block_is_halved_once_after_a_timeout(conn: sqlite3.Connection, fake: Fake) -> None:
    (block,) = week(conn, *many(5)).blocks
    fake.answers = ["timeout"] * 3
    judged = judge(conn, block)
    assert len(fake.sent) == 1 and (judged.cause, judged.rest) == ("timeout", ())
    first, second = judged.halves
    assert (len(first.events), len(second.events)) == (3, 2)
    assert (*first.events, *second.events) == block.events and (first.with_ideas, second.with_ideas) == (True, False)
    again = judge(conn, first)
    assert again.halves == () and reasons(again.rest) == [(e.title, "unjudged") for e in first.events]
    alone = judge(conn, Block(block.events[:1], True))
    assert alone.halves == () and len(alone.rest) == 1


def test_f38_three_picks_over_everything_the_next_day_first(conn: sqlite3.Connection, fake: Fake) -> None:
    active(conn, plan("Radtour", target_on=SOON))
    calendar = [on("Radtour"), on("Turnfest"), on("Flohmarkt", date(2027, 2, 25)), on("Elternabend", date(2027, 2, 5))]
    found = week(conn, *calendar)
    assert titles(found.birthdays) == ["Geburtstag von Oma Erna"]  # 13 February
    (block,) = found.blocks
    fake.answers = [
        verdicts(("Turnfest", YES), ("Flohmarkt", YES), ("Elternabend", YES), ideas=(idea(zieltag="2027-02-20"),))
    ]
    judged = judge(conn, block, *calendar)
    choice = thinking.choose(conn, found, [judged])
    assert titles(choice.picks) == ["Turnfest", "Elternabend", "Geburtstag von Oma Erna"]
    assert reasons(choice.rest) == [("Flohmarkt", "no_room"), ("Winterschuhe", "no_room")]


# ---- F7: birthdays in the weekly run


def test_f7_the_weekly_run_tells_no_birthday(conn: sqlite3.Connection, fake: Fake) -> None:
    then = {"target_on": date(2026, 6, 20), "steps": (replace(plan().steps[0], due_on=date(2026, 6, 20)),)}
    set_status(conn, add(conn, plan("Geburtstag von Erika", **then)), "done")
    set_status(conn, add(conn, plan("Geburtstag Hilde", **then)), "rejected")
    calendar = [
        on("Geburtstag Oma Erna", date(2027, 2, 13)),
        on("Geburtstag Oma Hilde", date(2027, 2, 17)),
        on("Kindergeburtstag bei Paul", date(2027, 2, 18)),
    ]
    found = week(conn, *calendar)
    (block,) = found.blocks
    assert titles(block.events) == ["Geburtstag Oma Hilde", "Kindergeburtstag bei Paul"]
    fake.answers = [verdicts(("Kinder", YES))]
    judge(conn, block, *calendar)
    lines = [t for t in fake.sent[-1].texts if "eburtstag" in t]
    assert len(lines) == 4 and [t for t in lines if not t.endswith(thinking.NO_DAY)] == [
        "Termin: Kindergeburtstag bei UNBEKANNT_2, in etwa 5 Wochen"  # Paul is not on the list
    ]
    assert fake.sent[-1].birthday is None
    for day in ("13.02", "17.02", "18.02", "20.06", "Februar", "Juni", "in 29", "in 33", "in 34"):
        assert day not in fake.text


def test_f7_only_the_run_of_the_birthday_itself_has_its_day(conn: sqlite3.Connection, fake: Fake) -> None:
    (erna,) = week(conn).birthdays
    party = Event(date(2027, 2, 18), None, "Kindergeburtstag bei Paul")
    feast = Event(date(2027, 2, 18), None, "Turnfest")
    fake.answers = [answer(step(tag="2027-02-01"))] * 3
    # moss does not know Paul, so his day is not sent and Claude has to ask
    for what, field in ((erna, "13."), (party, None), (feast, None)):
        pick(conn, what)
        assert (fake.sent[-1].birthday or "")[:3] == (field or "")
        assert ("18.02.2027" in fake.sent[-1].texts[0]) is (what is feast)


# ---- F23: every entry has a verdict


@pytest.mark.parametrize(
    ("said", "want", "added", "ignored"),
    [
        ((("Turnfest", NO), ("Flohmarkt", NO)), ["Elternabend"], 1, 0),
        ((("Turnfest", NO), ("Turnfest", YES), ("Elternabend", NO), ("Flohmarkt", NO)), ["Turnfest"], 1, 0),
        ((("Turnfest", NO), ("Turnfest", NO), ("Elternabend", NO), ("Flohmarkt", NO)), [], 0, 0),
        ((("99", NO), ("0", NO), ("KIND_1", NO), ("Turnfest", NO)), ["Elternabend", "Flohmarkt"], 2, 3),
        ((), ["Turnfest", "Elternabend", "Flohmarkt"], 3, 0),
    ],
)
def test_f23_an_entry_without_one_clear_verdict_is_prepared(
    conn: sqlite3.Connection,
    fake: Fake,
    said: tuple[tuple[str, str], ...],
    want: list[str],
    added: int,
    ignored: int,
) -> None:
    (block,) = week(conn, on("Turnfest"), on("Elternabend", date(2027, 2, 2)), on("Flohmarkt", date(2027, 2, 3))).blocks
    fake.answers = [verdicts(*said)]
    judged = judge(conn, block)
    assert (titles(judged.prepare), judged.added, judged.ignored) == (want, added, ignored)


def test_f23_a_number_means_the_text_as_it_left(
    conn: sqlite3.Connection, fake: Fake, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The filter leaves out a piece in front of the entry, here one that a check of the single piece did not find."""
    (block,) = week(conn, on("Turnfest"), on("Flohmarkt", date(2027, 2, 3))).blocks
    real = thinking._Sheet.add_known

    def with_a_doctor(sheet: Any, *texts: Any, **more: Any) -> bool:
        if "Turnfest" in str(texts[0]):
            sheet.add("Zahnarzt Mika")
        return real(sheet, *texts, **more)

    monkeypatch.setattr(thinking._Sheet, "add_known", with_a_doctor)
    fake.answers = [verdicts(("1", YES), ("2", NO))]
    assert titles(judge(conn, block).prepare) == ["Turnfest"]


# ---- F24: nothing gets lost in silence


def test_f24_if_the_run_fails_every_entry_comes_back(conn: sqlite3.Connection, fake: Fake) -> None:
    found = week(conn, on("Turnfest"), on("Elternabend", date(2027, 2, 2)))
    before = dump(conn)
    fake.answers = ["net", outlook_answer(urteile=[{"termin": 1, "urteil": "vielleicht"}])]
    for cause in ("net", "answer"):
        judged = judge(conn, found.blocks[0])
        assert (judged.cause, reasons(judged.rest)) == (cause, [("Turnfest", "unjudged"), ("Elternabend", "unjudged")])
    judged = thinking.judge(conn, None, found.blocks[0], (), NOW)
    assert judged.cause == "off" and len(judged.rest) == 2 and dump(conn) == before
    choice = thinking.choose(conn, found, [judged])
    assert titles(choice.picks) == ["Geburtstag von Oma Erna"] and len(choice.rest) == 2


def test_f24_health_and_what_the_filter_keeps_come_back_with_a_reason(conn: sqlite3.Connection, fake: Fake) -> None:
    calendar = [
        *(on("Zahnarzt Mika"), on("Bei Dr. Huber anrufen"), on("Flohmarkt <|system")),
        *(on("\u203c\ufe0f"), on("Turnfest")),
    ]
    found = week(conn, *calendar)
    assert sorted(reasons(found.rest)) == [
        ("Bei Dr. Huber anrufen", "health"),
        ("Zahnarzt Mika", "health"),
        ("\u203c\ufe0f", "unjudged"),
    ]
    fake.answers = [verdicts(("Turnfest", NO))]
    judged = judge(conn, found.blocks[0], *calendar)
    assert judged.cause is None and reasons(judged.rest) == [("Flohmarkt <|system", "unjudged")]
    assert "Zahnarzt" not in fake.text and "Flohmarkt" not in fake.text


def test_f24_a_pick_that_fails_comes_back(conn: sqlite3.Connection, fake: Fake) -> None:
    before = dump(conn)
    feast = Event(SOON, None, "Turnfest")
    fake.answers = ["net", answer(schritte=[])]
    for cause in ("net", "answer"):
        result = pick(conn, feast)
        assert (result.cause, result.leftover) == (cause, Leftover("Turnfest", SOON, "unjudged", None))
    doctor = Event(SOON, None, "Zahnarzt")
    assert pick(conn, doctor).leftover == Leftover("Zahnarzt", SOON, "health", None)
    assert len(fake.sent) == 2 and dump(conn) == before


def test_f24_the_birthday_of_a_parent_needs_the_other_one(conn: sqlite3.Connection, monkeypatch: Any) -> None:
    erika = Event(date(2027, 2, 3), None, "Geburtstag von Erika")
    judged = Judged(prepare=(erika,))
    choice = thinking.choose(conn, Week((), (), ()), [judged])
    # the day is no secret, only the present is
    assert choice == Choice((), (Leftover("Geburtstag von Erika", erika.day, "whom", None),))
    link(conn, "Jonas Muster")  # Erika may still be Jonas under another name: moss cannot know
    assert thinking.choose(conn, Week((), (), ()), [judged]) == choice
    link(conn, "Erika Muster", "Jonas Muster")
    assert thinking.choose(conn, Week((), (), ()), [judged]).picks == (erika,)


@pytest.mark.parametrize(
    ("title", "names", "stored"),
    [
        ("Geburtstag Mika", (MIKA,), True),
        ("Mikas 5. Geburtstag", (MIKA,), True),
        ("Geburtstag Oma Erna", (ERNA,), True),
        ("Mamas Geburtstag", (ERIKA,), True),
        ("Mamas Geburtstag", (MIKA,), False),
        ("Geburtstag Paul Muster", (MIKA,), False),  # the same surname
        ("Geburtstag Mika und Paul", (MIKA,), False),
        ("Geburtstag Mika und Sonne", (MIKA, SONNE), False),
        ("Geburtstag Mika und Oma Erna", (MIKA, ERNA), False),  # Erna has hers on another day
        ("Turnfest Mika", (MIKA,), False),
    ],
)
def test_f24_which_entry_is_a_stored_birthday(title: str, names: tuple[Name, ...], stored: bool) -> None:
    born = names[0].geburtsdatum
    assert born is not None
    assert thinking.is_stored_birthday(Event(born.replace(year=2027), None, title), names) is stored
    assert not thinking.is_stored_birthday(Event(born.replace(year=2027) + timedelta(days=1), None, title), names)


def test_f24_the_stored_birthdays_of_eight_weeks() -> None:
    def born(month: int, day: int) -> Name:
        return Name("person", "Paul", (), "kind", date(2020, month, day))

    for month, day, today, want in (
        (1, 15, TODAY, TODAY),
        (1, 14, TODAY, None),
        (3, 12, TODAY, date(2027, 3, 12)),  # 56 days
        (3, 13, TODAY, None),
        (1, 3, date(2026, 12, 20), date(2027, 1, 3)),
        (2, 29, TODAY, date(2027, 2, 28)),
    ):
        assert [e.day for e in thinking.birthdays([born(month, day)], today)] == ([] if want is None else [want])
    assert thinking.birthdays([Name("tier", "Luna", (), "", date(2020, 1, 20))], TODAY) == []


def test_f24_what_nobody_judged_is_named_too(conn: sqlite3.Connection, fake: Fake) -> None:
    found = week(conn, *many(40))
    fake.answers = ["budget"]
    choice = thinking.choose(conn, found, [judge(conn, found.blocks[0])])  # the caller stops here
    assert len(choice.rest) == 40 and {left.reason for left in choice.rest} == {"unjudged"}
    fake.answers = ["timeout", outlook_answer()]
    late = judge(conn, found.blocks[0])
    assert late.events == () and len(thinking.choose(conn, found, [late]).rest) == 40
    half = judge(conn, late.halves[0])
    choice = thinking.choose(conn, found, [late, half])
    assert len(half.events) == 15 and len(found.birthdays) == 1
    titles = [pick.title for pick in (*choice.picks, *choice.rest)]
    assert len(titles) == len(set(titles)) == 41


def test_f24_a_pick_that_is_over_costs_no_call(conn: sqlite3.Connection, fake: Fake) -> None:
    gone = TODAY - timedelta(days=1)
    for last in (None, TODAY, SOON):  # a period that has begun too: the store takes no plan for it
        assert pick(conn, Event(gone, last, "Turnfest")) == thinking.Result("over") and fake.sent == []
    fake.answers = ["net"]
    assert pick(conn, Event(TODAY, None, "Turnfest")).cause == "net"


def test_f24_what_has_begun_is_not_judged(conn: sqlite3.Connection) -> None:
    begun = CalendarEntry(TODAY - timedelta(1), SOON, "Ferien")
    found = week(conn, begun, CalendarEntry(TODAY, SOON, "Turnfest"))
    assert titles(e for b in found.blocks for e in b.events) == ["Turnfest"] and found.rest == ()


# ---- F25: not every week the same


def test_f25_two_runs_at_once_store_an_event_once(conn: sqlite3.Connection, fake: Fake) -> None:
    event = Event(SOON, None, "Turnfest")

    def meanwhile(sent: Filtered) -> dict[str, Any]:
        assert pick(conn, event).number is not None
        return answer(step(tag="2027-01-20"))

    fake.answers = [meanwhile, answer(step(tag="2027-01-20"))]
    assert pick(conn, event) == thinking.Result("nothing") and proposals(conn) == 1


def test_f25_what_was_proposed_does_not_come_again(conn: sqlite3.Connection, fake: Fake) -> None:
    long = "Turnfest \U0001f389 " + "mit allen Kindern " * 7
    assert len(long) > 120
    calendar = [on(long), on("Elternabend"), on("Flohmarkt"), on("Radtour"), on("Zeltlager")]
    events = {e.title: e for e in week(conn, *calendar).blocks[0].events}
    made = {}
    for title, event in events.items():
        fake.answers = [answer(step(tag="2027-01-20"), titel="Ganz anders", anlass="Anders")]
        made[title] = stored(conn, pick(conn, event, *calendar).number)
        assert made[title].created_by is None and content(conn, made[title].id).origin == "outlook"
        assert content(conn, made[title].id).target_fixed
    assert memory.activate(conn, M1, made["Elternabend"].id, NOW).outcome == "activated"
    assert memory.reject(conn, M2, made["Flohmarkt"].id, NOW).outcome == "rejected"
    fake.answers = [answer(step(tag="2027-01-20"), titel="Noch einmal anders")]
    assert thinking.refine(conn, DOOR, made["Radtour"].id, ("Ja.",), (), asked_by=M1, now=NOW).cause is None
    assert week(conn, *calendar).blocks == (Block((), True),)
    sent = len(fake.sent)
    assert [pick(conn, e).cause for e in events.values()] == ["nothing"] * 5 and len(fake.sent) == sent


@pytest.mark.usefixtures("linked")
def test_f25_a_private_plan_of_moss_does_not_come_again(conn: sqlite3.Connection, fake: Fake) -> None:
    evening = on("Überraschung für Jonas")
    (event,) = week(conn, evening).blocks[0].events
    fake.answers = [answer(step(tag="2027-01-20"))]
    result = pick(conn, event)
    ((member, number),) = result.private
    assert member == M1 and result.number is None and memory.entry(conn, M2, number) is None
    assert week(conn, evening).blocks[0].events == ()


def test_f25_a_private_plan_does_not_silence_a_shared_proposal(conn: sqlite3.Connection, fake: Fake) -> None:
    fest = on("Turnfest")
    for member in (M1, M2):
        active(conn, plan("Turnfest", target_on=SOON), private=True, by=member)
        active(conn, plan("Winterschuhe", target_on=SOON), private=True, by=member)
        active(conn, plan("Geburtstag von Oma Erna", target_on=date(2027, 2, 13)), private=True, by=member)
    found = week(conn, fest)
    (event,) = found.blocks[0].events
    assert [e.title for e in found.birthdays] == ["Geburtstag von Oma Erna"]
    fake.answers = [outlook_answer(idea("Winterschuhe", zieltag=SOON.isoformat())), answer(step(tag="2027-01-20"))]
    assert [i.title for i in judge(conn, found.blocks[0]).ideas] == ["Winterschuhe"]
    result = pick(conn, event)
    assert result.private == () and stored(conn, result.number).private is False
    assert week(conn, fest).blocks[0].events == ()  # now both can read one


@pytest.mark.usefixtures("linked")
def test_f25_a_private_proposal_is_compared_with_what_its_reader_can_read(conn: sqlite3.Connection, fake: Fake) -> None:
    def surprise(sent: Filtered) -> dict[str, Any]:
        gift = {"geschenk_fuer": tag(sent, "Jonas Muster"), "zieltag": SOON.isoformat()}
        return outlook_answer(idea("Konzertabend", **gift), idea("Tanzabend", **gift))

    evening = on("Überraschung für Jonas")
    active(conn, plan("Überraschung für Jonas", target_on=SOON), private=True, by=M2)
    active(conn, plan("Konzertabend", target_on=SOON), private=True, by=M2)
    (event,) = week(conn, evening).blocks[0].events  # what Jonas has does not count: Erika would read it
    active(conn, plan("Tanzabend", target_on=SOON), private=True, by=M1)
    fake.answers = [surprise, answer(step(tag="2027-01-20"))]
    judged = judge(conn, Block((), True))
    assert [i.title for i in judged.ideas] == ["Konzertabend"] and judged.dropped_ideas == {"repeat": 1}
    assert [member for member, _ in pick(conn, event).private] == [M1]
    assert week(conn, evening).blocks[0].events == ()
    assert pick(conn, event).cause == "nothing" and fake.answers == []


@pytest.mark.usefixtures("linked")
def test_f25_a_plan_that_turns_out_private_is_not_stored_twice_and_nothing_says_so(
    conn: sqlite3.Connection, fake: Fake
) -> None:
    (event,) = week(conn, on("Abend zu zweit")).blocks[0].events

    def whole(sent: Filtered) -> dict[str, Any]:
        return answer(step(tag="2027-01-20"), titel="Abend", geschenk_fuer=tag(sent, "Jonas Muster"))

    fake.answers = [whole, lambda sent: whole(sent) | {"titel": "Ein Abend"}]
    assert len(pick(conn, event).private) == 1
    before = dump(conn)
    assert pick(conn, event) == thinking.Result("nothing", is_secret=True) and dump(conn) == before


@pytest.mark.usefixtures("linked")
def test_f25_a_private_part_the_giver_has_already_is_left_out(conn: sqlite3.Connection, fake: Fake) -> None:
    def part(sent: Filtered) -> dict[str, Any]:
        kette = step("Kette abholen", tag="2027-01-20", geschenk_fuer=tag(sent, "Jonas Muster"))
        return answer(step(tag="2027-01-20"), kette)

    active(conn, plan("Geschenk für Jonas Muster", target_on=SOON), private=True, by=M1)
    fake.answers = [part, part]
    result = pick(conn, Event(SOON, None, "Turnfest"))
    assert result.number is not None and (result.private, result.dropped_gifts) == ((), 0)
    later = pick(conn, Event(SOON + timedelta(days=9), None, "Radtour"))
    assert later.number is not None and [m for m, _ in later.private] == [M1]


def test_f25_a_planned_birthday_does_not_come_again(conn: sqlite3.Connection) -> None:
    add(conn, plan("Feier für Oma", occasion="Geburtstag Oma Erna", target_on=date(2027, 2, 13)))
    assert week(conn).birthdays == ()


# ---- ideas


def test_an_idea_is_stored_under_its_own_title_and_its_day_is_no_deadline(conn: sqlite3.Connection, fake: Fake) -> None:
    (block,) = week(conn).blocks
    fake.answers = [
        outlook_answer(idea(zieltag="2027-02-20")),
        answer(step(tag="2027-02-01"), zieltag="2027-02-21", titel="Schuhe"),
        outlook_answer(idea(zieltag="2027-02-25", anlass="Schuhe")),
    ]
    (found,) = judge(conn, block).ideas
    result = pick(conn, found)
    plan = content(conn, result.number)
    assert (plan.title, plan.target_on, plan.target_fixed) == ("Winterschuhe", date(2027, 2, 21), False)
    again = judge(conn, block)
    assert again.ideas == () and dict(again.dropped_ideas) == {"repeat": 1}


def test_ideas_count_only_from_the_first_block_and_never_repeat_the_calendar(
    conn: sqlite3.Connection, fake: Fake
) -> None:
    calendar = [on("Turnfest", date(2027, 2, 20))]
    ideas = outlook_answer(
        idea("Turnfest", zieltag="2027-02-19"),
        idea("Geburtstag von Oma Erna", zieltag="2027-02-10"),
        idea(zieltag="2027-02-20"),
    )
    fake.answers = [ideas, ideas]
    assert judge(conn, Block((), False), *calendar).ideas == ()
    assert titles(judge(conn, Block((), True), *calendar).ideas) == ["Winterschuhe"]


def test_an_idea_like_a_plan_is_known_by_the_number_of_its_text(conn: sqlite3.Connection, fake: Fake) -> None:
    active(conn, plan("Radtour"))

    def same(sent: Filtered) -> dict[str, Any]:
        number = next(n for n, t in enumerate(sent.texts, 1) if "Radtour" in t)
        return outlook_answer(idea("Ausflug", zieltag="2027-02-20", gleich_wie=number))

    fake.answers = [same]
    assert dict(judge(conn, Block((), True)).dropped_ideas) == {"repeat": 1}


# ---- F22: presents in the week


def test_f22_the_one_who_gets_a_present_never_reads_its_title(
    conn: sqlite3.Connection, fake: Fake, monkeypatch: pytest.MonkeyPatch
) -> None:
    def readers() -> list[tuple[int, ...] | None]:
        found = []
        for title in ("Geschenk für Jonas", "Geschenke besorgen", "Geschenk für Mika"):
            fake.answers = ["net"]
            left = pick(conn, Event(SOON, None, title)).leftover
            assert left is not None
            found.append(left.only_for)
        return found

    assert readers() == [(), (), None]
    link(conn, "Erika Muster")  # who gives is not enough, moss has to know who gets it too
    assert readers() == [(), (), None]
    link(conn, "Erika Muster", "Jonas Muster")
    assert readers() == [(M1,), (), None]


def test_f22_a_present_as_an_idea_goes_to_the_giver_whatever_the_second_answer_says(
    conn: sqlite3.Connection, fake: Fake, monkeypatch: pytest.MonkeyPatch
) -> None:
    def surprise(sent: Filtered) -> dict[str, Any]:
        jonas = tag(sent, "Jonas Muster")
        return outlook_answer(idea("Konzertabend", zieltag="2027-02-20", geschenk_fuer=jonas))

    fake.answers = [surprise]
    judged = judge(conn, Block((), True))
    choice = thinking.choose(conn, Week((), (), ()), [judged])
    assert choice == Choice((), (Leftover("Konzertabend", date(2027, 2, 20), "whom", (), "Bald wird es kalt."),))
    link(conn, "Erika Muster", "Jonas Muster")
    (found,) = thinking.choose(conn, Week((), (), ()), [judged]).picks
    fake.answers = [answer(step(tag="2027-02-01"))]
    result = pick(conn, found)
    ((member, number),) = result.private
    assert (result.number, member) == (None, M1) and memory.entry(conn, M2, number) is None
    assert content(conn, number, M1).origin == "outlook"


def test_f22_a_whole_present_of_the_calendar_without_a_giver_is_named(conn: sqlite3.Connection, fake: Fake) -> None:
    before = dump(conn)
    fake.answers = [answer(step(tag="2027-01-20"))]
    result = pick(conn, Event(SOON, None, "Überraschung für Jonas"))
    assert (result.cause, result.leftover) == ("whom", Leftover("Überraschung für Jonas", SOON, "whom", ()))
    assert result.dropped_gifts > 0 and dump(conn) == before


# ---- F3, F28, F39: what the weekly run reads and stores


def test_f3_nothing_private_goes_into_the_week(conn: sqlite3.Connection, fake: Fake) -> None:
    active(conn, plan("Tanzkurs"), private=True)
    fake.answers = [outlook_answer(), answer(step(tag="2027-01-20"))]
    judge(conn, Block((), True))
    assert "Tanzkurs" not in fake.text and "Betreuung" in fake.text
    pick(conn, Event(SOON, None, "Turnfest"))
    assert "Tanzkurs" not in fake.text and "Betreuung" in fake.text


def test_f39_unknown_words_of_the_calendar_are_asked_once_and_no_others(conn: sqlite3.Connection, fake: Fake) -> None:
    active(conn, Fact("circumstance", "Donnerstags kommt Zwirbeline."))
    calendar = [on("Besuch von Knuffke"), on("Überraschung mit Brömsel")]
    (block,) = week(conn, *calendar).blocks
    fake.answers = ["net", outlook_answer(), outlook_answer()]
    judge(conn, block)
    assert memory.entries(conn, SHARED, "word", "proposed") == ()
    for _ in range(2):
        judge(conn, block)
        words = [e.content for e in memory.entries(conn, SHARED, "word", "proposed")]
        assert words == [Word("Knuffke")]
    assert proposals(conn) == 1


def test_with_a_damaged_memory_nothing_is_sent_and_the_cause_says_so(conn: sqlite3.Connection, fake: Fake) -> None:
    number = add(conn, plan())
    conn.execute("PRAGMA ignore_check_constraints = ON")
    conn.execute("UPDATE fact SET name = '' WHERE name = 'Oma Erna'")
    event = Event(SOON, None, "Turnfest")
    before = dump(conn)
    found = week(conn, on("Turnfest"))
    assert (found.blocks, found.cause, reasons(found.rest)) == ((), "memory", [("Turnfest", "unjudged")])
    judged = judge(conn, Block((event,), True))
    assert (judged.cause, reasons(judged.rest)) == ("memory", [("Turnfest", "unjudged")])
    order = thinking.Order("Theater mit Mika", "person", None, False)
    assert thinking.think(conn, DOOR, order, (), asked_by=M1, now=NOW) == thinking.Result("memory")
    assert thinking.refine(conn, DOOR, number, (), (), asked_by=M1, now=NOW) == thinking.Result("memory")
    assert pick(conn, event).cause == "memory" and reasons([pick(conn, event).leftover]) == [("Turnfest", "unjudged")]
    assert fake.sent == [] and dump(conn) == before


# ---- rows of the mutation sweep


def test_empty_values_say_nothing() -> None:
    assert Judged() == Judged(None, (), (), (), (), 0, (), 0, {})


def test_f25_every_plan_and_every_entry_has_its_own_number(conn: sqlite3.Connection, fake: Fake) -> None:
    for n in range(70):
        add(conn, plan(f"Plan {n}"))
    views = thinking._views(conn, NOW)
    assert len(views[SHARED]) == 70 and max(views[SHARED]) < 0
    calendar = many(70)
    fake.answers = [outlook_answer(*(idea(e.title, zieltag=e.day.isoformat()) for e in (calendar[0], calendar[64])))]
    judged = judge(conn, Block((), with_ideas=True), *calendar)
    assert judged.ideas == () and judged.dropped_ideas == {"repeat": 2}


def test_f25_a_plan_is_found_under_the_first_and_under_the_last_number(conn: sqlite3.Connection, fake: Fake) -> None:
    set_status(conn, add(conn, plan("Oper")), "rejected")

    def same(sent: Filtered) -> dict[str, Any]:
        (number,) = [n for n, t in enumerate(sent.texts, 1) if "Oper" in t]
        where.append((number, len(sent.texts)))
        return outlook_answer(idea("Etwas anderes", zieltag="2027-02-20", gleich_wie=number))

    where: list[tuple[int, int]] = []
    fake.answers = [same, same]
    assert judge(conn, Block((), with_ideas=True)).dropped_ideas == {"repeat": 1}
    conn.execute("DELETE FROM entry WHERE kind = 'fact'")
    assert judge(conn, Block((), with_ideas=True)).dropped_ideas == {"repeat": 1}
    assert where[0][0] == where[0][1] > 1 and where[1] == (1, 1)


FULL_NAMES = (("Lena Muster", "kind"), ("Paula Muster", "kind"), ("Oma Inge", "verwandte"))


def test_f25_a_birthday_is_planned_around_its_day_and_for_its_person() -> None:
    names, day = (MIKA, ERNA), date(2027, 2, 13)
    event = Event(day, None, "Geburtstag von Oma Erna")

    def planned(title: str, first: date, last: date | None = None) -> bool:
        return thinking._is_planned(event, {-1: thinking.Known(title, "Feier", first, last, "planned")}, names)

    assert planned("Feier zu Oma Ernas Geburtstag", day)
    assert planned("Feier zu Oma Ernas Geburtstag", day - timedelta(1), day + timedelta(1))
    assert planned("Feier zu Oma Ernas Geburtstag", day - timedelta(14))  # the party is rarely on the day itself
    assert not planned("Feier zu Oma Ernas Geburtstag", day - timedelta(15))
    assert not planned("Besuch bei Oma Erna", day - timedelta(1))
    assert not planned("Feier zu Mikas Geburtstag", day)
    assert not planned("Feier", day)
    # moss writes full names, and two of them may share the surname or the "Oma"
    lena, paula, inge = (Name("person", n, (), r, None) for n, r in FULL_NAMES)
    names = (MIKA, ERNA, lena, paula, inge)
    for one, other in ((lena, paula), (ERNA, inge)):
        event = Event(day, None, f"Geburtstag von {one.name}")
        assert planned(f"Geburtstag von {one.name}", day - timedelta(7))
        assert not planned(f"Geburtstag von {other.name}", day - timedelta(7))
    event = Event(day, None, "Geburtstag von Paula Muster")
    # a trip to the birthday of somebody else, or a present, is not the birthday itself
    for title in ("Paula zu Bens Geburtstag fahren", "Paula bei Bens Geburtstag abholen"):
        assert not planned(title, day) and not planned(title, day - timedelta(7))
    assert not planned("Geschenk für Paulas Geburtstag kaufen", day - timedelta(7))
    assert planned("Paulas 5. Geburtstag planen", day) and planned("Paula zum Geburtstag gratulieren", day)


def test_f22_the_title_of_an_idea_counts_also_if_claude_calls_it_no_present(conn: sqlite3.Connection) -> None:
    present = thinking.Idea("Geschenk für Erika", "Fest", "occasion", SOON, "", None, None)
    names = (ERIKA, MIKA)
    assert thinking._leftover(conn, present, "no_room", names) == Leftover("Geschenk für Erika", SOON, "no_room", ())
    assert thinking._leftover(conn, replace(present, title="Tee"), "health", names).only_for is None


@pytest.mark.usefixtures("linked")
def test_f22_an_idea_can_turn_out_to_be_a_present(conn: sqlite3.Connection, fake: Fake) -> None:
    fake.answers = [
        lambda sent: answer(step("Kette holen", "2027-02-01"), fragen=[], geschenk_fuer=tag(sent, "Erika Muster"))
    ]
    what = thinking.Idea("Ausflug", "Ausflug", "occasion", date(2027, 2, 20), "", None, None)
    result = pick(conn, what, on("Essen mit Erika"))
    assert [member for member, _ in result.private] == [M2] and result.number is None


def test_f13_a_pick_has_the_note_of_last_year_once(conn: sqlite3.Connection, fake: Fake) -> None:
    fake.answers = [answer(zieltag="2027-02-01")] * 3
    pick(conn, Event(SOON, None, "Theater"))
    assert thinking.LITTLE_KNOWN in fake.sent[-1].texts
    set_status(conn, add(conn, plan("Oper", note="Früher anfangen.")), "done")
    pick(conn, Event(SOON, None, "Oper"))
    assert thinking.MORE_KNOWN in fake.sent[-1].texts and fake.sent[-1].texts.count("Früher anfangen.") == 1
    set_status(conn, add(conn, plan("Zirkus", note="Danach zum Zahnarzt.")), "done")
    pick(conn, Event(SOON, None, "Zirkus"))
    assert thinking.LITTLE_KNOWN in fake.sent[-1].texts and not any(
        "Erledigt: Zirkus" in t for t in fake.sent[-1].texts
    )


def test_f39_a_word_of_the_calendar_is_asked_of_both_and_is_no_health(conn: sqlite3.Connection, fake: Fake) -> None:
    (block,) = week(conn, on("Treffen mit Knuffke")).blocks
    fake.answers = [verdicts(("Treffen", YES))]
    judge(conn, block)
    (word,) = memory.entries(conn, SHARED, "word", "proposed")
    assert not word.health and not word.private and word.created_by is None


@pytest.mark.usefixtures("linked")
def test_f22_an_idea_for_one_parent_that_claude_then_gives_the_other(conn: sqlite3.Connection, fake: Fake) -> None:
    """Whom it is for is not clear any more, so nobody may be told."""
    present = thinking.Idea("Ausflug", "Ausflug", "occasion", SOON, "", None, (ERIKA,))
    for name, cause in (("Jonas Muster", "whom"), ("Erika Muster", None)):
        fake.answers = [
            lambda sent, name=name: answer(step("Karten holen", "2027-02-01"), fragen=[], geschenk_fuer=tag(sent, name))
        ]
        result = pick(conn, present, on("Essen mit Erika"), on("Essen mit Jonas"))
        assert result.cause == cause and [m for m, _ in result.private] == ([M2] if cause is None else [])


@pytest.mark.usefixtures("linked")
def test_f22_a_present_stays_secret_if_claude_calls_it_none(conn: sqlite3.Connection, fake: Fake) -> None:
    present = thinking.Idea("Ausflug", "Ausflug", "occasion", SOON, "", None, (ERIKA,))
    fake.answers = [answer(step("Karten holen", "2027-02-01"), fragen=[])]
    result = pick(conn, present)
    assert result.is_secret and result.number is None and [m for m, _ in result.private] == [M2]


def test_an_event_of_a_running_plan_is_not_proposed_again(conn: sqlite3.Connection) -> None:
    """The plan of a letter of the Kita has its second day only in the title."""
    first, second = SOON, date(2027, 2, 6)
    title = "Kita-Schließtag am 1. Februar und Flohmarkt am 6. Februar"
    calendar = [
        on("Kita zu, Teamtag", first),
        on("Flohmarkt in der Kita", second),
        on("Schwimmkurs Mika", second),  # another thing on the same day
        on("Flohmarkt am Rathaus", date(2027, 2, 13)),  # another day
        on("Geburtstag Lina", second),
        on("Flohmarktfest", second),  # only a part of the word is the same
    ]
    health = on("Zahnarzt nach der Kita", first)
    everything = titles(calendar)

    def left() -> list[str]:
        return sorted(titles(week(conn, *calendar).blocks[0].events), key=everything.index)

    for member in (M1, M2):  # what only one of them can read changes nothing
        active(conn, plan(title, occasion="Brief", target_on=first), private=True, by=member)
    add(conn, plan(title, occasion="Brief", target_on=first))  # not planned yet, only proposed
    assert left() == everything
    active(conn, plan("Kindergeburtstag von Mika", target_on=second))
    assert left() == everything  # neither the name nor another birthday makes it the same
    active(conn, plan(title, occasion="Brief", target_on=first))
    assert left() == everything[2:]
    # it may be another one: both parents still hear of it, and what is about health still says so
    assert reasons(week(conn, *calendar, health).rest) == [
        (everything[0], "running"),
        (health.title, "health"),
        (everything[1], "running"),
    ]
