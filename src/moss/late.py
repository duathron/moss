"""A message that reached moss late (part V12, D8), one that crossed a text of moss (D9), and one whose answer did not
get out (D11) or was cut off by a crash (D12).

What counts is when the server of the messenger got the message, never the clock of the phone.
"""

import sqlite3
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta
from typing import Final

from moss import chat_facts, confirm, memory
from moss.auth import parents
from moss.channels.signal import SEND_SECONDS
from moss.scheduler import AWAITING_SECONDS, TZ

LATE_AFTER: Final = timedelta(minutes=5)
ABOVE: Final = "Zu deiner Nachricht {when}:\n"
OTHER_DAY: Final = "Deine Nachricht {when} kam erst jetzt an. Gilt sie noch, schick sie bitte neu."

AGAIN: Final = "Meine Antwort auf deine Nachricht {when} kam nicht durch. Schick sie bitte noch einmal."
ALL_AGAIN: Final = (
    "Meine Antworten auf {n} Nachrichten von dir kamen nicht durch, die erste {when}. Schick sie bitte noch einmal."
)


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
class Owed:
    """So many messages of one parent have no answer. The first one: when Signal had it, and when moss began with it."""

    sent_at: int
    begun: int
    count: int

    def text(self, now: datetime) -> str:
        when = _when(datetime.fromtimestamp(self.sent_at, TZ), now)
        return AGAIN.format(when=when) if self.count == 1 else ALL_AGAIN.format(n=self.count, when=when)


def owed(conn: sqlite3.Connection, member: int) -> Owed | None:
    value = memory.marker(conn, f"owed-{member}")
    return None if value is None else Owed(*map(int, value.split("-")))


def settle_owed(conn: sqlite3.Connection, member: int, left: Owed | None = None) -> None:
    """The parent has been told, or one more or less is without an answer."""
    if left is None or left.count == 0:
        memory.clear_marker(conn, f"owed-{member}")
    else:
        memory.set_marker(conn, f"owed-{member}", f"{left.sent_at}-{left.begun}-{left.count}")


@dataclass(frozen=True)
class Knew:
    """What the writer of one message could know: only a text that was out before Signal had the message."""

    sent_at: int
    out: Callable[[int], int]
    plan_out: Callable[[int], int | None]
    lost: Callable[[int], bool]  # was the answer that moss has made at this time never sent?

    def came(self, at: int) -> bool:
        """The reminder that was sent at this time?"""
        return self.out(at) < self.sent_at

    def text(self, at: int) -> bool:
        """The answer that moss has made at this time?"""
        return self.came(at) and not self.lost(at)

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

    An answer that has failed was never out, and no message counts as a reply to it. So that this holds after a crash
    too, a message counts as unanswered in the store from `begin` until `answered`. Never its text: only its times.
    """

    def __init__(self, conn: sqlite3.Connection, start: int) -> None:
        self._conn, self._start = conn, start
        self._slow: dict[int, list[tuple[int, int]]] = {}  # from the begin of a turn to its last text; else both agree
        self._plans: dict[int, dict[int, int]] = {}
        self._lost: dict[int, list[tuple[int, int]]] = {}  # the turns whose answer did not get out
        self._read: dict[int, Mapping[int, str]] = {}  # what was shown before this message
        for member in parents(conn):
            if (left := owed(conn, member)) is not None:  # nobody knows any more which plans of that day were read
                day = datetime.fromtimestamp(left.begun, TZ).date().isoformat()
                shown = memory.marks(conn, member, "shown")
                self._read[member] = {number: on for number, on in shown.items() if on < day}
                self.lost(member, left.begun, max(start, left.begun))
            self._plans[member] = {
                number: min(start, self._end_of(day)) for number, day in memory.marks(conn, member, "shown").items()
            }

    @staticmethod
    def _end_of(day: str) -> int:
        return int(datetime.combine(date.fromisoformat(day) + timedelta(days=1), time(), TZ).timestamp())

    def begin(self, member: int, stamp: int, sent_at: int, begun: int) -> bool:
        """Before anything is done with a message. False: moss has had this one before."""
        if memory.marker(self._conn, f"last-{member}") == str(stamp):
            return False
        datetime.fromtimestamp(sent_at, TZ)  # a time that does not exist ends here, before it is stored
        first = owed(self._conn, member) or Owed(max(sent_at, 0), begun, 0)
        with memory._transaction(self._conn):
            memory.set_marker(self._conn, f"last-{member}", str(stamp))
            settle_owed(self._conn, member, replace(first, count=first.count + 1))
        self._read[member] = memory.marks(self._conn, member, "shown")
        return True

    def answered(self, member: int, begun: int, out: int) -> None:
        self.said(member, begun, out)
        self._lost[member] = [turn for turn in self._lost.get(member, []) if turn[1] < begun]  # not in the same second
        if (left := owed(self._conn, member)) is not None:
            settle_owed(self._conn, member, replace(left, count=left.count - 1))

    def lost(self, member: int, begun: int, end: int) -> None:
        """The answer of this turn did not get out: its questions are dropped, and nobody has read its plans."""
        self._lost.setdefault(member, []).append((begun, end))
        confirm.drop_since(self._conn, member, begun)
        if any(at >= begun for at in chat_facts.asked_at(self._conn, member, end)):
            chat_facts.stop_asking(self._conn, member, end)
        for number in memory.marks(self._conn, member, "shown").keys() - self._read[member].keys():
            memory.clear_marker(self._conn, f"shown-{member}-{number}")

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
        lost = self._lost.get(member, [])
        return Knew(
            sent_at,
            lambda at: self._out(member, at),
            self._plans.get(member, {}).get,
            lambda at: any(begun <= at <= end for begun, end in lost),
        )
