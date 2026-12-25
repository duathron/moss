"""A day that is too full: put off what can wait (part W6-2).

"Land unter" shows today and tomorrow in three parts: what has a deadline, appointments, and what only moss has
proposed. After one yes the last part moves a week further, never beyond the day of its plan, and stays a proposal.
Only steps of this parent, of both and of nobody: one of the other parent stands in no line and in no number.
moss never asks why.
"""

import sqlite3
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import replace
from datetime import date, datetime, timedelta
from typing import Final, Literal

from moss import agenda, briefing, chat_plans, cli_text, confirm, memory
from moss.agenda import Item
from moss.brain import Engine
from moss.briefing import Appointment
from moss.cli_text import YES_NO_TEXT, quote
from moss.keep import Done
from moss.memory import Gathered, Plan, PutOff
from moss.scheduler import TZ

WEEK: Final = timedelta(days=7)
NOTHING_TEXT: Final = "Für heute und morgen steht bei mir nichts. Termine, die ich nicht kenne, sehe ich nicht."
STAYS_TEXT: Final = "Das geht nicht weg:"
APPOINTMENTS_TEXT: Final = "Termine, die ihr selbst absagen müsstet:"
CAN_WAIT_TEXT: Final = "Das habe nur ich vorgeschlagen, es kann warten:"


def claim(
    conn: sqlite3.Connection,
    member_id: int,
    text: str,
    now: int,
    engine: Engine | None,
    send_now: Callable[[str], object] | None,
) -> str | None:
    """The answer to a whole message this file knows by itself. None: not ours."""
    if chat_plans._words(text) != ["land", "unter"]:
        return None
    here = datetime.fromtimestamp(now, TZ)
    today, tomorrow = here.date(), here.date() + timedelta(days=1)
    stays, waits, moves = [], [], []
    late = 0
    for item, plan, put_off in open_steps(conn, member_id, today, tomorrow):
        if item.on is None or item.on < today:
            late += 1
            continue
        when = _when(item.on, today)
        last = memory.last_day(plan)
        new = min(item.on + WEEK, last)
        if item.fixed or new <= tomorrow:
            line = f"{briefing._step(conn, member_id, item)}, {when}, {briefing._who(conn, member_id, item, today)}"
            stays.append(line if item.fixed else f"{line}, weil {_no_room(plan, today)}")
            continue
        line = f"{named(conn, member_id, item)}, {when}, dann {chat_plans.day_words(new, today)}"
        if new == last:
            line += f", das ist der {'Tag' if plan.end_on is None else 'letzte Tag'} von {quote(plan.title)}"
        whose = briefing._who(conn, member_id, item, today)
        waits.append(line + (f" ({whose})" if whose.endswith("angeboten") else ""))
        moves.append(replace(put_off, new_on=new))
    dates = [
        f"{_when(max(one.day, today), today)} {_appointment(one, today)}"
        for one in sorted(briefing.appointments(conn, member_id, today, tomorrow), key=briefing._by_time)
        if not _is_over(one, here)
    ]
    named_parts = ((STAYS_TEXT, stays), (APPOINTMENTS_TEXT, dates), (CAN_WAIT_TEXT, waits))
    lines = [line for heading, found in named_parts if found for line in (heading, *found)] or [NOTHING_TEXT]
    if unread := briefing.calendar_text(conn, member_id, here):
        lines.append(unread)
    if late:
        lines.append(
            "Dazu ist 1 Schritt überfällig, den habe ich nicht angefasst."
            if late == 1
            else f"Dazu sind {late} überfällig, die habe ich nicht angefasst."
        )
    if moves:
        if not confirm.gather(conn, member_id, Gathered("later", tuple(moves)), now):
            raise RuntimeError("nothing to ask about")
        which = "diesen Schritt" if len(moves) == 1 else f"diese {len(moves)}"
        lines.append(f"Soll ich {which} verschieben? {YES_NO_TEXT}")
    return "\n".join(lines)


def answered(conn: sqlite3.Connection, member_id: int, done: Done, now: int) -> str:
    """The reply after the yes to a question of `confirm.gather`. `more` adds what was left alone."""
    if not done.moved:
        return cli_text.UNDONE_TEXTS["later"]
    stay = "Es bleibt ein Vorschlag, keine Frist." if len(done.moved) == 1 else "Es bleiben Vorschläge, keine Fristen."
    said = f"Verschoben: {numbers(step for step, _ in done.moved)}. {stay}"
    return " ".join([said, *offers_end(conn, member_id, done)])


def _when(day: date, today: date) -> str:
    return "heute" if day == today else "morgen"


def _no_room(plan: Plan, today: date) -> str:
    last, title = memory.last_day(plan), quote(plan.title)
    if last < today:
        return f"{title} schon vorbei ist"
    return f"{title} {_when(last, today)} ist" if plan.end_on is None else f"{title} nur bis {_when(last, today)} geht"


def _is_over(one: Appointment, here: datetime) -> bool:
    """This morning's appointment cannot be cancelled in the afternoon."""
    return one.end == here.date() and one.at is not None and one.at < here.time() and one.last_day is None


def _appointment(one: Appointment, today: date) -> str:
    return briefing._clock(one if one.day >= today else replace(one, at=None), today)


# ---- also for `chat_away` ----------------------------------------------------------------------------------------


def open_steps(conn: sqlite3.Connection, member_id: int, today: date, last: date) -> list[tuple[Item, Plan, PutOff]]:
    """The open steps up to this day that wait for this parent, for both or for nobody, by day. Only what they may see.

    The `PutOff` holds the step as it is stored now; `new_on` is still its old day.
    """
    found = []
    for _, item in agenda._steps(conn, member_id, today, None):
        if item.on is None or item.on > last or (item.owner == "member" and item.member_id != member_id):
            continue
        at = memory.find_step(conn, member_id, item.number)
        if at is not None:
            _, plan, step = at
            due = step.due_on
            off = PutOff(item.number, due, due, step.owner, step.member_id, memory.last_day(plan))
            found.append((item, plan, off))
    return sorted(found, key=lambda one: agenda._by_day(one[0]))


def named(conn: sqlite3.Connection, member_id: int, item: Item) -> str:
    """Number and text; for a check-up the child too, because its steps read the same for every child."""
    return briefing._step(conn, member_id, item) if item.checkup else f"{item.number} {quote(item.text)}"


def called(conn: sqlite3.Connection, member_id: int, other: int, article: Literal["der", "dem", "den"] = "der") -> str:
    """The first name, or "der andere Elternteil" in the form the sentence needs."""
    name = briefing._name(conn, member_id, other)
    return name if article == "der" or name.startswith("„") else name.replace("der andere", f"{article} anderen")


def numbers(steps: Iterable[int], join: str = ", ") -> str:
    return join.join(map(str, steps))


def offers_end(conn: sqlite3.Connection, member_id: int, done: Done) -> list[str]:
    """One sentence for everybody whose offer is over with this yes."""
    count = Counter(to for _, to in done.ended)
    return [
        f"{'Das Angebot' if n == 1 else 'Die Angebote'} an {called(conn, member_id, to, 'den')} "
        f"{'ist' if n == 1 else 'sind'} damit weg."
        for to, n in count.items()
    ]
