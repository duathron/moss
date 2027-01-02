"""A day that is too full: put off what can wait (part W6-2).

"Land unter" shows today and tomorrow in three parts: what has a deadline, appointments, and what only moss has
proposed. After one yes the last part moves a week further, never beyond `latest_day`, and stays a proposal.
Only steps of this parent, of both and of nobody: one of the other parent stands in no line and in no number.
moss never asks why.
"""

import re
import sqlite3
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from dataclasses import replace
from datetime import date, datetime, timedelta
from typing import Final, Literal

from moss import agenda, briefing, chat_plans, cli_text, confirm, keep, memory
from moss.agenda import Item
from moss.brain import Engine
from moss.briefing import Appointment
from moss.cli_text import quote
from moss.keep import Done
from moss.memory import Gathered, Plan, PutOff
from moss.scheduler import TZ
from moss.structure import Part, below, message, numbered

WEEK: Final = timedelta(days=7)
NOTHING_TEXT: Final = (
    "Heute und morgen steht bei mir kein Schritt und kein Termin. Erinnerungen kommen wie immer. "
    "Termine, die ich nicht kenne, sehe ich nicht."
)
STAYS_TEXT: Final = "Das muss bleiben"
APPOINTMENTS_TEXT: Final = "Termine, die ihr selbst absagen müsstet"
CAN_WAIT_TEXT: Final = "Das habe nur ich vorgeschlagen, es kann warten"
REST_TEXT: Final = (
    "Den Rest deiner Nachricht habe ich ausgelassen. Soll ich an etwas denken, schreib es mir bitte einzeln."
)
# "Land unter hier", "Land unter bei uns heute": nothing else is said, so nothing was left unread
_FILLERS: Final = frozenset(
    map(
        chat_plans.key,
        """hier heute jetzt gerade grad grade bei uns mir im moment total voll echt wirklich komplett absolut so mal
        wieder schon leider mega ganz daheim zuhause zu hause ist und puh hilfe bitte""".split(),
    )
)
# "Land unter vorbei", "Land unter war gestern"
_IS_OVER: Final = re.compile(
    r"\W*(?:(?:war|waren)\b|(?:(?:ist|jetzt|nun|endlich|schon|zum\s+gl(?:ü|ue)ck|gott\s+sei\s+dank)\s+)*"
    r"(?:vorbei|vor(?:ü|ue)ber|(?:ü|ue)berstanden|geschafft|erledigt|rum|zu\s+ende|nicht\s+mehr)\b)",
    re.IGNORECASE,
)
# not "Land unter was heißt das"
_LAND_UNTER: Final = re.compile(
    r"land\s*unter\b(?!\W+(?:was|wie|wer|wann|wo|warum|wieso|welche[rs]?|kannst|hei(?:ß|ss)t|bedeutet)\b)(?P<rest>.*)",
    re.IGNORECASE | re.DOTALL,
)


def is_order(text: str) -> bool:
    """Decided by the text alone."""
    return _ordered(text) is not None


def _ordered(text: str) -> re.Match[str] | None:
    m = _LAND_UNTER.match(text.strip())
    return None if m is None or chat_plans._is_question(text) or _IS_OVER.match(m["rest"]) else m


def claim(
    conn: sqlite3.Connection,
    member_id: int,
    text: str,
    now: int,
    engine: Engine | None,
    send_now: Callable[[str], object] | None,
) -> str | None:
    """The answer to a message that begins with "Land unter" and asks nothing. None: not ours. What stands behind it
    never goes to Claude, and the reply says that it was not read."""
    m = _ordered(text)
    if m is None:
        return None
    here = datetime.fromtimestamp(now, TZ)
    today, tomorrow = here.date(), here.date() + timedelta(days=1)
    stays, waits, moves, free = [], [], [], []
    late: list[Item] = []
    for item, plan, put_off in open_steps(conn, member_id, today, tomorrow):
        if item.on is None or item.on < today:
            late.append(item)
            continue
        when = _when(item.on, today)
        whose, latest = briefing._doer(conn, member_id, item, today), latest_day(plan, put_off.due_on)
        new = min(item.on + WEEK, latest)
        at_home = None if new <= tomorrow else day_at_home(conn, member_id, new, item.on, latest)
        if item.fixed or at_home is None:
            why = _no_room(plan, latest, today) if new <= tomorrow else "du danach weg bist"
            after = f", {when}{whose}" + ("" if item.fixed else f", weil {why}")
            stays.append(briefing._step(conn, member_id, item, after))
            free += [(item.number, bool(item.fixed))] if item.owner == "open" else []
            continue
        new = at_home
        after = f", {when}, dann {chat_plans.day_words(new, today)}"
        if new == latest:
            which = "Tag" if plan.end_on is None else "erste Tag" if latest == plan.target_on else "letzte Tag"
            after += f", das ist der {which} von {quote(plan.title)}"
        waits.append(_named(conn, member_id, item, after + ("" if whose == ", du" else whose)))
        moves.append(replace(put_off, new_on=new))
    dates = [
        f"{_when(max(one.day, today), today)} {_appointment(one, today)}"
        for one in sorted(briefing.appointments(conn, member_id, today, tomorrow), key=briefing._by_time)
        if not _is_over(one, here)
    ]
    stays += briefing.who_lines(conn, member_id, free)
    named_parts = ((STAYS_TEXT, stays), (APPOINTMENTS_TEXT, dates), (CAN_WAIT_TEXT, waits))
    lines: list[Part | str] = [Part(heading, found) for heading, found in named_parts if found] or [NOTHING_TEXT]
    if unread := briefing.calendar_text(conn, member_id, here):
        lines.append(unread)
    lines += overdue(late)
    if any(word not in _FILLERS for word in chat_plans._words(m["rest"])):
        lines.append(REST_TEXT)
    if moves:
        if not confirm.gather(conn, member_id, Gathered("later", tuple(moves)), now):
            raise RuntimeError("nothing to ask about")
        which = "diesen Schritt" if len(moves) == 1 else f"diese {len(moves)}"
        lines.append(f"Soll ich {which} verschieben?")
    said = message("", lines) if any(isinstance(one, Part) for one in lines) else "\n".join(map(str, lines))
    is_empty = NOTHING_TEXT in lines  # on a full day a proposal can wait too
    return below(said, chat_plans.waiting_text(chat_plans.waiting(conn, member_id, now)) if is_empty else "")


def answered(conn: sqlite3.Connection, member_id: int, done: Done, now: int) -> str:
    """The reply after the yes to a question of `confirm.gather`. `more` adds what was left alone."""
    if not done.moved:
        return cli_text.UNDONE_TEXTS["later"]
    stay = "Es bleibt ein Vorschlag, keine Frist." if len(done.moved) == 1 else "Es bleiben Vorschläge, keine Fristen."
    said = f"Verschoben: {numbers(step for step, _ in done.moved)}. {stay}"
    return " ".join([said, *offers_end(conn, member_id, done)])


def _when(day: date, today: date) -> str:
    return "heute" if day == today else "morgen"


def _no_room(plan: Plan, latest: date, today: date) -> str:
    title = quote(plan.title)
    if latest < today:
        return f"{title} schon vorbei ist"
    if plan.end_on is None:
        return f"{title} {_when(latest, today)} ist"
    if latest == plan.target_on:
        return f"{title} {_when(latest, today)} beginnt"
    return f"{title} nur bis {_when(latest, today)} geht"


def _named(conn: sqlite3.Connection, member_id: int, item: Item, after: str = "") -> str:
    """Text and number; for a check-up the child too, because its steps read the same for every child."""
    if item.checkup:
        return briefing._step(conn, member_id, item, after)
    return numbered(f"{briefing._of_plan(conn, member_id, item, item.text)}{after}", item.number)


def _is_over(one: Appointment, here: datetime) -> bool:
    """This morning's appointment cannot be cancelled in the afternoon."""
    return one.end == here.date() and one.at is not None and one.at < here.time() and one.last_day is None


def _appointment(one: Appointment, today: date) -> str:
    return briefing._clock(one if one.day >= today else replace(one, at=None), today, title=briefing._plain)


# ---- also for `chat_away` ----------------------------------------------------------------------------------------


def open_steps(conn: sqlite3.Connection, member_id: int, today: date, last: date) -> list[tuple[Item, Plan, PutOff]]:
    """The open steps up to this day that wait for this parent, for both or for nobody, by day. Only what they may see.

    The `PutOff` holds the step as it is stored now; `new_on` is still its old day. A suggestion that waits for somebody
    beyond the last day is left out. Else it counts on the day moss asks about it, and moves together with it.
    """
    found, waits = [], keep.waits(conn, member_id)
    for _, item in agenda._steps(conn, member_id, today, None):
        if item.on is not None and item.wait is not None and not item.fixed:
            item = replace(item, on=max(item.on, item.wait.until))
        if item.on is None or item.on > last or (item.owner == "member" and item.member_id != member_id):
            continue
        at = memory.find_step(conn, member_id, item.number)
        if at is not None:
            _, plan, step = at
            due, wait = step.due_on, waits.get(item.number)
            until = None if wait is None else wait.until
            off = PutOff(item.number, due, due, step.owner, step.member_id, memory.last_day(plan), until)
            found.append((item, plan, off))
    return sorted(found, key=lambda one: agenda._by_day(one[0]))


def latest_day(plan: Plan, due: date) -> date:
    """The latest day a step may be put off to. What prepares a holiday must not wait until its last day."""
    is_before = plan.kind != "checkup" and due <= plan.target_on
    return plan.target_on if is_before else memory.last_day(plan)


def day_at_home(conn: sqlite3.Connection, member_id: int, day: date, due: date, latest: date) -> date | None:
    """This day, or the first one after a journey of this parent that it falls into. None: that is too late.

    Not for the journey the step is due in: there the parent knows what can be done on the way.
    """
    for one in keep.absences(conn, member_id, day, latest):  # the earliest first
        if one.member_id == member_id and one.first_on <= day <= one.last_on and not one.first_on <= due <= one.last_on:
            day = one.last_on + timedelta(days=1)
    return day if day <= latest else None


def overdue(late: Sequence[Item]) -> list[str]:
    """Only a deadline is overdue. With a day that moss has guessed it is still open, as in the briefings."""
    fixed = sum(item.fixed for item in late)
    counts = ((fixed, "überfällig"), (len(late) - fixed, "noch offen"))
    said = " und ".join(f"{count} {word}" for count, word in counts if count)
    if len(late) == 1:
        return [f"Dazu ist {said.replace(' ', ' Schritt ', 1)}, den habe ich nicht angefasst."]
    return [f"Dazu sind {said}, die habe ich nicht angefasst."] if late else []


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
