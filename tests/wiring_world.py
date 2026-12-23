"""Shared world of the 1d-2 wiring tests (task 4): the replay of the E1 scenarios through `chat.respond`.

The scenarios are synthetic (family Muster). `tests/data/e1_golden.json` holds the replies and the end state of each
scenario as the code answered them BEFORE the engine was wired in (made from the tree of task 3, `chat.py` untouched).
Scenario 24 is newer: since part V9 "Hallo" begins the questions about the family.
"""

import json
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path
from typing import Any

from confirm_world import M1, NOW_DT, World

from moss import chat
from moss.channel import Inbound
from moss.channels.cli import CLI_LOCAL

GOLDEN = Path(__file__).parent / "data" / "e1_golden.json"

SENTENCE = "Erinnere mich morgen um 15 Uhr an den Zahnarzt"

# (greeted, [(delay in seconds after the base time, text), ...]); the member is M1
SCENARIOS: list[tuple[bool, list[tuple[int, str]]]] = [
    (True, [(0, SENTENCE), (5, "ja")]),
    (True, [(0, SENTENCE), (5, "nein")]),
    (True, [(0, SENTENCE), (5, "Ja, bitte")]),
    (True, [(0, SENTENCE), (5, "ok")]),
    (True, [(0, SENTENCE), (5, "erledigt")]),
    (True, [(0, SENTENCE), (5, "später 5 Minuten")]),
    (True, [(0, SENTENCE), (5, "Pause")]),
    (True, [(0, SENTENCE), (5, "Weiter")]),
    (True, [(0, SENTENCE), (5, "Hilfe")]),
    (True, [(0, SENTENCE), (5, "Erinnere mich in 1 Minute an die Wäsche")]),
    (True, [(0, SENTENCE), (700, "ja")]),
    (True, [(0, "Pause"), (5, "Weiter"), (9, "Weiter")]),
    (True, [(0, "Pause"), (5, SENTENCE), (9, "ja")]),
    (True, [(0, "erledigt"), (1, "ok"), (2, "gemacht bitte"), (3, "Okay.")]),
    (True, [(0, "Kannst du mich morgen um 15 Uhr an den Zahnarzt erinnern?")]),
    (True, [(0, "Erinnere mich morgen um 15 Uhr")]),
    (True, [(0, "Erinnere mich an den Zahnarzt morgen um 15 Uhr")]),
    (True, [(0, "Erinnere mich an den Zahnarzt")]),
    (True, [(0, "Hilfe"), (1, "hilfe"), (2, " HILFE ")]),
    (True, [(0, "später 5 Minuten"), (1, "später"), (2, "später xyz")]),
    (True, [(0, "ja"), (1, "nein")]),
    (True, [(0, SENTENCE), (5, "ja"), (9, "erledigt")]),
    (True, [(0, SENTENCE), (5, "ja"), (9, "später 10 Minuten")]),
    (True, [(0, "Erinnere mich morgen um 15 Uhr an {} und %s")]),
    (True, [(0, "Hallo"), (1, "Danke"), (2, "   ")]),
    (True, [(0, "Erinnere mich heute um 8 Uhr an den Zahnarzt")]),
    (True, [(0, "Erinnere mich gestern um 8 Uhr an den Zahnarzt")]),
    (True, [(0, "Erinnere mich in 2 Stunden an die Wäsche."), (3, "ja")]),
    (True, [(0, "Erinnere mich am Montag um 7 Uhr an den Elternabend"), (3, "nein")]),
    (True, [(0, "Erinnere mich am 20.01. um 18:30 an Mias Training"), (3, "ja")]),
    (False, [(0, "Hilfe")]),
    (False, [(0, "xyz")]),
    (False, [(0, SENTENCE), (5, "ja")]),
    (False, [(0, "Pause"), (5, "Weiter")]),
]

SENTENCES = sorted({text for _, steps in SCENARIOS for _, text in steps})


def replay(
    tmp_path: Path, scenario: tuple[bool, list[tuple[int, str]]], respond: Callable[..., Any] | None = None
) -> dict[str, Any]:
    """Run one scenario through `chat.respond` on a fresh world; the replies and the end state."""
    greeted, steps = scenario
    w = World(tmp_path, greeted=greeted)
    try:
        replies = []
        for delay, text in steps:
            send = chat.respond if respond is None else respond
            out = send(w.conn, M1, Inbound(CLI_LOCAL, text), NOW_DT + timedelta(seconds=delay))
            replies.append([[o.recipient == CLI_LOCAL, o.text] for o in out])
        return {
            "replies": replies,
            "reminders": [list(r) for r in w.reminders()],
            "pending": [list(p) for p in w.pending()],
            "state": list(w.state() or ()),
        }
    finally:
        w.close()


def golden() -> list[dict[str, Any]]:
    data: list[dict[str, Any]] = json.loads(GOLDEN.read_text(encoding="utf-8"))
    return data
