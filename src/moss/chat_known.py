"""What moss knows, and forgetting it (part V9): `Was weißt du?` and `Vergiss …`.

- Everything is read as the parent who asks: `memory` gives only what this person may see, and only that is counted. A
  number of the other parent's private entry gets the same reply as one that does not exist.
- Nothing is deleted here. A command ends in the short question of `confirm.ask`, which names what `memory.goes_along`
  says will go too, and what stays with the name in it. Only `confirm.answer` deletes, after the yes.
- `_opened` says which names the filter would not find any more. It decides what the question says about Claude and
  whether the ten minutes of `chat_family` begin, whatever kind of entry goes.
- If Claude understood the wish, moss puts no question but names the command: a `ja` that was typed while Claude was
  thinking must not delete anything.
"""

import re
import sqlite3
from collections.abc import Sequence
from datetime import datetime
from typing import Final, get_args

from moss import chat_facts, chat_family, chat_plans, cli_text, confirm, memory, privacy, store
from moss.cli_text import quote
from moss.memory import Entry, Fact, Kind, OwnReminder, Plan, Status, Stock, Word
from moss.scheduler import TZ
from moss.words import WordListError

MOST_NAMES: Final = 5  # in one line of the overview
MOST_LINES: Final = 15

type Hit = Entry | OwnReminder

# The lines of the overview in their order: what stands in front, and the word that asks for all of it with numbers.
_LINES: Final = {
    "person": ("Familie", "Familie"),
    "animal": ("Tiere", "Tiere"),
    "place": ("Adresse", "Adresse"),
    "institution": ("Kita und Schule", "Kita"),
    "practice": ("Praxen", "Praxen"),
    "circumstance": ("Umstände", "Umstände"),
    "rhythm": ("Regelmäßig", "Rhythmen"),
    "stock": ("Vorräte", "Vorräte"),
    "plan": ("Vorhaben", "Vorhaben"),
    "word": ("Normale Wörter", "Wörter"),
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
    **dict.fromkeys(("rhythmen", "rhythmus", "regelmaessiges", "regelmaessig"), "rhythm"),
    **dict.fromkeys(("vorraete", "vorrat"), "stock"),
    **dict.fromkeys(("vorhaben", "plaene", "plan"), "plan"),
    **dict.fromkeys(("woerter", "wort", "normale woerter"), "word"),
}


def _words(text: str) -> str:
    """The words of a text with a space around each: a name is found only as whole words, never in "Miau"."""
    return f" {' '.join(chat_facts._key(word) for word in re.findall(r'\w+', text))} "


def _group(entry: Entry) -> str:
    return entry.content.kind if isinstance(entry.content, Fact) else entry.kind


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


# ---- finding -----------------------------------------------------------------------------------------------------


def _spellings(hit: Hit) -> list[str]:
    if isinstance(hit, OwnReminder):
        return [_words(hit.text)]
    content = hit.content
    label = memory.label(content)
    names = [label, *(content.nicknames if isinstance(content, Fact) else ())]
    if isinstance(content, Stock):
        names.append(chat_family._UNIT.sub("", label))
    return [_words(name) for name in names]


def is_shown(conn: sqlite3.Connection, member_id: int, typed: str) -> bool:
    """Is this the whole text of something stored, as moss shows it? Then nothing in it is a small word to leave out."""
    wanted = _words(typed)
    if not wanted.strip() or wanted.strip().isdigit():
        return False
    hits: list[Hit] = [*_all(conn, member_id), *_reminders(conn, member_id, done=True)]
    return any(_spellings(hit)[0] == wanted for hit in hits)


def _matching(name: str, hits: list[Hit]) -> list[Hit]:
    """What is called exactly so, else what has the name in it as whole words."""
    wanted = _words(name)
    if not wanted.strip():
        return []
    exact = [hit for hit in hits if wanted in _spellings(hit)]
    return exact or [hit for hit in hits if any(wanted in spelling for spelling in _spellings(hit))]


def _to_forget(conn: sqlite3.Connection, member_id: int, wish: chat_facts.ForgetWish) -> list[Hit]:
    """What is meant. Also proposals nobody can answer any more: they are shown nowhere, but still stored."""
    if wish.entry is not None:
        entry = memory.entry(conn, member_id, wish.entry)
        return [] if entry is None else [entry]
    if wish.reminder is not None:
        return [r for r in memory.own_reminders(conn, member_id) if r.id == wish.reminder]
    hits: list[Hit] = [*_all(conn, member_id), *_reminders(conn, member_id, done=True)]
    found = _matching(wish.name or "", hits)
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


def _short(conn: sqlite3.Connection, member_id: int, hit: Hit, now: int) -> str:
    """Number and name, and what tells it from another one of the same name."""
    if isinstance(hit, OwnReminder):
        return f"Erinnerung {hit.id} {quote(hit.text)}"
    text = f"{hit.id} {quote(memory.label(hit.content))}{_whose(conn, member_id, hit)}"
    if isinstance(hit.content, Word):
        text += " (Wort)"
    elif hit.status == "proposed":
        text += " (abgelaufen)" if not memory.is_open(hit, now) else " (Änderung)" if hit.replaces else " (Vorschlag)"
    elif hit.status != "active":
        text += " (erledigt)" if hit.status == "done" else " (abgelehnt)"
    return text


def _whose(conn: sqlite3.Connection, member_id: int, entry: Entry) -> str:
    """For whom a plan is, and that the other parent has told it: nobody deletes that without having read it."""
    number = entry.content.about if isinstance(entry.content, Plan) else None
    about = None if number is None else memory.entry(conn, member_id, number)
    text = "" if about is None else f" für {quote(memory.label(about.content))}"
    return text + (" vom anderen Elternteil" if chat_family._is_theirs(conn, entry, member_id) else "")


def _some(texts: list[str], most: int = MOST_NAMES) -> str:
    more = len(texts) - most
    return ", ".join(texts[:most]) + (f" und {more} weitere" if more > 0 else "")


def _to_confirm(entry: Entry) -> str:
    """What a yes or a no would mean."""
    text = cli_text.CONFIRM_WORD_TEXT if isinstance(entry.content, Word) else cli_text.CONFIRM_TEXT
    return text.format(number=entry.id)


def _overview(conn: sqlite3.Connection, member_id: int, now: int) -> str:
    current = _current(conn, member_id, now)
    lines, first = [], None
    for group, (title, asked) in _LINES.items():
        names = []
        for entry in current:
            if entry.status == "active" and _group(entry) == group:
                own = group == "person" and store.member_of(conn, entry.id) == member_id
                names.append(quote(memory.label(entry.content)) + (" (du)" if own else ""))
        if names:
            lines.append(f"{title}: {_some(names)}")
            first = first or asked
    waiting = [
        f"{e.id} {'Änderung an ' if e.replaces else ''}{quote(memory.label(e.content))}{_whose(conn, member_id, e)}"
        f" ({_to_confirm(e)})"
        for e in current
        if e.status == "proposed"
    ]
    if waiting:
        lines.append(f"Noch nicht bestätigt: {_some(waiting)}")
        first = first or next(_LINES[_group(e)][1] for e in current)
    reminders = _reminders(conn, member_id, done=False)
    if reminders:
        lines.append(f"Deine Erinnerungen: {len(reminders)}")
    if not lines:
        return cli_text.NOTHING_YET_TEXT
    return "\n".join([*lines, cli_text.MORE_ABOUT_TEXT.format(about=first or "Erinnerungen")])


def _line(conn: sqlite3.Connection, member_id: int, hit: Hit, now: int) -> str:
    if isinstance(hit, OwnReminder):
        due = datetime.fromtimestamp(hit.due_at, TZ)
        return f"Erinnerung {hit.id} {quote(hit.text)}, am {due:%d.%m.%Y um %H:%M} Uhr."
    content = hit.content
    if isinstance(content, Plan):
        last = content.end_on or content.target_on
        text = f"{hit.id} {quote(content.title)}{_whose(conn, member_id, hit)}, bis {last:%d.%m.%Y}."
    elif isinstance(content, Word):
        text = f"{hit.id} {quote(content.word)}" + (", ein normales Wort." if hit.status == "active" else ".")
    else:
        own = store.member_of(conn, hit.id) == member_id
        today = datetime.fromtimestamp(now, TZ).date()
        text = chat_facts.describe(content, health=hit.health, today=today, own=own)
        if chat_family._is_theirs(conn, hit, member_id):
            text = cli_text.FROM_OTHER_TEXT.format(text=text)
        text = f"{hit.id} {text}"
    return text if hit.status == "active" else f"{text} Noch nicht bestätigt: {_to_confirm(hit)}"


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
    found: list[Hit]
    if asked in _REMINDERS:
        found = [*reminders]
    elif asked in _GROUP_OF:
        found = [e for e in current if _group(e) == _GROUP_OF[asked]]
    elif asked.isdigit():
        found = [e for e in current if str(e.id) == asked]
    else:
        everything: list[Hit] = [*current, *reminders]
        found = _matching(about, everything)
        named = [hit for hit in found if isinstance(hit, Entry)]
        found += _about(named, everything)
    if not found:
        return cli_text.NOTHING_KNOWN_TEXT
    lines = [_line(conn, member_id, hit, now) for hit in found[:MOST_LINES]]
    more = len(found) - MOST_LINES
    return "\n".join([*lines, *([f"und {more} weitere"] if more > 0 else [])])


def _about(named: list[Entry], hits: list[Hit]) -> list[Hit]:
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
        if entry.content.kind == "person" and first not in others:
            names.add(first)
        for name in names:
            wanted[name] = {other for other in others if name in other and name != other}

    def speaks_of_one(hit: Hit) -> bool:
        if isinstance(hit, Entry):
            if isinstance(hit.content, Plan) and hit.content.about in numbers:
                return True
            if isinstance(hit.content, Word) or (isinstance(hit.content, Fact) and hit.content.kind != "circumstance"):
                return False
        text = _words(hit.text if isinstance(hit, OwnReminder) else memory.label(hit.content))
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
    return f"Vergiss {hit.id}" if isinstance(hit, Entry) else f"Vergiss Erinnerung {hit.id}"


def _plain(text: str) -> chat_facts.Hint:
    """A reply after which no bare name is to be expected."""
    return chat_facts.Hint(text, "circumstances")


def _which(conn: sqlite3.Connection, member_id: int, hits: list[Hit], now: int) -> chat_facts.Hint:
    names = _some([_short(conn, member_id, hit, now) for hit in hits], MOST_LINES)
    return _plain(cli_text.WHICH_TO_FORGET_TEXT.format(names=names, command=_command(hits[0])))


def _names_in(entries: list[Entry]) -> list[privacy.Name]:
    """The names the filter has from these entries, as `family.for_filter` puts them together."""
    listed = [
        memory.for_the_filter(memory.Name(c.kind, c.name, c.nicknames, c.role, c.born_on))
        for e in entries
        if isinstance(c := e.content, Fact) and c.kind != "circumstance" and e.status in ("proposed", "active")
    ]
    called = [e.content.word for e in entries if isinstance(e.content, Word) and e.status == "rejected"]
    return [*listed, *privacy.called_people(called, listed)]


def _opened(conn: sqlite3.Connection, member_id: int, going: set[int]) -> list[str]:
    """The names and pieces of names that the filter finds now and would not find without the entries that go.

    Only by what this parent may see: if something of the other parent hides the name too, saying so would tell on it.
    """
    entries = _all(conn, member_id)
    now, left = _names_in(entries), _names_in([e for e in entries if e.id not in going])
    spelled: list[str] = []
    for entry in entries:
        content = entry.content
        if entry.id in going and isinstance(content, Fact | Word):
            spelled += [memory.label(content), *(content.nicknames if isinstance(content, Fact) else ())]

    def is_opened(text: str) -> bool:
        try:
            return privacy.mentions(text, now) and not privacy.mentions(text, left)
        except WordListError:  # nobody knows
            return True

    found: list[str] = []
    for text in [*spelled, *(word for name in spelled for word in name.split())]:
        if not any(_words(text) in _words(other) for other in found) and is_opened(text):
            found.append(text)
    return found


def _question(conn: sqlite3.Connection, member_id: int, entry: Entry, now: int) -> tuple[str, bool]:
    """The question before an entry goes, and whether a name is open to Claude afterwards."""
    content, name = entry.content, quote(memory.label(entry.content)) + _whose(conn, member_id, entry)
    if entry.replaces is not None:
        lines = [cli_text.FORGET_CHANGE_TEXT.format(name=name)]
    elif isinstance(content, Word):
        lines = [cli_text.FORGET_WORD_TEXT.format(name=name)]
    else:
        steps = " mit allen Schritten" if isinstance(content, Plan) and content.steps else ""
        lines = [cli_text.FORGET_TEXT.format(name=name + steps)]
    if memory.forget_key(entry) is not None:
        lines.append(cli_text.NEVER_AGAIN_TEXT)
    along = memory.goes_along(conn, member_id, entry.id)
    is_name_going = _is_name_going(conn, member_id, [entry, *along])
    lines += _named(conn, member_id, along, now, is_name_going)
    going = {entry.id, *(e.id for e in along)}
    if isinstance(content, Fact) and entry.replaces is None:
        everything: list[Hit] = [*_current(conn, member_id, now), *_reminders(conn, member_id, done=False)]
        about = _about([entry], everything)
        stays = [hit for hit in about if isinstance(hit, OwnReminder) or hit.id not in going]
        if stays:
            names = _some([_short(conn, member_id, hit, now) for hit in stays])
            lines.append(cli_text.STAYS_TEXT.format(names=names))
    opened = _opened(conn, member_id, going)
    return " ".join([*lines, *_said(opened, is_name_going)]), bool(opened)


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
    is_name_going = _is_name_going(conn, member_id, along)
    lines += _named(conn, member_id, along, now, is_name_going)
    opened = _opened(conn, member_id, set(going))
    return " ".join([*lines, *_said(opened, is_name_going)]), bool(opened)


def _is_name_going(conn: sqlite3.Connection, member_id: int, going: Sequence[Entry]) -> bool:
    """Is a name of the filter among these, or a word called a name? A change counts only if it altered the name."""
    return any(
        e.status == "rejected"
        if isinstance(e.content, Word)
        else isinstance(e.content, Fact)
        and e.content.kind != "circumstance"
        and (e.replaces is None or chat_family._alters_a_name(conn, member_id, e))
        for e in going
    )


def _named(
    conn: sqlite3.Connection, member_id: int, along: Sequence[Entry], now: int, is_name_going: bool
) -> list[str]:
    """What goes along, all of it: nothing goes that was there and that the parent has not read.

    Only the words confirmed as ordinary are not listed if a name goes: `WORDS_AGAIN_TEXT` stands for all of them.
    """
    listed = [e for e in along if not (is_name_going and isinstance(e.content, Word) and e.status == "active")]
    names = ", ".join(_short(conn, member_id, e, now) for e in listed)
    return [cli_text.GOES_ALONG_TEXT.format(names=names)] if listed else []


def _said(opened: list[str], is_name_going: bool) -> list[str]:
    """What it means for the filter, behind everything else."""
    lines = [cli_text.WORDS_AGAIN_TEXT] if is_name_going else []
    return [*lines, cli_text.OPENED_TEXT.format(names=", ".join(map(quote, opened)))] if opened else lines


def ask_to_forget(conn: sqlite3.Connection, member_id: int, wish: chat_facts.ForgetWish, now: int) -> chat_facts.Hint:
    """Ask before anything is deleted, or say which entries it could be."""
    hits = _to_forget(conn, member_id, wish)
    if not hits:
        return _plain(cli_text.NOTHING_KNOWN_TEXT)
    if len(hits) > 1:
        return _which(conn, member_id, hits, now)
    [hit] = hits
    chat_plans.end_talk(member_id)  # the last question of moss is the one that counts
    if isinstance(hit, OwnReminder):
        text, is_opening = _reminder_question(conn, member_id, hit, now)
        is_open = confirm.ask(conn, member_id, "forget", now, reminder_id=hit.id)
    else:
        text, is_opening = _question(conn, member_id, hit, now)
        is_open = confirm.ask(conn, member_id, "forget", now, entry_id=hit.id)
    if not is_open:
        raise RuntimeError("nothing to ask about")
    text = f"{text}\n{cli_text.YES_NO_TEXT}"
    if not is_opening:
        return _plain(text)
    is_name = isinstance(hit, Entry) and isinstance(hit.content, Fact)
    return chat_facts.Hint(text, chat_family._topic_of(hit.content, own=False) if is_name else "animals")


def name_command(conn: sqlite3.Connection, member_id: int, text: str | None, now: int) -> chat_facts.Hint:
    """Claude understood that something is to be forgotten: say how, and ask nothing."""
    wish = chat_facts.forget_wish(f"Vergiss {text}") if text else None
    hits = _to_forget(conn, member_id, wish) if isinstance(wish, chat_facts.ForgetWish) else []
    if not hits:
        return chat_facts.Hint(cli_text.FORGET_HINT, "children")
    if len(hits) > 1:
        return _which(conn, member_id, hits, now)
    [hit] = hits
    name = quote(hit.text if isinstance(hit, OwnReminder) else memory.label(hit.content))
    return _plain(cli_text.MEANT_TEXT.format(name=name, command=_command(hit)))
