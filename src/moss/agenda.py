"""What belongs in which briefing (part V6): for one person and one day, from the memory alone.

- It only calculates: no model, no network, no sending, no writing. V10 turns the answer into texts.
- Days are calendar days in Berlin, never 24 hours. Sums of days are plain integers (`date.toordinal`), because a huge
  stock or a rhythm at the end of the calendar would stop `date` with an error, and with it the whole list.
- Everything is read as the person who gets the briefing, so `memory.visible_to` alone decides about private entries.
- Known-open: one unreadable row in the store stops the lists with an error, for both parents, because the memory reads
  a row before it asks who may see it. Never a list with a hole. V10 must calculate per person, catch the error and tell
  the parents that the briefing failed. It logs only the type: the text of such an error can hold stored content.
- For V10: After sending, it stores the day of each "new" item as `shown-<member>-<number>` (so does the chat when it
  shows a whole proposal: whoever has no such marker has not seen it) and of each "again" item as
  `asked-<member>-<number>`, and passes both back as `shown` and `asked`. After every weekly briefing it goes through
  all proposals with an `asked` day, also those in no list of today, and calls `memory.mark_asked_again` once every
  active parent who may see the proposal has one: only then do the seven days begin. A parent who is switched off is not
  waited for, a paused one is, because a pause ends after two hours and that parent is still active.
  `memory.set_marker` and `memory.marks` write and read these keys. The pass over the proposals with an `asked` day also
  runs when a briefing is empty or was not sent.
"""

import argparse
import os
import sqlite3
import sys
from calendar import monthrange
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta
from functools import partial
from pathlib import Path
from sqlite3 import Connection
from typing import Final, Literal

from moss import keep, memory, scheduler
from moss.keep import Wait
from moss.memory import Entry, Kind, Owner, Plan, Rhythm, Status, Step, Stock
from moss.scheduler import EVENING, MORNING, TZ
from moss.store import MIGRATIONS, StoreError, _check_dir, _check_header, _check_owner, _open_file

OVERDUE_DAYS: Final = 3  # so many more mornings name a stock, and a step whose plan is over
UNOWNED_DAYS: Final = 14  # how long before its day the weekly briefing asks who takes an open step
LATEST: Final = int(datetime(9999, 12, 30, tzinfo=TZ).timestamp())  # `datetime` has no Berlin time much later
MAX_NEW: Final = 3  # new proposals of moss per person and weekly briefing, and as many from the chat of the other
ORDERED_DAYS: Final = 7  # so long an ordered stock is silent, then moss asks whether it is there
NEAR_DAYS: Final = 7  # up to here the event of a plan is close, and a new step does not wait for the morning
URGENT_DAYS: Final = 28  # a check-up this close to its latest day comes before every other new proposal


# ---- arithmetic: one entry, one day --------------------------------------------------------------------------------


def _last_before(last_daily: date | None, today: date) -> int:
    """The day of the last daily briefing before this one. None, today or later (clock set back): no gap."""
    yesterday = today.toordinal() - 1
    return yesterday if last_daily is None else min(last_daily.toordinal(), yesterday)


def _corrected(yes: datetime, today: date) -> datetime:
    """A yes after today was stamped by a clock that ran ahead. It was given, so it counts as one from long ago."""
    return yes if yes.toordinal() <= today.toordinal() else datetime.min.replace(tzinfo=yes.tzinfo)


def _first_morning(yes: datetime, morning: time) -> int:
    """The day of the first daily briefing that can know about the yes. `morning`: its time on the day of the yes."""
    return yes.toordinal() + (yes.time() >= morning)


def week_end(today: date) -> int:
    """The Sunday after today."""
    return today.toordinal() + 7 - today.isoweekday() % 7


@dataclass(frozen=True)
class Placement:
    daily: bool
    followup: time | None
    weekly: Literal["overdue", "today", "week"] | None


def placement(
    due_on: date,
    yes: datetime,
    today: date,
    *,
    last_daily: date | None,
    responsible: bool,
    own_yes: bool,
    can_wait: bool = False,
    morning: time = MORNING,
    overdue_days: int | None = OVERDUE_DAYS,
) -> Placement:
    """Where a step or a stock belongs for one person (E21). It counts from the day of the yes if that came later.

    `yes` is Berlin time. `own_yes`: this person said it. `can_wait`: nothing is lost if the other parent reads of it
    in the morning after the yes and not in the same evening. `morning`: when their daily briefing came on that day.
    `overdue_days`: how many more mornings name it, None: every one.
    """
    yes = _corrected(yes, today)
    due, now = due_on.toordinal(), today.toordinal()
    sunday = today.isoweekday() == 7
    age = now - max(due, yes.toordinal())
    untold = max(due, _first_morning(yes, morning)) > _last_before(last_daily, today)
    followup = None
    is_new_to_them = not own_yes and yes.toordinal() == now
    if responsible and age == 0 and not (can_wait and is_new_to_them):
        if yes.toordinal() == now and yes.time() >= EVENING:  # too late for the briefings: at once, but not to oneself
            followup = None if own_yes or due < now else time(yes.hour, yes.minute)
        elif not sunday:
            followup = EVENING
    weekly: Literal["overdue", "today", "week"] | None = None
    if due < now:
        weekly = "overdue"
    elif due == now:
        weekly = "today" if sunday else None
    elif due <= week_end(today):
        weekly = "week"
    is_named = overdue_days is None or age <= overdue_days or untold
    return Placement(age == 0 or (age > 0 and responsible and is_named), followup, weekly)


def _terms(rhythm: Rhythm, first: int, last: int) -> list[int]:
    """The dates from `first` to `last`, each counted from the first day and never from the one before.

    A month without the day has its last day instead. After 31.12.9999 there is none.
    """
    start = rhythm.first_on
    longest = rhythm.every * (7 if rhythm.unit == "week" else 31)
    count = max(0, (first - start.toordinal()) // longest)  # never too far: no beat is longer than this
    found: list[int] = []
    while True:
        if rhythm.unit == "week":
            term = start.toordinal() + count * longest
        else:
            year, month = divmod(start.year * 12 + start.month - 1 + count * rhythm.every, 12)
            if year > date.max.year:
                return found
            term = date(year, month + 1, min(start.day, monthrange(year, month + 1)[1])).toordinal()
        if term > min(last, date.max.toordinal()):
            return found
        if term >= first:
            found.append(term)
        count += 1


@dataclass(frozen=True)
class RhythmDue:
    """`upcoming`: dates to tell in the daily briefing. `missed`: the last one that passed without a briefing.
    `single`: the date a message of its own is about, today at the time of the rhythm."""

    upcoming: tuple[date, ...]
    missed: date | None
    single: date | None


def rhythm_due(
    rhythm: Rhythm, yes: datetime, today: date, *, last_daily: date | None, morning: time = MORNING
) -> RhythmDue:
    """What a rhythm has to say today (E22). `yes` is Berlin time, `morning` as in `placement`."""
    yes = _corrected(yes, today)
    now, first, before = today.toordinal(), _first_morning(yes, morning), _last_before(last_daily, today)

    def untold(term: int) -> bool:
        return max(term - rhythm.lead_days, first) > before

    upcoming = _terms(rhythm, now, now + rhythm.lead_days) if first <= now else []
    passed = _terms(rhythm, max(yes.toordinal(), before) + 1, now - 1)[-1:]
    single = []
    if rhythm.at is not None and yes.replace(tzinfo=None) < datetime.combine(today, rhythm.at):
        single = _terms(rhythm, now + rhythm.lead_days, now + rhythm.lead_days)
    return RhythmDue(
        tuple(date.fromordinal(t) for t in upcoming if untold(t)),
        next((date.fromordinal(t) for t in passed if untold(t)), None),
        next((date.fromordinal(t) for t in single), None),
    )


@dataclass(frozen=True)
class StockDue:
    """`order_on` is kept inside the calendar; `days_left` counts today."""

    order_on: date
    days_left: int


def counted(stock: Stock, state: tuple[int, date] | None) -> tuple[Stock, tuple[int, date] | None]:
    """The stock with what a parent has said of it since the last count: 1 ordered, 2 there again, 3 used up. There
    again is a count of the same amount on that day."""
    if state is None or state[1] < stock.counted_on:
        return stock, None
    return (replace(stock, counted_on=state[1]), None) if state[0] == 2 else (stock, state)


def stock_due(stock: Stock, today: date) -> StockDue:
    """When to order (E23). The day of the count is the first day of use; only whole days count."""
    empty = stock.counted_on.toordinal() + stock.amount // stock.per_day
    order = empty - stock.lead_days - stock.buffer_days
    return StockDue(
        date.fromordinal(max(date.min.toordinal(), min(order, date.max.toordinal()))),
        max(0, empty - today.toordinal()),
    )


# ---- the lists -----------------------------------------------------------------------------------------------------

type Marks = Mapping[tuple[int, int], date]  # by member and number of the proposal

Block = Literal[
    "overdue",
    "today",
    "counted",  # `is_untaken` and older than today: only their number is told, and no briefing goes out for them
    "soon",  # the same, but the day of the plan is one that this briefing covers: a number for each plan, and worth it
    "rhythm",
    "missed",
    "week",
    "monday",  # the day after this week
    "unowned",
    "stock",
    "again",  # asked a second time: afterwards V10 notes the day as `asked`
    "new",  # shown in full to this person for the first time: afterwards V10 notes the day as `shown`
    "more",  # only number and title, nothing is noted
    "followup",
]


@dataclass(frozen=True, repr=False)
class Item:
    """One line of a list; `repr` shows no content.

    `number` is the step of a `kind` "step", else the entry. `shows_on` is the day of the list, `on` the day it is
    about (with `until` a period). A check-up whose child was forgotten has `checkup` without `child`.
    `wait`: the step rests, until moss has asked about it. `asks`: moss asks this person today.
    `counted_to`: only of a step that `is_untaken`, the last day of its plan. Once it was named it is only counted.
    `plan_on`: only of a step, the day of its plan, the first one of a longer plan.
    `ordered` and `used_up`: since when a stock is. An ordered one has in `on` the day to ask whether it is there.
    """

    block: Block
    kind: Kind | Literal["step"]
    number: int
    text: str
    shows_on: date
    health: bool  # must never reach Claude
    on: date | None = None
    until: date | None = None
    at: time | None = None
    title: str | None = None
    owner: Owner | None = None
    member_id: int | None = None
    fixed: bool | None = None
    days_left: int | None = None
    checkup: bool = False
    child: int | None = None
    wait: Wait | None = None
    asks: bool = False
    ordered: date | None = None
    used_up: date | None = None
    counted_to: date | None = None
    plan_on: date | None = None


def _read(conn: Connection, member_id: int, kind: Kind, status: Status) -> tuple[Entry, ...]:
    """The one way to the memory: as this person, and nothing for somebody who is not an active member."""
    return memory.entries(conn, member_id, kind, status) if memory.is_active_member(conn, member_id) else ()


def _berlin(at: int | None) -> datetime:
    return datetime.fromtimestamp(min(at or 0, LATEST), TZ)  # never None for an active entry: the store checks that


def _by_day(item: Item) -> tuple[date, int, str]:
    return item.on or date.max, item.number, item.kind


def _by_clock(item: Item) -> tuple[bool, time, int, date]:
    return item.at is None, item.at or time.max, item.number, item.on or date.max


def _owner(conn: Connection, step: Step) -> tuple[Owner, int | None]:
    """A step of a disabled member is open: it must not wait for somebody who gets no message."""
    if step.owner == "member" and not memory.is_active_member(conn, step.member_id):
        return "open", None
    return step.owner, step.member_id


def _is_asked(wait: Wait, day: date) -> bool:
    """Is it time for the one question? Also on a later day if no briefing got out; two parents get it on one day."""
    return wait.until <= day and (wait.asked_on is None or wait.asked_on >= day)


def _can_wait(plan: Plan, step: Step, day: date) -> bool:
    """Only a day that moss has guessed, for an event that somebody has named and that is more than a week away."""
    return not step.due_fixed and plan.target_fixed and (plan.target_on - day).days > NEAR_DAYS


def _in_own_words(conn: Connection, head: Entry, plan: Plan, step: Step) -> bool:
    """Did a parent write this step, and not moss? Nothing in the store says so, but every way to such a step leaves
    a plan of its own form: a need is the end of its title, "plane Fest am 14.3.: Ort buchen" has the title as its
    occasion and the day of the plan for the step, and `dazu` makes an addition with this one step. An order without
    steps gets one from the code (`chat_plans.PREPARE`): it is that very order."""
    if plan.origin != "person":
        return False
    is_order = step.due_on == plan.target_on or step.text == f"Vorbereiten: {plan.title}"
    if plan.title.endswith(step.text) or (plan.title == plan.occasion and is_order):
        return True
    return len(plan.steps) == 1 and memory.marker(conn, f"extends-{head.id}") is not None


def is_untaken(conn: Connection, head: Entry, plan: Plan, step: Step, wait: Wait | None) -> bool:
    """A suggestion of moss that nobody has taken: it is named on its day, asked about that evening and then only
    counted. Not what is about health: Claude never sees that, so it is a check-up or what a parent has said."""
    is_free = _owner(conn, step)[0] == "open" and wait is None
    return is_free and not step.due_fixed and not head.health and not _in_own_words(conn, head, plan, step)


def _steps(conn: Connection, member_id: int, day: date, last_daily: date | None) -> list[tuple[Placement, Item]]:
    """A suggestion that waits for somebody has no place before its day, and on it only the question. The mornings then
    count from the day after, or an old step would never come back. A deadline keeps its places and comes back as well,
    but in the morning of the question it stands there and not a second time."""
    found = []
    waits = keep.waits(conn, member_id)
    for head in _read(conn, member_id, "plan", "active"):
        plan = head.content
        if not isinstance(plan, Plan):
            continue
        yes = _berlin(head.decided_at)
        morning = scheduler.morning_on(conn, member_id, yes.date())
        for step in plan.steps:
            if step.status != "open" or step.id is None:
                continue
            owner, owner_id = _owner(conn, step)
            responsible, wait = owner_id in (None, member_id), waits.get(step.id)
            untaken = is_untaken(conn, head, plan, step, wait)
            # until then a deadline or a taken step stands there every morning. A check-up is possible for months, so
            # its steps do only once somebody has taken them, and so does any guessed one about health
            is_vague = plan.kind == "checkup" or (head.health and not step.due_fixed)
            is_kept = day <= memory.last_day(plan) and not (is_vague and owner == "open")
            placed = partial(
                placement,
                yes=yes,
                morning=morning,
                today=day,
                last_daily=last_daily,
                responsible=responsible,
                own_yes=head.decided_by == member_id,
                can_wait=_can_wait(plan, step, day),
                overdue_days=0 if untaken else None if is_kept else OVERDUE_DAYS,
            )
            place = placed(step.due_on)
            is_asked = wait is not None and _is_asked(wait, day)
            if wait is not None and day >= wait.until and not is_asked:
                again = placed(max(step.due_on, max(wait.until, wait.asked_on or wait.until) + timedelta(days=1)))
                place = replace(place, daily=again.daily)
            elif wait is not None and not step.due_fixed:
                if is_asked:
                    place = replace(place, daily=False, followup=None)
                else:
                    place = Placement(daily=False, followup=None, weekly=None)
            elif is_asked and responsible:
                place = replace(place, daily=False)
            item = Item(
                "overdue" if step.due_on < day else "today",
                "step",
                step.id,
                step.text,
                day,
                head.health,
                on=step.due_on,
                title=plan.title,
                owner=owner,
                member_id=owner_id,
                fixed=step.due_fixed,
                checkup=plan.kind == "checkup",
                child=plan.about if plan.kind == "checkup" else None,
                wait=wait if wait is not None and (day < wait.until or is_asked) else None,
                asks=is_asked and responsible,
                counted_to=memory.last_day(plan) if untaken else None,
                plan_on=plan.target_on,
            )
            found.append((place, item))
    return found


def _left(due: RhythmDue, done: date | None) -> RhythmDue:
    """Without what a parent has reported as done: that day and all before it."""
    if done is None:
        return due
    missed, single = (None if one is None or one <= done else one for one in (due.missed, due.single))
    return RhythmDue(tuple(term for term in due.upcoming if term > done), missed, single)


def _rhythms(conn: Connection, member_id: int, day: date) -> list[tuple[Rhythm, datetime, Item]]:
    return [
        (head.content, _berlin(head.decided_at), Item("rhythm", "rhythm", head.id, head.content.text, day, head.health))
        for head in _read(conn, member_id, "rhythm", "active")
        if isinstance(head.content, Rhythm)
    ]


def _stocks(conn: Connection, member_id: int, day: date, last_daily: date | None) -> list[tuple[Placement, Item]]:
    """In the order of the day to order. A stock is for both parents and gets no follow-up. An ordered one is asked
    about in one daily briefing, and from then on in every weekly one."""
    found = []
    states = keep.stock_states(conn, member_id)
    for head in _read(conn, member_id, "stock", "active"):
        if isinstance(head.content, Stock):
            stock, state = counted(head.content, states.get(head.id))
            due = stock_due(stock, day)
            yes = _berlin(head.decided_at)
            morning = scheduler.morning_on(conn, member_id, yes.date())
            placed = partial(
                placement, yes=yes, today=day, last_daily=last_daily, responsible=True, own_yes=False, morning=morning
            )
            place = placed(due.order_on)
            item = Item("stock", "stock", head.id, stock.label, day, head.health, on=due.order_on)
            item = replace(item, days_left=due.days_left)
            if state is not None and state[0] == 1:
                asks_on = state[1] + timedelta(days=ORDERED_DAYS)
                is_new = _last_before(last_daily, day) < asks_on.toordinal() <= day.toordinal()
                place = Placement(is_new, None, "overdue" if asks_on <= day else None)
                item = replace(item, on=asks_on, ordered=state[1])
            elif state is not None:
                place = placed(state[1])
                item = replace(item, on=state[1], days_left=0, used_up=state[1])
            found.append((place, item))
    return sorted(found, key=lambda pair: _by_day(pair[1]))


def _counted(item: Item, day: date, until: int) -> list[Item]:
    """The step as one that is only counted, if it is one. Not once the plan is over: then `chat_over` asks about all
    that is left of it, unless its day was a guess. `until`: the last day the briefing covers, up to it a plan is
    "soon"."""
    if item.counted_to is None or item.block != "overdue" or day > item.counted_to:
        return []
    is_soon = item.plan_on is not None and day.toordinal() <= item.plan_on.toordinal() <= until
    return [replace(item, block="soon" if is_soon else "counted")]


def daily(conn: Connection, member_id: int, day: date, *, last_daily: date | None) -> tuple[Item, ...]:
    """The daily briefing; empty or only "counted" means: send nothing. `last_daily`: the day it was last calculated
    for this person."""
    steps = []
    for place, item in _steps(conn, member_id, day, last_daily):
        steps += [item] if place.daily else _counted(item, day, day.toordinal() + 1)
    coming, missed, done = [], [], keep.done_on(conn, member_id)
    for rhythm, yes, item in _rhythms(conn, member_id, day):
        morning = scheduler.morning_on(conn, member_id, yes.date())
        due = _left(rhythm_due(rhythm, yes, day, last_daily=last_daily, morning=morning), done.get(item.number))
        coming += [replace(item, on=term, at=rhythm.at) for term in due.upcoming]
        if due.missed is not None:
            missed.append(replace(item, block="missed", on=due.missed))
    stocks = [item for place, item in _stocks(conn, member_id, day, last_daily) if place.daily]
    return (*sorted(steps, key=_by_day), *sorted(coming, key=_by_clock), *sorted(missed, key=_by_day), *stocks)


def singles(conn: Connection, member_id: int, day: date) -> tuple[Item, ...]:
    """The messages of their own today, each with its time. Calculate them when they are sent, not in the morning."""
    followups = [
        replace(item, block="followup", at=place.followup)
        for place, item in _steps(conn, member_id, day, None)
        if place.followup is not None
    ]
    rhythms, done = [], keep.done_on(conn, member_id)
    for rhythm, yes, item in _rhythms(conn, member_id, day):
        term = _left(rhythm_due(rhythm, yes, day, last_daily=None), done.get(item.number)).single
        if term is not None:
            rhythms.append(replace(item, on=term, at=rhythm.at))
    return (*sorted(followups, key=_by_clock), *sorted(rhythms, key=_by_clock))


def weekly(
    conn: Connection, member_id: int, day: date, *, shown: Marks, asked: Marks, most: int = MAX_NEW
) -> tuple[Item, ...]:
    """The weekly briefing: from tomorrow to the next Sunday, on a Sunday also what is still open today. What is due on
    the Monday after is told too: the next weekly briefing comes on the evening before it.

    `shown` and `asked`: the day a proposal was first shown in full and the day it was asked again. Only this member's
    days count: when the other parent was asked can depend on what is private to them.
    """
    open_now, week, monday, unowned = [], [], [], []
    now, end = day.toordinal(), week_end(day)
    for place, item in _steps(conn, member_id, day, None):
        if place.weekly == "week":
            week.append(replace(item, block="week"))
        elif item.counted_to is not None and item.block == "overdue":
            open_now += _counted(item, day, end)
        elif place.weekly is not None:
            open_now.append(item)
        elif item.on is None or (item.wait is not None and not item.fixed and day < item.wait.until):
            continue
        elif item.owner == "open" and now < item.on.toordinal() <= now + UNOWNED_DAYS:
            unowned.append(replace(item, block="unowned"))
        elif item.on.toordinal() == end + 1:
            monday.append(replace(item, block="monday"))
    done = keep.done_on(conn, member_id)
    for rhythm, _, item in _rhythms(conn, member_id, day):
        for term in _terms(rhythm, max(now, done.get(item.number, date.min).toordinal()) + 1, end):
            week.append(replace(item, block="week", on=date.fromordinal(term), at=rhythm.at))
    stocks = []
    for place, item in _stocks(conn, member_id, day, None):
        if place.weekly is not None:
            stocks.append(item)
        elif item.on is not None and item.on.toordinal() == end + 1 and item.ordered is None:
            monday.append(replace(item, block="monday"))
    monday.sort(key=lambda item: (item.kind != "step", _by_day(item)))
    blocks = (sorted(open_now, key=_by_day), sorted(week, key=_by_day), monday, sorted(unowned, key=_by_day), stocks)
    return (*(item for block in blocks for item in block), *_proposals(conn, member_id, day, shown, asked, most))


def most_new(conn: Connection, member_id: int) -> int:
    """How many new proposals this parent reads in full."""
    return keep.most_new(conn, member_id) or MAX_NEW


def _proposals(conn: Connection, member_id: int, day: date, shown: Marks, asked: Marks, most: int) -> list[Item]:
    """The open proposals this person may see, and only then the limit: what is private must not take a place that the
    other parent would notice."""
    now = int(datetime.combine(day, EVENING, TZ).timestamp())
    now_day = day.toordinal()
    sunday = now_day - day.isoweekday() % 7  # of this weekly briefing, also when it is caught up later
    again: list[Item] = []
    new: list[tuple[tuple[bool, date, date, int], Item]] = []
    told: list[tuple[tuple[bool, date, date, int], Item]] = []  # by the other parent, in the chat
    pressing: set[int] = set()  # next Sunday it would be too late: always in full, and without taking a place
    kinds: tuple[Kind, ...] = ("plan", "rhythm", "stock", "fact")  # a word asks another question
    for head in (head for kind in kinds for head in _read(conn, member_id, kind, "proposed")):
        # a new version takes the marker of the second question along: that counts only for who has read this version
        seen = shown.get((member_id, head.id))
        if not memory.is_open(head, now) or (seen is not None and asked.get((member_id, head.id), day) < day):
            continue
        item = Item("again", head.kind, head.id, memory.label(head.content), day, head.health)
        rank, chat = (True, day, day, head.id), True
        if isinstance(head.content, Plan):
            plan, checkup = head.content, head.content.kind == "checkup"
            latest = plan.target_on if plan.end_on is None else plan.end_on
            if latest < day or (checkup and plan.about is None):
                continue
            item = replace(item, title=plan.title, on=plan.target_on, until=plan.end_on, fixed=plan.target_fixed)
            item = replace(item, checkup=checkup, child=plan.about if checkup else None)
            days = [plan.target_on, *(step.due_on for step in plan.steps if step.due_fixed and step.status == "open")]
            if min(days).toordinal() <= week_end(day):
                pressing.add(head.id)
            urgent = checkup and latest.toordinal() - now_day <= URGENT_DAYS
            chat = plan.origin in ("person", "text")
            on = max(plan.target_on, day)
            if not chat:
                # what has to begin first comes first, not what takes place first
                begins = min((step.due_on for step in plan.steps if step.status == "open"), default=on)
                rank = (not urgent, latest if urgent else max(min(begins, on), day), on, head.id)
            elif on.toordinal() <= week_end(day):  # all else from the chat takes its turn by number
                rank = (False, on, on, head.id)
        if chat and sunday <= _berlin(head.created_at).toordinal() <= now_day:  # said since this Sunday: still fresh
            continue
        # only the marker says who has seen it, never the creator: the other parent may have written the open version
        if seen is not None and seen < day:
            again.append(item)
        else:
            (told if chat else new).append((rank, item))
    # two groups, each with its own places: what the other parent says never pushes out what moss found
    groups = [[item for _, item in sorted(group, key=lambda pair: pair[0])] for group in (new, told)]
    full = {
        item.number for group in groups for item in [i for i in group if i.number not in pressing][:most]
    } | pressing
    return [
        *sorted(again, key=lambda item: item.number),
        *(replace(item, block="new") for group in groups for item in group if item.number in full),
        *(replace(item, block="more") for group in groups for item in group if item.number not in full),
    ]


# ---- any day, also a past one: for the questions of a parent (part W6-3) ------------------------------------------


def steps(conn: Connection, member_id: int) -> tuple[tuple[Entry, Plan, Step], ...]:
    """Every step of the running and the finished plans, whatever became of it, with its owner as in a briefing."""
    found = []
    for status in ("active", "done"):
        for head in _read(conn, member_id, "plan", status):
            for step in head.content.steps if isinstance(head.content, Plan) else ():
                owner, owner_id = _owner(conn, step)
                found.append((head, head.content, replace(step, owner=owner, member_id=owner_id)))
    return tuple(found)


def terms(conn: Connection, member_id: int, first: date, last: date) -> tuple[tuple[Rhythm, date], ...]:
    """Every date of every rhythm in these days."""
    return tuple(
        (rhythm, date.fromordinal(term))
        for rhythm, _, _ in _rhythms(conn, member_id, first)
        for term in _terms(rhythm, first.toordinal(), last.toordinal())
    )


def next_terms(conn: Connection, member_id: int, today: date, *, days: int = 1) -> tuple[tuple[int, Rhythm, date], ...]:
    """Number, rhythm and the date a parent may report on now: the first one from yesterday on that is not done, if it
    is tomorrow at the latest (or in so many `days`) or already announced (part W8-1)."""
    found, done = [], keep.done_on(conn, member_id)
    for rhythm, _, item in _rhythms(conn, member_id, today):
        first = max(today.toordinal() - 1, done.get(item.number, date.min).toordinal() + 1)
        for term in _terms(rhythm, first, today.toordinal() + max(days, rhythm.lead_days))[:1]:
            found.append((item.number, rhythm, date.fromordinal(term)))
    return tuple(found)


def stocks(conn: Connection, member_id: int, day: date) -> tuple[Item, ...]:
    """Every stock as it is on this day, the first to order first."""
    return tuple(item for _, item in _stocks(conn, member_id, day, None))


# ---- the command: python -m moss.agenda --db DB --member N --day YYYY-MM-DD ----------------------------------------

BLOCK_NAMES: Final[dict[Block, str]] = {
    "overdue": "überfällig",
    "today": "heute",
    "counted": "nur gezählt",
    "soon": "nur gezählt, bald",
    "rhythm": "Rhythmus",
    "missed": "verpasst",
    "week": "diese Woche",
    "monday": "Montag danach",
    "unowned": "wer macht es?",
    "stock": "Vorrat",
    "again": "Nachfrage",
    "new": "neu",
    "more": "weitere",
    "followup": "Nachfass",
}


def _line(item: Item) -> str:
    text = f"{item.text} ({item.title})" if item.kind == "step" else item.text
    parts = [f"  {BLOCK_NAMES[item.block]}: {item.number} {text}"]
    if item.on is not None:
        parts.append(f"{item.on:%d.%m.%Y}" + ("" if item.until is None else f" bis {item.until:%d.%m.%Y}"))
    if item.at is not None:
        parts.append(f"{item.at:%H:%M}")
    if item.owner is not None:
        parts.append({"open": "offen", "both": "beide"}.get(item.owner, f"Mitglied {item.member_id}"))
    if item.days_left is not None:
        parts.append(f"reicht noch etwa {item.days_left} Tage")
    return ", ".join(parts)


def _preview(conn: Connection, member_id: int, day: date) -> str:
    """The three lists as if there had been a briefing every day and no proposal had been shown yet."""
    lists = {
        "Tagesbriefing": daily(conn, member_id, day, last_daily=None),
        "Wochenbriefing": weekly(conn, member_id, day, shown={}, asked={}),
        "Einzelmeldungen": singles(conn, member_id, day),
    }
    out = []
    for name, items in lists.items():
        out += [f"{name} {day:%d.%m.%Y}", *([_line(item) for item in items] or ["  nichts"])]
    return "\n".join(out) + "\n"


def _look_at(path: Path) -> Connection:
    """The store read-only, without a single change in its folder: `open_store` migrates, scrubs and makes files.

    A closed store is one file, and `immutable` keeps SQLite from making the other two. Next to a running or killed moss
    both exist: they are read as they are. A WAL alone could only be read by writing, so moss itself has to do that.
    """
    _check_dir(path.parent)
    fd = _open_file(path, create=False)
    try:
        _check_header(fd, path)
    finally:
        os.close(fd)
    size = {end: p.stat().st_size for end in ("-wal", "-shm", "-journal") if (p := Path(f"{path}{end}")).exists()}
    if size.get("-journal") or (size.get("-wal") and "-shm" not in size):
        raise StoreError("database was not closed, start moss once")
    how = "readonly_shm=1" if "-wal" in size and "-shm" in size else "immutable=1"
    conn = sqlite3.connect(f"{path.absolute().as_uri()}?mode=ro&{how}", uri=True, autocommit=True, timeout=5.0)
    try:
        conn.setconfig(sqlite3.SQLITE_DBCONFIG_DEFENSIVE, True)
        conn.setconfig(sqlite3.SQLITE_DBCONFIG_TRUSTED_SCHEMA, False)
        if _check_owner(conn) != len(MIGRATIONS):
            raise StoreError("database schema is not the current one")
    except BaseException:
        conn.close()
        raise
    return conn


def _run(path: Path, member_id: int, day: date) -> int:
    conn = _look_at(path)
    try:
        if not memory.is_active_member(conn, member_id):
            print("moss-agenda: no such active member", file=sys.stderr)
            return 4
        out = _preview(conn, member_id, day)
    finally:
        conn.close()
    sys.stdout.reconfigure(errors="replace")  # type: ignore[union-attr]
    sys.stdout.write(out)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(prog="moss-agenda")
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--member", type=int, required=True)
    parser.add_argument("--day", type=date.fromisoformat, required=True)
    args = parser.parse_args()
    try:
        return _run(args.db, args.member, args.day)
    except StoreError as exc:  # always one of the fixed messages
        print(f"moss-agenda: {exc}", file=sys.stderr)
        return 3
    except Exception:  # its text can hold what is stored, also what is private to the other parent
        print("moss-agenda: the lists could not be calculated", file=sys.stderr)
        return 5


if __name__ == "__main__":
    sys.exit(main())
