"""Questions about what moss has stored (part W6-3): a day, a period, when something is, who does it, how long a stock
lasts, and what there is about a person or a thing.

- Only the whole message in one of these forms is a question for this file. Everything else goes on as if this file did
  not exist, also a question with a second one in it.
- It only reads, asks nothing back and ends no talk. Nothing goes to Claude, also if nothing was found.
- moss says "nichts" only if it has understood the whole question. If a time, a pronoun or the like is left over that no
  answer here takes into account, the message goes on (`_is_understood`, for every form).
- Everything is read as the parent who asks, and every number is counted from that. So an answer is letter by letter the
  same as if what is private to the other parent did not exist.
- It never says so while a proposal waits for this parent and the answer could be about it (`_Reader.waiting`).
- moss knows only what was entered: "bei mir steht nichts", never that somebody is free.
- Who has finished a step is not known here, and for a finished one its owner is not named either.
"""

import re
import sqlite3
from collections.abc import Callable, Collection, Iterable, Iterator, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta
from typing import Final

from moss import (
    agenda,
    brain,
    briefing,
    chat_care,
    chat_facts,
    chat_known,
    chat_moved,
    chat_plans,
    keep,
    matching,
    memory,
    parse,
    store,
    structure,
)
from moss.brain import Engine
from moss.chat_plans import day_words
from moss.cli_text import quote
from moss.keep import Thought
from moss.memory import Entry, Fact, Plan, Step, Stock
from moss.scheduler import TZ
from moss.structure import below, numbered
from moss.visible import is_visible

MOST_CHARS: Final = 120
MOST_LINES: Final = 15  # then "und 3 weitere"
MOST_ON_DAYS: Final = 30  # of the days somebody asks for: one line for each thing
MOST_HITS: Final = 5  # for "Wann ...?" and "Wer ...?"

NOTHING_ON_TEXT: Final = "Am {day} steht bei mir nichts."
NOTHING_IN_TEXT: Final = "Von {first} bis {last} steht bei mir nichts."
NO_DATE_ON_TEXT: Final = "Am {day} steht bei mir kein Termin und kein Schritt."  # if a proposal waits
NO_DATE_IN_TEXT: Final = "Von {first} bis {last} steht bei mir kein Termin und kein Schritt."
NOTHING_ABOUT_TEXT: Final = "Zu {name} steht bei mir nichts."
NOTHING_AHEAD_TEXT: Final = "Zu {name} steht bei mir nichts an."
NOTHING_OPEN_TEXT: Final = "Bei mir ist gerade nichts offen."
NOTHING_OVERDUE_TEXT: Final = "Bei mir ist nichts überfällig."
NO_STEP_LATE_TEXT: Final = "Kein Schritt ist überfällig."
STILL_OPEN_TEXTS: Final = (
    "1 Schritt ist noch von früher da, alle zeigt: Was ist offen?",
    "{n} Schritte sind noch von früher da, alle zeigt: Was ist offen?",
)
NO_OPEN_STEP_TEXT: Final = "Zu {name} ist bei mir nichts offen."
SIMILAR_TEXT: Final = "Ähnlich klingt:"
NO_MORE_TEXT: Final = "Mehr weiß ich dazu nicht."
MORE_TEXT: Final = "und {n} weitere"
NO_CALENDAR_TEXT: Final = "Einen Kalender lese ich noch nicht."
CALENDAR_DAYS_TEXT: Final = "Den Kalender kenne ich nur von {first} bis {last}."
NOBODY_TEXT: Final = briefing.NOBODY_TEXT
UNKNOWN_DAY_TEXT: Final = "erledigt, den Tag weiß ich nicht"

type Days = tuple[date, date]


# ---- the days somebody asks for ----------------------------------------------------------------------------------

_LAST: Final = r"(?:letzte|vergangene|vorige)[nrms]?"
_NEXT: Final = r"(?:n(?:ä|ae)chste|kommende)[nrms]?"
_AFTER_NEXT: Final = r"(?:ü|ue)bern(?:ä|ae)chste[nrms]?"
_WHICH: Final = rf"(?:(?P<last>{_LAST})|(?P<next>{_NEXT})|(?P<after>{_AFTER_NEXT})|(?P<this>diese[nrms]?))"
_MONTH: Final = "|".join(sorted(map(re.escape, parse._MONTH_NUMBER), key=len, reverse=True))
_PART: Final = rf"(?:[ ]?(?:{'|'.join(parse._PARTS)}))?"
_SHORT_DAYS: Final = ("mo", "di", "mi", "do", "fr", "sa", "so")
_WEEKDAY_NUMBER: Final = {
    **{name: n for n, name in enumerate(parse._WEEKDAYS)},
    **{name: n for n, name in enumerate(_SHORT_DAYS)},
    "sonnabend": 5,
}
_WEEKDAY: Final = "|".join(sorted(_WEEKDAY_NUMBER, key=len, reverse=True))
_NUMBER_WORDS: Final = {**parse._NUMBER_OF, "einem": 1, "einer": 1}
_COUNT: Final = rf"(?P<n>\d{{1,3}}|{'|'.join(_NUMBER_WORDS)})"

_WEEK_FORM: Final = re.compile(rf"(?:in |in der |die )?{_WHICH} woche")
_WEEKEND_FORM: Final = re.compile(rf"(?:am |an |das )?(?:{_WHICH} )?wochenende")
_THE_MONTH_FORM: Final = re.compile(rf"(?:im |in )?{_WHICH} monat")
_YEAR_FORM: Final = re.compile(rf"(?:in |im )?{_WHICH} jahr")
_MONTH_FORM: Final = re.compile(rf"(?:im |in )?(?:{_WHICH} )?(?P<month>{_MONTH})\.?(?: (?P<year>20\d\d))?")
_AGO_FORM: Final = re.compile(rf"vor {_COUNT} (?P<unit>tag|woche|monat|jahr)(?:e|en|n)?")
_COMING_FORM: Final = re.compile(
    rf"(?:in den |an den |die )?n(?:ä|ae)chsten (?:paar |{_COUNT} )?(?P<unit>tage|wochen)n?"
)
_OFFSET_FORM: Final = re.compile(rf"(?P<word>{'|'.join(parse._DAY_OFFSET)}){_PART}")
_WEEKDAY_FORM: Final = re.compile(rf"(?:am |an )?(?:{_WHICH} )?(?P<weekday>{_WEEKDAY}){_PART}")
_DATE_FORM: Final = re.compile(
    rf"(?:am |an )?(?:(?P<weekday>{_WEEKDAY}) )?(?:de[nm] )?(?P<d>\d{{1,2}})\. ?"
    rf"(?:(?P<m>\d{{1,2}})\.?|(?P<month>{_MONTH})\.?)(?: ?(?P<year>(?:19|20)?\d\d))?"
)
_DAY_ALONE_FORM: Final = re.compile(r"(?:am |de[nm] )(?P<d>\d{1,2})\.?")


def _shifted(day: date, months: int) -> date:
    """The same day so many months later, in a shorter month its last one."""
    year, month = divmod(day.year * 12 + day.month - 1 + months, 12)
    end = _month_end(date(year, month + 1, 1))
    return end.replace(day=min(day.day, end.day))


def _month_end(day: date) -> date:
    return (day.replace(day=1) + timedelta(days=31)).replace(day=1) - timedelta(days=1)


def _which(m: re.Match[str]) -> int:
    """How many weeks or months from this one."""
    return -1 if m["last"] else 1 if m["next"] else 2 if m["after"] else 0


def _part_of(first: date, last: date, today: date, is_past: bool) -> Days:
    """Of a period that runs now only what the question can mean: "ist" what is ahead, "war" what is over."""
    if not first <= today <= last:
        return first, last
    return (first, today) if is_past else (today, last)


def _nearest(days: Iterable[date], today: date, is_past: bool, slip: int = 0) -> date | None:
    """For "war" the last one that is not ahead, else the next one. `slip`: so many days ago still count as meant."""
    if is_past:
        return max((day for day in days if day <= today), default=None)
    return min((day for day in days if day >= today - timedelta(days=slip)), default=None)


def _valid(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _on_date(m: re.Match[str], today: date, is_past: bool) -> date | None:
    month = parse._MONTH_NUMBER[m["month"]] if m["month"] else int(m["m"])
    years: Iterable[int] = range(today.year - 8, today.year + 9)  # a 29 February is that far away at most
    if m["year"]:
        years = (int(m["year"]) + (2000 if len(m["year"]) == 2 else 0),)
    days = [day for year in years if (day := _valid(year, month, int(m["d"]))) is not None]
    if m["weekday"]:  # both must be the same day, in the nearest year
        found = _nearest(days, today, is_past, parse._PAST_SLIP_DAYS)
        return found if found is not None and found.weekday() == _WEEKDAY_NUMBER[m["weekday"]] else None
    return days[0] if m["year"] and days else _nearest(days, today, is_past, parse._PAST_SLIP_DAYS)


def _weekday(m: re.Match[str], today: date, is_past: bool) -> list[date]:
    ahead = (_WEEKDAY_NUMBER[m["weekday"]] - today.weekday()) % 7
    if m["last"] or (is_past and not m["next"]):
        return [today + timedelta(days=ahead - 7)]
    if ahead:
        return [today + timedelta(days=ahead + (7 if m["after"] else 0))]
    if m["this"]:
        return [today]
    if m["next"] or m["after"]:
        return [today + timedelta(days=14 if m["after"] else 7)]
    return [today, today + timedelta(days=7)]  # "am Freitag" on a Friday: both, moss does not ask back


def _periods(words: str, now: int, is_past: bool) -> list[Days]:
    """The days these words name, else none. Every answer names its days, so a parent sees which were meant."""
    today = datetime.fromtimestamp(now, TZ).date()
    text = " ".join(words.casefold().replace(",", " ").split()).removeprefix("für ").rstrip(".")
    if text in _SHORT_DAYS or text.startswith("bis "):  # "Was ist so?" is no Sunday; "bis Samstag" is no single day
        return []
    monday = today - timedelta(days=today.weekday())
    if (m := _WEEK_FORM.fullmatch(text)) is not None:
        first = monday + timedelta(weeks=_which(m))
        return [_part_of(first, first + timedelta(days=6), today, is_past)]
    if (m := _WEEKEND_FORM.fullmatch(text)) is not None:
        saturday = monday + timedelta(days=5)
        if m["last"] or (is_past and saturday > today):
            saturday -= timedelta(weeks=1)
        elif m["next"] or m["after"]:  # the next one that has not begun
            saturday += timedelta(weeks=(saturday <= today) + bool(m["after"]))
        return [_part_of(saturday, saturday + timedelta(days=1), today, is_past)]
    if (m := _THE_MONTH_FORM.fullmatch(text)) is not None:
        first = _shifted(today.replace(day=1), _which(m))
        return [_part_of(first, _month_end(first), today, is_past)]
    if (m := _YEAR_FORM.fullmatch(text)) is not None:
        year = today.year + _which(m)
        return [_part_of(date(year, 1, 1), date(year, 12, 31), today, is_past)]
    if (m := _MONTH_FORM.fullmatch(text)) is not None:
        month, is_past = parse._MONTH_NUMBER[m["month"]], is_past or m["last"] is not None
        before = is_past and (month > today.month or (m["last"] is not None and month == today.month))
        after = not is_past and month < today.month
        first = date(int(m["year"]) if m["year"] else today.year - before + after, month, 1)
        return [_part_of(first, _month_end(first), today, is_past)]
    if (m := _AGO_FORM.fullmatch(text)) is not None:
        n = _NUMBER_WORDS.get(m["n"]) or int(m["n"])
        if m["unit"] in ("tag", "woche"):
            day = today - timedelta(days=n * (7 if m["unit"] == "woche" else 1))
        else:
            day = _shifted(today, -n * (12 if m["unit"] == "jahr" else 1))
        return [(day, day)]
    if (m := _COMING_FORM.fullmatch(text)) is not None:
        n = 1 if m["n"] is None else _NUMBER_WORDS.get(m["n"]) or int(m["n"])
        days = 7 * n if m["unit"] == "wochen" or m["n"] is None else n
        return [(today, today + timedelta(days=days))]
    if text == "heute und morgen":
        return [(today, today + timedelta(days=1))]
    if (m := _OFFSET_FORM.fullmatch(text)) is not None:
        day = today + timedelta(days=parse._DAY_OFFSET[m["word"]])
        return [(day, day)]
    if (m := _WEEKDAY_FORM.fullmatch(text)) is not None:
        return [(day, day) for day in _weekday(m, today, is_past)]
    if (m := _DATE_FORM.fullmatch(text)) is not None:
        on = _on_date(m, today, is_past)
        return [] if on is None else [(on, on)]
    if (m := _DAY_ALONE_FORM.fullmatch(text)) is not None:
        months = [_shifted(today.replace(day=1), n) for n in range(-12, 13)]
        on = _nearest([day for one in months if (day := _valid(one.year, one.month, int(m["d"])))], today, is_past)
        return [] if on is None else [(on, on)]
    read = None if is_past else chat_plans.read_day(text, now)  # "in 3 Wochen", "morgen um 8 Uhr"
    return [(read.day, read.day)] if isinstance(read, chat_plans.Day) else []


# ---- what is stored, each with its days --------------------------------------------------------------------------


@dataclass(frozen=True, repr=False)
class _Thing:
    """`label` names it, `extra` stands behind it. `also`: another day on which it is told.

    `about` are the words it is found by, `beside` those of what it belongs to. `is_current`: an open step whose day has
    passed is not over. `is_fixed`: a step with a deadline, not with a day that moss has guessed.
    """

    label: str
    first: date
    last: date
    about: str
    beside: str = ""
    at: time | None = None
    extra: str = ""
    also: date | None = None
    is_plan: bool = False
    is_step: bool = False
    is_current: bool = False
    is_fixed: bool = False
    is_appointment: bool = False
    is_reminder: bool = False
    note: str | None = None
    is_proposed: bool = False  # a plan that waits for its yes
    number: int = 0  # of a step or a plan
    owner: str = ""  # of an open step: "me", "both", "open", or else the name of the other parent
    is_private: bool = False
    is_waiting: bool = False
    until: date | None = None  # of a step: the last day of its plan
    of: str = ""  # of a step: its plan, or the child of a check-up
    in_list: tuple[str, str] = ("", "")  # `label` and `of` of a step as they stand under a heading

    def named(self, after: str = "") -> str:
        """`after`: what is told about it. The number of a step stands behind all of it."""
        of = "" if briefing._same(self.label, self.of) else f", {self.of}"
        return numbered(f"{self.label}{of}{after}", self.number if self.is_step else None)

    def place(self, first: date, last: date) -> date | None:
        """The day of these under which it stands."""
        if self.first <= last and self.last >= first:
            return max(self.first, first)
        return self.also if self.also is not None and first <= self.also <= last else None

    def is_over(self, here: datetime) -> bool:
        """What has a time is over an hour after it began: moss does not know its end, and somebody may be late."""
        if self.is_current or self.last != here.date() or self.first != self.last or self.at is None:
            return self.last < here.date() and not self.is_current
        return datetime.combine(self.last, self.at) + timedelta(hours=1) <= here.replace(tzinfo=None)


class _Reader:
    """Everything one parent may see, at one time. It writes nothing."""

    def __init__(self, conn: sqlite3.Connection, member_id: int, now: int) -> None:
        self.conn, self.me, self.now = conn, member_id, now
        self.here = datetime.fromtimestamp(now, TZ)
        self.today = self.here.date()
        self.facts = [e for e in memory.entries(conn, member_id, "fact", "active") if isinstance(e.content, Fact)]
        self.first_names = chat_plans._names(conn, member_id)

    def day(self, day: date) -> str:
        return day_words(day, self.today)

    def _names_of(self, number: int | None) -> str:
        """All names of a person or an animal, to search in."""
        for entry in self.facts:
            if entry.id == number and isinstance(entry.content, Fact):
                return " ".join((entry.content.name, *entry.content.nicknames))
        return ""

    def _child(self, plan: Plan) -> str:
        """A check-up is told apart by its child."""
        about = None if plan.about is None else memory.entry(self.conn, self.me, plan.about)
        return "ohne Kind" if about is None else briefing._plain(memory.label(about.content))

    def appointments(self, first: date, last: date) -> Iterator[_Thing]:
        for one in briefing.appointments(self.conn, self.me, first, last):
            said = chat_known.said_of(self.conn, self.me, one, self.today)
            yield _Thing(quote(one.title), one.day, one.end, one.title, at=one.at, extra=said, is_appointment=True)

    def moved(self, first: date, last: date) -> Iterator[_Thing]:
        """On the new day a parent has named, as long as no calendar shows it there."""
        for one in chat_moved.on_new_days(self.conn, self.me, first, last):
            if one.new_on is not None:
                before = f"vorher {self.day(one.old_on)}{chat_moved._goes(self.conn, self.me, one, self.today)}"
                yield _Thing(quote(one.title), one.new_on, one.new_on, one.title, at=one.new_at, extra=before)

    def reminders(self) -> Iterator[_Thing]:
        """Only this parent's own. `später` makes copies: one for each text and day."""
        found = {}
        for one in memory.own_reminders(self.conn, self.me):
            due = datetime.fromtimestamp(min(one.due_at, agenda.LATEST), TZ)
            found[one.text, due.date()] = due
        for (text, day), due in found.items():
            yield _Thing(f"Erinnerung {quote(text)}", day, day, text, at=due.time(), is_reminder=True)

    def absences(self, first: date, last: date) -> Iterator[_Thing]:
        for one in keep.absences(self.conn, self.me, first, last):
            who = "du bist" if one.member_id == self.me else f"{briefing._name(self.conn, self.me, one.member_id)} ist"
            names = self._names_of(store.person_of(self.conn, one.member_id))
            yield _Thing(f"{who} weg", one.first_on, one.last_on, names, "Reise verreist", note=one.note)

    def closures(self, first: date, last: date) -> Iterator[_Thing]:
        for one in keep.closures(self.conn, self.me, first):
            begin, end = max(one.first_on, first), min(one.last_on, last)
            days = [date.fromordinal(n) for n in range(begin.toordinal(), end.toordinal() + 1)]
            workdays = [day for day in days if day.isoweekday() < keep.FREE_FROM]
            if not workdays:
                continue
            who = {cover.day: cover.who for cover in one.covers}
            # a parent who is entered but away then is not there: the same count as in the map of the care
            closed = {one.name: {day: who.get(day) for day in workdays}}
            there, absent = chat_care._without_absent(self.conn, self.me, closed)
            missing = sum(there[one.name][day] is None for day in workdays)
            nobody = "steht bei mir niemand, der da ist" if absent else "noch niemand eingetragen"
            if len(days) == 1:
                extra = nobody.replace("steht bei mir", "bei mir steht") if missing else f"da ist {quote(who[days[0]])}"
            else:
                on = "an 1 Tag" if missing == 1 else f"an {missing} Tagen"
                extra = f"{on} {nobody}" if missing else ""
            about = f"{one.name} geschlossen"
            yield _Thing(f"{quote(one.name)} zu", one.first_on, one.last_on, about, "Betreuung", extra=extra)

    def rhythms(self, first: date, last: date) -> Iterator[_Thing]:
        for rhythm, day in agenda.terms(self.conn, self.me, first, last):
            yield _Thing(quote(rhythm.text), day, day, rhythm.text)

    def birthdays(self, first: date, last: date) -> Iterator[_Thing]:
        for entry in self.facts:
            born = entry.content.born_on if isinstance(entry.content, Fact) else None
            if born is None:
                continue
            for year in range(max(first.year, born.year + 1), last.year + 1):
                day = _valid(year, born.month, born.day) or date(year, 2, 28)
                if first <= day <= last:
                    turns = f"{'wurde' if day < self.today else 'wird'} {year - born.year}"
                    label = f"Geburtstag von {quote(memory.label(entry.content))}"
                    yield _Thing(label, day, day, "Geburtstag", self._names_of(entry.id), extra=turns)

    def plans(self) -> Iterator[_Thing]:
        heads = [e for status in ("active", "done") for e in memory.entries(self.conn, self.me, "plan", status)]
        waiting = memory.entries(self.conn, self.me, "plan", "proposed")
        heads += [e for e in waiting if memory.is_open(e, self.now)]
        for head in heads:
            plan = head.content
            if not isinstance(plan, Plan):
                continue
            label, last, also, extra = f"Plan {quote(plan.title)}", memory.last_day(plan), None, []
            if plan.kind == "checkup":  # possible for months: told on its first and on its last day
                label += f" für {self._child(plan)}".replace("für ohne", "ohne")
                extra.append(f"möglich bis {last:%d.%m.%Y}")
                last, also = plan.target_on, last
            if not plan.target_fixed and plan.kind != "checkup":
                extra.append("der Tag ist geschätzt")
            if head.status == "proposed":
                extra.append("noch nicht bestätigt")
            elif head.status == "done":
                extra.append("alles erledigt")
            beside = self._names_of(plan.about)
            yield _Thing(
                numbered(label, head.id),
                plan.target_on,
                last,
                plan.title,
                beside,
                extra=", ".join(extra),
                also=also,
                is_plan=True,
                is_proposed=head.status == "proposed",
                number=head.id,
                note=plan.note,
            )

    def steps(self) -> Iterator[_Thing]:
        histories: dict[int, dict[int, date]] = {}
        offers, waits = keep.offers(self.conn, self.me, self.today), keep.waits(self.conn, self.me)
        for head, plan, step in agenda.steps(self.conn, self.me):
            if step.id is None or step.status == "dropped":
                continue
            done_on = None
            if step.status == "done":
                if head.id not in histories:
                    events = keep.history(self.conn, self.me, head.id)
                    histories[head.id] = {one.step_id: one.day for one in events if one.kind == "done"}
                done_on = histories[head.id].get(step.id)
            is_open = step.status == "open"
            (label, of), in_list = (
                (named(step.text, plan), self._child(plan) if plan.kind == "checkup" else named(plan.title, plan))
                for named in (chat_plans.in_a_sentence, chat_plans.in_a_list)
            )
            offer, wait = offers.get(step.id), waits.get(step.id)
            whom = wait.reason or "" if wait is not None and wait.until >= self.today else ""
            yield _Thing(
                label,
                step.due_on,
                step.due_on,
                step.text,
                f"{plan.title} {self._names_of(plan.about)} {self._owners(step) if is_open else ''} {whom}",
                extra=self._open(step, offer) + chat_plans.wait_text(wait, self.today)
                if is_open
                else self._done(done_on),
                also=self.today if is_open and step.due_on < self.today else done_on,
                is_step=True,
                is_current=is_open,
                is_fixed=step.due_fixed,
                number=step.id,
                owner=self._whose(step) if is_open else "",
                is_private=head.private,
                is_waiting=wait is not None and wait.until >= self.today,
                until=memory.last_day(plan),
                of=of,
                in_list=in_list,
            )

    def _whose(self, step: Step) -> str:
        if step.owner != "member":
            return "both" if step.owner == "both" else "open"
        return "me" if step.member_id == self.me else briefing._name(self.conn, self.me, step.member_id)

    def _owners(self, step: Step) -> str:
        """All names of who does it, to search in: for an open step only, nothing here tells who has finished one."""
        both = (
            [one for (one,) in self.conn.execute("SELECT id FROM member")] if step.owner == "both" else [step.member_id]
        )
        return " ".join(self._names_of(store.person_of(self.conn, one)) for one in both if one is not None)

    def _done(self, day: date | None) -> str:
        return UNKNOWN_DAY_TEXT if day is None else f"erledigt am {self.day(day)}"

    def _open(self, step: Step, offer: keep.Offered | None) -> str:
        since = f" seit {self.day(step.due_on)}" if step.due_on < self.today else ""
        who = chat_plans._owner(step, self.me, self.first_names)
        if not who and not since and offer is None:  # that it is open goes without saying
            return NOBODY_TEXT
        who = who or f", {NOBODY_TEXT}"
        if offer is not None:
            to = briefing._name(self.conn, self.me, offer.to).replace("der andere", "dem anderen")
            who += f", {'dir' if offer.to == self.me else to} angeboten"
        return f"offen{since}{who}"

    def orders(self) -> Iterator[_Thing]:
        for item in agenda.stocks(self.conn, self.me, self.today):
            on = max(item.on or self.today, self.today)
            says = f"{quote(item.text)} bestellen" if item.ordered is None else f"{quote(item.text)}: ist es da?"
            yield _Thing(says, on, on, item.text)

    def on_days(self, first: date, last: date) -> list[_Thing]:
        """Everything that is told for these days."""
        return [
            *self.appointments(first, last),
            *self.moved(first, last),
            *self.reminders(),
            *self.absences(first, last),
            *self.closures(first, last),
            *self.rhythms(first, last),
            *self.birthdays(first, last),
            *self.plans(),
            *self.orders(),
            *self.steps(),
        ]

    def always(self) -> list[_Thing]:
        """Everything with a day, whenever it is. What comes again and again for some years around today."""
        first, last = _shifted(self.today, -24), _shifted(self.today, 60)
        return [
            *self.appointments(date.min, date.max),
            *self.reminders(),
            *self.absences(date.min, date.max),
            *self.closures(date.min, date.max),
            *self.rhythms(first, last),
            *self.birthdays(first, last),
            *self.plans(),
            *self.steps(),
        ]

    def waiting(self, query: _Query | None = None, days: Days | None = None) -> list[Entry]:
        """The proposals that wait for this parent. `query`: only those about it. `days`: all if today is one of them,
        else those with a step on one of them."""
        found = []
        for entry in chat_plans.waiting(self.conn, self.me, self.now):
            steps = entry.content.steps if isinstance(entry.content, Plan) else ()
            about = " ".join((memory.label(entry.content), *(step.text for step in steps)))
            is_then = days is None or days[0] <= self.today <= days[1]
            if (query is None or _is_about(query, about)) and (
                is_then or (days is not None and any(days[0] <= step.due_on <= days[1] for step in steps))
            ):
                found.append(entry)
        return found

    def nothing(self, text: str, instead: str) -> str:
        """`text` says that there is nothing. `instead` stands above the proposals if some wait."""
        waits = chat_plans.waiting_text(self.waiting())
        return below(instead, waits) if waits else text

    def is_other_parent(self, word: str) -> bool:
        others = [one for (one,) in self.conn.execute("SELECT id FROM member WHERE id <> ?", (self.me,))]
        return any(word in chat_plans._words(self._names_of(store.person_of(self.conn, one))) for one in others)

    # ---- the calendar ----

    def calendar(self, days: Days | None = None) -> list[str]:
        """What is to be said about the calendars this parent sees. `days`: those the answer is about."""
        state = briefing.calendar_state(self.conn, self.me)
        unread = briefing.calendar_text(self.conn, self.me, self.here)
        if state is None:
            return [unread or NO_CALENDAR_TEXT]
        lines = []
        if days is None or days[0] < state.first or days[1] > state.last:
            lines.append(CALENDAR_DAYS_TEXT.format(first=self.day(state.first), last=self.day(state.last)))
        return [*lines, *([unread] if unread else [])]


# ---- finding -----------------------------------------------------------------------------------------------------

_SAYS_LITTLE: Final = frozenset(
    chat_plans._stem(word)
    for word in """termin termine denn eigentlich wieder noch genau nochmal beim unserem unseren unserer unsren meinem
    meinen meiner eurem euren eurer naechste naechster naechsten naechstes letzte letzter letzten letztes zuletzt mal
    dran los soweit ende schluss vorbei fertig faellig""".split()
)
_LEADS: Final = re.compile(
    r"(?:(?:de[rnms]|die|das|eine?[rnms]?|(?:un[sf]e?re?|mein|dein|eure?|euer)[rnms]?|denn|eigentlich|wieder|noch|bei|beim"
    r"|mit|für|zu[rm]?|n(?:ä|ae)chste[rnms]?|letzte[rnms]?)\s+)+",
    re.IGNORECASE,
)


@dataclass(frozen=True, repr=False)
class _Query:
    """`shown`: the words as typed, for the answer. `words`: for each word that counts what it may be called; of a
    person or an animal all names. `names`: which of them are such names. `small`: which were typed small."""

    shown: str
    words: tuple[frozenset[str], ...]
    names: frozenset[int]
    small: frozenset[int]


def _query(typed: str, reader: _Reader) -> _Query | None:
    """None if nothing is left that could be looked for."""
    shown = "".join(c for c in _LEADS.sub("", typed.strip(), count=1) if is_visible(c)).strip()
    called: list[set[str]] = []
    for entry in reader.facts:
        fact = entry.content
        if isinstance(fact, Fact) and fact.kind in ("person", "animal"):
            called.append({s for name in (fact.name.split()[0], *fact.nicknames) for s in chat_plans._stems(name)})
    words, names = [], set()
    for word in dict.fromkeys(w for w in chat_plans._stems(typed) if w not in _SAYS_LITTLE):
        same = [one for one in called if any(_is_name(word, name) for name in one)]
        if same:
            names.add(len(words))
        words.append(frozenset({word}.union(*same)))
    capital = set(chat_plans._stems(" ".join(word for word in typed.split() if word[0].isupper())))
    small = frozenset(n for n, forms in enumerate(words) if not forms & capital)
    return _Query(quote(shown), tuple(words), frozenset(names), small) if words and shown else None


def _is_name(word: str, name: str) -> bool:
    """A name counts only as a whole, also "Bens"."""
    return word == name or word == f"{name}s" or f"{word}s" == name


def _hits(query: _Query, text: str) -> set[int]:
    """Which words of the question are in this text."""
    there = chat_plans._stems(text)
    return {
        n
        for n, forms in enumerate(query.words)
        if any((_is_name if n in query.names else chat_plans._alike)(form, w) for form in forms for w in there)
    }


def _is_about(query: _Query, about: str, beside: str = "", *, itself: bool = False) -> bool:
    """Every word of the question is in it. `itself`: one of them in the thing, not only in what it belongs to."""
    own = _hits(query, about)
    return len(own | _hits(query, beside)) == len(query.words) and (bool(own) or not itself)


def _similar(query: _Query, things: Sequence[_Thing]) -> list[_Thing]:
    """If nothing has all the words: what has the most of them. A name alone, or "kaufen", is not similar."""
    telling = {n for n, forms in enumerate(query.words) if n not in query.names and not forms & chat_plans._COMMON}
    found = [(len(got), thing) for thing in things if (got := _hits(query, thing.about)) & telling]
    most = max((n for n, _ in found), default=0)
    return [thing for n, thing in found if n == most]


def _is_odd(reader: _Reader, query: _Query, *, strict: bool) -> bool:
    """Is there a word beside known ones that is nowhere? "Turnen abgesagt" is no name of a thing, so moss must not say
    that there is nothing. A word with a capital may be one ("Mika Schwimmen"), unless `strict`."""
    known = set(query.names).union(*(_hits(query, f"{one.about} {one.beside}") for one in reader.always()))
    odd = set(range(len(query.words))) - known
    return bool(known) and bool(odd if strict else odd & query.small)


# ---- the answers -------------------------------------------------------------------------------------------------


def _cut(lines: Sequence[str], most: int = MOST_LINES) -> list[str]:
    more = len(lines) - most
    return [*lines[:most], *([MORE_TEXT.format(n=more)] if more > 0 else [])]


def _by_time(thing: _Thing) -> tuple[time, str]:
    return thing.at or time.max, "" if thing.is_step else thing.label  # the steps as their plan has them


def _by_day(thing: _Thing) -> tuple[date, tuple[time, str]]:
    return thing.first, _by_time(thing)


def _in_a_list(thing: _Thing) -> _Thing:
    """Under a heading a title needs no quotation marks, and a step that names nobody has nobody."""
    if thing.is_step:
        label, of = thing.in_list
        thing = replace(thing, label=label, of=of)
    if thing.owner == "open":
        said = f", {thing.extra}".replace(f", {NOBODY_TEXT}", "", 1).removeprefix(", ")
        return replace(thing, extra=said)
    title = quote(thing.about)
    if thing.is_step or thing.is_reminder or not thing.label.endswith(title):
        return thing
    return replace(thing, label=thing.label.removesuffix(title) + chat_plans.unmarked(thing.about))


def _on_day(reader: _Reader, thing: _Thing, day: date) -> str:
    """As it stands behind this day."""
    if thing.is_step:
        return thing.named(f", {thing.extra}" if thing.extra else "")
    text = f"{thing.at:%H:%M} {thing.label}" if thing.at is not None and thing.first == day else thing.label
    if thing.first < day <= thing.last:
        text += f", seit {reader.day(thing.first)}"
    if thing.last > day:
        text += f", bis {reader.day(thing.last)}"
    return text + (f", {thing.extra}" if thing.extra else "")


def _days_text(
    reader: _Reader, days: Days, query: _Query | None, *, is_whole: bool = False, has_old: bool = True
) -> str:
    """Every day with its appointments and the like, then its steps. `is_whole`: uncut. `has_old`: also the open steps
    from before these days."""
    first, last = days
    placed: dict[date, list[_Thing]] = {}
    for thing in reader.on_days(first, last):
        day = thing.place(first, last)
        if thing.is_step and thing.first < first and not has_old:
            continue
        if day is not None and (query is None or _is_about(query, thing.about, thing.beside)):
            placed.setdefault(day, []).append(thing)
    found: list[tuple[date, _Thing]] = []
    for day in sorted(placed):
        titles = {one.about for one in placed[day] if not one.is_step and not one.is_plan}
        placed[day] = [one for one in placed[day] if not (one.is_plan and one.about in titles)]  # not twice in a line
        placed[day].sort(key=lambda one: (one.is_step, *_by_time(one)))
        found += [(day, one) for one in placed[day]]
    told = {one.number for _, one in found if one.is_proposed}
    waits = chat_plans.waiting_text([one for one in reader.waiting(query, days) if one.id not in told])
    no_more = "" if waits else NO_MORE_TEXT
    if not found and waits:
        text = NO_DATE_ON_TEXT if first == last else NO_DATE_IN_TEXT
        text = text.format(day=reader.day(first), first=reader.day(first), last=reader.day(last))
        return below("" if query is not None else text, *reader.calendar(days), waits)
    if not found:
        text = (
            NOTHING_ON_TEXT.format(day=reader.day(first))
            if first == last
            else NOTHING_IN_TEXT.format(first=reader.day(first), last=reader.day(last))
        )
        if query is not None:
            text = text.replace("bei mir", f"bei mir zu {query.shown}")
            near = [one for one in _similar(query, reader.on_days(first, last)) if one.place(first, last) is not None]
            text = _similar_text(reader, text, near) or text
        return below(text, *reader.calendar(days))
    if len(found) == 1:
        head = "" if first == last else f"{reader.day(first)} bis {reader.day(last)}:"
        [(day, one)] = found
        said = f"{reader.day(day)}: {_on_day(reader, one, day)}"
        return below(head, said, no_more, *reader.calendar(days), waits)
    shown = found if is_whole else found[:MOST_ON_DAYS]
    parts = [
        structure.Part(
            "" if first == last else briefing._long_day(day, reader.today),
            [_on_day(reader, _in_a_list(one), day) for on, one in shown if on == day],
        )
        for day in dict.fromkeys(day for day, _ in shown)
    ]
    head = briefing._long_day(first, reader.today) if first == last else briefing._span(first, last, reader.today)
    more = len(found) - len(shown)
    below_it = [MORE_TEXT.format(n=more) if more else no_more, *reader.calendar(days)]
    return below(structure.message(head, [*parts, "\n".join(filter(None, below_it))]), waits)


def _dated(reader: _Reader, thing: _Thing, *, note: bool = False, asks_who: bool = False) -> str:
    """With its day, for an answer that is not about one day. That nobody does it only stands there if asked."""
    today = reader.today
    if thing.is_step:
        thing = thing if asks_who else _in_a_list(thing)
        until = f"bis {reader.day(thing.first)}, " if thing.is_current and thing.first >= today else ""
        return thing.named(f", {until}{thing.extra}".removesuffix(", "))
    near = {0: "heute, ", 1: "morgen, "}.get((thing.first - today).days, "")
    text = f"{'zuletzt ' if thing.is_over(reader.here) else ''}{near}{reader.day(thing.first)}"
    if thing.last != thing.first:
        text += f" bis {reader.day(thing.last)}"
    if thing.at is not None:
        text += f", {thing.at:%H:%M} Uhr"
    if thing.extra:
        text += f", {thing.extra}"
    if note and thing.note:
        text += f", Notiz: {quote(thing.note)}"
    return f"{thing.label[0].upper()}{thing.label[1:]}: {text}"


def _one_each(things: Iterable[_Thing], here: datetime, *, is_past: bool = False) -> tuple[list[_Thing], list[_Thing]]:
    """Of everything called the same the next day it is, or else the last time. What is ahead first, then what is over.

    All of that next day, and of appointments also the day after: two children can have a "Zahnarzt" each.
    `is_past`: the other way round, somebody asked when it was."""
    groups: dict[tuple[str, int | None], list[_Thing]] = {}
    for thing in sorted(things, key=_by_day):
        groups.setdefault((thing.label, thing.number if thing.is_step else None), []).append(thing)
    ahead, over = [], []
    for group in groups.values():
        coming = [one for one in group if not one.is_over(here)]
        gone = [one for one in group if one.is_over(here)]
        if not coming or (is_past and gone):
            over.append(gone[-1])
            continue
        *same, last = [one for one in coming if one.first == coming[0].first]
        later = [one for one in coming if one.first > last.first and one.is_appointment]
        if later:
            at = "" if later[0].at is None else f", {later[0].at:%H:%M} Uhr"
            then = f"dann {day_words(later[0].first, here.date())}{at}"
            last = replace(last, extra=", ".join(filter(None, (last.extra, then))))
        ahead += [*same, last]
    ahead.sort(key=_by_day)
    over.sort(key=_by_day, reverse=True)
    return ahead, over


def _similar_text(reader: _Reader, nothing: str, things: Sequence[_Thing], *, is_past: bool = False) -> str | None:
    if not things:
        return None
    ahead, over = _one_each(things, reader.here, is_past=is_past)
    lines = [_dated(reader, one) for one in ((*over, *ahead) if is_past else (*ahead, *over))]
    return structure.laid_out([[f"{nothing} {SIMILAR_TEXT}"], structure.Part("", _cut(lines, MOST_HITS))])


def _is_several(typed: str) -> bool:
    return re.search(r"\s(?:und|oder)\s", typed, re.IGNORECASE) is not None


def _nothing(
    reader: _Reader, typed: str, query: _Query, things: Sequence[_Thing], text: str, *, is_past: bool = False
) -> str | None:
    """None for "Turnen und Schwimmen": moss has looked for one thing with that name, and nobody meant that."""
    if waits := chat_plans.waiting_text(reader.waiting(query)):
        return waits
    if _is_several(typed) or _is_odd(reader, query, strict=False):
        return None
    nothing = text.format(name=query.shown)
    similar = _similar_text(reader, nothing, _similar(query, things), is_past=is_past)
    return similar or "\n".join([nothing, *reader.calendar()])


def _when_text(reader: _Reader, typed: str, query: _Query, *, is_past: bool, is_end: bool) -> str | None:
    things = reader.always()
    found = [one for one in things if _is_about(query, one.about, one.beside, itself=True)]
    ahead, over = _one_each(found, reader.here, is_past=is_past)
    hits = (over or ahead) if is_past else (ahead or over)
    hits = [one for one in hits if not one.is_step] or hits  # "Laterne basteln" is not when the feast is
    if not hits:
        if said := [one for one in _thoughts(reader, query) if one.is_report]:  # "geschenk kommt morgen"
            return "\n".join(_cut([chat_known._line(reader.conn, reader.me, one, reader.now) for one in said]))
        return _nothing(reader, typed, query, things, NOTHING_ABOUT_TEXT, is_past=is_past)
    if is_end and any(one.first == one.last for one in hits):
        return None  # when something begins is no answer to when it is over
    unread = briefing.calendar_text(reader.conn, reader.me, reader.here)
    lines = _cut([_dated(reader, one) for one in hits], MOST_HITS)
    return structure.laid_out([structure.Part("", lines), [unread] if unread else []])


def _who_text(reader: _Reader, typed: str, query: _Query, days: Sequence[Days]) -> str | None:
    steps = list(reader.steps())
    found = [one for one in steps if _is_about(query, one.about, one.beside, itself=True)]
    # "am Samstag" may be the day of the feast: a step of another day is told too if there is none of these days
    found = [one for one in found if any(one.place(*span) is not None for span in days)] or found
    still = sorted((one for one in found if one.is_current), key=lambda one: one.first)
    done = sorted((one for one in found if not one.is_current), key=lambda one: one.first, reverse=True)
    if still or done:
        lines = _cut([_dated(reader, one, asks_who=True) for one in still or done], MOST_HITS)
        return structure.laid_out([structure.Part("", lines)])
    if waits := chat_plans.waiting_text(reader.waiting(query)):
        return waits
    if _is_several(typed) or _is_odd(reader, query, strict=False):
        return None
    nothing = NO_OPEN_STEP_TEXT.format(name=query.shown)
    return _similar_text(reader, nothing, [one for one in _similar(query, steps) if one.is_current]) or nothing


def _open_text(reader: _Reader, *, overdue: bool) -> str:
    """All of them: a briefing that has left some out says so. Only a deadline is overdue, as in the briefings. Below
    them what waits for a yes or no."""
    waits = chat_plans.waiting_text(reader.waiting())
    steps = sorted((one for one in reader.steps() if one.is_current), key=_by_day)
    if not overdue:
        return below(_listed(reader, "Alles Offene", steps), waits) or NOTHING_OPEN_TEXT
    old = [one for one in steps if one.first < reader.today]
    fixed = [one for one in old if one.is_fixed]
    still = len(old) - len(fixed)
    more = STILL_OPEN_TEXTS[still > 1].format(n=still) if still else ""
    nothing = NO_STEP_LATE_TEXT if waits else NOTHING_OVERDUE_TEXT
    return below(_listed(reader, "Überfällig", fixed) or nothing, more, waits)


def _listed(reader: _Reader, heading: str, things: Sequence[_Thing]) -> str:
    """A single one is no list and needs no heading."""
    if len(things) < 2:
        return "".join(_dated(reader, one) for one in things)
    return structure.message(heading, [structure.Part("", [_dated(reader, _in_a_list(one)) for one in things])])


def _stock_lines(reader: _Reader, query: _Query, *, counted: bool) -> list[str]:
    lines = []
    for item in agenda.stocks(reader.conn, reader.me, reader.today):
        if not _is_about(query, item.text):
            continue
        line = f"{briefing._stock(item, reader.today).removesuffix('.')}."  # it may end with a day
        found = memory.entry(reader.conn, reader.me, item.number)
        if counted and found is not None and isinstance(found.content, Stock):
            stock = found.content
            gone = max(0, (reader.today - stock.counted_on).days) * stock.per_day
            line += (
                f" Etwa {chat_facts._shown_number(max(0, stock.amount - gone))} müssten noch da sein, gezählt "
                f"am {reader.day(stock.counted_on)}: {chat_facts._shown_number(stock.amount)}."
            )
        lines.append(line)
    return lines


def _left_text(reader: _Reader, query: _Query) -> str | None:
    """Is there still some?"""
    named = {
        entry.id
        for entry in memory.entries(reader.conn, reader.me, "stock", "active")
        if isinstance(entry.content, Stock) and _is_about(query, entry.content.label)
    }
    lines = _left_lines(reader, named)
    return structure.laid_out([structure.Part("", _cut(lines))]) if lines else None


def stock_left(conn: sqlite3.Connection, member_id: int, number: int, now: int) -> list[str]:
    """The same line for one stock, also for a question that `chat_match` reads ("ist Katzenfutter bestellt?")."""
    return _left_lines(_Reader(conn, member_id, now), {number})


def _left_lines(reader: _Reader, numbers: Collection[int]) -> list[str]:
    """What a parent has said of these stocks since the last count, else what the count tells."""
    lines, states = [], keep.stock_states(reader.conn, reader.me)
    for entry in memory.entries(reader.conn, reader.me, "stock", "active"):
        stock = entry.content
        if not isinstance(stock, Stock) or entry.id not in numbers:
            continue
        state, on = states.get(entry.id, (None, reader.today))
        if state is not None and on < stock.counted_on:
            state = None
        name, days = quote(stock.label), stock.amount // stock.per_day
        end = date.fromordinal(min(stock.counted_on.toordinal() + days, date.max.toordinal()))
        if state == 2:
            text = f"{name} ist seit {reader.day(on)} wieder da, wie viel, weiß ich nicht"
        elif state == 3:
            text = f"{name} ist seit {reader.day(on)} aufgebraucht, noch nicht bestellt"
        else:
            if end <= reader.today:
                text = f"{name} müsste seit {reader.day(end)} aufgebraucht sein"
            else:
                text = f"{name} müsste bis {reader.day(end)} reichen"
            if state == 1:
                text += f", bestellt am {reader.day(on)}"
            elif end <= reader.today:
                text += ", noch nicht bestellt"
        lines.append(f"{text.removesuffix('.')}.")
    return lines


def _missing_text(reader: _Reader, query: _Query) -> str | None:
    """The open steps of what is named. None: nothing here is called so."""
    steps = [one for one in reader.steps() if _is_about(query, one.about, one.beside)]
    still = sorted((one for one in steps if one.is_current), key=_by_day)
    if still:
        return structure.laid_out([structure.Part("", _cut([_dated(reader, one) for one in still]))])
    if waits := chat_plans.waiting_text(reader.waiting(query)):
        return waits
    is_there = steps or any(_is_about(query, one.about, one.beside) for one in reader.plans())
    return NO_OPEN_STEP_TEXT.format(name=query.shown) if is_there else None


def _stock_text(reader: _Reader, typed: str, query: _Query, *, counted: bool) -> str | None:
    lines = _stock_lines(reader, query, counted=counted)
    if not lines and (counted or _is_several(typed)):  # "Wie viele Kinder haben wir?" is about no stock
        return None
    return structure.laid_out([structure.Part("", _cut(lines) or [NOTHING_ABOUT_TEXT.format(name=query.shown)])])


def _shoe_text(reader: _Reader, query: _Query) -> str:
    lines = []
    for entry in reader.facts:
        fact = entry.content
        if isinstance(fact, Fact) and fact.shoe_size is not None and _is_about(query, reader._names_of(entry.id)):
            on = "" if fact.measured_on is None else f" (gemessen am {fact.measured_on:%d.%m.%Y})"
            lines.append(f"{quote(fact.name)}: Schuhgröße {fact.shoe_size}{on}")
    name = quote(f"Schuhgröße {query.shown[1:-1]}")
    return "\n".join(_cut(lines) or [NOTHING_ABOUT_TEXT.format(name=name)])


def _told(reader: _Reader, query: _Query) -> list[str]:
    """What was told to moss and has no day: people, animals, places, circumstances, rules and thoughts."""
    hits: list[Entry | keep.Thought] = [
        e for e in reader.facts if isinstance(e.content, Fact) and _is_about(query, reader._names_of(e.id))
    ]
    hits += _thoughts(reader, query)
    return [chat_known._line(reader.conn, reader.me, hit, reader.now) for hit in hits]


BELONGS_WITHIN: Final = timedelta(days=30)


def goes_on_from(kept: Sequence[Thought], text: str, day: date) -> Thought | None:
    """What a parent has told for both before, if this sentence of that day goes on with it: "geschenk ist da"."""
    before = [one for one in kept if one.is_report and timedelta(0) <= day - one.day <= BELONGS_WITHIN]
    place = matching.goes_on(text, [one.text for one in before])
    return None if place is None else before[place]


def with_the_next(kept: Sequence[Thought], found: Sequence[Thought]) -> list[Thought]:
    """`found`, and what was told after it about the same thing. What was told for both comes first, the newest on
    top."""
    numbers = {one.number for one in found}
    for n, one in enumerate(kept):
        if one.is_report and one.number not in numbers:
            first = goes_on_from(kept[:n], one.text, one.day)
            if first is not None and first.number in numbers:
                numbers.add(one.number)
    some = [one for one in kept if one.number in numbers]
    return [*reversed([one for one in some if one.is_report]), *(one for one in some if not one.is_report)]


def _thoughts(reader: _Reader, query: _Query) -> list[keep.Thought]:
    everything = keep.thoughts(reader.conn, reader.me)
    return with_the_next(everything, [one for one in everything if _is_about(query, one.text)])


def _answered(reader: _Reader, query: _Query) -> list[str]:
    """What the parents have said to a question about a plan, as far as `zeig` shows it."""
    lines = []
    for number, answers in keep.answers(reader.conn, reader.me).items():
        entry = memory.entry(reader.conn, reader.me, number)
        if entry is None or not isinstance(entry.content, Plan) or not chat_plans._has_text(entry, reader.now):
            continue
        title = entry.content.title
        said = [one for one in answers if _is_about(query, f"{one.question or ''} {one.text}", title, itself=True)]
        for one in said:
            who = "hast du" if entry.private or one.is_own else "habt ihr"
            lines.append(f"Zu {numbered(quote(title), number)} {who} gesagt: {chat_plans.answer_text(one)}")
    return lines


def _about_text(reader: _Reader, typed: str, query: _Query, *, ahead_only: bool) -> str | None:
    things = reader.always()
    found = [one for one in things if _is_about(query, one.about, one.beside)]
    ahead, over = _one_each(found, reader.here)
    lines = [_dated(reader, one, note=True) for one in ahead]
    if not ahead_only:
        lines += _stock_lines(reader, query, counted=False) + _told(reader, query)
        lines += _answered(reader, query)
        lines += [_dated(reader, one, note=True) for one in over]
    if not lines:
        text = NOTHING_AHEAD_TEXT if ahead_only else NOTHING_ABOUT_TEXT
        return _nothing(reader, typed, query, things, text)
    unread = briefing.calendar_text(reader.conn, reader.me, reader.here)
    return structure.laid_out([structure.Part("", _cut(lines)), [unread] if unread else []])


# ---- is it prepared? ----------------------------------------------------------------------------------------------

_PEOPLE: Final = chat_facts._RELATIVES | chat_facts._OTHERS | chat_facts._PARENTS | chat_facts._CHILDREN
_OCCASION: Final = re.compile(r"\w*(?:geburtstag|feier|party|fest|termin)s?", re.IGNORECASE)


def _ready_text(
    reader: _Reader,
    said: str,
    whom: str,
    days: Sequence[Days] = (),
    *,
    thing: str | None = None,
    when: str | None = None,
    has_asked_when: bool = False,
) -> str | None:
    """What there is for somebody or something: its appointment, the steps, the reminders and the thoughts.

    Also for a name that moss does not know: it is only looked for here. `said`: the whole question. `thing`: "Geschenk"
    of "Geschenk für Emil". A finished step counts only while its plan still runs: the present of last year is not the
    one of this year. moss never says that there is nothing while a sentence or a proposal here is about it."""
    if chat_plans._has_to_stay(reader.conn, reader.me, said, asks=False):
        return None  # it goes the way of every message about health
    if when is not None:
        beside, more = _without_days(when, reader.now, False)
        if not more or _query(beside, reader) is not None:
            return None
        days = [*days, *more]
    unread = [*filter(None, [briefing.calendar_text(reader.conn, reader.me, reader.here)])]
    typed = f"{thing} für {whom}" if thing else whom
    query, wanted = _query(whom, reader), None if thing is None else _query(thing, reader)
    if query is None or (thing is not None and not _is_understood(thing)) or _is_several(typed):
        return None
    if thing is not None and not _PEOPLE.isdisjoint(chat_plans._words(thing)):
        return None  # "Ist Oma für Mika da?" is about where somebody is
    if wanted is not None and wanted.names:
        return None
    rest = " ".join(word for word in whom.split() if _OCCASION.fullmatch(word) is None)
    subject = _query(rest, reader) or query  # "Geschenk für Lina" does not name the birthday
    everything = reader.always()
    events = [one for one in everything if not one.is_step and not one.is_plan and not one.is_reminder]
    events = [one for one in events if _is_about(query, one.about, one.beside)] or [
        one for one in events if _is_about(subject, one.about, one.beside)
    ]
    events = [one for one in events if any(one.place(*span) is not None for span in days)] or events
    ahead, over = _one_each(events, reader.here)
    plans = [one for one in everything if one.is_plan and _is_about(subject, one.about, one.beside)]
    plans = [one for one in plans if not one.is_over(reader.here)]
    steps = [one for one in everything if one.is_step or (one.is_reminder and not one.is_over(reader.here))]
    steps = [one for one in steps if one.is_current or one.until is None or one.until >= reader.today]
    steps = [one for one in steps if _is_about(subject, one.about, one.beside)]
    thoughts = _thoughts(reader, subject)
    told = [e for e in reader.facts if isinstance(e.content, Fact) and e.content.kind == "circumstance"]
    told = [e for e in told if _is_about(subject, reader._names_of(e.id))]
    answers = _answered(reader, subject)
    if not (events or plans or steps or thoughts or told or answers):
        if waits := chat_plans.waiting_text(reader.waiting(subject)):
            return waits
        if _is_odd(reader, subject, strict=True):
            return None  # "Ist der Termin für Mika bestätigt?": a word that nothing here is about
        name = query if wanted is None else _query(typed, reader) or query
        is_dated = days or has_asked_when or any(map(_OCCASION.fullmatch, typed.split()))
        return "\n".join([NOTHING_ABOUT_TEXT.format(name=name.shown), *(reader.calendar() if is_dated else unread)])
    empty = [] if any(one.place(*span) for one in (*events, *plans, *steps) for span in days) else list(days)
    look = " oder ".join(f"zeig {one.number}" for one in plans if one.is_proposed)
    missing = []
    if wanted is not None:
        exact = [one for one in steps if _is_about(wanted, one.about, one.beside)]
        noted = [one for one in thoughts if _is_about(wanted, one.text)]
        remembered = [one for one in told if _is_about(wanted, reader._names_of(one.id))]
        if exact or noted or remembered:
            steps, thoughts, told, answers, plans = exact, noted, remembered, [], []
        else:
            missing = [NOTHING_OF_IT_TEXT.format(name=wanted.shown)]
    steps.sort(key=lambda one: (not one.is_current, _by_day(one)))
    lines = [chat_known._line(reader.conn, reader.me, one, reader.now) for one in thoughts if one.is_report]
    lines += _cut([_dated(reader, one) for one in (ahead or over[:1])], MOST_FIRST)
    lines += [_dated(reader, one) for one in plans if not any(one.about in step.beside for step in steps)]
    lines += [_dated(reader, one) for one in steps]
    noted = [one for one in thoughts if not one.is_report]
    lines += [*(chat_known._line(reader.conn, reader.me, one, reader.now) for one in (*told, *noted)), *answers]
    if not (steps or thoughts or told or answers):
        missing = missing or [NOTHING_READY_TEXT]
    if missing and look:
        missing = [LOOK_TEXT.format(numbers=look)]
    not_then = [_nothing_then(reader, span) for span in empty]
    if empty:
        unread = [*dict.fromkeys(line for span in empty for line in reader.calendar(span))]
    return structure.laid_out([not_then, structure.Part("", _cut(lines)), [*missing, *unread]])


def _nothing_then(reader: _Reader, days: Days) -> str:
    first, last = map(reader.day, days)
    return NOTHING_THEN_TEXT.format(day=first) if first == last else NOTHING_BETWEEN_TEXT.format(first=first, last=last)


def _when_and_ready(reader: _Reader, said: str, first: str) -> str | None:
    """Both halves, or none: half an answer would look like the whole one."""
    m = _WHEN.fullmatch(first)
    if m is None or m["was"] is not None or _IS_PAST.search(m["x"]) or _IS_END.search(m["x"]):
        return None
    if not _is_understood(m["x"]) or _query(m["x"], reader) is None or _without_days(m["x"], reader.now, False)[1]:
        return None
    return _ready_text(reader, said, m["x"], has_asked_when=True)


# ---- four questions of a tired parent ----------------------------------------------------------------------------

MOST_FIRST: Final = 3
MOST_SHARED: Final = 2  # steps of each person
DAYS_AHEAD: Final = 7  # an appointment or a deadline of this week is more urgent than any suggestion of moss
NOTHING_READY_TEXT: Final = "Vorbereitet ist dafür noch nichts."
NOTHING_OF_IT_TEXT: Final = "Zu {name} steht dabei bei mir nichts."
LOOK_TEXT: Final = "Ansehen: {numbers}"
NOTHING_THEN_TEXT: Final = "Am {day} steht dazu nichts."
NOTHING_BETWEEN_TEXT: Final = "Von {first} bis {last} steht dazu nichts."
FIRST_TEXT: Final = "Das ist jetzt am dringendsten"
NOTHING_FIRST_TEXT: Final = "Gerade ist bei mir nichts dringend."
NO_STEP_FIRST_TEXT: Final = "Kein Termin und kein Schritt ist gerade dringend."
MORE_TODAY_TEXTS: Final = (
    "Heute ist noch 1 Sache mehr dran oder überfällig, alles zeigt: Was ist heute?",
    "Heute sind noch {n} Sachen mehr dran oder überfällig, alles zeigt: Was ist heute?",
)
MISSED_TEXT: Final = "Seit gestern noch offen"
NOTHING_MISSED_TEXT: Final = "Von gestern ist bei dir nichts liegen geblieben."
NOTHING_MISSED_BOTH_TEXT: Final = "Von gestern ist bei euch beiden nichts liegen geblieben."
FREE_TEXT: Final = "Das macht noch niemand"
NOTHING_FREE_TEXT: Final = "Gerade ist bei mir nichts frei."
NO_STEP_FREE_TEXT: Final = "Kein Schritt ist gerade frei."
TAKE_TEXT: Final = "Übernehmen: ich {number}"
NO_COUNT_TEXT: Final = "Wer was gemacht hat, zähle ich nicht."
NOTHING_TO_SHARE_TEXT: Final = "Zu verteilen ist gerade nichts."
SHARED_OUT_TEXT: Final = "Ab jetzt ist es so verteilt"
SHARE_ANEW_TEXT: Final = "Anders verteilen: ich {number} oder beide {number}"

# In the form of `chat_plans.key`. Only words that say nothing about a thing may stand in front.
_SIGH: Final = (
    r"(?:(?:puh|uff|oje|oh je|oh|ach|mann|mensch|hm|ok|okay|moss|hi|hallo|hey|so|also|und|sorry) "
    r"|(?:das|es) (?:ist|wird) (?:(?:mir|ja|ganz|echt|so|aber|ziemlich|schon|alles|gerade|total|schoen|zu) )*viel "
    r"(?:(?:gerade|auf einmal|heute) )*)*"
)
_ANY_TIME: Final = (
    r"(?: (?:davon|denn|jetzt|heute|gerade|eigentlich|fuer mich|fuer uns|von allem|bei uns|da|hier|nun))*"
)
_FIRST: Final = re.compile(
    rf"{_SIGH}(?:was (?:davon )?(?:ist|waere){_ANY_TIME} (?:am|das) (?:aller)?(?:wichtigste|dringendste)n?{_ANY_TIME}"
    rf"|was (?:soll|muss) ich{_ANY_TIME} (?:zuerst|als erstes)(?: machen| tun| erledigen)?"
    rf"|womit (?:soll|fang|fange) ich{_ANY_TIME}(?: am besten)? (?:an|anfangen))"
)
_NOT_DONE: Final = (
    r"(?:(?:ich )?habe? )?gestern (?:habe? ich )?(?:(?:leider|echt|gar|ueberhaupt|einfach) )*(?:nix|nichts)"
    r" (?:mehr )?(?:geschafft|gemacht|erledigt|mitbekommen)"
)
_MISSED: Final = re.compile(
    rf"{_SIGH}(?:{_NOT_DONE}|(?:{_NOT_DONE} )?(?:und )?was (?:habe?|haben) (?:ich|wir)"
    r"(?: (?:denn|alles|gestern|so))* verpasst)"
)
_FROM_HERE: Final = (
    r"(?: (?:von hier aus|von hier|von unterwegs|hier|heute|gerade|jetzt|noch|mal|vielleicht|denn|eigentlich))*"
)
_US: Final = ("dir", "euch", "uns")  # or the name of the other parent, see `_relieve_text`
_RELIEVE: Final = re.compile(
    rf"{_SIGH}(?:(?:kann|koennte|soll) ich{_FROM_HERE}(?: (?P<a>\w+))?{_FROM_HERE} (?:et|irgend(?:et)?)?was"
    rf"{_FROM_HERE} (?:abnehmen|uebernehmen|helfen)"
    rf"|was (?:kann|koennte|soll) ich{_FROM_HERE}(?: (?P<b>\w+))?{_FROM_HERE} (?:abnehmen|uebernehmen)"
    rf"|(?:wo|wobei|womit|wie) kann ich{_FROM_HERE}(?: (?P<c>\w+))?{_FROM_HERE} helfen)"
)
_OF_LATE: Final = (
    r"(?: (?:eigentlich|denn|hier|bei uns|von uns|(?:diese|letzte|die) woche|diesen monat|heute|gestern|bisher|zuletzt"
    r"|so|alles|immer))*"
)
_WHO_DID: Final = re.compile(
    rf"{_SIGH}wer (?:hat{_OF_LATE} (?:was|wie ?viel|mehr|am meisten|das meiste){_OF_LATE}"
    rf" (?:gemacht|erledigt|geschafft|getan)|macht{_OF_LATE} (?:mehr|am meisten|das meiste){_OF_LATE})"
)


def _still_of_use(reader: _Reader) -> list[_Thing]:
    """The open steps, the first ones first, without those of a plan that is over: nobody buys that present now."""
    steps = [one for one in reader.steps() if one.is_current and one.until is not None and one.until >= reader.today]
    return sorted(steps, key=_by_day)


def _first_text(reader: _Reader, _: re.Match[str]) -> str:
    """What is due today or overdue comes first, a suggestion of moss for today behind it. Then the deadlines, the
    appointments and the own reminders of the next days, then everything else."""
    today, last = reader.today, reader.today + timedelta(days=DAYS_AHEAD)
    dated = [one for one in reader.on_days(today, today) if not one.is_step and one.first == today]
    titles = {one.about for one in dated if not one.is_plan}
    dated = [one for one in dated if not one.is_plan or not (one.is_proposed or one.also or one.about in titles)]
    tomorrow = today + timedelta(days=1)
    dated += [one for one in (*reader.appointments(tomorrow, last), *reader.moved(tomorrow, last)) if one.first > today]
    dated += [one for one in reader.reminders() if today < one.first <= last]
    dated = [one for one in dated if not one.extra.startswith(("fällt aus", "jetzt")) and not one.is_over(reader.here)]
    steps = [one for one in _still_of_use(reader) if one.owner in ("me", "both", "open")]
    fixed = [one for one in steps if one.is_fixed or (one.owner != "open" and not one.is_waiting)]
    due = [one for one in (*dated, *fixed) if one.first <= today]
    due.sort(key=lambda one: (one.first < today, _by_day(one)))
    due += [one for one in steps if one.first == today and one not in due]
    coming = [one for one in (*dated, *steps) if today < one.first <= last and (one.is_fixed or not one.is_step)]
    rest = [one for one in steps if one not in due and one not in coming and not one.is_waiting]
    found = [*due, *sorted(coming, key=_by_day), *rest][:MOST_FIRST]
    if not found:
        unread = reader.calendar((today, last))
        return reader.nothing("\n".join([NOTHING_FIRST_TEXT, *unread]), "\n".join([NO_STEP_FIRST_TEXT, *unread]))
    more = len(due) - MOST_FIRST
    unread = briefing.calendar_text(reader.conn, reader.me, reader.here)
    first = structure.Part(FIRST_TEXT, [_dated(reader, _in_a_list(one)) for one in found])
    return structure.message("", [first, MORE_TODAY_TEXTS[more > 1].format(n=more) if more > 0 else "", unread or ""])


def _missed_text(reader: _Reader, asked: re.Match[str]) -> str:
    """What was due since yesterday and is still open, then today. What the other parent has taken only for "wir"."""
    before, is_both = reader.today - timedelta(days=1), " wir " in asked[0]
    steps = [one for one in reader.steps() if one.is_current and one.first < reader.today]
    steps = [one for one in steps if is_both or one.owner in ("me", "both", "open")]
    open_since = [_dated(reader, one) for one in sorted(steps, key=_by_day) if one.first == before]
    begin = int(datetime.combine(before, time.min, TZ).timestamp())
    rang = reader.conn.execute(  # `OwnReminder.done` does not tell one that rang from one with a receipt
        "SELECT text, due_at FROM reminder r WHERE member_id = ? AND due_at BETWEEN ? AND ? "
        "AND NOT EXISTS (SELECT 1 FROM receipt x WHERE x.reminder_id = r.id) ORDER BY due_at, id",
        (reader.me, begin, reader.now),
    )
    for text, due_at in rang:
        due = datetime.fromtimestamp(due_at, TZ)
        open_since.append(f"Erinnerung {quote(text)}: {reader.day(due.date())}, {due:%H:%M} Uhr")
    for _, rhythm, day in agenda.next_terms(reader.conn, reader.me, reader.today):
        if day == before:
            open_since.append(f"{quote(rhythm.text)}: {reader.day(day)}")
    nothing = NOTHING_MISSED_BOTH_TEXT if is_both else NOTHING_MISSED_TEXT
    lines = [structure.message("", [structure.Part(MISSED_TEXT, _cut(open_since))])] if open_since else [nothing]
    if older := sum(one.first < before for one in steps):
        lines.append(STILL_OPEN_TEXTS[older > 1].format(n=older))
    return below(*lines, _days_text(reader, (reader.today, reader.today), None, has_old=False))


def _relieve_text(reader: _Reader, asked: re.Match[str]) -> str | None:
    """The steps nobody has taken, the first ones first. Not a private one: there nobody is relieved. None: it is about
    somebody else, "wie kann ich Mika helfen?"."""
    whom = asked["a"] or asked["b"] or asked["c"]
    if whom is not None and whom not in _US and not reader.is_other_parent(whom):
        return None
    free = [one for one in _still_of_use(reader) if one.owner == "open" and not (one.is_private or one.is_waiting)]
    if not free:
        return reader.nothing(NOTHING_FREE_TEXT, NO_STEP_FREE_TEXT)
    lines = _cut([_dated(reader, one) for one in free], MOST_FIRST)
    return structure.message("", [structure.Part(FREE_TEXT, lines)], TAKE_TEXT.format(number=free[0].number))


def _shared_out_text(reader: _Reader, _: re.Match[str]) -> str:
    """Never how much somebody has done: only who has what from now on."""
    taken: dict[str, list[_Thing]] = {}
    for one in _still_of_use(reader):
        if not one.is_private:
            taken.setdefault(one.owner, []).append(one)
    if not taken:
        return reader.nothing(f"{NO_COUNT_TEXT} {NOTHING_TO_SHARE_TEXT}", f"{NO_COUNT_TEXT} {NO_STEP_FREE_TEXT}")
    heads = {"me": "Du", "both": "Ihr beide", "open": "Noch niemand"}
    lines = []
    for owner in sorted(taken, key=lambda one: (one == "open", one == "both", one != "me")):
        steps = [numbered(one.in_list[0], one.number) for one in taken[owner][:MOST_SHARED]]
        left = len(taken[owner]) - MOST_SHARED
        more = f" {MORE_TEXT.format(n=left)}" if left > 0 else ""
        head = heads.get(owner, owner.strip("„“"))
        lines.append(f"{head[0].upper()}{head[1:]}: {', '.join(steps)}{more}")
    other = [one for owner, steps in taken.items() if owner != "me" for one in steps] or taken["me"]
    shared = structure.Part(SHARED_OUT_TEXT, lines)
    return structure.message("", [NO_COUNT_TEXT, shared], SHARE_ANEW_TEXT.format(number=other[0].number))


_AT_ONCE: Final[tuple[tuple[re.Pattern[str], Callable[[_Reader, re.Match[str]], str | None]], ...]] = (
    (_FIRST, _first_text),
    (_MISSED, _missed_text),
    (_RELIEVE, _relieve_text),
    (_WHO_DID, _shared_out_text),
)


def at_once(conn: sqlite3.Connection, member_id: int, text: str, now: int) -> str | None:
    """The answer to one of these four, also while a plan waits for an answer. None: not ours."""
    said = " ".join(chat_plans._words(text))
    if len(said) > MOST_CHARS:
        return None
    for form, answer in _AT_ONCE:
        if (asked := form.fullmatch(said)) is not None:
            return answer(_Reader(conn, member_id, now), asked)
    return None


# ---- the questions -----------------------------------------------------------------------------------------------

_HELLO: Final = re.compile(r"(?:(?:hallo|hey|hi|moss|und)\b[\s,!]*)+", re.IGNORECASE)
_FILL: Final = r"(?:(?: (?:denn|eigentlich|alles|so|noch|an|bitte|wieder))*)"  # behind the verb
_END: Final = r"(?:(?: (?:denn|eigentlich|alles|(?<!am )so|noch|los|vor|an|bitte|wieder|moss|geplant|auf dem plan))*)"
_WAS: Final = r"war|waren|stand|standen|hatten wir|hatte ich"
_TWO_QUESTIONS: Final = re.compile(
    r"[?;:!\n,]|(?:\b(?:und|oder)|\.)\s+(?:was|wann|wer|wen|wem|wie|wo|wohin|warum|welche\w*|kannst|soll\w*|muss|müssen|ist"
    r"|haben|hat|erinner\w*)\b",
    re.IGNORECASE,
)
# Somebody wants something done as well: "Wann ist Turnen erinnere mich morgen daran".
_ORDER: Final = re.compile(
    r"\b(?:erinner(?:e|n|st|t)?|merk(?:e|en|t)?|notier(?:e|en|t)?|plane|schreib(?:e|en)?|trag(?:e|en)?|sag(?:e|en)?|vergiss"
    r"|streich(?:e|en)?|verschieb(?:e|en)?|l(?:ö|oe)sch(?:e|en)?|bestell(?:e|en)?)\b",
    re.IGNORECASE,
)


def _form(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern, re.IGNORECASE)


_WITH: Final = _form(rf"was (?:ist|(?P<was>war)) mit (?P<x>.+?){_END}")
_AT: Final = _form(rf"was (?:ist|steht)(?: denn| alles)* (?:bei|für) (?P<x>.+?)(?P<ahead> an)?{_END}")
_DAY: Final = _form(
    rf"(?:was|welche termine) (?:(?P<was>{_WAS})|ist|sind|steht|stehen|kommt|liegt|haben wir|habe? ich)"
    rf"{_FILL} (?P<x>.+?){_END}"
)
_ANYTHING: Final = _form(
    r"(?:haben wir|habe? ich|hat|ist|steht|gibt es|gibts) (?P<x>.+?)(?: schon| noch)?"
    r" (?:et)?was(?: vor| an| los| geplant)?"
)
_MUST: Final = _form(
    r"was (?:muss|müssen|muessen|soll|sollen) (?:ich|wir) (?!.*\b(?:für|bis)\b)(?P<x>.+?) (?:machen|tun|erledigen)"
)
_AHEAD: Final = _form(r"was (?:steht|liegt)(?: denn| alles| so| noch| bei uns)* an")
_OPEN: Final = _form(r"was (?:ist|steht)(?: denn| alles| so| noch)* (?:offen|(?P<overdue>(?:ü|ue)berf(?:ä|ae)llig))")
_WHEN: Final = _form(
    r"(?:wann|um wie ?viel uhr) (?:(?P<was>war|waren|hatte|hatten)|ist|sind|kommt|kommen|hat|haben|habe?)(?: wir| ich)?"
    r" (?P<x>.+)"
)
_WHO: Final = _form(
    r"wer (?:(?:macht|übernimmt|uebernimmt)(?: denn| eigentlich)?|k(?:ü|ue)mmert sich(?: denn| eigentlich)? um)"
    r" (?P<x>.+)"
)
_HOW_LONG: Final = _form(rf"wie lange (?:reicht|reichen) (?P<x>.+?){_END}")
_HOW_MUCH: Final = _form(rf"wie ?viele? (?P<x>.+?) haben wir{_END}")
_SHOE: Final = _form(rf"welche {chat_facts._SHOE_WORD} hat (?P<x>.+?){_END}")
_STILL_THERE: Final = _form(
    r"(?=.*\b(?:noch|genug)\b)(?:haben wir|habe? ich|ist|sind|gibt es|gibts)(?: (?:denn|eigentlich|noch|genug))*"
    r" (?P<x>(?!was\b|etwas\b).+?)(?: (?:noch|genug|da|(?:ü|ue)brig|im haus|zu ?hause))*"
)
_MISSING: Final = _form(
    r"was (?:fehlt|brauchen wir|ist zu tun|ist noch zu tun|m(?:ü|ue)ssen wir)(?: (?:uns|noch|denn|alles|jetzt))*"
    r" (?:f(?:ü|ue)rs?|zum|zur|bei|beim) (?P<x>.+?)(?: (?:noch|machen|tun|erledigen))*"
)
_READY_WORDS: Final = (
    r"(?: (?:schon|da|fertig|bereits|geplant|vorbereitet|besorgt|gekauft|bestellt|eingepackt|verpackt|erledigt|gemacht"
    r"|organisiert|notiert|eingetragen))*"
)
_READY: Final = _form(  # "Haben wir schon was für Emil am Samstag?", "Ist das Geschenk für Emil da?"
    r"(?:haben wir|habe? ich|brauchen wir|gibt es|gibts|ist|sind)(?: (?:da|denn|eigentlich|schon|noch|bereits|jetzt))*"
    rf" (?:(?:(?P<days>.+?) )?(?:schon )?(?:et|irgend(?:et)?)?was(?= (?:f(?:ü|ue)r|zu[mr]?) )"
    rf"|(?P<thing>.+?)(?= f(?:ü|ue)r )) \w+ (?P<x>.+?)"
    rf"(?P<ready>{_READY_WORDS})"
)
_PLANNED: Final = _form(  # "Ist der Geburtstag von Emil schon geplant?"
    r"(?:ist|sind) (?P<x>.+? (?:von|bei) .+?)(?: (?:schon|bereits|denn|eigentlich))*"
    r" (?:geplant|vorbereitet|organisiert)"
)
_WHEN_AND: Final = _form(  # "Wann hat Lina Geburtstag und haben wir da schon was?"
    r"(?P<when>.+?)[?,]? und (?:(?:haben wir|habe? ich|ist|gibt es|gibts|steht)"
    r"(?: (?:da|daf(?:ü|ue)r|dazu|denn|eigentlich|schon|bereits|bei uns))* (?:et|irgend(?:et)?)?was"
    rf"(?: daf(?:ü|ue)r| dazu)?{_READY_WORDS}"
    r"|was (?:fehlt|brauchen wir|ist)(?: (?:da|daf(?:ü|ue)r|dazu|uns|noch|zu tun))*)"
)
# In this order: the first one that fits. _AHEAD and _OPEN have no words of their own.
_FORMS: Final = (
    *(_AHEAD, _OPEN, _WITH, _AT, _MISSING, _DAY, _ANYTHING, _MUST, _WHEN, _WHO),
    *(_HOW_LONG, _HOW_MUCH, _SHOE, _STILL_THERE, _READY, _PLANNED),
)
_WEEKS: Final = re.compile(r"\bwochen?\b", re.IGNORECASE)
_IS_PAST: Final = re.compile(r"\b(?:zuletzt|letzte[rnms]?)\b", re.IGNORECASE)
_IS_END: Final = re.compile(r"\b(?:zu ende|schluss|vorbei)\b", re.IGNORECASE)

# Of the words that `chat_plans` leaves out of a search these change nothing here. All others do: "nicht", "er", "bis",
# "Samstag", a number.
_MEANS_NOTHING: Final = chat_plans._set(
    """der dem den des die das ein eine einem einen einer es am im in an auf aus bei mit von vom zu zum zur ueber um
    fuer und oder unser unsere mein meine noch mal doch da hier so wir ich uns alle alles bitte los weg raus schon
    fertig"""
)
_NOT_READ: Final = chat_plans._set(
    """anfang mitte bald demnaechst gleich spaeter nachher vorher danach irgendwann immer oft zeit frei uhr ab seit
    zwischen ausser statt gegen waehrend spaetestens fruehestens uebernaechste uebernaechster uebernaechsten
    uebernaechstes"""
)
_NAMED_TIME: Final = (
    r"(?:oster|pfingst|weihnacht|silvester|neujahr|nikolaus|advent|karneval|fasching)\w*|\w*ferien|urlaub"
)
_A_THING: Final = re.compile(_NAMED_TIME)  # "Wann ist Ostern?" can be looked for, "Wann ist an Ostern Turnen?" not
_IN_A_NAMED_TIME: Final = re.compile(
    rf"\b(?:in|im|an|am|ueber|zu)(?: den| der| dem)? (?:{_NAMED_TIME}|sommer|herbst|winter|fruehling|fruehjahr)\b"
)


def _is_understood(rest: str) -> bool:
    """Is nothing left over in these words that changes what was asked, and that no answer here takes into account?"""
    words = chat_plans._words(_IS_END.sub(" ", rest))
    if _IN_A_NAMED_TIME.search(" ".join(words)) or (words and words[-1] == "auf"):  # "Wann hat die Kita auf?"
        return False
    if "geburtstag" in words and {"mein", "meine"} & {*words}:
        return False  # it would be the one of everybody
    for word in words:
        if word in _MEANS_NOTHING:
            continue
        if word in chat_plans._EMPTY_WORDS or word.isdecimal() or word in _NOT_READ or word == "ende":
            return False
        if parse.is_ordinal(word) or (parse.names_time(word) and _A_THING.fullmatch(word) is None):
            return False
    return True


_WE_HAVE: Final = _form(r"(?:haben|habe?|brauchen|gibt|gibts)\b")
_ONE_THING: Final = _form(
    r"(?:(?P<this>de[rmn]|die|das)|eine?[rnms]?|(?:un[sf]e?re?|mein|dein|eure?|euer)[rnms]?) (?P<x>.+)"
)
_TOO_MUCH: Final = _form(rf"\bzu (?!{_NAMED_TIME})\w+\Z")


def _is_a_thing(typed: str, *, is_ready: bool) -> bool:
    """ "das Geschenk", but not "das normal", "es" or "die Jacke zu klein". `is_ready`: "da" or the like stands behind,
    so that a word written small is a thing too."""
    m = _ONE_THING.fullmatch(typed)
    if m is None or _TOO_MUCH.search(typed):
        return False
    return m["this"] is None or is_ready or any(word[0].isupper() for word in m["x"].split())


def _without_days(typed: str, now: int, is_past: bool) -> tuple[str, list[Days]]:
    """ "Mika nächste Woche Turnen": the words without the time in them, and its days. The longest time counts."""
    words = typed.split()
    for length in range(len(words), 0, -1):
        for begin in range(len(words) - length + 1):
            if days := _periods(" ".join(words[begin : begin + length]), now, is_past):
                return " ".join(words[:begin] + words[begin + length :]), days
    return typed, []


def _answer(reader: _Reader, text: str) -> str | None:
    """Every form with words of its own goes the same way: take the time out, check what is left, look for it."""
    form, m = next((form, m) for form in _FORMS if (m := form.fullmatch(text)) is not None)
    if form is _AHEAD:
        return _days_text(reader, (reader.today, reader.today + timedelta(days=1)), None)
    if form is _OPEN:
        return _open_text(reader, overdue=m["overdue"] is not None)
    is_past = m.groupdict().get("was") is not None or (form is _WHEN and _IS_PAST.search(m["x"]) is not None)
    rest, days = _without_days(m["x"], reader.now, is_past)
    if not _is_understood(rest):
        return None
    query = _query(rest, reader)
    if form is _MUST and query is None and not days:  # "Was muss ich noch machen?"
        return _open_text(reader, overdue=False)
    if form in (_DAY, _MUST) and query is not None:
        return None
    if form in (_WITH, _AT, _DAY, _ANYTHING, _MUST) and days:
        if query is not None and len(query.words) > 1 and _is_odd(reader, query, strict=True):
            return None
        # a briefing that has left something out says that the question about these weeks shows everything
        is_whole = query is None and _WEEKS.search(m["x"]) is not None
        return below(*(_days_text(reader, one, query, is_whole=is_whole) for one in days))
    if form is _READY:
        if rest.lower().endswith(" zu"):  # "Ist die Kita für Mika zu?"
            return None
        if m["thing"] and not _WE_HAVE.match(text) and not _is_a_thing(m["thing"], is_ready=bool(m["ready"])):
            return None
        return _ready_text(reader, text, rest, days, thing=m["thing"], when=m["days"])
    if form is _PLANNED:
        return _ready_text(reader, text, rest, days, has_asked_when=True)
    if query is None:
        return None
    if form is _ANYTHING and re.match(r"(?:f(?:ü|ue)r|zu[mr]?)\s", rest, re.IGNORECASE):
        return _ready_text(reader, text, rest, days)
    if form in (_WITH, _AT):
        return _about_text(reader, rest, query, ahead_only=form is _AT and m["ahead"] is not None)
    if form is _WHEN:
        if days:
            if _IS_END.search(rest) or _is_odd(reader, query, strict=False):
                return None
            return below(*(_days_text(reader, one, query) for one in days))
        return _when_text(reader, rest, query, is_past=is_past, is_end=_IS_END.search(rest) is not None)
    if form is _WHO:
        return _who_text(reader, rest, query, days)
    if form is _MISSING:
        return None if days else _missing_text(reader, query)
    if form is _STILL_THERE:
        return None if days else _left_text(reader, query)
    if days or form not in (_HOW_LONG, _HOW_MUCH, _SHOE):
        return None
    return _shoe_text(reader, query) if form is _SHOE else _stock_text(reader, rest, query, counted=form is _HOW_MUCH)


def has_not_found(reply: str) -> bool:
    """Is this answer only that there is nothing by the name of the question?"""
    texts = (NOTHING_ABOUT_TEXT, NOTHING_AHEAD_TEXT, NO_OPEN_STEP_TEXT, NOTHING_OF_IT_TEXT)
    first = reply.partition("\n")[0]  # below it may stand how far the calendar goes
    return any(first.startswith(head) and first.endswith(end) for head, end in (one.split("{name}") for one in texts))


def claim(
    conn: sqlite3.Connection,
    member_id: int,
    text: str,
    now: int,
    engine: Engine | None,
    send_now: Callable[[str], object] | None,
) -> str | None:
    """The answer to a whole message this file knows by itself. None: not ours."""
    asked = text.strip()
    if len(asked) > MOST_CHARS or len(asked.splitlines()) != 1:
        return None
    asked = " ".join(asked.split()).rstrip(" ?!")
    if (hello := _HELLO.match(asked)) is not None:
        asked = asked[hello.end() :]
    asked = re.sub(r", (?=de[nm] |\d)", " ", asked)  # "am Samstag, den 13.11."
    asked = re.sub(r"(?<=[^\W\d])\.\Z", "", asked)
    if (both := _WHEN_AND.fullmatch(asked)) is not None:
        first = both["when"]
        if _TWO_QUESTIONS.search(first) or _ORDER.search(first) or _WHEN.fullmatch(first) is None:
            return None
        return _when_and_ready(_Reader(conn, member_id, now), text, first)
    if _TWO_QUESTIONS.search(asked) or _ORDER.search(asked) or not any(form.fullmatch(asked) for form in _FORMS):
        return None
    if brain.by_code(text, datetime.fromtimestamp(now, TZ)) != brain.NoReminder():
        return None
    return _answer(_Reader(conn, member_id, now), asked)
