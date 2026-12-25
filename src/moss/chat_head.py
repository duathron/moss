"""Empty your head: thoughts that are only noted (part W6-1).

- `Kopf leeren: ...` is cut at commas, semicolons and lines, and every point is compared with what the writer may see.
  What only the other parent can see counts as new: the reply is the same as if it were not there.
- What moss does not have becomes a thought, after a yes to all of it. Nothing here goes to Claude but `plane 57 ...`,
  which is an order like every other `plane`.
- The commands with a number are only ours if it is a thought that this person may see. Every other number goes on.
- moss names what it has found and never says that everything is done.
"""

import re
import sqlite3
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Final

from moss import agenda, briefing, chat_facts, chat_known, chat_plans, confirm, keep, memory, parse, thinking
from moss.brain import Engine
from moss.briefing import Line, Part
from moss.cli_text import quote
from moss.keep import Done, Thought
from moss.memory import Fact, Gathered, Plan, Rhythm
from moss.scheduler import TZ

MOST_POINTS: Final = 20
MOST_CHARS: Final = 200  # of one point
MOST_KNOWN: Final = 10  # lines about what is there already
MOST_HITS: Final = 2  # for one point
TIMES_TOLD: Final = 2  # weekly briefings, then it is let go
MOST_LINES: Final = 6  # below the heading of the weekly block
MOST_THOUGHTS: Final = 5
_LONG_TITLE: Final = 100  # characters of a thought in a weekly line, and of all that are let go in one
_SHORT_TITLE: Final = 40

HOW_TEXT: Final = "Schreib mir alles in eine Nachricht, mit Komma dazwischen: Kopf leeren: …"
TOO_MANY_TEXT: Final = (
    f"Das ist mir zu viel auf einmal. Schick es bitte in zwei Nachrichten, höchstens {MOST_POINTS} Punkte."
)
TOO_LONG_TEXT: Final = "Ein Punkt ist zu lang, höchstens {most} Zeichen: {text}"
SIGN_TEXT: Final = "In einem Punkt ist ein Zeichen, das ich nicht speichern kann. Schreib ihn bitte ohne."
NOTHING_DUE_TEXT: Final = "Bis morgen ist davon nichts fällig, soweit ich es weiß."
KEEP_THEM_TEXT: Final = "Soll ich das Neue festhalten? Antworte ja oder nein."
WHICH_MONTH_TEXT: Final = "Bis zu welchem Monat? Schreib zum Beispiel: behalte {n} bis Oktober"
WHICH_DAY_TEXT: Final = "An welchem Tag? Schreib: plane {n} am …"
STAYS_TEXT: Final = "{n} bleibt als Gedanke bei euch beiden stehen."
LET_GO_ONE: Final = "Ich spreche es nicht mehr an, es bleibt unter Was weißt du über Gedanken?"
LET_GO_MORE: Final = "Ich spreche sie nicht mehr an, sie bleiben unter Was weißt du über Gedanken?"

_HOW_MANY: Final = ("", "Eins", "Zwei", "Drei", "Vier", "Fünf", "Sechs", "Sieben", "Acht", "Neun", "Zehn", "Elf")
_EMPTY_HEAD: Final = re.compile(r"kopf\s*leeren\b[\s:.,;!–-]*(.*)", re.IGNORECASE | re.DOTALL)
_BETWEEN: Final = re.compile(r"[;\n\r]|,(?!\d)|(?<!\d),")  # not the comma in "1,5 Liter"
_AROUND: Final = " \t\u00a0.…•*–-"
_KEEP: Final = frozenset(("behalte", "behalt"))
_BY_NUMBER: Final = frozenset(("zeig", "gemeinsam", "erledigt", "streiche"))
_MONTHS: Final = {chat_plans.key(name): number for name, number in parse._MONTH_NUMBER.items()}
_BEFORE_A_MONTH: Final = frozenset(("bis", "zum", "im", "in", "ab"))


def _today(now: int) -> date:
    return datetime.fromtimestamp(now, TZ).date()


def _short(text: str, most: int) -> str:
    return quote(text if len(text) <= most else f"{text[: most - 1].rstrip()}…")


def _numbers(numbers: Sequence[int]) -> str:
    """ "57", "57 und 58", "57, 58 und 59" """
    *most, last = map(str, numbers)
    return f"{', '.join(most)} und {last}" if most else last


# ---- what is there already ---------------------------------------------------------------------------------------


@dataclass(frozen=True, repr=False)
class _Known:
    """Something this person may see. `text` is what it says itself, `around` what it belongs to; `name` stands for it
    among the things that are due."""

    text: str
    line: str
    name: str
    day: date | None = None
    around: str = ""


def _stems(text: str) -> list[str]:
    """As for the steps of `chat_plans`, with the numbers: "Kapitel 3" is not "Kapitel 4"."""
    return [*chat_plans._stems(text), *(word for word in chat_plans._words(text) if word.isdecimal())]


def _is_in(word: str, others: Sequence[str]) -> bool:
    """The word itself, or a longer one for a kind of it: "Kuchen" in "Geburtstagskuchen", never "Turnen" in
    "Turnbeutel"."""
    return any(word == other or (len(word) >= 4 and other.endswith(word)) for other in others)


def _speaks_of(point: str, known: _Known) -> bool:
    """Is every word of the point there? Only then moss may say that it has it: what it has is not kept again.

    A word like "kaufen" counts only if the other text has such a word too: "Zahnarzt gehen" is the date "Zahnarzt".
    """
    wanted, own = _stems(point), _stems(known.text)
    there = [*own, *_stems(known.around)]
    things = [word for word in wanted if word not in chat_plans._COMMON]
    if any(word in chat_plans._COMMON for word in there):
        things = wanted
    return any(_is_in(word, own) for word in things) and all(_is_in(word, there) for word in things)


def _everything(conn: sqlite3.Connection, member_id: int, now: int) -> list[_Known]:
    """All of it read as this person: steps, plans, dates, stocks, rhythms, reminders, what was noted and thoughts."""
    today, found = _today(now), list[_Known]()

    def day(on: date) -> str:
        return chat_plans.day_words(on, today)

    for _, item in agenda._steps(conn, member_id, today, None):
        on, who = item.on or today, briefing._who(conn, member_id, item, today)
        line = f"{briefing._step(conn, member_id, item)}, bis {day(on)}, {who}"
        found.append(_Known(item.text, line, str(item.number), on, item.title or ""))
    for _, item in agenda._stocks(conn, member_id, today, None):
        line = briefing._stock(item, today).rpartition(", ")[0]  # without the day to order
        found.append(_Known(item.text, line, quote(item.text), item.on))
    for entry in chat_known._current(conn, member_id, now):
        content, label = entry.content, memory.label(entry.content)
        is_open = entry.status == "proposed"
        name, note = f"{entry.id} {quote(label)}", ", noch nicht bestätigt" if is_open else ""
        if isinstance(content, Plan):
            line = f"{name}, {day(content.target_on)}{note}"
            found.append(_Known(label, line, str(entry.id), content.target_on))
            if is_open:
                steps = (step for step in content.steps if step.status == "open")
                found += [_Known(step.text, line, str(entry.id), content.target_on, label) for step in steps]
        elif is_open and not isinstance(content, memory.Word | Fact):
            found.append(_Known(label, f"{name}{note}", quote(label)))
        elif isinstance(content, Rhythm):
            start = today.toordinal()
            terms = agenda._terms(content, start, max(start, content.first_on.toordinal()) + content.every * 31)
            on = date.fromordinal(terms[0]) if terms else None
            line = f"{quote(label)}, regelmäßig" + (f", das nächste Mal {day(on)}" if on else "")
            found.append(_Known(label, line, quote(label), on))
        elif isinstance(content, Fact) and content.kind == "circumstance":  # "Oma" is a name, not something to do
            found.append(_Known(label, f"Notiert: {quote(label)}{note}", quote(label)))
    for one in briefing.appointments(conn, member_id, today, today + thinking.AHEAD):
        at = "" if one.at is None else f" {one.at:%H:%M}"
        line = f"Termin {quote(one.title)}, {day(one.day)}{at}"
        found.append(_Known(one.title, line, quote(one.title), one.day))
    for reminder in chat_known._reminders(conn, member_id, done=False):
        due = datetime.fromtimestamp(reminder.due_at, TZ)
        line = f"Erinnerung {quote(reminder.text)}, {day(due.date())} um {due:%H:%M} Uhr"
        found.append(_Known(reminder.text, line, quote(reminder.text), due.date()))
    for thought in keep.thoughts(conn, member_id):
        line = f"{thought.number} {quote(thought.text)}, schon als Gedanke da"
        found.append(_Known(thought.text, line, str(thought.number)))
    return found


# ---- Kopf leeren -------------------------------------------------------------------------------------------------


def _points(text: str) -> list[str]:
    """Each one once, as it was typed first. What has no letter and no digit falls away."""
    found: dict[str, str] = {}
    for piece in _BETWEEN.split(text):
        point = " ".join(piece.strip(_AROUND).split())
        if chat_plans._words(point):
            found.setdefault(point.casefold(), point)
    return list(found.values())


def _empty_head(conn: sqlite3.Connection, member_id: int, text: str, now: int) -> str:
    points = _points(text)
    if not points:
        return HOW_TEXT
    if len(points) > MOST_POINTS:
        return TOO_MANY_TEXT
    for point in points:
        if len(point) > MOST_CHARS:
            return TOO_LONG_TEXT.format(most=MOST_CHARS, text=_short(point, _SHORT_TITLE))
    try:
        points = [memory._text(point, MOST_CHARS) for point in points]  # as they are stored, and so as they are shown
    except memory.EntryError:
        return SIGN_TEXT
    everything = _everything(conn, member_id, now)
    everything.sort(key=lambda known: known.day or date.max)
    new, hits = [], dict[str, _Known]()
    for point in points:
        found = {known.line: known for known in everything if _speaks_of(point, known)}
        if not found:
            new.append(point)
        for line in list(found)[:MOST_HITS]:
            hits.setdefault(line, found[line])
    lines = _known_lines(len(points) - len(new), len(points), hits, _today(now))
    if new:
        lines.append(f"{'Neu' if hits else 'Das ist alles neu'} für mich: {', '.join(map(quote, new))}.")
    if hits:
        lines.append(_due_line(list(hits.values()), _today(now) + timedelta(days=1)))
    if new:
        chat_facts.stop_asking(conn, member_id, now)  # the last question of moss is the one that counts
        if not confirm.gather(conn, member_id, Gathered("thoughts", tuple(new)), now):
            raise RuntimeError("nothing to ask about")
        lines.append(KEEP_THEM_TEXT)
    return "\n".join(lines)


def _known_lines(known: int, points: int, hits: dict[str, _Known], today: date) -> list[str]:
    if not hits:
        return []
    if known == points:
        head = "Das habe ich schon:"
    else:
        head = f"{_HOW_MANY[known] if known < len(_HOW_MANY) else known} davon habe ich schon:"
    more = len(hits) - MOST_KNOWN
    return [head, *list(hits)[:MOST_KNOWN], *([f"und {more} weitere"] if more > 0 else [])]


def _due_line(hits: Sequence[_Known], tomorrow: date) -> str:
    names = dict.fromkeys(known.name for known in hits if known.day is not None and known.day <= tomorrow)
    return f"Bis morgen fällig: {', '.join(names)}." if names else NOTHING_DUE_TEXT


# ---- the commands for a thought ----------------------------------------------------------------------------------


def _show(thought: Thought, today: date, line: str) -> str:
    """The line of `Was weißt du?`, and what can be done with it."""
    n, lines = thought.number, [line]
    if thought.month is not None and thought.month > today:
        lines.append(f"Ich spreche es {_in_month(thought.month, today)} wieder an.")
    share = "" if thought.is_shared else f" Teilen: gemeinsam {n}."
    lines.append(f"Aufheben: behalte {n}.{share} Planen: plane {n} am … Weg damit: Vergiss {n}.")
    return "\n".join(lines)


def _share(conn: sqlite3.Connection, member_id: int, thoughts: Sequence[Thought]) -> str:
    lines = []
    for one in thoughts:
        name = f"{one.number} {quote(one.text)}"
        if keep.share_thought(conn, member_id, one.number):
            lines.append(f"Geteilt: {name}. Das lest ihr jetzt beide.")
        else:
            lines.append(f"{name} könnt ihr schon beide lesen.")
    return "\n".join(lines)


def _let_go(
    conn: sqlite3.Connection, member_id: int, word: str, numbers: Sequence[int], ours: set[int], now: int
) -> str:
    """`erledigt 57`: the question of `Vergiss 57`. Together with a step nothing happens at all."""
    if len(numbers) == 1:
        chat_facts.stop_asking(conn, member_id, now)
        return chat_known.ask_to_forget(conn, member_id, chat_facts.ForgetWish(entry=numbers[0]), now).text
    thoughts, steps = [n for n in numbers if n in ours], [n for n in numbers if n not in ours]
    are = "ist ein Gedanke, kein Schritt" if len(thoughts) == 1 else "sind Gedanken, keine Schritte"
    if word == "erledigt" and steps:
        ways = [f"erledigt {' '.join(map(str, steps))}"]
    else:
        ways = [f"{word} {n}" for n in steps]
    ways += [f"Vergiss {n}" for n in thoughts]
    return f"{_numbers(thoughts)} {are}. Schreib es getrennt: {', '.join(ways)}."


def _in_month(month: date, today: date) -> str:
    """With its year if the same month comes before."""
    name = parse._MONTHS[month.month - 1].capitalize()
    is_next = (month.year - today.year) * 12 + month.month - today.month < 12
    return f"im {name}" if is_next else f"im {name} {month.year}"


def _month(tail: str, today: date) -> date | None:
    """The first day of the month in "bis Oktober" or "bis Mai 2028", always one that has not begun."""
    words = [w for w in chat_plans._words(tail) if w not in chat_plans._PARTICLES]
    while words and words[0] in _BEFORE_A_MONTH:
        words = words[1:]
    if not 1 <= len(words) <= 2 or words[0] not in _MONTHS:
        return None
    month = _MONTHS[words[0]]
    if len(words) == 1:
        found = date(today.year + (month <= today.month), month, 1)
    elif re.fullmatch(r"20\d\d", words[1], re.ASCII):
        found = date(int(words[1]), month, 1)
    else:
        return None
    return found if found > today else None


def _keep(conn: sqlite3.Connection, member_id: int, thoughts: Sequence[Thought], tail: str, now: int) -> str | None:
    today = _today(now)
    words = [w for w in chat_plans._words(tail) if w not in chat_plans._PARTICLES]
    month = _month(tail, today) if words else None
    if words and month is None:  # "behalte 3 Eier" is a sentence like every other
        is_ours = words[0] in _BEFORE_A_MONTH or words[0] in _MONTHS
        return WHICH_MONTH_TEXT.format(n=thoughts[0].number) if is_ours else None
    when = []
    for one in thoughts:
        # a point of the far view brings its own month
        until = month or (one.month if one.month is not None and one.month > today else None)
        keep.keep_thought(conn, member_id, one.number, until)
        when.append("im nächsten Wochenbriefing" if until is None else _in_month(until, today))
    if len(thoughts) == 1:
        return f"Gut, ich spreche es {when[0]} wieder an."
    said = ", ".join(f"{one.number} {at}" for one, at in zip(thoughts, when, strict=True))
    return f"Gut, ich spreche sie wieder an: {said}."


def _plan(
    conn: sqlite3.Connection,
    member_id: int,
    thought: Thought,
    tail: str,
    now: int,
    engine: Engine | None,
    send_now: Callable[[str], object] | None,
) -> str | None:
    """`plane 57 am Freitag`: an order in the words of the thought, which goes only when its proposal stands."""
    n, words = thought.number, [w for w in chat_plans._words(tail) if w not in chat_plans._PARTICLES]
    day = chat_plans.read_day(tail.lstrip(" :,"), now) if words else chat_plans.DayAsk()
    if isinstance(day, chat_plans.DayAsk) and day.options:
        first, second = (f"plane {n} am {chat_plans._typed_day(one, now)}" for one in day.options)
        return f"Meinst du heute oder in einer Woche? Schreib: {first} oder {second}"
    if isinstance(day, chat_plans.DayAsk):  # "plane 3 Tage Ostsee am 3.7." is an order like every other
        is_ours = not words or words[0] in chat_plans._BEFORE_A_DAY or tail.lstrip().startswith(":")
        return WHICH_DAY_TEXT.format(n=n) if is_ours else None
    said, number = chat_plans.plan_from(
        conn, member_id, thought.text, day.day, not thought.is_shared, now, engine, send_now
    )
    proposal = None if number is None else memory.entry(conn, member_id, number)
    if proposal is None:
        return said
    if thought.is_shared and proposal.private:  # else it would be gone for the other parent without a word
        return f"{said}\n{STAYS_TEXT.format(n=n)}"
    keep.thought_became_plan(conn, member_id, n)
    return said


def _about_a_thought(
    conn: sqlite3.Connection,
    member_id: int,
    text: str,
    now: int,
    engine: Engine | None,
    send_now: Callable[[str], object] | None,
) -> str | None:
    first = chat_plans._FIRST.match(text)
    if first is None:
        return None
    typed = chat_plans.key(first[1])
    word = "behalte" if typed in _KEEP else chat_plans._OPEN.get(typed)
    rest = first[2].lstrip(chat_plans._COPIED + ",.!:")
    if word == "plane":
        m = chat_plans._ONE.match(rest)
        numbers, tail = ([], "") if m is None else ([m[1]], rest[m.end() :])
    elif word == "behalte" or word in _BY_NUMBER:
        numbers, tail = chat_plans._list_of_numbers(rest)
    else:
        return None
    valid = chat_plans._valid(numbers)
    if not valid:
        return None
    seen = {one.number: one for one in keep.thoughts(conn, member_id)}
    ours = [seen[n] for n in valid if n in seen]
    if not ours:
        return None
    if word in ("erledigt", "streiche"):
        is_clean = chat_plans._tail(tail) == "clean"
        return _let_go(conn, member_id, word, valid, set(seen), now) if is_clean else None
    if len(ours) < len(valid):
        return None
    if word == "plane":
        return _plan(conn, member_id, ours[0], tail, now, engine, send_now)
    if word == "behalte":
        return _keep(conn, member_id, ours, tail, now)
    if chat_plans._tail(tail.rstrip("? ") if word == "zeig" else tail) != "clean":  # "gemeinsam 57 Uhr"
        return None
    if word == "gemeinsam":
        return _share(conn, member_id, ours)
    today = _today(now)
    return "\n".join(_show(one, today, chat_known._line(conn, member_id, one, now)) for one in ours)


# ---- where `more` calls this file --------------------------------------------------------------------------------


def claim(
    conn: sqlite3.Connection,
    member_id: int,
    text: str,
    now: int,
    engine: Engine | None,
    send_now: Callable[[str], object] | None,
) -> str | None:
    """The answer to a whole message this file knows by itself. None: not ours."""
    text = chat_plans._start(text)
    emptied = _EMPTY_HEAD.fullmatch(text)
    if emptied is not None:
        return _empty_head(conn, member_id, emptied[1], now)
    return _about_a_thought(conn, member_id, text, now, engine, send_now)


def weekly(conn: sqlite3.Connection, member_id: int, today: date, now: int) -> Part | None:
    """Every thought in two briefings of this parent, then once that moss lets it go. One with a month waits for the
    first Sunday of it; a briefing that is caught up on Monday is still the one of its Sunday."""
    sunday = today - timedelta(days=today.isoweekday() % 7)
    awake = [
        one
        for one in keep.thoughts(conn, member_id)
        if one.state == "kept" and (one.month is None or one.month <= sunday)
    ]
    due, over = [one for one in awake if one.told < TIMES_TOLD], [one for one in awake if one.told == TIMES_TOLD]
    let_go, closing = _closing(over)
    room = MOST_LINES - (closing is not None)
    if len(due) > min(room, MOST_THOUGHTS):
        room = min(room - 1, MOST_THOUGHTS)
    lines = [Line(_weekly_line(one), one.number) for one in due[:room]]
    if len(due) > room:
        lines.append(Line(f"und {len(due) - room} weitere"))
    if not lines and closing is None:
        return None
    heading = None
    if due:
        n = due[0].number
        heading = f"Gedanken. Aufheben: behalte {n}, planen: plane {n} am …, weg damit: Vergiss {n}"

    def sent(shown: tuple[int, ...]) -> None:
        keep.told(conn, member_id, (*shown, *let_go), today)

    return Part(heading, tuple(lines), closing, sent=sent)


def _weekly_line(thought: Thought) -> str:
    whose = ", nur für dich" if not thought.is_shared else ""
    if thought.is_shared and not thought.is_own and thought.origin == "parent":
        whose = ", vom anderen Elternteil"
    return f"{thought.number} {_short(thought.text, _LONG_TITLE)}{whose}"


def _closing(over: Sequence[Thought]) -> tuple[list[int], str | None]:
    """As many as one line can name. The others are let go a week later."""
    numbers, names = list[int](), list[str]()
    for one in over:
        name = _short(one.text, _SHORT_TITLE)
        if len(", ".join((*names, name))) > _LONG_TITLE:
            break
        numbers.append(one.number)
        names.append(name)
    if not names:
        return [], None
    return numbers, f"Losgelassen: {', '.join(names)}. {LET_GO_ONE if len(names) == 1 else LET_GO_MORE}"


def answered(conn: sqlite3.Connection, member_id: int, done: Done, now: int) -> str:
    """The reply after the yes to a question of `confirm.gather`. `more` adds what was left alone."""
    first = done.numbers[0]
    names = ", ".join(f"{n} {quote(text)}" for n, text in zip(done.numbers, done.texts, strict=True))
    if len(done.numbers) == 1:
        where = "Nur du siehst das, am Sonntag steht es im Wochenbriefing."
    else:
        where = "Nur du siehst sie, am Sonntag stehen sie im Wochenbriefing."
    return f"Festgehalten: {names}. {where} Teilen: gemeinsam {first}. Planen: plane {first} am Freitag."
