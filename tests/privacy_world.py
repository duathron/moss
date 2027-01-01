"""A small vocabulary and a synthetic family for the filter tests (part V1b). All names are made up (family Muster)."""

import re
import sys
from collections.abc import Sequence
from datetime import date
from types import ModuleType
from typing import Any

import pytest

from moss import privacy, words
from moss.privacy import Filtered, Name, NotSent, Piece

TODAY = date(2026, 12, 22)
ME, OTHER = 1, 2

# German spelling: nouns with a capital, everything else small. `BLOCKED` plays the part of V1a's removal file.
WORDS = frozenset(
    """
    Uhr Kuchen Geburtstag Benzin Rosenkohl Koch Sommer Post Mai März April Kleid Fest Kita Blume Rose Park Sonnenschein
    Laterne Montag Dienstag Freitag Kind Kinder Eltern Garten Stunde Tag Tage Haus Straße Weg Platz Spielplatz Frau Herr
    Familie Tante Onkel Oma Opa Katze Futter Schule Brief Treffen Morgen Abend Zimmer Euro Tee Kino Bild Auto Essen Hof
    Nummer Anfang Marktplatz Bahnhofstraße Harz Schuhe Schrank Punkt Jahr Jahre Buch Ball Feier Datum Person Heft
    der die das den dem ein eine einen im in am an um und oder mit nur noch per till rosa kommt kommen hat zu bei von
    ist wird sind war geboren mein meine wir ich du er sie es nicht heute morgen halb eins bis ab auf für steht blüht
    braucht backen bringen bitte ruft kaufen ganz heiß lieb gern nach zum zur wohnt feiern feiert drei dritten vierten
    schöner schön singt spielt alt liegt neben neu lange davor dann ja nein uns bald fünf wo ihr rufe klein
    """.split()
)
BLOCKED = frozenset({"till", "laura", "meier", "tim"})
_ENDINGS = ("", "s", "es", "n", "en", "ens")


def is_known(word: str, sentence_start: bool) -> bool:
    """The rule of the plan (D6) over the small vocabulary: what V1a answers with the real one."""
    small = word.lower()
    for base in BLOCKED:
        if any(small == base + ending for ending in _ENDINGS):
            return base == "till" and word == "till"
    capital = small[:1].upper() + small[1:]
    if word == small or (sentence_start and word == capital):
        return small in WORDS or capital in WORDS
    return word in WORDS


SURNAMES = frozenset({"Koch", "Sommer", "Rose", "Freitag", "Klein"})  # ordinary words that are common surnames


def is_surname(word: str) -> bool:
    """In any case and with any ending, like V1a's."""
    small = word.lower()
    return any(small in (name.lower() + ending for ending in _ENDINGS) for name in SURNAMES)


def is_verb(word: str, known: Any) -> bool:
    small = word.lower()
    stem = small[:-2] if small.endswith("en") else small[:-1] if small.endswith(("ln", "rn")) else ""
    return len(stem) > 1 and any(known(stem + ending, False) is True for ending in ("t", "et"))


def install(monkeypatch: pytest.MonkeyPatch, known: object = is_known, surname: object = is_surname) -> None:
    """Put a `moss.words` in place whose functions are `known` and `surname` (the real ones come with V1a)."""
    module = ModuleType("moss.words")
    module.is_known = known  # type: ignore[attr-defined]
    module.is_surname = surname  # type: ignore[attr-defined]
    module.is_name_form = lambda word: False  # type: ignore[attr-defined]
    module.is_listed = lambda word: False  # type: ignore[attr-defined]
    module.is_in_supplement = lambda word: False  # type: ignore[attr-defined]
    module.is_spoken = lambda word: False  # type: ignore[attr-defined]
    module.is_verb = lambda word: is_verb(word, known)  # type: ignore[attr-defined]
    module.everyday_endings = lambda written: {}  # type: ignore[attr-defined]
    module._lines = words._lines  # type: ignore[attr-defined]  # the health lists are read once per process, also here
    monkeypatch.setitem(sys.modules, "moss.words", module)
    monkeypatch.setattr("moss.words", module, raising=False)


def person(name: str, rolle: str = "Kind", *nick: str, born: date | None = None) -> Name:
    return Name("Person", name, nick, rolle, born)


def thing(art: str, name: str, *nick: str) -> Name:
    return Name(art, name, nick, "", None)


MIKA = person("Mika", "Kind", "Miki", born=date(2019, 4, 3))
FAMILY: tuple[Name, ...] = (
    MIKA,
    person("Rose", "Kind"),
    person("Ben", "Kind"),
    person("Jürgen", "Elternteil"),
    person("Oma Erna", "Verwandte"),
    thing("Tier", "Luna"),
)


def piece(text: str, *, private: bool = False, health: bool = False, creator: int = ME) -> Piece:
    return Piece(text=text, private=private, health=health, creator=creator)


def send(
    *texts: str | Piece,
    names: Sequence[Name] = FAMILY,
    run: str = "verstehen",
    plain: Sequence[str] = (),
    asked_by: int | None = ME,
    today: date = TODAY,
    birthday: tuple[int, int] | None = None,
) -> Filtered | NotSent:
    pieces = [piece(t) if isinstance(t, str) else t for t in texts]
    return privacy.outgoing(
        run, pieces, names=names, plain_words=plain, asked_by=asked_by, today=today, birthday=birthday
    )


def out(text: str, **kwargs: object) -> str:
    """The one outgoing text of one message; fails when nothing would be sent."""
    result = send(text, **kwargs)  # type: ignore[arg-type]
    assert isinstance(result, Filtered), result
    return result.texts[0]


def reason(result: Filtered | NotSent) -> str:
    assert isinstance(result, NotSent), "would be sent"
    return result.reason


PLACEHOLDER = re.compile(r"[A-Z]+_[1-9][0-9]*")


def plain_part(text: str) -> str:
    """What is left of an outgoing text without its placeholders."""
    return PLACEHOLDER.sub(" ", text)


def visible(text: str, *secrets: str) -> list[str]:
    """The secrets that can be read in the text, compared word by word and without regard to case."""
    words = {w.lower() for w in re.findall(r"\w+", plain_part(text))}
    return [s for s in secrets if s.lower() in words]
