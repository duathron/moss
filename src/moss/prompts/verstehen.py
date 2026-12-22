"""Verstehen. Placeholder text: part V4 fills it."""

from typing import Final

SYSTEM: Final = "Platzhalter für den Lauf Verstehen. Antworte mit null."

SCHEMA: Final = {
    "type": "object",
    "properties": {"antwort": {"type": ["string", "null"]}},
    "required": ["antwort"],
    "additionalProperties": False,
}
