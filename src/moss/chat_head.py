"""Empty your head: thoughts that are only noted (part W6-1).

- `Kopf leeren: ...` is cut at commas, semicolons and lines, and every point is compared with what the writer may see.
  What only the other parent can see counts as new: the reply is the same as if it were not there.
- In doubt a point is new: it is kept, and what is like it is only named. A thing that counts as known by mistake is
  lost, because the parent lets go of it.
- What moss does not have becomes a thought, after a yes to all of it. Nothing here goes to Claude but `plane 57 ...`
  with a day, which is an order like every other `plane`. The thought goes after the yes to a plan with its
  words.
- A thought that waits for a word ("Beim nächsten Schwimmen: ...") is told by `chat_next`, never in the block here.
- The commands with a number are only ours if it is a thought that this person may see. Every other number goes on.
- moss names what it has found and never says that everything is done.
"""

import re
import sqlite3
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Final, get_args

from moss import (
    agenda,
    briefing,
    chat_facts,
    chat_known,
    chat_over,
    chat_plans,
    confirm,
    keep,
    memory,
    parse,
    structure,
    thinking,
)
from moss.brain import Engine
from moss.briefing import Line, Part
from moss.cli_text import quote
from moss.keep import Done, Thought
from moss.memory import Entry, Fact, Gathered, Plan, Rhythm, Status
from moss.scheduler import TZ
from moss.structure import below, numbered
from moss.visible import is_visible

MOST_POINTS: Final = 20
MOST_CHARS: Final = 200  # of one point
MOST_IN_A_SENTENCE: Final = 3  # new points, more of them are a list
MOST_KNOWN: Final = 10  # lines about what is there already
MOST_HITS: Final = 2  # for one point
TIMES_TOLD: Final = 2  # weekly briefings, then it is let go
_LONG_TITLE: Final = 100  # characters of a thought in a weekly line, and of all that are let go in one
_SHORT_TITLE: Final = 40

HOW_TEXT: Final = "Schreib alles in eine Nachricht, vorne diese zwei Wörter und Kommas dazwischen: Kopf leeren: …"
TOO_MANY_TEXT: Final = (
    f"Das ist mir zu viel auf einmal, höchstens {MOST_POINTS} Punkte gehen. Schick erst die eine "
    "Hälfte, sag ja, dann die andere."
)
TOO_LONG_TEXT: Final = "Ein Punkt ist zu lang, höchstens {most} Zeichen: {text}"
SIGN_TEXT: Final = "Ein Zeichen darin kann ich nicht speichern: {text} Schreib diesen Punkt bitte ohne."
NOTHING_DUE_TEXT: Final = "Bis morgen ist davon nichts fällig, soweit ich weiß."
NO_REMINDER_TEXT: Final = (
    "An einen Gedanken erinnere ich dich nicht. Dafür schreib zum Beispiel: Erinnere mich morgen um 8 an …"
)
KEEP_THEM_TEXT: Final = "Soll ich das Neue festhalten?"
WHICH_MONTH_TEXT: Final = "Bis zu welchem Monat? Schreib zum Beispiel: behalte {n} bis Oktober"
WHICH_DAY_TEXT: Final = "An welchem Tag? Schreib: plane {n} am …"
BECOMES_TEXT: Final = "Nach dem Ja wird aus dem Gedanken {n} dieser Plan."
NOT_ALL_TEXT: Final = "{n} bleibt als Gedanke stehen, weil nicht alles davon im Vorschlag steht."
STAYS_TEXT: Final = "{n} bleibt als Gedanke bei euch beiden stehen."
NO_MONTH_TEXT: Final = "{n} wartet auf {word}, nicht auf einen Monat. {nothing}"
FOR_BOTH_TEXT: Final = "Aufgehoben für euch beide: {names}. Weg damit: Vergiss {n}"
KEPT_ALREADY_TEXT: Final = "{names} ist schon für euch beide aufgehoben."
NO_THOUGHTS_TEXT: Final = "Gerade habe ich keinen Gedanken. Neue: Kopf leeren: …"
SUNDAY_TEXT: Final = "Sonntags sage ich dir, wie viele Gedanken warten."

_HOW_MANY: Final = ("", "Eins", "Zwei", "Drei", "Vier", "Fünf", "Sechs", "Sieben", "Acht", "Neun", "Zehn", "Elf")
_EMPTY_HEAD: Final = re.compile(r"kopf[\s-]*(?:leeren\b|leer\s*(?=:|\W*\Z))[\s:.,;!–-]*(.*)", re.IGNORECASE | re.DOTALL)
# "Guten Morgen! Kopf leeren: ...", "Kopf bitte ausleeren: ...": a list that was meant for moss alone, so moss says how
# it is written. The colon is not the one of a clock time.
_NEARLY: Final = re.compile(r"\bkopf\W+(?:\w+\W+){0,3}?\w*leer(?:e|en|t)?\b", re.IGNORECASE)
_NEARLY_WITHIN: Final = 40  # characters
_COLON_SOON: Final = re.compile(r"[^\w:]*(?:\w+[^\w:]+){0,2}\w*\s*:(?!\d\d\b)")
_BETWEEN: Final = re.compile(r"[;\n\r]|,(?!\d)|(?<!\d),")  # not the comma in "1,5 Liter"
_BOX: Final = re.compile(r"[\s•*–-]*(?:\[[ xX]?\]|[☐☑☒□])\s*")
_COUNT: Final = re.compile(rf"\s*(\d{{1,2}})[.)]\s+(?!(?:{chat_plans._MONTH_WORD})\b)", re.IGNORECASE)  # "3. Mai"
_AROUND: Final = " \t\u00a0.…•*–-"
_KEEP: Final = frozenset(("behalte", "behalt"))
# Without them a point is still the same. "ohne", "nicht" and "und" say something.
_SMALL_WORDS: Final = frozenset(
    """der die das den dem des ein eine einen einem einer eines am im in ins an ans auf aus bei beim bis mit nach von
    vom vor zu zum zur fuer um ueber""".split()
)
_TIME_WORDS: Final = frozenset(map(chat_plans.key, (*parse._PARTS, *parse._DAY_OFFSET, *parse._WEEKDAYS)))
_AN_HOUR: Final = re.compile(rf"\b(?:um|ab|gegen|halb) (?:{'|'.join(parse._NUMBER_OF)})\b", re.IGNORECASE)
_TIME_FIRST: Final = _TIME_WORDS | frozenset(
    """am an im in vom von ab bis zum zur auf um fuer mit gegen vor nach seit anfang mitte ende irgendwann bald spaeter
    demnaechst""".split()
)
_ALL_THOUGHTS: Final = re.compile(r"zeige? (?:mir )?(?:bitte )?(?:alle |meine |unsere |die )?gedanken", re.IGNORECASE)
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
    """Something this person may see. `text` is what it says itself, `line` what is told of it in the list, and `beside`
    the same in a sentence, where a title has its marks. `name` stands for it among the things that are due.
    `is_sure`: moss really has it, a proposal can still be refused. `sleeps`: moss will not speak of it by itself."""

    text: str
    line: str
    name: str
    day: date | None = None
    is_sure: bool = True
    sleeps: bool = False
    beside: str = ""  # "": as `line`


def _names_a_time(point: str, cut: chat_plans._Cut) -> bool:
    words = chat_plans._words(point)
    return (
        cut.day is not None
        or _AN_HOUR.search(point) is not None
        or any(word in _TIME_WORDS or parse.names_time(word) for word in words)
    )


def _is_known(cut: chat_plans._Cut, known: _Known) -> bool:
    """`cut`: the point and its day. Only whole words, and all but the small ones must be there. A day in the point is
    the one of the thing: a clock time, or a day moss does not read, is never known."""
    wanted = {*chat_plans._words(cut.text)} - _SMALL_WORDS
    there = {*chat_plans._words(known.text)}
    if not known.is_sure or not wanted or not wanted <= there:
        return False
    if (there - wanted) & chat_plans._DENIAL:  # "Ben mag keine Nüsse" is not "Nüsse"
        return False
    return cut.day is None or (isinstance(cut.day, chat_plans.Day) and not cut.day.clock and cut.day.day == known.day)


def _nearest(point: str, everything: Sequence[_Known]) -> _Known | None:
    """The one that shares the most words, without those like "kaufen" that say little; of these the shortest."""
    wanted, best, found = {*chat_plans._stems(point)} - chat_plans._COMMON, (0, 0), None
    for known in everything:
        there = {*chat_plans._stems(known.text)}
        score = (len(wanted & there), -len(there))
        if score[0] and (found is None or score > best):
            best, found = score, known
    return found


def _everything(conn: sqlite3.Connection, member_id: int, now: int) -> list[_Known]:
    """All of it read as this person: steps, plans, dates, stocks, rhythms, reminders, what was noted and thoughts."""
    today, found = _today(now), list[_Known]()

    def day(on: date) -> str:
        return chat_plans.day_words(on, today)

    for _, item in agenda._steps(conn, member_id, today, None):
        on = item.on or today
        after = f", bis {day(on)}{briefing._doer(conn, member_id, item, today)}"
        line, beside = (
            briefing._step(conn, member_id, item, after, named=named)
            for named in (chat_plans.in_a_list, chat_plans.in_a_sentence)
        )
        found.append(_Known(item.text, line, str(item.number), on, beside=beside))
    for _, item in agenda._stocks(conn, member_id, today, None):
        line = briefing._stock(item, today).rpartition(", ")[0]  # without the day to order
        found.append(_Known(item.text, line, quote(item.text), item.on))
    for entry in chat_known._current(conn, member_id, now):
        content, label = entry.content, memory.label(entry.content)
        is_open = entry.status == "proposed"
        note = ", noch nicht bestätigt" if is_open else ""
        if isinstance(content, Plan):
            line, beside = (
                numbered(f"{named(label, content)}, {day(content.target_on)}{note}", entry.id)
                for named in (chat_plans.in_a_list, chat_plans.in_a_sentence)
            )
            texts = [label, *(step.text for step in content.steps if is_open and step.status == "open")]
            found += [
                _Known(text, line, str(entry.id), content.target_on, not is_open, beside=beside) for text in texts
            ]
        elif is_open and not isinstance(content, memory.Word | Fact):
            found.append(_Known(label, numbered(f"{quote(label)}{note}", entry.id), quote(label), is_sure=False))
        elif isinstance(content, Rhythm):
            start = today.toordinal()
            terms = agenda._terms(content, start, max(start, content.first_on.toordinal()) + content.every * 31)
            on = date.fromordinal(terms[0]) if terms else None
            line = f"{quote(label)}, regelmäßig" + (f", das nächste Mal {day(on)}" if on else "")
            found.append(_Known(label, line, quote(label), on))
        elif isinstance(content, Fact) and content.kind == "circumstance":  # "Oma" is a name, not something to do
            found.append(_Known(label, f"Notiert: {quote(label)}{note}", quote(label), is_sure=not is_open))
    for one in briefing.appointments(conn, member_id, today, today + thinking.AHEAD):
        at = "" if one.at is None else f" {one.at:%H:%M}"
        line, beside = (
            f"Termin {title}, {day(one.day)}{at}" for title in (briefing._plain(one.title), quote(one.title))
        )
        found.append(_Known(one.title, line, quote(one.title), one.day, beside=beside))
    for reminder in chat_known._reminders(conn, member_id, done=False):
        due = datetime.fromtimestamp(reminder.due_at, TZ)
        line = f"Erinnerung {quote(reminder.text)}, {day(due.date())} um {due:%H:%M} Uhr"
        found.append(_Known(reminder.text, line, quote(reminder.text), due.date()))
    for thought in keep.thoughts(conn, member_id):
        if thought.is_report:  # what is done is no reason to let go of something like it
            line = chat_known._short(conn, member_id, thought, now)
            found.append(_Known(thought.text, line, str(thought.number), is_sure=False))
            continue
        n, sleeps, state = thought.number, _sleeps(thought), ", schon als Gedanke da"
        if sleeps:
            way = "festhalten" if thought.state == "offered" else "wieder aufnehmen"
            state = f"{_state(thought)}, {way}: behalte {n}"
        written = int(datetime.combine(thought.day, time(12), TZ).timestamp())  # "morgen" is the day after that one
        named = chat_plans._cut_day(thought.text, written).day
        on = named.day if isinstance(named, chat_plans.Day) else None
        line = numbered(f"{briefing._plain(thought.text)}{state}", n)
        found.append(_Known(thought.text, line, str(n), on, sleeps=sleeps))
    return found


def _sleeps(thought: Thought) -> bool:
    """Let go, or a point of the far view that nobody has kept: it does not come back by itself. One that waits for a
    word is told once, or each time."""
    if thought.word is not None:
        return thought.told > 0 and not thought.is_always
    return thought.state == "offered" or thought.told > TIMES_TOLD


def at_word(thought: Thought) -> str:
    """ "beim nächsten „Schwimmen“", or nothing if it waits for no word."""
    if thought.word is None:
        return ""
    return f"{'jedes Mal bei' if thought.is_always else 'beim nächsten'} {quote(thought.word)}"


def _state(thought: Thought) -> str:
    if thought.word is not None:
        return ", schon genannt" if _sleeps(thought) else ""
    if thought.state == "offered":
        return ", noch nicht festgehalten"
    return ", losgelassen" if thought.told > TIMES_TOLD else ""


# ---- Kopf leeren -------------------------------------------------------------------------------------------------


def _points(text: str) -> list[str]:
    """Each one once, as it was typed first. What has no letter and no digit falls away."""
    pieces = [_BOX.sub("", piece, count=1) if _BOX.match(piece) else piece for piece in _BETWEEN.split(text)]
    counts = [int(m[1]) for piece in pieces if (m := _COUNT.match(piece))]
    if len(counts) > 1 and counts == list(range(counts[0], counts[0] + len(counts))):  # not "1. Klasse anmelden"
        pieces = [_COUNT.sub("", piece, count=1) if _COUNT.match(piece) else piece for piece in pieces]
    found: dict[str, str] = {}
    for piece in pieces:
        point = " ".join(piece.strip(_AROUND).split())
        if point[-1:].isdecimal() and piece.rstrip().endswith("."):  # "am 3.2."
            point += "."
        if {*chat_plans._words(point)} - chat_plans._PARTICLES:  # "Kopf leeren bitte"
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
    for n, point in enumerate(points):
        try:
            points[n] = memory._text(point, MOST_CHARS)  # as it is stored, and so as it is shown
        except memory.EntryError:
            seen = "".join(c for c in point if is_visible(c))
            return SIGN_TEXT.format(text=_short(seen, _SHORT_TITLE))
    everything = _everything(conn, member_id, now)
    everything.sort(key=lambda known: (not known.sleeps, known.day or date.max))  # with a command to type: always named
    new, near, hits = [], dict[str, _Known](), dict[str, _Known]()
    cuts = {point: chat_plans._cut_day(point, now) for point in points}  # slow: once for each, not for each known thing
    for point in points:
        found = {known.line: known for known in everything if _is_known(cuts[point], known)}
        for line in list(found)[:MOST_HITS]:
            hits.setdefault(line, found[line])
        if not found:
            new.append(point)
            like = _nearest(point, everything)
            if like is not None:
                near[point] = like
    known, lines = _known_part(len(points) - len(new), len(points), hits), list[str]()
    news = structure.Part("", [])
    if new:
        head = f"{'Neu' if hits else 'Das ist alles neu'} für mich"
        is_list = len(new) > MOST_IN_A_SENTENCE
        named = [
            (chat_plans.unmarked if is_list else quote)(one)
            + (f" (ähnlich: {near[one].beside or near[one].line})" if one in near else "")
            for one in new
        ]
        if is_list:
            news = structure.Part(head, named)
        else:
            lines.append(f"{head}: {', '.join(named)}.")
    has_time = any(_names_a_time(point, cuts[point]) for point in new)
    due = _due_line([*hits.values(), *near.values()], _today(now) + timedelta(days=1))
    if due is not None:
        lines.append(due)
    elif hits and not near and not has_time:
        lines.append(NOTHING_DUE_TEXT)
    if has_time:
        lines.append(NO_REMINDER_TEXT)
    if new:
        chat_facts.stop_asking(conn, member_id, now)  # the last question of moss is the one that counts
        if not confirm.gather(conn, member_id, Gathered("thoughts", tuple(new)), now):
            raise RuntimeError("nothing to ask about")
        lines.append(KEEP_THEM_TEXT)
    return structure.message("", [known, news, "\n".join(lines)])


def _known_part(known: int, points: int, hits: dict[str, _Known]) -> structure.Part:
    if known == points:
        head = "Das habe ich schon"
    else:
        head = f"{_HOW_MANY[known] if known < len(_HOW_MANY) else known} davon habe ich schon"
    ordered = sorted(hits, key=lambda line: not hits[line].sleeps)
    most = max(MOST_KNOWN, sum(known.sleeps for known in hits.values()))
    more = len(hits) - most
    return structure.Part(head, [*ordered[:most], *([f"und {more} weitere"] if more > 0 else [])])


def _due_line(hits: Sequence[_Known], tomorrow: date) -> str | None:
    names = dict.fromkeys(known.name for known in hits if known.day is not None and known.day <= tomorrow)
    return f"Bis morgen fällig: {', '.join(names)}." if names else None


# ---- the commands for a thought ----------------------------------------------------------------------------------


def _show(thought: Thought, today: date, line: str) -> str:
    """The line of `Was weißt du?`, and what can be done with it."""
    n, lines = thought.number, [line]
    if thought.is_report:
        return f"{line}\nPlanen: plane {n} am … Weg damit: Vergiss {n}."
    if thought.month is not None and thought.month > today:
        lines.append(f"Ich spreche es {_in_month(thought.month, today)} wieder an.")
    keeps = [] if thought.word is not None and not _sleeps(thought) else [f"Aufheben: behalte {n}."]
    share = [] if thought.is_shared else [f"Teilen: gemeinsam {n}."]
    lines.append(" ".join([*keeps, *share, f"Planen: plane {n} am … Weg damit: Vergiss {n}."]))
    return below(*lines)


def _share(conn: sqlite3.Connection, member_id: int, thoughts: Sequence[Thought]) -> str:
    lines = []
    for one in thoughts:
        name = numbered(quote(one.text), one.number)
        if keep.share_thought(conn, member_id, one.number):
            word = f", {at_word(one)}" if one.word is not None else ""  # the other parent reads it too from now on
            lines.append(f"Geteilt: {name}{word}. Das lest ihr jetzt beide.")
        else:
            lines.append(f"{name} könnt ihr schon beide lesen.")
    return below(*lines)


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
        if not is_ours:
            return None
    if (report := next((one for one in thoughts if one.is_report), None)) is not None:
        return KEPT_ALREADY_TEXT.format(names=numbered(quote(report.text), report.number))
    waiting = next((one for one in thoughts if one.word is not None), None)
    if words and waiting is not None and waiting.word is not None:
        return NO_MONTH_TEXT.format(n=waiting.number, word=quote(waiting.word), nothing=chat_plans.NOTHING_CHANGED)
    if words and month is None:
        return WHICH_MONTH_TEXT.format(n=thoughts[0].number)
    when = []
    for one in thoughts:
        # a point of the far view brings its own month
        until = month or (one.month if one.month is not None and one.month > today else None)
        keep.keep_thought(conn, member_id, one.number, until)
        soon = at_word(one) or "im nächsten Wochenbriefing"
        when.append(soon if until is None else _in_month(until, today))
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
    """`plane 57 am Freitag`: an order in the words of the thought. It goes only after the yes, and only if all of it
    stands in the plan (`_settle`)."""
    n, words = thought.number, [w for w in chat_plans._words(tail) if w not in chat_plans._PARTICLES]
    day = chat_plans.read_day(tail.lstrip(" :,"), now) if words else chat_plans.DayAsk()
    if isinstance(day, chat_plans.DayAsk) and day.options:
        first, second = (f"plane {n} am {chat_plans._typed_day(one, now)}" for one in day.options)
        return f"Meinst du heute oder in einer Woche? Schreib: {first} oder {second}"
    if isinstance(day, chat_plans.DayAsk):
        return WHICH_DAY_TEXT.format(n=n) if _wants_a_day(words, tail, now) else None
    said, numbers = chat_plans.plan_from(
        conn, member_id, thought.text, day.day, not thought.is_shared, now, engine, send_now
    )
    plans = [entry for number in numbers if (entry := memory.entry(conn, member_id, number)) is not None]
    if not plans:
        return said
    whole = [entry for entry in plans if _holds(entry, thought.text)]
    linked = [entry for entry in whole if not (thought.is_shared and entry.private)]
    for entry in linked:
        memory.set_marker(conn, f"thought-{entry.id}", str(n))
    # only a private one for a shared thought: else it would be gone for the other parent without a word
    text = BECOMES_TEXT if linked else STAYS_TEXT if whole else NOT_ALL_TEXT
    return below(said, text.format(n=n))


def _wants_a_day(words: Sequence[str], tail: str, now: int) -> bool:
    """Is `plane 57 ...` about the thought, only without a day that moss can read? "plane 3 Tage Ostsee am 3.7." and
    "plane 2 Kuchen am Freitag" count something and are orders like every other."""
    if not words or tail.lstrip().startswith(":") or words[0] in _TIME_FIRST or words[0] in _MONTHS:
        return True
    if words[0] in chat_plans._COUNTED:
        return False
    if chat_plans._WHICH_WEEK.fullmatch(words[0]) or parse.names_time(words[0]):
        return True
    return not chat_plans._words(chat_plans._cut_day(tail, now).text)


def _holds(entry: Entry, text: str) -> bool:
    """Does all of the text stand in the title or in one step?"""
    if not isinstance(entry.content, Plan):
        return False
    wanted = re.compile(rf"(?<!\w){re.escape(' '.join(text.split()).casefold())}(?!\w)")
    texts = (entry.content.title, *(step.text for step in entry.content.steps))
    return any(wanted.search(" ".join(one.split()).casefold()) for one in texts)


def _links(conn: sqlite3.Connection, member_id: int) -> list[tuple[Entry, int]]:
    """The plans that were made from a thought, with its number. Also of a thought this person may not see."""
    plans = (e for status in get_args(Status) for e in memory.entries(conn, member_id, "plan", status))
    return [(e, int(number)) for e in plans if (number := memory.marker(conn, f"thought-{e.id}")) is not None]


def _became_plans(links: Sequence[tuple[Entry, int]], thoughts: Sequence[Thought]) -> set[int]:
    """The thoughts whose words stand in a plan that has got its yes."""
    seen = {one.number: one for one in thoughts}
    return {
        n
        for entry, n in links
        if entry.status in ("active", "done")
        and n in seen
        and _holds(entry, seen[n].text)
        and not (seen[n].is_shared and entry.private)
    }


def _settle(conn: sqlite3.Connection, member_id: int, now: int) -> None:
    """After a yes the thought goes. A link that can lead to nothing any more goes too, but only for its writer: the
    other parent cannot tell a private thought from one that is gone."""
    links = _links(conn, member_id)
    if not links:
        return
    thoughts = keep.thoughts(conn, member_id)
    planned = _became_plans(links, thoughts)
    for number in planned:
        keep.thought_became_plan(conn, member_id, number)
    there = {one.number for one in thoughts} - planned
    for entry, number in links:
        if number in planned or (
            entry.created_by == member_id and (number not in there or not memory.is_open(entry, now))
        ):
            memory.clear_marker(conn, f"thought-{entry.id}")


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


def _is_nearly(text: str) -> bool:
    nearly = _NEARLY.search(text[:_NEARLY_WITHIN])
    return nearly is not None and _COLON_SOON.match(text[nearly.end() :][:_NEARLY_WITHIN]) is not None


def is_about_the_head(text: str) -> bool:
    """`Kopf leeren: ...`, also nearly, or the thoughts themselves. Decided by the text alone."""
    text = chat_plans._start(text)
    if _ALL_THOUGHTS.fullmatch(" ".join(text.split()).rstrip(" .!?")) or _EMPTY_HEAD.fullmatch(text):
        return True
    first = chat_plans._FIRST.match(text)
    is_kept = first is not None and chat_plans.key(first[1]) in _KEEP and first[2].lstrip(" :")[:1].isdecimal()
    return is_kept or _is_nearly(text)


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
    _settle(conn, member_id, now)  # the yes was a message before this one
    text = chat_plans._start(text)
    if _ALL_THOUGHTS.fullmatch(" ".join(text.split()).rstrip(" .!?")):
        thoughts = keep.thoughts(conn, member_id)
        named = (
            chat_known._short(conn, member_id, one, now)
            if one.is_report
            else _line(one, after=(f", {at_word(one)}" if at_word(one) else "") + _state(one))
            for one in thoughts
        )
        return chat_known.listed("Gedanken", [*named]) or NO_THOUGHTS_TEXT
    emptied = _EMPTY_HEAD.fullmatch(text)
    if emptied is not None:
        return _empty_head(conn, member_id, emptied[1], now)
    if _is_nearly(text):
        return HOW_TEXT
    return _about_a_thought(conn, member_id, text, now, engine, send_now)


def weekly(conn: sqlite3.Connection, member_id: int, today: date, now: int) -> Part | None:
    """Only how many wait, and the command that shows them. Every thought counts in two briefings of this parent, then
    moss says once that it lets it go. One with a month waits for the first Sunday of it; a briefing that is caught up
    on Monday is still the one of its Sunday."""
    sunday = today - timedelta(days=today.isoweekday() % 7)
    thoughts = keep.thoughts(conn, member_id)
    planned = _became_plans(_links(conn, member_id), thoughts)
    awake = [
        one
        for one in thoughts
        if one.state == "kept" and one.word is None and not one.is_report and one.number not in planned
        if one.month is None or one.month <= sunday
        if one.told <= TIMES_TOLD
    ]
    if not awake:
        return None
    n, over = len(awake), sum(one.told == TIMES_TOLD for one in awake)
    text = f"{n} {'Gedanke wartet' if n == 1 else 'Gedanken warten'}, ansehen: zeig Gedanken"
    if over:
        which = f"Die {over} ältesten davon" if 1 < over < n else "Den ältesten davon" if over < n else ""
        which = which or ("Ihn" if n == 1 else "Sie alle")
        text = f"{text}. {which} spreche ich danach nicht mehr an."
    return Part(None, (Line(text),), sent=lambda shown: keep.told(conn, member_id, (o.number for o in awake), today))


def _line(thought: Thought, most: int = _LONG_TITLE, after: str = "") -> str:
    whose = ", nur für dich" if not thought.is_shared else ""
    if thought.is_shared and not thought.is_own and thought.origin == "parent":
        whose = ", vom anderen Elternteil"
    return numbered(f"{_short(thought.text, most)}{whose}{after}", thought.number)


def answered(conn: sqlite3.Connection, member_id: int, done: Done, now: int) -> str:
    """The reply after the yes to a question of `confirm.gather`. `more` adds what was left alone."""
    first = done.numbers[0]
    names = ", ".join(numbered(quote(text), n) for n, text in zip(done.numbers, done.texts, strict=True))
    if any(one.is_report for one in keep.thoughts(conn, member_id) if one.number == first):
        is_open = any(map(chat_over.is_still_to_do, done.texts))
        plan = f". Planen: plane {first} am Freitag" if is_open else ""
        return f"{FOR_BOTH_TEXT.format(names=names, n=first)}{plan}"
    where = f"Nur du siehst {'das' if len(done.numbers) == 1 else 'sie'}. {SUNDAY_TEXT}"
    return f"Notiert: {names}. {where} Teilen oder planen geht auch: zeig {first}"
