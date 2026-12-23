"""The family for the filter: names and ordinary words from the memory, in the filter's own terms (part V4a).

Read it again for every message. A name a parent has just added must be replaced in the next one.
"""

import sqlite3

from moss import memory, privacy
from moss.visible import plain


class Damaged(ValueError):
    """The rows themselves are wrong: somebody has to repair them. It says nothing about the family."""


def for_filter(conn: sqlite3.Connection, viewer: memory.Viewer) -> tuple[tuple[privacy.Name, ...], tuple[str, ...]]:
    """`names` and `plain_words` for `privacy.outgoing`, as they are now, for a text written by `viewer`.

    `memory.SHARED` for a text of both parents. A private yes to an ordinary word counts for its creator only: it must
    not send a word of the other parent out in the clear. A word a parent has called a name, in private too, is in the
    list of names for everybody, so that it is replaced everywhere. If one parent says name and the other says word, it
    is a name.

    Whatever goes wrong raises ValueError, and then nothing may be sent: a list without one name would let that name
    out. The error says nothing about the family. `Damaged` comes again with every message until the rows are right. Any
    other one may pass by itself (a locked database), or, if the filter does not hide a called name, stays until the
    parent takes that answer back.
    """
    try:
        return _read(conn, viewer)
    except Damaged:
        damaged = True
    except Exception:
        damaged = False
    # outside the handler: an exception raised in it would keep the first one, and with it a name, in `__context__`
    raise (Damaged if damaged else ValueError)("family list unusable")


def _read(conn: sqlite3.Connection, viewer: memory.Viewer) -> tuple[tuple[privacy.Name, ...], tuple[str, ...]]:
    if not memory.lists_intact(conn):
        raise Damaged
    try:
        names = [memory.for_the_filter(name) for name in memory.names(conn)]
        called, ordinary = memory.called_names(conn), memory.plain_words(conn, viewer)
        readable = all(map(plain, (*(s for n in names for s in (n.name, *n.spitznamen)), *called, *ordinary)))
    except sqlite3.Error as error:
        if not str(error).startswith("Could not decode"):  # the one error of the database that comes from a row
            raise
        readable = False
    except Exception:  # a kind, role, date or label nobody can read
        readable = False
    if not readable:
        raise Damaged
    judged = privacy.judge(names, called, ordinary)
    if judged.is_open:
        raise ValueError("a called name is not hidden")
    return judged.names, tuple(w for w, verdict in zip(ordinary, judged.verdicts, strict=True) if verdict == "counts")
