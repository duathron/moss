"""The family for the filter: names and ordinary words from the memory, in the filter's own terms (part V4a).

Read it again for every message. A name a parent has just added must be replaced in the next one.
"""

import re
import sqlite3
from collections.abc import Sequence
from datetime import date
from typing import Final

from moss import auth, memory, privacy, store
from moss.visible import plain

_KINDS: Final = {
    "person": "person",
    "animal": "tier",
    "place": "ort",
    "institution": "einrichtung",
    "practice": "praxis",
}
_ROLES: Final = {"child": "kind", "parent": "elternteil", "relative": "verwandte", "other": "andere"}
_GENITIVE: Final = re.compile(r"['’]s?\Z", re.IGNORECASE)
# No real word has more small forms ("Kätzchenkörbchen") or is longer with one. Each one costs a look per letter.
_MOST_SMALL_FORMS: Final = 2
_LONGEST_WITH_SMALL_FORM: Final = 40


class OneParent(tuple[privacy.Name, ...]):
    """The names of a family in which there is no other parent, as a parent has said: an unknown word is none."""


class Damaged(ValueError):
    """The rows themselves are wrong: somebody has to repair them. It says nothing about the family."""


def for_filter(
    conn: sqlite3.Connection, viewer: memory.Viewer, cleared: Sequence[str] = ()
) -> tuple[tuple[privacy.Name, ...], tuple[str, ...]]:
    """`names` and `plain_words` for `privacy.outgoing`, as they are now, for a text written by `viewer`.

    `memory.SHARED` for a text of both parents. A private yes to an ordinary word counts for its creator only: it must
    not send a word of the other parent out in the clear. A word a parent has called a name, in private too, is in the
    list of names for everybody, so that it is replaced everywhere. If one parent says name and the other says word, it
    is a name.

    `cleared`: words with a private yes of the parent whose order this one run is about. They count for it like the
    others, and like them never against a name.

    Whatever goes wrong raises ValueError, and then nothing may be sent: a list without one name would let that name
    out. The error says nothing about the family. `Damaged` comes again with every message until the rows are right. Any
    other one may pass by itself (a locked database), or, if the filter does not hide a called name, stays until the
    parent takes that answer back.
    """
    try:
        return _read(conn, viewer, cleared)
    except Damaged:
        damaged = True
    except Exception:
        damaged = False
    # outside the handler: an exception raised in it would keep the first one, and with it a name, in `__context__`
    raise (Damaged if damaged else ValueError)("family list unusable")


def names(conn: sqlite3.Connection) -> tuple[privacy.Name, ...]:
    """The list of names of `for_filter`: it is the same for both parents."""
    return for_filter(conn, memory.SHARED)[0]


def _read(
    conn: sqlite3.Connection, viewer: memory.Viewer, cleared: Sequence[str]
) -> tuple[tuple[privacy.Name, ...], tuple[str, ...]]:
    if not memory.lists_intact(conn):
        raise Damaged
    try:
        listed = [translated(name) for name in memory.names(conn)]
        called, ordinary = memory.called_names(conn), (*memory.plain_words(conn, viewer), *cleared)
        readable = all(map(plain, (*(s for n in listed for s in (n.name, *n.spitznamen)), *called, *ordinary)))
    except sqlite3.Error as error:
        if not str(error).startswith("Could not decode"):  # the one error of the database that comes from a row
            raise
        readable = False
    except Exception:  # a kind, role, date or label nobody can read
        readable = False
    if not readable:
        raise Damaged
    listed += _people(called, listed)
    return (OneParent if _is_alone(conn) else tuple)(listed), _still_ordinary(ordinary, called, listed)


def _is_alone(conn: sqlite3.Connection) -> bool:
    """Has the one parent who writes to moss said that there is no other one? A second one who writes counts more."""
    said_none = any(state.topic == "partner" and state.closed == "none" for state in store.topic_states(conn))
    return said_none and sum(auth.parents(conn).values()) < 2


def can_be_ordinary(conn: sqlite3.Connection, member_id: int, words: Sequence[str]) -> tuple[str, ...]:
    """Those of these words that a yes of this parent can make ordinary. A question about any other changes nothing.

    A name only the other parent has called one does not count: without the question this parent could tell.
    """
    if not words:
        return ()
    called, names = _known_to(conn, member_id)
    return _still_ordinary(words, called, names)


def nameless(words: Sequence[str], names: Sequence[privacy.Name]) -> frozenset[str]:
    """Those of the words Claude wrote itself that have nobody from the list in them, by the rule for confirmed ones."""
    return frozenset(_still_ordinary(words, (), names)) if words else frozenset()


def hidden_names(conn: sqlite3.Connection) -> frozenset[object]:
    """All that the filter hides now. If one of them is gone later, a text kept since then may say too much."""
    return frozenset((*memory.names(conn), *memory.called_names(conn)))


def askable(conn: sqlite3.Connection, member_id: int, title: str) -> tuple[str, ...]:
    """The unknown words of a title about which this parent can be asked before it goes to Claude, as typed.

    None at all if a listed name stands inside an unknown word: such a title keeps its placeholder. None either that
    would stay hidden after a yes. A name only the other parent has called one is not looked at here, as in
    `can_be_ordinary`: without its question this parent could tell.
    """
    _, ordinary = for_filter(conn, member_id)
    called, names = _known_to(conn, member_id)
    words = _unknown(title, names, ordinary)
    if not words or _still_ordinary(words, called, names) != words:
        return ()
    hidden = _unknown(title, names, (*ordinary, *words))
    return tuple(word for word in words if word not in hidden)


def _unknown(title: str, names: Sequence[privacy.Name], ordinary: Sequence[str]) -> tuple[str, ...]:
    """The words of the title that the filter does not know. Only these come back, nothing is sent."""
    sent = privacy.outgoing(
        "durchdenken",
        [privacy.Piece(text=title, private=False, health=False, creator=0)],
        names=names,
        plain_words=ordinary,
        asked_by=None,
        today=date(2000, 1, 1),  # counts for ages and dates only
        birthday=None,
    )
    return () if isinstance(sent, privacy.NotSent) else tuple(dict.fromkeys(word for _, word in sent.unknown_words))


def _known_to(conn: sqlite3.Connection, member_id: int) -> tuple[list[str], list[privacy.Name]]:
    """The words called names that this parent knows of, and all names with them."""
    names = [translated(name) for name in memory.names(conn)]
    called = [memory.label(entry.content) for entry in memory.entries(conn, member_id, "word", "rejected")]
    return called, [*names, *_people(called, names)]


def _people(called: Sequence[str], names: Sequence[privacy.Name]) -> list[privacy.Name]:
    """One entry for each called name. Two are one person only if one is the other in the genitive.

    Whoever confirmed "Starks" may write "Stark" tomorrow, so the word without its s belongs to the entry. Nothing for a
    spelling that is listed already: a second entry would blur who is meant. Beside a listed "Jona" the called name
    "Jonas" is somebody else, and "Jona" stays the listed one.
    """
    listed = privacy._Index(names)
    people: dict[str, privacy.Name] = {}
    for word in sorted(
        (_GENITIVE.sub("", privacy._normalize(word)) for word in called), key=lambda word: len(_letters(word))
    ):
        letters = _letters(word)
        base = letters.removesuffix("s") if len(letters) > 2 else letters  # "As" is not every word with an a in it
        if letters in listed.forms or base in people:
            continue
        forms = (base,) if listed.find_word(base) is None else ()
        people[letters] = privacy.Name("person", word, forms, "andere", None)
    return list(people.values())


def _still_ordinary(ordinary: Sequence[str], called: Sequence[str], names: Sequence[privacy.Name]) -> tuple[str, ...]:
    """The confirmed words in which the filter, asked without them, finds nobody from the list.

    It knows a name inside a word, but it looks at the ordinary words first. So each word goes through it alone, and
    counts only if it comes back as it is or as the unknown word the parent was asked about. The second look does not
    depend on the first: a listed spelling anywhere in the word keeps it hidden ("Lieblingsquimbel").

    A small form has other letters than the name, so every part that ends as one is asked about too: for
    "Lieblingsröschenfest" all from "Lieblingsröschen" to "chen". The word counts only if all its parts do. A word with
    too many of them never counts.
    """
    ordinary = [word for word in ordinary if not _is_too_much(privacy._normalize(word))]
    words = [privacy._normalize(word) for word in (*called, *ordinary)]
    parts = [*enumerate(words)]
    parts += [
        (n, part)
        for n in range(len(called), len(words))
        for part in _small_forms(words[n])
        if not privacy._is_misspelt(part)
    ]
    result = privacy.outgoing(
        privacy.MANY_ENTRIES,  # the run in which one blocked word does not stop the others
        [privacy.Piece(text=part, private=False, health=False, creator=0) for _, part in parts],
        names=names,
        plain_words=(),
        asked_by=None,
        today=date(2000, 1, 1),  # counts for ages and dates only
        birthday=None,
    )
    if isinstance(result, privacy.NotSent):
        if result.reason == "error":
            raise ValueError("filter failed")
        return ()  # no word at all, or none with a letter that may leave
    same = {n for n, text in zip(result.kept, result.texts, strict=True) if text == parts[n][1]}
    if any(n in same and words[n].isalpha() for n in range(len(called))):
        raise ValueError("a called name is not hidden")
    passed = same | {n for n, word in result.unknown_words if word == parts[n][1]}
    hidden = {number for n, (number, _) in enumerate(parts) if n not in passed}
    index = privacy._Index(names)
    return tuple(word for n, word in enumerate(ordinary, len(called)) if n not in hidden and not index.is_inside(word))


def _is_too_much(word: str) -> bool:
    ends = _small_ends(word)
    return len(ends) > _MOST_SMALL_FORMS or (len(ends) > 0 and len(word) > _LONGEST_WITH_SMALL_FORM)


def _small_ends(word: str) -> list[int]:
    return [m.end() for ending in privacy.DIMINUTIVES for m in re.finditer(ending, word, re.IGNORECASE)]


def _small_forms(word: str) -> list[str]:
    """Every part of a word that ends as a small form does."""
    return [word[start:end] for end in _small_ends(word) for start in range(end)]


def _letters(word: str) -> str:
    """The form in which the filter compares names: "Gößmann" is "goessmann"."""
    return "".join(filter(str.isalnum, privacy._fold(privacy._normalize(word))))


def translated(name: memory.Name) -> privacy.Name:
    role = _ROLES[name.role or ""] if name.kind == "person" else ""
    return privacy.Name(_KINDS[name.kind], name.name, name.nicknames, role, name.born_on)
