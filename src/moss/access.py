"""The access to Claude behind the switch `--llm claude` (part V4c, D15): the one place that opens the door of moss.

Thinking runs need only the door. Understanding also needs a valid release: a measured run with this model, these
requests and these source files. Without it moss understands with the code alone. Nothing here stops moss: reminders
never depend on Claude.

Everything is read once, at the start. A file that changes under a running moss changes nothing for it, neither its code
nor its release; the next start reads both anew.
"""

import os
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from time import monotonic
from typing import Final

from moss import brain, release
from moss.brain import Engine, Health
from moss.claude import MODEL, Door

FOLDER: Final = "~/.config/moss"
KEY_FILE: Final = "claude.env"
RELEASE_FILE: Final = "claude-release.json"

NO_RELEASE: Final = (
    "moss: Claude hilft gerade nicht beim Verstehen, weil dafür eine gültige Freigabe fehlt. Alles andere läuft."
)
NO_DOOR: Final = "moss: Claude lässt sich nicht einrichten. Alles andere läuft."


def open_engine(say: Callable[[str], None], wall: Callable[[], datetime]) -> Engine | None:
    """The access for this process, None if the door cannot be opened. `say` gets fixed lines without any content.

    A missing or refused key is not such a case: the door says so itself and answers every request with "key".
    """
    folder = Path(FOLDER).expanduser()
    try:
        door = Door(str(folder / KEY_FILE), lambda line: say(f"moss: {line}"))
    except Exception:
        say(NO_DOOR)
        return None
    released = _is_released(folder / RELEASE_FILE)
    if not released:
        say(NO_RELEASE)
    return Engine(door, released, Health(monotonic, say), wall)


def _is_released(path: Path) -> bool:
    """Does the artifact at `path` allow understanding with the code that runs? Every doubt and every error is a no."""
    try:
        if not _runs_from_source():
            return False
        raw = release.read_artifact(path, private=True)
        found = release.check(raw, MODEL, brain.request_hash(), release.src_sha256())
        return isinstance(found, release.Release)
    except Exception:
        return False


def _runs_from_source() -> bool:
    """Was the code loaded with the cache of Python turned off, as `__main__.py` does behind the switch?

    `release.src_sha256` reads the source files. Python takes an old cache file for current if size and time fit, and
    then other code runs than the one that was hashed.
    """
    specs = (brain.__spec__, release.__spec__)
    return all(spec is not None and (spec.cached or "").startswith(f"{os.devnull}/") for spec in specs)
