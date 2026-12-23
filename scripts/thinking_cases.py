"""What would leave the house: the invented situations of `evals/thinking_cases.json` through the real filter.

    uv run --locked python -I scripts/thinking_cases.py [W1 P4 ...]

It sends nothing and costs nothing. For each situation it shows the texts as they would leave, the ages, the birthday
field, and what stays here: the texts the filter holds back and the words it hides because it does not know them.

What counts as known, which calendar entries belong together and which are planned already: `moss.thinking` decides.
Only the order of the texts is put together here, and no flag for private or health is set, because the invented
situations have neither. The real runs build the texts in `moss.thinking` from the memory.
"""

import json
import sys
from datetime import date
from pathlib import Path
from typing import Any, Final, Literal

from moss import thinking
from moss.privacy import Filtered, Name, NotSent, Piece, outgoing

ROOT: Final = Path(__file__).parent.parent
CASES: Final = ROOT / "evals" / "thinking_cases.json"
NOBODY: Final = 0  # no member has this number
MONTHS: Final = tuple("Januar Februar März April Mai Juni Juli August September Oktober November Dezember".split())
STANDS: Final[dict[str, tuple[str, thinking.Standing]]] = {
    "geplant": (thinking.PLANNED, "planned"),
    "vorgeschlagen": (thinking.PROPOSED, "proposed"),
    "erledigt": (thinking.DONE, "done"),
    "abgelehnt": (thinking.REJECTED, "rejected"),
}
ORIGINS: Final[dict[str, Literal["person", "text", "outlook"]]] = {
    "auftrag": "person",
    "kita": "text",
    "kalender": "outlook",
}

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


def day(text: str | None) -> date | None:
    return None if text is None else date.fromisoformat(text)


def events_of(case: Case) -> list[thinking.Event]:
    entries = [
        thinking.CalendarEntry(date.fromisoformat(e["tag"]), day(e["bis"]), e["titel"])
        for e in case.get("kalender", ())
    ]
    return thinking.merged(entries, date.fromisoformat(case["heute"]))


def subject_of(case: Case) -> thinking.Subject:
    text = case.get("text", "")
    return thinking.Subject(
        origin=ORIGINS[case["herkunft"]],
        day=day(case["zieltag"]),
        occasion=case.get("titel"),
        order=text if case["herkunft"] == "auftrag" else "",
        letter=text if case["herkunft"] == "kita" else "",
        note=case.get("notiz") or "",
    )


def subject_texts(case: Case) -> list[str]:
    subject = subject_of(case)
    label = {"person": thinking.ORDER, "text": thinking.LETTER}.get(subject.origin, "")
    if subject.occasion is not None and subject.day is not None:
        texts = [thinking.titled(thinking.SUBJECT, subject.occasion, subject.day)]
    elif case["geburtstag"] or subject.day is None:
        texts = [f"{thinking.SUBJECT}: {label}"]
    else:
        texts = [thinking.titled(thinking.SUBJECT, label, subject.day)]
    texts += [label + ":", case["text"]] if label else []
    texts += [thinking.LAST_YEAR + ":", subject.note] if subject.note else []
    return [*texts, thinking.known_sentence(subject)]


def texts_of(case: Case, names: tuple[Name, ...]) -> list[str]:
    think = case["lauf"] == "durchdenken"
    texts = subject_texts(case) if think else []
    roles = {"kind": "Kind", "elternteil": "Elternteil", "verwandte": "verwandt", "": "Tier"}
    texts += [f"{n.name}: {roles[n.rolle]}" for n in names if n.art in ("person", "tier")]
    if feet := case.get("fuesse"):
        measured = date.fromisoformat(feet["gemessen"])
        texts.append(
            f"Schuhe von {feet['wer']}: Größe {feet['groesse']}, Füße {feet['laenge_mm']} lang und "
            f"{feet['breite_mm']} breit, gemessen im {MONTHS[measured.month - 1]} {measured.year}"
        )
    texts += [text for line in case.get("umstaende", ()) for text in (thinking.CIRCUMSTANCE + ":", line)]
    known: dict[int, thinking.Known] = {}
    for number, plan in enumerate(case.get("vorhaben", ()), 1):
        target, last = date.fromisoformat(plan["tag"]), day(plan.get("bis"))
        label, standing = STANDS[plan["stand"]]
        known[number] = thinking.Known(plan["titel"], plan["anlass"], target, last, standing)
        texts.append(thinking.titled(label, plan["titel"], target, last))
        for step in plan["schritte"]:
            texts.append(f"{thinking.STEP}: {step['text']}, {'erledigt' if step['erledigt'] else 'offen'}")
        texts += [thinking.LAST_YEAR + ":", plan["notiz"]] if plan["notiz"] else []
    label = thinking.OTHER_EVENT if think else thinking.EVENT
    for event in events_of(case):
        if not thinking.is_stored_birthday(event, names) and not thinking.is_repeat(event, known):
            texts.append(thinking.event_text(label, event))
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
    lines = [f"{case['id']}, Lauf {case['lauf']}, heute {thinking.day_text(date.fromisoformat(case['heute']))}"]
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
