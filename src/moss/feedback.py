"""`Feedback: Termin wird nicht richtig erkannt`: what a parent wants to say about moss, for whoever looks after the
device (part W12-2).

- One message, stored at once: no switch, no number, no yes. `chat.respond` asks here before anything else, so whatever
  moss waits for stays as it was, and nothing of it goes to Claude or becomes a thought, a plan or a protocol entry.
- Names are replaced as in the protocol. What sounds like health, a present or something private is stored too, for the
  parent wrote it for this, but marked (`Feedback.is_confidential`).
- Beside it stands how moss took the message before it. That is said in fixed words only, and moss may ask once
  whether to lay the message itself beside. If the protocol would leave that message out (health, private, a present),
  the note is the same as if there had been none, and moss does not ask: nobody learns why.
- The last message is only in memory, as the protocol would write it, and for half an hour.

It has a file of its own (`protocol_file`): not in the backup, entries go after eight weeks. No log line has a text.
"""

import logging
import re
import sqlite3
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field, replace
from datetime import datetime
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING, Final, Literal

import moss
from moss import chat_plans, cli_text, confirm, family, privacy, protocol, protocol_file, receipt, settling, store
from moss.scheduler import TZ
from moss.visible import one_form

if TYPE_CHECKING:
    from moss.late import Knew

log = logging.getLogger(__name__)

MAX_TEXT: Final = 1000  # characters
LAST_SECONDS: Final = 30 * 60  # so long the message before it counts
LISTED: Final = 6
_SHORT: Final = 110  # characters of each text in the list
_LONGEST_ANSWER: Final = 300  # characters of the fixed answer in the note

EXAMPLE: Final = "Feedback: Termin wird nicht richtig erkannt"
NOTED_TEXT: Final = "Danke, ist notiert."
WHO_READS_TEXT: Final = (
    " Wer sich um den Pi kümmert, kann es lesen. Namen ersetze ich, und nach acht Wochen lösche ich es."
)
MAY_I_TEXT: Final = "Soll ich deine Nachricht davor dazulegen? Sie steht dann so da: „{text}“"
BESIDE_TEXT: Final = "Gut, sie liegt dabei."
NOT_BESIDE_TEXT: Final = "Gut, dann ohne. Dein Feedback ist notiert."
BESIDE_FAILED_TEXT: Final = "Das Dazulegen hat nicht geklappt. Dein Feedback selbst ist notiert."
FAILED_TEXT: Final = "Das konnte ich gerade nicht notieren. Schick es bitte später noch einmal."
WHAT_TEXT: Final = f"Was klappt nicht? Schreib es in eine Nachricht, zum Beispiel: {EXAMPLE}"
NOTHING_TEXT: Final = f"Von dir ist kein Feedback da. Klappt etwas nicht, schreib zum Beispiel: {EXAMPLE}"
TOO_LONG_TEXT: Final = "Das ist zu lang, notiert ist nichts. Es gehen {most} Zeichen, deins hat {n}. Teil es bitte auf."
UNREADABLE_TEXT: Final = "Dein Feedback kann ich gerade nicht lesen. Versuch es bitte später noch einmal."
DELETED_TEXT: Final = "Nummer {n} ist gelöscht."
NO_SUCH_TEXT: Final = "Eine Nummer {n} gibt es in deinem Feedback nicht. Alle Nummern zeigt dir: Feedback"
NOT_DELETED_TEXT: Final = "Das Löschen hat nicht geklappt. Versuch es bitte später noch einmal."
NOT_SHOWN_TEXT: Final = "vertraulich, darum hier ohne Text"  # see `_listed`


# ---- is it feedback? ---------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Meant:
    kind: Literal["say", "empty", "show", "delete"]
    text: str = field(default="", repr=False)
    number: int = 0


_HEAD: Final = re.compile(r"[\W_]*(?P<word>feed[ -]?back\w*|[^\W\d_]+)", re.IGNORECASE)
_BEFORE: Final = re.compile(r"[\W_]*(?:(?:hier|noch|ein|mein|kurzes|kleines|weiteres) ){1,3}(?=\w+\s*:)", re.IGNORECASE)
_SIGN: Final = re.compile(r"(?:\s+(?:an|für|fuer|zu)\s+moss)?[ \t]*(?:[:;]|\n)", re.IGNORECASE)
_SHOW: Final = re.compile(r"(?:(?:zeig|zeige) (?:mir )?)?(?:(?:mein|das) )?feedback(?: (?:an)?zeigen)?")
_DELETE: Final = re.compile(
    r"(?:loesche? (?:das |mein )?feedback|feedback loeschen?|feedback(?= (?:nummer |nr )?\d+ loeschen))"
    r"(?: (?:nummer |nr )?(?P<number>\d{1,6}))?(?: loeschen)?"
)
# Behind the bare word they say whose feedback it is, or what about: then it is a thing of the family.
_TIES: Final = chat_plans._set(
    "vom von an am zum zur zu fuer aus bei beim der des dem wegen ueber mit nach im in auf und oder"
)
_OF_MOSS: Final = re.compile(
    r"\b(?:moss|app|chat|\w*briefings?|erinnerung(?:en)?|protokoll|antwort(?:en)?|nachricht(?:en)?)\b"
)
_ORDERS: Final = chat_plans._set(
    """erinner erinnere plan plane merk merke notier notiere trag trage schreib schreibe schick schicke zeig zeige sag
    frag gib hol loesch loesche vergiss verschieb verschiebe streich streiche weisst ruf bring kauf bestell"""
)
_TO_DO: Final = chat_plans._set(
    """abholen holen einholen geben abgeben weitergeben schicken abschicken senden schreiben lesen durchlesen besprechen
    planen einplanen erinnern merken nachfragen fragen anfordern ausfuellen mitnehmen mitbringen vorbereiten eintragen
    kaufen drucken ausdrucken unterschreiben anrufen erledigen beantworten weiterleiten sammeln machen
    abgegeben gegeben geschickt geschrieben erledigt gemacht fertig da offen eingeholt fehlt"""
)
_COMPLAINS: Final = chat_plans._set(
    "nicht nichts nie kein keine keinen kann kannst konnte laesst wird werden falsch zu"
)
_JUDGES: Final = chat_plans._set(
    """gut super toll prima klasse schoen hilfreich schlecht doof bloed nervig nervt langsam lang falsch kompliziert
    viel viele oft spaet frueh wenig wenige kurz"""
)


def meant(typed: str, now: int) -> Meant | None:
    """None: it is a message like any other. With a colon, or with the text on the next line, the word alone decides,
    also mistyped. Without one, only `Feedback` counts, and in doubt it is no feedback."""
    text = one_form(typed)
    said = " ".join(chat_plans._words(text)).replace("feed back", "feedback")
    if _SHOW.fullmatch(said) and ":" not in text:
        return Meant("show")
    if (delete := _DELETE.fullmatch(said)) is not None:
        return Meant("delete", number=int(delete["number"])) if delete["number"] else Meant("show")
    start = found.end() if (found := _BEFORE.match(text)) is not None else 0
    if (head := _HEAD.match(text, start)) is None:
        return None
    word = re.sub(r"[ -]", "", chat_plans.key(head["word"]))
    sign = _SIGN.match(text, head.end())
    if sign is not None and (
        privacy._is_near(word, "feedback", 2) or privacy._is_near(word, "rueckmeldung", 1)  # not "Rückbildung"
    ):
        return _said(typed, text[sign.end() :])
    if start or sign is not None or not privacy._is_near(word, "feedback", 1):
        return None
    rest = text[head.end() :]
    if not chat_plans._words(rest):  # "Fedback", "feedback bitte" is none
        return Meant("show")
    return _said(typed, rest) if _is_about_moss(rest, now) else None


def _said(typed: str, rest: str) -> Meant:
    text = rest.strip(' \t\n-–:;,“”"').strip()
    return Meant("say", text) if chat_plans._words(text) else Meant("empty")


def _is_about_moss(rest: str, now: int) -> bool:
    """Nothing in it looks like a time or an order to moss, nor like something to do."""
    words = chat_plans._words(rest)
    if settling._names_a_day(rest, now) or not _ORDERS.isdisjoint(words):
        return False
    is_too_much = words[0] == "zu" and not _JUDGES.isdisjoint(words[1:2])  # "zu viele Fragen", not "zu Mikas Referat"
    if words[0] in _TIES and not is_too_much and _OF_MOSS.search(" ".join(words)) is None:
        return False
    if words[-1] in _TO_DO and _COMPLAINS.isdisjoint(words):
        return False
    return len(words) > 2 or not _JUDGES.isdisjoint(words)


# ---- the message before it ---------------------------------------------------------------------------------------


@dataclass(repr=False)
class Last:
    """`note`: how moss took it, in fixed words. `is_open`: the answer asked something. `was_asked`: moss has asked
    whether to lay it beside."""

    at: int
    text: str
    note: str
    is_open: bool
    was_asked: bool = False


_last: dict[int, Last] = {}  # only in memory
_offered: dict[int, tuple[int, str]] = {}  # the feedback to which this text could be laid. Only in memory

By = Literal["code", "small", "claude", "nobody", "down"]
_BY_TEXTS: Final[dict[By | None, str]] = {
    "code": "vom Programm verstanden",
    "small": "vom kleinen Sprachmodell verstanden",
    "claude": "von Claude verstanden",
    "nobody": "von niemandem verstanden",
    "down": "nicht verstanden, Claude war nicht erreichbar",
    None: "nicht aufgenommen, überschnitten",
}
_OUTCOMES: Final = {
    "question": "eine Frage gestellt",
    "choice": "zur Auswahl gestellt",
    "time": "nach der Zeit gefragt",
    "changed": "etwas geändert",
    "back": "etwas zurückgenommen",
}


def take_last(member_id: int) -> Last | None:
    """A new message begins: if nobody calls `remember` for it, there is none any more."""
    return _last.pop(member_id, None)


def remember(
    member_id: int, now: int, text: str, reply: str, by: By | None, *, asked: bool, answered: Last | None
) -> None:
    """This message, as the protocol would write it, and what moss made of it. Not for one that the protocol leaves out.
    `answered`: it was only a yes or no to what moss had said to this one, which stays the one that a feedback means."""
    is_open = asked or settling.asks(reply)
    if answered is not None:
        _last[member_id] = replace(answered, is_open=is_open)
        return
    kind = None if (last := receipt.last_reply(member_id)) is None else last.kind
    outcome = _OUTCOMES.get(kind or "", "nachgefragt" if asked else "geantwortet")
    note = f"{_BY_TEXTS[by]}, {outcome}. Antwort: „{fixed_answer(reply)}“"
    _last[member_id] = Last(now, text, note, is_open)


def _before(member_id: int, now: int) -> Last | None:
    last = _last.get(member_id)
    if last is not None and not 0 <= now - last.at <= LAST_SECONDS:
        del _last[member_id]
        return None
    return last


@cache
def _templates() -> tuple[tuple[re.Pattern[str], str], ...]:
    """Every line that moss can say, with "…" for each gap. The longest come first."""
    texts = protocol._texts_in((*cli_text.constants(), *protocol._SPOKEN))
    found = []
    for line in {line.strip() for text in texts for line in text.split("\n")}:
        fixed = re.split(r"\{[^{}]*\}", line)
        if len(re.findall(r"[^\W\d_]", "".join(fixed))) >= 8:
            found.append((len("".join(fixed)), ".+?".join(map(re.escape, fixed)), "…".join(fixed)))
    return tuple((re.compile(pattern), shown) for _, pattern, shown in sorted(found, reverse=True))


def fixed_answer(reply: str) -> str:
    """Which fixed sentences this answer is made of. Everything else in it is only "…"."""
    if cli_text.HELP_TEXT in reply:
        return "(die Hilfe)"
    said: list[str] = []
    for line in filter(None, map(str.strip, reply.split("\n"))):
        whole = next((shown for pattern, shown in _templates() if pattern.fullmatch(line)), None)
        parts = [whole] if whole is not None else [t if is_fixed else "…" for t, is_fixed in protocol._parted(line)]
        said += [one for n, one in enumerate(parts) if one != "…" or (parts[n - 1 : n] or said[-1:]) != ["…"]]
    return protocol_file.cut(" ".join(said), _LONGEST_ANSWER)


# ---- the answers -------------------------------------------------------------------------------------------------


@cache
def version() -> str:
    """On the Pi the folder of a version has the name of its commit."""
    folder = Path(__file__).resolve().parents[2].name
    return folder[:7] if re.fullmatch("[0-9a-f]{40}", folder) else moss.__version__


version()  # now: the folder is the one this program was loaded from


def claim(conn: sqlite3.Connection, member_id: int, typed: str, now: int, *, may_ask: Callable[[], bool]) -> str | None:
    """The answer, if the message is feedback or about it. `may_ask`: does nothing else wait for an answer?"""
    if (found := meant(typed, now)) is None:
        return None
    _offered.pop(member_id, None)  # a yes from now on is not for the one before
    if found.kind == "empty":
        return WHAT_TEXT
    if found.kind == "show":
        return _listed(conn, member_id, now)
    if found.kind == "delete":
        return _deleted(conn, member_id, found.number)
    if len(found.text) > MAX_TEXT:
        return TOO_LONG_TEXT.format(most=MAX_TEXT, n=len(found.text))
    last = _before(member_id, now)
    if last is not None and _is_private(conn, member_id, last.text, now):  # it was not then, but is now
        last = None
    try:
        text = _without_names(conn, member_id, found.text, now)
        number, is_first = protocol_file.add_feedback(
            conn,
            member_id,
            now,
            version(),
            text,
            None if last is None else last.note,
            confidential=_is_private(conn, member_id, found.text, now),
        )
    except Exception as exc:
        log.warning("feedback not written: %s", type(exc).__name__)
        return FAILED_TEXT
    said = NOTED_TEXT + (WHO_READS_TEXT if is_first else "")
    if last is None or last.is_open or last.was_asked or not may_ask():
        return said
    last.was_asked = True
    _offered[member_id] = number, last.text
    receipt.note_text(member_id, receipt.LastText("info", now, number=number, about="feedback"))
    return f"{said}\n{MAY_I_TEXT.format(text=last.text)}"


def _is_private(conn: sqlite3.Connection, member_id: int, text: str, now: int) -> bool:
    try:
        return protocol.is_confidential(conn, member_id, now, text)
    except Exception as exc:
        log.warning("feedback not judged: %s", type(exc).__name__)
        return True


def _without_names(conn: sqlite3.Connection, member_id: int, text: str, now: int) -> str:
    """The text as `privacy.outgoing` would write it. That function refuses every text about health, and this one goes
    nowhere: only into the file on this device."""
    names, plain_words = family.for_filter(conn, member_id)
    index, typed = privacy._Index(names), privacy._normalize(text)
    plain = frozenset(privacy._fold(privacy._normalize(word)) for word in plain_words if not index.is_inside(word))
    births = [name.geburtsdatum for name in names if name.geburtsdatum is not None]
    today = datetime.fromtimestamp(now, TZ).date()
    return privacy._render(typed, privacy._items(typed, index, births, plain, today, []), privacy._Numbers())[0]


def laid_beside(
    conn: sqlite3.Connection, member_id: int, typed: str, now: int, knew: Knew | None, *, is_later: bool
) -> str | None:
    """The yes or no to "Soll ich deine Nachricht davor dazulegen?", if that is the last thing moss has written that its
    writer could know. Everything else leaves the feedback as it is, and is a message like any other."""
    if member_id not in _offered:
        return None
    number, text = _offered.pop(member_id)
    said = confirm.read_answer(typed)
    if said is None and not is_later:
        return None
    last = receipt.last_text(conn, member_id, now, knew)
    if last is None or (last.about, last.number) != ("feedback", number):
        return None
    if not 0 <= now - last.at <= confirm.TTL_SECONDS:
        return None
    receipt.note_text(member_id, receipt.LastText("info", now))
    if said is None or not said.yes or _is_private(conn, member_id, text, now):
        return NOT_BESIDE_TEXT
    try:
        is_there = protocol_file.lay_beside(conn, member_id, number, text)
    except (sqlite3.Error, store.StoreError) as exc:
        log.warning("feedback not written: %s", type(exc).__name__)
        return BESIDE_FAILED_TEXT
    return BESIDE_TEXT if is_there else BESIDE_FAILED_TEXT


def _listed(conn: sqlite3.Connection, member_id: int, now: int) -> str:
    """The own ones. A confidential one without its text: a placeholder in it can tell that the other parent has called
    this word a name, and one reason for all of them tells nothing."""
    try:
        found = protocol_file.feedback_of(conn, member_id, now)
    except (sqlite3.Error, store.StoreError) as exc:
        log.warning("feedback not read: %s", type(exc).__name__)
        return UNREADABLE_TEXT
    if not found:
        return NOTHING_TEXT
    head = "Dein Feedback" if len(found) <= LISTED else f"Dein Feedback, die letzten {LISTED}"
    return "\n".join(
        [f"{head}. Namen sind ersetzt.", *_lines(found[:LISTED]), f"Löschen: Feedback löschen {found[0].number}"]
    )


def _lines(found: list[protocol_file.Feedback]) -> Iterator[str]:
    for one in reversed(found):
        text = protocol_file.cut(" ".join(one.text.split()), _SHORT)
        shown = NOT_SHOWN_TEXT if one.is_confidential else f"„{text}“"
        yield f"Nummer {one.number}, {one.when}: {shown}{', mit der Nachricht davor' if one.beside else ''}"


def _deleted(conn: sqlite3.Connection, member_id: int, number: int) -> str:
    try:
        is_gone = protocol_file.delete_feedback(conn, member_id, number)
    except (sqlite3.Error, store.StoreError) as exc:
        log.warning("feedback not deleted: %s", type(exc).__name__)
        return NOT_DELETED_TEXT
    return (DELETED_TEXT if is_gone else NO_SUCH_TEXT).format(n=number)
