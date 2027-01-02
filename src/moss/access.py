"""The access to Claude behind the switch `--llm claude` (part V4c, D15): the one place that opens the door of moss.

Thinking runs need only the door. Understanding also needs a valid release: a measured run with this model, these
requests and these source files. Without it moss understands with the code alone. The second look at a message needs a
measurement of its own in the same file, and so does a whole answer; an old or incomplete one switches on understanding
alone. Nothing here stops moss: reminders never depend on Claude.

Everything is read once, at the start. The source is hashed before the rest of moss is loaded and again afterwards, and
both must be what was measured. A file that changes under a running moss changes nothing for it, neither its code nor
its release; the next start reads both anew.
"""

import os
import sys
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from time import monotonic
from typing import Final

from moss import assign_probe, brain, local, release, talk_probe
from moss.brain import Engine, Health
from moss.claude import MODEL, Door

FOLDER: Final = "~/.config/moss"
KEY_FILE: Final = "claude.env"
RELEASE_FILE: Final = "claude-release.json"

NO_RELEASE: Final = (
    "moss: Claude hilft gerade nicht beim Verstehen, weil dafür eine gültige Freigabe fehlt. Alles andere läuft."
)
NO_ASSIGNING: Final = (
    "moss: Claude ordnet gerade keine Sätze zu, weil das nicht eigens gemessen und freigegeben ist. Alles andere läuft."
)
NO_TALK: Final = (
    "moss: Claude führt gerade keine Gespräche, weil das nicht eigens gemessen und freigegeben ist. Alles andere läuft."
)
NO_DOOR: Final = "moss: Claude lässt sich nicht einrichten. Alles andere läuft."


def open_engine(say: Callable[[str], None], wall: Callable[[], datetime], hashed: str | None) -> Engine | None:
    """The access for this process, None if it cannot be opened. It never raises, and `say` gets fixed lines only.

    `hashed` is the source hash from before the rest of moss was loaded, None if there is none. A missing or refused key
    is no reason for None: the door says so itself and answers every request with "key".
    """
    try:
        folder = Path(FOLDER).expanduser()
        door = Door(str(folder / KEY_FILE), lambda line: say(f"moss: {line}"))
        with local.without():  # the release was measured so: what the model holds back here would change the requests
            found = _release(folder / RELEASE_FILE, hashed)
            assigns = found is not None and _may_assign(found)
            talks = found is not None and _may_talk(found)
        if not assigns:
            say(NO_RELEASE if found is None else NO_ASSIGNING)
        if found is not None and found.talk is not None and not talks:  # one without this part says nothing of it
            say(NO_TALK)
        return Engine(door, found is not None, Health(monotonic, say), wall, assigns, local.here(), talks)
    except Exception:
        say(NO_DOOR)
        return None


def _release(path: Path, hashed: str | None) -> release.Release | None:
    """Does the artifact at `path` allow understanding with the code that runs? Every doubt and every error is a no."""
    try:
        raw = release.read_artifact(path, private=True)
        requests = brain.request_hash()  # reads the list of health words, which is measured too
        source = release.src_sha256()  # last: by now everything it covers is loaded
        found = release.check(raw, MODEL, requests, source)
        is_good = source == hashed and _runs_from_source()
        return found if isinstance(found, release.Release) and is_good else None
    except Exception:
        return None


def _may_assign(found: release.Release) -> bool:
    """Was the second look measured with the list as the code that runs makes it?"""
    try:
        return found.household is not None and found.household == assign_probe.request_hash()
    except Exception:
        return False


def _may_talk(found: release.Release) -> bool:
    """The same for a whole answer. The requests come from the code that is loaded; the files that check an answer are
    read here, right after it."""
    try:
        return found.talk is not None and found.talk == talk_probe.request_hash()
    except Exception:
        return False


def _runs_from_source() -> bool:
    """Was every module of moss loaded with the cache of Python turned off, as `__main__.py` does behind the switch?

    `release.src_sha256` reads the source files. Python takes an old cache file for current if size and time fit, and
    then other code runs than the one that was hashed. Only the package itself is loaded before that: its file holds
    the version and nothing else.
    """
    loaded = [module for name, module in list(sys.modules.items()) if name.startswith("moss.")]
    caches = [getattr(getattr(module, "__spec__", None), "cached", None) for module in loaded]
    return all(isinstance(cache, str) and cache.startswith(f"{os.devnull}/") for cache in caches)
