"""The texts of the briefings and of the messages moss sends by itself (part V10). Only words: `scheduler` knows when,
`agenda` knows what, `notify` sends.

- Every text is written for one person, from the list of this person: also a number, a heading or an "und 3 weitere"
  must not tell the other parent that something private exists.
- In a list under a heading an appointment stands plain, in a sentence in „…“. What comes out of a letter, and
  everything that could be read as a word of moss or as one of its numbers, has the marks everywhere, see
  `chat_plans.sounds_like_moss`. The number of a thing stands behind it, in brackets.
- A line names who does a step. If it names nobody, nobody does it, and `ASK_WHO_TAKES` asks for all of them at once.
- A morning and a week are one message each, of about `GOAL` and `WEEK_GOAL` characters, and `daily_text` and
  `weekly_text` alone decide what stands in them and in which order. What they leave out is counted, with the command
  that shows it: nothing is cut silently. The one line for the steps nobody has taken comes in the morning only when
  its number is another one than last time (`knows`), and on every Sunday.
- Beyond `MOST` characters more goes, step by step. Only appointments, what is about health and `LEAST_OVER` deadlines
  of a block can then still make it longer.
"""

import sqlite3
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta
from typing import Final, Literal
from zlib import crc32

from moss import agenda, chat_facts, chat_plans, keep, memory, parse, store, structure
from moss.agenda import Item
from moss.cli_text import quote
from moss.memory import Fact, Plan, Rhythm, Stock
from moss.scheduler import LATE_AFTER_SECONDS, TZ
from moss.structure import below, numbered
from moss.thinking import Connection, Leftover

GOAL: Final = 1500  # characters of a morning. A deadline goes beyond it, a suggestion does not
WEEK_GOAL: Final = 1750  # the same for the week
MOST_ALONE: Final = 2  # so many sentences of a morning without anything else have no heading
LEAST: Final = 1  # suggestions of moss that a block keeps, however long the week is
LEAST_FIXED: Final = 8  # the same for deadlines
MOST: Final = 2500  # characters of either, unless very much is coming up
LEAST_OVER: Final = 3  # deadlines that a block keeps beyond that
MOST_NAMED: Final = 3  # proposals that cannot wait for a week are named up to here, whatever a parent has set
_LONG_STEP: Final = 50  # characters of a step in a briefing, of the title behind it, and of a proposal
_LONG_TITLE: Final = 30
_LONG_PROPOSAL: Final = 50
MAX_CONNECTIONS: Final = 3
_STILL_OPEN: Final = "Noch offen"
_OVERDUE: Final = "Überfällig"
_DUE: Final = "Heute dran"
NEEDS: Final = "Das braucht euch noch"  # the part for everything that waits for an answer
MOST_FREE: Final = 6  # steps in the one question who does them. A single one more is named too
MORE_FREE_TEXT: Final = "Auch frei: {n} weitere, alle zeigt: Was ist offen?"
NEWS: Final = "Gut zu wissen"
NO_DATE_TEXT: Final = "Kein Termin und kein Schritt steht an."  # if a proposal waits
RUNS: Final = "Läuft schon"  # what takes several days and began before this week
LATER: Final = "Für später, denkt bitte selbst daran, vorbereitet ist nichts"
MOST_WAYS: Final = 3  # examples of what a parent can write, in the one hint
MAX_TITLES: Final = 5  # in a line that names only titles
HEALTH_DAYS: Final = 14
SOON_DAYS: Final = 14  # the same for one without a plan, all others are named on another morning
_IN_WEEKS: Final = "Was steht in den nächsten {n} Wochen an?"
STOCK_QUESTION: Final = "Was weißt du über Vorräte?"
MORE_CONNECTIONS_TEXT: Final = "und {n} weitere, dazu mehr in einem der nächsten Morgenbriefings"
CONNECTIONS_TEXT: Final = "Was diese Woche zusammenhängt"
UNREAD_SECONDS: Final = 24 * 3600  # that long a calendar may stay unread before the parents are told
_EVENING_FROM: Final = time(17, 0)  # from here on a rhythm is "heute Abend"
_HINT_ROOM: Final = 80  # for the line about what was cut

# Why the ideas of this week are missing. "incomplete": a restart, no time left, or single calls that failed.
Gap = Literal["off", "down", "quota", "incomplete"]
GAP_TEXTS: Final[dict[Gap, str]] = {
    "off": "Neue Ideen fehlen, Claude ist nicht eingeschaltet.",
    "down": "Neue Ideen fehlen diesmal, Claude war nicht erreichbar.",
    "quota": "Neue Ideen fehlen diesmal, das Kontingent für Claude ist aufgebraucht.",
    "incomplete": "Ich konnte diese Woche nicht alles durchdenken. "
    "Schaut für die nächsten Wochen bitte selbst in den Kalender.",
}
FAILED_TEXT: Final = (
    "Dein Briefing klappt heute nicht, ein Eintrag lässt sich nicht lesen. "
    "Erinnerungen mit Uhrzeit kommen trotzdem. Schau heute bitte selbst in den Kalender."
)
# that question shows more than these, so the line says which ones it counts
COUNTED_TEXTS: Final = (
    "1 älteren Schritt hat noch niemand übernommen, ein Vorschlag von mir. Alles Offene zeigt: Was ist offen?",
    "{n} ältere Schritte hat noch niemand übernommen, alles Vorschläge von mir. Alles Offene zeigt: Was ist offen?",
)
SOON_TEXTS: Final = (
    "Für {title}, {day}, ist 1 älterer Schritt noch nicht übernommen, ansehen: zeig {plan}",
    "Für {title}, {day}, sind {n} ältere Schritte noch nicht übernommen, ansehen: zeig {plan}",
)
NOBODY_TEXT: Final = "macht noch niemand"
MOST_SOON: Final = 3  # plans with such a line, the steps of all others stay in the number of `COUNTED_TEXTS`
USEFUL_TEXT: Final = "War letzte Woche etwas Nützliches von mir dabei? Sag: nützlich oder nichts dabei."


@dataclass(frozen=True, repr=False)
class Appointment:
    day: date
    title: str
    at: time | None = None
    last_day: date | None = None  # only if it is another one

    @property
    def end(self) -> date:
        return self.last_day or self.day

    @property
    def number(self) -> int:
        """For the marker that it was told. Of the title only one of 256 numbers: the marker must not give it away."""
        return int(f"{self.day:%Y%m%d}{self.end:%Y%m%d}{crc32(self.title.encode()) % 256:03}")


@dataclass(frozen=True, repr=False)
class Line:
    """`number`: of the thing it is about, for `Part.sent`. `under`: the heading it stands under, if its part has none
    for all of its lines."""

    text: str
    number: int | None = None
    under: str = ""


@dataclass(frozen=True, repr=False)
class Part:
    """One new block of a briefing (part W6-0). Titles in it are quoted already. `asks`: it wants an answer, so it
    stands under `NEEDS` if it has no heading of its own.

    `sends`: a daily briefing goes out for this alone. `sent` gets the numbers of the lines that were shown, once they
    are out, in the transaction that notes the briefing. A week can leave out the last lines, see `more.weekly`.
    `steps`: those it names. A daily briefing does not list them once more as overdue.
    """

    heading: str | None
    lines: tuple[Line, ...]
    closing: str | None = None
    sends: bool = False
    sent: Callable[[tuple[int, ...]], None] = lambda shown: None
    steps: frozenset[int] = frozenset()
    asks: bool = False


@dataclass(frozen=True, repr=False)
class Extra:
    """All new blocks of one briefing, ready to send."""

    blocks: tuple[Part, ...]
    sends: bool
    sent: Callable[[], None]
    steps: frozenset[int] = frozenset()  # see `Part.steps`
    last: Part | None = None  # the question of the first two weeks: it stands at the end of the briefing


@dataclass(frozen=True, repr=False)
class CalendarState:
    """The days that were read of every calendar this person sees, and when: of several the narrowest."""

    first: date
    last: date
    read_on: date


def calendar_state(conn: sqlite3.Connection, member_id: int) -> CalendarState | None:
    """None if this person sees no calendar that was read. Nothing tells that the other parent has one."""
    read = [
        (datetime.fromtimestamp(one.read_at, TZ).date(), one.ahead)
        for one in store.calendars(conn)
        if one.member_id in (None, member_id) and one.read_at is not None
    ]
    if not read:
        return None
    days = [day for day, _ in read]
    return CalendarState(max(days) - store.CALENDAR_BACK, min(day + ahead for day, ahead in read), min(days))


def _appointment(row: store.AppointmentRow) -> Appointment:
    day, last_day, at, title = row
    return Appointment(
        date.fromisoformat(day),
        title,
        None if at is None else time.fromisoformat(at),
        None if last_day is None else date.fromisoformat(last_day),
    )


def appointments(conn: sqlite3.Connection, member_id: int, first: date, last: date) -> tuple[Appointment, ...]:
    """What the calendars have for this person in these days, also what began before them and still runs."""
    return tuple(map(_appointment, store.appointments(conn, member_id, first.isoformat(), last.isoformat())))


def shared_appointments(conn: sqlite3.Connection, first: date, last: date) -> tuple[Appointment, ...]:
    """The same, but only what both parents know of: see `store.shared_appointments`."""
    return tuple(map(_appointment, store.shared_appointments(conn, first.isoformat(), last.isoformat())))


def calendar_text(conn: sqlite3.Connection, member_id: int, now: datetime) -> str:
    """One sentence while a calendar this person may see cannot be read, else "". Without it silence would look like a
    day without appointments. A refused login is told at once, everything else after a day."""
    seen = [one for one in store.calendars(conn) if one.member_id in (None, member_id)]
    late = [
        one
        for one in seen
        if one.problem == "login" or one.read_at is None or now.timestamp() - one.read_at > UNREAD_SECONDS
    ]
    if not late:
        return ""
    read = [one.read_at for one in late if one.read_at is not None]
    since = (
        f"seit {chat_plans.day_words(datetime.fromtimestamp(min(read), TZ).date(), now.date())} nicht"
        if read
        else "noch nicht"
    )
    text = f"Den Kalender konnte ich {since} lesen, Termine können fehlen. Schau bitte selbst hinein."
    if any(one.problem == "login" for one in late):
        text += " Google verlangt eine neue Anmeldung am moss-Gerät."
    return text


# ---- words -------------------------------------------------------------------------------------------------------


def _loses_something(left_out: str) -> bool:
    """Is there a day, a time or an amount in these words?"""
    words = [word.strip(".,;:()!?") for word in left_out.split()]
    return any(
        any(char.isdigit() for char in word) or parse.holds_time(word) or word.casefold() in parse._NUMBER_OF
        for word in words
    )


def _short(text: str, most: int, *, whole_if_it_counts: bool = False) -> str:
    """Cut behind a whole word, and with "…" at its end. `whole_if_it_counts`: not if a day, a time or an amount would
    be gone."""
    if len(text) <= most:
        return text
    kept = text[:most].rpartition(" ")[0].rstrip(" ,;:.(") or text[: most - 1]
    return text if whole_if_it_counts and _loses_something(text[len(kept) :]) else f"{kept}…"


def _plain(text: str) -> str:
    """In a list: an appointment, or the name of a stock or of a rhythm."""
    return chat_plans.unmarked(text)


def _told_apart(titles: Mapping[int, str], most: int) -> dict[int, str]:
    """The titles of plans by their numbers, cut. Two that would look the same are not cut, and if that does not help,
    their numbers stand behind them."""
    short = {number: _short(title, most) for number, title in titles.items()}
    whole = {number: titles[number] if [*short.values()].count(one) > 1 else one for number, one in short.items()}
    return {
        number: one + (f", Plan {number}" if [*whole.values()].count(one) > 1 else "") for number, one in whole.items()
    }


def _name(conn: sqlite3.Connection, member_id: int, other: int | None) -> str:
    number = None if other is None else store.person_of(conn, other)
    found = None if number is None else memory.entry(conn, member_id, number)
    if found is None or not isinstance(found.content, Fact):
        return "der andere Elternteil"
    return found.content.name.split()[0]


def _who(conn: sqlite3.Connection, member_id: int, item: Item, today: date) -> str:
    """Whose step it is, and for a journey whom it is offered to. Until a yes it stays with the first."""
    if item.owner != "member":
        return "ihr beide" if item.owner == "both" else NOBODY_TEXT
    who = "du" if item.member_id == member_id else _name(conn, member_id, item.member_id)
    offer = keep.offers(conn, member_id, today).get(item.number)
    if offer is None:
        return who
    to = "dir" if offer.to == member_id else _name(conn, member_id, offer.to)
    return f"{who}, {to.replace('der andere', 'dem anderen')} angeboten"


def _child(conn: sqlite3.Connection, member_id: int, item: Item) -> str:
    found = None if item.child is None else memory.entry(conn, member_id, item.child)
    return "ohne Kind" if found is None else _plain(memory.label(found.content))


def _doer(conn: sqlite3.Connection, member_id: int, item: Item, today: date) -> str:
    """Behind a step, with a comma before it. Nothing if nobody does it."""
    return "" if item.owner == "open" else f", {_who(conn, member_id, item, today)}"


def _whose(conn: sqlite3.Connection, member_id: int, item: Item, today: date) -> str:
    return _doer(conn, member_id, item, today) + chat_plans.wait_text(item.wait, today)


type Named = Callable[[str, Plan], str]  # `chat_plans.in_a_list` under a heading, else `chat_plans.in_a_sentence`


def _step(conn: sqlite3.Connection, member_id: int, item: Item, after: str = "", *, named: Named | None = None) -> str:
    """The text and what it belongs to: a check-up is named in its steps already, so there it is the child. Then
    `after`, and the number at the very end."""
    of = _child(conn, member_id, item) if item.checkup else _of_plan(conn, member_id, item, item.title or "", named)
    return numbered(f"{_of_plan(conn, member_id, item, item.text, named)}, {of}{after}", item.number)


def _of_plan(conn: sqlite3.Connection, member_id: int, item: Item, text: str, named: Named | None = None) -> str:
    """A step or the title of its plan. `named` None: as under a heading."""
    found = memory.find_step(conn, member_id, item.number)
    if found is None or not isinstance(found[0].content, Plan):
        return quote(text)
    return (named or chat_plans.in_a_list)(text, found[0].content)


def _since(conn: sqlite3.Connection, member_id: int, item: Item, today: date) -> str:
    """Since when a step waits. A check-up has a last day too, after which it is no longer possible."""
    text = f"seit {chat_plans.day_words(item.on or today, today)}"
    found = memory.find_step(conn, member_id, item.number) if item.checkup else None
    if found is not None and found[1].end_on is not None:
        text += f", spätestens am {found[1].end_on:%d.%m.%Y}"
    return text


def _stock(item: Item, today: date) -> str:
    """Others cut this at its last comma, or put a full stop behind it."""
    name = _plain(item.text)
    if item.ordered is not None:
        return f"{name} ist bestellt, seit {chat_plans.day_words(item.ordered, today)}"
    if item.used_up is not None:
        return f"{name} ist aufgebraucht, noch nicht bestellt"
    if item.days_left:
        left = f"reicht noch etwa {item.days_left} {'Tag' if item.days_left == 1 else 'Tage'}"
    else:
        left = "dürfte aufgebraucht sein"
    on = item.on or today
    return f"{name} {left}, " + (
        "heute bestellen" if on <= today else f"bestellen bis {chat_plans.day_words(on, today)}"
    )


def _stock_line(item: Item, today: date) -> str:
    said = _stock(item, today)
    if item.ordered is None:
        return said
    return f"{said.removesuffix('.')}. Ist es da? Schreib: {item.text} ist da"


def _own_first(items: Sequence[Item], member_id: int) -> int | None:
    """The step for an example: rather one of this person than one of the other parent."""
    steps = [i for i in items if i.kind == "step"]
    own = [i for i in steps if i.owner != "member" or i.member_id == member_id]
    return next((i.number for i in own or steps), None)


# ---- the day -----------------------------------------------------------------------------------------------------


def _rhythm_line(conn: sqlite3.Connection, member_id: int, item: Item, today: date) -> str:
    on = item.on or today
    days = (on - today).days
    found = memory.entry(conn, member_id, item.number)
    # only if its own message comes today: a rhythm that is told late has had its evening
    is_today = found is not None and isinstance(found.content, Rhythm) and found.content.lead_days == days
    if is_today and days <= 1 and item.at is not None and item.at >= _EVENING_FROM:
        when = "Heute Abend"
    else:
        when = {0: "Heute", 1: "Morgen"}.get(days, f"Am {chat_plans.day_words(on, today)}")
    return f"{when}: {_plain(item.text)}"


type Beside = Callable[[Appointment], str]  # what a parent has said of it, with its own blank before it, or ""
type Usually = Callable[[Item], str]  # ", meist Jonas", or "": only in the briefings, never in a text for Claude


def _clock(
    found: Appointment, today: date, beside: Beside = lambda found: "", *, title: Callable[[str], str] = quote
) -> str:
    """`title`: `_plain` in a list under a heading."""
    until = "" if found.last_day is None else f", bis {chat_plans.day_words(found.last_day, today)}"
    return ("" if found.at is None else f"{found.at:%H:%M} ") + title(found.title) + until + beside(found)


def _of_the_morning(found: Appointment, today: date, beside: Beside) -> str:
    """One that is told only after its first morning says since when it runs."""
    return _clock(found, today, beside, title=_plain) if found.day == today else _running(found, today, beside)


def _running(found: Appointment, today: date, beside: Beside) -> str:
    until = chat_plans.day_words(found.last_day or today, today)
    return f"{_plain(found.title)}, seit {chat_plans.day_words(found.day, today)}, bis {until}{beside(found)}"


def _by_time(found: Appointment) -> tuple[date, time]:
    return found.day, found.at or time.min


def _with_a_time_first(found: Appointment) -> tuple[date, bool, time]:
    return found.day, found.at is None, found.at or time.min


def _step_parts(heading: str, rows: Sequence[_Row], rest: str = "") -> list[structure.Part]:
    """The steps of a kind. A plan with several of them has a part of its own and is named in its heading. `rest`: the
    line about those that were left out."""
    count = Counter(row.plan for row in rows if row.plan is not None and row.title)
    single = [row.line() for row in rows if count[row.plan] < 2]
    parts = [structure.Part(heading, single)] if single else []
    for plan in dict.fromkeys(row.plan for row in rows if count[row.plan] > 1):
        same = [row for row in rows if row.plan == plan]
        title = next(row.title for row in same if row.title)
        parts.append(structure.Part(f"{heading}, {title}", [_without_title(row).line() for row in same]))
    if rest:
        last = parts.pop() if parts else structure.Part(heading, ())
        parts.append(replace(last, lines=(*last.lines, rest)))
    return parts


def who_lines(conn: sqlite3.Connection, member_id: int, free: Sequence[tuple[int, bool]]) -> list[str]:
    """One question for all steps that nobody does, with their numbers as they stand in the list above. `free`: the
    number, and whether its day is a deadline: of too many those come first."""
    if not free:
        return []
    named = sorted(free, key=lambda one: not one[1])[:MOST_FREE] if len(free) > MOST_FREE + 1 else free
    asked = chat_plans.who_takes(conn, member_id, [number for number, is_fixed in free if (number, is_fixed) in named])
    return [asked, *([MORE_FREE_TEXT.format(n=left)] if (left := len(free) - len(named)) else [])]


def _free(rows: Iterable[_Row]) -> list[tuple[int, bool]]:
    return [(row.number, row.is_fixed) for row in rows if row.is_free and row.number is not None]


def _sorted(extra: Sequence[Part]) -> tuple[list[structure.Part], list[str], list[str]]:
    """The new blocks: those with a heading, then the lines of `NEWS` and of `NEEDS`."""
    headed, news, needs = dict[str, list[str]](), list[str](), list[str]()
    for part in extra:
        loose = needs if part.asks else news
        for line in part.lines:
            under = line.under or part.heading or ""
            (headed.setdefault(under, []) if under else loose).append(line.text)
        if part.closing is not None:
            (headed[part.heading] if part.heading in headed else loose).append(part.closing)
    return [structure.Part(heading, lines) for heading, lines in headed.items()], news, needs


def _last_ones(last: Part | None) -> list[structure.Part | str]:
    """What stands below everything else: the question of the morning, and above it what the week has left for it."""
    if last is None:
        return []
    headed, news, needs = _sorted([last])
    return [*headed, *news, *needs]


def counted_text(n: int) -> str:
    """One line for the suggestions that nobody has taken and that were named on their day, or ""."""
    return COUNTED_TEXTS[n > 1].format(n=n) if n else ""


def _only_counted(
    conn: sqlite3.Connection, member_id: int, items: Sequence[Item], today: date
) -> tuple[list[Item], list[str], str]:
    """The items that are named, a line for each plan that is "soon", and the line for all other steps."""
    steps: dict[int, list[Item]] = {}
    plans = _plans(conn, member_id, [item for item in items if item.block == "soon"])
    for item in items:
        if item.block == "soon" and item.number in plans:
            steps.setdefault(plans[item.number][0], []).append(item)
    found = []
    for number, some in steps.items():
        at = memory.find_step(conn, member_id, some[0].number)
        if at is not None:
            found.append((at[1].target_on, number, at[1].target_fixed, plans[some[0].number][1], len(some)))
    lines, told = [], 0
    for on, number, is_fixed, title, n in sorted(found)[:MOST_SOON]:
        day = {0: "heute", 1: "morgen"}.get((on - today).days, chat_plans.day_words(on, today))
        day = day if is_fixed else f"etwa {day}"
        lines.append(SOON_TEXTS[n > 1].format(title=title, day=day, n=n, plan=number))
        told += n
    others = sum(item.block in ("counted", "soon") for item in items) - told
    return [item for item in items if item.block not in ("counted", "soon")], lines, counted_text(others)


def daily_text(
    conn: sqlite3.Connection,
    member_id: int,
    items: Sequence[Item],
    today: date,
    *,
    appointments: Sequence[Appointment] = (),
    unread: str = "",
    visits: str = "",
    extra: Sequence[Part] = (),
    last: Part | None = None,
    knows: bool = False,
    evening: Collection[int] = (),
    read_on: date | None = None,
    beside: Beside = lambda found: "",
    usually: Usually = lambda item: "",
) -> str:
    """The morning. The caller sends nothing if there is no item but "counted" ones, no appointment and nothing in
    `unread` or `visits`.

    `extra`: the new blocks (`more.daily`). The caller knows whether they are worth a message.
    `last`: a question that stands below everything else. One or two sentences alone are no list and have no heading.
    `knows`: this person has read already how many steps nobody has taken.
    `evening`: the steps moss asks about this evening. How to answer stands there, so not here too.
    `read_on`: the day of the last morning before this one. None: it was yesterday.
    What waits only since a day that moss has guessed is counted if the morning gets too long, and beyond `MOST` also
    what is due or overdue, down to `LEAST_OVER` of each.
    """
    items, soon, counted = _only_counted(conn, member_id, items, today)
    counted = "" if knows else counted
    headed, news, needs = _sorted(extra)
    if not items and not appointments and not soon:
        alone = [*filter(None, (unread, *news, *needs, counted, *_last_ones(last), visits))]
        if not headed and len(alone) <= MOST_ALONE and all(isinstance(one, str) for one in alone):
            return "Guten Morgen. " + "\n".join(map(str, alone))
    plans = _plans(conn, member_id, items)
    steps: list[tuple[str, Item, _Row]] = []
    for item in items:
        if item.block not in ("overdue", "today"):
            continue
        # a day that moss has guessed is no deadline
        word = _DUE if item.block == "today" else _OVERDUE if item.fixed else _STILL_OPEN
        since = f", {_since(conn, member_id, item, today)}" if item.block == "overdue" else ""
        after = f"{since}{_whose(conn, member_id, item, today)}{usually(item)}"
        steps.append((word, item, _step_row(conn, member_id, item, after, plans)))
    dates = [_of_the_morning(found, today, beside) for found in sorted(appointments, key=_with_a_time_first)]
    others, stock = [], []
    for item in items:
        if item.block == "rhythm":
            others.append(_rhythm_line(conn, member_id, item, today) + usually(item))
        elif item.block == "missed":
            others.append(f"Verpasst: {_plain(item.text)}, war am {chat_plans.day_words(item.on or today, today)}")
        elif item.block == "stock":
            stock.append(_stock_line(item, today) + usually(item))

    left = Counter[str]()

    def text() -> str:
        shown = [item for _, item, _ in steps]
        # an overdue step stands here every day, how to tick it off only the first time that this parent reads it
        before = read_on or today - timedelta(days=1)
        fresh = [item for item in shown if item.owner != "open" and (item.on is None or item.on >= before)]
        example = None if any(item.number in evening for item in shown) else _own_first(fresh, member_id)
        parts: list[structure.Part | str] = [*filter(None, (unread,)), structure.Part("Termine", dates)]
        # what is late first, but what is due today never stands below a list that is cut
        for word in (_DUE, _OVERDUE, _STILL_OPEN) if left else (_OVERDUE, _DUE, _STILL_OPEN):
            command = "Was ist überfällig?" if word == _OVERDUE else "Was ist offen?"
            rest = f"und {left[word]} weitere, alle zeigt: {command}" if left[word] else ""
            rows = [row for one, _, row in steps if one == word]
            parts += _step_parts(word, rows, rest) if rows or rest else []
        who = who_lines(conn, member_id, _free(row for _, _, row in steps))
        waits = [*who, *soon, *needs, *filter(None, (counted,))]
        parts += [
            *headed,
            structure.Part("Außerdem", others),
            structure.Part("Vorrat", stock),
            structure.Part(NEWS, news),
            structure.Part(NEEDS, waits),
            *_last_ones(last),
            visits,
        ]
        # a question at the very end has its own way to answer, and there is one hint only
        hint = f"Zum Beispiel: erledigt {example}" if example is not None and not (visits or last) else ""
        head = f"Guten Morgen. Heute ist {_long_day(today, today)}"
        return structure.message(head, filter(None, parts), hint)

    def leave_out(n: int) -> None:
        left[steps[n][0]] += 1
        del steps[n]

    while len(text()) > GOAL:
        guessed = [n for n, (word, _, _) in enumerate(steps) if word == _STILL_OPEN]
        if len(guessed) <= LEAST:
            break
        leave_out(guessed[-1])
    if len(text()) > MOST:
        steps = [(word, item, _without_title(row)) for word, item, row in steps]
    while len(text()) > MOST:
        word, count = max(Counter(word for word, _, _ in steps).items(), key=lambda one: one[1], default=("", 0))
        if count <= LEAST_OVER:
            break
        # a suggestion before a deadline, and of the same kind the last one
        leave_out(
            max((n for n, one in enumerate(steps) if one[0] == word), key=lambda n: (not steps[n][2].is_fixed, n))
        )
    return text()


# ---- a message of its own ----------------------------------------------------------------------------------------


def followup_text(conn: sqlite3.Connection, member_id: int, items: Sequence[Item], today: date) -> str:
    """All open steps in one message. The day in the example is never today: the chat would ask which one is meant."""
    to = "Montag" if today.isoweekday() == 5 else "Freitag"
    number = items[0].number
    named = None if len(items) > 1 else chat_plans.in_a_sentence
    plans = _plans(conn, member_id, items, named)
    lines = [
        _step_row(
            conn, member_id, item, chat_plans.wait_text(item.wait, today), plans, is_whole=True, named=named
        ).line()
        for item in items
    ]
    if len(lines) == 1:
        return f"Heute noch offen: {lines[0]}\nSchreib: erledigt {number}. Oder: verschiebe {number} auf {to}"
    how = f"Zum Beispiel: erledigt {number} oder verschiebe {number} auf {to}"
    return structure.message("Heute noch offen", [structure.Part("", lines)], how)


def rhythm_text(items: Sequence[Item], now: datetime) -> str:
    """A rhythm at its own time: nothing to answer. Several together have one line each."""
    today, lines = now.date(), []
    for item in items:
        on = item.on or today
        when = {0: "heute", 1: "morgen ist es so weit"}.get((on - today).days, f"am {chat_plans.day_words(on, today)}")
        planned = datetime.combine(today, item.at or now.time(), TZ)
        if now.timestamp() - planned.timestamp() > LATE_AFTER_SECONDS:
            when += f" (verspätet, geplant {planned:%H:%M})"
        lines.append(f"{_plain(item.text)}, {when}".removesuffix(".") + ".")
    return "\n".join(lines)


# ---- the week ----------------------------------------------------------------------------------------------------


def _long_day(day: date, today: date) -> str:
    """ "Montag, 08.03.", with its year if that is not clear."""
    year = chat_plans.day_words(day, today)[len("Mo 08.03.") :]
    return f"{parse._WEEKDAYS[day.weekday()].capitalize()}, {day:%d.%m.}{year}"


def _span(first: date, last: date, today: date) -> str:
    """ "8. bis 14. März", "29. März bis 4. April"."""
    end = chat_plans._long_day(last, today)
    if first == last:
        return end
    begin = f"{first.day}." if first.month == last.month else chat_plans._long_day(first, today)
    return f"{begin} bis {end}"


def _same(text: str, title: str) -> bool:
    """Does the title of a plan only say once more what its step says?"""
    text, title = (one.strip("„“").casefold() for one in (text, title))
    return text == title or (title.endswith("…") and text.startswith(title[:-1])) or not title


@dataclass(frozen=True, repr=False)
class _Row:
    """One line of a block. `plan` and `title`: of a step, so that a plan with several of them is named once. `day`: the
    heading it stands under in the week. `is_free`: a step that nobody does."""

    text: str
    day: str = ""
    after: str = ""
    plan: int | None = None
    title: str = ""
    number: int | None = None
    is_fixed: bool = True
    is_kept: bool = False  # never left out: an appointment
    is_child: bool = False  # `title` is the child of a check-up: its steps read the same for every child
    is_free: bool = False

    def line(self) -> str:
        title = f", {self.title}" if self.title else ""
        return numbered(self.text + title + self.after, self.number)


def _without_title(row: _Row) -> _Row:
    return row if row.is_child else replace(row, title="")


@dataclass(frozen=True, repr=False)
class _Block:
    """`rows`: the most urgent first, for the last ones go first. `rest`: the command that shows what was left out."""

    heading: str
    rows: tuple[_Row, ...]
    rest: str = ""
    left: int = 0
    # each day has its own heading
    is_by_day: bool = False
    is_named_once: bool = False  # the title of a plan only behind the first of its steps
    rest_over: str = ""  # the command of a block that stays whole up to `MOST`
    needs: bool = False  # its lines stand under `NEEDS`

    def without_last(self, *, fixed: bool, least: int) -> _Block | None:
        """One row less, or None if it has to keep what it has."""
        places = [n for n, row in enumerate(self.rows) if row.is_fixed == fixed and not row.is_kept]
        if not self.rest or len(places) <= least:
            return None
        rows = (*self.rows[: places[-1]], *self.rows[places[-1] + 1 :])
        return replace(self, rows=rows, left=self.left + 1)

    def shown(self) -> list[_Row]:
        """The first step of a plan is looked for among those that are left."""
        told, rows = set[int | None](), list[_Row]()
        for row in self.rows:
            rows.append(_without_title(row) if self.is_named_once and row.plan in told else row)
            told |= {row.plan} - {None}
        return rows

    def lines(self) -> list[str]:
        rest = [f"und {self.left} weitere, alle zeigt: {self.rest}"] if self.left else []
        return [*(row.line() for row in self.shown()), *rest]

    def parts(self) -> list[structure.Part | str]:
        if not self.is_by_day:
            return [*_step_parts(self.heading, self.rows, *self.lines()[len(self.rows) :])]
        rows = self.shown()
        found: list[structure.Part | str] = [
            structure.Part(day, [row.line() for row in rows if row.day == day])
            for day in dict.fromkeys(row.day for row in rows)
        ]
        return [*found, *(f"Dazu {one.removeprefix('und ')}" for one in self.lines()[len(self.rows) :])]

    def size(self) -> int:
        """Its characters in the message, with the empty lines around it."""
        if self.needs:
            return sum(len(line) + len(structure.BULLET) + 1 for line in self.lines())
        return len(structure.message("", self.parts())) + 2


def _fitted(blocks: Sequence[_Block], room: int, least_fixed: int = LEAST_FIXED) -> list[_Block]:
    """The one place that decides what a long week leaves out: always the last suggestion of the block with the most of
    them, and only when there is none left to spare a deadline."""
    found = [block for block in blocks if block.rows]
    for fixed in (False, True):
        least = least_fixed if fixed else LEAST
        while sum(block.size() for block in found) > room:
            shorter = {n: less for n, one in enumerate(found) if (less := one.without_last(fixed=fixed, least=least))}
            if not shorter:
                break
            n = max(shorter, key=lambda n: sum(row.is_fixed == fixed and not row.is_kept for row in found[n].rows))
            found[n] = shorter[n]
    return found


type Plans = Mapping[int, tuple[int, str]]  # by the number of a step the one of its plan, and its title


def _plans(conn: sqlite3.Connection, member_id: int, items: Sequence[Item], named: Named | None = None) -> Plans:
    found = {i.number: memory.find_step(conn, member_id, i.number) for i in items if i.kind == "step"}
    of = {number: one[0].id for number, one in found.items() if one is not None}
    titles = _told_apart({of[i.number]: i.title or "" for i in items if i.number in of and not i.checkup}, _LONG_TITLE)

    def title(item: Item) -> str:
        return _of_plan(conn, member_id, item, titles[of[item.number]], named)

    return {
        i.number: (of[i.number], _child(conn, member_id, i) if i.checkup else title(i))
        for i in items
        if i.kind == "step" and i.number in of
    }


def _step_row(
    conn: sqlite3.Connection,
    member_id: int,
    item: Item,
    after: str,
    plans: Plans,
    day: str = "",
    *,
    is_whole: bool = False,
    named: Named | None = None,
) -> _Row:
    plan, title = plans.get(item.number, (None, quote(item.title or "")))
    short = item.text if is_whole else _short(item.text, _LONG_STEP, whole_if_it_counts=True)
    text = _of_plan(conn, member_id, item, short, named)
    title = title if item.checkup or not _same(item.text, title) else ""
    is_free = item.owner == "open"
    return _Row(text, day, after, plan, title, item.number, bool(item.fixed), False, bool(item.checkup), is_free)


def named(items: Sequence[Item], most: int, today: date) -> list[Item]:
    """Which proposals the week names, in their order; all others get the block "more" and are only counted. First what
    would be too late next Sunday, then what is new, then what moss asks about for the second and last time."""

    def is_pressing(item: Item) -> bool:
        in_time = item.on is not None and item.on.toordinal() <= agenda.week_end(today)
        return item.block == "new" or (item.block == "again" and in_time)

    offered = [i for i in items if i.block in ("new", "more", "again")]
    pressing = [i for i in offered if is_pressing(i)]
    others = [i for i in offered if not is_pressing(i)]
    ranked = [*pressing, *sorted(others, key=lambda i: i.block == "again")]
    count = max(most, min(len(pressing), MOST_NAMED))
    return [
        *(i for i in items if i not in offered),
        *(replace(i, block="new") if i.block == "more" else i for i in ranked[:count]),
        *(replace(i, block="more") for i in ranked[count:]),
    ]


def _proposal_line(conn: sqlite3.Connection, member_id: int, item: Item, title: str, today: date) -> str:
    line = f"Vorschlag: {title}"
    if item.checkup:
        line += f", {_child(conn, member_id, item)}"
    if item.checkup and item.on is not None and item.until is not None:
        line += f", {item.on:%d.%m.%Y} bis spätestens {item.until:%d.%m.%Y}"
    elif item.on is not None:
        guess = "" if item.fixed else "etwa "
        until = "" if item.until in (None, item.on) else f" bis {chat_plans.day_words(item.until or item.on, today)}"
        line += f", {guess}{chat_plans.day_words(item.on, today)}{until}"
    return numbered(line + (", ich frage zum letzten Mal" if item.block == "again" else ""), item.number)


def _remember_line(conn: sqlite3.Connection, member_id: int, item: Item, today: date) -> str:
    """Whatever is no plan: a yes to it counts at once, so everything that it would store stands here."""
    found = memory.entry(conn, member_id, item.number)
    if found is None or not isinstance(found.content, Fact | Rhythm | Stock):
        return numbered(f"Soll ich mir das merken? {quote(item.text)}", item.number)
    own = store.member_of(conn, item.number) == member_id
    asks = "Stimmt das?" if isinstance(found.content, Fact) else "Soll ich mir das merken?"
    line = f"{asks} {quote(chat_facts.describe(found.content, health=found.health, today=today, own=own))}"
    old = None if found.replaces is None else memory.entry(conn, member_id, found.replaces)
    if old is not None and isinstance(old.content, Fact | Rhythm | Stock):
        line += f" Bisher: {quote(chat_facts.describe(old.content, health=old.health, today=today, own=own))}"
    line += ", nur für dich" if found.private else ""
    return numbered(line + (", ich frage zum letzten Mal" if item.block == "again" else ""), item.number)


def _proposal_lines(conn: sqlite3.Connection, member_id: int, items: Sequence[Item], today: date) -> list[str]:
    """What moss offers. A plan has its title here and `zeig` for the rest, everything else is whole."""

    def title(number: int, text: str) -> str:
        found = memory.entry(conn, member_id, number)
        return chat_plans.in_a_list(text, found.content) if found and isinstance(found.content, Plan) else quote(text)

    lines = []
    for is_plan in (True, False):
        offered = [i for i in items if (i.kind == "plan") == is_plan]
        shown = [i for i in offered if i.block in ("new", "again")]
        more = sum(i.block == "more" for i in offered)
        rest = "zeig" if is_plan else "Was weißt du?"
        if is_plan:
            titles = {i.number: _short(i.text, _LONG_PROPOSAL) for i in shown}  # each has its number behind it
            is_unclear = len({*titles.values()}) < len({i.text for i in shown})
            lines += [
                _proposal_line(conn, member_id, i, title(i.number, i.text if is_unclear else titles[i.number]), today)
                for i in shown
            ]
        else:
            lines += [_remember_line(conn, member_id, i, today) for i in shown]
        if more:
            what = ("Vorschlag" if more == 1 else "Vorschläge") if is_plan else "zum Merken"
            also = f"{'weiterer' if more == 1 else 'weitere'} " if shown and is_plan else "weitere " if shown else ""
            lines.append(f"{more} {also}{what}, {'zu sehen mit' if more == 1 else 'alle zeigt'}: {rest}")
    return lines


HEALTH_NOTE: Final = " (Gesundheit, nichts vorbereitet)"


def _place(one: Appointment | Leftover) -> tuple[str, date]:
    """By this an appointment is the same one in the calendar and among what got no plan."""
    return one.title.casefold(), one.day


def _for(member_id: int, rest: Sequence[Leftover]) -> list[Leftover]:
    return [one for one in rest if one.only_for is None or member_id in one.only_for]


def _week_rows(
    conn: sqlite3.Connection,
    member_id: int,
    items: Sequence[Item],
    found: Sequence[Appointment],
    today: date,
    beside: Beside,
    usually: Usually,
    plans: Plans,
    ill: Collection[tuple[str, date]],
) -> tuple[_Row, ...]:
    rows: list[tuple[date, int, time, _Row]] = []  # of a day first what has a time, then the other appointments
    for item in items:
        on = item.on or today
        if item.block == "week" and item.kind == "step":
            after = f"{_whose(conn, member_id, item, today)}{usually(item)}"
            rows.append((on, 2, time.min, _step_row(conn, member_id, item, after, plans, _long_day(on, today))))
        elif item.block == "week":
            rows.append((on, 2, time.min, _Row(_plain(item.text) + usually(item), _long_day(on, today))))
    for entry in found:
        is_ill = _place(entry) in ill
        is_new = entry.day > today  # else it stands above the first day of the week, and says since when it runs
        text = _clock(entry, today, beside, title=_plain) if is_new else _running(entry, today, beside)
        day = _long_day(entry.day, today) if is_new else RUNS
        row = _Row(text + (HEALTH_NOTE if is_ill else ""), day, is_kept=True)
        rows.append((entry.day, int(entry.at is None), entry.at or time.min, row))
    return tuple(row for *_, row in sorted(rows, key=lambda one: one[:3]))


def _monday(
    conn: sqlite3.Connection, member_id: int, items: Sequence[Item], today: date, usually: Usually, plans: Plans
) -> _Block:
    """What is due on the day after this week."""
    rows = tuple(
        _step_row(conn, member_id, item, f"{_whose(conn, member_id, item, today)}{usually(item)}", plans)
        if item.kind == "step"
        else _Row(f"{_plain(item.text)} bestellen{usually(item)}", is_kept=True)  # no question about a day names it
        for item in items
    )
    heading = f"Schon für Montag, {items[0].on:%d.%m.}" if items else ""
    return _Block(heading, rows, rest_over=_IN_WEEKS.format(n=2))


@dataclass(frozen=True, repr=False)
class _NoPlan:
    """What got no plan and this person may read, without health and what a plan runs for. `near` stands in the week,
    `later` waits for another morning: together they are all of it. `more`: how many of those
    within `SOON_DAYS` wait too."""

    near: tuple[Leftover, ...]
    later: tuple[Leftover, ...]
    more: int


def _first_ones(conn: sqlite3.Connection, member_id: int, found: Sequence[Leftover]) -> list[Leftover]:
    """So many of them as a line names. First those that no calendar has: no command would show them."""
    if len(found) <= MAX_TITLES:
        return [*found]
    held = appointments(conn, member_id, found[0].day, found[-1].day)
    dated = {(one.title.casefold(), one.day) for one in held}
    alone = [one for one in found if (one.title.casefold(), one.day) not in dated]
    chosen = [*alone, *(one for one in found if one not in alone)][: max(MAX_TITLES, len(alone))]
    return [one for one in found if one in chosen]


def _without_plan(conn: sqlite3.Connection, member_id: int, rest: Sequence[Leftover], sunday: date) -> _NoPlan:
    mine = [one for one in _for(member_id, rest) if one.reason not in ("health", "running")]
    mine.sort(key=lambda one: one.day)
    this_week = [one for one in mine if one.day.toordinal() <= agenda.week_end(sunday)]
    after = [one for one in mine if one.day.toordinal() > agenda.week_end(sunday)]
    soon = [one for one in after if (one.day - sunday).days <= SOON_DAYS]
    named = _first_ones(conn, member_id, soon)
    later = tuple(one for one in after if one not in named)
    return _NoPlan((*this_week, *named), later, len(soon) - len(named))


def _dated(found: Sequence[Leftover], today: date) -> list[str]:
    return [f"{chat_plans.day_words(one.day, today)} {_plain(one.title)}" for one in found]


def later_text(conn: sqlite3.Connection, member_id: int, rest: Sequence[Leftover], sunday: date) -> str:
    """For a morning after the week, ready to be stored: a heading and its lines, see `stored_lines`. Empty if the week
    has named everything."""
    later = _without_plan(conn, member_id, rest, sunday).later
    if not later:
        return ""
    named = _first_ones(conn, member_id, later)
    # the reason of an idea has its place here and not on Sunday
    texts = [
        text + (f" ({one.why.rstrip('.')})" if one.why else "")
        for one, text in zip(named, _dated(named, sunday), strict=True)
    ]
    if more := len(later) - len(named):
        weeks = -(-(later[-1].day - sunday).days // 7)
        texts.append(f"und {more} weitere, alle zeigt: {_IN_WEEKS.format(n=weeks)}")
    return "\n".join([LATER, *(structure.BULLET + text for text in texts)])


def stored_lines(text: str) -> tuple[Line, ...]:
    """What `later_text` has stored, also in the form it had before: one line without a heading."""
    lines, under = list[Line](), ""
    for line in filter(None, text.split("\n")):
        if line == LATER:
            under = line
        elif under and line.startswith(structure.BULLET):
            lines.append(Line(line.removeprefix(structure.BULLET), under=under))
        else:
            lines.append(Line(line))
    return tuple(lines)


# Not which one: a plan has its own lines, and nobody has said that the two belong together.
RUNNING_TEXT: Final = "Gehört wohl zu einem Plan, der schon läuft"


def _rest_parts(
    conn: sqlite3.Connection,
    member_id: int,
    rest: Sequence[Leftover],
    shown: Sequence[Appointment],
    today: date,
    sunday: date,
    *,
    only_counted: bool,
) -> list[structure.Part]:
    """Appointments about health, and what is near and got no plan. What the week lists already is not named again.
    Nobody learns that a title was left out here. `only_counted`: of the near ones only their number, except for those
    that no calendar has, for no command would show them."""
    listed = {_place(one) for one in shown}
    found = _without_plan(conn, member_id, rest, sunday)
    near = [one for one in found.near if _place(one) not in listed]
    until = today + timedelta(days=HEALTH_DAYS)
    ill = [
        one
        for one in _for(member_id, rest)
        if one.reason == "health" and _place(one) not in listed  # there it has its note
        if today <= one.day <= until  # each of them comes again in time
    ]
    runs = sorted((one for one in _for(member_id, rest) if one.reason == "running"), key=lambda one: one.day)
    # those after these days come again on a later Sunday, and what the plan needs stands there anyway
    runs = [one for one in runs if (one.day - sunday).days <= SOON_DAYS and _place(one) not in listed]
    clocks: dict[tuple[str, date], list[str]] = {}
    for entry in appointments(conn, member_id, today, until) if ill else ():
        if entry.at is not None:
            clocks.setdefault((entry.title.casefold(), entry.day), []).append(f" {entry.at:%H:%M}")
    said = []
    for one in ill:
        at = " und".join(clocks.get((one.title.casefold(), one.day), ()))
        said.append(f"{chat_plans.day_words(one.day, today)}{at and f',{at}'} {_plain(one.title)}")
    parts = []
    if ill:
        parts.append(structure.Part("Gesundheit, daran denkt bitte selbst", [*dict.fromkeys(said)]))
    held = {_place(one) for one in appointments(conn, member_id, near[0].day, near[-1].day)} if near else set()
    named = [one for one in near if not (only_counted and _place(one) in held)]
    if near:
        said = _named_or_counted(named, len(near) - len(named) + found.more, today)
        parts.append(structure.Part("Kommt bald, nichts vorbereitet", said))
    if runs:
        named = [] if only_counted else runs[:MAX_TITLES]
        parts.append(structure.Part(RUNNING_TEXT, _named_or_counted(named, len(runs) - len(named), today)))
    return parts


def _named_or_counted(named: Sequence[Leftover], more: int, today: date) -> list[str]:
    shown = f"alle zeigt: {_IN_WEEKS.format(n=SOON_DAYS // 7)}"
    if named:
        return [*_dated(named, today), *([f"und {more} weitere, {shown}"] if more else [])]
    return [f"{more} Termine, {shown}" if more > 1 else f"1 Termin, {shown.replace('alle zeigt', 'zu sehen mit')}"]


def connection_lines(found: Sequence[Connection], left: int = 0) -> list[str]:
    """For `CONNECTIONS_TEXT`. The code has checked every one, see `thinking.Connection`. `left`: how many
    others wait for a morning."""
    lines = [" ".join(filter(None, (one.text, one.question))) for one in found[:MAX_CONNECTIONS]]
    if left:
        lines.append(MORE_CONNECTIONS_TEXT.format(n=left))
    return lines


def _hint(conn: sqlite3.Connection, member_id: int, items: Sequence[Item], cut: int | None) -> str:
    """One example for every kind of answer, each as it can be typed. `cut`: a plan whose words are shortened. Of too
    many the receipt goes: it is asked for on the evening itself. A title alone offers no yes:
    `zeig` does, below the whole plan."""
    steps = [i for i in items if i.kind == "step"]
    due = _own_first([i for i in steps if i.block in ("overdue", "today", "week") and i.owner != "open"], member_id)
    offered = [i for i in items if i.block in ("new", "again")]
    plan = next((i.number for i in offered if i.kind == "plan"), cut)
    other = next((i.number for i in offered if i.kind != "plan"), None)
    ways = (
        ("erledigt", due),
        ("zeig", plan),
        ("ja", other),
    )
    said = [f"{word} {number}" for word, number in ways if number is not None][-MOST_WAYS:]
    *most, last = said or [""]
    return f"Zum Beispiel: {', '.join(most)}{' oder ' if most else ''}{last}" if said else ""


@dataclass(frozen=True, repr=False)
class Week:
    """`named`: the proposals that stand in it by name, only these count as announced or asked about. `for_later`: what
    belongs together and had no room, without its question, for a morning has one of its own."""

    text: str
    named: frozenset[int]
    for_later: str = ""


def weekly_text(
    conn: sqlite3.Connection,
    member_id: int,
    items: Sequence[Item],
    today: date,
    *,
    appointments: Sequence[Appointment] = (),
    rest: Sequence[Leftover] = (),
    connections: Sequence[Connection] = (),
    gap: Gap | None = None,
    unread: str = "",
    extra: Sequence[Part] = (),
    beside: Beside = lambda found: "",
    usually: Usually = lambda item: "",
) -> Week:
    """The week from tomorrow to Sunday. The proposals of `items` were chosen by `named`. `extra`: the new blocks
    (`more.weekly`).

    Up to `WEEK_GOAL` only `_fitted` leaves something out. Beyond `MOST` these go too, one after the other: the titles
    of plans behind their steps, the names of the proposals, what comes later, and deadlines down to `LEAST_OVER`.
    """
    first, last = today + timedelta(days=1), date.fromordinal(agenda.week_end(today))
    is_sunday = today.isoweekday() == 7
    head = "Eure Woche" if is_sunday else "Nachgeholt, die Woche ab morgen"
    head += f", {_span(first, last, today)}"

    def of(block: str) -> list[Item]:
        return [item for item in items if item.block == block]

    items, soon, counted = _only_counted(conn, member_id, items, today)
    plans = _plans(conn, member_id, items)

    def row(item: Item, when: str, whose: str) -> _Row:
        return _step_row(conn, member_id, item, f", {when}{whose}{usually(item)}", plans)

    late, still = [], []
    for i in sorted((*of("overdue"), *of("today")), key=lambda i: not i.fixed):  # deadlines first, else by their days
        when = _since(conn, member_id, i, today) if i.block == "overdue" else "heute"
        is_late = i.block == "overdue" and i.fixed
        (late if is_late else still).append(row(i, when, _whose(conn, member_id, i, today)))
    unowned = [
        row(i, f"bis {chat_plans.day_words(i.on or today, today)}", chat_plans.wait_text(i.wait, today))
        for i in of("unowned")
    ]
    ill = {_place(one) for one in _for(member_id, rest) if one.reason == "health"}
    week = _week_rows(conn, member_id, items, appointments, today, beside, usually, plans, ill)
    monday = _monday(conn, member_id, of("monday"), today, usually, plans)
    stock = _Block(
        "Vorrat", tuple(_Row(_stock_line(i, today) + usually(i)) for i in of("stock")), rest_over=STOCK_QUESTION
    )
    due = [
        _Block(_OVERDUE, tuple(late), "Was ist überfällig?"),
        _Block(_STILL_OPEN, tuple(still), "Was ist offen?"),
        _Block("", week, f"Was steht {'nächste' if is_sunday else 'diese'} Woche an?", is_by_day=True),
        monday,
        stock,
        _Block("", tuple(unowned), "Was ist offen?", needs=True),
    ]
    waits = [*filter(None, (*soon, counted))]
    sunday = today - timedelta(days=today.isoweekday() % 7)
    connections = connections[:MAX_CONNECTIONS]
    offers = [i for i in items if i.block in ("new", "again")]
    only_counted = [replace(i, block="more") if i in offers else i for i in items]
    headed, news, asked = _sorted(extra)
    begins = int(datetime.combine(first, time.min, TZ).timestamp())  # one that lapses this very evening waits no more
    waits_for_yes = chat_plans.waiting_text(chat_plans.waiting(conn, member_id, begins))

    def written(shorter: int) -> str:
        """`shorter`: how many of the four steps beyond `MOST` it takes."""
        first_ones = connections[:1] if shorter >= 3 else connections
        shown = only_counted if shorter >= 2 else items

        def whole(blocks: Sequence[_Block], rows: Iterable[_Row]) -> str:
            """With the steps of `blocks`, and the question for those of `rows` that nobody does."""
            who = who_lines(conn, member_id, _free(rows))
            needs = [*(line for block in blocks if block.needs for line in block.lines()), *who, *waits, *asked]
            is_cut = (row.plan for block in blocks for row in block.rows if row.plan and "…" in row.text + row.title)
            parts: list[structure.Part | str] = [
                unread,
                *(part for block in blocks if not block.needs for part in block.parts()),
                structure.Part(CONNECTIONS_TEXT, connection_lines(first_ones, len(connections) - len(first_ones))),
                *_rest_parts(conn, member_id, rest, appointments, today, sunday, only_counted=shorter >= 3),
                *headed,
                structure.Part(NEWS, news),
                structure.Part(NEEDS, [*needs, *_proposal_lines(conn, member_id, shown, today)]),
                "" if gap is None else GAP_TEXTS[gap],
            ]
            return structure.message(head, filter(None, parts), _hint(conn, member_id, shown, next(is_cut, None)))

        blocks = [replace(one, rows=tuple(map(_without_title, one.rows))) for one in due] if shorter else due
        around = len(whole((), [row for one in blocks for row in one.rows])) + _HINT_ROOM
        if sum(block.size() for block in blocks if block.rows) > WEEK_GOAL - around:
            blocks = [replace(block, is_named_once=block.is_by_day) for block in blocks]
        fitted = _fitted(blocks, WEEK_GOAL - around)
        if shorter >= 4:
            fitted = [replace(one, rest=one.rest or one.rest_over) for one in fitted]
            fitted = _fitted(fitted, MOST - around, LEAST_OVER)
        text = whole(fitted, [row for one in fitted for row in one.rows])
        missing = "" if gap is None else GAP_TEXTS[gap]
        is_empty = text == below(structure.message(head, ()), missing)
        if is_empty and waits_for_yes:  # said since the last week, so it is in none of these blocks
            return below(structure.message(head, [NO_DATE_TEXT]), missing, waits_for_yes)
        return below(f"{head}: Es steht nichts an.", missing) if is_empty else text

    shorter = 0
    while len(text := written(shorter)) > MOST and shorter < 4:
        shorter += 1
    named = frozenset(i.number for i in offers) if shorter < 2 else frozenset[int]()
    waits = " ".join(one.text for one in connections[1:]) if shorter >= 3 else ""
    return Week(text, named, f"Was diese Woche noch zusammenhängt: {waits}" if waits else "")
