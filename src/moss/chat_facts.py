"""What the parents tell moss about the family in the chat (part V9): so far only the reading, all pure functions.

- No clock, no database, no network: the day is a parameter, and so is the question whether a text has to stay here.
- Nothing is guessed. What is not read completely becomes a `Hint`, the example moss shows instead.
- `is_command` and `sentence` decide by the text alone whether a message is for this part. Such a message never goes to
  Claude, readable or not, because the name in it may be one the filter does not know yet.
- What is read is already in the form in which the memory stores it, so what moss shows is what it stores.
- The places where `chat.py` calls this file stand at the end (part V4b). They only hand over to `chat_family`, which
  knows the memory. Nothing there calls the function of `confirm` that answers a question: `chat.py` has done so before,
  and after an error it brings an offer back.
"""

import re
import sqlite3
import unicodedata
from calendar import monthrange
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta
from itertools import accumulate, pairwise
from typing import Final, Literal

from moss import chat_family, chat_plans, cli_text, confirm, parse, state
from moss.brain import Engine, NoReminder, Wish, by_code
from moss.memory import MAX_SECOND_NAMES, Fact, Rhythm, Stock
from moss.privacy import _PARTICLES as _FILTER_PARTICLES
from moss.scheduler import TZ, in_quiet_hours
from moss.store import Topic
from moss.visible import plain
from moss.words import WordListError, is_known, is_surname, load

MAX_SENTENCE: Final = 200  # characters; anything longer goes the normal way (residual V9-R8)
MAX_NAME: Final = 100
MAX_NOTE: Final = 200
MAX_AGE: Final = 120
WEEKLY_AT: Final = time(19, 0)  # a weekly rhythm is reported on the evening before, any other one in the briefing
WEEKLY_LEAD: Final = 1
MONTHLY_LEAD: Final = 14
STOCK_LEAD: Final = 3
STOCK_BUFFER: Final = 3

Command = Literal["hello", "questions", "skip", "end", "useful", "useless", "release"]
Role = Literal["child", "parent", "relative", "other"]


@dataclass(frozen=True, repr=False)
class Detail:
    """Something about a person moss knows already. `name` is None if it answers a question about that person.
    `called`: the right name of that person."""

    name: str | None = None
    called: str | None = None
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
    """The example moss shows instead of an entry. `topic`: what it asks the parent to write once more."""

    text: str
    topic: Topic
    part: Part | None = None


@dataclass(frozen=True, repr=False)
class Part:
    """What was told of a supply so far: "6 Dosen" and "2", as they were written. None: moss has to ask, or knows it.
    `asks_who`: no supply, but somebody new, and moss has to ask who that is."""

    thing: str
    amount: str | None
    use: str | None
    asks_who: bool = False


@dataclass(frozen=True, repr=False)
class Knows:
    """`Was weißt du?`, or about whom or what. `is_family`: only who is known, and how that is changed."""

    about: str | None
    is_family: bool = False


@dataclass(frozen=True, repr=False)
class ForgetWish:
    """Exactly one of the three. A name is only searched for: it may be one that nobody knows.

    `rule`: the number behind the word "Regel" in the name. It counts only if it is the number of a rule."""

    entry: int | None = None
    reminder: int | None = None
    name: str | None = None
    rule: int | None = None


class _Unfit(Exception):
    """This is no name, day or number of the kind that was asked for."""


class _Birthday(Exception):
    """A birthday that is not complete, does not exist or is not possible."""


class _Mixed(Exception):
    """A name with letters of two alphabets: it looks right, and the filter would never find it."""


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
_YOUR_PLACE: Final = (  # as it calls itself, by the end of a word of its name
    *((end, "eure Schule") for end in ("schule", "gymnasium")),
    *(("kindergarten", "euer Kindergarten"), ("krippe", "eure Krippe"), ("hort", "euer Hort")),
    *(("verein", "euer Verein"), ("kita", "eure Kita"), ("staette", "eure Kita")),
)
# of the words in `_RELATIVES`, `_OTHERS` and `_CHILDREN`: the word says it, nobody has to guess
_YOURS_FEMALE: Final = re.compile(r".*(?:om[ai]|mutter|mama|tante|schwester|cousine|nichte|tochter|frau|(?<!cous)in)")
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
# Commands of `chat_plans` that begin with no word of its `OPENINGS`: a word is one only with numbers behind it
# ("ich 31 32", "Jonas 34"), a letter only with a colon.
_BEFORE_NUMBERS: Final = re.compile(r"[^\W\d]+(?:\s+\d+)+|[a-o]\s*:.*", re.IGNORECASE | re.DOTALL)
# Never part of a name, however it is written: with one of them the text is a sentence or a question.
_NO_NAME: Final = _set(
    """ich du er sie es wir ihr mich dich uns euch mir dir ihm ihn ihnen sich mein meine dein deine sein seine unser
    unsere euer eure ein eine einen einem einer eines kein keine keinen dieser diese dieses das ist sind war waren bin
    bist seid hat haben habe hast hatte hatten wird werden wurde kann koennen koennt muss muessen soll sollen sollte
    wollen moechte moechten darf duerfen gibt geht gehen gehst kommt kommen macht machen brauchen braucht heisst heissen
    wie was wer wen wem wo wann warum wieso weshalb welche welcher welches wohin woher nicht nie nichts dass ob weil
    jahre jahr alt monate
    wenn als aber oder seit dann alleinerziehend schon mal gerade jetzt anders mehr so ja nein man hier dort"""
)
# Small words that belong to a name, but never begin one in lower case.
_PARTICLES: Final = _set(
    "von van de der den dem des di da la le zu zum zur am an im in auf bei und unter ueber ob fuer"
)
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
# What parents type when they do not answer: no, don't know, not now, what? One list for every question.
_NO_ANSWER: Final = _set(
    """nein nee ne noe nope no nix nichts ja jaa jau mhm hae wie was wozu wieso warum lol idk kp test schatz geheim
    privat
    getrennt verstorben geschieden weiss weissnicht passe skip stop stopp leider"""
)
# With these around it, the text still says nothing: "mach ich später", "sag ich dir morgen", "gute Nacht moss".
_SAYS_NOTHING: Final = (_NO_ANSWER - _set("getrennt verstorben geschieden")) | _set(
    """weisst sag sage frag frage mach mache ueberlegen ueberlege meinst meinen damit zeit moss nacht nochmal doch lass
    antworte antworten nachdenken schau schaue nach bescheid verstehe verstehen dazu dafuer darueber zum glueck"""
)
# What a parent says about a dog, a child or a Kita, and the word list has a noun for it too: "unser hund ist weg"
_PREDICATES: Final = _set(
    """weg klein gross suess alt jung lieb wild blind taub tot schwarz weiss braun grau rot blau gruen gelb bunt dick
    duenn faul frech brav treu gesund los zu auf aus ruede weibchen maennchen klasse spitze mist pech glueck leine
    futter
    urlaub baustelle pflicht thema essen spielen turnen basteln schlafen schwimmen singen lernen malen abholen bringen
    helfen"""
)
_TITLES: Final = _set("dr prof herr frau mr mrs st")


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


_HINT_TOPICS: Final[dict[str, Topic]] = {
    "animal": "animals",
    "person": "children",
    "shoe": "shoe",
    "place": "address",
    "institution": "institutions",
    "practice": "institutions",
    "rhythm": "paper",
    "stock": "food",
    "note": "circumstances",
    "any": "children",
}


def _sentence_hint(kind: str) -> Hint:
    return Hint(cli_text.SENTENCE_HINTS[kind], _HINT_TOPICS[kind])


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


_ALPHABETS: Final = _set("LATIN GREEK CYRILLIC ARMENIAN COPTIC CHEROKEE")


def _is_mixed(text: str) -> bool:
    return len({unicodedata.name(c, "").split(" ")[0] for c in text if c.isalpha()} & _ALPHABETS) > 1


_OPEN_A_NAME: Final = _PARTICLES | {"die", "das"}


def _is_small_word(key: str, before: str | None, is_last: bool) -> bool:
    """A word that stays small inside the name of a house or street: "Haus der kleinen Forscher", "Am alten Markt"."""
    return key in _PARTICLES or (before in _OPEN_A_NAME and not is_last and key[-2:] in ("en", "er", "es", "em"))


def _name(raw: str, *, lower: int = 1, explicit: bool = False, digits: bool = False, place: bool = False) -> str:
    """The name as it is stored. `lower`: how many words may all be in small letters ("filou").

    `explicit`: the parent wrote "heißt", so an everyday word is a name. `digits`: of a school or a street. `place`:
    a name that may have small words inside.
    """
    kept = plain(raw)
    if kept is None or "(" in kept or ":" in kept:
        raise _Unfit
    if place and kept.split()[1:] and kept[1:].islower():
        kept = kept[0].lower() + kept[1:]  # a phone writes the first word with a capital
    kept = re.sub(r"(?<=\w)[–—](?=\w)", "-", kept)  # "Kita–Kirche"
    kept = "".join(c if c.isalnum() or c in " .'-," else " " for c in kept)
    words = kept.strip(" .,'-").split()
    text = " ".join(words)
    keys = [_key(w) for w in words]
    if not any(c.isalpha() for c in text) or len(text) > MAX_NAME or len(words) > 8:
        raise _Unfit
    if _is_mixed(text):
        raise _Mixed
    if not explicit:
        if len(words) == 1 and _says_no(words[0], _NO_ANSWER):
            raise _Unfit
        if all(k in _EVERYDAY for k in keys):
            raise _Everyday(text)
    if any(k in _NO_NAME for k in keys) or (any(c.isdigit() for c in text) and not digits):
        raise _Unfit
    if not explicit and not place and len(words) > 1 and text.islower() and all(_speaks_of(w) for w in words):
        raise _Everyday(text)  # "noch eins unterwegs"
    if not explicit and len(words) == 1 and _speaks_of(words[0]) == "quality":
        raise _Everyday(text)  # "müde"
    small = [k in _PARTICLES for k in keys]
    if place:
        before = [None, *keys]
        small = [_is_small_word(k, before[n], n == len(keys) - 1) for n, k in enumerate(keys)]
    if any(w[0].islower() and not s for w, s in zip(words, small, strict=True)) or words[0][0].islower():
        if not (text.islower() or (place and small[0])) or len(words) > lower:
            raise _Unfit
        words = [w if n and small[n] else w[0].upper() + w[1:] for n, w in enumerate(words)]
    return " ".join(words)


def _says_no(word: str, words: frozenset[str]) -> bool:
    """Is it one of `words`, also drawn out ("nöö", "neeee")? Looked at as typed: `_key` turns "ö" into two letters."""
    word = word.casefold()
    return _key(re.sub(r"(.)\1+", r"\1", word)) in words or _key(re.sub(r"(.)\1{2,}", r"\1\1", word)) in words


def _speaks_of(word: str) -> Literal["quality", "noun"] | None:
    """What the word list of the filter says: a word that is no noun ("krank", "bellt"), a noun, or no word at all.

    Without the list every word counts as ordinary. The message then goes on to the filter, which refuses to send it.
    """
    try:
        if is_known(word[0].upper() + word[1:], False):
            return "noun"
        return "quality" if is_known(word.lower(), False) and _key(word) != "will" else None  # a name as well
    except WordListError:
        return "quality"


def is_everyday(name: str, *, person: bool) -> bool:
    """Is this one word more likely a word than the right name behind "Nein,"? "Nein, Halt!" is no correction.

    Animals, houses and streets are called by nouns ("Filou" is one in the list), so only a word written small counts
    there. A person is called by a noun only if it is a surname too.
    """
    if len(name.split()) != 1:
        return False
    try:
        if person:
            return is_known(name[0].upper() + name[1:], False) and not is_surname(name)
        return name.lower() in load().known
    except WordListError:
        return True


def _names_somebody(text: str, *, place: bool = False, before: str | None = None) -> Literal["name", "perhaps"] | None:
    """May this stand behind "ist" or a noun as a name? None: it is something else. `perhaps`: all words are nouns."""
    parts = text.split()
    keys = [_key(w) for w in parts]
    if not parts or not any(w[0].isalpha() for w in parts) or len(parts) > 6:
        return None
    unknown = False
    for n, (word, key) in enumerate(zip(parts, keys, strict=True)):
        if key in _TITLES:
            unknown = True
            continue
        behind = keys[n - 1] if n else before
        if behind and _is_small_word(key, behind, n == len(keys) - 1) and (place or key == "und"):
            continue
        if not key or key in _NO_NAME | _EVERYDAY | _NO_ANSWER | _PREDICATES | _PARTICLES or _group(key) is not None:
            return None
        kind = _speaks_of(word.strip(".,"))
        if kind == "quality":
            return None
        unknown = unknown or kind is None
        if word[0].islower() and not text.islower() and key not in _PARTICLES:
            return None
    return "name" if unknown else "perhaps"


_BETWEEN: Final = re.compile(r"\s*(?:[\n,;&+/]|\bund\b|\bu\b\.?)\s*", re.IGNORECASE)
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


_POLITE_START: Final = re.compile(
    r"(?:(?:hallo|hi|hey|moin|guten\s+(?:morgen|tag|abend)|moss|ach|äh|ähm|also|naja|bitte|nur|ja(?=\s*,))\b[\s,.!:-]*)+",
    re.IGNORECASE,
)
_POLITE_END: Final = re.compile(
    r"(?:[\s,.!-]+(?:bitte|danke|dankesch(?:ö|oe)n|vielen\s+dank|lg|gell)\b)+[\s.!]*\Z", re.IGNORECASE
)


def _to_the_point(text: str) -> str:
    """Without greeting, thanks and "bitte" around it: they would end up in the entry."""
    m = _POLITE_START.match(text)
    rest = text[m.end() :] if m else text
    rest = _POLITE_END.sub("", rest)
    if not _trim(rest) or re.search(rf"\b{_IS_CALLED}\Z", rest, re.IGNORECASE):  # "Unser Tier heißt Danke"
        rest = text
    # A phone writes only the first word with a capital: "Unser hund heißt filou" is a message in small letters.
    return rest[0].lower() + rest[1:] if rest[1:].islower() and len(rest.split()) > 1 else rest


_I_AM: Final = re.compile(
    r"(?P<said>ich\s+hei(?:ß|ss)e|mein\s+name\s+ist)\s+(?P<a>.+)|ich\s+bin\s+(?P<b>.+)", re.IGNORECASE
)
_AS_PARENT: Final = re.compile(
    r"\A(?:der|die)\s+(?:(?:mama|papa|mutter|vater)\b\s*)?|,\s*(?:der|die)\s+(?:mama|papa|mutter|vater)\Z",
    re.IGNORECASE,
)
_OF_SOMEBODY: Final = re.compile(r"(?:sie|er|es|das|wir|der\s+andere)\b", re.IGNORECASE)
_ALONE: Final = re.compile(
    r"(?:ich\s+bin\s+|bin\s+)?(?:alleinerziehend|nur\s+ich|ich\s+allein|alleine?)", re.IGNORECASE
)


def _own_name(text: str) -> str:
    """The name of the parent who writes. What names somebody else ("mein Mann heißt Jonas") never counts."""
    text = _trim(text)
    m = _I_AM.fullmatch(text)
    said = m is not None and m["said"] is not None
    if m is not None:
        text = _AS_PARENT.sub("", m["a"] or m["b"])
    parts = text.split()
    if _OF_SOMEBODY.match(text) or not parts:
        raise _Unfit
    if said is False and m is not None and _names_somebody(text) != "name":
        raise _Unfit  # "Ich bin die Letzte"
    if (
        _key(parts[-1]) == "willkommen"
        or any(_group(_key(w)) or _POSSESSED.fullmatch(_key(w)) or _BETWEEN.fullmatch(w) for w in parts)
        or "," in text
    ):
        raise _Unfit
    return _name(text, lower=2, explicit=said)


def _other_name(text: str) -> str:
    """The name of the other parent, so nothing that begins with "ich"."""
    if re.match(r"(?:ich|mein\s+name)\b", _trim(text), re.IGNORECASE):
        raise _Unfit
    text = re.sub(r"\A(?:(?:der|die)\s+)?(?:mama|papa)\s+(?=\S)", "sie ", _trim(text), flags=re.IGNORECASE)
    text = text if re.match(rf"sie\s+{_IS_CALLED}", text, re.IGNORECASE) else text.removeprefix("sie ")
    names = _names(text, lambda key: key in _PARENTS, 2)
    if len(names) != 1 or _group(_key(names[0])) is not None:
        raise _Unfit
    return names[0]


# ---- days --------------------------------------------------------------------------------------------------------

_MONTH: Final = "(?:" + "|".join(sorted(parse._MONTH_NUMBER, key=len, reverse=True)) + ")"
_DAY: Final = re.compile(
    r"(?<!\d)(?P<d>\d{1,2})(?:\.\s*(?P<m>\d{1,2})(?:\.\s*(?P<y>\d{4}))?|\.?\s*(?P<name>"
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
        if m is None and re.search(r"(?:\bund|,)\s+(?:ist|sind)\b", text[at:], re.IGNORECASE):
            raise _Unfit  # "Ben und ist da"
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

_HOUSE: Final = re.compile(
    r"\s+(?:(?:nr\.?|nummer)\s*)?\d{1,4}\s?[a-z]?(?:\s?[-/]\s?\d{1,4}\s?[a-z]?)?\Z", re.IGNORECASE | re.ASCII
)
_POSTCODE: Final = re.compile(r"\A(?:D\s?-?\s?)?\d{5}\s+", re.IGNORECASE | re.ASCII)
_TWO_PLACES: Final = re.compile(r"(?P<street>.+?)\s+(?:in\s+(?P<a>.+)|(?P<b>(?:D-?)?\d{5}\s.+))", re.IGNORECASE)
_AFTER_HOUSE: Final = re.compile(r"(?P<street>\D+\s\d{1,4}[a-z]?)\s+(?P<a>[^\W\d]\D+)(?P<b>)", re.IGNORECASE)
_PLACE_LABEL: Final = re.compile(r"\s*(?:stra(?:ß|ss)e|ort|wohnort|stadt|adresse|anschrift)\s*:", re.IGNORECASE)


def _street(raw: str) -> str:
    name = _HOUSE.sub("", _trim(raw))
    if re.search(r"\d(?!\d?\.\s\w)", name):  # "Straße des 17. Juni" keeps its number, everything else has none
        raise _Unfit
    return _name(name, lower=5, digits=True, place=True)


def _town(raw: str) -> str:
    return _name(_POSTCODE.sub("", _trim(raw)), lower=2)


def _address(text: str) -> tuple[Fact, ...]:
    """Street and town as two entries, without house number and postcode (decision D9)."""
    parts = [_PLACE_LABEL.sub("", p, count=1) for p in re.split(r"[\n,;]", text) if _trim(p)]
    if len(parts) > 2 and _key(parts[-1]) in ("deutschland", "germany"):
        parts.pop()
    if len(parts) == 1:
        m = _TWO_PLACES.fullmatch(_trim(parts[0])) or _AFTER_HOUSE.fullmatch(_trim(parts[0]))
        parts = [m["street"], m["a"] or m["b"]] if m else []
    if len(parts) != 2:
        raise _Unfit
    first, second = map(_trim, parts)
    swapped = _is_street(second.split()) and not _is_street(first.split()) and not _HOUSE.search(first)
    if _POSTCODE.match(first) or (_HOUSE.search(second) and not _HOUSE.search(first)) or swapped:
        first, second = second, first
    try:
        return _fact("place", _street(first)), _fact("place", _town(second))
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
    name = _name(" ".join(words), lower=6, explicit=explicit, digits=True, place=True)
    nouns = [_is_institution(_key(w)) for w in name.split()]
    if all(nouns) or sum(nouns) > 1:  # "Mia Kita Sonnenschein, Ben Schule am Park"
        raise _Unfit
    if noun is not None and not any(nouns):
        name = f"{noun[0].upper()}{noun[1:].lower()} {name}"
    if len(name) > MAX_NAME:
        raise _Unfit
    return _fact("institution", name)


def _fact(kind: Literal["institution", "practice", "place", "animal"], name: str, born: date | None = None) -> Fact:
    """An entry whose name the filter hides also in a shorter form. A person needs none: every word of the name counts
    alone there, but for titles and "Oma", and the second name of a person says what the family calls her."""
    return Fact(kind, name, _second_names(name), born_on=born)


def _second_names(name: str) -> tuple[str, ...]:
    """The pieces of a confirmed name that the filter has to hide as well, because it hides a name of ordinary words
    only as a whole.

    Every connected piece that begins and ends with a word that says something, and holds at least two of them; and the
    one word, if there is only one ("Kirche" of "Kita Kirche"). No word that says something: a small word of the
    filter, a bare number, the noun for the kind of house.

    The pairs of neighbours are always there; a name of `MAX_NAME` letters has room for them. The longer pieces follow,
    the shorter ones first, while the memory has room. Without them one ordinary word may stay beside a hidden pair.
    """
    words = list(re.finditer(r"[^\W_]+", name))
    ends = [m for m in words if not (_key(m[0]) in _FILTER_PARTICLES or m[0].isdigit() or _is_institution(_key(m[0])))]
    if len(ends) == 1:
        return (ends[0][0],) if ends[0][0] != name else ()
    pairs = [name[a.start() : b.end()] for a, b in pairwise(ends)]
    longer = [name[a.start() : b.end()] for n, a in enumerate(ends) for b in ends[n + 2 :]]
    found = [piece for piece in dict.fromkeys([*pairs, *sorted(longer, key=len)]) if piece != name]
    sizes = accumulate(len(piece) + 1 for piece in found)  # with its line end; the last one has none
    return tuple(piece for piece, size in zip(found, sizes, strict=True) if size - 1 <= MAX_SECOND_NAMES)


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
    rf"(?P<x>.+?)\s+(?:ist|sind|{_IS_CALLED})\s+(?:(?:auch|noch|jetzt)\s+)?{_POSSESSIVE}(?:\s+(?P<after>.+))?",
    re.IGNORECASE,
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
        return Found((_fact("practice", _name(text, lower=2, explicit=explicit)),))
    if group == "place":
        if _key(noun) not in _STREET:
            return Found((_fact("place", _town(text)),))
        street = _fact("place", _street(text))
        return Found((street,), street=street)
    names = _names(text, lambda key: _group(key) == group, 1 if group == "animal" else 2, explicit)
    if born is not None and len(names) != 1:
        raise _Unfit
    if group == "animal":
        return Found(tuple(_fact("animal", name, born) for name in names))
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
        if _key(x.split()[-1] if x else "") == "willkommen":
            return None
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
        if _group(_key(x.split()[-1])) is not None:  # "Oma ist unsere Rettung"
            return None
        near = any(_group(_key(w)) for w in words[:3])  # "Filou ist unser Hund und Minka unsere Katze"
        return _sentence_hint("any") if near or len(words) <= 2 else None
    try:
        born = _born(_DAY.fullmatch(tail["day"].strip()), today) if tail else None
        return _entries(group, words[-1], x, today, explicit=False, born=born)
    except _Unfit:
        return _sentence_hint(_HINT_OF[group])


# ---- somebody who joins the family -------------------------------------------------------------------------------
# Read here, so that a new name never goes to Claude. A message that names the family, or what somebody is to it, is
# one of these. One that does neither ("füge Milch hinzu") is one only if it holds a name that is no word.

_TO_US: Final = r"(?:zur\s+familie|zu\s+unserer\s+familie|in\s+(?:die|unsere)\s+familie)"
_ALSO: Final = r"(?:(?:auch|noch|jetzt|nun|neu|mit|schon)\s+)*"
_PLEASE: Final = r"(?:(?:bitte|mal|noch|doch|auch)\s+)*"
_ADD: Final = re.compile(
    r"(?:(?:(?:kannst|könntest|koenntest)\s+du|ich\s+(?:möchte|moechte|will|würde\s+gerne?))\s+(?:bitte\s+)?)?(?:"
    rf"(?:füge?|fuege?)\s+{_PLEASE}(?P<a>.+?)\s+(?:hinzu|dazu|ein)|nimm\s+{_PLEASE}(?P<b>.+?)\s+(?:mit\s+)?auf"
    rf"|trage?\s+{_PLEASE}(?P<c>.+?)\s+ein"
    r"|lege?\s+(?P<d>.+?)\s+an|(?:ergänze?|ergaenze?|speichere?|merke?\s+dir)\s+(?P<e>.+)"
    r"|(?P<f>.+?)\s+(?:hinzufügen|hinzufuegen|aufnehmen|eintragen|anlegen|ergänzen|ergaenzen))",
    re.IGNORECASE,
)
_BELONGS: Final = re.compile(
    rf"(?P<x>.+?)\s+(?:geh(?:ö|oe)r(?:t|en)\s+{_ALSO}(?:(?P<us>zu\s+uns|dazu)|{_TO_US})(?:\s+dazu)?"
    rf"|(?:ist|sind)\s+{_ALSO}(?:ein\s+)?(?:teil\s+(?:unserer|der)\s+familie|familienmitglied(?:er)?"
    r"|in\s+(?:der|unserer)\s+familie))",
    re.IGNORECASE,
)
_NEW_ONE: Final = re.compile(
    r"(?:(?:ein\s+|unser\s+|unsere\s+)?neue[srn]?|noch\s+eine?)\s+(?P<noun>\w+)"
    rf"(?:\s*[:,–-]\s*|\s+(?:{_IS_CALLED}|ist)\s+|\s+)(?P<x>.+)",
    re.IGNORECASE,
)
_NOBODY_NAMED: Final = re.compile(r"(?:ein\s+)?(?:neues\s+)?familienmitglied(?:\s+hinzuf(?:ü|ue)gen)?", re.IGNORECASE)
_MEMBER: Final = _set("familienmitglied familienmitglieder mitglied person")
_AS_WHAT: Final = re.compile(
    rf"(?P<x>.+?)(?:\s*,\s*|\s+als\s+|\s+)\(?(?:(?:{_POSSESSIVE}|eine?|neue[srn]?|weitere[srn]?)\s+)*(?P<noun>\w+)\)?",
    re.IGNORECASE,
)
_MR_AND_MRS: Final = _set("frau mann")  # in front of a name no word for the other parent
_THE_PARENT: Final = _set("mama papa mutter vater elternteil")
_FRIENDS: Final = _set("freunde freundinnen befreundet")
_RELATED: Final = _set("verwandt verwandte verwandter verwandten verwandtschaft")
_RELATION: Final = re.compile(
    rf"(?:(?:der|die|das|eine?)\s+(?P<n1>\w+)\s+von\s+(?P<w1>.+?)|(?P<w2>\w+?)s?\s+(?P<n2>\w+))\s+{_IS_CALLED}\s+"
    r"(?P<x1>.+)|(?P<x2>.+?)\s+ist\s+"
    r"(?:(?:der|die|das|eine?)\s+(?P<n3>\w+)\s+von\s+(?P<w3>.+)|(?P<w4>\w+?)s\s+(?P<n4>\w+))",
    re.IGNORECASE,
)
_CALLED_NOW: Final = re.compile(
    rf"(?P<x>.+?)\s+{_IS_CALLED}\s+(?:eigentlich|richtig|jetzt|nun|in\s+wirklichkeit|mit\s+vollem\s+namen)\s+(?P<y>.+)",
    re.IGNORECASE,
)
_A_NUMBER: Final = r"(?:(?:handy|telefon|mobil)?nummer|telefon)"
_MAY_WRITE: Final = re.compile(
    rf"(?:füge?|fuege?|nimm|trage?|ergänze?|speichere?)\s+(?:die\s+|noch\s+)*{_A_NUMBER}\s+(?:von|der|des)\b.*"
    rf"|{_A_NUMBER}\s+(?:von|der|des)\b.*\s(?:hinzufügen|hinzufuegen|eintragen|aufnehmen)"
    r"|(?P<x>.+?)\s+(?:soll|sollte|darf|kann|möchte|will)\s+(?:auch\s+|jetzt\s+|noch\s+)*(?:mit\s+)?(?:dir|moss)\s+"
    r"(?:auch\s+|jetzt\s+|noch\s+)*schreiben(?:\s+(?:können|koennen|dürfen|duerfen))?"
    r"|(?:kann|darf|soll)\s+(?P<y>.+?)\s+(?:auch\s+)?(?:mit\s+)?(?:dir|moss)\s+(?:auch\s+)?schreiben",
    re.IGNORECASE,
)


def _who_joins(text: str, today: date) -> Found | Hint | None:
    if _MAY_WRITE.fullmatch(text):
        return Hint(cli_text.WHO_MAY_WRITE_TEXT, "circumstances")
    try:
        return _right_name(text) or _of_whom(text) or _with_birthday(text, today) or _added(text, today)
    except _Unfit, _Everyday:
        return None


def _added(text: str, today: date) -> Found | Hint | None:
    names_family, noun = False, None
    if _NOBODY_NAMED.fullmatch(text):
        return _sentence_hint("person")
    if (m := _BELONGS.fullmatch(text)) is not None:
        rest, names_family = m["x"], m["us"] is None
    elif (m := _ADD.fullmatch(text)) is not None:
        rest = next(part for part in m.groups() if part)
        short = re.sub(rf"\s+{_TO_US}\Z", "", rest, flags=re.IGNORECASE)
        rest, names_family = short, short != rest
        if (inner := _NEW_ONE.fullmatch(rest)) is not None and _key(inner["noun"]) in _MEMBER:
            rest, names_family = inner["x"], True
    elif (m := _NEW_ONE.fullmatch(text)) is not None:
        rest, names_family = m["x"], _key(m["noun"]) in _MEMBER
        noun = None if names_family else m["noun"]
        if noun is not None and _group(_key(noun)) in (None, "place"):
            return None
    else:
        return None
    try:
        return _joining(rest, noun, today)
    except _Unfit, _Everyday:
        return _sentence_hint("person") if names_family else None


def _joining(text: str, noun: str | None, today: date) -> Found | Hint:
    """The people or animals in `text`, each with what it is: in front ("Oma Erna"), or once behind them all."""
    tail = re.search(_BORN.pattern + r"\Z", text, re.IGNORECASE)
    born = None
    if tail is not None:
        born, text = _born(_DAY.fullmatch(tail["day"].strip()), today), text[: tail.start()]
    behind = _AS_WHAT.fullmatch(_trim(text))
    if noun is None and behind is not None and (_group(_key(behind["noun"])) or _key(behind["noun"]) in _THE_PARENT):
        if _names_somebody(_trim(behind["x"]).split()[-1]) is not None:
            text, noun = behind["x"], behind["noun"]
            noun = "Partner" if _key(noun) in _THE_PARENT else noun
    found: list[Fact] = []
    unknown: list[str] = []
    for piece in filter(None, map(_trim, _BETWEEN.split(text))):
        words = piece.split()
        while len(words) > 1 and _key(words[0]) in _LEADS:
            words = words[1:]
        first = _key(words[0])
        is_noun = len(words) > 1 and first not in _MR_AND_MRS and _group(first) not in (None, "place")
        own = words[0] if is_noun else None
        name, what = " ".join(words[1:] if own else words), own or noun
        group = None if what is None else _group(_key(what))
        if _names_somebody(name, place=group == "institution") != "name" and what is None:
            raise _Unfit  # "Milch"
        if what is None or group is None:
            unknown.append(_name(name))
        elif _names_somebody(name, place=group == "institution") is None:
            raise _Unfit
        else:
            read = _entries(group, what, name, today, explicit=False, born=born)
            found += [one for one in read.contents if isinstance(one, Fact)]
    if unknown and not found and len(unknown) == 1:
        text = cli_text.WHO_IS_TEXT.format(name=cli_text.quote(unknown[0]))
        return Hint(text, "relatives", Part(unknown[0], None, None, asks_who=True))
    if unknown or not found:
        raise _Unfit
    return Found(tuple(found))


def _is_who(name: str, answer: str, today: date) -> Found | None:
    """The answer to "Wer ist Ben?": "unser Sohn", "Verwandtschaft", "ein Tier"."""
    keys = [_key(word) for word in _trim(answer).split()]
    said = [key for key in keys if _group(key) or key in _RELATED | _FRIENDS | _THE_PARENT]
    if len(said) != 1 or len(keys) > 5 or "nicht" in keys:
        return None
    [key] = said
    if key in _RELATED | _FRIENDS:
        return Found((Fact("person", name, role="relative" if key in _RELATED else "other"),))
    noun = "Partner" if key in _THE_PARENT else key
    group = _group(noun.lower())
    if _HINT_OF.get(group or "") not in ("animal", "person"):
        return None
    try:
        return _entries(group or "", noun, name, today, explicit=True, born=None)
    except _Unfit, _Everyday:
        return None


def _right_name(text: str) -> Found | None:
    """ "Ida heißt eigentlich Ida Beispiel"."""
    m = _CALLED_NOW.fullmatch(text)
    if m is None or _names_somebody(_without_noun(m["x"])[1]) is None:
        return None
    return Found((Detail(_name(m["x"], lower=2, explicit=True), called=_name(m["y"], lower=2, explicit=True)),))


def _without_noun(text: str) -> tuple[str | None, str]:
    first, _, rest = text.partition(" ")
    return (first, rest) if rest and _HINT_OF.get(_group(_key(first)) or "") == "person" else (None, text)


def _of_whom(text: str) -> Found | None:
    """ "Die Freundin von Mika heißt Ida". The child of somebody else is no child of this family."""
    m = _RELATION.fullmatch(text)
    if m is None:
        return None
    noun = m["n1"] or m["n2"] or m["n3"] or m["n4"]
    whose, name = m["w1"] or m["w2"] or m["w3"] or m["w4"], m["x1"] or m["x2"]
    if _HINT_OF.get(_group(_key(noun)) or "") != "person" or _names_somebody(whose) is None:
        return None
    if m["x2"] and _names_somebody(name) is None:
        return None
    made = _person(_name(name, lower=2, explicit=bool(m["x1"])), noun, None)
    return Found((made if made.role in ("relative", "other") else replace(made, role="relative"),))


def _with_birthday(text: str, today: date) -> Found | None:
    """ "Tante Paula hat am 3. Mai Geburtstag": who she is stands there, so she can be new. Without the year moss keeps
    the day as something that comes every year."""
    m = _BIRTHDAY_OF.fullmatch(text)
    day = None if m is None else _DAY.fullmatch(_trim(m["a"] or m["b"]))
    noun, name = (None, "") if m is None else _without_noun(m["who"])
    if day is None or noun is None or _names_somebody(name) is None:
        return None
    who = _person(_name(name, lower=2), noun, None)
    number, month, year = _day_parts(day)
    if year is not None:
        return Found((replace(who, born_on=_born(day, today)),))
    try:
        first = date(today.year, month, number)
        first = first if first > today else first.replace(year=today.year + 1)
    except ValueError:
        return None
    title = cli_text.BIRTHDAY_TITLE.format(name=who.nicknames[0] if who.nicknames else who.name)
    return Found((who, Rhythm(title, first, 12, "month", MONTHLY_LEAD, None)))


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
# "in der Langen Reihe" is in "Lange Reihe"; "in der Birken Allee" is in "Birken Allee"
_INFLECTED: Final = _set(
    """langen kurzen breiten schmalen engen weiten hohen tiefen alten neuen grossen kleinen schoenen gruenen roten
    weissen schwarzen blauen goldenen krummen geraden steilen stillen heiligen freien dunklen hellen oberen unteren
    vorderen hinteren mittleren inneren aeusseren ersten zweiten dritten"""
)
_NO_STREET: Final = _set("haus wohnung etage stock stockwerk zimmer hotel block nummer og eg woche")
_HOUSE_AT_END: Final = re.compile(r"[^\W\d]\s+\d{1,3}\s?[a-z]?\Z", re.IGNORECASE)
_OUR_X: Final = re.compile(rf"{_POSSESSIVE}\s+(?P<rest>.+)", re.IGNORECASE)
_GOES_TO: Final = re.compile(
    r"(?P<who>.+?)\s+(?:geht|gehen|ist|sind)\s+(?:(?:jetzt|nun|auch|(?:seit|ab)\s+\w+)\s+)?(?:in|auf)\s+"
    r"(?:die|den|das|der|dem)\s+(?P<noun>\S+)\s+(?P<name>.+)",
    re.IGNORECASE,
)


def _private_form(text: str, today: date) -> Found | Hint | None:
    try:
        return (
            _birthday_of(text, today)
            or _our_address(text)
            or _we_live(text)
            or _our_x(text, today)
            or _i_am(text)
            or _goes_to(text)
            or _we_have(text, today)
        )
    except _Unfit, _Everyday:
        return None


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
            street = _fact("place", _street(text))
            return Found((street,), street=street)
        return None
    return Found((street, town), street=street)


def _our_address(text: str) -> Found | Hint | None:
    m = _OUR_ADDRESS.fullmatch(text)
    if m is None:
        return None
    read = _full_address(m["a"])
    unread = read is None and m["a"][0].isupper() and _names_somebody(m["a"], place=True) is not None
    return _sentence_hint("place") if unread else read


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
            # "Am Markt" keeps its first word
            if len(words) == 2 and _key(words[0]) in _INFLECTED:
                words[0] = words[0][0].upper() + words[0][1:-1]
        else:
            words = [*m["in"].split(), *words]
            words[0] = words[0].capitalize()
        street = _fact("place", _street(" ".join(words)))
        town = m["a"] or m["b"] or m["c"]
        return Found((street, *(() if town is None else (_fact("place", _town(town)),))), street=street)
    if not re.match(r"in\s", where, re.IGNORECASE):
        return _full_address(where) if not re.match(r"(?:an|auf|bei)\b", where, re.IGNORECASE) else None
    where = where[3:].strip()
    for m in re.finditer(r",?\s+(?=(?:in|an|auf)\s+der\s|[ia]m\s)", where, re.IGNORECASE):
        read = _lived_in(where[m.end() :])  # "in Musterstadt in der Langen Reihe 12", but not "in Frankfurt am Main"
        if read is not None and read.street is not None:
            return Found((read.street, _fact("place", _town(where[: m.start()]))), street=read.street)
    return _full_address(where) if "," in where else Found((_fact("place", _town(where)),))


def _is_street(words: list[str]) -> bool:
    """Without a house number only what is called like a street: "in der Langen Reihe", not "in der Straße"."""
    last = _key(words[-1])
    named = _STREET_WORD.fullmatch(last) is not None and (len(words) > 1 or last not in _STREET)
    return named and (words[0][0].isupper() or " ".join(words).islower() and len(words) == 1)


def _our_x(text: str, today: date) -> Found | Hint | None:
    """ "Unser Hund Filou" and "Unser Hund ist Filou", and nothing after the name."""
    m = _OUR_X.fullmatch(text)
    parts = [] if m is None else m["rest"].split()
    at = next((n for n in (0, 1) if n < len(parts) and _group(_key(parts[n]))), None)
    if at is None:
        return None
    rest = parts[at + 1 :]
    says_is = bool(rest) and _key(rest[0]) in ("ist", "sind")
    return _called(parts[at], " ".join(rest[1:] if says_is else rest), says_is, today)


_KIND_OF_WORD: Final = re.compile(r"(?:ung|heit|keit|termin|arzt|futter|kurs|schule|fest|feier)\Z")


def _called(noun: str, name: str, says_is: bool, today: date) -> Found | Hint | None:
    """The entry for `name` as what `noun` says, if it is a name at all. If only perhaps, moss shows the example: that
    keeps the text on the device."""
    group = _group(_key(noun)) or ""
    parts = name.split()
    if says_is and len(parts) > 1 and _key(parts[0]) in ("der", "die", "das"):
        parts.pop(0)
        if group == "institution" and len(parts) > 1 and _is_institution(_key(parts[0])):
            noun = parts.pop(0)
    name = " ".join(parts)
    if group in ("institution", "practice", "place") and not says_is:
        return None
    sure = _names_somebody(name, place=group in ("institution", "place"))
    if sure is None or not (name.islower() or name[0].isupper()):
        return None
    if sure == "perhaps" and (_KIND_OF_WORD.search(_key(name)) or (name.islower() and noun[0].isupper())):
        return None  # "unser hund impfung", "Unsere Straße ist laut"
    if sure == "perhaps" and not (group in ("animal", "institution") or _is_street(name.split())):
        return _sentence_hint(_HINT_OF[group])
    return _entries(group, noun, name, today, explicit=True, born=None)


_WE_HAVE: Final = re.compile(
    r"(?:wir\s+haben|ich\s+habe)\s+(?:(?:jetzt|nun|auch|noch|seit\s+\w+)\s+)*"
    r"(?:eine?n?|zwei|drei|vier|\d)\s+(?:\w+\s+)?(?P<noun>\w+)"
    r"(?:,?\s+(?:der|die|das)\s+(?P<d>\w+)\s+"
    + _IS_CALLED
    + r"|,?\s+(?:und\s+)?(?:(?:der|die|das|er|sie|es)\s+"
    + _IS_CALLED
    + r"|namens|mit\s+(?:dem\s+)?namen)\s+(?P<a>.+)|[,:]\s*(?P<b>.+))"
    rf"|{_POSSESSIVE}\s+(?:\w+\s+)?(?P<noun2>\w+)\s+ist\s+(?:da|hier|eingezogen)\s+und\s+{_IS_CALLED}\s+(?P<c>.+)",
    re.IGNORECASE,
)


def _we_have(text: str, today: date) -> Found | Hint | None:
    """ "Wir haben einen Hund, der heißt Filou"."""
    m = _WE_HAVE.fullmatch(text)
    noun = None if m is None else m["noun"] or m["noun2"]
    if m is None or noun is None or _HINT_OF.get(_group(_key(noun)) or "") not in ("animal", "person"):
        return None
    if m["b"] is not None:
        return _called(noun, m["b"].replace(",", " und"), False, today)
    return _entries(_group(_key(noun)) or "", noun, m["a"] or m["c"] or m["d"], today, explicit=True, born=None)


def _i_am(text: str) -> Found | None:
    """ "Ich heiße Jonas", "Ich bin der Jonas". Behind "ich bin" only what is no word: not "Ich bin die Letzte"."""
    m = _I_AM.fullmatch(text)
    if m is None:
        return None
    me = Fact("person", _own_name(text), role="parent")
    return Found((me,), own=me)


def _goes_to(text: str) -> Found | None:
    """ "Mia geht in die Kita Sonnenschein": only the Kita is new, Mia is somebody the parents tell about elsewhere."""
    m = _GOES_TO.fullmatch(text)
    if m is None or not _is_institution(_key(m["noun"])) or _names_somebody(m["who"]) is None:
        return None
    noun, name, before = m["noun"], m["name"], None
    first, _, rest = name.partition(" ")
    if rest and (first == "am" or (first[0].isupper() and _key(first) in _OPEN_A_NAME)):  # "Kita Die kleinen Strolche"
        before, rest = _key(first), rest
    else:
        rest = name
    if _names_somebody(rest, place=True, before=before) is None:
        return None
    return Found((_institution(f"{noun.lower() if name.islower() else noun} {name}", explicit=True),))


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
        rf"(?:am\s+)?(?P<day8>{_WEEKDAY})s?,?\s+alle\s+(?P<days0>{_COUNT})\s+tage",
        rf"alle\s+(?P<weeks>{_COUNT})\s+wochen(?:\s+" + _ON_WEEKDAY % "day1" + ")?",
        rf"alle\s+(?P<days>{_COUNT})\s+tage(?:\s+" + _ON_WEEKDAY % "day2" + ")?",
        r"(?:jede\s+(?:(?P<nth1>zweite|dritte|vierte|[234]\.)\s+)?woche|w(?:ö|oe)chentlich)(?:\s+"
        + _ON_WEEKDAY % "day3"
        + ")?",
        rf"(?:immer\s+)?jede[nr]?\s+(?:(?P<nth2>zweite|dritte|vierte|[234]\.)n?\s+)?(?P<day4>{_WEEKDAY})",
        rf"(?:immer\s+)?(?P<day5>{_WEEKDAY})s",
        rf"immer\s+(?:am\s+(?P<day6>{_WEEKDAY})|(?P<day7>{_WEEKDAY})(?!\s*abend))",
        r"(?:jeden\s+monat|monatlich)(?:\s+am\s+(?P<of1>\d{1,2})\b\.?)?",
        r"(?:immer\s+)?(?:am|jeden)\s+(?P<of2>\d{1,2})\.\s+(?:im|jeden|des)\s+monats?",
        rf"alle\s+(?P<months>{_COUNT})\s+monate(?:\s+am\s+(?P<of3>\d{{1,2}})\b\.?)?",
        rf"alle\s+(?P<years>{_COUNT})\s+jahre",
        r"(?P<quarter>viertelj(?:ä|ae)hrlich)|(?P<half>halbj(?:ä|ae)hrlich)|(?P<year>jedes\s+jahr|j(?:ä|ae)hrlich)",
    )
)
_BARE_WEEKDAY: Final = re.compile(rf"(?:am\s+)?(?P<day7>{_WEEKDAY})", re.IGNORECASE)
_FROM: Final = re.compile(
    r"[\s,]*\b(?:ab|(?:das\s+)?n(?:ä|ae)chste[ns]?\s+mal(?:\s+am)?)\s+(?:dem\s+)?(?P<day>\d.*?)(?=,|\s+meldung\b|\Z)",
    re.IGNORECASE,
)
_REPORT: Final = re.compile(r"[\s,]*\b(?:mit\s+)?meldung\b(?P<at>.*)\Z", re.IGNORECASE)
_CLOCK: Final = re.compile(r"(?:um\s+)?(?P<h>\d{1,2})(?:[:.](?P<m>\d{2}))?(?:\s*uhr)?", re.IGNORECASE | re.ASCII)
# a rhythm, but one that moss cannot store
_OTHER_CADENCE: Final = re.compile(
    rf"\b(?:jede[nrs]?|alle|t(?:ä|ae)glich|jeden\s+tag|jede[nrs]?\s+\d\.\s+und\s.*"
    rf"|(?:jeden|am)\s+(?:ersten|letzten|1\.)\s+{_WEEKDAY}.*|\w+mal\s+(?:im|in\s+der|pro|die)\s+(?:woche|monat|jahr)\w*)\Z",
    re.IGNORECASE,
)
_CADENCE_WORDS: Final = _set(
    "ab seit bis jede jeden jeder jedes alle woche wochen monat monats monate jahr tag tage und immer"
) | {_key(day) + s for day in (*parse._WEEKDAYS, "sonnabend") for s in ("", "s")}
_TAKES_PLACE: Final = _set("ist wird kommt")
# "14-tägig" is "alle 14 Tage", "zweiwöchentlich" is "alle zwei Wochen"
_NUMBERS: Final = {**parse._NUMBER_OF, "vierzehn": 14}
_IN_ONE_WORD: Final = re.compile(
    r"\b(?P<n>\d{1,2}|"
    + "|".join(_NUMBERS)
    + r")[\s-]*(?:(?P<days>t(?:ä|ae)g(?:ig|lich))|(?P<weeks>w(?:ö|oe)ch(?:ig|entlich))"
    r"|(?P<months>monatlich)|(?P<years>j(?:ä|ae)hrlich))\b",
    re.IGNORECASE,
)
# Something is said about how often, and moss does not know what: it asks, it never leaves it out.
_UNKNOWN_CADENCE: Final = re.compile(
    r"\S*(?:taegig|taeglich|woechig|woechentlich|monatlich|jaehrlich|rhythmus|turnus)e?[nrs]?|takt|\w*[^\W\d]mal|\d+x|kw"
    r"|\d*(?:tg|tgl|taegl|woech|woechentl|mtl)|selten|manchmal|meist|meistens|oft|nur|sommer|winter|ferien|schulzeit"
    r"|abwechselnd|wechsel|ausser|(?:erste|letzte|naechste|vorletzte|ungerade)[nrs]?|oder"
)
_ENDS_IT: Final = _set(
    """faellt entfaellt ausfall ausgefallen loesche loesch loeschen entferne entfernen stopp stoppe stoppen schluss
    streich streiche streichen beende beenden beendet gekuendigt
    abbestellen abbestellt abgesagt absagen aufhoeren pausieren pause vorbei"""
)
_DAYTIME: Final = _set("frueh morgens vormittags mittags nachmittags abends nachts immer")
_ABOUT_PAPER: Final = _set(
    "der die das papiermuell papiertonne papier muell tonne blaue kommt wird ist abgeholt geholt geleert bei uns"
)
_SHORT_DAYS: Final = dict(zip(("mo", "di", "mi", "do", "fr", "sa", "so"), parse._WEEKDAYS, strict=True))
_TAKEN: Final = _set("abgeholt geholt geleert dran statt")
# "immer Mittwoch Abend": done in that evening, so moss reports it then and not on the evening before
_IN_THE_EVENING: Final = re.compile(rf"\b(?P<day>{_WEEKDAY})(?P<s>s?)(?:(?P<one>abends?)|\s+abends?)\b", re.IGNORECASE)
_FETCHED: Final = re.compile(r"\b(?:ab)?geholt\b|\bgeleert\b|\bkommt\b", re.IGNORECASE)  # it must stand outside before
_PUT_OUT: Final = re.compile(  # "muss raus", "an die Straße stellen": what has to be done with a bin is not its name
    r"\b(?:(?:hin)?raus(?:ge(?:stellt|bracht)|stellen|bringen)?|(?:an|auf)\s+die\s+stra(?:ß|ss)e|vor\s+die\s+t(?:ü|ue)r)"
    r"(?:\s+(?:gestellt|gebracht|stellen|bringen))?(?:\s+werden)?\s*\Z",
    re.IGNORECASE,
)
_MUST: Final = re.compile(r"\b(?:wir\s+)?(?:muss|m(?:ü|ue)ssen|soll|sollen)\b(?:\s+wir\b)?", re.IGNORECASE)
_ASKS_MUST: Final = re.compile(r"\s*(?:muss|m(?:ü|ue)ssen|soll|sollen)\b", re.IGNORECASE)
_AT_THAT_TIME: Final = re.compile(r"\s+um\s+(?P<h>\d{1,2})(?P<m>[:.]\d{2})?(?:\s*uhr)?(?!\w)", re.IGNORECASE)
_TELL_ME: Final = re.compile(
    r"[\s,.;]+(?:und\s+)?(?:bitte\s+)?(?:sag|gib)\s+(?:mir|uns)\s+(?:(?:da|dann|bitte|immer|dazu)\s+)*bescheid\Z",
    re.IGNORECASE,
)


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
    parts = [w for w in left + right if _key(w) not in _DAYTIME]
    keys = [_key(w) for w in parts]
    if "gerade" in keys and {"woche", "wochen", "kw"} & {*keys}:
        raise _Cadence
    if not parts or len(parts) > 6 or any(k in _NO_NAME | _ENDS_IT for k in keys):
        return None
    # "Bis montags", "Endlich freitags": nothing it could be about
    if all(k in _EVERYDAY | _CADENCE_WORDS or _speaks_of(w) == "quality" for w, k in zip(parts, keys, strict=True)):
        return None
    if any(k in _CADENCE_WORDS or _UNKNOWN_CADENCE.fullmatch(k) for k in keys):  # "jeden Mittwoch und Samstag"
        raise _Cadence
    title = plain(" ".join(parts))
    if title is None or not any(c.isalpha() for c in title) or len(title) > MAX_NAME:
        raise _Cadence
    return title[0].upper() + title[1:]


def _rhythm(text: str, today: date, title: str | None = None) -> Found | Hint | None:
    """ "Papiermüll alle 2 Wochen mittwochs ab 27.1., Meldung um 18 Uhr". With a `title` the text is only the rhythm."""
    rest = _IN_ONE_WORD.sub(_in_words, text)
    if title is None:
        rest = _TELL_ME.sub("", rest)
    start_text = report = None
    m = _FROM.search(rest)
    if m is not None:
        start_text, rest = m["day"], rest[: m.start()] + " " + rest[m.end() :]
    m = _REPORT.search(rest)
    if m is not None:
        report, rest = m["at"], rest[: m.start()]
    # only for what has to be put out: a course in the evening is told on the day before, like every rhythm
    is_out = title is None and _PUT_OUT.search(_trim(_AT_THAT_TIME.sub("", rest))) is not None
    is_fetched = _FETCHED.search(rest) is not None
    is_evening = is_out and not is_fetched and _IN_THE_EVENING.search(rest) is not None
    if is_out or (title is None and is_fetched):
        rest = _IN_THE_EVENING.sub(lambda m: m["day"] + ("s" if m["s"] or m["one"] == "abends" else ""), rest)
    if is_evening and report is None and (m := _AT_THAT_TIME.search(rest)) is not None:  # "um 7" is 19:00 then
        report = f"{int(m['h']) + 12 * (int(m['h']) < 12)}{m['m'] or ''}"
        rest = rest[: m.start()] + rest[m.end() :]
    found = next((m for m in (c.search(rest) for c in _CADENCES) if m), None)
    if found is None and title is not None:
        day = " ".join(w for w in rest.split() if _key(w) not in _ABOUT_PAPER | _DAYTIME)
        found = _BARE_WEEKDAY.fullmatch(_SHORT_DAYS.get(_key(day), _trim(day)))
        rest = rest if found is None else day
    hint = _sentence_hint("rhythm")
    try:
        if found is None:
            other = _OTHER_CADENCE.search(_trim(rest))
            about = None if other is None else _title(_trim(rest)[: other.start()], "")
            return hint if about is not None and len(about.split()) <= 2 else None
        if title is None:
            title = _title(*_put_out(rest[: found.start()], rest[found.end() :]))
            if title is None:
                return None
        elif (
            any(
                _key(w) not in _ABOUT_PAPER | _DAYTIME
                for w in f"{rest[: found.start()]} {rest[found.end() :]}".split()
                if _trim(w)
            )
            and found.re is not _BARE_WEEKDAY
        ):
            raise _Cadence
        unit, every, weekday, day = _cadence_of(found)
        start = None if start_text is None else _start(start_text, today)
        at = None if report is None else _clock(report)
        if not 1 <= every <= 99:
            raise _Cadence
        if start is None and weekday is None and day is None:
            missing = f"{title} alle {every} {'Wochen' if unit == 'week' else 'Monate'}"
            if unit == "week":
                return Hint(cli_text.WEEKDAY_HINT.format(text=missing), "paper")
            following = _first_with(1, today + timedelta(1))
            return Hint(cli_text.FIRST_DAY_HINT.format(text=missing, day=f"{following:%d.%m.%Y}"), "paper")
        first = start or today + timedelta(1)
        if weekday is not None:
            first += timedelta((weekday - first.weekday()) % 7)
        elif day is not None:
            first = _first_with(day, first)
    except _Cadence, ValueError, OverflowError:
        return hint
    if unit == "week":
        lead = 0 if is_evening and weekday is not None else WEEKLY_LEAD
        content = Rhythm(title, first, every, unit, lead, at or WEEKLY_AT)
    else:
        content = Rhythm(title, first, every, unit, MONTHLY_LEAD, at)
    if _is_quiet(content):
        since = f" ab {first:%d.%m.%Y}" if start is not None else ""
        out = " abend raus" if is_evening and every == 1 else ""
        better = f"{title} {_cadence_text(content)}{out}{since}, Meldung um {WEEKLY_AT.hour} Uhr"
        return Hint(cli_text.QUIET_HINT.format(text=better), "paper")
    return Found((content,))


def _put_out(before: str, after: str) -> tuple[str, str]:
    """The words around a rhythm without "muss ... raus": "Restmüll muss", "raus" is about "Restmüll"."""
    out = _PUT_OUT.search(_trim(f"{before} {after}"))
    if out is None or _ASKS_MUST.match(before):  # "Muss der Restmüll immer mittwochs raus"
        return before, after
    left = _MUST.sub(" ", _trim(f"{before} {after}")[: out.start()], count=1)
    return re.sub(r"\A\s*den\s+", "", left, flags=re.IGNORECASE), ""


def _in_words(m: re.Match[str]) -> str:
    unit = "Tage" if m["days"] else "Wochen" if m["weeks"] else "Monate" if m["months"] else "Jahre"
    return f"alle {_NUMBERS.get(m['n'].lower(), m['n'])} {unit}"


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
    counted = _COUNT_WORD.sub(_as_digits, body)
    per = _PER_DAY.search(counted)
    if per is not None:
        body = counted
    if per is None:
        m, name = _AMOUNT.match(_trim(body)), _label(head)
        if not colon or m is None or not m["u"] or _key(m["u"]) not in _UNITS or name is None:
            return None
        if m[0] == _trim(body):
            return Hint(cli_text.DAILY_USE_HINT.format(text=f"{name}: {m[0]}"), "food")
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


# "Katzenfutter wird knapp, noch 6 Dosen. Krümel frisst 2 am Tag": every clause has to say one of these three things.
_CLAUSES: Final = re.compile(r"[.!;\n]+(?!\d)\s*|,(?!\d)\s*|\s+(?:und|aber)\s+|\s+[-–]\s+", re.IGNORECASE)
_LOW: Final = re.compile(
    r"(?P<thing>.+?)\s+(?:wird|werden|ist|sind|geht|gehen)\s+"
    r"(?:(?:langsam|bald|fast|auch|schon|wieder|jetzt|gleich|so|echt|ziemlich|mal)\s+)*"
    r"(?P<how>knapp|alle|leer|aus|zu\s*ende|zur\s+neige)(?:\s+(?P<rest>.+))?",
    re.IGNORECASE,
)
_LEFT: Final = re.compile(
    r"(?:(?:wir\s+haben|ich\s+habe?|haben|es\s+sind|da\s+sind|sind)\s+)?(?P<only>nur\s+)?noch\s+(?P<only2>nur\s+)?"
    r"(?:(?:ca\.?|circa|etwa|ungef(?:ä|ae)hr|rund)\s+)?"
    r"(?P<n>\d{1,5}(?:[.,]\d{1,2})?)(?P<what>(?:\s*[^\W\d_]+(?:\s+[^\W\d_]+){0,3}?)?)(?:\s+(?:da|(?:ü|ue)brig|hier|im\s+haus))?",
    re.IGNORECASE,
)
_USE_BEHIND: Final = re.compile(
    r"\b(?:(?:am|pro|je)\s+tag|t(?:ä|ae)glich)\s+(?:(?:geht|gehen|brauchen\s+wir)\s+)?"
    r"(\d{1,5}(?:[.,]\d{1,2})?(?:\s+(?!(?:weg|drauf)\b)[^\W\d_]+)?)(?:\s+(?:weg|drauf))?\Z",
    re.IGNORECASE,
)
_USES: Final = _set(
    """frisst fressen braucht brauchen brauche trinkt trinken verbraucht verbrauchen nimmt nehmen isst essen geht gehen
    weg drauf wir ich sie er es davon"""
)
_BARE_NUMBER: Final = re.compile(  # the whole answer to "Wie viel ist noch da?"
    r"(?:(?:so|etwa|ca\.?|circa|ungef(?:ä|ae)hr|rund|nur|noch|genau|es\s+sind|wir\s+haben)\s+)*"
    r"(?P<n>\d{1,5}(?:[.,]\d{1,2})?)(?:\s*(?P<u>[^\W\d_]+))??(?:\s+(?:da|(?:ü|ue)brig))?",
    re.IGNORECASE,
)
_DOES_NOT_KNOW: Final = re.compile(
    r"(?:(?:das\s+)?wei(?:ß|ss)\s+(?:ich\s+)?(?:(?:gerade|grad|auch|es)\s+)*nicht(?:\s+genau)?"
    r"|keine\s+ahnung|kommt\s+drauf\s+an|(?:ganz\s+)?(?:unterschiedlich|verschieden))",
    re.IGNORECASE,
)
_ARTICLE: Final = re.compile(r"\A(?:das|die|der|den|unser[en]?|auch)\s+", re.IGNORECASE)
# what is done with things that are counted; the word list calls "Bohnen" and "Linsen" verbs too
_CHORES: Final = tuple(
    _set(
        """packen kaufen holen bringen besorgen waschen spuelen streichen kleben fuellen tragen raeumen putzen trinken
        essen backen leeren falten stellen machen schneiden"""
    )
)
_NO_STOCK: Final = _set(  # it can run short, and nobody counts it
    "zeit geld budget platz akku batterie handy tank auto schlaf geduld kraft nerven urlaub schule film spiel"
)
_HOW_MUCH_LEFT_TEXT: Final = "Wie viel ist noch da? Schreib es in einem Satz, zum Beispiel: {name}: 6 Stück, {per}"
_NO_STOCK_YET_TEXT: Final = (
    "{name} steht noch nicht bei euren Vorräten. Soll ich mitrechnen, sag mir, wie viel da ist "
    "und wie viel ihr am Tag braucht, zum Beispiel: {typed}: 6 Stück, 2 am Tag\nOder nur einmal "
    "daran denken: Erinnere mich morgen um 10 Uhr an {typed}"
)
_STOCK_AGAIN_TEXT: Final = (
    "Wie viel {typed} ist noch da, und wie viel braucht ihr am Tag? Zum Beispiel: {typed}: 6 Stück, 2 am Tag"
)


def _thing(raw: str) -> str | None:
    """What a supply is of, or None: a person, an animal or something nobody counts."""
    name = _label(_ARTICLE.sub("", _trim(raw), count=1))
    keys = [] if name is None else [_key(w) for w in name.split()]
    if any(k in _NO_STOCK for k in keys) or (keys and _group(keys[-1])):  # "Kinder Shampoo" is no child
        return None
    return name


def _running_low(text: str, today: date) -> Found | Hint | None:
    """A supply told in everyday words. One clause that says something else, and it is None: nothing gets lost."""
    if "?" in text:
        return None
    thing = amount = use = None
    is_low = is_gone = False
    clauses = [clause for clause in _CLAUSES.split(_trim(text)) if clause.strip()]
    while clauses:
        clause = clauses.pop(0).strip()
        low = _LOW.fullmatch(clause)
        if low is not None:
            if thing is not None or (thing := _thing(low["thing"])) is None:
                return None
            is_low, is_gone = True, low["how"].lower() == "alle"
            clauses[:0] = [low["rest"]] if low["rest"] else []
            continue
        clause = _COUNT_WORD.sub(_as_digits, clause)
        if (per_day := _use_per_day(clause)) is not None:
            if use is not None:
                return None
            use = per_day
            continue
        left = _LEFT.fullmatch(clause)
        if left is None or amount is not None:
            return None
        unit, *named = left["what"].split() or [""]
        if unit and _key(unit) not in _UNITS:  # "noch 20 Windeln", "noch 3 Tage"
            unit, named = "", [unit, *named]
        if named and (thing is not None or (thing := _thing(" ".join(named))) is None):
            return None
        amount = f"{left['n']} {_shown_unit(unit) if unit else ''}".strip()
        is_low |= bool(left["only"] or left["only2"])
        if named and use is None and not clauses:
            if not unit:  # "nur noch 3 Tage Schule"
                return None
            if _key(named[-1]).endswith(_CHORES):  # "2 Kisten packen"
                return None
    if thing is None:
        return None
    if amount is None or use is None:
        part = Part(thing, amount, use)
        if amount is None and use is None:
            return Hint(short_hint(thing, is_stored=False).text, "food", part) if is_gone else None
        if amount is None:
            text = _HOW_MUCH_LEFT_TEXT.format(name=thing, per=f"{use} am Tag")
        else:
            text = cli_text.DAILY_USE_HINT.format(text=f"{thing}: {amount}")
        return Hint(text, "food", part) if is_low else None
    return _stock(f"{thing}: {amount}, {use} am Tag", today)


def _use_per_day(clause: str) -> str | None:
    """ "Krümel frisst 2 am Tag", "am Tag gehen 2 weg", or None: it says something else too."""
    clause = _USE_BEHIND.sub(r"\1 am Tag", clause)
    per = _PER_DAY.search(clause)
    if per is None:
        return None
    beside = [_key(w) for w in re.findall(r"\w+", clause[: per.start()] + clause[per.end() :])]
    who = [k for k in beside if k not in _USES | _FILLERS]
    if len(who) > 2 or any(k in _NO_NAME for k in who) or (who and len(who) == len(beside)):
        return None
    return f"{per['n']} {per['u'] or ''}".strip()


def completed(part: Part, answer: str, today: date) -> Found | None:
    """The supply with the answer to the question of moss: "2 am Tag", or only "2"."""
    if "?" in answer:
        return None
    if part.asks_who:
        return _is_who(part.thing, answer, today)
    said = _COUNT_WORD.sub(_as_digits, _trim(answer))
    bare = _BARE_NUMBER.fullmatch(said)
    number = None
    if bare is not None and (bare["u"] is None or _key(bare["u"]) in _UNITS):
        number = f"{bare['n']} {_shown_unit(bare['u']) if bare['u'] else ''}".strip()
    amount, use = part.amount or number, part.use or _use_per_day(said) or number
    if amount is None or use is None:
        return None
    found = _stock(f"{part.thing}: {amount}, {use} am Tag", today)
    return found if isinstance(found, Found) else None


def with_known_use(part: Part, stored: Stock, today: date) -> Found | None:
    """The supply with the use per day that moss knows already. None: it is counted in something else."""
    unit = stored.label.rpartition(" (")[2].removesuffix(")") if stored.label.endswith(")") else ""
    amount = f"{part.amount} {unit}" if (part.amount or "").replace(",", "").replace(".", "").isdigit() else part.amount
    found = _stock(f"{part.thing}: {amount}, {_shown_number(stored.per_day)} {unit} am Tag", today)
    return found if isinstance(found, Found) and found.contents[0].label == stored.label else None


def _as_digits(m: re.Match[str]) -> str:
    return str(parse._NUMBER_OF.get(m[0].lower(), 1))


@dataclass(frozen=True, repr=False)
class Short:
    """What a parent says is running out. `is_plain`: nothing stands behind it that can turn the sense, as in "Die Äpfel
    sind alle faul". `rest`: what else the message says, in its own words."""

    name: str
    is_plain: bool
    rest: tuple[str, ...]


def runs_short(text: str) -> Short | None:
    """The first thing that is running out, whatever else stands in the message. None: nothing, or a question."""
    text = _trim(text)
    ends = [(m.start(), m.end()) for m in _CLAUSES.finditer(text)]
    spans = list(zip((0, *(end for _, end in ends)), (*(start for start, _ in ends), len(text)), strict=True))
    found, rest = None, list[tuple[int, int]]()
    for start, end in [] if "?" in text else spans:
        clause = text[start:end].strip()
        low = _LOW.fullmatch(clause)
        if found is None and low is not None and (name := _thing(low["thing"])) is not None:
            found = name, low["rest"] is None or low["how"].casefold() == "knapp"
        elif found is not None and (_LEFT.fullmatch(clause) or _use_per_day(_COUNT_WORD.sub(_as_digits, clause))):
            pass  # how much of it is left
        elif clause and rest and rest[-1][1] == spans[spans.index((start, end)) - 1][1]:
            rest[-1] = rest[-1][0], end  # they stood side by side
        elif clause:
            rest.append((start, end))
    return None if found is None else Short(*found, tuple(text[start:end].strip() for start, end in rest))


def does_not_know(answer: str) -> bool:
    return _DOES_NOT_KNOW.fullmatch(_trim(answer)) is not None


def short_hint(name: str, *, is_stored: bool) -> Hint:
    """How to tell moss about this supply. `is_stored`: it is stored already."""
    text = _STOCK_AGAIN_TEXT if is_stored else _NO_STOCK_YET_TEXT
    return Hint(text.format(name=cli_text.quote(name), typed=name), "food")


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
_SOME_DAY: Final = datetime(2027, 1, 1, 12, tzinfo=TZ)
_SENTENCE_END: Final = re.compile(r"(?<=[a-zäöüß]{3}[.!?])\s+|\n")
_AND: Final = re.compile(r",?\s+und\s+|,\s+|\n", re.IGNORECASE)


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
    typed, text = text, _to_the_point(text)
    if not _trim(text) or _is_for_plans(text) or _key(text.split()[0]) == "vergiss":
        return None
    if not isinstance(by_code(text, _SOME_DAY), NoReminder):
        return None
    # as typed first: "nur" in "nur noch 3 Rollen" is no politeness
    if (low := _running_low(typed, today) or _running_low(text, today)) is not None:
        return low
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
        if whole is None and len(parts) > 1 and sign is _SENTENCE_END and isinstance(parts[0], Found):
            return _sentence_hint("any")
    return whole


def _is_for_plans(text: str) -> bool:
    return _key(text.split()[0]) in chat_plans.OPENINGS or _BEFORE_NUMBERS.fullmatch(_trim(text)) is not None


def _one_sentence(text: str, today: date) -> Found | Hint | None:
    asks = "?" in text
    text = _trim(text)
    try:
        return (
            _who_joins(text, today)
            or _about_someone(text, today)
            or _private_form(text, today)
            or _shoe_sentence(text, today)
            or _stock(text, today)
            or (None if asks and _PUT_OUT.search(text) else _rhythm(text, today))
        )
    except _Birthday:
        return Hint(cli_text.BIRTHDAY_HINT, "birthday")
    except _Mixed:
        return Hint(cli_text.LETTERS_HINT, "children")


def _circumstance(text: str) -> Found | Hint:
    kept = plain(text)
    kept = None if kept is None else kept.strip(" .!")
    if not kept or len(kept) > MAX_NOTE or not any(c.isalpha() for c in kept):
        return _sentence_hint("note")
    return Found((Fact("circumstance", kept),))


# "nein haben wir nicht", "gibts keinen", "keine, zum Glück": one word that says none, and nothing but these around it
_SAY_NONE: Final = _set("kein keine keiner keins keines keinen")
_AROUND_NONE: Final = _set(
    """nein nee ne noe leider zum glueck haben hab wir ich habe gibt gibts es bei uns noch gar mehr im moment momentan
    derzeit gerade aktuell zurzeit bisher da eins"""
)
_CAN_BE_NONE: Final[frozenset[Topic]] = frozenset(
    {"partner", "children", "institutions", "animals", "paper", "food", "relatives", "circumstances"}
)
_NONE_NOUNS: Final = _set("elternteil papiermuell papiertonne vorrat futter")


def _is_none(topic: Topic, text: str) -> bool:
    if topic == "partner" and _ALONE.fullmatch(_trim(text)):
        return True
    keys = [_key(w) for w in _trim(text).split() if _trim(w)]
    said = _SAY_NONE & {*keys} or ("nicht" in keys and {"haben", "gibt", "gibts"} & {*keys})
    if not said and not ("leider" in keys and "nein" in keys):  # a bare "nein" is for the question before (D4)
        return False
    return all(k in _SAY_NONE | _AROUND_NONE | _NONE_NOUNS or k == "nicht" or _group(k) is not None for k in keys)


_KIND_OF: Final[dict[str, tuple[str, str | None]]] = {
    "partner": ("person", "parent"),
    "children": ("person", "child"),
    "institutions": ("institution", None),
    "animals": ("animal", None),
    "address": ("place", None),
}


def answer_to(topic: Topic, text: str, today: date) -> Found | Hint | Literal["none"]:
    """The answer to a question of moss that is still open. `none`: there is nothing of that kind.

    Over MAX_SENTENCE characters it only gives the example. By the plan (D5) such a message is no answer at all: the
    caller looks at the length first.
    """
    if len(text) > MAX_SENTENCE:
        return Hint(cli_text.ANSWER_HINTS[topic], topic)
    cleaned = _clean(text)
    if topic in _CAN_BE_NONE and _is_none(topic, cleaned):
        return "none"
    if topic != "circumstances":
        cleaned = _to_the_point(cleaned)
    refused = Hint(cli_text.ANSWER_HINTS[topic], topic)
    contents: tuple[Fact | Rhythm | Stock | Detail, ...] = ()
    try:
        contents = _answered(topic, cleaned, today)
    except _Everyday as exc:
        refused = _everyday_hint(topic, str(exc.args[0])) or refused
    except _Birthday:
        refused = Hint(cli_text.ANSWER_HINTS["birthday"], "birthday")
    except _Mixed:
        return Hint(cli_text.LETTERS_HINT, topic)
    except _Unfit:
        pass
    if contents:
        first = contents[0] if isinstance(contents[0], Fact) else None
        return Found(contents, first if topic == "self" else None, first if topic == "address" else None)
    read = sentence(cleaned, today)  # "Unsere Kita heißt Sonnenschein" is an answer too
    return read if isinstance(read, Found) and _fits(topic, read) else refused


def _fits(topic: Topic, read: Found) -> bool:
    """Is the sentence about what moss asked for?"""
    if topic == "address":
        return read.street is not None and len(read.contents) == 2
    if topic in ("birthday", "shoe"):
        first = read.contents[0]
        return len(read.contents) == 1 and isinstance(first, Detail) and (first.born_on is None) == (topic == "shoe")
    wanted = _KIND_OF.get(topic)
    return read.own is None and all(isinstance(c, Fact) and (c.kind, c.role) == wanted for c in read.contents)


def _answered(topic: Topic, text: str, today: date) -> tuple[Fact | Rhythm | Stock | Detail, ...]:
    if topic in ("self", "partner"):
        return (Fact("person", _own_name(text) if topic == "self" else _other_name(text), role="parent"),)
    if topic == "children":
        people = _people(text, today, lambda key: _group(key) == "child")
        return tuple(Fact("person", name, role="child", born_on=day) for name, day in people)
    if topic == "institutions":
        return _institutions(text)
    if topic == "animals":
        return tuple(_fact("animal", name) for name in _names(text, _is_animal, 1))
    if topic == "address":
        return _address(text)
    if topic == "birthday":
        text = re.sub(r"\A(?:am|im)\s+", "", text, flags=re.IGNORECASE)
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
    m = re.fullmatch(
        r"(?:(?P<who>\w+)\s+)?(?:hat\s+)?(?:(?:jetzt|ca\.?|circa|etwa|ungef(?:ä|ae)hr)\s+)?(?P<size>\d\d)", text, re.I
    )
    if m is not None and (size := _shoe_size(m["size"])) is not None:
        who = m["who"] or ""
        filler = _key(who) in _set("sie er es jetzt ca circa etwa ungefaehr") or re.fullmatch(
            _SHOE_WORD + "|gr(?:ö|oe)(?:ß|ss)e", who, re.I
        )
        return Detail(None if not who or filler else _name(who), shoe_size=size, measured_on=today)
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
    if len(words) < 2 or text.endswith("?") or all(_says_no(w, _EVERYDAY | _NO_NAME | _SAYS_NOTHING) for w in words):
        raise _Unfit
    read = _circumstance(" ".join(text.split()))
    return tuple(c for c in read.contents if isinstance(c, Fact)) if isinstance(read, Found) else ()


def _everyday_hint(topic: Topic | None, word: str) -> Hint | None:
    offered = cli_text.NAME_SENTENCES.get(topic or "")
    if topic is None or offered is None:
        return None
    named = word[0].upper() + word[1:]
    return Hint(cli_text.EVERYDAY_HINT.format(word=cli_text.quote(word), sentence=offered.format(word=named)), topic)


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
    "frag claude": "release",  # `chat` takes it, see `confirm.release`
    "ja frag claude": "release",
}
_WHAT: Final = re.compile(
    r"was\s+wei(?:ß|ss|s)t\s+du(?:\s+(?:schon|alles|denn|eigentlich|bisher|so|noch))*", re.IGNORECASE
)
_ABOUT: Final = re.compile(r"\s+(?:über|ueber|von)\s+(?P<about>.+)", re.IGNORECASE)
_ALL_OF_US: Final = _set("uns mich alles alle")
_FAMILY: Final = re.compile(
    r"(?:(?:zeige?\s+(?:mir\s+)?)?(?:(?:die|unsere)\s+)?familie|wer\s+geh(?:ö|oe)rt\s+(?:alles\s+)?(?:zur|zu\s+unserer)\s+"
    r"familie|(?:wen\s+kennst\s+du|kennst\s+du\s+(?:uns|unsere\s+familie|die\s+familie))"
    r"(?:\s+(?:schon|alles|alle|eigentlich|noch|von\s+uns))*)",
    re.IGNORECASE,
)
_WHICH_RULES: Final = re.compile(r"welche\s+regeln\s+(?:haben\s+wir|gibt\s+es|gelten)(?:\s+bei\s+uns)?", re.IGNORECASE)
_FORGET: Final = re.compile(r"(?:bitte\s+)?vergi(?:ss|ß)\b(?:\s+bitte\b)?(?P<rest>.*?)(?:,?\s*\bbitte)?", re.IGNORECASE)
_TYPED: Final = re.compile(
    r"(?:bitte\s+)?vergi(?:ss|ß)\s+(?:bitte\s+)?(?P<gone>.+)|was\s+wei(?:ß|ss|s)t\s+du\s+(?:über|ueber|von)\s+(?P<about>.+)",
    re.IGNORECASE,
)
_BY_NUMBER: Final = re.compile(
    r"(?:(?:die\s+|meine\s+)?(?P<reminder>erinnerung)\s+|(?P<rule>(?:die\s+|unsere\s+)?regel)\s+|(?:nummer|nr\.?|eintrag|die)\s+)?(?P<n>[1-9][0-9]{0,8})",
    re.IGNORECASE,
)
_DENIAL: Final = _set("nicht nie niemals kein keine keinen")


def command(text: str) -> Command | None:
    return _COMMANDS.get(" ".join(_key(w) for w in _trim(state.normalize(_clean(text))).split()))


def knows(text: str) -> Knows | None:
    """`Was weißt du?` and `Was weißt du über Mia?`"""
    asked = _trim(_clean(text))
    if _FAMILY.fullmatch(asked):
        return Knows("Familie", is_family=True)
    if _WHICH_RULES.fullmatch(asked):
        return Knows("Regeln")
    m = _WHAT.match(asked) if len(asked) <= MAX_SENTENCE else None
    if m is None:
        return None
    rest = asked[m.end() :]
    if not rest:
        return Knows(None)
    about = _ABOUT.fullmatch(rest)
    if about is None:
        return None
    return Knows(None if _key(about["about"]) in _ALL_OF_US else _trim(about["about"]))


def behind_command(text: str) -> tuple[Literal["show", "forget"], str] | None:
    """What stands behind `Vergiss` or `Was weißt du über`, as typed: it can be a stored text, letter by letter."""
    asked = " ".join(_clean(text).split())
    m = _TYPED.fullmatch(asked)
    if m is None:
        return None
    return ("forget", m["gone"]) if m["gone"] else ("show", m["about"])


def forget_wish(text: str) -> ForgetWish | Hint | None:
    """`Vergiss Filou`. "Vergiss nicht, ..." asks for the opposite and is none."""
    asked = _trim(_clean(text))
    m = _FORGET.fullmatch(asked) if len(asked) <= MAX_SENTENCE else None
    if m is None:
        return None
    words = _trim(m["rest"]).split()
    keys = [_key(w) for w in words]
    if _DENIAL & {*keys}:
        return None
    number = _BY_NUMBER.fullmatch(" ".join(words))
    if number is not None and number["rule"] is None:
        n = int(number["n"])
        return ForgetWish(reminder=n) if number["reminder"] else ForgetWish(entry=n)
    while keys and keys[0] in _LEADS and len(keys) > 1 and not keys[0].isdigit():
        words, keys = words[1:], keys[1:]
    if len(keys) > 1 and _HINT_OF.get(_group(keys[0]) or "") in ("animal", "person") and keys[0] not in _CALLED:
        words, keys = words[1:], keys[1:]
    name = " ".join(words)
    if not words or len(name) > MAX_NAME or keys[0] in ("alles", "alle") or any(k in _NO_NAME for k in keys):
        return Hint(cli_text.FORGET_HINT, "children")
    return ForgetWish(name=name, rule=None if number is None else int(number["n"]))


def how_to_tell() -> Hint:
    """If Claude understood that there is something to remember: the sentences this file can read."""
    return Hint(cli_text.HOW_TO_TELL_TEXT, "animals")


_SAYS_FAMILY: Final = re.compile(r"\b(?:zur|unserer) familie\b|familienmitglied|hinzu|zeig|kennst", re.IGNORECASE)


def is_command(text: str, *, is_asked: bool = False) -> bool:
    """Does this part answer the message itself, whatever is going on? Decided by the text alone.

    No for "keine" and for a bare name: they count only as the answer to an open question of moss. `is_asked`: a
    question of a plan was the last thing said, so "Familie" and "Ben gehört auch dazu" say who is invited.
    """
    said = _trim(_clean(text))
    if is_asked and _SAYS_FAMILY.search(said) is None:
        if any(form.fullmatch(said) for form in (_FAMILY, _BELONGS, _NEW_ONE)):
            return False
    return any(_readings(text))


def _readings(text: str) -> Iterator[bool]:
    yield command(text) is not None
    yield knows(text) is not None
    yield forget_wish(text) is not None
    yield sentence(text, _SOME_DAY.date()) is not None


# ---- what an entry says ------------------------------------------------------------------------------------------


def entry_stays(content: Fact | Rhythm | Stock, typed: str, has_to_stay: Callable[[str], bool]) -> bool:
    """Does the entry stay on this device? A practice always does. Else the sentence is asked about and every text of
    the entry: the sentence can say more ("alle 6 Monate"), the entry may come without one."""
    if isinstance(content, Fact):
        if content.kind == "practice":
            return True
        texts = (content.name, *content.nicknames)
    else:
        texts = (content.text if isinstance(content, Rhythm) else content.label,)
    return any([has_to_stay(text) for text in (typed, *texts)])


def describe(content: Fact | Rhythm | Stock, *, health: bool, today: date, own: bool | None = None) -> str:
    """The entry in words, only from what is stored: this is what the parent says yes to.

    `own`: is a parent the one who reads this, or the other one? The yes links the two, so the question has to say it,
    and without `own` there is no question about a parent (ValueError). Nobody else needs it.
    """
    if isinstance(content, Rhythm):
        text = _describe_rhythm(content)
    elif isinstance(content, Stock):
        counted = "heute" if content.counted_on == today else f"am {content.counted_on:%d.%m.%Y} noch"
        text = cli_text.STOCK_TEXT.format(
            label=cli_text.quote(content.label),
            counted=counted,
            amount=_shown_number(content.amount),
            per_day=_shown_number(content.per_day),
            lead=content.lead_days,
            buffer=content.buffer_days,
        )
    elif content.kind == "person":
        text = _describe_person(content, own)
    else:
        words = [_key(word) for word in content.name.split()]
        kind = next(
            (your for end, your in _YOUR_PLACE for word in words if word.endswith(end)), "eure Kita oder Schule"
        )
        text = cli_text.FACT_TEXTS[content.kind].format(name=cli_text.quote(content.name), kind=kind)
        # the parts of the name that the reader adds by itself follow from what is shown
        others = () if content.nicknames == _second_names(content.name) else content.nicknames
        if details := _details(content, others):
            text = f"{text.removesuffix('.')}, {', '.join(details)}."
        health = health and content.kind != "practice"  # a practice never goes out in any case
    return text + (cli_text.NEVER_SENT_NOTE if health else "")


def describe_before(
    was: Fact | Rhythm | Stock, new: Fact | Rhythm | Stock, *, today: date, own: bool | None = None
) -> str:
    """What is stored so far, below what is to replace it. Of a rhythm only the days, if they are what changes."""
    if isinstance(was, Stock):
        return cli_text.STOCK_BEFORE_TEXT.format(
            amount=_shown_number(was.amount), day=f"{was.counted_on:%d.%m.%Y}", per_day=_shown_number(was.per_day)
        )
    if isinstance(was, Rhythm) and isinstance(new, Rhythm) and _cadence_text(was) != _cadence_text(new):
        return _cadence_text(was) + "."
    if isinstance(was, Fact) and isinstance(new, Fact) and was == replace(new, name=was.name, nicknames=was.nicknames):
        return f"{was.name}."  # all the rest stands above it already
    return describe(was, health=False, today=today, own=own)


def _describe_person(person: Fact, own: bool | None) -> str:
    called, *others = person.nicknames or ("",)
    called = called.removesuffix(" " + person.name) if called.endswith(" " + person.name) else ""
    if _group(_key(called)) != person.role:
        called, others = "", [*person.nicknames]
    if person.role != "parent":
        said = cli_text.CALLED_TEXT if called else cli_text.PERSON_TEXTS[person.role or "other"]
    elif own is None:
        raise ValueError("own is missing")
    else:
        said = cli_text.OWN_PERSON_TEXT if own else cli_text.OTHER_PARENT_TEXT
    # a name stands without quotation marks: the reader of names lets nothing else through
    your = "eure" if _YOURS_FEMALE.fullmatch(_key(called)) else "euer"
    return ", ".join([said.format(name=person.name, your=your, called=called), *_details(person, others)]) + "."


def _details(fact: Fact, others: Sequence[str]) -> list[str]:
    """Everything stored besides the name and the kind: a yes must not store what the question does not show."""
    parts = [f"auch {' und '.join(cli_text.quote(name) for name in others)}"] if others else []
    if fact.born_on is not None:
        parts.append(f"geboren am {fact.born_on:%d.%m.%Y}")
    measured = "" if fact.measured_on is None else f"gemessen am {fact.measured_on:%d.%m.%Y}"
    sizes = []
    if fact.shoe_size is not None:
        sizes.append(f"Schuhgröße {fact.shoe_size}")
    if fact.foot_length_mm is not None:
        sizes.append(f"Fuß {fact.foot_length_mm} mm")
    if fact.foot_width_mm is not None:
        sizes.append(f"Fußbreite {fact.foot_width_mm} mm")
    if not sizes:
        return [*parts, measured] if measured else parts
    return [*parts, *(f"{size} ({measured})" if measured else size for size in sizes)]


def _describe_rhythm(rhythm: Rhythm) -> str:
    cadence = _cadence_text(rhythm)
    if rhythm.unit == "month" and rhythm.every == 1 and rhythm.first_on.day > 28:
        cadence += " (in kürzeren Monaten am letzten Tag)"
    days = "1 Tag" if rhythm.lead_days == 1 else f"{rhythm.lead_days} Tage"
    if rhythm.at is None:
        report = cli_text.REPORT_BRIEFING_TEXT.format(days=days)
    elif rhythm.lead_days < 7 and (rhythm.lead_days or rhythm.unit == "week"):
        day = parse._WEEKDAYS[(rhythm.first_on.weekday() - rhythm.lead_days) % 7].capitalize()
        report = cli_text.REPORT_WEEK_TEXT.format(day=day, clock=f"{rhythm.at:%H:%M}")
    else:
        report = cli_text.REPORT_DAYS_TEXT.format(days=days, clock=f"{rhythm.at:%H:%M}")
    return cli_text.RHYTHM_TEXT.format(
        text=cli_text.quote(rhythm.text), cadence=cadence, first=f"{rhythm.first_on:%d.%m.%Y}", report=report
    )


# ---- the places where `chat.py` calls this file ------------------------------------------------------------------
# They hold no rule of their own: what needs the database is in `chat_family`.

# What Claude may understand that this file answers. `chat.py` takes the owner of every intent from here.
INTENTS: Final = ("wissen eintragen", "wissen zeigen", "vergessen")


def runs_out(conn: sqlite3.Connection, member_id: int, text: str, now: int) -> tuple[str, tuple[str, ...]] | None:
    """The reply to a supply that is running out, in a message that nobody else has understood, and what else that
    message says. None: it is about something that is no supply."""
    return chat_family.runs_out(conn, member_id, text, now, is_told=False)


def claim(
    conn: sqlite3.Connection,
    member_id: int,
    text: str,
    now: int,
    engine: Engine | None,
    send_now: Callable[[str], object] | None,
) -> str | None:
    """The answer to a whole message this file knows by itself, after `chat_plans.claim`. None: not ours.

    A bare `ja` or `nein` comes here if it answered nothing, and `ok` if a question was let go just before. The other
    fixed words never do. The rest is as in `chat_plans.claim`.
    """
    return chat_family.claim(conn, member_id, text, now)


def tell_rule(conn: sqlite3.Connection, member_id: int, text: str, now: int) -> str:
    """A rule of the family, without the word in front: remembered like "Merke dir: ...", for both parents to read."""
    return chat_family.tell_rule(conn, member_id, text, now)


def handle(
    conn: sqlite3.Connection,
    member_id: int,
    text: str,
    now: int,
    engine: Engine | None,
    send_now: Callable[[str], object] | None,
    wish: Wish,
) -> str:
    """The answer to an intent of `INTENTS` that Claude understood. It never changes anything without a `ja`.

    It may store a question with `confirm.ask`. If it raises, that question is gone again.
    """
    return chat_family.handle(conn, member_id, text, now, wish)


def hold(conn: sqlite3.Connection, member_id: int, text: str, now: int, *, is_message: bool = False) -> str | None:
    """The reply to a text that must not go to Claude now: it may hold a name the filter does not know. None: it may go.

    Called directly before every text of a parent that is on its way to Claude, whatever was decided before.
    `is_message`: it is the whole message and nothing keeps it, so a reminder that the code reads by itself may pass.
    Every other text can be sent later, whatever the code reads in it.
    """
    return chat_family.hold(conn, member_id, text, now, is_message=is_message)


def passed_over(conn: sqlite3.Connection, member_id: int) -> None:
    """A message that was no name: a reply that has asked for one beside a question holds nothing back any more."""
    chat_family.passed_over(conn, member_id)


def waits_for_a_name(conn: sqlite3.Connection, member_id: int, text: str, now: int) -> bool:
    """Would `hold` keep this text back because moss has just asked for a name?"""
    return chat_family.waits_for_a_name(conn, member_id, text, now)


def waiting(conn: sqlite3.Connection, member_id: int, now: int) -> str | None:
    """What waits for a yes or no of this parent, with the commands. None: nothing."""
    return chat_family.waiting(conn, member_id, now)


def ask_word(
    conn: sqlite3.Connection, member_id: int, words: Sequence[str], question_open: bool, now: int, text: str = ""
) -> str | None:
    """A question below the reply about one of the words the filter did not know, as typed. `text`: the message.

    Called once for every message that got past the filter, also with no word. `question_open`: the reply
    itself asks something, or an offer or a question of this parent waits. Then ask nothing: a new question would take
    the place of that one, and a `ja` would answer the wrong thing.

    The words are from a message of this parent, so they are private to this parent: never show or store them for both.
    """
    return chat_family.ask_word(conn, member_id, words, question_open, now, text)


def unasked(conn: sqlite3.Connection, member_id: int, title: str, now: int) -> tuple[str, ...]:
    """The words of a title to ask about before it goes to Claude, as typed.

    Never one this parent has answered or was asked about before, but again one that an order still waits for.
    Changes nothing.
    """
    return chat_family.unasked(conn, member_id, title, now)


def ask_first(conn: sqlite3.Connection, member_id: int, words: Sequence[str], now: int) -> tuple[int, ...]:
    """Store the questions about these words of `unasked`, for this parent alone, and give their numbers."""
    return chat_family.ask_first(conn, member_id, words, now)


def open_words(conn: sqlite3.Connection, member_id: int, numbers: Sequence[int], now: int) -> tuple[str, ...]:
    """Those of these questions about words that still wait, each with how to answer it: only with its number."""
    return chat_family.open_words(conn, member_id, numbers, now)


def after(conn: sqlite3.Connection, member_id: int, answered: confirm.Answer, now: int) -> str | None:
    """As `chat_plans.after`, and only if that one had nothing to say. After forgetting, also of a reminder,
    and after the yes to a fact always."""
    return chat_family.after(conn, member_id, answered, now)


def asked_at(conn: sqlite3.Connection, member_id: int, now: int) -> tuple[int, ...]:
    """When moss has put the question about the family that still waits for its answer. Changes nothing."""
    return chat_family.asked_at(conn, member_id, now)


def stop_asking(conn: sqlite3.Connection, member_id: int, now: int | None = None) -> None:
    """End the open round of questions for this member. Without an open question nothing changes.

    A question that is pushed aside does not count as put, so that it comes again. Only with `now` can moss see that it
    had run out before, and then it counts.
    """
    chat_family.stop_asking(conn, member_id, now)
