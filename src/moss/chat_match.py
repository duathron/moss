"""Assigns what a parent reports in their own words to the one thing that is stored (part W8-1): "Katzenfutter ist
bestellt", "Kostüm hab ich", "Jonas macht die Einladungen", and what "erledigt" means without a thing.

- A wrong tick is worse than a question. Whether a sentence reports anything at all comes first (`_no_report`): an
  announcement, a question, a denial never change anything. moss acts at once only if exactly one thing fits and every
  word of the sentence is explained; a word it does not know makes it ask. All else is asked, or the message goes on.
- Everything is read as the parent who writes. What is private to the other one is not there for it: no count, no
  choice and no "not found" may tell of it, so moss says nothing at all if it finds nothing.
- One message is one transaction, and `zurück` takes all of it back.
- The sentence is read here by its words, `matching` compares it with what is stored. Only if that finds nothing, and
  Claude could not name it either, the filtered list of what is open goes to Claude (`unclear`). What Claude has
  understood is always asked.
"""

import re
import sqlite3
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time, timedelta
from functools import cached_property
from itertools import pairwise
from typing import TYPE_CHECKING, Final, Literal

from moss import (
    agenda,
    brain,
    briefing,
    chat_ask,
    chat_back,
    chat_choice,
    chat_dates,
    chat_facts,
    chat_forms,
    chat_known,
    chat_plans,
    confirm,
    family,
    keep,
    late,
    matching,
    memory,
    parse,
    privacy,
    receipt,
    state,
    thinking,
    words,
)
from moss.agenda import Item
from moss.briefing import Line, Part
from moss.chat_back import ended
from moss.chat_load import called
from moss.chat_plans import _WORD, _one_form, _set, day_words, key
from moss.cli_text import (
    BACK_HINT,
    ENTRY_FAILED_TEXT,
    LATER_FAILED_TEXT,
    STILL_ASKED_TEXT,
    quote,
)
from moss.memory import Fact, Option, Plan, Rhythm, Step
from moss.scheduler import TZ
from moss.structure import below, numbered

if TYPE_CHECKING:
    from moss.late import Knew

MOST_CHARS: Final = 120  # a longer message tells a story
DONE_DAYS: Final = 7  # so long moss still says that something is done already
ASK_AT: Final = time(17, 0)  # of a reminder that moss offers by itself
EVENING: Final = time(20, 0)  # "heute Abend"

OK_TEXT: Final = "Gut."
ONLY_YES_TEXT: Final = "Soll ich? Dann schreib ja, sonst nein."
TOO_MANY_TEXT: Final = "Da passt zu viel. Schreib bitte ein Wort mehr oder die Nummer."
ONCE_MORE_TEXT: Final = "Das schreib mir bitte noch einmal allein: {pieces}"
THEN_ONCE_MORE_TEXT: Final = "Das schreib mir bitte danach noch einmal allein: {pieces}"  # below a question
NOT_READ_TEXT: Final = "Einen Teil habe ich nicht verstanden. Schreib ihn mir bitte danach noch einmal allein."
_COME: Final = ", schon da?"  # ends a reminder that moss offers after an order
NOTHING_TEXT: Final = chat_plans.NOTHING_TEXT
NOT_HERE_TEXT: Final = "Dazu finde ich bei dir nichts, geändert habe ich nichts."
NOT_SURE_TEXT: Final = (
    "Ich weiß nicht, was du meinst. Schreib bitte ein Wort mehr oder die Nummer dazu. Alle Nummern zeigt: zeig."
)
CROSSED_BARE_TEXT: Final = "Das kam noch vor meiner letzten Nachricht."

type Form = Literal["done", "got", "ordered", "there", "used", "asked", "later", "take", "give", "drop", "over"]
type No = Literal["question", "wish", "denial", "part", "announced", "hearsay", "intent", "other"]
_REPORTS: Final = frozenset({"done", "got", "ordered", "there", "asked"})
# What the other parent reads after an answer to a choice.
_TOLD: Final[dict[str, Literal["done", "assigned", "moved"]]] = {
    "done": "done",
    "take": "assigned",
    "give": "assigned",
    "move": "moved",
}


# ---- the words of a sentence -------------------------------------------------------------------------------------

_WEEKDAYS: Final = "|".join(parse._WEEKDAYS)
_MONTHS: Final = "|".join(sorted(map(re.escape, parse._MONTH_NUMBER), key=len, reverse=True))
_PARTS: Final = "|".join(sorted(parse._PARTS, key=len, reverse=True))
_WHEN: Final = re.compile(
    r"\b(?:(?P<until>bis)\s+)?(?:(?:am|zum|auf|den|dem|an)\s+)*"
    rf"(?:(?P<near>heute|übermorgen|uebermorgen|morgen)|(?P<week>(?:n(?:ä|ae)chste|kommende)r?\s+woche)"
    r"|(?P<far>in\s+(?:\d{1,2}|einer|einem|zwei|drei|vier)\s+(?:wochen?|tagen?))"
    rf"|(?P<weekday>(?:(?:n(?:ä|ae)chste|kommende|diese)[nr]?\s+)?(?:{_WEEKDAYS}))"
    rf"|(?<=am )(?P<short>mo|di|mi|do|fr|sa|so)\b|(?<=bis )(?P<short2>mo|di|mi|do|fr|sa|so)\b"
    rf"|(?P<date>\d{{1,2}}\.\s?(?:\d{{1,2}}\.(?:\d{{4}}|\d\d)?|(?:{_MONTHS})\b)))"
    rf"(?!\w)(?:\s?(?P<part>{_PARTS})\b)?"
    r"(?:\s+(?:um\s+)?(?P<h>\d{1,2})(?::(?P<m>\d\d))?\s*(?:uhr|h)\b|\s+um\s+(?P<h2>\d{1,2})(?::(?P<m2>\d\d))?)?",
    re.IGNORECASE,
)
_HAS_IT: Final = frozenset({"ordered", "there"})
_GETS_IT: Final = frozenset("get book arrange bake cook craft lend".split())  # groups of `matching`
_BESIDE_DAY: Final = _set("nur erst schon aber noch")  # "nur bis Freitag" is still about the part before
_SOON: Final = _set("gleich bald nachher demnaechst spaeter sofort")
_CLOCKS: Final = {
    **dict.fromkeys(("frueh", "morgens"), time(8)),
    **dict.fromkeys(("vormittag", "vormittags"), time(10)),
    **dict.fromkeys(("mittag", "mittags"), time(12)),
    **dict.fromkeys(("nachmittag", "nachmittags"), time(15)),
    **dict.fromkeys(("abend", "abends"), EVENING),
}

_DENIALS: Final = _set(
    """nicht nichts nix nie niemals niemand kein keine keinen keinem keiner noch vergessen verloren vergass fehlt
    fehlen"""
)
_PARTIAL: Final = _set("halb halbe halber fast beinahe teilweise teils einige haelfte angefangen paar groesstenteils")
_WISHES: Final = _set(
    """wenn falls sobald sollte sollten haette haetten waere waeren koennte koennten muesste muessten wuerde wuerden
    ob bevor"""
)
_HEARSAY: Final = _set(
    """glaub glaube angeblich sagt sagte gesagt meint meinte vielleicht wahrscheinlich vermutlich wohl denk denke
    eventuell anscheinend"""
)
_INTENTS: Final = _set(
    "muss muessen musst will wollen wollte wollten soll sollen moechte wird werden kommt kommen darf kann kannst"
)
_ORDERS: Final = _set("mach macht denk denkt vergiss vergesst kauf kauft hol holt besorg sag sagt schau frag gib nimm")
_HAS: Final = _set("ist sind is war waren hab habe haben hat hatte habs wurde wurden")
_THEY_HAVE: Final = _set("hat hatte haben hatten")
_SOMEBODY: Final = _set("ich wir er sie")  # beside "hat" or a verb, instead of a name
_TO_PEOPLE: Final = frozenset({"call", "ask", "write", "invite", "cancel", "pay"})  # one does it to a person
_GIFT: Final = re.compile(r"schenk|ueberrasch|gutschein|praesent")
_BY_ME: Final = r"(?:mache?|uebernehme?|erledige?|uebernimm|kuemmere?)"
_ASKS_FIRST: Final = re.compile(
    r"(?:und |sag mal |du |moss )*(?:ist|sind|is|hat|haben|hast|habt|wurde|wurden|war|waren)\b"
)
_USED: Final = re.compile(r"(?!.*\b(?:hab|habe|haben|hat)\b).*\b(?:alle|leer|aufgebraucht|ausgegangen)(?: gegangen)?")
_NONE_LEFT: Final = re.compile(
    r"(?!.*\bbrauch).*\bkein(?:e|en|er|s)? (?P<x>.+?) mehr(?: da| im haus| uebrig| zu hause)?"
)
_OWN_CUP: Final = _set("mich mir mein meine meinen meiner")  # "mein Kaffee ist leer", "für mich keinen Kaffee mehr"
_NO_GOODS: Final = _set(
    "lust zeit bock kraft ahnung platz geld nerven fragen termin termine idee ideen hunger bitte erinnerung"
    " erinnerungen nachricht nachrichten briefing briefings vorschlag vorschlaege gedanken"
)
_DROPS: Final = re.compile(
    r".*\bbrauch\w*\b.*\b(?:nicht|kein\w*)\b.*\bmehr\b.*|(?:bitte |kannst du )*(?:streich\w*)\b.*"
    r"|.*\bbrauch\w*(?: (?:wir|ich))?(?: doch| gar)* (?:nicht|kein\w*)\b.*"
    r"|kannst du .* streichen|.*\b(?:faellt|fallen) (?:weg|flach|aus)|.*\b(?:hat|haben) sich erledigt|.*\bkann weg"
)
_OVER: Final = re.compile(r".*\b(?:vorbei|rum)")
_MOVES: Final = re.compile(r"(?:.* )?(?:verschiebe?|schiebe?|verlege?)\b.*|verschoben\b.*")
_NOT_TODAY: Final = re.compile(r".*\bheute(?: \w+)? nicht(?: mehr)?\b.*|.*\bheute (?:schaffe?|mache?) ich.* nicht.*")
_I_DO: Final = re.compile(rf".*\b(?:{_BY_ME} (?:ich|mich)|ich {_BY_ME}|(?:machen|erledigen) wir)\b.*")
_I_MANAGE: Final = re.compile(r".*\bschaffe? ich(?: erst)?\b.*")
_THERE: Final = re.compile(
    r".*\b(?:ist|sind|is|wieder) (?:\w+ )*?da|.*\b(?:angekommen|geliefert|eingetroffen)\b.*|.*\b(?:ist|sind|is) da\b.*"
)
_WAITS: Final = re.compile(r".*\bwarte\w*\b.*|.*\bwart (?:ich|wir)\b.*")  # "warte auf Antwort"
_I_HAVE: Final = re.compile(r".*\b(?:(?:hab|habe|haben) (?:ich|wir)|(?:ich|wir) (?:hab|habe|haben))\b.*")
_COMES: Final = re.compile(r"(?:die lieferung |es |sie |er )?(?:kommt|kommen|lieferung|ist|sind)(?: dann)?(?: da)?")

# Words that a sentence may have beside its thing, its activity and its form without a doubt about it.
_HARMLESS: Final = _set(
    """ist sind is war waren hab habe haben hat habs wurde wurden ich wir der die das den dem des ein eine einen einem
    einer schon bereits endlich gestern vorgestern heute vorhin gerade grad eben soeben jetzt nun inzwischen
    mittlerweile auch ja doch so wieder alle alles neu neue neuen neuer neues uebrigens unser unsere unseren unserer
    mein steht stehen meine meinen meiner fuer fuers von vom zum zur im in am
    ans um ums bitte moss hallo hey hi ok okay gut super toll
    juhu gerne gern es sie uns mich sich selbst dabei direkt da danke und mal dann einfach"""
)
_NOT_SAID: Final = _set("wegen erledigung aufgabe schritt punkt sache erinnerung abhaken hak abgehakt geworden worden")
_FORM_WORDS: Final = _set(
    """kuemmere kuemmer kuemmert mich sich uebernehm uebernehme uebernimmt uebernehmen erledige erledig erledigen mach
    mache macht machen schaff schaffe verschieb verschiebe verschoben schieb schiebe verleg verlege streich streiche
    streichen brauch brauche brauchen braucht mehr nicht kein keine keinen soll sollen kannst kann du bitte erst weg
    vorbei rum alle leer aufgebraucht ausgegangen angekommen geliefert eingetroffen warte warten wartet wart antwort
    rueckmeldung bescheid zusage auf nehm nehme ab faellt fallen aus flach lieber im haus uebrig wieder da"""
)


@dataclass(frozen=True, repr=False)
class _When:
    """`day`: None if moss cannot read it. `is_until`: "bis Freitag". `is_sharp`: "morgen" or a date; a weekday can be
    the last one."""

    day: date | None
    at: time | None
    is_until: bool
    is_sharp: bool


@dataclass(frozen=True, repr=False)
class _Piece:
    """One matter of a message. `rest`: its words without those of the form and of the time, for `matching`. `form`:
    what is reported. `no`: why it is no report. `is_loose`: moss may only ask. `doer`: the other parent, if named.
    `is_lost`: a part of the message that is about something else, and that nobody has read."""

    text: str
    rest: str
    form: Form | None
    no: No | None = None
    when: _When | None = None
    is_loose: bool = False
    doer: str | None = None
    waits: bool = False
    is_lost: bool = False


def _keys(text: str) -> list[str]:
    return [key(word) for word in _WORD.findall(text)]


def _day_of(now: int) -> date:
    return datetime.fromtimestamp(now, TZ).date()


def _clock(m: re.Match[str]) -> time | None:
    hour, minute = m["h"] or m["h2"], m["m"] or m["m2"] or "0"
    if hour is not None:
        return time(int(hour), int(minute)) if int(hour) < 24 and int(minute) < 60 else None
    return None if m["part"] is None else _CLOCKS.get(key(m["part"]))


def _when(m: re.Match[str], now: int) -> _When:
    today = _day_of(now)
    day: date | None
    if m["near"]:
        day = today + timedelta(days=parse._DAY_OFFSET[m["near"].lower()])
    elif m["week"]:
        day = today + timedelta(days=8 - today.isoweekday())
    else:
        words = next(filter(None, (m[name] for name in ("far", "weekday", "short", "short2", "date"))))
        short = (m["short"] or m["short2"] or "").lower()
        if short:
            words = next(one for one in parse._WEEKDAYS if one.startswith(short))
        read = chat_plans.read_day(words, now)
        day = read.day if isinstance(read, chat_plans.Day) else None
        if day == today and m["date"] is None:
            day = today + timedelta(days=7)  # whoever means today says so
    is_sharp = m["weekday"] is None and m["short"] is None and m["short2"] is None
    return _When(day, _clock(m), m["until"] is not None, is_sharp)


def _in_full(text: str) -> str:
    """ "heut" is a day too."""
    return re.sub(r"\bheut\b", "heute", _one_form(text), flags=re.IGNORECASE)


def _without(text: str, words: Iterable[str]) -> str:
    """The text without these words, given in the form of `key`."""
    gone = frozenset(words)
    return " ".join(w for w in _WORD.findall(text) if key(w) not in gone)


_FREE: Final = _set("frei termin termine")
_CALLS: Final = re.compile(r"\b(?:anruf|anzuruf|telefonier|termin\w* (?:\w+ )?(?:mach|ausmach|vereinbar|hol|buch))")


def _read(text: str, now: int, other: Sequence[str]) -> _Piece:
    """What one sentence says is going on, by its words alone. `other`: the first name of the other parent, by `key`."""
    text = re.sub(r"\b(heute|gestern) morgen\b", r"\1 früh", _in_full(text), flags=re.IGNORECASE)
    found = _WHEN.search(text)
    when = None if found is None else _when(found, now)
    bare = text if found is None else f"{text[: found.start()]} {text[found.end() :]}"
    keys, said = _keys(text), " ".join(_keys(text))
    left = " ".join(_keys(bare))
    names = {*keys} & {*other}
    doings = [d for w in _WORD.findall(bare) if (d := matching.doing_of(w)) is not None]
    doings += [d for d in matching.read(bare).doings if d.kind == "present"]  # "gibt Jonas ab"
    is_now = matching.is_being_done(_WORD.findall(bare))
    told = [d for d in doings if d.kind == "participle" or (d.kind == "state" and not is_now)]
    is_present = is_now or any(d.kind == "present" for d in doings)
    has_verb = bool({*keys} & _HAS)

    form: Form | None = None
    is_loose, waits = False, False
    if _MOVES.fullmatch(said) or (when is not None and when.day is not None and not told and _is_later(left, keys)):
        form, is_loose = "later", bool({*keys} & (_set("ist sind wird") | _FREE))
    elif found is not None and found[0].lower().startswith("auf ") and left and not doings and not has_verb:
        form, is_loose = "later", True  # "Einladungen auf 12.2."
    elif _NOT_TODAY.fullmatch(said):
        form, when = "later", _When(_day_of(now) + timedelta(days=1), None, False, True)
    elif _DROPS.fullmatch(said):
        form = "drop"
    elif names and (_gives(left, names) or (not has_verb and (is_present or any(d.also_present for d in doings)))):
        form, is_loose = "give", when is not None or keys[0] == "kann"
    elif names and re.fullmatch(r".*\bich nehme? .* ab", left):
        form = "take"
    elif _I_DO.fullmatch(left) and not told and not {*keys} & _SOON:
        form = "take"
    elif _OVER.fullmatch(left):
        form = "over"
    elif _NONE_LEFT.fullmatch(left):
        form, is_loose = None if {*keys} & (_NO_GOODS | _OWN_CUP) else "used", "heute" in keys
        if is_loose and not {*keys} & _HAS:
            form = None  # "heute kein Kaffee mehr"
    elif _USED.fullmatch(left):
        form, is_loose = None if {*keys} & _OWN_CUP else "used", "heute" in keys
    elif _WAITS.fullmatch(left):
        form, waits = "asked", True
    elif any(d.verb in ("bestellen", "nachbestellen") for d in told):
        form = "ordered"
    elif any("ask" in d.groups for d in told):
        form = "asked"
    elif _THERE.fullmatch(left) and not told and not _is_done(bare):
        form = "there"
    elif any("get" in d.groups for d in told) and not _is_done(bare):
        form = "got"
    elif told or _is_done(bare) or "abhaken" in keys:
        form = "done"
    elif _I_HAVE.fullmatch(left):
        form = "got"
    no = _no_report(said, keys, form, when, bool(told), is_present, "?" in text)
    if no is None and form is None and is_present:
        no = "intent" if {"ich", "wir"} & {*keys} else "other"
    if when is not None and form in _REPORTS and re.search(r"\bf(?:ü|ue)r\s+$", text[: found.start() if found else 0]):
        is_loose = True  # "den Kuchen für Samstag": the day says which one, and moss does not know it
    if no is not None:
        bare = _without(bare, _HEARSAY | _INTENTS | _WISHES | _PARTIAL | _set("hast habt ihr du jemand dass"))
    if is_now:
        bare = _without(bare, {"fertig"})
    if "abhaken" in keys:
        bare = _without(bare, _set("kannst du bitte mal"))
    gone = _NOT_SAID | (_FORM_WORDS if form not in _REPORTS or form in ("there", "asked") else frozenset())
    if not (form in _REPORTS and {"hat", "hatte"} & {*keys}):  # `matching` knows a doer beside "hat"
        gone |= names
    return _Piece(text, _without(bare, gone), form, no, when, is_loose, next(iter(names), None), waits)


def _is_done(text: str) -> bool:
    return any(matching.is_done_word(word) for word in _WORD.findall(text))


def _is_later(left: str, keys: Sequence[str]) -> bool:
    """With a day: "Halle mach ich morgen", "Schuhe erst am Samstag". Not "Kuchen backe ich Mittwoch": that is no order
    to moss."""
    if "bis" in keys:
        return False
    return _I_DO.fullmatch(left) is not None or _I_MANAGE.fullmatch(left) is not None or "erst" in keys


def _gives(said: str, names: Iterable[str]) -> bool:
    who = "|".join(map(re.escape, names))
    does = r"(?:macht|uebernimmt|erledigt|kuemmert|soll|nimmt)"
    must, do = r"(?:muss|muesste|sollte)", r"(?:machen|uebernehmen|erledigen)"
    if {*said.split()} & (_HAS - {"is"}):
        return False
    return (
        re.search(rf"\b(?:{does} (?:{who})|(?:{who}) {does}|kann (?:{who})|{must} (?:\w+ )?(?:{who}) {do})\b", said)
        is not None
    )


def _no_report(
    said: str, keys: Sequence[str], form: Form | None, when: _When | None, is_told: bool, is_present: bool, asks: bool
) -> No | None:
    """Why this sentence reports nothing. The exceptions are closed: "kein X mehr", "brauchen wir nicht mehr", "heute
    nicht mehr"."""
    words = {*keys}
    if keys and keys[0].startswith("erinner"):
        return "other"
    if form == "give" and keys[0] == "kann":
        return None
    if "abhaken" in words and not words & (_DENIALS | _WISHES):
        return None
    if asks or _ASKS_FIRST.match(said) is not None or chat_plans._ASKS.match(said) is not None:
        return "question"
    if words & _WISHES:
        return "wish"
    if words & _DENIALS and not (form in ("used", "drop", "later") and not words & {"vergessen", "verloren", "noch"}):
        return "denial"
    if words & _PARTIAL or re.search(r"\berst \d|\bdie ersten\b", said) is not None:
        return "part"
    if words & _HEARSAY:
        return "hearsay"
    if form in ("later", "take", "give", "drop"):
        return None
    if keys and keys[0] in _ORDERS and "ich" not in words:
        return "other"
    if words & _SOON or _is_ahead(said, words, when, is_told):
        return "announced"
    if words & _INTENTS or (is_present and not is_told):
        return "intent"
    return None


def _is_ahead(said: str, words: set[str], when: _When | None, is_told: bool) -> bool:
    if when is None or "gestern" in words:
        return False
    if when.is_until or when.day is None:
        return True
    if not when.is_sharp:  # "hab am Montag die Schuhe gekauft"
        return not (is_told and words & (_HAS - {"ist", "sind", "is"}))
    return re.search(r"\bheute\b", said) is None or when.at in (EVENING, time(15), time(12))


# ---- what is stored ----------------------------------------------------------------------------------------------


@dataclass(frozen=True, repr=False)
class _Thing:
    """`day`: when it is due. `is_sent`: a reminder that has gone out. `is_kept`: one that is private. Its parent may
    still hand it over, after a yes. `is_from_them`: the other parent has made it. The rest is for steps."""

    kind: Literal["step", "alarm", "stock", "rhythm"]
    number: int
    text: str
    day: date
    title: str = ""
    plan: int | None = None
    due_at: int = 0
    is_sent: bool = False
    is_kept: bool = False
    is_from_them: bool = False
    owner: int | None = None
    is_open: bool = False
    is_private: bool = False
    is_waiting: bool = False

    @property
    def name(self) -> str:
        return chat_back.thing(self.number if self.kind == "step" else None, self.text)


@dataclass(frozen=True, repr=False)
class _Found:
    """One matter: a stock, a step and a reminder about the same are one. `hit` is that of the first."""

    things: tuple[_Thing, ...]
    hit: matching.Hit
    is_clean: bool


@dataclass(frozen=True, repr=False)
class _Act:
    """What a report does to one thing. `is_bold`: at once, if everything else is clear. Without `option` there is
    nothing that a choice could do."""

    option: Option | None
    is_bold: bool = False


@dataclass(frozen=True, repr=False)
class _Result:
    """`run`: changes something now and returns the lines. `ask`: puts the one question. `lines`: only words. `word`:
    the piece of the message this is for."""

    word: str
    run: Callable[[], list[str]] | None = None
    ask: Callable[[], str] | None = None
    lines: tuple[str, ...] = field(default=())


class _Failed(Exception):
    """Something was not as it was a moment ago: the whole message changes nothing."""


class _Desk:
    """One message of one parent, and all that this parent may see."""

    def __init__(self, conn: sqlite3.Connection, member_id: int, now: int) -> None:
        self.conn, self.me, self.now, self.today = conn, member_id, now, _day_of(now)
        self.other = keep.other_parent(conn, member_id)
        self.other_name = chat_back.name_of(conn, member_id, self.other)
        self.names = [p.name for p in chat_plans._parents(conn, member_id) if p.name is not None]
        self.other_keys = tuple(_keys(self.other_name)) if self.other_name in self.names else ()

    def who(self, article: Literal["der", "dem", "den"] = "der") -> str:
        """The other parent, by name or as "der andere Elternteil"."""
        return "" if self.other is None else _called(self.conn, self.me, self.other, article)

    # ---- candidates ----

    @cached_property
    def people(self) -> tuple[tuple[str, ...], ...]:
        """Of a relative the whole name ("Oma Hilde"), of the others the first one: they share the last."""
        return tuple(
            (f.name if f.role == "relative" else f.name.split()[0], *f.nicknames)
            for entry in memory.entries(self.conn, self.me, "fact", "active")
            if isinstance(f := entry.content, Fact) and f.kind == "person"
        )

    @cached_property
    def _steps(self) -> tuple[tuple[memory.Entry, Plan, Step], ...]:
        return agenda.steps(self.conn, self.me)

    def _step(self, head: memory.Entry, plan: Plan, step: Step) -> _Thing:
        return _Thing(
            "step",
            step.id or 0,
            step.text,
            step.due_on,
            plan.title,
            head.id,
            owner=step.member_id if step.owner == "member" else None,
            is_open=step.owner == "open",
            is_private=head.private,
            is_waiting=step.id in keep.waits(self.conn, self.me),
        )

    @cached_property
    def _alarms(self) -> tuple[list[_Thing], list[_Thing]]:
        """The own reminders that are open, and those that are done lately."""
        nothing_known = late.Knew(self.now, lambda at: at, lambda number: None)
        since = self.now - receipt.NAMED_SECONDS
        sent = {one.number: one.settled for one in receipt._said(self.conn, self.me, since, nothing_known)}
        open_now, done = [], []
        for one in memory.own_reminders(self.conn, self.me):
            on, is_sent = _day_of(one.due_at), one.id in sent
            by = one.from_member is not None
            thing = _Thing(
                "alarm", one.id, one.text, on, due_at=one.due_at, is_sent=is_sent, is_kept=one.private, is_from_them=by
            )
            if not one.done or (one.id in sent and sent[one.id] is None):
                open_now.append(thing)
            elif one.id in sent or one.due_at > self.now:
                done.append(thing)
        return open_now, done

    @cached_property
    def open_things(self) -> tuple[_Thing, ...]:
        steps = [
            self._step(head, plan, step)
            for head, plan, step in self._steps
            if head.status == "active" and step.status == "open"
        ]
        stocks = [
            _Thing("stock", item.number, item.text, item.on or self.today)
            for item in agenda.stocks(self.conn, self.me, self.today)
        ]
        rhythms = [
            _Thing("rhythm", number, rhythm.text, day)
            for number, rhythm, day in agenda.next_terms(self.conn, self.me, self.today)
        ]
        return (*sorted(steps, key=lambda one: (one.day, one.number)), *self._alarms[0], *stocks, *rhythms)

    @cached_property
    def done_things(self) -> tuple[_Thing, ...]:
        """What was done in the last days. By whom is not known here, and nobody is told."""
        since = self.today - timedelta(days=DONE_DAYS)
        found = []
        for number in dict.fromkeys(head.id for head, _, step in self._steps if step.status == "done"):
            events = keep.history(self.conn, self.me, number)
            lately = {event.step_id for event in events if event.kind == "done" and event.day >= since}
            found += [
                self._step(head, plan, step)
                for head, plan, step in self._steps
                if head.id == number and step.status == "done" and step.id in lately
            ]
        found += self._alarms[1]
        for number, day in keep.done_on(self.conn, self.me).items():
            entry = memory.entry(self.conn, self.me, number)
            if day >= since and entry is not None and isinstance(entry.content, Rhythm):
                found.append(_Thing("rhythm", number, entry.content.text, day))
        return tuple(found)

    def look(self, piece: _Piece, things: Sequence[_Thing]) -> list[_Found]:
        said = matching.read(piece.rest, self.people)
        things = [one for one in things if not self._is_for_another(piece, one)]
        hits = matching.pick(matching.look(said, [matching.Candidate(one.text, one.title) for one in things]))
        found: list[_Found] = []
        for hit in hits:
            thing = things[hit.place]
            doers = {piece.doer} if piece.form in ("give", "take") else set()
            is_clean = hit.exact and not hit.left and all(key(name) in doers for name in hit.left_people)
            twin = None if hit.where == "title" else self._twin(found, thing)
            if twin is None:
                found.append(_Found((thing,), hit, is_clean))
            else:  # the one with the activity that was said counts for the choice between several
                one = found[twin]
                better = hit if hit.told and not one.hit.told else one.hit
                found[twin] = _Found((*one.things, thing), better, one.is_clean and is_clean)
        return found

    def _twin(self, found: Sequence[_Found], thing: _Thing) -> int | None:
        """Where the same matter stands already, as another kind. Two of one kind stay two."""
        for n, one in enumerate(found):
            if thing.kind not in {t.kind for t in one.things}:
                if matching.is_same_thing(one.things[0].text, thing.text, self.people):
                    return n
        return None

    def is_odd(self, piece: _Piece) -> bool:
        """Is there a word that no thing, no activity and no form explains? `matching` leaves such little words out."""
        if "fuer alle" in " ".join(_keys(piece.rest)):
            return True
        for typed in _WORD.findall(piece.rest):
            word = key(typed)
            if word in _HARMLESS or matching.is_done_word(typed) or matching.doing_of(typed) is not None:
                continue
            if word in matching._LITTLE or word.isdecimal() or len(word) == 1:
                return True
        return False

    def says_done(self, piece: _Piece, things: Sequence[_Thing]) -> bool:
        """The one rule for every tick, because a reminder falls silent with it: does the sentence say that this is
        done? If moss has to doubt it, it asks. There is no list of things: who does it, and in which form it is said,
        decides."""
        if piece.form not in _REPORTS or not things:
            return True
        words = _WORD.findall(piece.text)
        own = matching._own(matching.Candidate(things[0].text), matching._family(self.people)).doings
        is_fetched = bool(own) and own[-1].verb in ("holen", "abholen") and all(one.kind != "stock" for one in things)
        if is_fetched and not self._is_fetched(piece, words):
            return False
        return self._has_a_doer(words) and not self._is_going_to(words) and not self._is_an_appointment(piece, things)

    def _is_fetched(self, piece: _Piece, words: Sequence[str]) -> bool:
        """ "Die Brille ist da", "ist fertig", "ist bestellt": now somebody can fetch it."""
        if piece.form in ("there", "ordered"):
            return False
        return (
            any(
                one.kind == "participle"
                if (one := matching.doing_of(word)) is not None
                else matching.is_done_word(word)
                for word in words
                if not key(word).startswith("fertig")
            )
            or piece.form == "got"
        )

    def _is_person(self, word: str) -> bool:
        return key(word) in _SOMEBODY or matching._person(key(word), matching._family(self.people)) is not None

    def _has_a_doer(self, words: Sequence[str]) -> bool:
        """Who or what stands right before "hat" has done it. "Der Klempner hat angerufen" is not "Klempner anrufen"."""
        keys = [key(word) for word in words]
        at = next((n for n, word in enumerate(keys) if word in _THEY_HAVE), 0)
        if at == 0:
            return True
        before = matching.read(" ".join(words[:at]), self.people)
        rest = matching.read(" ".join(words[at + 1 :]), self.people)
        if self._is_person(words[at - 1]):
            return bool(rest.things or before.things or [one for one in rest.people if one.role != "doer"])
        if at + 1 == len(words) or not self._is_person(words[at + 1]):
            return False
        # "den Klempner hat Ben angerufen", but "die Kita hat Ben angerufen" can be both
        is_object = not before.things or "den" in keys[:at]
        return is_object or not ("der" in keys[:at] or any(one.groups & _TO_PEOPLE for one in rest.doings))

    def _is_going_to(self, words: Sequence[str]) -> bool:
        """ "Mia bestellt den Kuchen": the same word as in "ist bestellt", but it is still ahead."""
        keys = [key(word) for word in words]
        if {*keys} & _HAS:
            return False
        for n, word in enumerate(words):
            doing = matching.doing_of(word)
            if doing is None or not doing.also_present:
                continue
            if n and n + 1 < len(words) and self._is_person(words[n - 1]) and not self._is_for(keys, n - 1):
                return True
            if n + 1 < len(words) and self._is_person(words[n + 1]):
                return True  # "Pizza bestellt Oma"
        return False

    @staticmethod
    def _is_for(keys: Sequence[str], n: int) -> bool:
        return n > 0 and keys[n - 1] in matching._PREPOSITIONS  # "Kuchen für Mia bestellt"

    def _is_an_appointment(self, piece: _Piece, things: Sequence[_Thing]) -> bool:
        """ "Elternabend ist erledigt" while "Elternabend-Zettel unterschreiben" is open. It is an appointment too."""
        said = matching.read(piece.rest, self.people)
        if said.doings or not said.things or things[0].kind not in ("step", "alarm"):
            return False
        named = {*_keys(" ".join(said.things))}
        if named == {*_keys(things[0].text)}:
            return False
        near = timedelta(days=DONE_DAYS)
        them = briefing.appointments(self.conn, self.me, self.today - near, self.today + near)
        return any(named == {*_keys(one.title)} for one in them)

    # ---- one report ----

    def result(self, piece: _Piece) -> _Result | None:
        """None: this piece is not ours."""
        if piece.is_lost or (piece.form == "give" and self._is_secret(piece)):
            return None
        found = self.look(piece, self.open_things)
        if piece.no is not None:
            return self._no(piece, found)
        others, found = found, self.for_this(piece.form, found)
        if others and not found:
            return self._stays_open(piece, others)
        if piece.form is None:
            if not any(one.hit.told for one in found):
                return None
            is_by_other = piece.doer is not None and not {"hat", "hatte"} & {*_keys(piece.text)}
            piece = replace(piece, form="give" if is_by_other else "done")  # "Reisepass beantragt Jonas"
        form: Form = piece.form or "done"
        if form == "used":
            return self._used(piece, found)
        if form in ("done", "over") and (steps := self._of_past_plan(piece, found)):
            return self._several(piece, steps, f"{quote(steps[0].title)}: Was davon?")
        titles = [one for one in found if one.hit.where == "title"]
        if titles:
            return self._plan(piece, titles)
        before = [one for one in self.look(piece, self.done_things) if one.is_clean] if form in _REPORTS else []
        if not found:
            return self._not_open(piece, before)
        if any(len(one.hit.left) > 1 for one in found):
            return None  # too much of the sentence is about something else
        told = [one for one in found if one.hit.told]
        if len(told) == 1 and (told[0].is_clean or not any(one.is_clean for one in found)):
            found = told
        if len(found) > 1:
            return self._several(piece, [one.things[0] for one in found])
        [one] = found
        if self._is_struck(piece, one.things[0]):  # "Einladungen sind gestrichen", but not "Wand ist gestrichen"
            form, piece = "drop", replace(piece, form="drop")
        if form == "done" and (made := self._made(piece, one)) is not None:
            one = made
        acts = [(thing, self._act(form, thing, piece)) for thing in one.things]
        bold = [(thing, act.option) for thing, act in acts if act is not None and act.is_bold and act.option]
        is_sure = one.is_clean and not piece.is_loose and not self.is_odd(piece) and self.says_done(piece, one.things)
        if before and not one.hit.told and one.things[0].kind != "stock":
            is_sure = False  # "Müll ist draußen" was said of the other bin already
        if one.things[0].kind == "rhythm" and one.things[0].day > self.today:
            if {"gestern", "vorgestern"} & {*_keys(piece.text)}:
                is_sure = False  # that was the one before
        if one.hit.where == "doing" and {"alles", "alle", "beides"} & {*_keys(piece.text)}:
            is_sure = False  # "alles gepackt"
        if form == "give" and self.other is None:
            bold = []
        if bold and is_sure and not self._stands(piece, one.things[0]):
            return _Result(piece.text, run=lambda: self._carry(piece, bold))
        return self._ask_one(piece, one.things, is_sure)

    def for_this(self, form: Form | None, found: Sequence[_Found]) -> list[_Found]:
        """What a report that something is ordered or there can be about: not the step that does something else with it.
        "Gummistiefel sind bestellt" is nothing for "Gummistiefel beschriften"."""
        if form not in _HAS_IT:
            return [*found]
        some = [(one, tuple(thing for thing in one.things if not self.does_more(thing))) for one in found]
        return [replace(one, things=things) for one, things in some if things]

    def _stays_open(self, piece: _Piece, found: Sequence[_Found]) -> _Result | None:
        """What was ordered or has come is known, and what is still to do with it stays as it is."""
        hits = [(one.things[0], one.hit) for one in found]
        clean = [thing for thing, hit in hits if hit.where == "text" and not hit.left and not hit.left_people]
        if not clean or len(clean) > confirm.MOST_OPTIONS:
            return None
        names = " und ".join(thing.name for thing in clean)
        return _Result(piece.text, lines=(f"Gut. {names} {'bleibt' if len(clean) == 1 else 'bleiben'} offen.",))

    def does_more(self, thing: _Thing) -> bool:
        """Is there more to do than to get it, or something that moss does not know? "Schuhe besorgen und beschriften"
        is not done when they are there."""
        if thing.kind not in ("step", "alarm"):
            return False
        gets = [bool(groups & _GETS_IT) for groups in matching.groups_in(thing.text)]
        if thing.is_waiting and not any(gets):  # the parent waits for it: then it is there
            return False
        return not all(gets)

    @cached_property
    def _parents(self) -> set[str]:
        return {"papa", "mama", *(key(name.split()[0]) for name in chat_plans._names(self.conn, self.me).values())}

    def _receivers(self, text: str) -> set[str]:
        """Whom it is for: "ein geschenk für jonas geburtstag"."""
        known = self._parents | {key(name.split()[0]) for names in self.people for name in names if name.split()}
        typed = _keys(text)
        after = {typed[n + 1] for n, word in enumerate(typed[:-1]) if word == "fuer"}
        return {name for name in known if after & {name, f"{name}s"}}

    def _is_for_another(self, piece: _Piece, thing: _Thing) -> bool:
        """ "geschenk für mika ist da" is not "Geschenk für Lina". A present for a parent is nothing for a step that
        both of them read."""
        named, own = self._receivers(piece.text), self._receivers(thing.text)
        if named & self._parents and not thing.is_private and _GIFT.search(" ".join(_keys(piece.text))):
            return True
        typed = _WORD.findall(thing.text)
        for before, name in pairwise(typed):  # one that moss does not know: "Geschenk für Lina"
            if key(before) == "fuer" and name[0].isupper() and not matching._is_real(name):
                own.add(key(name))
        return bool(named and own) and not named & own

    def _is_struck(self, piece: _Piece, thing: _Thing) -> bool:
        own = matching._own(matching.Candidate(thing.text), matching._family(self.people)).doings
        said = matching.read(piece.rest, self.people).doings
        return any(one.verb == "streichen" for one in said) and not (own and own[-1].verb == "streichen")

    def _is_secret(self, piece: _Piece) -> bool:
        """Is it about something private? Then moss hands nothing over, and says no more than if there were nothing."""
        mine = [one for one in self.open_things if one.is_private]
        return any(one.hit.where != "title" for one in self.look(piece, mine))

    def _made(self, piece: _Piece, found: _Found) -> _Found | None:
        """ "Kostüm ist fertig genäht" also ends "Kostüm besorgen": it is there, whichever way. Not "verteilen"."""
        thing = found.things[0]
        own = matching._own(matching.Candidate(thing.text), matching._family(self.people)).doings
        made = {
            key(d.typed)
            for d in matching.read(piece.rest).doings
            if d.kind == "participle" and d.groups & {"craft", "bake"}
        }
        if found.is_clean or not own or own[-1].verb != "besorgen" or not made or not _is_done(piece.rest):
            return None
        bare = self.look(replace(piece, rest=_without(piece.rest, made)), found.things)
        return bare[0] if len(bare) == 1 and bare[0].is_clean else None

    def _of_past_plan(self, piece: _Piece, found: Sequence[_Found]) -> list[_Thing]:
        """ "Fasching ist erledigt" on the day after: all that is open there, also if the sentence fits one step better
        ("Kuchen für Fasching"). The briefing proposes that sentence (`chat_over`)."""
        said, things = matching.read(piece.rest, self.people), [t for one in found for t in one.things]
        if said.doings or len({one.plan for one in things}) > 1:
            return []
        over = {
            head.id: plan
            for head, plan, step in self._steps
            if head.status == "active" and step.status == "open" and chat_plans.last_day(plan) < self.today
        }
        numbers = [*over]
        hits = matching.pick(matching.look(said, [matching.Candidate("", over[n].title) for n in numbers]))
        if len(hits) != 1 or hits[0].left or hits[0].left_people:
            return []
        number = numbers[hits[0].place]
        if any(one.plan != number for one in things):
            return []
        return [one for one in self.open_things if one.plan == number]

    def _stands(self, piece: _Piece, thing: _Thing) -> bool:
        """Is it as the message wants it already?"""
        if thing.kind != "step":
            return False
        if piece.form == "take":
            return thing.owner == self.me
        if piece.form == "give":
            return thing.owner == self.other
        if self._takes_too(piece, thing):
            return False
        return piece.form == "later" and piece.when is not None and piece.when.day == thing.day

    def _takes_too(self, piece: _Piece, thing: _Thing) -> bool:
        """ "Luftballons mach ich morgen", and they are a step of the other parent, or nobody's: it is mine then."""
        said = " ".join(_keys(piece.text))
        is_mine = "ich" in said.split() and any(form.fullmatch(said) for form in (_I_DO, _I_MANAGE))
        is_theirs = thing.is_open or (thing.owner is not None and thing.owner == self.other)
        return piece.form == "later" and thing.kind == "step" and is_mine and is_theirs

    def _act(self, form: Form, thing: _Thing, piece: _Piece) -> _Act | None:
        """The table of the plan (3.2), for one thing. None: this form says nothing about it."""
        own = matching._own(matching.Candidate(thing.text), matching._family(self.people)).doings
        groups = own[-1].groups if own else frozenset()
        verb = own[-1].verb if own else None
        if form == "ordered":
            gets = next((one for one in own if "get" in one.groups), None)
            groups, verb = (groups, verb) if gets is None else (gets.groups, gets.verb)
        if thing.kind == "step":
            return self._step_act(form, thing, piece, groups, verb)
        if thing.kind == "alarm":
            done = Option("done", reminder_id=thing.number)
            if form == "later":
                option = self._moved(thing, piece.when)
                return _Act(option, option is not None)
            if form == "take":
                return _Act(None)
            if form == "give":
                return _Act(self._handed_over(thing, piece.when))
            has_come = form in ("there", "got") and thing.text.endswith(_COME)
            return _Act(done, has_come or (form not in ("drop", "over") and _fits(form, groups, verb)))
        if thing.kind == "stock":
            number = {"ordered": 1, "got": 2, "there": 2, "asked": 1}.get(form)
            if number is not None:
                return _Act(Option("stock", entry_id=thing.number, state=number), form != "asked")
            return _Act(Option("forget", entry_id=thing.number) if form == "drop" else None)
        if form == "asked":
            return None
        did = Option("did", entry_id=thing.number, due_on=thing.day)
        return _Act(did if form in (*_REPORTS, "over", "drop") else None, form == "done")

    def _step_act(self, form: Form, thing: _Thing, piece: _Piece, groups: frozenset[str], verb: str | None) -> _Act:
        n = thing.number
        if form == "take":
            return _Act(Option("take", step_id=n), True)
        if form == "give":
            return _Act(Option("give", step_id=n), True)
        if form == "drop":
            return _Act(Option("drop", step_id=n))
        if form == "over":
            return _Act(Option("done", step_id=n))
        if form == "later":
            option = self._moved(thing, piece.when)
            return _Act(option, option is not None)
        if (form == "ordered" and "get" in groups and verb not in ("bestellen", "nachbestellen")) or piece.waits:
            return _Act(Option("wait", step_id=n, due_on=self._ask_on(thing, piece.when)), True)
        if form == "there" and thing.is_waiting:
            return _Act(Option("done", step_id=n), True)
        return _Act(Option("done", step_id=n), _fits(form, groups, verb))

    def _ask_on(self, thing: _Thing, when: _When | None) -> date:
        """When to ask whether it is there: on the day that was said, else in a week, but not later than a day after it
        is due."""
        tomorrow = self.today + timedelta(days=1)
        if when is not None and when.day is not None and when.day > self.today:
            return when.day
        return max(tomorrow, min(self.today + timedelta(days=7), thing.day + timedelta(days=1)))

    def _moved(self, thing: _Thing, when: _When | None) -> Option | None:
        """None: no day. One that is over is never read (`_when`)."""
        if when is None or when.day is None:
            return None
        if thing.kind == "step":
            return Option("move", step_id=thing.number, due_on=when.day)
        if thing.kind != "alarm":
            return None
        at = when.at or datetime.fromtimestamp(thing.due_at, TZ).time()
        if datetime.combine(when.day, at, TZ).timestamp() <= self.now:
            return None
        return Option("move", reminder_id=thing.number, due_on=when.day, at=at)

    def _handed_over(self, alarm: _Thing, when: _When | None) -> Option:
        """With the day and the time at which the other parent gets it: what was said, else its own time, and tomorrow
        if that is over."""
        own = datetime.fromtimestamp(alarm.due_at, TZ)
        day = when.day if when is not None and when.day is not None else own.date()
        at = when.at if when is not None and when.at is not None else own.time()
        if datetime.combine(day, at, TZ).timestamp() <= self.now:
            day = self.today + timedelta(days=1)
        return Option("give", reminder_id=alarm.number, due_on=day, at=at)

    # ---- at once ----

    def _carry(self, piece: _Piece, acts: Sequence[tuple[_Thing, Option]]) -> list[str]:
        """The lines, without the hint at `zurück`. The first thing has a sentence; the name of a reminder to the same
        stands there already."""
        lines: list[str] = []
        for n, (thing, option) in enumerate(acts):
            said = self._one(piece, thing, option)
            if n and thing.kind == "alarm":
                said = [self._falls_away(thing)] if not thing.is_sent and option.action == "done" else []
            lines += said
        return lines

    def _one(self, piece: _Piece, thing: _Thing, option: Option) -> list[str]:
        name = thing.name
        if thing.kind == "step":
            return self._one_step(piece, thing, option)
        if thing.kind == "rhythm":
            self._must(keep.set_done_on(self.conn, self.me, thing.number, thing.day, self.now))
            return [ended(f"Danke, {name} ist erledigt, {day_words(thing.day, self.today)}")]
        if thing.kind == "stock":
            self._must(keep.set_stock(self.conn, self.me, thing.number, option.state or 0, self.now))
            is_ = "sind" if "sind" in _keys(piece.text) else "ist"
            if option.state == 1:
                word = self._word(piece, thing)
                return [f"{name} {is_} bestellt, ich frage nicht mehr danach. Ist es da, schreib: {word} {is_} da"]
            return [
                (
                    f"{name} {is_} wieder da. Ich rechne mit der Menge vom letzten Mal. Ist es mehr oder weniger, "
                    f"schreib: {thing.text}: 40 Stück, 2 am Tag"
                )
            ]
        if option.action == "move":
            assert option.due_on is not None and option.at is not None  # noqa: S101 - made by `_moved`
            until = datetime.combine(option.due_on, option.at, TZ)
            settled = receipt.settle(self.conn, self.me, "later", self.now, int(until.timestamp()), only=thing.number)
            self._must(settled.outcome == "later")
            day = day_words(option.due_on, self.today)
            return [f"Gut, {name}: Ich erinnere dich am {day} um {until:%H:%M} Uhr."]
        self._must(receipt.settle(self.conn, self.me, "done", self.now, only=thing.number).outcome == "done")
        return [f"Danke, {name} ist erledigt." + ("" if thing.is_sent else f" {self._falls_away(thing)}")]

    def _falls_away(self, alarm: _Thing) -> str:
        return f"Die Erinnerung am {day_words(alarm.day, self.today)} entfällt."

    def _one_step(self, piece: _Piece, thing: _Thing, option: Option) -> list[str]:
        name, n, theirs = thing.name, thing.number, thing.owner is not None and thing.owner == self.other
        if option.action == "done":
            said = chat_plans.tick(self.conn, self.me, (n,), self.now)
            self._must(said is not None)
            more = (said or "").removeprefix(f"Danke, {quote(thing.text)} ist erledigt.").strip()
            told = theirs and keep.report(self.conn, self.me, n, "done", self.now)
            whose = f", von dir für {self.who('den')}. {self._reads()}" if told else "."
            return [f"Danke, {name} ist erledigt{whose}", *([more] if more else [])]
        if option.action == "take":
            self._change(n, "assign", owner="member", assignee=self.me)
            told = theirs and keep.report(self.conn, self.me, n, "assigned", self.now)
            return [f"Gut, {name} machst du." + (f" {self._reads()}" if told else "")]
        if option.action == "give":
            self._change(n, "assign", owner="member", assignee=self.other)
            keep.report(self.conn, self.me, n, "assigned", self.now)
            return [f"Gut, {name} übernimmt {self.who('den')}. {self._reads()}"]
        assert option.due_on is not None  # noqa: S101 - "wait" and "move" have a day
        day = day_words(option.due_on, self.today)
        if option.action == "wait":
            self._must(keep.set_wait(self.conn, self.me, n, option.due_on, None, self.now))
            return [f"{name} wartet, am {day} frage ich nach. Ist es da, schreib: erledigt {n}"]
        takes, told = self._takes_too(piece, thing), False
        if takes:
            self._change(n, "assign", owner="member", assignee=self.me)
            told = theirs and keep.report(self.conn, self.me, n, "assigned", self.now)
        if option.due_on != thing.day:
            self._change(n, "move", due_on=option.due_on)
            told = told or (theirs and keep.report(self.conn, self.me, n, "moved", self.now))
        said = ended(f"{name} machst jetzt du, bis {day}" if takes else f"{name} liegt jetzt auf {day}")
        return [" ".join([said, *self._after(n, option.due_on), *([self._reads()] if told else [])])]

    def _after(self, number: int, day: date) -> list[str]:
        """The same hint as after `verschiebe`: this day is behind the one it is for."""
        found = memory.find_step(self.conn, self.me, number)
        return [] if found is None else chat_plans._too_late("Das", day, found[1], self.today)

    def _reads(self) -> str:
        return f"{_upper(self.who())} liest es im nächsten Briefing."

    def _change(self, number: int, action: memory.StepAction, **to: object) -> None:
        changed = memory.change_step(self.conn, self.me, number, action, self.now, **to)  # type: ignore[arg-type]
        self._must(changed.outcome in ("changed", "finished"))

    def _must(self, is_done: bool) -> None:
        if not is_done:
            raise _Failed

    def _word(self, piece: _Piece, thing: _Thing) -> str:
        """What the parent has called it, for a sentence they can send back, if moss reads it as this very thing."""
        word = _upper(" ".join(matching.read(piece.rest, self.people).things))
        found = self.look(_read(f"{word} ist da", self.now, self.other_keys), self.open_things) if word else []
        is_it = len(found) == 1 and found[0].is_clean and thing in found[0].things
        return word if is_it else thing.text

    def _is_read_as(self, sentence: str, thing: _Thing) -> bool:
        """moss proposes only a sentence that it reads as this very thing. It may be a loose hit: then moss asks."""
        pieces = _pieces(self, sentence)
        found = self.look(pieces[0], self.open_things) if len(pieces) == 1 else []
        return len(found) == 1 and [*found[0].things] == [thing]

    # ---- asking ----

    def _choice(self, options: Sequence[Option], text: str) -> Callable[[], str]:
        def ask() -> str:
            self._must(confirm.ask_choice(self.conn, self.me, options, self.now))
            return text

        return ask

    def _offer(
        self,
        text: str,
        day: date,
        said: str,
        for_member: int | None = None,
        clock: time = ASK_AT,
        about: _Thing | None = None,
    ) -> Callable[[], str]:
        """A reminder that is stored only after the yes. `about`: the one it comes from, and it is as private."""

        def ask() -> str:
            proposal = parse.Proposal(datetime.combine(day, clock, TZ), text)
            is_kept = about is not None and about.is_kept
            confirm.offer(self.conn, self.me, proposal, self.now, for_member, private=is_kept)
            return said

        return ask

    def _several(self, piece: _Piece, things: Sequence[_Thing], heading: str = "Was meinst du?") -> _Result | None:
        form = piece.form or "done"
        if len(things) > confirm.MOST_OPTIONS:
            return _Result(piece.text, lines=(TOO_MANY_TEXT,))
        acts = [(thing, self._act(form, thing, piece)) for thing in things if form != "give" or not thing.is_private]
        pairs = [(thing, act.option) for thing, act in acts if act is not None and act.option is not None]
        if not pairs:
            return None
        if len(pairs) == 1:
            return self._ask_one(piece, (pairs[0][0],), False)
        said = _list(heading, pairs, self.today)
        if form == "give" and any(self._may_be_for_them(thing) for thing, _ in pairs):
            said = below(self._reads_it_then(), said)
        return _Result(piece.text, ask=self._choice([o for _, o in pairs], said))

    def _may_be_for_them(self, thing: _Thing) -> bool:
        """A reminder that the other parent has not read yet, and that is private, or names them or a gift nobody else
        is named for."""
        if thing.kind != "alarm" or thing.is_from_them:
            return False
        if thing.is_kept or {*_keys(thing.text)} & {*self.other_keys}:
            return True
        others = matching.read(thing.text, self.people).people
        return not others and _GIFT.search(" ".join(_keys(thing.text))) is not None

    def _reads_it_then(self) -> str:
        return f"{_upper(self.who())} liest das dann."

    def _ask_one(self, piece: _Piece, things: Sequence[_Thing], is_sure: bool) -> _Result | None:
        """One thing, and something does not quite fit, or this form is never done without a question."""
        thing, form = things[0], piece.form or "done"
        if form in ("ordered", "got", "there"):  # with the stock `answer` settles the reminder too, but not vice versa
            thing = next((one for one in things if one.kind == "stock"), thing)
        name, is_step = thing.name, thing.kind == "step"
        if form == "give" and self.other is None:
            return None
        if form == "give" and thing.is_private:
            return None
        if form == "take" and (thing.kind == "alarm" or (is_step and thing.owner == self.me)):
            return _Result(piece.text, lines=(f"{name} machst schon du.",))
        if form == "give" and is_step and thing.owner == self.other:
            return _Result(piece.text, lines=(f"{name} steht schon bei {self.who('dem')}.",))
        if self._stands(piece, thing):
            return _Result(
                piece.text, lines=(ended(f"Passt: {name} liegt schon auf {day_words(thing.day, self.today)}"),)
            )
        if thing.kind == "stock" and form in ("done", "drop", "later", "take", "give", "over"):
            return self._ask_stock(piece, thing)
        if thing.kind == "rhythm" and form == "take":
            return _Result(piece.text, lines=(OK_TEXT,))
        if thing.kind == "rhythm" and form in ("drop", "later", "give"):
            return self._ask_rhythm(piece, thing)
        if form == "later" and (said := self._has_a_date(piece, thing)) is not None:
            return said
        act = self._act(form, thing, piece)
        if act is None:
            return None
        if act.option is None:
            if form != "later":
                return None
            called = _upper(" ".join(matching.read(piece.rest, self.people).things))
            hows = [f"verschieb {one} auf Freitag" for one in ((thing.number,) if is_step else (called, thing.text))]
            how = next((one for one in hows if is_step or self._is_read_as(one, thing)), None)
            hint = "Schreib es noch einmal mit dem Tag dazu." if how is None else f"Schreib zum Beispiel: {how}"
            return _Result(piece.text, lines=(f"{name}: Auf wann? {hint}",))
        if thing.kind == "alarm" and form == "ordered" and is_sure:
            return self._bought(piece, thing, act.option)
        return _Result(piece.text, ask=self._choice([act.option], self._question(piece, thing, act.option, is_sure)))

    def _has_a_date(self, piece: _Piece, thing: _Thing) -> _Result | None:
        """ "Werkstatt hat erst am 7.4. um 8 was frei" beside "Werkstatt anrufen": that day is not for the call, which
        is probably made. moss asks, and names the way to a reminder of the date."""
        when = piece.when
        if when is None or when.day is None or not {*_keys(piece.text)} & _FREE:
            return None
        if thing.kind not in ("step", "alarm") or _CALLS.search(" ".join(_keys(thing.text))) is None:
            return None
        early = time(9) if when.at is None else when.at.replace(hour=max(when.at.hour - 1, 0))
        what = _upper(" ".join(w for w in matching.read(piece.rest, self.people).things if key(w) not in _FREE))
        how = f"Erinnere mich am {chat_plans._typed_day(when.day, self.now)} um {early:%H:%M} Uhr an {what or 'Termin'}"
        is_step = thing.kind == "step"
        option = Option("done", step_id=thing.number) if is_step else Option("done", reminder_id=thing.number)
        text = f"An den Termin erinnere ich dich, wenn du schreibst: {how}\nIst {thing.name} erledigt?"
        return _Result(piece.text, ask=self._choice([option], text))

    def _question(self, piece: _Piece, thing: _Thing, option: Option, is_sure: bool) -> str:
        name, form, is_step = thing.name, piece.form, thing.kind == "step"
        if thing.kind == "rhythm":
            return f"{name} für {day_words(thing.day, self.today)} erledigt?"
        if form == "drop":
            return f"{name} streichen?" if is_step else f"Brauchst du die Erinnerung {name} nicht mehr?"
        if form == "give" and is_step:
            return f"Soll {self.who()} {name} übernehmen?"
        if form == "give" and option.due_on is not None:
            when = f"am {day_words(option.due_on, self.today)} um {option.at:%H:%M} Uhr"
            hint = f" {self._reads_it_then()}" if self._may_be_for_them(thing) else ""
            return f"Soll ich {self.who('den')} statt dir {when} an {name} erinnern?{hint}"
        if form == "take":
            return f"Übernimmst du {name}?"
        if form == "later" and option.due_on is not None:
            at = "" if option.at is None else f" um {option.at:%H:%M} Uhr"
            hint = " ".join(["", *self._after(thing.number, option.due_on)]) if is_step else ""
            return f"Soll ich {name} auf {day_words(option.due_on, self.today)}{at} verschieben?{hint}"
        if option.action == "wait" and form == "ordered" and option.due_on is not None:
            return f"Ist {name} bestellt? Dann frage ich erst am {day_words(option.due_on, self.today)} nach."
        if option.action == "wait":
            return f"Wartest du bei {name} noch auf etwas?"
        if thing.kind == "stock":
            return f"Ist {name} {'bestellt' if option.state == 1 else 'wieder da'}?"
        has_state = any(  # "Müll geht raus": is it out?
            key(word) == "fertig" or ((one := matching.doing_of(word)) is not None and one.kind == "state")
            for word in _WORD.findall(piece.text)
        )
        if (
            not piece.text
            or form == "over"
            or piece.no == "hearsay"
            or is_sure
            or has_state
            or not self.says_done(piece, (thing,))
        ):
            return f"Ist {name} erledigt?"
        return f"Meinst du {name}?"

    def _bought(self, piece: _Piece, alarm: _Thing, option: Option) -> _Result:
        """Ordered, and the reminder was to buy it: it is done, and moss offers to ask whether it has come."""
        day = self.today + timedelta(days=7)
        question = f"Soll ich dich am {day_words(day, self.today)} um {ASK_AT:%H:%M} Uhr fragen, ob es da ist?"
        return _Result(
            piece.text,
            run=lambda: self._one(piece, alarm, option),
            ask=self._offer(f"{_without_verb(alarm.text)}{_COME}", day, question, about=alarm),
        )

    def _ask_stock(self, piece: _Piece, stock: _Thing) -> _Result | None:
        name = stock.name
        ordered = Option("stock", entry_id=stock.number, state=1)
        if piece.form == "done":
            text = f"{name}:\n1 ist bestellt\n2 ist wieder da\nWas davon, 1 oder 2?"
            return _Result(piece.text, ask=self._choice([ordered, replace(ordered, state=2)], text))
        if piece.form == "drop":
            if "mehr" not in (keys := _keys(piece.text)) and any(word.startswith("brauch") for word in keys):
                return _Result(piece.text, lines=(self._not_ordered(piece, stock),))
            text = f"Soll ich den Vorrat {name} ganz vergessen? Zurückholen kann ich ihn dann nicht."
            return _Result(piece.text, ask=self._choice([Option("forget", entry_id=stock.number)], text))
        return None if piece.form == "over" else self._ask_to_remind(piece, f"{stock.text} bestellen", None)

    def _ask_rhythm(self, piece: _Piece, rhythm: _Thing) -> _Result | None:
        if piece.form != "drop":
            return self._ask_to_remind(piece, rhythm.text, max(rhythm.day, self.today), is_due=True)
        only = Option("did", entry_id=rhythm.number, due_on=rhythm.day)
        on = day_words(rhythm.day, self.today)
        text = f"{rhythm.name}:\n1 nur am {on} auslassen\n2 ganz vergessen\nWas davon, 1 oder 2?"
        return _Result(piece.text, ask=self._choice([only, Option("forget", entry_id=rhythm.number)], text))

    def _ask_to_remind(
        self, piece: _Piece, text: str, usual: date | None, *, is_due: bool = False, about: _Thing | None = None
    ) -> _Result:
        """On the day that was said, else on the usual one, else tomorrow. `is_due`: it has to be done on that day, so
        in the evening of it the reminder comes soon, and not when the bin lorry has gone."""
        day = piece.when.day if piece.when is not None and piece.when.day is not None else usual
        at = piece.when.at if piece.when is not None and piece.when.at is not None else ASK_AT
        if day is None or datetime.combine(day, at, TZ).timestamp() <= self.now:
            soon = _soon(self.now) if is_due and day == self.today else None
            day, at = (self.today + timedelta(days=1), at) if soon is None else (self.today, soon)
        is_other = piece.form == "give"
        whom = self.who("den") if is_other else "dich"
        on = "heute" if day == self.today and is_due else f"am {day_words(day, self.today)}"
        said = f"Soll ich {whom} {on} um {at:%H:%M} Uhr an {quote(text)} erinnern?"
        return _Result(piece.text, ask=self._offer(text, day, said, self.other if is_other else None, at, about))

    # ---- the other rows ----

    def _used(self, piece: _Piece, found: Sequence[_Found]) -> _Result | None:
        """Used up: a stock says so, for everything else moss offers a reminder to buy it."""
        stocks = [t for one in found if one.hit.where == "text" for t in one.things if t.kind == "stock"]
        is_sure = len(found) == 1 and found[0].is_clean and not self.is_odd(piece) and not piece.is_loose
        if len(stocks) == 1:
            [stock] = stocks
            ordered = Option("stock", entry_id=stock.number, state=1)
            if not is_sure:
                option = replace(ordered, state=3)
                return _Result(piece.text, ask=self._choice([option], f"Ist {stock.name} aufgebraucht?"))

            def run() -> list[str]:
                self._must(keep.set_stock(self.conn, self.me, stock.number, 3, self.now))
                return [f"{stock.name} ist aufgebraucht."]

            return _Result(piece.text, run=run, ask=self._choice([ordered], "Schon bestellt?"))
        if stocks or any(t.kind == "rhythm" for one in found for t in one.things):
            return None
        said = matching.read(piece.rest, self.people)
        if len(said.things) != 1 or said.people or said.doings or self.is_odd(piece):
            return None
        [word] = said.things
        if not word[0].isupper() and not found:
            return None
        word, day = _upper(word), self.today + timedelta(days=1)
        text = (
            f"{quote(word)} steht nicht bei euren Vorräten. Soll ich dich morgen um {ASK_AT:%H:%M} Uhr daran erinnern?"
        )
        return _Result(piece.text, ask=self._offer(f"{word} kaufen", day, text))

    def _plan(self, piece: _Piece, found: Sequence[_Found]) -> _Result | None:
        """Only the plan is named, not one of its steps."""
        steps = [thing for one in found for thing in one.things]
        form = piece.form or "done"
        if form == "later" or len({one.plan for one in steps}) > 1 or any(one.hit.left for one in found):
            return None
        entry = memory.entry(self.conn, self.me, steps[0].plan or 0)
        if entry is None or not isinstance(entry.content, Plan):
            return None
        if form in ("done", "over") and entry.content.target_on <= self.today:
            steps = [one for one in steps if one.day <= self.today]
        elif form == "over" or (form == "done" and not _is_done(piece.rest)):
            return None  # "Schwimmkurs ist bezahlt": which step that is, moss cannot know
        elif form == "take":
            steps = [one for one in steps if one.is_open]
        return self._several(piece, steps, f"{quote(entry.content.title)}: Was davon?") if steps else None

    def _not_open(self, piece: _Piece, before: Sequence[_Found]) -> _Result | None:
        """Nothing open fits. What was done lately, and what waits for a yes, is named; else the message goes on."""
        if before:
            names = " und ".join(dict.fromkeys(one.things[0].name for one in before))
            return _Result(piece.text, lines=(f"{names} {'ist' if len(before) == 1 else 'sind'} schon erledigt.",))
        proposed = [
            self._step(head, head.content, step)
            for head in memory.entries(self.conn, self.me, "plan", "proposed")
            if isinstance(head.content, Plan) and confirm.can_answer(head, head.content, self.now)
            for step in head.content.steps
            if step.status == "open"
        ]
        found = [one for one in self.look(piece, proposed) if one.is_clean and one.hit.where != "title"]
        if len(found) == 1 and piece.form not in ("later", "drop"):
            [step] = found[0].things
            text = f"{step.number} gehört zu einem Vorschlag, der noch nicht eingeplant ist. Einplanen: ja {step.plan}"
            return _Result(piece.text, lines=(text,))
        return self._ahead_of_time(piece) or self._appointment(piece)

    def _ahead_of_time(self, piece: _Piece) -> _Result | None:
        """ "Bad geputzt" on a Tuesday, and it is for Saturday: that may count for it, or not."""
        terms = agenda.next_terms(self.conn, self.me, self.today, days=DONE_DAYS)
        rhythms = [_Thing("rhythm", number, rhythm.text, day) for number, rhythm, day in terms]
        found = [one for one in self.look(piece, rhythms) if one.is_clean and one.hit.told]
        return self._ask_one(piece, found[0].things, False) if len(found) == 1 else None

    def _appointment(self, piece: _Piece) -> _Result | None:
        """About an appointment there is nothing to tick."""
        if piece.form not in ("done", "over", "take"):
            return None
        near = timedelta(days=DONE_DAYS)
        them = briefing.appointments(self.conn, self.me, self.today - near, self.today + near)
        said = matching.read(piece.rest, self.people)
        hits = matching.look(said, [matching.Candidate(one.title) for one in them])
        return _Result(piece.text, lines=(OK_TEXT,)) if any(hit.is_clean for hit in hits) else None

    # ---- no report ----

    def _no(self, piece: _Piece, found: Sequence[_Found]) -> _Result | None:
        found = [one for one in found if one.is_clean and one.hit.where != "title"]
        if piece.no == "question":
            return self._how_it_is(piece, found)
        if piece.no == "other" or len(found) != 1:
            return None
        thing = found[0].things[0]
        if piece.no == "hearsay":
            return self._ask_one(piece, found[0].things, False) if piece.form in _REPORTS else None
        well = "" if {*_keys(piece.text)} & {"vergessen", "verloren"} else "Gut, "
        day = day_words(thing.day, self.today)
        if thing.kind == "stock":
            text = self._not_ordered(piece, thing)
        elif piece.no == "intent":
            how = f"erledigt {thing.number}" if thing.kind == "step" else f"{self._word(piece, thing)} erledigt"
            text = f"Gut, {thing.name}. Ist es gemacht, schreib: {how}"
        elif thing.kind == "alarm" and not thing.is_sent:
            text = ended(f"{well}{thing.name} bleibt offen. Ich erinnere dich am {day}")
        elif thing.kind != "alarm" and thing.day >= self.today:
            text = ended(f"{well}{thing.name} bleibt offen bis {day}")
        else:
            text = f"{well}{thing.name} bleibt offen."
        return _Result(piece.text, lines=(text,))

    def _not_ordered(self, piece: _Piece, stock: _Thing) -> str:
        return f"Gut. Ist es bestellt, schreib: {self._word(piece, stock)} ist bestellt"

    def _how_it_is(self, piece: _Piece, found: Sequence[_Found]) -> _Result | None:
        """The answer to "ist der Müll draußen", never a change. A question with its own word is for `chat_ask`."""
        if chat_plans._ASKS.match(" ".join(_keys(piece.text))) is not None:
            return None
        lines = []
        for one in found:
            for stock in [t for t in one.things if t.kind == "stock"]:
                lines += chat_ask.stock_left(self.conn, self.me, stock.number, self.now)
            thing = one.things[0]
            if thing.kind == "stock":
                continue
            whose = ""
            if thing.kind == "step":
                if thing.owner is not None:
                    whose = ", bei dir" if thing.owner == self.me else f", bei {self.who('dem')}"
                elif thing.is_open:
                    whose = f", {briefing.NOBODY_TEXT}"
                whose += chat_plans.wait_text(keep.waits(self.conn, self.me).get(thing.number), self.today)
            until = "" if thing.kind == "alarm" else f", bis {day_words(thing.day, self.today)}"
            lines.append(ended(f"Noch offen: {thing.name}{whose}{until}"))
        lines += [f"{o.things[0].name} ist schon erledigt." for o in self.look(piece, self.done_things) if o.is_clean]
        if not lines:  # what a parent has told for both: "Wolle ist bestellt"
            told = [one for one in keep.thoughts(self.conn, self.me) if one.is_report]
            hits = matching.look(matching.read(piece.rest, self.people), [matching.Candidate(one.text) for one in told])
            told = chat_ask.with_the_next(told, [told[hit.place] for hit in hits if hit.is_clean])
            lines = [chat_known._line(self.conn, self.me, one, self.now) for one in told]
        return _Result(piece.text, lines=tuple(lines[: confirm.MOST_OPTIONS])) if lines else None


def _soon(now: int) -> time | None:
    """The next quarter of an hour that leaves ten minutes for the yes. None: that is tomorrow."""
    at = datetime.fromtimestamp(now, TZ) + timedelta(minutes=10)
    at = at.replace(second=0, microsecond=0) + timedelta(minutes=-at.minute % 15)
    return at.time() if at.date() == _day_of(now) else None


def _called(conn: sqlite3.Connection, member_id: int, other: int, article: Literal["der", "dem", "den"] = "der") -> str:
    """Without the quotes of a list: "geht an Jonas"."""
    return called(conn, member_id, other, article).strip("„“")


def _without_verb(text: str) -> str:
    """ "Schuhe für Mika" of "Schuhe für Mika kaufen"."""
    front, _, last = text.rpartition(" ")
    return front if front and matching.doing_of(last) is not None else text


def _fits(form: Form, groups: frozenset[str], verb: str | None) -> bool:
    """Is this report enough for a thing with this activity?"""
    if form == "done":
        return True
    if form == "asked":
        return "ask" in groups
    if form == "ordered":
        return verb in ("bestellen", "nachbestellen")
    return "get" in groups


def _upper(word: str) -> str:
    return word[:1].upper() + word[1:]


def _list(heading: str, pairs: Sequence[tuple[_Thing, Option]], today: date) -> str:
    """The numbered things. The number of a step is left out: there would be two in front."""
    lines = []
    for n, (thing, _) in enumerate(pairs, 1):
        beside = f" ({quote(thing.title)})" if thing.title else ""
        if thing.kind == "alarm":
            beside = " (Erinnerung)"
        elif thing.kind == "rhythm":
            beside = f" ({day_words(thing.day, today)})"
        lines.append(f"{n} {quote(thing.text)}{beside}")
    how = "Was davon: 1, 2, beide oder keins?" if len(pairs) == 2 else "Was davon? Zum Beispiel 1, alle oder keins."
    return "\n".join([heading, *lines, how])


def names_past_plan(conn: sqlite3.Connection, member_id: int, name: str, now: int) -> int | None:
    """The plan that is over and that "`name` ist erledigt" is about, for a sentence that moss proposes."""
    desk = _Desk(conn, member_id, now)
    piece = _read(f"{name} ist erledigt", now, desk.other_keys)
    steps = desk._of_past_plan(piece, desk.look(piece, desk.open_things))
    return steps[0].plan if steps else None


# ---- a whole message ---------------------------------------------------------------------------------------------

_CUT: Final = re.compile(r"\s*(?:[,;+&]|(?<!\d)\.\s|\b(?:und|aber)\b)\s*", re.IGNORECASE)
_MOST_PIECES: Final = 6


def _is_amount(part: str) -> bool:
    """Only a number and what is counted: "48 dosen", "noch 3 kg"."""
    said = {*_keys(part)} - chat_facts._FILLERS
    numbers = {word for word in said if word.isdecimal() or word in parse._NUMBER_OF}
    return bool(numbers) and bool(said - numbers) and said - numbers <= chat_facts._UNITS | {"euro"}


def _pieces(desk: _Desk, text: str) -> list[_Piece]:
    """The matters of a message. "Hose und Jacke kaufen" is one if one stored thing is about both. An amount belongs to
    the part before it and is never one of its own."""
    whole = _read(text, desk.now, desk.other_keys)
    cut = [part for part in _CUT.split(text.strip(" .!")) if part and _keys(part)]
    is_one = whole.no is None and any(one.is_clean for one in desk.look(whole, desk.open_things))
    if cut and all(map(_is_amount, cut)):
        return []
    if len(cut) < 2 or is_one:
        return [whole]
    if len(cut) > _MOST_PIECES:
        return []
    pieces: list[_Piece] = []
    amounts = [n for n, part in enumerate(cut) if _is_amount(part)]
    for n, part in enumerate(cut):  # "Kostüm und Kuchen sind fertig": the first has its verb behind the second
        if n not in amounts and _names_only(desk, part):
            around = [*cut[n + 1 :], *reversed(cut[:n])]
            part = f"{part} {next((_verbs(desk, one) for one in around if not _names_only(desk, one)), '')}"
        piece = _read(part, desk.now, desk.other_keys)
        if piece.no is None and whole.no in ("wish", "hearsay", "question"):
            piece = replace(piece, no=whole.no)  # "wenn Schuhe und Kostüm da sind", "Jonas sagt, das Kostüm ist da"
        pieces.append(piece)
    kept: list[_Piece] = []
    lost: list[_Piece] = []
    in_doubt = False
    for n, piece in enumerate(pieces):
        if n in amounts:  # it may be only a part of it: then moss asks
            if kept:
                kept[-1] = replace(kept[-1], is_loose=True)
            else:
                in_doubt = True
            continue
        said = matching.read(piece.rest, desk.people)
        is_own = bool(said.things or (said.people and (said.doings or said.done)))
        if is_own and kept and piece.no != "other" and not desk.look(piece, desk.open_things):
            # "Schuhe gekauft, aber zu klein", "Kostüm ist fertig. Stimmt gar nicht". Not "Kostüm und Milch gekauft"
            is_more = piece.no is None and piece.form in _REPORTS and any(w[0].isupper() for w in said.things)
            is_own = is_more and re.search(rf"\baber\W+{re.escape(said.things[0])}", text) is None
        if is_own:
            # "morgen sind Kostüm und Kuchen fertig": the second has no verb of its own
            hangs_on = bool(kept) and kept[-1].no is not None and not {*_keys(piece.text)} & _HAS
            kept.append(replace(piece, is_loose=piece.is_loose or in_doubt or hangs_on))
            in_doubt = False
        elif {*_keys(piece.text)} <= _HARMLESS:
            continue
        elif kept and kept[-1].no == "denial" and _STILL_TODAY.fullmatch(" ".join(_keys(piece.text))):
            continue  # "müll vergessen, mach ich heute noch": it stays open
        elif kept and kept[-1].no == "denial" and (then := _goes_on(piece)) is not None:
            both = f"{kept[-1].text}, {piece.text}"
            kept[-1] = replace(kept[-1], text=both, form=then, no=None, when=piece.when, is_loose=True)
            kept[-1] = replace(kept[-1], doer=piece.doer)
        elif kept and kept[-1].form == "asked" and piece.waits:
            kept[-1] = replace(kept[-1], waits=True)
        elif kept and kept[-1].form == "ordered" and piece.when is not None and _is_delivery(piece):
            kept[-1] = replace(kept[-1], when=piece.when)
        else:  # "Kuchen ist nichts geworden, hab ich gekauft"
            if kept:
                kept[-1] = replace(kept[-1], is_loose=True)
            else:
                in_doubt = True
            if _is_matter(piece.text, said):
                lost.append(replace(piece, is_lost=True))
    return [*kept, *lost]


_STILL_TODAY: Final = re.compile(
    r"(?:das |den |die )?(?:mach|hol|erledig|bring|besorg|kauf|back)e? ich"
    r"(?: (?:heute?|noch|gleich|dann|jetzt|sofort|schnell|raus|das))+"
)


def _goes_on(piece: _Piece) -> Form | None:
    """What becomes of the thing before it: "müll vergessen, mach ich morgen früh", "hol ich morgen", "macht jonas"."""
    if piece.form == "give" and piece.no is None:
        return "give"
    if piece.when is None or piece.when.day is None or piece.when.is_until:
        return None
    is_mine = piece.no == "intent" and "ich" in _keys(piece.text)
    return "later" if (piece.form == "later" and piece.no is None) or is_mine else None


def _is_matter(text: str, said: matching.Said) -> bool:
    """Is this part about something of its own ("morgen um 9 ist Friseur"), and no more about the part before it ("aber
    zu klein")? A thing, a day, a question or an appointment."""
    if chat_dates.said(text) is not None:
        return True
    try:
        has_noun = any(not words.is_small_word(w) for w in said.things)  # an unknown word may be a name or an illness
    except words.WordListError:
        has_noun = bool(said.things)
    has_day = _WHEN.search(text) is not None and not {*_keys(_WHEN.sub(" ", text))} <= _BESIDE_DAY
    return has_noun or bool(said.people and said.things) or "?" in text or has_day


def _is_delivery(piece: _Piece) -> bool:
    return _COMES.fullmatch(" ".join(_keys(_WHEN.sub(" ", piece.text)))) is not None


def _names_only(desk: _Desk, part: str) -> bool:
    """Only a thing, and nothing that is said about it."""
    said = matching.read(part, desk.people)
    if said.doings or said.done or not said.things:
        return False
    little = {*_keys(part)} & matching._LITTLE
    return little <= (matching._ARTICLES | matching._PREPOSITIONS | _set("neue neuen neuer alle hab habe haben"))


def _verbs(desk: _Desk, part: str) -> str:
    """What is said about the thing in this part, without the thing."""
    said = matching.read(part, desk.people)
    people = {key(m.typed) for m in said.people} - {*desk.other_keys}  # "Einladungen und Koffer macht Jonas"
    gone = {key(w) for w in said.things} | people | matching._ARTICLES
    return _without(part, gone)


def _is_letter(text: str) -> bool:
    return "\n" in text.strip() or len(text) > MOST_CHARS


def _is_for_others(desk: _Desk, text: str) -> bool:
    """A story, a reminder, a command: whoever knows it reads it, as before."""
    if _is_letter(text) or _keys(text)[:1] == ["vergiss"]:
        return True
    if not isinstance(brain.by_code(text, datetime.fromtimestamp(desk.now, TZ)), brain.NoReminder):
        return True
    if chat_plans.command(text, desk.names) is not None or state.command(text) is not None:
        return True
    if chat_forms.read(text, desk.me, desk.now) is not None:
        return True
    # "Milch ist alle" looks like a rhythm there
    return chat_facts.is_command(text) and _read(text, desk.now, desk.other_keys).form != "used"


def _once(desk: _Desk, results: list[tuple[_Piece, _Result | None]]) -> list[tuple[_Piece, _Result | None]]:
    """ "Schuhe und Handschuhe sind gekauft", and moss knows only the shoes: they are done, so it does not ask whether
    the gloves were them."""

    def about(piece: _Piece) -> set[tuple[str, int]]:
        return {(t.kind, t.number) for one in desk.look(piece, desk.open_things) for t in one.things}

    done = {
        thing
        for piece, one in results
        if one is not None and one.run is not None and one.ask is None
        for thing in about(piece)
    }

    def is_doubled(piece: _Piece, one: _Result | None) -> bool:
        return one is not None and one.run is None and one.ask is not None and set() < about(piece) <= done

    return [(piece, None if is_doubled(piece, one) else one) for piece, one in results]


def _sentence(desk: _Desk, text: str, *, only_now: bool = False) -> str | None:
    """The answer to a message that names something. `only_now`: only if everything in it can be done at once."""
    if _is_letter(text):
        return None
    results = _once(desk, [(piece, desk.result(piece)) for piece in _pieces(desk, text)])
    ours = [result for _, result in results if result is not None]
    if (
        not ours
        or _is_for_others(desk, text)
        or (only_now and any(one.run is None or one.ask is not None for one in ours))
    ):
        return None
    _note_about(desk, [piece for piece, _ in results])
    try:
        with memory._transaction(desk.conn):
            changed = [line for one in ours if one.run is not None for line in one.run()]
            told = [line for one in ours for line in one.lines]
            asked = [one for one in ours if one.ask is not None]
            again = [one.word for one in asked[1:]]
            # what moss did not read must not get lost, and must not look as if it were done too
            again += [p.text for p, one in results if one is None and _is_matter_of_its_own(desk, p)]
            lines = [*changed, *told, *([BACK_HINT] if changed else [])]
            is_asked = bool(asked) and asked[0].ask is not None
            if asked and asked[0].ask is not None:
                lines.append(asked[0].ask())
                chat_plans.end_talk(desk.me)
            if again:
                more = THEN_ONCE_MORE_TEXT if is_asked else ONCE_MORE_TEXT
                lines.append(more.format(pieces=", ".join(map(quote, again))))
            return chat_back.receipts(lines)
    except _Failed:
        return ENTRY_FAILED_TEXT


def _note_about(desk: _Desk, pieces: Sequence[_Piece]) -> None:
    state = chat_plans._state(desk.me)
    state.about = None
    kept = [piece for piece in pieces if not piece.is_lost]
    found = desk.look(kept[0], desk.open_things) if len(kept) == 1 else []
    if len(found) == 1 and found[0].hit.where != "title":
        parts = frozenset(" ".join(_keys(piece.text)) for piece in pieces if piece.is_lost)
        state.about = chat_plans.About(desk.now, frozenset((t.kind, t.number) for t in found[0].things), parts)


def _still_about(desk: _Desk, text: str, last: receipt.LastText | None) -> list[_Thing]:
    """What "mach ich morgen früh" is about: the thing of the sentence it was a part of, or of the one right before."""
    about = chat_plans._state(desk.me).about
    if about is None or not 0 <= desk.now - about.at <= chat_plans.TALK_SECONDS:
        return []
    if " ".join(_keys(text)) not in about.parts and last is not None and last.at > about.at:
        return []
    return [one for one in desk.open_things if (one.kind, one.number) in about.things]


def _is_matter_of_its_own(desk: _Desk, piece: _Piece) -> bool:
    return piece.is_lost or bool(matching.read(piece.rest, desk.people).things)


def _left_out(desk: _Desk, text: str, heard: Iterable[str | None]) -> list[str]:
    """The matters of a message that none of these parts, which Claude has copied from it, is about."""
    parts = [_keys(one) for one in heard if one]

    def is_heard(piece: _Piece) -> bool:
        said = _keys(piece.text)
        if any(_stands_in(one, said) for one in parts):
            return True
        # Claude may have copied the whole message as one part: that does not say it has read an appointment in it
        is_apart = piece.is_lost or _WHEN.search(piece.text) is not None or chat_dates.said(piece.text) is not None
        if is_apart and _stands_in(said, _keys(text)):
            return False
        return any({*said} <= {*one} for one in parts)  # "Kostüm sind fertig" of "Kostüm und Kuchen sind fertig"

    return [one.text for one in _pieces(desk, text) if _is_matter_of_its_own(desk, one) and not is_heard(one)]


def _stands_in(some: Sequence[str], words: Sequence[str]) -> bool:
    return f" {' '.join(some)} " in f" {' '.join(words)} "


_JOINTS: Final = re.compile(r"\s*(?:[,;]|(?<!\d)[.!]|\bund\b)(?:\s+und\b)?\s+", re.IGNORECASE)


def _with_appointment(desk: _Desk, text: str) -> str | None:
    """ "Turnen fällt am 4.2. aus und die Schuhe sind gekauft": one half is for `chat_dates`. There is only one question
    at a time, so if the other half asks one, the appointment has to be said once more."""
    typed = _one_form(text).strip()
    if _is_letter(typed) or "?" in typed:
        return None
    for cut in [*_JOINTS.finditer(typed)][:_MOST_PIECES]:
        halves = typed[: cut.start()], typed[cut.end() :]
        for appointment, rest in (halves, halves[::-1]):
            if chat_dates.said(appointment) is None:
                continue
            try:
                with memory._transaction(desk.conn):
                    done = _sentence(desk, rest)
                    if done is None or done == ENTRY_FAILED_TEXT:
                        raise _Failed
                    is_asked = bool(confirm.asked_at(desk.conn, desk.me, desk.now))
                    said = _appointment_said(desk, appointment, keeps=not is_asked)
            except _Failed:
                continue
            if is_asked:
                return below(done, THEN_ONCE_MORE_TEXT.format(pieces=quote(appointment)))
            if BACK_HINT in said:  # once is enough
                done = done.removesuffix(BACK_HINT).rstrip()
            if BACK_HINT in f"{done}{said}":  # one half has changed something
                said = said.replace(f" {chat_plans.NOTHING_CHANGED}", "")
            return below(done, said)
    return None


def _appointment_said(desk: _Desk, text: str, *, keeps: bool) -> str:
    """The answer of `chat_dates`. `keeps`: else nothing of it stays, and only its answer tells that it is one."""
    desk.conn.execute("SAVEPOINT appointment")
    said = None
    try:
        said = chat_dates.claim(desk.conn, desk.me, text, desk.now, None, None)
    finally:
        if not keeps or said is None:
            desk.conn.execute("ROLLBACK TO appointment")
        desk.conn.execute("RELEASE appointment")
    if said is None:
        raise _Failed
    return said


def _say(desk: _Desk, result: _Result | None) -> str | None:
    """Does and asks what this one result has."""
    if result is None:
        return None
    try:
        with memory._transaction(desk.conn):
            lines = [] if result.run is None else [*result.run(), BACK_HINT]
            lines += result.lines
            if result.ask is not None:
                lines.append(result.ask())
                chat_plans.end_talk(desk.me)
            return chat_back.receipts(lines)
    except _Failed:
        return ENTRY_FAILED_TEXT


# ---- a message that names nothing --------------------------------------------------------------------------------

type Bare = Literal["done", "ok", "later", "take", "give", "thanks"]
_BARE_DONE: Final = re.compile(
    r"(?:(?:ja|ok|schon|bereits|ist|is|das|hab|habe|haben|ich|wir|es|habs|alles|beides) )*"
    r"(?:erledigt|gemacht|fertig|geschafft|abgehakt)(?: ich| wir)?"
    r"|(?:das )?(?:hab|habe) ich (?:schon|bereits)|(?:das )?haben wir schon"
)
_BARE_THANKS: Final = re.compile(
    r"(?:(?:ok|okay|super|gut|ja|alles klar|prima|perfekt|lieben|vielen|tausend|toll) )*"
    r"(?:danke|dank)(?: (?:dir|schoen|sehr|moss|auch|lieb))*|alles klar(?: moss)?"
    r"|(?:ok |ja )?mach ich (?:gleich|sofort)"
)
_BARE_TAKE: Final = re.compile(
    r"(?:ok |ja )?(?:das |die )?(?:mache?|uebernehme?) ich(?: das)?|ich (?:mache?|uebernehme?) das"
)
_AROUND_LATER: Final = _set(
    "das mach mache ich erst dann erledige erledig schaff schaffe es s lieber ok ja doch heute nicht mehr"
)
_AROUND_GIVE: Final = _set(
    """kann kannst du das es geben machen uebernehmen uebernimmt macht soll schaff schaffe ich nicht bitte ja den die
    heute"""
)


@dataclass(frozen=True, repr=False)
class _Short:
    """`is_day_only`: "morgen" and nothing else. `has_thanked`: with "danke". `is_command`: `fertig`, which also ends
    the answers to a plan."""

    kind: Bare
    when: _When | None = None
    is_all: bool = False
    is_day_only: bool = False
    has_thanked: bool = False
    is_command: bool = False


def _short(desk: _Desk, text: str) -> _Short | None:
    if confirm._LOOKS.sub("", text).strip() == "👍":
        return _Short("ok")
    said = " ".join(_keys(_one_form(text)))
    words = {*said.split()}
    if said in ("ok", "okay"):
        return _Short("ok")
    if "?" not in text:
        if _BARE_THANKS.fullmatch(said):
            return _Short("thanks", has_thanked=bool(words & {"danke", "dank"}))
        if _BARE_DONE.fullmatch(said):
            return _Short("done", is_all=bool(words & {"alles", "beides"}), is_command=said == "fertig")
        if _BARE_TAKE.fullmatch(said):
            return _Short("take")
        found = _WHEN.search(text)
        rest = {*_keys(text if found is None else _WHEN.sub(" ", text, count=1))}
        if found is not None and rest <= _AROUND_LATER and "nicht" not in rest:
            return _Short("later", _when(found, desk.now), is_day_only=not rest)
        if _NOT_TODAY.fullmatch(said) and words <= _AROUND_LATER:
            return _Short("later", _When(desk.today + timedelta(days=1), None, False, True))
    if words & {*desk.other_keys} and words - {*desk.other_keys} <= _AROUND_GIVE and desk.other is not None:
        return _Short("give")
    return None


_BARE_HAVE: Final = re.compile(r"(?:(?:ja|ok|okay) )?(?:das )?(?:hab|habe|haben) (?:ich|wir)")


def _is_bare_have(text: str) -> bool:
    return "?" not in text and _BARE_HAVE.fullmatch(" ".join(_keys(_one_form(text)))) is not None


def _have(desk: _Desk, text: str) -> _Short | None:
    """ "hab ich", "haben wir": done, but only right after one reminder. After anything else it can mean much."""
    if not _is_bare_have(text):
        return None
    last = receipt.last_text(desk.conn, desk.me, desk.now)
    if last is None or not last.is_alarm:
        return None
    if [one.number for one in _came_with(desk, last)] != [last.number]:
        return None  # settled already, or two of them came at once
    return _Short("done")


def _came_with(desk: _Desk, last: receipt.LastText) -> list[_Thing]:
    """The reminder of the last message and those that arrived together with it."""
    numbers = receipt.came_with(desk.conn, desk.me, last.number, desk.now)
    return [one for one in _waiting(desk, last) if one.kind == "alarm" and one.number in numbers]


_NAMES: Final = {"daily": "step", "weekly": "step", "followup": "step", "rhythm": "rhythm"}


def _which_have(desk: _Desk) -> str:
    """ "hab ich" that `_have` has left: moss asks about what its last message has named, and guesses nothing else."""
    last = receipt.last_text(desk.conn, desk.me, desk.now)
    if last is not None and last.is_alarm:
        named = _came_with(desk, last)
    else:
        named = [one for one in _waiting(desk, last) if last is not None and one.kind == _NAMES.get(last.kind)]
    asked = _say(desk, _of(desk, _Piece("", "", "done"), named)) if named else None
    return asked or NOT_SURE_TEXT


def _waiting(desk: _Desk, last: receipt.LastText | None) -> list[_Thing]:
    """What waits for an answer: sent reminders, the steps of today's follow-up and the rhythms announced today. After a
    briefing also the steps that stood in it as due."""
    clock = datetime.fromtimestamp(desk.now, TZ).time()
    open_now = {(one.kind, one.number): one for one in desk.open_things}
    found = [open_now.get(("alarm", number)) for number, _ in receipt.waiting(desk.conn, desk.me, desk.now)]
    due: list[Item] = [i for i in agenda.singles(desk.conn, desk.me, desk.today) if i.at is not None and i.at <= clock]
    found += [open_now.get(("step" if item.kind == "step" else "rhythm", item.number)) for item in due]
    if last is not None and last.kind in ("daily", "weekly"):
        found += [
            one
            for one in desk.open_things
            if one.kind == "step" and one.day <= desk.today and one.owner in (None, desk.me) and not one.is_waiting
        ]
    return list(dict.fromkeys(one for one in found if one is not None))


def _of(desk: _Desk, piece: _Piece, things: Sequence[_Thing]) -> _Result | None:
    """The question which of them is meant."""
    return desk._ask_one(piece, things, False) if len(things) == 1 else desk._several(piece, things)


def _answer_short(desk: _Desk, short: _Short, last: receipt.LastText | None, *, is_free: bool = False) -> str | None:
    """What a message without a thing means, by the last text of moss (3.6). None: not ours. `is_free`: the file that
    has asked something has left it."""
    kind = None if last is None else last.kind
    if kind in ("time", "plan", "facts") and not is_free:
        return None
    if kind in ("question", "choice"):  # a question that nobody answered must not end with a friendly word
        return None
    if short.kind == "thanks" and last is None:
        return None  # after a restart it may have been a question
    if short.kind == "thanks":
        return "Gern." if short.has_thanked else "Alles klar."
    if short.is_command and kind not in ("reminder", "nudge", "rhythm", "followup"):
        return None
    if short.is_day_only and kind not in ("reminder", "nudge", "followup", "daily"):
        return None
    if short.kind == "take":
        return _taken(desk, receipt.last_text(desk.conn, desk.me, desk.now, unasked=True))
    waiting = _waiting(desk, last)
    at, number = _again.get(desk.me, (0, 0))
    if last is not None and last.is_alarm:
        number = last.number or 0
    elif last is None or last.at != at:
        number = 0
    alarm = next((w for w in waiting if w.kind == "alarm" and w.number == number), None)
    if short.kind == "ok" and alarm is None:
        return OK_TEXT
    form: Form = "later" if short.kind == "later" else "give" if short.kind == "give" else "done"
    if form == "later" and (short.when is None or short.when.day is None):
        return None
    piece = _Piece("", "", form, when=short.when)
    if alarm is not None and not short.is_all:
        return _say(desk, _of(desk, piece, [alarm])) if form == "give" else _settled(desk, piece, alarm)
    if form != "done":
        waiting = [one for one in waiting if one.kind != "rhythm"]
    if not waiting:
        return chat_plans.nothing_waits(desk.conn, desk.me, desk.now) if form == "done" else None
    if len(waiting) == 1 and form != "give" and last is not None and kind in ("rhythm", "followup"):
        if last.number == waiting[0].number:
            return _settled(desk, piece, waiting[0])
    return _say(desk, _of(desk, piece, waiting))


def _settled(desk: _Desk, piece: _Piece, thing: _Thing) -> str | None:
    """This very thing, and a step or a stock with the same name."""
    form = piece.form or "done"
    same = [
        one
        for one in desk.open_things
        if form == "done" and thing.kind == "alarm" and one.kind in ("step", "stock")
        if matching.is_same_thing(one.text, thing.text, desk.people)
    ]
    acts = []
    for one in (thing, *(same if len(same) == 1 else ())):
        act = desk._act(form, one, piece)
        if one.kind == "stock":
            own = matching._own(matching.Candidate(thing.text), ()).doings
            is_order = bool(own) and own[-1].verb in ("bestellen", "nachbestellen")
            act = _Act(Option("stock", entry_id=one.number, state=1 if is_order else 2), True)
        if act is not None and act.option is not None and act.is_bold:
            acts.append((one, act.option))
    if not acts:
        return LATER_FAILED_TEXT if form == "later" else ENTRY_FAILED_TEXT
    named = replace(piece, rest=thing.text)
    return _say(desk, _Result(piece.text, run=lambda: desk._carry(named, acts)))


def _taken(desk: _Desk, last: receipt.LastText | None) -> str | None:
    """ "das mach ich": a free step of the text above."""
    if last is None:
        return None
    if last.kind not in ("followup", "daily", "weekly"):
        return "Alles klar." if last.is_alarm else None
    end = desk.today + timedelta(days=agenda.UNOWNED_DAYS if last.kind == "weekly" else 0)
    free = [one for one in desk.open_things if one.kind == "step" and one.is_open and one.day <= end]
    piece = _Piece("", "", "take")
    if not free:
        return "Alles klar."
    return _settled(desk, piece, free[0]) if len(free) == 1 else _say(desk, desk._several(piece, free))


# ---- the fixed sentences -----------------------------------------------------------------------------------------

_OPEN_AGAIN: Final = re.compile(
    r"(?:nein[, ]+)?(?:schritt |nummer |nr\.? )?#?(?P<n>[1-9]\d{0,8}) ist "
    r"(?:(?:doch |leider |immer )*(?:noch|wieder) (?:gar )?(?:offen|nicht erledigt|nicht fertig)"
    r"|(?:doch |gar )*(?:nicht erledigt|nicht fertig|offen))[ .!]*",
    re.IGNORECASE,
)


def _open_again(desk: _Desk, text: str) -> str | None:
    m = _OPEN_AGAIN.fullmatch(_one_form(text).strip())
    if m is None:
        return _not_yet(desk, text)
    return _reopened(desk, int(m["n"]))


def _not_yet(desk: _Desk, text: str) -> str | None:
    """ "Anmeldung ist noch nicht abgegeben" of something that was reported as done, by whoever."""
    if not {"noch", "nicht"} <= {*_keys(text)} or _is_letter(text) or _is_for_others(desk, text):
        return None
    piece = _read(text, desk.now, desk.other_keys)
    if piece.no != "denial" or piece.form not in _REPORTS or desk.look(piece, desk.open_things):
        return None
    found = [one for one in desk.look(piece, desk.done_things) if one.is_clean and one.hit.where != "title"]
    if len(found) != 1 or desk.is_odd(replace(piece, rest=_without(piece.rest, _set("noch nicht")))):
        return None
    thing = found[0].things[0]
    if thing.kind == "step":
        return _reopened(desk, thing.number)
    return _say(desk, desk._ask_to_remind(piece, thing.text, None, about=thing)) if thing.kind == "alarm" else None


def _reopened(desk: _Desk, number: int) -> str:
    found = memory.find_step(desk.conn, desk.me, number)
    if found is None:
        return f"Unter {number} finde ich keinen Schritt."
    name = chat_back.thing(number, found[2].text)
    if found[2].status == "open":
        return f"{name} ist noch offen."
    with memory._transaction(desk.conn):
        if keep.reopen(desk.conn, desk.me, number, desk.now).outcome == "refused":
            return f"{name} kann ich nicht wieder öffnen, der Tag ist vorbei."
        keep.reports_told(desk.conn, desk.me, (number,))  # whoever opens it knows
        keep.report(desk.conn, desk.me, number, "reopened", desk.now)
    return f"{name} ist wieder offen."


def _remind_other(desk: _Desk, text: str) -> str | None:
    """ "erinnere Jonas morgen um 15 Uhr ans Abholen": read as one for oneself, and stored for the other after a yes."""
    if not desk.other_keys or desk.other is None:
        return None
    who = desk.other_name
    begins = rf"\s*(?:bitte\s+)?erinner[et]?\s+{re.escape(who)}\b(.*)"
    m = re.fullmatch(begins, _one_form(text), re.IGNORECASE | re.DOTALL)
    if m is None:
        return None
    said = "Erinnere mich" + re.sub(r"\bans\b", "an", m[1], flags=re.IGNORECASE)
    read = brain.by_code(said, datetime.fromtimestamp(desk.now, TZ))
    if not isinstance(read, brain.Offer):
        return f"Wann soll ich {who} woran erinnern? Zum Beispiel: Erinnere {who} morgen um 15 Uhr an …"
    confirm.offer(desk.conn, desk.me, read.proposal, desk.now, desk.other)
    chat_plans.end_talk(desk.me)
    at = read.proposal.at.astimezone(TZ)
    return (
        f"Soll ich {who} am {day_words(at.date(), desk.today)} um {at:%H:%M} Uhr an {quote(read.proposal.text)} "
        f"erinnern? {who} sieht dann, dass es von dir kommt."
    )


# ---- the hooks ---------------------------------------------------------------------------------------------------


def crossed(
    conn: sqlite3.Connection, member_id: int, text: str, now: int, knew: Knew, quote_of: str | None
) -> str | None:
    """For every message that comes over Signal, before anything else. A text is the whole answer to it.

    A sentence that names its thing counts, whatever else was sent. One that names none and has crossed something new is
    always asked, and one that quotes a text of moss means that text.
    """
    if not memory.lists_intact(conn):
        return None
    desk = _Desk(conn, member_id, now)
    asked = [*confirm.asked_at(conn, member_id, now), *chat_facts.asked_at(conn, member_id, now)]
    short = _short(desk, text)
    if short is None:
        if all(map(knew.text, asked)):
            return None  # it has crossed no question
        said = _sentence(desk, text, only_now=True)
        return None if said is None else below(said, STILL_ASKED_TEXT)
    if short.kind == "thanks":
        return None
    if quote_of is not None and (said := _quoted(desk, short, quote_of, knew)) is not None:
        return below(said, STILL_ASKED_TEXT) if asked else said
    if short.kind == "ok":
        _note_again(desk, knew)
    if asked or short.kind in ("ok", "take") or chat_plans.takes_ok(member_id, now, knew.text):
        return None
    _note_again(desk, knew)
    known, newest = (receipt.last_text(conn, member_id, now, one) for one in (knew, None))
    if known == newest or newest is None or not newest.is_unasked:
        return None
    if state.command(text) == "done" and (
        receipt.meant(conn, member_id, now, knew) is not None or receipt.repeated(conn, member_id, now, knew)
    ):
        return None  # the core knows which reminder that is
    form: Form = "later" if short.kind == "later" else "give" if short.kind == "give" else "done"
    waiting = [one for one in _waiting(desk, newest) if form == "done" or one.kind != "rhythm"]
    said = _say(desk, _of(desk, _Piece("", "", form, when=short.when), waiting)) if waiting else None
    return None if said is None else below(CROSSED_BARE_TEXT, said)


_again: dict[int, tuple[int, int]] = {}  # who -> when, and the reminder of "Meinst du die, antworte noch einmal."


def _note_again(desk: _Desk, knew: Knew) -> None:
    """The core is about to ask for the same answer once more. The next one then means that reminder."""
    found = receipt.meant(desk.conn, desk.me, desk.now, knew)
    if found is None or found.reminder_id is not None:
        return
    numbers = [number for number, text in receipt.waiting(desk.conn, desk.me, desk.now) if text == found.newest]
    if found.unclear_id is not None or numbers:
        _again[desk.me] = (desk.now, found.unclear_id or numbers[-1])


_BEFORE_IT: Final = re.compile(r"(?<![\d.:])(\d{1,9}) „")  # as moss wrote until W12: such a message can still be quoted
_BEHIND_IT: Final = re.compile(r"\((\d{1,9})\)")
_QUOTED_THERE: Final = re.compile("„[^“]*(?:“|$)")  # also a title in which a cut quote ends
_IN_A_SENTENCE: Final = re.compile(r"“ \((\d{1,9})\)")


def _numbers_in(quote_of: str, kind: Bare) -> set[int]:
    """The numbers of moss in a text of its own that a parent has quoted. Whatever stands in quotation marks there is of
    somebody else, and it has them as soon as it has such a number itself (`chat_plans.sounds_like_moss`). An "ok" below
    a list, also one with a single line, says that it was read: it counts only for a thing moss has spoken of."""
    before = {int(n) for n in _BEFORE_IT.findall(quote_of)}
    if kind == "ok":
        return before | {int(n) for n in _IN_A_SENTENCE.findall("" if "\n\n" in quote_of else quote_of)}
    return before | {int(n) for n in _BEHIND_IT.findall(_QUOTED_THERE.sub("", quote_of))}


# One line of moss, alone or with the two commands of `briefing.followup_text` below it. Of anything longer Signal may
# have kept only the first part, and then there was more than the one step that can still be read.
_WHOLE: Final = re.compile(r"[^\n]*[^\n…](?:\nSchreib: erledigt \d+\. Oder: verschiebe \d+ auf [A-Z][a-z]+)?")


def _quoted(desk: _Desk, short: _Short, quote_of: str, knew: Knew) -> str | None:
    """The thing in the text that was quoted, and nothing else."""
    if short.kind not in ("done", "ok", "later"):
        return None
    form: Form = "later" if short.kind == "later" else "done"
    piece = _Piece("", "", form, when=short.when)
    number = receipt.quoted(desk.conn, desk.me, desk.now, quote_of, knew)
    if isinstance(number, int):
        found = [one for one in desk.open_things if (one.kind, one.number) == ("alarm", number)]
    elif number is not None:
        return None
    else:
        steps = _numbers_in(quote_of, short.kind)
        found = [one for one in desk.open_things if one.kind == "step" and one.number in steps]
        if not steps and form == "done":
            found = [one for one in desk.open_things if one.kind == "rhythm" and quote(one.text) in quote_of]
    if not found:
        return None
    if len(found) > 1 or (found[0].kind == "step" and not _WHOLE.fullmatch(quote_of.strip())):
        return _say(desk, _of(desk, piece, found))
    return _settled(desk, piece, found[0])


# After "Ist … erledigt?", besides the plain yes and no and `_BARE_DONE`.
_IT_IS: Final = re.compile(r"(?:ja )?(?:das )?(?:hab|habe|haben) (?:ich|wir)(?: schon)?|ja (?:schon|(?:das )?ist es)")
_IT_IS_NOT: Final = re.compile(
    r"(?:(?:nein|nee|ne|noe) )?(?:(?:ist|is|es|das|hab|habe|haben|ich|wir|leider) )*"
    r"(?:(?:noch )?nicht|noch offen)(?: (?:erledigt|fertig|gemacht|geschafft))?"
)


def rang_since(conn: sqlite3.Connection, member_id: int, now: int, knew: Knew | None) -> int | None:
    """The reminder that moss has sent after its question. A bare "erledigt" means that one."""
    last = receipt.last_text(conn, member_id, now, knew, unasked=True)
    asked = confirm.asked_at(conn, member_id, now)
    return last.number if last is not None and last.is_alarm and asked and last.at > max(asked) else None


def _is_it_done(text: str) -> bool | None:
    said = " ".join(_keys(text))
    if "?" in text:
        return None
    if _BARE_DONE.fullmatch(said) or _IT_IS.fullmatch(said):
        return True
    return False if _IT_IS_NOT.fullmatch(said) else None


def answer(
    conn: sqlite3.Connection,
    member_id: int,
    text: str,
    now: int,
    options: Sequence[Option],
    size: int,
    knew: Knew | None = None,
) -> str | None:
    """Only while a choice waits, before `chat_choice` reads its numbers. None: that one reads the message."""
    if not memory.lists_intact(conn):
        return None
    desk = _Desk(conn, member_id, now)
    places = chat_choice.places(text, options, size)
    said = confirm.read_answer(text)
    if places is None and said is not None and size == 1:
        if said.yes and not said.is_plain and options[0].action == "forget":
            return None
        given = next(
            (one for one in desk.open_things if ("alarm", options[0].reminder_id) == (one.kind, one.number)), None
        )
        if said.yes and not said.is_plain and options[0].action == "give" and given and desk._may_be_for_them(given):
            return f"{desk._reads_it_then()} {ONLY_YES_TEXT}" if confirm.choice(conn, member_id, now) else None
        places = (1,) if said.yes else ()
    if places is None and said is None and size == 1 and options[0].action in ("done", "did"):
        is_it = None if rang_since(conn, member_id, now, knew) is not None else _is_it_done(text)
        if is_it is False:
            return chat_choice.chosen_text(conn, member_id, confirm.choose(conn, member_id, (), now), now)
        places = (1,) if is_it else None
    if places is None:
        places = _by_words(desk, text, options, size)
    if places is None:
        return None
    if not places:
        if size == 1 and (options[0].action, options[0].state) == ("stock", 1):
            confirm.choose(conn, member_id, (), now)
            return "Gut, es bleibt im Briefing, bis es bestellt ist."
        return None
    before = {one.number: one for one in desk.open_things if one.kind == "step"}
    is_told = False

    def report(chosen: Sequence[keep.Chosen]) -> None:
        nonlocal is_told
        for one in chosen:
            step = before.get(one.option.step_id or 0)
            if one.outcome != "done" or step is None:
                continue
            theirs = step.owner is not None and step.owner == desk.other
            what = _TOLD.get(one.option.action)
            if what is not None and (theirs or one.option.action == "give"):
                is_told |= keep.report(conn, member_id, step.number, what, now)

    answered = confirm.choose(conn, member_id, places, now, report)
    lines = chat_choice.chosen_lines(conn, member_id, answered, now)
    stocks = {one.option.entry_id for one in answered.chosen if one.outcome == "done" and one.option.state in (1, 2)}
    for alarm in [one for one in desk.open_things if one.kind == "alarm"] if stocks else []:
        for stock in desk.open_things:
            if stock.kind == "stock" and stock.number in stocks:
                if matching.is_same_thing(stock.text, alarm.text, desk.people):
                    if receipt.settle(conn, member_id, "done", now, only=alarm.number).outcome == "done":
                        lines.insert(1, f"Danke, {alarm.name} ist erledigt.")
    done = {one.option.step_id for one in answered.chosen if (one.outcome, one.option.action) == ("done", "done")}
    for alarm in [one for one in desk.open_things if one.kind == "alarm"] if done else []:
        if any(matching.is_same_thing(before[n].text, alarm.text, desk.people) for n in done if n in before):
            settled = receipt.settle(conn, member_id, "done", now, only=alarm.number)
            if settled.outcome == "done" and not alarm.is_sent:
                lines.insert(1, desk._falls_away(alarm))
    if is_told:
        lines.insert(max(len(lines) - 1, 1), desk._reads())
    return chat_back.receipts(lines)


def picks(conn: sqlite3.Connection, member_id: int, text: str, now: int, options: Sequence[Option], size: int) -> bool:
    """Does the message pick one of the things of a choice in its words? Changes nothing."""
    return memory.lists_intact(conn) and _by_words(_Desk(conn, member_id, now), text, options, size) is not None


def _by_words(desk: _Desk, text: str, options: Sequence[Option], size: int) -> tuple[int, ...] | None:
    """ "der fürs Buffet", "den backen". Not a new report about something else, and no yes to striking anything."""
    piece = _read(text, desk.now, desk.other_keys)
    if size == 1 or piece.no not in (None, "intent") or _is_for_others(desk, text):
        return None
    if piece.form is not None and any(one.action not in ("done", "did", "stock", "wait") for one in options):
        return None
    texts = [_text_of(desk, one) for one in options]
    if len({*texts}) < len(texts):
        return None
    said = matching.read(piece.rest, desk.people)
    hits = matching.pick(matching.look(said, [matching.Candidate(one) for one in texts]))
    if len(hits) != 1 or hits[0].left or hits[0].left_people:
        return None
    named = _Thing("step", 0, texts[hits[0].place], desk.today)
    return (options[hits[0].place].place,) if desk.says_done(piece, (named,)) else None


def _text_of(desk: _Desk, option: Option) -> str:
    if option.step_id is not None:
        found = memory.find_step(desk.conn, desk.me, option.step_id)
        return "" if found is None else found[2].text
    if option.reminder_id is not None:
        mine = memory.own_reminders(desk.conn, desk.me)
        return next((one.text for one in mine if one.id == option.reminder_id), "")
    entry = memory.entry(desk.conn, desk.me, option.entry_id or 0)
    return "" if entry is None else memory.label(entry.content)


def while_asked(conn: sqlite3.Connection, member_id: int, text: str, now: int, knew: Knew | None) -> str | None:
    """Only while a yes or no is asked, before `confirm.answer` reads the message. "hab ich schon" is like
    "erledigt": it answers nothing, and the question stays."""
    if state.command(text) is not None or confirm.read_answer(text) is not None or not memory.lists_intact(conn):
        return None
    if confirm.asks_about_a_word(conn, member_id):
        return None
    desk = _Desk(conn, member_id, now)
    if (short := _short(desk, text)) is None:
        return _beside_the_question(desk, text)
    return chat_choice.asked_above_text(conn, member_id, now) if short.kind == "done" else None


def _beside_the_question(desk: _Desk, text: str) -> str | None:
    """ "Oma anrufen erledigt" while moss waits for a yes to something else: done, and the question stays."""
    if (ticked := _one_tick(desk, text)) is None:
        return None
    result, found = ticked
    offered, question = confirm._open(desk.conn, desk.me)
    if offered is not None and matching.look(matching.read(text, desk.people), [matching.Candidate(offered[0])]):
        return None
    if question is not None:
        if question.options or (question.gathered is not None and question.gathered.kind in ("thoughts", "later")):
            return None  # these are only for the next message, or about many things
        asked = {("step", question.step_id), ("alarm", question.reminder_id)}
        if any((one.kind, one.number) in asked for one in found.things):
            return None
    said = _say(desk, result)
    return None if said is None else below(said, STILL_ASKED_TEXT)


def _one_tick(desk: _Desk, text: str) -> tuple[_Result, _Found] | None:
    """A sentence that ticks exactly one thing, and nothing is left to ask."""
    if _is_letter(text) or _is_for_others(desk, text):
        return None
    pieces = _pieces(desk, text)
    if len(pieces) != 1 or pieces[0].form not in (*_REPORTS, None) or pieces[0].no is not None:
        return None
    result = desk.result(pieces[0])
    found = desk.look(pieces[0], desk.open_things)
    if result is None or result.run is None or result.ask is not None or len(found) != 1:
        return None
    return result, found[0]


def claim(
    conn: sqlite3.Connection,
    member_id: int,
    text: str,
    now: int,
    engine: brain.Engine | None,
    send_now: Callable[[str], object] | None,
) -> str | None:
    """The last one of `more.first`, before `chat_plans.claim`. With a damaged memory the rest of moss goes on."""
    if not memory.lists_intact(conn):
        return None
    desk = _Desk(conn, member_id, now)
    if (said := _open_again(desk, text) or _remind_other(desk, text)) is not None:
        return said
    in_talk = chat_plans.in_talk(member_id, now)
    if (short := _short(desk, text) or _have(desk, text)) is not None:
        if in_talk or chat_plans.takes_ok(member_id, now, lambda at: True) or chat_facts.asked_at(conn, member_id, now):
            return None
        last = receipt.last_text(conn, member_id, now)
        is_early = datetime.fromtimestamp(now, TZ).hour < 11
        if key(text.strip(" .!")) == "morgen" and is_early and (last is None or last.kind != "time"):
            return "Guten Morgen!"
        if short.kind in ("later", "give") and (things := _still_about(desk, text, last)):
            form: Form = "later" if short.kind == "later" else "give"
            piece = _Piece(text, things[0].text, form, when=short.when, is_loose=True)
            return _say(desk, _of(desk, piece, things[:1]))
        return _answer_short(desk, short, last)
    if in_talk:
        return _in_talk(desk, text)
    return _with_appointment(desk, text) or _sentence(desk, text)


def _in_talk(desk: _Desk, text: str) -> str | None:
    """While moss waits for answers to a plan, a sentence is one, unless it ticks exactly one open step."""
    ticked, shown = _one_tick(desk, text), chat_plans._state(desk.me).shown
    if ticked is None or shown is None or ticked[1].things[0].kind != "step":
        return None
    result = ticked[0]
    plan = memory.entry(desk.conn, desk.me, shown.number)
    said = _say(desk, result)
    if plan is None or said is None:
        return said
    title = quote(memory.label(plan.content))
    return below(said, f"War das eine Antwort zu {title}, schreib: antwort {plan.id}: {text.strip()}")


def before_receipt(conn: sqlite3.Connection, member_id: int, text: str, now: int, knew: Knew | None) -> str | None:
    """After `chat_plans.claim`, before a bare `erledigt` settles the reminder asked last. Not after a dropped offer."""
    if state.command(text) != "done" or not memory.lists_intact(conn) or chat_facts.asked_at(conn, member_id, now):
        return None
    desk = _Desk(conn, member_id, now)
    try:
        short = _short(desk, text)
        if short is None:
            return None
        desk.open_things  # noqa: B018 - read here, and only once
    except memory.EntryError, TypeError, ValueError:  # a damaged entry: a reminder is settled as ever
        return None
    return _answer_short(desk, short, receipt.last_text(conn, member_id, now, knew), is_free=True)


_BY_INTENT: Final[dict[str, Form]] = {
    "erledigt": "done",
    "streichen": "drop",
    "übergeben": "give",
    "verschieben": "later",
}


def handle(
    conn: sqlite3.Connection, member_id: int, text: str, now: int, engine: brain.Engine | None, wish: brain.Wish
) -> str | None:
    """Before `chat_plans.handle`, for `erledigt`, `streichen`, `übergeben` and `verschieben`. What Claude has
    understood is never done without a yes."""
    form = _BY_INTENT.get(wish.intent)
    if form is None or wish.text is None:
        return None
    desk = _Desk(conn, member_id, now)
    if form == "give" and not {*_keys(text)} & {*desk.other_keys}:
        return None
    found = _WHEN.search(wish.when or (_in_full(text) if form == "give" else ""))
    piece = _Piece(text, wish.text, form, when=None if found is None else _when(found, now), is_loose=True)
    if form == "later" and (piece.when is None or piece.when.day is None):
        return None
    hits = [one for one in desk.look(piece, desk.open_things) if one.hit.where != "title" and not one.hit.left]
    if form == "done":
        hits = desk.for_this(_read(text, now, desk.other_keys).form, hits)
    result = _of(desk, piece, [one.things[0] for one in hits]) if hits else None
    return None if result is None else _with_the_rest(desk, result, _left_out(desk, text, (wish.text, wish.when)))


def unclear(
    conn: sqlite3.Connection,
    member_id: int,
    text: str,
    now: int,
    engine: brain.Engine | None,
    understood: brain.Understanding,
) -> str | Unfound | None:
    """After the run "verstehen": for one of the four intents that `handle` left alone, and for what nobody
    understood. Claude gets the message once more, beside what is open for this parent, and says what it is about.

    `Unfound` if Claude has answered and it is about nothing of that: then nobody searches by the words any more. None
    if no second look was possible: then the parent gets the same answer as without it. Nothing changes without a yes.
    """
    if _is_bare_have(text) and memory.lists_intact(conn):
        return _which_have(_Desk(conn, member_id, now))
    looked = None if engine is None else look_again(conn, member_id, text, now, engine, understood)
    if looked is None:
        return None
    found, things = looked
    desk = _Desk(conn, member_id, int(found.now.timestamp()))
    parts = [(part, [things[place] for place in part.places]) for part in found.parts]
    parts = [
        (replace(part, art="neu"), ()) if _is_new(desk, part, some) or _is_told(desk, part) else (part, some)
        for part, some in parts
    ]
    said = _asked_about(desk, text, parts)
    if said is not None:
        return said
    new = tuple(part.text for part, _ in parts if part.art == "neu" and part.text)
    is_small_talk = all(part.art == "nichts" for part, _ in parts)
    left_out = _left_out(desk, text, [said for part, _ in parts for said in (part.text, part.when)])
    left = [*(part.text for part, _ in parts if part.art != "nichts" and part.text), *left_out]
    idle = tuple(part.text for part, _ in parts if part.art == "nichts" and part.text)
    return Unfound(_about(desk, text, understood.intent), new, is_small_talk, tuple(left), idle)


def without_a_look(conn: sqlite3.Connection, member_id: int, text: str, now: int) -> Unfound | None:
    """Claude takes it for something done, and nothing at all is open that it could be about: then there is no second
    look."""
    desk = _Desk(conn, member_id, now)
    is_empty = memory.lists_intact(conn) and not desk.open_things
    return Unfound(_about(desk, text, "erledigt"), ()) if is_empty else None


@dataclass(frozen=True, repr=False)
class Unfound:
    """Claude has answered, and nothing stored is meant. `about`: a report, a change, or neither. `new`: what Claude
    takes for new, in the parent's own words; empty if Claude does not know. `left`: all that nobody has dealt with,
    also what Claude did not understand or has left out. `idle`: what Claude takes for small talk."""

    about: Literal["report", "change", "other"]
    new: tuple[str, ...]
    is_small_talk: bool = False
    left: tuple[str, ...] = ()
    idle: tuple[str, ...] = ()


def _about(desk: _Desk, text: str, intent: str | None) -> Literal["report", "change", "other"]:
    piece = _read(text, desk.now, desk.other_keys)
    is_said = piece.no is None and piece.form in _REPORTS and bool(matching.read(piece.rest, desk.people).things)
    is_said = is_said and (_is_done(text) or bool({*_keys(text)} & _set("ist sind hab habe haben hat")))
    if "?" in text or {*_keys(text)} & _DENIALS:
        is_report = False
    else:
        is_report = intent == "erledigt" or (intent == "unklar" and is_said)
    return "report" if is_report else "change" if intent in _BY_INTENT and intent != "erledigt" else "other"


def of_a_report(conn: sqlite3.Connection, member_id: int, text: str, now: int, *, is_new: bool) -> str:
    """The honest answer to something done that moss does not know. A thought of the writer that it clearly ends may go
    after a yes. The thoughts are compared here and nowhere else, and only the own ones."""
    desk = _Desk(conn, member_id, now)
    pieces = [piece for piece in _pieces(desk, text) if not piece.is_lost]
    mine = [one for one in keep.thoughts(conn, member_id) if one.is_own and not one.is_report]
    found, ended = {}, set[int]()
    for piece in pieces:
        said = matching.read(piece.rest, desk.people)
        for hit in matching.pick(matching.look(said, [matching.Candidate(one.text) for one in mine])):
            others = len(said.things) - len(hit._literal)  # "aufgebaut" of "Regal aufbauen" may be one
            if hit.where == "text" and not hit.left and not hit.left_people and others <= hit.told:
                found[mine[hit.place].number] = mine[hit.place]
                if _ends(said, hit, mine[hit.place].text, desk.people):
                    ended.add(mine[hit.place].number)
    if len(found) == 1 and ended:
        [one] = found.values()
        gone = memory.Gone("thought", one.number, one.state, one.month)
        if confirm.gather(conn, member_id, memory.Gathered("forget", gone), now):
            chat_plans.end_talk(member_id)
            return f"Ist damit dein Gedanke {numbered(quote(one.text), one.number)} erledigt? {GONE_TEXT}"
    if len(found) == 1:
        [one] = found.values()
        name = numbered(quote(one.text), one.number)
        return f"Dazu passt dein Gedanke {name}. Ist er erledigt, schreib: Vergiss {one.number}"
    if found:
        numbers = " und ".join(numbered(quote(one.text), number) for number, one in found.items())
        return f"Dazu passen deine Gedanken {numbers}. Ist einer davon erledigt, schreib Vergiss und seine Nummer."
    hits = [one.hit for piece in pieces for one in desk.for_this(piece.form, desk.look(piece, desk.open_things))]
    # it would be untrue: something stands there that may be meant, and Claude may not have seen it
    is_doubtful = any((not one.left and not one.left_people) or not is_new for one in hits)
    return NOT_SURE_TEXT if is_doubtful else NOTHING_TEXT


GONE_TEXT: Final = "Dann vergesse ich ihn, zurück geht das nicht."


def _ends(said: matching.Said, hit: matching.Hit, thought: str, people: Sequence[tuple[str, ...]]) -> bool:
    """Does the report say what the thought wants, and all of it? "Sofa ist geliefert" does not end "Sofa verkaufen",
    and "Milch ist gekauft" not "Milch und Brot"."""
    verb = None if hit.doing is None else key(hit.doing.typed)
    things = [word for word in matching.read(thought, people).things if key(word) != verb]
    return len(things) == len(hit._literal) and (said.done or verb is None or hit.fit in ("same", "alike"))


_CLOCK: Final = re.compile(
    r"\d{1,2}[:.]\d\d\b|\d{1,2}\s*(?:uhr|h)\b|\b(?:um|ab|gegen|bis) \d{1,2}(?![\d.])|\b(?:halb|viertel|dreiviertel)\b",
    re.IGNORECASE,
)


def _is_new(desk: _Desk, part: brain.Part, things: Sequence[_Thing]) -> bool:
    """ "ok ich nehm ben ab halb 11" is not about the step that moss has named last: it has a time and a person or a
    thing of its own, and no word of that step. "ok, mach ich um 5" names nothing, so it is about that step."""
    if part.art not in ("übernehmen", "abgeben") or not things or _CLOCK.search(part.when or "") is None:
        return False
    bare = _without(part.text, {*_keys(part.when or ""), *desk.other_keys} | _FORM_WORDS | _HARMLESS)
    said = matching.read(bare, desk.people)
    own = [word for word in said.things if not words.is_small_word(word) and not words.is_verb(word)]
    if not own and not said.people:
        return False
    return not matching.look(said, [matching.Candidate(one.text, one.title) for one in things])


def _is_told(desk: _Desk, part: brain.Part) -> bool:
    """ "8 kinder, bei uns daheim, 15 bis 18 uhr" answers a question, and says neither that a step is done nor that it
    falls away."""
    if part.art not in ("erledigt", "fällt weg") or not part.text or not chat_plans.is_beside_guests(part.text):
        return False
    piece = _read(part.text, desk.now, desk.other_keys)
    return piece.form is None and not matching.read(part.text, desk.people).doings


def asks_again(text: str) -> bool:
    """Does this answer ask to write something once more? Then no other question stands below it."""
    asks = (ONCE_MORE_TEXT, THEN_ONCE_MORE_TEXT, NOT_READ_TEXT)
    return any(one.partition("{")[0].strip() in text for one in asks)


def look_again(
    conn: sqlite3.Connection,
    member_id: int,
    text: str,
    now: int,
    engine: brain.Engine,
    understood: brain.Understanding,
) -> tuple[brain.Assigned, tuple[_Thing, ...]] | None:
    """What Claude says about the message beside the list, and the things its places count. The measurement of the
    release (`scripts/assign_case.py`) asks here too."""
    if not brain.may_assign(understood, engine) or _is_letter(text) or _is_a_number(text):
        return None
    try:
        things, names, listed, hidden = for_claude(conn, member_id, now)
    except ValueError, TypeError, brain.Damaged:  # a damaged row, or a damaged list of the family (`_names`)
        return None
    found = brain.assign(text, listed, hidden, understood, engine, lambda: names)
    return None if found is None else (found, things)


type _Family = tuple[Sequence[privacy.Name], Sequence[str]]


def for_claude(
    conn: sqlite3.Connection, member_id: int, now: int, *, is_talk: bool = False
) -> tuple[tuple[_Thing, ...], _Family, list[brain.Listed], tuple[privacy.Hidden, ...]]:
    """All that decides what the list tells, in one place: the things Claude may know of, the family, an entry for each
    of the things in the same order, and what stays hidden. A release is bound to what comes out (`assign_probe`).
    `is_talk`: the day until which a birth certificate is needed hides nothing there (`privacy.Piece.day`)."""
    things = _Desk(conn, member_id, now).open_things
    names = _names(conn, member_id)
    listed = _listed(conn, member_id, now, things, names[0])
    hidden = _hidden(conn, member_id, now, things, is_talk)
    return tuple(thing for thing, _ in listed), names, [entry for _, entry in listed], hidden


def typed_texts(conn: sqlite3.Connection, member_id: int, now: int) -> Iterator[str]:
    """The texts of these things, for the small model on the device: a list has only what it has seen."""
    for one in _Desk(conn, member_id, now).open_things:
        yield one.text
        yield one.title
    yield from (one.text for one in keep.thoughts(conn, member_id) if one.is_shared and not one.is_report)


def _names(conn: sqlite3.Connection, member_id: int) -> _Family:
    try:
        return family.for_filter(conn, member_id)
    except family.Damaged:
        raise brain.Damaged from None


def _is_a_number(text: str) -> bool:
    """ "1", "die 2": an answer to a list that is not open any more. Beside a new list it would mean its entry."""
    return re.search(r"\d", text) is not None and re.search(r"[^\W\d_]{4,}", text) is None


def _hidden(
    conn: sqlite3.Connection, member_id: int, now: int, things: Sequence[_Thing], is_talk: bool
) -> tuple[privacy.Hidden, ...]:
    """What no text of the request may tell: what was hidden when a plan was made, and the day of every birthday, in the
    calendar, a plan, a step or a reminder. Else the day of another thing on it would tell it."""
    hidden = {one for some in memory.hidden_values(conn, member_id).values() for one in some}
    days = thinking.birthday_days(conn, member_id, thinking.shared_calendar(conn, _day_of(now)), now)
    for one in things:  # a rhythm too: that of yesterday still stands in the list, and `birthday_days` begins today
        if one.kind in ("alarm", "rhythm") and thinking.is_birthday(one.text) and not thinking.is_errand(one.text):
            days.append((one.text, one.day, None))
    if is_talk:
        days = [one for one in days if one[1] < _day_of(now) or thinking.is_birthday(privacy.without_papers(one[0]))]
    hidden |= {("DATUM", f"{day.day}.{day.month}.") for _, *both in days for day in both if day is not None}
    return tuple(sorted(hidden))


_COUNT: Final = r"(?:\d{1,3}|eins?|zwei|drei|vier|fünf|sechs|sieben|acht|neun|\w*zehn|elf|zwölf|\w*[zß]ig|hundert)"
_AGE: Final = re.compile(
    rf"(?i:{_COUNT}[ -]?jährig|\b(?:ist|sind) (?:(?:jetzt|nun|bald|dann|schon|fast) )*(?!ein\b){_COUNT}\b)(?! [A-ZÄÖÜ])"
)
_FOR_AGE: Final = re.compile(r"\b(?i:zum|nach dem|vor dem) (\d{1,3}\.|\w+) von [A-ZÄÖÜ]")  # "Torte zum 6. von Mika"


def _tells_an_age(text: str) -> bool:
    """Stricter than for the runs that think, which need the day of a "Kurs für 5-jährige"."""
    counted = [found[1] for found in _FOR_AGE.finditer(text)]
    is_for_age = any(one.endswith(".") or parse.is_ordinal(one) for one in counted)
    return is_for_age or thinking.tells_an_age(text) or _AGE.search(text) is not None


def _listed(
    conn: sqlite3.Connection, member_id: int, now: int, things: Sequence[_Thing], names: Sequence[privacy.Name]
) -> list[tuple[_Thing, brain.Listed]]:
    """What Claude may read of these things, each beside it, before the filter: no amount, no reason for
    waiting, no private plan or reminder, no age, and of a present not who takes care of it."""
    desk = _Desk(conn, member_id, now)
    last = receipt.last_text(conn, member_id, now, unasked=True)
    waiting = {(one.kind, one.number) for one in _waiting(desk, last)}
    reader = thinking.Reader(names)
    found = []
    for one in things:
        entry = None if one.kind == "alarm" else memory.entry(conn, member_id, one.plan or one.number)
        if (one.kind != "alarm" and entry is None) or _tells_an_age(one.text):
            continue
        named = ""
        if last is not None and (one.kind, one.number) in waiting:
            is_last = last.number == one.number if last.is_alarm or last.kind == "rhythm" else one.kind == "step"
            at = datetime.fromtimestamp(last.at, TZ)
            named = f"zuletzt genannt um {at:%H:%M} Uhr" if is_last and at.date() == desk.today else "zuletzt genannt"
        state_of, who, span = "", "", None
        if one.kind == "step" and entry is not None and isinstance(entry.content, Plan):
            state_of = "wartet" if one.is_waiting else "überfällig" if one.day < desk.today else "offen"
            span = (entry.content.target_on, entry.content.end_on or entry.content.target_on)
            if not thinking.is_about_a_present(reader.read(one.title, one.text, strict=True)):
                who = _who_has(desk, one)
        told = brain.Listed(
            one.kind,
            one.text,
            None if one.kind == "stock" else one.day,
            "" if _tells_an_age(one.title) else one.title,
            span,
            state_of,
            named,
            who,
            one.is_kept or (entry is not None and entry.private),
            entry is not None and entry.health,
        )
        found.append((one, told))
    return found


def _who_has(desk: _Desk, step: _Thing) -> str:
    if step.is_open:
        return "von niemandem übernommen"
    if step.owner is None:
        return "von beiden Eltern übernommen"
    if step.owner == desk.me:
        return "übernommen von dir"
    return f"übernommen von {desk.other_name}" if desk.other_keys else "vom anderen Elternteil übernommen"


_BY_ART: Final[dict[str, Form]] = {
    "erledigt": "done",
    "bestellt": "ordered",
    "aufgefüllt": "there",
    "aufgebraucht": "used",
    "später": "later",
    "andere zeit": "later",
    "übernehmen": "take",
    "abgeben": "give",
    "wartet": "asked",
    "fällt weg": "drop",
    "fällt aus": "drop",
}
_WHICH: Final[dict[Form, str]] = {
    "done": "Was davon ist erledigt?",
    "ordered": "Was davon ist bestellt?",
    "there": "Was davon ist wieder da?",
    "used": "Was davon ist aufgebraucht?",
    "later": "Was davon soll ich verschieben?",
    "take": "Was davon übernimmst du?",
    "give": "Was davon gibst du ab?",
    "asked": "Worauf wartest du noch?",
    "drop": "Was davon fällt weg?",
}


def _asked_about(desk: _Desk, text: str, parts: Sequence[tuple[brain.Part, Sequence[_Thing]]]) -> str | None:
    """The question about the first part that is about something stored. The others are named, so that none is lost,
    and so is what Claude has left out or taken for a greeting."""
    parts = [(part, things) for part, things in parts if part.art != "nichts"]
    for n, (part, things) in enumerate(parts):
        result = _meant(desk, part, things) if things else None
        if result is None:
            continue
        others = [one.text for one, _ in (*parts[:n], *parts[n + 1 :])]
        left_out = _left_out(desk, text, [said for one, _ in parts for said in (one.text, one.when)])
        named = [*filter(None, others), *left_out]
        return _with_the_rest(desk, result, named, is_all=others.count("") <= len(left_out))
    return None


def _with_the_rest(desk: _Desk, result: _Result, rest: Sequence[str], *, is_all: bool = True) -> str | None:
    """The answer, and below it the parts of the message that it is not about. `is_all`: moss can name each of them."""
    more = THEN_ONCE_MORE_TEXT if result.ask is not None else ONCE_MORE_TEXT
    named = more.format(pieces=", ".join(map(quote, rest))) if rest else None
    lines = [_say(desk, result), named, None if is_all else NOT_READ_TEXT]
    return "\n".join(line for line in lines if line is not None)


def _meant(desk: _Desk, part: brain.Part, things: Sequence[_Thing]) -> _Result | None:
    """The question for one part, never something done at once. Whether only one thing can be meant is counted here, not
    by Claude: another one with the same matter is named beside it. The day is read from the parent's own words."""
    form = _BY_ART[part.art]
    if form == "give" and part.who == brain.WHO[2]:
        return None  # somebody else, and moss knows only the two of you
    wanted = {(one.kind, one.number) for one in things}
    found = [one for one in desk.open_things if (one.kind, one.number) in wanted]
    if not found:  # done while Claude was reading
        names = [one.name for one in desk.done_things if (one.kind, one.number) in wanted]
        text = f"{' und '.join(names)} {'ist' if len(names) == 1 else 'sind'} schon erledigt."
        return _Result("", lines=(text,)) if names else None
    if form in _REPORTS and part.text:
        told = _read(part.text, desk.now, desk.other_keys).form
        said = told or form
        found = [one for one in found if said not in _HAS_IT or not desk.does_more(one)]
        if not found:
            return None
    if form == "asked":  # only a step can wait, a reminder comes later
        steps = [one for one in found if one.kind == "step"]
        found, form = (steps, form) if steps else (found, "later")
    same = []
    if len(found) == 1:
        [only] = found
        same = [
            one for one in desk.open_things if one != only and matching.is_same_thing(one.text, only.text, desk.people)
        ]
        found += [one for one in same if one.kind == only.kind]
    when = _WHEN.search(part.when or "")
    piece = _Piece(
        "", "", form, when=None if when is None else _when(when, desk.now), is_loose=True, waits=form == "asked"
    )
    if form == "used":
        options = [(one, Option("stock", entry_id=one.number, state=3)) for one in found]
        if len(options) == 1:
            return _Result("", ask=desk._choice([options[0][1]], f"Ist {found[0].name} aufgebraucht?"))
        if len(options) > confirm.MOST_OPTIONS:
            return _Result("", lines=(TOO_MANY_TEXT,))
        return _Result("", ask=desk._choice([o for _, o in options], _list(_WHICH[form], options, desk.today)))
    if len(found) > 1:
        return desk._several(piece, found, _WHICH[form])
    if form in _REPORTS:  # a yes to the step or the stock settles the reminder about the same too, not vice versa
        steps = [one for one in same if one.kind == "step"]
        found = [*(steps if len(steps) == 1 else ()), *found, *(one for one in same if one.kind == "stock")]
    return desk._ask_one(piece, found, False)


def daily(conn: sqlite3.Connection, member_id: int, today: date, now: int) -> Part | None:
    """What the other parent has reported, and what they have told for both. A step that was opened again, or given
    back, is told as it is now; one that was dropped or deleted is not told."""
    if not memory.lists_intact(conn):
        return None
    lines = []
    for one in keep.reports(conn, member_id):
        found = memory.find_step(conn, member_id, one.step_id)
        if found is None or found[2].status == "dropped":
            continue
        n, step = one.step_id, found[2]
        who, whom = _called(conn, member_id, one.by), _called(conn, member_id, one.by, "dem")
        name = chat_back.thing(n, step.text)
        if step.status == "done":
            if one.what != "done":
                continue
            text = f"{_upper(who)} sagt, {name} ist erledigt. Stimmt nicht? Schreib: {n} ist noch offen"
        elif one.what == "reopened":
            text = f"{_upper(who)} sagt: {name} ist noch offen."
        elif one.what == "done":
            text = f"{name} ist wieder offen."
        elif one.what == "moved" and step.owner == "member" and step.member_id == member_id:
            text = ended(f"{_upper(who)} hat {name} verschoben, auf {day_words(step.due_on, today)}")
        elif step.owner == "member" and step.member_id == member_id:
            text = f"{name} machst jetzt du, abgegeben von {whom}. Passt es nicht, schreib: der andere {n}"
        elif step.owner == "member":
            text = f"{name} macht jetzt {who}."
        else:
            continue
        lines.append(Line(text, n))
    told = [one for one in keep.thoughts(conn, member_id) if one.is_report and not one.is_own and not one.told]
    for sentence in told:
        who = _upper(_called(conn, member_id, keep.other_parent(conn, member_id) or 0))
        text = f"{who} hat am {day_words(sentence.day, today)} geschrieben: {quote(sentence.text)}"
        lines.append(Line(text, sentence.number))
    if not lines:
        return None

    def sent(shown: tuple[int, ...]) -> None:  # a step and a sentence never have the same number
        numbers = {one.number for one in told}
        keep.reports_told(conn, member_id, [n for n in shown if n not in numbers])
        keep.told(conn, member_id, [n for n in shown if n in numbers], today)

    return Part(None, tuple(lines), sends=True, sent=sent)
