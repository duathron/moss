"""The rules of the thinking runs (part V5): what moss accepts of what Claude proposes. No network, no store, no clock.

Claude answers in the schema of its run, the code decides. An answer goes through `bring_back` (shape, cleaning, names
back in place) and then through `read_plan` or `read_ideas`. One foreign placeholder or link makes the whole answer
invalid; after that a bad step, question or idea costs only itself and is counted, never dropped silently.

- Whether a day is a deadline (`given_days`), whether a plan may be stored (`valid`), whether something was there
  before (`is_repeat`) and whether something is a present between the parents (`gift_for`,
  `claimed_gift`) is decided only here.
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
from moss.words import is_known

Kind = Literal["occasion", "mail", "season"]
Standing = Literal["planned", "proposed", "done", "rejected", "expired"]
Receivers = tuple[Name, ...] | None  # the parents who get a present; None = no present between them; or `UNCLEAR`
Why = Literal["claude", "title", "secret", "order", "letter"]  # what made a whole plan private, for the one who wrote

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
QUESTION: Final = "Bisherige Frage"  # before the answers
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
    """What `merged` makes of calendar entries: one day, one period, or a series with its next day.

    `count` are the dates of a series that are still to come; a course with one date left is still a series.
    """

    day: date
    last_day: date | None
    title: str
    count: int = 1
    every: int | None = None  # days from one to the next; None also for a series on several weekdays
    series: bool = False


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
    confirmed: bool = False  # the plan runs already, and only what is new is asked for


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
    why_private: Why | None  # only with `gift`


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
_GIFT_FIELD: Final = "geschenk_fuer"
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


class Back(dict[str, Any]):
    """An answer that came back, or one object in it. It has the words of the family, so it never shows them."""

    def __repr__(self) -> str:
        return "<answer>"


def _each_text(value: Any, change: Callable[[str, str], Any], field: str = "") -> Any:
    """The same value, with every text replaced by `change(name of its field, text)`, always in the same order."""
    if isinstance(value, dict):
        return Back((k, _each_text(v, change, k)) for k, v in value.items())
    if isinstance(value, list):
        return [_each_text(v, change, field) for v in value]
    return change(field, value) if isinstance(value, str) else value


def _iso_day(text: str) -> date | None:
    try:
        return date.fromisoformat(text) if _ISO.fullmatch(text) else None
    except ValueError:
        return None


def bring_back(filtered: Filtered, answer: object, today: date) -> Back | None:
    """An answer in the schema of its run, cleaned and with the names back, each day as a date (None: not a day).

    None if the shape is wrong or one text has a foreign placeholder or a link: then nothing of the answer counts.
    """
    if not isinstance(answer, dict) or not _fits(answer, _SCHEMAS[filtered.run]):
        return None
    tidy = clean if filtered.run == "vorbereiten" else _one_line  # only there a text has lines
    sent: list[str] = []

    def collect(field: str, text: str) -> None:
        if field == _GIFT_FIELD:
            return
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
        if field == _GIFT_FIELD:  # a placeholder that is not in this request spoils only this one mark
            return (privacy.restore(filtered, [(text, _LONGEST)]) or (_NOT_CLEAR,))[0]
        if field not in _DAY_FIELDS:
            return tidy(next(texts))  # an address comes back with the line end it was typed with
        if not _HIDDEN_DAY.fullmatch(text):
            return _iso_day(text)
        days = days_in("am " + next(texts), today)
        return min(days) if len(days) == 1 else None

    result: Back = _each_text(answer, put)
    return result


# ---- how a plan reads ------------------------------------------------------------------------------------------------

_WEEKDAYS: Final = ("Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag")


def day_text(day: date, last: date | None = None) -> str:
    text = f"{_WEEKDAYS[day.weekday()]}, {day:%d.%m.%Y}"
    return text if last is None or last == day else f"{text} bis {day_text(last)}"


def titled(label: str, title: str, day: date, last: date | None = None) -> str:
    """Title and day in one text. The day of a birthday is not told: only `Filtered.birthday` may carry it."""
    return f"{label}: {title}, {NO_DAY if 'geburtstag' in title.casefold() else day_text(day, last)}"


def plan_texts(label: str, plan: Plan) -> tuple[str, ...]:
    """A plan as the filter gets it. The same texts decide whether it is about health (`read_plan`)."""
    return (
        titled(label, plan.title, plan.target_on, plan.end_on),
        plan.occasion,
        *(f"{OLD_STEP}: {step.text}, {day_text(step.due_on)}" for step in plan.steps),
        *plan.questions,
    )


# ---- days and deadlines ----------------------------------------------------------------------------------------------

_MONTH: Final = "|".join(sorted(_MONTH_NUMBER, key=len, reverse=True))
_DATE: Final = re.compile(
    r"(?<![0-9])(?<![0-9][.,:])"
    # up to five days that share the month behind them: "10. bis", "10./", "10-"
    r"(?P<before>(?:[0-9]{1,2}(?:\.\s*(?:[-–—/,]|und\b|oder\b|bis\b(?:\s+zum\b)?)|\s*[-–—/])\s*){0,5})"
    r"(?P<day>[0-9]{1,2})(?:"
    r"\.\s?(?P<month>[0-9]{1,2})\.(?:\s?(?P<year>[0-9]{4})|(?P<short>[0-9]{2})(?!\s*(?:uhr|:)))?(?![0-9])"
    rf"|\.?\s*(?P<name>{_MONTH})(?![^\W\d_])\.?(?:\s+(?P<year2>[0-9]{{4}})(?![0-9]))?)",
    re.IGNORECASE,
)
# "bis 20.10" without the last dot: only behind such a word, because "8.10" is also a time, a price or an amount. So
# neither in "3 bis 4.5" nor in front of a unit: "ab 1.5 Stunden", "bis 4.5 kg".
_UNITS: Final = (
    r"uhr|h|kg|g|[ck]?m|m?l|std|min|(?:stunde|minute|sekunde|woche)n?|(?:tag|monat|jahr)en?"
    r"|kilo|gramm|liter|(?:zenti|kilo)?meter|euro|cent|prozent|grad|kinder|personen"
)
_BARE: Final = re.compile(
    r"(?<![0-9]\s)\b(?:bis|am|zum|vom|ab|den|spätestens)\s+(?:(?:mon|diens|donners|frei|sams|sonn)tag,?\s+|mittwoch,?\s+)?"
    r"(?P<day>[0-9]{1,2})\.(?P<month>[0-9]{1,2})"
    rf"(?![0-9.]|[,:][0-9]|\s*(?:(?:{_UNITS})\b|[€%$°]))",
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


def given_days(subject: Subject, today: date) -> frozenset[date]:
    """The days that are deadlines, because the calendar or a person names them. All others are a proposal of moss.

    Today is never read from a text: a letter begins with its own date. The note of last year is never a source.
    """
    texts = (subject.order, subject.letter, *subject.answers)
    named = {day for text in texts for day in days_in(text, today)} - {today}
    return frozenset(named | {day for day in (subject.day, subject.last_day, *subject.fixed_days) if day is not None})


def fixed_days(plan: Plan) -> tuple[date, ...]:
    """The days that stay deadlines when the plan is thought through again."""
    return tuple(step.due_on for step in plan.steps if step.due_fixed)


def known_sentence(subject: Subject) -> str:
    """How much is known, as Claude reads it: the less there is, the more it asks."""
    words = [w for w in subject.order.split() if any(c.isalnum() for c in w)]
    more = len(words) >= LITTLE_ORDER or any(t.strip() for t in (subject.letter, subject.note, *subject.answers))
    return MORE_KNOWN if more else LITTLE_KNOWN


# ---- a present between the parents -----------------------------------------------------------------------------------
# Two signals, either is enough, in doubt yes (plan D9). Claude names for every part who gets the present. The code only
# looks for a word for a present beside a word for a parent; it never works out from the grammar who the receiver is.

_BOTH_PARENTS: Final = "beide"
_SOMEBODY_ELSE: Final = "jemand anderes"
_NOT_CLEAR: Final = "unklar"
_NO_PRESENT: Final = "kein Geschenk"

_TOKEN: Final = re.compile(r"[^\W\d_]+|[^\w\s]|[\d_]+|\n")
_PRESENT: Final = (  # neither a thigh nor what is poured out
    r"(?!(?:ober|unter)?schenkel[sn]?(?!\S)|(?:aus|ein)(?:ge)?schenk)"
    r"\S*?(?:schenk|ueberrasch|gutschein|praesent(?!ation|ier))\S*"
)
_SECRET: Final = re.compile(
    r"ueberrasch|geheim|heimlich|verrat|verraet|\bpsst|\bkein wort"
    r"|\bnichts? (?:\S+ ){0,4}(?:wiss|weiss|erfahr|erfaehr|be?merk|merk|mitbek|mitkrieg|mitgekriegt|(?:ge|weiter)?sag"
    r"|erzaehl|sehen|seht|sieht|ahn)"
    r"|\b(?:weiss|ahn\w*) (?:\w+ ){0,3}nichts\b|\bsag\w* (?:\S+ ){0,3}nichts?\b"
    r"|\b(?:bekomm|krieg)\w* (?:\S+ ){0,3}nichts? (?:\S+ )?mit\b"
)
_WHOSE: Final = r"(?:mein|dein|eue?r|unser|sein|ihr)(?:e[rnm]?)?"
_PARENT_WORDS: Final = (  # a parent, whoever is listed
    rf"{_WHOSE} (?:\w+e[nr]? )?(?:frau|mann)|(?:ehefrau|ehemann|partner(?:in)?)s?"
    r"|(?:mam[ai]|pap[ai]|mutt(?:i|ern?)|vat(?:i|er))s?|schatz(?:e?s|is?)?|(?<!am )liebste[mnrs]?"
    r"|(?:ihr|uns) beiden?|elternteil\w*|fuereinander|gegenseitig"
)
_ALL_PARENTS: Final = r"euch|muettern?|vaetern?|(?<!liebe )(?<!andere )(?<!anderen )eltern"  # a letter speaks to them
_NEVER_ALONE: Final = re.compile(rf"frau|herr|familie|{_WHOSE}")  # as the first word of a name
_NO_FIRST_NAME: Final = frozenset("frau herr dr prof med von van de der den zu zum zur".split())
_RECEIVERS: Final = re.compile(r"Fw{0,3}[PNU](?:A[Fw]{0,3}[PNU])*")  # "für Mika und noch für seinen Papa"
_DAY_OF_ONE: Final = re.compile(  # with a parent in the same text
    r"(?<!kinder)geburtstag|namenstag|ehrentag|party|feier(?!tag)|fest(?:e[sn]?|s)?\b|jubilaeum|\bgeb \."
    r"|\b(?:wird|werde\w*|wurde\w*) [0-9]|(?<!\bbi)s [1-9][0-9] \.(?! [0-9])"  # "wird 40", "Erikas 40."
)
_DAY_OF_BOTH: Final = re.compile(r"hochzeitstag|jahrestag|kennenlerntag|valentin")
_WEDDING: Final = re.compile(
    r"\w+hochzeit|\b(?:silbern|golden)\w* hochzeit|hochzeitsjub"
)  # unless it is that of others
_DAY_OF_MOTHERS: Final = re.compile(r"muttertag|vatertag|geburtstag (?:von )?(?:der|des|dem|vom) (?:frau|mann)")
_PARENTS_DAY: Final = re.compile(rf"{_DAY_OF_MOTHERS.pattern}|{_DAY_OF_BOTH.pattern}")  # without a name too
_ANYBODY: Final = re.compile(rf"[dm]ich|[dm]ir|frau|herrn?|mann|beiden?|{_WHOSE}")  # "für dich": may be a parent


def _fold(text: str) -> str:
    """One spelling: no case, ä as ae, ß as ss, no accents."""
    text = text.casefold().replace("ä", "ae").replace("ö", "oe").replace("ü", "ue")
    return "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))


def _tokens(text: str) -> list[str]:
    return _TOKEN.findall("".join(c for c in unicodedata.normalize("NFC", text) if not unicodedata.combining(c)))


def _surname(name: str) -> str:
    """ "Muster" in "Erika Muster" and in "Muster, Erika"."""
    words = _tokens(name.partition(",")[0])
    return _fold(words[-1]) if words else ""


class _Text:
    """One text as marks: P a parent, N somebody else on the list, G a word for a present, F "für", A "und" or a comma,
    S a full stop and the like, w any other word, U an unknown one while a parent is missing on the list.

    `who` has the parents a P may be, empty if the word does not say. A U may be a parent as well.
    """

    def __init__(self, marks: Sequence[tuple[str, frozenset[Name]]], folded: str) -> None:
        self.kinds = "".join(kind for kind, _ in marks)
        self.who = [who for _, who in marks]
        self.folded = folded

    def parents(self) -> list[frozenset[Name]]:
        return [who for kind, who in zip(self.kinds, self.who, strict=True) if kind in "PU"]

    def receivers(self) -> list[frozenset[Name]]:
        """The parents in a list behind "für"."""
        lists = _RECEIVERS.finditer(self.kinds)
        return [self.who[i] for m in lists for i in range(*m.span()) if self.kinds[i] in "PU"]

    def is_for_somebody_else(self) -> bool:
        """One present, and behind its receiver no parent and no unknown word: "Jonas holt das Geschenk für Mika"."""
        return re.fullmatch(r"[^GU]*Gw{0,2}FN[^GPU]*", self.kinds) is not None and not self.receivers()

    def is_for_a_parent(self) -> bool:
        """A word for a present, a "für" and a parent, anywhere: the code does not work out who belongs to what."""
        return {"G", "F"} <= set(self.kinds) and bool(self.parents())


class _Reader:
    """Knows the names of the family. With a parent missing on the list any unknown word may be that parent."""

    def __init__(self, names: Sequence[Name]) -> None:
        self.parents = tuple(n for n in names if n.rolle.casefold() == "elternteil")
        self.theirs: dict[str, set[Name]] = {}  # how a parent is called
        self.others: set[str] = set()  # and how everybody else is
        surnames = Counter(_surname(n.name) for n in names)
        for n in self.parents:
            surname = _surname(n.name)
            spoken = {" ".join(map(_fold, _tokens(form))) for form in (n.name, *n.spitznamen)}
            for title in ("frau", "herr", "herrn"):  # a parent, but the list does not say who is a woman
                self.theirs.setdefault(f"{title} {surname}", set())
            first = {_fold(w) for w in _tokens(n.name) if w.isalpha()} - _NO_FIRST_NAME
            for one in spoken | (first - {surname} if surnames[surname] > 1 else first):
                self.theirs.setdefault(one, set()).add(n)
        for n in names:
            for form in filter(None, map(_tokens, (n.name, *n.spitznamen)) if n not in self.parents else ()):
                words = [_fold(w) for w in form]
                self.others.add(" ".join(words))
                if not _NEVER_ALONE.fullmatch(words[0]) and words[0].removesuffix("s") not in self.theirs:
                    self.others.add(words[0])  # but "Erikas Mutter" does not make "Erikas" somebody else
        self.theirs.pop("", None)
        forms = sorted({*self.theirs, *self.others}, key=len, reverse=True)
        listed = "|".join(map(re.escape, forms)) or r"(?!)"
        parent = "|".join(map(re.escape, self.theirs)) or r"(?!)"
        self._mark = re.compile(
            rf"(?<!\S)(?:(?P<w>(?:familie|eltern) von (?:{parent})s?)|(?P<listed>{listed})s?|(?P<P>{_PARENT_WORDS})"
            rf"|(?P<E>{_ALL_PARENTS})|(?P<G>{_PRESENT})|(?P<F>fuer)|(?P<A>und|oder|sowie|[,&+/])"
            r"|(?P<S>[.!?\n])|\S+)(?!\S)"
        )

    def read(self, *texts: str, letter: bool = False, strict: bool = False) -> _Text:
        """In a letter "Eltern" and "euch" are those it is written to, and count only behind "für". `strict`: every
        unknown word may be a parent, however many are listed."""
        tokens = [t for text in texts for t in (*_tokens(text), "!")]  # each text ends a sentence
        folded = [_fold(t) for t in tokens]
        starts = {}
        at = 0
        for i, word in enumerate(folded):
            starts[at] = i
            at += len(word) + 1
        joined = " ".join(folded)
        marks: list[tuple[str, frozenset[Name]]] = []
        for m in self._mark.finditer(joined):
            kind, form, who = m.lastgroup, m["listed"], frozenset[Name]()
            if kind == "listed":
                kind = "P" if form in self.theirs or re.fullmatch(_PARENT_WORDS, form) else "N"
                if form not in self.others:  # shared with somebody else: moss cannot say who is meant
                    who = frozenset(self.theirs[form])
            elif kind is None:
                kind = "U" if self._may_be_a_parent(tokens, starts[m.start()], strict) else "w"
            marks.append((kind, who))
            if kind == "G" and re.match(r"mam[ai]|pap[ai]|partner", m[0]):  # "Papageschenk"
                marks.append(("P", who))
        kinds = "".join(kind for kind, _ in marks).replace("E", "P")
        behind = {i for m in _RECEIVERS.finditer(kinds) for i in range(*m.span())}
        for i, (kind, who) in enumerate(marks):
            if kind == "E":
                marks[i] = ("w" if letter and i not in behind else "P", who)
        return _Text(marks, joined)

    def _may_be_a_parent(self, tokens: Sequence[str], i: int, strict: bool) -> bool:
        before = tokens[i - 1]  # in front of the first word that is the last "!"
        named = _fold(before) in ("frau", "herr", "herrn") or not is_known(tokens[i], not before[0].isalnum())
        named = named or (strict and _ANYBODY.fullmatch(_fold(tokens[i])))
        return bool(named) and tokens[i][0].isalpha() and (strict or len(self.parents) < 2)


def _named(text: _Text, claim: str, parents: Sequence[Name]) -> Receivers:
    """For whom a present is that has to be kept private. In doubt nobody is named: moss may only tell the giver."""
    claimed = {p for p in parents if p.name == claim}
    if claim == _BOTH_PARENTS:
        return tuple(parents) if len(parents) > 1 else UNCLEAR
    if any(len(who) != 1 for who in text.parents()):
        return UNCLEAR  # "Mama" or "Frau Muster", and moss does not know which of them that is
    named = set().union(*text.receivers())
    everybody = set().union(*text.parents())
    if not claimed and named == everybody:
        claimed = named  # the text alone: whoever stands behind "für", if no other parent is in it
    if named - claimed or (everybody and not everybody & claimed):
        return UNCLEAR
    return tuple(p for p in parents if p in claimed)


def gift_for(texts: Sequence[str], names: Sequence[Name]) -> Receivers:
    """Is this a present for a parent, and for whom? Only for words that Claude was never asked about.

    None: both parents may read it. The parents: they are named as the receivers. `UNCLEAR`: private too, and moss
    cannot say for whom. With a word for a present only "Geschenk für Mika" is shared: one "für", right behind it
    somebody else on the list, no parent anywhere, and after it no name, unknown word or second present. What Claude has
    answered belongs into `claimed_gift`.
    """
    reader = _Reader(names)
    text = reader.read(*texts, strict=True)
    if "G" in text.kinds:
        shared = re.fullmatch(r"[^FPU]*FN[^FPUNG]*", text.kinds) and _whose_day(reader, [text]) is None
    else:
        shared = not (text.parents() and _SECRET.search(text.folded))
    return None if shared else _named(text, _NOT_CLEAR, reader.parents)


def claimed_gift(texts: Sequence[str], names: Sequence[Name], claim: str, day: Sequence[str] = ()) -> Receivers:
    """The same for a part of an answer of Claude: `claim` is its `geschenk_fuer`, with the name of the parent back.

    A word for a present is shared only if Claude says that somebody else gets it, and no parent stands in the part, or
    somebody else stands right behind "für". Any other claim beside such a word keeps it private. `day` are the texts
    that may name a parent's own day: there no present is shared.
    """
    reader = _Reader(names)
    text = reader.read(*texts)
    return _on_the_day(_whose_day(reader, [reader.read(*day)]), text, _judged(reader, text, claim))


def _judged(reader: _Reader, text: _Text, claim: str) -> Receivers:
    if claim in (_NO_PRESENT, _SOMEBODY_ELSE) and "G" not in text.kinds:
        return None
    if claim == _SOMEBODY_ELSE and not _PARENTS_DAY.search(text.folded):
        if not text.parents() or text.is_for_somebody_else():
            return None
    return _named(text, claim, reader.parents)


def _whose_day(reader: _Reader, texts: Iterable[_Text]) -> frozenset[Name] | None:
    """The parents whose own day one of these texts names; empty if moss cannot say whose, None if there is no such day.

    A parent and a birthday or a feast in one text are enough, whoever celebrates: then only the giver may know.
    """
    found: set[frozenset[Name]] = set()
    for text in texts:
        who = text.parents()
        if _DAY_OF_BOTH.search(text.folded) or (_WEDDING.search(text.folded) and (who or "N" not in text.kinds)):
            found.add(frozenset(reader.parents))
        elif _DAY_OF_MOTHERS.search(text.folded) or (who and _DAY_OF_ONE.search(text.folded)):
            found.add(who[0] if len(set(who)) == 1 else frozenset())
    if not found:
        return None
    return found.pop() if len(found) == 1 else frozenset()


def _on_the_day(whose: frozenset[Name] | None, part: _Text, gift: Receivers) -> Receivers:
    """On a parent's own day no present is shared, and only a present for this parent has a named receiver."""
    if whose is None or (gift is None and "G" not in part.kinds):
        return gift
    return gift if gift is not None and whose.issuperset(gift) else UNCLEAR


def _part_gifts(whose: frozenset[Name] | None, parts: Sequence[tuple[_Text, Receivers]]) -> list[Receivers]:
    """The parts of one plan. On a parent's day one present makes each part private that names them ("ablenken")."""
    marks = [_on_the_day(whose, text, gift) for text, gift in parts]
    if whose is None or not any(gift is not None for gift in marks):
        return marks

    def names_them(text: _Text) -> bool:
        return any(not whose or not who or who & whose for who in text.parents())

    return [
        UNCLEAR if gift is None and names_them(text) else gift for (text, _), gift in zip(parts, marks, strict=True)
    ]


def _whole_gift(
    reader: _Reader, title: _Text, order: Sequence[_Text], letter: _Text, claim: str, whose: frozenset[Name] | None
) -> tuple[Receivers, Why | None]:
    """Is the whole plan a present, and what says so? If not, its parts are judged one by one.

    Wide on purpose: a private plan stays with the one who wrote, who can share it. `order` has the answers and the
    title from the calendar too.
    """
    said = (*order, letter)
    with_parent = [text for text in said if text.parents()]
    receivers = _on_the_day(whose, title, _judged(reader, title, claim))
    why: Why
    if receivers is not None:
        why = "claude" if claim not in (_SOMEBODY_ELSE, _NO_PRESENT) else "title"
    elif with_parent and any(_SECRET.search(text.folded) for text in said):
        receivers, why = _named(with_parent[0], claim, reader.parents), "secret"
    elif about := [text for text in said if text.is_for_a_parent()]:
        receivers, why = _named(about[0], claim, reader.parents), "letter" if about[0] is letter else "order"
    else:
        return None, None
    # what was written names the receiver, or nobody is named: a wrong number would tell the one who gets the present
    texts = [text for text in said if "G" in text.kinds or _SECRET.search(text.folded)]
    named = {who for text in texts for who in text.receivers() or text.parents()}
    if texts and named != {frozenset({p}) for p in receivers}:
        return UNCLEAR, why
    return receivers, why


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


_OPEN_QUESTIONS: Final = "Offene Fragen klären"  # the step of an extension that has only questions


def _is_health(names: Sequence[Name], *texts: str) -> bool:
    """One entry is judged as a whole: "Bei Dr. Huber anrufen" is health because a day belongs to it."""
    return privacy.is_health("\n".join(texts), names)


def read_plan(back: Mapping[str, Any], subject: Subject, names: Sequence[Name], today: date) -> Thought | None:
    """The plan in an answer of "durchdenken" (from `bring_back`), or None if none is left that may be stored.

    A bad step or question, and one about health, is dropped and counted; health in the title or the occasion costs the
    plan, in "warum jetzt" only that. The day and the occasion of the subject stay, whatever Claude says.
    """
    title = _stored(back["titel"], 100)
    occasion = _stored(back["anlass"] if subject.occasion is None else entry_title(subject.occasion), 100)
    target: date | None = subject.day or back["zieltag"]
    if title is None or occasion is None or target is None:
        return None
    end = subject.last_day if subject.last_day is not None and subject.last_day > target else None
    head = (title, occasion, day_text(target, end))
    why_now = _stored(back["warum_jetzt"]["text"], 500) or ""
    if _is_health(names, *head, why_now):
        why_now = ""
    given = given_days(subject, today)
    reader = _Reader(names)
    headline = reader.read(title, occasion)
    order = [reader.read(text) for text in (subject.order, *subject.answers, subject.occasion or "")]
    letter = reader.read(subject.letter, letter=True)
    whose = _whose_day(reader, (headline, *order, letter))
    whole, why_private = _whole_gift(reader, headline, order, letter, back[_GIFT_FIELD], whose)
    parts: list[tuple[_Text, Receivers]] = []  # the reason, the steps, the questions

    def judge(text: str, claim: str) -> None:
        part = reader.read(text)
        parts.append((part, _judged(reader, part, claim)))

    judge(why_now, back["warum_jetzt"][_GIFT_FIELD])

    steps: list[tuple[Step, int | None, str]] = []
    for raw in back["schritte"]:
        text, day = raw["text"], raw["tag"]
        if _step_fits(text, day, end or target, today) and not _is_health(names, *head, text, day_text(day)):
            step = Step(memory._text(text, 200), day, day in given, "open")
            steps.append((step, raw["ersetzt"], raw[_GIFT_FIELD]))
    steps = steps[: memory.MAX_STEPS]
    dropped_steps = len(back["schritte"]) - len(steps)

    questions: list[tuple[str, str]] = []
    for raw in back["fragen"]:
        text = _stored(raw["text"], 3000)
        if text is not None and not _is_health(names, *head, text):
            questions.append((text, raw[_GIFT_FIELD]))
    questions = questions[: memory.MAX_QUESTIONS]
    while len("\n".join(text for text, _ in questions)) > 3000:
        questions.pop()

    if subject.confirmed and questions and not steps:
        steps.append((Step(_OPEN_QUESTIONS, end or target, False, "open"), None, _NO_PRESENT))
    for step, _, claim in steps:
        judge(step.text, claim)
    for text, claim in questions:
        judge(text, claim)
    marks = _part_gifts(whose, parts)
    if whole is None and marks[0] is not None:
        why_now = ""  # both parents read it
    plan = Plan(
        title,
        _KINDS[back["art"]],
        occasion,
        target,
        end,
        target in given,
        subject.origin,
        tuple(step for step, _, _ in steps),
        questions=tuple(text for text, _ in questions),
    )
    if not valid(plan, today) or _is_health(names, *plan_texts(PROPOSED, plan)):
        return None
    return Thought(
        plan,
        whole,
        tuple(marks[1 : 1 + len(steps)]),
        tuple(marks[1 + len(steps) :]),
        tuple(number for _, number, _ in steps),
        why_now,
        dropped_steps,
        len(back["fragen"]) - len(questions),
        why_private,
    )


def read_ideas(
    back: Mapping[str, Any], known: Mapping[int, Known], calendar: Sequence[Event], names: Sequence[Name], today: date
) -> tuple[tuple[Idea, ...], Mapping[str, int]]:
    """The ideas in an answer of "wochenausblick" that stay, and how many fell away for which reason.

    `known` has the plans under the numbers of their texts. A repeat takes none of the three places, and neither does
    the same idea a second time. A birthday in the `calendar` on the day of the idea counts like one in its title.
    """
    kept: list[Idea] = []
    dropped: Counter[str] = Counter()
    for raw in back["ideen"]:
        title, occasion, day = _stored(raw["titel"], 100), _stored(raw["anlass"], 100), raw["zieltag"]
        why_now = _stored(raw["warum_jetzt"], 500) or ""
        if title is None or occasion is None or day is None or day < today:
            dropped["invalid"] += 1
            continue
        if _is_health(names, title, occasion, day_text(day), why_now):
            dropped["health"] += 1
            continue
        days = [title, occasion, *(e.title for e in calendar if e.day <= day <= (e.last_day or e.day))]
        gift = claimed_gift((title, occasion, why_now), names, raw[_GIFT_FIELD], day=days)
        idea = Idea(title, occasion, _KINDS[raw["art"]], day, why_now, raw["gleich_wie"], gift)
        # only the same title: two ideas for one occasion are two
        before = {-n: Known(k.title, k.occasion, k.day, None, "planned") for n, k in enumerate(kept, 1)}
        if is_repeat(idea, {**known, **before}):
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
        if new.series:
            return any(abs(new.day - k.day) < HALF_YEAR for k in same)
        return any(new.day <= (k.last_day or k.day) and k.day <= (new.last_day or new.day) for k in same)
    near = {n: k for n, k in known.items() if abs(new.day - k.day) < HALF_YEAR}
    # the numbers of the texts begin with 1; the keys below that are only for the code
    return new.same_as in {n for n in near if n > 0} or any(
        title == _key(k.title)
        or (k.standing in ("proposed", "rejected", "expired") and _key(new.occasion) == _key(k.occasion))
        for k in near.values()
    )


def is_stored_birthday(entry: Event, names: Sequence[Name]) -> bool:
    """Is this the birthday of somebody in the list, on the stored day? The code finds those without Claude."""
    words = {_fold(w) for w in _tokens(entry.title)}
    return any("geburtstag" in w for w in words) and any(
        n.geburtsdatum is not None
        and (n.geburtsdatum.day, n.geburtsdatum.month) == (entry.day.day, entry.day.month)
        and any(_fold(w).removesuffix("s") in {x.removesuffix("s") for x in words} for w in _tokens(n.name))
        for n in names
    )


def event_text(label: str, event: Event) -> str:
    if event.count == 1:
        return titled(label, event.title, event.day, event.last_day)
    distance = "mehrmals in der Woche" if event.every is None else f"im Abstand von {event.every} Tagen"
    return f"{label}: {event.title}, {event.count} Termine {distance}, der nächste am {day_text(event.day)}"


def _grid(days: Sequence[date]) -> tuple[set[date], int | None]:
    """The days on the grid of the first three in the same distance, and that distance. A gap in between is fine."""
    gaps = [(b - a).days for a, b in zip(days, days[1:], strict=False)]
    for i, (one, two) in enumerate(zip(gaps, gaps[1:], strict=False)):
        if one == two:
            return {d for d in days if (d - days[i]).days % one == 0}, one
    return set(), None


def _in_a_row(spans: Iterable[tuple[date, date]]) -> list[tuple[date, date]]:
    """Days and periods that touch become one period."""
    found: list[tuple[date, date]] = []
    for first, last in sorted(spans):
        if found and (first - found[-1][1]).days <= 1:
            found[-1] = (found[-1][0], max(found[-1][1], last))
        else:
            found.append((first, last))
    return found


def merged(entries: Iterable[CalendarEntry], today: date) -> list[Event]:
    """Calendar entries as things to think about, the next day first. What is over is left out.

    The same title on days in a row is one period. The same title at least three times in the same distance is one
    series, on one weekday or on several; its day is the next one. Everything else stays single, also two days on which
    the Kita is closed. Entries of the last half year belong into `entries`: they show that the last dates of a course
    are still the course, so a rejected one stays rejected.
    """
    groups: dict[str, list[CalendarEntry]] = {}
    for entry in entries:
        groups.setdefault(_key(entry.title) or entry.title, []).append(entry)
    events: list[Event] = []
    for group in groups.values():
        group.sort(key=lambda e: e.day)
        title = group[0].title
        spans = {(e.day, max(e.day, e.last_day or e.day)) for e in group}
        # an extra date beside a weekly one is no period yet, three days in a row are
        long = [(a, b) for a, b in _in_a_row(spans) if (b - a).days > 1]
        single = sorted(a for a, b in spans if a == b and not any(x <= a <= y for x, y in long))
        rows = [row for n in range(7) if (row := _grid([d for d in single if d.weekday() == n]))[0]]
        if not rows:
            alone = [a for a, b in _in_a_row(spans) if a == b]
            rows = [row for row in [_grid(alone)] if row[0]]
        series = set().union(*(days for days, _ in rows))
        if ahead := [d for d in series if d >= today]:
            every = rows[0][1] if len(rows) == 1 else None
            events.append(Event(min(ahead), None, title, len(ahead), every, series=True))
        rest = _in_a_row(span for span in spans if span[0] not in series or span[0] != span[1])
        events += [Event(a, None if a == b else b, title) for a, b in rest if b >= today]
    return sorted(events, key=lambda e: e.day)
