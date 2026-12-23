"""The family for the filter: names and ordinary words from the memory, in the filter's own terms (part V4a).

Read it again for every message. A name a parent has just added must be replaced in the next one.
"""

import contextlib
import re
import sqlite3
from typing import Final

from moss import memory, privacy
from moss.visible import plain

_KINDS: Final = {
    "person": "person",
    "animal": "tier",
    "place": "ort",
    "institution": "einrichtung",
    "practice": "praxis",
}
_ROLES: Final = {"child": "kind", "parent": "elternteil", "relative": "verwandte", "other": "andere"}


def for_filter(conn: sqlite3.Connection) -> tuple[tuple[privacy.Name, ...], tuple[str, ...]]:
    """`names` and `plain_words` for `privacy.outgoing`, as they are now.

    A word a parent has called a name is in the list of names, so that it is replaced everywhere. If one parent says
    name and the other says word, it is a name.

    Whatever is wrong with the rows raises ValueError, and then nothing may be sent: a list without one name would let
    that name out. The error says nothing about the family.
    """
    with contextlib.suppress(Exception):
        return _read(conn)
    # outside the handler: an exception raised in it would keep the first one, and with it a name, in `__context__`
    raise ValueError("family list unusable")


def _read(conn: sqlite3.Connection) -> tuple[tuple[privacy.Name, ...], tuple[str, ...]]:
    if not memory.lists_intact(conn):
        raise ValueError("damaged")
    names = [_translated(name) for name in memory.names(conn)]
    called, ordinary = memory.called_names(conn), memory.plain_words(conn)
    if not all(map(plain, (*(s for n in names for s in (n.name, *n.spitznamen)), *called, *ordinary))):
        raise ValueError("empty name or word")
    called = tuple(word for word in called if _letters(word))  # an emoji has no letters: it would stand in every word
    names += _people(called, privacy._Index(names))
    index = privacy._Index(names)
    spellings = {*index.forms, *map(_letters, called)}
    return tuple(names), tuple(word for word in ordinary if not _carries_name(_letters(word), spellings, index))


def _letters(word: str) -> str:
    """The form in which the filter compares names, without a genitive: "Gößmann's" is "goessmann"."""
    return "".join(map(privacy._fold, privacy._PART.findall(_without_apostrophe(word))))


def _without_apostrophe(word: str) -> str:
    return privacy._POSSESSIVE.sub("", privacy._normalize(word))


def _people(called: tuple[str, ...], listed: privacy._Index) -> list[privacy.Name]:
    """One entry for each called name, with its forms: whoever confirmed "Starks" may write "Stark" tomorrow.

    Nothing for a name that is listed already: a second entry would blur who is meant ("KIND_1" as "PERSON_1").
    """
    people: dict[str, privacy.Name] = {}
    for word in sorted(called, key=lambda word: len(_letters(word))):
        letters = _letters(word)
        if listed.find_word(letters) is not None:
            continue
        base = letters.removesuffix("s") if len(letters) > 2 else letters
        key = next((form for form in (base, *privacy._without_diminutive(letters)) if form in people), base)
        # the filter finds the genitive and the small form of a name by itself
        people.setdefault(key, privacy.Name("person", _without_apostrophe(word), (base,), "andere", None))
    return list(people.values())


def _carries_name(letters: str, spellings: set[str], index: privacy._Index) -> bool:
    """True if a listed spelling stands anywhere in an ordinary word, also in its small form ("Röschenparty").

    The filter knows a name inside a word, but it asks for the ordinary words first. In doubt the word stays hidden.
    """
    if any(spelling in letters for spelling in spellings):
        return True
    ends = [m.end() for ending in privacy.DIMINUTIVES for m in re.finditer(ending, letters)]
    return any(index.find_word(letters[start:end]) for end in ends for start in range(end))


def _translated(name: memory.Name) -> privacy.Name:
    role = _ROLES[name.role or ""] if name.kind == "person" else ""
    return privacy.Name(_KINDS[name.kind], name.name, name.nicknames, role, name.born_on)
