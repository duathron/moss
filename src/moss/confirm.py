"""The member's own `ja` (decision E6, spec section 4): the only chat path that saves, activates or forgets.

`answer` reads the member's pending proposal, consumes it and acts, all in ONE transaction and ONE function. The
proposal is consumed by the member's very next message whatever it says, so no offer lingers and no old `ja` can
save a later offer. A `ja` is a strict literal: no case folding beyond the listed forms, no Unicode normalisation.

The memory (part V3) adds two ways to answer. A bare `ja` or `nein` answers the one short question that `ask` stored,
under the same rules: ten minutes, the very next message. `ja 14` answers proposal 14 for as long as that one is open.
A bare `ja` without a question never activates anything, even if only one proposal is open. No yes activates a plan that
this person has not been shown in full (part V8): the marker `shown-<member>-<number>` says who has seen what.

One question can be about several things at once (`gather`, part W6-0). It is answered like every short question.
"""

import re
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from typing import Final, Literal

from moss import keep, memory, scheduler
from moss.parse import Proposal
from moss.scheduler import TZ, ReminderError

TTL_SECONDS: Final = 600
YES: Final = frozenset({"ja", "Ja", "JA", "ja.", "Ja.", "JA.", "ja!", "Ja!", "JA!"})
NO: Final = frozenset({"nein", "Nein", "NEIN", "nein.", "Nein.", "NEIN.", "nein!", "Nein!", "NEIN!"})
# `ja 14`: the word, one space, 1 to 9 ASCII digits without a leading zero, at most one closing mark
_NUMBERED: Final = re.compile(r"(ja|Ja|JA|nein|Nein|NEIN) ([1-9][0-9]{0,8})[.!]?")

Outcome = Literal["saved", "discarded", "expired", "past", "failed", "dropped", "none"]
# About an entry, a step or something to forget. `kept` is the no to a question that is not about a proposal.
# `unseen`: the yes to a plan this person has not been shown in full. `carried_out`: the yes to several things.
EntryOutcome = Literal[
    "activated",
    "rejected",
    "forgotten",
    "step_changed",
    "step_finished",
    "step_past",
    "kept",
    "not_open",
    "entry_past",
    "entry_expired",
    "entry_failed",
    "unseen",
    "carried_out",
]
# `word` is an entry too. `alarm` is a reminder: a scan keeps the name of that table out of the strings of this file.
About = Literal["entry", "step", "word", "alarm", "gathered"]
_DECIDED: Final[dict[str, EntryOutcome]] = {
    "activated": "activated",
    "rejected": "rejected",
    "not_open": "not_open",
    "past": "entry_past",
    "failed": "entry_failed",
}
_STEP: Final[dict[str, EntryOutcome]] = {
    "changed": "step_changed",
    "finished": "step_finished",
    "past": "step_past",
    "refused": "entry_failed",
    "unknown": "entry_failed",
}


@dataclass(frozen=True)
class Answer:
    """`action`: what the answered short question was about. `lost`: what this message left unanswered and therefore
    undone, a short question or (`save`) an offer that waited while `ja 14` came. Contents never show in `repr`.

    `about` and the numbers say what was answered, let go or came too late; they are None only for `none`. If an offer
    and a short question waited at once, they are about the offer; with `ja 14` always about entry 14. A step has the
    number of its plan too (None if that plan is damaged), an `alarm` has none. A number this person may not see looks
    like one that never existed: an `entry` with the number that was typed. `ja 3` with the number of an open step
    decides nothing: `not_open`, about this step. `==` leaves these three out, it compares what happened.

    `done`: what the yes to several things did, only with `carried_out`; such a question has no number of its own.

    `stays`: the no was to a change, and the entry `text` is still there as it was. `refused`: what the change had made
    of it.
    """

    outcome: Outcome | EntryOutcome
    due_at: int | None
    action: memory.Action | None = None
    lost: memory.Action | Literal["save"] | None = None
    kind: memory.Kind | None = None
    text: str | None = field(default=None, repr=False)
    title: str | None = field(default=None, repr=False)
    stays: bool = False
    refused: str | None = field(default=None, compare=False, repr=False)
    about: About | None = field(default=None, compare=False)
    entry_id: int | None = field(default=None, compare=False, repr=False)
    step_id: int | None = field(default=None, compare=False, repr=False)
    done: keep.Done | None = field(default=None, compare=False, repr=False)


def _subject(conn: sqlite3.Connection, member_id: int, asked: memory.Question) -> tuple[About, int | None, int | None]:
    """What the question is about, with the numbers of entry and step.

    This only describes the answer, so it never costs one: about a damaged entry it says what the question itself knows.
    """
    if asked.reminder_id is not None:
        return "alarm", None, None
    if asked.gathered is not None:
        return "gathered", None, None
    head: memory.Entry | None = None
    try:
        if asked.step_id is not None:
            at = memory.find_step(conn, member_id, asked.step_id)
            head = None if at is None else at[0]
        elif asked.entry_id is not None:
            head = memory.entry(conn, member_id, asked.entry_id)
            if head is None and asked.action == "activate":  # `ja 3`, and 3 is a step
                at = memory.find_step(conn, member_id, asked.entry_id)
                if at is not None and (at[0].status, at[2].status) == ("active", "open"):
                    return "step", at[0].id, asked.entry_id
    except Exception:
        if not conn.in_transaction:  # not a damaged entry: SQLite itself has undone everything
            raise
    if asked.step_id is not None:
        return "step", None if head is None else head.id, asked.step_id
    return "word" if head is not None and head.kind == "word" else "entry", asked.entry_id, None


def can_answer(entry: memory.Entry, plan: memory.Plan, now: int) -> bool:
    """Can a parent still say yes to this proposal? As `memory.activate` decides."""
    return memory.is_open(entry, now) and not memory._is_past(
        plan.target_on if plan.end_on is None else plan.end_on, now
    )


def _is_unseen(conn: sqlite3.Connection, member_id: int, number: int, now: int) -> bool:
    """Would the yes activate a plan that this person has not read? Any other number gets the answer of `activate`."""
    found = memory.entry(conn, member_id, number)
    if found is None or not isinstance(found.content, memory.Plan) or not can_answer(found, found.content, now):
        return False
    return memory.marker(conn, f"shown-{member_id}-{number}") is None


def answer(conn: sqlite3.Connection, member_id: int, text: str, now: int) -> Answer:
    conn.execute("BEGIN IMMEDIATE")  # outside the try: a busy database raises before any transaction exists
    try:
        result = Answer("none", None)
        row = conn.execute("SELECT text, due_at, created_at FROM pending WHERE member_id = ?", (member_id,)).fetchone()
        question = memory.take_question(conn, member_id)  # consumed whatever comes next, like the offer
        reply = text.strip()
        yes, no = reply in YES, reply in NO
        asked, lost = question, None if question is None or yes or no else question.action
        numbered = _NUMBERED.fullmatch(reply)
        if numbered is not None:  # the number itself is the question, asked just now
            yes = numbered[1] in YES
            no = not yes
            asked = memory.Question("activate", now, entry_id=int(numbered[2]))
            if question is not None and (question.action, question.entry_id) == ("activate", asked.entry_id):
                lost = None
        if row is not None:
            conn.execute("DELETE FROM pending WHERE member_id = ?", (member_id,))  # consumed whatever comes next
        if asked is not None and (row is None or numbered is not None):
            about, entry_id, step_id = _subject(conn, member_id, asked)  # before anything is done: a yes may delete it
            if not yes and not no:
                result = Answer("dropped", None, lost=lost)
            elif not 0 <= now - asked.asked_at <= TTL_SECONDS or (asked.gathered and asked.gathered.content is None):
                result = Answer("entry_expired", None, asked.action)
            elif not memory.is_active_member(conn, member_id):
                result = Answer("entry_failed", None, asked.action)
            elif (
                asked.action == "activate"
                and asked.entry_id is not None
                and yes
                and _is_unseen(conn, member_id, asked.entry_id, now)
            ):
                result = Answer("unseen", None, asked.action)
            elif asked.action == "activate" and asked.entry_id is not None:
                if yes:
                    decision = memory.activate(conn, member_id, asked.entry_id, now)
                else:
                    decision = memory.reject(conn, member_id, asked.entry_id, now)
                result = Answer(_DECIDED[decision.outcome], None, asked.action, kind=decision.kind, text=decision.label)
                if decision.stays:
                    result = replace(result, stays=True, refused=decision.refused)
            elif no:
                result = Answer("kept", None, asked.action)
            elif asked.gathered is not None:
                done = keep.carry_out(conn, member_id, asked.gathered, now)
                result = Answer("carried_out", None, asked.action, done=done)
            elif asked.action == "forget":
                gone = memory.forget(conn, member_id, entry_id=asked.entry_id, reminder_id=asked.reminder_id)
                result = Answer("forgotten" if gone else "entry_failed", None, asked.action)
            elif asked.step_id is not None:
                step = memory.change_step(
                    conn,
                    member_id,
                    asked.step_id,
                    asked.action,
                    now,
                    due_on=asked.due_on,
                    owner=asked.owner,
                    assignee=asked.assignee,
                )
                result = Answer(_STEP[step.outcome], None, asked.action, text=step.text, title=step.title)
            result = replace(result, about=about, entry_id=entry_id, step_id=step_id)
            if numbered is not None:
                result = replace(result, lost="save" if row is not None else lost)
        elif row is not None:
            pending_text, due_at, created_at = row
            if reply in YES:
                if question is not None:
                    result = Answer("failed", None)  # two questions at once: nobody knows which one the `ja` means
                elif not 0 <= now - created_at <= TTL_SECONDS:
                    result = Answer("expired", None)
                elif due_at <= now:
                    result = Answer("past", None)
                else:
                    try:
                        scheduler.add_reminder(conn, member_id, pending_text, datetime.fromtimestamp(due_at, TZ))
                        result = Answer("saved", due_at, text=pending_text)  # stored exactly like this
                    except ReminderError, ValueError, OverflowError:
                        result = Answer("failed", None)
            elif reply in NO:
                result = Answer("discarded", None)
            else:
                result = Answer("dropped", None)
            result = replace(result, about="alarm")
        conn.execute("COMMIT")
    except BaseException:
        if conn.in_transaction:  # a stop can come right after the COMMIT
            conn.execute("ROLLBACK")
        raise
    if result.outcome == "forgotten" or (result.done is not None and result.done.kind in ("forget", "care")):
        memory.scrub(conn)  # not possible inside the transaction; an incomplete one is repeated at the next start
    return result


def offer(conn: sqlite3.Connection, member_id: int, proposal: Proposal, now: int) -> None:
    conn.execute(
        "INSERT INTO pending (member_id, text, due_at, created_at) VALUES (?, ?, ?, ?) "
        "ON CONFLICT(member_id) DO UPDATE SET text = excluded.text, due_at = excluded.due_at, "
        "created_at = excluded.created_at",
        (member_id, proposal.text, int(proposal.at.timestamp()), now),
    )


def ask(
    conn: sqlite3.Connection,
    member_id: int,
    action: memory.Action,
    now: int,
    *,
    entry_id: int | None = None,
    step_id: int | None = None,
    reminder_id: int | None = None,
    due_on: date | None = None,
    owner: memory.Owner | None = None,
    assignee: int | None = None,
) -> bool:
    """Note the short question moss is about to ask, only ever as the reply to a message of this member.

    False, and nothing noted, for a target that does not exist or that this person may not see, and for an action
    that does not fit the target, the values or the day.
    """
    question = memory.Question(action, now, entry_id, step_id, reminder_id, due_on, owner, assignee)
    return memory.put_question(conn, member_id, question)


def gather(conn: sqlite3.Connection, member_id: int, gathered: memory.Gathered, now: int) -> bool:
    """As `ask`, for one yes to several things. False, and nothing noted, if the content does not fit its kind.

    Whether the targets are there is looked at when the yes comes, and only then (`keep.carry_out`).
    """
    if gathered.content is None:
        return False
    return memory.put_question(conn, member_id, memory.Question(gathered.kind, now, gathered=gathered))


def gathers(conn: sqlite3.Connection, member_id: int) -> bool:
    """Does a question of `gather` wait for this member? Changes nothing."""
    question = _open(conn, member_id)[1]
    return question is not None and question.gathered is not None


def _open(conn: sqlite3.Connection, member_id: int) -> tuple[tuple[str, int, int] | None, memory.Question | None]:
    """The offer and the short question of this member, only read: every message comes by here."""
    row = conn.execute("SELECT text, due_at, created_at FROM pending WHERE member_id = ?", (member_id,)).fetchone()
    return row, memory.waiting_question(conn, member_id)


def _replace(
    conn: sqlite3.Connection, member_id: int, offered: tuple[str, int, int] | None, question: memory.Question | None
) -> None:
    """Exactly this waits for the member afterwards, with the times it had. All of it or an error."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        memory.take_question(conn, member_id)
        conn.execute("DELETE FROM pending WHERE member_id = ?", (member_id,))
        if offered is not None:
            conn.execute(
                "INSERT INTO pending (member_id, text, due_at, created_at) VALUES (?, ?, ?, ?)", (member_id, *offered)
            )
        if question is not None and not memory.put_question(conn, member_id, question):
            raise RuntimeError("the question fits no more")
        conn.execute("COMMIT")
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise


def asked_at(conn: sqlite3.Connection, member_id: int, now: int) -> tuple[int, ...]:
    """When moss has asked what still waits for the yes or no of this member. Changes nothing."""
    offered, question = _open(conn, member_id)
    times = (None if offered is None else offered[2], None if question is None else question.asked_at)
    return tuple(at for at in times if at is not None and 0 <= now - at <= TTL_SECONDS)


def yes_to(text: str) -> int | None:
    """The number in a `ja 14`."""
    numbered = _NUMBERED.fullmatch(text.strip())
    return int(numbered[2]) if numbered is not None and numbered[1] in YES else None


def waiting(conn: sqlite3.Connection, member_id: int) -> bool:
    """Does an offer or a short question wait for the next message of this member? Changes nothing."""
    return _open(conn, member_id) != (None, None)


@contextmanager
def undone_on_error(conn: sqlite3.Connection, member_id: int) -> Iterator[None]:
    """If the block raises, what it asked is taken back: its text never got to the parent, so no yes may reach it.

    An open transaction is rolled back, and the offer and the question of this member are again those from before, with
    their old times. If one of them cannot come back, both are cleared: rather a lost question than a hidden one. What
    the block has stored elsewhere stays, and its error goes on. Not inside a transaction of the caller, which would be
    rolled back with it.

    Conditions: only one thread writes for the chat (a question another one drops meanwhile would come back), and the
    block never calls `answer` (an offer it has saved would come back). If the database cannot be written while this
    cleans up, the question of the block stays until the next message or until it expires.
    """
    if conn.in_transaction:
        raise RuntimeError("a transaction is open")
    before = _open(conn, member_id)
    try:
        yield
    except BaseException:
        with suppress(Exception):  # the first error goes on
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            try:
                if _open(conn, member_id) != before:
                    _replace(conn, member_id, *before)
            except Exception:
                _replace(conn, member_id, None, None)
        raise


def drop_since(conn: sqlite3.Connection, member_id: int, begun: int) -> None:
    """What moss has asked from `begun` on stood in an answer that did not get out: no `ja` may reach it."""
    offered, question = _open(conn, member_id)
    if offered is not None and offered[2] >= begun:
        conn.execute("DELETE FROM pending WHERE member_id = ?", (member_id,))
    if question is not None and question.asked_at >= begun:
        memory.take_question(conn, member_id)


def drop_question(conn: sqlite3.Connection, member_id: int) -> None:
    """moss sends this member something unasked: a `ja` from now on must not reach the older question."""
    memory.take_question(conn, member_id)
