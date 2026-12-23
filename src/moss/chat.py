"""Chat path of a member's message (parts 1c-2 and 1c-3): answer a pending proposal, pause, or propose a new one.

Nothing here saves anything: only `confirm.answer` does, and only for an exact `ja` as the very next message or
for a `ja 14` with the number of an open proposal.
No log line carries a text, an address or an id.

Order of the database calls (binding): everything that only shapes the reply runs BEFORE `confirm.answer`, so a
failure there decides nothing and the offer stays pending. After `answer` has committed, the only database calls
are the ones that ARE the requested action (`state.pause`, `state.resume`, `confirm.offer`, `receipt.settle`); a
failure in one of those propagates (no reply, the app audits `handler_failed`) and can never hide a committed save.
"""

import sqlite3
from datetime import datetime
from functools import partial
from types import MappingProxyType
from typing import Final

from moss import brain, confirm, family, receipt, state
from moss.channel import Inbound, Outbound
from moss.cli_text import (
    ACTIVATED_TEXTS,
    ASK_TEXT,
    CLAUDE_NOTICE,
    DAMAGED_TEXT,
    DISCARDED_TEXT,
    DOWN_TEXT,
    DROPPED_PREFIX,
    ENTRY_EXPIRED_PREFIX,
    ENTRY_FAILED_TEXT,
    ENTRY_PAST_TEXT,
    EXPIRED_TEXT,
    FAILED_TEXT,
    FIRST_CONTACT_TEXT,
    FORGOTTEN_TEXT,
    HEALTH_LONG_TEXT,
    HEALTH_TEXT,
    HELP_TEXT,
    LATER_FAILED_TEXT,
    LATER_TEXT,
    NO_TEXT_TEXT,
    NO_TIME_FOR_TEXT,
    NO_TIME_TEXT,
    NOT_OPEN_TEXT,
    NOT_PAUSED_TEXT,
    NOTHING_OPEN_TEXT,
    OPEN_NOTE,
    PAST_TEXT,
    PAUSE_HINT_TEXT,
    PAUSE_NOTE,
    PAUSED_TEXT,
    PLAN_FINISHED_NOTE,
    QUOTA_TEXT,
    RECEIPT_TEXT,
    REJECTED_TEXTS,
    RESUMED_TEXT,
    SAVED_TEXT,
    SNOOZE_UNCLEAR_TEXT,
    STEP_PAST_TEXT,
    STEP_TEXTS,
    UNDONE_TEXTS,
    UNKNOWN_TEXT,
)
from moss.parse import Unclear, snooze
from moss.privacy import Name
from moss.scheduler import TZ
from moss.visible import one_form

_WEEKDAYS: Final = ("Mo", "Di", "Mi", "Do", "Fr", "Sa", "So")

# What a parent reads if nobody understood the message, by the one reason of `brain` (plan V4, D7). A question for the
# missing piece always comes first. No default: a test compares the keys with the reasons.
WHY_TEXTS: Final = MappingProxyType(
    {
        **dict.fromkeys(("code", "asked", "off", "long", "empty", "marker"), UNKNOWN_TEXT),
        **dict.fromkeys(("refusal", "answer", "schema", "length"), UNKNOWN_TEXT),
        "health": HEALTH_TEXT,
        "family": DAMAGED_TEXT,
        **dict.fromkeys(("limit", "budget"), QUOTA_TEXT),
        **dict.fromkeys(("pause", "own", "private", "error"), DOWN_TEXT),
        **dict.fromkeys(("net", "timeout", "http", "size", "internal", "blocked"), DOWN_TEXT),
        **dict.fromkeys(("date", "auth", "cert", "key"), DOWN_TEXT),
    }
)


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


def entry_text(answered: confirm.Answer) -> str:
    """The reply to a `ja`, `nein` or `ja 14` that met an entry, a step or something to forget (part V3)."""
    outcome, action = answered.outcome, answered.action
    if outcome == "activated" and answered.kind is not None:
        return ACTIVATED_TEXTS[answered.kind].format(text=answered.text)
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
        return ENTRY_EXPIRED_PREFIX + UNDONE_TEXTS[action]
    if outcome == "not_open":
        return NOT_OPEN_TEXT
    if outcome == "entry_past":
        return ENTRY_PAST_TEXT
    if outcome == "step_past":
        return STEP_PAST_TEXT
    return ENTRY_FAILED_TEXT


def why_text(reason: str, text: str) -> str:
    """The reply to a message nobody understood."""
    if reason == "health" and (len(text.strip().splitlines()) > 1 or len(text) > brain.MAX_PIECE):
        return HEALTH_LONG_TEXT  # a letter: an example sentence would not help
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


def respond(
    conn: sqlite3.Connection, member_id: int, msg: Inbound, now: datetime, *, engine: brain.Engine | None = None
) -> list[Outbound]:
    now_ts = int(now.timestamp())
    first = state.first_contact(conn, member_id, now_ts)
    end = state.paused_until(conn, member_id, now_ts)
    answered = confirm.answer(conn, member_id, msg.text, now_ts)
    if answered.outcome == "saved":
        assert answered.due_at is not None  # noqa: S101 - `saved` always carries its due time
        core = SAVED_TEXT.format(when=when_text(datetime.fromtimestamp(answered.due_at, TZ)))
        if end is not None and answered.due_at < end:
            core += "\n" + PAUSE_NOTE.format(until=hhmm(end))
    elif answered.outcome == "discarded":
        core = DISCARDED_TEXT
    elif answered.outcome == "expired":
        core = EXPIRED_TEXT
    elif answered.outcome == "past":
        core = PAST_TEXT
    elif answered.outcome == "failed":
        core = FAILED_TEXT
    elif answered.outcome not in ("none", "dropped"):
        core = entry_text(answered)
    else:
        text = one_form(msg.text)  # not before: a `ja` counts letter by letter
        command = state.command(text)
        later = None
        if answered.outcome == "dropped":
            # `ok` after "Richtig? Antworte ja oder nein." means yes: never save it, never settle something else
            command = None if command == "done" else command
        if command is None and (answered.outcome == "none" or answered.lost is not None):
            later = snooze(text, now)  # not after a dropped offer; a dropped short question holds nothing back
        if command == "pause":
            core = PAUSED_TEXT.format(until=hhmm(state.pause(conn, member_id, now_ts)))
        elif command == "weiter":
            core = RESUMED_TEXT if state.resume(conn, member_id, now_ts) else NOT_PAUSED_TEXT
        elif command == "done":
            core = settled_text(receipt.settle(conn, member_id, "done", now_ts))
        elif isinstance(later, Unclear):
            core = SNOOZE_UNCLEAR_TEXT
        elif later is not None:
            core = settled_text(receipt.settle(conn, member_id, "later", now_ts, int(later.timestamp())))
        else:
            understood = brain.understand(text, now, engine, partial(_family, conn, member_id))
            outcome = understood.outcome
            if isinstance(outcome, brain.Offer):
                confirm.offer(conn, member_id, outcome.proposal, int(understood.now.timestamp()))
                core = ASK_TEXT.format(when=when_text(outcome.proposal.at), text=outcome.proposal.text)
            elif isinstance(outcome, brain.Ask):
                core = question_text(outcome)
            elif isinstance(outcome, brain.Help):
                core = HELP_TEXT
            elif isinstance(outcome, brain.PauseHint):
                core = PAUSE_HINT_TEXT
            else:
                core = why_text(understood.reason, text)
    # decided on the bare core, before any prefix; the help says itself who is speaking
    is_help_text = core == HELP_TEXT
    # true only while a message can go out: with an access and a release for understanding
    notice = CLAUDE_NOTICE if engine is not None and engine.released else ""
    reply = f"{core}\n{notice}" if is_help_text and notice else core
    if answered.lost is not None:
        reply = UNDONE_TEXTS[answered.lost] + "\n" + reply
    elif answered.outcome == "dropped":
        reply = DROPPED_PREFIX + reply
    if first and not is_help_text:
        reply = FIRST_CONTACT_TEXT + (f"{notice}\n" if notice else "") + reply
    return [Outbound(msg.sender, reply)]
