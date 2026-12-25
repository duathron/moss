"""The open questions of running plans (part W6-6): the weekly briefing names them until they are answered, or until
this parent wants no questions about the plan. The other parent never learns of that."""

import re
import sqlite3
from collections.abc import Callable
from datetime import date
from typing import Final

from moss import chat_plans, memory
from moss.brain import Engine
from moss.briefing import Line, Part
from moss.cli_text import quote
from moss.memory import Plan

MOST_PLANS: Final = 3
_SWITCH: Final = re.compile(
    r"\s*(?:bitte\s+)?(?P<off>keine\s+)?fragen\s+(?:mehr\s+)?zu(?:m\s+vorhaben)?\s+#?(?P<number>[1-9][0-9]{0,8})"
    r"(?:\s*,?\s*bitte)?\s*[.!?]?\s*",
    re.IGNORECASE,
)


def _original(conn: sqlite3.Connection, number: int) -> int:
    """The plan that this one extends, or itself."""
    link = memory.marker(conn, f"extends-{number}")
    return number if link is None or not link.isdecimal() else int(link)


def claim(
    conn: sqlite3.Connection,
    member_id: int,
    text: str,
    now: int,
    engine: Engine | None,
    send_now: Callable[[str], object] | None,
) -> str | None:
    """ "Keine Fragen zu 14" and "Fragen zu 14", each as a whole message. None: not ours."""
    found = _SWITCH.fullmatch(text)
    if found is None:
        return None
    try:
        entry, plan = chat_plans._plan_for(conn, member_id, int(found["number"]), now)
    except chat_plans._No as refused:
        return refused.reply
    title = quote(plan.title)
    if found["off"]:
        memory.set_marker(conn, f"quiet-{member_id}-{entry.id}", "1")
        return f"Gut, nach {title} frage ich dich nicht mehr. Wieder an: Fragen zu {entry.id}"
    first = memory.entry(conn, member_id, _original(conn, entry.id))
    if first is not None and first.id != entry.id and first.id in memory.marks(conn, member_id, "quiet"):
        memory.clear_marker(conn, f"quiet-{member_id}-{first.id}")
        title = f"{entry.id} {title} und {first.id} {quote(memory.label(first.content))}"
    memory.clear_marker(conn, f"quiet-{member_id}-{entry.id}")
    return f"Gut, offene Fragen zu {title} nenne ich dir wieder am Sonntag."


def weekly(conn: sqlite3.Connection, member_id: int, today: date, now: int) -> Part | None:
    """The next three plans with open questions. The numbers come from what this person sees, and from nothing else."""
    quiet = memory.marks(conn, member_id, "quiet").keys()
    plans = [
        (e.content.target_on, e)
        for e in memory.entries(conn, member_id, "plan", "active")
        if isinstance(e.content, Plan)
    ]
    lines: list[Line] = []
    for day, entry in sorted(plans, key=lambda one: (one[0], one[1].id)):
        if len(lines) == MOST_PLANS:
            break
        count = len(chat_plans.open_questions(conn, member_id, entry, today))
        if count and quiet.isdisjoint((entry.id, _original(conn, entry.id))):
            text = (
                f"{entry.id} {quote(memory.label(entry.content))}, {chat_plans.day_words(day, today)}: {count} offene "
                f"{'Frage' if count == 1 else 'Fragen'}, ansehen mit zeig {entry.id}"
            )
            lines.append(Line(text, entry.id))
    if not lines:
        return None
    return Part("Offene Fragen:", tuple(lines), f"Nicht mehr fragen: Keine Fragen zu {lines[0].number}")
