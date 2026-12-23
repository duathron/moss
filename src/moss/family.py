"""The family for the filter: names and ordinary words from the memory, in the filter's own terms (part V4a).

Read it again for every message. A name a parent has just added must be replaced in the next one.
"""

import contextlib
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
    listed, added = privacy._Index(names), dict[str, privacy.Name]()
    for word in called:
        letters = "".join(map(privacy._fold, privacy._PART.findall(privacy._normalize(word))))
        # a second entry for a listed name would blur who is meant: "KIND_1" would become "PERSON_1"
        if listed.find_word(letters) is None:
            added.setdefault(letters, privacy.Name("person", word, (), "andere", None))
    names += added.values()
    taken = {_form(s) for s in (*(s for n in names for s in (n.name, *n.spitznamen)), *called)}
    return tuple(names), tuple(word for word in ordinary if _form(word) not in taken)


def _form(word: str) -> str:
    """The form in which the filter compares an ordinary word: "Gößmann" is "Goessmann"."""
    return privacy._fold(privacy._normalize(word))


def _translated(name: memory.Name) -> privacy.Name:
    role = _ROLES[name.role or ""] if name.kind == "person" else ""
    return privacy.Name(_KINDS[name.kind], name.name, name.nicknames, role, name.born_on)
