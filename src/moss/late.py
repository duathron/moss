"""A message that reached moss late (part V12, D8), one that crossed a text of moss (D9), and one whose answer did not
get out (D11) or was cut off by a crash (D12).

What counts is when the server of the messenger got the message, never the clock of the phone.
"""

import re
import sqlite3
from collections.abc import Callable, Mapping, Sequence, Set
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time, timedelta
from functools import partial
from typing import Final, Literal

from moss import chat_facts, chat_plans, confirm, memory, receipt, settling
from moss.auth import parents
from moss.channels.signal import SEND_SECONDS
from moss.scheduler import AWAITING_SECONDS, TZ

LATE_AFTER: Final = timedelta(minutes=5)
ABOVE: Final = "Zu deiner Nachricht {when}:\n"
OTHER_DAY: Final = "Deine Nachricht {when} kam erst jetzt an. Gilt sie noch, schick sie bitte neu."

LOST: Final = "Meine Antwort auf deine Nachricht {when} kam nicht durch."
ALL_LOST: Final = "Meine Antworten auf {n} Nachrichten von dir kamen nicht durch, die erste {when}."
AGAIN: Final = "Schick sie bitte noch einmal."
LOOK_FIRST: Final = (
    "Vielleicht ist es trotzdem schon gemacht. Schau bitte erst nach, bevor du es noch einmal "
    "schickst: Pläne zeigt dir „zeig“, Erinnerungen zeigt dir „Was weißt du über Erinnerungen?“."
)
# lines of a dump that say nothing about the family: the audit, the sums of the pilot, the two times of `begin`, that
# a message was refused as a present (what it does to notes counts), the day of the last question of a briefing, and the
# mark that the file must be cleaned (`store.SCRUB_DUE`), which stays after a question that was asked and dropped again
_BESIDE: Final = re.compile(
    r"""\S+ \S+ "(?:audit(?:_drop)?"|pilot_count"|"""
    r"""app_meta" VALUES\('(?:(?:last|owed|present|question|settling-(?:passed|head|missing|sunday))-|scrub_due'))"""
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


_READ: Final[tuple[Literal["shown", "moved"], ...]] = ("shown", "moved")  # the marks of what a parent has read


@dataclass(frozen=True)
class Owed:
    """So many messages of one parent have no answer. The first one: when Signal had it, and when moss began with it.
    `doubts`: how many of them may have changed something."""

    sent_at: int
    begun: int
    count: int
    doubts: int

    def text(self, now: datetime) -> str:
        """The one place that decides whether moss asks for a message again."""
        when = _when(datetime.fromtimestamp(self.sent_at, TZ), now)
        said = LOST.format(when=when) if self.count == 1 else ALL_LOST.format(n=self.count, when=when)
        return f"{said} {LOOK_FIRST if self.doubts > 0 else AGAIN}"


def owed(conn: sqlite3.Connection, member: int) -> Owed | None:
    value = memory.marker(conn, f"owed-{member}")
    return None if value is None else Owed(*map(int, value.split("-")))


def settle_owed(conn: sqlite3.Connection, member: int, left: Owed | None = None) -> None:
    """The parent has been told, or one more or less is without an answer."""
    if left is None or left.count == 0:
        memory.clear_marker(conn, f"owed-{member}")
    else:
        memory.set_marker(conn, f"owed-{member}", f"{left.sent_at}-{left.begun}-{left.count}-{max(left.doubts, 0)}")


@dataclass(frozen=True)
class Knew:
    """What the writer of one message could know: only a text that was out before Signal had the message."""

    sent_at: int
    out: Callable[[int], int]
    plan_out: Callable[[int], int | None]
    lost: Set[int] = frozenset()  # the reminders whose receipt stood in an answer that did not get out
    unclear: Mapping[int, Sequence[int]] = field(default_factory=dict)  # `Round.unclear`
    moved_out: Callable[[int], int | None] = lambda number: None
    named: set[int] = field(default_factory=set)  # of these the answer to this message asks whether they are meant

    def text(self, at: int) -> bool:
        """The text that moss has made at this time?"""
        return self.out(at) < self.sent_at

    def plan(self, number: int) -> bool:
        """The proposal with this number, in full? One that was never shown has crossed nothing."""
        out = self.plan_out(number)
        return out is None or out < self.sent_at

    def moved(self, number: int) -> bool:
        """The new day of this plan, as moss has named it last?"""
        out = self.moved_out(number)
        return out is None or out < self.sent_at


@dataclass(frozen=True)
class _Before:
    """How it was before moss began with a message: the plans shown and the new days named, the receipts of this very
    second, and all of it."""

    marks: Mapping[Literal["shown", "moved"], Mapping[int, str]]
    receipts: Set[tuple[int, int]] = frozenset()
    everything: object = None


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
        self._moved: dict[int, dict[int, tuple[str, int]]] = {}  # plan -> the new day moss has named, and when
        self._lost: dict[int, set[int]] = {}  # the reminders whose receipt nobody was told
        self._before: dict[int, _Before] = {}
        for member in parents(conn):
            if (left := owed(conn, member)) is not None:
                # nobody knows any more which plans of that day were read, and no day stands at a moved date
                day = datetime.fromtimestamp(left.begun, TZ).date().isoformat()
                shown = memory.marks(conn, member, "shown")
                self._before[member] = _Before({"shown": {n: on for n, on in shown.items() if on < day}, "moved": {}})
                self.lost(member, left.begun, max(start, left.begun))
            self._plans[member] = {
                number: min(start, self._end_of(day)) for number, day in memory.marks(conn, member, "shown").items()
            }
            self._moved[member] = {n: (day, start) for n, day in memory.marks(conn, member, "moved").items()}

    @staticmethod
    def _end_of(day: str) -> int:
        return int(datetime.combine(date.fromisoformat(day) + timedelta(days=1), time(), TZ).timestamp())

    def begin(self, member: int, stamp: int, sent_at: int, begun: int) -> bool:
        """Before anything is done with a message. False: moss has had this one before."""
        if memory.marker(self._conn, f"last-{member}") == str(stamp):
            return False
        datetime.fromtimestamp(sent_at, TZ)  # a time that does not exist ends here, before it is stored
        first = owed(self._conn, member) or Owed(max(sent_at, 0), begun, 0, 0)
        marks = {kind: memory.marks(self._conn, member, kind) for kind in _READ}
        self._before[member] = _Before(marks, self._receipts(member, begun), self._everything(member))
        with memory._transaction(self._conn):
            memory.set_marker(self._conn, f"last-{member}", str(stamp))
            settle_owed(self._conn, member, replace(first, count=first.count + 1, doubts=first.doubts + 1))
        return True

    def answered(self, member: int, begun: int, out: int) -> None:
        self.said(member, begun, out)
        told = self._receipts(member, begun) - self._before[member].receipts
        self._lost[member] = self._lost.get(member, set()) - {number for number, _ in told}
        if (left := owed(self._conn, member)) is not None:
            settle_owed(self._conn, member, replace(left, count=left.count - 1, doubts=left.doubts - 1))

    def _receipts(self, member: int, since: int) -> Set[tuple[int, int]]:
        return frozenset(
            self._conn.execute(
                "SELECT x.reminder_id, x.at FROM receipt x JOIN reminder r ON r.id = x.reminder_id "
                "WHERE r.member_id = ? AND x.at >= ?",
                (member, since),
            )
        )

    def _everything(self, member: int) -> object:
        """All that moss knows, to compare: the whole database, so that a new table counts by itself, and what is
        only in memory. Without the lines of `_BESIDE`."""
        stored = [line for line in self._conn.iterdump() if not _BESIDE.match(line)]
        return stored, chat_plans.noted(member)

    def lost(self, member: int, begun: int, end: int, *, may_repeat: bool = False) -> None:
        """The answer of this turn did not get out: its questions are dropped, nobody has read its plans, and a first
        greeting comes again. `may_repeat`: the message is asked for again if it has surely changed nothing."""
        from moss import talk  # here, not above: it comes back to this file by way of `operations`

        before = self._before[member]
        chat_plans.unsaid(member, begun)
        receipt.unsaid(member, begun)
        settling.unsaid(self._conn, member, begun)
        talk.unsaid(member, begun)
        told = self._receipts(member, begun) - before.receipts
        self._lost[member] = self._lost.get(member, set()) | {number for number, _ in told}
        self._conn.execute(
            "UPDATE member_state SET greeted_at = NULL WHERE member_id = ? AND greeted_at >= ?", (member, begun)
        )
        self._conn.execute(
            "DELETE FROM member_state WHERE member_id = ? AND greeted_at IS NULL AND paused_at IS NULL", (member,)
        )
        confirm.drop_since(self._conn, member, begun)
        if any(at >= begun for at in chat_facts.asked_at(self._conn, member, end)):
            chat_facts.stop_asking(self._conn, member, end)
        for kind in _READ:
            was = before.marks[kind]
            for number, day in memory.marks(self._conn, member, kind).items():
                if number not in was:
                    memory.clear_marker(self._conn, f"{kind}-{member}-{number}")
                elif was[number] != day:
                    memory.set_marker(self._conn, f"{kind}-{member}-{number}", was[number])
        left = owed(self._conn, member)
        if may_repeat and left is not None and before.everything == self._everything(member):
            settle_owed(self._conn, member, replace(left, doubts=left.doubts - 1))

    def said(self, member: int, begun: int, out: int) -> None:
        """One turn of moss is over, an answer or a round: all it had for this parent was out at `out`."""
        self._start = min(self._start, begun)  # the clock was set back: what comes now is no text from before the start
        if out > begun:
            kept = [turn for turn in self._slow.get(member, []) if turn[1] >= out - AWAITING_SECONDS]
            self._slow[member] = [*kept, (begun, out)]
        plans = self._plans.setdefault(member, {})
        for number in memory.marks(self._conn, member, "shown").keys() - plans.keys():
            plans[number] = out
        moved = self._moved.get(member, {})
        self._moved[member] = {
            n: moved[n] if n in moved and moved[n][0] == day else (day, out)
            for n, day in memory.marks(self._conn, member, "moved").items()
        }

    def _out(self, member: int, at: int) -> int:
        if at < self._start:
            return min(at + SEND_SECONDS, self._start)
        return max((out for begun, out in self._slow.get(member, []) if begun <= at <= out), default=at)

    def knew(self, member: int, sent_at: int, unclear: Mapping[int, Sequence[int]]) -> Knew:
        out, plan_out = partial(self._out, member), self._plans.get(member, {}).get
        moved = {n: at for n, (_, at) in self._moved.get(member, {}).items()}
        return Knew(sent_at, out, plan_out, self._lost.get(member, set()), unclear, moved.get)
