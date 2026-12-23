"""Vorbereiten. Placeholder text: part V5 fills it."""

from typing import Final

SYSTEM: Final = "Platzhalter für den Lauf Vorbereiten. Antworte mit null."

SCHEMA: Final = {
    "type": "object",
    "properties": {"antwort": {"type": ["string", "null"]}},
    "required": ["antwort"],
    "additionalProperties": False,
}
