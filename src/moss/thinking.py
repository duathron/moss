"""The rules of the thinking runs (part V5): what moss accepts of what Claude proposes. No network, no store, no clock.

Claude answers in the schema of its run, the code decides. An answer goes through `bring_back` (shape, cleaning, names
back in place) and then through `read_plan` or `read_ideas`. One foreign placeholder or link makes the whole answer
invalid; after that a bad step, question or idea costs only itself and is counted, never dropped silently.

- Whether a day is a deadline (`is_given_date`), whether a plan may be stored (`valid`), whether something was there
  before (`is_repeat`) and whether something is a present between the parents (`gift_for`) is decided only here.
- A time of day is never read: a step has none, "17 Uhr" stays text (a scan holds that).
- No value of these types shows its content in `repr`, and nothing here logs.
"""

from typing import Final

# ---- the labels of the texts that leave ------------------------------------------------------------------------------
# Ordinary words, so that the filter lets them pass; the instructions in `prompts/` name them. A title stands in one
# text with its day ("Termin: Hochzeit, Samstag, 24.10.2026"), so that the filter sees both. Free text is a text of its
# own behind its label.

SUBJECT: Final = "Das Vorhaben"
ORDER: Final = "Auftrag der Eltern"
LETTER: Final = "Text der Kita"
LAST_YEAR: Final = "Notiz vom letzten Jahr"
ANSWER: Final = "Antwort der Eltern"
OLD_STEP: Final = "Bisheriger Schritt"
CONFIRMED: Final = "Schon bestätigt"
EVENT: Final = "Termin"
OTHER_EVENT: Final = "Anderer Termin"
CIRCUMSTANCE: Final = "Umstand"
PLANNED: Final = "Geplant"
PROPOSED: Final = "Vorgeschlagen"
DONE: Final = "Erledigt"
REJECTED: Final = "Abgelehnt"
STEP: Final = "Schritt"  # of the plan in the text before
NO_DAY: Final = "Tag nicht genannt"
LITTLE_KNOWN: Final = "Dazu ist nur der Titel und der Tag bekannt."
MORE_KNOWN: Final = "Dazu ist schon mehr bekannt."
