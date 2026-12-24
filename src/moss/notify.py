"""What moss sends by itself, and what it notes about it (part V10): the briefings, the proposals of the week, the
follow-up and the rhythms, besides the reminders of `scheduler.tick`.

Every message goes out through `Round.deliver`. It notes "going out" before it sends and "done" after it, so a crash
costs one double message and never a lost week. After a second crash at the same message moss gives it up. Every step
catches its own errors; the log holds only their kind.

If a send fails (part V12, D10), that parent is tried again after 2, 10 and then every 60 minutes, and nobody else
waits. What has certainly not gone out is tried without end. What may have arrived is tried five times, and once more
when this parent writes, something else has reached them or the connection is back after it was gone. Counted in
memory: a restart begins anew.
"""

import logging
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from functools import partial
from typing import Final, Literal, get_args

from moss import agenda, briefing, chat_plans, checkups, confirm, late, memory, receipt, scheduler, state, visits
from moss.agenda import Item
from moss.channel import NotSent, Outbound, Sender
from moss.lookahead import Lookahead, Thinking
from moss.memory import Word
from moss.scheduler import AWAITING_SECONDS, BEFORE_WEEK, EVENING, LAST_CALL, TZ
from moss.thinking import Leftover

log = logging.getLogger(__name__)

MAX_A_DAY: Final = 3  # messages of their own, for each parent; briefings and reminders do not count
MAX_WORDS: Final = 5  # unknown words in one weekly briefing
WAITS: Final = (120, 600, 3600)  # seconds, after the first, second and every later error of the channel
MAX_TRIES: Final = 5  # of a message that may have arrived although the channel has reported an error
_NOTHING: Final = "-"  # `sending` while no message is going out
_KINDS: Final = ("daily", "weekly", "followup", "rhythm", "proposal", "failed")  # the place is the number in `sending`

Kind = Literal["daily", "weekly", "followup", "rhythm", "proposal", "failed"]
Send = Callable[[Outbound], None]


def may_send(kind: Literal["followup", "rhythm"], counted: int, now: datetime) -> bool:
    """The limit of three a day. The follow-up always goes out, and until the evening one place is kept for it."""
    return kind == "followup" or counted < (MAX_A_DAY if now.time() >= EVENING else MAX_A_DAY - 1)


def reply_now(send: Send, sender: Sender) -> Callable[[str], None]:
    """For an answer in two parts: sends the first one at once. It counts nothing and ends no talk."""
    return lambda text: send(Outbound(sender, text))


@contextmanager
def _caught(what: str) -> Iterator[None]:
    """An error in here stops only this step. A closed output still ends moss."""
    try:
        yield
    except BrokenPipeError:
        raise
    except Exception as exc:
        log.warning("%s failed: %s", what, type(exc).__name__)


@dataclass
class _Failing:
    """A message that did not get out: how often it was tried, and how often of that it may have arrived."""

    tries: int = 0
    unclear: int = 0
    allowed: int = MAX_TRIES


class Round:
    """One for each process. `end_talk` ends the running talk of a parent: what comes next answers the new message."""

    def __init__(
        self,
        conn: sqlite3.Connection,
        channel: str,
        only_address: str | None,
        send: Send,
        end_talk: Callable[[int], None],
        thinking: Thinking,
    ) -> None:
        self._conn, self._channel, self._only = conn, channel, only_address
        self._send, self._end_talk = send, end_talk
        self._later: dict[int, int] = {}  # member: when the channel may be tried again
        self._failing: dict[int, dict[str, _Failing]] = {}  # member: what did not get out to them, by message
        self._broken: set[int] = set()  # their last send has failed: they come last, because one can hang
        self._unclear: dict[int, dict[int, list[int]]] = {}  # member: when a reminder or its nudge may have arrived
        self._next: tuple[Literal["reminder", "nudge"], int] = "reminder", 0  # the one `scheduler.tick` sends now
        self._not_noted: dict[str, int] = {}  # message: how often it was sent although "done" could not be written
        self._people: frozenset[int] | None = None  # the entries about people at the last run of the check-ups
        self._checkups_on: date | None = None
        self._pass_due = True
        self._thinking = thinking
        self._lookahead: Lookahead | None = None
        self._has_sent = False  # in this round

    # ---- one round -----------------------------------------------------------------------------------------------

    def run(self, now: int) -> None:
        """Reminders first; only their errors reach the caller, which ends moss after three.

        At most one call to Claude, last and only if the round had nothing to send: it can take a minute.
        """
        self._has_sent = False
        self._remind(now)
        at = datetime.fromtimestamp(now, TZ)
        self._propose_checkups(at)
        if not scheduler.in_quiet_hours(now):
            members = self._members()
            for member in members:
                with _caught("daily briefing"):
                    self._daily(member, at)
                with _caught("weekly briefing"):
                    self._weekly(member, at)
                with _caught("proposals"):
                    self._proposals(member, at)
            for member in members:
                with _caught("follow-up or rhythm"):
                    self._singles(member, at)
        if self._pass_due:
            with _caught("pass over the proposals"):
                self._note_asked_by_all(now)
                self._pass_due = False
        if not self._has_sent:
            with _caught("outlook"):
                self._look_ahead(at)

    def before_message(self, now: int) -> None:
        """Before a message of a parent is answered: a yes must not meet a check-up of a birthday that has changed."""
        self._propose_checkups(datetime.fromtimestamp(now, TZ))

    def _members(self) -> list[int]:
        rows = self._conn.execute(
            "SELECT id FROM member WHERE active = 1 AND channel = ? AND (? IS NULL OR address = ?) ORDER BY id",
            (self._channel, self._only, self._only),
        )
        return sorted((row[0] for row in rows), key=self._broken.__contains__)

    def _remind(self, now: int) -> None:
        """What is due, parent by parent. Who has to wait claims nothing and keeps the open question and the nudge."""
        rows = self._conn.execute(
            "SELECT id FROM member WHERE channel = ? AND (? IS NULL OR address = ?) ORDER BY id",
            (self._channel, self._only, self._only),
        ).fetchall()
        for member in sorted((row[0] for row in rows), key=self._broken.__contains__):
            self.tell_lost(member, now, is_unasked=True)
            row = self._conn.execute(  # read here: a send before this one can have taken two minutes
                "SELECT address FROM member WHERE id = ? AND channel = ?", (member, self._channel)
            ).fetchone()
            if row is not None:
                send, may_go = partial(self._send_reminder, member, now), partial(self._may_go, member, now)
                scheduler.tick(self._conn, now, self._channel, row[0], send, may_go)

    def _may_go(self, member: int, now: int, kind: Literal["reminder", "nudge"], number: int) -> bool:
        """After a send that has failed nothing more goes out to this parent now, and nothing is claimed for it."""
        self._next = kind, number
        return not self._waits(member, now) and not (kind == "reminder" and self._is_held(member, f"reminder-{number}"))

    def _send_reminder(self, member: int, now: int, msg: Outbound) -> None:
        """A reminder ends the talk too, but it never waits for that."""
        kind, number = self._next
        with _caught("end of a talk"):
            self._end_talk(member)
        try:
            self._try(member, f"reminder-{number}" if kind == "reminder" else None, msg, now)
        except BrokenPipeError:
            raise
        except Exception as exc:
            if not isinstance(exc, NotSent):
                self._unclear.setdefault(member, {}).setdefault(number, []).append(now)
            elif kind == "nudge":  # it had its one try, but nobody has read it: an `erledigt` is no answer to it
                self._conn.execute(
                    "UPDATE nudge SET at = (SELECT done_at FROM reminder WHERE id = reminder_id) WHERE reminder_id = ?",
                    (number,),
                )
            raise

    def unclear(self, member: int, now: int) -> dict[int, list[int]]:
        """The reminders that may have arrived although their send has failed, by themselves or as a nudge, and when."""
        found = self._unclear.get(member, {})
        kept = {number: [at for at in times if at >= now - AWAITING_SECONDS] for number, times in found.items()}
        self._unclear[member] = {number: times for number, times in kept.items() if times}
        return self._unclear[member]

    def named(self, member: int, numbers: set[int], at: int) -> None:
        """An answer has just told the parent the text of these: now they have surely arrived."""
        for number in numbers:
            receipt.arrived(self._conn, number, at)
            self._unclear.get(member, {}).pop(number, None)

    def tell_lost(self, member: int, now: int, *, is_unasked: bool) -> None:
        """An answer did not get out (`late`): the parent is told, once. That is an answer too, so neither the quiet
        hours nor a pause hold it back.

        `is_unasked`: like every message that moss begins, it drops what moss has asked before. Not so right before
        moss works on a message that is there already: that one can be the answer to the question.
        """
        owed = late.owed(self._conn, member)
        if owed is None or self._waits(member, now):
            return
        message = f"owed-{owed.sent_at}-{owed.count}"
        row = self._conn.execute(
            "SELECT channel, address FROM member WHERE id = ? AND channel = ? AND active = 1", (member, self._channel)
        ).fetchone()
        if row is None or self._is_held(member, message):
            return
        if is_unasked:
            confirm.drop_since(self._conn, member, 0)
            self._end_talk(member)
        try:
            self._try(member, message, Outbound(Sender(*row), owed.text(datetime.fromtimestamp(now, TZ))), now)
        except BrokenPipeError:
            raise
        except Exception as exc:
            log.warning("message not sent: %s", type(exc).__name__)
            return
        late.settle_owed(self._conn, member)

    # ---- sending and failing -------------------------------------------------------------------------------------

    def _waits(self, member: int, now: int) -> bool:
        return now < self._later.get(member, 0) <= now + max(WAITS)

    def _is_held(self, member: int, message: str) -> bool:
        found = self._failing.get(member, {}).get(message)
        return found is not None and found.unclear >= found.allowed

    def heard(self, member: int) -> None:
        """This parent has written, or something has reached them: what waits is tried now, the rest once more."""
        self._later.pop(member, None)
        for found in self._failing.get(member, {}).values():
            if found.unclear >= MAX_TRIES:
                found.allowed = MAX_TRIES + 1

    def back(self) -> None:
        """The connection was gone and is there again."""
        for member in {*self._later, *self._failing}:
            self.heard(member)

    def send_answer(self, member: int, msg: Outbound, now: int) -> None:
        """The answer to a message goes out at once and only once. How it went counts for everything else."""
        self._try(member, None, msg, now)

    def _try(self, member: int, message: str | None, msg: Outbound, now: int) -> None:
        """Every send. `message`: what is tried again if it fails."""
        self._has_sent = True
        try:
            self._send(msg)
        except BrokenPipeError:
            raise
        except Exception as exc:
            tries = 1
            if message is not None:
                found = self._failing.setdefault(member, {}).setdefault(message, _Failing())
                found.unclear += not isinstance(exc, NotSent)
                tries = found.tries = found.tries + 1
            self._broken.add(member)
            self._later[member] = now + WAITS[min(tries, len(WAITS)) - 1]
            raise
        if message is not None:
            self._failing.get(member, {}).pop(message, None)
        self._broken.discard(member)
        self.heard(member)

    # ---- the one way out -----------------------------------------------------------------------------------------

    def deliver(
        self, member: int, kind: Kind, number: int, text: str, at: datetime, done: Callable[[bool], None]
    ) -> None:
        """Send one message. `done` notes it: with True once it is out, with False if it is given up."""
        now = int(at.timestamp())
        if self._waits(member, now):
            return
        row = self._conn.execute(
            "SELECT channel, address FROM member WHERE id = ? AND active = 1", (member,)
        ).fetchone()
        if row is None or state.paused_until(self._conn, member, now) is not None:
            return
        message = f"{at.date()}-{member}-{_KINDS.index(kind)}-{number}"
        if self._is_held(member, message):
            return
        before, _, tries = (memory.marker(self._conn, "sending") or _NOTHING).rpartition("-")
        tried = max(int(tries) if before == message else 0, self._not_noted.get(message, 0))
        if tried < 2:
            with memory._transaction(self._conn):
                memory.set_marker(self._conn, "sending", f"{message}-{tried + 1}")
                confirm.drop_question(self._conn, member)
                self._end_talk(member)
            try:
                self._try(member, message, Outbound(Sender(*row), text), now)
            except BrokenPipeError:
                raise
            except Exception as exc:
                log.warning("message not sent: %s", type(exc).__name__)
                memory.set_marker(self._conn, "sending", _NOTHING)
                return
            self._not_noted[message] = tried + 1
            self._note(message, done, sent=True)
        else:
            self._give_up(message, done)

    def _give_up(self, message: str, done: Callable[[bool], None]) -> None:
        log.warning("message given up")
        self._note(message, done, sent=False)

    def _note(self, message: str, done: Callable[[bool], None], *, sent: bool) -> None:
        with memory._transaction(self._conn):
            done(sent)
            memory.set_marker(self._conn, "sending", _NOTHING)
        self._not_noted.pop(message, None)

    # ---- the briefings -------------------------------------------------------------------------------------------

    def _day_of(self, key: str) -> date | None:
        value = memory.marker(self._conn, key)
        return None if value is None else date.fromisoformat(value)

    def _mark(self, key: str, day: date) -> None:
        memory.set_marker(self._conn, key, day.isoformat())

    def _daily(self, member: int, at: datetime) -> None:
        key, today = f"daily-{member}", at.date()
        last = self._day_of(key)
        if not scheduler.briefing_due("daily", at, last):
            return
        try:
            items = agenda.daily(self._conn, member, today, last_daily=last)
            # what takes several days is told once: on its first morning, or on the first one that knows of it
            running = briefing.appointments(self._conn, member, today, today)
            told = memory.marks(self._conn, member, "told")
            dates = [a for a in running if a.day == today or a.number not in told]
            yesterday = today - timedelta(days=1)
            since = min(self._day_of(f"visits-{member}") or yesterday, yesterday)
            question = visits.question(self._conn, member, since, int(at.timestamp()))
            unread = briefing.calendar_text(self._conn, member, at)
            text = briefing.daily_text(
                self._conn, member, items, today, appointments=dates, unread=unread, visits=question
            )
        except Exception as exc:  # the marker stays: once the entry is repaired, nothing is missing
            self._say_failed(member, at, exc, lambda: None)
            return

        def done(sent: bool) -> None:
            self._mark(key, today)
            self._mark(f"visits-{member}", today if sent else since)  # what nobody has read comes the next morning
            if sent and question:
                chat_plans.ask_about_visits(member, int(at.timestamp()), since)
            if sent:
                memory.set_told(self._conn, member, {a.number for a in running if a.last_day is not None}, today)

        if items or dates or unread or question:
            self.deliver(member, "daily", 0, text, at, done)
        else:
            with memory._transaction(self._conn):
                done(True)

    def _weekly(self, member: int, at: datetime) -> None:
        key, today = f"weekly-{member}", at.date()
        last = self._day_of(key)
        if not scheduler.briefing_due("weekly", at, last):
            return
        if last is None:  # the very first one is caught up too, if it does not get out today
            self._mark(key, today - timedelta(days=1))

        def over() -> None:
            self._mark(key, today)
            self._pass_due = True

        try:
            asked = memory.marks(self._conn, member, "asked")
            items = self._week_items(member, today, asked)
            words = self._words(member, int(at.timestamp()), asked)
            tomorrow, sunday = today + timedelta(days=1), date.fromordinal(agenda.week_end(today))
            dates = briefing.appointments(self._conn, member, tomorrow, sunday)
            rest, gap = self._outlook(today, int(at.timestamp()))
            unread = briefing.calendar_text(self._conn, member, at)
            text = briefing.weekly_text(
                self._conn, member, items, today, appointments=dates, words=words, rest=rest, gap=gap, unread=unread
            )
        except Exception as exc:
            self._say_failed(member, at, exc, over)
            return

        def done(sent: bool) -> None:
            over()
            for item in items:
                if item.block == "new":
                    self._mark(f"announced-{member}-{item.number}", today)
            if not sent:  # nobody was asked anything: the questions come again next week
                return
            for number in (*(i.number for i in items if i.block == "again"), *(number for number, _ in words)):
                self._mark(f"asked-{member}-{number}", today)

        self.deliver(member, "weekly", 0, text, at, done)

    def _say_failed(self, member: int, at: datetime, exc: Exception, over: Callable[[], None]) -> None:
        """Instead of a briefing that cannot be calculated: one sentence, once a day."""
        key, today = f"failed-{member}", at.date()
        if self._day_of(key) == today:
            over()
            return
        log.warning("briefing not calculated: %s", type(exc).__name__)

        def done(sent: bool) -> None:
            self._mark(key, today)
            over()

        self.deliver(member, "failed", 0, briefing.FAILED_TEXT, at, done)

    def _week_items(self, member: int, today: date, asked: dict[int, str]) -> list[Item]:
        shown = {number: date.fromisoformat(day) for number, day in memory.marks(self._conn, member, "shown").items()}
        items = agenda.weekly(
            self._conn,
            member,
            today,
            shown={(member, number): day for number, day in shown.items()},
            asked={(member, number): date.fromisoformat(day) for number, day in asked.items()},
        )
        # read in the chat today: the title is enough
        return [replace(i, block="more") if i.block == "new" and shown.get(i.number) == today else i for i in items]

    def _words(self, member: int, now: int, asked: dict[int, str]) -> list[tuple[int, str]]:
        """The unknown words this person was not asked about yet, neither here nor in the chat."""
        found = [
            (entry.id, entry.content.word)
            for entry in memory.entries(self._conn, member, "word", "proposed")
            if isinstance(entry.content, Word) and memory.is_open(entry, now)
            if entry.asked_again_at is None and entry.id not in asked
        ]
        return found[:MAX_WORDS]

    def _proposals(self, member: int, at: datetime) -> None:
        """What the weekly briefing of today has announced, each in a message of its own. Read is what was delivered."""
        today = at.date()
        shown = memory.marks(self._conn, member, "shown")
        waiting = {
            number
            for number, day in memory.marks(self._conn, member, "announced").items()
            if day == today.isoformat() and shown.get(number) != day
        }
        if not waiting:
            return
        asked = memory.marks(self._conn, member, "asked")
        for item in self._week_items(member, today, asked):
            if item.number not in waiting or item.block not in ("new", "more"):
                continue
            text = briefing.proposal_text(self._conn, member, item.number, int(at.timestamp()))
            if text is None:
                continue

            def done(sent: bool, number: int = item.number) -> None:
                if sent:
                    self._mark(f"shown-{member}-{number}", today)
                else:  # nobody has read it: it is new again next week
                    memory.set_marker(self._conn, f"announced-{member}-{number}", _NOTHING)

            self.deliver(member, "proposal", item.number, text, at, done)

    # ---- the messages of their own -------------------------------------------------------------------------------

    def _singles(self, member: int, at: datetime) -> None:
        today, now = at.date(), int(at.timestamp())
        due: dict[Literal["followup", "rhythm"], list[Item]] = {"followup": [], "rhythm": []}
        for item in agenda.singles(self._conn, member, today):
            kind: Literal["followup", "rhythm"] = "followup" if item.block == "followup" else "rhythm"
            if item.at is not None and item.at <= at.time():
                if not memory.noted(self._conn, member, kind, item.number, today):
                    due[kind].append(item)
        for kind, items in due.items():
            if not items:
                continue

            def note(counts: bool, kind: Literal["followup", "rhythm"] = kind, items: list[Item] = items) -> None:
                for n, item in enumerate(items):  # one message, so only its first line counts
                    first = counts and n == 0
                    memory.claim_notice(self._conn, member, kind, item.number, today, counts=first, now=now)

            if not may_send(kind, memory.counted(self._conn, member, today), at):
                with memory._transaction(self._conn):
                    note(False)
                continue
            if kind == "followup":
                text = briefing.followup_text(self._conn, member, items, today)
            else:
                text = briefing.rhythm_text(items, at)
            self.deliver(member, kind, items[0].number, text, at, note)

    # ---- the work without a message ------------------------------------------------------------------------------

    def _propose_checkups(self, at: datetime) -> None:
        """At the start, before a weekly briefing, and as soon as the entries about people have changed."""
        with _caught("check-ups"):
            active = [row[0] for row in self._conn.execute("SELECT id FROM member WHERE active = 1")]
            people = frozenset(
                entry.id for member in active for entry in memory.entries(self._conn, member, "fact", "active")
            )
            before_week = at.time() >= BEFORE_WEEK and self._checkups_on != at.date() and self._is_week_due(at)
            if people == self._people and not before_week:
                return
            with memory._transaction(self._conn):  # two processes never propose the same one
                forgotten = memory.checkup_marks(self._conn)
                checkups.propose_due(self._conn, forgotten=forgotten, now=int(at.timestamp()))
            self._people = people
            if before_week:
                self._checkups_on = at.date()

    def _is_week_due(self, at: datetime) -> bool:
        """Does anybody on this channel get a weekly briefing this evening?"""
        evening = datetime.combine(at.date(), EVENING, TZ)
        return any(scheduler.briefing_due("weekly", evening, self._day_of(f"weekly-{m}")) for m in self._members())

    def _look_ahead(self, at: datetime) -> None:
        """One step of the outlook. The day is noted before the first call: a restart never pays for it twice."""
        today, now = at.date(), int(at.timestamp())
        if scheduler.outlook_due(at, self._day_of("outlook")) and self._is_week_due(at):
            with memory._transaction(self._conn):  # another process may have been faster
                if not scheduler.outlook_due(at, self._day_of("outlook")):
                    return
                self._mark("outlook", today)
            self._lookahead = Lookahead(self._thinking, today)
            self._lookahead.begin(self._conn, now)
        elif self._lookahead is not None and self._lookahead.day == today and not self._lookahead.is_over:
            if at.time() <= LAST_CALL:
                self._lookahead.step(self._conn, now)

    def _outlook(self, today: date, now: int) -> tuple[tuple[Leftover, ...], briefing.Gap | None]:
        """For the weekly briefing: titles without a plan, and why something is missing."""
        with _caught("result of the outlook"):
            ahead = self._lookahead
            if ahead is None or not scheduler.is_of_this_week(ahead.day, today):
                ahead = Lookahead(self._thinking, today)  # after a restart: only the titles, never a call
                ahead.begin(self._conn, now)
            return ahead.result(self._conn)
        return (), "incomplete"

    def _note_asked_by_all(self, now: int) -> None:
        """A proposal closes seven days after the last parent who may see it was asked for the second time.

        Only whom this channel reaches: nobody else can be asked, and the proposal would never close.
        """
        waits: dict[int, bool] = {}
        viewer: dict[int, int] = {}
        for member in self._members():
            asked = memory.marks(self._conn, member, "asked").keys()
            read = asked & memory.marks(self._conn, member, "shown").keys()
            for kind in get_args(memory.Kind):
                for entry in memory.entries(self._conn, member, kind, "proposed"):
                    if entry.asked_again_at is None and memory.is_open(entry, now):
                        waits[entry.id] = waits.get(entry.id, False) or entry.id not in (
                            asked if kind == "word" else read
                        )
                        viewer[entry.id] = member
        for number, waiting in waits.items():
            if not waiting:
                memory.mark_asked_again(self._conn, viewer[number], number, now)
