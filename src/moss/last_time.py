"""What happened to the steps of the last plan for the same occasion (part W6-4).

- Everything is read as both parents read it (`memory.SHARED`), also for a private order: a private plan counts for
  nothing here, and nothing about health does. So no line and no request can hint at one.
- An occasion is a plan with all that extends it, and it is over when all of that is done. One without any step that was
  done was called off and teaches nothing.
- `thinking` sends the steps through the filter, `chat_plans` tells the parents what came of it. Both take them from
  `latest`, so they speak of the same time.
"""

import re
import sqlite3
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime
from typing import Final

from moss import family, keep, memory, privacy
from moss.cli_text import quote
from moss.memory import Entry, Plan, Step
from moss.scheduler import TZ

MAX_STEPS: Final = 20  # of one occasion
MAX_TITLES: Final = 5  # in one line for the parents
_TIMES: Final = {1: "einmal", 2: "zweimal", 3: "dreimal"}


@dataclass(frozen=True, repr=False)
class Past:
    """A step of an occasion that is over. `moved`: how often a parent has put it to a later day. `before`: so many days
    before the occasion it was done, less than 0 after it; None if that was not kept."""

    entry: int
    id: int
    text: str
    due_on: date
    is_done: bool
    moved: int
    before: int | None


@dataclass(frozen=True, repr=False)
class Occasion:
    """`plan` is the one that the others extend."""

    numbers: tuple[int, ...]
    titles: tuple[str, ...]
    plan: Plan
    finished_on: date
    steps: tuple[Past, ...]


def words(text: str) -> tuple[str, ...]:
    return tuple(re.findall(r"\w+", text.casefold()))


def occasions(conn: sqlite3.Connection) -> tuple[Occasion, ...]:
    """Every shared occasion that is over, by the day of the feast. Not one with a plan marked as health."""
    found = {
        e.id: e
        for status in ("active", "done")
        for e in memory.entries(conn, memory.SHARED, "plan", status)
        if isinstance(e.content, Plan)
    }
    groups: dict[int, list[Entry]] = {}
    for number, entry in found.items():
        link = memory.marker(conn, f"extends-{number}")
        root = int(link) if link is not None and link.isdecimal() else number
        groups.setdefault(root if root in found else number, []).append(entry)
    over = [
        (max(e.finished_at or 0 for e in group), root, sorted(group, key=lambda e: (e.id != root, e.id)))
        for root, group in groups.items()
        if all(e.status == "done" and not e.health for e in group)
    ]
    every = [_occasion(conn, group, at) for at, _, group in sorted(over, key=lambda one: one[:2])]
    held = [one for one in every if any(step.is_done for step in one.steps)]
    return tuple(sorted(held, key=lambda one: memory.last_day(one.plan)))


def _occasion(conn: sqlite3.Connection, group: Sequence[Entry], finished_at: int) -> Occasion:
    plans = [(e.id, e.content) for e in group if isinstance(e.content, Plan)]
    plan = plans[0][1]
    steps = []
    for number, one in plans:
        events = keep.history(conn, memory.SHARED, number)
        for step in one.steps:
            if step.id is None or step.status == "open":
                continue
            mine = [e for e in events if e.step_id == step.id]
            later = sum(e.kind == "moved" and e.new_on is not None and e.new_on > e.old_on for e in mine)
            done = next((e.day for e in mine if e.kind == "done"), None)
            before = None if done is None else _before(done, plan)
            steps.append(Past(number, step.id, step.text, step.due_on, step.status == "done", later, before))
    titles = tuple(dict.fromkeys(text for _, one in plans for text in (one.title, one.occasion)))
    numbers = tuple(number for number, _ in plans)
    return Occasion(numbers, titles, plan, datetime.fromtimestamp(finished_at, TZ).date(), tuple(steps))


def _before(day: date, plan: Plan) -> int:
    """Days from this one to the plan. One of several days begins with its first and ends with its last."""
    if day > memory.last_day(plan):
        return (memory.last_day(plan) - day).days
    return max((plan.target_on - day).days, 0)


def without_health(occasion: Occasion, names: Sequence[privacy.Name]) -> Occasion | None:
    """Without each step that is about health, alone or beside the title and its day. None if the rest together is:
    "Bei Dr. Huber anrufen" is health only beside a day."""

    def is_health(*texts: str) -> bool:
        return privacy.is_health("\n".join(texts), names)

    def dated(step: Past) -> str:
        return f"{step.text}, {step.due_on:%d.%m.%Y}"

    plan = occasion.plan
    days = [f"{day:%d.%m.%Y}" for day in (plan.target_on, plan.end_on) if day is not None]
    steps = tuple(s for s in occasion.steps if not is_health(s.text) and not is_health(*occasion.titles, dated(s)))
    if is_health(*occasion.titles, *days, *map(dated, steps)):
        return None
    return replace(occasion, steps=steps)


def _year_before(day: date) -> date:
    """As in `thinking`, for the note of the last year."""
    try:
        return day.replace(year=day.year - 1)
    except ValueError:  # 29 February
        return date(day.year - 1, 2, 28)


def latest(
    conn: sqlite3.Connection,
    names: Sequence[privacy.Name],
    about: Iterable[str],
    today: date,
    without: Collection[int] = (),
) -> Occasion | None:
    """The last time of this occasion: the rule of `thinking._last_note`, here without a note too.

    `about`: titles, or what a parent wrote; the occasion of the old plan stands in one of them in whole words.
    The feast of another child is not the last time of this one. `without`: the plans the run itself is about. None also
    if nothing of it may be told.
    """
    about = list(about)
    texts = [f" {' '.join(words(text))} " for text in about]
    children = _children(conn, about)
    for one in reversed(occasions(conn)):
        wanted = " ".join(words(one.plan.occasion))
        if one.finished_on < _year_before(today) or not wanted or not any(f" {wanted} " in text for text in texts):
            continue
        if set(without) & set(one.numbers):
            continue
        others = _children(conn, one.titles)
        if children and others and not children & others:
            continue
        fit = without_health(one, names)
        if fit is not None and fit.steps:
            return replace(fit, steps=fit.steps[:MAX_STEPS])
    return None


def _children(conn: sqlite3.Connection, texts: Iterable[str]) -> set[str]:
    """The children named here, by first name or nickname: "Mikas". The family name is the same for all."""
    here = {word for text in texts for word in words(text)}
    here |= {word.removesuffix("s") for word in here}
    return {
        one.name
        for one in memory.names(conn)
        if one.kind == "person" and one.role == "child"
        if here & {word for form in (one.name.split()[0], *one.nicknames) for word in words(form)}
    }


def told(step: Past) -> str:
    """A step for Claude: "„Einladungen“, zweimal verschoben, erledigt 5 Tage vor dem Fest". No day of the calendar."""
    parts = [quote(step.text)]
    if step.moved:
        parts.append(f"{_TIMES.get(step.moved, 'oft')} verschoben")
    if not step.is_done:
        parts.append("gestrichen")
    elif step.before is None:
        parts.append("erledigt")
    elif step.before == 0:
        parts.append("erledigt am Tag des Festes")
    else:
        days = "1 Tag" if abs(step.before) == 1 else f"{abs(step.before)} Tage"
        parts.append(f"erledigt {days} {'vor' if step.before > 0 else 'nach'} dem Fest")
    return ", ".join(parts)


# ---- what the parents read ---------------------------------------------------------------------------------------


def lines(conn: sqlite3.Connection, plan: Plan, learned: int) -> list[str]:
    """What the proposal leaves out or puts earlier because of the last time: worked out here, not by Claude.

    `learned`: the number of the old plan that Claude was told of for this proposal.
    """
    try:
        names = family.for_filter(conn, memory.SHARED)[0]
        old = next((one for one in occasions(conn) if one.numbers[0] == learned), None)
        last = None if old is None else without_health(old, names)
    except ValueError, TypeError:  # a damaged row: the proposal itself is still shown
        return []
    if last is None:
        return []
    done = {words(step.text) for step in last.steps if step.is_done}
    gone = [
        step.text
        for step in last.steps[:MAX_STEPS]
        if not step.is_done and words(step.text) not in done
        if not any(_may_be_same(step.text, new.text) for new in plan.steps)
    ]
    sooner = [new.text for new in plan.steps if any(_is_sooner(new, plan, step) for step in last.steps[:MAX_STEPS])]
    feast = f"({quote(last.plan.title)}, {last.plan.target_on:%d.%m.%Y})"
    found = (
        (f"Beim letzten Mal {feast} gestrichen, darum nicht dabei", gone),
        (f"Früher als beim letzten Mal {feast}, weil ihr es verschoben habt", sooner),
    )
    return [f"{head}: {_titles(titles)}." for head, titles in found if titles]


def _titles(titles: Sequence[str]) -> str:
    some = list(dict.fromkeys(titles))
    more = len(some) - MAX_TITLES
    return ", ".join(map(quote, some[:MAX_TITLES])) + (f" und {more} weitere" if more > 0 else "")


def _may_be_same(old: str, new: str) -> bool:
    """In doubt yes, then moss says nothing: "Deko" stands in "Dekoration besorgen", "Kuchen backen" in "Kuchen"."""
    things = [
        {word.casefold() for word in re.findall(r"\w+", text) if word[0].isupper()} or set(words(text))
        for text in (old, new)
    ]
    return any(a.startswith(b[:4]) and b.startswith(a[:4]) for a in things[0] for b in things[1])


def _is_sooner(new: Step, plan: Plan, old: Past) -> bool:
    """Is it surely the same thing, put off last time, and now further ahead than it was done then?"""
    if not old.is_done or not old.moved or old.before is None:
        return False
    one, other = set(words(new.text)), set(words(old.text))
    return (one <= other or other <= one) and _before(new.due_on, plan) > old.before


# ---- rules that came from such steps -----------------------------------------------------------------------------


def rule_plans(conn: sqlite3.Connection, now: int) -> dict[int, tuple[int, ...]]:
    """Rule that moss has offered -> the plans it comes from: what was hidden in them stays hidden in the rule too."""
    found = {}
    for offer in keep.rule_offers(conn, now):
        if offer.entry is not None:
            steps = [memory.find_step(conn, memory.SHARED, step) for step in offer.steps]
            found[offer.entry] = tuple(dict.fromkeys(one[0].id for one in steps if one is not None))
    return found
