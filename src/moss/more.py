"""The order in which the parts of waves 6 and 7 are asked, and nothing else (part W6-0).

- `first` and `last` are called by `chat`: before `chat_plans.claim`, and after everything the code knows by itself.
- `weekly` and `daily` gather the new blocks of a briefing. A block that fails is left out, and the briefing says so. A
  week never gets more than `MOST_LINES` new lines: what does not fit is not noted as shown and comes a week later.
- A morning has one question at most: what else moss has asked, then those that belong to the week
  (`sundays.after_week`, `sundays.about_words`), then the one of the first two weeks (`settling.daily`).
"""

import logging
import sqlite3
from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import date, datetime
from typing import Final

from moss import (
    chat_ask,
    chat_away,
    chat_care,
    chat_dates,
    chat_enter,
    chat_goes,
    chat_head,
    chat_known,
    chat_load,
    chat_match,
    chat_moved,
    chat_next,
    chat_open,
    chat_over,
    chat_plans,
    chat_rules,
    chat_talk,
    chat_wait,
    confirm,
    far_view,
    memory,
    portions,
    settling,
    sundays,
)
from moss.brain import Engine
from moss.briefing import Extra, Line, Part
from moss.cli_text import GATHERED_TEXT, NOT_TOUCHED_TEXT, quote
from moss.keep import Done
from moss.scheduler import TZ

log = logging.getLogger(__name__)

MOST_LINES: Final = 10  # new ones in a weekly briefing, all blocks with their headings together
MOST_CHARS: Final = 199  # in one of these lines
FAILED_TEXT: Final = "Einen Teil konnte ich nicht lesen."

_FRONT: Final = (
    *(chat_head, chat_load, chat_away, chat_care, chat_rules, chat_open, chat_wait, chat_moved, chat_next),
    *(chat_dates, chat_goes, chat_match),
)
_ANSWERS: Final = {
    "thoughts": chat_head,
    "later": chat_load,
    "away": chat_away,
    "care": chat_care,
    "forget": chat_known,
    "goes": chat_goes,
    "enter": chat_enter,
}


# ---- a message ---------------------------------------------------------------------------------------------------


def first(
    conn: sqlite3.Connection,
    member_id: int,
    text: str,
    now: int,
    engine: Engine | None,
    send_now: Callable[[str], object] | None,
) -> str | None:
    """Before `chat_plans.claim`, with the same meaning."""
    for claim in (chat_goes.claim_offered, *(part.claim for part in _FRONT), chat_goes.claim_loose):
        reply = claim(conn, member_id, text, now, engine, send_now)
        if reply is not None:
            if confirm.gathers(conn, member_id):  # else "lieber nicht" would be an answer to a plan
                chat_plans.end_talk(member_id)
            chat_plans.forget_text(member_id)
            return reply
    return None


def last(
    conn: sqlite3.Connection,
    member_id: int,
    text: str,
    now: int,
    engine: Engine | None,
    send_now: Callable[[str], object] | None,
) -> str | None:
    """After everything else that the code knows by itself, before the parser and Claude."""
    return chat_ask.claim(conn, member_id, text, now, engine, send_now) or chat_goes.cannot(conn, member_id, text, now)


def answered(conn: sqlite3.Connection, member_id: int, done: Done, now: int) -> str:
    """The reply after the yes to several things. What was left alone is named here, for every kind."""
    said = _ANSWERS[done.kind].answered(conn, member_id, done, now)
    is_left_alone = bool(done.left) and replace(done, left=()) == Done(done.kind)  # all of it
    lines = [said or GATHERED_TEXT] if said or not is_left_alone else []
    if done.left:
        today = datetime.fromtimestamp(now, TZ).date()
        names = [_left(one, today) for one in done.left]
        # a day without its year ends with a full stop, and so does the sentence
        lines.append(NOT_TOUCHED_TEXT.format(left=", ".join(names).removesuffix(".")))
    return "\n".join(lines)


def _left(one: int | date | tuple[date, str], today: date) -> str:
    if isinstance(one, tuple):
        return f"{chat_plans.day_words(one[0], today)} ({quote(one[1])})"
    return chat_plans.day_words(one, today) if isinstance(one, date) else str(one)


# ---- a briefing --------------------------------------------------------------------------------------------------


class _Blocks:
    """Reads the blocks one by one. The log gets only the type of an error."""

    def __init__(self) -> None:
        self.parts: list[Part] = []
        self.has_failed = False

    def read(self, part: Callable[[], Part | None], *, asks: bool = False) -> bool:
        """Did it have something to say? `asks`: it wants an answer or something to be done."""
        try:
            found = part()
        except Exception as exc:
            log.warning("part of a briefing failed: %s", type(exc).__name__)
            self.has_failed = True
            return False
        if found is None or not (found.lines or found.closing):
            return False
        self.parts.append(replace(found, asks=asks))
        return True


def weekly(conn: sqlite3.Connection, member_id: int, today: date, now: int) -> Extra:
    """In the order in which they get their room: first what cannot wait for a week."""
    blocks = _Blocks()
    blocks.read(lambda: chat_care.weekly(conn, member_id, today, now), asks=True)
    blocks.read(lambda: chat_moved.weekly(conn, member_id, today, now), asks=True)
    blocks.read(lambda: chat_next.weekly(conn, member_id, today, now))
    blocks.read(lambda: chat_open.weekly(conn, member_id, today, now), asks=True)
    blocks.read(lambda: chat_head.weekly(conn, member_id, today, now), asks=True)
    if not blocks.read(lambda: far_view.weekly(conn, member_id, today, now)):  # else the rule waits for a week
        blocks.read(lambda: chat_rules.weekly(conn, member_id, today, now), asks=True)
    room = MOST_LINES - blocks.has_failed
    fitting = []
    for part in blocks.parts:
        around = (part.heading is not None) + (part.closing is not None)
        lines = part.lines[: max(room - around, 0)]
        if around > room or (part.lines and not lines):
            continue
        room -= around + len(lines)
        fitting.append(
            Part(
                None if part.heading is None else _short(part.heading),
                tuple(replace(line, text=_short(line.text)) for line in lines),
                None if part.closing is None else _short(part.closing),
                part.sends,
                part.sent,
                asks=part.asks,
            )
        )
    return _extra(conn, fitting, blocks.has_failed)


def daily(
    conn: sqlite3.Connection,
    member_id: int,
    today: date,
    last: date | None,
    now: int,
    *,
    is_asked: bool = False,
) -> Extra:
    """`is_asked`: the briefing has a question already, besides these blocks."""
    blocks = _Blocks()
    blocks.read(lambda: chat_enter.daily(conn, member_id, today, now))
    blocks.read(lambda: chat_match.daily(conn, member_id, today, now))
    blocks.read(lambda: chat_goes.daily(conn, member_id, today, now))
    # a step that has waited until today is told in any case, what is left of an old plan has time until tomorrow
    waits = blocks.read(lambda: chat_wait.daily(conn, member_id, today, now), asks=True)
    is_asked = is_asked or waits or blocks.read(lambda: chat_over.daily(conn, member_id, today, now), asks=True)
    blocks.read(lambda: chat_moved.daily(conn, member_id, today, now), asks=True)
    blocks.read(lambda: chat_next.daily(conn, member_id, today, now))
    blocks.read(lambda: chat_away.daily(conn, member_id, today, last, now))
    blocks.read(lambda: chat_care.daily(conn, member_id, today), asks=True)
    n = len(blocks.parts)
    is_plan = blocks.read(lambda: chat_talk.daily(conn, member_id, today, now, is_asked=is_asked))
    is_other = not (is_asked or is_plan) and (
        blocks.read(lambda: sundays.after_week(conn, member_id, today, now))
        or blocks.read(lambda: sundays.about_words(conn, member_id, today, now))
        or blocks.read(lambda: settling.daily(conn, member_id, today, now, is_asked=False))
    )
    extra = _extra(conn, blocks.parts, blocks.has_failed)
    if is_asked or is_other:

        def sent(before: Callable[[], None] = extra.sent) -> None:
            before()
            portions.has_asked(conn, member_id, today)

        extra = replace(extra, sent=sent)
    if not (is_plan or is_other):
        return extra
    return replace(extra, blocks=(*extra.blocks[:n], *extra.blocks[n + 1 :]), last=extra.blocks[n])


def _short(text: str) -> str:
    """One line. A long one ends with "…", and a title that is cut there is closed again."""
    line = " ".join(text.split())
    if len(line) <= MOST_CHARS:
        return line
    cut = f"{line[: MOST_CHARS - 2]}…"
    return cut + ("“" if cut.count("„") > cut.count("“") else "")


def _extra(conn: sqlite3.Connection, parts: Sequence[Part], has_failed: bool) -> Extra:
    """If a part has failed, the briefing goes out even without anything else: a deadline could have stood in it."""

    def sent() -> None:
        for part in parts:
            try:
                with memory._transaction(conn):
                    part.sent(tuple(line.number for line in part.lines if line.number is not None))
            except Exception as exc:
                if not conn.in_transaction:  # SQLite itself has undone everything, also what the caller has noted
                    raise
                log.warning("part of a briefing not noted: %s", type(exc).__name__)

    return Extra(
        (*parts, *((Part(None, (Line(FAILED_TEXT),)),) if has_failed else ())),
        has_failed or any(part.sends for part in parts),
        sent,
        frozenset().union(*(part.steps for part in parts)),
    )
