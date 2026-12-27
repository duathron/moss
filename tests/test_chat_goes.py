"""Part W9-11: which parent goes to an appointment that both read. Today is Friday, 15 January 2027, 09:00."""

from collections.abc import Iterator
from pathlib import Path

import pytest
from confirm_world import M1, M2, NOW_DT, World
from llm_world import ScriptedClaude, make_engine
from memory_world import active, person
from test_agenda import at, d
from test_chat_dates import changes_nothing, told
from test_chat_load import calendar, parents, say
from test_notify import Live

from moss import chat, keep, store
from moss.brain import Reading
from moss.channel import Inbound
from moss.channels.cli import CLI_LOCAL
from moss.chat_goes import CANNOT_TEXT, EVERY_TEXT

ROWS = [
    ("01-19", None, "16:00", "Schwimmkurs Mika"),
    ("01-26", None, "16:00", "Schwimmkurs Mika"),
    ("01-25", None, "19:30", "Elternabend Kita"),
    ("01-28", None, "17:00", "Elternsprechtag Ben"),
    ("02-03", None, "17:00", "Turnen Mika"),
    ("02-04", None, "17:00", "Turnen Ben"),
    ("01-21", None, "10:00", "Zahnarzt Mika"),
    ("02-05", None, "10:00", "Infoabend Logopädie"),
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


def read_again(w: World, *rows: tuple[str, str]) -> None:
    """The calendar as it is read the next time: these appointments and no other one."""
    [link] = store.calendars(w.conn)
    found = [(d(day).isoformat(), None, "19:30", title) for day, title in rows]
    store.replace_appointments(w.conn, link, found, int(NOW_DT.timestamp()))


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
    )
    assert say(w, "ich bring mika immer zum schwimmkurs") == f"{EVERY_TEXT}Schwimmkurs Mika am 19.01. mach ich"
    which = say(w, "turnen macht jonas")
    assert which.startswith("Welcher Termin: „Turnen Mika“, „Turnen Ben“?")
    for cannot in ("ok ich nehm ben ab halb 11", "bringen und holen mach ich die drei tage allein"):
        assert say(w, cannot) == CANNOT_TEXT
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
