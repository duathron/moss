"""What moss knows, and forgetting it (part V9): `Was weißt du?` and `Vergiss …`.

- Everything is read as the parent who asks: `memory` gives only what this person may see, and only that is counted. A
  number of the other parent's private entry gets the same reply as one that does not exist.
- Nothing is deleted here. A command ends in the short question of `confirm.ask`, which names what `memory.goes_along`
  says will go too, and what stays with the name in it. Only `confirm.answer` deletes, after the yes.
- Whenever a name goes (`_names_going`), the question says that it can go to Claude again, and the ten minutes of
  `chat_family` begin. moss does not look whether something else still hides it.
- If Claude understood the wish, moss puts no question but names the command: a `ja` that was typed while Claude was
  thinking must not delete anything.
- Thoughts, absences and closing times (`keep`, part W6-0) have numbers of the same row. Their question is the one of
  `confirm.gather`; everything else is the same.
- What a parent has said of an appointment (part W8-2) has numbers of its own and is called "Termin N". It goes without
  a question: it came without one, and the calendar still has the appointment.
"""

import re
import sqlite3
from collections.abc import Callable, Collection, Mapping, Sequence
from datetime import date, datetime, timedelta
from types import MappingProxyType
from typing import Final, Literal, NamedTuple, get_args

from moss import (
    briefing,
    chat_facts,
    chat_family,
    chat_plans,
    cli_text,
    confirm,
    keep,
    leakcheck,
    memory,
    store,
    structure,
)
from moss.cli_text import quote
from moss.keep import Absence, Closure, Done, SaidDate, Thought
from moss.memory import Entry, Fact, Gathered, Goes, Gone, Kind, OwnReminder, Plan, Status, Stock, Word
from moss.scheduler import TZ
from moss.structure import Part, below, message, numbered

MOST_NAMES: Final = 5  # in one line of the overview
MOST_LINES: Final = 15
_NOT_YET: Final = "Noch nicht bestätigt"

type Kept = Thought | Absence | Closure
type Hit = Entry | OwnReminder | Kept

RULE_TEXT: Final = "Eure Regel: {text}."
CHANGE_RULE_TEXT: Final = "Ändern: Vergiss {number}, dann Regel: … mit dem neuen Satz."
HISTORY_TEXT: Final = (
    "Verlauf: Ich weiß, wann Schritte erledigt, gestrichen oder verschoben wurden, dazu alte "
    "Zählungen und Fußmaße. Wer es war, merke ich mir nicht. Vergiss … löscht ihn mit."
)
# Always the same, whatever the journey has changed: the other parent may ask as well, and a step can be private.
SEEN_DAYS: Final = 366  # so far back and ahead a title counts as read by both
ABSENCE_GOES_TEXT: Final = "Notiz und Angebote gehen mit. Verschobene Tage bleiben, wie sie sind."
GONE_TEXT: Final = "Vergessen: {name}."
ANSWERS_TEXT: Final = "Zu {plans} habe ich {whose} Antworten aufgehoben. Ansehen: zeig {number}."
WAITING_TEXT: Final = "Wartet auf andere: {n}."
ANSWERS_STAY_TEXT: Final = "Antworten dazu bleiben bei {number}."
OFFERS_END_TEXT: Final = "Nicht mehr angeboten: {numbers}."

# The lines of the overview in their order: what stands in front, and the word that asks for all of it with numbers.
_LINES: Final = {
    "person": ("Familie", "Familie"),
    "animal": ("Tiere", "Tiere"),
    "place": ("Adresse", "Adresse"),
    "institution": ("Kita und Schule", "Kita"),
    "practice": ("Praxen", "Praxen"),
    "circumstance": ("Umstände", "Umstände"),
    "rule": ("Regeln", "Regeln"),
    "rhythm": ("Regelmäßig", "Rhythmen"),
    "stock": ("Vorräte", "Vorräte"),
    "plan": ("Vorhaben", "Vorhaben"),
    "word": ("Normale Wörter", "Wörter"),
    "thought": ("Gedanken", "Gedanken"),
    "absence": ("Unterwegs", "Unterwegs"),
    "closure": ("Betreuung", "Betreuung"),
}
_REMINDERS: Final = ("erinnerung", "erinnerungen")
# Written as `chat_facts._key` writes them. The word in `_LINES` is one of them.
_GROUP_OF: Final = {
    **dict.fromkeys(("familie", "personen", "leute", "kinder", "eltern", "namen"), "person"),
    **dict.fromkeys(("tiere", "tier", "haustier", "haustiere"), "animal"),
    **dict.fromkeys(("adresse", "adressen", "orte", "ort", "strasse", "wohnort"), "place"),
    **dict.fromkeys(("kita", "kitas", "schule", "schulen", "einrichtung", "einrichtungen"), "institution"),
    "kita und schule": "institution",
    **dict.fromkeys(("praxen", "praxis", "aerzte", "arzt"), "practice"),
    **dict.fromkeys(("umstaende", "umstand"), "circumstance"),
    **dict.fromkeys(("regeln", "regel"), "rule"),
    **dict.fromkeys(("rhythmen", "rhythmus", "regelmaessiges", "regelmaessig"), "rhythm"),
    **dict.fromkeys(("vorraete", "vorrat"), "stock"),
    **dict.fromkeys(("vorhaben", "plaene", "plan"), "plan"),
    **dict.fromkeys(("woerter", "wort", "normale woerter"), "word"),
    **dict.fromkeys(("gedanken", "gedanke"), "thought"),
    **dict.fromkeys(("unterwegs", "abwesenheiten", "abwesenheit", "reisen", "reise"), "absence"),
    **dict.fromkeys(("betreuung", "schliesszeiten", "schliesszeit"), "closure"),
}

_DATES: Final = ("termin", "termine", "geaenderte termine", "termin aenderungen", "terminaenderungen")
_ONE_DATE: Final = re.compile(r"termin (.+?)(?: am (\d{1,2})\.(\d{1,2})\.?(\d{4})?)?", re.IGNORECASE)
DATE_GONE_TEXT: Final = "Vergessen, was zu {name} gesagt war. Es gilt wieder, was im Kalender steht."

# Since wave 6. A plan can have been called like one of them before, so these words are looked up as a name too.
_NEW_GROUPS: Final = ("rule", "thought", "absence", "closure")


def _words(text: str) -> str:
    """The words of a text with a space around each: a name is found only as whole words, never in "Miau"."""
    keys = (chat_facts._key(word) for word in re.findall(r"\w+", text))
    return f" {' '.join('herr' if key == 'herrn' else key for key in keys)} "


def _group(hit: Entry | Kept, rules: Collection[int]) -> str:
    if not isinstance(hit, Entry):
        return _what(hit)
    if hit.id in rules:
        return "rule"
    return hit.content.kind if isinstance(hit.content, Fact) else hit.kind


def _what(kept: Kept) -> Literal["thought", "absence", "closure"]:
    return "thought" if isinstance(kept, Thought) else "absence" if isinstance(kept, Absence) else "closure"


def _number(hit: Hit) -> int:
    return hit.id if isinstance(hit, Entry | OwnReminder) else hit.number


def _kept(conn: sqlite3.Connection, member_id: int, today: date = date.min) -> list[Kept]:
    """What `keep` has for this parent. Journeys and closing times only if they are not over on this day."""
    return [
        *keep.thoughts(conn, member_id),
        *keep.absences(conn, member_id, today, date.max),
        *keep.closures(conn, member_id, today),
    ]


def _all(conn: sqlite3.Connection, member_id: int) -> list[Entry]:
    """Everything this parent may see, whatever became of it: the valid entries first, then the proposals."""
    order: tuple[Status, ...] = ("active", "proposed", "done", "rejected")
    return [e for status in order for kind in get_args(Kind) for e in memory.entries(conn, member_id, kind, status)]


def _current(conn: sqlite3.Connection, member_id: int, now: int) -> list[Entry]:
    return [e for e in _all(conn, member_id) if e.status == "active" or memory.is_open(e, now)]


def _reminders(conn: sqlite3.Connection, member_id: int, *, done: bool) -> list[OwnReminder]:
    """One for each text: `später` makes copies, and they are forgotten together. The first one that is still due."""
    found: dict[str, OwnReminder] = {}
    for reminder in sorted(memory.own_reminders(conn, member_id), key=lambda r: r.done):
        if done or not reminder.done:
            found.setdefault(reminder.text, reminder)
    return list(found.values())


# ---- what was said of appointments -------------------------------------------------------------------------------


class _Date(NamedTuple):
    """An appointment as it stands in the calendar."""

    title: str
    day: date


def _changed_dates(conn: sqlite3.Connection, member_id: int) -> list[_Date]:
    """One for each appointment: it can stand in two calendars."""
    return list(dict.fromkeys(_Date(one.title, one.old_on) for one in keep.said_dates(conn, member_id)))


def _said_dates(conn: sqlite3.Connection, member_id: int) -> list[_Date]:
    """What somebody has said anything of, also only who goes."""
    goes = [_Date(one.title, one.day) for one in keep.goes(conn, member_id) if one.who != "nobody"]
    return sorted({*_changed_dates(conn, member_id), *goes}, key=lambda one: (one.day, one.title))


def _parent(conn: sqlite3.Connection, member_id: int, other: int | None) -> str:
    return (None if other is None else chat_plans._first_name(conn, member_id, other)) or "der andere Elternteil"


def who_said(conn: sqlite3.Connection, member_id: int, one: SaidDate) -> str:
    return "hast du gesagt" if one.member_id == member_id else f"sagt {_parent(conn, member_id, one.member_id)}"


def said_of(conn: sqlite3.Connection, member_id: int, found: briefing.Appointment, today: date | None = None) -> str:
    """ "fällt aus, sagt Anna", or "". Only what was said of a calendar that this parent sees."""
    said = (one for one in keep.said_dates(conn, member_id) if (one.title, one.old_on) == (found.title, found.day))
    one = next(said, None)
    moved_to = None if one is None else one.new_on
    goes = who_goes(conn, member_id, found.title, found.day, today, moved_to=moved_to)
    if one is None:
        return goes
    if one.new_on is None:
        what = "fällt aus"
    else:
        clock = "" if one.new_at is None else f" um {one.new_at:%H:%M} Uhr"
        day = "" if one.new_on == one.old_on else f" {chat_plans.day_words(one.new_on, today or one.old_on)}"
        what = f"jetzt{day}{clock}"
    return "; ".join(filter(None, (f"{what}, {who_said(conn, member_id, one)}", goes)))


_GOES: Final = {  # for the one who reads it, for the other parent, for both
    "go": ("gehst hin", "geht hin", "geht beide hin"),
    "bring": ("bringst hin", "bringt hin", "bringt beide hin"),
    "do": ("übernimmst das", "übernimmt das", "übernehmt das beide"),
}
_STAYS: Final = ("", "bei den Kindern", "zu Hause")


def goes_text(conn: sqlite3.Connection, member_id: int, one: Goes) -> str:
    """ "du gehst hin, Jonas bleibt bei den Kindern", or "" if nobody is entered."""
    mine, theirs, both = _GOES[one.how]
    if one.who == "nobody":
        return ""
    if one.who == "both":
        return f"ihr {both}"
    is_me = one.member_id == member_id
    other = keep.other_parent(conn, member_id) if is_me else one.member_id
    name = _parent(conn, member_id, other)
    says = f"du {mine}" if is_me else f"{name} {theirs}"
    if one.stays:
        says += f", {f'{name} bleibt' if is_me else 'du bleibst'} {_STAYS[one.stays]}"
    return says


def agreed_on(one: Goes, day: date, today: date) -> str:
    """`day`: where the appointment is now. Did the parent speak of another one?"""
    return "" if one.agreed_on == day else f", ausgemacht für {chat_plans.day_words(one.agreed_on, today)}"


def who_goes(
    conn: sqlite3.Connection,
    member_id: int,
    title: str,
    day: date,
    today: date | None = None,
    *,
    moved_to: date | None = None,
) -> str:
    """The same for this appointment, with the one who has said it if that was not the reader. It says so if it was
    agreed on for another day. `moved_to`: where a parent has said that it is now."""
    one = next((one for one in keep.goes(conn, member_id) if (one.title, one.day) == (title, day)), None)
    says = "" if one is None else goes_text(conn, member_id, one)
    if one is None or not says:
        return ""
    says += agreed_on(one, moved_to or day, today or day)
    is_about_me = one.who == "both" or one.member_id == member_id or one.stays
    return f"{says}, sagt {_parent(conn, member_id, one.by)}" if is_about_me and one.by != member_id else says


def _said_name(conn: sqlite3.Connection, member_id: int, one: _Date, today: date) -> str:
    said = said_of(conn, member_id, briefing.Appointment(one.day, one.title), today)
    if one not in _changed_dates(conn, member_id):  # only who goes, and that has commas of its own
        said = f"({said})"
    return f"{quote(one.title)} am {chat_plans.day_words(one.day, today)} {said}"


def _dates_called(conn: sqlite3.Connection, member_id: int, name: str) -> list[_Date]:
    """By the title, or a part of it, and "Termin Turnen am 21.01." by its day too. Never by the number: it would tell
    how many the other parent has in a calendar of their own."""
    said = _said_dates(conn, member_id)
    if (m := _ONE_DATE.fullmatch(name.strip())) is not None:
        name = m[1]
        if m[2] is not None:
            said = [one for one in said if (one.day.day, one.day.month) == (int(m[2]), int(m[3]))]
            said = [one for one in said if m[4] is None or one.day.year == int(m[4])]
    wanted = _words(name)
    if not wanted.strip():
        return []
    return [one for one in said if _words(one.title) == wanted] or [one for one in said if wanted in _words(one.title)]


def _forget_command(one: _Date) -> str:
    return f"Vergiss Termin {one.title} am {one.day:%d.%m.%Y}"


def forget_goes(conn: sqlite3.Connection, member_id: int, goes: Goes) -> str:
    """The command that takes this away, or "" if it would not be understood for this title."""
    one = _Date(goes.title, goes.day)
    command = _forget_command(one)
    wish = chat_facts.forget_wish(command)
    name = wish.name if isinstance(wish, chat_facts.ForgetWish) else None
    return command if name and _dates_called(conn, member_id, name) == [one] else ""


def _forget_date(conn: sqlite3.Connection, member_id: int, name: str, now: int) -> str | None:
    """None: nothing was said of an appointment with this name."""
    today, found = datetime.fromtimestamp(now, TZ).date(), _dates_called(conn, member_id, name)
    if not found:
        return None
    names = [_said_name(conn, member_id, one, today) for one in found]
    if len(found) > 1:
        listed = _some(names, MOST_LINES)
        return f"Das passt auf mehrere: {listed}. Schreib den Tag dazu, zum Beispiel: {_forget_command(found[0])}"
    for one in keep.said_dates(conn, member_id):
        if (one.title, one.old_on) == found[0]:
            keep.forget_said(conn, member_id, one.number)
    for goes in keep.goes(conn, member_id):
        if (goes.title, goes.day) == found[0] and goes.who != "nobody":
            keep.set_goes(conn, member_id, Goes(*found[0], goes.day, goes.how, "nobody"), now)
    return DATE_GONE_TEXT.format(name=f"{quote(found[0].title)} am {chat_plans.day_words(found[0].day, today)}")


# ---- finding -----------------------------------------------------------------------------------------------------


def _spellings(hit: Hit) -> list[str]:
    if isinstance(hit, OwnReminder):
        return [_words(hit.text)]
    if isinstance(hit, Thought):
        return [_words(text) for text in (hit.text, hit.word) if text]
    if isinstance(hit, Closure):
        return [_words(hit.name)]
    if isinstance(hit, Absence):
        return []  # only by its number
    content = hit.content
    label = memory.label(content)
    names = [label, *(content.nicknames if isinstance(content, Fact) else ())]
    if isinstance(content, Stock):
        names.append(chat_family._UNIT.sub("", label))
    return [_words(name) for name in names]


def _texts(hit: Hit, beside: Mapping[int, Sequence[str]] = MappingProxyType({})) -> str:
    """Every text of it that can speak of somebody, as `_words` writes it. `beside`: `_beside_plans`."""
    if isinstance(hit, OwnReminder):
        return _words(hit.text)
    if isinstance(hit, Thought):
        return " | ".join(map(_words, (hit.text, hit.word or "")))
    if isinstance(hit, Absence):
        return _words(hit.note or "")
    if isinstance(hit, Closure):
        return " | ".join(map(_words, (hit.name, *(one.who for one in hit.covers))))
    return " | ".join(map(_words, (memory.label(hit.content), *beside.get(hit.id, ()))))


def _beside_plans(conn: sqlite3.Connection, member_id: int) -> dict[int, list[str]]:
    """Plan -> the answers to it with their questions, and whom its steps wait for."""
    found = {
        number: [f"{one.question or ''} {one.text}" for one in answers]
        for number, answers in keep.answers(conn, member_id).items()
    }
    for step_id, wait in keep.waits(conn, member_id).items():
        at = memory.find_step(conn, member_id, step_id)
        if at is not None and wait.reason is not None:
            found.setdefault(at[0].id, []).append(wait.reason)
    return found


def is_shown(conn: sqlite3.Connection, member_id: int, typed: str) -> bool:
    """Is this the whole text of something stored, as moss shows it? Then nothing in it is a small word to leave out."""
    wanted = _words(typed)
    if not wanted.strip() or wanted.strip().isdigit():
        return False
    hits: list[Hit] = [*_all(conn, member_id), *_reminders(conn, member_id, done=True), *_kept(conn, member_id)]
    return any(_spellings(hit)[:1] == [wanted] for hit in hits)


def names_both_read(conn: sqlite3.Connection, member_id: int, text: str, now: int) -> frozenset[str]:
    """The words of this text that stand in something both parents see: an appointment, a plan or a thought. Nobody is
    asked about them. Whether the other parent has called one a name does not count: this parent could tell. Every other
    word goes through the question as before."""
    typed = {*re.findall(r"[^\W\d_]+", text)}
    today = datetime.fromtimestamp(now, TZ).date()
    span = timedelta(days=SEEN_DAYS)
    shared = [one.title for one in briefing.shared_appointments(conn, today - span, today + span)]
    shared += [one.text for one in keep.thoughts(conn, member_id) if one.is_shared]
    for entry in memory.entries(conn, member_id, "plan", "active"):
        if isinstance(entry.content, Plan) and not entry.private:
            shared += [entry.content.title, *(step.text for step in entry.content.steps)]
    seen = {leakcheck.fold(word) for one in shared for word in re.findall(r"[^\W\d_]+", one)}
    return frozenset(word for word in typed if leakcheck.fold(word) in seen)


def matching(name: str, hits: list[Hit]) -> list[Hit]:
    """What is called exactly so, else what has the name in it as whole words."""
    wanted = _words(name)
    if not wanted.strip():
        return []
    exact = [hit for hit in hits if wanted in _spellings(hit)]
    return exact or [hit for hit in hits if any(wanted in spelling for spelling in _spellings(hit))]


def _to_forget(conn: sqlite3.Connection, member_id: int, wish: chat_facts.ForgetWish) -> list[Hit]:
    """What is meant. Also proposals nobody can answer any more: they are shown nowhere, but still stored."""
    if wish.rule is not None and wish.rule in memory.rules(conn, member_id):
        wish = chat_facts.ForgetWish(entry=wish.rule)
    if wish.entry is not None:
        entry = memory.entry(conn, member_id, wish.entry)
        return [one for one in _kept(conn, member_id) if one.number == wish.entry] if entry is None else [entry]
    if wish.reminder is not None:
        return [r for r in memory.own_reminders(conn, member_id) if r.id == wish.reminder]
    hits: list[Hit] = [*_all(conn, member_id), *_reminders(conn, member_id, done=True), *_kept(conn, member_id)]
    found = matching(wish.name or "", hits)
    entries = [hit for hit in found if isinstance(hit, Entry)]
    if 1 < len(found) == len(entries):
        # An entry with its open change, its words or its copies: one wish deletes them all. Only one of them can take
        # the others along, a word and a change never do; and looking what goes along takes long.
        numbers = {entry.id for entry in entries}
        tops = [e for e in entries if e.kind != "word" and e.replaces not in numbers]
        if tops:
            going = {tops[0].id, *(e.id for e in memory.goes_along(conn, member_id, tops[0].id))}
            if numbers <= going:
                return [tops[0]]
    return found


# ---- showing -----------------------------------------------------------------------------------------------------


def listed(heading: str, lines: Sequence[str], how: str = "") -> str:
    """The lines under their heading, `how` below them. A single one is no list."""
    if len(lines) < 2:
        return below(*lines, how)
    bare = [line.removesuffix(".") if line.endswith(").") else line for line in lines]
    return structure.message(heading, [structure.Part("", bare), *filter(None, (how,))])


def _short(conn: sqlite3.Connection, member_id: int, hit: Hit, now: int) -> str:
    """Name, what tells it from another one of the same name, and the number."""
    if isinstance(hit, OwnReminder):
        return numbered(f"Erinnerung {quote(hit.text)}", hit.id)
    if not isinstance(hit, Entry):
        kind = ", Gedanke" if isinstance(hit, Thought) and not hit.is_report else ""
        return numbered(f"{_name(conn, member_id, hit)}{kind}", hit.number)
    text = f"{quote(memory.label(hit.content))}{_whose(conn, member_id, hit)}"
    if isinstance(hit.content, Word):
        text += ", Wort"
    elif hit.status == "proposed":
        text += ", abgelaufen" if not memory.is_open(hit, now) else ", Änderung" if hit.replaces else ", Vorschlag"
    elif hit.status != "active":
        text += ", erledigt" if hit.status == "done" else ", abgelehnt"
    return numbered(text, hit.id)


def _said_by(conn: sqlite3.Connection, member_id: int, one: Thought) -> str:
    """ "von Anna, Do 04.03.2027": "morgen" in the sentence is the day after that one."""
    who = "dir" if one.is_own else _parent(conn, member_id, keep.other_parent(conn, member_id))
    who = f"von {who}".replace("von der andere", "vom anderen")
    return f"{who}, {chat_plans._WEEKDAYS[one.day.weekday()]} {one.day:%d.%m.%Y}"


def _name(conn: sqlite3.Connection, member_id: int, kept: Kept) -> str:
    """As it stands in a list and in the question."""
    if isinstance(kept, Thought) and kept.is_report:
        return f"{quote(kept.text)}, {_said_by(conn, member_id, kept)}"
    if isinstance(kept, Thought):
        return quote(kept.text) + ("" if kept.is_own or kept.origin == "far" else " vom anderen Elternteil")
    days = f"am {kept.first_on:%d.%m.%Y}"
    if kept.last_on != kept.first_on:
        days = f"vom {kept.first_on:%d.%m.%Y} bis {kept.last_on:%d.%m.%Y}"
    if isinstance(kept, Closure):
        return f"die Schließzeit {quote(kept.name)} {days}"
    if kept.member_id == member_id:
        return f"deine Abwesenheit {days}"
    who = briefing._name(conn, member_id, kept.member_id).replace("der andere", "dem anderen")
    return f"die Abwesenheit von {who} {days}"


type Named = Callable[[str], str]  # `chat_plans.unmarked` for a title under a heading


def _whose(conn: sqlite3.Connection, member_id: int, entry: Entry, named: Named = quote) -> str:
    """For whom a plan is, and that the other parent has told it: nobody deletes that without having read it."""
    number = entry.content.about if isinstance(entry.content, Plan) else None
    about = None if number is None else memory.entry(conn, member_id, number)
    text = "" if about is None else f" für {named(memory.label(about.content))}"
    return text + (" vom anderen Elternteil" if chat_family._is_theirs(conn, entry, member_id) else "")


def _some(texts: list[str], most: int = MOST_NAMES) -> str:
    more = len(texts) - most
    return ", ".join(texts[:most]) + (f" und {more} weitere" if more > 0 else "")


def _to_confirm(entry: Entry) -> str:
    """What a yes or a no would mean."""
    text = cli_text.CONFIRM_WORD_TEXT if isinstance(entry.content, Word) else cli_text.CONFIRM_TEXT
    return text.format(number=entry.id)


def waiting(conn: sqlite3.Connection, member_id: int, now: int) -> str | None:
    """What is not confirmed yet, each with its number and what a yes means. None: nothing."""
    texts = _unconfirmed(conn, member_id, now)
    return f"{_NOT_YET}: {_some(texts)}" if texts else None


def _unconfirmed(conn: sqlite3.Connection, member_id: int, now: int) -> list[str]:
    return [
        f"{'Änderung an ' if e.replaces else ''}{quote(memory.label(e.content))}{_whose(conn, member_id, e)}"
        f" ({_to_confirm(e)})"
        for e in _current(conn, member_id, now)
        if e.status == "proposed"
    ]


def _needs(texts: Sequence[str]) -> Part:
    """The part of a longer message for what still waits for a yes."""
    more = len(texts) - MOST_NAMES
    lines = [f"{_NOT_YET}: {text}" for text in texts[:MOST_NAMES]]
    return Part(briefing.NEEDS, [*lines, *([f"und {more} weitere"] if more > 0 else [])])


def _names_in(
    conn: sqlite3.Connection, member_id: int, current: Sequence[Entry | Kept], rules: Collection[int], group: str
) -> list[str]:
    names = []
    for entry in current:
        if _group(entry, rules) != group:
            continue
        if not isinstance(entry, Entry):
            names.append(_name(conn, member_id, entry))
        elif entry.status == "active":
            own = group == "person" and store.member_of(conn, entry.id) == member_id
            names.append(quote(memory.label(entry.content)) + (" (du)" if own else ""))
    return names


def family(conn: sqlite3.Connection, member_id: int, now: int) -> str:
    """`Familie`: who is known, and the one line about how that is changed."""
    current = [e for e in _current(conn, member_id, now) if _group(e, ()) in ("person", "animal", "institution")]
    lines = [
        f"{_LINES[group][0]}: {_some(names)}"
        for group in ("person", "animal", "institution")
        if (names := _names_in(conn, member_id, current, (), group))
    ]
    waits = [f"{quote(memory.label(e.content))} ({_to_confirm(e)})" for e in current if e.status == "proposed"]
    if not (lines or waits):
        return cli_text.NO_FAMILY_TEXT
    return message("", [Part(cli_text.FAMILY_TEXT, lines), _needs(waits)], cli_text.FAMILY_HOW_TEXT)


def _overview(conn: sqlite3.Connection, member_id: int, now: int) -> str:
    today = datetime.fromtimestamp(now, TZ).date()
    current: list[Entry | Kept] = [*_current(conn, member_id, now), *_kept(conn, member_id, today)]
    rules = memory.rules(conn, member_id)
    lines, first = [], None
    for group, (title, asked) in _LINES.items():
        if names := _names_in(conn, member_id, current, rules, group):
            lines.append(f"{title}: {_some(names)}")
            first = first or asked
    open_ones = _unconfirmed(conn, member_id, now)
    if open_ones:
        first = first or next(_LINES[_group(e, rules)][1] for e in current)
    reminders = _reminders(conn, member_id, done=False)
    if reminders:
        lines.append(f"Deine Erinnerungen: {len(reminders)}")
    changed = _changed_dates(conn, member_id)
    only_goes = [one for one in _said_dates(conn, member_id) if one not in changed]
    for title, dates in (("Geänderte Termine", changed), ("Wer zu Terminen geht", only_goes)):
        if dates:
            lines.append(f"{title}: {_some([_said_name(conn, member_id, one, today) for one in dates])}")
            first = first or "Termine"
    if (order := keep.waiting_order(conn, member_id)) is not None:
        called = chat_plans.order_name(conn, member_id, order)
        lines.append(f"Noch zu planen, sobald ich eure Namen kenne: {called}. Doch nicht? Vergiss … (ein Wort daraus)")
    if not (lines or open_ones):
        return cli_text.NOTHING_YET_TEXT
    parts = [Part(cli_text.OVERVIEW_TEXT, [*lines, *_beside_lines(conn, member_id, now)]), _needs(open_ones)]
    history = HISTORY_TEXT if keep.has_history(conn, member_id) else ""
    return message("", [*parts, history], cli_text.MORE_ABOUT_TEXT.format(about=first or "Erinnerungen"))


def _are_own(answers: Sequence[keep.Answer]) -> bool:
    return all(one.is_own for one in answers)


def _beside_lines(conn: sqlite3.Connection, member_id: int, now: int) -> list[str]:
    """How many plans have answers, and how many steps rest."""
    answers = keep.answers(conn, member_id)
    plans = [memory.entry(conn, member_id, number) for number in sorted(answers)]
    shown = [e for e in plans if e is not None and chat_plans._has_text(e, now)]
    today, lines = datetime.fromtimestamp(now, TZ).date(), []
    if shown:
        whose = "deine" if all(e.private or _are_own(answers[e.id]) for e in shown) else "eure"
        lines.append(
            ANSWERS_TEXT.format(
                plans="1 Plan" if len(shown) == 1 else f"{len(shown)} Plänen", whose=whose, number=shown[0].id
            )
        )
    if waits := sum(one.until >= today for one in keep.waits(conn, member_id).values()):
        lines.append(WAITING_TEXT.format(n="1 Schritt" if waits == 1 else f"{waits} Schritte"))
    return lines


def _line(conn: sqlite3.Connection, member_id: int, hit: Hit, now: int, named: Named = quote) -> str:
    if isinstance(hit, OwnReminder):
        due = datetime.fromtimestamp(hit.due_at, TZ)
        return numbered(f"Erinnerung {quote(hit.text)}, am {due:%d.%m.%Y um %H:%M} Uhr", hit.id) + "."
    if not isinstance(hit, Entry):
        return _kept_line(conn, member_id, hit)
    content = hit.content
    if isinstance(content, Plan):
        last = content.end_on or content.target_on
        text = f"{named(content.title)}{_whose(conn, member_id, hit, named)}, bis {last:%d.%m.%Y}."
    elif isinstance(content, Word):
        text = quote(content.word) + (", ein normales Wort." if hit.status == "active" else ".")
    else:
        own = store.member_of(conn, hit.id) == member_id
        today = datetime.fromtimestamp(now, TZ).date()
        text = chat_facts.describe(content, health=hit.health, today=today, own=own)
        if hit.id in memory.rules(conn, member_id):
            text = RULE_TEXT.format(text=quote(memory.label(content))) + (
                cli_text.NEVER_SENT_NOTE if hit.health else ""
            )
        if chat_family._is_theirs(conn, hit, member_id):
            text = cli_text.FROM_OTHER_TEXT.format(text=text)
    text = numbered(text.removesuffix("."), hit.id) + "."
    if hit.status == "done":
        return f"{text} {cli_text.DONE_PLAN_TEXT.format(number=hit.id)}"
    return text if hit.status == "active" else f"{text} Noch nicht bestätigt: {_to_confirm(hit)}"


def _kept_line(conn: sqlite3.Connection, member_id: int, kept: Kept) -> str:
    text = _name(conn, member_id, kept) + (", Gedanke" if isinstance(kept, Thought) and not kept.is_report else "")
    if isinstance(kept, Thought) and kept.word is not None:
        when = f"{'jedes Mal bei' if kept.is_always else 'beim nächsten'} {quote(kept.word)}"
        told = ", schon genannt" if kept.told and not kept.is_always else ""
        text = f"{_name(conn, member_id, kept)}, {when}{told}"
    if isinstance(kept, Thought):
        return numbered(f"{text}{'' if kept.is_shared else ', nur für dich'}", kept.number) + "."
    if isinstance(kept, Absence):
        by = "" if kept.from_member in (None, member_id) else ", vom anderen Elternteil eingetragen"
        note = "" if kept.note is None else f" Notiz: {quote(kept.note)}"
        return f"{numbered(text[0].upper() + text[1:] + by, kept.number)}.{note}"
    spans: list[tuple[date, date, str]] = []
    for one in kept.covers:
        if spans and spans[-1][2] == one.who and _is_next(spans[-1][1], one.day):
            spans[-1] = (spans[-1][0], one.day, one.who)
        else:
            spans.append((one.day, one.day, one.who))
    covers = ", ".join(
        f"{begins:%d.%m.}{'' if ends == begins else f' bis {ends:%d.%m.}'} {quote(who)}" for begins, ends, who in spans
    )
    return f"{numbered(text[0].upper() + text[1:], kept.number)}.{f' Da ist: {covers}.' if covers else ''}"


def _is_next(day: date, other: date) -> bool:
    """Is there no working day between them? A weekend parts nothing, an open working day does."""
    return all((day + timedelta(days=n)).weekday() > 4 for n in range(1, (other - day).days))


def show(conn: sqlite3.Connection, member_id: int, about: str | None, now: int) -> str:
    """Only reads. `about`: a kind of entry, a name or a number; None for the overview."""
    if about is None:
        return _overview(conn, member_id, now)
    words = _words(about).split()
    while len(words) > 1 and words[0] in chat_facts._LEADS:
        words = words[1:]
    asked = " ".join(words)
    current = _current(conn, member_id, now)
    reminders = _reminders(conn, member_id, done=False)
    kept = _kept(conn, member_id)
    found: list[Hit] = []
    if asked in _REMINDERS:
        found = [*reminders]
    elif asked in _GROUP_OF:
        rules = memory.rules(conn, member_id)
        found = [e for e in (*current, *kept) if _group(e, rules) == _GROUP_OF[asked]]
        if _GROUP_OF[asked] == "thought":  # the newest first: only the first ones are shown
            found.sort(key=_number, reverse=True)
    elif asked.isdigit():
        found = [e for e in (*current, *kept) if str(_number(e)) == asked]
    if _GROUP_OF.get(asked) in _NEW_GROUPS or not (asked in _REMINDERS or asked in _GROUP_OF or asked.isdigit()):
        everything: list[Hit] = [*current, *reminders, *kept]
        called = matching(about, everything)
        named = [hit for hit in called if isinstance(hit, Entry)]
        speaking = [*called, *_about(named, everything, _beside_plans(conn, member_id))]
        speaking += [one for one in kept if _words(about) in _texts(one)]  # a note, or who is there on a closed day
        found += [hit for n, hit in enumerate(speaking) if hit not in found and hit not in speaking[:n]]
    today = datetime.fromtimestamp(now, TZ).date()
    dates = _said_dates(conn, member_id) if asked in _DATES else _dates_called(conn, member_id, about)
    said = [f"{_said_name(conn, member_id, one, today)}. Löschen: {_forget_command(one)}" for one in dates]
    if not found and not said:  # `zeig` still shows a finished plan with its note
        done: list[Hit] = [e for e in memory.entries(conn, member_id, "plan", "done")]
        found = [hit for hit in done if str(_number(hit)) == asked] or matching(about, done)
    if not found and not said:
        return cli_text.NOTHING_KNOWN_TEXT
    named = chat_plans.unmarked if len(said) + len(found) > 1 else quote  # a single one has no heading
    lines = [*said[:MOST_LINES], *(_line(conn, member_id, hit, now, named) for hit in found[:MOST_LINES])]
    more = len(found) - MOST_LINES
    if more > 0:
        lines.append(f"und {more} weitere")
    how = ""
    if _GROUP_OF.get(asked) == "rule":
        known = memory.rules(conn, member_id)
        first = next((_number(hit) for hit in found if isinstance(hit, Entry) and hit.id in known), None)
        if first is not None:
            how = CHANGE_RULE_TEXT.format(number=first)
    heading = "Erinnerungen" if asked in _REMINDERS else _LINES[_GROUP_OF[asked]][0] if asked in _GROUP_OF else ""
    return listed(heading, lines, how)


def _about(named: list[Entry], hits: list[Hit], beside: Mapping[int, Sequence[str]]) -> list[Hit]:
    """Those of `hits` that speak of these people, animals or places. What only has the same name is something else.

    `hits` is everything this parent may see: a text belongs to the longest name in it, so "Mia Sophie baden" is not
    about Mia. The first name alone counts if nobody else is called so.
    """
    listed: dict[int, set[str]] = {}
    for hit in hits:
        if isinstance(hit, Entry) and isinstance(hit.content, Fact) and hit.content.kind != "circumstance":
            own = _words(hit.content.name)
            listed[hit.id] = {own, *(s for s in _spellings(hit) if s not in own)}  # a piece of the name is none
    numbers = {entry.id for entry in named} & listed.keys()
    wanted: dict[str, set[str]] = {}  # a name, and the longer names of others that it is a part of
    for entry in named:
        if entry.id not in numbers or not isinstance(entry.content, Fact):
            continue
        others = {name for number, names in listed.items() if number != entry.id for name in names}
        names = set(listed[entry.id])
        first = _words(entry.content.name.split()[0])
        if entry.content.kind == "person" and first not in {*others, _words("Herr"), _words("Frau")}:
            names.add(first)
        for name in names:
            wanted[name] = {other for other in others if name in other and name != other}

    def speaks_of_one(hit: Hit) -> bool:
        if isinstance(hit, Entry):
            if isinstance(hit.content, Plan) and hit.content.about in numbers:
                return True
            if isinstance(hit.content, Word) or (isinstance(hit.content, Fact) and hit.content.kind != "circumstance"):
                return False
        text = _texts(hit, beside)
        for name, longer in wanted.items():
            rest = text
            for other in sorted(longer, key=len, reverse=True):
                rest = rest.replace(other, " | ")
            if name in rest:
                return True
        return False

    return [hit for hit in hits if hit not in named and speaks_of_one(hit)]


# ---- forgetting --------------------------------------------------------------------------------------------------


def _command(hit: Hit) -> str:
    return f"Vergiss {'Erinnerung ' if isinstance(hit, OwnReminder) else ''}{_number(hit)}"


def _plain(text: str) -> chat_facts.Hint:
    """A reply after which no bare name is to be expected."""
    return chat_facts.Hint(text, "circumstances")


def _which(conn: sqlite3.Connection, member_id: int, hits: list[Hit], now: int) -> chat_facts.Hint:
    names = _some([_short(conn, member_id, hit, now) for hit in hits], MOST_LINES)
    return _plain(cli_text.WHICH_TO_FORGET_TEXT.format(names=names, command=_command(hits[0])))


def _names_going(conn: sqlite3.Connection, member_id: int, going: Sequence[Entry]) -> list[str]:
    """Every name, second name and word called a name among these. Of a change only what it brings: the rest stays."""
    names: dict[str, None] = {}
    for e in going:
        if isinstance(e.content, Word) and e.status != "rejected":
            continue
        old = None if e.replaces is None else memory.entry(conn, member_id, e.replaces)
        names |= dict.fromkeys(chat_family._names_going(e.content, None if old is None else old.content))
    return list(names)


def _is_hiding_less(conn: sqlite3.Connection, member_id: int, going: Sequence[Entry], names: list[str]) -> bool:
    """Does the filter lose anything with these? A name, or a birthday that only a change has brought."""
    return bool(names) or any(chat_family._alters_the_filter(conn, member_id, e) for e in going)


def _question(conn: sqlite3.Connection, member_id: int, entry: Entry, now: int) -> tuple[str, bool]:
    """The question before an entry goes, and whether a name goes."""
    content, name = entry.content, quote(memory.label(entry.content)) + _whose(conn, member_id, entry)
    if entry.replaces is not None:
        lines = [cli_text.FORGET_CHANGE_TEXT.format(name=name)]
    elif isinstance(content, Word):
        lines = [cli_text.FORGET_WORD_TEXT.format(name=name)]
    else:
        steps = " mit allen Schritten" if isinstance(content, Plan) and content.steps else ""
        if answers := keep.answers(conn, member_id).get(entry.id):
            whose = "deinen" if entry.private or _are_own(answers) else "euren"
            steps += f"{' und' if steps else ''} mit {whose} Antworten"
        lines = [cli_text.FORGET_TEXT.format(name=name + steps)]
    link = memory.marker(conn, f"extends-{entry.id}")
    if link is not None and isinstance(content, Plan):
        there = keep.answers(conn, member_id).get(int(link), ())
        if any(one.question in content.questions for one in there):
            lines.append(ANSWERS_STAY_TEXT.format(number=link))
    if memory.forget_key(entry) is not None:
        lines.append(cli_text.NEVER_AGAIN_TEXT)
    along = memory.goes_along(conn, member_id, entry.id)
    names = _names_going(conn, member_id, [entry, *along])
    is_less = _is_hiding_less(conn, member_id, [entry, *along], names)
    lines += _named(conn, member_id, along, now, is_less)
    going = {entry.id, *(e.id for e in along)}
    stays: list[Hit] = []
    if isinstance(content, Fact) and entry.replaces is None:
        everything: list[Hit] = [
            *_current(conn, member_id, now),
            *_reminders(conn, member_id, done=False),
            *_kept(conn, member_id),
            *memory.entries(conn, member_id, "plan", "done"),
        ]
        speaking = _about([entry], everything, _beside_plans(conn, member_id))
        stays = [hit for hit in speaking if not isinstance(hit, Entry) or hit.id not in going]
    steps_going = {step.id for e in (entry, *along) if isinstance(e.content, Plan) for step in e.content.steps}
    for offer in keep.rule_offers(conn, now):  # a rule that got its yes does not need the plan it comes from
        rule = None if offer.entry is None else memory.entry(conn, member_id, offer.entry)
        if rule is not None and rule.id not in going and steps_going & set(offer.steps):
            stays.append(rule)
    if stays:
        lines.append(cli_text.STAYS_TEXT.format(names=_some([_short(conn, member_id, hit, now) for hit in stays])))
    return " ".join([*lines, *_said(names, is_less)]), bool(names)


def _reminder_question(conn: sqlite3.Connection, member_id: int, reminder: OwnReminder, now: int) -> tuple[str, bool]:
    """As `_question`. With a reminder go its copies and the words that were asked about because of them."""
    copies = {r.id for r in memory.own_reminders(conn, member_id) if r.text == reminder.text}
    going = {
        found.id: found
        for word in _all(conn, member_id)
        if isinstance(word.content, Word) and word.content.source_reminder in copies
        for found in (word, *memory.goes_along(conn, member_id, word.id))
    }
    lines = [cli_text.FORGET_REMINDER_TEXT.format(text=quote(reminder.text))]
    along = [going[n] for n in sorted(going)]
    names = _names_going(conn, member_id, along)
    is_less = _is_hiding_less(conn, member_id, along, names)
    lines += _named(conn, member_id, along, now, is_less)
    return " ".join([*lines, *_said(names, is_less)]), bool(names)


def _named(
    conn: sqlite3.Connection, member_id: int, along: Sequence[Entry], now: int, is_hiding_less: bool
) -> list[str]:
    """What goes along, all of it: nothing goes that was there and that the parent has not read.

    Only the words confirmed as ordinary are not listed if the filter hides less: `WORDS_AGAIN_TEXT` stands for them.
    """
    listed = [e for e in along if not (is_hiding_less and isinstance(e.content, Word) and e.status == "active")]
    names = ", ".join(_short(conn, member_id, e, now) for e in listed)
    return [cli_text.GOES_ALONG_TEXT.format(names=names)] if listed else []


def _said(names: list[str], is_hiding_less: bool) -> list[str]:
    """What it means for the filter, behind everything else."""
    return [*([cli_text.WORDS_AGAIN_TEXT] if is_hiding_less else []), *chat_family._opened_text(names)]


def ask_to_forget(conn: sqlite3.Connection, member_id: int, wish: chat_facts.ForgetWish, now: int) -> chat_facts.Hint:
    """Ask before anything is deleted, or say which entries it could be."""
    hits = _to_forget(conn, member_id, wish)
    if not hits and (gone := _forget_date(conn, member_id, wish.name or "", now)) is not None:
        return _plain(gone)
    if not hits and (dropped := chat_plans.drop_waiting(conn, member_id, wish.name or "")) is not None:
        return _plain(dropped)
    if not hits:
        return _plain(cli_text.NOTHING_KNOWN_TEXT)
    if len(hits) > 1:
        return _which(conn, member_id, hits, now)
    [hit] = hits
    chat_plans.end_talk(member_id)  # the last question of moss is the one that counts
    if isinstance(hit, OwnReminder):
        text, is_opening = _reminder_question(conn, member_id, hit, now)
        is_open = confirm.ask(conn, member_id, "forget", now, reminder_id=hit.id)
    elif not isinstance(hit, Entry):
        text, is_opening = cli_text.FORGET_TEXT.format(name=_name(conn, member_id, hit)), False
        if isinstance(hit, Absence):
            text = f"{text} {ABSENCE_GOES_TEXT}"
        as_it_is = (hit.state, hit.month) if isinstance(hit, Thought) else ()
        is_open = confirm.gather(conn, member_id, Gathered("forget", Gone(_what(hit), hit.number, *as_it_is)), now)
    else:
        text, is_opening = _question(conn, member_id, hit, now)
        is_open = confirm.ask(conn, member_id, "forget", now, entry_id=hit.id)
    if not is_open:
        raise RuntimeError("nothing to ask about")
    if not text.endswith("?"):  # more stands behind the question
        text = below(text, cli_text.YES_NO_TEXT)
    if not is_opening:
        return _plain(text)
    is_name = isinstance(hit, Entry) and isinstance(hit.content, Fact)
    return chat_facts.Hint(text, chat_family._topic_of(hit.content, own=False) if is_name else "animals")


def answered(conn: sqlite3.Connection, member_id: int, done: Done, now: int) -> str:
    """The reply after a thought, an absence or a closing time was forgotten."""
    if not done.numbers:
        return cli_text.UNDONE_TEXTS["forget"]
    lines = [cli_text.FORGOTTEN_TEXT if done.label is None else GONE_TEXT.format(name=quote(done.label))]
    if done.ended:
        lines.append(OFFERS_END_TEXT.format(numbers=", ".join(str(step) for step, _ in done.ended)))
    return "\n".join(lines)


def name_command(conn: sqlite3.Connection, member_id: int, text: str | None, now: int) -> chat_facts.Hint:
    """Claude understood that something is to be forgotten: say how, and ask nothing."""
    wish = chat_facts.forget_wish(f"Vergiss {text}") if text else None
    hits = _to_forget(conn, member_id, wish) if isinstance(wish, chat_facts.ForgetWish) else []
    if not hits:
        return chat_facts.Hint(cli_text.FORGET_HINT, "children")
    if len(hits) > 1:
        return _which(conn, member_id, hits, now)
    [hit] = hits
    if isinstance(hit, Entry | OwnReminder):
        name = quote(hit.text if isinstance(hit, OwnReminder) else memory.label(hit.content))
    else:
        name = _name(conn, member_id, hit)
    return _plain(cli_text.MEANT_TEXT.format(name=name, command=_command(hit)))
