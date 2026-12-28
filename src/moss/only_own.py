"""What only one parent may read, and whether a text touches it.

One rule for the protocol, which leaves such a message out, and for the offer to keep a sentence for both parents, which
is not made then. In doubt it touches: nobody is told why something was left out or not asked.
"""

import re
import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Final, get_args

from moss import chat_plans, confirm, keep, leakcheck, memory, store
from moss.memory import Plan, Word

_NO_TOPIC: Final = frozenset(
    map(
        chat_plans._stem,
        chat_plans._set(
            """uhr termin tag woche monat jahr januar februar maerz april mai juni juli august september oktober
            november dezember anrufen"""
        ),
    )
)
_NEVER_A_TOPIC: Final = frozenset(map(chat_plans._stem, chat_plans._set("beim sag bleibt")))
_CLOCK: Final = re.compile(r"\b\d+ uhr\b")  # in `_words`. That is not the clock in "die Uhr abholen"
_BESIDE: Final = timedelta(days=400)  # so far a parent asks for appointments


@dataclass(frozen=True, repr=False)
class Private:
    """What only this parent may read. `reminders`: the saved ones among it that were called private. `offered`: such a
    one that waits for its yes, and what the other parent will read only after a yes. `gathered`: thoughts moss has
    offered to keep and that wait for a yes. `people`: the words in the names of the family. They are replaced, so a
    name in common tells nothing."""

    kept: frozenset[str]
    reminders: frozenset[str]
    offered: frozenset[str]
    gathered: frozenset[str]
    hidden: frozenset[str]  # words that only the other parent has called a name: a placeholder would tell
    people: frozenset[str]


def of(conn: sqlite3.Connection, member_id: int, today: date, *, with_what_both_would_see: bool = True) -> Private:
    """`with_what_both_would_see`: also a proposal that only waits, or waited, for a yes that shows it to both."""
    kept: set[str] = set()
    alone: set[int] = set()
    steps: set[int] = set()  # of the plans in `alone`
    words: list[Word] = []
    said = keep.answers(conn, member_id)
    kept |= {one.text for answers in said.values() for one in answers if one.is_own}
    for kind in get_args(memory.Kind):
        for status in get_args(memory.Status):
            for entry in memory.entries(conn, member_id, kind, status):
                content = entry.content
                if isinstance(content, Word):
                    words.append(content)
                elif not with_what_both_would_see and chat_plans._goes_to_both(conn, member_id, entry):
                    continue
                elif entry.private or entry.health:
                    alone.add(entry.id)
                    kept.add(memory.label(content))
                    if isinstance(content, Plan):
                        kept |= {content.occasion, content.note or "", *content.questions}
                        kept |= {step.text for step in content.steps}
                        steps |= {step.id for step in content.steps}
                        kept |= {text for one in said.get(entry.id, ()) for text in (one.question or "", one.text)}
    kept |= {word.word for word in words if word.source_entry in alone}
    kept |= {wait.reason or "" for number, wait in keep.waits(conn, member_id).items() if number in steps}
    noted = {number: notes for number, notes in memory.notes(conn, member_id).items() if number in alone}
    kept |= {note.text for notes in noted.values() for note in notes}
    waiting = confirm._open(conn, member_id)[0]
    offered = {waiting[0]} if waiting is not None and waiting[4] else set[str]()
    offered |= {*confirm.thoughts_asked_about(conn, member_id, for_both=True)}
    reminders = memory.private_reminders(conn, member_id)
    kept |= reminders | offered
    kept |= {*keep.what_was_missing(conn, member_id)}
    kept |= {one.text for one in keep.thoughts(conn, member_id) if one.is_own and not one.is_shared}
    days = (today - _BESIDE).isoformat(), (today + _BESIDE).isoformat()
    shared = {*store.shared_appointments(conn, *days)}
    kept |= {title for *_, title in {*store.appointments(conn, member_id, *days)} - shared}
    # said to be moved or off: that stays for some days after the calendar shows the appointment no more
    own = {one.id for one in store.calendars(conn) if one.member_id == member_id}
    both_read = {title for *_, title in shared}
    kept |= {one.title for one in keep.said_dates(conn, member_id) if one.calendar_id in own} - both_read
    called = {leakcheck.fold(word) for word in memory.called_names(conn)}
    return Private(
        frozenset(kept) - {"", store.NO_TITLE},
        frozenset(reminders),
        frozenset(offered),
        frozenset(confirm.thoughts_asked_about(conn, member_id)),
        frozenset(called - {leakcheck.fold(word.word) for word in words}),
        frozenset(
            word
            for name in memory.names(conn)
            for one in (name.name, *name.nicknames)
            for key in chat_plans._words(one)
            for word in (key, f"{key}s")
        ),
    )


class Topics:
    """Things of which a text may tell nothing. One word in common is enough: when in doubt it is left out. Words are
    alike as in `chat_plans._alike`, but looked up: every message goes through all entries. A thing that has only words
    of `_NO_TOPIC` ("die Uhr abholen") is looked for by these."""

    def __init__(self, things: Iterable[str], people: frozenset[str]) -> None:
        self._people = people
        self._whole = {words for words in map(self._words, things) if words}
        self._stems = {stem for words in self._whole for stem in self._stems_of(words)}
        self._bare = {stem for words in self._whole if not self._stems_of(words) for stem in self._bare_of(words)}
        self._parts = {part for stem in self._stems for part in self._ends(stem)}

    def _words(self, text: str) -> str:
        return " ".join(word for word in chat_plans._words(text) if word not in self._people)

    @staticmethod
    def _bare_of(words: str) -> list[str]:
        found = chat_plans._stems(_CLOCK.sub(" ", words))
        return [one for one in found if len(one) > 2 and one not in chat_plans._COMMON and one not in _NEVER_A_TOPIC]

    @classmethod
    def _stems_of(cls, words: str) -> list[str]:
        return [stem for stem in cls._bare_of(words) if stem not in _NO_TOPIC]

    @staticmethod
    def _ends(stem: str) -> set[str]:
        return {part for n in range(4, len(stem)) for part in (stem[:n], stem[-n:])}

    def are_in(self, text: str) -> bool:
        said = self._words(text)
        if any(words in said and re.search(rf"\b{re.escape(words)}\b", said) for words in self._whole):
            return True
        bare = self._bare_of(said)
        if any(chat_plans._alike(stem, one) for stem in bare for one in self._bare):
            return True
        return any(
            stem in self._stems or stem in self._parts or not self._stems.isdisjoint(self._ends(stem))
            for stem in bare
            if stem not in _NO_TOPIC
        )

    def are_all_in(self, text: str) -> bool:
        """Is the text about every one of these things, not only about one word of them?"""
        said = self._bare_of(self._words(text))
        wanted = self._stems | self._bare
        return self.are_in(text) and all(any(chat_plans._alike(one, stem) for stem in said) for one in wanted)


def tells(text: str, things: Iterable[str], people: frozenset[str]) -> bool:
    return Topics(things, people).are_in(text)
