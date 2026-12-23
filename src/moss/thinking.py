"""The rules of the thinking runs (part V5): what moss accepts of what Claude proposes. No network, no store, no clock.

Claude answers in the schema of its run, the code decides. An answer goes through `bring_back` (shape, cleaning, names
back in place) and then through `read_plan` or `read_ideas`. One foreign placeholder or link makes the whole answer
invalid; after that a bad step, question or idea costs only itself and is counted, never dropped silently.

- Whether a day is a deadline (`is_given_date`), whether a plan may be stored (`valid`), whether something was there
  before (`is_repeat`) and whether something is a present between the parents (`gift_for`) is decided only here.
- A time of day is never read: a step has none, "17 Uhr" stays text (a scan holds that).
- No value of these types shows its content in `repr`, and nothing here logs.
"""

import re
import unicodedata
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Final, Literal

from moss import memory, privacy
from moss.memory import Plan, Step
from moss.parse import _MONTH_NUMBER
from moss.privacy import Filtered, Name
from moss.prompts import durchdenken, vorbereiten, wochenausblick
from moss.visible import is_visible, plain

Kind = Literal["occasion", "mail", "season"]
Standing = Literal["planned", "proposed", "done", "rejected", "expired"]
Receivers = tuple[Name, ...] | None  # the parents who get a present; None = no present between them; or `UNCLEAR`

UNCLEAR: Final = ()  # a present, and moss cannot say for which parent: never shown to both

MAX_IDEAS: Final = 3
LITTLE_ORDER: Final = 15  # an order with fewer words says little
HALF_YEAR: Final = timedelta(days=183)

# ---- the labels of the texts that leave ------------------------------------------------------------------------------
# Ordinary words, so that the filter lets them pass; the instructions in `prompts/` name them. A title stands in one
# text with its day ("Termin: Hochzeit, Samstag, 24.10.2026"), so that the filter sees both. Free text is a text of its
# own behind its label.

SUBJECT: Final = "Das Vorhaben"
ORDER: Final = "Auftrag der Eltern"
LETTER: Final = "Text der Kita"
LAST_YEAR: Final = "Notiz vom letzten Jahr"
ANSWER: Final = "Antwort der Eltern"
OLD_STEP: Final = "Bisheriger Schritt"
CONFIRMED: Final = "Schon bestätigt"
EVENT: Final = "Termin"
OTHER_EVENT: Final = "Anderer Termin"
CIRCUMSTANCE: Final = "Umstand"
PLANNED: Final = "Geplant"
PROPOSED: Final = "Vorgeschlagen"
DONE: Final = "Erledigt"
REJECTED: Final = "Abgelehnt"
STEP: Final = "Schritt"  # of the plan in the text before
NO_DAY: Final = "Tag nicht genannt"
LITTLE_KNOWN: Final = "Dazu ist nur der Titel und der Tag bekannt."
MORE_KNOWN: Final = "Dazu ist schon mehr bekannt."

# ---- the values ------------------------------------------------------------------------------------------------------


@dataclass(frozen=True, repr=False)
class CalendarEntry:
    day: date
    last_day: date | None
    title: str


@dataclass(frozen=True, repr=False)
class Event:
    """What `merged` makes of calendar entries: one day, one period, or a series (`count` > 1) with its first day."""

    day: date
    last_day: date | None
    title: str
    count: int = 1
    every: int | None = None  # days from one to the next; None also for a series on several weekdays


@dataclass(frozen=True, repr=False)
class Subject:
    """What one run is about: only what belongs to it, in the original words.

    `day` and `occasion` come from the calendar or from a person, never from Claude. Circumstances, days of measuring
    and other plans have no place here, so they can neither become a deadline nor count as known.
    """

    origin: Literal["person", "text", "outlook"]
    day: date | None = None
    last_day: date | None = None
    occasion: str | None = None
    order: str = ""
    letter: str = ""
    note: str = ""  # of last year
    answers: tuple[str, ...] = ()
    fixed_days: tuple[date, ...] = ()  # of the steps that were fixed before (`fixed_days`)


@dataclass(frozen=True, repr=False)
class Known:
    """A plan that is there already, in any state."""

    title: str
    occasion: str
    day: date
    last_day: date | None
    standing: Standing


@dataclass(frozen=True, repr=False)
class Idea:
    title: str
    occasion: str
    kind: Kind
    day: date
    why_now: str
    same_as: int | None  # the number Claude names; `is_repeat` checks it
    gift: Receivers


@dataclass(frozen=True, repr=False)
class Thought:
    """A checked plan, not stored yet. The marks stand beside the steps and questions of `plan`, in the same order."""

    plan: Plan
    gift: Receivers  # is the whole plan a present?
    step_gifts: tuple[Receivers, ...]
    question_gifts: tuple[Receivers, ...]
    replaces: tuple[int | None, ...]  # per step: the number of the text it replaces, as Claude names it
    why_now: str
    dropped_steps: int
    dropped_questions: int


# ---- cleaning --------------------------------------------------------------------------------------------------------

_LINE_ENDS: Final = re.compile("\r\n|[\r\x0b\x0c\x85\u2028\u2029]")
_REFUSED_SIGNS: Final = re.compile("[\u203c\u2049\u2139]\ufe0f?")  # emoji of Claude that the store refuses


def clean(text: str) -> str:
    """Odd spaces become spaces, invisible characters and joiners go. Line ends stay."""
    text = _REFUSED_SIGNS.sub("", _LINE_ENDS.sub("\n", unicodedata.normalize("NFC", text)))
    spaced = (" " if c == "\t" or unicodedata.category(c) == "Zs" else c for c in text)
    return "".join(c for c in spaced if c == "\n" or is_visible(c)).strip()


def _one_line(text: str) -> str:
    return " ".join(clean(text).split())


def entry_title(text: str) -> str:
    """A title from the calendar as the store takes it: what it refuses becomes a space, the rest is cut at 100.

    Empty if nothing is left. Doing it twice changes nothing, so both sides of a comparison may go through it.
    """
    # behind a digit, because there the store refuses a prime too
    kept = plain("".join(" " if plain("5" + c) is None else c for c in _one_line(text))) or ""
    return " ".join(kept.split())[:100].strip()


def _key(text: str) -> str:
    return entry_title(text).casefold()


# ---- an answer comes back --------------------------------------------------------------------------------------------

_SCHEMAS: Final[Mapping[str, Mapping[str, Any]]] = {
    "durchdenken": durchdenken.SCHEMA,
    "wochenausblick": wochenausblick.SCHEMA,
    "vorbereiten": vorbereiten.SCHEMA,
}
_TYPES: Final = {"object": dict, "array": list, "string": str, "integer": int, "null": type(None)}
_DAY_FIELDS: Final = ("tag", "zieltag")
_ISO: Final = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_HIDDEN_DAY: Final = re.compile(r"DATUM_[0-9]+")
_LONGEST: Final = 10_000  # only against nonsense: the limits of the store are checked per plan


def _fits(value: object, schema: Mapping[str, Any]) -> bool:
    allowed = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
    if type(value) not in [_TYPES[name] for name in allowed]:  # `type`, because True is an int too
        return False
    if isinstance(value, dict):
        fields = schema["properties"]
        return value.keys() == fields.keys() and all(_fits(v, fields[k]) for k, v in value.items())
    if isinstance(value, list):
        return all(_fits(v, schema["items"]) for v in value)
    return "enum" not in schema or value in schema["enum"]


def _each_text(value: Any, change: Callable[[str, str], Any], field: str = "") -> Any:
    """The same value, with every text replaced by `change(name of its field, text)`, always in the same order."""
    if isinstance(value, dict):
        return {k: _each_text(v, change, k) for k, v in value.items()}
    if isinstance(value, list):
        return [_each_text(v, change, field) for v in value]
    return change(field, value) if isinstance(value, str) else value


def _iso_day(text: str) -> date | None:
    try:
        return date.fromisoformat(text) if _ISO.fullmatch(text) else None
    except ValueError:
        return None


def bring_back(filtered: Filtered, answer: object, today: date) -> dict[str, Any] | None:
    """An answer in the schema of its run, cleaned and with the names back, each day as a date (None: not a day).

    None if the shape is wrong or one text has a foreign placeholder or a link: then nothing of the answer counts.
    """
    if not isinstance(answer, dict) or not _fits(answer, _SCHEMAS[filtered.run]):
        return None
    tidy = clean if filtered.run == "vorbereiten" else _one_line  # only there a text has lines
    sent: list[str] = []

    def collect(field: str, text: str) -> None:
        if field not in _DAY_FIELDS:
            sent.append(tidy(text))
        elif _HIDDEN_DAY.fullmatch(text):
            sent.append(text)

    _each_text(answer, collect)
    back = privacy.restore(filtered, [(text, _LONGEST) for text in sent])
    if back is None:
        return None
    texts = iter(back)

    def put(field: str, text: str) -> str | date | None:
        if field not in _DAY_FIELDS:
            return next(texts)
        if not _HIDDEN_DAY.fullmatch(text):
            return _iso_day(text)
        days = days_in("am " + next(texts), today)
        return min(days) if len(days) == 1 else None

    result: dict[str, Any] = _each_text(answer, put)
    return result


# ---- days and deadlines ----------------------------------------------------------------------------------------------

_MONTH: Final = "|".join(sorted(_MONTH_NUMBER, key=len, reverse=True))
_DATE: Final = re.compile(
    r"(?<![0-9.,:])"
    # up to five days that share the month behind them: "10. bis", "10./", "10-"
    r"(?P<before>(?:[0-9]{1,2}(?:\.\s*(?:[-–—/,]|und\b|oder\b|bis\b(?:\s+zum\b)?)|\s*[-–—/])\s*){0,5})"
    r"(?P<day>[0-9]{1,2})(?:"
    r"\.\s?(?P<month>[0-9]{1,2})\.(?:\s?(?P<year>[0-9]{4})|(?P<short>[0-9]{2})(?!\s*(?:uhr|:)))?(?![0-9])"
    rf"|\.?\s*(?P<name>{_MONTH})(?![^\W\d_])\.?(?:\s+(?P<year2>[0-9]{{4}})(?![0-9]))?)",
    re.IGNORECASE,
)
# "bis 20.10" without the last dot: only behind such a word, because "8.10" is also a time or a price
_BARE: Final = re.compile(
    r"\b(?:bis|am|zum|vom|ab|den|spätestens)\s+(?P<day>[0-9]{1,2})\.(?P<month>[0-9]{1,2})"
    r"(?![0-9.]|\s*(?:uhr|h\b|euro|€|%)|[,:][0-9])",
    re.IGNORECASE,
)
_ISO_IN_TEXT: Final = re.compile(rf"(?<![0-9]){_ISO.pattern}(?![0-9])")


def _next_day(day: int, month: int, year: int | None, today: date) -> date | None:
    """This day; without a year the next one from today on. None if there is no such day."""
    for y in range(today.year, today.year + 9) if year is None else (year,):  # nine years hold a 29 February
        try:
            found = date(y, month, day)
        except ValueError:
            continue
        if year is not None or found >= today:
            return found
    return None


def days_in(text: str, today: date) -> frozenset[date]:
    """The days a text names with day and month. "Nächsten Freitag" and spoken numbers are not read."""
    text = clean(text)
    found = {_iso_day(m[0]) for m in _ISO_IN_TEXT.finditer(text)}
    for m in _BARE.finditer(text):
        found.add(_next_day(int(m["day"]), int(m["month"]), None, today))
    for m in _DATE.finditer(text):
        month = int(m["month"]) if m["month"] else _MONTH_NUMBER[m["name"].casefold()]
        typed = m["year"] or m["year2"] or (m["short"] and "20" + m["short"])
        year = int(typed) if typed else None
        last = int(m["day"])
        found.add(_next_day(last, month, year, today))
        # in "28. bis 3. November" the 28th is not in November
        found.update(_next_day(int(d), month, year, today) for d in re.findall("[0-9]+", m["before"]) if int(d) < last)
    return frozenset(day for day in found if day is not None)


def is_given_date(day: date, subject: Subject, today: date) -> bool:
    """Is this day a deadline, because the calendar or a person names it? Everything else is a proposal of moss.

    Today is never read from a text: a letter begins with its own date. The note of last year is never a source.
    """
    if day in (subject.day, subject.last_day, *subject.fixed_days):
        return True
    texts = (subject.order, subject.letter, *subject.answers)
    return day != today and any(day in days_in(text, today) for text in texts)


def fixed_days(plan: Plan) -> tuple[date, ...]:
    """The days that stay deadlines when the plan is thought through again."""
    return tuple(step.due_on for step in plan.steps if step.due_fixed)


def known_sentence(subject: Subject) -> str:
    """How much is known, as Claude reads it: the less there is, the more it asks."""
    words = [w for w in subject.order.split() if any(c.isalnum() for c in w)]
    more = len(words) >= LITTLE_ORDER or any(t.strip() for t in (subject.letter, subject.note, *subject.answers))
    return MORE_KNOWN if more else LITTLE_KNOWN


# ---- a present between the parents -----------------------------------------------------------------------------------

_WORD: Final = re.compile(r"[^\W\d_]+")
_GIFT: Final = re.compile(
    r"(?!(?:ein|aus|nach)(?:ge)?schenk|.*schenkel)"  # what is poured, and the thigh
    r".*(?:schenk|überrasch|gutschein|präsent(?!ation|ier)|wunsch|wünsch)"
)
_FOR: Final = ("für", "an")
_AND: Final = ("und", "oder", "sowie")
_EACH_OTHER: Final = ("füreinander", "einander", "gegenseitig")
_THEIR_DAY: Final = ("hochzeitstag", "valentinstag")
_ONE_OF_THEM: Final = ("muttertag", "vatertag")
_BOTH: Final = ("eltern", "beide", "beiden")
_FEASTS: Final = frozenset("geburtstag feier fest party weihnachten nikolaus ostern".split())  # name no person
_A_PARENT: Final = frozenset("mama mami mutti mutter papa papi vati vater frau mann partner partnerin".split())
_SOMEBODY_ELSE: Final = re.compile(
    r"kind(?:er|ern|es)?|geburtstagskind|baby|sohn|tochter|oma|opa|großeltern|tante|onkel|erzieher\w*|lehrer\w*|kita|"
    r"freund\w*|gast|gäste\w*|nachbar\w*|kolleg\w*|hochzeit|brautpaar"
)


@dataclass(frozen=True, repr=False)
class _Who:
    """Whom some words name."""

    parents: frozenset[int]  # places in the list of the parents
    unclear: bool  # "Mama", and nobody has that nickname
    other: bool


def _parents(names: Sequence[Name]) -> tuple[Name, ...]:
    return tuple(n for n in names if n.art.casefold() == "person" and n.rolle.casefold() == "elternteil")


def _words(text: str) -> list[str]:
    return [w.casefold() for w in _WORD.findall(clean(text))]


def _who(words: Iterable[str], names: Sequence[Name]) -> _Who:
    parents = _parents(names)
    forms = [{w for whole in (n.name, *n.spitznamen) for w in _words(whole)} for n in parents]
    others = {
        w
        for n in names
        if n.art.casefold() == "person" and n not in parents
        for whole in (n.name, *n.spitznamen)
        for w in _words(whole)
    }
    count = Counter(w for own in (*forms, others) for w in own)  # a surname that several have names nobody
    found: set[int] = set()
    unclear = other = False
    for word in words:
        bare = {word, word.removesuffix("s")}  # "Erikas Geschenk"
        mine = {i for i, own in enumerate(forms) if any(count[w] == 1 for w in bare & own)}
        found |= mine
        if mine:
            continue
        if word in _BOTH:
            found |= set(range(len(parents)))
            unclear |= len(parents) < 2
        elif any(count[w] == 1 for w in bare & others) or _SOMEBODY_ELSE.fullmatch(word):
            other = True
        elif bare & _A_PARENT:
            unclear = True
    return _Who(frozenset(found), unclear, other)


def _is_stranger(word: str, names: Sequence[Name]) -> bool:
    """May this word, as typed, be the name of somebody who is not listed? In German every noun may."""
    folded = word.casefold()
    who = _who([folded], names)
    listed = {w for n in names for whole in (n.name, *n.spitznamen) for w in _words(whole)}
    known = who.parents or who.unclear or who.other or folded in listed or folded in _FEASTS or _GIFT.match(folded)
    return word[:1].isupper() and not known


def _behind_for(text: str, names: Sequence[Name]) -> tuple[list[str], bool]:
    """The words behind "für" that name somebody ("für die liebe Erika", "für Mika und Jonas"), and whether each "für"
    is settled by them: no stranger before, between or right behind them."""
    spelled = _WORD.findall(clean(text))
    words = [w.casefold() for w in spelled]
    surnames = {w for n in names for w in _words(n.name)}
    nobody = _who([], names)
    found: list[str] = []
    settled = True
    for start in (i for i, word in enumerate(words) if word in _FOR):
        at = start + 1
        while True:
            first = next((i for i in range(at, min(at + 3, len(words))) if _who([words[i]], names) != nobody), None)
            if first is None:
                settled = settled and words[start] != "für"  # "an Weihnachten" names nobody
                break
            settled = settled and not any(_is_stranger(w, names) for w in spelled[at:first])
            at = first
            while at < len(words) and (_who([words[at]], names) != nobody or words[at] in surnames):  # "Oma Erna"
                found.append(words[at])
                at += 1
            if at >= len(words) or words[at] not in _AND:
                settled = settled and not any(_is_stranger(w, names) for w in spelled[at : at + 1])
                break
            at += 1
    return found, settled


def _receivers(text: str, names: Sequence[Name]) -> tuple[Receivers, bool]:
    """(for whom, does this text settle it)."""
    parents = _parents(names)
    both = parents if len(parents) > 1 else UNCLEAR
    words = _words(text)
    named = _who(_behind_for(text, names)[0], names)
    every = _who(words, names)

    def these(who: _Who) -> tuple[Name, ...]:
        return UNCLEAR if who.unclear else tuple(p for i, p in enumerate(parents) if i in who.parents)

    if named.parents or named.unclear:
        return these(named), True
    if any(w in _EACH_OTHER for w in words):
        return both, True
    if named.other:
        return None, True
    if any(w in _THEIR_DAY for w in words):
        return both, True
    if any(w in _ONE_OF_THEM for w in words):
        return UNCLEAR, True
    if every.parents or every.unclear:
        return these(every), True
    return None, every.other


def _names_a_stranger(text: str, names: Sequence[Name]) -> bool:
    """May the receiver be somebody who is not listed? "Annas Geschenk für Mika" is settled by its "für"."""
    found, settled = _behind_for(text, names)
    if found or not settled:
        return not settled
    return any(_is_stranger(w, names) for w in _WORD.findall(clean(text)))


def gift_for(text: str, claimed: str | None, names: Sequence[Name], *, about: str = "") -> Receivers:
    """Which parents get the present this text is about. In doubt it is one, so that no surprise is told.

    Either is enough: what Claude claims, or a word for a present together with a parent. `about` is the plan around
    the text and counts only if the text itself names nobody. As long as fewer than two parents are listed, everybody
    moss does not know may be the missing one: then only a receiver it knows makes it no present between them.
    """
    if claimed is not None and claimed.strip():
        who = _who(_words(claimed), names)
        if who.parents or not who.other:
            return UNCLEAR if who.unclear else tuple(p for i, p in enumerate(_parents(names)) if i in who.parents)
    if not any(_GIFT.match(w) for w in _words(text)):
        return None
    missing = len(_parents(names)) < 2
    for part in (text, about):
        if missing and _names_a_stranger(part, names):
            return UNCLEAR
        receivers, settled = _receivers(part, names)
        if settled:
            return receivers
    return UNCLEAR if missing else None


# ---- what may be stored ----------------------------------------------------------------------------------------------


def _stored(text: str, limit: int) -> str | None:
    """The text as the store keeps it, by the rule of the store itself; None if it refuses it."""
    try:
        return memory._text(text, limit)
    except memory.EntryError:
        return None


def _step_fits(text: str, day: date | None, last: date, today: date) -> bool:
    return day is not None and today <= day <= last and _stored(text, 200) is not None


def valid(plan: Plan, today: date) -> bool:
    """May this plan be stored? Title and occasion, a target that is not over, 1 to 20 steps from today to the end."""
    last = plan.end_on or plan.target_on
    questions = [_stored(q, 3000) for q in plan.questions]
    return (
        _stored(plan.title, 100) is not None
        and _stored(plan.occasion, 100) is not None
        and today <= plan.target_on <= last
        and 1 <= len(plan.steps) <= memory.MAX_STEPS
        and all(_step_fits(step.text, step.due_on, last, today) for step in plan.steps)
        and len(questions) <= memory.MAX_QUESTIONS
        and None not in questions
        and len("\n".join(q for q in questions if q)) <= 3000
    )


_KINDS: Final[Mapping[str, Kind]] = {"anlass": "occasion", "post": "mail", "saison": "season"}


def _harmless_reason(text: str, names: Sequence[Name], about: str) -> str:
    """ "Warum jetzt" is shown to both parents: nothing about health, nothing about a present between them."""
    return "" if privacy.is_health(text, names) or gift_for(text, None, names, about=about) is not None else text


def read_plan(back: Mapping[str, Any], subject: Subject, names: Sequence[Name], today: date) -> Thought | None:
    """The plan in an answer of "durchdenken" (from `bring_back`), or None if none is left that may be stored.

    A bad step or question, and one about health, is dropped and counted; health in the title or the occasion costs the
    plan. The day and the occasion of the subject stay, whatever Claude says.
    """
    title = _stored(back["titel"], 100)
    occasion = _stored(back["anlass"] if subject.occasion is None else entry_title(subject.occasion), 100)
    target: date | None = subject.day or back["zieltag"]
    if title is None or occasion is None or target is None:
        return None
    if privacy.is_health(title, names) or privacy.is_health(occasion, names):
        return None
    end = subject.last_day if subject.last_day is not None and subject.last_day > target else None
    about = f"{title} {occasion}"

    steps: list[tuple[Step, Receivers, int | None]] = []
    for raw in back["schritte"]:
        if _step_fits(raw["text"], raw["tag"], end or target, today) and not privacy.is_health(raw["text"], names):
            step = Step(memory._text(raw["text"], 200), raw["tag"], is_given_date(raw["tag"], subject, today), "open")
            steps.append((step, gift_for(raw["text"], raw["geschenk_fuer"], names, about=about), raw["ersetzt"]))
    steps = steps[: memory.MAX_STEPS]

    questions: list[tuple[str, Receivers]] = []
    for raw in back["fragen"]:
        text = _stored(raw["text"], 3000)
        if text is not None and not privacy.is_health(text, names):
            questions.append((text, gift_for(text, raw["geschenk_fuer"], names, about=about)))
    questions = questions[: memory.MAX_QUESTIONS]
    while len("\n".join(text for text, _ in questions)) > 3000:
        questions.pop()

    plan = Plan(
        title,
        _KINDS[back["art"]],
        occasion,
        target,
        end,
        is_given_date(target, subject, today),
        subject.origin,
        tuple(step for step, _, _ in steps),
        questions=tuple(text for text, _ in questions),
    )
    if not valid(plan, today):
        return None
    gift = gift_for(title, None, names, about=occasion)
    return Thought(
        plan,
        gift,
        tuple(g for _, g, _ in steps),
        tuple(g for _, g in questions),
        tuple(number for _, _, number in steps),
        _harmless_reason(back["warum_jetzt"], names, about),
        len(back["schritte"]) - len(steps),
        len(back["fragen"]) - len(questions),
    )


def read_ideas(
    back: Mapping[str, Any], known: Mapping[int, Known], names: Sequence[Name], today: date
) -> tuple[tuple[Idea, ...], Mapping[str, int]]:
    """The ideas in an answer of "wochenausblick" that stay, and how many fell away for which reason.

    `known` has the plans under the numbers of their texts. A repeat takes none of the three places.
    """
    kept: list[Idea] = []
    dropped: Counter[str] = Counter()
    for raw in back["ideen"]:
        title, occasion, why_now = _stored(raw["titel"], 100), _stored(raw["anlass"], 100), raw["warum_jetzt"]
        if title is None or occasion is None or raw["zieltag"] is None or raw["zieltag"] < today:
            dropped["invalid"] += 1
            continue
        if any(privacy.is_health(text, names) for text in (title, occasion, why_now)):
            dropped["health"] += 1
            continue
        gift = gift_for(title, raw["geschenk_fuer"], names, about=occasion)
        if gift is None:
            gift = gift_for(why_now, None, names, about=f"{title} {occasion}")
            if gift == UNCLEAR:  # the idea itself is no present, only its reason speaks of one
                gift, why_now = None, ""
        idea = Idea(title, occasion, _KINDS[raw["art"]], raw["zieltag"], why_now, raw["gleich_wie"], gift)
        if is_repeat(idea, known):
            dropped["repeat"] += 1
        elif gift == UNCLEAR:  # no parent asked for it, so there is nobody it may be shown to
            dropped["unclear"] += 1
        elif len(kept) == MAX_IDEAS:
            dropped["many"] += 1
        else:
            kept.append(idea)
    return tuple(kept), dropped


# ---- was it there before ---------------------------------------------------------------------------------------------


def is_repeat(new: Event | Idea | Subject, known: Mapping[int, Known]) -> bool:
    """Is there a plan for this already? What a parent orders never is a repeat.

    An event: same title, and the days touch; a series is locked for half a year. An idea, within half a year: what
    Claude calls the same, the same title, or the same occasion as something proposed, rejected or expired. Beside a
    planned party the occasion alone does not count: the present for it may stand there too.
    """
    if isinstance(new, Subject):
        return False
    title = _key(new.title)
    if isinstance(new, Event):
        same = [k for k in known.values() if title and title in (_key(k.title), _key(k.occasion))]
        if new.count > 1:
            return any(abs(new.day - k.day) < HALF_YEAR for k in same)
        return any(new.day <= (k.last_day or k.day) and k.day <= (new.last_day or new.day) for k in same)
    near = {n: k for n, k in known.items() if abs(new.day - k.day) < HALF_YEAR}
    return new.same_as in near or any(
        title == _key(k.title)
        or (k.standing in ("proposed", "rejected", "expired") and _key(new.occasion) == _key(k.occasion))
        for k in near.values()
    )


def _regular(days: Sequence[date]) -> tuple[set[date], int | None]:
    """The days on the grid of the first three in the same distance, and that distance. A gap in between is fine."""
    gaps = [(b - a).days for a, b in zip(days, days[1:], strict=False)]
    for i, (one, two) in enumerate(zip(gaps, gaps[1:], strict=False)):
        if one == two:
            return {d for d in days if (d - days[i]).days % one == 0}, one
    return set(), None


def merged(entries: Iterable[CalendarEntry]) -> list[Event]:
    """Calendar entries as things to think about, the next day first.

    The same title on days in a row is one period. The same title at least three times in the same distance is one
    series, on one weekday or on several. Everything else stays single, also two days on which the Kita is closed.
    """
    groups: dict[str, list[CalendarEntry]] = {}
    for entry in entries:
        groups.setdefault(_key(entry.title) or entry.title, []).append(entry)
    events: list[Event] = []
    for group in groups.values():
        group.sort(key=lambda e: e.day)
        spans: list[tuple[date, date]] = []
        for entry in group:
            last = max(entry.day, entry.last_day or entry.day)
            if spans and entry.day <= spans[-1][1] + timedelta(1):
                spans[-1] = (spans[-1][0], max(spans[-1][1], last))
            else:
                spans.append((entry.day, last))
        title = group[0].title
        single = [first for first, last in spans if first == last]
        by_weekday = [_regular([d for d in single if d.weekday() == n]) for n in range(7)]
        rows = [row for row in by_weekday if row[0]] or [row for row in [_regular(single)] if row[0]]
        series = set().union(*(days for days, _ in rows))
        if series:
            events.append(Event(min(series), None, title, len(series), rows[0][1] if len(rows) == 1 else None))
        events += [Event(a, None if a == b else b, title) for a, b in spans if a not in series]
    return sorted(events, key=lambda e: e.day)
