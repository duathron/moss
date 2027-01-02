"""What moss sends by itself, and what it notes about it (part V10): the briefings, the
follow-up and the rhythms, besides the reminders of `scheduler.tick`.

Every message goes out through `Round.deliver`. It notes "going out" before it sends and "done" after it, so a crash
costs one double message and never a lost week. After a second crash at the same message moss gives it up. Every step
catches its own errors; the log holds only their kind.

If a send fails (part V12, D10), that parent is tried again after 2, 10 and then every 60 minutes, each time with the
message that was tried least, and nobody else waits. What has certainly not gone out is tried without end. What may
have arrived is tried five times, and once more when this parent writes, something else has reached them or the
connection is back after it was gone. Counted in memory: a restart begins anew.

An outage and one message that can never go out look the same at first. So after the second failure of one message a
new one may go before its time. If it gets through, the failing one waits alone from then on, and the parent is told
once that something is stuck. If it fails too, it is an outage, and everything waits.
"""

import logging
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from functools import partial
from math import inf
from typing import Final, Literal, get_args

from moss import (
    agenda,
    audit,
    briefing,
    chat_dates,
    chat_over,
    chat_plans,
    checkups,
    confirm,
    family,
    far_view,
    keep,
    late,
    local,
    memory,
    more,
    pilot,
    portions,
    protocol_file,
    receipt,
    scheduler,
    settling,
    state,
    sundays,
    visits,
)
from moss.agenda import Item
from moss.channel import NotSent, Outbound, Sender
from moss.cli_text import CLAUDE_NOTICE
from moss.lookahead import Lookahead, Thinking
from moss.scheduler import AWAITING_SECONDS, BEFORE_WEEK, EVENING, LAST_CALL, TZ
from moss.structure import below
from moss.thinking import Connection, Leftover

log = logging.getLogger(__name__)

MAX_A_DAY: Final = 3  # messages of their own, for each parent; briefings and reminders do not count
WAITS: Final = (120, 600, 3600)  # seconds, after the first, second and every later error of the channel
MAX_TRIES: Final = 5  # of a message that may have arrived although the channel has reported an error
_NOTHING: Final = "-"  # `sending` while no message is going out; an announcement that was taken back
STUCK_TEXT: Final = (
    "Eine Nachricht an dich {when} kam vielleicht nicht an, andere schon. Schau bitte selbst "
    "nach: Pläne zeigt dir „zeig“, Erinnerungen zeigt dir „Was weißt du über Erinnerungen?“."
)
_ANSWER: Final = "-"  # in `_Trouble`, for an answer or a nudge: it has only this one try
_KINDS: Final = (  # the place is the number in `sending`
    *("daily", "weekly", "followup", "rhythm", "failed"),
    *("stuck", "expired", "greeting", "sunday"),
)
_LAST: Final[dict[str, receipt.Unasked]] = {
    "daily": "daily",
    "weekly": "weekly",
    "followup": "followup",
    "rhythm": "rhythm",
}

Kind = Literal["daily", "weekly", "followup", "rhythm", "failed", "stuck", "expired", "greeting", "sunday"]
Send = Callable[[Outbound], None]


def may_send(kind: Literal["followup", "rhythm"], counted: int, now: datetime) -> bool:
    """The limit of three a day. The follow-up always goes out, and until the evening one place is kept for it."""
    return kind == "followup" or counted < (MAX_A_DAY if now.time() >= EVENING else MAX_A_DAY - 1)


def _is_this_week(day: str | None, today: date) -> bool:
    """Was that less than seven days ago? A day in the future does not count: the clock was wrong."""
    return day is not None and timedelta(0) <= today - date.fromisoformat(day) < timedelta(days=7)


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

    since: int
    tries: int = 0
    unclear: int = 0
    allowed: int = MAX_TRIES
    was_passed: bool = False  # something else has reached this parent since
    is_alone: bool = False  # and then it failed again: the fault is its own, so only this one waits
    later: int = 0  # until then, if `is_alone`
    is_told: bool = False


@dataclass
class _Trouble:
    """All that has failed since something last reached this parent."""

    messages: set[str] = field(default_factory=set)
    tries: int = 0
    last: int = 0
    later: int = 0  # until then nothing else is tried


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
        copies: Callable[[int], dict[int, str] | None] = lambda now: None,
    ) -> None:
        self._conn, self._channel, self._only = conn, channel, only_address
        self._send, self._end_talk = send, end_talk
        self._trouble: dict[int, _Trouble] = {}  # by member
        self._asked: dict[int, list[tuple[float, str]]] = {}  # member: what wants the one try, and its tries so far
        self._turn: dict[int, str] = {}  # member: what gets it in this round
        self._failing: dict[int, dict[str, _Failing]] = {}  # member: what did not get out to them, by message
        self._broken: set[int] = set()  # their last send has failed: they come last, because one can hang
        self._unclear: dict[int, dict[int, list[int]]] = {}  # member: when a reminder or its nudge may have arrived
        self._next: tuple[Literal["reminder", "nudge"], int] = "reminder", 0  # the one `scheduler.tick` sends now
        self._not_noted: dict[str, int] = {}  # message: how often it was sent although "done" could not be written
        self._people: frozenset[int] | None = None  # the entries about people at the last run of the check-ups
        self._checkups_on: date | None = None
        self._pass_due = True
        self._thinking = thinking
        self._copies = copies  # what is wrong with the backups, see `copies.Watch`
        self._lookahead: Lookahead | None = None
        self._has_sent = False  # in this round
        self._has_begun = False

    # ---- one round -----------------------------------------------------------------------------------------------

    def run(self, now: int) -> None:
        """Reminders first; only their errors reach the caller, which ends moss after three.

        At most one call to Claude, last and only if the round had nothing to send: it can take a minute.
        """
        if not self._has_begun:
            receipt.begin(now)
            self._has_begun = True
        self._has_sent = False
        self._asked, self._turn = {}, {}
        self._remind(now)
        with _caught("end of a question"):
            memory.clear_gathered(self._conn, now - confirm.TTL_SECONDS)
        with _caught("end of what is kept for a day"):
            memory.clear_passing(self._conn, now)
            keep.end_later(self._conn, settling.sunday_of(datetime.fromtimestamp(now, TZ).date()))
        with _caught("end of the pilot"):
            pilot.end(self._conn, now)
        with _caught("end of what the protocol keeps"):
            protocol_file.forget_old(self._conn, now)
        with _caught("end of what the feedback keeps"):
            protocol_file.forget_old_feedback(self._conn, now)
        with _caught("end of the first two weeks"):
            settling.forget_times(self._conn, now)
        with _caught("end of the list of messages"):
            audit.clear_old(self._conn, now)
        at = datetime.fromtimestamp(now, TZ)
        self._propose_checkups(at)
        self._briefings(now, at)
        if self._asked:  # their wait is over: one try for each of them, now that everything has asked for it
            self._turn = {member: min(found, key=lambda one: one[0])[1] for member, found in self._asked.items()}
            self._remind(now)
            self._briefings(now, at)
        if self._pass_due:
            with _caught("pass over the proposals"):
                self._note_asked_by_all(now)
                self._pass_due = False
        if not self._has_sent:
            with _caught("outlook"):
                self._look_ahead(at)

    def _briefings(self, now: int, at: datetime) -> None:
        """Everything but the reminders."""
        if scheduler.in_quiet_hours(now):
            return
        members = self._members()
        for member in members:
            with _caught("greeting"):
                self._greet(member, at)
            with _caught("daily briefing"):
                self._daily(member, at)
            with _caught("weekly briefing"):
                self._weekly(member, at)
            with _caught("question or overview of a Sunday"):
                self._sunday(member, at)
        for member in members:
            with _caught("follow-up or rhythm"):
                self._singles(member, at)
            with _caught("word about a stuck message"):
                self._tell_stuck(member, at)
            with _caught("word about a lapsed offer"):
                self._tell_expired(member, at)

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
        """What may not go now is not claimed either."""
        self._next = kind, number
        return self._may(member, f"{kind}-{number}", now, is_nudge=kind == "nudge")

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
            if not isinstance(exc, NotSent):
                settling.passed(self._conn, member, now)
            raise
        settling.passed(self._conn, member, now)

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
        if owed is None:
            return
        message = f"owed-{owed.sent_at}-{owed.count}"
        row = self._conn.execute(
            "SELECT channel, address FROM member WHERE id = ? AND channel = ? AND active = 1", (member, self._channel)
        ).fetchone()
        if row is None or not self._may(member, message, now):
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
        if is_unasked:
            settling.passed(self._conn, member, now)

    # ---- sending and failing -------------------------------------------------------------------------------------

    def _may(self, member: int, message: str, now: int, *, is_nudge: bool = False) -> bool:
        """May this message go to this parent now?"""

        def is_ahead(later: int) -> bool:  # not after the clock was set back
            return now < later <= now + max(WAITS)

        failing = self._failing.get(member, {})
        found, trouble = failing.get(message), self._trouble.get(member)
        if found is not None and (found.unclear >= found.allowed or is_ahead(found.later)):
            return False
        if trouble is None:
            return True
        if is_ahead(trouble.later):
            is_one = len(trouble.messages) == 1 and trouble.tries >= 2
            return is_one and trouble.last < now and found is None and not is_nudge
        if member not in self._turn:  # after one failure in all it keeps its place; a nudge has one try and comes last
            tries = inf if is_nudge else found.tries if found is not None else int(trouble.tries < 2)
            self._asked.setdefault(member, []).append((tries, message))
        return self._turn.get(member) == message

    def heard(self, member: int) -> None:
        """This parent has written, or the connection is back: what waits is tried now, the rest once more."""
        self._trouble.pop(member, None)
        for found in self._failing.get(member, {}).values():
            found.later = 0
            if found.unclear >= MAX_TRIES:
                found.allowed = MAX_TRIES + 1

    def back(self) -> None:
        """The connection was gone and is there again."""
        for member in {*self._trouble, *self._failing}:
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
            self._broken.add(member)
            self._failed(member, message, now, is_unclear=not isinstance(exc, NotSent))
            raise
        failing = self._failing.get(member, {})
        if message is not None:
            failing.pop(message, None)
        self._broken.discard(member)
        self._trouble.pop(member, None)
        for found in failing.values():
            found.was_passed = True
            if found.unclear >= MAX_TRIES:
                found.allowed = MAX_TRIES + 1

    def _failed(self, member: int, message: str | None, now: int, *, is_unclear: bool) -> None:
        """Who waits now, and how long: this message alone, or everything for this parent."""

        def wait(tries: int) -> int:
            return now + WAITS[min(tries, len(WAITS)) - 1]

        trouble = self._trouble.get(member)
        if message is not None:
            found = self._failing.setdefault(member, {}).setdefault(message, _Failing(now))
            found.tries += 1
            found.unclear += is_unclear
            # only the first one after a success: if the connection is gone again, the next one makes all of them wait
            found.is_alone |= found.was_passed and trouble is None
            if found.is_alone:
                found.later = wait(found.tries)
                self._trouble.setdefault(member, _Trouble())  # the next one that fails now is an outage
                return
        if trouble is None or now > trouble.later + max(WAITS):  # after a quiet hour it begins anew
            trouble = self._trouble[member] = _Trouble()
        trouble.messages.add(message or _ANSWER)
        trouble.tries, trouble.last = trouble.tries + 1, now
        trouble.later = wait(trouble.tries)

    def _tell_stuck(self, member: int, at: datetime) -> None:
        """Others get through, but one message has certainly not gone out three times, or it may have arrived and has
        used up its tries: the parent hears of it, once."""
        if confirm.asked_at(self._conn, member, int(at.timestamp())):  # it would drop the question
            return
        for found in self._failing.get(member, {}).values():
            is_stuck = found.is_alone and found.tries - found.unclear >= len(WAITS)
            is_over = found.was_passed and found.unclear >= found.allowed
            if (is_stuck or is_over) and not found.is_told:

                def done(sent: bool, found: _Failing = found) -> None:
                    found.is_told = True

                when = late._when(datetime.fromtimestamp(found.since, TZ), at)
                self.deliver(member, "stuck", 0, STUCK_TEXT.format(when=when), at, done)
                return

    def _greet(self, member: int, at: datetime) -> None:
        now = int(at.timestamp())
        if not self._is_daily_due(member, at):
            return
        text = chat_over.greeting(self._conn, member, now)

        def done(sent: bool) -> None:
            state.first_contact(self._conn, member, now)

        if text is not None:
            text = below(text, CLAUDE_NOTICE if self._thinking.is_on else "")
            self.deliver(member, "greeting", 0, text, at, done)

    def _tell_expired(self, member: int, at: datetime) -> None:
        now = int(at.timestamp())
        if confirm.lapsed(self._conn, member, now) is None:
            return
        text = chat_over.expired(self._conn, member, now)

        def done(sent: bool) -> None:
            confirm.lapse(self._conn, member, now)

        if text is not None:
            self.deliver(member, "expired", 0, text, at, done)
            memory.scrub(self._conn)

    # ---- the one way out -----------------------------------------------------------------------------------------

    def deliver(
        self, member: int, kind: Kind, number: int, text: str, at: datetime, done: Callable[[bool], None]
    ) -> None:
        """Send one message. `done` notes it: with True once it is out, with False if it is given up."""
        now = int(at.timestamp())
        row = self._conn.execute(
            "SELECT channel, address FROM member WHERE id = ? AND active = 1", (member,)
        ).fetchone()
        if row is None or state.paused_until(self._conn, member, now) is not None:
            return
        message = f"{at.date()}-{member}-{_KINDS.index(kind)}-{number}"
        if not self._may(member, message, now):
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
            thing = number if kind in ("followup", "rhythm") else None
            who = chat_plans.who_question(text)
            receipt.note_text(member, receipt.LastText(_LAST.get(kind, "other"), now, thing, asks_who=who))
            settling.passed(self._conn, member, now)  # a question in this very message is noted by `done`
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

    def _is_daily_due(self, member: int, at: datetime) -> bool:
        morning = scheduler.morning_on(self._conn, member, at.date())
        return scheduler.briefing_due("daily", at, self._day_of(f"daily-{member}"), morning)

    def _daily(self, member: int, at: datetime) -> None:
        key, today = f"daily-{member}", at.date()
        last = self._day_of(key)
        if not self._is_daily_due(member, at):
            return
        try:
            items = agenda.daily(self._conn, member, today, last_daily=last)
            # what takes several days is told once: on its first morning, or on the first one that knows of it
            running = briefing.appointments(self._conn, member, today, today)
            told = memory.marks(self._conn, member, "told")
            dates = [a for a in running if a.day == today or a.number not in told]
            yesterday = today - timedelta(days=1)
            since = min(self._day_of(f"visits-{member}") or yesterday, yesterday)
            question, is_asked = "", False
            with _caught("question after a visit"):  # it reads the list of health words, and nothing else here does
                question = visits.question(self._conn, member, since, int(at.timestamp()))
                is_asked = True
            wrong = self._copies(int(at.timestamp()))
            heard = memory.marks(self._conn, member, "stale")
            news = [number for number in wrong or {} if not _is_this_week(heard.get(number), today)]
            unread = [briefing.calendar_text(self._conn, member, at), *((wrong or {})[number] for number in news)]
            extra = more.daily(self._conn, member, today, last, int(at.timestamp()), is_asked=bool(question))
            free = str(sum(item.block in ("counted", "soon") for item in items))
            # on a Sunday the week says it in the evening
            knows = today.weekday() == 6 or memory.marker(self._conn, f"counted-{member}") == free
            singles = agenda.singles(self._conn, member, today)
            text = briefing.daily_text(
                self._conn,
                member,
                [item for item in items if item.block != "overdue" or item.number not in extra.steps],
                today,
                appointments=dates,
                unread="\n".join(filter(None, unread)),
                visits=question,
                extra=extra.blocks,
                last=extra.last,
                knows=knows,
                evening={item.number for item in singles if item.block == "followup"},
                read_on=min(last or date.min, since),
                beside=self._beside(member),
                usually=self._usually(member, today),
            )
        except Exception as exc:  # the marker stays: once the entry is repaired, nothing is missing
            self._say_failed(member, at, exc, lambda: None)
            return

        def done(sent: bool) -> None:
            self._mark(key, today)
            # what nobody has read, or moss could not ask, comes the next morning
            self._mark(f"visits-{member}", today if sent and is_asked else since)
            if sent and question:
                chat_plans.ask_about_visits(member, int(at.timestamp()), since)
            if wrong is not None:  # what is over is told at once when it comes back
                for number in heard.keys() - wrong.keys():
                    memory.clear_marker(self._conn, f"stale-{member}-{number}")
            if sent:
                for number in news:
                    self._mark(f"stale-{member}-{number}", today)
                memory.set_told(self._conn, member, {a.number for a in running if a.last_day is not None}, today)
                if not knows:
                    memory.set_marker(self._conn, f"counted-{member}", free)
                extra.sent()
                self._pass_due = True  # it may have asked about words

        is_due = any(item.block != "counted" for item in items)
        has_news = bool(is_due or dates or any(unread) or question or extra.sends)
        if has_news or settling.comes_daily(self._conn, member, today):
            if not (has_news or extra.blocks or extra.last):
                counted = "" if knows else briefing.counted_text(len(items))
                waits = False
                with _caught("proposals that wait"):  # a damaged one must not cost the briefing
                    waits = bool(chat_plans.waiting(self._conn, member, int(at.timestamp())))
                # which ones, the week and "Was ist offen?" say: not the same list every morning
                text = below(settling.NO_DATE_TEXT if waits else settling.NOTHING_DUE_TEXT, counted)
            self.deliver(member, "daily", 0, text, at, done)
        else:
            with memory._transaction(self._conn):
                extra, knows = replace(extra, sent=lambda: None), True  # nobody has read it, so no number is noted
                done(True)

    def _weekly(self, member: int, at: datetime) -> None:
        key, today = f"weekly-{member}", at.date()
        last = self._day_of(key)
        if not scheduler.briefing_due("weekly", at, last):
            return
        if last is None:  # the very first one is caught up too, if it does not get out today
            self._mark(key, today - timedelta(days=1))

        later = ""

        def over() -> None:
            self._mark(key, today)
            keep.set_later(self._conn, member, settling.sunday_of(today), later)
            self._pass_due = True

        try:
            asked = memory.marks(self._conn, member, "asked")
            items = self._week_items(member, today, asked)
            tomorrow, sunday = today + timedelta(days=1), date.fromordinal(agenda.week_end(today))
            dates = briefing.appointments(self._conn, member, tomorrow, sunday)
            rest, gap, connections = self._outlook(today, int(at.timestamp()))
            later = briefing.later_text(self._conn, member, rest, settling.sunday_of(today))
            unread = briefing.calendar_text(self._conn, member, at)
            extra = more.weekly(self._conn, member, today, int(at.timestamp()))
            week = briefing.weekly_text(
                self._conn,
                member,
                items,
                today,
                appointments=dates,
                rest=rest,
                connections=connections,
                gap=gap,
                unread=unread,
                extra=extra.blocks,
                beside=self._beside(member),
                usually=self._usually(member, today),
            )
            later = "\n".join(filter(None, (later, week.for_later)))
        except Exception as exc:
            self._say_failed(member, at, exc, over)
            return

        def done(sent: bool) -> None:
            over()
            if not sent:  # nobody was asked anything: the questions come again next week
                return
            for item in (one for one in items if one.number in week.named):
                if item.block == "again":
                    self._mark(f"asked-{member}-{item.number}", today)
                elif item.block == "new":  # of a plan only its title was there: nobody has read it yet
                    self._mark(f"{'announced' if item.kind == 'plan' else 'shown'}-{member}-{item.number}", today)
            free = sum(item.block in ("counted", "soon") for item in items)
            memory.set_marker(self._conn, f"counted-{member}", str(free))
            extra.sent()

        self.deliver(member, "weekly", 0, week.text, at, done)

    def _beside(self, member: int) -> Callable[[briefing.Appointment], str]:
        def beside(found: briefing.Appointment) -> str:
            with _caught("word beside an appointment"):  # the appointment itself must never be missing
                return chat_dates.beside(self._conn, member, found)
            return ""

        return beside

    def _usually(self, member: int, today: date) -> briefing.Usually:
        def usually(item: Item) -> str:
            with _caught("word beside a line"):  # as above
                return sundays.usually(self._conn, member, item, today)
            return ""

        return usually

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
        """A proposal that a week has named counts like one that was read: a week later moss asks for the last time."""
        shown = self._read_or_named(member)
        most = agenda.MAX_NEW
        with _caught("how many proposals by name"):
            most = agenda.most_new(self._conn, member)
        items = agenda.weekly(
            self._conn,
            member,
            today,
            most=0,  # so "new" is only what cannot wait for a week
            shown={(member, number): day for number, day in shown.items()},
            asked={(member, number): date.fromisoformat(day) for number, day in asked.items()},
        )
        # a rule that moss offers has a line of its own; one that a parent has typed is asked about like everything
        own = memory.rules(self._conn, member) & self._by_moss(member)
        kept = [item for item in items if item.number not in own]
        return briefing.named(kept, most, today)

    def _read_or_named(self, member: int) -> dict[int, date]:
        """The day on which this parent has read a proposal, or else the day on which a week has named it."""
        days = {**memory.marks(self._conn, member, "announced"), **memory.marks(self._conn, member, "shown")}
        return {number: date.fromisoformat(day) for number, day in days.items() if day != _NOTHING}

    def _by_moss(self, member: int) -> set[int]:
        """The proposals to remember something that no parent has made."""
        return {e.id for e in memory.entries(self._conn, member, "fact", "proposed") if e.created_by is None}

    def _sunday(self, member: int, at: datetime) -> None:
        """Below the weekly briefing, on the same evening: the first question about moss. On the evening after the next
        one how moss has understood them (`sundays.due`)."""
        if at.time() < EVENING:
            return
        found = sundays.due(self._conn, member, int(at.timestamp()))
        if found is not None:
            # also if it is given up: it may have arrived, and it must not begin anew
            self.deliver(member, "sunday", 0, found.text, at, lambda _: found.sent())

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

            notes: tuple[int, str] | None = None
            if kind == "followup":
                with _caught("question about notes"):  # the steps must never be missing
                    if portions.may_ask(self._conn, member, today):  # else tomorrow
                        notes = chat_plans.notes_question(self._conn, member, now)

            def note(
                counts: bool,
                kind: Literal["followup", "rhythm"] = kind,
                items: list[Item] = items,
                notes: tuple[int, str] | None = notes,
            ) -> None:
                if counts and notes is not None:
                    chat_plans.ask_about_notes(self._conn, member, notes[0], now)
                    portions.has_asked(self._conn, member, today)
                for n, item in enumerate(items):  # one message, so only its first line counts
                    first = counts and n == 0
                    memory.claim_notice(self._conn, member, kind, item.number, today, counts=first, now=now)

            if not may_send(kind, memory.counted(self._conn, member, today), at):
                with memory._transaction(self._conn):
                    note(False)
                continue
            if kind == "followup":
                text = briefing.followup_text(self._conn, member, items, today)
                text = below(text, None if notes is None else notes[1])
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
        """One step of the outlook, and twice a year the far view behind it. The day is noted before the first call: a
        restart never pays for it twice."""
        today, now = at.date(), int(at.timestamp())
        local.here().begin(partial(family.names, self._conn))
        is_due = scheduler.outlook_due(at, self._day_of("outlook")) or self._is_far_due(at)
        if is_due and self._thinking.is_on and self._is_week_due(at) and local.here().is_starting():
            return  # what nobody has asked for waits until the small model can say what has to stay here
        if scheduler.outlook_due(at, self._day_of("outlook")) and self._is_week_due(at):
            with memory._transaction(self._conn):  # another process may have been faster
                if not scheduler.outlook_due(at, self._day_of("outlook")):
                    return
                self._mark("outlook", today)
            with _caught("end of old questions"):
                keep.drop_offered(self._conn, today - far_view.KEPT)
            self._lookahead = Lookahead(self._thinking, today)
            self._lookahead.begin(self._conn, now)
        elif self._lookahead is not None and self._lookahead.day == today and not self._lookahead.is_over:
            if at.time() <= LAST_CALL:
                self._lookahead.step(self._conn, now)
        elif self._thinking.is_on and self._is_far_due(at) and self._is_week_due(at):
            with memory._transaction(self._conn):  # as above
                if not self._is_far_due(at):
                    return
                self._mark("far-tried", today)
            far_view.look(self._conn, self._thinking.far_view, today, now)

    def _is_far_due(self, at: datetime) -> bool:
        return scheduler.far_due(at, self._day_of("far-tried"), self._day_of("far"))

    def _outlook(
        self, today: date, now: int
    ) -> tuple[tuple[Leftover, ...], briefing.Gap | None, tuple[Connection, ...]]:
        """Titles without a plan, why something is missing and what belongs together, for the weekly briefing."""
        with _caught("result of the outlook"):
            ahead = self._lookahead
            if ahead is None or not scheduler.is_of_this_week(ahead.day, today):
                ahead = Lookahead(self._thinking, today)  # after a restart: only the titles, never a call
                ahead.begin(self._conn, now)
            return ahead.result(self._conn)
        return (), "incomplete", ()

    def _note_asked_by_all(self, now: int) -> None:
        """A proposal closes seven days after the last parent who may see it was asked for the second time.

        Only whom this channel reaches: nobody else can be asked, and the proposal would never close.
        """
        waits: dict[int, bool] = {}
        viewer: dict[int, int] = {}
        for member in self._members():
            asked = memory.marks(self._conn, member, "asked").keys()
            read = asked & self._read_or_named(member).keys()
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
