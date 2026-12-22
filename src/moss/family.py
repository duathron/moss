"""The family for the filter: names and ordinary words from the memory, in the filter's own terms (part V4a).

Read it again for every message. A name a parent has just added must be replaced in the next one.
"""

import sqlite3
from typing import Final

from moss import memory, privacy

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

    An unknown kind or role raises, and then nothing may be sent: a list without that name would let the name out.
    """
    return tuple(_translated(name) for name in memory.names(conn)), memory.plain_words(conn)


def _translated(name: memory.Name) -> privacy.Name:
    try:
        role = _ROLES[name.role or ""] if name.kind == "person" else ""
        return privacy.Name(_KINDS[name.kind], name.name, name.nicknames, role, name.born_on)
    except KeyError:
        raise ValueError("unknown kind or role") from None
