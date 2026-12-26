"""The outlook of the week, one step at a time (part V10): which dates of the next eight weeks need work, and a plan for
three of them. Between the steps reminders go out and messages are answered.

It gets the four functions of `thinking` with the access to Claude already bound, and never the access itself. What
Claude proposes is stored as a proposal by `thinking`; what was judged lives only here. After a restart the titles come
from the calendar again, without a call, and the briefing says that not everything was thought through.
"""

import logging
import sqlite3
from collections.abc import Callable, Iterable, Sequence
from dataclasses import replace
from datetime import date
from typing import Final, NamedTuple

from moss import briefing
from moss.briefing import Gap
from moss.store import NO_TITLE
from moss.thinking import (
    AHEAD,
    HALF_YEAR,
    Block,
    CalendarEntry,
    Cause,
    Choice,
    Connection,
    Event,
    Judged,
    Leftover,
    Pick,
    Point,
    Result,
)
from moss.thinking import Week as Found

log = logging.getLogger(__name__)

MAX_FAILURES: Final = 2  # in a row, then no more calls this week
# Causes that are no failure of Claude: there is a plan already, or a present has nobody it may be shown to.
_NO_FAILURE: Final = (None, "nothing", "over", "health", "whom")
_GAPS: Final[dict[Cause, Gap]] = {"off": "off", "budget": "quota", "net": "down", "timeout": "down"}

Calendar = Sequence[CalendarEntry]


class Thinking(NamedTuple):
    """`thinking.outlook`, `judge`, `choose`, `think_pick` and `far_view`; what asks Claude has no `door` here."""

    outlook: Callable[[sqlite3.Connection, Calendar, int], Found]
    judge: Callable[[sqlite3.Connection, Block, Calendar, int], Judged]
    choose: Callable[[sqlite3.Connection, Found, Sequence[Judged]], Choice]
    think_pick: Callable[[sqlite3.Connection, Pick, Calendar, int], Result]
    is_on: bool = True  # without access to Claude nothing was missed, it was never asked for
    far_view: Callable[[sqlite3.Connection, Calendar, int], Sequence[Point] | Cause] = lambda conn, calendar, now: ()


def _calendar(conn: sqlite3.Connection, today: date) -> tuple[CalendarEntry, ...]:
    """Only what both parents know of: what one of them has alone never goes to Claude. Nor does an appointment without
    a title: it can be a private one whose mark Google has not sent."""
    found = briefing.shared_appointments(conn, today - HALF_YEAR, today + AHEAD)
    return tuple(CalendarEntry(one.day, one.last_day, one.title) for one in found if one.title != NO_TITLE)


shared_calendar: Final = _calendar  # for the far view: it gets the calendar only from here


class Lookahead:
    """The outlook of one week. `step` makes at most one call; `result` ends it, whatever is still open."""

    def __init__(self, thinking: Thinking, day: date) -> None:
        self.day = day
        self.is_over = False
        self._thinking = thinking
        self._found: Found | None = None
        self._calendar: Calendar = ()
        self._blocks: list[Block] = []
        self._judged: list[Judged] = []
        self._picks: list[Pick] | None = None  # None: not chosen yet
        self._rest: list[Leftover] = []
        self._connections: list[Connection] = []
        self._not_thought: list[Pick] = []
        self._in_a_row = 0
        self._has_worked = False  # one call at least
        self._is_missing = False  # something was not judged or not thought through
        self._cause: Cause | None = None  # of the last failure

    def begin(self, conn: sqlite3.Connection, now: int) -> None:
        """Only looks into the calendar and the memory; nothing is sent."""
        self._calendar = _calendar(conn, self.day)
        self._found = self._thinking.outlook(conn, self._calendar, now)
        self._blocks = list(self._found.blocks)
        self._is_missing = self._found.cause is not None

    def _look_again(self, conn: sqlite3.Connection) -> None:
        """The calendar may have changed since the last step. What is no longer shared goes from everything still open.

        What is new waits for next week. An idea goes too, whatever it says: it may carry a title that is gone.
        """
        before, self._calendar = self._calendar, _calendar(conn, self.day)
        gone = set(before) - set(self._calendar)
        if self._found is None or not any((one.last_day or one.day) >= self.day for one in gone):
            return
        shared = {(one.title.casefold(), one.day) for one in self._calendar}
        shared |= {(one.title.casefold(), one.day) for one in self._found.birthdays}  # moss knows them by itself

        def kept[T: (Event, Leftover)](some: Iterable[T]) -> tuple[T, ...]:
            return tuple(one for one in some if (one.title.casefold(), one.day) in shared)

        def blocks(some: Iterable[Block]) -> tuple[Block, ...]:
            left = (replace(block, events=kept(block.events)) for block in some)
            return tuple(block for block in left if block.events or block.with_ideas)

        self._found = replace(self._found, blocks=blocks(self._found.blocks), rest=kept(self._found.rest))
        self._blocks = list(blocks(self._blocks))
        self._judged = [replace(j, prepare=kept(j.prepare), ideas=(), rest=kept(j.rest)) for j in self._judged]
        if self._picks is not None:
            self._picks = list(kept(pick for pick in self._picks if isinstance(pick, Event)))
        self._not_thought = list(kept(pick for pick in self._not_thought if isinstance(pick, Event)))
        self._rest = list(kept(self._rest))
        self._connections = []  # like an idea

    def step(self, conn: sqlite3.Connection, now: int) -> None:
        self._look_again(conn)
        if self._blocks:
            self._judge(conn, now)
        elif self._picks:
            self._think(conn, now)
        if self._in_a_row >= MAX_FAILURES:
            self._end(conn)
        elif not self._blocks:
            if self._picks is None:
                self._choose(conn)
            if not self._picks:
                self._end(conn)

    def result(self, conn: sqlite3.Connection) -> tuple[tuple[Leftover, ...], Gap | None, tuple[Connection, ...]]:
        """The titles without a plan, why something is missing, and what belongs together. Each title says who may read
        it."""
        self._look_again(conn)
        if not self.is_over:
            self._end(conn)
        if not self._is_missing:
            return tuple(self._rest), None, tuple(self._connections)
        if not self._thinking.is_on:
            return tuple(self._rest), "off", tuple(self._connections)
        gap: Gap = "incomplete"
        if self._cause is not None and not self._has_worked:
            gap = _GAPS.get(self._cause, "incomplete")
        return tuple(self._rest), gap, tuple(self._connections)

    def _count(self, cause: Cause | None) -> bool:
        """Has this call failed?"""
        if cause in _NO_FAILURE:
            self._in_a_row, self._has_worked = 0, True
            return False
        self._in_a_row, self._cause = self._in_a_row + 1, cause
        return True

    def _judge(self, conn: sqlite3.Connection, now: int) -> None:
        block = self._blocks.pop(0)
        try:
            judged = self._thinking.judge(conn, block, self._calendar, now)
        except Exception as exc:  # `choose` names the entries of a block that no result is about
            log.warning("outlook, judging failed: %s", type(exc).__name__)
            self._count("answer")
            self._is_missing = True
            return
        failed = self._count(judged.cause)
        if judged.halves:
            self._blocks[:0] = judged.halves
            return
        self._judged.append(judged)
        self._is_missing |= failed

    def _think(self, conn: sqlite3.Connection, now: int) -> None:
        assert self._picks  # noqa: S101 - the caller has looked
        pick = self._picks.pop(0)
        try:
            result = self._thinking.think_pick(conn, pick, self._calendar, now)
        except Exception as exc:
            log.warning("outlook, thinking failed: %s", type(exc).__name__)
            self._count("answer")
            self._is_missing = True
            self._not_thought.append(pick)
            return
        self._is_missing |= self._count(result.cause)
        if result.leftover is not None:
            self._rest.append(result.leftover)

    def _choose(self, conn: sqlite3.Connection) -> None:
        assert self._found is not None  # noqa: S101 - there is no step before `begin`
        choice = self._thinking.choose(conn, self._found, self._judged)
        self._picks = list(choice.picks)
        self._rest += choice.rest

    def _end(self, conn: sqlite3.Connection) -> None:
        """What is open now gets no plan. Its dates are named; an idea of Claude nobody has seen is only missing."""
        self.is_over = True
        if self._found is None:
            self._is_missing = True
            return
        self._is_missing |= bool(self._blocks or self._picks)
        if self._picks is None:
            self._choose(conn)
        open_picks = [*self._not_thought, *(self._picks or ())]
        self._is_missing |= bool(open_picks)
        dates = tuple(pick for pick in open_picks if isinstance(pick, Event))
        self._picks = []
        if dates:  # `choose` knows who may read a title
            self._rest += self._thinking.choose(conn, Found((Block(dates, with_ideas=False),), (), ()), ()).rest
