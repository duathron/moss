"""Questions about what moss has stored (part W6-3): a day, a period, when something is, who does it, how long a stock
lasts, and what there is about a person or a thing.

- Only the whole message in one of these forms is a question for this file. Everything else goes on as if this file did
  not exist, also a question with a second one in it.
- It only reads, asks nothing back and ends no talk. Nothing goes to Claude, also if nothing was found.
- Everything is read as the parent who asks, and every number is counted from that. So an answer is letter by letter the
  same as if what is private to the other parent did not exist.
- moss knows only what was entered: "bei mir steht nichts", never that somebody is free.
- Who has finished a step is not known here, and for a finished one its owner is not named either.
"""

import re
import sqlite3
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Final

from moss import agenda, brain, briefing, chat_facts, chat_known, chat_plans, keep, memory, parse, store
from moss.brain import Engine
from moss.chat_plans import day_words
from moss.cli_text import quote
from moss.memory import Entry, Fact, Plan, Step, Stock
from moss.scheduler import TZ

MOST_CHARS: Final = 120
MOST_LINES: Final = 15  # then "und 3 weitere"
MOST_HITS: Final = 5  # for "Wann ...?" and "Wer ...?"

NOTHING_ON_TEXT: Final = "Am {day} steht bei mir nichts."
NOTHING_IN_TEXT: Final = "Von {first} bis {last} steht bei mir nichts."
NOTHING_ABOUT_TEXT: Final = "Zu {name} steht bei mir nichts."
NOTHING_AHEAD_TEXT: Final = "Zu {name} steht bei mir nichts an."
NO_OPEN_STEP_TEXT: Final = "Zu {name} steht bei mir kein offener Schritt."
SIMILAR_TEXT: Final = "Ähnlich klingt:"
NO_MORE_TEXT: Final = "Mehr steht nicht bei mir."
MORE_TEXT: Final = "und {n} weitere"
NO_CALENDAR_TEXT: Final = "Einen Kalender lese ich noch nicht."
CALENDAR_DAYS_TEXT: Final = "Meinen Kalenderstand habe ich nur von {first} bis {last}."
NOBODY_TEXT: Final = "niemand hat es übernommen"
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
        return [today + timedelta(days=7)]
    return [today, today + timedelta(days=7)]  # "am Freitag" on a Friday: both, moss does not ask back


def _periods(words: str, now: int, is_past: bool) -> list[Days]:
    """The days these words name, else none. Every answer names its days, so a parent sees which were meant."""
    today = datetime.fromtimestamp(now, TZ).date()
    text = " ".join(words.casefold().replace(",", " ").split()).removeprefix("für ").rstrip(".")
    if text in _SHORT_DAYS:  # "Was ist so?" is no Sunday, "am So" is one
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
    passed is not over.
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
    note: str | None = None

    def place(self, first: date, last: date) -> date | None:
        """The day of these under which it stands."""
        if self.first <= last and self.last >= first:
            return max(self.first, first)
        return self.also if self.also is not None and first <= self.also <= last else None

    def is_over(self, today: date) -> bool:
        return self.last < today and not self.is_current


class _Reader:
    """Everything one parent may see, at one time. It writes nothing."""

    def __init__(self, conn: sqlite3.Connection, member_id: int, now: int) -> None:
        self.conn, self.me, self.now = conn, member_id, now
        self.today = datetime.fromtimestamp(now, TZ).date()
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
        return "ohne Kind" if about is None else quote(memory.label(about.content))

    def appointments(self, first: date, last: date) -> Iterator[_Thing]:
        for one in briefing.appointments(self.conn, self.me, first, last):
            yield _Thing(quote(one.title), one.day, one.end, one.title, at=one.at)

    def reminders(self) -> Iterator[_Thing]:
        """Only this parent's own. `später` makes copies: one for each text and day."""
        found = {}
        for one in memory.own_reminders(self.conn, self.me):
            due = datetime.fromtimestamp(min(one.due_at, agenda.LATEST), TZ)
            found[one.text, due.date()] = due
        for (text, day), due in found.items():
            yield _Thing(f"Erinnerung {quote(text)}", day, day, text, at=due.time())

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
            missing = sum(day not in who for day in workdays)
            if len(days) == 1:
                extra = "noch niemand eingetragen" if missing else f"da ist {quote(who[days[0]])}"
            else:
                on = "an 1 Tag" if missing == 1 else f"an {missing} Tagen"
                extra = f"{on} noch niemand eingetragen" if missing else ""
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

    def plans(self, *, proposed: bool) -> Iterator[_Thing]:
        heads = [e for status in ("active", "done") for e in memory.entries(self.conn, self.me, "plan", status)]
        if proposed:
            waiting = memory.entries(self.conn, self.me, "plan", "proposed")
            heads += [e for e in waiting if memory.is_open(e, self.now)]
        for head in heads:
            plan = head.content
            if not isinstance(plan, Plan):
                continue
            label, last, also, extra = f"Vorhaben {head.id} {quote(plan.title)}", memory.last_day(plan), None, []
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
                label,
                plan.target_on,
                last,
                plan.title,
                beside,
                extra=", ".join(extra),
                also=also,
                is_plan=True,
                note=plan.note,
            )

    def steps(self) -> Iterator[_Thing]:
        histories: dict[int, dict[int, date]] = {}
        offers = keep.offers(self.conn, self.me, self.today)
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
            of = self._child(plan) if plan.kind == "checkup" else quote(plan.title)
            offer = offers.get(step.id)
            yield _Thing(
                f"{step.id} {quote(step.text)} ({of})",
                step.due_on,
                step.due_on,
                step.text,
                f"{plan.title} {self._names_of(plan.about)}",
                extra=self._open(step, offer) if is_open else self._done(done_on),
                also=self.today if is_open and step.due_on < self.today else done_on,
                is_step=True,
                is_current=is_open,
            )

    def _done(self, day: date | None) -> str:
        return UNKNOWN_DAY_TEXT if day is None else f"erledigt am {self.day(day)}"

    def _open(self, step: Step, offer: keep.Offered | None) -> str:
        since = f" seit {self.day(step.due_on)}" if step.due_on < self.today else ""
        who = chat_plans._owner(step, self.me, self.first_names) or f", {NOBODY_TEXT}"
        if offer is not None:
            to = briefing._name(self.conn, self.me, offer.to).replace("der andere", "dem anderen")
            who += f", {'dir' if offer.to == self.me else to} angeboten"
        return f"offen{since}{who}"

    def orders(self) -> Iterator[_Thing]:
        for item in agenda.stocks(self.conn, self.me, self.today):
            on = max(item.on or self.today, self.today)
            yield _Thing(f"{quote(item.text)} bestellen", on, on, item.text)

    def on_days(self, first: date, last: date) -> list[_Thing]:
        """Everything that is told for these days."""
        return [
            *self.appointments(first, last),
            *self.reminders(),
            *self.absences(first, last),
            *self.closures(first, last),
            *self.rhythms(first, last),
            *self.birthdays(first, last),
            *self.plans(proposed=False),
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
            *self.plans(proposed=True),
            *self.steps(),
        ]

    # ---- the calendar ----

    def calendar(self, days: Days | None = None) -> list[str]:
        """What is to be said about the calendars this parent sees. `days`: those the answer is about."""
        state = briefing.calendar_state(self.conn, self.me)
        unread = briefing.calendar_text(self.conn, self.me, datetime.fromtimestamp(self.now, TZ))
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
    dran los dieses jahr soweit""".split()
)
_LEADS: Final = re.compile(
    r"(?:(?:de[rnms]|die|das|eine?[rnms]?|(?:un[sf]e?re?|mein|dein|eure?|euer)[rnms]?|denn|eigentlich|wieder|noch|bei|beim"
    r"|mit|für|zu[rm]?|n(?:ä|ae)chste[rnms]?|letzte[rnms]?)\s+)+",
    re.IGNORECASE,
)


@dataclass(frozen=True, repr=False)
class _Query:
    """`shown`: the words as typed, for the answer. `words`: for each word that counts what it may be called; of a
    person or an animal all names. `names`: which of them are such names."""

    shown: str
    words: tuple[frozenset[str], ...]
    names: frozenset[int]


def _query(typed: str, reader: _Reader) -> _Query | None:
    """None if nothing is left that could be looked for."""
    shown = _LEADS.sub("", typed.strip(), count=1).strip()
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
    return _Query(quote(shown), tuple(words), frozenset(names)) if words and shown else None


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


# ---- the answers -------------------------------------------------------------------------------------------------


def _cut(lines: Sequence[str], most: int = MOST_LINES) -> list[str]:
    more = len(lines) - most
    return [*lines[:most], *([MORE_TEXT.format(n=more)] if more > 0 else [])]


def _by_time(thing: _Thing) -> tuple[time, str]:
    return thing.at or time.max, thing.label


def _on_day(reader: _Reader, thing: _Thing, day: date) -> str:
    """As it stands behind this day."""
    text = f"{thing.at:%H:%M} {thing.label}" if thing.at is not None and thing.first == day else thing.label
    if thing.first < day <= thing.last:
        text += f", seit {reader.day(thing.first)}"
    if thing.last > day:
        text += f", bis {reader.day(thing.last)}"
    return text + (f", {thing.extra}" if thing.extra else "")


def _days_text(reader: _Reader, days: Days, query: _Query | None) -> str:
    """Appointments and the like in the line of their day, every step in a line of its own."""
    first, last = days
    placed: dict[date, list[_Thing]] = {}
    for thing in reader.on_days(first, last):
        day = thing.place(first, last)
        if day is not None and (query is None or _is_about(query, thing.about, thing.beside)):
            placed.setdefault(day, []).append(thing)
    lines: list[tuple[int, str]] = []  # how many things, and the line
    for day in sorted(placed):
        titles = {one.about for one in placed[day] if not one.is_step and not one.is_plan}
        placed[day] = [one for one in placed[day] if not (one.is_plan and one.about in titles)]  # not twice in a line
        beside = [_on_day(reader, one, day) for one in sorted(placed[day], key=_by_time) if not one.is_step]
        steps = [_on_day(reader, one, one.first) for one in placed[day] if one.is_step]
        rows = (
            [(len(beside), " · ".join(beside)), *((1, step) for step in steps)]
            if beside
            else [(1, step) for step in steps]
        )
        lines += [(rows[0][0], f"{reader.day(day)}: {rows[0][1]}"), *rows[1:]]
    if not lines:
        text = (
            NOTHING_ON_TEXT.format(day=reader.day(first))
            if first == last
            else NOTHING_IN_TEXT.format(first=reader.day(first), last=reader.day(last))
        )
        said = [text if query is None else text.replace("bei mir", f"bei mir zu {query.shown}")]
    else:
        head = [] if first == last else [f"{reader.day(first)} bis {reader.day(last)}:"]
        most = MOST_LINES - len(head)
        more = sum(n for n, _ in lines[most:])
        said = [*head, *(text for _, text in lines[:most]), MORE_TEXT.format(n=more) if more else NO_MORE_TEXT]
    return "\n".join([*said, *reader.calendar(days)])


def _dated(reader: _Reader, thing: _Thing, *, note: bool = False) -> str:
    """With its day, for an answer that is not about one day."""
    today = reader.today
    if thing.is_step:
        until = f"bis {reader.day(thing.first)}, " if thing.is_current and thing.first >= today else ""
        return f"{thing.label}, {until}{thing.extra}"
    near = {0: "heute, ", 1: "morgen, "}.get((thing.first - today).days, "")
    text = f"{near}{'zuletzt ' if thing.is_over(today) else ''}{reader.day(thing.first)}"
    if thing.last != thing.first:
        text += f" bis {reader.day(thing.last)}"
    if thing.at is not None:
        text += f", {thing.at:%H:%M} Uhr"
    if thing.extra:
        text += f", {thing.extra}"
    if note and thing.note:
        text += f", Notiz: {quote(thing.note)}"
    return f"{thing.label[0].upper()}{thing.label[1:]}: {text}"


def _one_each(things: Iterable[_Thing], today: date, *, is_past: bool = False) -> tuple[list[_Thing], list[_Thing]]:
    """Of everything called the same the next time, or else the last one. What is ahead first, then what is over.

    `is_past`: the other way round, somebody asked when it was."""
    groups: dict[tuple[str, bool], list[_Thing]] = {}
    for thing in things:
        groups.setdefault((thing.label, thing.is_step), []).append(thing)
    ahead, over = [], []
    for group in groups.values():
        coming = [one for one in group if not one.is_over(today)]
        gone = [one for one in group if one.is_over(today)]
        if coming and not (is_past and gone):
            ahead.append(min(coming, key=lambda one: one.first))
        else:
            over.append(max(gone, key=lambda one: one.first))
    ahead.sort(key=lambda one: (one.first, _by_time(one)))
    over.sort(key=lambda one: one.first, reverse=True)
    return ahead, over


def _similar_text(reader: _Reader, nothing: str, things: Sequence[_Thing], *, is_past: bool = False) -> str | None:
    if not things:
        return None
    ahead, over = _one_each(things, reader.today, is_past=is_past)
    lines = [_dated(reader, one) for one in ((*over, *ahead) if is_past else (*ahead, *over))]
    return "\n".join([f"{nothing} {SIMILAR_TEXT}", *_cut(lines, MOST_HITS)])


def _is_several(typed: str) -> bool:
    return re.search(r"\s(?:und|oder)\s", typed, re.IGNORECASE) is not None


def _nothing(
    reader: _Reader, typed: str, query: _Query, things: Sequence[_Thing], text: str, *, is_past: bool = False
) -> str | None:
    """None for "Turnen und Schwimmen": moss has looked for one thing with that name, and nobody meant that."""
    if _is_several(typed):
        return None
    nothing = text.format(name=query.shown)
    similar = _similar_text(reader, nothing, _similar(query, things), is_past=is_past)
    return similar or "\n".join([nothing, *reader.calendar()])


def _when_text(reader: _Reader, typed: str, is_past: bool) -> str | None:
    query = _query(typed, reader)
    if query is None:
        return None
    things = reader.always()
    found = [one for one in things if _is_about(query, one.about, one.beside, itself=True)]
    ahead, over = _one_each(found, reader.today, is_past=is_past)
    hits = (over or ahead) if is_past else (ahead or over)
    hits = [one for one in hits if not one.is_step] or hits  # "Laterne basteln" is not when the feast is
    if not hits:
        return _nothing(reader, typed, query, things, NOTHING_ABOUT_TEXT, is_past=is_past)
    unread = briefing.calendar_text(reader.conn, reader.me, datetime.fromtimestamp(reader.now, TZ))
    return "\n".join([*_cut([_dated(reader, one) for one in hits], MOST_HITS), *([unread] if unread else [])])


def _who_text(reader: _Reader, typed: str) -> str | None:
    query = _query(typed, reader)
    if query is None:
        return None
    steps = list(reader.steps())
    found = [one for one in steps if _is_about(query, one.about, one.beside, itself=True)]
    still = sorted((one for one in found if one.is_current), key=lambda one: one.first)
    done = sorted((one for one in found if not one.is_current), key=lambda one: one.first, reverse=True)
    if still or done:
        return "\n".join(_cut([_dated(reader, one) for one in still or done], MOST_HITS))
    if _is_several(typed):
        return None
    nothing = NO_OPEN_STEP_TEXT.format(name=query.shown)
    return _similar_text(reader, nothing, [one for one in _similar(query, steps) if one.is_current]) or nothing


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
                f" Rechnerisch sind noch etwa {chat_facts._shown_number(max(0, stock.amount - gone))} da, "
                f"gezählt am {reader.day(stock.counted_on)}: {chat_facts._shown_number(stock.amount)}."
            )
        lines.append(line)
    return lines


def _stock_text(reader: _Reader, typed: str, *, counted: bool) -> str | None:
    query = _query(typed, reader)
    if query is None:
        return None
    lines = _stock_lines(reader, query, counted=counted)
    if not lines and _is_several(typed):
        return None
    return "\n".join(_cut(lines) or [NOTHING_ABOUT_TEXT.format(name=query.shown)])


def _shoe_text(reader: _Reader, typed: str) -> str | None:
    query = _query(typed, reader)
    if query is None:
        return None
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
    hits += [one for one in keep.thoughts(reader.conn, reader.me) if _is_about(query, one.text)]
    return [chat_known._line(reader.conn, reader.me, hit, reader.now) for hit in hits]


def _about_text(reader: _Reader, typed: str, *, ahead_only: bool) -> str | None:
    query = _query(typed, reader)
    if query is None:
        return None
    things = reader.always()
    found = [one for one in things if _is_about(query, one.about, one.beside)]
    ahead, over = _one_each(found, reader.today)
    lines = [_dated(reader, one, note=True) for one in ahead]
    if not ahead_only:
        lines += _stock_lines(reader, query, counted=False) + _told(reader, query)
        lines += [_dated(reader, one, note=True) for one in over]
    if not lines:
        text = NOTHING_AHEAD_TEXT if ahead_only else NOTHING_ABOUT_TEXT
        return _nothing(reader, typed, query, things, text)
    unread = briefing.calendar_text(reader.conn, reader.me, datetime.fromtimestamp(reader.now, TZ))
    return "\n".join([*_cut(lines), *([unread] if unread else [])])


# ---- the questions -----------------------------------------------------------------------------------------------

_HELLO: Final = re.compile(r"(?:(?:hallo|hey|hi|moss|und)\b[\s,!]*)+", re.IGNORECASE)
_FILL: Final = r"(?:(?: (?:denn|eigentlich|alles|so|noch|an|bitte|wieder))*)"  # behind the verb
_END: Final = r"(?:(?: (?:denn|eigentlich|alles|(?<!am )so|noch|los|vor|an|bitte|wieder|moss))*)"
_WAS: Final = r"war|waren|stand|standen|hatten wir|hatte ich"
_TWO_QUESTIONS: Final = re.compile(
    r"[?;:!\n,]|(?:\b(?:und|oder)|\.)\s+(?:was|wann|wer|wen|wem|wie|wo|wohin|warum|welche\w*|kannst|soll\w*|muss|müssen|ist"
    r"|haben|hat|erinner\w*)\b",
    re.IGNORECASE,
)


def _form(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern, re.IGNORECASE)


_WITH: Final = _form(rf"was (?:ist|war) mit (?P<x>.+?){_END}")
_AT: Final = _form(rf"was (?:ist|steht)(?: denn| alles)* (?:bei|für) (?P<x>.+?)(?P<ahead> an)?{_END}")
_DAY: Final = _form(
    rf"(?:was|welche termine) (?:(?P<was>{_WAS})|ist|sind|steht|stehen|kommt|liegt|haben wir|habe? ich)"
    rf"{_FILL} (?P<x>.+?){_END}"
)
_WHEN: Final = _form(
    r"wann (?:(?P<was>war|waren|hatte|hatten)|ist|sind|kommt|kommen|hat|haben|habe?)(?: wir| ich)? (?P<x>.+)"
)
_WHO: Final = _form(r"wer (?:macht|übernimmt|uebernimmt)(?: denn| eigentlich)? (?P<x>.+)")
_HOW_LONG: Final = _form(rf"wie lange (?:reicht|reichen) (?P<x>.+?){_END}")
_HOW_MUCH: Final = _form(rf"wie ?viele? (?P<x>.+?) haben wir{_END}")
_SHOE: Final = _form(rf"welche {chat_facts._SHOE_WORD} hat (?P<x>.+?){_END}")


def _answer(reader: _Reader, text: str) -> str | None:
    if (m := _WITH.fullmatch(text)) is not None:
        return _in_days(reader, m["x"], None, False) or _about_text(reader, m["x"], ahead_only=False)
    if (m := _AT.fullmatch(text)) is not None and not _periods(m["x"], reader.now, False):
        return _split(reader, m["x"]) or _about_text(reader, m["x"], ahead_only=bool(m["ahead"]))
    if (m := _DAY.fullmatch(text)) is not None:
        return _in_days(reader, m["x"], None, m["was"] is not None)
    if (m := _WHEN.fullmatch(text)) is not None:
        is_past = m["was"] is not None or re.search(r"\b(?:zuletzt|letzte[rnms]?)\b", m["x"], re.IGNORECASE)
        return _when_text(reader, m["x"], bool(is_past))
    if (m := _WHO.fullmatch(text)) is not None:
        return _who_text(reader, m["x"])
    for form, answer in _OTHERS:
        if (m := form.fullmatch(text)) is not None:
            return answer(reader, m["x"])
    return None


_OTHERS: Final[tuple[tuple[re.Pattern[str], Callable[[_Reader, str], str | None]], ...]] = (
    (_HOW_LONG, lambda reader, x: _stock_text(reader, x, counted=False)),
    (_HOW_MUCH, lambda reader, x: _stock_text(reader, x, counted=True)),
    (_SHOE, _shoe_text),
)


_FORMS: Final = (_WITH, _AT, _DAY, _WHEN, _WHO, *(form for form, _ in _OTHERS))


def _in_days(reader: _Reader, words: str, query: _Query | None, is_past: bool) -> str | None:
    days = _periods(words, reader.now, is_past)
    return "\n".join(_days_text(reader, one, query) for one in days) or None


def _split(reader: _Reader, typed: str) -> str | None:
    """ "Mika am Samstag": the days stand behind the name."""
    words = typed.split()
    for n in range(1, len(words)):
        query = _query(" ".join(words[:n]), reader)
        if query is not None and (said := _in_days(reader, " ".join(words[n:]), query, False)) is not None:
            return said
    return None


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
    if _TWO_QUESTIONS.search(asked) or not any(form.fullmatch(asked) for form in _FORMS):
        return None
    if brain.by_code(text, datetime.fromtimestamp(now, TZ)) != brain.NoReminder():
        return None
    return _answer(_Reader(conn, member_id, now), asked)
