"""An invented household for the release of the second look at a message ("zuordnen").

What Claude reads there is made from the store by many rules: what is private or about health, whose day is hidden, who
has a present, what moss has named last. No list of files says when one of them changes, the finished request does. So
a release for the second look is bound to the requests for this household, and the measurement
(`scripts/assign_case.py`) asks about the same one.

Family Muster is made up. Everything lies in memory, no file is read or written, and nothing is sent.
"""

import hashlib
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Final

from moss import auth, brain, chat_match, confirm, keep, memory, privacy, receipt, scheduler, store
from moss.memory import Content, Fact, Plan, Rhythm, Step, Stock
from moss.scheduler import TZ

NOW: Final = datetime(2027, 2, 2, 20, 15, tzinfo=TZ)  # a Tuesday
MESSAGE: Final = "das Picknick für Mika sitzt und Katzenfuter ist da"  # a name, a hidden word and a slip of the pen


@dataclass(frozen=True)
class Household:
    conn: sqlite3.Connection
    writer: int
    other: int

    @property
    def now(self) -> int:
        return int(NOW.timestamp())


def _on(month: int, day: int) -> date:
    return date(2027, month, day)


@contextmanager
def household() -> Iterator[Household]:
    """The store of family Muster on a Tuesday evening, for as long as the block runs."""
    home = _filled()
    try:
        yield home
    finally:
        home.conn.close()


def _filled() -> Household:
    """It takes no store: it says yes to its own proposals, and that must never happen in the store of the family."""
    conn = sqlite3.connect(":memory:", autocommit=True)
    conn.execute("PRAGMA foreign_keys=ON")
    store.migrate(conn)
    anna, jonas = (auth.add_member(conn, "cli", name, "parent").id for name in ("anna", "jonas"))
    then = int(datetime(2027, 1, 20, 12, 0, tzinfo=TZ).timestamp())
    now = int(NOW.timestamp())

    def put(content: Content, *, private: bool = False, health: bool = False, person_of: int | None = None) -> int:
        number = memory.propose(conn, content, created_by=anna, private=private, health=health, now=then)
        if number is None:
            raise RuntimeError("the household is not complete")
        if person_of is not None and not store.link_person(conn, person_of, number):
            raise RuntimeError("the household is not complete")
        memory.set_marker(conn, f"shown-{anna}-{number}", "2027-01-20")  # only what was read gets a yes
        if confirm.answer(conn, anna, f"ja {number}", then).outcome != "activated":
            raise RuntimeError("the household is not complete")
        return number

    def plan(title: str, on: date, *steps: Step, end: date | None = None, private: bool = False) -> int:
        return put(Plan(title, "occasion", title.split()[0], on, end, True, "person", steps), private=private)

    def remind(member: int, text: str, month: int, day: int, hour: int) -> int:
        return scheduler.add_reminder(conn, member, text, datetime(2027, month, day, hour, 0, tzinfo=TZ))

    for member, name in ((anna, "Anna"), (jonas, "Jonas")):
        put(Fact("person", f"{name} Muster", (name,), "parent"), person_of=member)
    put(Fact("person", "Mika Muster", ("Mika",), "child", date(2021, 3, 14)))
    put(Fact("person", "Ben Muster", ("Ben",), "child", date(2023, 5, 4)))
    put(Fact("person", "Oma Hilde", ("Hilde",), "relative"))
    # what the sentences of the measurement are about
    plan(
        "Fasching in der Kita",
        _on(2, 5),
        Step("Kostüm für Mika besorgen", _on(2, 3), False, "member", anna),
        Step("Kuchen für das Buffet backen", _on(2, 4), False, "open"),
    )
    plan(
        "Kindergeburtstag Mika",
        _on(3, 13),
        Step("Turnhalle anfragen", _on(2, 8), False, "member", jonas),
        Step("Einladungen verteilen", _on(2, 20), False, "member", anna),
        Step("Kuchen bestellen", _on(3, 8), False, "open"),
    )
    put(Stock("Katzenfutter", 2000, _on(1, 20), 100, 3, 3))
    put(Rhythm("Papiertonne rausstellen", _on(1, 6), 2, "week", 1, time(19)))
    shoes = remind(anna, "Schuhe für Mika kaufen", 2, 2, 17)
    receipt.arrived(conn, shoes, int(datetime(2027, 2, 2, 17, 0, tzinfo=TZ).timestamp()))
    remind(anna, "Elternbeitrag überweisen", 2, 4, 9)
    remind(anna, "Handschuhe für Ben kaufen", 2, 4, 10)
    remind(jonas, "Auto zum TÜV bringen", 2, 3, 8)
    # one thing for each rule of the list
    plan("Ausflug in die Bücherei", _on(2, 10), Step("Bücher zurückgeben", _on(2, 1), False, "both"))
    plan("Urlaub am Meer", _on(6, 20), Step("Reisepass beantragen", _on(2, 25), False, "open"))
    plan("Besuch bei Oma", _on(3, 27), Step("Geschenk für Oma kaufen", _on(3, 22), False, "member", jonas))
    plan("Überraschung", _on(4, 24), Step("Konzertkarten kaufen", _on(3, 1), False, "open"), private=True)
    put(  # no word of health in it: only the mark keeps it out of the list
        Plan("Dienstag", "occasion", "Dienstag", _on(4, 12), None, True, "person", (_open("Mappe suchen", 4, 5),)),
        health=True,
    )
    plan("Fest für 5-jährige", _on(5, 8), _open("Tischdecke waschen", 5, 3))
    remind(anna, "Kerzen kaufen, Mika wird sechs", 3, 25, 9)
    plan("Geburtstag von Hilde", _on(3, 19), _open("Blumen bestellen", 3, 15), end=_on(3, 20))
    remind(anna, "Zeitung abbestellen", 3, 20, 9)  # on the second day of a birthday
    remind(anna, "Fotos abholen", 3, 26, 9)  # on a birthday that stands only in the calendar
    store.allow_calendar(conn, 1, "calendar-1", None)
    [calendar] = store.calendars(conn)
    store.replace_appointments(conn, calendar, [("2027-03-26", None, None, "Ida wird sieben")], then)
    trip = plan("Ausflug an den See", _on(4, 9), _open("Picknick planen", 4, 8))
    memory.mark_plan(conn, anna, trip, {}, _hiding("Picknick"))
    [waiting] = [
        step.id
        for entry in memory.entries(conn, anna, "plan", "active")
        if isinstance(entry.content, Plan)
        for step in entry.content.steps
        if step.text == "Reisepass beantragen"
    ]
    if waiting is None or not keep.set_wait(conn, anna, waiting, NOW.date() + timedelta(days=10), "Amt", now):
        raise RuntimeError("the household is not complete")
    return Household(conn, anna, jonas)


def _open(text: str, month: int, day: int) -> Step:
    return Step(text, _on(month, day), False, "open")


def _hiding(word: str) -> privacy.Filtered:
    """A request in which this word was the name of an animal."""
    pet = privacy.Name("Tier", word, (), "", None)
    piece = privacy.Piece(text=f"{word} planen", private=False, health=False, creator=0)
    sent = privacy.outgoing(
        "vorbereiten", [piece], names=(pet,), plain_words=(), asked_by=None, today=NOW.date(), birthday=None
    )
    if isinstance(sent, privacy.NotSent):
        raise RuntimeError("a probe was held back")
    return sent


def request_hash() -> str:
    """SHA-256 over the finished requests of both parents for `MESSAGE` and this household. Nothing is sent."""
    digest = hashlib.sha256()
    with household() as home:
        for member in (home.writer, home.other):
            _, (names, _), listed, hidden = chat_match.for_claude(home.conn, member, home.now)
            body = brain.match_bytes(MESSAGE, listed, hidden, names, NOW.date())
            digest.update(str(len(body)).encode("ascii") + b"\0" + body)
    return digest.hexdigest()
