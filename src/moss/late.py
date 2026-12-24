"""A message that reached moss late (part V12, D8), and one that crossed a text of moss (D9).

What counts is when the server of the messenger got the message, never the clock of the phone.
"""

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Final

from moss import memory
from moss.auth import parents
from moss.channels.signal import SEND_SECONDS
from moss.scheduler import AWAITING_SECONDS, TZ

LATE_AFTER: Final = timedelta(minutes=5)
ABOVE: Final = "Zu deiner Nachricht {when}:\n"
OTHER_DAY: Final = "Deine Nachricht {when} kam erst jetzt an. Gilt sie noch, schick sie bitte neu."


def _when(sent: datetime, now: datetime) -> str:
    if sent.date() == now.date():
        return f"von {sent:%H:%M}"
    if sent.date() == now.date() - timedelta(days=1):
        return f"von gestern, {sent:%H:%M}"
    return f"vom {sent:%d.%m.}, {sent:%H:%M}"


def above(sent_at: int, now: datetime) -> str:
    """The first line of the answer to a late message, or nothing."""
    sent = datetime.fromtimestamp(sent_at, TZ)
    return ABOVE.format(when=_when(sent, now)) if now - sent > LATE_AFTER else ""


def other_day(sent_at: int, now: datetime, *, is_answer: bool) -> str | None:
    """The answer to a message of another day, which is not carried out: its "morgen" would be the wrong day.

    `is_answer`: it is only a yes, a no or a receipt. That has no day in it, so for five minutes midnight is no border.
    """
    sent = datetime.fromtimestamp(sent_at, TZ)
    if sent.date() == now.date() or (is_answer and abs(now - sent) <= LATE_AFTER):
        return None
    return OTHER_DAY.format(when=_when(sent, now))


@dataclass(frozen=True)
class Knew:
    """What the writer of one message could know: only a text that was out before Signal had the message."""

    sent_at: int
    out: Callable[[int], int]
    plan_out: Callable[[int], int | None]

    def text(self, at: int) -> bool:
        """The text that moss has made at this time?"""
        return self.out(at) < self.sent_at

    def plan(self, number: int) -> bool:
        """The proposal with this number, in full? One that was never shown has crossed nothing."""
        out = self.plan_out(number)
        return out is None or out < self.sent_at


class Spoken:
    """When the texts of moss to each parent had gone out. Every question, warning and reminder has the time at which
    moss has made it; here is the time at which it was out, taken after the send.

    Only in memory. After a restart the safe side counts: a text from before it was out two minutes after moss has made
    it (so long can one send take), and a proposal shown on the day of the restart was out only at the restart. A
    message from before that is refused, and its writer is asked once more.
    """

    def __init__(self, conn: sqlite3.Connection, start: int) -> None:
        self._conn, self._start = conn, start
        self._slow: dict[int, list[tuple[int, int]]] = {}  # from the begin of a turn to its last text; else both agree
        self._plans: dict[int, dict[int, int]] = {}
        for member in parents(conn):
            self._plans[member] = {
                number: min(start, self._end_of(day)) for number, day in memory.marks(conn, member, "shown").items()
            }

    @staticmethod
    def _end_of(day: str) -> int:
        return int(datetime.combine(date.fromisoformat(day) + timedelta(days=1), time(), TZ).timestamp())

    def said(self, member: int, begun: int, out: int) -> None:
        """One turn of moss is over, an answer or a round: all it had for this parent was out at `out`."""
        self._start = min(self._start, begun)  # the clock was set back: what comes now is no text from before the start
        if out > begun:
            kept = [turn for turn in self._slow.get(member, []) if turn[1] >= out - AWAITING_SECONDS]
            self._slow[member] = [*kept, (begun, out)]
        plans = self._plans.setdefault(member, {})
        for number in memory.marks(self._conn, member, "shown").keys() - plans.keys():
            plans[number] = out

    def _out(self, member: int, at: int) -> int:
        if at < self._start:
            return min(at + SEND_SECONDS, self._start)
        return max((out for begun, out in self._slow.get(member, []) if begun <= at <= out), default=at)

    def knew(self, member: int, sent_at: int) -> Knew:
        return Knew(sent_at, lambda at: self._out(member, at), self._plans.get(member, {}).get)
