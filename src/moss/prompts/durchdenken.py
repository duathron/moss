"""Durchdenken. Placeholder text: part V5 fills it."""

from typing import Final

SYSTEM: Final = "Platzhalter für den Lauf Durchdenken. Antworte mit null."

SCHEMA: Final = {
    "type": "object",
    "properties": {"antwort": {"type": ["string", "null"]}},
    "required": ["antwort"],
    "additionalProperties": False,
}
