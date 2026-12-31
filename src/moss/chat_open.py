"""The open questions of running plans (part W6-6): the weekly briefing counts them until they are answered, or until
this parent wants no questions about the plan. The other parent never learns of that."""

import re
import sqlite3
from collections.abc import Callable
from datetime import date
from typing import Final

from moss import chat_plans, keep, memory
from moss.brain import Engine
from moss.briefing import Line, Part
from moss.cli_text import quote
from moss.memory import Plan
from moss.structure import numbered

MOST_PLANS: Final = 3  # with their command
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
        return f"Gut, nach {title} frage ich dich nicht mehr. Doch wieder: Fragen zu {entry.id}"
    first = memory.entry(conn, member_id, _original(conn, entry.id))
    if first is not None and first.id != entry.id and first.id in memory.marks(conn, member_id, "quiet"):
        memory.clear_marker(conn, f"quiet-{member_id}-{first.id}")
        title = f"{numbered(title, entry.id)} und {numbered(quote(memory.label(first.content)), first.id)}"
    memory.clear_marker(conn, f"quiet-{member_id}-{entry.id}")
    return f"Gut, die Fragen zu {title} nenne ich dir wieder am Sonntag."


def weekly(conn: sqlite3.Connection, member_id: int, today: date, now: int) -> Part | None:
    """One line: how many there are, and the commands that show them, the next plan first. The numbers come from what
    this person sees, and from nothing else."""
    quiet = memory.marks(conn, member_id, "quiet").keys()
    plans = [
        (e.content.target_on, e)
        for e in memory.entries(conn, member_id, "plan", "active")
        if isinstance(e.content, Plan) and quiet.isdisjoint((e.id, _original(conn, e.id)))
    ]
    # moss has said what it plans with instead, so nobody has to answer them any more
    guessed = {at for at, one in keep.plan_questions(conn, member_id).items() if one.told_on is not None}
    found = [
        (entry, count)
        for _, entry in sorted(plans, key=lambda one: (one[0], one[1].id))
        if (
            count := sum(
                (entry.id, one) not in guessed for _, one in chat_plans.open_questions(conn, member_id, entry, today)
            )
        )
    ]
    if not found:
        return None
    total = sum(count for _, count in found)
    first = found[0][0]
    shown = ", ".join(f"zeig {entry.id}" for entry, _ in found[:MOST_PLANS])
    asked = f"{total} {'Frage' if total == 1 else 'Fragen'}"
    if len(found) == 1:
        assert isinstance(first.content, Plan)  # noqa: S101 - `plans` holds nothing else
        text = (
            f"Zu {chat_plans.in_a_sentence(memory.label(first.content), first.content)} habe ich noch {asked}: {shown}"
        )
    else:
        text = f"Ich habe noch {asked} zu {len(found)} Plänen: {shown}"
    if len(found) > MOST_PLANS:
        text += ". Alle Pläne zeigt: zeig"
    return Part(None, (Line(text, first.id),))
