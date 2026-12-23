"""The filter as one plain function for the measuring script (part V1c), and a small command to look at it.

    echo "Mika hat am 3.4. Geburtstag" | uv run --locked python -I scripts/filter_case.py

The command reads one made-up text and prints what would leave for the family Muster below. Made-up texts only: it is a
look at the filter, not a way to send anything.
"""

import sys
from datetime import date
from typing import Any, Final

from moss.privacy import Name, NotSent, Piece, outgoing

MUSTER: Final[list[dict[str, Any]]] = [
    {"art": "Person", "name": "Mika Muster", "spitznamen": ["Miki"], "rolle": "Kind", "geburtsdatum": "2019-04-03"},
    {"art": "Person", "name": "Erika Muster", "spitznamen": [], "rolle": "Elternteil", "geburtsdatum": None},
    {"art": "Tier", "name": "Luna", "spitznamen": [], "rolle": "", "geburtsdatum": None},
    {"art": "Einrichtung", "name": "Kita Sonnenschein", "spitznamen": [], "rolle": "", "geburtsdatum": None},
    {"art": "Praxis", "name": "Praxis am Park", "spitznamen": [], "rolle": "", "geburtsdatum": None},
]


def _name(entry: dict[str, Any]) -> Name:
    born = entry["geburtsdatum"]
    return Name(
        entry["art"],
        entry["name"],
        tuple(entry["spitznamen"]),
        entry["rolle"] or "",
        None if born is None else date.fromisoformat(born),
    )


def filter_case(text: str, names: list[dict[str, Any]], today: str) -> str | None:
    """The outgoing text of one message, or None when nothing may be sent.

    A fault inside the filter raises: it must not count as a refusal in a measurement.
    """
    result = outgoing(
        "verstehen",
        [Piece(text=text, private=False, health=False, creator=0)],
        names=[_name(entry) for entry in names],
        plain_words=(),
        asked_by=0,
        today=date.fromisoformat(today),
        birthday=None,
    )
    if isinstance(result, NotSent):
        if result.reason == "error":
            raise RuntimeError("filter failed")
        return None
    return result.texts[0]


def main() -> int:
    try:
        shown = filter_case(sys.stdin.read(), MUSTER, date.today().isoformat())
    except RuntimeError:
        print("Der Filter ist nicht einsatzbereit. Es würde nichts gesendet.", file=sys.stderr)
        return 2
    print("Es würde nichts gesendet." if shown is None else shown)
    return 0


if __name__ == "__main__":
    sys.exit(main())
