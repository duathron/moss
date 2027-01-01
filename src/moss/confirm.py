"""The member's own `ja` (decision E6, spec section 4): the only chat path that saves, activates or forgets.

`answer` reads the member's pending proposal, consumes it and acts, all in ONE transaction and ONE function. The
proposal is consumed by the member's very next message whatever it says, so no offer lingers and no old `ja` can
save a later offer. `read_answer` is the one place that knows what a yes and a no look like: the whole message, from a
closed list. For what cannot be taken back, and once moss has sent something else since, only a `ja` counts.

The memory (part V3) adds two ways to answer. A bare `ja` or `nein` answers the one short question that `ask` stored,
under the same rules: ten minutes, the very next message. `ja 14` answers proposal 14 for as long as that one is open.
A bare `ja` without a question never activates anything, even if only one proposal is open. No yes activates a plan that
this person has not been shown in full (part V8): the marker `shown-<member>-<number>` says who has seen what.

One question can be about several things at once (`gather`, part W6-0). It is answered like every short question. With
`ask_choice` (part W8-0) the member picks some of up to five things; `chat` gives that answer to `choose`.
"""

import re
import sqlite3
from collections.abc import Callable, Collection, Iterator, Sequence
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from typing import TYPE_CHECKING, Final, Literal

from moss import keep, memory, pilot, receipt, scheduler
from moss.parse import Proposal
from moss.scheduler import TZ, ReminderError
from moss.store import _mark_scrub
from moss.visible import one_form

if TYPE_CHECKING:
    from moss.late import Knew

TTL_SECONDS: Final = 600
MOST_OPTIONS: Final = 5
YES: Final = frozenset({"ja", "Ja", "JA", "ja.", "Ja.", "JA.", "ja!", "Ja!", "JA!"})
NO: Final = frozenset({"nein", "Nein", "NEIN", "nein.", "Nein.", "NEIN.", "nein!", "Nein!", "NEIN!"})
_YES_WORDS: Final = frozenset("ja jo jep jup passt genau richtig stimmt ok okay 👍 ✅".split())
_NO_WORDS: Final = frozenset(("nein", "nee", "ne", "nö", "doch nicht", "lieber nicht", "👎", "❌"))
_BESIDE_JA: Final = frozenset("bitte gern gerne genau klar passt danke mach mache".split())
_BESIDE_NO: Final = frozenset(("danke",))
# What "Passt das so?" invites. A "nicht" never stands in a yes: the message has to be one of these from end to end.
_FITS: Final = r"(?:das |es |so )?(?:passt|stimmt)"
_ALSO_YES: Final = re.compile(
    rf"(?:ja (?:(?:bitte|gern|gerne|genau|klar) )?)?(?:{_FITS}(?: so| alles| alles so| so alles| gut| mir)?"
    r"|genau so|so machen wir es|(?:bitte )?mache? (?:das|es)(?: so)?)(?: bitte| danke)?"
)
_ALSO_NO: Final = re.compile(
    rf"(?:(?:nein|nee|ne|nö) )?(?:{_FITS}(?: so| mir| leider| gar)* nicht(?: so)?|nicht so|so nicht|bitte nicht"
    r"|(?:bitte )?mache? (?:das|es)(?: bitte)? nicht(?: so)?)(?: bitte| danke)?"
)
_LOOKS: Final = re.compile("[\ufe0f\U0001f3fb-\U0001f3ff]")  # the coloured picture and the tone of the skin
_AROUND: Final = re.compile(r"[\s.!,]+")
# `ja 14`: the word, one space, 1 to 9 ASCII digits without a leading zero, at most one closing mark
_NUMBERED: Final = re.compile(r"(ja|Ja|JA|nein|Nein|NEIN) ([1-9][0-9]{0,8})[.!]?")

Outcome = Literal["saved", "discarded", "expired", "past", "failed", "dropped", "none", "unsure"]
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


@dataclass(frozen=True, repr=False)
class Agreed:
    """What the yes to a proposal of Claude did (`agreed.carry`). `done`: a line for each operation, empty if nothing
    was changed: then `differs` says what is not any more as it was, or nothing if it did not work. `can_go_back`:
    `zurück` takes at least one of them back. `stays`: what it does not, with the command that helps, and `way_out`
    these commands alone. `entered`: the appointment for the calendar. `accepted`: the number of the one proposal that
    was accepted, if it is one. `told`: the other parent, if they read of it in the next briefing."""

    done: tuple[str, ...] = ()
    differs: tuple[str, ...] = ()
    can_go_back: bool = False
    stays: tuple[str, ...] = ()
    way_out: tuple[str, ...] = ()
    entered: tuple[keep.Done, ...] = ()
    accepted: int | None = None
    told: str = ""
    is_final: bool = False


# Given by `chat`, because what an operation is stands above this file.
type Carry = Callable[[sqlite3.Connection, int, memory.Proposed, int], Agreed]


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

    `is_new_day`: it came within ten minutes, but after midnight, and a talk ends there.

    `is_private`: what was saved is only for its writer.

    `unsure`: an "ok" where only a `ja` counts. Nothing is done and the question still waits. `for_member`: the other
    parent, who gets what was saved. `chosen`: what became of the things that were picked, see `choose`. `saved_id`: the
    number of what was saved. `agreed`: what the yes to a proposal of Claude did, `proposed`: that proposal, whatever
    the message said.
    """

    outcome: Outcome | EntryOutcome
    due_at: int | None
    action: memory.Action | None = None
    lost: memory.Action | Literal["save"] | None = None
    kind: memory.Kind | None = None
    text: str | None = field(default=None, repr=False)
    title: str | None = field(default=None, repr=False)
    stays: bool = False
    is_new_day: bool = False
    refused: str | None = field(default=None, compare=False, repr=False)
    about: About | None = field(default=None, compare=False)
    entry_id: int | None = field(default=None, compare=False, repr=False)
    step_id: int | None = field(default=None, compare=False, repr=False)
    done: keep.Done | None = field(default=None, compare=False, repr=False)
    for_member: int | None = field(default=None, compare=False)
    chosen: tuple[keep.Chosen, ...] = field(default=(), compare=False, repr=False)
    saved_id: int | None = field(default=None, compare=False, repr=False)
    is_private: bool = field(default=False, compare=False)
    agreed: Agreed | None = field(default=None, compare=False, repr=False)
    proposed: memory.Proposed | None = field(default=None, compare=False, repr=False)


@dataclass(frozen=True)
class Said:
    """`is_plain`: "ja" or "nein" stands in it."""

    yes: bool
    is_plain: bool


def read_answer(text: str) -> Said | None:
    """Is the whole message a yes or a no? Everything around it but `.`, `!` and `,` makes it something else."""
    words = _AROUND.sub(" ", _LOOKS.sub("", one_form(text)).casefold()).split()
    if not words:
        return None
    first, rest, whole = words[0], {*words[1:]}, " ".join(words)
    if first == "ja" and rest <= _BESIDE_JA or (first in _YES_WORDS and not rest) or _ALSO_YES.fullmatch(whole):
        return Said(True, first == "ja")
    if first in _NO_WORDS and rest <= _BESIDE_NO or whole in _NO_WORDS or _ALSO_NO.fullmatch(whole):
        return Said(False, first == "nein")
    return None


def _subject(conn: sqlite3.Connection, member_id: int, asked: memory.Question) -> tuple[About, int | None, int | None]:
    """What the question is about, with the numbers of entry and step.

    This only describes the answer, so it never costs one: about a damaged entry it says what the question itself knows.
    """
    if asked.reminder_id is not None:
        return "alarm", None, None
    if asked.gathered is not None or asked.options:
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


def answer(conn: sqlite3.Connection, member_id: int, text: str, now: int, carry: Carry | None = None) -> Answer:
    """`carry`: carries out a proposal of Claude, in this transaction. Without it a yes to one does nothing."""
    has_lapsed = False
    conn.execute("BEGIN IMMEDIATE")  # outside the try: a busy database raises before any transaction exists
    try:
        result = Answer("none", None)
        reply, said = text.strip(), read_answer(text)
        yes, no = said is not None and said.yes, said is not None and not said.yes
        if said is not None and not said.is_plain:
            if _was_sent_since(conn, member_id, now):  # then an "ok" does not mean what was asked long ago
                has_lapsed = _drop_old(conn, member_id, now)
            if (unsure := _unsure(conn, member_id, said, now)) is not None:
                conn.execute("COMMIT")
                return unsure
        row, question = _open(conn, member_id)
        memory.take_question(conn, member_id)  # consumed whatever comes next, like the offer
        asked, lost = question, None if question is None or yes or no else question.action
        numbered = _NUMBERED.fullmatch(reply)
        if numbered is not None:  # the number itself is the question, asked just now
            yes = numbered[1] in YES
            no = not yes
            asked = memory.Question("activate", now, entry_id=int(numbered[2]))
            if question is not None and (question.action, question.entry_id) == ("activate", asked.entry_id):
                lost = None
        if row is not None:
            _drop_offer(conn, member_id, now)  # consumed whatever comes next
        if asked is not None and (row is None or numbered is not None):
            about, entry_id, step_id = _subject(conn, member_id, asked)  # before anything is done: a yes may delete it
            if not yes and not no:
                result = Answer("dropped", None, lost=lost)
            elif not _still_waits(asked, now) or (asked.gathered and asked.gathered.content is None):
                is_early = _is_alive(asked.asked_at, now) and not (asked.gathered and asked.gathered.content is None)
                result = Answer("entry_expired", None, asked.action, is_new_day=is_early)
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
            elif asked.options:  # `choose` is the way to a yes
                result = Answer("entry_failed", None, asked.action)
            elif asked.gathered is not None and isinstance(asked.gathered.content, memory.Proposed):
                if carry is None:
                    result = Answer("entry_failed", None, asked.action)
                else:
                    agreed = carry(conn, member_id, asked.gathered.content, now)
                    result = Answer("carried_out", None, asked.action, agreed=agreed)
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
            pending_text, due_at, created_at, for_member, private = row
            if yes:
                if question is not None:
                    result = Answer("failed", None)  # two questions at once: nobody knows which one the `ja` means
                elif not 0 <= now - created_at <= TTL_SECONDS:
                    result, has_lapsed = Answer("expired", None), True
                elif due_at <= now:
                    result = Answer("past", None)
                else:
                    result = _save(conn, member_id, pending_text, due_at, for_member, now, private=bool(private))
            elif no:
                result = Answer("discarded", None)
            else:
                result = Answer("dropped", None)
            result = replace(result, about="alarm")
        if question is not None and question.gathered is not None:
            content = question.gathered.content
            result = replace(result, proposed=content if isinstance(content, memory.Proposed) else None)
        conn.execute("COMMIT")
    except BaseException:
        if conn.in_transaction:  # a stop can come right after the COMMIT
            conn.execute("ROLLBACK")
        raise
    if (
        has_lapsed
        or result.agreed is not None
        or result.outcome == "forgotten"
        or (result.done is not None and result.done.kind in ("forget", "care"))
    ):
        memory.scrub(conn)  # not possible inside the transaction; an incomplete one is repeated at the next start
    return result


def _save(
    conn: sqlite3.Connection, member_id: int, text: str, due_at: int, for_member: int | None, now: int, *, private: bool
) -> Answer:
    """What was offered. Only the one for the other parent can be taken back: the own one can be
    forgotten."""
    if for_member is not None and not memory.is_active_member(conn, for_member):
        return Answer("failed", None)
    by = None if for_member is None else member_id
    try:
        at = datetime.fromtimestamp(due_at, TZ)
        number = scheduler.add_reminder(conn, for_member or member_id, text, at, by, private=private)
    except ReminderError, ValueError, OverflowError:
        return Answer("failed", None)
    memory.end_undo(conn, member_id)
    if for_member is not None:
        memory.note_undo(conn, member_id, memory.Undo("remind", copy_id=number), now)
    # stored exactly like this
    return Answer("saved", due_at, text=text, for_member=for_member, saved_id=number, is_private=private)


def _is_alive(asked_at: int, now: int) -> bool:
    return 0 <= now - asked_at <= TTL_SECONDS


def _still_waits(question: memory.Question, now: int) -> bool:
    """A talk with Claude ends at midnight, and its proposal with it."""
    days = {datetime.fromtimestamp(at, TZ).date() for at in (question.asked_at, now)}
    return _is_alive(question.asked_at, now) and (question.action != "talk" or len(days) == 1)


def _drop_offer(conn: sqlite3.Connection, member_id: int, now: int) -> None:
    """The one place where an offer goes, saved or not. Its text must leave the file."""
    gone = conn.execute("DELETE FROM pending WHERE member_id = ? RETURNING text, private", (member_id,)).fetchall()
    for text, private in gone:
        _mark_scrub(conn)
        if private:
            receipt.note_private(member_id, text, now)


def _was_sent_since(conn: sqlite3.Connection, member_id: int, now: int) -> bool:
    """Has moss written something by itself since it asked what still waits?"""
    offered, question = _open(conn, member_id)
    asked = max((at for at in (offered and offered[2], question and question.asked_at) if at is not None), default=now)
    last = receipt.last_text(conn, member_id, now, unasked=True)
    return last is not None and last.at > asked


def _drop_old(conn: sqlite3.Connection, member_id: int, now: int) -> bool:
    """What waits for longer than ten minutes. True if there was a text in it."""
    offered, question = _open(conn, member_id)
    if question is not None and not _still_waits(question, now):
        memory.take_question(conn, member_id)
    if offered is None or _is_alive(offered[2], now):
        return False
    _drop_offer(conn, member_id, now)
    return True


def _unsure(conn: sqlite3.Connection, member_id: int, said: Said, now: int) -> Answer | None:
    """Is a yes or no without "ja" or "nein" too little for what waits?"""
    offered, question = _open(conn, member_id)
    if question is not None:
        gathered = None if question.gathered is None else question.gathered.kind
        content = None if question.gathered is None else question.gathered.content
        is_final = "forget" in (question.action, gathered) or (
            isinstance(content, memory.Proposed) and content.is_final
        )
        if said.yes and is_final and _still_waits(question, now):
            about, entry_id, step_id = _subject(conn, member_id, question)
            return Answer("unsure", None, "forget", about=about, entry_id=entry_id, step_id=step_id)
    elif offered is not None and receipt.came_between(conn, member_id, offered[2], now):
        return Answer("unsure", None, text=offered[0], about="alarm")
    return None


def lapse(conn: sqlite3.Connection, member_id: int, now: int) -> bool:
    """The offer goes if its ten minutes are over, and its text with it. True if it did."""
    with memory._transaction(conn):
        offered = _open(conn, member_id)[0]
        if offered is None or _is_alive(offered[2], now):
            return False
        _drop_offer(conn, member_id, now)
    if not conn.in_transaction:
        memory.scrub(conn)
    return True


def lapsed(conn: sqlite3.Connection, member_id: int, now: int) -> tuple[str, int, int | None] | None:
    """Text, due time and other parent of an offer whose ten minutes are over. Changes nothing."""
    offered = _open(conn, member_id)[0]
    return None if offered is None or _is_alive(offered[2], now) else (offered[0], offered[1], offered[3])


def offer(
    conn: sqlite3.Connection,
    member_id: int,
    proposal: Proposal,
    now: int,
    for_member: int | None = None,
    *,
    private: bool = False,
) -> None:
    """`for_member`: it is for the other parent. It takes the place of an older offer. `private`: it comes from
    something private. What the message itself says of that `chat` notes for every offer (`keep_offer_private`)."""
    _drop_offer(conn, member_id, now)
    conn.execute(
        "INSERT INTO pending (member_id, text, due_at, created_at, for_member, private) VALUES (?, ?, ?, ?, ?, ?)",
        (member_id, proposal.text, int(proposal.at.timestamp()), now, for_member, private),
    )


@dataclass(frozen=True, repr=False)
class Offered:
    text: str
    due_at: int
    asked_at: int
    for_member: int | None
    is_private: bool


def offered(conn: sqlite3.Connection, member_id: int, now: int) -> Offered | None:
    """The offer that still waits for its yes. Changes nothing."""
    row = _open(conn, member_id)[0]
    return None if row is None or not _is_alive(row[2], now) else Offered(*row[:4], bool(row[4]))


def keep_offer_private(conn: sqlite3.Connection, member_id: int) -> None:
    """The parent has said that what is offered is private, so what is saved will be too."""
    conn.execute("UPDATE pending SET private = 1 WHERE member_id = ?", (member_id,))


def ask_choice(conn: sqlite3.Connection, member_id: int, options: Sequence[memory.Option], now: int) -> bool:
    """moss is about to show these things, one to five, numbered from 1. They wait for the very next message, for ten
    minutes. False, and nothing noted, if one of them is not there for this member or does not fit its action."""
    options = tuple(replace(one, place=n) for n, one in enumerate(options, 1))
    if not 1 <= len(options) <= MOST_OPTIONS:
        return False
    question = memory.Question("choice", now, options=options, size=len(options))
    return memory.put_question(conn, member_id, question)


def asked_choice(conn: sqlite3.Connection, member_id: int) -> memory.Question | None:
    """The choice that waits, also if its ten minutes are over. Changes nothing."""
    question = _open(conn, member_id)[1]
    return question if question is not None and question.options else None


def asks_about_a_word(conn: sqlite3.Connection, member_id: int) -> bool:
    """Is the short question whether a word is an ordinary one? Changes nothing."""
    question = _open(conn, member_id)[1]
    return question is not None and _subject(conn, member_id, question)[0] == "word"


def thoughts_asked_about(conn: sqlite3.Connection, member_id: int, *, for_both: bool = False) -> tuple[str, ...]:
    """What was on their mind, if the short question is whether moss shall keep it. Changes nothing. `for_both`: instead
    what is done, if the question is whether the other parent shall read it too."""
    question = _open(conn, member_id)[1]
    if question is None or question.gathered is None or question.gathered.kind != "thoughts":
        return ()
    return tuple(map(str, question.gathered.content or ())) if question.gathered.for_both is for_both else ()


def asks_about_a_talk(conn: sqlite3.Connection, member_id: int) -> memory.Proposed | None:
    """What Claude has proposed last, also if its ten minutes are over. Changes nothing."""
    question = _open(conn, member_id)[1]
    content = None if question is None or question.gathered is None else question.gathered.content
    return content if isinstance(content, memory.Proposed) else None


def asks_about_thoughts(conn: sqlite3.Connection, member_id: int) -> bool:
    return bool(thoughts_asked_about(conn, member_id))


def choice(conn: sqlite3.Connection, member_id: int, now: int) -> tuple[tuple[memory.Option, ...], int] | None:
    """What waits to be chosen from, and how many things were shown: one that was deleted since is missing. Changes
    nothing. None: nothing, or not any more."""
    question = asked_choice(conn, member_id)
    if question is None or not _is_alive(question.asked_at, now):
        return None
    return question.options, question.size


def choose(
    conn: sqlite3.Connection,
    member_id: int,
    places: Collection[int],
    now: int,
    then: Callable[[Sequence[keep.Chosen]], None] | None = None,
) -> Answer:
    """These places of the choice are carried out, all in one transaction, and the choice is over. Without a place
    nothing is changed: `kept`. `carried_out` has what became of each in `chosen`. `then` runs in the same transaction:
    if it fails, nothing is changed either."""
    with memory._transaction(conn):
        waiting = choice(conn, member_id, now)
        memory.take_question(conn, member_id)
        if waiting is None or not memory.is_active_member(conn, member_id):
            return Answer("entry_expired" if waiting is None else "entry_failed", None, "choice", about="gathered")
        if not places:
            return Answer("kept", None, "choice", about="gathered")
        picked = [one for one in waiting[0] if one.place in places]
        if picked == [waiting[0][0]]:  # the first guess of moss was right
            pilot.add(conn, now, "asked_needless")
        chosen = tuple(keep.carry_out_options(conn, member_id, picked, now))
        if then is not None:
            then(chosen)
    memory.scrub(conn)
    return Answer("carried_out", None, "choice", about="gathered", chosen=chosen)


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


# text, due time, when it was offered, the other parent if it is for them, and whether it is private
type _Offered = tuple[str, int, int, int | None, int]


def _open(conn: sqlite3.Connection, member_id: int) -> tuple[_Offered | None, memory.Question | None]:
    """The offer and the short question of this member, only read: every message comes by here."""
    row = conn.execute(
        "SELECT text, due_at, created_at, for_member, private FROM pending WHERE member_id = ?", (member_id,)
    ).fetchone()
    return row, memory.waiting_question(conn, member_id)


def _replace(
    conn: sqlite3.Connection, member_id: int, offered: _Offered | None, question: memory.Question | None
) -> None:
    """Exactly this waits for the member afterwards, with the times it had. All of it or an error."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        memory.take_question(conn, member_id)
        _drop_offer(conn, member_id, 0)
        if offered is not None:
            conn.execute(
                "INSERT INTO pending (member_id, text, due_at, created_at, for_member, private) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (member_id, *offered),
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
    held = _held.get(member_id)
    times = (
        None if offered is None else offered[2],
        None if question is None else question.asked_at,
        held.at if held is not None and held.by_yes else None,
    )
    return tuple(at for at in times if at is not None and 0 <= now - at <= TTL_SECONDS)


def yes_to(text: str) -> int | None:
    """The number in a `ja 14`."""
    numbered = _NUMBERED.fullmatch(text.strip())
    return int(numbered[2]) if numbered is not None and numbered[1] in YES else None


def waits_for_more_than(conn: sqlite3.Connection, member_id: int, entries: Collection[int]) -> bool:
    """Does an offer or a short question wait that is not about one of these entries? Changes nothing."""
    offer, question = _open(conn, member_id)
    return offer is not None or (question is not None and question.entry_id not in entries)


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


# ---- "Soll ich Claude trotzdem fragen?" ----------------------------------------------------------------------------


@dataclass(frozen=True, repr=False)
class Held:
    """A message that only the small model keeps on this device, so this parent may release it. `at`: when it was
    written, and when moss has asked. `by_yes`: a yes releases it. If not, something else waits for the yes, and only
    the command `frag Claude` does. `thought`: after a no it offers to keep the message as a thought, where moss can."""

    text: str
    at: int
    by_yes: bool
    thought: Callable[[int], str | None] | None = None


_held: dict[int, Held] = {}  # only in memory: the text is in no file


def hold(member_id: int, held: Held) -> None:
    _held[member_id] = held


def held(member_id: int) -> Held | None:
    """What this parent can release with their next message. Changes nothing."""
    return _held.get(member_id)


def let_held_go(member_id: int) -> None:
    """It stays here: another message has come, or moss has said something else since."""
    _held.pop(member_id, None)


def release(
    conn: sqlite3.Connection, member_id: int, text: str, now: int, knew: Knew | None, *, is_order: bool
) -> tuple[Literal["yes", "no", "late", "new day", "crossed"], Held] | None:
    """What this message says to the question whether Claude may read the one before. It is over with this message,
    whatever it says, but for an order that has crossed the question. None: the message is about something else.
    `is_order`: it is the command."""
    if (asked := _held.get(member_id)) is None:
        return None
    if is_order and knew is not None and not knew.text(asked.at):
        return "crossed", asked
    let_held_go(member_id)
    said = read_answer(text)
    if not is_order:
        if said is None or not asked.by_yes or (knew is not None and not knew.text(asked.at)):
            return None
        if not said.yes:
            return "no", asked
        if not said.is_plain and receipt.came_between(conn, member_id, asked.at, now):
            return None
    if not _is_alive(asked.at, now):
        return "late", asked
    is_today = datetime.fromtimestamp(asked.at, TZ).date() == datetime.fromtimestamp(now, TZ).date()
    return "yes" if is_today else "new day", asked


def drop_since(conn: sqlite3.Connection, member_id: int, begun: int) -> None:
    """What moss has asked from `begun` on stood in an answer that did not get out: no `ja` may reach it."""
    if (asked := _held.get(member_id)) is not None and asked.at >= begun:
        let_held_go(member_id)
    offered, question = _open(conn, member_id)
    if offered is not None and offered[2] >= begun:
        _drop_offer(conn, member_id, begun)
    if question is not None and question.asked_at >= begun:
        memory.take_question(conn, member_id)


def drop_question(conn: sqlite3.Connection, member_id: int) -> None:
    """moss sends this member something unasked: a `ja` from now on must not reach the older question."""
    let_held_go(member_id)
    memory.take_question(conn, member_id)
