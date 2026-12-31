"""`Feedback: Termin wird nicht richtig erkannt`: what a parent wants to say about moss, for whoever looks after the
device (part W12-2).

- One message, stored at once: no switch, no number, no yes. `chat.respond` asks here before anything else, so whatever
  moss waits for stays as it was, and nothing of it goes to Claude or becomes a thought, a plan or a protocol entry.
- If it is not clear whether the parent means moss or the family, moss asks, and until then nothing happens with it.
- Names are replaced as in the protocol. What sounds like health, a present or something private is stored too, for the
  parent wrote it for this, but marked (`Feedback.is_confidential`).
- Beside it stands how moss took the message before it. That is said in fixed words only, and moss may ask once
  whether to lay the message itself beside. If the protocol would leave that message out (health, private, a present),
  the note is the same as if there had been none, and moss does not ask: nobody learns why.
- The last message is only in memory, as the protocol would write it, and for half an hour.
- One open offer moves aside for that question: the one to keep this very message as a thought. It comes back below the
  answer.

It has a file of its own (`protocol_file`): not in the backup, entries go after eight weeks. No log line has a text.
"""

import logging
import re
import sqlite3
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field, replace
from datetime import datetime
from functools import cache, partial
from pathlib import Path
from typing import TYPE_CHECKING, Final, Literal

import moss
from moss import (
    chat_plans,
    cli_text,
    confirm,
    family,
    memory,
    privacy,
    protocol,
    protocol_file,
    receipt,
    settling,
    store,
)
from moss.scheduler import TZ
from moss.structure import BULLET, Part, message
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
NOTED_TEXT: Final = "Danke, dein Feedback ist notiert."
WHO_READS_TEXT: Final = " Wer moss betreut, kann es lesen. Namen ersetze ich, und nach acht Wochen lösche ich es."
MAY_I_TEXT: Final = "Soll ich deine Nachricht davor dazulegen? Sie steht dann so da: „{text}“"
BESIDE_TEXT: Final = "Gut, sie liegt dabei."
NOT_BESIDE_TEXT: Final = "Gut, dann ohne. Dein Feedback ist notiert."
BESIDE_FAILED_TEXT: Final = "Das Dazulegen hat nicht geklappt. Dein Feedback selbst ist notiert."
UNSURE_TEXT: Final = "Meinst du mich? Bei ja notiere ich es als Feedback, bei nein nehme ich es als normale Nachricht."
UNSURE_ALONE_TEXT: Final = (  # while something else waits for a yes
    "Meinst du mich? Dann schreib: Feedback: … Ist es etwas für die Familie, lass das erste Wort weg."
)
ONCE_MORE_TEXT: Final = "Gut, kein Feedback. Schick es bitte noch einmal, ohne das erste Wort."
FAILED_TEXT: Final = "Das konnte ich gerade nicht notieren. Schick es bitte später noch einmal."
WHAT_TEXT: Final = f"Was klappt nicht? Schreib es in eine Nachricht, zum Beispiel: {EXAMPLE}"
NOTHING_TEXT: Final = f"Von dir ist kein Feedback da. Klappt etwas nicht, schreib zum Beispiel: {EXAMPLE}"
TOO_LONG_TEXT: Final = "Das ist zu lang, notiert ist nichts. Es gehen {most} Zeichen, deins hat {n}. Teil es bitte auf."
UNREADABLE_TEXT: Final = "Dein Feedback kann ich gerade nicht lesen. Versuch es bitte später noch einmal."
DELETED_TEXT: Final = "Nummer {n} ist gelöscht."
NO_SUCH_TEXT: Final = "Eine Nummer {n} gibt es in deinem Feedback nicht. Alle Nummern zeigt dir: Feedback"
NOT_DELETED_TEXT: Final = "Das Löschen hat nicht geklappt. Versuch es bitte später noch einmal."
NOT_SHOWN_TEXT: Final = "vertraulich, ohne Text"  # see `_listed`
WHY_NOT_TEXT: Final = "Ohne Text: Was vertraulich sein könnte, zeige ich hier nicht, auch im Zweifel."


# ---- is it feedback? ---------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Meant:
    """`unsure`: it begins with the word, but it can also be something of the family."""

    kind: Literal["say", "unsure", "empty", "show", "delete"]
    text: str = field(default="", repr=False)
    number: int = 0


_HEAD: Final = re.compile(r"[\W_]*(?P<word>feed[ -]?back\w*|[^\W\d_]+)", re.IGNORECASE)
_BEFORE: Final = re.compile(
    r"[\W_]*(?:(?:hallo|hi|moss|ich|habe|hab|hier|noch|mal|eine?|meine?|kurzes?|kleines?|weiteres?)[ ,]+){1,4}"
    r"(?=\w+\s*:)",
    re.IGNORECASE,
)
_SIGN: Final = re.compile(r"\W?(?:\s+(?:an|für|fuer|zu)\s+moss)?[ \t]*[:;]", re.IGNORECASE)
_SHOW: Final = re.compile(r"(?:(?:zeig|zeige) (?:mir )?)?(?:(?:mein|das) )?feedback(?: (?:an)?zeigen)?")
_HOW: Final = re.compile(r"(?:ich (?:moechte|will) |wie (?:gebe|schreibe) ich )?feedback(?: (?:geben|schreiben))?")
_DELETE: Final = re.compile(
    r"(?:loesche? (?:das |mein )?feedback|feedback loeschen?|feedback(?= (?:nummer |nr )?\d+ loeschen))"
    r"(?: alles?| (?:nummer |nr )?(?P<number>\d{1,6}))?(?: loeschen)?"
)
# Behind the bare word they say whose feedback it is, or what about: then it is a thing of the family.
_TIES: Final = chat_plans._set(
    "vom von an am zum zur zu fuer aus bei beim der des dem wegen ueber mit nach im in auf und oder"
)
_TO_MOSS: Final = re.compile(r"\b(?:moss|du|dich|dir|dein\w*)\b")
_BY_MOSS: Final = re.compile(  # with a complaint or a praise beside it
    r"\b(?:\w*briefings?|erinnerung(?:en)?|antworten|erkannt|erkennt|verstanden)\b"
)
_MAYBE_BY_MOSS: Final = re.compile(r"\b(?:app|chat|kalender|protokoll|antwort|nachricht(?:en)?|uhrzeit(?:en)?)\b")
_ORDERS: Final = chat_plans._set(
    """erinner erinnere plan plane merk merke notier notiere trag trage schreib schreibe schick schicke zeig zeige sag
    frag gib hol loesch loesche vergiss verschieb verschiebe streich streiche weisst ruf bring kauf bestell"""
)
_TO_DO: Final = chat_plans._set(
    """abholen holen einholen geben abgeben weitergeben schicken abschicken senden schreiben lesen durchlesen besprechen
    planen einplanen erinnern merken nachfragen fragen anfordern ausfuellen mitnehmen mitbringen vorbereiten eintragen
    kaufen drucken ausdrucken unterschreiben anrufen erledigen beantworten weiterleiten sammeln machen vergessen
    abgegeben gegeben geschickt geschrieben erledigt gemacht fertig da offen eingeholt fehlt"""
)
_COMPLAINS: Final = chat_plans._set(
    "nicht nichts nix nie kein keine keinen kann kannst konnte laesst wird werden falsch"
)
_JUDGES: Final = chat_plans._set(
    """gut super toll prima klasse schoen hilfreich schlecht doof bloed nervig nervt langsam lang falsch kompliziert
    viel viele oft spaet frueh wenig wenige kurz doppelt zweimal"""
)
_AROUND: Final = chat_plans._set("alles sehr echt ganz total so soweit bisher")
_TOO_EARLY: Final = re.compile(r"\bzu fr(?:ü|ue)h\b", re.IGNORECASE)  # it names no time


def meant(typed: str, now: int) -> Meant | None:
    """None: it is a message like any other. `Feedback:` with a colon always counts, also mistyped. Without one, and for
    `Rückmeldung`, which a family writes too, there must be a sign that moss is meant. In doubt it is `unsure`."""
    try:
        return _meant(typed, now)
    except Exception as exc:
        log.warning("feedback not recognised: %s", type(exc).__name__)
        return None


def is_clear(typed: str, now: int) -> bool:
    """Is it surely about moss, and not a message whose "morgen" could still count?"""
    return (found := meant(typed, now)) is not None and found.kind != "unsure"


def _meant(typed: str, now: int) -> Meant | None:
    text = one_form(typed)
    said = " ".join(chat_plans._words(text)).replace("feed back", "feedback")
    if ":" not in text and (_SHOW.fullmatch(said) or _HOW.fullmatch(said)):
        return Meant("show" if _SHOW.fullmatch(said) else "empty")
    if (delete := _DELETE.fullmatch(said)) is not None:
        return Meant("delete", number=int(delete["number"])) if delete["number"] else Meant("show")
    start = found.end() if (found := _BEFORE.match(text)) is not None else 0
    if (head := _HEAD.match(text, start)) is None:
        return None
    word = re.sub(r"[ -]", "", chat_plans.key(head["word"]))
    sign = _SIGN.match(text, head.end())
    if sign is not None and privacy._is_near(word, "feedback", 2):
        return _said("say", text[sign.end() :])
    is_other = privacy._is_near(word, "rueckmeldung", 1)  # not "Rückbildung"
    if not (is_other or privacy._is_near(word, "feedback", 1)):
        return None
    rest = text[(sign or head).end() :]
    if not (words := chat_plans._words(rest)):  # "Fedback", "feedback bitte" is none
        return (Meant("empty") if sign is not None else None) if is_other else Meant("show")
    whose = _whose(words, rest, now)
    if whose == "family" and sign is None:
        return None
    return _said("say" if whose == "moss" else "unsure", rest)


def _said(kind: Literal["say", "unsure"], rest: str) -> Meant:
    text = rest.lstrip(' \t\n-–:;,.!?…“”"').rstrip(' \t\n-–:;,“”"')
    return Meant(kind, text) if chat_plans._words(text) else Meant("empty")


def _whose(words: list[str], rest: str, now: int) -> Literal["moss", "family"] | None:
    """Is it about moss, or a thing of the family? None: in doubt."""
    said = " ".join(words)
    is_too_much = words[0] == "zu" and not _JUDGES.isdisjoint(words[1:2])  # "zu viele Fragen", not "zu Mikas Referat"
    is_too_much &= words[-1] not in _TO_DO - {"fragen"}  # nor "zu spät abgegeben"
    complains = not _COMPLAINS.isdisjoint(words) or any(f"zu {word}" in said for word in _JUDGES)
    judges = not _JUDGES.isdisjoint(words)
    is_to_do = words[-1] in _TO_DO and not complains or words[-2:] == ["nicht", "vergessen"]
    if (
        is_too_much
        or _TO_MOSS.search(said) is not None
        or (_BY_MOSS.search(said) is not None and (complains or judges))
        or (judges and _JUDGES | _AROUND >= {*words})
    ):
        is_clear = not is_to_do and _ORDERS.isdisjoint(words)
        return "moss" if is_clear and not settling._names_a_day(_TOO_EARLY.sub("", rest), now) else None
    if _BY_MOSS.search(said) is not None or _MAYBE_BY_MOSS.search(said) is not None:
        return None
    return "family" if words[0] in _TIES or is_to_do else None


# ---- the message before it ---------------------------------------------------------------------------------------


@dataclass(repr=False)
class Last:
    """`note`: how moss took it, in fixed words. `is_open`: the answer asked something. `offered`: nobody has understood
    it, and moss has offered to keep it as this thought. `was_asked`: moss has asked whether to lay it beside."""

    at: int
    text: str
    note: str
    is_open: bool
    offered: tuple[str, ...] = ()
    was_asked: bool = False


@dataclass(frozen=True, repr=False)
class Asked:
    """What moss has asked about a feedback. `number`: whether to lay `text` beside this one. None: whether `text` is
    one at all, and `typed` is the whole message. `thoughts`: the offer that has moved aside for the question, made at
    `offered_at`."""

    at: int
    number: int | None
    text: str
    typed: str = ""
    thoughts: tuple[str, ...] = ()
    offered_at: int = 0


@dataclass(frozen=True, repr=False)
class Normal:
    """The parent did not mean moss: this message goes its normal way."""

    text: str


Waits = Literal["nothing", "thought", "other"]  # for a yes, now. `thought`: only the offer to keep the last message

_last: dict[int, Last] = {}  # only in memory
_offered: dict[int, Asked] = {}  # only in memory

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
    member_id: int,
    now: int,
    text: str,
    reply: str,
    by: By | None,
    *,
    asked: bool,
    answered: Last | None,
    offered: tuple[str, ...] = (),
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
    _last[member_id] = Last(now, text, note, is_open, offered)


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
    for line in {line.strip().removeprefix(BULLET) for text in texts for line in text.split("\n")}:
        fixed = re.split(r"\{[^{}]*\}", line)
        if len(re.findall(r"[^\W\d_]", "".join(fixed))) >= 8:
            found.append((len("".join(fixed)), ".+?".join(map(re.escape, fixed)), "…".join(fixed)))
    return tuple((re.compile(pattern), shown) for _, pattern, shown in sorted(found, reverse=True))


def fixed_answer(reply: str) -> str:
    """Which fixed sentences this answer is made of. Everything else in it is only "…"."""
    if any(text in reply for text in (cli_text.HELP_TEXT, cli_text.HELP_ALL_TEXT)):
        return "(die Hilfe)"
    said: list[str] = []
    for line in filter(None, (line.strip().removeprefix(BULLET) for line in reply.split("\n"))):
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


def claim(conn: sqlite3.Connection, member_id: int, typed: str, now: int, *, waits: Callable[[], Waits]) -> str | None:
    """The answer, if the message is feedback or about it. `waits`: what would a yes be for?"""
    asked = _offered.pop(member_id, None)  # a yes from now on is not for the one before
    if (found := meant(typed, now)) is None:
        return None
    if asked is None or not asked.thoughts or not 0 <= now - asked.at <= confirm.TTL_SECONDS:
        return _claimed(conn, member_id, found, typed, now, waits)
    return _with_the_offer(conn, member_id, _claimed(conn, member_id, found, typed, now, lambda: "other"), asked, now)


def _claimed(
    conn: sqlite3.Connection, member_id: int, found: Meant, typed: str, now: int, waits: Callable[[], Waits]
) -> str:
    if found.kind == "empty":
        return WHAT_TEXT
    if found.kind == "show":
        return _listed(conn, member_id, now)
    if found.kind == "delete":
        return _deleted(conn, member_id, found.number)
    if found.kind == "say":
        return _noted(conn, member_id, found.text, now, waits)
    if _tried(conn, member_id, waits) != "nothing":
        return UNSURE_ALONE_TEXT
    _ask(member_id, Asked(now, None, found.text, typed))
    return UNSURE_TEXT


def leaves_open(
    conn: sqlite3.Connection, member_id: int, typed: str, now: int, knew: Knew | None, *, is_later: bool
) -> bool:
    """Is this message something else than an answer to "Meinst du mich?"? Then the sentence before is gone, and moss
    says so: once, since every message ends the question."""
    asked = _offered.get(member_id)
    if asked is None or asked.number is not None or confirm.read_answer(typed) is not None:
        return False
    if not 0 <= now - asked.at <= confirm.TTL_SECONDS:
        return False
    return not (is_later and _is_last(conn, member_id, asked, now, knew))  # "später" is told what to write


def _is_last(conn: sqlite3.Connection, member_id: int, asked: Asked, now: int, knew: Knew | None) -> bool:
    """Is this question the last thing moss has written that the writer could know, and still in time?"""
    last = None if knew is not None and not knew.text(asked.at) else receipt.last_text(conn, member_id, now, knew)
    if last is None or (last.about, last.number) != ("feedback", asked.number):
        return False
    return 0 <= now - last.at <= confirm.TTL_SECONDS


def _ask(member_id: int, asked: Asked) -> None:
    receipt.note_text(member_id, receipt.LastText("info", asked.at, number=asked.number, about="feedback"))
    _offered[member_id] = asked


def _tried[T](conn: sqlite3.Connection, member_id: int, do: Callable[[], T]) -> T | None:
    """What stands beside an answer: an error in it must not hide that the feedback is stored."""
    try:
        with confirm.undone_on_error(conn, member_id):
            return do()
    except Exception as exc:
        log.warning("nothing asked about feedback: %s", type(exc).__name__)
        return None


def _noted(conn: sqlite3.Connection, member_id: int, said: str, now: int, waits: Callable[[], Waits]) -> str:
    if len(said) > MAX_TEXT:
        return TOO_LONG_TEXT.format(most=MAX_TEXT, n=len(said))
    last = _before(member_id, now)
    offered = () if last is None else last.offered
    if last is not None and _is_private(conn, member_id, last.text, now, offered):  # it was not then, but is now
        last = None
    try:
        number, is_first = protocol_file.add_feedback(
            conn,
            member_id,
            now,
            version(),
            _without_names(conn, member_id, said, now),
            None if last is None else last.note,
            confidential=_is_private(conn, member_id, said, now, offered),
        )
    except Exception as exc:
        log.warning("feedback not written: %s", type(exc).__name__)
        return FAILED_TEXT
    answer = NOTED_TEXT + (WHO_READS_TEXT if is_first else "")
    if last is None or last.was_asked:
        return answer
    question = _tried(conn, member_id, partial(_may_i, conn, member_id, last, number, now, waits))
    return answer if question is None else f"{answer}\n{question}"


def _may_i(
    conn: sqlite3.Connection, member_id: int, last: Last, number: int, now: int, waits: Callable[[], Waits]
) -> str | None:
    """The question whether to lay the message before beside, if a yes can only be for that."""
    waiting, thoughts, offered_at = waits(), (), 0
    if waiting == "thought" and last.offered and confirm.thoughts_asked_about(conn, member_id) == last.offered:
        thoughts, offered_at = last.offered, max(confirm.asked_at(conn, member_id, now))
        confirm.drop_question(conn, member_id)
    elif waiting != "nothing" or last.is_open:
        return None
    last.was_asked = True
    _ask(member_id, Asked(now, number, last.text, thoughts=thoughts, offered_at=offered_at))
    return MAY_I_TEXT.format(text=last.text)


def _with_the_offer(conn: sqlite3.Connection, member_id: int, answer: str, asked: Asked, now: int) -> str:
    """Below the answer the offer that had moved aside, now as the last question of moss."""

    def again() -> str | None:
        if confirm.waiting(conn, member_id):
            return None
        return protocol.offer_again(conn, member_id, asked.thoughts, now)

    if not asked.thoughts or (question := _tried(conn, member_id, again)) is None:
        return answer
    receipt.note_text(member_id, receipt.LastText("question", now, about="?"))
    return f"{answer}\n{question}"


def _is_private(conn: sqlite3.Connection, member_id: int, text: str, now: int, offered: tuple[str, ...] = ()) -> bool:
    try:
        return protocol.is_confidential(conn, member_id, now, text, offered=offered)
    except Exception as exc:
        log.warning("feedback not judged: %s", type(exc).__name__)
        return True


# Words of moss that the filter does not know: as placeholders they would hide what the feedback is about.
_WORDS_OF_MOSS: Final = tuple(
    """Abendbriefing Abendbriefings Morgenbriefings Wochenbriefings Tagesbriefing Tagesbriefings Briefing Briefings
    Folgetermin Folgetermine Folgetermins Claude Gemma Sprachnachricht Sprachnachrichten Sprachmodell
    Kalendereintrag Kalendereinträge""".split()
)


def _without_names(conn: sqlite3.Connection, member_id: int, text: str, now: int) -> str:
    """The text as `privacy.outgoing` would write it. That function refuses every text about health, and this one goes
    nowhere: only into the file on this device."""
    names, plain_words = family.for_filter(conn, member_id)
    index, typed = privacy._Index(names), privacy._normalize(text)
    known = (*plain_words, *protocol._vocabulary(), *_WORDS_OF_MOSS)
    plain = frozenset(privacy._fold(privacy._normalize(word)) for word in known if not index.is_inside(word))
    births = [name.geburtsdatum for name in names if name.geburtsdatum is not None]
    today = datetime.fromtimestamp(now, TZ).date()
    return privacy._render(typed, privacy._items(typed, index, births, plain, today, []), privacy._Numbers())[0]


def laid_beside(
    conn: sqlite3.Connection,
    member_id: int,
    typed: str,
    now: int,
    knew: Knew | None,
    *,
    is_later: bool,
    waits: Callable[[], Waits],
) -> str | Normal | None:
    """The yes or no to a question about a feedback, if that is the last thing moss has written that its writer could
    know. Everything else leaves the feedback as it is, and is a message like any other."""
    said = confirm.read_answer(typed)
    if member_id not in _offered or (said is None and not is_later):
        return None
    asked = _offered.pop(member_id)
    if knew is not None and not knew.text(asked.at):  # it answers what stood there before
        if asked.thoughts and not confirm.waiting(conn, member_id):
            confirm.gather(conn, member_id, memory.Gathered("thoughts", asked.thoughts), asked.offered_at)
        return None
    if not _is_last(conn, member_id, asked, now, knew):
        return None
    receipt.note_text(member_id, receipt.LastText("info", now))
    is_yes = said is not None and said.yes
    if asked.number is not None:
        return _with_the_offer(conn, member_id, _laid(conn, member_id, asked, now, is_yes=is_yes), asked, now)
    if is_yes:
        return _noted(conn, member_id, asked.text, now, waits)
    if said is None:
        return UNSURE_ALONE_TEXT
    is_same_day = datetime.fromtimestamp(asked.at, TZ).date() == datetime.fromtimestamp(now, TZ).date()
    return Normal(asked.typed) if is_same_day else ONCE_MORE_TEXT  # a "morgen" in it would be the wrong day


def _laid(conn: sqlite3.Connection, member_id: int, asked: Asked, now: int, *, is_yes: bool) -> str:
    if asked.number is None or not is_yes or _is_private(conn, member_id, asked.text, now):
        return NOT_BESIDE_TEXT
    try:
        is_there = protocol_file.lay_beside(conn, member_id, asked.number, asked.text)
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
    why = [WHY_NOT_TEXT] if any(one.is_confidential for one in found[:LISTED]) else []
    end = f"Löschen: Feedback löschen {found[0].number}"
    return message(head, ["Namen sind ersetzt.", Part("", [*_lines(found[:LISTED])]), *why], end)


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
