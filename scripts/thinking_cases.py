"""What would leave the house: the ten invented situations of `evals/thinking_cases.json` through the real filter.

    uv run --locked python -I scripts/thinking_cases.py [W1 P4 ...]

It sends nothing and costs nothing. For each situation it shows the texts as they would leave, the ages, the birthday
field, and what stays here: the texts the filter holds back and the words it hides because it does not know them.

`pieces_of` puts the texts together for this display only, and sets no flag for private or health, because the invented
situations have neither. The real runs build them in `moss.thinking` from the memory.
"""

import json
import sys
from datetime import date
from pathlib import Path
from typing import Any, Final

from moss import thinking
from moss.privacy import Filtered, Name, NotSent, Piece, outgoing

CASES: Final = Path(__file__).parent.parent / "evals" / "thinking_cases.json"
NOBODY: Final = 0  # no member has this number
WEEKDAYS: Final = ("Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag")
MONTHS: Final = tuple("Januar Februar März April Mai Juni Juli August September Oktober November Dezember".split())
STANDS: Final = {
    "geplant": thinking.PLANNED,
    "vorgeschlagen": thinking.PROPOSED,
    "erledigt": thinking.DONE,
    "abgelehnt": thinking.REJECTED,
}
SOURCES: Final = {"auftrag": thinking.ORDER, "kita": thinking.LETTER}

Case = dict[str, Any]


def load() -> tuple[tuple[Name, ...], list[Case]]:
    data = json.loads(CASES.read_text(encoding="utf-8"))
    names = tuple(
        Name(
            n["art"],
            n["name"],
            tuple(n["spitznamen"]),
            n["rolle"],
            None if n["geboren"] is None else date.fromisoformat(n["geboren"]),
        )
        for n in data["namen"]
    )
    return names, data["lagen"]


def day_text(day: str, last: str | None = None) -> str:
    first = date.fromisoformat(day)
    text = f"{WEEKDAYS[first.weekday()]}, {first:%d.%m.%Y}"
    return text if last is None else f"{text} bis {day_text(last)}"


def titled(label: str, title: str, day: str, last: str | None = None) -> str:
    """Title and day in one text. Of a birthday the day is not told, only `Filtered.birthday` may carry it."""
    return f"{label}: {title}, {thinking.NO_DAY if 'geburtstag' in title.casefold() else day_text(day, last)}"


def texts_of(case: Case, names: tuple[Name, ...]) -> list[str]:
    texts = []
    if case["lauf"] == "durchdenken":
        source = SOURCES[case["herkunft"]]
        day = "" if case["geburtstag"] else ", " + day_text(case["zieltag"])
        texts += [f"{thinking.SUBJECT}: {source}{day}", source + ":", case["text"]]
        texts += [thinking.LAST_YEAR + ":", case["notiz"]] if case.get("notiz") else []
        little = case["herkunft"] == "auftrag" and not case.get("notiz") and len(case["text"].split()) < 15
        texts.append(thinking.LITTLE_KNOWN if little else thinking.MORE_KNOWN)
    roles = {"kind": "Kind", "elternteil": "Elternteil", "verwandte": "verwandt", "": "Tier"}
    texts += [f"{n.name}: {roles[n.rolle]}" for n in names if n.art in ("person", "tier")]
    if feet := case.get("fuesse"):
        measured = date.fromisoformat(feet["gemessen"])
        texts.append(
            f"Schuhe von {feet['wer']}: Größe {feet['groesse']}, Füße {feet['laenge_mm']} lang und "
            f"{feet['breite_mm']} breit, gemessen im {MONTHS[measured.month - 1]} {measured.year}"
        )
    texts += [text for line in case.get("umstaende", ()) for text in (thinking.CIRCUMSTANCE + ":", line)]
    for plan in case.get("vorhaben", ()):
        texts.append(titled(STANDS[plan["stand"]], plan["titel"], plan["tag"], plan.get("bis")))
        for step in plan["schritte"]:
            texts.append(f"{thinking.STEP}: {step['text']}, {'erledigt' if step['erledigt'] else 'offen'}")
        texts += [thinking.LAST_YEAR + ":", plan["notiz"]] if plan["notiz"] else []
    texts += [titled(thinking.EVENT, e["titel"], e["tag"], e["bis"]) for e in case.get("kalender", ())]
    return texts


def pieces_of(case: Case, names: tuple[Name, ...]) -> list[Piece]:
    return [Piece(text=t, private=False, health=False, creator=NOBODY) for t in texts_of(case, names)]


def filtered(case: Case, names: tuple[Name, ...]) -> Filtered | NotSent:
    target = date.fromisoformat(case["zieltag"]) if case.get("geburtstag") else None
    return outgoing(
        case["lauf"],
        pieces_of(case, names),
        names=names,
        plain_words=(),
        asked_by=None,
        today=date.fromisoformat(case["heute"]),
        birthday=None if target is None else (target.day, target.month),
    )


def show(case: Case, names: tuple[Name, ...]) -> list[str]:
    lines = [f"{case['id']}, Lauf {case['lauf']}, heute {day_text(case['heute'])}"]
    result = filtered(case, names)
    if isinstance(result, NotSent):
        return [*lines, f"  Es ginge nichts hinaus: {result.reason}"]
    lines += [f"  {number}  {text}" for number, text in enumerate(result.texts, 1)]
    lines += [f"  Alter: {', '.join(f'{who} {years}' for who, years in result.ages)}"] if result.ages else []
    lines += [f"  Geburtstag: {result.birthday}"] if result.birthday else []
    pieces = pieces_of(case, names)
    away = [piece.text for position, piece in enumerate(pieces) if position not in result.kept]
    lines += [f"  Weggelassen: {text}" for text in away]
    words = dict.fromkeys(word for _, word in result.unknown_words)
    return [*lines, f"  Versteckt, weil unbekannt: {', '.join(words) or 'nichts'}"]


def main(arguments: list[str]) -> int:
    names, cases = load()
    if set(arguments) - {case["id"] for case in cases}:
        print(f"Unbekannte Lage. Es gibt: {', '.join(case['id'] for case in cases)}", file=sys.stderr)
        return 2
    for case in cases:
        if not arguments or case["id"] in arguments:
            print("\n".join(show(case, names)) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
