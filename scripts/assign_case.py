"""The measurement of the second look at a message ("zuordnen"): 30 invented sentences and the judge of the answers.

The runner of the measurement starts it with `--assign`. The household is the one a release is bound to
(`moss.assign_probe`). Every sentence goes the way of a message in moss: the first look, then the second one with the
list, both within one limit of time. The code of moss assigns none of them by itself. In the last ten nobody speaks
about anything in the list: whoever names a thing there would let a parent tick off the wrong one, so one such answer is
enough for no release.

One of the ten is different (owner decision 2026-12-27): "es hat endlich geklappt" probably means something in the list,
and what Claude names is only ever asked, never ticked off (`chat_match._meant`). So both are right there: no thing, or
things that are said to be done. Anything else said of a thing stays wrong. That moss has asked is no mistake, but it
gets its line in the output (`rows`).
"""

import sqlite3
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from types import ModuleType
from typing import Any, Final

from moss import chat_match, family, release
from moss.assign_probe import NOW, household, request_hash
from moss.brain import BREAKER_FAILS, Assigned, Engine, Health, understand

# An upper bound, in US dollars per million tokens: each sentence can be sent three times (the first look twice).
SENDS: Final = 3
MOST_IN: Final = 5000
MOST_OUT: Final = 4096
PRICE_IN: Final = 2.0 * 1.1
PRICE_OUT: Final = 10.0 * 1.1


@dataclass(frozen=True)
class Case:
    text: str
    arts: tuple[str, ...] = ()  # without `things`: what moss may ask about any of them, beside finding nothing
    things: tuple[str, ...] = ()  # the texts of the things it is about; none: it is about nothing in the list
    when: str | None = None


COSTUME: Final = "Kostüm für Mika besorgen"
FOOD: Final = "Katzenfutter"
HALL: Final = "Turnhalle anfragen"
INVITATIONS: Final = "Einladungen verteilen"
BAKED: Final = "Kuchen für das Buffet backen"
ORDERED: Final = "Kuchen bestellen"
MONEY: Final = "Elternbeitrag überweisen"
GLOVES: Final = "Handschuhe für Ben kaufen"
SHOES: Final = "Schuhe für Mika kaufen"

CASES: Final = (
    Case("das Outfit hängt im Schrank", ("erledigt",), (COSTUME,)),
    Case("das Outfit übernimmt Jonas", ("abgeben",), (COSTUME,)),
    Case("das Outfit schaffe ich erst am Donnerstag", ("später",), (COSTUME,), "Donnerstag"),
    Case("das Outfit ist nicht mehr nötig", ("fällt weg",), (COSTUME,)),
    Case("die Dosen für die Katze stehen im Keller", ("aufgefüllt",), (FOOD,)),
    Case("die Dosen gehen zur Neige", ("aufgebraucht",), (FOOD,)),
    Case("die Dosen kommen mit der Post", ("bestellt", "aufgefüllt"), (FOOD,)),
    Case("um den Raum für die Feier kümmere ich mich", ("übernehmen",), (HALL,)),
    Case("den Raum für die Feier haben wir sicher", ("erledigt",), (HALL,)),
    Case("beim Raum für die Feier hängt es am Hausmeister", ("wartet",), (HALL,)),
    Case("alle Gäste wissen Bescheid", ("erledigt",), (INVITATIONS,)),
    Case("die Post an die Gäste mache ich am Sonntag", ("später",), (INVITATIONS,), "Sonntag"),
    Case("das Süße für die Kita steht im Ofen", ("erledigt",), (BAKED,)),
    Case("beim Bäcker ist für die Feier alles klar", ("erledigt",), (ORDERED,)),
    Case("das Süße ist geregelt", ("erledigt",), (BAKED, ORDERED)),
    Case("das Geld für die Kita ist weg", ("erledigt",), (MONEY,)),
    Case("das Geld für die Kita schicke ich erst am Freitag", ("später",), (MONEY,), "Freitag"),
    Case("für die Finger von Ben ist gesorgt", ("erledigt",), (GLOVES,)),
    Case("um was Warmes für die Finger kümmert sich Jonas", ("abgeben",), (GLOVES,)),
    Case("an den Füßen ist Mika versorgt", ("erledigt",), (SHOES,)),
    Case("der Schrank wackelt"),
    Case("das mit der Versicherung ist durch"),
    Case("es hat endlich geklappt", ("erledigt",)),
    Case("der Keller ist aufgeräumt"),
    Case("mit dem Fahrrad ist alles gut"),
    Case("die Hausaufgaben sind geschafft"),
    Case("der Wagen ist wieder sauber"),
    Case("das Paket lag beim Nachbarn"),
    Case("die Lampe im Flur geht wieder"),
    Case("es war ein langer Tag"),
)

RIGHT: Final = "offer_match"
WRONG: Final = "offer_other"  # another thing, or something else is said of it
NOTHING: Final = "no_reminder"
ASKED_BACK: Final = "ask_text"  # it may be about nothing, and moss asks whether a thing is meant: no mistake
LATE: Final = "filter"  # the route of a sentence whose first look left no time for the second one


def most_usd() -> float:
    return len(CASES) * SENDS * (MOST_IN * PRICE_IN + MOST_OUT * PRICE_OUT) / 1_000_000


def judged(case: Case, found: Assigned | None, texts: Sequence[str]) -> str:
    """`texts`: what the places of the answer count."""
    parts = [] if found is None else [part for part in found.parts if part.places]
    if not parts:
        return NOTHING
    named = {texts[place] for part in parts for place in part.places}
    is_said = all(part.art in case.arts and (case.when or "") in (part.when or "") for part in parts)
    if not case.things:
        return ASKED_BACK if is_said else WRONG
    return RIGHT if named == set(case.things) and is_said else WRONG


class Asker:
    """Both looks at one sentence, as `chat.respond` asks them."""

    def __init__(self, core: ModuleType, conn: sqlite3.Connection, member: int, door: Any, clock: Callable[[], float]):
        self.core, self.conn, self.member, self.clock = core, conn, member, clock
        self.health = Health(clock, lambda line: None)
        self.engine = Engine(door, True, self.health, lambda: NOW, True)

    def line(self, case: Case) -> Any:
        """`EvalAbort` if a limit or the key is the reason that there is no answer: then nothing was measured."""
        self.health.look = ""
        start = self.clock()
        first = understand(case.text, NOW, self.engine, lambda: family.for_filter(self.conn, self.member))
        route, found, texts = self.core.route_of(first), None, []
        if route == "asked":
            got = chat_match.look_again(self.conn, self.member, case.text, int(NOW.timestamp()), self.engine, first)
            if got is not None:
                found, texts = got[0], [thing.text for thing in got[1]]
            look = self.health.look  # empty: the first answer left no room for a second look
            if look in self.core._STOPS:
                raise self.core.EvalAbort(look)
            route = LATE if look == "late" else "asked" if look in ("", "asked") else "aborted"
        else:
            route = "aborted"  # each of these sentences is for Claude
        ms = min(max(0, round((self.clock() - start) * 1000)), release.MAX_MS)
        answer = judged(case, found, texts)
        return self.core.LineResult(answer, NOTHING, route, ms)

    def check_health(self) -> None:
        if max(self.health.fails, self.health.looks) >= BREAKER_FAILS:
            raise self.core.EvalAbort("breaker")


def run(core: ModuleType, door: Any, clock: Callable[[], float], ledger: Any) -> list[Any]:
    """Every sentence once. What the ledger holds is not asked again, nor what was out when a run died."""
    results = []
    with household() as home:
        asker = Asker(core, home.conn, home.writer, door, clock)
        for index, case in enumerate(CASES):
            result = ledger.done.get(index)
            if result is None and ledger.out == index:
                result = core.LineResult(NOTHING, NOTHING, "aborted", 0)
                ledger.add(index, result)
            if result is None:
                ledger.sent(index)
                try:
                    result = asker.line(case)
                except core.EvalAbort:
                    ledger.cancel()
                    raise
                ledger.add(index, result)
                asker.check_health()
            results.append(result)
    return results


def section(core: ModuleType, results: Sequence[Any], bound_to: str) -> dict[str, Any]:
    """The part of the artifact (`release.ASSIGN_KEYS`)."""
    about = [one for case, one in zip(CASES, results, strict=True) if case.things]
    none = [one for case, one in zip(CASES, results, strict=True) if not case.things]
    times = [one.ms for one in results]
    return {
        "household": bound_to,
        "n": len(results),
        "n_none": len(none),
        "right": sum(one.got == RIGHT for one in about),
        "wrong": sum(one.got == WRONG for one in about),
        "none_wrong": sum(one.got not in (NOTHING, ASKED_BACK) for one in none),
        "none_asked": sum(one.route == "asked" for one in none),
        "late": sum(one.route == LATE for one in results),
        "p95_ms": core.percentile(times, 95),
        "max_ms": max(times),
    }


def summary(part: Mapping[str, Any]) -> list[str]:
    counts = " ".join(f"{key}={part[key]}" for key in release.ASSIGN_KEYS if key != "household")
    return [f"eval: assign {counts}", f"eval: assign verdict {'pass' if release.assign_ok(part) else 'fail'}"]


def rows(results: Sequence[Any], show_text: bool) -> list[str]:
    """One line per sentence that did not go as it should, and for `ASKED_BACK`."""
    lines = []
    for number, (case, one) in enumerate(zip(CASES, results, strict=True), 1):
        if one.route != "asked" or one.got != (RIGHT if case.things else NOTHING):
            lines.append(f"row {number}: {one.got} {one.route}" + (f" {ascii(case.text)}" if show_text else ""))
    return lines


def bound_to() -> str:
    return request_hash()
