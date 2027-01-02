"""The filter in front of every external API (part V1b): text in, filtered text or "do not send" out.

An allow list, not a deny list: every character that leaves is a known word, a placeholder, an allowed number or date
or a mark of `PUNCTUATION`. `outgoing` filters all pieces of one request, `restore` puts the names back into the reply.
Pure functions: no clock, no log, no store, no network. The mapping lives only inside the `Filtered` value. An error
text here never carries input, and a fault inside the filter sends nothing.
"""

import re
import unicodedata
from bisect import bisect_left, bisect_right
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from functools import cached_property, lru_cache
from pathlib import Path
from typing import Final, NamedTuple, NoReturn

from moss import leakcheck
from moss.parse import _MONTH_NUMBER, _MONTHS, _WEEKDAYS, DAY_WORDS
from moss.visible import is_mark, is_visible

RUNS: Final = ("verstehen", "durchdenken", "wochenausblick", "vorbereiten", "weitblick")
MANY_ENTRIES: Final = "wochenausblick"  # the one run that drops a blocked entry and sends the rest
REASONS: Final = ("health", "private", "marker", "empty", "error")
HEALTH_FILE = Path(__file__).parent / "wordlists" / "gesundheit.txt"
PAIRS_FILE = HEALTH_FILE.with_name("gesundheit-paare.txt")  # words that mean health only together
PUNCTUATION: str = ".,;:!?()-–—'\"„“”‚‘’/&+%€"
ENDINGS: tuple[str, ...] = ("s", "es", "n", "en", "ens")
DIMINUTIVES: tuple[str, ...] = ("chen", "lein")
MARKERS: Final = (
    "<|",
    "<think>",
    "</think>",
    "<tool_call>",
    "</tool_call>",
    "<tool_response>",
    "</tool_response>",
    "<function_calls>",
    "<invoke",
    "<antml",
    "<system",
    "</system",
    "[inst]",
    "[/inst]",
    "<<sys>>",
    "\nhuman:",
    "\nassistant:",
)
_BIRTH_REACH: Final = 120  # a date this near (in characters) to a birth word is a date of birth
_YEARS_AHEAD: Final = 5


# ---- values -----------------------------------------------------------------------------------------------------

_ARTS: Final = ("person", "tier", "ort", "einrichtung", "praxis")
_ROLE_KIND: Final = {"kind": "KIND", "elternteil": "ELTERNTEIL", "verwandte": "VERWANDTE"}
_OF_PERSONS: Final = frozenset({*_ROLE_KIND.values(), "PERSON", "FAMILIE"})
_KINDS: Final = (
    *_ROLE_KIND.values(),
    "PERSON",
    "FAMILIE",
    "TIER",
    "ORT",
    "KITA",
    "SCHULE",
    "EINRICHTUNG",
    "UNBEKANNT",
    "DATUM",
    "TELEFON",
    "EMAIL",
    "LINK",
    "ADRESSE",
    "KENNZEICHEN",
    "KENNNUMMER",
)


@dataclass(frozen=True, slots=True, repr=False)
class Name:
    """One entry of the family's name list (`memory.names`). `rolle` counts only for a person."""

    art: str
    name: str
    spitznamen: tuple[str, ...]
    rolle: str
    geburtsdatum: date | None

    def __post_init__(self) -> None:
        good = (
            isinstance(self.art, str)
            and self.art.casefold() in _ARTS
            and isinstance(self.name, str)
            and isinstance(self.spitznamen, tuple)
            and all(isinstance(n, str) for n in self.spitznamen)
            and isinstance(self.rolle, str)
            and (self.geburtsdatum is None or type(self.geburtsdatum) is date)
        )
        if not good:
            raise ValueError("name entry invalid")


Hidden = tuple[str, str]  # (kind of the placeholder, what it stood for), as `_note` writes it


@dataclass(frozen=True, slots=True, repr=False, kw_only=True)
class Piece:
    """One piece of text of a request. The three flags have no default on purpose.

    `own`: the words in it that Claude wrote itself (`memory.own_texts`), only for a text of Claude that nobody changed.
    `hidden`: what the filter hid when this text, or the plan it belongs to, was made (`memory.hidden_values`). It stays
    hidden, and wins over `own`.
    `number`: the one that the program has put before its thing ("124" in "Schritt 124: Halle anfragen"). It is no day
    and no year, whatever stands behind it, so nobody looks at it there.
    `day`: the one that the program has put at the end of its line. If it is not over, nobody was born on it: a word
    like "Geburtsurkunde" says nothing of it. Every other word for a birth does, and a day hidden anyway stays so.
    """

    text: str
    private: bool
    health: bool
    creator: int
    own: tuple[str, ...] = ()
    hidden: tuple[Hidden, ...] = ()
    number: str = ""
    day: date | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.text, str):
            raise TypeError("piece needs a text")
        if not isinstance(self.number, str) or re.fullmatch(r"(?:[1-9][0-9]{0,5})?", self.number) is None:
            raise TypeError("the number of a thing has up to six digits")
        if self.day is not None and type(self.day) is not date:
            raise TypeError("the day of a thing must be a date")
        if type(self.private) is not bool or type(self.health) is not bool or type(self.creator) is not int:
            raise TypeError("piece needs private, health and creator")
        if type(self.own) is not tuple or not all(isinstance(word, str) for word in self.own):
            raise TypeError("own words must be a tuple of texts")
        if type(self.hidden) is not tuple or not all(
            type(one) is tuple and len(one) == 2 and all(isinstance(part, str) for part in one) for one in self.hidden
        ):
            raise TypeError("hidden values must be a tuple of (kind, value)")


@dataclass(frozen=True, slots=True)
class NotSent:
    """Nothing may be sent, with a fixed reason."""

    reason: str

    def __post_init__(self) -> None:
        if self.reason not in REASONS:
            raise ValueError("unknown reason")


_SEAL: Final = object()
_Spot = tuple[int, int]  # where a visible character of the outgoing text comes from: a stretch of the text as typed


class Filtered:
    """Filtered text. Only `outgoing` builds it; it shows no content, and cannot be changed, copied or serialised."""

    __slots__ = (
        "_ages",
        "_back",
        "_birthday",
        "_hidden",
        "_kept",
        "_names",
        "_own",
        "_plain",
        "_run",
        "_texts",
        "_typed",
        "_unknown",
    )

    def __init__(
        self,
        seal: object,
        run: str,
        texts: tuple[str, ...],
        kept: tuple[int, ...],
        birthday: str | None,
        ages: tuple[tuple[str, int], ...],
        unknown: tuple[tuple[int, str], ...],
        back: Mapping[str, str],
        typed: tuple[tuple[str, tuple[_Spot, ...]], ...],
        names: tuple[Name, ...],
        plain_words: tuple[str, ...],
        own: tuple[tuple[str, ...], ...],
        hidden: tuple[tuple[Name, ...], ...],
    ) -> None:
        if seal is not _SEAL:
            raise TypeError("only the filter builds this value")
        values = {
            "_run": run,
            "_texts": texts,
            "_kept": kept,
            "_birthday": birthday,
            "_ages": ages,
            "_unknown": unknown,
            "_back": dict(back),
            "_typed": typed,
            "_names": names,
            "_plain": plain_words,
            "_own": own,
            "_hidden": hidden,
        }
        for slot, value in values.items():
            object.__setattr__(self, slot, value)

    def __init_subclass__(cls) -> NoReturn:
        raise TypeError("no subclass")

    def __setattr__(self, name: str, value: object) -> NoReturn:
        raise AttributeError("read-only")

    def __delattr__(self, name: str) -> NoReturn:
        raise AttributeError("read-only")

    def __reduce_ex__(self, protocol: object) -> NoReturn:
        raise TypeError("not copied, not serialised")

    def __repr__(self) -> str:
        return "<Filtered>"

    @property
    def run(self) -> str:
        return self._run  # type: ignore[attr-defined, no-any-return]

    @property
    def texts(self) -> tuple[str, ...]:
        """What may be sent, one text per kept piece."""
        return self._texts  # type: ignore[attr-defined, no-any-return]

    @property
    def kept(self) -> tuple[int, ...]:
        """The position of each text among the pieces that were given (local use only)."""
        return self._kept  # type: ignore[attr-defined, no-any-return]

    @property
    def birthday(self) -> str | None:
        """Day and month of the birthday that is being planned; may be sent."""
        return self._birthday  # type: ignore[attr-defined, no-any-return]

    @property
    def ages(self) -> tuple[tuple[str, int], ...]:
        """(placeholder, full years) for every person or animal in the texts; may be sent."""
        return self._ages  # type: ignore[attr-defined, no-any-return]

    @property
    def unknown_words(self) -> tuple[tuple[int, str], ...]:
        """(piece, word) for the local question "is this a name?". Never sent, never logged."""
        return self._unknown  # type: ignore[attr-defined, no-any-return]

    @property
    def names(self) -> tuple[Name, ...]:
        """The list of names this request was filtered with. Never sent, never logged."""
        return self._names  # type: ignore[attr-defined, no-any-return]

    @property
    def plain_words(self) -> tuple[str, ...]:
        """The confirmed ordinary words this request was filtered with, as given. Never sent, never logged."""
        return self._plain  # type: ignore[attr-defined, no-any-return]

    @property
    def own(self) -> tuple[tuple[str, ...], ...]:
        """For each text the words that leave only because Claude wrote them there itself. For the check of the door."""
        return self._own  # type: ignore[attr-defined, no-any-return]

    @property
    def hidden(self) -> tuple[tuple[Name, ...], ...]:
        """For each text what else is a name in it, because it was hidden when the text was made. For the door too."""
        return self._hidden  # type: ignore[attr-defined, no-any-return]

    @property
    def counts(self) -> dict[str, int]:
        """How many placeholders of each kind; may be logged."""
        return dict(Counter(placeholder.rpartition("_")[0] for placeholder in self._back))  # type: ignore[attr-defined]


# ---- folding, normal form, vocabulary ---------------------------------------------------------------------------

_UMLAUTS: Final = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "Ä": "Ae", "Ö": "Oe", "Ü": "Ue"})
_LOOKALIKES: Final = str.maketrans(
    dict.fromkeys("´`ʼʹʻ′＇", "’") | dict.fromkeys("‐‑‒−­", "-") | {"\u00ad": None, "\r": "\n"}
)


def _fold(text: str) -> str:
    """The form names and health words are compared in: no case, ä as ae, ß as ss, no accents."""
    return leakcheck.fold(unicodedata.normalize("NFC", text).translate(_UMLAUTS))


def _normalize(text: str) -> str:
    """What the sender sees: no invisible character, no loose accent, plain spaces and line breaks."""
    text = text.replace("\r\n", "\n").translate(_LOOKALIKES)
    text = "".join(c if is_visible(c) else "\n" if c in "\n\u2028\u2029" else " " if c.isspace() else "" for c in text)
    text = unicodedata.normalize("NFKC", text).translate(_LOOKALIKES)
    text = "".join(c for c in text if not is_mark(c) and (c == "\n" or is_visible(c)))
    return re.sub(r" {2,}", " ", text)


_DAY_WORDS: Final = frozenset(_fold(w) for w in DAY_WORDS)
_NO_UMLAUT: Final = str.maketrans("äöüÄÖÜ", "aouAOU")


def _has_marker(text: str) -> bool:
    """True if the text carries a control mark of a language model, as written or in its normal form."""
    raw, seen = text.casefold(), _normalize(text).casefold()
    return any(marker in raw or marker in seen for marker in MARKERS)


def _known(word: str, sentence_start: bool) -> bool:
    """The one place that asks the vocabulary (`words.is_known`, part V1a)."""
    from moss import words

    return words.is_known(word, sentence_start) is True


def _surname(word: str) -> bool:
    """The one place that asks for the ordinary words that are common surnames too (`words.is_surname`, part V1a)."""
    from moss import words

    return words.is_surname(word) is True


def _in_supplement(word: str) -> bool:
    """The one place that asks whether a word stands in our own supplement to the list (`words.is_in_supplement`)."""
    from moss import words

    return words.is_in_supplement(word) is True


def _is_spoken(word: str) -> bool:
    """The one place that asks for the short spoken forms (`words.is_spoken`): they may be a piece of a torn word."""
    from moss import words

    return words.is_spoken(word) is True


def _name_form(word: str) -> bool:
    """The one place that asks for small words whose noun is a name in our lists (`words.is_name_form`, part V1a)."""
    from moss import words

    return words.is_name_form(word) is True


def _on_a_list(word: str) -> bool:
    """The one place that asks whether a word stands on a list of names at all (`words.is_listed`)."""
    from moss import words

    return words.is_listed(word) is True


def _everyday_endings(written: str) -> Mapping[str, tuple[frozenset[str], bool]]:
    """The one place that asks which endings make an everyday word of a listed name (`words.everyday_endings`)."""
    from moss import words

    return words.everyday_endings(written)


def _word_stems(text: str) -> frozenset[str]:
    """The one place that asks what is left of the words of a text without the endings of names (`words.name_stems`)."""
    from moss import words

    return frozenset(stem for word in _LETTERS.findall(text) for stem in words.name_stems(word) if stem)


# ---- health -----------------------------------------------------------------------------------------------------

_PART: Final = re.compile(r"[0-9]+|[^\W\d_]+")
_LETTERS: Final = re.compile(r"[^\W\d_]+")
_HYPHEN: Final = re.compile(r"(?<=[^\W\d_])[-–]\s{0,3}(?=[^\W\d_])")
_DOCTOR: Final = frozenset({"dr", "doktor", "doc", "docs", "doktors"})


def _parts(text: str) -> str:
    return " ".join(_PART.findall(text))


@lru_cache(maxsize=1)
def _health_list() -> tuple[frozenset[str], tuple[str, ...]]:
    """(normal words, health words) of the health file. Any other list than the reviewed one is an error: nothing goes.

    A health word carries its place in a word as spaces: " blut " is the whole word, "salbe " the end of one, " gips"
    the start and "arzt" any place.
    """
    from moss import words

    normal: set[str] = set()
    health: list[str] = []
    for line in words._lines(HEALTH_FILE.name):  # with its hash, like every list
        entry = line.strip()
        if not entry or entry.startswith("#"):
            continue
        folded = _parts(_fold(entry))
        if entry.startswith("!"):
            normal.add(folded)
        else:
            health.append(("" if entry[0] == "*" else " ") + folded + ("" if entry[-1] == "*" else " "))
    if not health:
        raise ValueError("health list unusable")
    return frozenset(normal), tuple(health)


def _doctor_visit(words: Collection[str]) -> bool:
    """True for a doctor's title together with a day or a time: "Dr. Huber Dienstag 10 Uhr"."""
    if words.isdisjoint(_DOCTOR):
        return False
    return any(w.isdigit() or w in _DAY_WORDS for w in words)


class _Pairs(NamedTuple):
    """The second health file: which groups of which lines a word belongs to, and how many groups each line has."""

    whole: Mapping[str, frozenset[tuple[int, int]]]
    sizes: tuple[int, ...]
    harmless: tuple[tuple[frozenset[str], tuple[str, ...], frozenset[str]], ...]  # health words, beside, not beside


@lru_cache(maxsize=1)
def _health_pairs() -> _Pairs:
    """The file as the search needs it. A line with one group, or none at all, is an error: nothing is sent."""
    from moss import words

    harmless: list[tuple[frozenset[str], tuple[str, ...], bool, frozenset[str]]] = []
    shared: dict[str, list[str]] = {}
    whole: dict[str, set[tuple[int, int]]] = {}
    sizes: list[int] = []
    for line in words._lines(PAIRS_FILE.name):  # with its hash, like every list
        name, is_shared, members = line.partition(" = ")
        if is_shared:
            shared[name] = members.split()
        elif line.startswith("!"):
            first, second, *third = line[1:].split(" + ")
            beside = tuple(_fold(e[1:] if e[0] == "*" else f" {e}") for e in second.split())
            others = frozenset(_fold(w) for group in third for e in group.split() for w in shared.get(e, [e]))
            harmless.append((frozenset(map(_fold, first.split())), beside, "nur" in others, others))
        elif line and not line.startswith("#"):
            groups = [[w for e in group.split() for w in shared.get(e, [e])] for group in line.split(" + ")]
            if len(groups) < 2 or not all(groups):
                raise ValueError("health list unusable")
            for number, group in enumerate(groups):
                for word in group:
                    whole.setdefault(_fold(word), set()).add((len(sizes), number))
            sizes.append(len(groups))
    if not sizes:
        raise ValueError("health list unusable")
    return _Pairs({word: frozenset(places) for word, places in whole.items()}, tuple(sizes), tuple(harmless))


_CLAUSE: Final = re.compile(r"[,;:.!?()\n]|(?<!\w)(?:und|oder)(?!\w)", re.IGNORECASE)


def _without_harmless(text: str, names: Sequence[Name]) -> str:
    """The folded text with "#" for a health word that is none beside its neighbours: "Rezept" beside "Kuchen".

    Not if the part of the sentence has one of the words that speak against it, a name or a word nobody knows ("ihm").
    A line with "nur" is stricter: nothing but the thing and the words behind "nur" may stand there. In doubt it is
    health: "Unterarm am Fahrrad gebrochen".
    """
    out, last = [], 0
    for end in (*_CLAUSE.finditer(text), None):
        clause = text[last : end.start() if end else len(text)]
        folded = _fold(clause)
        here = set(_PART.findall(folded))
        gone: set[str] = set()
        for health, beside, only, others in _health_pairs().harmless:
            if health & here:
                things = {word for word in here if f" {word}".endswith(beside)}
                rest = here - health - things
                persons = {form for word in _with_pronouns(clause, names) for form in (word, word.removesuffix("s"))}
                if things and (rest <= others if only else others.isdisjoint(persons)):
                    gone |= health & here
        out.append(_PART.sub(lambda m, gone=gone: "#" if m.group() in gone else m.group(), folded) if gone else folded)
        out.append(_fold(end.group()) if end else "")
        last = end.end() if end else last
    return "".join(out)


_SENTENCE: Final = re.compile(r"[;:!?\n]|(?<![0-9])\.")
_TOGETHER: Final = 9  # so many words in a row belong together


def _means_health_together(words: Sequence[str]) -> bool:
    """Has one line of the second file a word of each group here, close to each other? "Zucker" alone is for a cake."""
    pairs = _health_pairs()
    last: dict[tuple[int, int], int] = {}  # where a word of this group stood last
    for at, word in enumerate(words):
        places = pairs.whole.get(word, frozenset())
        last |= dict.fromkeys(places, at)
        for line in {line for line, _ in places}:
            if all(at - last.get((line, n), -_TOGETHER) < _TOGETHER for n in range(pairs.sizes[line])):
                return True
    return False


def _with_pronouns(line: str, names: Sequence[Name], *, spoken: bool = False) -> list[str]:
    """The folded words of a line, with "ihm" for each name: a listed one, or a word nobody knows ("Leons Knie").
    `spoken`: a short spoken form too, which may have one in it ("isser blass")."""
    persons = [n for n in names if n.art.casefold() == "person"]
    called = {_fold(part) for n in persons for written in (n.name, *n.spitznamen) for part in written.split()}
    own = _health_pairs().whole  # "oma" says more than a pronoun

    def shown(word: str) -> str:
        folded = _fold(word)
        unknown = word.isalpha() and len(word) > 2 and (not _allowed_word(word, True) or (spoken and _is_spoken(word)))
        return "ihm" if folded not in own and (folded in called or unknown) else folded

    return [shown(word) for word in _PART.findall(line)]


# How a health word is misspelt most often: by its sound. What sounds the same is written the same here.
_SOUNDS: Final = tuple(
    (re.compile(pattern), sound)
    for pattern, sound in (
        ("ph|v", "f"),
        ("th|dt", "t"),
        ("t[zs]", "z"),
        ("ck|c(?!h)", "k"),
        ("ie|y", "i"),
        ("([aou])e", r"\1"),
        (r"(?<=[aeiou])h(?![aeiou])", ""),
        (r"(.)\1+", r"\1"),
    )
)
_SHORTEST_TARGET: Final = 5  # letters, by sound: a shorter health word has too many neighbours
_ANYWHERE: Final = 8  # a shorter one counts only where the word starts: "Krippe" and "Klasse" are everywhere
_REST: Final = 4  # and only with a short rest behind it: "Schnuffifest" is not "Schnief"
_LONG_TARGET: Final = 10  # from here on two wrong letters are forgiven, else one
_SHORTEST_TORN: Final = 5
_LONGEST_WORD: Final = 40  # letters: longer is no word, and the work for it would grow with the square
_CUT: Final = re.compile(r"(?<=[^\W\d_])[-–]\s*\n\s*(?=[^\W\d_])")  # a word that the end of a line cuts


@lru_cache(maxsize=4096)
def _sound(folded: str) -> str:
    for pattern, sound in _SOUNDS:
        folded = pattern.sub(sound, folded)
    return folded


class _Target(NamedTuple):
    sound: str
    at_start: bool  # only at the start of a word
    at_end: bool  # only at its end
    most: int  # so many mistakes are forgiven
    unharmed: tuple[str, ...]  # one of these parts must be there, a quick no for nearly all words; () if it is short


@lru_cache(maxsize=1)
def _targets() -> tuple[_Target, ...]:
    """The health words that are long enough for a mistake."""
    entries = {(_sound(e.strip()), e[0] == " ", e[-1] == " ") for e in _health_list()[1] if " " not in e.strip()}
    found = []
    for sound, at_start, at_end in sorted(e for e in entries if len(e[0]) >= _SHORTEST_TARGET and e[0].isalpha()):
        most = _mistakes(sound)
        size = len(sound) // (most + 1)
        parts = tuple(sound[n * size : (n + 1) * size] for n in range(most + 1))
        # a swap may harm both halves of a short one
        found.append(_Target(sound, at_start, at_end, most, parts if len(sound) >= 2 * _SHORTEST_TARGET else ()))
    return tuple(found)


@lru_cache(maxsize=64)
def _targets_for(first: str) -> tuple[tuple[_Target, ...], tuple[_Target, ...], tuple[str, ...]]:
    """What a word with this first letter is compared with: health words for all of it, for a word torn into two, and
    the normal words of the health file that are long enough to be misspelt themselves."""
    words = [t for t in _targets() if t.sound[0] == first or not (t.at_start or len(t.sound) < _ANYWHERE)]
    torn = [t for t in _targets() if t.sound[0] == first and len(t.sound) >= _SHORTEST_TORN]
    normal = {_sound(word) for word in _health_list()[0] if len(word) >= _ANYWHERE and word[0] == first}
    return tuple(words), tuple(torn), tuple(sorted(normal))


def _mistakes(target: str) -> int:
    return 2 if len(target) >= _LONG_TARGET else 1 if len(target) > _SHORTEST_TARGET else 0


def _is_near(a: str, b: str, most: int) -> bool:
    """At most so many letters wrong, missing, too many or swapped with the next one, and the first letter is right."""
    if a[:1] != b[:1] or abs(len(a) - len(b)) > most:
        return False
    before: list[int] = []
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        older, before, row = before, row, [i]
        for j, y in enumerate(b, 1):
            cost = min(before[j] + 1, row[-1] + 1, before[j - 1] + (x != y))
            if i > 1 and j > 1 and x == b[j - 2] and a[i - 2] == y:
                cost = min(cost, older[j - 2] + 1)
            row.append(cost)
        if min(row) > most:
            return False
    return row[-1] <= most


@lru_cache(maxsize=4096)
def _is_misspelt(word: str) -> bool:
    """Is this word, as typed, unknown and close to a health word? "fibersaft", "Zahnartzttermin".

    A word made of two known ones, or of a name and one ("Krippenplatz", "Schillerplatz"), is none by mistake, unless
    all of it is close.
    """
    if len(word) > _LONGEST_WORD or _allowed_word(word, True):
        return False
    sound = _sound(_fold(word))
    targets, _, harmless = _targets_for(sound[0])
    if any(_is_near(normal, sound, 1) for normal in harmless):
        return False  # "schlafanzgu"
    is_made = any(
        _known(rest, True)
        and not (_is_spoken(rest) or _is_spoken(word[:cut]))
        and (_known(word[:cut], True) or _on_a_list(word[:cut]))
        for cut in range(3, len(word) - 2)
        for rest in {word[cut:], word[cut + 1 :] if word[cut] in "sn" and len(word) - cut > 4 else word[cut:]}
    )
    for target, at_start, at_end, most, unharmed in targets:
        if target[0] not in sound or (unharmed and not any(part in sound for part in unharmed)):
            continue
        if is_made and len(sound) > len(target) + 2:
            continue
        is_short = len(target) < _ANYWHERE
        if is_short and len(sound) > len(target) + _REST:
            continue
        only_start = at_start or is_short
        for start in range(1 if only_start else max(1, len(sound) - len(target) + most + 1)):
            if sound[start] != target[0]:
                continue
            ends = [len(sound)] if at_end else range(start + len(target) - most, start + len(target) + most + 1)
            if any(end <= len(sound) and _is_near(target, sound[start:end], most) for end in ends):
                return True
    return False


@lru_cache(maxsize=4096)
def _is_torn(first: str, second: str) -> bool:
    """Do these two words, put together, begin like a health word that neither of them holds? "huste saft"."""
    joined = _sound(first + second)
    front = len(_sound(first))
    for target, *_ in _targets_for(joined[0])[1]:
        if len(target) <= front:
            continue
        if joined.startswith(target):
            return True
        if len(target) > _SHORTEST_TORN + 1 and abs(len(joined) - len(target)) < 2 and _is_near(target, joined, 1):
            return True
    return False


_BLANKS_BETWEEN: Final = re.compile(r"[^\S\n]+")
_SPELT_OUT: Final = re.compile(r"(?<![^\W_])[^\W\d_](?:[ .]{1,2}[^\W\d_]){3,}(?![^\W_])")  # "b l u t"


def _torn_words(text: str) -> Iterator[tuple[str, str]]:
    """Two or three words in a row with only blanks between them, as two parts of one. One of them nobody knows."""
    row: list[str] = []  # the last two words
    end = -1
    for found in _PART.finditer(text):
        word = found.group()
        if not (word.isalpha() and _BLANKS_BETWEEN.fullmatch(text, end, found.start())):
            row = []
        end = found.end()
        row = [*row[-2:], word] if word.isalpha() else []
        for parts in (row[at:] for at in range(len(row) - 1)):
            if sum(map(len, parts)) <= _LONGEST_WORD and not all(
                _allowed_word(w, True) and not _is_spoken(w) for w in parts
            ):
                yield _fold(parts[0]), "".join(map(_fold, parts[1:]))


_NAMED: Final = re.compile(r"(?<!\w)(?:[Ff]rau|[Hh]errn?|[Ff]amilie|[Nn]achbar(?:in)?)\s[A-ZÄÖÜ][^\W\d_]+")


def _is_nearly_health(text: str, names: Sequence[Name]) -> bool:
    """A health word with a mistake in it, or torn into two or three words. A name, listed or not, is no mistake."""
    from moss import words as vocabulary

    try:
        if any(_is_torn(first, second) for first, second in _torn_words(text)):
            return True
        # "Frau Krampitz" is a name, and hidden as one
        near = [
            word
            for word in _PART.findall(_NAMED.sub(" ", text))
            if word.isalpha() and len(word) > 3 and _is_misspelt(word)
        ]
        index = _Index(names if near else ())
        return any(index.find_word(w) is None and not _on_a_list(w) for w in near)
    except vocabulary.WordListError:
        return True


def is_health(text: str, names: Sequence[Name]) -> bool:
    """True if the text has a health word, a doctor with a time or a listed practice. In doubt it is health.

    A health word may be misspelt or torn apart, and some words mean health only together. No yes of a parent to an
    ordinary word changes anything here.
    """
    text = _normalize(text)
    text = _SPELT_OUT.sub(lambda m: re.sub(r"[ .]", "", m.group()), text)
    folded = _without_harmless(text, names)
    normal, health = _health_list()
    # each word as typed, then once more with the words joined that a hyphen or the end of a line cuts
    words = [*_PART.findall(folded), "#", *_PART.findall(_HYPHEN.sub("", folded))]
    # and those that a blank has torn: "as ma"
    words += [part for first, second in _torn_words(text) for part in ("#", first + second)]
    seen = f" {' '.join('#' if w in normal else w for w in words)} "
    if any(word in seen for word in health) or _doctor_visit(frozenset(words)):
        return True
    if any(_means_health_together(_with_pronouns(clause, names, spoken=True)) for clause in _SENTENCE.split(text)):
        return True
    joined = _CUT.sub("", text)
    if _is_nearly_health(text if joined == text else f"{text}\n{joined}", names):
        return True
    practices = _Index([n for n in names if n.art.casefold() == "praxis"])
    if not practices.forms:
        return False
    tokens = _tokens(text, ())
    return any(_match_name(text, tokens, i, practices) for i in range(len(tokens)))


# ---- the list of names ------------------------------------------------------------------------------------------

# never a name on their own, only as part of the whole name
_PARTICLES: Final = frozenset(
    """a am an auf bei beim da das de del dem den der des di die du e im in la le of och op te ten ter the und van vom
    von vor y zu zum zur fuer mit und oder ein eine einem einen einer eines unser unsere unserem unseren unserer ihr
    ihre aus nach ohne unter ueber neben hinter ob""".split()
)
_TITLES: Final = frozenset(
    """herr herrn hr hrn frau fr fraeulein frl familie familien fam tante onkel dr doktor prof professor med dent
    vet""".split()
)
_FAMILY_TITLES: Final = frozenset("familie familien fam tante onkel".split())
_KIN: Final = frozenset("oma opa omi opi mama papa mami papi mutter vater bruder schwester cousin cousine".split())
# the short spoken forms that are names too: "oma ned", but "oma hats"
_SPOKEN_NAMES: Final = frozenset(
    """anner dat de det ham hamma i jap jau jez jup ma mer ned nem nen ner nes nit oki s scho se simma son wa wos
    yo""".split()
)
# everyday words that nobody uses as the small form of a name (of Kira, Mara, Mady, Bruno, Jack, Mats, Sol, Hahn,
# Platz and Wurst); every other word with "chen" or "lein" belongs to the listed name
_NO_SMALL_FORM: Final = frozenset(
    "kirchen maerchen maedchen brunchen jaeckchen matschen solchen haehnchen plaetzchen wuerstchen".split()
)
_GENERIC: Final = frozenset(
    """kindertagesstaette krippe hort tagesmutter grundschule musikschule schwimmschule sportverein turnverein
    gemeinschaftspraxis zahnarztpraxis arztpraxis klinik krankenhaus apotheke strasse str stadt bad sankt st turnhalle
    kirche gemeinde buero amt""".split()
)
# what a place is or whom it is for, in its usual forms and compounds ("Jugendmedizin", "Kinderhaus")
_GENERIC_WORD: Final = re.compile(
    r"(?:kitas?|kinderg(?:artens?|aerten)|schul(?:en?)?|prax(?:is|en)|haus(?:es)?|haeusern?|zentr(?:ums?|en)"
    r"|vereins?|vereinen?|kind(?:es|ern?)?|jugend|medizin|heilkunde)+"
)
_KITA_WORDS: Final = frozenset({"kita", "kindergarten", "kindertagesstaette", "krippe"})
_SAME_BREAK: Final = re.compile(r"\W{0,4}")  # between the parts of a name as it is listed
_OTHER_BREAK: Final = re.compile(r"|-\s{0,3}")  # inside a name that is listed as one word
_POSSESSIVE: Final = re.compile(r"['’](?:s(?!\w)|(?!\w))", re.IGNORECASE)


_PLACE_KINDS: Final = frozenset({"KITA", "SCHULE", "EINRICHTUNG", "ORT"})


class _Entity(NamedTuple):
    key: str
    kind: str
    shown: str
    born: date | None
    person: bool


class _Form(NamedTuple):
    entity: _Entity
    cuts: frozenset[tuple[int, ...]]  # for each way it is listed the lengths of its parts, without the last
    family: _Entity | None = None  # for the surname of one person: the word alone, without saying who is meant


def _kind_of(name: Name, parts: Sequence[str]) -> str:
    art = name.art.casefold()
    if art == "person":
        return _ROLE_KIND.get(name.rolle.casefold(), "PERSON")
    if art == "einrichtung":
        if any(p in _KITA_WORDS for p in parts):
            return "KITA"
        return "SCHULE" if any(p.endswith("schule") for p in parts) else "EINRICHTUNG"
    return {"tier": "TIER", "ort": "ORT"}.get(art, "EINRICHTUNG")


class _Index:
    """Every spelling of every listed name, by its folded letters without breaks.

    Every part of a name counts alone, also an ordinary word ("Sonnenschein" of "Kita Sonnenschein"). Only function
    words, titles and generic words do not; of "Haus für Kinder" nothing is left, so only the whole phrase counts.
    The order of the names never changes what is hidden: `memory` moves a name with a new shoe size to the end.
    """

    def __init__(self, names: Sequence[Name]) -> None:
        self.forms: dict[str, _Form] = {}
        self.names = tuple(names)
        self.places: set[str] = set()  # the listed places as a whole: "zehnmorgen", "anger" for "Am Anger"
        self.widest = 1
        parts: dict[str, dict[str, tuple[_Entity, bool, str]]] = {}
        for number, name in enumerate(names):
            spellings = [_PART.findall(_normalize(s)) for s in (name.name, *name.spitznamen)]
            art = name.art.casefold()
            person = art == "person"
            shown = " ".join(name.name.split())
            kind = _kind_of(name, [_fold(p) for p in spellings[0]])
            entity = _Entity(f"name {number}", kind, shown, name.geburtsdatum, person)
            skip = _PARTICLES | _TITLES | (_KIN if person else frozenset())
            for spelling in spellings:
                if not spelling:
                    continue
                self._add(spelling, entity)
                if kind == "ORT":
                    street = spelling
                    while street and street[-1].isdigit():  # "Zehn Morgen 7" is also the place "Zehn Morgen"
                        street = street[:-1]
                    if len(street) < len(spelling) and len(_core(street)) > 1:
                        self._add(street, entity)
                    folded = [_fold(p) for p in street]
                    self.places |= {"".join(folded), "".join(p for p in folded if p not in _PARTICLES)} - {""}
                if len(spelling) == 1:
                    continue
                if person:
                    self._add([spelling[-1], *spelling[:-1]], entity)  # "Muster, Anna"
                elif len(core := _core(spelling)) > 1:
                    self._add(core, entity)
                for part in spelling:
                    small = _fold(part)
                    if small in skip or len(small) < 2 or part.isdigit():
                        continue
                    if person or not _is_generic(small):
                        parts.setdefault(small, {})[entity.key] = (entity, part == spelling[-1], part)
        for small, owners in parts.items():
            found = [entity for entity, _, _ in owners.values()]
            whole = self.forms.get(small)
            if whole is not None:
                if not whole.entity.person and any(e.person for e in found):  # the cat "Mila" and "Mila Muster"
                    self.forms[small] = whole._replace(entity=_shared(whole.entity.shown, [whole.entity, *found], None))
                continue
            family = all(e.person and last for e, last, _ in owners.values())
            shared = _shared(next(iter(owners.values()))[2], found, "FAMILIE" if family else None)
            if len(found) == 1:
                self.forms[small] = _Form(found[0], frozenset({()}), shared if family else None)
            else:
                self.forms[small] = _Form(shared, frozenset({()}))
        # a name listed as one word may be typed as two or three
        self.widest = max(self.widest, 3) if self.forms else 0

    def _add(self, spelling: list[str], entity: _Entity) -> None:
        folded = [_fold(p) for p in spelling]
        letters = "".join(folded)
        self.widest = max(self.widest, len(folded))
        cuts = frozenset({tuple(len(p) for p in folded[:-1])})
        known = self.forms.get(letters)
        if known is not None:
            cuts |= known.cuts  # "Terhorst" and "Ter Horst"
            if known.entity.key != entity.key:
                entity = _shared(" ".join(spelling), [known.entity, entity], None)
        self.forms[letters] = _Form(entity, cuts)

    @cached_property
    def _everyday(self) -> dict[str, tuple[bool, bool]]:
        """ "lassen" of Lasse: is it an everyday word, and only if typed small? All names that give it have to agree."""
        found: dict[str, tuple[bool, bool]] = {}
        for name in self.names:
            person = name.art.casefold() == "person"
            for written in (name.name, *name.spitznamen):
                for part, (endings, surname) in _everyday_endings(_normalize(written)).items():
                    for ending in ("n", "en"):
                        agreed, small = found.get(part + ending, (True, False))
                        found[part + ending] = (agreed and person and ending in endings, small or surname)
        return found

    def _is_everyday(self, word: str, letters: str) -> bool:
        """True for "lassen" beside a Lasse and "kochen" beside a Koch, but not for "Kochen": the family."""
        if not letters.endswith("n") or letters in self.forms:
            return False
        agreed, small = self._everyday.get(letters, (False, False))
        return agreed and (not small or word == word.lower())

    def is_only_a_surname(self, word: str) -> bool:
        """True for a listed word that is the surname of persons: "Koch" of "Mika Koch", but not "Mika"."""
        form = self.find_word(word)
        return form is not None and (form.family is not None or form.entity.kind == "FAMILIE")

    def find(self, letters: str) -> _Form | None:
        """The form with these folded letters: as listed, with one of the `ENDINGS`, "Lindenstr" or "Lindenstraße"."""
        for word in (letters, letters + "asse" if letters.endswith("str") else letters.removesuffix("asse")):
            if word in self.forms:
                return self.forms[word]
        for ending in ENDINGS:
            if letters.endswith(ending) and letters[: -len(ending)] in self.forms:
                return self.forms[letters[: -len(ending)]]
        return None

    def find_word(self, word: str) -> _Form | None:
        """The same for a word as typed, or its small form ("Mikachen"). The listed name wins over the vocabulary."""
        letters = _fold(word)
        form = self.find(letters)
        if form is not None and self._is_everyday(word, letters):
            return None
        if form is not None or letters.removesuffix("s") in _NO_SMALL_FORM:
            return form
        return next((self.forms[base] for base in _without_diminutive(letters) if base in self.forms), None)

    def is_inside(self, word: str, *, generic: bool = True) -> bool:
        """Does a listed spelling stand anywhere in this word? However short it is: "Mikafest", but also "Chinafest"
        beside an Ina. Then no yes of a parent makes it an ordinary word. Without `generic` a place that is listed only
        as what it is ("Kita") does not count."""
        letters = "".join(filter(str.isalnum, _fold(_normalize(word))))
        # "Lindenstr" is read as "Lindenstraße", so the short form counts for both
        return any(
            re.sub(r"strasse\Z", "str", form) in letters
            for form, found in self.forms.items()
            if generic or found.entity.kind not in _PLACE_KINDS or not _is_generic(form)
        )


def _without_diminutive(letters: str) -> list[str]:
    """What a folded word with "chen" or "lein" may come from: "roeschen" from "roes", "ros", "rose" and so on.

    The last vowel may be gone and the last umlaut may be new. Under three letters it is another word ("suchen").
    """
    small = letters.removesuffix("s")
    ending = next((e for e in DIMINUTIVES if small.endswith(e)), None)
    if ending is None or len(small) < len(ending) + 3:
        return []
    stem = small[: -len(ending)]
    stems = [stem, re.sub(r"([aou])e(?=[^aeiou]*$|u[^aeiou]*$)", r"\1", stem)]
    stems.append(re.sub(r"ae(?=[^aeiou]*$)", "e", stem))  # "Bärtchen" of Bert
    return [s + vowel for s in stems for vowel in ("", "a", "e", "i", "o", "y")]


def _is_generic(small: str) -> bool:
    """True for a folded word that says what a place is, not which one."""
    return small in _GENERIC or _GENERIC_WORD.fullmatch(small) is not None


def _core(spelling: Sequence[str]) -> list[str]:
    """The name without the kind of house in front: "Dr. Fuchs" of "Praxis Dr. Fuchs". Empty if only one word is left
    that says something ("am Park")."""
    folded = [_fold(p) for p in spelling]
    start = next((n for n, p in enumerate(folded) if p not in _PARTICLES and not _is_generic(p)), len(spelling))
    core = list(spelling[start:])
    return core if sum(_fold(p) not in _PARTICLES for p in core) > 1 else []


def _shared(written: str, owners: Sequence[_Entity], kind: str | None) -> _Entity:
    """One entity for a word that several entries share: nobody can say who is meant.

    It counts as a person as soon as one of them is one: behind "Mila", a child and a cat, "Fuchs" is a surname.
    """
    if kind is None:
        kinds = {e.kind for e in owners}
        kind = "PERSON" if kinds <= _OF_PERSONS else "UNBEKANNT"
        kind = kinds.pop() if len(kinds) == 1 else kind
    return _Entity(f"shared {_fold(written)}", kind, written, None, any(e.person for e in owners))


# ---- tokens and names in a text ---------------------------------------------------------------------------------


class _Token(NamedTuple):
    start: int
    end: int
    type: str  # "word", "number" or "opaque"
    folded: str


class _Item(NamedTuple):
    """A stretch of the text and what replaces it: `value` itself, or a placeholder of `kind` that means `value`."""

    start: int
    end: int
    kind: str | None
    key: str
    value: str


class _Match(NamedTuple):
    entity: _Entity
    count: int  # how many tokens
    end: int
    bare: bool  # as listed or in its small form, without an ending: a surname may follow
    family: _Entity | None


_CHUNK: Final = re.compile(r"\w+")
_NEAR_NUMBER: Final = re.compile(r"[^\w\n]{0,3}")
_SIMPLE_MIX: Final = re.compile(r"[0-9]{1,4}[^\W\d_]+|[^\W\d_]+[0-9]{1,4}|[^\W\d_]+|[0-9]+")


def _is_opaque(chunk: str) -> bool:
    """True for a chunk that is no plain word or number: an underscore (a typed placeholder) or a letter-digit code."""
    return _SIMPLE_MIX.fullmatch(chunk) is None


def _tokens(s: str, claims: Sequence[_Item]) -> list[_Token]:
    """The words and numbers outside the claimed stretches."""
    tokens: list[_Token] = []
    bounds = [0, *(edge for c in claims for edge in (c.start, c.end)), len(s)]
    for low, high in zip(bounds[0::2], bounds[1::2], strict=True):
        for chunk in _CHUNK.finditer(s, low, high):
            text = chunk.group()
            if not text.strip("_"):
                continue
            if _is_opaque(text):
                tokens.append(_Token(chunk.start(), chunk.end(), "opaque", ""))
                continue
            for part in _PART.finditer(s, chunk.start(), chunk.end()):
                kind = "number" if part.group()[0] in "0123456789" else "word"
                last = tokens[-1] if tokens else None
                typed = last is not None and s[last.start : last.end] in _KINDS
                if kind == "number" and last and typed and _NEAR_NUMBER.fullmatch(s, last.end, part.start()):
                    tokens[-1] = _Token(last.start, part.end(), "opaque", "")  # "KIND 1" is meant as "KIND_1"
                    continue
                tokens.append(_Token(part.start(), part.end(), kind, _fold(part.group())))
    return tokens


def _breaks_fit(s: str, window: Sequence[_Token], cuts: Collection[tuple[int, ...]]) -> bool:
    breaks = [s[a.end : b.start] for a, b in zip(window, window[1:], strict=False)]
    if tuple(len(t.folded) for t in window[:-1]) in cuts:
        return all(_SAME_BREAK.fullmatch(b) for b in breaks)
    if all(_OTHER_BREAK.fullmatch(b) for b in breaks):
        return True
    # "Rose Marie" for a listed "Rosemarie", but not "ja na" for a listed "Jana"
    clear = all(len(t.folded) > 2 for t in window) or all(s[t.start].isupper() for t in window)
    return clear and all(b in (" ", "\n", "") for b in breaks)


def _match_name(s: str, tokens: Sequence[_Token], i: int, index: _Index) -> _Match | None:
    """The longest listed name that starts at token `i`."""
    for count in range(min(index.widest, len(tokens) - i), 0, -1):
        window = tokens[i : i + count]
        if any(t.type == "opaque" for t in window):
            continue
        word = "".join(s[t.start : t.end] for t in window)
        form = index.find_word(word)
        if form is not None and _breaks_fit(s, window, form.cuts):
            end = window[-1].end
            possessive = _POSSESSIVE.match(s, end)
            if possessive:
                end = possessive.end()
                count += sum(1 for t in tokens[i + count : i + count + 1] if t.start < end)  # the "s" of "Mika's"
            letters = _fold(word)
            bare = possessive is None and (letters in index.forms or letters.endswith(DIMINUTIVES))
            return _Match(form.entity, count, end, bare, form.family)
    return None


def mentions(texts: Iterable[str], names: Sequence[Name]) -> list[bool]:
    """For each text: does the filter find one of these names in it, in any spelling it knows? "Joerg", "Jörgs" and
    "Jörggeburtstag" for "Jörg". For `memory`, when a name is forgotten. Without the list of words nobody knows whether
    the rest behind a name is one: then yes."""
    from moss import words

    index = _Index(names)

    def is_in(text: str) -> bool:
        tokens = _tokens(text, ())
        try:
            return any(
                _match_name(text, tokens, i, index) or _compound(text[token.start : token.end], index, forgetting=True)
                for i, token in enumerate(tokens)
            )
        except words.WordListError:
            return True

    return [is_in(_normalize(text)) for text in texts]


# ---- patterns ---------------------------------------------------------------------------------------------------

_D: Final = r"(?P<d>0?[1-9]|[12][0-9]|3[01])"
_M: Final = r"(?P<m>[0-9]{1,2})"
_ENDS: Final = (
    r"(?![0-9]|-(?:[0-9]{2}-|0[1-9](?!\.?[0-9])))"  # the year of "5.7. 2027-06-08" belongs to the date behind it
)
_DM_LOOSE: Final = r"(?P<d>[0-9]{1,2})"  # day and month may be swapped: the reader decides
_Y4: Final = r"(?P<y>(?:19|20)[0-9]{2})"
_SEP: Final = r"(?:\s?[^\w\s:]\s?|\s)"
_ALONE: Final = r"(?<![0-9])(?<![0-9][^\w\s])"  # not in the middle of a longer number
# A date may stand right behind another number ("7-3.4.", "2027/3. April"), only not behind its point or in a time.
# If it may stay readable, `numeric` asks for `_ALONE` too: "0203-12-10-27" is a phone number.
_FRESH: Final = r"(?<![0-9])(?<![0-9]\.)(?<![0-9]:(?=[0-5][0-9]))"
_MONTH: Final = "(?P<mon>" + "|".join(sorted(_MONTH_NUMBER, key=len, reverse=True)) + r")(?![^\W\d_])\.?"


def _ordinals() -> dict[str, int]:
    units = ("", "ein", "zwei", "drei", "vier", "fünf", "sechs", "sieben", "acht", "neun")
    stems = ["erst", "zweit", "dritt", "viert", "fünft", "sechst", "siebt", "acht", "neunt", "zehnt", "elft", "zwölft"]
    stems += [u + "zehnt" for u in ("drei", "vier", "fünf", "sech", "sieb", "acht", "neun")]
    stems += [(u + "und" if u else "") + "zwanzigst" for u in units] + ["dreißigst", "einunddreißigst"]
    found = {stem: number for number, stem in enumerate(stems, 1)}
    return found | {_fold(stem): number for stem, number in found.items()}


_ORDINALS: Final = _ordinals()
_ORDINAL: Final = "(?:" + "|".join(sorted(_ORDINALS, key=len, reverse=True)) + ")"
_HOUR: Final = r"(?:[01]?[0-9]|2[0-4])"
_CLOCK_TEXT: Final = _HOUR + r"(?:[.:][0-5][0-9])?"

_EMAIL: Final = re.compile(r"[^\s@]{0,64}@[^\s@]{0,255}")
_LINK: Final = re.compile(
    r"(?<!\w)(?:(?i:https?|ftp|webcal)://|(?i:www)\.|(?i:mailto):)\S+"
    r"|(?<![\w.-])(?:[\w-]{1,63}\.){1,8}"
    r"(?:[a-z]{2,24}|[A-Z]{2,24}|De|Com|Net|Org|Eu|Info|App|At|Ch)(?![\w-])(?:[:/?#]\S*)?"
)
_TIMES: Final = (
    re.compile(
        rf"{_ALONE}(?<!['’‘]){_CLOCK_TEXT}(?:\s?(?:-|–|bis|und|oder)\s?{_CLOCK_TEXT})?[^\S\n]?(?:uhr|h)(?![^\W_])",
        re.IGNORECASE,
    ),
    re.compile(rf"(?<![0-9])(?<![0-9][.:/]){_HOUR}:[0-5][0-9](?![:.]?[0-9]|/(?:19|20)[0-9]{{2}}(?![0-9]))"),
)
_ISO_DATE: Final = re.compile(rf"{_FRESH}{_Y4}{_SEP}{_M}{_SEP}{_DM_LOOSE}(?![0-9])")
_FULL_DATE: Final = re.compile(rf"{_FRESH}{_DM_LOOSE}{_SEP}{_M}{_SEP}{_Y4}{_ENDS}")
_SHORT_DATE: Final = re.compile(rf"{_FRESH}{_DM_LOOSE}{_SEP}{_M}[^\w\s:](?P<yy>[0-9]{{2}})(?![0-9])")
_SPACED_DATE: Final = re.compile(rf"{_FRESH}{_DM_LOOSE}{_SEP}{_M}{_SEP}(?P<yy>[0-9]{{2}})(?![0-9:])")
_DAY_MONTH: Final = re.compile(rf"{_FRESH}{_D}\s?\.\s?(?P<m>0?[1-9]|1[0-2])\.(?![0-9])")
_ANY_DAY_MONTH: Final = re.compile(r"(?<![0-9])(?P<d>[0-9]{1,2})\.(?P<m>[0-9]{1,2})\.(?![0-9])")
_LOOSE_DAY_MONTH: Final = re.compile(
    rf"{_FRESH}{_DM_LOOSE}\s?[./-]\s?(?P<m>[0-9]{{1,2}})(?!\W{{0,3}}[0-9])", re.IGNORECASE
)
_WORD_DATE: Final = re.compile(
    rf"{_FRESH}{_D}(?P<join>\s?\.\s?|\s|(?:t?e[nrs]?|st|nd|rd|th)\s(?:of\s)?){_MONTH}"
    rf"(?:\s?,?\s?{_Y4}{_ENDS}|\s?['’]?(?P<yy>[0-9]{{2}})(?![0-9:]))?",
    re.IGNORECASE,
)
_MONTH_FIRST: Final = re.compile(
    rf"(?<!\w){_MONTH}\s(?P<d>[0-9]{{1,2}})(?:st|nd|rd|th)?,?\s{_Y4}(?![0-9])", re.IGNORECASE
)
_MONTH_YEAR: Final = re.compile(
    rf"(?<!\w){_MONTH}(?:\s?{_Y4}(?![0-9])|\s?['’]?(?P<yy>[0-9]{{2}})(?![0-9:]|\.?[–-][0-9]))", re.IGNORECASE
)
# Loose shapes: any marks and spaces between the parts, any order. They count only when the date must be hidden.
_YEAR: Final = (  # "3.4., 14. April" and "3.4., 14.4.": the 14 is a day
    r"(?:(?P<y>(?:19|20)[0-9]{2})(?!-(?:[0-9]{2}-|0[1-9](?!\.?[0-9])))|(?P<yy>[0-9]{2}))(?![0-9]|[:.][0-9]|\.\s?(?:"
    + "|".join(sorted(_MONTH_NUMBER, key=len, reverse=True))
    + r")(?!\w))"
)
_GAP: Final = r"\W{1,5}"
_LOOSE_DATES: Final = tuple(
    re.compile(shape, re.IGNORECASE)
    for shape in (
        rf"{_FRESH}{_Y4}{_GAP}(?:{_M}|{_MONTH}){_GAP}{_DM_LOOSE}(?![0-9]|:[0-9])",
        rf"{_FRESH}{_DM_LOOSE}(?:t?e[nrs]?|st|nd|rd|th)?(?:\W{{0,5}}|\sof\s){_MONTH}(?:{_GAP}{_YEAR})?",
        rf"(?<!\w){_MONTH}{_GAP}{_Y4}{_GAP}{_DM_LOOSE}(?![0-9]|:[0-9])",
        rf"(?<!\w){_MONTH}{_GAP}{_DM_LOOSE}(?:st|nd|rd|th)?(?![0-9]|[:.][0-9])(?:{_GAP}{_YEAR})?",
        rf"{_FRESH}{_DM_LOOSE}(?!:[0-9])(?P<gap>{_GAP}){_M}(?![0-9]|:[0-9])(?:{_GAP}{_YEAR}|\.(?![0-9]))?",
    )
)
# "Tag 3 Monat 4", only next to a birth or a birthday
_NAMED_PARTS: Final = tuple(
    re.compile(shape, re.IGNORECASE)
    for shape in (
        rf"(?<!\w)Tag\W{{0,3}}{_DM_LOOSE}\W{{1,5}}Monat\W{{0,3}}{_M}(?!\w)",
        rf"(?<!\w)Monat\W{{0,3}}{_M}\W{{1,5}}Tag\W{{0,3}}{_DM_LOOSE}(?!\w)",
    )
)
_SPOKEN_DATE: Final = re.compile(
    rf"(?<!\w)(?P<od>{_ORDINAL})e[nrsm]?\s(?:{_MONTH}|(?P<om>{_ORDINAL})e[nrsm]?(?!\w))(?:\W{{1,5}}{_YEAR})?",
    re.IGNORECASE,
)
# Several days that share a month, or a range: "3.-4.4.", "3. und 4. April", "3.4. bis 5.4.", "12.03.April",
# "April 3-4", "dritten bis vierten April". Such a stretch is one thing: what is left of it would tell the rest.
_MONTH_NAME: Final = _MONTH.replace("?P<mon>", "?:")
_ONE_DAY: Final = rf"(?:[0-9]{{1,2}}(?![0-9:])(?:t?e[nrs]?|st|nd|rd|th)?(?!\w)|{_ORDINAL}e[nrsm]?(?!\w))"
_DAY_POINT: Final = rf"(?:[0-9]{{1,2}}(?:\.(?![0-9])|t?e[nrs]?(?!\w))|{_ORDINAL}e[nrsm]?(?!\w))"
_TO_DAY: Final = r"(?:(?:zum|den|dem|am)\s)?"
_RANGE: Final = rf"\s?(?:[-–—/]|bis(?!\w))\s?{_TO_DAY}"
_AND: Final = rf"\s?(?:[,&+]|(?:und|oder|u)(?!\w)\.?)\s?{_TO_DAY}"
_SHARED: Final = rf"{_ONE_DAY}(?:\s?\.)?(?:{_RANGE}|{_AND})"
_NUMBER_MONTH: Final = r"\s?\.\s?(?:0?[1-9]|1[0-2])(?![0-9])\.?"
_WITH_MONTH: Final = (
    rf"{_ONE_DAY}(?:{_NUMBER_MONTH}|\s?\.?\s?{_MONTH_NAME}|\s{_ORDINAL}e[nrsm]?(?!\w))"
    r"(?:\s?(?:19|20)[0-9]{2}(?![0-9]))?"
)
_AMOUNT_WORDS: Final = (
    "euro cent prozent grad stunde stunden std minute minuten min mal jahr jahre jahren monat monate monaten "
    "woche wochen tag tage tagen kilo kg g gramm km m meter cm liter l ml"
)
_COUNTED_NOUNS: Final = (
    "gäste gästen kinder kindern personen leute leuten freunde freunden freundinnen erwachsene erwachsenen teilnehmer "
    "teilnehmern familien einladungen plätze plätzen karten geschenke geschenken muffins brötchen"
)
_NUMBERED_NOUNS: Final = (
    "geburtstag geburtstags geburtstage jahrestag hochzeitstag klasse woche kalenderwoche schulwoche monat lebensjahr "
    "mal stock etage runde spieltag"
)


def _one_of(words: str) -> str:
    return "(?:" + "|".join(words.split()) + r")(?!\w|-\w)"


_AN_AMOUNT: Final = rf"(?:€|%|{_one_of(_AMOUNT_WORDS)})"
_AN_AMOUNT_OR_HOUR: Final = rf"(?:{_AN_AMOUNT}|(?:uhr|h)(?!\w))"
# a year of two digits, or behind any mark: "3.-4.4.19", "3. und 4. April '19"
_END_YEAR: Final = (
    rf"(?P<end>\W{{0,5}}(?:19|20)?[0-9]{{2}}(?![0-9]|\s[0-9]|\.\s?[0-9](?![0-9][^\S\n]?{_AN_AMOUNT_OR_HOUR}))"
    # joined by a mark it is the year whatever follows: "3.-4.4.19 Mai", "3.4.19. 2. Klasse"
    r"|(?:\s?['’‘]|\s?[/–-]|\s\.\s?|(?<=\.))[0-9]{2}(?![0-9]|[:/–-][0-9]))?"
)
_SEVERAL_DAYS: Final = tuple(
    re.compile(shape + _END_YEAR, re.IGNORECASE)
    for shape in (
        rf"{_FRESH}(?<!\w)(?:(?:{_SHARED}){{1,12}}{_WITH_MONTH}(?:{_RANGE}{_WITH_MONTH})?"
        rf"|{_WITH_MONTH}(?:{_RANGE}{_WITH_MONTH}){{1,3}}|{_ONE_DAY}\.{_ONE_DAY}\s?\.?\s?{_MONTH_NAME})",
        # "3.4. - 4.", "2. April und 3."
        rf"{_FRESH}(?<!\w){_WITH_MONTH}(?:(?:{_RANGE}|{_AND}){_DAY_POINT}(?!\s?(?:[0-9]|{_MONTH_NAME}))){{1,12}}",
        rf"(?<!\w){_MONTH_NAME}\W{{1,3}}{_ONE_DAY}\.?"
        rf"(?:\s?(?:[-–—/&+]|(?:bis|und|oder|u)(?!\w)\.?)\s?{_TO_DAY}{_ONE_DAY}\.?){{1,6}}(?!\w)",
    )
)
# With other words between the day and its month ("3. sowie 4. April", "im April am 3.") only a stored birthday counts:
# any word may stand there, so there is no list of them.
_FILLER: Final = r"[^0-9!?\n_]{1,20}?"  # never across "_", a stretch that is taken already
_DAY_AND_MONTH: Final = (
    re.compile(
        rf"{_FRESH}(?<!\w){_DAY_POINT}{_FILLER}(?:{_SHARED}){{0,6}}(?:{_WITH_MONTH}|{_MONTH_NAME}){_END_YEAR}",
        re.IGNORECASE,
    ),
    re.compile(rf"(?<!\w){_MONTH_NAME}{_FILLER}(?:{_SHARED}){{0,6}}{_DAY_POINT}{_END_YEAR}", re.IGNORECASE),
)
# The month of a birth with its year and no day: "04/19", "4.2019", "2019-04", "April '19", "April des Jahres 2019".
# "4:19" is a time or a score and never matches.
_YEAR_ENDS: Final = r"(?![0-9]|[:./-][0-9])"
_IN_A_NUMBER: Final = re.compile(r"[0-9][^\w\s]\Z")
_MORE_DIGITS: Final = re.compile(r"\W{0,3}[0-9]")
_BIRTH_MONTH: Final = tuple(
    re.compile(shape, re.IGNORECASE)
    for shape in (
        rf"{_FRESH}(?<!\w)(?P<m>0?[1-9]|1[0-2])\s?[./–-]\s?(?P<y>(?:19|20)?[0-9]{{2}}){_YEAR_ENDS}(?!\w)",
        rf"{_FRESH}(?<!\w)(?P<y>(?:19|20)[0-9]{{2}})\s?[./–-]\s?(?P<m>0?[1-9]|1[0-2]){_YEAR_ENDS}(?!\w)",
        rf"(?<!\w){_MONTH}(?:{_FILLER}(?P<y>(?:19|20)[0-9]{{2}})|\W{{0,5}}(?P<yy>[0-9]{{2}})){_YEAR_ENDS}(?!\w)",
        rf"{_FRESH}(?<!\w)(?P<y>(?:19|20)[0-9]{{2}})\W{{1,5}}{_MONTH}(?!\w)",
    )
)
# Dates that say day, month and year, with one kind of mark. They are read before everything looser, wherever they stand
# in a row of numbers, so that no other reading cuts them.
_COMPLETE: Final = tuple(
    re.compile(shape, re.IGNORECASE)
    for shape in (
        rf"(?<![0-9]){_DM_LOOSE}(?P<k>[./–-]){_M}(?P=k){_Y4}(?![0-9])",
        rf"(?<![0-9]){_Y4}(?P<k>[./–-]){_M}(?P=k){_DM_LOOSE}(?!(?P=k)?[0-9])",
        rf"(?<![0-9]){_DM_LOOSE}(?P<k>[./–-]){_M}(?P=k)(?P<yy>[0-9]{{2}})(?!(?P=k)?[0-9])",
        rf"(?<![0-9]){_DM_LOOSE}\s?\.\s?{_M}\s?\.\s?{_Y4}{_ENDS}",
    )
)
_COMPLETE_NAMED: Final = re.compile(
    rf"(?<![0-9])(?<![0-9]:(?=[0-5][0-9]\s)){_D}\s?\.?\s?{_MONTH}\s?{_Y4}{_ENDS}", re.IGNORECASE
)
_LAST_DAY: Final = re.compile(r"(?<![0-9])(?<![0-9]\.)(?<![0-9]\.\s)(?P<n>[0-9]+)\.?\Z")
_BARE_FIRST: Final = re.compile(r"[0-9]{1,2}\s?,")
_MONTH_BEFORE: Final = re.compile(rf"(?<!\w){_MONTH_NAME}\s?\Z", re.IGNORECASE)
_MONTH_BEHIND: Final = re.compile(rf"\s?\.?\s?{_MONTH_NAME}", re.IGNORECASE)
_ISO: Final = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_BLANKS: Final = re.compile(r"[0-9]+ [0-9]+ [0-9]+")  # "03 04 19" shares its month with no other day
_OTHER_DATE: Final = re.compile(rf"(?<!\w){_MONTH_NAME}|[0-9]\.[0-9]{{1,2}}\.\s\Z", re.IGNORECASE)
_SHARED_BEFORE: Final = re.compile(rf"(?<![0-9])(?:{_SHARED}|{_DAY_POINT}{_FILLER})\Z", re.IGNORECASE)
_SHARED_BEHIND: Final = re.compile(rf"(?:{_RANGE}|{_AND}){_DAY_POINT}(?!\s?(?:[0-9–/-]|{_MONTH_NAME}))", re.IGNORECASE)
# The three parts of a date in any order and with any marks: only a complete stored birth date counts.
_NUMBER_OR_MONTH: Final = rf"(?:[0-9]{{1,2}}(?:t?e[nrs]?(?!\w))?|{_MONTH_NAME})"
_EXACT: Final = tuple(
    re.compile(shape, re.IGNORECASE)
    for shape in (
        rf"(?<![0-9])(?<!\w){_NUMBER_OR_MONTH}\W{{0,5}}{_NUMBER_OR_MONTH}\W{{0,5}}(?P<last>(?:19|20)[0-9]{{2}}|[0-9]{{2}})(?![0-9])",
        rf"(?<![0-9])(?<!\w)(?P<last>(?:19|20)[0-9]{{2}})\W{{1,5}}{_NUMBER_OR_MONTH}\W{{0,5}}{_NUMBER_OR_MONTH}(?![0-9])",
    )
)
# What a claim leaves of the row of numbers it stands in: "ADRESSE_1-04-03", "DATUM_1.19".
_TIGHT_BEHIND: Final = re.compile(r"[.,/'’–-]{0,2}[0-9]+|\s?['’‘][0-9]{2}(?![0-9])")
_TIGHT_BEFORE: Final = re.compile(r"(?<![0-9])[0-9]+[.,/'’–-]{1,2}\Z")
_YEAR_FIRST: Final = re.compile(r"(?:19|20)[0-9]{2}(?![0-9])")
_WITH_YEAR: Final = re.compile(r"(?<![0-9])(?:(?:19|20)[0-9]{2}|[0-9]{1,2}([./])[0-9]{1,2}\1[0-9]{2})(?![0-9])")
_NAME_BEHIND: Final = re.compile(rf"[^\w\n]{{0,5}}{_MONTH}", re.IGNORECASE)
_NAME_BEFORE: Final = re.compile(rf"(?<!\w){_MONTH}[^\w\n]{{0,5}}\Z", re.IGNORECASE)
# what may follow a number that is no year: "22,50", "19. Geburtstag"
_DECIMAL: Final = re.compile(r",[0-9]")
_BEFORE_A_WORD: Final = re.compile(rf"\.\s?(?!{_MONTH_NAME})[^\W\d_]", re.IGNORECASE)
_UP_TO: Final = re.compile(r"\s?(?:[-–]|bis(?!\w))\s?([0-9]{1,2})(?![0-9]|\.[0-9])")
_TIME_BEHIND: Final = re.compile(
    rf"(?::[0-5][0-9]|\.[0-5][0-9](?=[^\S\n]?(?:uhr|h)(?!\w)))?(?:[^\S\n]?(?:-|–|bis|und|oder)[^\S\n]?{_CLOCK_TEXT})?[^\S\n]?(?:uhr|h)(?![^\W_])"
    r"|:[0-5][0-9](?![0-9])",
    re.IGNORECASE,
)
# The number behind a hidden birthday that equals its year goes with the date. Only these four lists, on the same line,
# show that it is something else. No list holds "any noun": "3. April 19 Kurs 2" is a birth date on a list.
_NO_YEAR: Final = tuple(
    re.compile(shape, re.IGNORECASE)
    for shape in (
        rf"[^\S\n]?(?:,[0-9]|\.[0-9]{{1,2}}[^\S\n]?(?={_AN_AMOUNT})|{_AN_AMOUNT})",
        rf"[^\S\n]{_one_of(_COUNTED_NOUNS)}",
        rf"\.[^\S\n]?{_one_of(_NUMBERED_NOUNS)}",
    )
)
# "Party am 3.04 - 15 Uhr": a stored birthday in front of a time and no time itself
_DAY_BEFORE_A_TIME: Final = tuple(
    re.compile(shape + rf"(?=\s?(?:-|–|bis|und|oder)\s?{_CLOCK_TEXT}\s?(?:uhr|h)(?![^\W_]))", re.IGNORECASE)
    for shape in (rf"{_ALONE}(?P<d>[0-9]{{1,2}})\.{_M}", rf"(?<!\w){_MONTH}\s{_DM_LOOSE}")
)
_DATE_PART: Final = re.compile(rf"(?P<n>[0-9]+)|(?P<mon>{_MONTH_NAME})|(?P<o>{_ORDINAL})e", re.IGNORECASE)
# words that name a birth itself; "Geburtstag" is weaker, because a party has guests and times
_BIRTH: Final = (
    r"gebor|geburt(?!stag)|(?<!\w)geb(?!\w)|gebdat|(?<!\w)(?:born|jahrgang|jg|(?<=ist\s)baujahr)(?!\w)"
    r"|zur\swelt|\*(?=[\s'’(]{0,3}[0-9])"
)
# A paper: what has to be done with it has a day of its own. "Mika geb." may stand on the birthday itself.
_BIRTH_PAPER: Final = re.compile(
    r"(?<!\w)geburts(?:urkunde|schein|anzeige|bescheinigung|nachweis|register)\w*", re.IGNORECASE
)
_BIRTH_ITSELF: Final = re.compile(_BIRTH, re.IGNORECASE)
_BIRTH_WORD: Final = re.compile(
    _BIRTH
    + r"|geburtstag|ehrentag|birthday|(?<!\w)b-?day(?!\w)|kerzen\sauf\s(?:dem|der|den|ihrem|seinem|ihrer|seiner)\s"
    r"[^\W\d_]*(?:kuchen|torte)",
    re.IGNORECASE,
)
_BIRTH_NUMBER: Final = re.compile(
    r"(?:gebor[a-zäöü]{0,4}|geb|geburts(?:jahr|datum)|born|jahrgang|jg|baujahr|\*)\W{0,4}"
    r"(?:(?:am|im|in|on|jahre?)\W{1,3}){0,2}(?P<n>[0-9]{1,4})(?![0-9]|:[0-9]|\s?(?:uhr|h)(?!\w))",
    re.IGNORECASE,
)
_SHORT_YEAR: Final = re.compile(r"['’‘](?P<n>[0-9]{2})(?![0-9])")
_AMOUNT: Final = (
    "euro|uhr|h|stunden?|minuten?|mal|jahren?|jahre?|monaten?|monate?|wochen?|tagen?|tage?|kg|g|gramm|cm|liter|l"
)
_COUNTED: Final = re.compile(  # what may follow a number that is no part of a date
    rf"\s?(?:€|%|(?i:{_AMOUNT})(?!\w)"
    r"|(?!(?i:" + "|".join(sorted(_MONTH_NUMBER, key=len, reverse=True)) + r")(?!\w))[A-ZÄÖÜ][a-zäöü]{3})"
)
_IBAN: Final = re.compile(r"(?<!\w)[A-Za-z]{2}[0-9]{2}(?:\s?[0-9]{4}){2,7}(?:\s?[0-9]{1,3})?(?!\w)")
_PLATE: Final = re.compile(
    r"(?<![\w-])(?:[A-ZÄÖÜ]{1,3}\s?[ -]\s?[A-ZÄÖÜ]{1,2}|[a-zäöü]{1,3}-[a-zäöü]{1,2})[ -]?[0-9]{1,4}[EHeh]?(?!\w)"
)
_SMALL_PLATE: Final = re.compile(  # "du ab 123" at the end of a clause; "ab 123 Euro" is an amount
    r"(?<![\w-])(?P<a>[^\W\d_]{1,3})[ -](?P<b>[^\W\d_]{1,2})[ -]?(?P<n>[0-9]{1,4})[EHeh]?(?=\s{0,3}(?:[,.;:!?)\n]|$))"
)
# small words in front of an amount that are no code of a German plate
_NO_CODE: Final = frozenset(
    "bis gab bei wir sie mit der die das ist nur und auf aus für hat vor von wie was oft".split()
)
_NUMBER_WORD: Final = r"[^\w!?]{0,5}(?:(?i:hausnummer|hausnr|haus|nummer|nr|no)[^\w!?]{0,4})?"
_NUMBER_TAIL: Final = r"(?:\s?[a-zA-Z](?!\w))?"
_STREET_NUMBER: Final = rf"{_NUMBER_WORD}[0-9]{{1,4}}{_NUMBER_TAIL}(?:\s?[-/]\s?[0-9]{{1,4}}{_NUMBER_TAIL})?(?!\w)"
_UNITS: Final = "zwei|zwo|drei|vier|fünf|fuenf|sechs|sieben|acht|neun"
_NUMBER_NAME: Final = (  # "zwölf", "dreiundzwanzig", "hundertzehn"
    rf"(?i:(?:{_UNITS}|eins|zehn|elf|zwölf|zwoelf|(?:drei|vier|fünf|fuenf|sech|sieb|acht|neun)zehn"
    rf"|(?:(?:ein|{_UNITS})und)?(?:zwan|vier|fünf|fuenf|sech|sieb|acht|neun)zig"
    rf"|(?:(?:ein|{_UNITS})und)?drei(?:ß|ss)ig|(?:ein|{_UNITS})?hundert[^\W\d_]{{0,20}}))(?!\w)"
)
_HOUSE_NUMBER: Final = (
    rf"{_NUMBER_WORD}(?<![0-9])[0-9]{{1,3}}{_NUMBER_TAIL}(?:\s?[-/]\s?[0-9]{{1,3}}{_NUMBER_TAIL})?(?!\w)"
)
# street words that also stand alone behind an adjective: "Alter Markt", "am breiten weg", but not "auf dem weg"
_ENDINGS: Final = "weg|platz|ring|damm|ufer|markt|chaussee|promenade|stieg|steig|pfad|wall|graben|kamp"
_NO_ARTICLE: Final = r"(?!(?i:d|dies|jed|(?:[mdsk]?|unser|eur)ein?)(?i:e[rnms]?)[-\s])"
# behind a street word every mark may stand in front of the number
_ANY_NUMBER: Final = _STREET_NUMBER.replace(r"[^\w!?]{0,5}", r"\W{0,5}", 1)
# "Pfarrer Kneller Gasse 12": the title and up to two names go with a street word that stands alone. The list holds
# only titles that streets are named after, no kin ("Bruder") and no job of everyday messages ("Lehrer")
_STREET_TITLE: Final = (
    r"(?i:(?:pfarrer|pastor|pater|propst|probst|dekan|kaplan|vikar|abt|bischof|erzbischof|kardinal|papst|sankt|st|"
    r"(?:ober)?b(?:ü|ue)rgermeister|landrat|stadtrat|kommerzienrat|geheimrat|minister|pr(?:ä|ae)sident|kanzler|konsul|"
    r"doktor|dr|professor|prof|rektor|direktor|kaiser|kaiserin|k(?:ö|oe)nig|k(?:ö|oe)nigin|kurf(?:ü|ue)rst|f(?:ü|ue)rst|"
    r"f(?:ü|ue)rstin|herzog|herzogin|prinz|prinzessin|graf|gr(?:ä|ae)fin|freiherr|baron|general|feldmarschall|marschall|"
    r"admiral|oberst|major|hauptmann)(?!\w)\.?[-–\s]{1,4})"
)
_TITLE_NAMES: Final = (
    r"(?:(?!(?i:am|an|auf|im|in|ins|zum|zur|bei|beim|vom|von|der|die|das|den|dem)\s)[^\W\d_]{1,30}[-–\s]{1,4}){1,2}"
)
_LONE_STREET_WORD: Final = (
    r"(?i:straße|strasse|str|allee|gasse|markt|reihe|zeile|winkel|hof|siedlung|"
    rf"{_ENDINGS})(?!\w)\.?"
)
_TITLED_STREET: Final = rf"{_STREET_TITLE}{{1,3}}{_TITLE_NAMES}{_LONE_STREET_WORD}"  # `_street` reads the names again
_TITLED: Final = re.compile(rf"{_STREET_TITLE}{{1,3}}(?P<names>{_TITLE_NAMES}){_LONE_STREET_WORD}")
_STREET: Final = (  # a street in one word or two: "Gartenstraße", "Lange Straße", "Berliner Ring"
    rf"(?:{_TITLED_STREET}|"
    r"(?:[^\W\d_]{1,30}e[rnm]?[-\s]{1,4})?(?:[^\W\d_]{1,30}-){0,4}[^\W\d_]{0,30}"
    r"(?i:straße|strasse|str|weg|platz|allee|gasse|ring|damm|ufer|chaussee|promenade|stieg|steig|pfad|wall|graben|kamp)"
    r"(?!\w)\.?)"
)
# what hyphens join to the front of a street; behind a number it has to be in the pattern, `_front` finds the rest
_JOINED: Final = r"(?:[^\W\d_]{1,30}(?:['’][^\W\d_]{1,30})?\.?[-–])"
_STREET_BEHIND: Final = rf"(?:{_JOINED}+{_LONE_STREET_WORD}|{_JOINED}*{_STREET})"
_CAPITAL: Final = r"[A-ZÄÖÜ][^\W\d_]{1,30}"
_OPEN_PLACE: Final = re.compile(r"(?i:park|spiel)platz(?!\w)")
_NOT_THERE: Final = "(?!(?i:park|spiel)platz)"  # "am Anger 7 Parkplatz vorhanden": the number belongs to the street
# "1 Kita-Platz", "3 Glühwein-Markt", "10 Uhr–Gartenstraße": a number in front of these counts or is an hour
_A_THING: Final = re.compile(
    r"(?<![\w-])(?P<word>[^\W\d_]{1,30})[-–](?!(?i:straße|strasse|str|allee|gasse)\b)[^\W\d_]+\Z"
)
# the postcode first, so that it is not read as the rest of a longer house number
_POSTCODE: Final = (
    re.compile(
        r"(?<![0-9])[0-9]{5}\s{1,3}(?:(?:Bad|Sankt|St\.|Groß|Klein|Alt|Neu)[ -])?[^\W\d_]{2,40}"
        r"(?:[ -](?i:am|an\sder|ob\sder|im|in)\s[^\W\d_]{2,30})?"
    ),
)
# The patterns of a group are looked for together, and the widest reading of a street wins: their order means nothing.
# A number behind a street belongs to it, so this group comes before the numbers in front.
_NUMBER_BEHIND: Final = (
    re.compile(rf"(?<!\w){_TITLED_STREET}{_ANY_NUMBER}"),
    re.compile(  # "Lange Straße 5", "lange reihe 12", "Anna-Zeile 3"
        r"(?<!\w)(?i:(?:[^\W\d_]{1,30}e[rnm]?[-\s]{1,4}|[^\W\d_]{1,30}[-–])(?:straße|strasse|str|gasse|allee|reihe|zeile|winkel))"
        rf"\.?{_ANY_NUMBER}"
    ),
    re.compile(rf"(?<!\w){_NO_ARTICLE}[^\W\d_]{{1,30}}(?i:(?:e[rnm]?[-\s]{{1,4}}|[-–])(?:{_ENDINGS})){_ANY_NUMBER}"),
    re.compile(
        r"(?<!\w)(?:[^\W\d_]{1,30}-){0,4}[^\W\d_]{1,30}"
        r"(?i:straße|strasse|str|weg|platz|allee|gasse|ring|damm|ufer|markt|chaussee|promenade|stieg|steig|pfad|wall"
        rf"|graben|kamp)\.?{_ANY_NUMBER}"
    ),
    re.compile(
        r"(?<!\w)(?:[A-ZÄÖÜ][^\W\d_]{0,30}[ -]){0,3}"
        rf"(?:(?i:straße|strasse|str)|Weg|Platz|Allee|Gasse|Ring|Damm|Ufer|Markt|Pfad)\.?{_STREET_NUMBER}"
    ),
    # "Goethestraße zwölf", "Goethestraße Nummer zwölf", "Alter Markt zwölf"
    re.compile(
        rf"(?<!\w)(?:{_STREET}|(?:[^\W\d_]{{1,30}}e[rnm]?[-\s]{{1,4}})?[^\W\d_]{{0,30}}(?i:markt))"
        rf"\W{{0,5}}(?:(?i:hausnummer|hausnr|nummer|nr)[^\w!?]{{0,4}})?{_NUMBER_NAME}(?!\s(?i:uhr))"
    ),
)
_NUMBER_IN_FRONT: Final = (
    # "Hausnummer 12, Gartenstraße", "Nr. 12 in der Gartenstraße"
    re.compile(
        r"(?<!\w)(?i:hausnummer|hausnr|haus|nummer|nr)[^\w!?]{0,4}"
        rf"(?:[0-9]{{1,4}}{_NUMBER_TAIL}|{_NUMBER_NAME})[^\w!?]{{1,4}}(?i:(?:in|an|auf)\s(?:der|dem)\s|am\s|im\s)?{_NOT_THERE}"
        rf"(?:(?:{_CAPITAL}\s){{1,2}}(?={_JOINED}))?{_STREET_BEHIND}"
    ),
    # "12 Gartenstraße", but not "um 3 Spielplatz", "2 Kinder Spielplatz", "1 Sitzplatz" or "Schritt 12: Weg suchen"
    re.compile(
        r"(?<![0-9])(?<![0-9][^\w\s])(?<!(?i:um)\s)(?<!(?i:ab)\s)(?<!(?i:bis)\s)(?<!(?i:gegen)\s)(?!1\s)"
        rf"[0-9]{{1,4}}{_NUMBER_TAIL}[^\w!?.:]{{1,4}}(?![^\W\d_]{{1,30}}\s[^\W\d_]{{0,30}}platz){_NOT_THERE}{_STREET_BEHIND}"
    ),
    re.compile(
        rf"(?<!\w)1[ ,]{{1,3}}(?:(?:{_JOINED}+[^\W\d_]{{0,30}}|[^\W\d_]{{1,30}})"
        r"(?i:straße|strasse|str|allee|gasse)(?!\w)"
        rf"|{_JOINED}+{_LONE_STREET_WORD}|{_TITLED_STREET})"
    ),
)
# "Allee der Kosmonauten 5", "Platz der Republik 1": the street word stands in front of its name
_STREET_OF: Final = rf"(?<!\w){_LONE_STREET_WORD}\s{{1,3}}(?i:der|des|von\s{{1,3}}(?:der|den|dem))\s{{1,3}}"
_STREET_OF_WORDS: Final = re.compile(
    rf"{_STREET_OF}(?:[^\W\d_]{{1,30}}[-\s]{{1,3}}){{0,2}}(?P<last>[^\W\d_]{{1,30}})"
    rf"(?P<house>{_STREET_NUMBER}|{_NUMBER_WORD}{_NUMBER_NAME})"
)
# "Straße des 17. Juni 135": looked for before the dates, so the number may not be the start of a date or a phone number
_STREET_OF_A_DAY: Final = re.compile(
    rf"{_STREET_OF}(?:[0-9]{{1,2}}\.?|(?i:{_ORDINAL}e[nrsm]?))\s{{0,3}}(?i:{_MONTH_NAME})(?!\w)"
    rf"(?P<last>)(?P<house>(?!{_NUMBER_WORD}0){_STREET_NUMBER})"
    rf"(?![.:/–-]\s?[0-9]|\.\s?(?i:{_MONTH_NAME})|[^\w\n]{{1,3}}[0-9]{{1,2}}[^\w\n]{{1,3}}[0-9])"
)
_STREETS_OF: Final = (_STREET_OF_WORDS, _STREET_OF_A_DAY)
# "Hauptstraße 12 April": a number without a point behind a street word is the house; "Hauptstraße 12. April" is a day
_DATED_STREETS: Final = tuple(
    re.compile(rf"(?:{pattern.pattern})(?=\s?(?i:{_MONTH_NAME}))", pattern.flags) for pattern in _NUMBER_BEHIND[:5]
)
# last of all, so that the street in front of it is not left alone
_HOUSE_ALONE: Final = re.compile(
    rf"(?<!\w)(?i:hausnummer|hausnr)[^\w!?]{{0,4}}(?:[0-9]{{1,4}}{_NUMBER_TAIL}(?!\w)|{_NUMBER_NAME})"
)
_PLACES: Final = (
    re.compile(
        r"(?<!\w)(?i:am|an\sder|an\sden|auf\sder|auf\sdem|im|in\sder|zum|zur|beim|hinter\sder|unter\sden)\s"
        rf"(?:{_CAPITAL}[ -]){{0,2}}(?P<last>{_CAPITAL}){_HOUSE_NUMBER}"
    ),
    re.compile(  # "Rosengarten 3" without a word in front
        r"(?<!\w)(?P<last>[^\W\d_]{3,30}[-–]?(?:garten|hof|berg|ental|ertal|hang|feld|winkel|hain|grund|höhe|hoehe|heide"
        rf"|siedlung|aue|eck|park|mühle|muehle|busch|wiese|wiesen)){_HOUSE_NUMBER}",
        re.IGNORECASE,
    ),
)
# the same typed small or after any preposition of place: "an der bleiche 22", "am alten markt 5"; `lane` decides
_LANE: Final = re.compile(
    r"(?<!\w)(?P<prep>am|im|ans|ins|zum|zur|vom|beim|aufm|aufs|(?:hinter|unter|über|ueber|vor)[ms]"
    r"|(?:an|auf|in|hinter|unter|über|ueber|vor|bei|neben|zu|von|aus|durch|gegenüber|gegenueber|nahe|entlang|zwischen"
    r"|oberhalb|unterhalb)\s{1,4}(?:der|dem|den|die|das|des))\s{1,4}"
    r"(?P<more>(?:[^\W\d_]{1,30}(?:e|en|er|em)[-\s]{1,4}){0,2})"
    r"(?P<last>[^\W\d_]{2,30})"
    rf"(?P<number>{_HOUSE_NUMBER}|[^\w!?]{{0,5}}(?:hausnummer|hausnr|nummer|nr)[^\w!?]{{0,4}}{_NUMBER_NAME})",
    re.IGNORECASE,
)
_LAST_WORD: Final = re.compile(r"(?<![^\W\d_])([^\W\d_]{1,30})[.:]?\s{0,4}\Z")
_NEXT_WORD: Final = re.compile(r"\s{0,4}([^\W\d_]*)")
_NEXT_AMOUNT: Final = re.compile(rf"\s?(?:€|%|(?i:{_AMOUNT})(?!\w))")
# "300 m", "5. Klasse", but "5g" is a house
_UNIT_APART: Final = re.compile(rf"\s(?i:{_AN_AMOUNT})|\.[^\S\n]?(?i:{_one_of(_NUMBERED_NOUNS)})")
_MARK: Final = re.compile(r"[.,;:]")  # parts a place from what is counted: "am Anger, 3 Kinder"
# nobody counts with these: "an der Bleiche 22b Pakete", "am Anger Nr. 7 Kinder"
_SURE_NUMBER: Final = re.compile(
    rf"(?i:hausnummer|hausnr|haus|nummer|nr)\W{{0,4}}(?:[0-9]|{_NUMBER_NAME})|[0-9]\s?[a-fA-F]$"
)
_LONG_NUMBER: Final = re.compile(r"[0-9]+(?:[^\w,;\n]{1,3}[0-9]+)*")
_PHONE_PART: Final = re.compile(r"(?<![0-9])0[0-9]|\+")
# a number behind these is no house number: "in der klasse 2", "auf dem weg 2 pakete"
_NO_LANE: Final = frozenset(
    """weg klasse gruppe raum zimmer gleis seite stock etage linie bus bahn woche monat jahr kapitel band teil schrank
    fach regal kasse tisch reihe platz spielplatz parkplatz um ab bis gegen seit mit fuer noch nur ca etwa und
    oder""".split()
)
# words that count nothing, though they look like a plural or are nouns too: "an der bleiche 22 morgen", "7 Klingeln"
_NO_COUNT: Final = frozenset(
    """bitte danke heute morgen gestern mittag abend nacht vormittag nachmittag aber abends aus bei des die dies drei du
    einer er es euch euer fuer gegenueber gerade hab habe halt hast ich ihr ihre ist ja jetzt links los mal man mir
    mittags morgens muss nein oder okay rechts rein ruf sein seine sie so soll statt unter von warte weg wegen
    wenn wie zwei haus fluegel seitenfluegel keller zimmer laden klingel klingeln briefkasten treffen warten feier
    feiern essen parken anrufen melden grillen gruesse""".split()
)
# the plural of these does not show
_SAME_PLURAL: Final = frozenset(
    "leute erwachsene stueck paar dutzend bund kilo prozent grad knie cent mann glas haken betten".split()
)
_LIVES_AT: Final = re.compile(
    r"(?<!\w)(?i:wohn(?:e|en|t|st|haft|ort)|adresse|anschrift)\W{1,3}"
    rf"(?P<place>[^\n.,;:!?0-9_]{{1,40}}(?<!\sum)(?<!\sab)(?<!\sbis)(?<!\sseit)(?<!\sgegen)\s{_HOUSE_NUMBER})"
)
# "Hauptstraße, das Haus Nr. 7": behind a street a number in the same sentence is its house number, unless the text
# shows that it is something else. A known way or place ("Schulweg", "Supermarkt") counts like every street word
_HOUSE_REACH: Final = 200
_WORDS_BETWEEN: Final = 2  # more only with a word like "Haus" among them
_ANY_STREET: Final = re.compile(
    rf"(?<!\w){_NO_ARTICLE}(?:[^\W\d_]{{1,30}}e[rnm]?[-\s]{{1,4}})?[^\W\d_]{{0,30}}"
    rf"(?i:straße|strasse|str|allee|gasse|{_ENDINGS})(?!\w)\.?"
)
# Known words that end like a street word and are no way, no square and no named place by themselves: one decision for
# each such word of the vocabulary. A word that may be the name of a street is not listed ("Planetenring"), a new word
# counts as a street until it is listed: that hides more. The table never counts where a house is named ("Haus 7").
# Verbs ("bring", "aufsteig") need no line: they are known in small letters only. "Läufer", "Käufer" end in "aeufer"
_NO_WAY: Final = {
    "platz": """abenteuerspiel ablade ablagerungs abstiegs allgemein arbeits aufstiegs ballspiel behindertenpark
    beobachtungs binde brut dauerarbeits disketten fenster festplatten finanz firmenpark frauenarbeits
    frauenpark gemein hart hort hotelpark hundedressur kehr kindergarten kinderspiel kita kriegsschau
    krippen kundenpark lehr lehrstellen lieblings listen logen mehr mischarbeits mist montage muellablade
    neben nebenkriegsschau nebenschau nist notverbands park pausen personalpark podest praktikums privatpark
    prozentrang schau schlaf schuttablade sende sitz spiel spitzen stamm stand start steck steh stell
    stockerl taxistand tribuenen verband wandererpark wanderpark""",
    "ufer": "anr aufr ausr einh paarh po r ra schna unpaarh zweih zwischenr",
    "graben": "abfall aus orchester tiefsee",
    "markt": """absatz agrar aktien anleihe arbeits auslands auto bau benzin binnen bond box christ christkindl
    christkindles devisen effekten elektro energie euro eurobinnen export fach fahrzeug finanz fliesen floh
    gebrauchtwagen geld gesamt getraenke grundstuecks halbleiter heim heirats heizoel immobilien industrie
    inland inlands kaeufer kakao kapital kassa kautschuk kraftfahrzeug kredit landwirtschafts lueftungs
    luftfracht massen mineraloel mittelalter monopol options renten rohkakao rohstoff sklaven spezial spot
    super teil termin test verbraucher wachstums waren weihnachts welt weltwaren wertpapier wettbewerbs
    wochen wohnungs zins""",
    "stieg": """ab an atomaus auf aus ausgabenan druckan durchschnittsan ein konjunkturan kostenan kursan leistungsan
    neuein nichtaus nichtein notaus preisan produktionsan temperaturan um verstaerkungsan""",
    "weg": """ab anfahrts atem auf aus ausbreitungs berufs bildungs brems daten dienst fehl flucht foerdererzylinder
    foerderungs gespraechs heim her hin klage kommunikations luft nachschub pedal privatklage rechts rueck
    schicksals sonder speise ueber um umfangs versand vertriebs vorlage zahlungs""",
    "ring": """agenten arm augen bein beiss bismarckhe box brathe carsha cate clea delikatesshe dichtungs dithe dreh
    ehe eingabest enginee fach facto fuenf gift gummi he hea herd integritaets jahr jahres jobsha knochen
    lauf leib leim litte mento mu nasen nearsho nuten ohr pickelhe plastik reenginee rende rettungs sabotage
    salzhe schijoe schikjoe schlag schlepper schluessel sco servietten siegel sitz skijoe skikjoe sortier sp
    spar spionage sponso spreng st trau verlobungs zehen zelthe zur""",
    "wall": "blutsch feuer fire hungerkra jugendkra kra pay rassenkra redesch sch wortsch",
    "gasse": "ba mada made mone",
    "damm": "zahn",
    "steig": "bahn flug inselbahn mittelbahn roll zwischenbahn",
    "pfad": "zustands",
}
_NO_WAYS: Final = frozenset(stem + ending for ending, stems in _NO_WAY.items() for stem in stems.split())
# These say nothing alone: "weg", "Platz für 2", but "am Ring", "Berliner Ring", "Platz der Republik"
_STREET_ITSELF: Final = re.compile(r"(?:strasse|str|allee|gasse|chaussee|promenade)\Z")
_LONE_WAY: Final = re.compile(r"weg|platz|ring|damm|ufer|markt|stieg|steig|pfad|wall|graben|kamp")
_AT_A_WAY: Final = re.compile(r"(?:[-–]|(?<!\w)(?i:am|zum|vom|beim)\s{1,3})\Z")
_WAY_OF: Final = re.compile(r"\s{1,3}(?i:der|des|zur|zum|am|an|von|vom)\s")
_OF_A_NAME: Final = re.compile(r"\s{1,3}(?i:der|des)\s{1,3}[^\W\d_]{1,30}")
_HOUSE_WORD: Final = (
    r"(?:(?:haus|hs|h)[-.\s]{0,2}(?:nummern?|nr)|haus|h(?:ä|ae)user|hs|eingang|aufgang|block|tor|geb(?:ä|ae)ude"
    r"|nummern?|nr|no|adresse|anschrift)"
)
_A_HOUSE_WORD: Final = re.compile(rf"(?<!\w)(?i:{_HOUSE_WORD})(?!\w)")
# what does not count as a word between: "Hauptstraße, und zwar in der 7", "Hauptstraße, bei Familie Kneller 7"
_BETWEEN: Final = re.compile(r"(?i:und\szwar|bei|familie|fam)(?!\w)|(?P<word>[^\W\d_]+)")
# a point behind a word of three letters may belong to the word: "Hauptstraße, geg. Kirche, 7"
_SENTENCE_END: Final = re.compile(
    rf"[!?]|(?<=[^\W\d_]{{4}})\.(?=\s{{1,4}}[^\s0-9]|\s*\Z)|\n(?!\s{{0,3}}(?i:{_HOUSE_WORD})(?!\w))"
)
_A_NUMBER: Final = rf"[0-9]{{1,4}}{_NUMBER_TAIL}(?:\s?[-–/]\s?[0-9]{{1,4}}{_NUMBER_TAIL})?(?!\w)"
_HOUSE_BEHIND: Final = re.compile(
    rf"(?<![\w€$])(?:(?P<label>(?i:{_HOUSE_WORD})(?!\w)[^\w!?,;\n]{{0,4}})(?:{_A_NUMBER}|{_NUMBER_NAME})"
    rf"|(?P<name>(?i:die|der)\s{_NUMBER_NAME})(?=\s{{0,3}}(?:[,.;:!?)\n]|\Z))"
    rf"|(?<![0-9][.,:/])(?<![€$]\s)(?P<n>{_A_NUMBER})(?![-–.,:/][0-9]))"
)
_HOUSE_IN_FRONT: Final = re.compile(  # "Die 7 in der Hauptstraße"
    rf"(?<![^\W\d_])(?P<word>[^\W\d_]{{1,30}})[^\w!?,;\n]{{1,4}}"
    rf"(?P<n>(?:{_A_NUMBER}\s?(?:und|oder|bis)\s)?(?:{_A_NUMBER}|{_NUMBER_NAME}))"
    r"(?:\s{1,3}(?i:ist|liegt|steht))?\s{1,3}(?i:(?:in|an|auf|von)\s(?:der|dem)|am|im|vom)\s{1,3}\Z"
)
_THE_NUMBER: Final = re.compile(r"(?<!\w)(?i:die|der)\s{1,3}\Z")
_BEFORE_IT: Final = re.compile(rf"(?i:die|der|dem|das|(?:unser|eur|euer|ihr|mein|dein|sein)(?:e[rnm]?)?|{_HOUSE_WORD})")
_ORDINAL_BEHIND: Final = re.compile(r"\.\s(?:rechts|links|von|und|bis)(?!\w)")
# a word right in front of a number that says what the number is: a time, a day, a count or the number of a thing
_NO_HOUSE: Final = frozenset(
    """um ab bis gegen seit vor nach zwischen am vom zum ca etwa circa rund knapp kurz nur noch mit ohne fuer in alle zu
    je max maximal hoechstens mindestens unter ueber tempo groesse klasse gruppe raum zimmer gleis seite
    linie bus bahn woche monat jahr kapitel band teil schrank fach regal kasse tisch reihe platz wagen kurs etappe
    ausgang halle feld kw kostet kosten und oder""".split()
)
# what a house is, what it consists of and how one finds the door: none of them says what the number behind it is
_PART_OF_A_HOUSE: Final = re.compile(
    # kinds of houses and grounds
    r"(?i)(?:haus|h(?:ä|ae)user|h(?:ä|ae)uschen|geb(?:ä|ae)ude|bau|bauten|block|villa|bungalow|pavillon|baracke|h(?:ü|ue)tte"
    r"|laube|turm|heim|hof|scheune|remise|schuppen|garage|werkstatt|laden|kiosk|wohnanlage|siedlung|komplex|grundst(?:ü|ue)ck"
    r"|parzelle|h(?:ä|ae)lfte|wohnung|app?arte?ment|studio|loft|penthouse|maisonette|wohneinheit"
    # floors and wings
    r"|geschoss|geschoß|stockwerk|(?<!\w)stock|etage|parterre|(?<!\w)(?:eg|og|dg|ug)|keller|souterrain|dach|dachboden"
    r"|trakt|fl(?:ü|ue)gel|ecke|front|(?:r(?:ü|ue)ck|vorder|hof|garten|stra(?:ß|ss)en)seite"
    # ways in, and what hangs there
    r"|(?:ein|auf|zu|durch|haus|treppen|lauben)gang|(?:(?<!\w)|hof|haus|garten|garagen|eingangs)tor|t(?:ü|ue)re?|pforte|portal|rampe|treppe|treppenhaus|stiege"
    r"|aufzug|lift|fahrstuhl|flur|diele|balkon|terrasse|garten|vorgarten|zaun|(?:ein|auf|zu)fahrt|carport"
    r"|klingel|klingelknopf|glocke|sprechanlage|schild|(?:brief|post)kasten|postfach|t(?:ü|ue)rcode|familie)\Z"
)
_AGE: Final = frozenset("wird werden wurde ist sind war sei jetzt schon bald".split())
_RUN: Final = re.compile(r"[+(]{0,2}[0-9]+(?:\W{1,8}[0-9]+)*")
_PHONE_START: Final = re.compile(r"(?<![0-9])(?:\+[0-9]|0[0-9]{2})[0-9\W]*$")
_DIGITS: Final = re.compile(r"[0-9]+")
_MONEY: Final = re.compile(r"[0-9]{1,3}(?:\.[0-9]{3})?,[0-9]{2}")

_Make = Callable[[re.Match[str]], Iterable[_Item] | None]


class _Claims:
    """The stretches that the patterns have taken. A later pattern sees them as underscores."""

    def __init__(self, s: str, index: _Index) -> None:
        self.text = s
        self.masked = s
        self.index = index
        self.items: list[_Item] = []
        self.free = 0  # the token behind the last chain of names that touches nothing hidden

    def take(self, pattern: re.Pattern[str], make: _Make) -> None:
        self._claim(self._wide([item for match in pattern.finditer(self.masked) for item in make(match) or ()]))

    def take_widest(self, patterns: Iterable[re.Pattern[str]], make: _Make) -> None:
        """Take several patterns at once: overlapping matches become one, from the first start to the last end.

        So it does not depend on their order, and no narrow match hides the text in front of it from a wider one.
        """
        found = [item for pattern in patterns for match in pattern.finditer(self.masked) for item in make(match) or ()]
        merged: list[_Item] = []
        for item in sorted(found, key=lambda i: (i.start, i.end)):
            if merged and item.start < merged[-1].end:
                last = merged.pop()
                item = self._item(last.start, max(last.end, item.end), item.kind)
            merged.append(item)
        self._claim(self._wide(merged))

    def _item(self, start: int, end: int, kind: str | None) -> _Item:
        return _Item(start, end, kind, _fold(self.text[start:end]), self.text[start:end])

    def _wide(self, found: list[_Item]) -> list[_Item]:
        """Every address with its whole front."""
        items: list[_Item] = []
        for item in found:
            if item.kind == "ADRESSE":
                start = _front(self.masked, item.start, item.end, items[-1].end if items else 0, self.index)
                item = item if start == item.start else self._item(start, item.end, item.kind)
            items.append(item)
        return items

    def take_dates(self, pattern: re.Pattern[str], make: _Make) -> None:
        """Like `take`, but a match that is no date does not hide the date that starts inside it."""
        found: list[_Item] = []
        at = 0
        while (match := pattern.search(self.masked, at)) is not None:
            items = list(make(match) or ())
            found += items
            at = max(match.end(), match.start() + 1) if items else match.start() + 1
        self._claim(found)

    def take_houses(self) -> None:
        """A street and the house number behind it in the same sentence, with whatever stands between them."""
        found = [m for m in _ANY_STREET.finditer(self.masked) if _may_be_a_way(m)]
        streets = [(m.start(), _street_end(m), _is_a_way(m)) for m in found]
        streets += [(start, end, True) for start, end in self._listed_places()]
        if not streets:
            return
        hidden = sorted(i.start for i in self.items if i.kind is not None)
        kept = sorted(i.start for i in self.items if i.kind is None)
        words = [m.start() for m in _BETWEEN.finditer(self.masked) if m["word"] and self._stands_between(m["word"])]
        done = 0
        for start, end, sure in sorted(streets):
            if start < done:
                continue
            front = _HOUSE_IN_FRONT.search(self.masked, max(done, start - 60), start)
            if front and (_BEFORE_IT.fullmatch(front["word"]) or _PART_OF_A_HOUSE.search(front["word"])):
                self._replace(front.start("n"), end, number_first=True)
                done = end
                continue
            stop = _SENTENCE_END.search(self.masked, end, end + _HOUSE_REACH)
            reach = stop.start() if stop else end + _HOUSE_REACH
            for number in _HOUSE_BEHIND.finditer(self.masked, end, reach):
                far = bisect_left(words, number.start()) - bisect_left(words, end) > _WORDS_BETWEEN
                # behind a hidden date or phone number a number is no longer the next thing said about the street
                far = far or bisect_left(hidden, end) < bisect_left(hidden, number.start())
                named = _A_HOUSE_WORD.search(self.masked, end, number.end()) is not None
                # "Planetenring, Eingang 7", "Markt, die 7": the house says that it is a street
                doubt = not sure and not named and not _THE_NUMBER.search(self.masked, end, number.start())
                doubt = doubt and number["name"] is None
                if (far and not named) or doubt or not _is_house_number(number, end):
                    continue
                dated = bisect_left(kept, end) < bisect_left(kept, number.start())
                if dated and named and not _LONE.match(self.masked[start:end]):
                    # "Gartenweg ab 12. Januar um 9 Uhr, Haus 7": the time stays readable between two stretches
                    self._replace(start, end)
                    self._replace(number.start(), number.end())
                else:
                    self._replace(start, number.end())
                done = number.end()
                break

    def _stands_between(self, word: str) -> bool:
        """False for a name, listed or unknown: "Hauptstraße, gleich links bei Rose Kneller 7"."""
        return self.index.find_word(word) is None and (word.islower() or not _surname(word)) and _known(word, True)

    def _replace(self, start: int, end: int, *, number_first: bool = False) -> None:
        """One address from here to there, whatever was taken inside."""
        if _LONE.match(self.masked, start) is not None:  # "Haupt Straße, die 7": the word in front is offered too
            word = _WORD_IN_FRONT.search(self.masked, max(0, start - 40), start)
            # a word joined to a digit is a code and stays whole: "12Lange Straße"
            if (
                word is not None
                and word["word"][0].isupper()
                and not self.text[max(0, word.start("word") - 1) : word.start("word")].isdigit()
            ):
                start = start if _fold(word["word"]) in _FUNCTION_WORDS else word.start("word")
        [item] = self._wide([self._item(start, end, "ADRESSE")])
        if number_first and item.start > start:  # the front may begin later: "sieben in der Hauptstraße"
            item = self._item(start, end, "ADRESSE")
        self.items = [i for i in self.items if i.end <= item.start or i.start >= item.end]
        self._claim([item])

    def whole_names(self) -> None:
        """No stretch ends inside a listed name, whatever pattern took it: the rest of the name would leave.

        Listed names that share a word ("Kita Sonne", "Sonne für Kinder") count as one where a stretch touches them.
        Two cases stay apart, because nothing of the name leaves: words that are listed for themselves ("Mika" in front
        of "Muster Straße 5"), and a time or date behind the words of a name that ends in a number ("Haus 3" in "Haus 3
        Uhr").
        """
        items, i = sorted(self.items), 0
        edges = [0, *(edge for item in items for edge in (item.start, item.end)), len(self.text)]
        gaps = [self._item(a, b, None) for a, b in zip(edges[0::2], edges[1::2], strict=True)]
        tokens = sorted(_tokens(self.text, items) + _tokens(self.text, gaps))  # cut where the stretches are cut
        while i < len(tokens):
            match = _match_name(self.text, tokens, i, self.index)
            if match is None:
                i += 1
                continue
            start, end, stop = tokens[i].start, match.end, i + match.count
            last_stop = stop if self._is_free(i) else self._chain(tokens, i, stop)
            if last_stop > stop:
                chain_end = max(end, tokens[last_stop - 1].end)
                low, high = _touching(items, start, chain_end)
                if any(t.kind is not None for t in items[low:high]):
                    end, stop = chain_end, last_stop
                else:
                    self.free = last_stop
            run = stop > i + match.count  # its placeholder has to mean all of its words, not only the first name
            window = tokens[i:stop]
            i = stop
            low, high = _touching(items, start, end)
            touched = items[low:high]
            if not touched or (touched[0].start <= start and touched[0].end >= end):
                continue
            cut = [t for t in touched if t.kind is not None and (run or t.start < start or t.end > end)]
            if cut:
                rest = [t for t in window if not any(c.start < t.end and t.start < c.end for c in cut)]
                if match.entity.person and all(self.index.find(t.folded) is not None for t in rest):
                    continue
                kind = "ADRESSE" if any(t.kind == "ADRESSE" for t in cut) else cut[0].kind
                item = self._item(min(start, cut[0].start), max(end, cut[-1].end), kind)
            else:
                last = touched[-1]
                if last.start >= window[0].end and last.end >= end and (last.end > end or last.value.isdigit()):
                    before = max(t.end for t in window if t.end <= last.start)
                    if self.text[before : last.start].isspace():
                        high -= 1
                        end = before
                    else:  # "Haus 14.12.": the point belongs to the date in the name, nothing is torn out of it
                        end, self.free = last.end, 0  # the new stretch may reach into the next name
                item = _Item(start, end, match.entity.kind, match.entity.key, match.entity.shown)
            items[low:high] = [item]
        self.items = items

    def _is_free(self, i: int) -> bool:
        """True inside a chain that touches nothing hidden: walked again from each of its names it costs a square."""
        return i < self.free

    def _chain(self, tokens: Sequence[_Token], i: int, stop: int) -> int:
        """The token behind the last of the listed names that begin inside the one before them, from `i` on."""
        while (i := i + 1) < stop:
            match = _match_name(self.text, tokens, i, self.index)
            stop = max(stop, i + match.count) if match is not None else stop
        return stop

    def _listed_places(self) -> list[tuple[int, int]]:
        if not self.index.places or not _DIGITS.search(self.masked):
            return []
        tokens = _tokens(self.masked, sorted(self.items))
        found = []
        for i, token in enumerate(tokens):
            match = _match_name(self.masked, tokens, i, self.index)
            if match is not None:
                letters = "".join(t.folded for t in tokens[i : i + match.count])
                if any(letters.removesuffix(e) in self.index.places for e in ("", *ENDINGS)):
                    found.append((token.start, match.end))
        return found

    def close(self, is_month: Callable[[str], bool]) -> None:
        """No hidden stretch ends inside a row of numbers: it takes what is joined to it without a blank.

        A hidden date without a year also takes the name of a stored birth's month beside it on the line (`is_month`).
        """
        items: list[_Item] = []
        for item in sorted(self.items):
            start, end = item.start, item.end
            while item.kind is not None:
                before = self.masked[max(0, start - 24) : start]
                left, right = _TIGHT_BEFORE.search(before), _TIGHT_BEHIND.match(self.masked, end)
                if item.kind == "DATUM":
                    complete, year_first = _WITH_YEAR.search(self.text[start:end]), _YEAR_FIRST.match(self.text, start)
                    if not complete or year_first:  # "April 2019-12-14"
                        left = left or _month_beside(_NAME_BEFORE.search(before), is_month)
                    if not complete:
                        right = right or _month_beside(_NAME_BEHIND.match(self.masked, end), is_month)
                if left is None and right is None:
                    break
                start -= len(left.group()) if left else 0
                end = right.end() if right else end
                self.masked = self.masked[:start] + "_" * (end - start) + self.masked[end:]
            if (start, end) != (item.start, item.end):
                item = _Item(start, end, item.kind, _fold(self.text[start:end]), self.text[start:end])
            items.append(item)
        self.items = items

    def _claim(self, found: list[_Item]) -> None:
        if not found:
            return
        self.items += found
        pieces, last = [], 0
        for item in found:
            pieces += [self.masked[last : item.start], "_" * (item.end - item.start)]
            last = item.end
        self.masked = "".join(pieces) + self.masked[last:]


_MONTH_ALONE: Final = re.compile(rf"(?i:{_MONTH_NAME})")
_DAY_IN_FRONT: Final = re.compile(r"[0-9]\.?\s{0,3}\Z")


# the street word stands alone behind a dash: "Kneller–Gasse", but not "Elternabend–Gartenweg"
_DASHED: Final = re.compile(rf"[^\d]*?–{_LONE_STREET_WORD}")
_LONE: Final = re.compile(_LONE_STREET_WORD)
_STREET_WORD: Final = re.compile(rf"(?<![^\W\d_])[^\W\d_]*?{_LONE_STREET_WORD}")
_CHAIN: Final = re.compile(r"[^\W\d_]{1,30}(?:['’][^\W\d_]{1,30})?\.?[-–][^\W\d_]")
_WORD_IN_FRONT: Final = re.compile(r"(?<![^\W\d_])(?P<word>[^\W\d_]{1,30})\.?\s{1,4}\Z")
_IN_THE_MONTH: Final = re.compile(r"(?<!\w)(?i:im|seit|ab|bis)\s{1,3}\Z")
_A_STREET_TITLE: Final = re.compile(rf"{_STREET_TITLE}|(?i:geschwister|weihbischof|schwester)\s")
_DETERMINER: Final = re.compile(r"(?:d|dies|jed|jen|welch|unser|eur|ihr|[mdsk]?ein)e[rnms]?")
_SMALL_IN_FRONT: Final = re.compile(
    r"(?<!\w)(?i:(?:in|an|auf|vor|bei|zu|von|aus|neben|hinter)\s(?:der|dem|den)|am|im|zum|zur|vom|beim)\s"
    r"(?P<words>(?:[^\W\d_]{2,30}[ ]{1,2}){1,2})\Z"
)
_FUNCTION_WORDS: Final = frozenset(
    """am an auf aus bei beim das dem den der die du er es fuer hinter ich ihr im
    in ins ist mit nach neben oder ohne sie sind um und vom von vor wir zu zum zur""".split()
)


def _front(s: str, start: int, end_of_all: int, floor: int, index: _Index) -> int:
    """Where an address starts, for every pattern. A match only offers a start: the words in front of the street decide.

    Whatever hyphens join to the street word belongs to it. A dash joins only a name, or anything where it stands in
    front of the street word itself too. Behind a blank, `_belongs_to_a_street` decides word by word. The small words of
    a match go along only if nothing but the street stands behind them, so "Bei" and "Mika" stay out of "Bei Mika Lange
    Straße 5".
    """
    streets = list(_STREET_WORD.finditer(s, start, end_of_all))
    # "12 Gartenstraße" and "Nr. 12, Gartenstraße" are whole
    if s[start].isdigit() or _SURE_NUMBER.match(s, start):
        streets = []
    if streets and re.match(_STREET_OF, s[start:end_of_all]):
        streets = streets[:1]  # "Platz der Siedlung 3" begins at "Platz"
    core = streets[-1].start() if streets else start
    lone = bool(streets) and _LONE.match(streets[-1].group()) is not None
    at = _joined_front(s, core, floor, _DASHED.match(s, max(floor, core - 1), end_of_all) is not None)
    chain = _CHAIN.match(s, at, end_of_all) is not None
    if not (streets or chain) or _fold(_next_word(s, at)) in _FUNCTION_WORDS:
        return at
    # beyond the match only a street with a hyphen goes on, in small letters only behind "in der" and the like
    small = _SMALL_IN_FRONT.search(s, max(floor, at - 90), at) if chain else None
    reach = min(start, small.start("words")) if small is not None else start
    named, adjective, small_words = not lone or at < core, False, False
    while (found := _WORD_IN_FRONT.search(s, max(floor, at - 40), at)) is not None:
        begin, word = found.start("word"), found["word"]
        if begin < reach and not (chain and word[0].isupper()):
            break
        first = _joined_front(s, begin, floor, False)
        if begin >= start and _fold(word) in _FUNCTION_WORDS:
            small_words = True  # "Am Markt 3", "In der Alten Gasse 4": only such words may stand in front of them
        elif small_words:
            break
        elif not adjective and _is_adjective(word):
            adjective = True
        elif not _belongs_to_a_street(s, first, found.end("word"), floor, index, named):
            break
        at, named = first, True
    return at


def _belongs_to_a_street(s: str, start: int, end: int, floor: int, index: _Index, named: bool) -> bool:
    """True for a word in front of a street that could be a name or is a title. A listed name stays its own.

    A street word that stands alone (`named` is False) has its name in front, so any word belongs to it: "Garten Weg 3".
    """
    words = re.findall(r"[^\W\d_]+", s[start:end])
    small = _fold(words[-1])
    if small in _DAY_WORDS:
        before = s[max(floor, start - 8) : start]
        dated = _DAY_IN_FRONT.search(before) is not None or _IN_THE_MONTH.search(before) is not None
        return _MONTH_ALONE.fullmatch(words[-1]) is not None and not dated and (not named or small == "august")
    if any(index.find_word(word) is not None and (named or not index.is_only_a_surname(word)) for word in words):
        return False
    if not named:
        return small != "uhr"
    if _GENERIC_WORD.fullmatch(small):
        return False
    return _may_be_a_name(words[-1]) or _A_STREET_TITLE.match(words[-1] + " ") is not None


def _is_adjective(word: str) -> bool:
    """True for "lange", "alter", "oberen": only an adjective has a form on "-em" beside it."""
    small = word.lower()
    stem = re.sub(r"e[rnms]?\Z", "", small)
    return 1 < len(stem) < len(small) and not _DETERMINER.fullmatch(small) and _known(stem + "em", False)


def _joined_front(s: str, start: int, floor: int, dashed: bool) -> int:
    while start > floor:
        end = start
        if s[end - 1] in "-–":
            end -= 2 if s[max(floor, end - 2) : end - 1] == "." else 1
        elif s[end - 1] not in "'’":  # "D'Anna-Weg 3"
            break
        at = end
        while at > floor and (s[at - 1].isalpha() or s[at - 1] in "'’"):
            at -= 1
        while at < end and not s[at].isalpha():  # an opening quote
            at += 1
        if at == end or (_MONTH_ALONE.fullmatch(s, at, end) and _DAY_IN_FRONT.search(s, max(floor, at - 6), at)):
            break  # "3. April-Hauptstraße 12": the month belongs to its day
        if s[start - 1] == "–" and not dashed and not _may_be_a_name(s[at:end]):
            break  # "Elternabend–Gartenweg 4"
        start = at
    return start


def _month_beside(match: re.Match[str] | None, is_month: Callable[[str], bool]) -> re.Match[str] | None:
    return match if match is not None and is_month(match["mon"]) else None


def _whole(kind: str) -> _Make:
    """Take the whole match as one placeholder."""
    return lambda m: [_Item(m.start(), m.end(), kind, _fold(m.group()), m.group())]


def _keep_digits(match: re.Match[str]) -> list[_Item]:
    """Protect the digits of a time or date from the number rule; the words between them are judged like all words."""
    text = match.string
    return [_Item(m.start(), m.end(), None, "", m.group()) for m in _DIGITS.finditer(text, match.start(), match.end())]


def _keep_time(match: re.Match[str]) -> list[_Item]:
    """The digits of a time and the "h" behind them: "15.30 h". "Uhr" is a word like all words."""
    end = match.end()
    hour = [_Item(end - 1, end, None, "", "h")] if match.group().endswith("h") else []
    return _keep_digits(match) + hour


def _full_year(short: str, today: date) -> int:
    year = 2000 + int(short)
    return year if year <= today.year + _YEARS_AHEAD else year - 100


def _is_plural(word: str) -> bool:
    """True if a noun may be a plural: its singular is in the vocabulary, or it looks the same in both ("Kuchen")."""
    small = _fold(word)
    if small in _SAME_PLURAL:
        return True
    noun = word[0].upper() + word[1:].lower()
    if noun.endswith(("er", "el")):
        return True
    # "Parken" and "Anrufen" are no plural of "Park" and "Anruf"
    endings = ("n", "e", "s") if _is_verb(word) else ("en", "n", "e", "s")
    stems = [noun.removesuffix(e) for e in endings if noun.endswith(e)]
    stems += [stem.translate(_NO_UMLAUT) for stem in stems]
    return any(len(stem) > 1 and _is_noun(stem) for stem in stems) or (noun.endswith("en") and not _is_verb(word))


def _is_counted(word: str) -> bool:
    """True if a number in front of this word counts it: "3 Kinder", but not "7 Hinterhaus" or "7 dritter Stock"."""
    small = _fold(word)
    if not word or small in _NO_COUNT | _DAY_WORDS | _KIN:
        return False
    if any(small.endswith(e) and small.removesuffix(e) in _ORDINALS for e in ("er", "en", "es", "em", "e")):
        return False
    return _is_noun(word) and _is_plural(word) and not (word.islower() and _is_verb(word))


def _next_word(s: str, end: int) -> str:
    match = _NEXT_WORD.match(s, end)
    return match[1] if match else ""


def _counts(match: re.Match[str]) -> bool:
    """True if the number at the end of a match counts what follows: "3 Kinder", "3 Euro", but not "Nr. 3 Kinder"."""
    s, end = match.string, match.end()
    counted = _is_counted(_next_word(s, end)) or _NEXT_AMOUNT.match(s, end) is not None
    return counted and _SURE_NUMBER.search(match.group()) is None


def _may_be_a_name(word: str) -> bool:
    return not _known(word, True) or _surname(word)


def _ends_a_name(word: str) -> bool:
    """True for a small word that is neither noun nor surname, such as a verb: a name behind a title holds none."""
    return word.islower() and _known(word, False) and not _is_noun(word) and not _surname(word)


def _is_a_house(match: re.Match[str]) -> bool:
    """False for "Platz der Kinder 3 Uhr", "Weg der Besserung 5 Tage", "Weg der Kinder 3 km", "Platz der Klasse 3"."""
    last = match["last"]
    if _counts(match) or _fold(last) in _NO_LANE | _DAY_WORDS or _ends_a_name(last):
        return False
    digits = _DIGITS.search(match.string, match.start("house"), match.end())
    if digits is None:
        return True
    return _TIMES[0].match(match.string, digits.start()) is None and not _UNIT_APART.match(match.string, digits.end())


def _street(match: re.Match[str]) -> list[_Item] | None:
    """A street word with a number is an address, whatever stands between them and whatever follows.

    Only a playground and a car park are places where things are counted ("Parkplatz, 3 Stunden").
    """
    titled = _TITLED.search(match.group())
    thing = _A_THING.search(match.group()) if titled is None and match.re in _NUMBER_IN_FRONT else None
    if thing is not None and not _may_be_a_name(thing["word"]):
        return None
    if titled is not None and any(_ends_a_name(word) for word in re.findall(r"[^\W\d_]+", titled["names"])):
        return None  # "General hat jetzt Hof 3"
    if match.re in _STREETS_OF and not _is_a_house(match):
        return None
    if _OPEN_PLACE.search(match.group()) and (_counts(match) or re.search("[!?]", match.group())):
        return None
    return _address(match)


def _address(match: re.Match[str], group: str | int = 0) -> list[_Item] | None:
    """The one decision about the end of an address, for every pattern.

    The number is never the front of a longer one: a phone number is left to the number rule, any other long number
    belongs to the address as a whole.
    """
    s = match.string
    start, end = match.span(group)
    digits = _DIGITS.search(s, start, end)
    if digits is not None and digits.start() == start:
        phone = _PHONE_START.search(s, max(0, start - 24), start)
        if phone and not re.search(r"[,\n]\s*$", phone.group()) and sum(c.isdigit() for c in phone.group()) < 7:
            return None  # the end of a phone number, not a postcode
    long = _LONG_NUMBER.match(s, digits.start()) if digits is not None else None
    # behind "12-14" one more small number is a new one: "12-14, 3. Stock"
    most = 4 if digits is None or len(_DIGITS.findall(s[start:end])) == 1 else 6
    if long is not None and long.end() > end and sum(c.isdigit() for c in long.group()) > most:
        if long.group()[0] == "0":
            return None
        if _PHONE_PART.search(s, end, long.end()) is None:
            end = long.end()
    return [_Item(start, end, "ADRESSE", _fold(s[start:end]), s[start:end])]


def _touching(items: Sequence[_Item], start: int, end: int) -> tuple[int, int]:
    """The slice of the sorted items that share a character with this stretch."""
    low = bisect_right(items, start, key=lambda item: item.end)
    return low, bisect_left(items, end, lo=low, key=lambda item: item.start)


def _may_be_a_way(match: re.Match[str]) -> bool:
    """False for a word that is no street even with a house behind it: a playground, a verb ("bring")."""
    last = re.split(r"[-\s]", match.group().rstrip("."))[-1]
    verb = _known(last.lower(), False) and not _known(last.capitalize(), False)
    verb = verb and not _STREET_ITSELF.search(_fold(last)) and not _LONE_WAY.fullmatch(_fold(last))
    return not verb and _OPEN_PLACE.search(match.group()) is None


def _is_a_way(match: re.Match[str]) -> bool:
    """True for a word that names a street, a way or a square, as far as the words around it tell.

    An unknown word that ends like a street word is one ("Kneller Weg", "Schillerplatz"). Of the known words the table
    `_NO_WAY` takes out what is none ("Ehering", "Arbeitsplatz"). Asked only for what `_may_be_a_way`.
    """
    word = match.group().rstrip(".")
    front, last = "", re.split(r"[-\s]", word)[-1]
    if last != word:
        front = word[: -len(last)].rstrip(" -\n")
    small = _fold(last)
    if _LONE_WAY.fullmatch(small) is None:
        return small not in _NO_WAYS and not small.endswith("aeufer")
    s, start = match.string, match.start()
    if not front:
        found = _WORD_IN_FRONT.search(s, max(0, start - 40), start)
        front = found["word"] if found is not None else ""
    named = bool(front) and (_is_adjective(front) or (front[0].isupper() and _may_be_a_name(front)))
    return (
        named or _AT_A_WAY.search(s, max(0, start - 8), start) is not None or _WAY_OF.match(s, match.end()) is not None
    )


def _street_end(match: re.Match[str]) -> int:
    """Where the name of the street ends: "Platz der Republik" is one name, its words do not stand between."""
    tail = _OF_A_NAME.match(match.string, match.end()) if _LONE.fullmatch(match.group()) else None
    return tail.end() if tail is not None else match.end()


def _is_house_number(match: re.Match[str], street_end: int) -> bool:
    """True for a number behind a street, unless the text shows that it is something else.

    Shown are an amount or a counted thing behind it on the line, a coming year, and the word right in front ("ab 9",
    "Bus 7", "wird 7"). Behind a word like "Haus" or "Nr." nothing counts.
    """
    if match["n"] is None:
        return True
    s, end = match.string, match.end()
    behind = s[end : end + 80].partition("\n")[0]
    unit = match["n"].lstrip("0123456789") + behind  # "300 m": the letter is no part of the number
    word = _next_word(behind, 0)
    if word.islower() and _is_adjective(word) and _fold(word) not in _SAME_PLURAL:  # "3 neue Kinder"
        word = _next_word(behind, behind.index(word) + len(word))
    if _is_counted(word) or _NEXT_AMOUNT.match(behind) or _UNIT_APART.match(unit) or _YEAR_FIRST.fullmatch(match["n"]):
        return False
    if match["n"][-1] in "xX" or _ORDINAL_BEHIND.match(behind):  # "2x", "die 2. rechts"
        return False
    front = _LAST_WORD.search(s, street_end, match.start())
    said = _fold(front[1]) if front else ""
    if said == "von":
        return _UP_TO.match(behind) is None
    if said in _AGE:
        return _A_HOUSE_WORD.search(s, street_end, match.start()) is not None
    return said not in _NO_HOUSE | _DAY_WORDS and not (front and _names_its_number(front[1]))


def _names_its_number(word: str) -> bool:
    """True for a noun that says what the number behind it is: "Spind 14", "Preis 25", but not "Hinterhaus 7".

    A word that may be a name says nothing: "Hauptstraße, Familie Kneller 7".
    """
    if _PART_OF_A_HOUSE.search(word) or _may_be_a_name(word):
        return False
    return word[0].isupper() and _is_noun(word)


def _must_hide_date(
    days: Sequence[tuple[int | None, int]], year: int | None, near_birth: bool, births: Sequence[date], today: date
) -> bool:
    """The one decision about a date: next to a birth word, a stored birthday, or more than a year ago."""
    if near_birth:
        return True
    for day, month in days:
        if year is not None and (year, month, day or 1) < (today.year - 1, today.month, today.day):
            return True
        for born in births:
            if month == born.month and (day == born.day or (day is None and year == born.year)):
                return True
    return False


def _is_day(day: int, month: int) -> bool:
    return 1 <= month <= 12 and 1 <= day <= (29 if month == 2 else 30 if month in (4, 6, 9, 11) else 31)


def _is_plain_run(run: str, near_birth: bool, today: date) -> bool:
    """True if a run of digit groups is an amount or a coming year, not an identifier."""
    if _MONEY.fullmatch(run):
        return True
    groups = _DIGITS.findall(run)
    if sum(len(g) for g in groups) > 4:
        return False
    if len(groups[0]) == 4:
        return not near_birth and today.year <= int(groups[0]) <= today.year + _YEARS_AHEAD
    return len(groups) < 3 or any(c not in " ./-0123456789" for c in run)


# "Lina wird am 2.5. sieben": a birthday without the word. Only what cannot be a passive ("wird am 2.5. geliefert"): an
# age stands there, or nothing at all behind the day.
_WEEKDAY: Final = (
    r"(?:montag|dienstag|mittwoch|donnerstag|freitag|samstag|sonnabend|sonntag|mo|di|mi|do|fr|sa|so)(?!\w)\.?"
)
_SOME_DAY: Final = (
    rf"(?>(?:(?:am|den)\s|(?:am\s)?(?:nächsten\s|kommenden\s)?{_WEEKDAY},?\s(?:(?:am|den|dem)\s)?)(?:[0-9]{{1,2}}\s?\.\s?(?:[0-9]{{1,2}}(?:\.(?:\s?[0-9]{{4}}|[0-9]{{2}}(?![0-9]))?)?|{_MONTH_NAME}\.?)"
    rf"|{_ORDINAL}en\s(?:{_MONTH_NAME}|{_ORDINAL}en)|[0-9]{{1,2}}\s{_MONTH_NAME})(?:\s(?:19|20)[0-9]{{2}})?)"
)
_SOME_AGE: Final = (
    rf"(?:[0-9]{{1,3}}|eins?|{_NUMBER_NAME})(?!\w)(?!\s?(?:uhr|h|€|%|euro|cent|km|cm|mm|m|kg|liter|stunden?|minuten?|mal|"
    r"meter|personen|leute|kinder|gäste|stück|prozent|grad)(?!\w))"
)
_BARE_DAY: Final = r"[0-9]{1,2}\.\s?[0-9]{1,2}\.?(?:\s?[0-9]{2,4})?"
_CLAUSE_END: Final = r"(?=\s*(?:\Z|[\n,;:!?)–-]|\.(?![0-9])|(?:und|dann|deshalb|also)(?!\w)))"
_TURNS: Final = r"(?<!\w)(?:wird|werden|wurden?|würde)(?!\w)"
_FILLED: Final = r"(?:\s[^\W\d_]+){0,4}?\s"
_TURNS_OLDER: Final = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        rf"{_TURNS}{_FILLED}(?P<day>{_SOME_DAY})(?:\s(?:schon|endlich|auch|bereits|stolze|ganze))*(?:\s{_SOME_AGE}|{_CLAUSE_END})",
        rf"{_TURNS}{_FILLED}{_SOME_AGE}(?:\sjahre?(?:\salt)?)?(?:,?\s(?P<day>{_SOME_DAY})|\s?\((?P<alone>{_SOME_DAY}|{_BARE_DAY})\))",
        rf"(?P<day>{_SOME_DAY})\s(?:ist|sind)\s(?!um\s|gegen\s|ab\s|bis\s|zu\s|nur\s)[^\W\d_]+\s{_SOME_AGE}(?:\sjahre?(?:\salt)?)?{_CLAUSE_END}",
        rf"(?P<day>{_SOME_DAY})\s(?:{_SOME_AGE}(?:\sjahre?(?:\salt)?)?\s{_TURNS}|{_TURNS}{_FILLED}{_SOME_AGE})",
    )
)


def _patterns(
    s: str,
    index: _Index,
    births: Sequence[date],
    today: date,
    literals: Sequence[Hidden] = (),
    ours: int | None = None,
) -> list[_Item]:
    """Everything with a fixed shape: mail, link, time, date, account, plate, address and number.

    `ours`: where the day begins that the program has written (`Piece.day`).

    `literals`: what was hidden before in this very form, like "Zur Mühle 7" from "wohnt Zur Mühle 7".
    """
    claims = _Claims(s, index)
    any_spot = [m.start() for m in _BIRTH_WORD.finditer(s)]
    any_spot = sorted([*any_spot, *(m.start(m.lastgroup or 0) for shape in _TURNS_OLDER for m in shape.finditer(s))])
    birth_spot = [m.start() for m in _BIRTH_ITSELF.finditer(s)]
    papers = {m.start() for m in _BIRTH_PAPER.finditer(s)}

    def near(match: re.Match[str], spots: Sequence[int] = any_spot) -> bool:
        if ours is not None and match.start() >= ours:
            spots = [one for one in spots if one not in papers]
        at = bisect_left(spots, match.start() - _BIRTH_REACH)
        return at < len(spots) and spots[at] <= match.end() + _BIRTH_REACH

    def hidden(match: re.Match[str], key: str, end: int | None = None) -> list[_Item]:
        end = match.end() if end is None else end
        return [_Item(match.start(), end, "DATUM", key, s[match.start() : end])]

    def is_no_year(match: re.Match[str], after: int) -> bool:
        """The one decision about a number behind a hidden date that equals the year (or the day) of the birth.

        It goes with the date unless a time, an amount, a counted or a numbered noun of the lists follows. Next to a
        word like "geboren" nothing releases it.
        """
        if near(match, birth_spot):
            return False
        return _TIME_BEHIND.match(s, after) is not None or any(shape.match(s, after) for shape in _NO_YEAR)

    def counts_behind(after: int) -> bool:
        """True if the number that ends here counts or measures something: "16 Gäste", "22,50 Euro"."""
        behind = _NEXT_AMOUNT.match(s, after) or _DECIMAL.match(s, after)
        return behind is not None or _is_counted(_next_word(s, after))

    def year_apart(match: re.Match[str], days: Sequence[tuple[int, int]]) -> bool:
        """True if the year in front belongs to something else than the number behind it.

        "April 2019/5.6." is no date in May, "April 2019 7 Kinder" and "2019-04 (7)" are a month and a number.
        """
        groups = match.groupdict()
        if not groups.get("y") or match.start("y") > match.start("d"):
            return False
        if _MONTH_BEHIND.match(s, match.end()):
            return True  # "2027-30-3. April"
        if match.start("y") == match.start() and follows_month(match) and not _ISO.fullmatch(match.group()):
            return True
        if len(set(re.findall(r"(?<=\w)[^\w]+(?=\w)", match.group()))) == 1 and not groups.get("mon"):
            return False
        if not re.search(r"[\s(:]", s[match.end("y") : match.start("d")]) or near(match, birth_spot):
            return False
        born = any((b.day, b.month, b.year) == (d, m, int(groups["y"])) for b in births for d, m in days)
        return not born or is_no_year(match, match.end())

    def end_without(match: re.Match[str], group: str, days: Sequence[tuple[int | None, int]]) -> int | None:
        """Where the date ends if its year of two digits is no year; None if it is one.

        Joined to the date it is one. Behind a blank, a bracket or a colon it may be an age, a time or an amount:
        then it counts only if a stored birth on that day has it, or if the parts are digits with one mark ("3. 4. 19").
        """
        number = _DIGITS.search(s, match.start(group), match.end(group))
        if number is None or len(number.group()) == 4:
            return None
        front = s[match.start() : number.start()]
        gap = front[len(front.rstrip(" \n.,;:!?()[]/|+*&_–—-'’‘\"„“”")) :]
        if not re.search(r"[\s(:]", gap) or gap[-1] in "'’‘":
            return None
        marks = re.findall(r"(?<=\w)[^\w]+(?=\w)", front + "0")
        born = [b for b in births if any(month == b.month and day in (b.day, None) for day, month in days)]
        in_digits = not re.search(r"[^\W\d_]", front)
        whole = len(marks) == 2 and marks[0] == marks[1] and in_digits
        if born and whole and marks[0].startswith(" "):
            return None  # "28 11 16 Uhr", "28 . 11 . 16 Uhr": the blanks part nothing here
        after, value = number.end(), int(number.group())
        end = match.start() + len(front) - len(gap) + (gap[0] == ".")
        by_birth = near(match, birth_spot)
        if any(b.year % 100 == value for b in born) or (by_birth and not born):
            return end if is_no_year(match, after) else None
        if born and not whole and not by_birth:
            return end  # an age, an hour, a count: no birth on this day has this year
        up_to = _UP_TO.match(s, after)
        other = _TIME_BEHIND.match(s, after) or counts_behind(after)
        other = other or (not whole and (_BEFORE_A_WORD.match(s, after) or (up_to and int(up_to[1]) > value)))
        return end if other else None

    def follows_month(match: re.Match[str]) -> bool:
        """True if the name of a month stands in front: "April 2019/5.6." is no date in May."""
        return _MONTH_BEFORE.search(s[max(0, match.start() - 14) : match.start()]) is not None

    def numeric(match: re.Match[str]) -> list[_Item] | None:
        """A date in digits. Day and month may be swapped, so either order counts."""
        groups = match.groupdict()
        a, b = int(groups["d"]), int(groups["m"])
        year = int(groups["y"]) if groups.get("y") else None
        if groups.get("yy"):
            year = _full_year(groups["yy"], today)
        days = [(d, m) for d, m in ((a, b), (b, a)) if _is_day(d, m)]
        if not days or (year or 0) > today.year + _YEARS_AHEAD or year_apart(match, days):
            return None
        if groups.get("yy") and end_without(match, "yy", days) is not None:
            return None
        if _must_hide_date(days, year, near(match), births, today):
            return hidden(match, f"{a}.{b}.{year or ''}")
        # what stays readable must be a date for sure and no part of a longer number
        if _IN_A_NUMBER.search(match.string[max(0, match.start() - 2) : match.start()]):
            return None
        return _keep_digits(match)

    def is_shared(match: re.Match[str]) -> bool:
        """True if a day in front or behind belongs to this date: "3.-4.4.2019", "4.4.2019 und 5."."""
        front = s[max(0, match.start() - 40) : match.start()]
        before = _SHARED_BEFORE.search(front)
        if before and (
            _BARE_FIRST.fullmatch(before.group().rstrip()) or _OTHER_DATE.search(front, max(0, before.start() - 3))
        ):
            before = None  # "Raum 7, 3. April 2019", "5. Mai 3. April 2019", "5.6. 3. April 2019"
        return bool(before or _SHARED_BEHIND.match(s, match.end()))

    def exact(match: re.Match[str]) -> list[_Item] | None:
        """A stored birth date with all its parts, whatever marks and neighbours it has."""
        marks = re.findall(r"(?<=\w)[^\w]+(?=\w)", match.group())
        if len(set(marks)) > 1 and follows_month(match):
            return None  # "April 3-4, 2019"
        parts = [p.group() for p in _DATE_PART.finditer(match.group())]
        numbers = [_MONTH_NUMBER.get(p.casefold().rstrip(".")) or int(p) for p in parts if p[0].isalnum()]
        year = numbers.pop(0) if numbers[0] > 99 else numbers.pop()
        if any(year in (b.year, b.year % 100) and sorted(numbers) == sorted((b.day, b.month)) for b in births):
            if end_without(match, "last", [(a, b) for a in numbers for b in numbers]):
                return None
            if match.start("last") == match.start() and is_no_year(match, match.end()):
                return None  # "2019 April 3 Kinder"
            return hidden(match, f"{numbers[0]}.{numbers[1]}.{year % 100}")
        return None

    def only_hide(match: re.Match[str]) -> list[_Item] | None:
        """A shape that is too loose to be a date for sure: it counts only when it must be hidden."""
        items = numeric(match)
        return items if items and items[0].kind else None

    def loose(match: re.Match[str]) -> list[_Item] | None:
        """A date with any marks between its parts: hidden near a birth, on a stored birthday, or with a past '19."""
        groups = match.groupdict()
        a = int(groups["d"])
        b = _MONTH_NUMBER[groups["mon"].casefold()] if groups.get("mon") else int(groups["m"])
        days = [(d, m) for d, m in ((a, b), (b, a)) if _is_day(d, m) and (m == b or not groups.get("mon"))]
        if not days or year_apart(match, days):
            return None
        year = int(groups["y"]) if groups.get("y") else None
        clear = year is not None
        end = end_without(match, "yy", days) if groups.get("yy") else None
        if groups.get("yy") and end is None:
            year = _full_year(groups["yy"], today)
            clear = s[match.start("yy") - 1] in "'’‘"
        # "3, 4 Kinder" is a date only next to a birth
        joined = year is not None or groups.get("gap", ".").strip() in (".", "/", "-", "–", "|")
        listed = (joined or near(match, birth_spot)) and _must_hide_date(days, None, near(match), births, today)
        # "Geburtstag 03 04": far from such a word two numbers are only two numbers
        pair = near(match) and not joined and _must_hide_date(days, None, False, births, today)
        if listed or pair or (clear and _must_hide_date(days, year, False, (), today)):
            return hidden(match, f"{a}.{b}.{year or ''}", end)
        return None

    def stored_day(match: re.Match[str]) -> list[_Item] | None:
        """Day and month of a stored birth, in either order if both are digits."""
        groups = match.groupdict()
        a, b = int(groups["d"]), int(groups.get("m") or _MONTH_NUMBER[groups["mon"].casefold()])
        pairs = [(a, b)] if groups.get("mon") else [(a, b), (b, a)]
        return hidden(match, f"{a}.{b}.") if any((c.day, c.month) in pairs for c in births) else None

    def several(match: re.Match[str], birth_counts: bool = True) -> list[_Item] | None:
        """Several days in one stretch: hidden as a whole if one of them must be hidden, otherwise left alone."""
        numbers, names, year = [], [], None
        for part in _DATE_PART.finditer(
            match.string, match.start(), match.start("end") if match["end"] else match.end()
        ):
            if part["mon"]:
                names.append(_MONTH_NUMBER[part["mon"].casefold().rstrip(".")])
            elif part["o"]:
                numbers.append(_ORDINALS[part["o"].casefold()])
            elif len(part["n"]) == 4:
                year = int(part["n"])
            else:
                numbers.append(int(part["n"]))
        # without the name of a month any number but the first may be the month: "3.-4.4.", "2.4.-3."
        if names:
            pairs = [(day, month) for month in names for day in numbers]
            pairs += [(int(p["d"]), int(p["m"])) for p in _ANY_DAY_MONTH.finditer(match.group())]
        else:
            pairs = [(day, numbers[m]) for m in range(1, len(numbers)) for d, day in enumerate(numbers) if d != m]
        days = [(day, month) for day, month in pairs if _is_day(day, month)]
        is_near = birth_counts and near(match)
        last = _LAST_DAY.search(match.group())
        if last and not match["end"] and is_no_year(match, match.start() + last.end("n")):
            return None  # "3.4., 19. Geburtstag", "April 3, 4. Klasse"
        if _BARE_FIRST.match(match.group()):  # "Raum 12, 3.4." and "April 3, 5.4.": the first number stands alone
            others = [(day, month) for day, month in days if numbers[0] not in (day, month)]
            if follows_month(match) or _must_hide_date(others, year, is_near, births, today):
                return None
        if _must_hide_date(days, year, is_near, births, today):
            end = end_without(match, "end", days) if match["end"] else None
            if match["end"] and year is not None:
                end = match.start("end")  # "3.-6.4.2019 2027": it has its year
            return hidden(match, " ".join(s[match.start() : end or match.end()].casefold().split()), end)
        return None

    def birth_only(match: re.Match[str]) -> list[_Item] | None:
        return loose(match) if near(match, birth_spot) else None

    def spoken(match: re.Match[str]) -> list[_Item] | None:
        day = _ORDINALS[match["od"].casefold()]
        month = _MONTH_NUMBER[match["mon"].casefold()] if match["mon"] else _ORDINALS[match["om"].casefold()]
        end = end_without(match, "yy", [(day, month)]) if match["yy"] else None
        year = int(match["y"]) if match["y"] else None
        if match["yy"] and end is None:
            year = _full_year(match["yy"], today)
        if not _is_day(day, month) or not _must_hide_date([(day, month)], year, near(match), births, today):
            return None
        return hidden(match, f"{day}.{month}.{year or ''}", end)

    def with_month(match: re.Match[str]) -> list[_Item] | None:
        """A date with the name of a month."""
        groups = match.groupdict()
        month = _MONTH_NUMBER[groups["mon"].casefold()]
        day = int(groups["d"]) if groups.get("d") else None
        year, end = int(groups["y"]) if groups.get("y") else None, match.end()
        is_near = near(match)
        if groups.get("yy"):
            closed = re.match(r"\s*(?:[,.;!?)\n]|$)", s[end : end + 9]) is not None
            stored = any((b.day, b.month) == (day, month) for b in births)
            no_year = end_without(match, "yy", [(day, month)]) if stored else None
            if no_year is None and (is_near or stored or closed or s[match.start("yy") - 1] in "'’"):
                year = _full_year(groups["yy"], today)
            else:
                end = match.end("mon")  # "5. Mai 15 Kinder": the number is no year
        if day is None and year is None:
            return None
        key = f"{day or ''}.{month}.{year or ''}"
        if _must_hide_date([(day, month)], year, is_near, births, today):
            return [_Item(match.start(), end, "DATUM", key, s[match.start() : end])]
        if _IN_A_NUMBER.search(match.string[max(0, match.start() - 2) : match.start()]):
            return None  # "2019-04 Mai"
        name = _MONTHS[month - 1]
        if index.find(_fold(groups["mon"])) is not None:  # the month is also a listed name
            value = f"{day or ''}.{month}.{year or ''}".lstrip(".")
        elif groups["mon"].casefold() == name and day is not None and groups.get("join", "?").strip(". ") == "":
            value = s[match.start() : end]
        else:
            value = " ".join(filter(None, (f"{day}." if day else "", name.capitalize(), str(year or ""))))
        return [_Item(match.start(), end, None, "", value)]

    def birth_month(match: re.Match[str]) -> list[_Item] | None:
        """Month and year of a stored birth, without the day. Another year and "4.19 Euro" or "April 19 Kinder" stay."""
        groups = match.groupdict()
        month = _MONTH_NUMBER[groups["mon"].casefold()] if groups.get("mon") else int(groups["m"])
        year = groups["y"] or groups["yy"]
        if not any(month == b.month and int(year) in (b.year, b.year % 100) for b in births):
            # "05/2027" is a plan and no account number, unless more digits stand around it
            coming = today.year <= int(year) <= today.year + _YEARS_AHEAD and not near(match)
            alone = not re.search(r"[0-9]\W{0,3}$", s[: match.start()][-4:]) and not _MORE_DIGITS.match(s, match.end())
            return _keep_digits(match) if coming and alone and not groups.get("mon") else None
        if len(year) == 2 and is_no_year(match, match.end()):
            return None
        return hidden(match, f"{month}.{year[-2:]}")

    def number(match: re.Match[str]) -> list[_Item] | None:
        run = match.group()
        if _is_plain_run(run, near(match), today):
            # near a birth only a counted thing keeps its number
            loose_number = near(match, birth_spot) and _COUNTED.match(s, match.end()) is None
            return hidden(match, _fold(run)) if loose_number else None
        phone = run[0] in "+(0" and len(_DIGITS.findall(run)[0]) < 8
        return _whole("TELEFON" if phone else "KENNNUMMER")(match)

    def clock(match: re.Match[str]) -> list[_Item] | None:
        """A time in digits, unless it is the middle of a phone number that somebody wrote with colons."""
        before = _PHONE_START.search(s, max(0, match.start() - 24), match.start())
        more = re.compile(r"[^\w,\n]{1,3}[0-9]{3,}").match(s, match.end())
        # "um 15:00 (120 Euro" is a time and an amount
        if more and (re.search(r"[0-9]\W{0,3}$", s[: match.start()][-4:]) or not _COUNTED.match(s, more.end())):
            return None
        if before is None or re.search(r"[,\n]\s*$", before.group()):
            return _keep_digits(match)
        # with seven digits the number is complete and a time may follow
        return None if sum(c.isdigit() for c in before.group()) < 7 else _keep_digits(match)

    def small_plate(match: re.Match[str]) -> list[_Item] | None:
        number = match["n"]
        letters = (match["a"], match["b"])
        if len(number) < 3 and all(_allowed_word(w, True) for w in letters):
            return None  # "bis zu 15"
        if match.group().islower() and "-" not in match.group() and (letters[0] in _NO_CODE or letters[1] == "ca"):
            return None  # "bis zu 100"
        if len(number) == 4 and _is_plain_run(number, False, today):
            return None  # "wir ab 2027"
        return _whole("KENNZEICHEN")(match)

    def place(match: re.Match[str]) -> list[_Item] | None:
        """A place with a capital: "Am Hof 3", "Rosengarten 3", but "Im Garten 3 Kinder"."""
        s, end = match.string, match.end()
        # "An der Bleiche 22 pakete": the small word may go on with the sentence, unless a mark parts it from the place
        clear = _OPEN_PLACE.search(match.group()) or _MARK.search(s, match.end("last"), end)
        clear = clear or _next_word(s, end)[:1].isupper() or _NEXT_AMOUNT.match(s, end)
        counts = clear and _counts(match)
        return None if counts or _fold(match["last"]) in _DAY_WORDS else _address(match)

    def lane(match: re.Match[str]) -> list[_Item] | None:
        """A street without a street word. An unknown word is one for sure, a known one unless things are counted."""
        last, more = match["last"], match["more"]
        if _fold(last) == "markt":
            return _address(match)
        if _fold(last) in _NO_LANE | _DAY_WORDS:
            return None
        s, end = match.string, match.end()
        # "am Anger, 3 Kinder" and "am Anger 3 Euro", also behind an unknown word
        if _counts(match) and (_MARK.search(match["number"]) or _NEXT_AMOUNT.match(s, end)):
            return None
        if _allowed_word(last, False):
            summer = more.rstrip(" -\n").casefold().endswith("er")
            if _is_verb(last) and (summer or match["prep"].casefold() in ("zum", "beim", "vom")):
                return None  # "zum schwimmen 16", "im sommer fahren 3"
            if _counts(match) and (_next_word(s, end)[0].isupper() or last.islower()):
                return None  # "im Garten 3 Kinder", "im garten 3 kinder"
        return _address(match)

    def group(name: str, kind: str) -> _Make:
        return lambda m: [_Item(m.start(name), m.end(name), kind, _fold(m[name]), m[name])]

    for kind, value in literals:
        shape = r"\s{0,3}".join(map(re.escape, value.split()))
        claims.take(re.compile(rf"(?<![^\W_]){shape}(?![^\W_])", re.IGNORECASE), _whole(kind))
    claims.take(_EMAIL, lambda m: None if m.group() == "@" else _whole("EMAIL")(m))
    claims.take(_LINK, lambda m: _whole("LINK")(m) if _is_link(m.group()) else None)
    claims.take_widest(
        (*_DATED_STREETS, _STREET_OF_A_DAY), lambda m: None if _OPEN_PLACE.search(m.group()) else _street(m)
    )
    for pattern in _EXACT:
        claims.take_dates(pattern, lambda m: None if is_shared(m) and not _BLANKS.fullmatch(m.group()) else exact(m))
    for pattern in _COMPLETE:
        claims.take_dates(pattern, lambda m: None if is_shared(m) else numeric(m))
    claims.take_dates(_COMPLETE_NAMED, lambda m: None if is_shared(m) else with_month(m))
    for pattern in _SEVERAL_DAYS:
        claims.take_dates(pattern, lambda m: several(m) if near(m, birth_spot) else None)
    for pattern in _LOOSE_DATES:
        claims.take_dates(pattern, birth_only)
    for pattern in _DAY_BEFORE_A_TIME:
        claims.take_dates(pattern, stored_day)
    claims.take(_TIMES[0], _keep_time)
    claims.take(_TIMES[1], clock)
    for pattern in _SEVERAL_DAYS:
        claims.take_dates(pattern, several)
    for pattern in _DAY_AND_MONTH:
        claims.take_dates(pattern, lambda m: several(m, birth_counts=False))
    for pattern in _EXACT:
        claims.take_dates(pattern, exact)
    for pattern in _COMPLETE:
        claims.take_dates(pattern, numeric)
    claims.take_dates(_COMPLETE_NAMED, with_month)
    for pattern in _LOOSE_DATES:
        claims.take_dates(pattern, loose)
    for pattern in _NAMED_PARTS:
        claims.take_dates(pattern, lambda m: only_hide(m) if near(m) else None)
    for pattern in (_ISO_DATE, _FULL_DATE, _SHORT_DATE):
        claims.take_dates(pattern, numeric)
    claims.take_dates(_SPACED_DATE, only_hide)
    for pattern in (_WORD_DATE, _MONTH_FIRST):
        claims.take_dates(pattern, with_month)
    for pattern in _BIRTH_MONTH:
        claims.take_dates(pattern, birth_month)
    claims.take_dates(_MONTH_YEAR, with_month)
    claims.take_dates(_SPOKEN_DATE, spoken)
    claims.take_dates(_DAY_MONTH, numeric)
    claims.take_dates(_LOOSE_DAY_MONTH, only_hide)
    claims.take_dates(_ANY_DAY_MONTH, only_hide)
    claims.take(_BIRTH_NUMBER, lambda m: group("n", "DATUM")(m) if near(m, birth_spot) else None)
    claims.take(_SHORT_YEAR, lambda m: group("n", "DATUM")(m) if near(m) else None)
    claims.take(_IBAN, _whole("KENNNUMMER"))
    claims.take(_PLATE, _whole("KENNZEICHEN"))
    claims.take(_SMALL_PLATE, small_plate)
    for patterns in (_POSTCODE, (*_NUMBER_BEHIND, _STREET_OF_WORDS), _NUMBER_IN_FRONT):
        claims.take_widest(patterns, _street)
    claims.take_widest(_PLACES, place)
    claims.take(_LANE, lane)
    claims.take(_HOUSE_ALONE, _address)
    claims.take(_LIVES_AT, lambda m: _address(m, "place"))
    claims.take(_RUN, number)
    claims.take_houses()  # behind the rows: a house number taken out of a row would leave the rest of it readable
    claims.close(lambda name: any(_MONTH_NUMBER[name.casefold()] == b.month for b in births))
    claims.whole_names()
    return sorted(claims.items)


def _is_link(found: str) -> bool:
    """False for "15.kuchen": something before the last dot must have a letter."""
    return "://" in found or any(c.isalpha() for c in found.rpartition(".")[0])


# ---- words ------------------------------------------------------------------------------------------------------

_AFTER_TITLE: Final = re.compile(r"[^\w!?]{1,6}")  # "Frau Koch", "Fr. Koch", "Frau (Koch)", "Familie: Koch"
_AFTER_COLON: Final = re.compile(r"\W{0,3}:\s\W{0,3}")
_AFTER_NAME: Final = re.compile(r"\s{1,3}|\s?[-–/&+]\s?")
_NOBLE: Final = frozenset({"von", "van", "de", "zu", "vom", "zum", "bei"})  # "Mika von Koch", "Mika bei den Kochs"
_NOBLE_MORE: Final = frozenset({"der", "den", "dem"})
# "Mika zum Ball" is on the way: behind these a known word is a surname only if it says where a family comes from
# bare "zu" has no article: "Mika zu Koch bringen" is the family
_NOBLE_TO: Final = frozenset({"vom", "zum"})
_LAND: Final = frozenset(
    """acker bach baum berg brink bruch buehl burg busch damm eck feld felde fels forst grund hagen hain heide hof hoff
    hohe holz horst kamp kreuz linde loh moor muehle rode stein steinen wald walde wiese winkel""".split()
)
_ABBREVIATIONS: Final = frozenset(
    """bzw evtl ggf ca inkl exkl str tel nr usw etc vgl max min std mo di mi do fr sa so jan feb apr jun jul aug sep
    sept okt nov dez abs betr""".split()
)


def _is_noun(word: str) -> bool:
    return _known(word[0].upper() + word[1:].lower(), False) or _name_form(word.lower())


def _is_verb(word: str) -> bool:
    """The one place that asks for infinitives (`words.is_verb`)."""
    from moss import words

    return words.is_verb(word)


def _is_name_context(before: str, gap: str, word: str, small: bool) -> bool:
    """True if a word stands where a surname stands (plan D5, step 5).

    After a title every noun counts. After a first name or an unknown word a known word counts only if it is also a
    common surname: "Mia Sommer", but "Mika Schwimmkurs" and "Mika Freitag" stay. Typed small it must be a noun
    ("Mika koch kommt", not "Mika lang schlafen") or stand between small words (`small`).
    Behind a bare title a small common surname counts too: "mit frau kurz", but not "die frau kommt" ("the title").
    """
    if before in ("title", "the title"):
        named = word[0].isupper() or _is_noun(word) or (before == "title" and (_surname(word) or _is_spoken(word)))
        return _AFTER_TITLE.fullmatch(gap) is not None and named
    if _AFTER_NAME.fullmatch(gap) is None or _fold(word) in _WEEKDAYS:
        return False
    if not _surname(word):  # as typed: "mika morgen" is the day, "Mika Morgen" is a name
        return False
    return word[0].isupper() or small or _is_noun(word)


_THE: Final = frozenset(
    """der die das den dem des ein eine einen einem einer eines mein meine meinen meinem meiner dein deine deinen deinem
    deiner sein seine seinen seinem seiner ihr ihre ihren ihrem ihrer unser unsere unseren unserem unserer euer eure
    euren eurem eurer diese dieser diesen diesem jede jeder jeden jedem""".split()
)
_NEIGHBOURS: Final = frozenset({"nachbar", "nachbarn", "nachbarin"})
# "Kita Purzelbaum", "Grundschule am Eichenhain": what stands behind such a word is its name only if it is a usual one.
# "Kita Sommerfest" and "Schule am Montag" are everyday notes.
_PLACE_WITH_A_NAME: Final = re.compile(
    r"kitas?|kindergarten|kindertagesstaette|krippe|hort|kinderhaus|[a-z]*schule|gymnasium|[a-z]*verein|tsv|sv|tus|vfl|vfb|fc|sc|tv"
)
_ITS_WAY: Final = frozenset("am an auf im in zum zur unter der den dem".split())
_ITS_NAME: Final = re.compile(
    r"purzelbaum|regenbogen|sonnenschein|sonnenblumen?|pusteblumen?|loewenzahn|kunterbunt|sternschnuppen?|sternentaler"
    r"|schmetterlinge?|marienkaefer|wirbelwind|rappelkiste|farbenklecks|seepferdchen|gaensebluemchen|arche|noah|strolche"
    r"|wichtel|zwerge|spatzen|froesche|baeren|igel|eulen|hummeln?|kleeblatt|villa|eintracht|einigkeit|germania|borussia|fortuna|concordia"
    r"|[a-z]+(?:nest|land|hoehle|insel|stern|kiste|wichtel|zwerge|strolche|spatzen)"
    r"|(?:nord|sued|ost|west)(?:hang|park|stadt|see|berg|tor|ring|feld)"
)
_ITS_LANDSCAPE: Final = re.compile(
    r"(?!(?:spiel|park|sport|markt)platz)(?:[a-z]*(?:hain|berg|hof|park|wald|see|bach|feld|weg|platz|anger|huegel|hang|tal|teich|ufer|tor|markt|muehle|wiese"
    r"|wiesen|heide|aue|eck|ring|grund|linde|linden|buche|eiche|kastanie|bruecke|burg|schloss|turm|graben|winkel|busch|moor))"
)


def _is_place_name(s: str, tokens: Sequence[_Token], i: int) -> bool:
    """True for a known word that is the name of the kita, school or club in front of it."""
    at = i - 1
    while at >= 0 and i - at < 4 and (tokens[at].folded in _ITS_WAY or tokens[at].folded == "villa"):
        at -= 1
    if at < 0 or _PLACE_WITH_A_NAME.fullmatch(tokens[at].folded) is None:
        return False
    gaps = [s[a.end : b.start] for a, b in zip(tokens[at:i], tokens[at + 1 : i + 1], strict=True)]
    if any(re.fullmatch(r"[ \"'„“”»«‚‘-]{1,3}", gap) is None for gap in gaps):
        return False
    quoted = gaps[-1].strip(" -") != ""
    shape = _ITS_NAME if at == i - 1 or tokens[i - 1].folded == "villa" else _ITS_LANDSCAPE
    return quoted or shape.fullmatch(tokens[i].folded) is not None


_SHORTEST_REST: Final = 5


def _starts_sentence(s: str, previous: _Token | None, start: int, claim_end: int) -> bool:
    """True if a sentence starts here for sure. After a colon, a line break or an abbreviation it does not count."""
    if previous is None and claim_end == 0:
        return True
    end = max(previous.end if previous else 0, claim_end)
    gap = s[end:start]
    if "\n\n" in gap:
        return True
    # a closing mark with a space somewhere behind it; the last piece has none
    if not any(mark in piece for piece in re.split(r"\s", gap)[:-1] for mark in ".!?"):
        return False
    if "!" in gap or "?" in gap:
        return True
    if previous is None or previous.end < claim_end or previous.type != "word":
        return not s[end - 1].isdigit()
    return len(previous.folded) > 1 and previous.folded not in _ABBREVIATIONS | _TITLES


def _allowed_word(word: str, sentence_start: bool) -> bool:
    if _known(word, sentence_start):
        return True
    # written in capitals it counts only as the noun: "KUCHEN" is "Kuchen", but "TILL" is not "till"
    return word.isupper() and _known(word[0] + word[1:].lower(), False)


# What may stand between two parts of a word: "Laterne-n-basteln", "Geburtstag-s-torte"
_JOINTS: Final = ("", "s", "es", "n", "en", "ens", "e", "er")
_NO_CHANCE: Final = 5  # letters: so long a name is in a word on purpose, a shorter one also by chance ("Grillabend")


def _is_part(small: str) -> bool:
    """True for an everyday word, or what a compound keeps of one: "Bastel" of "basteln", "Schul" of "Schule"."""
    if len(small) < 3:
        return small in ("ab", "an", "um")  # "Schneeanzug"
    return any(_known(noun.capitalize(), False) for noun in (small, small + "e")) or any(
        _known(verb, False) for verb in (small, small + "n", small + "en")
    )


def _is_made_of_words(small: str) -> bool:
    """True for nothing, for one part of a word and for several: "aufgabenheft", but not "d" or "hausaufga"."""
    if small == "" or _is_part(small):
        return True
    return any(
        _is_part(small[:cut]) and any(_is_made_of_words(small[cut:].removeprefix(joint)) for joint in _JOINTS)
        for cut in range(2, len(small) - 1)
    )


def tells_a_name(word: str, index: _Index) -> bool:
    """True for a word of our own supplement with a listed name in it, wherever it stands: "Laternenbasteln" beside the
    cat "Laterne", "Picknickkorb" beside the cat "Korb". The one rule for the filter and the last door.

    It is an everyday word, but not for this family. A short name counts only as a part of the word, with words or
    nothing in front and behind: "Grillabend" tells nothing of a Ben. The words of the big list are not asked
    ("Keksdose"). A place listed only as what it is ("Kita") tells nothing: "Kitafest" stays.
    """
    if not _in_supplement(word) or not index.is_inside(word, generic=False):
        return False
    small = _normalize(word).lower()
    for start in range(len(small)):
        for end in range(start + 1, len(small) + 1):
            letters = _fold(small[start:end])
            form = index.forms.get(letters)
            if form is None or (form.entity.kind in _PLACE_KINDS and _is_generic(letters)):
                continue
            if len(letters) >= _NO_CHANCE:
                return True
            if any(_is_made_of_words(small[:start].removesuffix(joint)) for joint in _JOINTS) and any(
                _is_made_of_words(small[end:].removeprefix(joint)) for joint in _JOINTS
            ):
                return True
    return False


def _compound(word: str, index: _Index, *, forgetting: bool = False) -> tuple[_Entity, int] | None:
    """(name, its length) for a word made of a listed name and a known rest, like "Mikageburtstag".

    A short rest does not count: "Rosenberg" and "Benecke" are surnames of other people. A rest that tells a name itself
    must not stay readable; for `forgetting` the name in front is enough ("Theatheaterprobe").
    """
    if len(word) > 60:
        return None
    for cut in range(len(word) - _SHORTEST_REST, 1, -1):
        rest = word[cut:]
        if not rest.islower():
            continue
        form = index.find_word(word[:cut])
        if form is None or index.find(_fold(rest)) is not None or (not forgetting and tells_a_name(rest, index)):
            continue
        if _known(rest, False):
            return form.entity, cut
    return None


def _items(
    s: str,
    index: _Index,
    births: Sequence[date],
    plain: Collection[str],
    today: date,
    literals: Sequence[Hidden] = (),
    ours: int | None = None,
) -> list[_Item]:
    """Every stretch of the text that leaves, in order: patterns, listed names, name context, vocabulary, the rest."""
    claims = _patterns(s, index, births, today, literals, ours)
    ends = [c.end for c in claims]
    tokens = _tokens(s, claims)
    items = list(claims)
    before, before_end = "", 0  # what stood right before: "title", "name", "unknown" or nothing special
    i = 0
    while i < len(tokens):
        token = tokens[i]
        word = s[token.start : token.end]
        match = _match_name(s, tokens, i, index)
        if match is not None:
            # behind a name or a title the surname means the word, not the one listed person who has it
            shape = _AFTER_TITLE if "title" in before else _AFTER_NAME
            follows = before and shape.fullmatch(s, before_end, token.start)
            entity = match.family if match.family and follows else match.entity
            items.append(_Item(token.start, match.end, entity.kind, entity.key, entity.shown))
            i += match.count
            # a surname may follow any name of a person ("Oma Erna Koch"), only not "Mikas"
            before, before_end = "name" if match.bare and match.entity.person else "", match.end
            continue
        previous = tokens[i - 1] if i else None
        i += 1
        if token.type == "number":
            items.append(_Item(token.start, token.end, None, "", word))
            before = ""
            continue
        unknown = _Item(token.start, token.end, "UNBEKANNT", word.lower(), word)
        if token.type == "opaque":
            items.append(unknown)
            before, before_end = "unknown", token.end
            continue
        title = token.folded in _TITLES
        gap = s[before_end : token.start]
        noble = word in _NOBLE or (word in _NOBLE_MORE and previous is not None and previous.folded in _NOBLE)
        if noble and before and _AFTER_TITLE.fullmatch(gap) and _allowed_word(word, False):
            items.append(_Item(token.start, token.end, None, "", word))
            # "Familie von Mika", "Tante von Montag", "Frau bei Regen": here only a common surname counts
            if word == "bei" or (previous is not None and previous.folded in _FAMILY_TITLES):
                before = "name"
            before_end = token.end
            continue
        small = previous is not None and s[previous.start].islower() and word.islower()
        small = small and (i == len(tokens) or not s[tokens[i].start].isupper())
        # "Mika zum Ball" stays, "Mia vom Berg" does not; behind a title every noun is a name ("Frau zum Ball")
        way = "title" not in before and previous is not None and previous.folded in _NOBLE_TO
        way = way and token.folded not in _LAND and _allowed_word(word, False)
        of_kin = previous is not None and previous.folded in _KIN and token.folded in _SPOKEN_NAMES
        of_kin = of_kin and previous is not None and _AFTER_NAME.fullmatch(s, previous.end, token.start) is not None
        if of_kin or (before and not title and not way and _is_name_context(before, gap, word, small)):
            items.append(unknown)
            before, before_end = "title" if len(word) == 1 else "unknown", token.end  # "Frau A. Koch"
            continue
        if _is_place_name(s, tokens, i - 1):
            items.append(unknown)
            before = ""
            continue
        at = bisect_left(ends, token.start + 1)
        claim_end = ends[at - 1] if at else 0
        start = _starts_sentence(s, previous, token.start, claim_end)
        if not start and _AFTER_COLON.fullmatch(s, max(previous.end if previous else 0, claim_end), token.start):
            start = not _surname(word)  # "Frage: Wer kommt?", but "Kontakt: Stark" is a name
        if token.folded in plain or (_allowed_word(word, start) and not tells_a_name(word, index)):
            # "KIND" typed in capitals leaves as "Kind": in capitals it is always a placeholder
            items.append(_Item(token.start, token.end, None, "", word.capitalize() if word in _KINDS else word))
            before = ""
        elif (found := _compound(word, index)) is not None:
            entity, cut = found
            items.append(_Item(token.start, token.start + cut, entity.kind, entity.key, entity.shown))
            items.append(_Item(token.start + cut, token.end, None, "", "-" + word[cut:]))
            before = ""
        else:
            items.append(unknown)
            # a surname follows an initial ("A. Koch"), but nothing follows from "z. B."
            initial = len(word) == 1 and word.isupper() and not (previous and previous.folded == "z")
            before = "title" if initial else "unknown"
        if title:
            before = "the title" if previous is not None and previous.folded in _THE else "title"
        elif token.folded in _NEIGHBOURS and (previous is None or previous.folded not in _THE):
            before = "name"  # "Nachbar Kohl", but "Nachbarin Blumen geben" stays
        before_end = token.end
    return sorted(items)


# ---- numbers and the outgoing text ------------------------------------------------------------------------------


class _Numbers:
    """One mapping per request: the same person or word keeps its number in all pieces."""

    def __init__(self) -> None:
        self.given: dict[tuple[str, str], str] = {}
        self.back: dict[str, str] = {}
        self._last: Counter[str] = Counter()

    def placeholder(self, item: _Item) -> str:
        kind = item.kind or "UNBEKANNT"
        key = (kind, item.key)
        if key not in self.given:
            self._last[kind] += 1
            self.given[key] = f"{kind}_{self._last[kind]}"
            self.back[self.given[key]] = item.value
        return self.given[key]


def _render(s: str, items: Sequence[_Item], numbers: _Numbers) -> tuple[str, tuple[_Spot, ...]]:
    """The text that leaves, and for each of its characters that is no space the stretch of `s` it stands for.

    Between the items only `PUNCTUATION`, spaces and line breaks survive.
    """
    out: list[str] = []
    spots: list[_Spot] = []

    def between(low: int, high: int) -> str:
        spots.extend((n, n + 1) for n in range(low, high) if s[n] in PUNCTUATION)
        return "".join(c if c in PUNCTUATION or c in " \n" else " " for c in s[low:high])

    end, glue = 0, False  # glue: the last item was a placeholder and touches what follows
    for item in items:
        gap = between(end, item.start)
        text = item.value if item.kind is None else numbers.placeholder(item)
        same = text == s[item.start : item.end]
        spots += [
            (item.start + n, item.start + n + 1) if same else item[:2] for n, c in enumerate(text) if c not in " \n"
        ]
        touches = not gap and out and out[-1][-1:].isalnum() and text[:1].isalnum()
        if touches and (glue or item.kind is not None):
            gap = " "
        out += [gap, text] if gap else [text]
        end, glue = item.end, item.kind is not None
    out.append(between(end, len(s)))
    text = re.sub(r"[ ]{2,}", " ", "".join(out))
    return re.sub(r"\n{3,}", "\n\n", re.sub(r" ?\n ?", "\n", text)).strip(), tuple(spots)


def age(born: date, today: date) -> int | None:
    """Full years; None before the birth. Someone born on 29 February turns older on 1 March in a short year."""
    years = today.year - born.year - ((today.month, today.day) < (born.month, born.day))
    return years if years >= 0 else None


def _birthday_text(run: str, birthday: object) -> str | None:
    """Day and month for the run that plans a birthday; anything else is a mistake of the caller."""
    if birthday is None:
        return None
    good = (
        run == "durchdenken"
        and type(birthday) is tuple
        and len(birthday) == 2
        and all(type(n) is int for n in birthday)
        and _is_day(*birthday)
    )
    if not good:
        raise ValueError("birthday not allowed")
    day, month = birthday  # type: ignore[misc]
    return f"{day:02}.{month:02}."


def _blocked(run: str, piece: Piece, names: Sequence[Name], asked_by: int | None) -> str | None:
    """Why this piece may not leave, or None."""
    if piece.private and not (run == "durchdenken" and asked_by is not None and asked_by == piece.creator):
        return "private"
    if _has_marker(piece.text):
        return "marker"
    if piece.health or is_health(piece.text, names):
        return "health"
    return None


def _own_items(piece: Piece, items: Sequence[_Item], index: _Index) -> frozenset[str]:
    """The blocked words of this piece, folded, that Claude wrote there itself and that are no name anybody listed."""
    return frozenset(
        folded
        for item in items
        if item.kind == "UNBEKANNT" and item.value.isalpha() and (folded := _fold(item.value)) in piece.own
        if not index.is_inside(item.value) and not _on_a_list(item.value)
    )


# ---- what was hidden before -------------------------------------------------------------------------------------

_SHORTEST_HIDDEN: Final = 3  # letters: a shorter word with an ending is another one ("Al", "als")
_WITHOUT_WORDS: Final = frozenset({"DATUM", "TELEFON", "EMAIL", "LINK", "KENNZEICHEN", "KENNNUMMER"})
_NO_NAME: Final = _PARTICLES | _TITLES | _KIN


def _day_month(value: str) -> str | None:
    """ "3.4." for one hidden date in any form, or None: a month, a year, a number or more than one day."""
    parts = [(m.lastgroup, m.group()) for m in _DATE_PART.finditer(value)]
    numbers = [int(p) for kind, p in parts if kind == "n" and len(p) < 3]
    numbers += [_ORDINALS[_fold(p)[:-1]] for kind, p in parts if kind == "o"]
    months = [_MONTH_NUMBER[p.casefold().rstrip(".")] for kind, p in parts if kind == "mon"]
    if re.search(r"(?:bis|und|oder)(?!\w)", value, re.IGNORECASE) or len(months) > 1:
        return None
    if parts and parts[0][0] == "n" and len(parts[0][1]) == 4:  # "2027-04-03"
        numbers.reverse()
    numbers[1:1] = months
    if len(numbers) < 2 or not _is_day(numbers[0], numbers[1]):
        return None
    return f"{numbers[0]}.{numbers[1]}."


def _note(kind: str, value: str) -> list[Hidden]:
    """What to remember of one placeholder: the day of a date, each word of a name or a street, else the value."""
    if kind == "DATUM" and (day := _day_month(value)) is not None:
        return [(kind, day)]
    value = " ".join(_normalize(value).split())
    words = [] if kind in _WITHOUT_WORDS else _LETTERS.findall(value)
    found = [
        ("UNBEKANNT", word)
        for word in words
        if len(word) >= _SHORTEST_HIDDEN and _fold(word) not in _NO_NAME and not _is_generic(_fold(word))
        if len(words) == 1 or not _is_adjective(word)
    ]
    return found if value.isalpha() or sum(map(str.isalnum, value)) < 2 else [*found, (kind, value)]


def still_hidden(notes: Iterable[Hidden], texts: Iterable[str], days: Iterable[date]) -> tuple[Hidden, ...]:
    """Those of the notes that still stand in these texts of a plan, in any form, or on one of its days.

    So a note never holds more than the plan does.
    """
    text = _normalize("\n".join(texts))
    stems, lower = _word_stems(text), " ".join(text.casefold().split())
    here = {f"{day.day}.{day.month}." for day in days}

    def stands(kind: str, value: str) -> bool:
        if kind == "DATUM" and _day_month(value) == value:
            day, month = map(int, value.split(".")[:2])
            found = _patterns(text, _Index(()), [date(2000, month, day)], date(2000, 1, 1))
            return value in here or any(i.kind == "DATUM" and _day_month(i.value) == value for i in found)
        if value.isalpha():
            return any(stem in stems for stem in _word_stems(value) if len(stem) >= _SHORTEST_HIDDEN)
        return value.casefold() in lower

    return tuple(sorted({note for note in notes if stands(*note)}))


def hidden_in(filtered: Filtered, texts: Iterable[str], days: Iterable[date], order: str = "") -> tuple[Hidden, ...]:
    """What the placeholders of this request stood for, as far as it stands in these texts made from the answer.

    Of the `order` of the parents the unknown words are kept too: the answer may have left "Vogel" out, and a parent
    brings it up again. Not a listed name: that is found without a note, and must be gone once it is forgotten.
    """
    values: Mapping[str, str] = filtered._back  # type: ignore[attr-defined]
    notes = [note for placeholder, value in values.items() for note in _note(placeholder.rpartition("_")[0], value)]
    unknown = [n for p, value in values.items() if p.startswith("UNBEKANNT") for n in _note("UNBEKANNT", value)]
    return tuple(sorted({*still_hidden(notes, texts, days), *still_hidden(unknown, [order], ())}))


def without_papers(text: str) -> str:
    """Without "Geburtsurkunde" and the like: is there another word for a birth in it?"""
    return _BIRTH_PAPER.sub(" ", text)


def hides_day(hidden: Iterable[Hidden], day: date) -> bool:
    return ("DATUM", f"{day.day}.{day.month}.") in hidden


def _once_hidden(hidden: Iterable[Hidden], index: _Index, plain: Collection[str]) -> tuple[Name, ...]:
    """The words and days among the notes as names of their own, for the filter and for the door.

    Not a word that belongs to the list anyway, nor one that a parent has called an ordinary word since.
    """
    names: list[Name] = []
    seen: set[str] = set()
    for kind, value in hidden:
        if kind == "DATUM" and _day_month(value) == value:
            day, month = map(int, value.split(".")[:2])
            names.append(Name("person", "", (), "andere", date(2000, month, day)))
        elif value.isalpha() and index.find_word(value) is None:
            stems = {stem for stem in _word_stems(value) if len(stem) >= _SHORTEST_HIDDEN}
            if stems.isdisjoint(plain) and not stems <= seen:
                names.append(Name("person", value, tuple(sorted(stems - seen - {_fold(value)})), "andere", None))
                seen |= stems
    return tuple(names)


def _without_number(text: str, number: str) -> tuple[str, str]:
    """ "Schritt: Halle anfragen" and "Schritt" for "Schritt 124: Halle anfragen", if that is the number."""
    found = re.match(rf"([^\W\d_]+) {number}(?=:)", text) if number else None
    return (text, "") if found is None else (found[1] + text[found.end() :], found[1])


def _where_our_day_begins(text: str, day: date | None, today: date) -> int | None:
    """Of a day at the end of the line that is not over, else None."""
    written = "" if day is None or day < today else f"{day:%d.%m.%Y}"
    return len(text) - len(written) if written and text.endswith(f", {written}") else None


def _outgoing(
    run: str,
    pieces: Sequence[Piece],
    names: Sequence[Name],
    plain_words: Collection[str],
    asked_by: int | None,
    today: date,
    birthday: str | None,
) -> Filtered | NotSent:
    _surname("Koch")  # without the list of surnames nothing is sent, whether this text needs it or not
    names, plain_words = tuple(names), tuple(plain_words)
    index = _Index(names)
    births = [n.geburtsdatum for n in names if n.geburtsdatum is not None]
    # `family` has taken these words out already; a caller that forgets it must not send a name
    plain = frozenset(_fold(_normalize(w)) for w in plain_words if not index.is_inside(w))
    numbers = _Numbers()
    texts: list[str] = []
    kept: list[int] = []
    typed: list[tuple[str, tuple[_Spot, ...]]] = []
    unknown: dict[tuple[int, str], None] = {}  # an ordered set
    own: list[tuple[str, ...]] = []
    hidden: list[tuple[Name, ...]] = []
    read: list[tuple[int, str, list[_Item], frozenset[str]]] = []
    labels: dict[int, str] = {}
    first_block: str | None = None
    for position, piece in enumerate(pieces):
        block = _blocked(run, piece, names, asked_by)
        if block is not None:
            if run != MANY_ENTRIES:
                return NotSent(block)
            first_block = first_block or block
            continue
        s, label = _without_number(_normalize(piece.text), piece.number)
        once = _once_hidden(piece.hidden, index, plain)
        here, days = index, births
        if once:
            here, days = _Index((*names, *once)), [*births, *(n.geburtsdatum for n in once if n.geburtsdatum)]
        # a whole name of the list is found as that name, not as a second person
        literals = [
            (kind, value)
            for kind, value in piece.hidden
            if not value.isalpha() and _day_month(value) != value
            if index.find("".join(map(_fold, _PART.findall(value)))) is None
        ]
        items = _items(s, here, days, plain, today, literals, _where_our_day_begins(s, piece.day, today))
        listed = {entity.key for form in index.forms.values() for entity in (form.entity, form.family) if entity}
        for n, i in enumerate(items if once else ()):
            if i.key and i.kind in _OF_PERSONS and i.key not in listed:  # nobody of the list: an unknown word again
                typed_so = s[i.start : i.end]
                items[n] = i._replace(kind="UNBEKANNT", key=typed_so.lower(), value=typed_so)
        hidden.append(once)
        read.append((position, s, items, _own_items(piece, items, here)))
        labels[position] = label
    # A word that stays blocked in one text is blocked in all, with any ending of a name. The words beside one that goes
    # back were judged as if it were blocked, so it opens no other.
    stay = [i.value for _, _, items, free in read for i in items if i.kind and _fold(i.value) not in free]
    blocked = _word_stems(" ".join(stay)) if any(free for *_, free in read) else frozenset()
    for position, s, items, free in read:
        own_here = [n for n, i in enumerate(items) if i.kind == "UNBEKANNT" and _fold(i.value) in free]
        back = [n for n in own_here if blocked.isdisjoint(_word_stems(items[n].value))]
        own.append(tuple(dict.fromkeys(items[n].value for n in back)))
        for n in back:
            items[n] = items[n]._replace(kind=None)
        text, spots = _render(s, items, numbers)
        if (label := labels[position]) and text.startswith(f"{label}:"):
            number = pieces[position].number
            text = f"{label} {number}{text[len(label) :]}"
            spots = (*spots[: len(label)], *[spots[len(label)]] * len(number), *spots[len(label) :])
        texts.append(text)
        if run == "verstehen":  # stored entries go back with the name of the list, so nothing is kept for them
            typed.append((s, spots))
        kept.append(position)
        for item in items:
            asks = item.kind == "UNBEKANNT" and item.value.isalpha() and _fold(item.value) not in _TITLES
            if asks and (position, item.value) not in unknown and not _allowed_word(item.value, False):
                unknown[position, item.value] = None
    if not any(c.isalnum() for text in texts for c in text):
        return NotSent(first_block or "empty")
    ages: list[tuple[str, int]] = []
    if run != "verstehen":  # to read a message nobody's age is needed
        for number, name in enumerate(names):
            years = age(name.geburtsdatum, today) if name.geburtsdatum else None
            for (_, key), placeholder in numbers.given.items():
                if key == f"name {number}" and years is not None:
                    ages.append((placeholder, years))
    return Filtered(
        _SEAL,
        run,
        tuple(texts),
        tuple(kept),
        birthday,
        tuple(ages),
        tuple(unknown),
        numbers.back,
        tuple(typed),
        names,
        plain_words,
        tuple(own),
        tuple(hidden),
    )


def outgoing(
    run: str,
    pieces: Sequence[Piece],
    *,
    names: Sequence[Name],
    plain_words: Collection[str],
    asked_by: int | None,
    today: date,
    birthday: tuple[int, int] | None,
) -> Filtered | NotSent:
    """Filter all pieces of one request; the one way to a `Filtered`.

    `names` and `plain_words` come from `memory.names` and `memory.plain_words`, `asked_by` is the person who asked for
    this run (None: nobody). `birthday` is (day, month) and allowed only when a birthday is thought through. A blocked
    piece stops the request; only the weekly run leaves that entry out and sends the rest. A wrong call raises, a
    fault inside the filter sends nothing.
    """
    if run not in RUNS:
        raise ValueError("unknown run")
    pieces, names = tuple(pieces), tuple(names)  # an iterator would be empty after the first look
    if not all(type(p) is Piece for p in pieces) or not all(type(n) is Name for n in names):
        raise TypeError("pieces and names needed")
    if not isinstance(today, date) or isinstance(today, datetime):
        raise TypeError("today must be a date")
    birthday_text = _birthday_text(run, birthday)
    try:
        return _outgoing(run, pieces, names, plain_words, asked_by, today, birthday_text)
    except Exception:
        return NotSent("error")


# ---- the way back -----------------------------------------------------------------------------------------------

_ANY_KIND: Final = "(?:" + "|".join(_KINDS) + ")"
_PLACEHOLDER: Final = re.compile(rf"(?<!\w)({_ANY_KIND}_[1-9][0-9]*)(s?)(?!\w)")
_ALMOST: Final = (
    # "Kind1" and "kind-1" are meant as a placeholder, but "ein Kind 7 Jahre" is German
    re.compile(rf"(?<![^\W_]){_ANY_KIND}[*\\-]{{0,3}}\d", re.IGNORECASE),
    # cut off: `outgoing` never sends such a word in capitals without a number, see `_items`
    re.compile(rf"(?<![^\W_]){_ANY_KIND}s?(?![^\W_])"),
)
# The whole word around a placeholder: marks in front, the placeholder, perhaps an ending or "-Fest", marks behind it.
# Only between two placeholders "/" or a dash may stand as well ("KIND_1/KIND_2"), and a plain word with "/" in front
# ("Eltern/KIND_1").
# Everything else in the same word ("x/KIND_1", "sms:(KIND_1)", "KIND_1?a") could make it part of an address.
_OPENING, _CLOSING = r"[(\[\"'„“”‚‘’»«*]{0,4}", r"[)\]\"'„“”‚‘’»«*]{0,4}"
_DASH: Final = "[-‐‑‒–—―−]"
_REPLY_WORD: Final = re.compile(
    rf"{_OPENING}(?:[^\W\d_]{{2,40}}/)?(?:{_PLACEHOLDER.pattern}(?:/|{_DASH}))*{_PLACEHOLDER.pattern}(?:['’]s)?"
    rf"(?:{_DASH}[^\W\d_]{{1,40}}){{0,3}}{_DASH}?{_CLOSING}[.,;:!?…]{{0,4}}{_CLOSING}"
)
_REPLY_LINK: Final = (
    # any domain form, in any script; not "3.Mai"
    re.compile(
        r"(?<=[^\s.])[.。](?=[^\W\d_]{2})(?!(?<=[0-9]\.)(?:"
        + "|".join(sorted(_MONTH_NUMBER, key=len, reverse=True))
        + r")(?!\w))",
        re.IGNORECASE,
    ),
    # any scheme: behind a colon only a space or a closing mark; not "Erzieher:innen"
    re.compile(r"[^\W\d_][0-9]{0,3}:(?!in(?:nen)?(?!\w)|\*{1,3}(?!\S))[^\s)\]\"'„“”‚‘’»«]"),
    re.compile(r"//|\\\\|(?<!\w)www(?!\w)", re.IGNORECASE),
    re.compile(r"(?<![0-9.])[0-9]{1,3}(?:\.[0-9]{1,3}){3}(?!\.?[0-9])"),
)
_REPLY_SPACES: Final = str.maketrans(dict.fromkeys("\u00a0\u202f\u2009\t", " "))  # typed in normal German texts


def _is_clean(text: str, back: Mapping[str, str]) -> bool:
    """True if a reply has only placeholders of this request, spelled exactly, no link and nothing invisible.

    The link is looked for in the text as it will be read: a placeholder stands there as a word, and one that means a
    link or an address as that link.
    """
    if any(m[1] not in back for m in _PLACEHOLDER.finditer(text)):
        return False
    if any(_PLACEHOLDER.search(word) and not _REPLY_WORD.fullmatch(word) for word in text.split()):
        return False
    if any(c != "\n" and not is_visible(c) for c in text) or _has_marker(text):
        return False
    rest = unicodedata.normalize("NFKC", _PLACEHOLDER.sub(" ", text))
    if "_" in rest or any(pattern.search(rest) for pattern in _ALMOST):
        return False
    read = _PLACEHOLDER.sub(lambda m: back[m[1]] if m[1].startswith(("LINK_", "EMAIL_")) else "Name", text)
    read = unicodedata.normalize("NFKC", read)
    return "@" not in read and not any(pattern.search(read) for pattern in _REPLY_LINK)


def restore(filtered: Filtered, reply: Sequence[tuple[str, int]]) -> tuple[str, ...] | None:
    """The texts of one reply, each with its longest allowed length, with the names back in place.

    One bad place makes the whole reply invalid: None. The length counts after the names are back.
    """
    if type(filtered) is not Filtered:
        raise TypeError("not a filtered value")
    back: Mapping[str, str] = filtered._back  # type: ignore[attr-defined]

    def original(match: re.Match[str]) -> str:
        name = back[match[1]]
        if not match[2]:
            return name
        return name + ("’" if name.casefold().endswith(("s", "ß", "x", "z")) else "s")

    done: list[str] = []
    for raw, limit in reply:
        text = raw.replace("\r\n", "\n").translate(_REPLY_SPACES)
        if not _is_clean(text, back):
            return None
        full = _PLACEHOLDER.sub(original, text)
        if len(full) > limit:
            return None
        done.append(full)
    return tuple(done)


def without_hidden(filtered: Filtered, words: Iterable[str]) -> frozenset[str]:
    """Those of the words that no placeholder of this request stands for, with any ending of a name."""
    values: Mapping[str, str] = filtered._back  # type: ignore[attr-defined]
    hidden = _word_stems(_normalize(" ".join(values.values())))
    return frozenset(word for word in words if hidden.isdisjoint(_word_stems(word)))


def own_words(filtered: Filtered, reply: str) -> frozenset[str]:
    """The words of a text in the raw reply, before `restore`, that Claude wrote itself and the filter would block.

    Not one that touches a placeholder ("KIND_1-Fest"), or that left only because a parent has confirmed it: that yes
    may be a private one. `without_hidden` takes away more, from the older marks as well.
    """
    found: dict[str, str] = {}
    not_own = {_fold(_normalize(word)) for word in filtered.plain_words}
    for chunk in _normalize(reply).split():
        words = {_fold(word): word for word in _LETTERS.findall(chunk)}
        if "_" in chunk:
            not_own |= words.keys()
        found |= words
    return frozenset(
        folded for folded, word in found.items() if folded not in not_own and not _allowed_word(word, False)
    )


# ---- a slip of the pen in a message (part W8-5) -----------------------------------------------------------------

_SHORTEST_MENDED: Final = 5  # letters: a shorter word is one letter away from too many others
_CALLS: Final = _TITLES | _KIN | _NEIGHBOURS
_BETWEEN_NAMES: Final = _NOBLE | _NOBLE_MORE  # "Herr von Karsten": what stands behind it is beside the title
_ONE_PLACEHOLDER: Final = re.compile(rf"(?<!\w){_ANY_KIND}_[1-9][0-9]*(?!\w)")
_SENT_WORD: Final = re.compile(rf"{_ONE_PLACEHOLDER.pattern}|[^\W_]+")
_MAY_TOUCH: Final = frozenset(" \n.,;:!?")


def mended(filtered: Filtered) -> Filtered:
    """A request of one message and a list, with one unknown word of the message read as the word of the list it was
    meant as: "Katzenfuter" as "Katzenfutter", "Streu" as "Katzenstreu". Only for the run that finds a stored thing.

    The filter has judged what was typed, and nothing it hid comes back here: the word that takes its place stands in
    the list already, readable, and exactly one there may fit. Never for a word that is on any list of names, has a
    listed name in it, stands beside a title, a name or a second unknown word, or is hidden in the list too. `as_typed`
    still gives what the parent has written.
    """
    if type(filtered) is not Filtered:
        raise TypeError("not a filtered value")
    readable = {word for text in filtered.texts[1:] for word in _LETTERS.findall(_ONE_PLACEHOLDER.sub(" ", text))}
    new: dict[str, str] = {}
    for placeholder, typed in _no_names(filtered, 0):
        stands = [found for text in filtered.texts for found in _ONE_PLACEHOLDER.findall(text) if found == placeholder]
        if len(stands) > 1:
            continue
        fits = {word for word in readable if _is_meant(typed.casefold(), word.casefold())}
        if len({word.casefold() for word in fits}) == 1:
            new[placeholder] = min(fits)  # with its capital, if the list has both
    return _with_words(filtered, new) if len(new) == 1 else filtered


def without_placeholders(text: str) -> str:
    return _ONE_PLACEHOLDER.sub(" ", text)


def no_names(filtered: Filtered, texts: Iterable[int], *, in_a_row: bool = False) -> tuple[str, ...]:
    """The hidden words of these texts, in small letters, that may be a slip of the pen: nothing says that one is a
    name, wherever in the request it stands. "donerstag" is none beside "Frau Donerstag" in an earlier message.
    `in_a_row`: also those beside another unknown word, which may be a first name and a surname."""
    back: Mapping[str, str] = filtered._back  # type: ignore[attr-defined]
    found = {n: [typed.casefold() for _, typed in _no_names(filtered, n, in_a_row)] for n in range(len(filtered.texts))}
    stands = Counter(back[one].casefold() for text in filtered.texts for one in _ONE_PLACEHOLDER.findall(text))
    free = Counter(word for some in found.values() for word in some)
    return tuple(dict.fromkeys(word for n in texts for word in found[n] if free[word] == stands[word]))


def unknown_in(filtered: Filtered, text: int) -> tuple[str, ...]:
    """The words of this text that Claude reads as UNBEKANNT_n, as typed."""
    back: Mapping[str, str] = filtered._back  # type: ignore[attr-defined]
    return tuple(back[one] for one in _ONE_PLACEHOLDER.findall(filtered.texts[text]) if one.startswith("UNBEKANNT_"))


def _no_names(filtered: Filtered, text: int, in_a_row: bool = False) -> Iterator[tuple[str, str]]:
    """Each unknown word of this text, with its placeholder. Not one that is on any list of names, has a listed name in
    it, or stands beside a title, a name or a second unknown word."""
    sent, back = filtered.texts[text], filtered._back  # type: ignore[attr-defined]
    index = _Index((*filtered.names, *(name for names in filtered.hidden for name in names)))
    words = list(_SENT_WORD.finditer(sent))
    for n, found in enumerate(words):
        placeholder = found.group()
        around = sent[max(found.start() - 1, 0) : found.start()] + sent[found.end() : found.end() + 1]
        if not placeholder.startswith("UNBEKANNT_") or not _MAY_TOUCH.issuperset(around):
            continue
        typed = back[placeholder]
        if not typed.isalpha() or _on_a_list(typed) or index.is_inside(typed):
            continue
        if not (_is_beside_a_name(reversed(words[:n]), in_a_row) or _is_beside_a_name(words[n + 1 :], in_a_row)):
            yield placeholder, typed


def _is_beside_a_name(words: Iterable[re.Match[str]], in_a_row: bool) -> bool:
    """Is the next word, but for "von" and the like, a title or a placeholder, whatever it stands for? `in_a_row`: what
    stands behind other unknown words counts, and they do not."""
    near = next(
        (
            one.group()
            for one in words
            if one.group() not in _BETWEEN_NAMES and not (in_a_row and one.group().startswith("UNBEKANNT_"))
        ),
        None,
    )
    return near is not None and (_ONE_PLACEHOLDER.fullmatch(near) is not None or _fold(near) in _CALLS)


def _is_meant(typed: str, word: str) -> bool:
    """One letter wrong, missing or too much, or the end of the word."""
    if len(typed) < _SHORTEST_MENDED or typed == word:
        return False
    if word.endswith(typed):
        return True
    short, long = sorted((typed, word), key=len)
    same = next((n for n, (a, b) in enumerate(zip(short, long, strict=False)) if a != b), len(short))
    if len(short) == len(long):
        return short[same + 1 :] == long[same + 1 :]
    return len(long) == len(short) + 1 and short[same:] == long[same + 1 :]


def _with_words(filtered: Filtered, new: Mapping[str, str]) -> Filtered:
    """The same request with these placeholders as words, and the others numbered without a gap, as the door wants."""
    back: Mapping[str, str] = filtered._back  # type: ignore[attr-defined]
    kept = {old: value for old, value in back.items() if old not in new}
    counted: Counter[str] = Counter()
    names: dict[str, str] = {}
    for old in kept:  # in the order they were given
        kind = old.rpartition("_")[0]
        counted[kind] += 1
        names[old] = f"{kind}_{counted[kind]}"
    texts: list[str] = []
    typed: list[tuple[str, tuple[_Spot, ...]]] = []
    for text, (source, spots) in zip(filtered.texts, filtered._typed, strict=True):  # type: ignore[attr-defined]
        out: list[str] = []
        moved: list[_Spot] = []
        end = at = 0  # `at`: how many visible characters stand before `end`
        for found in _ONE_PLACEHOLDER.finditer(text):
            before = text[end : found.start()]
            seen = at + sum(not c.isspace() for c in before)
            word = new.get(found.group()) or names[found.group()]
            out += [before, word]
            moved += [*spots[at:seen], *[spots[seen]] * len(word)]
            end, at = found.end(), seen + len(found.group())
        texts.append("".join(out) + text[end:])
        typed.append((source, (*moved, *spots[at:])))
    return Filtered(
        _SEAL,
        filtered.run,
        tuple(texts),
        filtered.kept,
        filtered.birthday,
        filtered.ages,
        filtered.unknown_words,
        {names[old]: value for old, value in kept.items()},
        tuple(typed),
        filtered.names,
        filtered.plain_words,
        filtered.own,
        filtered.hidden,
    )


def as_typed(filtered: Filtered, text: int, start: int, end: int) -> str | None:
    """The parent's own words behind `filtered.texts[text][start:end]`: "KIND_1 Laterne" is "Mia's Laterne" again.

    Only for "verstehen", where the text is the message itself; every other run gets the names of the list from
    `restore`. The caller finds the piece in the filtered text and never hands in the words of a reply.

    None if there is no such piece of the message: the piece is empty, or it cuts through something that the filter
    has written itself (a placeholder, "Kind" for a typed "KIND", "-geburtstag" behind a name). Then the sent text is
    all there is. An index that is no index of a text or a piece raises ValueError.
    """
    if type(filtered) is not Filtered:
        raise TypeError("not a filtered value")
    if filtered.run != "verstehen":
        raise ValueError("only a message comes back as typed")
    if any(type(n) is not int for n in (text, start, end)) or not 0 <= text < len(filtered.texts):
        raise ValueError("no such text")
    sent = filtered.texts[text]
    if not 0 <= start <= end <= len(sent):
        raise ValueError("no piece of this text")
    source, spots = filtered._typed[text]  # type: ignore[attr-defined]
    first = sum(not c.isspace() for c in sent[:start])
    last = first + sum(not c.isspace() for c in sent[start:end])
    if first == last or len(spots) != sum(not c.isspace() for c in sent):
        return None
    cut_left = first > 0 and spots[first - 1] == spots[first]
    cut_right = last < len(spots) and spots[last - 1] == spots[last]
    return None if cut_left or cut_right else source[spots[first][0] : spots[last - 1][1]]


# ---- the same names for the small model on this device (part W13-2f) --------------------------------------------

_ROLES: Final = {
    "KIND": "Kind",
    "ELTERNTEIL": "Elternteil",
    "TIER": "Haustier",
    "VERWANDTE": "jemand",
    "PERSON": "jemand",
}
_RELATIONS: Final = "oma opa omi opi uroma uropa tante onkel cousin cousine".split()
_RELATION_BEFORE: Final = re.compile(rf"(?<!\w)({'|'.join(_RELATIONS)})\s+\Z", re.IGNORECASE)


def _relation(name: Name) -> str | None:
    """ "Oma" of "Oma Hilde", if one of the names itself says so."""
    first = (words[0] for one in (name.name, *name.spitznamen) if (words := one.split()))
    return next((word.capitalize() for word in first if word.casefold() in _RELATIONS), None)


def with_roles(names: Sequence[Name]) -> Callable[[str], str]:
    """What turns the names of a text into what the list says of them: "Kind", "Elternteil", "Haustier", the relation
    that stands in the name, else "jemand". They are found as for `outgoing`. Everything else stays as typed: unknown
    names, places, and a surname that says nothing of who is meant. Not for anything that leaves this device."""
    from moss import words

    index = _Index(names)
    relations = {f"name {n}": _relation(name) for n, name in enumerate(names)}

    def turned(text: str) -> str:
        s = _normalize(text)
        try:
            items = _items(s, index, (), (), date(2000, 1, 1))  # the day counts for ages only
        except words.WordListError:  # then nothing goes to Claude either
            return text
        out, end = list[str](), 0
        for item in items:
            if (role := _ROLES.get(item.kind or "")) is None:
                continue
            start, typed = item.start, s[item.start : item.end]
            if role == "jemand":
                if (before := _RELATION_BEFORE.search(s, end, start)) is not None:  # "oma Hilde" for a listed "Hilde"
                    start, role = before.start(), before[1].capitalize()
                else:
                    role = relations.get(item.key) or role
            letters = "".join(map(_fold, _PART.findall(typed)))
            is_owner = letters not in index.forms and letters.removesuffix("s") in index.forms
            out += [s[end:start], role, "s" if is_owner or typed[-1] in "'’" else ""]
            end = item.end
        return "".join([*out, s[end:]]) if out else text

    return turned
