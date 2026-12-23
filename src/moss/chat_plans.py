"""Plans in the chat (part V8): the one text that shows a proposal, the pure rules that read a message, and the places
where `chat.py` calls this file.

The rules know no database and change nothing. An exact command is a `Command`. A message that is almost one, or that
has two readings, is an `AskBack`: never the first reading that fits.

Everything is read as the person who gets the text. What is stored stands in „…“, and `memory` keeps no quotation mark
in a stored text, so a letter of the Kita can never go on in the voice of moss.

Nothing here calls `confirm.answer`: `chat.py` has done so before, and after an error it brings an offer back.
"""

import re
import sqlite3
import unicodedata
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from string import ascii_lowercase
from typing import Final, Literal

from moss import brain, confirm, memory, parse, state
from moss.cli_text import NOT_YET_TEXT, UNSEEN_TEXT
from moss.memory import Plan, Step
from moss.scheduler import TZ
from moss.visible import is_help

# What Claude may understand that this file answers. `chat.py` takes the owner of every intent from here.
INTENTS: Final = ("vorhaben", "vorbereiten", "erledigt", "streichen", "übergeben", "verschieben")
_WEEKDAYS: Final = ("Mo", "Di", "Mi", "Do", "Fr", "Sa", "So")
_FAR: Final = 183  # days: from here on a day without its year could be taken for the one of another year
_GUESS: Final = "etwa"  # moss proposed this day, nobody named it
_TEXT_DAY: Final = "Im Text steht auch "  # so `thinking` (V5) begins its question about a day that is in no step


def _day(day: date, today: date) -> str:
    year = f"{day:%Y}" if abs((day - today).days) >= _FAR else ""
    return f"{_WEEKDAYS[day.weekday()]} {day:%d.%m.}{year}"


def _source(step: Step, plan: Plan) -> str:
    """Who named the day. The days of a check-up are calculated from the official table: nobody named them."""
    if plan.kind == "checkup":
        return ""
    if not step.due_fixed:
        return _GUESS
    return "laut Text" if plan.origin == "text" else "fest"


def _owner(step: Step, member_id: int) -> str:
    """Empty for an open step. A member has no name yet: `store.person_of` comes with part V9."""
    if step.owner == "open":
        return ""
    if step.owner == "both":
        return ", für euch beide"
    return ", für dich" if step.member_id == member_id else ", für den anderen Elternteil"


def _step_line(step: Step, plan: Plan, member_id: int, today: date) -> str:
    until = f"{_source(step, plan)} bis {_day(step.due_on, today)}".strip()
    return f"{step.id} „{step.text}“, {until}{_owner(step, member_id)}"


def lettered(plan: Plan) -> dict[str, str]:
    """Letter -> question, by the place in the stored list: what is shown and what an answer "b: ..." means."""
    return dict(zip(ascii_lowercase, plan.questions, strict=False))


def _title(conn: sqlite3.Connection, member_id: int, plan: Plan, today: date) -> str:
    """Title and day. A check-up has its child and the latest day on which it is still possible, both with the year."""
    child = ""
    if plan.kind == "checkup":
        about = None if plan.about is None else memory.entry(conn, member_id, plan.about)
        child = " ohne Kind" if about is None else f" für „{memory.label(about.content)}“"
    if plan.kind == "checkup" and plan.end_on is not None:
        days = f"{plan.target_on:%d.%m.%Y} bis spätestens {plan.end_on:%d.%m.%Y}"
    else:
        days = _day(plan.target_on, today)
        if plan.end_on is not None and plan.end_on != plan.target_on:
            days += f" bis {_day(plan.end_on, today)}"
    guess = "" if plan.target_fixed else f"{_GUESS} "
    return f"„{plan.title}“{child}, {guess}{days}"


def plan_text(conn: sqlite3.Connection, member_id: int, number: int, now: int) -> str | None:
    """The whole proposal in one message, never shortened.

    None unless `number` is a plan this person may see and can still say yes to. The caller cannot tell why: a private
    proposal of the other parent is like a number that never existed. The caller asks for active members only.
    """
    found = memory.entry(conn, member_id, number)
    if found is None or not isinstance(found.content, Plan) or not memory.is_open(found, now):
        return None
    plan = found.content
    if memory._is_past(plan.target_on if plan.end_on is None else plan.end_on, now):  # as `memory.activate` decides
        return None
    today = datetime.fromtimestamp(now, TZ).date()
    readers = "nur für dich" if found.private else "für euch beide"
    lines = [f"Vorschlag {number}, {readers}: {_title(conn, member_id, plan, today)}"]
    lines += [_step_line(step, plan, member_id, today) for step in plan.steps]
    if not plan.target_fixed or any(_source(step, plan) == _GUESS for step in plan.steps):
        lines.append(f"(„{_GUESS}“ heißt: von mir vorgeschlagen.)")
    if plan.note is not None:
        lines.append(f"Notiz: „{plan.note}“")
    questions = lettered(plan)
    days = [f"{letter}) „{q}“" for letter, q in questions.items() if q.startswith(_TEXT_DAY)]
    if days:
        lines += ["Das kann eine Frist sein, und ich habe keinen Schritt dafür:", *days]
    optional = [f"{letter}) „{q}“" for letter, q in questions.items() if not q.startswith(_TEXT_DAY)]
    if optional:
        lines += ["Du musst nichts beantworten. Es hilft mir aber:", *optional]
    answers = f"Einplanen: ja {number}. Nicht einplanen: nein {number}."
    if questions:
        answers += f" Fragen beantworten: antwort {number}: und dein Text."
    return "\n".join([*lines, answers])


# ---- what a message can be ---------------------------------------------------------------------------------------

TALK_SECONDS: Final = 600  # so long an answer needs no letter and no number
MAX_ANSWER: Final = 200  # characters of an answer without a letter
MAX_HITS: Final = 5

CommandWord = Literal[
    "plane",
    "plane das",
    "zeig",
    "antwort",
    "fertig",
    "zurück",
    "denk",
    "erledigt",
    "verschiebe",
    "streiche",
    "wer",
    "dazu",
    "vorbereiten",
    "notiz",
    "folgetermin",
    "gemeinsam",
]


@dataclass(frozen=True, repr=False)
class Command:
    """`text` is the plan, the answer, the note, or the words for the day (for `read_day`). `who` is `ich`, `beide`,
    `offen`, `der andere` or the first name of a parent in the form of `key`."""

    word: CommandWord
    numbers: tuple[int, ...] = ()
    text: str = ""
    who: str = ""


@dataclass(frozen=True, repr=False)
class AskBack:
    """Nothing may happen. `unsure`: `offers` are the commands it may have meant, ready to type (maybe none). Else this
    is missing for the command `word`."""

    missing: Literal["number", "text", "day", "unsure"]
    word: CommandWord | None = None
    numbers: tuple[int, ...] = ()
    offers: tuple[str, ...] = ()


@dataclass(frozen=True)
class Bare:
    """A yes or no without a number. It never decides anything."""

    yes: bool


@dataclass(frozen=True, repr=False)
class Part:
    """One answer; `letter` is the one of its question."""

    letter: str | None
    text: str


@dataclass(frozen=True, repr=False)
class Named:
    """A step with its number and the title of its plan."""

    number: int | None
    text: str
    title: str


@dataclass(frozen=True, repr=False)
class Matches:
    """The open steps that words may mean, at most `MAX_HITS`. `more`: there were others."""

    steps: tuple[Named, ...]
    more: bool = False


@dataclass(frozen=True, repr=False)
class Talk:
    """The proposal moss has shown last. `since`: when it was shown or last answered; None: no more free answers."""

    letters: tuple[str, ...]
    since: int | None


Reading = Command | AskBack | Bare | Matches | tuple[Part, ...]


# ---- words -------------------------------------------------------------------------------------------------------


def key(word: str) -> str:
    """The form in which words are compared: "Zurück!" is "zurueck"."""
    low = unicodedata.normalize("NFKC", word).casefold().strip(" .,;:!?()\"'")
    return low.replace("ä", "ae").replace("ö", "oe").replace("ü", "ue")


def _set(words: str) -> frozenset[str]:
    return frozenset(words.split())


_OPEN: Final[dict[str, CommandWord]] = {
    "plane": "plane",
    "zeig": "zeig",
    "zeige": "zeig",
    "antwort": "antwort",
    "fertig": "fertig",
    "zurueck": "zurück",
    "denk": "denk",
    "denke": "denk",
    "erledigt": "erledigt",
    "verschiebe": "verschiebe",
    "verschieb": "verschiebe",
    "schiebe": "verschiebe",
    "schieb": "verschiebe",
    "streiche": "streiche",
    "streich": "streiche",
    "dazu": "dazu",
    "vorbereiten": "vorbereiten",
    "notiz": "notiz",
    "folgetermin": "folgetermin",
    "gemeinsam": "gemeinsam",
}
# The first words of the commands, in the form of `key`: the one list, also for part V9. The commands that say who does
# a step ("ich 31 32", "Jonas 34") and the answers with a letter ("b: 8") begin with no fixed word and are not in it.
OPENINGS: Final = frozenset(_OPEN) | {"plan"}

_UNSEEN: Final = dict.fromkeys((0x200B, 0x200C, 0x200E, 0x200F, *range(0x202A, 0x202F), 0x2060, 0xFEFF))
_WORD: Final = re.compile(r"\w+")
_HELLO: Final = re.compile(r"(?:(?:bitte|hallo|hey|hi|moss)\b[\s,.!:]*)+", re.IGNORECASE)
_COPIED: Final = " \t\n\r\u00a0\"'„“”‚‘»«(-–•*"  # stands in front of a command that was copied from a message
_FIRST: Final = re.compile(r"([^\W\d_]+)(?!-)(.*)", re.DOTALL)
# They change no command: they may stand between its parts, everywhere. Not "gleich", "dann", "noch", "schon": they say
# when, and "erledigt 37 gleich" is not done.
_PARTICLES: Final = _set("mal doch bitte danke jetzt nun auch nochmal gern gerne einfach halt eben lieber")
_FILL: Final = rf"(?:(?:{'|'.join(sorted(_PARTICLES))})\b[\s,]*)"
_BEFORE_NUMBER: Final = rf"(?:{_FILL}|(?:den|die|das|schritte?|vorschlag|vorhaben|nummer)\s+|nr\b\.?\s*)*#?\s?"
# The number of a step is a whole number: not "38,5", "2,50", "37.5", "3/4", "14:30", "37-39".
_NUMBER: Final = r"(\d+)(?!\w|[.,:;/+&-]\d)"
_ONE: Final = re.compile(_BEFORE_NUMBER + _NUMBER, re.IGNORECASE)
_NEXT: Final = re.compile(rf"(?:,\s+|\s+(?:und|u\.?)\s+{_FILL}*|\s+)#?" + _NUMBER, re.IGNORECASE)
_ANY_NUMBER: Final = re.compile(_BEFORE_NUMBER + r"\d", re.IGNORECASE)
_WITH_COLON: Final = re.compile(_BEFORE_NUMBER + r"(\d+)\s*:(?!\d\d(?!\d))(.*)", re.IGNORECASE | re.DOTALL)
_TOWARDS: Final = re.compile(r"\A(?:zu|zum|auf|an|für|fuer)\s+", re.IGNORECASE)
_OR_ANOTHER: Final = re.compile(r"\s+(?:und|oder|u\.?)\s+#?\d", re.IGNORECASE)
_JOINED: Final = re.compile(r"\d(?:\s?[.:/-]\s?|,)\d")

_YES_SIGNS: Final = "👍✅✔"
_NO_SIGNS: Final = "👎❌🚫"
_POLITE: Final = _set("bitte danke")
_JOIN: Final = _set("und oder u bis")
_DENIAL: Final = _set("nicht nichts nix nie kein keine keinen keinem keiner")
# Words without content: with nothing else behind it, `plane` means the message before.
_NO_CONTENT: Final = _PARTICLES | _set(
    """der die das den dem des ein eine einen einem einer eines es er sie ihn ihm ihr ihnen ich du wir mich mir dich
    dir uns euch dies diese dieses diesen alles alle fuer nur so ja ok dann noch schon gleich erst also da hier mehr"""
)
_MONTHS: Final = frozenset(map(key, parse._MONTH_NUMBER))
_ENDS_A_DAY: Final = _MONTHS | frozenset(map(key, (*parse._WEEKDAYS, *parse._DAY_OFFSET)))
# Behind a number they say what is counted: "ich 31 Minuten", "erledigt 3 Sachen"
_COUNTED: Final = _MONTHS | _set(
    """uhr h minute minuten min stunde stunden std tag tage tagen woche wochen monat monate monaten jahr jahre jahren
    euro eur cent prozent mal x kilo kg g gramm liter l ml km m cm meter grad kind kinder personen leute erwachsene
    gaeste stueck sachen dinge packungen dosen flaschen seiten punkte von"""
)
_SHOW_FILL: Final = _PARTICLES | _set("mir uns alle alles noch den die das vorschlag vorhaben plaene nr nummer an")
_THINK_FILL: Final = _PARTICLES | _set("noch ueber nach neu vorschlag vorhaben den das nr nummer")
_PRIVATE: Final = _set("privat geheim")
_BESIDE_A_DAY: Final = _set("am um uhr bis zum")

_WHO: Final[dict[tuple[str, ...], str]] = {
    ("ich",): "ich",
    ("beide",): "beide",
    ("wir", "beide"): "beide",
    ("offen",): "offen",
    ("der", "andere"): "der andere",
    ("die", "andere"): "der andere",
}
_SAY_DONE: Final = _set("erledigt gemacht fertig geschafft abgehakt")
_SAY_DROP: Final = _set("streichen streich streiche")
_SAY_YES: Final = _set("ja jaa jo jep jup jawohl ok okay oki passt klar einverstanden einplanen")
_SAY_NO: Final = _set("nein ne nee noe nope")
_SAY_DO: Final = _set("mache mach macht machen nehme nehm nimmt nehmen uebernehme uebernimmt uebernehmen")
_AROUND: Final = _set(
    """ist sind hab habe haben ich wir schon jetzt bitte danke zu fuer zum und gern gerne schritt schritte nummer nr
    vorschlag vorhaben die den das"""
)
_PRAISE: Final = _set("gut super top perfekt prima genau stimmt richtig joa okidoki k")
_AROUND_BARE: Final = _set("bitte danke so gern gerne alles sehr dann lieber moss geht idee mach plan ein das")
_TIMES: Final = _set("ich wir bin sind so jetzt dann also nun endlich bitte danke") | _SAY_YES
_THAT_IS_ALL: Final = (
    "das wars",
    "das war s",
    "das war es",
    "das war alles",
    "das ist alles",
    "mehr nicht",
    "nichts mehr",
)
# On their own they answer nothing.
_NOTHING: Final = _set(
    """danke dank dankeschoen vielen schoenen herzlichen hallo hi hey moin moss moment mal warte gleich sofort nachher
    hm hmm aeh aehm sorry ups haha lol bitte bis spaeter bald"""
)
_GREETINGS: Final = ("guten morgen", "guten tag", "guten abend", "gute nacht")
_ASKS: Final = re.compile(  # in the form of `key`, a question without its mark
    r"(?:wann|wer|wen|wem|wieso|warum|weshalb|wohin|woher|welche[rsn]?)\b|wie (?:viele?|lange|oft|spaet)\b"
    r"|(?:was|wo|wie) (?:ist|sind|war|waren|hat|haben|kommt|kostet|macht|machen|soll|sollen|muss|muessen|geht|heisst)\b"
    r"|(?:(?:was|wo|wie) )?\w+st du\b|wie gehts\b"
)
# also every message that `parse` reads as a reminder: they all begin so
_REMINDS: Final = re.compile(
    r"(?:bitte )?erinner(?:e|t|ung)?\b|.*\berinnere? (?:mich|uns|sie|ihn)\b|.*\b(?:mich|uns) erinnern\b"
)


def _one_form(text: str) -> str:
    """Composed umlauts, the plain apostrophe, and none of the signs that a phone copies along unseen."""
    return unicodedata.normalize("NFC", text).replace("\u2019", "'").translate(_UNSEEN).strip()


def _words(text: str) -> list[str]:
    return [key(w) for w in _WORD.findall(text)]


def _is_question(text: str) -> bool:
    return "?" in unicodedata.normalize("NFKC", text)


def typed(command: Command) -> str:
    """The command as moss writes it, so that a parent can copy it."""
    numbers = " ".join(map(str, command.numbers))
    head = f"{command.who if command.word == 'wer' else command.word} {numbers}".strip()
    if not command.text:
        return head
    if command.word == "verschiebe":
        return f"{head} auf {command.text}"
    return f"{head}{':' if numbers else ''} {command.text}"


# ---- fixed commands ----------------------------------------------------------------------------------------------


def command(text: str, parents: Iterable[str]) -> Command | AskBack | None:
    """The fixed command in this message, or the question what was meant. None: it is no command.

    Decided by the text alone, whatever is going on. `parents` are the first names of the two parents: "Jonas 34" is a
    command, "Gleis 7" is none.
    """
    got = _command(text, parents)
    # more than a few offers are no help, and a part of them would look like all
    return AskBack("unsure") if isinstance(got, AskBack) and len(got.offers) > MAX_HITS else got


def _command(text: str, parents: Iterable[str]) -> Command | AskBack | None:
    text = _one_form(text).lstrip(_COPIED)
    greeting = _HELLO.match(text)
    if greeting is not None and text[greeting.end() :]:
        text = text[greeting.end() :]
    names = (tuple(_words(_one_form(name))) for name in parents)
    who = {**{name: " ".join(name) for name in names if name}, **_WHO}
    first = _FIRST.match(text)
    if first is not None and key(first[1]) in _OPEN:
        got = _opened(_OPEN[key(first[1])], first[2], who)
        return _doubt(got) if first[2][:1].isdecimal() else got  # "erledigt37"
    if first is not None and key(first[1]) == "plan" and _words(first[2]):
        got = _plane(first[2].strip(" :,"))
        if _ends_with_a_day(first[2]) or (isinstance(got, Command) and got.word == "plane das"):
            return _doubt(got)
    return _said_who(text, who) or _slip(first, who) or _scrambled(text, who)


def _doubt(got: Command | AskBack | None) -> AskBack | None:
    return AskBack("unsure", offers=(typed(got),)) if isinstance(got, Command) else got


def _opened(word: CommandWord, raw: str, who: dict[tuple[str, ...], str]) -> Command | AskBack | None:
    rest = raw.lstrip(_COPIED + ",.!:")
    if word == "plane":
        return _plane(rest)
    if word in ("fertig", "zurück"):
        return _alone(word, rest)
    if word in ("zeig", "denk"):
        fill = _SHOW_FILL if word == "zeig" else _THINK_FILL
        rest = " ".join(w for w in rest.split() if key(w) not in fill and (_words(w) or _is_question(w)))
        rest = rest.rstrip("? ") if word == "zeig" else rest  # it only shows: a question mark changes nothing
        if not rest:
            return Command("zeig") if word == "zeig" else AskBack("number", "denk")
    if word == "verschiebe":
        return _move(rest)
    if word == "folgetermin":  # always for this part: the filter does not know the word as health
        return Command(word, text=rest) if _words(rest) else AskBack("day", word)
    if word in ("antwort", "dazu", "vorbereiten", "notiz"):
        return _with_text(word, rest, raw.lstrip().startswith(":"))
    if word == "streiche" and not _words(rest):
        return AskBack("number", word)
    return _numbered(word, "", rest, who)  # "erledigt" alone is none, it is for the reminder


def _plane(rest: str) -> Command | AskBack | None:
    words = _words(rest)
    if _is_question(_WORD.split(rest)[-1]) or words[:1] in (["ich"], ["wir"]):  # "plane ich später"
        return None
    if not words:
        return AskBack("text", "plane")
    private = bool({*words} & _PRIVATE) or {"nur", "mich"} <= {*words}
    before = Command("plane das", text="privat" if private else "")
    refusal = {*words} & (_DENIAL | {"spaeter"})
    content = {*words} - _NO_CONTENT - _PRIVATE - refusal
    no_wish = all(w.isdecimal() or w in _ENDS_A_DAY or w in _BESIDE_A_DAY for w in content)  # nothing, or only a day
    if no_wish and refusal:
        return None  # "plane erst mal nichts mehr"; but "plane Sommerfest, keine Nüsse" is a wish
    if not content:
        return before
    # "plane das morgen"; and "das was ...", "das von ..." may be the message before
    if no_wish or (words[0] == "das" and words[1] in ("was", "von", "hier")):
        return _doubt(before)
    return Command("plane", text=rest)


def _alone(word: CommandWord, rest: str) -> Command | AskBack | None:
    """`fertig` sends something to Claude, so it counts only alone."""
    if {*_words(rest)} <= _POLITE and not _is_question(rest):
        return Command(word)
    numbers, tail = _list_of_numbers(rest)
    if word == "fertig" and numbers and _tail(tail) == "clean":
        return AskBack("unsure", offers=("fertig", *_offers("erledigt", "", numbers)))
    return None


def _valid(numbers: Sequence[str]) -> tuple[int, ...] | None:
    """As `confirm` reads them: 1 to 9 ASCII digits without a leading zero. Each number once."""
    if any(re.fullmatch(r"[1-9][0-9]{0,8}", n) is None for n in numbers):
        return None
    return tuple(dict.fromkeys(map(int, numbers)))


def _list_of_numbers(rest: str) -> tuple[list[str], str]:
    """The numbers at the start, as they are written, and what stands behind them."""
    m = _ONE.match(rest)
    if m is None:
        return [], rest
    numbers, end = [m[1]], m.end()
    while (m := _NEXT.match(rest, end)) is not None:
        numbers.append(m[1])
        end = m.end()
    return numbers, rest[end:]


def _tail(tail: str) -> Literal["clean", "counted", "joined", "text"]:
    """What stands behind the numbers. `counted`: the number was no number of moss. `joined`: it goes on with more."""
    words = _words(tail)
    if any(sign in tail for sign in _NO_SIGNS):
        return "joined"
    if (words and words[0] in _COUNTED) or "uhr" in words or tail.lstrip()[:1] in ("€", "%", "°"):
        return "counted"  # also "3 mal", before the particles are left out
    words = [w for w in words if w not in _PARTICLES]
    if _is_question(tail) or (words and (words[0] in _JOIN | _DENIAL or words[0].isdecimal())):
        return "joined"
    return "text" if words else "clean"


def _offers(word: CommandWord, who: str, numbers: Sequence[str]) -> tuple[str, ...]:
    """The command for these numbers: one for all where several are allowed, else one for each."""
    kept = tuple(dict.fromkeys(int(n) for n in numbers if len(n) <= 9 and int(n) > 0))
    if kept and word in ("erledigt", "wer"):
        return (typed(Command(word, kept, who=who)),)
    return tuple(typed(Command(word, (n,), who=who)) for n in kept)


def _numbered(
    word: CommandWord, who: str, rest: str, everybody: dict[tuple[str, ...], str]
) -> Command | AskBack | None:
    """A command that is only its word and numbers."""
    everyday = word in ("wer", "gemeinsam")  # words of any sentence: only what is surely meant for moss
    numbers, tail = _list_of_numbers(rest)
    if not numbers:
        return AskBack("unsure") if _ANY_NUMBER.match(rest) and not everyday else None  # "37-39", "14.3."
    kind = _tail(tail)
    another = _is_another(tail, everybody)
    split = _JOINED.search(tail) is not None  # "ich 31 38,5"
    if kind == "counted" or (everyday and (split or (kind == "text" and not another))):
        return None
    valid = _valid(numbers)
    sure = kind == "clean" and (not everyday or {*_words(tail)} <= _POLITE)  # "beide 5 jetzt" may be an age
    if sure and valid is not None and (len(valid) == 1 or word in ("erledigt", "wer")):
        return Command(word, valid, who=who)
    words = _words(tail)
    more = [w for w in words if w.isdecimal()]
    if (
        another
        or split
        or _DENIAL & {*words}
        or any(sign in tail for sign in _NO_SIGNS)
        or (more and not {*words} - {*more} <= {"oder", "und", "u"})
    ):
        return AskBack("unsure")
    if more:  # "37 oder 38"
        return AskBack("unsure", offers=tuple(o for n in (*numbers, *more) for o in _offers(word, who, [n])))
    return AskBack("unsure", offers=_offers(word, who, numbers))


def _is_another(tail: str, everybody: dict[tuple[str, ...], str]) -> bool:
    """Does another command begin behind the numbers?"""
    words = _words(tail)
    if not any(w.isdecimal() for w in words):
        return False
    return words[0] in _OPEN or any(tuple(words[: len(name)]) == name for name in everybody)


def _with_text(word: CommandWord, rest: str, colon_first: bool) -> Command | AskBack | None:
    """A command with a number and a text behind it. Only `notiz` may go without a number."""
    m = _WITH_COLON.fullmatch(rest)
    if m is not None:
        return _numbered_text(word, m[1], m[2].strip())
    m = _WITH_COLON.fullmatch(_TOWARDS.sub("", rest, count=1))
    if m is not None:  # "notiz für 14: ..."
        return _doubt(_numbered_text(word, m[1], m[2].strip()))
    m = _ONE.match(rest)
    if colon_first and word != "notiz":
        return AskBack("number", word)  # "antwort: 8 Kinder"
    if m is None:
        return AskBack("unsure") if _ANY_NUMBER.match(rest) else _without_number(word, rest)
    tail = rest[m.end() :]
    words, kind = _words(tail), _tail(tail)
    if word == "dazu" and kind == "counted":
        return None  # "dazu 3 Stück Kuchen"
    if words and ((words[0].isdecimal() and ":" in tail) or _OR_ANOTHER.match(tail)):
        return AskBack("unsure")  # "14, 15: ...", "14 und 15 ..."
    got = _numbered_text(word, m[1], tail.strip(" \t\n\r,.;-–"))
    sure = word in ("antwort", "vorbereiten") and kind != "counted" and not (words and words[0].isdecimal())
    return got if sure else _doubt(got)


def _numbered_text(word: CommandWord, number: str, text: str) -> Command | AskBack:
    valid = _valid([number])
    if valid is None:
        return AskBack("unsure")
    return Command(word, valid, text) if _words(text) else AskBack("text", word, valid)


def _without_number(word: CommandWord, rest: str) -> Command | AskBack | None:
    if word == "notiz":
        return Command(word, text=rest) if _words(rest) else AskBack("text", word)
    if word == "vorbereiten" or _MARK.match(rest) or not _words(rest):
        return AskBack("number", word)
    return None  # "Antwort kam gestern", "Dazu gibt es Saft"


_TO: Final = re.compile(rf"[\s,:]*(?:{_FILL}|(?:auf|zum|bis|den|dem|die)\b\s*)*", re.IGNORECASE)
_AND_ANOTHER: Final = re.compile(r"\s*(?:[,;+&]|(?:und|oder|u\.?)\s)\s*#?\d+(?![\d.])", re.IGNORECASE)


def _move(rest: str) -> Command | AskBack | None:
    """One step. Whether the words behind it are a day is for `read_day`."""
    if not _words(rest):
        return AskBack("number", "verschiebe")
    m = _ONE.match(rest)
    if m is None:
        return AskBack("unsure") if _ANY_NUMBER.match(rest) else None
    valid, tail = _valid([m[1]]), rest[m.end() :]
    if valid is None or _AND_ANOTHER.match(tail):
        return AskBack("unsure")
    said = _TO.sub("", tail, count=1).split()
    while said and key(said[-1]) in _PARTICLES:
        said.pop()
    day = " ".join(said)
    if day and {*_words(day)} <= _DENIAL:
        return AskBack("unsure")
    return Command("verschiebe", valid, day) if _words(day) else AskBack("day", "verschiebe", valid)


def _said_who(text: str, who: dict[tuple[str, ...], str]) -> Command | AskBack | None:
    """`ich 31 32`, `beide 33`, `Jonas 34`"""
    found = list(_WORD.finditer(text))
    for name in sorted(who, key=len, reverse=True):
        if tuple(key(m[0]) for m in found[: len(name)]) == name:
            return _numbered("wer", who[name], text[found[len(name) - 1].end() :].lstrip(" \t\n\r\u00a0,:"), who)
    return None


def _is_slip(a: str, b: str) -> bool:
    """One letter missing, too many or wrong, or two next to each other changed."""
    while a and b and a[0] == b[0]:
        a, b = a[1:], b[1:]
    while a and b and a[-1] == b[-1]:
        a, b = a[:-1], b[:-1]
    return max(len(a), len(b)) == 1 or (len(a) == 2 and a == b[::-1])


def _slip(first: re.Match[str] | None, who: dict[tuple[str, ...], str]) -> AskBack | None:
    """A typing mistake in the first word, only where the rest looks like the command."""
    if first is None:
        return None
    word, rest = key(first[1]), first[2]
    if {*_words(rest)} <= _POLITE and not _is_question(rest):
        for meant in ("fertig", "zurueck"):
            if _is_slip(word, meant):  # "zuruck" is one too: the e of "ue" is missing
                return AskBack("unsure", offers=(_OPEN[meant],))
    if _ANY_NUMBER.match(rest.lstrip(" \t:,")) is None:
        return None
    for meant in ("antwort", "erledigt", "verschiebe", "streiche", "vorbereiten", "notiz", "gemeinsam"):
        if _is_slip(word, meant):
            return _doubt(_opened(_OPEN[meant], rest, who))
    return None


_ON_A_DAY: Final = re.compile(
    _BEFORE_NUMBER + _NUMBER + rf"\s+{_FILL}*(?:(?:verschieben|verschiebe|schieben)\s+)?{_FILL}*auf\s+(.+)",
    re.IGNORECASE,
)


def _scrambled(text: str, who: dict[tuple[str, ...], str]) -> AskBack | None:
    """The words of a command in another order, and nothing else: "37 erledigt", "ich mache 31", "ok 14"."""
    m = _ON_A_DAY.fullmatch(text)
    if m is not None and _ends_with_a_day(m[2]):
        return _doubt(_move(f"{m[1]} {m[2]}"))
    words = _words(re.sub(r"\A([^\W\d_]+)(?=\d)", r"\1 ", text))  # "ja14"
    numbers = [w for w in words if w.isdecimal()]
    if not numbers or _JOINED.search(text):
        return None
    said = [w for w in words if not w.isdecimal()]
    if not said and any(sign in text for sign in "✅✔"):
        return AskBack("unsure", offers=_offers("erledigt", "", numbers))
    if tuple(said) in _WHO:
        return AskBack("unsure", offers=_offers("wer", _WHO[tuple(said)], numbers))
    names = {name for name in who.values() if name not in _WHO.values() and f" {name} " in f" {' '.join(said)} "}
    rest = {*said} - _AROUND - _DENIAL - {w for name in names for w in name.split()}
    kinds = [k for k in (_SAY_DONE, _SAY_DROP, _SAY_YES, _SAY_NO, _SAY_DO) if rest & k]
    if rest - frozenset().union(*kinds):
        return None  # another word: an everyday sentence
    if kinds == [_SAY_DO] or (not kinds and names):
        doers = names | {name for w, name in (("ich", "ich"), ("wir", "beide")) if w in said}
        sure = len(doers) == 1 and not _DENIAL & {*said}
        return AskBack("unsure", offers=_offers("wer", *doers, numbers) if sure else ()) if doers else None
    if not kinds:
        return None
    if len(kinds) > 1 or names or _DENIAL & {*said}:
        return AskBack("unsure")
    if kinds[0] in (_SAY_DONE, _SAY_DROP):
        return AskBack("unsure", offers=_offers("erledigt" if kinds[0] is _SAY_DONE else "streiche", "", numbers))
    answer = "ja" if kinds[0] is _SAY_YES else "nein"
    return AskBack("unsure", offers=tuple(f"{answer} {n}" for n in _valid(numbers) or ()))


# ---- days --------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Day:
    """`clock`: a time of day was said too. A step cannot keep it."""

    day: date
    clock: bool = False


@dataclass(frozen=True)
class DayAsk:
    """No day, or two: `options` are today and the day in a week if the weekday is the one of today."""

    options: tuple[date, ...] = ()


_SHORT_DAYS: Final = tuple(day.lower() for day in _WEEKDAYS)
_DAY_AND_DATE: Final = re.compile(
    r"(?:am )?(" + "|".join((*parse._WEEKDAYS, *_SHORT_DAYS)) + r")\.? (?:den |dem )?(\d.*)", re.IGNORECASE
)
_DATE_AT_END: Final = re.compile(r"(?<!\d)\d{1,2}\. ?\d{1,2}(?:\.(?:\d{4})?)?\W*\Z")


def _ends_with_a_day(text: str) -> bool:
    words = _words(text)
    return _DATE_AT_END.search(text) is not None or (bool(words) and words[-1] in _ENDS_A_DAY)


def read_day(words: str, now: int) -> Day | DayAsk:
    """The day that these words name. Only `parse.parse_when` reads it; whatever it does not know is asked for."""
    if len(words) > parse.MAX_WHEN:
        return DayAsk()
    pieces = _TO.sub("", _one_form(words).replace(",", " "), count=1).strip(" .!").split()
    here = datetime.fromtimestamp(now, TZ)
    today = here.date()
    found: set[Day | DayAsk] = set()
    for cut in range(len(pieces) + 1):
        for named, clock in ((pieces[:cut], pieces[cut:]), (pieces[cut:], pieces[:cut])):
            day = _date(" ".join(named), today)
            if day is None or (clock and not _is_clock(clock, named, here)):
                continue
            weekday = named[-1].lower() in parse._WEEKDAYS
            twice = weekday and day.weekday() == today.weekday()  # "Freitag" on a Friday
            found.add(DayAsk((today, today + timedelta(days=7))) if twice else Day(day, bool(clock)))
    return found.pop() if len(found) == 1 else DayAsk()


def _date(text: str, today: date) -> date | None:
    """Counted from midnight, at noon: so the hour of the message and a time that is over change nothing."""
    m = _DAY_AND_DATE.fullmatch(text)
    if m is not None:  # both must be the same day
        day = _date(m[2], today)
        names = _SHORT_DAYS if len(m[1]) == 2 else parse._WEEKDAYS
        return day if day is not None and day.weekday() == names.index(m[1].lower()) else None
    midnight = datetime.combine(today, time(0), tzinfo=TZ)
    distance = parse._REL.fullmatch(text)
    if not text or (distance is not None and distance["day"] is None):
        return None
    at = parse.parse_when(text if distance is not None else f"{text} um 12:00", midnight)
    return None if isinstance(at, parse.Unclear) else at.date()


def _is_clock(words: list[str], named: list[str], here: datetime) -> bool:
    """A time of day beside the day: "15 Uhr", "um 8", "früh". A bare number is none."""
    parts = [w.lower() for w in words if w.lower() in parse._PARTS]
    rest = " ".join(w for w in words if w.lower() not in parse._PARTS)
    early = here.hour < parse._TOMORROW_FROM_HOUR and parse._DAY_OFFSET.get(named[-1].lower(), 0) > 0
    if len(parts) > 1 or (early and {*parts} & {*parse._MORNING}):
        return False  # "morgen früh" at two in the night may be today
    if not rest:
        return True
    m = parse._TIME_ONLY.fullmatch(rest)
    if m is None or not (parts or m["um"] or m["uhr"] or m["mi"] or m["half"]):
        return False
    return m["half"] is not None or (int(m["h"]) < 24 and int(m["mi"] or 0) < 60)


# ---- steps by words ----------------------------------------------------------------------------------------------


def _stem(word: str) -> str:
    for ending in ("en", "er", "es", "e", "n", "s"):
        if word.endswith(ending) and len(word) - len(ending) >= 4:
            return word[: -len(ending)]
    return word


# They say nothing about which step is meant.
_EMPTY_WORDS: Final = (
    frozenset(map(key, parse.DAY_WORDS))
    | _SAY_DONE
    | _SAY_DROP
    | _SAY_YES
    | _SAY_NO
    | _SAY_DO
    | _AROUND
    | _DENIAL
    | _set(
        """der dem des ein eine einen einem einer es er sie ihr du mich dich uns euch mir dir mein meine unser unsere
        euer eure sein seine ihre am im in an auf aus bei bis mit nach von vom vor zur um ueber unter ohne oder aber
        auch nur noch mal doch da dann wenn dass war waren wird werden wurde hat hast hatte bin bist kann koennen muss
        muessen soll sollen will wollen raus weg los schieb schiebe schieben verschiebe verschieb verschieben was wer wo
        wie alle alles man hier so sehr"""
    )
)
# What one does with a thing, and words of every family. They find a step only if the message has nothing else.
_COMMON: Final = frozenset(
    map(
        _stem,
        _set(
            """kaufen besorgen holen bringen mitbringen buchen bestellen packen backen abgeben abholen gehen geben
            ueberweisen bezahlen schreiben suchen kind kinder"""
        ),
    )
)


def _stems(text: str) -> list[str]:
    return [_stem(w) for w in _words(text) if w not in _EMPTY_WORDS and len(w) > 1 and not w.isdecimal()]


def _alike(a: str, b: str) -> bool:
    """The same word, or one is a part of the other ("Kuchen", "Geburtstagskuchen"). "U7" is not "U7a"."""
    short, long = sorted((a, b), key=len)
    return a == b or (len(short) >= 4 and (long.startswith(short) or long.endswith(short)))


def find_steps(words: str, entries: Iterable[memory.Entry]) -> Matches:
    """The open steps of these plans that the words may mean, those with more words in common first.

    It never decides: also a single hit is only named, with its command. The caller passes what the person may see.
    """
    wanted = _stems(_one_form(words))
    things = [w for w in wanted if w not in _COMMON]
    hits: list[tuple[int, Named]] = []
    for entry in entries:
        if not isinstance(entry.content, Plan):
            continue
        for step in entry.content.steps:
            own = [w for w in _stems(step.text) if not things or w not in _COMMON]
            common = sum(any(_alike(w, o) for w in things or wanted) for o in own)
            if step.status == "open" and common:
                hits.append((common, Named(step.id, step.text, entry.content.title)))
    hits.sort(key=lambda hit: -hit[0])
    return Matches(tuple(named for _, named in hits[:MAX_HITS]), len(hits) > MAX_HITS)


# ---- answers -----------------------------------------------------------------------------------------------------

_MARK: Final = re.compile(r"\(?([a-o])\s*[:)]", re.IGNORECASE)
_NEXT_MARK: Final = re.compile(r"(?<=[\s,;])\(?([a-oA-O])\s*[:)]")


_BETWEEN: Final = re.compile(r"(?:[\s,;/]|\bund\b)+\Z", re.IGNORECASE)


def split_answer(text: str, letters: Sequence[str]) -> tuple[Part, ...] | None:
    """`a: Halle b: 8` as two answers. A letter without a question is part of the text. None: an answer is empty."""
    text = _one_form(text)
    first = _MARK.match(text)
    if first is None or first[1].lower() not in letters:
        return (Part(None, text),) if text else None
    marks = [first]
    for m in _NEXT_MARK.finditer(text, first.end()):
        # a phone writes a capital only at the start of a line: "a: Plan B: Zoo" is one answer
        capital = first[1].isupper() or text[m.start() - 1] == "\n"
        if m[1].lower() in letters and (m[1].islower() or capital):
            marks.append(m)
    ends = [*(m.start() for m in marks[1:]), len(text)]
    parts = [Part(m[1].lower(), text[m.end() : end].strip()) for m, end in zip(marks, ends, strict=True)]
    parts[:-1] = [Part(part.letter, _BETWEEN.sub("", part.text)) for part in parts[:-1]]
    return tuple(parts) if all(part.text for part in parts) else None


def _bare(text: str) -> Bare | None:
    words = {*_words(text)}
    if not words:
        signs = [any(c in text for c in signs) for signs in (_YES_SIGNS, _NO_SIGNS)]
        return Bare(signs[0]) if signs[0] != signs[1] else None
    yes, no = words & (_SAY_YES | _PRAISE), words & _SAY_NO
    if words - yes - no - _AROUND_BARE - {"nicht"} or (yes and no) or _is_question(text):
        return None
    if no or "nicht" in words:
        return Bare(False)
    return Bare(True) if yes else None


def _is_running(talk: Talk | None, now: int) -> bool:
    return talk is not None and talk.since is not None and 0 <= now - talk.since <= TALK_SECONDS


def _for_somebody_else(text: str, now: int, is_other: Callable[[str], bool]) -> bool:
    """A question, a reminder, a fixed word of another part, or nothing at all."""
    at = datetime.fromtimestamp(now, TZ)
    words = _words(text)
    small = " ".join(words)
    return (
        _is_question(text)
        or _ASKS.match(small) is not None
        or {*words} <= _NOTHING
        or small in _GREETINGS
        or _REMINDS.match(small) is not None
        or is_help(" ".join(w for w in words if w not in _POLITE))
        or state.command(text) is not None
        or parse.snooze(text, at) is not None
        or is_other(text)
    )


def reading(
    text: str,
    talk: Talk | None,
    *,
    now: int,
    parents: Iterable[str],
    active: Iterable[memory.Entry],
    is_other: Callable[[str], bool],
) -> Reading | None:
    """What the message is for this part; None: it goes on to the others.

    `talk` is None if moss knows no proposal that was shown (also after a restart). `active` are the plans this person
    may see. `is_other` knows the sentences of part V9; it has no default, so that nobody forgets it.
    """
    text = _one_form(text)
    fixed = command(text, parents)
    if fixed is not None:
        return fixed
    if _MARK.match(text):
        if talk is None:
            return AskBack("number", "antwort")
        parts = split_answer(text, talk.letters)
        if parts is None:
            return AskBack("text", "antwort")
        if parts[0].letter is not None:
            return parts
    if text in confirm.YES | confirm.NO:
        return Bare(text in confirm.YES)
    if not _is_running(talk, now):
        return None
    bare = _bare(text)
    if bare is not None:
        return bare
    if len(text) > MAX_ANSWER or len(text.splitlines()) != 1 or _for_somebody_else(text, now, is_other):
        return None
    words = _words(text)
    if "fertig" in words and {*words} <= _TIMES | _DENIAL | {"fertig", "noch"} and _DENIAL & {*words}:
        return None  # "noch nicht fertig"
    if " ".join(words) in _THAT_IS_ALL or ("fertig" in words and {*words} <= _TIMES | {"fertig"}):
        return AskBack("unsure", offers=("fertig",))
    hits = find_steps(text, [e for e in active if e.status == "active"])
    return hits if hits.steps else (Part(None, text),)


# ---- where `chat.py` calls this file ----


def claim(
    conn: sqlite3.Connection,
    member_id: int,
    text: str,
    now: int,
    engine: brain.Engine | None,
    send_now: Callable[[str], object] | None,
) -> str | None:
    """The answer to a whole message this file knows by itself, before anybody else reads it. None: not ours.

    A `ja` or `nein` without a question comes here too, and `ok`. `engine`: the access to Claude, with or without the
    release for understanding. `send_now` sends one message before the answer; without it that message is left out. It
    is bound to the person who writes, for this message only: never keep it, and never use it for the other parent.

    Nobody tells this function that an offered reminder was dropped just now: an `ok` can be meant for that one, so it
    must never decide a proposal.
    """
    return None


def handle(
    conn: sqlite3.Connection,
    member_id: int,
    text: str,
    now: int,
    engine: brain.Engine | None,
    send_now: Callable[[str], object] | None,
    wish: brain.Wish,
) -> str:
    """The answer to an intent of `INTENTS` that Claude understood. It never changes anything without a `ja`.

    It may store a question with `confirm.ask`. If it raises, that question is gone again.
    """
    return NOT_YET_TEXT


def show_unseen(conn: sqlite3.Connection, member_id: int, number: int, now: int) -> str | None:
    """The whole proposal for a parent who said yes before having seen it. None if there is nothing left to show."""
    shown = plan_text(conn, member_id, number, now)
    return None if shown is None else f"{UNSEEN_TEXT}\n{shown}"


def after(conn: sqlite3.Connection, member_id: int, answered: confirm.Answer, now: int) -> str | None:
    """A line below the reply to a yes or no about an entry or a step. What was answered is stored already."""
    return None


def in_talk(member_id: int, now: int) -> bool:
    """Does this file take the next message as a free answer?"""
    return False


def end_talk(member_id: int) -> None:
    """The next message is no free answer any more."""
