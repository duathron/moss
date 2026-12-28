"""Part W9-11: which parent goes to an appointment that both read. Today is Friday, 15 January 2027, 09:00."""

from collections.abc import Iterator
from datetime import datetime
from pathlib import Path

import pytest
from confirm_world import M1, M2, NOW_DT, World
from llm_world import ScriptedClaude, make_engine
from memory_world import active, person, plan, step
from test_agenda import MINE, add, at, d
from test_chat_dates import changes_nothing, told
from test_chat_load import calendar, parents, say
from test_notify import Live

from moss import chat, chat_goes, keep, memory, store
from moss.brain import Reading
from moss.channel import Inbound
from moss.channels.cli import CLI_LOCAL
from moss.chat_goes import CANNOT_TEXT, EVERY_TEXT, EXAMPLE_TEXT
from moss.memory import Goes

ROWS = [
    ("01-19", None, "16:00", "Schwimmkurs Mika"),
    ("01-26", None, "16:00", "Schwimmkurs Mika"),
    ("01-25", None, "19:30", "Elternabend Kita"),
    ("01-28", None, "17:00", "Elternsprechtag Ben"),
    ("02-03", None, "17:00", "Turnen Mika"),
    ("02-04", None, "17:00", "Turnen Ben"),
    ("01-21", None, "10:00", "Zahnarzt Mika"),
    ("02-05", None, "10:00", "Infoabend Logopädie"),
    ("02-08", None, "09:00", "Waschmaschine Lieferung"),
]
ASKS = "Soll ich das eintragen? Ihr lest es dann beide. Antworte ja oder nein."
BACK = "Stimmt das nicht? Schreib: zurück"
EVENING = "zum elternabend geh ich, jonas bleibt bei den kindern"


@pytest.fixture
def live(tmp_path: Path) -> Iterator[Live]:
    world = World(tmp_path)
    parents(world)
    for name in ("Mika", "Ben"):
        active(world.conn, person(name, nicknames=()))
    calendar(world, *ROWS)
    yield Live(world)
    world.close()


def entered(w: World) -> list[tuple[str, str, str, int | None, int]]:
    return [
        (f"{one.day:%m-%d}", one.how, one.who, one.member_id, one.stays)
        for one in keep.goes(w.conn, M1)
        if one.who != "nobody"
    ]


def shared_calendar(w: World) -> int:
    [number] = [one.id for one in store.calendars(w.conn) if one.member_id is None]
    return number


def read_again(w: World, *rows: tuple[str, str], when: datetime = NOW_DT) -> None:
    """The calendar as it is read the next time: these appointments and no other one."""
    [link] = [one for one in store.calendars(w.conn) if one.member_id is None]
    found = [(d(day).isoformat(), None, "19:30", title) for day, title in rows]
    store.replace_appointments(w.conn, link, found, int(when.timestamp()))


def test_a_parent_says_who_goes_and_the_other_reads_it_once(live: Live) -> None:
    w = live.w
    place = "„Elternabend Kita“, Mo 25.01., 19:30 Uhr"
    assert say(w, "wer geht zum elternabend?") == (
        f"{place}: noch niemand eingetragen.\nEintragen: Elternabend Kita am 25.01. mach ich"
    )
    assert say(w, EVENING) == f"{place}: du gehst hin, Jonas bleibt bei den Kindern.\n{ASKS}"
    assert not entered(w)
    assert say(w, "ja") == (
        "Eingetragen: „Elternabend Kita“, Mo 25.01.: du gehst hin, Jonas bleibt bei den Kindern.\n"
        f"Jonas liest es im nächsten Briefing.\n{BACK}"
    )
    assert say(w, "wer geht zum elternabend", member=M2) == (
        f"{place}: Anna geht hin, du bleibst bei den Kindern, sagt Anna."
    )
    news = "Anna hat eingetragen: „Elternabend Kita“, Mo 25.01.: Anna geht hin, du bleibst bei den Kindern. "
    news += "Passt das nicht, schreib: Vergiss Termin Elternabend Kita am 25.01.2027"
    assert news in told(live, M2, "01-16 07:30")
    assert "hat eingetragen" not in told(live, M2, "01-17 07:30")
    assert "Anna geht hin, du bleibst bei den Kindern" in told(live, M2, "01-25 07:30")
    # a proposal about the other one, and the sentence that undoes it, as moss names it
    say(w, "zum elternsprechtag geht jonas", member=M1)
    say(w, "ja")
    morning = told(live, M2, "01-26 07:30")
    assert "„Elternsprechtag Ben“, Do 28.01.: du gehst hin. Passt das nicht, schreib: " in morning
    no = morning.split("schreib: ")[1].splitlines()[0]
    assert say(w, no, member=M2, when=at("01-26 08:00")) == (
        "Geändert: „Elternsprechtag Ben“, Do 28.01., 17:00 Uhr: noch niemand eingetragen.\n"
        f"Anna liest es im nächsten Briefing.\n{BACK}"
    )
    assert "„Elternsprechtag Ben“, Do 28.01.: Niemand ist mehr eingetragen, sagt Jonas." in told(
        live, M1, "01-27 07:30"
    )


def test_the_sentences_and_what_looks_like_them(live: Live) -> None:
    w = live.w
    for text, kept in (
        ("ok, ich bring mika zum schwimmkurs", ("01-19", "bring", "one", M1, 0)),
        ("schwimmen macht jonas", ("01-19", "do", "one", M2, 0)),
        ("jonas bringt mika am 26.1. zum schwimmen", ("01-26", "bring", "one", M2, 0)),
        ("Zum Elternsprechtag gehen wir beide", ("01-28", "go", "both", None, 0)),
        ("Jonas geht zum Elternabend und ich bleib daheim", ("01-25", "go", "one", M2, 2)),
        ("ich geh mit jonas zum elternabend", ("01-25", "go", "both", None, 0)),
        ("Elternabend Kita am 25.01. mach ich", ("01-25", "do", "one", M1, 0)),
    ):
        assert say(w, text).endswith(ASKS), text
        say(w, "ja")
        assert kept in entered(w), text
    kept = entered(w)
    changes_nothing(
        w,
        *("ich geh dann mal", "jonas geht es besser", "wer geht mit?", "ich gehe zum arzt", "ich geh in die kita"),
        *("geht jonas zum elternabend?", "vielleicht geh ich zum elternabend", "der elternabend geht bis 21 uhr"),
        *("jonas sagt er geht zum elternabend", "ich bringe die badehose zum schwimmkurs", "ich nehm das auto"),
        *("ich geh mit mika zum zahnarzt", "wer geht mit mika zum zahnarzt?", "zum infoabend geh ich"),
        *("fahr ich zum elternabend", "waschen macht jonas"),
    )
    assert say(w, "ich bring mika immer zum schwimmkurs") == (
        f"{EVERY_TEXT}{EXAMPLE_TEXT}Schwimmkurs Mika am 19.01. mach ich"
    )
    assert say(w, "morgen geh ich zum elternabend").startswith("Am Sa 16.01. steht „Elternabend Kita“ nicht")
    which = say(w, "turnen macht jonas")
    assert which.startswith("Welcher Termin: „Turnen Mika“, „Turnen Ben“?")
    for cannot in ("ok ich nehm ben ab halb 11", "bringen und holen mach ich die drei tage allein"):
        assert say(w, cannot) == CANNOT_TEXT
    for day in ("21.01.", "22.01."):  # health: moss names nothing of it
        assert "Zahnarzt" not in say(w, f"Zahnarzt Mika am {day} mach ich"), day
    assert entered(w) == kept
    say(w, which.split("Beispiel: ")[1])  # the example can be sent as it stands
    say(w, "ja")
    assert entered(w) == [*kept, ("02-03", "do", "one", M2, 0)]


def test_it_follows_the_appointment_and_goes_with_it(live: Live) -> None:
    w = live.w
    for text in (EVENING, "ich bring mika zum schwimmkurs", "zum elternsprechtag gehen wir beide"):
        say(w, text)
        say(w, "ja")
    # a week was called off, and the calendar shows one more at its end: that is no moved appointment
    swimming = [("01-26", "Schwimmkurs Mika"), ("05-25", "Schwimmkurs Mika")]
    read_again(w, ("02-01", "Elternabend Kita"), ("01-27", "Elternsprechtag Ben"), *swimming)
    assert [day for day, *_ in entered(w)] == ["01-27", "02-01"]
    assert "du gehst hin, Jonas bleibt bei den Kindern, ausgemacht für Mo 25.01." in say(w, "wer geht zum elternabend?")
    read_again(w, ("02-08", "Elternabend Kita"), ("02-09", "Elternabend Kita"))
    assert not w.conn.execute("SELECT * FROM who_goes").fetchall()  # nobody knows which of the two it is


def test_a_newer_sentence_counts_and_back_brings_the_older(live: Live) -> None:
    w = live.w
    say(w, EVENING)
    say(w, "ja")
    first = entered(w)
    told(live, M2, "01-16 07:30")
    when = at("01-16 08:00")
    was = "Bisher steht da: Anna geht hin, du bleibst bei den Kindern, sagt Anna."
    assert was in say(w, "zum elternabend geh ich", member=M2, when=when)
    say(w, "ja", member=M2, when=when)
    assert entered(w) == [("01-25", "go", "one", M2, 0)]
    assert "inzwischen geändert" in say(w, "zurück", when=when)  # Anna cannot take back what Jonas has said
    assert "gilt wieder, was vorher da war" in say(w, "zurück", member=M2, when=when)
    assert entered(w) == first
    assert "eingetragen" not in told(live, M1, "01-17 07:30")  # she has never read what he took back
    when = at("01-17 08:00")
    say(w, "zum elternsprechtag geht jonas", when=when)
    say(w, "ja", when=when)
    assert "„Elternsprechtag Ben“, Do 28.01.: du gehst hin" in told(live, M2, "01-18 07:30")
    say(w, "zurück", when=at("01-18 08:00"))
    assert entered(w) == first
    assert "„Elternsprechtag Ben“, Do 28.01.: Niemand ist mehr eingetragen" in told(live, M2, "01-19 07:30")


def test_nothing_for_claude_and_nothing_of_a_calendar_of_ones_own(live: Live) -> None:
    w = live.w
    calendar(w, ("01-27", None, "18:00", "Yogaabend"), member=M2)
    changes_nothing(w, "zum yogaabend geh ich", "wer geht zum yogaabend?")
    changes_nothing(w, "zum yogaabend geh ich", member=M2)
    claude = ScriptedClaude(*[Reading("unklar", None, None)] * 9)
    engine = make_engine(claude, wall_start=NOW_DT).engine
    texts = [EVENING, "ja", "wer geht zum elternabend?", "Elternabend mach ich nicht", "ich nehm ben ab halb 11"]
    for text in [*texts, "ich bring mika jeden dienstag zum schwimmkurs", "zurück"]:
        chat.respond(w.conn, M1, Inbound(CLI_LOCAL, text), NOW_DT, engine=engine)
        assert claude.reads == 0, text
    chat.respond(w.conn, M1, Inbound(CLI_LOCAL, "ich würde zum elternabend gehen"), NOW_DT, engine=engine)
    assert claude.reads  # this one has to go out, so the count can turn red


def do(w: World, *texts: str) -> None:
    for text in texts:
        assert say(w, text).endswith(ASKS), text
        say(w, "ja")


def offers(text: str) -> list[str]:
    """Every sentence in this text that a parent is to send."""
    marks = ("schreib: ", "Beispiel: ", "Eintragen: ")
    return [line.split(mark, 1)[1] for line in text.splitlines() for mark in marks if mark in line]


@pytest.mark.parametrize(
    "title",
    ["Elternabend Kita", "Kita", "Mika", "Kinder machen Theater", "Turnen am Montag", "Wer macht mit? Basteln", "⭐"],
)
def test_every_sentence_that_moss_names_works_as_it_stands(live: Live, title: str) -> None:
    """Beside a plan with a step that has the words of the title: what was offered must not move that step."""
    w = live.w
    read_again(w, ("02-08", title), ("02-15", title))
    steps = tuple(step(f"{title} {what}", due_on=d("02-01"), **MINE) for what in ("vorbereiten", "bezahlen"))
    number = add(w, plan(title, target_on=d("02-20"), steps=steps), yes=at("01-15 08:00"))
    day, now = d("02-08"), int(NOW_DT.timestamp())
    before = [one.due_on for one in memory.entry(w.conn, M1, number).content.steps]
    sent = 0
    for who, member, stays, left in (
        ("one", M2, 0, []),
        ("both", None, 0, [("02-08", "go", "one", M1, 0)]),
        ("one", M1, 0, None),
        ("one", M1, 1, []),
        ("nobody", None, 0, None),
    ):
        assert keep.set_goes(w.conn, M1, Goes(title, day, day, "go", who, member, stays), now)
        w.conn.execute("UPDATE who_goes SET for_member = ?", (M2,))
        part = chat_goes.daily(w.conn, M2, NOW_DT.date(), now)
        assert part is not None
        for text in offers("\n".join(line.text for line in part.lines)):
            sent += 1
            reply = say(w, text, member=M2)
            if left is None:
                assert reply.endswith(ASKS), text
                say(w, "nein", member=M2)
            else:
                assert reply.startswith(("Geändert", "Eingetragen", "Vergessen")) and entered(w) == left, text
        w.conn.execute("DELETE FROM who_goes")
    # what moss names in an answer: who is asked for, and one of two days
    found = chat_goes._dates(w.conn, M1, now)
    dates = [one for one in found if one.title == title]
    for end in ("mach ich", "macht Jonas", "machen wir beide"):
        for text in offers(chat_goes._which(w.conn, M1, dates, end, now)):
            sent += 1
            assert say(w, text).endswith(ASKS), text
            say(w, "nein")
    assert [one.due_on for one in memory.entry(w.conn, M1, number).content.steps] == before
    assert sent == {"⭐": 0, "Kinder machen Theater": 7, "Wer macht mit? Basteln": 7}.get(title, 8)


def test_not_asks_first_and_never_guesses(live: Live) -> None:
    w = live.w
    do(
        w,
        "zum elternabend geh ich",
        "zum elternsprechtag gehen wir beide",
        "turnen mika mach ich",
        "turnen ben mach ich",
    )
    do(w, "ich bring mika zum schwimmkurs")
    kept = entered(w)
    for text in (
        *(
            "zum elternabend geh ich nicht allein",
            "ich geh nicht gerne zum elternabend",
            "geh ich nicht zum elternabend",
        ),
        *("zum elternabend geh ich nicht um 19:30", "ich geh nicht mit jonas zum elternabend"),
        *("zum elternsprechtag gehen wir nicht beide", "ich bring mika nicht immer zum schwimmkurs"),
        "ich bring mika nicht jeden dienstag zum schwimmkurs",
    ):
        assert "Bei mir steht" not in say(w, text) and entered(w) == kept, text
        say(w, "nein")
    which = say(w, "turnen mach ich nicht")
    assert which.startswith("Welcher Termin: „Turnen Mika“, „Turnen Ben“?") and entered(w) == kept
    say(w, *offers(which))  # and this one counts at once
    assert entered(w) == [one for one in kept if one[0] != "02-03"]
    assert say(w, "zum elternsprechtag geh ich nicht") == (
        "Bei mir steht: „Elternsprechtag Ben“, Do 28.01., 17:00 Uhr: ihr geht beide hin.\n"
        "Soll ich das wegnehmen? Dann steht da: Jonas geht hin. Antworte ja oder nein."
    )
    assert ("01-28", "go", "both", None, 0) in entered(w)
    say(w, "ja")
    assert ("01-28", "go", "one", M2, 0) in entered(w)


def test_a_date_that_a_parent_has_moved_counts_on_its_new_day(live: Live) -> None:
    w = live.w
    say(w, "elternabend fällt aus")
    assert "\nBei mir steht aber: fällt aus, hast du gesagt.\n" in say(w, "zum elternabend geh ich")
    say(w, "elternsprechtag ist verlegt auf den 2.2.")
    do(w, "zum elternsprechtag geht jonas")
    news = "„Elternsprechtag Ben“, Do 28.01. (jetzt Di 02.02.): du gehst hin."
    assert news in told(live, M2, "01-16 07:30")
    for day, left in (("01-29", 1), ("02-02", 1), ("02-03", 0)):
        read_again(w, ("01-28", "Elternsprechtag Ben"), ("02-10", "Sommerfest"), when=at(f"{day} 06:00"))
        assert len(entered(w)) == left, day
        if left:
            assert "Jonas geht hin" in say(w, "wer geht zum elternsprechtag?", when=at(f"{day} 08:00"))
    # the calendar has moved another one, before the other parent has read who goes
    when = at("02-03 08:00")
    say(w, "zum sommerfest geht jonas", when=when)
    say(w, "ja", when=when)
    read_again(w, ("02-17", "Sommerfest"), when=when)
    assert "Mi 17.02.: du gehst hin, ausgemacht für Mi 10.02. Passt" in told(live, M2, "02-04 07:30")


def test_only_what_both_read_keeps_who_goes(live: Live) -> None:
    w = live.w
    title = "Elternabend Kita"
    hers = (("01-25", title), ("02-01", title), ("01-27", "Yogaabend"))
    calendar(w, *((day, None, "19:30", name) for day, name in hers), member=M1)
    alone = Goes("Yogaabend", d("01-27"), d("01-27"), "go", "one", M1, 1)
    assert not keep.set_goes(w.conn, M1, alone, int(NOW_DT.timestamp()))
    do(w, "zum elternabend geht jonas")
    read_again(w, ("02-01", title))
    assert [one[0] for one in entered(w)] == ["02-01"]  # not held by her own copy on the old day
    w.conn.execute("UPDATE who_goes SET day = ?", (d("01-25").isoformat(),))
    assert not keep.goes(w.conn, M2)  # on that day only she reads it, and that holds nothing
    read_again(w)
    assert not w.conn.execute("SELECT * FROM who_goes").fetchall()
    read_again(w, ("02-01", title), ("02-10", "Sommerfest"))
    do(w, "zum elternabend geht jonas")
    do(w, "zum sommerfest geht jonas")
    ids = [one for (one,) in w.conn.execute("SELECT id FROM who_goes ORDER BY id")]
    keep.goes_told(w.conn, M2, ids[:1])
    unread = "SELECT id FROM who_goes WHERE for_member = ?"
    assert w.conn.execute(unread, (M2,)).fetchall() == [(ids[1],)] and len(ids) == 2  # he has read only the first
    [own, shared] = sorted((one.id for one in store.calendars(w.conn)), key=lambda n: n == shared_calendar(w))
    w.conn.execute("UPDATE who_goes SET title = 'Yogaabend', day = ? WHERE id = ?", (d("01-27").isoformat(), ids[1]))
    store.forget_calendar(w.conn, own)
    assert w.conn.execute("SELECT id FROM who_goes").fetchall() == [(ids[0],)]  # the other one is still read by both
    store.forget_calendar(w.conn, shared)
    assert not w.conn.execute("SELECT * FROM who_goes").fetchall()


def test_an_offered_sentence_with_a_day_that_no_longer_holds_changes_nothing(live: Live) -> None:
    w = live.w
    do(w, "zum elternabend geht jonas")
    steps = (step("Elternabend vorbereiten", due_on=d("01-22"), **MINE),)
    number = add(w, plan("Turnfest", target_on=d("02-20"), steps=steps), yes=at("01-15 08:00"))
    [no] = offers(told(live, M2, "01-16 07:30"))
    read_again(w, ("02-01", "Elternabend Kita"))
    kept = entered(w)
    for text in (no, "Elternabend Kita am 26.01. mach ich"):
        reply = say(w, text, member=M2, when=at("01-16 08:00"))
        assert "Der nächste Termin ist am Mo 01.02. Es hat sich nichts geändert." in reply, text
    [one] = memory.entry(w.conn, M1, number).content.steps
    assert (one.due_on, one.member_id) == (d("01-22"), M1) and entered(w) == kept
    # a reminder or a step with exactly these words is meant, on any day that is not the one of the appointment
    text = "Elternabend Kita am 26.01. mach ich"
    remind = "INSERT INTO reminder (id, member_id, text, due_at) VALUES (77, ?, 'Elternabend Kita', ?)"
    w.conn.execute(remind, (M2, int(at("01-22 18:00").timestamp())))
    assert "nicht im Kalender" in say(w, text, when=at("01-16 08:00"))  # his is nothing to her
    assert "Ich erinnere dich am Di 26.01." in say(w, text, member=M2, when=at("01-16 08:00"))
    steps = (step("Elternabend Kita", due_on=d("01-22"), **MINE),)
    number = add(w, plan("Turnfest", target_on=d("02-20"), steps=steps), yes=at("01-15 08:00"))
    assert "Der nächste Termin ist am Mo 01.02." in say(w, no, member=M2, when=at("01-16 08:00"))  # not with "nicht"
    [one] = memory.entry(w.conn, M1, number).content.steps
    assert (one.due_on, one.member_id) == (d("01-22"), M1)
    say(w, text, when=at("01-16 08:00"))
    assert memory.entry(w.conn, M1, number).content.steps[0].due_on == d("01-26")


@pytest.mark.parametrize(
    ("before", "asks"),
    [("zum elternabend geh ich", "elternabend mach ich nicht"), (None, EVENING)],
    ids=["take away", "enter"],
)
def test_a_waiting_yes_does_not_touch_what_the_other_has_said_since(live: Live, before: str | None, asks: str) -> None:
    w = live.w
    do(w, *filter(None, [before]))
    assert "Soll ich das" in say(w, asks)
    say(w, "zum elternabend geh ich", member=M2)
    say(w, "ja", member=M2)
    reply = say(w, "ja")
    assert reply.startswith("Bei mir steht jetzt: „Elternabend Kita“, Mo 25.01.: Jonas geht hin.\nNicht angefasst")
    assert entered(w) == [("01-25", "go", "one", M2, 0)]
