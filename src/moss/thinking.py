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
from math import gcd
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
# neither in "3 bis 4.5" nor in front of a noun or a unit: "ab 1.5 Stunden", "bis 4.5 kg".
_BARE: Final = re.compile(
    r"(?<![0-9]\s)\b(?:bis|am|zum|vom|ab|den|spätestens)\s+(?:(?:mon|diens|donners|frei|sams|sonn)tag,?\s+|mittwoch,?\s+)?"
    r"(?P<day>[0-9]{1,2})\.(?P<month>[0-9]{1,2})"
    r"(?![0-9.]|[,:][0-9]|\s*(?:(?-i:[A-ZÄÖÜ])|(?:uhr|h|k?g|[ckm]?m|m?l|qm|mal)\b|[€%$°]))",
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
# The rule stands on its head: a word for a present anywhere is a present between the parents, unless the texts prove
# another receiver. So a sentence nobody thought of is kept from both, not told to both.

_TOKEN: Final = re.compile(r"[^\W\d_]+|[^\w\s]|[\d_]+|\n")
_NO_GIFT: Final = re.compile(r"(?:ein|aus|nach)(?:ge)?schenk|.*schenkel|ueberraschend|glueckwunsch|wunschtermin")
_GIFT: Final = re.compile(r".*?(schenk|ueberrasch|gutschein|praesent(?!ation|ier))")
_WISH: Final = re.compile(r".*?(?:wunsch|wuensch)")  # counts only if a parent may be meant


def _set(words: str) -> frozenset[str]:
    return frozenset(words.split())


_AND: Final = _set("und oder sowie & + /")
_STOPS: Final = _set(". , ; : ! ? ( ) … – — -") | {"\n"}
_ALL_PARENTS: Final = _set("eltern beide beiden")
_EACH_OTHER: Final = _set("fuereinander einander gegenseitig")
_THEIR_DAY: Final = re.compile(r"hochzeitstag|jahrestag|kennenlerntag|valentin")
_DAY_OF_ONE: Final = re.compile(r"muttertag|vatertag")
_FOR_TWO: Final = re.compile(r"zweit$|zweisam")  # one of them plans it for the other
# may be a parent, whoever is listed
_MAYBE: Final = _set(
    "mama mami mutti mutter muttern papa papi vati vater vatern frau mann ehefrau ehemann ehepartner ehepartnerin "
    "gatte gattin partner partnerin freund freundin liebste liebster liebsten schatz schatzi geburtstagskind"
)
_PRONOUNS: Final = _set("dich mich ihn sie euch uns jemand jemanden wen")  # behind "für"
_KIN: Final = _set("oma opa onkel tante sohn tochter kind enkel enkelin")  # with a first name: not the parent
_TITLES: Final = _set("frau herr herrn familie")
_OTHERS: Final = re.compile(
    r"kind(?:er|ern|es)?|soehnen?|toechtern?|oma|opa|omas|opas|sohn|tochter|enkel|grosseltern|schwiegereltern|tanten?|"
    r"onkel|erzieher(?:in|innen|n)?|lehrer(?:in|innen|n)?|trainer(?:in)?|kita|freunden?|freundinnen|gaesten?|gast|"
    r"nachbarn?|nachbarin(?:nen)?|kolleg(?:e|en|in|innen)|brautpaar"
)
_FEASTS: Final = _set(
    "geburtstag kindergeburtstag geburtstagsfeier geburtstagsparty namenstag einschulung taufe kommunion konfirmation "
    "hochzeit abschied abschiedsfeier"
)
_NEUTRAL: Final = _FEASTS | _set(
    "feier fest party weihnachten weihnachtsfest heiligabend nikolaus advent adventskalender ostern schulanfang uhr "
    "euro "
    "montag dienstag mittwoch donnerstag freitag samstag sonntag januar februar maerz april mai juni juli august "
    "september oktober november dezember"
)
_BESIDE_A_FEAST: Final = _set("der die das den des dem von vom bei unser unsere unserer feiern planen vorbereiten")
_GETS: Final = _set("bekommt bekommst bekommen kriegt kriegst kriegen erhaelt erhalten")
_WHO_GETS: Final = _set("du er sie ihr wir ich")  # "sie bekommt auch eins"
_GIVES: Final = _set(
    "besorgt holt kauft bringt bestellt sucht bastelt packt verpackt organisiert bezahlt uebernimmt kuemmert schenkt"
)
# may stand between "für Mika" and the word for the present; "für Mika kochen wegen der Überraschung" proves nothing
_BETWEEN: Final = re.compile(
    r"ein(?:e|en)?|d(?:er|ie|as|en|em)|mit|in|im|am|auch|noch|schon|gemeinsam|zusammen|zwei|drei|"
    r"(?:klein|schoen|gross|passend|neu)(?:e|es|en)"
)
# begin a sentence with a capital letter and are never a name
_SMALL: Final = _set(
    "was das der die den dem ein eine einen wer wie wo wann welche welches welcher soll sollen sollte habt hat haben "
    "ist sind gibt es alles etwas als falls bis mit von nach vor bei im in am an zum zur noch schon wenn dann auch ihr"
)
_FAR: Final = 4  # so many small words may stand between a receiver and the word for the present


def _fold(text: str) -> str:
    """One spelling: no case, ä as ae, ß as ss, no accents."""
    text = text.casefold().replace("ä", "ae").replace("ö", "oe").replace("ü", "ue")
    return "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))


def _tokens(text: str) -> list[str]:
    """Words, marks and line ends, as typed. Marks above and below letters fall away, as they do in the store."""
    return _TOKEN.findall("".join(c for c in clean(text) if not unicodedata.combining(c)))


@dataclass(frozen=True, slots=True, repr=False)
class _Mark:
    """What one word is, or several: "Mika Muster" is one mark."""

    kind: str  # gift wish parent maybe all other stranger neutral pronoun and stop word
    word: str
    who: int = -1  # the parent, as a place in the list of the parents
    genitive: bool = False
    feast: bool = False
    stem: str = ""  # of a word for a present
    personal: bool = False  # "Papageschenk"
    verb: bool = False  # "überraschen": whom, says the sentence and not the word


class _People:
    """Whom a word names: a parent, somebody who is certainly none, or a stranger."""

    def __init__(self, names: Sequence[Name]) -> None:
        self.parents = [n for n in names if n.art.casefold() == "person" and n.rolle.casefold() == "elternteil"]
        self.complete = len(self.parents) > 1
        self.whole: dict[tuple[str, ...], set[int]] = {}  # names of several words
        self.single: dict[str, set[int]] = {}  # -1 is somebody else
        self.surnames: set[str] = set()  # of the parents
        self.told: set[str] = set()  # strangers of whom the texts say that they are no parent
        for n in names:
            who = self.parents.index(n) if n in self.parents else -1
            for form in (n.name, *n.spitznamen):
                words = tuple(_fold(w) for w in _tokens(form) if w[0].isalpha())
                if len(words) > 1:
                    self.whole.setdefault(words, set()).add(who)
                if who >= 0 and len(words) > 1:
                    self.surnames.add(words[-1])
                    words = words[:-1]
                for word in words:
                    self.single.setdefault(word, set()).add(who)
        self.longest = max(map(len, self.whole), default=1)

    def is_stranger(self, token: str) -> bool:
        return self._one(token).kind == "stranger"

    def _one(self, token: str) -> _Mark:
        word = _fold(token)
        if word in _AND:
            return _Mark("and", word)
        if not token[0].isalpha():
            return _Mark("stop" if token in _STOPS else "word", word)
        for bare in dict.fromkeys((word, word.removesuffix("s"))):  # "Erikas Geschenk"
            owners = self.single.get(bare)
            if owners is not None and bare not in self.surnames:
                kind = "other" if owners == {-1} else "parent" if len(owners) == 1 else "maybe"
                return _Mark(kind, word, min(owners) if kind == "parent" else -1, word.endswith("s"))
        if word in _ALL_PARENTS:
            return _Mark("all", word)
        if word.removesuffix("s") in _MAYBE | self.surnames:
            return _Mark("maybe", word, genitive=word.endswith("s"))
        if _OTHERS.fullmatch(word) or word.removesuffix("s") in self.told:
            return _Mark("other", word, genitive=word.endswith("s"))
        if not _NO_GIFT.match(word):
            if found := _GIFT.match(word):
                personal = word.startswith(
                    tuple(_MAYBE | _ALL_PARENTS | {w for w, who in self.single.items() if max(who) >= 0})
                )
                verb = token[0].islower() and word.startswith(("ueberrasch", "beschenk"))
                return _Mark("gift", word, stem=found[1], personal=personal, verb=verb)
            if _WISH.match(word):
                return _Mark("wish", word)
        if word.removesuffix("s") in _NEUTRAL:
            return _Mark("neutral", word, feast=word.removesuffix("s") in _FEASTS)
        if word in _PRONOUNS:
            return _Mark("pronoun", word)
        return _Mark(
            "stranger" if token[0].isupper() and word not in _SMALL else "word", word, genitive=word.endswith("s")
        )

    def tell_apart(self, tokens: Sequence[str]) -> None:
        """With both parents listed "Frau Sommerfeld", "Hochzeit Sommerfeld", "Kindergeburtstag bei Paul" name none."""
        for i, token in enumerate(tokens):
            word = _fold(token)
            if word in _TITLES or word in ("hochzeit", "kindergeburtstag"):
                at = i + 1
                if word not in _TITLES and at < len(tokens) and tokens[at] in ("von", "bei", "der", "des"):
                    at += 1
                if self.complete and at < len(tokens) and self.is_stranger(tokens[at]):
                    self.told |= {_fold(tokens[at]), _fold(tokens[at]).removesuffix("s")}

    def marks(self, tokens: Sequence[str]) -> list[_Mark]:
        folded = [_fold(t) for t in tokens]
        found: list[_Mark] = []
        i = 0
        while i < len(tokens):
            mark, length = self._at(tokens, folded, i)
            i += length
            if mark.kind in ("parent", "other") and i < len(tokens) and folded[i] in self.surnames:  # "Miki Muster"
                i += 1
            found.append(mark)
        return found

    def _at(self, tokens: Sequence[str], folded: Sequence[str], i: int) -> tuple[_Mark, int]:
        for length in range(self.longest, 1, -1):
            words = tuple(folded[i : i + length])
            for last in (words[-1], words[-1].removesuffix("s")):
                owners = self.whole.get((*words[:-1], last))
                if owners is not None:
                    kind = "other" if owners == {-1} else "parent" if len(owners) == 1 else "maybe"
                    return _Mark(kind, words[-1], min(owners), words[-1].endswith("s")), length
        if i + 1 < len(tokens):
            after = self._one(tokens[i + 1])
            if folded[i] in _TITLES and after.word.removesuffix("s") in self.told:
                return _Mark("other", after.word, genitive=after.genitive), 2
            if folded[i] in _KIN and tokens[i + 1][0].isupper() and after.kind in ("parent", "maybe", "stranger"):
                if after.word not in _MAYBE:  # "Opa Jonas", and not "Kind, Mama"
                    return _Mark("other", after.word, genitive=after.genitive), 2
            if folded[i] in ("familie", "freunde", "verwandten") and folded[i + 1] == "von" and i + 2 < len(tokens):
                if self._one(tokens[i + 2]).kind == "parent":  # "die Familie von Jonas" is not Jonas
                    return _Mark("other", folded[i]), 3
            if folded[i] in ("beide", "beiden") and after.kind == "other":  # "die beiden Kinder"
                return _Mark("word", folded[i]), 1
        return self._one(tokens[i]), 1


class _Evidence:
    """What the texts say about who gets a present. Every text is read once, from left to right."""

    def __init__(self, people: _People) -> None:
        self.people = people
        self.gifts: list[tuple[str, bool]] = []  # each word for a present: its stem, and is its receiver named?
        self.receivers: set[frozenset[int]] = set()  # parents named as receivers, one set for each place
        self.mentioned: set[int] = set()  # parents who may be receivers
        self.doubt = False  # somebody may be a receiver, and moss cannot say who
        self.together = False  # "füreinander", the day of the wedding
        self.day_of_one = False
        self.for_two = False
        self.noun = False  # with a parent missing: a noun in a text about a present may be that parent
        self.noun_beside = False  # the same, in the words right around the present or a feast
        self.helper = False  # a parent takes part in something beside the present
        self.wish = False
        self.feast = False  # one text is the feast of somebody known, and of nobody else

    def read(self, marks: Sequence[_Mark]) -> None:
        kinds = [m.kind for m in marks]
        about_gift = "gift" in kinds or "wish" in kinds
        named: set[int] = set()  # places of the words for a present whose receiver is named
        joined: set[int] = set()  # every "und" inside a list of receivers
        settled_for = False
        i = 0
        while i < len(marks):
            behind_gift = marks[i].word == "an" and i > 0 and kinds[i - 1] == "gift"
            to_feast = marks[i].word == "zum" and i + 1 < len(marks) and marks[i + 1].feast
            if marks[i].word == "fuer" or behind_gift or to_feast:
                end, known, clear = self._list(marks, i + 1, joined)
                if not clear and (about_gift or any(kinds[k] == "pronoun" for k in range(i, end))):
                    self.doubt = True
                if known and clear:
                    settled_for = True
                    named |= self._beside(marks, i, end)
                i = max(end, i + 1)
            else:
                i += 1
        for i, mark in enumerate(marks):
            before = marks[i - 1] if i > 0 else None
            after = marks[i + 1] if i + 1 < len(marks) else None
            person = mark.kind in ("parent", "other", "stranger")
            free = before is None or before.word not in ("mit", "bei", "von", "in", "zu", "an")
            if person and after is not None and free:
                if after.kind == "gift" and mark.genitive:  # "Mikas Geschenk"
                    self._gets(mark, named, i + 1)
                elif after.word in _GETS:  # "Mika bekommt ein Geschenk"
                    self._gets(
                        mark, named, next((k for k in range(i + 1, min(i + 7, len(marks))) if kinds[k] == "gift"), None)
                    )
            if after is not None and after.word in _GETS and mark.word in _WHO_GETS:
                self.doubt = True
            if person and before is not None:
                if before.word == "sich" and i > 1 and kinds[i - 2] == "wish":  # "Was wünscht sich Jonas?"
                    self._gets(mark, named, None)
                if mark.kind == "stranger" and before.kind == "gift":  # "Gutschein Anna"
                    self.doubt = True
        self._clauses(marks, joined, named)
        self._feasts(marks)
        if not self.people.complete and "gift" in kinds and not settled_for and "stranger" in kinds:
            self.noun = True
        for mark in marks:
            self.wish |= mark.kind == "wish"
            self.doubt |= mark.personal
            self.together |= mark.word in _EACH_OTHER or _THEIR_DAY.match(mark.word) is not None
            self.for_two |= _FOR_TWO.search(mark.word) is not None
            self.day_of_one |= _DAY_OF_ONE.match(mark.word) is not None

    def _gets(self, mark: _Mark, named: set[int], gift: int | None) -> None:
        if mark.kind == "stranger":
            self.doubt = True
        elif mark.kind == "parent":
            self.receivers.add(frozenset({mark.who}))
        if mark.kind != "stranger" and gift is not None:
            named.add(gift)

    def _list(self, marks: Sequence[_Mark], at: int, joined: set[int]) -> tuple[int, bool, bool]:
        """Behind "für": (where the list of receivers ends, does it name one, is nobody in it a doubt)."""
        receivers: set[int] = set()
        at, known, clear = self._go_on(marks, at, joined, receivers)
        if receivers:
            self.receivers.add(frozenset(receivers))
        return at, known, clear

    def _go_on(self, marks: Sequence[_Mark], at: int, joined: set[int], receivers: set[int]) -> tuple[int, bool, bool]:
        known = False
        small = 0
        while at < len(marks):
            mark = marks[at]
            if mark.kind == "word" and small < _FAR:
                small += 1
                at += 1
                continue
            if mark.kind in ("parent", "all", "other"):
                if mark.kind == "parent":
                    receivers.add(mark.who)
                elif mark.kind == "all":
                    receivers |= set(range(len(self.people.parents)))
                known = True
            elif mark.kind not in ("neutral", "gift"):
                return at, known, False
            at += 1
            if mark.feast:  # "zum Geburtstag von Mika": the list goes on with whose feast it is
                owner = next(
                    (k for k in range(at, min(at + 3, len(marks))) if marks[k].word not in _BESIDE_A_FEAST), at
                )
                if owner > at or (owner < len(marks) and marks[owner].kind in ("parent", "other", "stranger", "maybe")):
                    at = owner
                    continue
            if mark.kind == "other" and at < len(marks) and marks[at].kind in ("other", "neutral"):  # "Mikas Feier"
                at += 1
            if at < len(marks) and marks[at].kind in ("stranger", "maybe"):
                return at, known, False
            if at >= len(marks) or not (marks[at].kind == "and" or marks[at].word == ","):
                return at, known, True
            # does the list go on? only if somebody follows, after a few small words
            ahead = at + 1
            while ahead < min(at + 2 + _FAR, len(marks)) and marks[ahead].kind in ("word", "and"):
                ahead += 1
            if ahead >= len(marks) or marks[ahead].kind not in (
                "parent",
                "all",
                "other",
                "maybe",
                "stranger",
                "pronoun",
            ):
                return at, known, True
            joined.add(at)
            at = ahead
            small = 0
        return at, known, known

    def _beside(self, marks: Sequence[_Mark], start: int, end: int) -> set[int]:
        """The words for a present that this "für" belongs to: only small words and helpers in between."""
        found = set()
        for k in range(start - 1, max(start - 2 - _FAR, -1), -1):  # "Geschenk mit Oma aussuchen für Mika"
            if marks[k].kind == "gift":
                found.add(k)
            if marks[k].kind not in ("word", "other", "neutral") or marks[k].word == "fuer":
                break
        for k in range(end, min(end + 2 * _FAR, len(marks))):  # "Für Mika mit Oma ein Geschenk"
            if marks[k].kind == "gift":
                found.add(k)
            if marks[k].kind not in ("other", "neutral") and not _BETWEEN.fullmatch(marks[k].word):
                break
        return found

    def _clauses(self, marks: Sequence[_Mark], joined: set[int], named: set[int]) -> None:
        """Parents who may be meant, and the words for a present, clause by clause."""
        start = 0
        for end in range(len(marks) + 1):
            if end < len(marks) and (marks[end].kind not in ("stop", "and") or end in joined):
                continue
            clause = marks[start:end]
            with_gift = any(m.kind in ("gift", "wish") for m in clause)
            stranger = any(m.kind == "stranger" for m in clause)
            beside = with_gift or any(m.feast for m in clause)
            self.noun_beside |= stranger and beside and not self.people.complete
            self.doubt |= stranger and any(m.verb for m in clause)
            for i, mark in enumerate(clause):
                if mark.kind == "gift":
                    self.gifts.append((mark.stem, start + i in named))
                if mark.kind not in ("parent", "maybe", "all"):
                    continue
                gives = i == 0 and len(clause) > 1 and clause[1].word in _GIVES and mark.kind != "all"
                if gives and (start == 0 or marks[start - 1].kind == "stop"):  # "Jonas holt das Geschenk ab"
                    continue
                if i > 0 and clause[i - 1].word == "mit" and not with_gift:
                    self.helper = True
                elif mark.kind == "parent":
                    self.mentioned.add(mark.who)
                elif mark.kind == "all" and self.people.complete:
                    self.mentioned |= set(range(len(self.people.parents)))
                else:
                    self.doubt = True
            start = end + 1

    def _feasts(self, marks: Sequence[_Mark]) -> None:
        """ "Geburtstag von Mika": whose feast it is, and whether a sentence is about nothing else."""
        start = 0
        for end in range(len(marks) + 1):
            if end < len(marks) and marks[end].kind != "stop":
                continue
            rest = [m for m in marks[start:end] if m.word not in _BESIDE_A_FEAST and not m.word.isdigit()]
            start = end + 1
            for one, two in zip(rest, rest[1:], strict=False):
                owner = two if one.feast else one if two.feast and one.genitive else None
                if owner is not None and owner.kind == "stranger":
                    self.doubt = True
                elif owner is not None and owner.kind == "parent":
                    self.receivers.add(frozenset({owner.who}))
            whose = [m for m in rest if m.kind in ("other", "parent")]
            children = any(m.word == "kindergeburtstag" for m in rest)
            if len(rest) == len(whose) + 1 and any(m.feast for m in rest) and (whose or children):
                self.feast = True

    def names_somebody(self) -> bool:
        """Is there a present, and with it a parent or somebody unknown? If not, it speaks of presents in general."""
        somebody = self.doubt or self.noun_beside or self.for_two or self.mentioned or self.receivers
        return bool(somebody and (self.gifts or self.wish))

    def verdict(self) -> Receivers:
        doubt = self.doubt or self.noun
        pair = self.together or self.day_of_one or self.for_two
        may_be_a_parent = bool(doubt or pair or self.mentioned or self.receivers)
        if not self.gifts and not (self.wish and may_be_a_parent):
            return None
        proven = {stem for stem, named in self.gifts if named}
        settled = all(named or (not self.helper and (self.feast or stem in proven)) for stem, named in self.gifts)
        if settled and self.gifts and not may_be_a_parent:
            return None
        parents = tuple(self.people.parents)
        if doubt or len(self.receivers) > 1:  # in two places somebody else is named
            return UNCLEAR
        everybody = frozenset(range(len(parents)))
        if self.together and self.people.complete and self.receivers <= {everybody}:
            return parents if self.mentioned in (set(), everybody) else UNCLEAR
        named = next(iter(self.receivers), frozenset[int]())
        if named and settled and self.mentioned <= named:
            return tuple(p for i, p in enumerate(parents) if i in named)
        return UNCLEAR


def gift_for(texts: Sequence[str], names: Sequence[Name], *, order: Sequence[str] = ()) -> Receivers:
    """Is there a present between the parents in what belongs together, and for whom?

    `texts` is what belongs to one part: the step or question with title and occasion, or for the whole plan only those
    two; and what Claude claims as `claimed_gift`. None: no word for a present, or it is proven to be for somebody who
    is no parent, and no parent and no unknown name may be a receiver as well. The parents: they are named as the
    receivers. `UNCLEAR`: everything else. Both of the last are kept from the parent who did not write it.

    `order` is what the parent wrote. If it names a parent or somebody unknown together with a present, everything of
    this plan is about that present. If it speaks of presents in general ("Weihnachten planen, Geschenke besorgen"), the
    plan stays shared, and only the parts with a word for a present are judged.
    """
    people = _People(names)
    own, ordered = [_tokens(text) for text in texts], [_tokens(text) for text in order]
    for one in (*own, *ordered):
        people.tell_apart(one)

    def evidence(*some: list[str]) -> _Evidence:
        found = _Evidence(people)
        for one in some:
            found.read(people.marks(one))
        return found

    if not evidence(*ordered).names_somebody() and evidence(*own).verdict() is None:
        return None
    return evidence(*own, *ordered).verdict()


def claimed_gift(claimed: str | None) -> tuple[str, ...]:
    """What Claude writes into `geschenk_fuer`, as a text for `gift_for`."""
    return (f"Geschenk für {claimed}",) if claimed and claimed.strip() else ()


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
    why_now = _stored(back["warum_jetzt"], 500) or ""
    if _is_health(names, *head, why_now):
        why_now = ""
    order = (subject.order, *subject.answers)
    whole = gift_for((title, occasion), names, order=order)
    if whole is None and gift_for((why_now, title, occasion), names, order=order) is not None:
        why_now = ""  # both parents read it

    steps: list[tuple[Step, Receivers, int | None]] = []
    for raw in back["schritte"]:
        text, day = raw["text"], raw["tag"]
        if _step_fits(text, day, end or target, today) and not _is_health(names, *head, text, day_text(day)):
            step = Step(memory._text(text, 200), day, is_given_date(day, subject, today), "open")
            gift = gift_for((step.text, *claimed_gift(raw["geschenk_fuer"]), title, occasion), names, order=order)
            steps.append((step, gift, raw["ersetzt"]))
    steps = steps[: memory.MAX_STEPS]
    dropped_steps = len(back["schritte"]) - len(steps)

    questions: list[tuple[str, Receivers]] = []
    for raw in back["fragen"]:
        text = _stored(raw["text"], 3000)
        if text is not None and not _is_health(names, *head, text):
            gift = gift_for((text, *claimed_gift(raw["geschenk_fuer"]), title, occasion), names, order=order)
            questions.append((text, gift))
    questions = questions[: memory.MAX_QUESTIONS]
    while len("\n".join(text for text, _ in questions)) > 3000:
        questions.pop()

    if subject.confirmed and questions and not steps:
        steps.append((Step(_OPEN_QUESTIONS, end or target, False, "open"), whole, None))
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
    if not valid(plan, today) or _is_health(names, *plan_texts(PROPOSED, plan)):
        return None
    return Thought(
        plan,
        whole,
        tuple(gift for _, gift, _ in steps),
        tuple(gift for _, gift in questions),
        tuple(number for _, _, number in steps),
        why_now,
        dropped_steps,
        len(back["fragen"]) - len(questions),
    )


def read_ideas(
    back: Mapping[str, Any], known: Mapping[int, Known], names: Sequence[Name], today: date
) -> tuple[tuple[Idea, ...], Mapping[str, int]]:
    """The ideas in an answer of "wochenausblick" that stay, and how many fell away for which reason.

    `known` has the plans under the numbers of their texts. A repeat takes none of the three places, and neither does
    the same idea a second time.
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
        gift = gift_for((title, occasion, why_now, *claimed_gift(raw["geschenk_fuer"])), names)
        idea = Idea(title, occasion, _KINDS[raw["art"]], day, why_now, raw["gleich_wie"], gift)
        before = {-n: Known(k.title, k.occasion, k.day, None, "proposed") for n, k in enumerate(kept, 1)}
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
        if new.count > 1:
            return any(abs(new.day - k.day) < HALF_YEAR for k in same)
        return any(new.day <= (k.last_day or k.day) and k.day <= (new.last_day or new.day) for k in same)
    near = {n: k for n, k in known.items() if abs(new.day - k.day) < HALF_YEAR}
    return new.same_as in near or any(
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


def _weekly(days: Sequence[date]) -> tuple[set[date], int | None]:
    """The same for days on one weekday. Four of them, two weeks apart or less, are a series with gaps."""
    found, every = _grid(days)
    if not found and len(days) > 3 and (days[-1] - days[0]).days <= 14 * (len(days) - 1):
        return set(days), gcd(*((b - a).days for a, b in zip(days, days[1:], strict=False)))
    return found, every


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
        rows = [row for n in range(7) if (row := _weekly([d for d in single if d.weekday() == n]))[0]]
        if not rows:
            alone = [a for a, b in _in_a_row(spans) if a == b]
            rows = [row for row in [_grid(alone)] if row[0]]
        series = set().union(*(days for days, _ in rows))
        if ahead := [d for d in series if d >= today]:
            events.append(Event(min(ahead), None, title, len(series), rows[0][1] if len(rows) == 1 else None))
        rest = _in_a_row(span for span in spans if span[0] not in series or span[0] != span[1])
        events += [Event(a, None if a == b else b, title) for a, b in rest if b >= today]
    return sorted(events, key=lambda e: e.day)
