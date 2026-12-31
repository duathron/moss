"""What a parent wants to hear at the next date of a kind (part W7-2): "Beim nächsten Schwimmen: ...".

- It is a thought that waits for a word instead of a month, private until its writer shares it. It is told in the week
  and on the morning of the first date with this word, and then rests; with "jedes Mal" it never does.
- A date is an appointment or a rhythm. Every reader compares only with what they see themselves, and what was told
  counts for each of them alone.
- Only a morning that was sent counts as told: if it fails, the next date is the one.
- Nothing here goes to Claude.
"""

import sqlite3
from collections.abc import Callable, Iterable, Sequence
from datetime import date, datetime, timedelta
from typing import Final, NamedTuple

from moss import agenda, briefing, chat_ask, chat_forms, chat_head, chat_plans, keep, memory
from moss.brain import Engine
from moss.briefing import Line, Part
from moss.chat_plans import day_words
from moss.cli_text import quote
from moss.keep import Thought
from moss.scheduler import TZ
from moss.store import CALENDAR_AHEAD
from moss.structure import numbered

MOST_WORD: Final = 60  # characters
MOST_CHARS: Final = 200
MOST_IN_A_WEEK: Final = 4  # lines
MOST_IN_A_MORNING: Final = 10
_TITLE: Final = 40  # characters of a date in a line

HOW_TEXT: Final = "Das habe ich nicht verstanden. Soll ich es mir nur für dich merken, schreib es mit Doppelpunkt, zum "
HOW_TEXT += "Beispiel: Beim nächsten Schwimmen: Badekappe einpacken"
WHICH_TEXT: Final = "Worauf soll ich achten? Schreib ein Wort, das im Kalender steht, zum Beispiel: "
WHICH_TEXT += "Beim nächsten Schwimmen: Badekappe einpacken"
TOO_LONG_TEXT: Final = "Das ist mir zu lang, höchstens {word} Zeichen vor dem Doppelpunkt und {text} dahinter."
SIGN_TEXT: Final = "Ein Zeichen darin kann ich nicht speichern. Schreib es bitte ohne."


class _Date(NamedTuple):
    day: date
    title: str


def _has(query: chat_ask._Query, there: Sequence[str]) -> bool:
    """As `chat_ask._is_about`, for a title that is cut into its words already. "Arzt" finds "Zahnarzt", but
    "Elternabend" not "Eltern kommen": the thought would be told there and rest on the evening it is meant for."""
    return all(
        any(
            chat_ask._is_name(form, w) if n in query.names else len(form) <= len(w) and chat_plans._alike(form, w)
            for form in forms
            for w in there
        )
        for n, forms in enumerate(query.words)
    )


def _dates(
    conn: sqlite3.Connection, member_id: int, words: Iterable[str], first: date, last: date, now: int
) -> dict[str, _Date]:
    """For each of these words the first date in these days that has it, as this parent sees them."""
    dates = {_Date(one.day, one.title) for one in briefing.appointments(conn, member_id, first, last)}
    dates |= {_Date(day, rhythm.text) for rhythm, day in agenda.terms(conn, member_id, first, last)}
    coming = sorted(one for one in dates if one.day >= first)  # not what has begun before
    if not coming:
        return {}
    cut = {one.title: chat_plans._stems(one.title) for one in coming}
    reader, found = chat_ask._Reader(conn, member_id, now), dict[str, _Date]()
    for word in dict.fromkeys(words):
        query = chat_ask._query(word, reader)
        titles = set() if query is None else {title for title, there in cut.items() if _has(query, there)}
        hit = next((one for one in coming if one.title in titles), None)
        if hit is not None:
            found[word] = hit
    return found


def _told_in(
    conn: sqlite3.Connection, member_id: int, first: date, last: date, now: int, written_before: date
) -> list[tuple[_Date, Thought]]:
    """The thoughts that belong to a date in these days, the earliest first."""
    thoughts = keep.thoughts(conn, member_id)
    awake = [
        one for one in thoughts if one.word is not None and not chat_head._sleeps(one) and one.day < written_before
    ]
    found = _dates(conn, member_id, (one.word for one in awake if one.word is not None), first, last, now)
    hits = [(found[one.word], one) for one in awake if one.word in found]
    if not hits:
        return []
    planned = chat_head._became_plans(chat_head._links(conn, member_id), thoughts)
    return sorted(((on, one) for on, one in hits if one.number not in planned), key=lambda hit: hit[0].day)


def _title(title: str) -> str:
    return chat_head._short(title, _TITLE)


# ---- a message ---------------------------------------------------------------------------------------------------


def _note(conn: sqlite3.Connection, member_id: int, form: chat_forms.Form, now: int) -> str:
    word, text = (" ".join((piece or "").split()) for piece in (form.what, form.text))
    if len(word) > MOST_WORD or len(text) > MOST_CHARS:
        return TOO_LONG_TEXT.format(word=MOST_WORD, text=MOST_CHARS)
    if chat_ask._query(word, chat_ask._Reader(conn, member_id, now)) is None:  # "Beim nächsten Termin: ..."
        return WHICH_TEXT
    try:
        number = keep.note_thought(conn, member_id, text, word, now, is_always=form.is_always)
    except memory.EntryError:
        return SIGN_TEXT
    [thought] = [one for one in keep.thoughts(conn, member_id) if one.number == number]  # as it is stored
    here = datetime.fromtimestamp(now, TZ)
    today = here.date()
    # who writes after the swimming of today means the next one
    hits = _dates(conn, member_id, [word], today + timedelta(days=1), today + CALENDAR_AHEAD, now)
    says = f"Ich achte {'jedes Mal ' if form.is_always else ''}auf {quote(word)}"
    unread = ""
    if word in hits:
        on, title = hits[word]
        named = "" if chat_plans._words(title) == chat_plans._words(word) else f" mit {_title(title)}"
        says += f", das nächste Mal am {day_words(on, today)}{named}"
    else:
        says += ", finde aber noch nichts dafür"
        unread = briefing.calendar_text(conn, member_id, here)
        if not unread and briefing.calendar_state(conn, member_id) is None:
            unread = chat_ask.NO_CALENDAR_TEXT
    return " ".join(
        filter(
            None,
            (
                f"Notiert, nur für dich: {numbered(quote(thought.text), number)}.",
                f"{says.removesuffix('.')}.",
                unread,
                f"Teilen: gemeinsam {number}. Weg damit: Vergiss {number}.",
            ),
        )
    )


def claim(
    conn: sqlite3.Connection,
    member_id: int,
    text: str,
    now: int,
    engine: Engine | None,
    send_now: Callable[[str], object] | None,
) -> str | None:
    form = chat_forms.read(text, member_id, now)
    if form is None or form.kind != "next":
        return None
    return HOW_TEXT if form.is_nearly else _note(conn, member_id, form, now)


# ---- the briefings -----------------------------------------------------------------------------------------------


def weekly(conn: sqlite3.Connection, member_id: int, today: date, now: int) -> Part | None:
    """So that there is time to buy a new cap. It counts as told only on the day itself."""
    tomorrow, sunday = today + timedelta(days=1), date.fromordinal(agenda.week_end(today))
    hits = _told_in(conn, member_id, tomorrow, sunday, now, tomorrow)
    if not hits:
        return None
    shown = hits if len(hits) <= MOST_IN_A_WEEK else hits[: MOST_IN_A_WEEK - 1]
    lines = [
        Line(f"Zu {_title(on.title)} am {day_words(on.day, today)}: {chat_head._line(one)}", one.number)
        for on, one in shown
    ]
    if len(shown) < len(hits):
        lines.append(Line(f"und {len(hits) - len(shown)} weitere, alle zeigt: zeig Gedanken"))
    return Part(None, tuple(lines))


def daily(conn: sqlite3.Connection, member_id: int, today: date, now: int) -> Part | None:
    """In full: today it is needed. What finds no room is not noted and comes at the next date."""
    hits = _told_in(conn, member_id, today, today, now, today)
    if not hits:
        return None
    shown, more = hits[:MOST_IN_A_MORNING], len(hits) - MOST_IN_A_MORNING
    lines = [Line(f"Zu {_title(on.title)} heute: {chat_head._line(one, MOST_CHARS)}", one.number) for on, one in shown]
    if more > 0:
        lines.append(Line(f"und {more} weitere, alle zeigt: zeig Gedanken"))

    def sent(told: tuple[int, ...]) -> None:
        keep.told(conn, member_id, told, today)

    return Part(None, tuple(lines), sends=True, sent=sent)
