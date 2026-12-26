"""Helpers for the tests of the thinking runs (part V5). Family Muster is made up; the name list is written by hand in
the form the filter takes, and every answer of Claude in these tests is written by hand too: none was recorded."""

import importlib.util
from collections.abc import Sequence
from datetime import date
from pathlib import Path
from typing import Any

from moss import privacy
from moss.privacy import Filtered, Name, Piece

ROOT = Path(__file__).parent.parent
_spec = importlib.util.spec_from_file_location("thinking_cases", ROOT / "scripts" / "thinking_cases.py")
assert _spec is not None and _spec.loader is not None
cases = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cases)

TODAY = date(2026, 9, 14)  # a Monday
MIKA = Name("person", "Mika Muster", ("Miki",), "kind", date(2021, 11, 4))
ERIKA = Name("person", "Erika Muster", (), "elternteil", date(1988, 6, 20))
JONAS = Name("person", "Jonas Muster", ("Papa",), "elternteil", None)
ERNA = Name("person", "Oma Erna", (), "verwandte", date(1955, 2, 13))
LUNA = Name("tier", "Luna", (), "", None)
KITA = Name("einrichtung", "Kita Sonnenschein", (), "", None)
PRACTICE = Name("praxis", "Dr. Fuchs", (), "", None)
NAMES = (MIKA, ERIKA, JONAS, ERNA, LUNA, KITA, PRACTICE)


def send(*texts: str, run: str = "durchdenken", names: Sequence[Name] = NAMES, today: date = TODAY) -> Filtered:
    """What the filter lets out for these texts; fails when it would send nothing."""
    pieces = [Piece(text=t, private=False, health=False, creator=0) for t in texts]
    result = privacy.outgoing(run, pieces, names=names, plain_words=(), asked_by=None, today=today, birthday=None)
    assert isinstance(result, Filtered), result
    return result


def step(text: str = "Karten kaufen", tag: str = "2026-10-01", **more: Any) -> dict[str, Any]:
    return {"text": text, "tag": tag, "ersetzt": None, "geschenk_fuer": "kein Geschenk"} | more


def question(text: str = "Wer geht mit?", **more: Any) -> dict[str, Any]:
    return {"text": text, "geschenk_fuer": "kein Geschenk"} | more


def plan_answer(
    warum_jetzt: str = "Die Karten sind oft früh weg.", warum_fuer: str = "kein Geschenk", **more: Any
) -> Any:
    """An answer of "durchdenken", as the JSON reader gives it."""
    return {
        "titel": "Theater",
        "anlass": "Theater",
        "art": "anlass",
        "zieltag": "2026-10-10",
        "warum_jetzt": {"text": warum_jetzt, "geschenk_fuer": warum_fuer},
        "geschenk_fuer": "kein Geschenk",
        "geklaert": [],
        "schritte": [step()],
        "fragen": [question()],
    } | more


def idea(titel: str = "Winterschuhe", **more: Any) -> dict[str, Any]:
    return {
        "titel": titel,
        "anlass": titel,
        "art": "saison",
        "zieltag": "2026-10-10",
        "warum_jetzt": "Bald wird es kalt.",
        "geschenk_fuer": "kein Geschenk",
        "gleich_wie": None,
    } | more


def outlook_answer(
    *ideas: dict[str, Any], urteile: Sequence[dict[str, Any]] = (), zusammenhaenge: Sequence[dict[str, Any]] = ()
) -> dict[str, Any]:
    said = [{"vorlauf": "bald"} | one for one in urteile]
    return {"urteile": said, "zusammenhaenge": list(zusammenhaenge), "ideen": list(ideas)}
