"""The voluntary protocol of the pilot: what a parent wrote, whether moss has understood it, and what it answered.

Off until a parent writes `Protokoll an`, and then only for that parent. Every text goes through the filter that stands
in front of Claude (`privacy.outgoing`); a message about health, something private or a present leaves only the note
that one was left out. When in doubt it is left out.

It has a file of its own beside the database: not in the backup, not in the schema, and `late` does not see it. The file
also holds who has switched it on, so without the file it is off. Each parent has numbers of their own: a gap would tell
that the other one uses it too. Entries go after 7 days, reported ones 8 weeks after the report.

Nothing here may cost an answer, and no log line carries a text: `before`, `note` and `claim` never raise.
"""

import logging
import re
import sqlite3
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import suppress
from dataclasses import dataclass, field, replace
from datetime import datetime
from functools import cache
from typing import TYPE_CHECKING, Final, Literal

from moss import (
    brain,
    chat_ask,
    chat_care,
    chat_choice,
    chat_dates,
    chat_kind,
    chat_match,
    chat_moved,
    chat_next,
    chat_over,
    chat_plans,
    chat_wait,
    cli_text,
    confirm,
    family,
    keep,
    leakcheck,
    local,
    matching,
    memory,
    only_own,
    privacy,
    protocol_file,
    receipt,
    settling,
    store,
    sundays,
    thinking,
)
from moss.cli_text import CLAUDE_NOTICE, HELP_ALL_TEXT, HELP_TEXT, quote
from moss.only_own import Private, Topics, tells
from moss.scheduler import TZ
from moss.structure import Part, message
from moss.visible import one_form

if TYPE_CHECKING:
    from moss.late import Knew

log = logging.getLogger(__name__)

MAX_TEXT: Final = 1000  # characters of a message in an entry
MAX_REPLY: Final = 300
LISTED: Final = 6  # entries in the answer to `Protokoll`
_SHORT: Final = 110  # characters of each text in it

ON_TEXT: Final = message(
    "Dein Protokoll ist an",
    [
        "Ich notiere jede Nachricht von dir mit Uhrzeit, ob ich sie verstanden habe und den Anfang meiner Antwort, 7 "
        "Tage lang. Namen ersetze ich. Gesundheit, Privates, Geschenke für einen von euch und was dir gefehlt hat "
        "lasse ich aus.",
        "Wer den Pi verwaltet, kann es technisch lesen. Umschriebene Gesundheit und Geschenke erkennt der Filter nicht "
        "immer.",
        Part("", ["Ansehen: Protokoll", "Falsch verstanden: melden", "Ausschalten und sofort löschen: Protokoll aus"]),
    ],
)
OFF_TEXT: Final = "Dein Protokoll ist aus. Einträge und Meldungen von dir sind gelöscht."
FEEDBACK_STAYS_TEXT: Final = " Dein Feedback bleibt. Ansehen und löschen: Feedback"
IS_OFF_TEXT: Final = "Dein Protokoll ist aus. Einschalten: Protokoll an. Dann sage ich dir auch, was ich aufschreibe."
FAILED_TEXT: Final = (
    "Das hat nicht geklappt, an deinem Protokoll ist nichts geändert. Versuch es bitte später noch einmal."
)
UNREADABLE_TEXT: Final = "Dein Protokoll kann ich gerade nicht lesen. Versuch es bitte später noch einmal."
EMPTY_TEXT: Final = "Dein Protokoll ist an, es steht noch nichts darin."
REPORT_OFF_TEXT: Final = (
    "Melden geht nur mit deinem Protokoll, und das ist aus. Einschalten: Protokoll an. Verstehe ich dich danach "
    "falsch, schreib: melden"
)
NO_ENTRY_TEXT: Final = "Eine Nummer {n} gibt es in deinem Protokoll nicht. Alle Nummern zeigt dir: Protokoll"
OMITTED_TEXT: Final = (
    "Nummer {n} habe ich ausgelassen, da steht kein Text. Etwas anderes melden: Schreib Protokoll, dann melden und die "
    "Nummer."
)
NO_TEXT_LEFT_TEXT: Final = (
    "Nummer {n} habe ich nicht verstanden, den Text aber gelöscht, weil er jetzt zu deinen privaten Sachen gehört. Zum "
    "Melden ist nichts mehr da."
)
ALREADY_TEXT: Final = "Nummer {n} ist schon gemeldet."
QUESTION_TEXT: Final = (
    "Genau das würde ich aufheben, acht Wochen lang, für den, der den Pi verwaltet, auch wenn du "
    "den Satz später als Gedanken aufhebst:\n\n{entry}\n\nSoll ich Nummer {n} melden?"
)
REPORTED_TEXT: Final = "Nummer {n} ist gemeldet. Wieder löschen: Protokoll aus. Das löscht dein ganzes Protokoll."
NOT_REPORTED_TEXT: Final = "Gut, ich melde nichts."
PASSED_TEXT: Final = "Gemeldet habe ich nichts."  # above the answer to a message about something else
NO_YES_OR_NO_TEXT: Final = "Das war kein ja oder nein, gemeldet ist nichts."
ONCE_MORE_TEXT: Final = "Noch offen: Soll ich mir {thoughts} als Gedanken merken?"

# ---- what moss says in fixed words -------------------------------------------------------------------------------

# Not one that is about health, a present or something private: such an answer has to be recognised.
_SPOKEN: Final = (
    cli_text.HELP_TEXT,
    cli_text.HELP_ALL_TEXT,
    cli_text.CLAUDE_NOTICE,
    cli_text.FIRST_CONTACT_TEXT,
    cli_text.WELCOME_TEXT,
    cli_text.HELLO_TEXT,
    cli_text.PAUSED_TEXT,
    cli_text.PAUSE_NOTE,
    cli_text.RESUMED_TEXT,
    cli_text.NOT_PAUSED_TEXT,
    cli_text.UNKNOWN_TEXT,
    cli_text.UNKNOWN_AGAIN_TEXT,
    cli_text.NOT_YET_TEXT,
    cli_text.HOUR_OR_HOUSE_TEXT,
    cli_text.DOWN_TEXT,
    cli_text.QUOTA_TEXT,
    cli_text.DAMAGED_TEXT,
    cli_text.ASK_TEXT,
    cli_text.BACK_HINT,
    cli_text.NOTHING_BACK_TEXT,
    cli_text.NOT_BACK_TEXT,
    cli_text.BEFORE_QUESTION_TEXT,
    cli_text.CROSSED_QUESTION_TEXT,
    cli_text.CROSSED_TEXT,
    cli_text.STILL_ASKED_TEXT,
    cli_text.ASKED_ABOVE_TEXT,
    cli_text.UNSURE_FORGET_TEXT,
    cli_text.BEFORE_ANSWER_TEXT,
    cli_text.UNCLEAR_ALARM_TEXT,
    cli_text.QUOTED_SEVERAL_TEXT,
    cli_text.QUOTED_GONE_TEXT,
    cli_text.DISCARDED_TEXT,
    cli_text.EXPIRED_TEXT,
    cli_text.PAST_TEXT,
    cli_text.FAILED_TEXT,
    cli_text.DROPPED_PREFIX,
    cli_text.NO_TIME_TEXT,
    cli_text.WHAT_HOUR_TEXT,
    cli_text.NOT_SURE_TEXT,
    cli_text.TWO_REMINDERS_TEXT,
    cli_text.NO_TEXT_TEXT,
    cli_text.FORGOTTEN_TEXT,
    cli_text.NOT_OPEN_TEXT,
    cli_text.UNSEEN_TEXT,
    cli_text.ENTRY_PAST_TEXT,
    cli_text.STEP_PAST_TEXT,
    cli_text.ENTRY_FAILED_TEXT,
    cli_text.ENTRY_EXPIRED_PREFIX,
    cli_text.UNDONE_TEXTS,
    cli_text.GATHERED_TEXT,
    cli_text.LAPSED_TEXT,
    cli_text.SNOOZE_UNCLEAR_TEXT,
    cli_text.NOTHING_OPEN_TEXT,
    cli_text.NO_ALARM_OPEN_TEXT,
    cli_text.LATER_FAILED_TEXT,
    cli_text.ANSWER_HINTS,
    cli_text.SENTENCE_HINTS,
    cli_text.FORGET_HINT,
    cli_text.QUESTION_TEXTS,
    cli_text.RETURN_TEXTS,
    cli_text.LEFT_OUT_TEXTS,
    cli_text.NO_QUESTION_TEXT,
    cli_text.ENDED_TEXT,
    cli_text.NOT_KEPT_TEXT,
    cli_text.STOPPED_TEXT,
    cli_text.RIGHT_TEXT,
    cli_text.RULE_HINT_TEXT,
    cli_text.HOW_TO_TELL_TEXT,
    cli_text.NOTHING_KNOWN_TEXT,
    cli_text.YES_NO_TEXT,
    chat_ask.NOTHING_OPEN_TEXT,
    chat_ask.NOTHING_OVERDUE_TEXT,
    chat_ask.NO_STEP_LATE_TEXT,
    chat_ask.NO_STEP_FIRST_TEXT,
    chat_ask.NO_STEP_FREE_TEXT,
    chat_ask.NO_MORE_TEXT,
    chat_ask.NO_CALENDAR_TEXT,
    chat_ask.NOTHING_READY_TEXT,
    chat_ask.FIRST_TEXT,
    chat_ask.NOTHING_FIRST_TEXT,
    chat_ask.MORE_TODAY_TEXTS,
    chat_ask.MISSED_TEXT,
    chat_ask.NOTHING_MISSED_TEXT,
    chat_ask.NOTHING_MISSED_BOTH_TEXT,
    chat_ask.FREE_TEXT,
    chat_ask.NOTHING_FREE_TEXT,
    chat_ask.TAKE_TEXT,
    chat_ask.NO_COUNT_TEXT,
    chat_ask.NOTHING_TO_SHARE_TEXT,
    chat_ask.SHARED_OUT_TEXT,
    chat_ask.SHARE_ANEW_TEXT,
    chat_care.ASK_TEXT,
    chat_care.WHEN_TEXT,
    chat_care.WHO_TEXT,
    chat_choice.WHICH_TEXT,
    chat_choice.ONLY_ONE_TEXT,
    chat_dates.CALENDAR_TEXT,
    chat_kind.HELLO_TEXT,
    *(chat_kind.DAY_HELLO_TEXT.format(part=one) for one in ("Morgen", "Tag", "Abend")),
    chat_kind.BYE_TEXT,
    chat_kind.NIGHT_TEXT,
    chat_kind.THANKS_TEXT,
    chat_kind.BACK_TEXT,
    chat_kind.WHAT_I_DO_TEXT,
    chat_match.ONLY_YES_TEXT,
    chat_match.TOO_MANY_TEXT,
    chat_match.NOT_READ_TEXT,
    chat_match.NOTHING_TEXT,
    chat_match.NOT_SURE_TEXT,
    chat_match.ONCE_MORE_TEXT,
    chat_match.THEN_ONCE_MORE_TEXT,
    chat_match.GONE_TEXT,
    chat_match.CROSSED_BARE_TEXT,
    chat_moved.HOW_TEXT,
    chat_next.WHICH_TEXT,
    chat_over.KEEP_TEXT,
    chat_over.NOT_KEPT_TEXT,
    chat_over.OCCASION_TEXT,
    chat_over.OCCASION_ALONE_TEXT,
    chat_over.AGAIN_TEXT,
    chat_over.PART_IS_NEW_TEXT,
    chat_over.TOO_LATE_TEXT,
    chat_over.TWO_TIMES_TEXT,
    chat_plans.NOTHING_CHANGED,
    chat_plans.NOTHING_UNDER_TEXT,
    chat_plans.SHOW_ALL,
    chat_plans.NO_MATCH_TEXT,
    chat_plans.WAITS_HEAD,
    chat_plans.WAITS_LINE,
    chat_plans.WAITS_PLAN,
    chat_plans.WAITS_OTHER,
    chat_plans.NOT_ASSIGNED_TEXT,
    chat_plans.UNSURE_TEXT,
    chat_plans.WAITING,
    chat_plans.CANNOT_THINK,
    chat_plans.UNREAD_DAY_TEXT,
    chat_plans.WHICH_PLAN_TEXT,
    chat_plans.BELONGS_TEXT,
    chat_plans.ONE_OF_THEM_TEXT,
    chat_plans.WHICH_ONE_TEXT,
    chat_wait.HOW_TEXT,
    chat_wait.UNREAD_DAY_TEXT,
    cli_text.NOT_AGREED_TEXT,
    cli_text.NOT_CHANGED_TEXT,
    cli_text.KEEP_REST_TEXT,
    settling.FAMILY_TEXT,
    settling.HEAD_TEXT,
    settling.TIME_TEXT,
    settling.COUNTS_TEXT,
    settling.SKIPPED_TEXT,
    settling.LATER_TEXT,
    settling.NEXT_SUNDAY_TEXT,
    settling.NOT_AGAIN_TEXT,
    settling.LATER_IS_NO_LEAD_TEXT,
    settling.AREA_TEXT,
    settling.SUNDAY_TEXTS,
    *(sundays.AMOUNT_TEXT.format(amount=one, back=b) for one in sundays._NAMED.values() for b in ("mehr", "weniger")),
    sundays.AMOUNT_ENDS,
    *(sundays.LEAD_TEXT.format(lead=one, back=b) for one in sundays._LEAD.values() for b in ("früher", "später")),
    sundays.ONE_BY_ONE_TEXT,
    sundays.AGAIN_TEXT,
    PASSED_TEXT,
)
_SHOWN: Final = {HELP_TEXT: "(die Hilfe)", HELP_ALL_TEXT: "(die Hilfe)", CLAUDE_NOTICE: ""}  # too long for an entry
_SENTENCES: Final = re.compile(r"\n|(?<=[^\W\d][.?!])\s+")  # not behind the number in "am 5. Juli"


def free_answer(does: Iterable[str]) -> str:
    """What stands in the file for an answer of Claude: never its words, only what it would do after a yes."""
    kinds = ", ".join(dict.fromkeys(does))
    return f"(freie Antwort, Vorschlag: {kinds})" if kinds else "(freie Antwort)"


_FREE_ANSWER: Final = r"\(freie Antwort(?:, Vorschlag: [a-zäöü]+(?:, [a-zäöü]+)*)?\)"


def _texts_in(value: object) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        yield from (text for one in value.values() for text in _texts_in(one))
    elif isinstance(value, tuple):
        yield from (text for one in value for text in _texts_in(one))


@cache
def _fixed() -> re.Pattern[str]:
    """Every whole sentence without a gap out of these constants, the longest first. In front of them something in
    quotes: that is never of moss, whatever stands in it."""
    texts = [text.strip() for text in _texts_in(_SPOKEN)]
    found = {one.strip() for text in texts for one in (text, *_SENTENCES.split(text)) if "{" not in one}
    whole = {one for one in found if one.endswith("?") or ((one.endswith((".", "!")) or ": " in one) and " " in one)}
    listed = "|".join(map(re.escape, sorted(whole, key=len, reverse=True)))
    return re.compile(rf"„[^“]*“|(?<!\S)(?P<fixed>{_FREE_ANSWER}|{listed})(?!\S)")


def _parted(reply: str) -> list[tuple[str, bool]]:
    """The answer in pieces: is this one a fixed sentence of moss? Such a sentence tells nothing, so it is neither
    compared with what is private nor filtered."""
    pieces, at = [], 0
    for found in _fixed().finditer(reply):
        if found["fixed"] is not None:
            pieces += [(reply[at : found.start()], False), (found[0], True)]
            at = found.end()
    return [(text, is_fixed) for text, is_fixed in (*pieces, (reply[at:], False)) if text]


# How moss begins a sentence, and its own things: for the answers that are no constant.
_OWN_WORDS: Final = """
    Ab Aber Abgeben Alle Alles Am An Ansehen Antworte Antworten Antwortet Auf Aus Außerdem Bei Beide Bis Bisher Da
    Dabei Dafür Damit Danke Dann Daran Darf Das Davon Dazu Dein Deine Deinen Dem Den Denkt Der Des Die Diese Dieser
    Doch Du Ein Eine Einen Einer Eingeplant Einplanen Einzelheiten Entwurf Er Erinnerung Erinnerungen Erledigt Erst
    Es Euch Eure Falls Festgehalten Frage Fragen Früher Für Geändert Gedanke Gedanken Gehört Gemerkt Geplant Gestern
    Gestrichen Gilt Gut Habe Habt Hast Heute Ich Ihr Im In Ist Ja Jetzt Kein Keine Keinen Kommt Lesen Lies
    Liste Magst Mehr Mein Meine Meinst Meint Mit Moment Morgen Morgenbriefing Nach Nein Neu Nicht Nichts Niemand
    Noch Notiert Nummer Nummern Nur Oder Offen Ohne Passt Plan Pläne Plänen Planen Rückgängig Sag Schon
    Schreib Schritt Schritte Seit Sie Sind So Soll Sonst Stand Steht Stimmt Tag Teilen Termin Termine Über
    Überfällig Übergeben Übernimmst Überspringen Um Und Unter Vergessen Verschoben Vom Von Vor Vorhaben Vorschlag
    Vorschläge Wann War Was Weglassen Weiter Welche Welchen Welcher Wenn Wer Wie Willst Wir Wo Wochenbriefing Wofür
    Womit Zu Zuerst Zum Zur Zurückgenommen Zurücknehmen"""
_CAPITAL: Final = re.compile(r"(?<![\w-])[A-ZÄÖÜ][^\W\d_]*(?![\w-])")
_IN_QUOTES: Final = re.compile(r"„[^“]*(?:“|$)|‚[^‘]*(?:‘|$)")
_NUMBERS: Final = re.compile(  # of its entries, in a list; a phone number has more digits or begins with 0
    r"(?<![\w.,:-])[1-9]\d{0,3}(?:(?:, [1-9]\d{0,3})+(?: und [1-9]\d{0,3})?| und [1-9]\d{0,3})(?!\w|[.,:-]\d|, \d| Uhr)"
)


# A line in which a title can stand without quotation marks: in a list, or with its number in brackets behind it. A
# sentence has them around everything that is not of moss.
_WITH_A_TITLE: Final = re.compile(r"^(?:(?:•|[a-z]\)|\d+) .*|.*\(\d+\)\W*|.*[^“] \(\d+\).*)$", re.MULTILINE)


@cache
def _vocabulary() -> frozenset[str]:
    """The words with a capital that moss itself uses: from its fixed sentences, but nothing that they have in quotes or
    as an example, there a name can stand."""
    texts = [_IN_QUOTES.sub(" ", one) for text in _texts_in(_SPOKEN) for one in _SENTENCES.split(text)]
    spoken = " ".join(text.partition("eispiel")[0].partition(": ")[0] for text in texts)
    return frozenset(_CAPITAL.findall(f"{spoken} {_OWN_WORDS}"))


def _own_and_others(text: str, people: frozenset[str]) -> Iterator[tuple[str, bool]]:
    """A part of the answer in pieces: is this one a word of moss itself? What stands in quotes never is, nor in a line
    that can have a title without them: cut at a word like "Familie", a name would look like none. And no word in a name
    of the family. Whatever moss does not know as its own goes through the filter."""
    at = 0
    quoted = [found.span() for pattern in (_IN_QUOTES, _WITH_A_TITLE) for found in pattern.finditer(text)]
    words = [found for found in _CAPITAL.finditer(text) if found[0] in _vocabulary()]
    for found in sorted((*words, *_NUMBERS.finditer(text)), key=lambda one: one.start()):
        is_quoted = any(start <= found.start() < end for start, end in quoted)
        if not is_quoted and people.isdisjoint(chat_plans._words(found[0])):
            yield text[at : found.start()], False
            yield found[0], True
            at = found.end()
    yield text[at:], False


def _own_words(reply: str) -> str:
    """The answer without the fixed sentences."""
    return "\n".join(text for text, is_fixed in _parted(reply) if not is_fixed)


# ---- what must not stand in it -----------------------------------------------------------------------------------

# Words with which moss or a parent says that something is for one person only.
_FOR_ONE: Final = re.compile(
    r"\b(?:privat|geheim|heimlich|ueberrasch|verrat|vertraulich)\w*|\bnur (?:fuer (?:mich|dich)|du|ich|dir|mir)\b"
    r"|\bbleib\w* (?:\w+ )?unter uns\b|\bunter uns (?:\w+ )?bleib"
)
_FOR_BOTH: Final = re.compile(r"\bfür euch(?: beide)?\b")  # so moss says that something is shared
_HEAD: Final = re.compile(r"kopf\b")
_THOUGHTS: Final = re.compile(r"\bgedanken?\b")
_COUNTS: Final = re.compile(
    r"\b\d+ (?:\w+ ){0,2}(?:schritte?|vorhaben|plan|plaenen?|erinnerungen?|eintraege?|dinge?|sachen?|termine?"
    r"|vorschlaege?)\b"
    r"|\bweitere\b"
)
_COUNTED: Final = re.compile(  # "Deine Erinnerungen: 2", but no day and no clock time
    r"\b(?:Schritte|Vorhaben|Pläne|Erinnerungen|Einträge|Dinge|Sachen|Termine|Vorschläge): \d+\b(?![.:]\d| Uhr)"
)
_LIST_LINES: Final = 4  # so many lines, without the empty ones: a list, and what is private can be one of them


# What the messages of the last day were about that were left out for their own words. Only in memory: the next one is
# often the same thing again without the word "Geschenk" or "privat", and nothing stored tells what it is about.
# `True`: no rule of the code has said so, only the small model.
_left_out: dict[int, list[tuple[int, str, bool]]] = {}


_ORDERS: Final = chat_plans._set("merk merke plane zeig zeige schreib schreibe weisst erinnere kopf leeren")


def _things(text: str) -> str:
    return " ".join(word for word in matching.read(text).things if chat_plans.key(word) not in _ORDERS)


def _recent(member_id: int, now: int, *, by_rule: bool = False) -> list[str]:
    kept = [one for one in _left_out.get(member_id, []) if 0 <= now - one[0] <= 86400]
    _left_out[member_id] = kept
    return [text for _, text, is_by_model in kept if not (by_rule and is_by_model)]


def leave_out(member_id: int, now: int, text: str, *, by_model: bool = False) -> None:
    """What this message is about stays here from now on, whoever names it."""
    _left_out.setdefault(member_id, []).append((now, _things(text), by_model))


def let_go(member_id: int, at: int) -> None:
    """The parent releases the message of this time, which only the small model has held."""
    _left_out[member_id] = [one for one in _left_out.get(member_id, []) if not (one[0] == at and one[2])]


@dataclass(frozen=True, repr=False)
class Heard:
    """One message and what moss made of it. `by` None: it had crossed a text of moss and was not taken up. `is_unread`:
    nobody has understood it, and the only thought in the answer is the offer to keep it as one. `is_for_writer`: see
    `sundays.is_only_for_the_writer`. `is_released`: the parent has let Claude read it, though the small model keeps it
    here. In the protocol it is left out all the same."""

    text: str = field(repr=False)
    reply: str = field(repr=False)
    by: Literal["code", "claude", "nobody", "down"] | None
    asked: bool
    is_unread: bool
    empties_head: bool
    is_for_writer: bool
    is_released: bool = False


def _begins_with(text: str, words: Iterable[str]) -> bool:
    """Does a word of the text begin with one of these? "Ute" is not in "heute"."""
    return any(re.search(rf"(?<!\w){re.escape(word)}", text) for word in words)


def _in_place(text: str, filtered: str) -> str:
    """The filter takes the space around a piece away."""
    begin = text[: len(text) - len(text.lstrip())]
    return f"{begin}{filtered.strip()}{text[len(text.rstrip()) :]}" if text.strip() else text


def _is_for_one(words: str, text: str, names: Sequence[privacy.Name], reader: thinking.Reader) -> bool:
    """Private, or a present? `words`: the text, folded."""
    return bool(
        _FOR_ONE.search(words)
        or thinking.is_a_present([text], names)
        or reader.read(text).receivers()  # "für Jonas" can be a present without the word
    )


def only_for_one(
    conn: sqlite3.Connection, member_id: int, now: int, *, offered: tuple[str, ...] = (), by_rule: bool = False
) -> Callable[[str], bool]:
    """The question whether a text is about a present or something private, as far as moss can tell now. `offered`: see
    `is_confidential`. `by_rule`: without what only the small model has kept here today."""
    names, _ = family.for_filter(conn, member_id)
    private = only_own.of(conn, member_id, datetime.fromtimestamp(now, TZ).date())
    gathered = private.gathered - {*offered}
    things = {*private.kept, *private.offered, *gathered, *store.titles_that_stay(conn)}
    things |= {*_recent(member_id, now, by_rule=by_rule)}
    topics, reader = Topics(things, private.people), thinking.Reader(names)

    def is_for_one(text: str) -> bool:
        return (
            _is_for_one(" ".join(chat_plans._words(text)), text, names, reader)
            or topics.are_in(text)
            or _begins_with(leakcheck.fold(text), private.hidden)
        )

    return is_for_one


def is_confidential(
    conn: sqlite3.Connection, member_id: int, now: int, text: str, *, offered: tuple[str, ...] = ()
) -> bool:
    """Is this text about health, a present or something private, as far as moss can tell now? In doubt it is, also if
    the small model should say something and does not. `offered`: thoughts that wait for a yes and count for nothing,
    because they are only the last message, which nobody has understood."""
    names, _ = family.for_filter(conn, member_id)
    return (
        only_for_one(conn, member_id, now, offered=offered)(text)
        or privacy.is_health(text, names)
        or local.here().stays(text)
        or local.here().is_unsaid(text)
    )


def _filtered(
    conn: sqlite3.Connection, member_id: int, now: int, heard: Heard, was: Private, after: Private
) -> tuple[str, str] | None:
    """The message and the answer as they may stand in the file. None: it is left out."""
    if heard.is_for_writer:
        leave_out(member_id, now, heard.text)
        return None
    if heard.empties_head or len(heard.text) > brain.MAX_INPUT_CHARS:
        return None
    # an offer that is over because of this message tells nothing of it
    if was.kept - was.offered != after.kept - after.offered:
        return None
    pieces = _parted(heard.reply)
    reply = "".join(_SHOWN.get(text, text) for text, _ in pieces)
    rest = "\n".join(text for text, is_fixed in pieces if not is_fixed)
    both = f"{heard.text}\n{rest}"
    folded = [" ".join(chat_plans._words(text)) for text in (heard.text, reply)]
    names, plain_words = family.for_filter(conn, member_id)
    reader = thinking.Reader(names)
    is_for_one = [
        _is_for_one(words, text, names, reader)
        for words, text in zip(folded, (heard.text, _FOR_BOTH.sub("", rest)), strict=True)
    ]
    is_by_rule = is_for_one[0] or _HEAD.match(folded[0]) is not None or privacy.is_health(heard.text, names)
    if is_by_rule or (local.here().holds(heard.text) and not heard.is_released):
        leave_out(member_id, now, heard.text, by_model=not is_by_rule)
        return None
    if is_for_one[1]:
        return None
    people = after.people
    # a word that a parent has called a name may be one of moss's own as well: in the file it is a name
    called = {key for word in memory.called_names(conn) for key in chat_plans._words(word)}
    not_own = people | called | {f"{key}s" for key in called}
    if tells(both, _recent(member_id, now, by_rule=heard.is_released), people):
        return None
    if not heard.is_unread and _THOUGHTS.search(folded[1]):
        return None
    if tells(both, was.kept | after.offered, people) or _begins_with(leakcheck.fold(both), after.hidden):
        return None
    if not heard.is_unread and tells(both, after.gathered, people):
        return None
    if was.kept and (
        sum(map(bool, reply.split("\n"))) >= _LIST_LINES or _COUNTS.search(folded[1]) or _COUNTED.search(reply)
    ):
        return None
    today = datetime.fromtimestamp(now, TZ).date()
    said = frozenset(chat_plans._words(heard.text))

    parts = [
        part
        for text, is_fixed in pieces
        for part in (
            ((text, True),)
            if is_fixed and (text in _SHOWN or not_own.isdisjoint(chat_plans._words(text)))
            else _own_and_others(text, not_own | said)  # an address in it is not cut at a word of moss
        )
        if part[0]
    ]
    whole = [heard.text, rest, *(text for text, is_fixed in pieces if not is_fixed)]
    others = [heard.text, *(text for text, is_own in parts if not is_own and text.strip())]
    filtered: tuple[str, ...] = ()
    # First as a whole: a sentence cut into pieces could hide what it is about. Then the pieces, for the file.
    for texts in (whole, others):
        found = privacy.outgoing(
            "verstehen",
            [privacy.Piece(text=text, private=False, health=False, creator=0) for text in texts],
            names=names,
            plain_words=plain_words,
            asked_by=None,
            today=today,
            birthday=None,
        )
        if isinstance(found, privacy.NotSent):
            return None
        filtered = found.texts
    message, rests = filtered[0], iter(filtered[1:])
    answer = "".join(
        _SHOWN.get(text, text) if is_own or not text.strip() else _in_place(text, next(rests)) for text, is_own in parts
    )
    return protocol_file.cut(message, MAX_TEXT), protocol_file.cut(answer.strip(), MAX_REPLY)


# ---- one message -------------------------------------------------------------------------------------------------


def before(conn: sqlite3.Connection, member_id: int, now: int) -> Private | None:
    """How it was before moss took up a message, also without a protocol: `note` needs it. None: nobody knows."""
    try:
        return only_own.of(conn, member_id, datetime.fromtimestamp(now, TZ).date())
    except Exception as exc:
        log.warning("protocol not written: %s", type(exc).__name__)
        return None


def note(
    conn: sqlite3.Connection, member_id: int, now: int, was: Private | None, heard: Heard
) -> tuple[str, str] | None:
    """Writes the entry of this message, if this parent has a protocol. The answer stands already: whatever goes wrong
    here, nobody notices. Returns the message and the answer as they may stand in a file, also without a protocol: for
    `feedback`. None: they are left out."""
    if was is None:
        return None
    texts = None
    try:
        after = only_own.of(conn, member_id, datetime.fromtimestamp(now, TZ).date())
        both = {one.text for one in keep.thoughts(conn, member_id) if one.is_report}
        told = (was.offered & both) - after.kept  # this message is the yes: from now on the other parent reads it too
        was = replace(was, kept=was.kept - told, offered=was.offered - told)
        # forgotten just now: the next message can name it once more
        _left_out.setdefault(member_id, []).extend((now, thing, False) for thing in was.kept - after.kept)
        with suppress(ValueError):  # the names of the family cannot be read
            texts = _filtered(conn, member_id, now, heard, was, after)
        # also what this very message has forgotten
        private = replace(after, kept=was.kept | after.kept, reminders=was.reminders | after.reminders)
        _write(conn, member_id, now, heard, private, None if heard.is_released else texts)
    except protocol_file.Missing:
        pass
    except Exception as exc:
        log.warning("protocol not written: %s", type(exc).__name__)
    return texts


def _write(
    conn: sqlite3.Connection, member_id: int, now: int, heard: Heard, private: Private, texts: tuple[str, str] | None
) -> None:
    message, reply = texts or (None, None)
    by = "" if texts is None else heard.by or "crossed"
    path = protocol_file.path_beside(conn)
    with protocol_file.opened(path) as file:
        if not protocol_file.is_on(file, member_id):
            return
        _take_out(file, (str(path), member_id), private)
        file.execute(
            "INSERT INTO note (member_id, number, at, by, asked, text, reply) "
            "SELECT ?1, (SELECT ifnull(max(number), 0) + 1 FROM note WHERE member_id = ?1), ?2, ?3, ?4, ?5, ?6",
            (member_id, now - now % 60, by, texts is not None and heard.asked, message, reply),
        )
    _compared[str(path), member_id] = private


# What the entries of a parent have been compared with, per file. Only in memory: after a restart once with everything.
_compared: dict[tuple[str, int], Private] = {}


def _take_out(file: sqlite3.Connection, key: tuple[str, int], after: Private) -> None:
    """Something has become private later, out of a message that nobody had understood, in the calendar or because the
    parent says so: the entries that tell of it go. A reported one goes only for a private reminder that was saved, and
    only if every topic of that reminder is in it: the parent has read exactly that text and has said yes. An offer,
    refused or still waiting, takes no reported one. That moss had not understood a message stays, without a word of
    it: these are the ones the protocol is there for."""
    before, member_id = _compared.get(key), key[1]
    if before is not None and before.people != after.people:
        before = None
    new = after.kept if before is None else after.kept - before.kept
    # not out of `new`: as an offer the text was known before its yes
    saved = after.reminders if before is None else after.reminders - before.reminders
    # "heimlich die Kette" is about the necklace
    things = [_FOR_ONE.sub(" ", " ".join(chat_plans._words(one))) for one in saved]
    topics, reminders = Topics(new, after.people), [Topics([one], after.people) for one in things]
    for entry in protocol_file.entries(file, member_id) if new or saved else ():
        if entry.is_left_out:
            continue
        told = f"{entry.text}\n{_own_words(entry.reply or '')}"
        if topics.are_in(told) if entry.reported_at is None else any(one.are_all_in(told) for one in reminders):
            file.execute(
                "UPDATE note SET by = ?, asked = 0, text = NULL, reply = NULL, reported_at = NULL "
                "WHERE member_id = ? AND number = ?",
                (entry.by if entry.by in protocol_file.NOT_UNDERSTOOD else "", member_id, entry.number),
            )


# ---- the commands ------------------------------------------------------------------------------------------------

_SHOW: Final = re.compile(r"(?:(?:zeig|zeige)(?: mir)? )?(?:(?:das|mein) )?protokoll(?: (?:an)?zeigen)?")
_SWITCH: Final = re.compile(
    r"(?:(?:schalte )?(?:(?:das|mein) )?)protokoll (?:(an|ein|einschalten|anschalten|anmachen|starten)"
    r"|(?:aus|ausschalten|abschalten|ausmachen|beenden|loeschen))"
)
_REPORT: Final = re.compile(r"(?:das )?meld(?:en|e)(?: (?:das|(?:nummer |nr )?(\d{1,6})))?")


@dataclass(frozen=True)
class Reply:
    """`said`: what the answer was, for `receipt.last_text`."""

    text: str = field(repr=False)
    said: receipt.LastText


# Thoughts moss had offered to keep when `melden` came. Only in memory, like the question about the report.
_waiting: dict[int, tuple[str, ...]] = {}


def claim(
    conn: sqlite3.Connection, member_id: int, typed: str, now: int, knew: Knew | None, thoughts: tuple[str, ...]
) -> Reply | None:
    """`Protokoll`, `Protokoll an`, `Protokoll aus`, `melden` and `melden 3`. None: it is something else. `thoughts`:
    this message has passed over the offer to keep them; `ask_again` brings it back."""
    reply = _claimed(conn, member_id, typed, now)
    if reply is not None and (thoughts or not has_asked(conn, member_id, now, knew)):
        _waiting[member_id] = thoughts
    return reply


def ask_again(conn: sqlite3.Connection, member_id: int, now: int) -> str | None:
    """The offer to keep these thoughts once more, now as the last question of moss."""
    return offer_again(conn, member_id, _waiting.pop(member_id, ()), now)


def offer_again(conn: sqlite3.Connection, member_id: int, thoughts: tuple[str, ...], now: int) -> str | None:
    if not thoughts or not confirm.gather(conn, member_id, memory.Gathered("thoughts", thoughts), now):
        return None
    return ONCE_MORE_TEXT.format(thoughts=", ".join(map(quote, thoughts)))


def _said(typed: str) -> str:
    return " ".join(w for w in chat_plans._words(one_form(typed)) if w not in chat_plans._PARTICLES)


def is_about(typed: str) -> bool:
    """Is this message a command of this file? Decided by the text alone."""
    return any(form.fullmatch(_said(typed)) for form in (_SHOW, _SWITCH, _REPORT))


def _claimed(conn: sqlite3.Connection, member_id: int, typed: str, now: int) -> Reply | None:
    said = _said(typed)
    switch, report = _SWITCH.fullmatch(said), _REPORT.fullmatch(said)
    info = receipt.LastText("info", now)
    if switch is not None and "?" not in typed:
        return _switched(conn, member_id, bool(switch[1]), now)
    if switch is None and report is None and _SHOW.fullmatch(said) is None:
        return None
    try:
        return _shown(conn, member_id, report, now)
    except Exception as exc:  # also for a value in the file that no version of moss has written
        log.warning("protocol not read: %s", type(exc).__name__)
        return Reply(UNREADABLE_TEXT, info)


def _shown(conn: sqlite3.Connection, member_id: int, report: re.Match[str] | None, now: int) -> Reply:
    """The last entries, or with `report` the one that can be reported."""
    entries, info = _own(conn, member_id, now), receipt.LastText("info", now)
    if entries is None:
        return Reply(IS_OFF_TEXT if report is None else REPORT_OFF_TEXT, info)
    if not entries:
        return Reply(EMPTY_TEXT, info)
    if report is None:
        return Reply(_listed(entries), info)
    number = entries[0].number if report[1] is None else int(report[1])
    entry = next((one for one in entries if one.number == number), None)
    if entry is None:
        return Reply(NO_ENTRY_TEXT.format(n=number), info)
    if entry.reported_at is not None:
        return Reply(ALREADY_TEXT.format(n=number), info)
    if entry.is_left_out:
        is_misread = entry.by in protocol_file.NOT_UNDERSTOOD
        return Reply((NO_TEXT_LEFT_TEXT if is_misread else OMITTED_TEXT).format(n=number), info)
    asked = receipt.LastText("info", now, number=number, about="report")
    return Reply(QUESTION_TEXT.format(entry=entry.lines(), n=number), asked)


def _own(conn: sqlite3.Connection, member_id: int, now: int) -> list[protocol_file.Entry] | None:
    """The latest first. None: it is off."""
    try:
        with protocol_file.opened(protocol_file.path_beside(conn)) as file:
            if not protocol_file.is_on(file, member_id):
                return None
            protocol_file.delete_old(file, now)
            return protocol_file.entries(file, member_id)
    except protocol_file.Missing:
        return None


def is_on(conn: sqlite3.Connection, member_id: int, now: int) -> bool:
    return _own(conn, member_id, now) is not None


def _listed(entries: list[protocol_file.Entry]) -> str:
    last = entries[:LISTED]
    head = "Dein Protokoll" if len(last) == len(entries) else f"Dein Protokoll, die letzten {len(last)}"
    end = "Falsch verstanden? Schreib: melden und die Nummer"
    blocks: list[Part | str] = []
    for one in reversed(last):
        what, *texts = one.lines(_SHORT).split("\n")
        blocks.append(Part(what, texts) if texts else what)
    return message(head, ["Namen sind ersetzt.", *blocks], end)


def _switched(conn: sqlite3.Connection, member_id: int, on: bool, now: int) -> Reply:
    try:
        with protocol_file.opened(protocol_file.path_beside(conn), create=on) as file:
            if on:
                file.execute("INSERT OR IGNORE INTO taking_part VALUES (?)", (member_id,))
            else:
                for table in ("taking_part", "note"):
                    file.execute(f"DELETE FROM {table} WHERE member_id = ?", (member_id,))  # noqa: S608
                _left_out.pop(member_id, None)
        memory.end_undo(conn, member_id)  # `zurück` must not take back what was before
    except protocol_file.Missing:
        pass
    except (sqlite3.Error, store.StoreError) as exc:
        log.warning("protocol not switched: %s", type(exc).__name__)
        return Reply(FAILED_TEXT, receipt.LastText("info", now))
    back = receipt.LastText("info", now, about="setting", thing="Protokoll aus" if on else "Protokoll an")
    return Reply(ON_TEXT if on else OFF_TEXT + _about_feedback(conn, member_id, now), back)


def _about_feedback(conn: sqlite3.Connection, member_id: int, now: int) -> str:
    try:
        has_some = bool(protocol_file.feedback_of(conn, member_id, now))
    except sqlite3.Error, store.StoreError:  # the protocol is off all the same
        return ""
    return FEEDBACK_STAYS_TEXT if has_some else ""


def _asked_about(conn: sqlite3.Connection, member_id: int, now: int, knew: Knew | None) -> int | None:
    """The number in "Soll ich Nummer 3 melden?", if that is the last thing moss has written that its writer could
    know."""
    if not receipt.has_written_about(member_id, "report"):
        return None
    last = receipt.last_text(conn, member_id, now, knew)
    if last is None or last.about != "report" or not 0 <= now - last.at <= confirm.TTL_SECONDS:
        return None
    return last.number


def has_asked(conn: sqlite3.Connection, member_id: int, now: int, knew: Knew | None) -> bool:
    return _asked_about(conn, member_id, now, knew) is not None


def answer(
    conn: sqlite3.Connection, member_id: int, typed: str, now: int, knew: Knew | None, *, is_later: bool
) -> Reply | None:
    """The yes or no to "Soll ich Nummer 3 melden?", also as `ja 3`; with another number it is about something else. A
    yes to anything else reports nothing. `is_later`: `später` is no answer to it and postpones nothing."""
    said, numbered = confirm.read_answer(typed), confirm._NUMBERED.fullmatch(typed.strip())
    if said is None and numbered is None and not is_later:
        return None
    number = _asked_about(conn, member_id, now, knew)
    if number is None or (numbered is not None and int(numbered[2]) != number):
        return None
    info = receipt.LastText("info", now)
    if is_later:
        return Reply(NO_YES_OR_NO_TEXT, info)
    if not (numbered[1] in confirm.YES if numbered is not None else said is not None and said.yes):
        return Reply(NOT_REPORTED_TEXT, info)
    try:
        with protocol_file.opened(protocol_file.path_beside(conn)) as file:
            changed = file.execute(
                "UPDATE note SET reported_at = ? WHERE member_id = ? AND number = ? AND text IS NOT NULL",
                (now, member_id, number),
            ).rowcount
    except (protocol_file.Missing, sqlite3.Error, store.StoreError) as exc:
        log.warning("protocol not written: %s", type(exc).__name__)
        return Reply(FAILED_TEXT, info)
    return Reply((REPORTED_TEXT if changed else NO_ENTRY_TEXT).format(n=number), info)
