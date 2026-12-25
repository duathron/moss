"""Rules of the family, told or offered (part W6-4).

- A rule is a circumstance with a mark (`memory.rules`). Told with "Regel: ...", it takes the way of "Merke dir: ...".
- moss offers one if the same step was done, or dropped, at each of the last three shared occasions of a kind. That is
  counted here, by the words, never by Claude. The offer stands in the weekly briefing and nowhere else.
- At most one offer in 30 days. After a yes never again. After a no or silence the same one comes back after six months
  at the earliest, and only if it has held: at least one new occasion since, and none without it.
"""

import re
import sqlite3
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Final

from moss import chat_facts, family, keep, last_time, memory, privacy
from moss.brain import Engine
from moss.briefing import Line, Part
from moss.cli_text import quote
from moss.keep import RuleOffer
from moss.last_time import Occasion, Past, words
from moss.memory import Fact

TIMES: Final = 3
BETWEEN: Final = timedelta(days=30)  # two offers, whatever they are about
MONTHS: Final = 6  # until the same one may come again
MOST_CHARS: Final = 199  # of a line in the week: a longer one would be cut, and with it the way to say yes
_TOLD: Final = re.compile(r"\s*(?:neue\s+)?regel\s*:(.*)", re.IGNORECASE | re.DOTALL)
_SMALL: Final = frozenset("von vom zu zum zur der die das des dem den für bei beim und s".split())


def claim(
    conn: sqlite3.Connection,
    member_id: int,
    text: str,
    now: int,
    engine: Engine | None,
    send_now: Callable[[str], object] | None,
) -> str | None:
    """The answer to a whole message this file knows by itself. None: not ours."""
    told = _TOLD.fullmatch(text)
    return None if told is None else chat_facts.tell_rule(conn, member_id, told[1].strip(), now)


# ---- the offer in the week ---------------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Pattern:
    """The same step at the same kind of occasion, always done or always dropped."""

    occasion: tuple[str, ...]
    step: tuple[str, ...]
    is_done: bool


@dataclass(frozen=True, repr=False)
class _Found:
    """`steps`: one of each of the three times. `occasion` and `step` as they stood there last."""

    steps: tuple[int, ...]
    occasion: str
    step: str
    is_done: bool

    def rule(self) -> str:
        """As it is stored: a stored text has no quotation marks."""
        return f"Bei {self.occasion} {'gehört immer dazu' if self.is_done else 'lassen wir weg'}: {self.step}"

    def line(self, number: int, is_first: bool) -> str:
        what = quote(self.step) + ("" if self.is_done else " gestrichen")
        head, ask = ("Dreimal", "Soll das") if is_first else ("Weiter jedes Mal", "Soll das jetzt")
        return (
            f"{head} gleich bei {quote(self.occasion)}: {what}. {ask} eure Regel sein? ja {number} oder nein {number}"
        )


def weekly(conn: sqlite3.Connection, member_id: int, today: date, now: int) -> Part | None:
    """The block of the weekly briefing. None: nothing to say.

    Both parents get the same offer, also if the second one gets it a day later or after a send that failed.
    """
    offers = keep.rule_offers(conn, now)
    people = _people(conn)
    had = memory.marks(conn, member_id, "shown")
    offer = next((one for one in offers if one.is_open and one.entry not in had), None)
    if offer is not None and offer.entry is not None:
        number, day = offer.entry, offer.day
        found = _offered(conn, offer, people)
    else:
        day, found = today, _new(conn, offers, people, today, now)
        number = 0 if found is None else keep.offer_rule(conn, found.steps, found.rule(), now)
    if found is None:
        return None
    pattern = _pattern(found.occasion, found.step, found.is_done, people)
    is_first = not any(one.day < day and pattern in _patterns(conn, one, people) for one in offers)

    def sent(shown: tuple[int, ...]) -> None:
        for one in shown:
            for kind in ("shown", "asked"):
                memory.set_marker(conn, f"{kind}-{member_id}-{one}", today.isoformat())

    return Part(None, (Line(found.line(number, is_first), number),), sent=sent)


def _people(conn: sqlite3.Connection) -> frozenset[str]:
    """Every word of a name of a person or an animal: "Geburtstag Mika" and "Geburtstag Ben" are the same occasion."""
    return frozenset(
        word
        for name in memory.names(conn)
        if name.kind in ("person", "animal")
        for form in (name.name, *name.nicknames)
        for word in words(form)
    )


def _kept(occasion: str, people: frozenset[str]) -> list[str]:
    """Its words without names, numbers and years."""
    return [
        word
        for word in re.findall(r"\w+", occasion)
        if not any(c.isdigit() for c in word)
        if people.isdisjoint((word.casefold(), word.casefold().removesuffix("s"))) and word.casefold() not in _SMALL
    ]


def _pattern(occasion: str, step: str, is_done: bool, people: frozenset[str]) -> _Pattern:
    return _Pattern(tuple(word.casefold() for word in _kept(occasion, people)), words(step), is_done)


def _shown(occasion: str, people: frozenset[str]) -> str:
    kept = _kept(occasion, people)
    return occasion if len(kept) == len(re.findall(r"\w+", occasion)) else " ".join(kept)


def _patterns(conn: sqlite3.Connection, offer: RuleOffer, people: frozenset[str]) -> set[_Pattern]:
    """What was offered then, read from those of its steps that are still there: the offer itself keeps no text."""
    found = [memory.find_step(conn, memory.SHARED, step) for step in offer.steps]
    return {_pattern(one[1].occasion, one[2].text, one[2].status == "done", people) for one in found if one is not None}


def _offered(conn: sqlite3.Connection, offer: RuleOffer, people: frozenset[str]) -> _Found | None:
    """An open offer once more, in the same words."""
    for one in reversed(last_time.occasions(conn)):
        for step in one.steps:
            if step.id in offer.steps:
                return _Found(offer.steps, _shown(one.plan.occasion, people), step.text, step.is_done)
    return None


def _new(
    conn: sqlite3.Connection, offers: Sequence[RuleOffer], people: frozenset[str], today: date, now: int
) -> _Found | None:
    """The first pattern of the newest occasion that may be offered today."""
    if any(today - one.day < BETWEEN for one in offers):
        return None
    kinds: dict[tuple[str, ...], list[Occasion]] = {}
    for one in last_time.occasions(conn):
        kinds.setdefault(tuple(word.casefold() for word in _kept(one.plan.occasion, people)), []).append(one)
    names = family.for_filter(conn, memory.SHARED)[0]
    before = [(one, _patterns(conn, one, people)) for one in offers]
    told = {
        words(entry.content.name)
        for status in ("active", "proposed")
        for entry in memory.entries(conn, memory.SHARED, "fact", status)
        if isinstance(entry.content, Fact) and entry.content.kind == "circumstance"
        if status == "active" or memory.is_open(entry, now)  # an old offer without an answer stays in the store
    }
    for kind, times in sorted(kinds.items(), key=lambda one: one[1][-1].finished_on, reverse=True):
        if not kind or len(times) < TIMES:
            continue
        last = [last_time.without_health(one, names) for one in times[-TIMES:]]
        if any(one is None for one in last):
            continue
        for step in last[-1].steps if last[-1] is not None else ():
            same = [_only(one, step) for one in last if one is not None]
            if not all(same):
                continue
            found = _Found(
                tuple(one.id for one in same if one is not None),
                _shown(times[-1].plan.occasion, people),
                step.text,
                step.is_done,
            )
            pattern = _Pattern(kind, words(step.text), step.is_done)
            if (
                _may_come(pattern, [one for one, patterns in before if pattern in patterns], times, step, today)
                and words(found.rule()) not in told
                and len(found.line(10**6, False)) <= MOST_CHARS
                and not privacy.is_health(found.rule(), names)
            ):
                return found
    return None


def _only(one: Occasion, step: Past) -> Past | None:
    """This step in another occasion, if it ended the same way there and never the other way."""
    same = [other for other in one.steps if words(other.text) == words(step.text)]
    return same[0] if same and all(other.is_done == step.is_done for other in same) else None


def _may_come(
    pattern: _Pattern, before: Sequence[RuleOffer], times: Sequence[Occasion], step: Past, today: date
) -> bool:
    """Never after a yes. Else half a year after the last offer of the same, if it has held since."""
    if not before:
        return True
    last = max(before, key=lambda one: one.day)
    if any(one.is_accepted for one in before) or today < _months_later(last.day, MONTHS):
        return False
    since = [one for one in times if one.finished_on >= last.day and not {s.id for s in one.steps} & set(last.steps)]
    return bool(since) and all(_only(one, step) for one in since)


def _months_later(day: date, months: int) -> date:
    """The same day of a later month, or the first one after it: 31 August and half a year is 1 March."""
    month = day.month - 1 + months
    try:
        return day.replace(year=day.year + month // 12, month=month % 12 + 1)
    except ValueError:
        return date(day.year + (month + 1) // 12, (month + 1) % 12 + 1, 1)
