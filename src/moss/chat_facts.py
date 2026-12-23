"""What the parents tell moss about the family in the chat (part V9): so far only the reading, all pure functions.

- No clock, no database, no network: the day is a parameter, and so is the question whether a text is about health.
- Nothing is guessed. What is not read completely becomes a `Hint`, the example moss shows instead.
- `is_command` and `sentence` decide by the text alone whether a message is for this part. Such a message never goes to
  Claude, readable or not, because the name in it may be one the filter does not know yet.
- What is read is already in the form in which the memory stores it, so what moss shows is what it stores.
"""

import re
import unicodedata
from calendar import monthrange
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Final, Literal

from moss import cli_text, parse, state
from moss.brain import NoReminder, by_code
from moss.memory import Fact, Rhythm, Stock
from moss.scheduler import TZ, in_quiet_hours
from moss.store import Topic
from moss.visible import plain

MAX_SENTENCE: Final = 200  # characters; anything longer goes the normal way (residual V9-R8)
MAX_NAME: Final = 100
MAX_NOTE: Final = 200
MAX_AGE: Final = 120
WEEKLY_AT: Final = time(19, 0)  # a weekly rhythm is reported on the evening before, any other one in the briefing
WEEKLY_LEAD: Final = 1
MONTHLY_LEAD: Final = 14
STOCK_LEAD: Final = 3
STOCK_BUFFER: Final = 3

Command = Literal["hello", "questions", "skip", "end", "useful", "useless"]
Role = Literal["child", "parent", "relative", "other"]


@dataclass(frozen=True, repr=False)
class Detail:
    """Something about a person moss knows already. `name` is None if it answers a question about that person."""

    name: str | None = None
    born_on: date | None = None
    shoe_size: int | None = None
    foot_length_mm: int | None = None
    measured_on: date | None = None


@dataclass(frozen=True, repr=False)
class Found:
    """`own`: the one of `contents` that is the person of the parent who writes ("Ich heiße Jonas"). `street`: the one
    that is the street, because a stored place does not say whether it is a street or a town."""

    contents: tuple[Fact | Rhythm | Stock | Detail, ...]
    own: Fact | None = None
    street: Fact | None = None


@dataclass(frozen=True, repr=False)
class Hint:
    """The example moss shows instead of an entry."""

    text: str


@dataclass(frozen=True, repr=False)
class Knows:
    """`Was weißt du?`, or about whom or what."""

    about: str | None


@dataclass(frozen=True, repr=False)
class ForgetWish:
    """Exactly one of the three. A name is only searched for: it may be one that nobody knows."""

    entry: int | None = None
    reminder: int | None = None
    name: str | None = None


class _Unfit(Exception):
    """This is no name, day or number of the kind that was asked for."""


class _Birthday(Exception):
    """A birthday that is not complete, does not exist or is not possible."""


class _Everyday(Exception):
    """An everyday word where a name should be; `args[0]` is the word."""


# ---- words -------------------------------------------------------------------------------------------------------


def _key(word: str) -> str:
    """The form in which words are compared: "Überspringen!" is "ueberspringen"."""
    low = unicodedata.normalize("NFKC", word).casefold().strip(" .,;:!?()\"'")
    return low.replace("ä", "ae").replace("ö", "oe").replace("ü", "ue")


def _set(words: str) -> frozenset[str]:
    return frozenset(words.split())


_ANIMALS: Final = _set(
    """tier haustier hund huendin welpe katze kater kaetzchen hase kaninchen meerschweinchen hamster vogel wellensittich
    papagei kanarienvogel pferd pony esel fisch goldfisch schildkroete maus ratte huhn hahn ente gans schaf ziege
    schlange gecko echse leguan bartagame frettchen degu chinchilla igel"""
)
_ANIMALS_MANY: Final = _set(
    """tiere haustiere hunde welpen katzen hasen voegel wellensittiche papageien pferde ponys esel fische goldfische
    schildkroeten maeuse ratten huehner enten gaense schafe ziegen schlangen geckos echsen degus chinchillas"""
)
_CHILDREN: Final = _set("kind sohn tochter baby junge maedchen")
_CHILDREN_MANY: Final = _set("kinder soehne toechter babys jungs zwillinge")
_PARENTS: Final = _set("mann frau ehemann ehefrau partner partnerin lebensgefaehrte lebensgefaehrtin")
_CALLED: Final = _set("oma opa omi opi tante onkel")  # what a family puts in front of the name
_RELATIVES: Final = _CALLED | _set(
    """grossmutter grossvater mutter vater mama papa schwester bruder schwager schwaegerin schwiegermutter
    schwiegervater cousin cousine neffe nichte enkel enkelin uroma uropa grosstante grossonkel"""
)
_OTHERS: Final = _set(
    """babysitter babysitterin tagesmutter tagesvater freund freundin nachbar nachbarin patentante patenonkel patenkind
    erzieher erzieherin lehrer lehrerin trainer trainerin kinderfrau aupair"""
)
_INSTITUTION: Final = re.compile(r"kitas?|krippe|hort|gymnasium|\w*(?:krippe|kita|kindergarten|staette|schule|verein)")
_MALE: Final = re.compile(r"hort|gymnasium|\w*(?:garten|verein)")  # "euer", not "eure"
_PRACTICE: Final = re.compile(r"\w*(?:arzt|aerztin|praxis)|hebamme")
_STREET: Final = _set("strasse")
_TOWN: Final = _set("ort stadt dorf wohnort gemeinde")

_POSSESSIVE: Final = r"(?:unser|unsere|unseren|unserem|unserer|unsre|mein|meine|meinen|meinem|meiner)"
_POSSESSED: Final = re.compile(_POSSESSIVE, re.IGNORECASE)
_IS_CALLED: Final = r"(?:hei(?:ß|ss)t|hei(?:ß|ss)en|heist)"
_LEADS: Final = _set(
    """ein eine einen der die das den unser unsere unseren mein meine meinen beide beiden noch auch dann und zwei drei
    vier fuenf sechs sieben acht 2 3 4 5 6 7 8"""
)
# Never part of a name, however it is written: with one of them the text is a sentence or a question.
_NO_NAME: Final = _set(
    """ich du er sie es wir ihr mich dich uns euch mir dir ihm ihn ihnen sich mein meine dein deine sein seine unser
    unsere euer eure ein eine einen einem einer eines kein keine keinen dieser diese dieses das ist sind war waren bin
    bist seid hat haben habe hast hatte hatten wird werden wurde kann koennen koennt muss muessen soll sollen sollte
    wollen moechte moechten darf duerfen gibt geht gehen gehst kommt kommen macht machen brauchen braucht heisst heissen
    wie was wer wen wem wo wann warum wieso weshalb welche welcher welches wohin woher nicht nie nichts dass ob weil
    wenn als aber oder seit dann alleinerziehend schon mal gerade jetzt anders mehr so ja nein man hier dort"""
)
# Small words that belong to a name, but never begin one in lower case.
_PARTICLES: Final = _set("von van de der den dem des di da la le zu zum zur am an im in auf bei und unter ueber ob")
_ABBREVIATED: Final = {*parse._MONTH_ABBR, *parse._MONTH_ALIAS} - {*parse._MONTHS}  # "Jan" is a name
# On their own they are an answer, a greeting or a day, and hardly ever a name (decision D12a).
_EVERYDAY: Final = (
    frozenset(map(_key, parse.DAY_WORDS - _ABBREVIATED))
    | frozenset(map(_key, state._PAUSE_WORDS | state._DONE_WORDS))
    | _set(
        """sonnabend wochenende tag tage woche wochen monat monate jahr jahre hallo hi hey moin servus tschuess tschau
        ciao gruss gruesse gute guten guter lieber liebe danke dank vielen herzlichen schoenen bitte gern gerne hilfe
        start fragen frage ueberspringen schluss ende weiter spaeter bis bald gleich sofort moment dann nachher genau
        passt jo jep jup klar logisch stimmt richtig falsch super toll prima gut schoen perfekt okay alles keine keiner
        keins keinen kein ahnung egal ach naja hm hmm sorry entschuldigung quatsch niemand jemand alle viele mehrere
        nochmal nochmals wirklich vielleicht nuetzlich dabei nichts vergiss merken merke"""
    )
)


def _is_animal(key: str) -> bool:
    return key in _ANIMALS or key in _ANIMALS_MANY


def _group(key: str) -> str | None:
    """What somebody or something called by this noun is in the memory."""
    if _is_animal(key):
        return "animal"
    if key in _CHILDREN or key in _CHILDREN_MANY:
        return "child"
    if key in _PARENTS:
        return "parent"
    if key in _RELATIVES:
        return "relative"
    if key in _OTHERS:
        return "other"
    if _INSTITUTION.fullmatch(key):
        return "institution"
    if _PRACTICE.fullmatch(key):
        return "practice"
    if key in _STREET or key in _TOWN:
        return "place"
    return None


_HINT_OF: Final = {
    "animal": "animal",
    "child": "person",
    "parent": "person",
    "relative": "person",
    "other": "person",
    "institution": "institution",
    "practice": "practice",
    "place": "place",
}


def _sentence_hint(kind: str) -> Hint:
    return Hint(cli_text.SENTENCE_HINTS[kind])


def _clean(text: str) -> str:
    """Line by line as the memory would store it, without empty lines. A line it could not store stays as it is."""
    lines = []
    for line in text.splitlines():
        kept = plain(line)
        lines.append(" ".join((line if kept is None else kept).split()))
    return "\n".join(line for line in lines if line)


def _trim(text: str) -> str:
    """Without signs at the end and at the start: "Filou ist unser Hund! 🙂"."""
    end = len(text)
    while end and not (text[end - 1].isalnum() or text[end - 1] == ")"):
        end -= 1
    start = 0
    while start < end and not (text[start].isalnum() or text[start] == "("):
        start += 1
    return text[start:end]


# ---- names -------------------------------------------------------------------------------------------------------


def _name(raw: str, *, lower: int = 1, explicit: bool = False, digits: bool = False) -> str:
    """The name as it is stored. `lower`: how many words may all be in small letters ("filou").

    `explicit`: the parent wrote "heißt", so an everyday word is a name. `digits`: of a school or a street.
    """
    kept = plain(raw)
    if kept is None or "(" in kept or ":" in kept:
        raise _Unfit
    kept = "".join(c if c.isalnum() or c in " .'-," else " " for c in kept if ord(c) < 0x2000 or c.isalnum())
    words = kept.strip(" .,'-").split()
    text = " ".join(words)
    keys = [_key(w) for w in words]
    if not any(c.isalpha() for c in text) or len(text) > MAX_NAME or len(words) > 8:
        raise _Unfit
    if not explicit and all(k in _EVERYDAY for k in keys):
        raise _Everyday(text)
    if any(k in _NO_NAME for k in keys) or (any(c.isdigit() for c in text) and not digits):
        raise _Unfit
    small = [w[0].islower() and k not in _PARTICLES for w, k in zip(words, keys, strict=True)]
    if any(small) or words[0][0].islower():
        if not text.islower() or len(words) > lower:
            raise _Unfit
        words = [w if n and keys[n] in _PARTICLES else w[0].upper() + w[1:] for n, w in enumerate(words)]
    return " ".join(words)


_BETWEEN: Final = re.compile(r"\s*(?:[\n,;&+/]|\bund\b)\s*", re.IGNORECASE)
_OPENING: Final = re.compile(
    r"(?:(?:ja|also)\b[,!.]?\s+)?"
    r"(?:(?P<said>(?:sie|er|es|das\s+tier|der\s+andere\s+elternteil)\s+" + _IS_CALLED + r"|ich\s+hei(?:ß|ss)e|"
    r"mein\s+name\s+ist)\s+|(?:ich\s+bin|wir\s+haben|das\s+sind|das\s+ist|es\s+sind|er\s+ist|sie\s+ist)\s+)?",
    re.IGNORECASE,
)


def _opened(text: str) -> tuple[str, bool]:
    """The answer without its opening words, and whether they say that a name follows."""
    m = _OPENING.match(text)
    rest = text[m.end() :] if m else text
    return (rest, bool(m and m["said"])) if rest else (text, False)


def _noun_off(piece: str, is_noun: Callable[[str], bool]) -> tuple[str, bool]:
    """ "unser Kater Filou" without what stands before the name, and whether "heißt" stood there. Empty if no name is
    left: "zwei Katzen" only opens the list."""
    words = piece.split()
    if len(words) > 2 and is_noun(_key(words[-1])) and _key(words[-2]) in _LEADS:  # "Filou der Kater"
        words = words[:-2]
    at = 0
    while at < len(words) and _key(words[at]) in _LEADS:
        at += 1
    noun = next((n for n in (at, at + 1) if n < len(words) and (n == at or at) and is_noun(_key(words[n]))), None)
    if noun is None:
        if at and len(words) - at > 1 and _POSSESSED.fullmatch(words[at - 1]):
            raise _Unfit  # "unsere Katze Minka" in a list of children
        return " ".join(words[at:]), False
    rest = words[noun + 1 :]
    if not rest and not at and _key(words[0]) not in _ANIMALS_MANY | _CHILDREN_MANY:
        raise _Everyday(piece)  # "Maus" alone: what the animal is, or its name?
    said = bool(rest) and re.fullmatch(_IS_CALLED + "|namens", rest[0], re.IGNORECASE) is not None
    return " ".join(rest[1:] if said else rest), said


def _names(text: str, is_noun: Callable[[str], bool], lower: int, explicit: bool = False) -> list[str]:
    """Every name of an answer or a sentence, each once, in the order they were written."""
    text, said = _opened(text.replace(":", " "))
    text = re.sub(r"\((\w+)\)", lambda m: " " if is_noun(_key(m[1])) else m[0], text)  # "Filou (Hund)"
    found: dict[str, str] = {}
    for piece in map(_trim, _BETWEEN.split(text)):
        if not piece:
            continue
        # "Unser Hund heißt Maus": a single word is the name, whatever else it means
        rest, called = (piece, False) if explicit and " " not in piece else _noun_off(piece, is_noun)
        if rest:
            name = _name(rest, lower=lower, explicit=explicit or said or called)
            found.setdefault(_key(name), name)
    if not found:
        raise _Unfit
    return list(found.values())


def _one_name(text: str, lower: int = 2, explicit: bool = False) -> str:
    names = _names(text, lambda key: key in _PARENTS, lower, explicit)
    if len(names) != 1:
        raise _Unfit
    return names[0]


# ---- days --------------------------------------------------------------------------------------------------------

_MONTH: Final = "(?:" + "|".join(sorted(parse._MONTH_NUMBER, key=len, reverse=True)) + ")"
_DAY: Final = re.compile(
    r"(?<!\d)(?P<d>\d{1,2})\.\s*(?:(?P<m>\d{1,2})(?:\.\s*(?P<y>\d{4}))?|(?P<name>"
    + _MONTH
    + r")\b\.?(?:\s*(?P<yn>\d{4}))?)"
    r"(?!\d)\.?",
    re.IGNORECASE | re.ASCII,
)
_BORN: Final = re.compile(r"[\s,;(]+(?:und\s+)?(?:geboren|geb)\b\.?\s*(?:am\b)?\s*(?P<day>.*?)\)?", re.IGNORECASE)
_BORN_WORDS: Final = re.compile(r"\b(?:geboren|geb|am|ist|wurde)\b\.?|[()*]", re.IGNORECASE)


def _day_parts(m: re.Match[str]) -> tuple[int, int, int | None]:
    month = int(m["m"]) if m["m"] else parse._MONTH_NUMBER[m["name"].lower()]
    year = m["y"] or m["yn"]
    return int(m["d"]), month, int(year) if year else None


def _born(m: re.Match[str] | None, today: date) -> date:
    if m is None:
        raise _Birthday
    day, month, year = _day_parts(m)
    try:
        born = date(year or 0, month, day)  # without a year it cannot be stored (residual V9-R4)
    except ValueError:
        raise _Birthday from None
    if born > today or born.year < today.year - MAX_AGE:
        raise _Birthday
    return born


def _people(
    text: str, today: date, is_noun: Callable[[str], bool], explicit: bool = False
) -> list[tuple[str, date | None]]:
    """Names, each with the birthday that follows it: "Mia 5.1.2022, Ben"."""
    text, said = _opened(text)
    found: list[tuple[str, date | None]] = []
    at = 0
    for m in [*_DAY.finditer(text), None]:
        part = _BORN_WORDS.sub(" ", text[at : m.start() if m else len(text)])
        if any(c.isdigit() for c in re.sub(r"^\W*\d\s", " ", part)):
            raise _Birthday
        names = _names(part, is_noun, 2, explicit or said) if any(c.isalpha() for c in part) else []
        found += [(name, None) for name in names]
        if m is None:
            break
        if not names:
            raise _Birthday
        found[-1] = (names[-1], _born(m, today))
        at = m.end()
    if not found or len({_key(name) for name, _ in found}) < len(found):
        raise _Unfit
    return found


# ---- places ------------------------------------------------------------------------------------------------------

_HOUSE: Final = re.compile(r"\s+\d{1,4}\s?[a-z]?(?:\s?[-/]\s?\d{1,4}\s?[a-z]?)?\Z", re.IGNORECASE | re.ASCII)
_POSTCODE: Final = re.compile(r"\A(?:D\s?-?\s?)?\d{5}\s+", re.IGNORECASE | re.ASCII)
_TWO_PLACES: Final = re.compile(r"(?P<street>.+?)\s+(?:in\s+(?P<a>.+)|(?P<b>(?:D-?)?\d{5}\s.+))", re.IGNORECASE)
_AFTER_HOUSE: Final = re.compile(r"(?P<street>\D+\s\d{1,4}[a-z]?)\s+(?P<a>[^\W\d]\D+)(?P<b>)", re.IGNORECASE)
_PLACE_LABEL: Final = re.compile(r"\s*(?:stra(?:ß|ss)e|ort|wohnort|stadt|adresse|anschrift)\s*:", re.IGNORECASE)


def _street(raw: str) -> str:
    name = _HOUSE.sub("", _trim(raw))
    if re.search(r"\d(?!\d?\.\s\w)", name):  # "Straße des 17. Juni" keeps its number, everything else has none
        raise _Unfit
    return _name(name, lower=3, digits=True)


def _town(raw: str) -> str:
    return _name(_POSTCODE.sub("", _trim(raw)), lower=2)


def _address(text: str) -> tuple[Fact, ...]:
    """Street and town as two entries, without house number and postcode (decision D9)."""
    text = re.sub(r"\Awir\s+wohnen\s+(?:in\b)?", "", text, flags=re.IGNORECASE)
    parts = [_PLACE_LABEL.sub("", p, count=1) for p in re.split(r"[\n,;]", text) if _trim(p)]
    if len(parts) > 2 and _key(parts[-1]) in ("deutschland", "germany"):
        parts.pop()
    if len(parts) == 1:
        m = _TWO_PLACES.fullmatch(_trim(parts[0])) or _AFTER_HOUSE.fullmatch(_trim(parts[0]))
        parts = [m["street"], m["a"] or m["b"]] if m else []
    if len(parts) != 2:
        raise _Unfit
    first, second = map(_trim, parts)
    if _POSTCODE.match(first) or (_HOUSE.search(second) and not _HOUSE.search(first)):
        first, second = second, first
    try:
        return Fact("place", _street(first)), Fact("place", _town(second))
    except _Everyday:
        raise _Unfit from None


# ---- schools and doctors -----------------------------------------------------------------------------------------


def _is_institution(key: str) -> bool:
    return _INSTITUTION.fullmatch(key) is not None


def _institution(raw: str, noun: str | None = None, explicit: bool = False) -> Fact:
    """ "Kita Sonnenschein": the name keeps what it is, so that the question can say it again."""
    words = _trim(raw).split()
    while words and _key(words[0]) in _LEADS:
        words.pop(0)
    name = _name(" ".join(words), lower=3, explicit=explicit, digits=True)
    if all(_is_institution(_key(w)) for w in name.split()):
        raise _Unfit
    if noun is not None and not any(_is_institution(_key(w)) for w in name.split()):
        name = f"{noun[0].upper()}{noun[1:].lower()} {name}"
    if len(name) > MAX_NAME:
        raise _Unfit
    return Fact("institution", name)


def _institutions(text: str) -> tuple[Fact, ...]:
    """A comma or "und" separates two of them only if the next one says what it is: "Kita Sonne, Mond und Sterne"."""
    found: list[str] = []
    for line in text.split("\n"):
        pieces = re.split(r"(\s*,\s*(?:und\s+)?|\s+und\s+)", _opened(line)[0], flags=re.IGNORECASE)
        found.append(pieces[0])
        for sign, piece in zip(pieces[1::2], pieces[2::2], strict=True):
            starts = [_key(w) for w in piece.split() if _key(w) not in _LEADS][:1]
            if starts and _is_institution(starts[0]):
                found.append(piece)
            else:
                found[-1] += sign + piece
    return tuple(_institution(piece) for piece in found if _trim(piece))


# ---- a sentence about somebody or something ----------------------------------------------------------------------

_X_IS_OUR: Final = re.compile(
    rf"(?P<x>.+?)\s+(?:ist|sind|{_IS_CALLED})\s+{_POSSESSIVE}(?:\s+(?P<after>.+))?", re.IGNORECASE
)
_OUR_X_IS: Final = re.compile(
    rf"(?:(?P<our>{_POSSESSIVE})|der|die|das)\s+(?P<mid>(?:\S+\s+){{1,3}}?){_IS_CALLED}:?(?:\s+(?P<x>.+))?",
    re.IGNORECASE,
)


def _entries(group: str, noun: str, text: str, today: date, *, explicit: bool, born: date | None) -> Found:
    """The entries for the names in `text`, which are what `noun` says."""
    if group == "child" and born is None:
        people = _people(text, today, lambda key: _group(key) == "child", explicit)
        return Found(tuple(Fact("person", name, role="child", born_on=day) for name, day in people))
    if group == "institution":
        return Found((_institution(text, noun, explicit),))
    if group == "practice":
        return Found((Fact("practice", _name(text, lower=2, explicit=explicit)),))
    if group == "place":
        if _key(noun) not in _STREET:
            return Found((Fact("place", _town(text)),))
        street = Fact("place", _street(text))
        return Found((street,), street=street)
    names = _names(text, lambda key: _group(key) == group, 1 if group == "animal" else 2, explicit)
    if born is not None and len(names) != 1:
        raise _Unfit
    if group == "animal":
        return Found(tuple(Fact("animal", name, born_on=born) for name in names))
    return Found(tuple(_person(name, noun, born) for name in names))


def _person(name: str, noun: str, born: date | None) -> Fact:
    """ "Oma Erna" is what the family calls Erna, so it is stored as another name of hers."""
    key = _key(noun)
    role: Role = "child" if _group(key) == "child" else "parent" if key in _PARENTS else "other"
    if key in _RELATIVES:
        role = "relative"
    called = f"{noun[0].upper()}{noun[1:].lower()} {name}"
    known = key not in _CALLED or _key(name).startswith(key) or len(called) > MAX_NAME
    return Fact("person", name, () if known else (called,), role, born)


def _about_someone(text: str, today: date) -> Found | Hint | None:
    m = _OUR_X_IS.fullmatch(text)
    if m is not None:
        noun = m["mid"].split()[-1]
        group = _group(_key(noun))
        if group is None:  # "Unser Dackel heißt Filou": moss does not know the noun, but there is a name
            return _sentence_hint("any") if m["our"] else None
        x, born = m["x"] or "", None
        tail = None if group == "child" else re.search(_BORN.pattern + r"\Z", x, re.IGNORECASE)
        try:
            if tail is not None:
                born, x = _born(_DAY.fullmatch(tail["day"].strip()), today), x[: tail.start()]
            return _entries(group, noun, x, today, explicit=True, born=born)
        except _Unfit, _Everyday:
            return _sentence_hint(_HINT_OF[group])
    m = _X_IS_OUR.fullmatch(text)
    return None if m is None else _is_ours(m["x"], m["after"] or "", today)


def _is_ours(x: str, after: str, today: date) -> Found | Hint | None:
    """ "Filou ist unser Hund". Without a name in front ("Das ist unser Hund") it is none of these sentences."""
    tail = re.search(_BORN.pattern + r"\Z", " " + after, re.IGNORECASE)
    words = (" " + after)[: tail.start()].split() if tail else after.split()
    group = _group(_key(words[-1])) if 0 < len(words) <= 3 else None
    try:
        for piece in _BETWEEN.split(x):
            _name(piece, lower=2, digits=group in ("institution", "place"))
    except _Everyday as exc:  # "Morgen ist unser Termin", but not "Morgen ist unser Hund"
        topic = {"animal": "animals", "child": "children", "institution": "institutions"}.get(group or "")
        return None if group is None else _everyday_hint(topic, str(exc.args[0])) or _sentence_hint(_HINT_OF[group])
    except _Unfit:
        return None
    if group is None:
        near = any(_group(_key(w)) for w in words[:3])  # "Filou ist unser Hund und Minka unsere Katze"
        return _sentence_hint("any") if near or len(words) <= 2 else None
    try:
        born = _born(_DAY.fullmatch(tail["day"].strip()), today) if tail else None
        return _entries(group, words[-1], x, today, explicit=False, born=born)
    except _Unfit:
        return _sentence_hint(_HINT_OF[group])


# ---- the closed list of forms with the most private data ---------------------------------------------------------
# They are read here so that they never leave the device. Everyday sentences begin the same way ("Unser Hund muss zum
# Tierarzt", "Wir wohnen in der Nähe"): those are None and go on to the understanding.

_BIRTHDAY_OF: Final = re.compile(
    r"(?P<who>.+?)\s+(?:hat\s+am\s+(?P<a>\d.*)\s+geburtstag|(?:ist|wurde)\s+am\s+(?P<b>\d.*)\s+geboren)", re.IGNORECASE
)
_OUR_ADDRESS: Final = re.compile(
    r"unsere\s+(?:neue\s+)?(?:adresse|anschrift)\s*(?:(?:ist|lautet)\b|:)\s*:?\s*(?P<a>.+)", re.IGNORECASE
)
_WE_LIVE: Final = re.compile(
    r"wir\s+wohnen\s+(?:(?:jetzt|nun|hier|seit\s+kurzem|seit\s+\d{4})\s+)?(?P<a>.+)|(?P<b>in\s.+)\s+wohnen\s+wir",
    re.IGNORECASE,
)
_IN_STREET: Final = re.compile(
    r"(?P<in>in\s+der|im|am|an\s+der|auf\s+der|auf\s+dem|zum|zur)\s+(?P<name>[^,]+?)(?P<number>\s+\d{1,3}\s?[a-z]?)?"
    r"(?:,?\s+in\s+(?P<a>[^,]+)|,\s*(?P<b>[^,]+)|\s+(?P<c>\d{5}\s[^,]+))?",
    re.IGNORECASE,
)
_STREET_WORD: Final = re.compile(
    r"\w+(?:strasse|str|weg|gasse|allee|platz|ring|damm|ufer|markt|steig|pfad)|(?:reihe|gasse|allee|chaussee|strasse)"
)
_NO_STREET: Final = _set("haus wohnung etage stock stockwerk zimmer hotel block nummer og eg woche")
_HOUSE_AT_END: Final = re.compile(r"[^\W\d]\s+\d{1,3}\s?[a-z]?\Z", re.IGNORECASE)
_OUR_X: Final = re.compile(rf"{_POSSESSIVE}\s+(?P<rest>.+)", re.IGNORECASE)
_I_AM: Final = re.compile(r"ich\s+hei(?:ß|ss)e\s+(?P<name>.+)", re.IGNORECASE)
_GOES_TO: Final = re.compile(
    r"(?P<who>.+?)\s+(?:geht|gehen)\s+(?:jetzt\s+)?(?:in|auf)\s+(?:die|den|das)\s+(?P<noun>\S+)\s+(?P<name>.+)",
    re.IGNORECASE,
)


def _private_form(text: str, today: date) -> Found | Hint | None:
    try:
        return (
            _birthday_of(text, today)
            or _our_address(text)
            or _we_live(text)
            or _our_x(text)
            or _i_am(text)
            or _goes_to(text)
        )
    except _Unfit, _Everyday:
        return None


def _looks_like_names(text: str) -> bool:
    """Every word with a capital letter, except "und" and the like, and none that says something else."""
    words = text.split()
    keys = [_key(w) for w in words]
    small = _PARTICLES | {"und"}
    return bool(words) and all(
        (w[0].isupper() or (n > 0 and k in small)) and k not in _EVERYDAY | _NO_NAME and _group(k) is None
        for n, (w, k) in enumerate(zip(words, keys, strict=True))
    )


def _birthday_of(text: str, today: date) -> Found | None:
    """ "Mia hat am 5.1.2022 Geburtstag". Without the year it is a date to plan."""
    m = _BIRTHDAY_OF.fullmatch(text)
    day = None if m is None else _DAY.fullmatch(m["a"] or m["b"])
    if m is None or day is None or not re.fullmatch("(?:19|20)..", day["y"] or day["yn"] or ""):
        return None
    name = _name(m["who"], lower=2)
    return Found((Detail(name, born_on=_born(day, today)),))


def _full_address(text: str) -> Found | None:
    """An address written as one: with a number, or with capital letters ("falsch, bitte ändern" is none)."""
    if not text[0].isupper() and not re.search(r"\d", text):
        return None
    try:
        street, town = _address(text)
    except _Unfit:
        if _HOUSE_AT_END.search(text) and "," not in text:
            street = Fact("place", _street(text))
            return Found((street,), street=street)
        return None
    return Found((street, town), street=street)


def _our_address(text: str) -> Found | Hint | None:
    m = _OUR_ADDRESS.fullmatch(text)
    if m is None:
        return None
    read = _full_address(m["a"])
    return _sentence_hint("place") if read is None and _looks_like_names(m["a"]) else read


def _we_live(text: str) -> Found | Hint | None:
    m = _WE_LIVE.fullmatch(text)
    if m is None:
        return None
    where = m["a"] or m["b"]
    try:
        read = _lived_in(where)
    except _Unfit, _Everyday:
        read = None
    if read is not None or _NO_STREET & {_key(w) for w in where.split()}:
        return read
    # a house number or a postcode at a place that was not understood is still an address
    return _sentence_hint("place") if _HOUSE_AT_END.search(where) or re.search(r"\b\d{5}\b", where) else None


def _lived_in(where: str) -> Found | None:
    m = _IN_STREET.fullmatch(where)
    if m is not None:
        words = m["name"].split()
        if _NO_STREET & {_key(w) for w in words} or (m["number"] is None and not _is_street(words)):
            return None
        if m["in"].split()[0].lower() == "in" or (len(m["in"]) > 2 and _key(words[-1]).endswith("strasse")):
            # "in der Langen Reihe" is in "Lange Reihe"; "Am Markt" keeps its first word
            if len(words) == 2 and words[0].endswith("en"):
                words[0] = words[0][:-1]
        else:
            words = [*m["in"].split(), *words]
            words[0] = words[0].capitalize()
        street = Fact("place", _street(" ".join(words)))
        town = m["a"] or m["b"] or m["c"]
        return Found((street, *(() if town is None else (Fact("place", _town(town)),))), street=street)
    if not re.match(r"in\s", where, re.IGNORECASE):
        return _full_address(where) if not re.match(r"(?:an|auf|bei)\b", where, re.IGNORECASE) else None
    where = where[3:].strip()
    for m in re.finditer(r",?\s+(?=(?:in|an|auf)\s+der\s|[ia]m\s)", where, re.IGNORECASE):
        read = _lived_in(where[m.end() :])  # "in Musterstadt in der Langen Reihe 12", but not "in Frankfurt am Main"
        if read is not None and read.street is not None:
            return Found((read.street, Fact("place", _town(where[: m.start()]))), street=read.street)
    return _full_address(where) if "," in where else Found((Fact("place", _town(where)),))


def _is_street(words: list[str]) -> bool:
    """Without a house number only what is called like a street: "in der Langen Reihe", not "in der Straße"."""
    last = _key(words[-1])
    named = _STREET_WORD.fullmatch(last) is not None and (len(words) > 1 or last not in _STREET)
    return named and (words[0][0].isupper() or " ".join(words).islower() and len(words) == 1)


def _our_x(text: str) -> Found | None:
    """ "Unser Hund Filou", and nothing after the name."""
    m = _OUR_X.fullmatch(text)
    words = [] if m is None else m["rest"].split()
    at = next(
        (n for n in (0, 1) if n < len(words) and _HINT_OF.get(_group(_key(words[n])) or "") in ("animal", "person")),
        None,
    )
    if at is None:
        return None
    group, name = _group(_key(words[at])), " ".join(words[at + 1 :])
    if group is None or not _looks_like_names(name):
        return None
    names = _names(name, lambda key: False, 1)
    if group == "animal":
        return Found(tuple(Fact("animal", n) for n in names))
    return Found(tuple(_person(n, words[at], None) for n in names))


def _i_am(text: str) -> Found | None:
    m = _I_AM.fullmatch(text)
    if m is None:
        return None
    me = Fact("person", _name(m["name"], explicit=True), role="parent")
    return Found((me,), own=me)


def _goes_to(text: str) -> Found | None:
    """ "Mia geht in die Kita Sonnenschein": only the Kita is new, Mia is somebody the parents tell about elsewhere."""
    m = _GOES_TO.fullmatch(text)
    if m is None or not _is_institution(_key(m["noun"])) or not _looks_like_names(m["who"]):
        return None
    name = m["name"].removeprefix("am ")  # "Grundschule am Park"
    called = f"{m['noun'][0].upper()}{m['noun'][1:]} {m['name']}"
    return Found((_institution(called),)) if _looks_like_names(name) else None


_SHOE_WORD: Final = r"schuhgr(?:ö|oe)(?:ß|ss)e"
_HAS_SHOE: Final = re.compile(
    rf"(?P<a>.+?)\s+hat\s+(?:(?:jetzt|nun|gerade|schon|die)\s+){{0,2}}{_SHOE_WORD}(?:\s+(?P<sa>.+))?"
    rf"|{_SHOE_WORD}\s+(?P<sb>\S+)\s+hat\s+(?:jetzt\s+)?(?P<b>.+)"
    rf"|(?P<c>\S+)\s+{_SHOE_WORD}\s+ist\b.*",
    re.IGNORECASE,
)


def _shoe_sentence(text: str, today: date) -> Found | Hint | None:
    m = _HAS_SHOE.fullmatch(text)
    if m is None:
        return None
    try:
        name = _name(m["a"] or m["b"] or m["c"])
    except _Unfit, _Everyday:
        return None  # "Wer hat Schuhgröße 28?"
    size = _shoe_size(m["sa"] or m["sb"] or "")
    return _sentence_hint("shoe") if size is None else Found((Detail(name, shoe_size=size, measured_on=today),))


def _shoe_size(text: str) -> int | None:
    return int(text) if re.fullmatch(r"[1-6][0-9]", text, re.ASCII) and int(text) <= 60 else None


# ---- rhythms -----------------------------------------------------------------------------------------------------

_WEEKDAY: Final = "(?:" + "|".join((*parse._WEEKDAYS, "sonnabend")) + ")"
_COUNT: Final = r"(?:\d{1,3}|" + "|".join(n for n in parse._NUMBER_OF) + ")"
_NTH: Final = {"zweite": 2, "dritte": 3, "vierte": 4, "2.": 2, "3.": 3, "4.": 4}
_ON_WEEKDAY: Final = rf"(?:(?:immer\s+)?(?:am\s+)?(?P<%s>{_WEEKDAY})s?)"
_CADENCES: Final = tuple(
    re.compile(rf"\b(?:{pattern})(?!\w)", re.IGNORECASE)
    for pattern in (
        rf"(?:am\s+)?(?P<day0>{_WEEKDAY})s?,?\s+alle\s+(?P<weeks0>{_COUNT})\s+wochen",
        rf"alle\s+(?P<weeks>{_COUNT})\s+wochen(?:\s+" + _ON_WEEKDAY % "day1" + ")?",
        rf"alle\s+(?P<days>{_COUNT})\s+tage(?:\s+" + _ON_WEEKDAY % "day2" + ")?",
        r"(?:jede\s+(?:(?P<nth1>zweite|dritte|vierte|[234]\.)\s+)?woche|w(?:ö|oe)chentlich)(?:\s+"
        + _ON_WEEKDAY % "day3"
        + ")?",
        rf"(?:immer\s+)?jede[nr]?\s+(?:(?P<nth2>zweite|dritte|vierte|[234]\.)n?\s+)?(?P<day4>{_WEEKDAY})",
        rf"(?:immer\s+)?(?P<day5>{_WEEKDAY})s",
        rf"immer\s+am\s+(?P<day6>{_WEEKDAY})",
        r"(?:jeden\s+monat|monatlich)(?:\s+am\s+(?P<of1>\d{1,2})\b\.?)?",
        r"(?:immer\s+)?(?:am|jeden)\s+(?P<of2>\d{1,2})\.\s+(?:im|jeden|des)\s+monats?",
        rf"alle\s+(?P<months>{_COUNT})\s+monate(?:\s+am\s+(?P<of3>\d{{1,2}})\b\.?)?",
        rf"alle\s+(?P<years>{_COUNT})\s+jahre",
        r"(?P<quarter>viertelj(?:ä|ae)hrlich)|(?P<half>halbj(?:ä|ae)hrlich)|(?P<year>jedes\s+jahr|j(?:ä|ae)hrlich)",
    )
)
_BARE_WEEKDAY: Final = re.compile(rf"(?:am\s+)?(?P<day7>{_WEEKDAY})", re.IGNORECASE)
_FROM: Final = re.compile(r"[\s,]*\bab\s+(?:dem\s+)?(?P<day>\d.*?)(?=,|\s+meldung\b|\Z)", re.IGNORECASE)
_REPORT: Final = re.compile(r"[\s,]*\b(?:mit\s+)?meldung\b(?P<at>.*)\Z", re.IGNORECASE)
_CLOCK: Final = re.compile(r"(?:um\s+)?(?P<h>\d{1,2})(?:[:.](?P<m>\d{2}))?(?:\s*uhr)?", re.IGNORECASE | re.ASCII)
# a rhythm, but one that moss cannot store
_OTHER_CADENCE: Final = re.compile(
    rf"\b(?:jede[nrs]?|alle|t(?:ä|ae)glich|jeden\s+tag|(?:jeden|am)\s+(?:ersten|letzten|1\.)\s+{_WEEKDAY}.*)\Z",
    re.IGNORECASE,
)
_CADENCE_WORDS: Final = _set(
    "ab seit bis jede jeden jeder jedes alle woche wochen monat monats monate jahr tag tage und immer"
) | {_key(day) + s for day in (*parse._WEEKDAYS, "sonnabend") for s in ("", "s")}
_TAKES_PLACE: Final = _set("ist wird kommt")
_TAKEN: Final = _set("abgeholt geholt geleert dran statt")


class _Cadence(Exception):
    """There is a rhythm, but moss cannot store it as it stands."""


def _number(text: str) -> int:
    return int(text) if text.isdigit() else parse._NUMBER_OF[text.lower()]


def _cadence_of(m: re.Match[str]) -> tuple[Literal["week", "month"], int, int | None, int | None]:
    """Unit, how many of them, weekday (0 is Monday) and day of the month."""
    g = {name.rstrip("0123456789"): value for name, value in m.groupdict().items() if value}
    day = g.get("day")
    weekday = None if day is None else [*parse._WEEKDAYS, "sonnabend"].index(day.lower())
    weekday = 5 if weekday == 7 else weekday
    if "days" in g:
        weeks, rest = divmod(_number(g["days"]), 7)
        if rest:
            raise _Cadence
        return "week", weeks, weekday, None
    months = {"quarter": 3, "half": 6, "year": 12}
    every = next((n for name, n in months.items() if name in g), None)
    if "years" in g:
        every = 12 * _number(g["years"])
    elif "months" in g:
        every = _number(g["months"])
    if every is not None or "of" in g or "monat" in m[0].lower():
        return "month", 1 if every is None else every, None, int(g["of"]) if "of" in g else None
    every = _number(g["weeks"]) if "weeks" in g else _NTH[g["nth"].lower()] if "nth" in g else 1
    return "week", every, weekday, None


def _start(text: str, today: date) -> date:
    """The day after "ab". Without a year it is the next such day."""
    m = _DAY.fullmatch(_trim(text)) or _DAY.fullmatch(text.strip())
    if m is None:
        raise _Cadence
    day, month, year = _day_parts(m)
    try:
        start = date(year or today.year, month, day)
        if year is None and start < today:
            start = date(today.year + 1, month, day)
    except ValueError:
        raise _Cadence from None
    if not today <= start <= date(min(today.year + parse.MAX_YEAR_AHEAD, 9999), 12, 31):
        raise _Cadence
    return start


def _first_with(day: int, start: date) -> date:
    """The first date from `start` on that has this day: "am 31." waits for a month that has one."""
    if not 1 <= day <= 31:
        raise _Cadence
    year, month = start.year, start.month
    while day > monthrange(year, month)[1] or date(year, month, day) < start:
        year, month = (year, month + 1) if month < 12 else (year + 1, 1)
    return date(year, month, day)


def _title(before: str, after: str) -> str | None:
    """What the rhythm is about. None if the words around it are a sentence and no title."""
    left, right = _trim(before).split(), _trim(after).split()
    if right and all(_key(w) in _TAKEN for w in right):
        right = []
    if not right and left and _key(left[-1]) in _TAKES_PLACE:
        left.pop()
        if left and _HINT_OF.get(_group(_key(left[-1])) or "") == "person":  # "Oma kommt freitags"
            return None
    if left and _key(left[0]) in ("der", "die", "das"):
        left.pop(0)
    words = left + right
    keys = [_key(w) for w in words]
    if not words or len(words) > 6 or any(k in _NO_NAME for k in keys):
        return None
    if any(k in _CADENCE_WORDS for k in keys):  # "jeden Mittwoch und Samstag"
        raise _Cadence
    title = plain(" ".join(words))
    if title is None or not any(c.isalpha() for c in title) or len(title) > MAX_NAME:
        raise _Cadence
    return title[0].upper() + title[1:]


def _rhythm(text: str, today: date, title: str | None = None) -> Found | Hint | None:
    """ "Papiermüll alle 2 Wochen mittwochs ab 27.1., Meldung um 18 Uhr". With a `title` the text is only the rhythm."""
    rest = text
    start_text = report = None
    m = _FROM.search(rest)
    if m is not None:
        start_text, rest = m["day"], rest[: m.start()] + " " + rest[m.end() :]
    m = _REPORT.search(rest)
    if m is not None:
        report, rest = m["at"], rest[: m.start()]
    found = next((m for m in (c.search(rest) for c in _CADENCES) if m), None)
    if found is None and title is not None:
        found = _BARE_WEEKDAY.fullmatch(_trim(rest))
    hint = _sentence_hint("rhythm")
    try:
        if found is None:
            other = _OTHER_CADENCE.search(_trim(rest))
            about = None if other is None else _title(_trim(rest)[: other.start()], "")
            return hint if about is not None and len(about.split()) <= 2 else None
        if title is None:
            title = _title(rest[: found.start()], rest[found.end() :])
            if title is None:
                return None
        elif _trim(rest[: found.start()] + rest[found.end() :]):
            raise _Cadence
        unit, every, weekday, day = _cadence_of(found)
        start = None if start_text is None else _start(start_text, today)
        at = None if report is None else _clock(report)
        if not 1 <= every <= 99:
            raise _Cadence
        if start is None and weekday is None and day is None:
            missing = f"{title} alle {every} {'Wochen' if unit == 'week' else 'Monate'}"
            if unit == "week":
                return Hint(cli_text.WEEKDAY_HINT.format(text=missing))
            following = _first_with(1, today + timedelta(1))
            return Hint(cli_text.FIRST_DAY_HINT.format(text=missing, day=f"{following:%d.%m.%Y}"))
        first = start or today + timedelta(1)
        if weekday is not None:
            first += timedelta((weekday - first.weekday()) % 7)
        elif day is not None:
            first = _first_with(day, first)
    except _Cadence, ValueError, OverflowError:
        return hint
    if unit == "week":
        content = Rhythm(title, first, every, unit, WEEKLY_LEAD, at or WEEKLY_AT)
    else:
        content = Rhythm(title, first, every, unit, MONTHLY_LEAD, at)
    if _is_quiet(content):
        since = f" ab {first:%d.%m.%Y}" if start is not None else ""
        better = f"{title} {_cadence_text(content)}{since}, Meldung um {WEEKLY_AT.hour} Uhr"
        return Hint(cli_text.QUIET_HINT.format(text=better))
    return Found((content,))


def _clock(text: str) -> time:
    m = _CLOCK.fullmatch(_trim(text))
    if m is None:
        raise _Cadence
    return time(int(m["h"]), int(m["m"] or 0))


def _is_quiet(rhythm: Rhythm) -> bool:
    """Would moss have to report it in the hours in which it never writes? The scheduler alone knows which they are."""
    if rhythm.at is None:
        return False
    try:
        at = datetime.combine(rhythm.first_on - timedelta(rhythm.lead_days), rhythm.at, TZ)
    except OverflowError:
        return True
    return in_quiet_hours(int(at.timestamp()))


def _cadence_text(rhythm: Rhythm) -> str:
    weekday = parse._WEEKDAYS[rhythm.first_on.weekday()]
    if rhythm.unit == "week":
        return f"jeden {weekday.capitalize()}" if rhythm.every == 1 else f"alle {rhythm.every} Wochen {weekday}s"
    return f"jeden Monat am {rhythm.first_on.day}." if rhythm.every == 1 else f"alle {rhythm.every} Monate"


# ---- stocks ------------------------------------------------------------------------------------------------------

_NUMBER: Final = r"(?<!\d)(?<!\d[.,])(?P<%s>\d{1,5}(?:[.,]\d{1,2})?)(?!\d)"
_UNIT: Final = r"(?:\s*(?P<%s>(?!(?:am|pro|je)\b)[^\W\d_]+))?"
_PER_DAY: Final = re.compile(
    _NUMBER % "n" + _UNIT % "u" + r"\s+(?:(?:am|pro|je)\s+tag|t(?:ä|ae)glich)\b", re.IGNORECASE | re.ASCII
)
_AMOUNT: Final = re.compile(_NUMBER % "n" + _UNIT % "u", re.IGNORECASE)
_UNITS: Final = _set(
    """dose dosen beutel packung packungen paeckchen pack stueck rolle rollen flasche flaschen kg g kilo gramm l ml
    liter
    windeln tabs tablette tabletten kapsel kapseln portion portionen glas glaeser tuete tueten sack saecke kiste kisten
    karton kartons eimer"""
)
_SMALLER: Final = {("kg", "g"): 1000, ("l", "ml"): 1000}
_SAME_UNIT: Final = {"kilo": "kg", "gramm": "g", "liter": "l"}
_COUNT_WORD: Final = re.compile(r"\b(?:eine?n?|" + "|".join(parse._NUMBER_OF) + r")\b", re.IGNORECASE)
_GUESTS: Final = _set("gast gaeste person personen leute erwachsene eltern")
_FILLERS: Final = _set("noch ca circa etwa ungefaehr rund heute und davon da")


def _hundredths(number: str) -> int:
    whole, _, part = number.replace(",", ".").partition(".")
    return int(whole) * 100 + int(part.ljust(2, "0") if part else 0)


def _shown_number(hundredths: int) -> str:
    whole, part = divmod(hundredths, 100)
    return f"{whole},{part:02}".rstrip("0") if part else str(whole)


def _shown_unit(unit: str) -> str:
    key = _SAME_UNIT.get(_key(unit), _key(unit))
    return key if key in ("kg", "g", "l", "ml") else unit[0].upper() + unit[1:]


def _stock(text: str, today: date, label: str | None = None) -> Found | Hint | None:
    """ "Katzenfutter: 40 Dosen, 2 am Tag", in any order. `label` is for an answer that leaves it out."""
    hint = _sentence_hint("stock")
    head, colon, body = text.partition(":")
    if not colon:
        head, body = "", text
    counted = _COUNT_WORD.sub(lambda m: str(parse._NUMBER_OF.get(m[0].lower(), 1)), body)
    per = _PER_DAY.search(counted)
    if per is not None:
        body = counted
    if per is None:
        m, name = _AMOUNT.match(_trim(body)), _label(head)
        if not colon or m is None or not m["u"] or _key(m["u"]) not in _UNITS or name is None:
            return None
        if m[0] == _trim(body):
            return Hint(cli_text.DAILY_USE_HINT.format(text=f"{name}: {m[0]}"))
        return hint if re.search(r"\btag\b|t(?:ä|ae)glich", body, re.IGNORECASE) else None
    rest = body[: per.start()] + " " + body[per.end() :]
    m = _AMOUNT.search(rest)
    left = rest if m is None else rest[: m.start()] + " " + rest[m.end() :]
    words = [w for w in re.findall(r"[^\s,;.]+", left) if _key(w) not in _FILLERS]
    if colon:
        name = _label(head)
        if name is None:
            return None
        if words or m is None:
            return hint
    else:
        name = _label(" ".join(words)) if words else label
        if words and name is None or m is None:
            return None
    unit = m["u"]
    if unit is not None and (_key(unit) in _GUESTS or _HINT_OF.get(_group(_key(unit)) or "") == "person"):
        return None  # "Sommerfest: 8 Kinder"
    if name is None:  # "60 Windeln, 6 am Tag"
        if unit is None or _key(unit) in _UNITS - {"windeln"}:
            return hint
        name, unit = _label(unit), None
    amount, per_day = _hundredths(m["n"]), _hundredths(per["n"])
    if unit is not None and per["u"] is not None:
        big, small = (_SAME_UNIT.get(_key(u), _key(u)) for u in (unit, per["u"]))
        if (big, small) in _SMALLER:
            amount, unit = amount * _SMALLER[big, small], per["u"]
        elif not (big.startswith(small) or small.startswith(big)) or len(big) < 3 and big != small:
            return hint  # 3 sacks and 150 g a day: nobody can count with that
    if name is None or per_day < 1:
        return hint
    shown = f"{name} ({_shown_unit(unit)})" if unit else name
    if len(shown) > MAX_NAME:
        return hint
    return Found((Stock(shown, amount, today, per_day, STOCK_LEAD, STOCK_BUFFER),))


def _label(raw: str) -> str | None:
    words = _trim(raw).split()
    if not 1 <= len(words) <= 4 or any(_key(w) in _NO_NAME for w in words):
        return None
    label = plain(" ".join(words))
    return None if not label or not label[0].isalpha() else label[0].upper() + label[1:]


# ---- sentences and answers ---------------------------------------------------------------------------------------

_NOTE: Final = re.compile(
    r"(?:bitte\s+)?(?:merke?\s+dir\b(?P<said>\s*:|,?\s+(?:bitte\s*[,:]?\s*)?dass\b|\s+bitte\s*:)?|merken\s*(?P<short>:))"
    r"\s*(?:bitte\s*[,:]\s*)?(?:dass\s+)?(?P<note>.*)",
    re.IGNORECASE | re.DOTALL,
)
# the first words of what other parts read themselves: "antwort 14: 40 Dosen, 2 am Tag" is about plan 14
_OF_OTHERS: Final = _set("plane plan zeig zeige antwort erledigt verschiebe vorbereiten denk vergiss")
_SOME_DAY: Final = datetime(2027, 1, 1, 12, tzinfo=TZ)
_SENTENCE_END: Final = re.compile(r"(?<=[a-zäöüß]{3}[.!?])\s+|\n")
_AND: Final = re.compile(r",?\s+und\s+|\n", re.IGNORECASE)


def sentence(text: str, today: date) -> Found | Hint | None:
    """A sentence that enters something (decision D16), any time and without a question.

    None: the message is for somebody else. Whether it is None never depends on the day.
    """
    cleaned = _clean(text)
    m = _NOTE.fullmatch(cleaned)
    if m is not None:
        note = " ".join(m["note"].split())
        inner = _sentence(note, today) if len(note) <= MAX_SENTENCE else None
        if inner is not None:
            return inner
        return _circumstance(note) if m["said"] or m["short"] else _sentence_hint("note")
    return _sentence(cleaned, today) if len(text) <= MAX_SENTENCE else None


def _sentence(text: str, today: date) -> Found | Hint | None:
    if not _trim(text) or _key(text.split()[0]) in _OF_OTHERS:
        return None
    if not isinstance(by_code(text, _SOME_DAY), NoReminder):
        return None
    whole = _one_sentence(text.replace("\n", ", "), today)
    if isinstance(whole, Found):
        return whole
    for sign in (_SENTENCE_END, _AND):
        parts = [_one_sentence(part, today) for part in sign.split(text)]
        if len(parts) > 1 and all(isinstance(part, Found) for part in parts):
            read = [part for part in parts if isinstance(part, Found)]
            return Found(
                tuple(c for part in read for c in part.contents),
                next((part.own for part in read if part.own), None),
                next((part.street for part in read if part.street), None),
            )
        if whole is None and len(parts) > 1 and sign is _SENTENCE_END and parts[0] is not None:
            return _sentence_hint("any")
    return whole


def _one_sentence(text: str, today: date) -> Found | Hint | None:
    text = _trim(text)
    try:
        return (
            _about_someone(text, today)
            or _private_form(text, today)
            or _shoe_sentence(text, today)
            or _stock(text, today)
            or _rhythm(text, today)
        )
    except _Birthday:
        return Hint(cli_text.BIRTHDAY_HINT)


def _circumstance(text: str) -> Found | Hint:
    kept = plain(text)
    kept = None if kept is None else kept.strip(" .!")
    if not kept or len(kept) > MAX_NOTE or not any(c.isalpha() for c in kept):
        return _sentence_hint("note")
    return Found((Fact("circumstance", kept),))


_NONE: Final = re.compile(
    r"(?:nein,?\s+)?(?:(?:wir\s+haben|es\s+gibt|gibt(?:\s+es)?)\s+)?(?:noch\s+)?(?:keine?|keiner|keins|keines|keinen)(?:\s+(?P<noun>\S+))?"
    r"|(?:gibt\s+es|haben\s+wir)\s+(?:nicht|keine?n?)",
    re.IGNORECASE,
)
_CAN_BE_NONE: Final[frozenset[Topic]] = frozenset(
    {"partner", "children", "institutions", "animals", "paper", "food", "relatives", "circumstances"}
)
_NONE_NOUNS: Final = _set("elternteil papiermuell papiertonne vorrat futter")


def _is_none(text: str) -> bool:
    m = _NONE.fullmatch(_trim(text))
    noun = None if m is None or m["noun"] is None else _key(m["noun"])
    return m is not None and (noun is None or noun in _NONE_NOUNS or _group(noun) is not None)


def answer(topic: Topic, text: str, today: date) -> Found | Hint | Literal["none"]:
    """The answer to a question of moss that is still open. `none`: there is nothing of that kind."""
    cleaned = _clean(text)
    if topic in _CAN_BE_NONE and _is_none(cleaned):
        return "none"
    try:
        contents = _answered(topic, cleaned, today)
    except _Everyday as exc:
        hint = _everyday_hint(topic, str(exc.args[0]))
        return hint or Hint(cli_text.ANSWER_HINTS[topic])
    except _Birthday:
        return Hint(cli_text.ANSWER_HINTS["birthday"])
    except _Unfit:
        contents = ()
    if not contents:
        return Hint(cli_text.ANSWER_HINTS[topic])
    first = contents[0] if isinstance(contents[0], Fact) else None
    return Found(contents, first if topic == "self" else None, first if topic == "address" else None)


def _answered(topic: Topic, text: str, today: date) -> tuple[Fact | Rhythm | Stock | Detail, ...]:
    if topic in ("self", "partner"):
        return (Fact("person", _one_name(text), role="parent"),)
    if topic == "children":
        people = _people(text, today, lambda key: _group(key) == "child")
        return tuple(Fact("person", name, role="child", born_on=day) for name, day in people)
    if topic == "institutions":
        return _institutions(text)
    if topic == "animals":
        return tuple(Fact("animal", name) for name in _names(text, _is_animal, 1))
    if topic == "address":
        return _address(text)
    if topic == "birthday":
        text = re.sub(r"\Aam\s+", "", text, flags=re.IGNORECASE)
        if _DAY.fullmatch(_trim(text)) or not any(c.isalpha() for c in _DAY.sub(" ", text)):
            return (Detail(born_on=_born(_DAY.fullmatch(_trim(text)), today)),)
        ((name, born),) = _only(_people(text, today, lambda key: _group(key) == "child"))
        if born is None:
            raise _Birthday
        return (Detail(name, born_on=born),)
    if topic == "shoe":
        return (_shoe(_trim(text), today),)
    if topic == "relatives":
        return _relatives(text, today)
    if topic == "circumstances":
        return _told(text)
    read = _stock(_trim(text), today, "Futter") if topic == "food" else _rhythm(_trim(text), today, "Papiermüll")
    if topic == "paper" and not isinstance(read, Found):  # "Papiermüll mittwochs"
        read = _rhythm(_trim(text), today) or read
    return read.contents if isinstance(read, Found) else ()


def _only[T](found: list[T]) -> list[T]:
    if len(found) != 1:
        raise _Unfit
    return found


def _shoe(text: str, today: date) -> Detail:
    text = re.sub(r"\A(?:sie|er|es)\s+hat\s+", "", text, flags=re.IGNORECASE)
    m = re.fullmatch(rf"(?:{_SHOE_WORD}|gr(?:ö|oe)(?:ß|ss)e)?\s*(?P<size>\d\d)", text, re.IGNORECASE | re.ASCII)
    size = None if m is None else _shoe_size(m["size"])
    if size is not None:
        return Detail(shoe_size=size, measured_on=today)
    m = re.fullmatch(
        r"(?:fu(?:ß|ss)\s*(?:l(?:ä|ae)nge)?\s*)?(?P<n>\d{1,3})(?:[.,](?P<part>\d))?\s*(?P<unit>mm|cm)",
        text,
        re.I | re.ASCII,
    )
    if m is not None and (m["unit"].lower() == "cm" or m["part"] is None):
        length = int(m["n"]) if m["unit"].lower() == "mm" else int(m["n"]) * 10 + int(m["part"] or 0)
        if 50 <= length <= 400:
            return Detail(foot_length_mm=length, measured_on=today)
    raise _Unfit


def _relatives(text: str, today: date) -> tuple[Fact, ...]:
    """ "Oma Erna 13.02.1955": who, and the whole birthday, which is what the question was for."""
    read = _sentence(text, today)
    if isinstance(read, Found) and all(isinstance(c, Fact) and c.born_on for c in read.contents):
        return tuple(c for c in read.contents if isinstance(c, Fact))
    found = []
    at = 0
    for m in _DAY.finditer(text):
        words = _BORN_WORDS.sub(" ", text[at : m.start()]).replace(",", " ").split()
        at = m.end()
        words = [w for w in words if _key(w) not in _LEADS]
        nouns = [w for w in words if _key(w) in _RELATIVES | _OTHERS]
        name = _name(" ".join(w for w in words if w not in nouns[:1]), lower=2)
        found.append(_person(name, nouns[0] if nouns else "Verwandte", _born(m, today)))
    if not found or any(c.isalnum() for c in text[at:]):
        raise _Unfit
    return tuple(
        f if f.role != "other" or _named(text, f) else Fact(f.kind, f.name, (), "relative", f.born_on) for f in found
    )


def _named(text: str, fact: Fact) -> bool:
    return any(_key(w) in _OTHERS for w in text.split())


def _told(text: str) -> tuple[Fact, ...]:
    words = _trim(text).split()
    if len(words) < 2 or text.endswith("?") or all(_key(w) in _EVERYDAY for w in words):
        raise _Unfit
    read = _circumstance(" ".join(text.split()))
    return tuple(c for c in read.contents if isinstance(c, Fact)) if isinstance(read, Found) else ()


def _everyday_hint(topic: str | None, word: str) -> Hint | None:
    offered = cli_text.NAME_SENTENCES.get(topic or "")
    if offered is None:
        return None
    named = word[0].upper() + word[1:]
    return Hint(cli_text.EVERYDAY_HINT.format(word=word, sentence=offered.format(word=named)))


# ---- fixed commands ----------------------------------------------------------------------------------------------

_COMMANDS: Final[dict[str, Command]] = {
    "hallo": "hello",
    "hallo moss": "hello",
    "start": "hello",
    "fragen": "questions",
    "ueberspringen": "skip",
    "schluss": "end",
    "nuetzlich": "useful",
    "nichts dabei": "useless",
}
_WHAT: Final = re.compile(
    r"was\s+wei(?:ß|ss|s)t\s+du(?:\s+(?:schon|alles|denn|eigentlich|bisher|so|noch))*", re.IGNORECASE
)
_ABOUT: Final = re.compile(r"\s+(?:über|ueber|von)\s+(?P<about>.+)", re.IGNORECASE)
_ALL_OF_US: Final = _set("uns mich alles alle")
_FORGET: Final = re.compile(r"(?:bitte\s+)?vergi(?:ss|ß)\b(?:\s+bitte\b)?(?P<rest>.*?)(?:,?\s*\bbitte)?", re.IGNORECASE)
_BY_NUMBER: Final = re.compile(
    r"(?:(?:die\s+|meine\s+)?(?P<reminder>erinnerung)\s+|(?:nummer|nr\.?|eintrag|die)\s+)?(?P<n>[1-9][0-9]{0,8})",
    re.IGNORECASE,
)
_DENIAL: Final = _set("nicht nie niemals kein keine keinen")


def command(text: str) -> Command | None:
    return _COMMANDS.get(" ".join(_key(w) for w in _trim(state.normalize(_clean(text))).split()))


def knows(text: str) -> Knows | None:
    """`Was weißt du?` and `Was weißt du über Mia?`"""
    asked = _trim(_clean(text))
    m = _WHAT.match(asked)
    if m is None:
        return None
    rest = asked[m.end() :]
    if not rest:
        return Knows(None)
    about = _ABOUT.fullmatch(rest)
    if about is None or len(asked) > MAX_SENTENCE:
        return None
    return Knows(None if _key(about["about"]) in _ALL_OF_US else _trim(about["about"]))


def forget_wish(text: str) -> ForgetWish | Hint | None:
    """`Vergiss Filou`. "Vergiss nicht, ..." asks for the opposite and is none."""
    asked = _trim(_clean(text))
    m = _FORGET.fullmatch(asked)
    if m is None or len(asked) > MAX_SENTENCE:
        return None
    words = _trim(m["rest"]).split()
    keys = [_key(w) for w in words]
    if _DENIAL & {*keys}:
        return None
    number = _BY_NUMBER.fullmatch(" ".join(words))
    if number is not None:
        n = int(number["n"])
        return ForgetWish(reminder=n) if number["reminder"] else ForgetWish(entry=n)
    while keys and keys[0] in _LEADS and len(keys) > 1 and not keys[0].isdigit():
        words, keys = words[1:], keys[1:]
    if len(keys) > 1 and _HINT_OF.get(_group(keys[0]) or "") in ("animal", "person") and keys[0] not in _CALLED:
        words, keys = words[1:], keys[1:]
    name = " ".join(words)
    if not words or len(name) > MAX_NAME or keys[0] in ("alles", "alle") or any(k in _NO_NAME for k in keys):
        return Hint(cli_text.FORGET_HINT)
    return ForgetWish(name=name)


def is_command(text: str) -> bool:
    """Does this part answer the message itself, whatever is going on? Decided by the text alone.

    No for "keine" and for a bare name: they count only as the answer to an open question of moss.
    """
    return any(_readings(text))


def _readings(text: str) -> Iterator[bool]:
    yield command(text) is not None
    yield knows(text) is not None
    yield forget_wish(text) is not None
    yield sentence(text, _SOME_DAY.date()) is not None


# ---- what an entry says ------------------------------------------------------------------------------------------


def is_health_entry(content: Fact | Rhythm | Stock, typed: str, is_health: Callable[[str], bool]) -> bool:
    """Is the entry about health? A practice always is. Else the sentence is asked about and every text of the entry:
    the sentence can say more ("alle 6 Monate"), the entry may come without one."""
    if isinstance(content, Fact):
        if content.kind == "practice":
            return True
        texts = (content.name, *content.nicknames)
    else:
        texts = (content.text if isinstance(content, Rhythm) else content.label,)
    return any([is_health(text) for text in (typed, *texts)])


def describe(content: Fact | Rhythm | Stock, *, health: bool, today: date) -> str:
    """The entry in words, only from what is stored: this is what the parent says yes to."""
    if isinstance(content, Rhythm):
        text = _describe_rhythm(content)
    elif isinstance(content, Stock):
        counted = "heute" if content.counted_on == today else f"am {content.counted_on:%d.%m.%Y} noch"
        text = cli_text.STOCK_TEXT.format(
            label=content.label,
            counted=counted,
            amount=_shown_number(content.amount),
            per_day=_shown_number(content.per_day),
            lead=content.lead_days,
            buffer=content.buffer_days,
        )
    elif content.kind == "person":
        return _describe_person(content)
    else:
        first, _, rest = content.name.partition(" ")
        if content.kind == "institution" and rest and _is_institution(_key(first)):
            whose = "Euer" if _MALE.fullmatch(_key(first)) else "Eure"
            return f"{whose} {first} heißt „{rest}“."
        text = cli_text.FACT_TEXTS[content.kind].format(name=content.name)
        health = health and content.kind == "circumstance"
    return text + (cli_text.NEVER_SENT_NOTE if health else "")


def _describe_person(person: Fact) -> str:
    called = next((n.removesuffix(" " + person.name) for n in person.nicknames if n.endswith(" " + person.name)), None)
    parts = [person.name, called or cli_text.ROLE_TEXTS[person.role or "other"]]
    if person.born_on is not None:
        parts.append(f"geboren am {person.born_on:%d.%m.%Y}")
    measured = "" if person.measured_on is None else f" (gemessen am {person.measured_on:%d.%m.%Y})"
    if person.shoe_size is not None:
        parts.append(f"Schuhgröße {person.shoe_size}{measured}")
    if person.foot_length_mm is not None:
        parts.append(f"Fuß {person.foot_length_mm} mm{measured}")
    return ", ".join(parts) + "."


def _describe_rhythm(rhythm: Rhythm) -> str:
    cadence = _cadence_text(rhythm)
    if rhythm.unit == "month" and rhythm.every == 1 and rhythm.first_on.day > 28:
        cadence += " (in kürzeren Monaten am letzten Tag)"
    if rhythm.at is None:
        report = cli_text.REPORT_BRIEFING_TEXT.format(days=rhythm.lead_days)
    elif 0 < rhythm.lead_days < 7:
        day = parse._WEEKDAYS[(rhythm.first_on.weekday() - rhythm.lead_days) % 7].capitalize()
        report = cli_text.REPORT_WEEK_TEXT.format(day=day, clock=f"{rhythm.at:%H:%M}")
    else:
        report = cli_text.REPORT_DAYS_TEXT.format(days=rhythm.lead_days, clock=f"{rhythm.at:%H:%M}")
    return cli_text.RHYTHM_TEXT.format(
        text=rhythm.text, cadence=cadence, first=f"{rhythm.first_on:%d.%m.%Y}", report=report
    )
