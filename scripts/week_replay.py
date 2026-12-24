"""A week with moss in a few seconds: every message to the two parents of the invented Muster family, with its time.

    uv run python scripts/week_replay.py [--dead-claude]

It writes into a new folder of its own, which is gone at the end, and takes no database. Nobody is asked: what Claude
would say about the calendar is made up here. With `--dead-claude` Claude cannot be reached on that Sunday.
"""

import argparse
import sqlite3
import tempfile
from collections import Counter
from collections.abc import Sequence
from datetime import date, datetime, time, timedelta
from pathlib import Path

from moss import memory
from moss.auth import add_member
from moss.channel import Outbound
from moss.lookahead import Thinking
from moss.memory import Content, Fact, Plan, Rhythm, Step, Stock
from moss.notify import Round
from moss.scheduler import TZ
from moss.store import link_person, open_store
from moss.thinking import Block, CalendarEntry, Choice, Event, Judged, Leftover, Pick, Result, Week

MONDAY = date(2027, 2, 1)
TUESDAY, WEDNESDAY, THURSDAY, FRIDAY, SUNDAY = (MONDAY + timedelta(days=n) for n in (1, 2, 3, 4, 6))
GIFT = "Geschenk für Jonas zum Hochzeitstag"  # only Anna may know of it
EVENTS = tuple(
    Event(date(2027, 3, day), None, title) for day, title in ((14, "Geburtstag von Mika"), (20, GIFT), (22, "Ausflug"))
)


def at(day: date, hour: int, minute: int = 0) -> int:
    return int(datetime.combine(day, time(hour, minute), TZ).timestamp())


def plan(title: str, day: date, *steps: Step, origin: str = "person") -> Plan:
    return Plan(title, "occasion", title, day, None, True, origin, steps)  # type: ignore[arg-type]


class Family:
    """Two parents, what they have planned, and what they do in this week."""

    def __init__(self, conn: sqlite3.Connection, *, is_dead: bool) -> None:
        self.conn, self.is_dead, self.now = conn, is_dead, at(date(2027, 1, 28), 12)
        self.sent: list[tuple[str, int, str]] = []
        self.anna, self.jonas = (add_member(conn, "cli", name, "parent").id for name in ("Anna", "Jonas"))
        for member, name in ((self.anna, "Anna"), (self.jonas, "Jonas")):
            link_person(conn, member, self.put(Fact("person", f"{name} Muster", (name,), "parent")))
        costume = Step("Kostüm in die Kita bringen", TUESDAY, True, "member", self.anna)
        self.costume = self.put(plan("Fasching", TUESDAY, costume)) + 1  # the first step has the next number
        self.note = self.put(plan("Elternabend", FRIDAY, Step("Zettel unterschreiben", FRIDAY, True, "open"))) + 1
        chain = Step("Kette abholen", THURSDAY, True, "member", self.anna)
        self.chain = self.put(plan("Geschenk für Jonas", THURSDAY, chain), self.anna, private=True) + 1
        self.put(plan("Besuch Oma Hilde", SUNDAY, Step("Kuchen backen", SUNDAY, True, "open")))
        self.put(Rhythm("Papiertonne rausstellen", date(2027, 1, 6), 1, "week", 1, time(19)))
        self.put(Stock("Katzenfutter", 1000, date(2027, 1, 31), 100, 5, 1))

    def put(self, content: Content, by: int | None = None, *, private: bool = False, is_open: bool = False) -> int:
        """Store what this parent said, or moss itself. If it stays open, it is a proposal."""
        number = memory.propose(self.conn, content, created_by=by, private=private, health=False, now=self.now)
        assert number is not None  # noqa: S101 - only a known word has none
        if not is_open:
            memory.activate(self.conn, by or self.anna, number, self.now)
        return number

    def live(self) -> None:
        """What the parents do by themselves at this time."""
        done = {at(WEDNESDAY, 20): self.costume, at(THURSDAY, 17): self.chain, at(FRIDAY, 12): self.note}
        if self.now in done:
            memory.change_step(self.conn, self.anna, done[self.now], "done", self.now)
        if self.now == at(WEDNESDAY, 12):
            tickets = Step("Karten kaufen", date(2027, 4, 1), False, "open")
            zoo = self.put(plan("Zoo", date(2027, 4, 3), tickets), self.jonas, is_open=True)
            memory.set_marker(self.conn, f"shown-{self.jonas}-{zoo}", WEDNESDAY.isoformat())  # the chat answered him

    def send(self, msg: Outbound) -> None:
        self.sent.append((msg.recipient.id, self.now, msg.text))
        head = f"{datetime.fromtimestamp(self.now, TZ):%d.%m. %H:%M} an {msg.recipient.id}"
        print(f"--- {head} ---\n{msg.text}\n")

    # What `moss.thinking` would find out with Claude.

    def outlook(self, conn: sqlite3.Connection, calendar: Sequence[CalendarEntry], now: int) -> Week:
        return Week((Block(EVENTS, with_ideas=False),), (), ())

    def judge(self, conn: sqlite3.Connection, block: Block, calendar: Sequence[CalendarEntry], now: int) -> Judged:
        if self.is_dead:
            return Judged("net", rest=tuple(map(self.left, block.events)), events=block.events)
        return Judged(prepare=block.events, events=block.events)

    def choose(self, conn: sqlite3.Connection, week: Week, judged: Sequence[Judged]) -> Choice:
        seen = {event for one in judged for event in one.events}
        rest = [left for one in judged for left in one.rest]
        rest += [self.left(event) for block in week.blocks for event in block.events if event not in seen]
        return Choice(tuple(event for one in judged for event in one.prepare), tuple(rest))

    def think_pick(self, conn: sqlite3.Connection, pick: Pick, calendar: Sequence[CalendarEntry], now: int) -> Result:
        idea = plan(pick.title, pick.day, Step("Uhrzeit klären", pick.day, False, "open"), origin="outlook")
        if pick.title == GIFT:
            return Result(private=((self.anna, self.put(idea, self.anna, private=True, is_open=True)),))
        return Result(number=self.put(idea, is_open=True))

    def left(self, event: Event) -> Leftover:
        return Leftover(event.title, event.day, "unjudged", (self.anna,) if event.title == GIFT else None)


def replay(folder: Path, *, is_dead: bool) -> list[tuple[str, int, str]]:
    """The week in a new database in this folder. The messages as (parent, time, text)."""
    conn = open_store(folder / "week.db")
    try:
        family = Family(conn, is_dead=is_dead)
        thinking = Thinking(family.outlook, family.judge, family.choose, family.think_pick)
        moss = Round(conn, "cli", None, family.send, lambda member: None, thinking)
        for day in (MONDAY + timedelta(days=n) for n in range(7)):
            for minute in range(6 * 60, 23 * 60, 5):
                family.now = at(day, *divmod(minute, 60))
                family.live()
                moss.run(family.now)
    finally:
        conn.close()
    return family.sent


def main() -> int:
    parser = argparse.ArgumentParser(prog="week_replay")
    parser.add_argument("--dead-claude", action="store_true")
    args = parser.parse_args()
    print("Eine erfundene Woche. Auch die Ideen von Claude sind erfunden, niemand wird gefragt.\n")
    with tempfile.TemporaryDirectory() as folder:  # only the owner may read it, as the store demands
        sent = replay(Path(folder), is_dead=args.dead_claude)
    each = Counter(who for who, _, _ in sent)
    print(f"{len(sent)} Nachrichten: " + ", ".join(f"{who} {n}" for who, n in sorted(each.items())))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
