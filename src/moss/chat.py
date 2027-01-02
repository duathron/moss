"""Chat path of a member's message: answer what is open, pause, hand it to its owner, or propose something new.

Nothing here saves anything new: only `confirm.answer` does, and only for a yes as the very next message or for a `ja
14` with the number of an open proposal. What is stored already can change at once, if the message names it clearly
(`erledigt 8`, `chat_match`), and `zurück` takes that back (`chat_back`). One message is one operation for `zurück`.
No log line carries a text, an address or an id.

First of all `switch.is_for_code` decides who answers. What is no exact command, no answer to an open question and does
not have to stay here goes to Claude (`talk.answer`), and what Claude proposes waits for a yes like any question. If
nobody can ask Claude, or the request is lost, the order below goes on as if nobody had tried, and sends nothing more.

Order (binding): `protocol.answer`, the yes or no to `melden`; `visits.answer`, a simple answer to the
question after a doctor, if nothing else waits; `sundays.answer`, the same for a question of the first two weeks;
`_only_a_wish`, "das ist privat" about the last offer or save; `chat_plans.notes_answer`, the same for the question
in the evening about notes; `chat_talk.belongs` and `chat_talk.not_any_more`, for the talk about a proposal;
the answer to a choice; `erledigt` while something is asked, which lets no question go;
`chat_talk.all_yes`, "alle ja" to a proposal; the yes or no; `chat_talk.answers`, to the questions of a proposal;
`protocol.claim`; `Pause`, `Weiter` and `später ...`; `zurück`; `settling.to_the_head`, a mistyped `Kopf leeren`;
`more.first`; `chat_plans.claim`; `ok` and `erledigt`; `chat_facts.claim`; `more.last`; `sundays.not_understood`;
`brain.understand`, and for another intent its owner. If nobody claims a message, it is as
if they were not asked. Below the answer stands the next question of the first day (`sundays.go_on`).

Everything that only shapes the reply runs BEFORE `confirm.answer`, so a failure there decides nothing and the offer
stays pending. After `answer` has committed, the database calls are the ones that ARE the requested action
(`state.pause`, `state.resume`, `confirm.offer`, `receipt.settle`, `claim`, `handle`); a failure in one of those
propagates (no reply, the app audits `handler_failed`) and can never hide a committed save. The one exception are the
additions (`after`, `ask_word`, `show_unseen`, `offer`): the reply is fixed before them, and `_safely` drops their
errors. A call into `more`, `chat_plans` or `chat_facts` that raises leaves no question behind that nobody has read
(`confirm.undone_on_error`).
"""

import logging
import re
import sqlite3
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager, suppress
from copy import copy
from dataclasses import dataclass, replace
from datetime import date, datetime
from functools import partial
from types import MappingProxyType
from typing import TYPE_CHECKING, Final, Literal

from moss import (
    agreed,
    brain,
    chat_ask,
    chat_back,
    chat_choice,
    chat_dates,
    chat_enter,
    chat_facts,
    chat_family,
    chat_forms,
    chat_kind,
    chat_known,
    chat_match,
    chat_over,
    chat_plans,
    chat_state,
    chat_talk,
    confirm,
    family,
    feedback,
    keep,
    local,
    memory,
    operations,
    pilot,
    protocol,
    receipt,
    scheduler,
    settling,
    state,
    store,
    sundays,
    switch,
    talk,
    talk_check,
    thinking,
    visits,
    when,
)
from moss import more as parts
from moss.channel import Inbound, Outbound
from moss.cli_text import (
    ACTIVATED_TEXTS,
    ALREADY_LATER_AT_TEXT,
    ALREADY_LATER_TEXT,
    ASK_TEXT,
    BEFORE_ALARM_TEXT,
    BEFORE_ANSWER_TEXT,
    BEFORE_QUESTION_TEXT,
    CHANGE_REJECTED_TEXT,
    CLAUDE_NOTICE,
    CROSSED_QUESTION_TEXT,
    CROSSED_TEXT,
    DAMAGED_TEXT,
    DISCARDED_TEXT,
    DONE_SO_TEXT,
    DOWN_TEXT,
    DROPPED_PREFIX,
    ENTRY_EXPIRED_PREFIX,
    ENTRY_FAILED_TEXT,
    ENTRY_PAST_TEXT,
    EXPIRED_TEXT,
    FAILED_TEXT,
    FIRST_CONTACT_TEXT,
    FORGET_HINT,
    FORGOTTEN_TEXT,
    GATHERED_TEXT,
    HEALTH_LONG_TEXT,
    HEALTH_TEXT,
    HELP_ALL_TEXT,
    HELP_TEXT,
    HOUR_OR_HOUSE_TEXT,
    KEPT_PRIVATE_TEXT,
    LAPSED_TEXT,
    LATER_FAILED_TEXT,
    LATER_TEXT,
    LEFT_TEXT,
    NEW_DAY_PREFIX,
    NO_TEXT_TEXT,
    NO_TIME_FOR_TEXT,
    NO_TIME_TEXT,
    NOT_AGREED_TEXT,
    NOT_NOTED_TEXT,
    NOT_OPEN_TEXT,
    NOT_PAUSED_TEXT,
    NOTHING_KNOWN_TEXT,
    NOTHING_OPEN_TEXT,
    ONLY_YOU_TEXT,
    OPEN_NOTE,
    PAST_TEXT,
    PAUSE_HINT_TEXT,
    PAUSE_NOTE,
    PAUSED_TEXT,
    PLAN_FINISHED_NOTE,
    PLANNED_TEXT,
    QUOTA_TEXT,
    QUOTED_GONE_TEXT,
    QUOTED_SEVERAL_TEXT,
    RECEIPT_TEXT,
    REJECTED_TEXTS,
    RELEASE_HINT,
    RELEASE_KEPT_TEXT,
    RELEASE_LATE_TEXT,
    RELEASE_NOTHING_TEXT,
    RELEASE_OVER_TEXT,
    RELEASE_REFUSED_TEXT,
    RELEASE_TEXT,
    RESUMED_TEXT,
    SAVED_FOR_TEXT,
    SAVED_TEXT,
    SNOOZE_UNCLEAR_TEXT,
    STAYS_HERE_LONG_TEXT,
    STAYS_HERE_TEXT,
    STAYS_STORED_TEXT,
    STEP_NUMBER_TEXT,
    STEP_PAST_TEXT,
    STEP_TEXTS,
    STILL_ASKED_TEXT,
    TWO_REMINDERS_TEXT,
    UNCLEAR_ALARM_TEXT,
    UNDONE_TEXTS,
    UNKNOWN_AGAIN_TEXT,
    UNKNOWN_TEXT,
    UNSURE_ALARM_TEXT,
    UNSURE_FORGET_TEXT,
    WELCOME_TEXT,
    WHAT_HOUR_TEXT,
    WITH_YOU_TEXT,
    quote,
)
from moss.operations import Act
from moss.parse import Proposal, Unclear, snooze
from moss.privacy import Name
from moss.scheduler import TZ
from moss.structure import below
from moss.visible import one_form

if TYPE_CHECKING:
    from moss.late import Knew

log = logging.getLogger(__name__)

# Sends a message before the answer; without it only that message is missing. It names no recipient: whoever calls
# `respond` binds it for each message to the person who wrote that message.
SendNow = Callable[[str], object] | None

# The one owner of every intent `brain` hands on.
OWNERS: Final = {intent: owner for owner in (chat_plans, chat_facts) for intent in owner.INTENTS}
# The answers to an offered reminder that did not save it.
ALARM_TEXTS: Final = {
    "discarded": DISCARDED_TEXT,
    "expired": EXPIRED_TEXT,
    "past": PAST_TEXT,
    "failed": FAILED_TEXT,
}
_BY_MATCH: Final = frozenset({"erledigt", "streichen", "übergeben", "verschieben"})  # intents that name a thing
NAMED: Final = 60  # so many characters of a message stand in a reply that names it
_WEEKDAYS: Final = ("Mo", "Di", "Mi", "Do", "Fr", "Sa", "So")

# What a parent reads if nobody understood the message, by the one reason of `brain` (plan V4, D7). A question for the
# missing piece always comes first. No default: a test compares the keys with the reasons.
WHY_TEXTS: Final = MappingProxyType(
    {
        **dict.fromkeys(("code", "asked", "off", "long", "empty", "marker"), UNKNOWN_TEXT),
        **dict.fromkeys(("refusal", "answer", "schema", "length"), UNKNOWN_TEXT),
        "health": HEALTH_TEXT,
        "stays": STAYS_HERE_TEXT,
        "family": DAMAGED_TEXT,
        **dict.fromkeys(("limit", "budget"), QUOTA_TEXT),
        **dict.fromkeys(("pause", "own", "private", "error"), DOWN_TEXT),
        **dict.fromkeys(("net", "timeout", "http", "size", "internal", "blocked"), DOWN_TEXT),
        **dict.fromkeys(("date", "auth", "cert", "key"), DOWN_TEXT),
    }
)

# For the sums of the pilot: who has understood, by the same reason. Every other one is the code.
_BY: Final[dict[str, Literal["claude", "nobody", "down"]]] = {
    "asked": "claude",
    "health": "nobody",
    "stays": "nobody",
    **{reason: "down" for reason, text in WHY_TEXTS.items() if text in (DOWN_TEXT, QUOTA_TEXT)},
}

# "19h" or "15 h", as the last check of the door may refuse it: a time or a house number. Not the end of "8:30h".
_AN_H: Final = re.compile(r"(?<![\w.:,])[0-9]{1,2}\s?h(?!\w)")


@dataclass(repr=False)
class _Turn:
    """What `respond` finds out on its way. `said`: a kind of reply that nobody can read from the store afterwards."""

    knew: Knew | None
    help: str = HELP_TEXT  # or `HELP_ALL_TEXT`
    first: bool = False
    said: receipt.LastText | None = None
    is_unread: bool = False  # nobody has understood the message
    by: Literal["code", "claude", "nobody", "down"] | None = None  # who has. None: moss did not take it up
    is_by_small: bool = False  # `by` is "code", but the small model has read it
    asks: bool = False  # moss asks for a piece that is missing
    was: settling.Before = settling.Before()  # of the first two weeks
    reply: str | None = None  # for the protocol
    is_protocol: bool = False  # the message was about the protocol itself: no entry
    is_kind: bool = False  # only a kind word: whatever moss has asked is still asked
    is_kept: bool = False  # "privat: …", or the answer to a question of moss about such a message
    is_only_a_wish: bool = False  # "das ist privat" and nothing else: no list may go to Claude with it
    is_entering: bool = False  # it is about an appointment for the calendar: no word of it is in the protocol
    has_lost_entry: bool = False  # moss has asked for its day or time, and this message is about something else
    takes: tuple[tuple[tuple[int, ...], str], ...] = ()  # of more than one person, see `chat_plans.who_answer`
    asks_which: str = ""  # its `reply`: the message is taken up like the command, but nothing is done
    talks: bool = False  # Claude may answer a message as a whole
    says: str = ""  # instead of a text of Claude that did not hold, see `talk.NoTalk`
    lost: str = ""  # Claude was asked and has not answered, for this reason: nothing more goes out for this message
    free: str = ""  # what Claude has written in the reply, with the lines and the question below it
    does: tuple[str, ...] = ()  # the kinds of operations in it, for the protocol
    short: str = ""  # these four: see `talk.Turn`
    own: tuple[str, ...] | None = None
    open: tuple[str, ...] = ()
    proposed: tuple[str, ...] = ()
    is_secret: bool = False  # "das ist geheim", "erzähl jonas nichts davon"
    is_head: bool = False  # a mistyped `Kopf leeren`: what stands behind it never leaves this device
    has_forgotten: bool = False  # something was deleted for good: the talk ends, it may have named it
    held: str | None = None  # the message that this one releases: the whole turn is about that one
    may_release: bool = False  # only the small model keeps it here
    thought: Callable[[int], str | None] | None = None  # offers to keep it, after a no to that
    is_released: bool = False  # Claude may read it, though the small model keeps it here


def when_text(at: datetime) -> str:
    at = at.astimezone(TZ)
    return f"{_WEEKDAYS[at.weekday()]}, {at:%d.%m.%Y} um {at:%H:%M} Uhr"


def hhmm(ts: int) -> str:
    return f"{datetime.fromtimestamp(ts, TZ):%H:%M}"


def settled_text(result: receipt.Settled) -> str:
    if result.outcome == "done":
        return RECEIPT_TEXT.format(text=result.text) + (
            OPEN_NOTE.format(n=result.open_left) if result.open_left else ""
        )
    if result.outcome == "later":
        assert result.due_at is not None  # noqa: S101 - `later` always carries the due time of its copy
        return LATER_TEXT.format(when=when_text(datetime.fromtimestamp(result.due_at, TZ)), text=result.text)
    if result.outcome == "none":
        return NOTHING_OPEN_TEXT
    return LATER_FAILED_TEXT


def _settled_text(conn: sqlite3.Connection, member_id: int, result: receipt.Settled, now: int) -> str:
    """`settled_text`, but that nothing waits is only said if no proposal does."""
    return chat_plans.nothing_waits(conn, member_id, now) if result.outcome == "none" else settled_text(result)


def entry_text(answered: confirm.Answer) -> str:
    """The reply to a `ja`, `nein` or `ja 14` that met an entry, a step or something to forget (part V3)."""
    outcome, action = answered.outcome, answered.action
    if outcome == "activated" and answered.kind is not None:
        return ACTIVATED_TEXTS[answered.kind].format(text=answered.text)
    if outcome == "rejected" and answered.stays:
        return CHANGE_REJECTED_TEXT.format(text=answered.text)
    if outcome == "rejected" and answered.kind is not None:
        return REJECTED_TEXTS[answered.kind].format(text=answered.text)
    if outcome in ("step_changed", "step_finished") and action is not None:
        note = PLAN_FINISHED_NOTE.format(title=answered.title) if outcome == "step_finished" else ""
        return STEP_TEXTS[action].format(text=answered.text) + note
    if outcome == "forgotten":
        return FORGOTTEN_TEXT
    if outcome == "kept" and action is not None:
        return UNDONE_TEXTS[action]
    if outcome == "entry_expired" and action is not None:
        return (NEW_DAY_PREFIX if answered.is_new_day else ENTRY_EXPIRED_PREFIX) + UNDONE_TEXTS[action]
    if outcome == "not_open":
        return STEP_NUMBER_TEXT.format(n=answered.step_id) if answered.about == "step" else NOT_OPEN_TEXT
    if outcome == "entry_past":
        return ENTRY_PAST_TEXT
    if outcome == "step_past":
        return STEP_PAST_TEXT
    return ENTRY_FAILED_TEXT


def why_text(reason: str, text: str) -> str:
    """The reply to a message nobody understood."""
    if reason in ("health", "stays") and (len(text.strip().splitlines()) > 1 or len(text) > brain.MAX_PIECE):
        # a letter: an example sentence would not help
        return HEALTH_LONG_TEXT if reason == "health" else STAYS_HERE_LONG_TEXT
    if reason == "blocked" and (number := _AN_H.search(text)) is not None:
        return HOUR_OR_HOUSE_TEXT.format(number=number[0])
    return WHY_TEXTS[reason]


def question_text(asked: brain.Ask) -> str:
    """The question for the missing piece; for the time with the parent's own words, if they were understood."""
    if asked.missing == "text":
        return NO_TEXT_TEXT
    return NO_TIME_TEXT if asked.text is None else NO_TIME_FOR_TEXT.format(text=asked.text)


def _family(conn: sqlite3.Connection, member_id: int) -> tuple[tuple[Name, ...], tuple[str, ...]]:
    """The names for a message of this parent, in the terms of `brain`, which knows no memory."""
    try:
        return family.for_filter(conn, member_id)
    except family.Damaged:
        raise brain.Damaged from None


def _safely[T](conn: sqlite3.Connection, member_id: int, text: Callable[[], T | None], instead: T | None) -> T | None:
    """What stands beside an answer that is stored already: an error there must not hide the answer.

    Only the type of the error is logged, its text can hold what is stored.
    """
    try:
        with confirm.undone_on_error(conn, member_id):
            return text()
    except Exception as exc:
        log.warning("addition failed: %s", type(exc).__name__)
        return instead


def _answered_text(
    conn: sqlite3.Connection,
    member_id: int,
    answered: confirm.Answer,
    end: int | None,
    now: int,
    engine: brain.Engine | None,
    send_now: SendNow,
) -> tuple[str, str | None]:
    """The reply to a yes or no that met something, and one addition at most, for an entry or a step."""
    if answered.outcome == "saved":
        assert answered.due_at is not None  # noqa: S101 - `saved` always carries its due time
        when = when_text(datetime.fromtimestamp(answered.due_at, TZ))
        if answered.for_member is not None:
            who = partial(chat_back.name_of, conn, member_id, answered.for_member)
            name = _safely(conn, member_id, who, None) or "den anderen Elternteil"
            return SAVED_FOR_TEXT.format(name=name, when=when, text=answered.text), None
        core = SAVED_TEXT.format(when=when, text=answered.text)
        core += f" {ONLY_YOU_TEXT}" if answered.is_private else ""
        return core, PAUSE_NOTE.format(until=hhmm(end)) if end is not None and answered.due_at < end else None
    if answered.outcome in ALARM_TEXTS:
        return ALARM_TEXTS[answered.outcome], None
    if answered.agreed is not None:
        return _agreed_text(conn, member_id, answered.agreed, now)
    if answered.action == "talk" and answered.outcome == "kept":
        return DISCARDED_TEXT, None
    if answered.outcome == "unsure":
        return UNSURE_FORGET_TEXT if answered.text is None else UNSURE_ALARM_TEXT.format(text=answered.text), None
    if answered.outcome == "unseen" and answered.entry_id is not None:
        show = partial(chat_plans.show_unseen, conn, member_id, answered.entry_id, now)
        return _safely(conn, member_id, show, ENTRY_FAILED_TEXT) or ENTRY_PAST_TEXT, None
    if answered.done is not None:
        told = partial(parts.answered, conn, member_id, answered.done, now)
        return _safely(conn, member_id, told, None) or GATHERED_TEXT, None
    core = entry_text(answered)
    if answered.about == "gathered":
        return core, None
    family_too = partial(chat_talk.after_family, conn, member_id, answered, now)
    if (more := _safely(conn, member_id, family_too, None)) is not None:
        return core, more
    facts = partial(_safely, conn, member_id, partial(chat_facts.after, conn, member_id, answered, now), None)
    by_facts = answered.outcome == "forgotten" or (answered.outcome == "activated" and answered.kind == "fact")
    if by_facts:  # of a reminder too, and whatever `chat_plans` says: names may be open now
        more = facts()
        if more is not None or answered.about == "alarm":
            return core, more
    if answered.about == "alarm":
        return core, None
    go_on = partial(chat_plans.go_on, conn, member_id, answered, now, engine, send_now)
    more = _safely(conn, member_id, go_on, None)  # a plan that waited for this answer about a word
    if more is not None:  # "not open" above it would be wrong: the other parent has answered first
        return (more, None) if answered.outcome == "not_open" else (core, more)
    more = _safely(conn, member_id, partial(chat_plans.after, conn, member_id, answered, now), None)
    if more is None and not by_facts:
        more = facts()
    return core, more


def _agreed_text(conn: sqlite3.Connection, member_id: int, did: confirm.Agreed, now: int) -> tuple[str, str | None]:
    """The reply to the yes to a proposal of Claude. The service of the calendar is called in here."""
    says = [
        _safely(conn, member_id, partial(chat_enter.answered, conn, member_id, one, now), None) for one in did.entered
    ]
    more = None
    if did.accepted is not None:
        yes = confirm.Answer("activated", None, "activate", kind="plan", about="entry", entry_id=did.accepted)
        more = _safely(conn, member_id, partial(chat_plans.after, conn, member_id, yes, now), None)
    is_alone = len(did.done) == 1  # else the line above it has said already that it is done
    return agreed.text(did, [one if is_alone else one.removeprefix(chat_enter.GOOD_TEXT) for one in says if one]), more


ON_THE_SPOT: Final = 20.0  # seconds for the list, beside the time that the message itself has
STILL_LOOKING_TEXT: Final = (
    "Ich sehe gerade noch durch, was offen ist, und habe nichts notiert. Schreib es mir bitte in ein paar Minuten "
    "noch mal."
)


class _StillLooking(BaseException):
    """The message names an entry that the small model has not seen yet. No error: `talk.answer` must not count it."""


def things_to_see(desk: operations.Desk) -> Iterator[tuple[operations.Thing, tuple[str, str]]]:
    """What `talk` can list for this parent, and the texts of it that the small model has to see first: the proposals
    that wait for a yes, then the rest. Who is away says the program itself."""
    for thing in sorted(desk.things.values(), key=lambda one: one.kind != "proposal"):
        if thing.kind != "absence" and thing.listed is not None:
            yield thing, (thing.text, thing.listed.title)


def open_list(conn: sqlite3.Connection, members: Iterable[int], now: int) -> tuple[list[str], list[str]]:
    """These texts for all of these parents: of the proposals, and of the rest."""
    proposals, others = list[str](), list[str]()
    for member in members:
        try:
            desk = operations.desk(conn, member, now)
        except ValueError, TypeError, brain.Damaged:  # then Claude is not asked for this parent either
            continue
        for thing, texts in things_to_see(desk):
            (proposals if thing.kind == "proposal" else others).extend(texts)
    return proposals, others


def _names(text: str, now: int, thing: operations.Thing, desk: operations.Desk) -> bool:
    """Does this message name it, by its number or by a word of it or of its plan?"""
    numbers, of_a_reminder = talk_check._numbers(when.read(text, now))
    if thing.kind == "alarm":
        is_taken = any(number == thing.number and kind != "alarm" for kind, number in desk.things)
        numbers = of_a_reminder if is_taken else numbers | of_a_reminder
    is_numbered = thing.kind != "appointment" and thing.number in numbers  # parents see no number of an appointment
    title = "" if thing.listed is None else thing.listed.title
    return is_numbered or talk_check.names_it(text, [thing.text, title])


def _see_the_list(conn: sqlite3.Connection, member_id: int, text: str, now: int) -> None:
    """The small model looks at what it has not seen of the list, first at what this message names. If that is not
    enough, Claude would not know what the message is about. What it has held back, and what this parent may not see,
    makes no difference here."""
    model, offered = local.here(), talk._offered_of(talk._so_far(member_id, now), conn, member_id)
    desk = operations.desk(conn, member_id, now, offered=offered)
    things = [(_names(text, now, thing, desk), texts) for thing, texts in things_to_see(desk)]
    things.sort(key=lambda one: not one[0])
    model.see((one for _, texts in things for one in texts), ON_THE_SPOT)
    if any(is_named and model.lacks(*texts) for is_named, texts in things):
        raise _StillLooking


@contextmanager
def _unless_it_still_looks(conn: sqlite3.Connection, member_id: int, text: str, now: int) -> Iterator[None]:
    """Around `talk.answer`. If the block ends without its answer nobody has asked Claude: `STILL_LOOKING_TEXT`. The
    list is made after all that could keep the message here, so this tells nothing about such a message, and it has had
    its own time with the small model by then."""
    look = partial(_see_the_list, conn, member_id, text, now)
    with suppress(_StillLooking), local.here().before_a_list(look):
        yield


def _talk_with_claude(
    conn: sqlite3.Connection,
    member_id: int,
    now_heard: Callable[[], switch.Heard],
    engine: brain.Engine | None,
    turn: _Turn,
) -> talk.Talk | talk.NoTalk | str | None:
    """None: this message is for the code. A text: see `_unless_it_still_looks`."""
    if not turn.talks:
        return None
    if switch.is_for_code(heard := now_heard()):
        return talk.NoTalk("private") if switch.leaves_in_no_form(heard) else None
    local.here().hold(store.titles_that_stay(conn))
    text, now = heard.one, heard.now
    if re.search(r"\w", text) is None and confirm.read_answer(text) is not None and switch.has_claude_asked(heard):
        text = "ja"  # a thumbs-up: no sign gets through the filter
    held = chat_facts.hold(conn, member_id, text, now, is_message=True)
    if held is not None:
        return None
    chat_facts.passed_over(conn, member_id)
    turn.is_released = talk.is_released(member_id, text, now)  # the same once more
    with _unless_it_still_looks(conn, member_id, text, now):
        return talk.answer(conn, member_id, text, now, engine, is_released=turn.is_released)
    return STILL_LOOKING_TEXT


def _release(
    conn: sqlite3.Connection,
    member_id: int,
    asked: confirm.Held,
    heard: switch.Heard,
    engine: brain.Engine | None,
    turn: _Turn,
) -> talk.Talk | talk.NoTalk | str:
    """`heard`: this message. With it the parent has said that Claude may read the one that only the small model has
    held. Every rule of the code is asked once more, now, and that message keeps the time at which it was written."""
    turn.held = asked.text
    turn.is_kept = turn.is_secret = chat_plans.is_to_keep(asked.text, chat_plans.called(conn, member_id))
    confirm.drop_since(conn, member_id, 0)  # what moss has offered itself is over, and not private for that
    if not turn.talks:
        return talk.NoTalk("pause")
    heard = replace(heard, text=asked.text, now=asked.at, is_kept=heard.is_kept or turn.is_kept)
    local.here().hold(store.titles_that_stay(conn))
    if not switch.may_be_released(heard):
        return talk.NoTalk("private")
    text = heard.one
    held = chat_facts.hold(conn, member_id, text, asked.at, is_message=True)
    if held is not None:
        return talk.NoTalk("private")
    talk.let_go(member_id, asked.at)
    protocol.let_go(member_id, asked.at)
    found = None
    with _unless_it_still_looks(conn, member_id, text, asked.at):
        found = talk.answer(conn, member_id, text, asked.at, engine, is_released=True)
    if found is None:
        return STILL_LOOKING_TEXT
    turn.is_released = isinstance(found, talk.Talk) or found.reason not in _STAYS
    return found


# by a rule of the code
_STAYS: Final = frozenset({"private", "health", "family", "marker", "blocked", "empty", "long"})


def _not_released_text(reason: str, text: str) -> str:
    if reason in _STAYS - {"family", "blocked"}:
        return RELEASE_REFUSED_TEXT
    why = why_text(reason, text)
    return DOWN_TEXT if why == UNKNOWN_TEXT else why


def _about_the_release(
    conn: sqlite3.Connection,
    member_id: int,
    now_heard: Callable[[], switch.Heard],
    engine: brain.Engine | None,
    turn: _Turn,
) -> talk.Talk | str | None:
    """Is this message the answer to "Soll ich Claude trotzdem fragen?", or the command for it? None: neither. Else what
    Claude says to the message before, or the reply of moss."""
    heard = now_heard()
    is_order = chat_facts.command(heard.one) == "release"
    said = confirm.release(conn, member_id, heard.text, heard.now, heard.knew, is_order=is_order)
    if said is None:
        return RELEASE_NOTHING_TEXT if is_order else None
    answer, held = said
    if answer == "crossed":
        return CROSSED_QUESTION_TEXT.format(text=_named(heard.one))
    if answer == "no":
        offered = None if held.thought is None else held.thought(heard.now)
        return f"{RELEASE_KEPT_TEXT} {NOT_NOTED_TEXT}" if offered is None else below(RELEASE_KEPT_TEXT, offered)
    if answer != "yes":
        return (NEW_DAY_PREFIX if answer == "new day" else ENTRY_EXPIRED_PREFIX) + RELEASE_LATE_TEXT
    found = _release(conn, member_id, held, heard, engine, turn)
    if isinstance(found, talk.Talk | str):
        return found
    chat_plans.end_talk(member_id)
    return _not_released_text(found.reason, held.text)


def _ends_the_releases(text: str) -> bool:
    """ "zurück", "vergiss das", "Vergiss 12": what the parent has released stays here again."""
    if chat_plans.command(text, ()) == chat_plans.Command("zurück") or chat_talk.is_forget_that(text):
        return True
    return chat_facts.forget_wish(text) is not None


_STAYS_HERE_TEXTS: Final = (STAYS_HERE_TEXT, STAYS_HERE_LONG_TEXT, f"{chat_plans.STAYS_HERE} ", UNKNOWN_TEXT)


def _asks_no_further(reply: str) -> str:
    """Claude has read what this parent has released: then no sentence may say that it was not sent. What stands here
    instead is true of any other text too. About health nothing is released, so that sentence stays."""
    for said, instead in (
        (chat_plans.STAYS_HERE, "Dazu frage ich Claude jetzt nicht."),
        (" bleibt hier auf dem Gerät, das schicke ich nicht an Claude", ": Dazu frage ich Claude jetzt nicht"),
        (
            "Etwas davon bleibt hier auf dem Gerät, darum schicke ich den Text nicht an Claude.",
            "Dazu frage ich Claude jetzt nicht.",
        ),
    ):
        reply = reply.replace(said, instead) if said in reply else reply
    return reply


def _with_the_release(
    member_id: int, text: str, now: int, reply: str, thought: Callable[[int], str | None] | None, *, by_yes: bool
) -> str:
    """How the parent lets Claude read this message: with a yes, or with the command if something else waits for the
    yes."""
    confirm.hold(member_id, confirm.Held(text, now, by_yes, thought))
    for said in _STAYS_HERE_TEXTS:
        if said in reply:
            reply = reply.replace(said, "").strip()
    return below(reply, RELEASE_TEXT) if by_yes else below(RELEASE_HINT, reply)


def _talked(conn: sqlite3.Connection, member_id: int, text: str, found: talk.Talk, now: int, turn: _Turn) -> str:
    """What Claude says, and below it what it proposes, with the one question for the yes."""
    turn.by, asked = "claude", None
    wanted = (*found.acts, *(() if found.plan is None else (found.plan,)))
    talk.settle(member_id, now, lambda one: talk.is_in(one, wanted) or talk.is_refused(one, text))
    chat_plans.end_talk(member_id)
    if found.acts:
        asked = agreed.ask(conn, member_id, found.acts, found.desk, now)
    elif found.plan is not None:
        asked = _shall_think(member_id, found.plan, now) if found.plan.day else _for_the_day(found.plan, found.text)
    elif found.text is None and found.open:
        asked, turn.is_unread = agreed.ask_for_the_rest(conn, member_id, found.open, now), True
    turn.proposed = found.lines
    turn.open = () if turn.is_unread and asked is not None else found.open
    turn.free = below(found.text, asked) or UNKNOWN_TEXT
    turn.own = None if found.own is None else (*found.own, *found.lines)
    turn.asks = asked is not None or "?" in (found.text or "")
    turn.does = tuple(act.name for act in wanted)
    if asked is None or (found.plan is not None and found.plan.day is None):
        turn.said = receipt.LastText("info", now, about="talk" if turn.asks else "")
    return turn.free


_A_QUESTION_FOR_THE_DAY: Final = re.compile(r"\b(?:wann|tag|datum|termin)\b[^.!?\n]*\?", re.IGNORECASE)


def _for_the_day(plan: Act, said: str | None) -> str | None:
    """Without a day nothing can be thought through. What the parent has written waits as a mark on this turn, and
    Claude reads it beside the answer. None: Claude has asked for the day itself."""
    if said and _A_QUESTION_FOR_THE_DAY.search(said):
        return None
    return f"{quote(plan.text)}: {chat_talk.WHICH_DAY_TEXT}"


def _shall_think(member_id: int, plan: Act, now: int) -> str:
    """Something new that needs steps goes the way of every such question, see `chat_talk.belongs`."""
    day = None if plan.day is None else f"{plan.day:%d.%m.%Y}"
    chat_plans._state(member_id).belongs = chat_plans.Belongs(now, None, f"{plan.text} am {day}" if day else plan.text)
    today = datetime.fromtimestamp(now, TZ).date()
    when = "" if plan.day is None else f", {chat_plans.day_words(plan.day, today)}"
    return f"{quote(plan.text)}{when}: {chat_talk.THINK_ALONG_TEXT}"


def _is_offered_anew(conn: sqlite3.Connection, member_id: int, found: talk.Talk, now: int) -> bool:
    """moss has asked "Soll ich dich ... erinnern?", and "um 7" makes it anew. If not, it is not stored."""
    offered = confirm.offered(conn, member_id, now)
    return offered is not None and not offered.is_private and talk.is_in(offered.text, found.acts)


def _ask_for_the_rest(conn: sqlite3.Connection, member_id: int, now: int) -> str | None:
    """After a yes moss asks once for what the parent has named besides."""
    open_words = talk.open_words(member_id, now)
    asked = agreed.ask_for_the_rest(conn, member_id, open_words, now)
    if asked is not None:
        talk.settle(member_id, now, open_words.__contains__)
    return asked


def _understood_text(
    conn: sqlite3.Connection,
    member_id: int,
    text: str,
    now: datetime,
    engine: brain.Engine | None,
    send_now: SendNow,
    turn: _Turn,
) -> tuple[str, str | None]:
    """The reply of the sentence path, and a question about an unknown word, but not below the first hello."""
    # Every question of this reply has the time of the message, as the reply itself (`_note_reply`), also if Claude has
    # taken long: a yes compares the two. Only a day or an hour of the parent is read by the clock after it.
    now_ts = int(now.timestamp())
    # here and nowhere earlier: whatever sent the message this way, the next line can send it to Claude
    local.here().hold(store.titles_that_stay(conn))
    held = chat_facts.hold(conn, member_id, text, now_ts, is_message=True)
    if held is not None:
        if held == NO_TIME_TEXT:
            turn.asks = True
            turn.said = receipt.LastText("time", now_ts, about=text)
            return held, None
        # not the hint about an older question than the one that is open
        return settling.still_open(conn, member_id, now_ts, turn.was) or held, None
    names = partial(_family, conn, member_id)
    if engine is None and not _stays_here(turn):
        understood = brain.understand(text, now, None, names, local.here())
    else:
        understood = brain.understand(text, now, engine, names)
    if turn.lost and understood.reason == "off":
        understood = replace(understood, reason=turn.lost)  # it is not off: this one request was lost
    if local.here().holds(text):
        engine = None  # nothing behind this may send it either: no second look, no plan, no question that leads there
    outcome, read = understood.outcome, None
    if understood.is_here and isinstance(outcome, brain.Wish):
        read = _read_here(conn, member_id, text, now_ts, outcome)
        if read is None:
            understood = replace(understood, outcome=brain.by_code(text, now), is_here=False)
            outcome = understood.outcome
    turn.by = "code" if understood.is_here else _BY.get(understood.reason, "code")
    turn.is_by_small = understood.is_here
    if turn.says and not isinstance(outcome, brain.Offer | brain.Ask | brain.Help | brain.PauseHint):
        turn.by, turn.is_unread = "nobody", True
        return turn.says, None
    if turn.by == "nobody" and not isinstance(outcome, brain.NoReminder):  # it stays here, but the code has got it
        turn.by = "code"
    if isinstance(outcome, brain.Offer) and (
        both := _two_reminders(text, outcome.proposal, understood.now, is_kept=turn.is_kept)
    ):
        core, turn.asks = both, True
        chat_plans.end_talk(member_id)
    elif isinstance(outcome, brain.Offer):
        core = _offered(conn, member_id, outcome.proposal, now_ts)
    elif isinstance(outcome, brain.Ask) and (whole := _with_its_time(text, outcome, understood.now)) is not None:
        core = _offered(conn, member_id, whole, now_ts)
    elif isinstance(outcome, brain.Ask):
        core, turn.asks = question_text(outcome), True
        chat_plans.end_talk(member_id)
        if outcome.missing == "time":
            turn.said = receipt.LastText("time", now_ts, about=text, thing=outcome.text)
    elif isinstance(outcome, brain.Help):
        core = turn.help
    elif isinstance(outcome, brain.PauseHint):
        core = PAUSE_HINT_TEXT
    elif read is not None:
        core = read
    elif isinstance(outcome, brain.Wish):
        with confirm.undone_on_error(conn, member_id):
            said = None
            if outcome.intent in _BY_MATCH:
                said = chat_match.handle(conn, member_id, text, now_ts, engine, outcome)
                if said is None:
                    said = chat_match.unclear(conn, member_id, text, now_ts, engine, understood)
            if isinstance(said, chat_match.Unfound):  # Claude has looked, so the words are not searched once more
                return _not_found(conn, member_id, text, now_ts, understood, said, engine, turn)
            if (
                said is None
                and outcome.intent == "erledigt"
                and chat_plans.fits_nothing(conn, member_id, text, now_ts, outcome)
            ):
                looked = chat_match.without_a_look(conn, member_id, text, now_ts)
                if looked is not None and looked.about == "report":
                    said = _of_a_report(conn, member_id, text, now_ts, looked, engine, turn)
                    said = None if said.startswith(chat_match.NOTHING_TEXT) else said
                elif looked is not None:  # "geschenk ist da, muss noch eingepackt werden"
                    asked = partial(chat_over.ask_for_both, conn, member_id, text, now_ts, looked, only_next=True)
                    said = _safely(conn, member_id, asked, None)
            if said is None and outcome.intent == "vorhaben":
                twice = partial(chat_talk.ask_before_a_second_plan, conn, member_id, text, now_ts)
                said = _safely(conn, member_id, twice, None)
                turn.asks |= said is not None
            if said is None and outcome.intent == "wissen eintragen" and chat_facts.runs_short(text) is None:
                said = _offer_to_think(conn, member_id, text, now_ts, engine, turn)  # there moss can keep nothing
            if said is None:
                order = chat_talk.tell_family(conn, member_id, text, now_ts) if outcome.intent == "vorhaben" else text
                said = OWNERS[outcome.intent].handle(conn, member_id, order, now_ts, engine, send_now, outcome)
                is_waiting = now_ts in chat_facts.asked_at(conn, member_id, now_ts)  # who the parents are comes first
                if (
                    order != text
                    and not is_waiting
                    and (asked_too := chat_talk.ask_family(conn, member_id, now_ts)) is not None
                ):
                    said = below(said, asked_too)
                if said == chat_match.NOTHING_TEXT:
                    said = _offer_to_think(conn, member_id, text, now_ts, engine, turn) or said
            core = said
    elif isinstance(found := _unclear(conn, member_id, text, now_ts, engine, understood), str):
        return found, None
    elif found is not None and found.about != "other":
        return _not_found(conn, member_id, text, now_ts, understood, found, engine, turn)
    else:
        is_open = why_text(understood.reason, text) == UNKNOWN_TEXT
        where = partial(chat_talk.ask_if_it_belongs, conn, member_id, text, now_ts)
        if is_open and (question := _safely(conn, member_id, where, None)) is not None:
            turn.by = "down" if turn.by == "down" else "nobody"
            turn.is_unread = turn.asks = True
            return question, None
        taken = _taken_up(conn, member_id, text, now_ts, understood.reason, found, keeps=False)
        if taken is None and is_open:
            if (question := _offer_to_think(conn, member_id, text, now_ts, engine, turn)) is not None:
                return question, None
        news = partial(_news, conn, member_id, text, now_ts, turn)
        if taken is None and (question := _safely(conn, member_id, news, None)) is not None:
            return question, None
        if taken is None and turn.may_release:  # first moss asks whether Claude may read it

            def thought(at: int) -> str | None:
                offered = _taken_up(conn, member_id, text, at, understood.reason, found)
                return None if offered is None else offered.said

            turn.thought = thought
        elif taken is None:
            taken = _taken_up(conn, member_id, text, now_ts, understood.reason, found)
        if taken is not None and not taken.is_kept:
            turn.by = "claude" if turn.by == "claude" else "code"
            return taken.said, None
        turn.is_unread = True
        turn.by = "down" if turn.by == "down" else "nobody"
        if taken is not None and taken.is_whole_answer:
            return taken.said, None
        core = why_text(understood.reason, text)
        # not after "marker" and "empty": there the text cannot go to Claude
        still_open = partial(chat_talk.not_understood, conn, member_id, text, now_ts)
        if core == UNKNOWN_TEXT and turn.is_secret:
            turn.is_unread = not turn.is_only_a_wish
            core = _stays_text(conn, member_id, now_ts, is_noted=turn.is_only_a_wish or taken is not None)
        elif core == UNKNOWN_TEXT and (named := _safely(conn, member_id, still_open, None)) is not None:
            core = named
        elif core == UNKNOWN_TEXT and engine is not None and understood.reason not in ("marker", "empty"):
            core = below(core, chat_plans.about_a_letter(text))
        if taken is not None:
            return core, taken.said
    words, asks = understood.unknown, isinstance(outcome, brain.Offer | brain.Ask) or chat_plans.has_asked(member_id)

    def about_a_word() -> str | None:
        if turn.first or words is None or chat_plans.in_talk(member_id, now_ts) or chat_match.asks_again(core):
            return None
        is_open = asks or confirm.waiting(conn, member_id)
        known = chat_known.names_both_read(conn, member_id, text, now_ts)
        if not known:
            return chat_facts.ask_word(conn, member_id, words, is_open, now_ts, text)
        left = [word for word in words if word not in known]
        rest = " ".join(word for word in re.findall(r"[^\W\d_]+", text) if word not in known)
        return chat_facts.ask_word(conn, member_id, left, is_open, now_ts, rest)

    return core, _safely(conn, member_id, about_a_word, None)


def _stays_text(conn: sqlite3.Connection, member_id: int, now: int, *, is_noted: bool) -> str:
    """ "erzähl jonas nichts davon": the message goes nowhere. What was stored before it may be open to both."""
    last = receipt.last_text(conn, member_id, now)
    is_new = any(now - one.at <= confirm.TTL_SECONDS for one in memory.undos(conn, member_id, now))
    has_stored = is_new or (last is not None and last.about == "enter")
    return " ".join(
        (WITH_YOU_TEXT, *(() if is_noted else (NOT_NOTED_TEXT,)), *((STAYS_STORED_TEXT,) if has_stored else ()))
    )


def _news(conn: sqlite3.Connection, member_id: int, text: str, now: int, turn: _Turn) -> str | None:
    """Shall moss enter the appointment that this message tells of?"""
    said = chat_enter.offer(conn, member_id, text, now, is_kept=turn.is_kept, stays_here=_stays_here(turn))
    return None if said is None else _entering(conn, member_id, said, now, turn)


def _entering(conn: sqlite3.Connection, member_id: int, said: chat_enter.Said, now: int, turn: _Turn) -> str:
    """The reply about an appointment for the calendar, and what moss offers instead if it does not belong there."""
    turn.by, turn.is_entering = "code", True
    turn.asks |= said.asks
    turn.is_kept |= said.is_private
    if said.proposal is None:
        return said.text
    return below(said.text, _offered(conn, member_id, said.proposal, now))


def _stays_here(turn: _Turn) -> bool:
    return turn.was.stays_here or turn.is_only_a_wish or turn.is_head


class _Nothing(Exception):
    """What the small model has read leads to nothing."""


def _read_here(conn: sqlite3.Connection, member_id: int, text: str, now: int, wish: brain.Wish) -> str | None:
    """The answer to a wish that the small model on the device has read. None: it leads to nothing here. Then nothing of
    the try is left, no question and no end of a talk either, and the parent gets the answer as without that model."""
    running, half = copy(chat_plans._states.get(member_id)), chat_family._halves.get(member_id)
    try:
        with confirm.undone_on_error(conn, member_id), memory._transaction(conn):
            if (said := _tried_here(conn, member_id, text, now, wish)) is None:
                raise _Nothing
            return said
    except _Nothing:
        for kept, was in ((chat_plans._states, running), (chat_family._halves, half)):
            kept.pop(member_id, None)
            if was is not None:
                kept[member_id] = was
        return None


def _tried_here(conn: sqlite3.Connection, member_id: int, text: str, now: int, wish: brain.Wish) -> str | None:
    """Like the answers to what Claude has read it is never done without a yes."""
    if wish.intent in _BY_MATCH:
        said = chat_match.handle(conn, member_id, text, now, None, wish)
        if said is None and not chat_plans.fits_nothing(conn, member_id, text, now, wish):
            said = chat_plans.handle(conn, member_id, text, now, None, None, wish)
        return said
    if wish.intent == "wissen eintragen" and chat_facts.runs_short(text) is None:
        return None
    said = chat_facts.handle(conn, member_id, text, now, None, None, wish)
    return None if said.startswith((NOTHING_KNOWN_TEXT, FORGET_HINT)) else said


_A_CLOCK: Final = re.compile(
    r"\b(?:(?:um|gegen|ab) )?(?:halb \w+|(?:drei)?viertel (?:(?:vor|nach) )?\w+|\d{1,2}[:.]\d\d(?: ?uhr)?"
    r"|\d{1,2} ?(?:uhr|h))\b"
    r"|\b(?:um|gegen|ab) \d{1,2}\b(?![.:]\d)",
    re.IGNORECASE,
)


_BEFORE_IT: Final = re.compile(  # "sag mir vorher bescheid", "spätestens um 12", "für 9 uhr": not at that time
    r"\b(?:vorher|davor|vorab|(?:recht)?zeitig|frueh genug|bevor|ehe|spaetestens|(?:bis|vor|fuer) (?:um )?\d)\b"
)
_TELLS: Final = re.compile(r"\b(?:sag|sagt|gib|schreib|melde?|meldet|erinner[et]?|weck|stups|ruf)\b(?: (\w+))?")
_TO_ME: Final = chat_plans._set(  # what can stand behind that verb if the writer is to be told
    """mir mich uns bescheid was es das dich mal bitte doch dann da einfach noch nochmal am an so heute morgen
    uebermorgen frueh morgens vormittags mittags nachmittags abends abend nachts montag dienstag mittwoch donnerstag
    freitag samstag sonnabend sonntag"""
)
_BEGINS_OR_ENDS: Final = re.compile(
    r"\b(?:ist|sind|findet|macht|schliess\w*|oeffne\w*|geht|beginn\w*|start\w*|faengt|faehrt|kommt|endet|hoert)\b"
)


def _is_that_time(text: str, thing: str) -> bool:
    """Is the one time in this sentence the one to be told at? Not the time of the event itself, nor one for the other
    parent. In doubt no, then moss asks."""
    whole = thinking._fold(text)
    told = _TELLS.findall(thinking._fold(_A_CLOCK.sub(" ", text)))
    if _BEFORE_IT.search(whole) is not None or any(word and word not in _TO_ME for word in told):
        return False
    # the full stop of a date ("am 14. Februar") ends nothing
    parted = re.split(r"[,;!]\s+|(?<!\d)\.\s+|\s+und\s+", text)
    clause = next((one for one in parted if _A_CLOCK.search(one)), "")
    if _TELLS.search(thinking._fold(clause)) is not None:
        return True
    has_the_thing = bool({*chat_dates._keys(thing)} & {*chat_dates._keys(clause)})
    return has_the_thing and _BEGINS_OR_ENDS.search(thinking._fold(clause)) is None


def _with_its_time(text: str, asked: brain.Ask, now: datetime) -> Proposal | None:
    """ "ich muss morgen die werkstatt anrufen, sag um 9 bescheid": Claude has seen no time in one piece, but the
    sentence holds exactly one day and one time of day. None: more than one of them, or none, so moss has to ask."""
    clocks = [clock[0].strip() for clock in _A_CLOCK.finditer(text)]
    if asked.missing != "time" or asked.text is None or len(clocks) != 1:
        return None
    if not _is_that_time(text, asked.text):
        return None
    day = chat_plans.day_in(_A_CLOCK.sub(" ", text), int(now.timestamp()))
    if day is None:
        return None
    on = f"am {day:%d.%m.%Y} "
    when = _timed(on, clocks[0], _part_in(text), now)
    tries = (chat_over.reminder_at(one, now, asked.text) for one in (f"{on}{when}", when))
    return next((one for one in tries if one is not None and one.at.astimezone(TZ).date() == day), None)


def _offered(conn: sqlite3.Connection, member_id: int, proposal: Proposal, now: int) -> str:
    confirm.offer(conn, member_id, proposal, now)
    chat_plans.end_talk(member_id)  # the last question of moss counts: an `ok` is not for a proposal any more
    return ASK_TEXT.format(when=when_text(proposal.at), text=proposal.text)


# "... an die Schwimmsachen und um 17:15 Ben abholen". Not "an den Termin um 17 Uhr".
_AND_AT: Final = re.compile(
    r"[,;]?\s+und\s+(?:dann\s+)?(?P<when>um\s+(?:halb\s+\w+|(?:drei)?viertel\s+(?:(?:vor|nach)\s+)?\w+"
    r"|\d{1,2}(?:[:.]\d\d)?(?:\s*(?:uhr|h)\b)?)(?![\w:]))\s*",
    re.IGNORECASE,
)


def _two_reminders(text: str, first: Proposal, now: datetime, *, is_kept: bool) -> str | None:
    """Two times in one sentence: moss stores one at a time, and never one with the other inside. Both come
    back as sentences to send, if the code reads each of them as it was meant."""
    found = _AND_AT.search(text)
    if found is None:
        return None
    second = chat_over.reminder_at(found["when"], first.at.astimezone(TZ).replace(hour=0, minute=0))
    one = _AND_AT.split(first.text)[0].strip(" ,.")
    other = re.sub(r"^(?:an|daran,?)\s+", "", text[found.end() :].strip(" ,.!"), flags=re.IGNORECASE)
    if second is None or not one or not other:
        return TWO_REMINDERS_TEXT
    day = first.at.astimezone(TZ)
    lines = []
    later = second.at.astimezone(TZ).replace(year=day.year, month=day.month, day=day.day)
    for at, what in ((day, one), (later, other)):
        line = f"Erinnere mich am {at:%d.%m.%Y} um {at:%H:%M} Uhr an {what}"
        read = brain.by_code(line, now)
        if not isinstance(read, brain.Offer) or (read.proposal.at, read.proposal.text) != (at, what):
            return TWO_REMINDERS_TEXT
        # each of them comes as a message of its own, and must still say that it is private
        is_lost = is_kept and not chat_plans.is_to_keep(line)
        lines.append(f"{line}, nur für mich" if is_lost else line)
    return "\n".join([TWO_REMINDERS_TEXT, *lines])


def _taken_up(
    conn: sqlite3.Connection,
    member_id: int,
    text: str,
    now: int,
    reason: str,
    found: chat_match.Unfound | None,
    *,
    keeps: bool = True,
) -> chat_over.Taken | None:
    """What `chat_over` makes of something new, with its question put."""

    def take() -> chat_over.Taken | None:
        taken = chat_over.take_up(conn, member_id, text, now, reason, found, keeps=keeps)
        if taken is None or taken.proposal is None:
            return taken
        asked = _offered(conn, member_id, taken.proposal, now)
        return chat_over.Taken(below(asked, taken.said))

    return _safely(conn, member_id, take, None)


def _offer_to_think(
    conn: sqlite3.Connection, member_id: int, text: str, now: int, engine: brain.Engine | None, turn: _Turn
) -> str | None:
    """Shall moss think along, where it can do nothing else with the message?"""
    if engine is None or turn.is_kept:
        return None
    question = _safely(conn, member_id, partial(chat_talk.offer_to_think, conn, member_id, text, now), None)
    if question is not None:
        turn.by = "down" if turn.by == "down" else "nobody"
        turn.is_unread = turn.asks = True
    return question


def _of_a_report(
    conn: sqlite3.Connection,
    member_id: int,
    text: str,
    now: int,
    found: chat_match.Unfound,
    engine: brain.Engine | None,
    turn: _Turn,
) -> str:
    """Something done that is about nothing stored: the honest answer, or whether to keep it for both parents."""
    with confirm.undone_on_error(conn, member_id):
        said = chat_match.of_a_report(conn, member_id, text, now, is_new=bool(found.new))
        if said == chat_match.NOTHING_TEXT:
            if (question := _offer_to_think(conn, member_id, text, now, engine, turn)) is not None:
                return question  # nothing in it is done yet
            asked = partial(chat_over.ask_for_both, conn, member_id, text, now, found)
            if (question := _safely(conn, member_id, asked, None)) is not None:
                return question
        return below(said, chat_over.beside_a_report(conn, member_id, text, now, found))


def _not_found(
    conn: sqlite3.Connection,
    member_id: int,
    text: str,
    now: int,
    understood: brain.Understanding,
    found: chat_match.Unfound,
    engine: brain.Engine | None,
    turn: _Turn,
) -> tuple[str, str | None]:
    """Claude has understood what is wanted, and that it is about nothing stored."""
    take = partial(_taken_up, conn, member_id, text, now, understood.reason, found)
    taken = take(keeps=False) if found.left else None
    if taken is not None and not taken.is_kept:
        return taken.said, None
    if found.about == "report":
        return _of_a_report(conn, member_id, text, now, found, engine, turn), None
    if taken is None and found.new and (question := _offer_to_think(conn, member_id, text, now, engine, turn)):
        return question, None
    if taken is None and found.left and understood.intent != "streichen":
        taken = take()
    if taken is None:
        return chat_match.NOT_HERE_TEXT if found.new else chat_match.NOT_SURE_TEXT, None
    turn.is_unread = True  # so that nobody hears of this question when it lapses
    return (taken.said, None) if taken.is_whole_answer else (chat_match.NOT_HERE_TEXT, taken.said)


def _unclear(
    conn: sqlite3.Connection,
    member_id: int,
    text: str,
    now: int,
    engine: brain.Engine | None,
    understood: brain.Understanding,
) -> str | chat_match.Unfound | None:
    with confirm.undone_on_error(conn, member_id):
        return chat_match.unclear(conn, member_id, text, now, engine, understood)


_BARE_HOUR: Final = re.compile(r"^(?:so )?(?:gegen |ab )?(\d{1,2}(?::\d\d)?)$", re.IGNORECASE)  # "9", "gegen 9"

_PART_OF_A_DAY: Final = re.compile(r"(?:am )?(?:heute )?(?:früh|(?:vor|nach)?mittags?|morgens|abends?|nachts?)", re.I)
# Noted beside the day, so that "abends" and then "7" is 19:00. The place is stored, so the first one means none.
_PARTS_OF_A_DAY: Final = ("", "früh", "morgens", "vormittags", "mittags", "nachmittags", "abends", "nachts")


def _part_in(text: str) -> int:
    found = re.search(r"\b(?:früh|(?:vor|nach)?mittag|morgens|abend|nacht)s?\b", text, re.IGNORECASE)
    if found is None:
        return 0
    word = found[0].lower()
    return _PARTS_OF_A_DAY.index(word if word == "früh" or word.endswith("s") else f"{word}s")


def _timed(on: str, clock: str, part: int, now: datetime) -> str:
    """A time with the part of the day that was named apart from it: "abends" and "um 7" is 19:00. `on`: the day."""
    if part and not _part_in(clock) and re.search(r"\d", clock) is not None:
        named = (_PARTS_OF_A_DAY[part], *(("nachmittags",) if _PARTS_OF_A_DAY[part] == "mittags" else ()))
        ways = [f"{front}{clock} {one}" for front in dict.fromkeys((on, "")) for one in named]
        return next((way for way in ways if chat_over.reminder_at(way, now) is not None), clock)
    return clock


def _with_time(
    conn: sqlite3.Connection, member_id: int, text: str, now: datetime, knew: Knew | None
) -> str | brain.Ask | receipt.LastText:
    """Only a time, right after "Wann soll ich dich erinnern?": the sentence from before with this time in it. If moss
    does not know what it is about, the question for that. If it is only a day or a part of
    one: what to note beside the question for the hour, so that the next time finds the day too."""
    if not receipt.has_asked_for_a_time(member_id):
        return text
    now_ts = int(now.timestamp())
    last = receipt.last_text(conn, member_id, now_ts, knew)
    if last is None or last.kind != "time" or not 0 <= now_ts - last.at <= confirm.TTL_SECONDS:
        return text
    bare = _BARE_HOUR.sub(r"um \1", text.strip(" .!,"))
    day, part = divmod(last.number or 0, len(_PARTS_OF_A_DAY))
    on = f"am {date.fromordinal(day):%d.%m.%Y} " if day else ""
    bare = _timed(on, bare, part, now)
    part = _part_in(bare) or part
    if on and chat_over.reminder_at(f"{on}{bare}", now) is not None:
        bare = f"{on}{bare}"
    if (whole := brain.with_time(bare, last.about, last.thing, now)) is not None:
        return whole
    if chat_over.reminder_at(bare, now) is not None:
        return brain.Ask("text")
    if _PART_OF_A_DAY.fullmatch(bare) is not None:
        return replace(last, at=now_ts, number=day * len(_PARTS_OF_A_DAY) + part)
    if isinstance(read := chat_plans.read_day(bare, now_ts), chat_plans.Day):
        number = read.day.toordinal() * len(_PARTS_OF_A_DAY) + part
        return receipt.LastText("time", now_ts, about=last.about, thing=last.thing, number=number)
    return text


def _done_while_asked(conn: sqlite3.Connection, member_id: int, typed: str, now: int, knew: Knew | None) -> str | None:
    """`erledigt` is no answer to a yes-or-no question and lets none go. None: it is something else."""
    asked = confirm.asked_at(conn, member_id, now)
    if not asked:
        return None
    text = one_form(typed)
    with confirm.undone_on_error(conn, member_id):
        if (said := chat_match.while_asked(conn, member_id, text, now, knew)) is not None:
            return said
    if (
        state.command(text) != "done"
        or state.normalize(text) in ("ok", "okay")
        or confirm.asks_about_a_word(conn, member_id)
    ):
        return None
    if (rang := chat_match.rang_since(conn, member_id, now, knew)) is not None:
        settled = receipt.settle(conn, member_id, "done", now, only=rang)
        if settled.outcome == "done":
            return below(settled_text(settled), STILL_ASKED_TEXT)
    return chat_choice.asked_above_text(conn, member_id, now)


def _way_out(answered: confirm.Answer) -> str | None:
    """The command that removes what this yes has stored, for a `zurück` that cannot do it."""
    if answered.outcome == "saved" and answered.for_member is None and answered.saved_id is not None:
        return f"Vergiss Erinnerung {answered.saved_id}"
    if answered.agreed is not None:
        ways = () if answered.agreed.can_go_back else answered.agreed.way_out
        return ", dann ".join(ways) if 0 < len(ways) < 4 else None
    if answered.done is not None and answered.done.kind in ("thoughts", "away", "care"):
        numbers = answered.done.numbers
        return ", dann ".join(f"Vergiss {number}" for number in numbers) if 0 < len(numbers) < 4 else None
    if answered.outcome == "activated" and answered.kind in ("fact", "stock", "rhythm") and answered.entry_id:
        return f"Vergiss {answered.entry_id}"
    return None


def _new_text(
    conn: sqlite3.Connection,
    member_id: int,
    typed: str,
    answered: confirm.Answer,
    now: datetime,
    engine: brain.Engine | None,
    send_now: SendNow,
    turn: _Turn,
) -> tuple[str, str | None, bool]:
    """The reply to a message that answered nothing, one addition at most, and whether a `claim` took it."""
    now_ts = int(now.timestamp())
    text = one_form(typed)
    if turn.asks_which:
        return turn.asks_which, None, True
    if turn.takes:
        return chat_plans.hand_out(conn, member_id, turn.takes, now_ts), None, True
    if answered.outcome == "none":
        turn.is_kept |= _asks_about_private(conn, member_id, now_ts, turn.knew)
        timed = _with_time(conn, member_id, text, now, turn.knew)
        if isinstance(timed, brain.Ask):
            turn.asks = True
            return question_text(timed), None, False
        if isinstance(timed, receipt.LastText):
            turn.asks, turn.said = True, timed
            return WHAT_HOUR_TEXT, None, False
        text = timed
        if (belongs := _where_it_belongs(conn, member_id, text, now_ts, turn)) is not None:
            return *belongs, True
    with confirm.undone_on_error(conn, member_id):
        kept, here = turn.is_kept, _stays_here(turn)
        enters = chat_enter.claim(conn, member_id, text, now_ts, turn.knew, is_kept=kept, stays_here=here)
        if enters is not None and enters.is_lost:
            enters, turn.has_lost_entry = None, True
        if enters is None and chat_facts.waits_for_a_name(conn, member_id, text, now_ts):
            # nothing short goes to Claude there, but this one stays on the device anyway
            enters = chat_enter.offer(conn, member_id, text, now_ts, is_kept=kept, stays_here=here, is_whole=True)
        if enters is not None:
            chat_plans.forget_text(member_id)
            return _entering(conn, member_id, enters, now_ts, turn), None, True
    if (known := chat_state.claim(conn, member_id, text, now_ts, engine)) is not None:
        return known, None, True
    with confirm.undone_on_error(conn, member_id):
        taken = chat_talk.answers(conn, member_id, text, now_ts, engine, send_now)
    if taken is not None:
        return taken, None, True
    command, later = state.command(text), snooze(text, now)
    dropped = answered.outcome == "dropped"
    thoughts = turn.was.thoughts if answered.lost == "thoughts" else ()
    if (about := protocol.claim(conn, member_id, typed, now_ts, turn.knew, thoughts)) is not None:
        return _protocol_text(conn, member_id, about, now_ts, turn), None, True
    if command == "pause":
        return PAUSED_TEXT.format(until=hhmm(state.pause(conn, member_id, now_ts))), None, False
    if command == "weiter":
        return RESUMED_TEXT if state.resume(conn, member_id, now_ts) else NOT_PAUSED_TEXT, None, False
    if later is not None and not (dropped and answered.lost is None):
        # not after a dropped offer; a dropped short question holds nothing back
        if isinstance(later, Unclear):
            return SNOOZE_UNCLEAR_TEXT, None, False
        settled = receipt.settle(conn, member_id, "later", now_ts, int(later.timestamp()))
        return _settled_text(conn, member_id, settled, now_ts), None, False
    is_ok = state.normalize(text) in ("ok", "okay")
    if later is None and command is None:
        back = chat_back.claim(conn, member_id, text, now_ts, turn.knew)
        if back is not None:
            chat_plans.forget_text(member_id)
            turn.said = receipt.LastText("back", now_ts)
            return back, None, True
        with confirm.undone_on_error(conn, member_id):
            # before a plan takes one of these for an answer. An open question about the family comes first
            is_asked = bool(chat_facts.asked_at(conn, member_id, now_ts))
            stays = chat_kind.while_asked(conn, member_id, text, now_ts) if is_asked else None
            kind = None if is_asked else chat_kind.claim(conn, member_id, text, now_ts)
            asked = None if kind or stays else chat_ask.at_once(conn, member_id, text, now_ts)
        if stays is not None:
            return stays, None, True
        if kind is not None:
            turn.is_kind = True
            return kind, None, False  # what was asked before is still told to be open
        if asked is not None:
            return asked, None, True
        if chat_plans.command(text, ()) == chat_plans.Command("zurück"):
            turn.said = receipt.LastText("plan", now_ts)  # a second one is about the plan too
    if later is None and (command is None or is_ok):
        with confirm.undone_on_error(conn, member_id):
            claimed = settling.to_the_head(conn, member_id, text, now_ts, turn.was)
            if claimed is None:
                claimed = parts.first(conn, member_id, text, now_ts, engine, send_now)
            if claimed is None:
                claimed = chat_plans.claim(conn, member_id, text, now_ts, engine, send_now)
        if claimed is not None:
            return chat_talk.at_once(conn, member_id, claimed, now_ts, engine, send_now), None, True
    if later is None and not (dropped and answered.lost is None):
        with confirm.undone_on_error(conn, member_id):
            said = chat_match.before_receipt(conn, member_id, text, now_ts, turn.knew)
        if said is not None:
            return said, None, True
    about_a_word = dropped and answered.about == "word" and not is_ok
    if command == "done" and (not dropped or about_a_word):  # "erledigt" is never an answer about a word
        # `ok` after "Passt das so?" means yes: never save it, never settle something else
        settled = receipt.settle(conn, member_id, "done", now_ts)
        return _settled_text(conn, member_id, settled, now_ts), None, False
    if later is None and command in (None, "done"):  # "done" only after a dropped question, see above
        with confirm.undone_on_error(conn, member_id):
            known = chat_facts.claim(conn, member_id, text, now_ts, engine, send_now)
            if known is None:
                known = parts.last(conn, member_id, text, now_ts, engine, send_now)
            if known is None and command is None:
                known = sundays.not_understood(conn, member_id, text, now_ts, turn.was)
            kind = chat_kind.claim(conn, member_id, text, now_ts) if known is None and command is None else None
        if known is not None:
            return known, None, True
        if kind is not None:
            turn.is_kind = True
            return kind, None, False  # as above: nothing is stored
    # what is on their mind, or what they missed, does not go to Claude, whatever the message looks like
    engine = None if _stays_here(turn) else engine
    return *_understood_text(conn, member_id, text, now, engine, send_now, turn), False


def _asks_about_private(conn: sqlite3.Connection, member_id: int, now: int, knew: Knew | None) -> bool:
    """Has moss just asked for a missing piece of something private? Then the next message stays here, whatever it
    says: "wenn jonas aus dem haus ist" is an answer too, and no rule can tell it from a message about something
    else."""
    if not receipt.has_asked_about_private(member_id):
        return False
    last = receipt.last_text(conn, member_id, now, knew)
    return last is not None and last.is_kept and 0 <= now - last.at <= confirm.TTL_SECONDS


def _with_the_mark(conn: sqlite3.Connection, member_id: int, now: int, turn: _Turn, reply: str) -> str:
    """The one place where the offer in this reply becomes private: the message says so, or it corrects an offer that
    was. The question says it too, so that a parent sees at once if moss has missed it."""
    offered = confirm.offered(conn, member_id, now)
    if offered is None or offered.asked_at != now:
        return reply
    before = receipt.private_before(member_id, now)
    if not (turn.is_kept or offered.is_private):
        if before is None or not chat_over.is_about_the_same(conn, member_id, offered.text, before):
            return reply
    confirm.keep_offer_private(conn, member_id)
    return reply if offered.for_member is not None else _only_you(reply)


def _only_you(question: str) -> str:
    text, asks, rest = question.partition("“ erinnern?")
    return f"{text}{asks} {ONLY_YOU_TEXT}{rest}" if asks else f"{question}\n{ONLY_YOU_TEXT}"


def _only_a_wish(conn: sqlite3.Connection, member_id: int, text: str, now: int, turn: _Turn) -> str | None:
    """ "das ist privat" right after something for oneself was offered or saved. None: it is something else, or there
    is nothing it could mean."""
    turn.is_only_a_wish = turn.is_kept and chat_over.is_only_a_wish(conn, member_id, text)
    if not turn.is_only_a_wish:
        return None
    if (offered := confirm.offered(conn, member_id, now)) is not None and offered.for_member is None:
        confirm.keep_offer_private(conn, member_id)
        at = datetime.fromtimestamp(offered.due_at, TZ)
        return _only_you(ASK_TEXT.format(when=when_text(at), text=offered.text))
    if confirm.waiting(conn, member_id) or (number := receipt.saved_last(member_id, now)) is None:
        return None
    if (kept := scheduler.keep_private(conn, member_id, number)) is None:
        return None
    turn.said = receipt.LastText("info", now, number, thing=f"Vergiss Erinnerung {number}")
    return KEPT_PRIVATE_TEXT.format(text=kept)


def _where_it_belongs(
    conn: sqlite3.Connection, member_id: int, text: str, now: int, turn: _Turn
) -> tuple[str, str | None] | None:
    """The yes or no to "Gehört das zu 32?", or the number out of several, if that was the answer right before. After a
    no it may be a thought."""
    asked, said = chat_plans.asked_where(member_id, now), confirm.read_answer(text)
    if asked is None:
        return None
    numbers, message, at = asked
    picked = chat_choice.one_of(text, len(numbers)) if len(numbers) > 1 else None
    if said is None and picked is None:
        return None
    if said is not None and not receipt.is_last(conn, member_id, at, now, turn.knew):
        return None  # right after a reminder it is for that one
    if picked == "which":
        return chat_plans.ask_which_one(member_id, numbers, message, now), None
    if picked or (picked is None and said is not None and said.yes):
        number = numbers[picked[0] - 1 if picked else 0]
        with confirm.undone_on_error(conn, member_id):
            return chat_plans.answer_to(conn, member_id, number, message, now), None
    offered = _safely(conn, member_id, partial(chat_over.offer, conn, member_id, message, now, "asked"), None)
    turn.is_unread = offered is not None
    return "Gut, dann nicht.", offered


def _chosen_text(conn: sqlite3.Connection, member_id: int, typed: str, now: int, knew: Knew | None) -> str | None:
    """The answer to a choice: in the words of one of the things, or with its number."""
    waiting = confirm.choice(conn, member_id, now)
    if waiting is not None:  # not in `undone_on_error`: a choice that was carried out must not come back
        if (said := chat_match.answer(conn, member_id, one_form(typed), now, *waiting, knew)) is not None:
            return said
    return chat_choice.answer(conn, member_id, typed, now)


def is_bare_answer(text: str) -> bool:
    """Only a yes, a no or a receipt, and nothing beside it."""
    return confirm.read_answer(text) is not None or state.command(one_form(text)) == "done"


def _named(text: str) -> str:
    """A message of the parent in a reply to it, by its beginning if it is long."""
    line = " ".join(text.split())
    return quote(line if len(line) <= NAMED else f"{line[:NAMED]}…")


def _known_text(known: receipt.Known) -> str:
    if known.kind == "done":
        return RECEIPT_TEXT.format(text=known.text)
    if known.until is None:
        return ALREADY_LATER_TEXT.format(text=known.text)
    return ALREADY_LATER_AT_TEXT.format(text=known.text, when=when_text(datetime.fromtimestamp(known.until, TZ)))


def may_repeat(text: str, now: datetime) -> bool:
    """Not a yes, a no or a receipt: sent again, it could meet a newer question or alarm."""
    return not is_bare_answer(text) and confirm.yes_to(text) is None and snooze(one_form(text), now) is None


def _crossed_text(
    conn: sqlite3.Connection,
    member_id: int,
    typed: str,
    now: datetime,
    knew: Knew,
    quote_of: str | None,
    is_free: Callable[[], bool],
) -> str | None:
    """The one place for a message that has crossed a text of moss. None: it means what it means in the terminal.

    It is no answer to what its writer could not know, and it lets no question go that waits. A receipt settles what
    its writer could know, if that is clear. Everything else is not done, and the reply asks for it again.
    What a warning or the questions of a plan have left in memory is judged in `chat_plans.heard`, by the same `knew`.
    `quote_of`: the message it is a reply to. A receipt settles that very one, whatever else was sent.
    `is_free`: it is for Claude, who reads it with the talk so far: nobody has to send it again.
    """
    text, now_ts = one_form(typed), int(now.timestamp())
    with confirm.undone_on_error(conn, member_id):
        if (said := chat_match.crossed(conn, member_id, text, now_ts, knew, quote_of)) is not None:
            return said
    yes_or_no = confirm.asked_at(conn, member_id, now_ts)
    asked = (*yes_or_no, *chat_facts.asked_at(conn, member_id, now_ts))
    is_unread = not all(map(knew.text, asked))
    done, later = state.command(text) == "done", snooze(text, now)
    is_ok = state.normalize(text) in ("ok", "okay")
    kind: receipt.Kind = "later" if isinstance(later, datetime) else "done"
    until = int(later.timestamp()) if isinstance(later, datetime) else None

    def settle(number: int | None) -> str:
        settled = _settled_text(
            conn, member_id, receipt.settle(conn, member_id, kind, now_ts, until, only=number), now_ts
        )
        return below(settled, STILL_ASKED_TEXT) if asked else settled

    if (done or until is not None) and quote_of is not None:
        replied = receipt.quoted(conn, member_id, now_ts, quote_of, knew)
        if isinstance(replied, receipt.Known):
            return _known_text(replied)
        if replied is not None:
            return {"gone": QUOTED_GONE_TEXT, "several": QUOTED_SEVERAL_TEXT}.get(str(replied)) or settle(int(replied))
    answers = confirm.read_answer(typed) is not None
    if answers and yes_or_no and not is_unread:
        return None  # an "ok" to a question that its writer has read settles nothing else
    if (done or isinstance(later, datetime)) and not (is_ok and chat_plans.takes_ok(member_id, now_ts, knew.text)):
        if (known := receipt.repeated(conn, member_id, now_ts, knew)) is not None:
            return _known_text(known)
        found = receipt.meant(conn, member_id, now_ts, knew)
        if found is not None and found.unclear_id is not None:
            knew.named.add(found.unclear_id)
            return UNCLEAR_ALARM_TEXT.format(text=quote(found.newest))
        if found is not None and found.reminder_id is None:
            return (BEFORE_ANSWER_TEXT if found.was_out else BEFORE_ALARM_TEXT).format(text=quote(found.newest))
        if found is not None and (is_unread or not found.is_newest):
            return settle(found.reminder_id)
    if not answers and is_free():
        return None
    last = receipt.last_text(conn, member_id, now_ts)
    is_unread |= last is not None and last.about == "talk" and not knew.text(last.at)  # Claude has asked, in free words
    if is_unread:
        return BEFORE_QUESTION_TEXT if answers else CROSSED_QUESTION_TEXT.format(text=_named(text))
    take = chat_forms.read(text, member_id, now_ts)
    if take is not None and take.kind == "take" and take.number is not None and take.day is None:
        return None if knew.moved(take.number) else CROSSED_TEXT.format(text=_named(text))
    number = confirm.yes_to(typed) or chat_plans.speaks_of(conn, member_id, text)
    return None if number is None or knew.plan(number) else CROSSED_TEXT.format(text=_named(text))


def _note_reply(conn: sqlite3.Connection, member_id: int, now: int, turn: _Turn) -> None:
    """Notes what this reply was, for `receipt.last_text`. The question in it counts first. The reply stands already, so
    an error here must not hide it."""
    kind: receipt.Reply = "info"
    who = chat_plans.who_question(turn.reply or "")
    if turn.is_protocol and turn.said is not None:
        receipt.note_text(member_id, turn.said)
        return
    try:
        if confirm.choice(conn, member_id, now) is not None:
            kind = "choice"
        elif confirm.asked_at(conn, member_id, now):
            # `about`: the question is only the offer to keep what nobody has understood, or what moss does not have
            held = confirm.held(member_id)
            is_release = held is not None and held.by_yes
            is_offer = bool(confirm.thoughts_asked_about(conn, member_id, for_both=True))
            is_offer |= turn.is_unread and not is_release
            receipt.note_text(member_id, receipt.LastText("question", now, about="?" if is_offer else "", asks_who=who))
            return
        elif turn.said is not None:
            receipt.note_text(member_id, replace(turn.said, is_kept=turn.is_kept and turn.asks, asks_who=who))
            return
        elif keep.changed_at(conn, member_id, now) == now:
            kind = "changed"
        elif chat_plans.has_asked(member_id):
            kind = "plan"
        elif now in chat_facts.asked_at(conn, member_id, now):
            kind = "facts"
    except Exception as exc:
        log.warning("kind of a reply not known: %s", type(exc).__name__)
    receipt.note_text(member_id, receipt.LastText(kind, now, is_kept=turn.is_kept and turn.asks, asks_who=who))


def _has_asked(conn: sqlite3.Connection, member_id: int, now: int, turn: _Turn) -> bool:
    """Did this reply ask what the parent has meant?"""
    choice = confirm.asked_choice(conn, member_id)
    return turn.asks or (choice is not None and choice.asked_at == now)


def _has_forgotten(
    conn: sqlite3.Connection, member_id: int, answered: confirm.Answer, choice: memory.Question | None
) -> bool:
    """Was something deleted for good? `choice`: what waited to be chosen from before this message."""
    was_chosen = choice is not None and confirm.asked_choice(conn, member_id) is None
    return (
        answered.outcome == "forgotten"
        or (answered.done is not None and answered.done.kind == "forget")
        or (answered.agreed is not None and answered.agreed.is_final)
        or (was_chosen and choice is not None and any(one.action == "forget" for one in choice.options))
    )


# Beside the word itself: what somebody types who does not know it.
_ASKS_FOR_HELP: Final = re.compile(
    r"\?+|(?:hilfe|help)(?: bitte)?|(?:was|wie) kann ich (?:(?:dir|dich|hier|alles|denn) )*(?:schreiben|sagen|fragen)"
)
_ASKS_FOR_ALL: Final = re.compile(r"(?:hilfe|help) alles?|alle befehle")


def _asks_for_help(text: str) -> str | None:
    """The help that is asked for."""
    said = " ".join(one_form(text).casefold().split())
    said = said if {*said} == {"?"} else said.rstrip(" .!?")
    if _ASKS_FOR_ALL.fullmatch(said):
        return HELP_ALL_TEXT
    return HELP_TEXT if _ASKS_FOR_HELP.fullmatch(said) else None


def _with_the_help(member_id: int, reply: str, *, is_lost: bool) -> str:
    """How to see what moss can do stands in the second reply in a row that says it has not understood. Not beside
    another command: one is enough."""
    running = chat_plans._state(member_id)
    was_lost, running.is_lost = running.is_lost, is_lost
    is_told = was_lost and is_lost and "Schreib: " not in reply
    return reply.replace(UNKNOWN_TEXT, UNKNOWN_AGAIN_TEXT) if is_told else reply


def _count(conn: sqlite3.Connection, member_id: int, now: int, turn: _Turn) -> None:
    """For the sums of the pilot. A message that was not taken up has none."""
    if turn.by is None:
        return None
    pilot.add(conn, now, turn.by)
    if _has_asked(conn, member_id, now, turn):
        pilot.add(conn, now, "asked")
    return None


def _write_down(
    conn: sqlite3.Connection,
    member_id: int,
    text: str,
    now: int,
    turn: _Turn,
    was: protocol.Private | None,
    before: feedback.Last | None,
) -> None:
    """The entry in the protocol of this parent, if they want one, and in memory the message to which a `Feedback: …`
    may belong. A message about the protocol itself is neither."""
    if was is None or turn.reply is None or turn.is_protocol:
        return _go_on_with_the_talk(conn, member_id, text, now, turn, may_stand=False)
    text = text if turn.held is None else turn.held
    asked = _has_asked(conn, member_id, now, turn)
    is_kept = turn.is_entering or sundays.is_only_for_the_writer(text, turn.reply, turn.was, by_code=turn.by == "code")
    written = turn.reply.replace(turn.free, protocol.free_answer(turn.does)) if turn.free else turn.reply
    heard = protocol.Heard(
        text, written, turn.by, asked, turn.is_unread, turn.was.empties_head, is_kept, turn.is_released
    )
    texts, is_answer = protocol.note(conn, member_id, now, was, heard), is_bare_answer(text)
    # a "nein" by itself says nothing, and what was released is for Claude, not for a file
    if texts is not None and not turn.is_released and (before is not None or not is_answer):
        by = "small" if turn.is_by_small and turn.by == "code" else turn.by
        answered = before if is_answer else None
        offered = confirm.thoughts_asked_about(conn, member_id) if turn.is_unread else ()
        feedback.remember(member_id, now, texts[0], turn.reply, by, asked=asked, answered=answered, offered=offered)
    return _go_on_with_the_talk(conn, member_id, text, now, turn, may_stand=texts is not None)


def _go_on_with_the_talk(
    conn: sqlite3.Connection, member_id: int, text: str, now: int, turn: _Turn, *, may_stand: bool
) -> None:
    """The one place where the talk for Claude goes on or ends."""
    if not turn.talks:
        return
    if chat_facts.command(one_form(text)) == "release":  # it has released nothing: nothing that Claude could use
        return
    if turn.has_forgotten or (
        turn.is_protocol and not _safely(conn, member_id, _keeps_protocol(conn, member_id, now), False)
    ):
        talk.end()
        memory.drop_talks(conn)
        memory.scrub(conn)
        return
    may_stand &= not switch.stays_by_form(conn, member_id, text, now)
    may_stand &= chat_facts.hold(conn, member_id, one_form(text), now, is_message=True) is None
    reply = turn.free if turn.is_released and turn.free else turn.reply  # only what Claude knows is released with it
    beside = "" if turn.own is None else " ".join((reply or "").replace(turn.free, " ").split())
    said = talk.Turn(
        text, reply, turn.own, turn.open, turn.proposed, now, turn.is_released, short=turn.short, beside=beside
    )
    people = chat_plans._names(conn, member_id).values() if turn.is_secret else ()
    talk.note(member_id, said, may_stand=may_stand, is_secret=turn.is_secret, people=people)


def _keeps_protocol(conn: sqlite3.Connection, member_id: int, now: int) -> Callable[[], bool]:
    return partial(protocol.is_on, conn, member_id, now)


def _feedback_text(
    conn: sqlite3.Connection, member_id: int, text: str, now: datetime, knew: Knew | None
) -> str | feedback.Normal | None:
    """The answer to `Feedback: …`, and to moss's own question about one. Before everything else and outside of
    `_one_message`: whatever waits for an answer goes on waiting, and nothing here can be meant by `zurück`. An error
    here costs no answer."""
    at, is_later = int(now.timestamp()), snooze(one_form(text), now) is not None
    waits = partial(_what_waits, conn, member_id, at, knew)
    beside = partial(feedback.laid_beside, conn, member_id, text, at, knew, is_later=is_later, waits=waits)
    if (said := _safely(conn, member_id, beside, None)) is not None:
        return said
    return _safely(conn, member_id, partial(feedback.claim, conn, member_id, text, at, waits=waits), None)


def _left_text(conn: sqlite3.Connection, member_id: int, text: str, now: datetime, knew: Knew | None) -> str:
    """The line above the answer if this message leaves "Meinst du mich?" without one, or nothing."""
    at, is_later = int(now.timestamp()), snooze(one_form(text), now) is not None
    leaves = partial(feedback.leaves_open, conn, member_id, text, at, knew, is_later=is_later)
    return LEFT_TEXT if _safely(conn, member_id, leaves, None) else ""


def _what_waits(conn: sqlite3.Connection, member_id: int, now: int, knew: Knew | None) -> feedback.Waits:
    """What would a yes be for now? In doubt for something else."""
    last, was = receipt.last_text(conn, member_id, now, knew), settling.before(conn, member_id, now, knew)
    if replace(was, thoughts=()) != settling.Before() or chat_facts.asked_at(conn, member_id, now):
        return "other"
    if chat_enter.is_waiting(conn, member_id, now, knew):  # for its day, its time or the yes
        return "other"
    if not confirm.waiting(conn, member_id):
        is_over = last is None or (last.kind in ("info", "changed", "back") and last.about != "report")
        return "nothing" if is_over else "other"
    is_thought = last is not None and (last.kind, last.about) == ("question", "?") and bool(was.thoughts)
    return "thought" if is_thought and confirm.offered(conn, member_id, now) is None else "other"


def _protocol_text(conn: sqlite3.Connection, member_id: int, about: protocol.Reply, now: int, turn: _Turn) -> str:
    """The answer about the protocol. Below it an offer it has passed over, unless it asks something itself."""
    turn.said, turn.is_protocol = about.said, True
    if about.said.about == "report":
        return about.text
    again = _safely(conn, member_id, partial(protocol.ask_again, conn, member_id, now), None)
    if again is None:
        return about.text
    turn.said = receipt.LastText("question", now, about="?")
    _safely(conn, member_id, partial(settling.passed, conn, member_id, now), None)
    return below(about.text, again)


def _after_report(conn: sqlite3.Connection, member_id: int, about: protocol.Reply, now: int, turn: _Turn) -> str:
    """The answer to the yes or no about a report, and below it what was open before: a thought, or the question of the
    first weeks."""
    text = _protocol_text(conn, member_id, about, now, turn)
    if turn.said is not about.said:
        return text
    question = _safely(conn, member_id, partial(settling.comes_back, conn, member_id, now, turn.knew), None)
    return below(text, question)


def _asks(conn: sqlite3.Connection, member_id: int, now: int, turn: _Turn, reply: str) -> bool:
    """Does this reply want an answer? Then no other question is the last one of moss."""
    choice = confirm.asked_choice(conn, member_id)
    has_chosen = choice is not None and choice.asked_at == now
    return turn.asks or has_chosen or chat_plans.has_asked(member_id) or settling.asks(reply)


@contextmanager
def _one_message(
    conn: sqlite3.Connection, member_id: int, text: str, now: int, knew: Knew | None, *, talks: bool
) -> Iterator[_Turn]:
    """All that is changed in here belongs together for `zurück`, and the reply is the last text of moss afterwards."""
    is_kept = chat_plans.is_to_keep(text, chat_plans.called(conn, member_id))
    turn, was = (
        _Turn(
            knew, is_kept=is_kept, is_secret=is_kept, talks=talks, is_head=settling.is_nearly_the_head(one_form(text))
        ),
        protocol.before(conn, member_id, now),
    )
    before = feedback.take_last(member_id)
    with memory.one_operation(conn, member_id):
        yield turn
    _note_reply(conn, member_id, now, turn)
    _safely(conn, member_id, partial(_count, conn, member_id, now, turn), None)
    _safely(conn, member_id, partial(_write_down, conn, member_id, text, now, turn, was, before), None)


def _who_answer(
    conn: sqlite3.Connection, member_id: int, msg: Inbound, now: int, knew: Knew | None
) -> chat_plans.WhoAnswer | None:
    """An answer to "Wer übernimmt …?": in the message that was quoted, or in the last one that its writer has read."""
    asked_in = msg.quoted
    if asked_in is None and receipt.has_asked_who(member_id):
        last = receipt.last_text(conn, member_id, now, knew)
        asked_in = None if last is None else last.asks_who
    return None if asked_in is None else chat_plans.who_answer(conn, member_id, msg.text, asked_in, now)


def respond(
    conn: sqlite3.Connection,
    member_id: int,
    msg: Inbound,
    now: datetime,
    *,
    engine: brain.Engine | None = None,
    send_now: SendNow = None,
    knew: Knew | None = None,
) -> list[Outbound]:
    """`knew`: what the writer of this message could know. None: everything, as in the terminal."""
    now_ts = int(now.timestamp())
    local.here().begin(partial(family.names, conn))
    left = _left_text(conn, member_id, msg.text, now, knew)
    about_moss = _feedback_text(conn, member_id, msg.text, now, knew)
    if isinstance(about_moss, feedback.Normal):
        msg = replace(msg, text=about_moss.text, quoted=None)
    elif about_moss is not None:
        confirm.let_held_go(member_id)
        return [Outbound(msg.sender, below(left, about_moss))]
    was_offered = receipt.has_offered_to_keep(member_id)
    for_both = {*confirm.thoughts_asked_about(conn, member_id, for_both=True)}
    has_claude = engine is not None
    with _one_message(conn, member_id, msg.text, now_ts, knew, talks=engine is not None and engine.talks) as turn:
        if (which := _asks_for_help(msg.text)) is not None:
            msg, turn.help = replace(msg, text="Hilfe"), which
        whose = _safely(conn, member_id, partial(_who_answer, conn, member_id, msg, now_ts, knew), None)
        if whose is not None:
            msg = replace(msg, text=whose.typed)
            turn.takes, turn.asks_which = whose.takes if len(whose.takes) > 1 else (), whose.reply
        has_asked = protocol.has_asked(conn, member_id, now_ts, knew)
        said = confirm.read_answer(msg.text)
        # "passt" can be the answer to a question of the first weeks that is still open: then only a "ja" reports
        is_unsure = has_asked and said is not None and said.yes and not said.is_plain
        if has_asked and not (is_unsure and settling.before(conn, member_id, now_ts, knew).topic is not None):
            is_later = snooze(one_form(msg.text), now) is not None
            if (about := protocol.answer(conn, member_id, msg.text, now_ts, knew, is_later=is_later)) is not None:
                confirm.let_held_go(member_id)
                return [Outbound(msg.sender, below(left, _after_report(conn, member_id, about, now_ts, turn)))]

        def heard() -> switch.Heard:
            is_private = turn.is_kept or _asks_about_private(conn, member_id, now_ts, knew)
            was = settling.before(conn, member_id, now_ts, knew)
            is_time = _with_time(conn, member_id, one_form(msg.text), now, knew) != one_form(msg.text)
            is_taken = which is not None or bool(turn.takes or turn.asks_which)
            return switch.Heard(conn, member_id, msg.text, now_ts, was, knew, engine, is_private, is_time, is_taken)

        def is_free() -> bool:
            return turn.talks and not switch.is_for_code(heard())

        if (
            knew is not None
            and (crossed := _crossed_text(conn, member_id, msg.text, now, knew, msg.quoted, is_free)) is not None
        ):
            turn.reply = below(left, _with_the_mark(conn, member_id, now_ts, turn, crossed))
            return [Outbound(msg.sender, turn.reply)]
        ended: tuple[str, ...] = ()
        released = _about_the_release(conn, member_id, heard, engine, turn)
        if isinstance(released, str):
            turn.by, turn.reply = "code", below(left, released)
            return [Outbound(msg.sender, turn.reply)]
        if released is not None and turn.held is not None:
            msg = replace(msg, text=turn.held, quoted=None)
        elif turn.talks and _ends_the_releases(one_form(msg.text)):
            for gone in (ended := talk.end_releases(member_id, now_ts)):
                protocol.leave_out(member_id, now_ts, gone, by_model=True)
        asked = confirm.asks_about_a_talk(conn, member_id)
        # "lösch das" is no no to "Soll ich den Gedanken „…“ löschen?"
        if asked is not None and released is None and chat_talk.is_no_more(msg.text):
            msg = replace(msg, text="ok" if asked.is_final and chat_talk.is_forget_that(msg.text) else "nein")
        chat_plans.heard(member_id, msg.text, None if knew is None else knew.text)
        turn.by = "code"  # unless `_understood_text` finds out something else
        turn.first = first = state.first_contact(conn, member_id, now_ts)
        settling.begin(conn, member_id, now_ts)
        turn.was = settling.before(conn, member_id, now_ts, knew)
        end = state.paused_until(conn, member_id, now_ts)
        whole, asked_of = None, list[confirm.Answer]()
        found = released or _talk_with_claude(conn, member_id, heard, engine, turn)
        still_looking = found if isinstance(found, str) else None
        is_talk, is_anew = isinstance(found, talk.Talk), False
        turn.may_release = isinstance(found, talk.NoTalk) and found.may_release
        if isinstance(found, talk.NoTalk) and found.was_asked:
            engine, turn.lost, turn.says = None, found.reason, found.says
        elif isinstance(found, talk.NoTalk) and found.reason == "private":
            engine = None  # not in another form either
        choice = confirm.asked_choice(conn, member_id)
        visit = None if is_talk or still_looking else visits.answer(conn, member_id, msg.text, now_ts, knew)
        done = "" if is_talk else still_looking or visit
        settled = sundays.answer(conn, member_id, msg.text, now_ts, turn.was) if done is None else None
        if settled is not None:
            done = settled.text
            if settled.way_out is not None:
                turn.said = receipt.LastText("info", now_ts, about="setting", thing=settled.way_out)
        if done is None:
            done = _only_a_wish(conn, member_id, msg.text, now_ts, turn)
        if done is None:
            done = chat_plans.notes_answer(conn, member_id, msg.text, now_ts, engine, send_now, knew)
            if done is None:
                done = chat_talk.belongs(conn, member_id, msg.text, now_ts, engine, send_now, knew)
            if done is None:
                done = chat_talk.not_any_more(conn, member_id, msg.text, now_ts, knew)
            if done is None:
                done = chat_talk.only_for_me(conn, member_id, msg.text, now_ts)
        if done is None:
            done = _chosen_text(conn, member_id, msg.text, now_ts, knew)
        if done is None:
            done = _done_while_asked(conn, member_id, msg.text, now_ts, knew)
        if done is None:
            knows = (lambda number: True) if knew is None else knew.plan
            done = chat_talk.everything(conn, member_id, msg.text, now_ts)
        if done is None:
            whole = chat_talk.all_yes(conn, member_id, msg.text, now_ts, knows, engine, knew)
            done = None if whole is None else whole.reply
        if done is None:
            typed = msg.text if whole is None else whole.instead
            asked_of = [confirm.answer(conn, member_id, f"ja {n}", now_ts) for n in (whole.family if whole else ())]
            read = partial(chat_plans.before_yes, conn, member_id, typed, now_ts)
            typed = _safely(conn, member_id, read, None) or typed
            answered = confirm.answer(conn, member_id, typed, now_ts, agreed.carry)
        elif isinstance(found, talk.Talk):  # whatever waited was not answered
            is_anew = _is_offered_anew(conn, member_id, found, now_ts)
            answered = confirm.answer(conn, member_id, msg.text, now_ts)
        else:
            answered = confirm.Answer("none", None)
        beside = (
            "" if whole is None or done is not None else "\n".join([*map(entry_text, asked_of), whole.beside]).strip()
        )
        is_settled = answered.outcome == "kept" or (answered.agreed is not None and answered.agreed.done)
        if answered.proposed is not None and is_settled:
            talk.settle(member_id, now_ts, answered.proposed.lines.__contains__)
        turn.has_forgotten = _has_forgotten(conn, member_id, answered, choice)
        core, more, claimed = done or "", None, False
        if isinstance(found, talk.Talk):
            core, claimed = _talked(conn, member_id, msg.text, found, now_ts, turn), True
        elif done is not None:
            pass  # nothing else reads it
        elif answered.outcome in ("none", "dropped"):
            core, more, claimed = _new_text(conn, member_id, msg.text, answered, now, engine, send_now, turn)
            if not turn.is_unread:
                stays = partial(chat_dates.still_there, conn, member_id, msg.text, now_ts, core)
                core = below(_safely(conn, member_id, stays, None), core)
        else:
            core, more = _answered_text(conn, member_id, answered, end, now_ts, engine, send_now)
            if whole is not None and whole.is_short and answered.outcome == "activated":
                core = PLANNED_TEXT
            if whole is not None and whole.takes and answered.outcome == "activated":
                takes = [((number,), who) for number, who in whole.takes]
                hand_out = partial(chat_plans.hand_out, conn, member_id, takes, now_ts)
                more = _safely(conn, member_id, hand_out, more)  # so moss need not ask who does it
            core = below(beside, core)
            think_on = partial(chat_talk.think_on, conn, member_id, answered, now_ts, engine, send_now)
            more = below(more, _safely(conn, member_id, think_on, None)) or None
            if (how := _way_out(answered)) is not None:
                own = answered.saved_id if answered.for_member is None else None
                turn.said = receipt.LastText("info", now_ts, own, thing=how)
            elif answered.agreed is not None and answered.agreed.entered and not answered.agreed.can_go_back:
                turn.said = receipt.LastText("info", now_ts, about="enter")
            elif answered.done is not None and answered.done.kind == "enter":
                turn.is_entering = True
                if answered.done.days:
                    turn.said = receipt.LastText("info", now_ts, about="enter")
            if answered.agreed is not None and answered.agreed.done:
                turn.short = DONE_SO_TEXT
            if more is None and turn.short:
                left_over = partial(_ask_for_the_rest, conn, member_id, now_ts)
                more = _safely(conn, member_id, left_over, None)
                turn.is_unread = turn.asks = more is not None
        waited = partial(chat_talk.go_on_waiting, conn, member_id, now_ts, engine, send_now)
        more = below(more, _safely(conn, member_id, waited, None)) or None
        core = _with_the_mark(conn, member_id, now_ts, turn, core)
        # decided on the bare core, before any prefix; the help says itself who is speaking
        is_help_text = core in (HELP_TEXT, HELP_ALL_TEXT)
        if visit is None and not is_help_text:
            chat_plans.end_visits_after(member_id, f"{core}\n{more or ''}")
        # with every access: thinking may send without the release for understanding
        notice = CLAUDE_NOTICE if has_claude else ""
        reply = below(core, notice) if is_help_text else core
        if more is not None:
            reply = below(reply, more)
        if answered.lost is not None:
            # "Der Vorschlag bleibt offen." is no answer to a message that was taken up, and a word is no proposal
            word = answered.outcome == "dropped" and answered.about == "word"
            # nobody has asked for the offer to keep a thought, so a message moss has understood needs no word about it
            kept = confirm.thoughts_asked_about(conn, member_id)  # with those of before, or only new ones
            is_kept = turn.was.empties_head and {*turn.was.thoughts} <= {*kept}
            is_passed_over = answered.lost == "thoughts" and ((was_offered and not turn.is_unread) or is_kept)
            if turn.is_protocol and not turn.was.thoughts:  # the protocol brings only those back
                is_passed_over = False
            is_passed_over |= answered.lost == "enter" and turn.is_entering  # "nein, um 11": asked again
            is_passed_over |= answered.lost == "talk" and is_talk  # Claude has read it beside this message
            if not is_passed_over and (answered.lost != "activate" or not (claimed or word)):
                # the command may have changed something: "Nichts geändert." above its reply would be wrong
                said = NOT_AGREED_TEXT if answered.lost == "talk" else UNDONE_TEXTS[answered.lost]
                if claimed and said == UNDONE_TEXTS["done"]:
                    said = LAPSED_TEXT
                reply = below(said, reply)
            elif for_both and (now_asked := {*confirm.thoughts_asked_about(conn, member_id, for_both=True)}):
                reply = below(chat_over.NOT_KEPT_TEXT, reply) if for_both != now_asked else reply
        elif answered.outcome == "dropped" and not is_anew:
            reply = below(DROPPED_PREFIX.strip(), reply)
        elif turn.has_lost_entry and not turn.is_entering:
            reply = below(UNDONE_TEXTS["enter"], reply)
        hello = ""  # who is speaking: a message of its own, so that the reply does not drown in it
        if first and not is_help_text:
            # the reply to a hello has its own; `removeprefix` would take the styles away
            rest = reply.removeprefix("Hallo! ") if reply.startswith("Hallo! ") else reply
            hello = below(FIRST_CONTACT_TEXT if rest == reply else WELCOME_TEXT, notice)
            reply = rest
        is_own = settled is not None or visit is not None or is_help_text  # nothing in it asks back
        if not is_own and settling.asks_back(f"{core}\n{more or ''}"):
            turn.asks |= now_ts not in chat_facts.asked_at(conn, member_id, now_ts)  # not a question about the family
        asks = settled is None and not is_help_text and _asks(conn, member_id, now_ts, turn, f"{core}\n{more or ''}")
        is_report = False
        if turn.is_protocol and turn.said is not None:  # not what stands in an entry that it shows
            is_report = turn.said.about == "report"
            asks = is_report or turn.said.kind == "question"
        # not below something that is done already
        may_release = turn.may_release and keep.changed_at(conn, member_id, now_ts) != now_ts
        by_yes = may_release and not asks
        asks |= by_yes
        # beside the question about a report another one stays open, unless a yes could mean both
        if asks and not (is_report and turn.was.topic not in settling.ASK_YES_OR_NO):
            _safely(conn, member_id, partial(settling.passed, conn, member_id, now_ts), None)
        go_on = partial(sundays.go_on, conn, member_id, msg.text, now_ts, turn.was, asks=asks)
        if (question := _safely(conn, member_id, go_on, None)) is not None:
            reply = below(reply, question)
        elif turn.is_kind and not asks and now_ts not in chat_facts.asked_at(conn, member_id, now_ts):
            again = _safely(conn, member_id, partial(settling.still_open, conn, member_id, now_ts, turn.was), None)
            reply = below(reply, again)
        if may_release:
            by_yes = by_yes and not switch.is_asked(heard())
            reply = _with_the_release(member_id, msg.text, now_ts, reply, turn.thought, by_yes=by_yes)
        elif talk.has_released(member_id, now_ts):
            reply = _asks_no_further(reply)
        if ended:
            reply = below(RELEASE_OVER_TEXT, reply)
        if has_asked and not turn.is_protocol:
            reply = below(protocol.PASSED_TEXT, reply)
        is_lost = not may_release and (turn.is_unread or UNKNOWN_TEXT in reply)
        reply = below(left, _with_the_help(member_id, reply, is_lost=is_lost))
        turn.reply = reply
        chat_talk.note_said(member_id, reply, now_ts)
        return [Outbound(msg.sender, text) for text in (hello, reply) if text]
