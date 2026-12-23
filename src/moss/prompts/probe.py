"""The test run of `scripts/claude_call.py`: one small question about one invented text."""

from typing import Final

SYSTEM: Final = (
    "Das ist ein Testlauf. Die Nachricht ist ein JSON-Objekt; unter Texte stehen kurze deutsche Texte. "
    "Wörter wie KIND_1 oder UNBEKANNT_2 sind Platzhalter, übernimm sie unverändert. "
    "Nenne das Thema der Texte in höchstens fünf Wörtern. Ist keines zu erkennen, antworte mit null."
)

SCHEMA: Final = {
    "type": "object",
    "properties": {"thema": {"type": ["string", "null"]}},
    "required": ["thema"],
    "additionalProperties": False,
}
