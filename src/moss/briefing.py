"""The texts of the briefings and of the messages moss sends by itself (part V10). Only words: `scheduler` knows when,
`agenda` knows what, `notify` sends.

- Every text is written for one person, from the list of this person: also a number, a heading or an "und 3 weitere"
  must not tell the other parent that something private exists.
- What is stored, or comes from a calendar, stands in „…“ and nowhere else.
- What is due is never cut. Only ideas are, to five titles.
"""

import sqlite3
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Final, Literal
from zlib import crc32

from moss import agenda, chat_facts, chat_plans, keep, memory, store
from moss.agenda import Item
from moss.cli_text import quote
from moss.memory import Fact, Plan, Rhythm, Stock
from moss.scheduler import LATE_AFTER_SECONDS, TZ
from moss.thinking import Connection, Leftover

MAX_CONNECTIONS: Final = 3
MAX_TITLES: Final = 5  # in a line that names only titles
HEALTH_DAYS: Final = 14  # how far ahead the week names an appointment about health
UNREAD_SECONDS: Final = 24 * 3600  # that long a calendar may stay unread before the parents are told
_EVENING_FROM: Final = time(17, 0)  # from here on a rhythm is "heute Abend"
_GAP: Final = "…"  # in a command, for the words of the parent: nothing that could be sent as it is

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
    "Ich konnte dein Briefing nicht zusammenstellen, ein Eintrag lässt sich nicht lesen. "
    "Erinnerungen mit Uhrzeit kommen weiter. Schau heute bitte selbst in den Kalender."
)
USEFUL_TEXT: Final = "War diese Woche etwas Nützliches dabei? Antworte: nützlich oder nichts dabei."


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
    """`number`: of the thing it is about, for `Part.sent`."""

    text: str
    number: int | None = None


@dataclass(frozen=True, repr=False)
class Part:
    """One new block of a briefing (part W6-0). Titles in it are quoted already.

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


@dataclass(frozen=True, repr=False)
class Extra:
    """All new blocks of one briefing, ready to send."""

    blocks: tuple[str, ...]
    sends: bool
    sent: Callable[[], None]
    steps: frozenset[int] = frozenset()  # see `Part.steps`
    last: str = ""  # the question of the first two weeks: it stands at the end of the briefing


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


def _titles(found: Sequence[str]) -> str:
    more = len(found) - MAX_TITLES
    return ", ".join(found[:MAX_TITLES]) + (f" und {more} weitere" if more > 0 else "")


def _name(conn: sqlite3.Connection, member_id: int, other: int | None) -> str:
    number = None if other is None else store.person_of(conn, other)
    found = None if number is None else memory.entry(conn, member_id, number)
    if found is None or not isinstance(found.content, Fact):
        return "der andere Elternteil"
    return quote(found.content.name.split()[0])


def _who(conn: sqlite3.Connection, member_id: int, item: Item, today: date) -> str:
    """Whose step it is, and for a journey whom it is offered to. Until a yes it stays with the first."""
    if item.owner != "member":
        return "beide" if item.owner == "both" else "offen"
    who = "du" if item.member_id == member_id else _name(conn, member_id, item.member_id)
    offer = keep.offers(conn, member_id, today).get(item.number)
    if offer is None:
        return who
    to = "dir" if offer.to == member_id else _name(conn, member_id, offer.to)
    return f"{who}, {to.replace('der andere', 'dem anderen')} angeboten"


def _child(conn: sqlite3.Connection, member_id: int, item: Item) -> str:
    found = None if item.child is None else memory.entry(conn, member_id, item.child)
    return "ohne Kind" if found is None else quote(memory.label(found.content))


def _whose(conn: sqlite3.Connection, member_id: int, item: Item, today: date) -> str:
    return _who(conn, member_id, item, today) + chat_plans.wait_text(item.wait, today)


def _step(conn: sqlite3.Connection, member_id: int, item: Item) -> str:
    """Number, text and what it belongs to: a check-up is named in its steps already, so there it is the child."""
    of = _child(conn, member_id, item) if item.checkup else quote(item.title or "")
    return f"{item.number} {quote(item.text)} ({of})"


def _since(conn: sqlite3.Connection, member_id: int, item: Item, today: date) -> str:
    """Since when a step waits. A check-up has a last day too, after which it is no longer possible."""
    text = f"seit {chat_plans.day_words(item.on or today, today)}"
    found = memory.find_step(conn, member_id, item.number) if item.checkup else None
    if found is not None and found[1].end_on is not None:
        text += f", spätestens am {found[1].end_on:%d.%m.%Y}"
    return text


def _stock(item: Item, today: date) -> str:
    """Others cut this at its last comma, or put a full stop behind it."""
    if item.ordered is not None:
        return f"{quote(item.text)} ist bestellt, seit {chat_plans.day_words(item.ordered, today)}"
    if item.used_up is not None:
        return f"{quote(item.text)} ist aufgebraucht, noch nicht bestellt"
    if item.days_left:
        left = f"reicht noch etwa {item.days_left} {'Tag' if item.days_left == 1 else 'Tage'}"
    else:
        left = "dürfte aufgebraucht sein"
    on = item.on or today
    return f"{quote(item.text)} {left}, " + (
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
    return f"{when}: {quote(item.text)}"


type Beside = Callable[[Appointment], str]  # what a parent has said of it, with its own blank before it, or ""
type Usually = Callable[[Item], str]  # ", meist Jonas", or "": only in the briefings, never in a text for Claude


def _clock(found: Appointment, today: date, beside: Beside = lambda found: "") -> str:
    until = "" if found.last_day is None else f", bis {chat_plans.day_words(found.last_day, today)}"
    return ("" if found.at is None else f"{found.at:%H:%M} ") + quote(found.title) + until + beside(found)


def _of_the_morning(found: Appointment, today: date, beside: Beside) -> str:
    """One that is told only after its first morning says since when it runs."""
    if found.day == today:
        return _clock(found, today, beside)
    until = chat_plans.day_words(found.last_day or today, today)
    return f"{quote(found.title)}, seit {chat_plans.day_words(found.day, today)}, bis {until}{beside(found)}"


def _by_time(found: Appointment) -> tuple[date, time]:
    return found.day, found.at or time.min


def daily_text(
    conn: sqlite3.Connection,
    member_id: int,
    items: Sequence[Item],
    today: date,
    *,
    appointments: Sequence[Appointment] = (),
    unread: str = "",
    visits: str = "",
    extra: Sequence[str] = (),
    last: str = "",
    beside: Beside = lambda found: "",
    usually: Usually = lambda item: "",
) -> str:
    """The morning. The caller sends nothing if there is no item, no appointment and nothing in `unread` or `visits`.

    `extra`: the new blocks (`more.daily`). The caller knows whether they are worth a message.
    `last`: a question that stands below everything else.
    """
    if (unread or visits or extra or last) and not items and not appointments:
        return "Guten Morgen. " + "\n".join(filter(None, (*extra, unread, visits, last)))
    lines = [f"Guten Morgen. Heute, {chat_plans.day_words(today, today)}:"]
    for item in items:
        if item.block == "overdue":
            since = _since(conn, member_id, item, today)
            whose = _whose(conn, member_id, item, today) + usually(item)
            lines.append(f"Überfällig: {_step(conn, member_id, item)}, {since}, {whose}")
        elif item.block == "today":
            whose = _whose(conn, member_id, item, today) + usually(item)
            lines.append(f"Fällig: {_step(conn, member_id, item)}, {whose}")
    lines += [f"Termin: {_of_the_morning(found, today, beside)}" for found in sorted(appointments, key=_by_time)]
    for item in items:
        if item.block == "rhythm":
            lines.append(_rhythm_line(conn, member_id, item, today) + usually(item))
        elif item.block == "missed":
            lines.append(f"Verpasst: {quote(item.text)}, war am {chat_plans.day_words(item.on or today, today)}")
        elif item.block == "stock":
            end = "" if item.ordered is not None else "."  # a command can be copied as it stands
            lines.append(f"Vorrat: {_stock_line(item, today)}{usually(item)}{end}")
    lines += extra
    if unread:
        lines.append(unread)
    example = _own_first(items, member_id)
    if example is not None:
        lines.append(f"Antworte zum Beispiel: erledigt {example}.")
    lines += filter(None, (visits, last))
    return "\n".join(lines)


# ---- a message of its own ----------------------------------------------------------------------------------------


def followup_text(conn: sqlite3.Connection, member_id: int, items: Sequence[Item], today: date) -> str:
    """All open steps in one message. The day in the example is never today: the chat would ask which one is meant."""
    to = "Montag" if today.isoweekday() == 5 else "Freitag"
    number = items[0].number
    move = f"erledigt {number}. Oder schreib mir einen neuen Tag: verschiebe {number} auf {to}."
    lines = [_step(conn, member_id, item) + chat_plans.wait_text(item.wait, today) for item in items]
    if len(lines) == 1:
        return f"Heute noch offen: {lines[0].removesuffix('.')}. Antworte: {move}"
    return "\n".join(["Heute noch offen:", *lines, f"Antworte zum Beispiel: {move}"])


def rhythm_text(items: Sequence[Item], now: datetime) -> str:
    """A rhythm at its own time: nothing to answer. Several together have one line each."""
    today, lines = now.date(), []
    for item in items:
        on = item.on or today
        when = {0: "heute", 1: "morgen ist es so weit"}.get((on - today).days, f"am {chat_plans.day_words(on, today)}")
        planned = datetime.combine(today, item.at or now.time(), TZ)
        if now.timestamp() - planned.timestamp() > LATE_AFTER_SECONDS:
            when += f" (verspätet, geplant {planned:%H:%M})"
        lines.append(f"{quote(item.text)}, {when}".removesuffix(".") + ".")
    return "\n".join(lines)


# ---- the week ----------------------------------------------------------------------------------------------------


def _proposal_line(conn: sqlite3.Connection, member_id: int, item: Item, today: date) -> str:
    line = f"{item.number} {quote(item.text)}"
    if item.checkup:
        line += f" ({_child(conn, member_id, item)})"
    if item.on is None:
        return line
    if item.checkup and item.until is not None:
        return f"{line}, {item.on:%d.%m.%Y} bis spätestens {item.until:%d.%m.%Y}"
    guess = "" if item.fixed else "etwa "
    until = "" if item.until in (None, item.on) else f" bis {chat_plans.day_words(item.until or item.on, today)}"
    return f"{line}, {guess}{chat_plans.day_words(item.on, today)}{until}"


def _week_lines(
    conn: sqlite3.Connection,
    member_id: int,
    items: Sequence[Item],
    found: Sequence[Appointment],
    today: date,
    beside: Beside,
    usually: Usually,
) -> list[str]:
    lines: list[tuple[date, time, str]] = []
    for item in items:
        if item.block == "week" and item.kind == "step":
            text = f"{_step(conn, member_id, item)}, {_whose(conn, member_id, item, today)}"
            lines.append((item.on or today, time.min, text + usually(item)))
        elif item.block == "week":
            lines.append((item.on or today, time.min, quote(item.text) + usually(item)))
    lines += [(*_by_time(entry), _clock(entry, today, beside)) for entry in found]
    return [f"{chat_plans.day_words(on, today)} {text}" for on, _, text in sorted(lines, key=lambda line: line[:2])]


def _monday_lines(
    conn: sqlite3.Connection, member_id: int, items: Sequence[Item], today: date, usually: Usually
) -> list[str]:
    """What is due on the day after this week: one line, or one for each under a heading."""
    if not items:
        return []
    lines = [
        (
            f"{_step(conn, member_id, item)}, {_whose(conn, member_id, item, today)}"
            if item.kind == "step"
            else f"{quote(item.text)} bestellen"
        )
        + usually(item)
        for item in items
    ]
    heading = f"Schon für Montag, {items[0].on:%d.%m.}:"
    return [f"{heading} {lines[0]}"] if len(lines) == 1 else [heading, *lines]


def _rest_blocks(member_id: int, rest: Sequence[Leftover], gap: Gap | None, today: date) -> tuple[list[str], str]:
    """What got no plan, and the one sentence about what is missing. Nobody learns that a title was left out here."""
    mine = [one for one in rest if one.only_for is None or member_id in one.only_for]
    others = [one for one in mine if one.reason != "health"]
    ill = [one for one in mine if one.reason == "health" and 0 <= (one.day - today).days <= HEALTH_DAYS]
    blocks, why = [], "" if gap is None else GAP_TEXTS[gap]
    if others and gap == "down":
        dated = [f"{quote(one.title)}, {chat_plans.day_words(one.day, today)}" for one in others]
        why += f" Bitte denkt selbst daran: {_titles(dated)}"
    elif others:
        heading = "Dazu habe ich nichts vorbereitet, bitte denkt selbst daran:"
        on = {one: f"{quote(one.title)}, {chat_plans.day_words(one.day, today)}" for one in others}
        reasons = [f"{on[one]}: {one.why}" for one in others if one.why is not None]
        bare = [on[one] for one in others if one.why is None]
        blocks.append("\n".join([heading, *reasons[:MAX_TITLES], *([_titles(bare)] if bare else [])]))
    if ill:
        lines = [f"{quote(one.title)}, {chat_plans.day_words(one.day, today)}" for one in ill]
        blocks.append("\n".join(["Gesundheit schicke ich nie an Claude, denkt bitte auch daran:", *lines]))
    return blocks, why


def connection_lines(found: Sequence[Connection]) -> list[str]:
    """With their heading, or nothing. The code has checked every one, see `thinking.Connection`."""
    lines = [" ".join(filter(None, (one.text, one.question))) for one in found[:MAX_CONNECTIONS]]
    return ["Was diese Woche zusammenhängt:", *lines] if lines else []


def _commands(
    conn: sqlite3.Connection, member_id: int, items: Sequence[Item], words: Sequence[tuple[int, str]]
) -> list[str]:
    """One example for every kind of answer this briefing has room for, each as it can be typed."""
    blocks: dict[str, list[Item]] = {}
    for item in items:
        blocks.setdefault(item.block, []).append(item)
    said = []
    step = _own_first([*blocks.get("overdue", ()), *blocks.get("today", ()), *blocks.get("week", ())], member_id)
    if step is not None:
        said.append(f"erledigt {step}")
    free = [*blocks.get("unowned", ()), *(i for i in items if i.kind == "step" and i.owner == "open")]
    if free:
        said.append(f"ich {free[0].number}")
    asked = [*blocks.get("new", ()), *blocks.get("again", ())]
    if asked or words:
        number = asked[0].number if asked else words[0][0]
        said += [f"ja {number}", f"nein {number}"]
    known = [i.number for i in (*blocks.get("more", ()), *blocks.get("again", ())) if i.kind == "plan"]
    if known:
        said.append(f"zeig {known[0]}")
    for item in blocks.get("new", ()):
        found = memory.entry(conn, member_id, item.number)
        if found is not None and isinstance(found.content, Plan) and found.content.questions and not found.health:
            said.append(f"antwort {item.number}: {_GAP}")
            break
    return said


def weekly_text(
    conn: sqlite3.Connection,
    member_id: int,
    items: Sequence[Item],
    today: date,
    *,
    appointments: Sequence[Appointment] = (),
    words: Sequence[tuple[int, str]] = (),
    rest: Sequence[Leftover] = (),
    gap: Gap | None = None,
    unread: str = "",
    extra: Sequence[str] = (),
    connections: Sequence[Connection] = (),
    sums: str = "",
    beside: Beside = lambda found: "",
    usually: Usually = lambda item: "",
) -> str:
    """The week from tomorrow to Sunday. `words`: number and word, for the question whether they are ordinary ones.
    `extra`: the new blocks (`more.weekly`). `connections`: only what both parents may read. `sums`: of the
    pilot."""
    first, last = today + timedelta(days=1), date.fromordinal(agenda.week_end(today))
    head = "Eure Woche" if today.isoweekday() == 7 else "Nachgeholt, die Woche ab morgen"
    head += f", {chat_plans.day_words(first, today)} bis {chat_plans.day_words(last, today)}"

    def of(block: str) -> list[Item]:
        return [item for item in items if item.block == block]

    def step(item: Item) -> str:
        return _step(conn, member_id, item)

    def proposal(item: Item) -> str:
        return _proposal_line(conn, member_id, item, today)

    still = [
        f"{step(i)}, {_since(conn, member_id, i, today)}, {_whose(conn, member_id, i, today)}{usually(i)}"
        for i in of("overdue")
    ]
    still += [f"{step(i)}, heute, {_whose(conn, member_id, i, today)}{usually(i)}" for i in of("today")]
    unowned = [
        f"{step(i)}, bis {chat_plans.day_words(i.on or today, today)}{chat_plans.wait_text(i.wait, today)}{usually(i)}"
        for i in of("unowned")
    ]
    new = of("new")
    parts = "einer Nachricht" if len(new) == 1 else f"{len(new)} Nachrichten"
    more = [f"{i.number} {quote(i.text)}" for i in of("more")]
    asks = ""
    if words:
        n = words[0][0]
        asks = f"Sind das normale Wörter? Mit ja {n} merke ich mir: normales Wort. Mit nein {n}: ein Name."
    named = [
        ("Noch offen:", still),
        ("Diese Woche:", _week_lines(conn, member_id, items, appointments, today, beside, usually)),
        ("", _monday_lines(conn, member_id, of("monday"), today, usually)),
        ("Wer übernimmt das?", unowned),
        ("Vorrat:", [_stock_line(i, today) + usually(i) for i in of("stock")]),
        ("", connection_lines(connections)),
        *(("", [block]) for block in extra),
        ("Ich frage nur dieses eine Mal nach:", [proposal(i) for i in of("again")]),
        (f"Neu, die Einzelheiten kommen gleich in {parts}:", [proposal(i) for i in new]),
        ("Weitere Ideen, nur mit Titel:", [_titles(more)] if more else []),
    ]
    blocks = ["\n".join([*filter(None, (title,)), *lines]) for title, lines in named if lines]
    left, why = _rest_blocks(member_id, rest, gap, today)
    blocks += left
    if words:
        blocks.append(f"{asks}\n" + ", ".join(f"{number} {quote(word)}" for number, word in words))
    if not blocks and not unread:
        head += ": Es steht nichts an."
    said = _commands(conn, member_id, items, words)
    answers = f"Antworte immer mit der Nummer, zum Beispiel: {', '.join(said)}\n" if said else ""
    return "\n\n".join(part for part in (head, unread, *blocks, why, sums, answers + USEFUL_TEXT) if part)


# ---- one whole proposal ------------------------------------------------------------------------------------------


def proposal_text(conn: sqlite3.Connection, member_id: int, number: int, now: int) -> str | None:
    """Everything a yes to this proposal would store. None if this person cannot answer it (any more)."""
    text = chat_plans.plan_text(conn, member_id, number, now)
    found = memory.entry(conn, member_id, number)
    if text is not None or found is None or not memory.is_open(found, now):
        return text
    if not isinstance(found.content, Fact | Rhythm | Stock):
        return None
    today = datetime.fromtimestamp(now, TZ).date()
    own = store.member_of(conn, number) == member_id
    readers = "nur für dich" if found.private else "für euch beide"
    told = quote(chat_facts.describe(found.content, health=found.health, today=today, own=own))
    lines = [f"Vorschlag {number}, {readers}: {told}"]
    old = None if found.replaces is None else memory.entry(conn, member_id, found.replaces)
    if old is not None and isinstance(old.content, Fact | Rhythm | Stock):
        lines.append(f"Bisher: {quote(chat_facts.describe(old.content, health=old.health, today=today, own=own))}")
    return "\n".join([*lines, f"Merken: ja {number}. Nicht merken: nein {number}."])
