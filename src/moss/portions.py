"""What of a plan moss says now and what later (part W10-3). Only decisions: the texts stand in `chat_plans`.

- `first_look`: may the first answer to an order be short, and what does it show? In doubt no, then all of it is shown.
- `next_question`: which question comes next, for which parent and from which day on.
- `may_ask`: has this parent been asked something by moss today already?
- `assumed`: what moss plans with, because nobody has answered.

A yes to a short answer accepts steps that nobody has read yet. So nothing private, nothing about health, no present for
a parent and no deadline of a letter is ever left out of it.
"""

import sqlite3
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from string import ascii_lowercase
from typing import Final

from moss import agenda, auth, family, keep, memory, thinking
from moss.memory import Plan, Step
from moss.thinking import NOT_PLANNED

MOST_STEPS: Final = 2
MOST_QUESTIONS: Final = 2
MOST_CHARS: Final = 330  # of these steps and questions together: with the words around them about 500
LEAD: Final = timedelta(days=7)  # so long before its step a question comes
LEAD_WITHOUT_STEP: Final = timedelta(days=21)  # and so long before the day of the plan one that belongs to none


# ---- the first answer --------------------------------------------------------------------------------------------


@dataclass(frozen=True, repr=False)
class Look:
    """`days`: the questions about a day of a letter for which there is no step. `count`: of all steps."""

    steps: tuple[Step, ...]
    questions: tuple[str, ...]
    days: tuple[str, ...]
    count: int

    @property
    def is_all(self) -> bool:
        return self.count == len(self.steps)


def may_be_short(conn: sqlite3.Connection, member_id: int, entry: memory.Entry, plan: Plan) -> bool:
    """Only a plan for both that surely holds no present for a parent and nothing about health."""
    if entry.private or entry.health or plan.kind == "checkup":
        return False
    try:
        names, _ = family.for_filter(conn, member_id)
    except ValueError:  # nobody can say who the parents are
        return False
    texts = [plan.title, plan.occasion, *(step.text for step in plan.steps), *plan.questions, plan.note or ""]
    return not thinking.may_be_for_a_parent(texts[:2], texts, names) and not thinking._is_health(names, *texts)


def first_look(
    conn: sqlite3.Connection, member_id: int, entry: memory.Entry, new: Iterable[Step] | None = None
) -> Look | None:
    """What a parent reads first of this proposal. None: all of it, as `chat_plans.plan_text` shows it. `new`: only
    these steps have changed since they have read of it."""
    plan = entry.content
    if not isinstance(plan, Plan) or not may_be_short(conn, member_id, entry, plan):
        return None
    ahead = sorted(plan.steps if new is None else new, key=lambda step: step.due_on)
    is_letter = plan.origin == "text"
    # a day that a parent has typed for the plan itself is no news to them, one of a letter can be
    must = [step for step in ahead if step.due_fixed and (is_letter or step.due_on != plan.target_on)]
    questions = open_letters(conn, member_id, entry).values()
    days = tuple(question for question in questions if question.startswith(NOT_PLANNED))
    if len(must) > MOST_STEPS or len(days) > MOST_QUESTIONS:
        return None
    others = [step for step in ahead if step not in must]
    steps = sorted([*must, *others[: MOST_STEPS - len(must)]], key=lambda step: step.due_on)
    asked = [question for question in questions if question not in days][: MOST_QUESTIONS - len(days)]
    while len(asked) > 1 and sum(map(len, (*(step.text for step in steps), *asked, *days))) > MOST_CHARS:
        asked.pop()
    return Look(tuple(steps), tuple(asked), days, len(plan.steps))


def before_the_week(plan: Plan, seen: Iterable[Step], today: date) -> tuple[Step, ...]:
    """The steps of a plan accepted today that no briefing would name before their day, without those `seen` already.
    The weekly briefing of the coming Sunday names all that come after it."""
    texts = {step.text for step in seen}
    end = agenda.week_end(today)
    return tuple(
        step
        for step in sorted(plan.steps, key=lambda step: step.due_on)
        if step.status == "open" and step.text not in texts and step.due_on.toordinal() <= end
    )


# ---- the questions of a plan -------------------------------------------------------------------------------------


def lettered(plan: Plan) -> dict[str, str]:
    """Letter -> question, by the place in the stored list: what is shown and what an answer "b: ..." means."""
    return dict(zip(ascii_lowercase, plan.questions, strict=False))


def open_letters(conn: sqlite3.Connection, member_id: int, entry: memory.Entry) -> dict[str, str]:
    """`lettered` without what this parent has answered already, noted or stored. Every letter stays as it is. A day
    without a step stays open until a step has it."""
    if not isinstance(entry.content, Plan):
        return {}
    noted = {note.question for note in memory.notes(conn, member_id).get(entry.id, ())}
    stored = {one.question for one in keep.answers(conn, member_id).get(entry.id, ())}
    done = noted | {question for question in stored if question and not question.startswith(NOT_PLANNED)}
    return {letter: question for letter, question in lettered(entry.content).items() if question not in done}


@dataclass(frozen=True, repr=False)
class Next:
    """`on`: the first day on which moss asks it by itself. `step`: the one that needs the answer."""

    entry: memory.Entry
    letter: str
    question: str
    on: date
    needed: date
    step: Step | None
    assumption: str | None


def open_now(conn: sqlite3.Connection, member_id: int, entry: memory.Entry, today: date) -> Mapping[str, str]:
    if entry.status == "proposed":
        return open_letters(conn, member_id, entry)
    left, running = open_letters(conn, member_id, entry), thinking.open_questions(conn, member_id, entry.id, today)
    return {letter: question for letter, question in running if letter in left}


def _of_plan(
    conn: sqlite3.Connection,
    member_id: int,
    entry: memory.Entry,
    today: date,
    known: Mapping[tuple[int, str], keep.PlanQuestion],
) -> list[Next]:
    """The questions of this plan that have a sense today and that moss has not put to anybody yet."""
    plan, found = entry.content, []
    if not isinstance(plan, Plan) or entry.health or plan.target_on < today:
        return []
    steps = {step.text: step for step in plan.steps}
    for letter, question in open_now(conn, member_id, entry, today).items():
        one = known.get((entry.id, question), keep.PlanQuestion())
        step = None if one.step is None else steps.get(one.step)
        is_gone = one.step is not None and (step is None or step.status != "open")
        if one.asked_on is not None or one.told_on is not None or is_gone:
            continue
        if step is not None:
            needed, lead = step.due_on, LEAD
        elif question.startswith(NOT_PLANNED):
            needed, lead = min(thinking.days_in(question, today), default=plan.target_on), LEAD
        else:
            needed, lead = plan.target_on, LEAD_WITHOUT_STEP
        if today < needed:
            found.append(Next(entry, letter, question, needed - lead, needed, step, one.assumption))
    return found


def _is_for(conn: sqlite3.Connection, member_id: int, one: Next) -> bool:
    """One of the two is enough: who does the step, else who wanted the plan. Never somebody who wants no questions
    about it, and a private one only its parent, who alone can read it."""
    able = [
        parent
        for parent, active in sorted(auth.parents(conn).items())
        if active and memory.marker(conn, f"quiet-{parent}-{one.entry.id}") is None
    ]
    if one.entry.private or member_id not in able:
        return member_id in able
    wanted = (one.step.member_id if one.step is not None else None, one.entry.created_by, able[0])
    return member_id == next(parent for parent in wanted if parent in able)


def next_question(
    conn: sqlite3.Connection,
    member_id: int,
    today: date,
    *,
    talk: memory.Entry | None = None,
    without: Collection[str] = (),
    before: Collection[str] | None = None,
) -> Next | None:
    """The one that comes next for this parent, whose step comes first. None: it is not the time for any.

    `talk`: moss speaks about this plan right now, so its next question may come before its time, and to whoever writes.
    `without`: it has been mentioned in this talk already. `before`: what the plan has asked before the answer that moss
    speaks about, and a new question comes first.
    """
    known = keep.plan_questions(conn, member_id)
    plans = [talk] if talk is not None else memory.entries(conn, member_id, "plan", "active")
    found = [one for entry in plans for one in _of_plan(conn, member_id, entry, today, known)]
    found = [one for one in found if one.question not in without]
    if talk is None:
        found = [one for one in found if one.on <= today and _is_for(conn, member_id, one)]
    return min(
        found, key=lambda one: (one.question in (before or ()), one.needed, one.entry.id, one.letter), default=None
    )


def assumed(
    conn: sqlite3.Connection, member_id: int, today: date, *, talk: memory.Entry | None = None
) -> tuple[Next, ...]:
    """What moss has asked this parent before and plans with a guess now, because nobody has answered. Each only once.
    `talk`: this plan has just got its yes, so what stood in the first answer counts already."""
    found = []
    plans = [talk] if talk is not None else memory.entries(conn, member_id, "plan", "active")
    known = keep.plan_questions(conn, member_id)
    for entry in plans:
        if not isinstance(entry.content, Plan) or entry.health or entry.content.target_on < today:
            continue
        said = (*memory.notes(conn, member_id).get(entry.id, ()), *keep.answers(conn, member_id).get(entry.id, ()))
        if any(one.question is None for one in said):
            continue  # it may have answered any of them, and a guess would sound as if moss had not listened
        steps = {step.text: step for step in entry.content.steps}
        for letter, question in open_now(conn, member_id, entry, today).items():
            one = known.get((entry.id, question))
            if one is None or one.assumption is None or one.told_on is not None or one.asked_of != member_id:
                continue
            step = steps.get(one.step or "")
            is_gone = one.step is not None and (step is None or step.status != "open")
            if is_gone or one.asked_on is None or (talk is None and one.asked_on >= today):
                continue
            needed = entry.content.target_on if step is None else step.due_on
            found.append(Next(entry, letter, question, today, needed, step, one.assumption))
    return tuple(sorted(found, key=lambda one: (one.needed, one.entry.id, one.letter)))


def asked_since(conn: sqlite3.Connection, member_id: int, day: date) -> Next | None:
    """The last question about a running plan that moss has put to this parent since that day, if it is still open."""
    found = []
    for (number, question), one in keep.plan_questions(conn, member_id).items():
        if one.asked_of != member_id or one.asked_on is None or one.asked_on < day:
            continue
        entry = memory.entry(conn, member_id, number)
        if entry is None or entry.status != "active" or entry.health or not isinstance(entry.content, Plan):
            continue
        letter = next((a for a, open_one in open_letters(conn, member_id, entry).items() if open_one == question), None)
        if letter is not None:
            found.append(Next(entry, letter, question, one.asked_on, entry.content.target_on, None, one.assumption))
    return max(found, key=lambda one: (one.on, one.entry.id), default=None)


NOT_ON_SUNDAY: Final = timedelta(days=1)  # the week and what moss asks about itself come on that day


@dataclass(frozen=True, repr=False)
class Morning:
    """All of it is about one plan."""

    question: Next | None
    guesses: tuple[Next, ...]


def of_the_morning(conn: sqlite3.Connection, member_id: int, today: date, *, is_asked: bool) -> Morning | None:
    """What moss says about its questions in a morning briefing: the next one, and what it plans with because nobody has
    answered the last one. `is_asked`: this briefing asks something else, so nothing of it."""
    if is_asked:
        return None
    guesses = assumed(conn, member_id, today)
    one = next_question(conn, member_id, today) if may_ask(conn, member_id, today) else None
    if one is not None and today.isoweekday() == 7 and one.needed - today > NOT_ON_SUNDAY:
        one = None
    if one is not None and guesses and guesses[0].entry.id != one.entry.id and one.needed < guesses[0].needed:
        guesses = ()
    if guesses:
        guesses = tuple(guess for guess in guesses if guess.entry.id == guesses[0].entry.id)
        one = one if one is not None and one.entry.id == guesses[0].entry.id else None
    return None if one is None and not guesses else Morning(one, guesses)


# ---- one question a day ------------------------------------------------------------------------------------------


def may_ask(conn: sqlite3.Connection, member_id: int, today: date) -> bool:
    """Has moss put no question to this parent by itself today, whatever it is about?"""
    last = memory.marker(conn, f"question-{member_id}")
    return last != today.isoformat()


def has_asked(conn: sqlite3.Connection, member_id: int, today: date) -> None:
    """The question of today has reached this parent."""
    memory.set_marker(conn, f"question-{member_id}", today.isoformat())
