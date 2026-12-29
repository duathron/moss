"""Are the backups still made, sent into the Drive and fetched by the Mac? The parents are told in the briefing if not.

The chat sees neither the backups nor a key. All it looks at is the time of a few empty files outside the data area
(`deploy/pi/units`), each written by the service it is about:

- `moss-stand/backup/gut`: the last backup that was good
- `moss-stand/upload/`: is there from the first upload on; in it `gut`, and `anmelden` while Google refuses the login
- `moss-stand/chat/`: empty; its own time says since when moss runs on this device
- `moss-abholen/angekommen`: the Mac has the newest backup
"""

import os
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Final

from moss.chat_plans import day_words
from moss.scheduler import TZ

LATE: Final = 48 * 3600
LATE_FOR_THE_MAC: Final = 7 * 24 * 3600
SETTLED: Final = 20 * 3600  # after a power cut each service gets its next turn first, before moss complains
AHEAD: Final = 3600  # a time further in the future says nothing: the clock was wrong

LOOK: Final = "Was los ist, zeigt am moss-Gerät: sudo mossd status"
BACKUP, UPLOAD, LOGIN, MAC = 1, 2, 3, 4  # stored in the marker `stale-*`, so they never change


class Watch:
    """`folder` is /var/lib on the Pi. Without it (the program on the Mac) nobody asks."""

    def __init__(self, folder: Path, clock: Callable[[], float] = time.monotonic) -> None:
        self._stand, self._mac = folder / "moss-stand", folder / "moss-abholen" / "angekommen"
        self._clock, self._start = clock, clock()

    def wrong(self, now: int) -> dict[int, str] | None:
        """One line for each trouble, by its number. None: too early to say.

        What cannot be read counts as too old. The Drive and the Mac wait for a backup, so without one nothing else is
        told.
        """
        if self._clock() - self._start < SETTLED:
            return None

        def day(at: int) -> str:
            return day_words(datetime.fromtimestamp(at, TZ).date(), datetime.fromtimestamp(now, TZ).date())

        last = _time(self._stand / "backup" / "gut", now)
        if now - (_time(self._stand / "chat", now) or 0 if last is None else last) > LATE:
            since = (
                f"Seit {day(last)} ist keine Sicherung von moss gelungen." if last else "Eine Sicherung von moss fehlt."
            )
            return {BACKUP: f"{since} {LOOK}"}
        found = {}
        begun, last = _time(self._stand / "upload", now), _time(self._stand / "upload" / "gut", now)
        if begun is not None and now - (begun if last is None else last) > LATE:
            since = f"Seit {day(last)} kommt" if last else "Bisher kam"
            text = f"{since} keine Sicherung in Google Drive an."
            if _time(self._stand / "upload" / "anmelden", now) is not None:
                found[LOGIN] = f"{text} Google verlangt eine neue Anmeldung, am moss-Gerät: sudo mossd drive login"
            else:
                found[UPLOAD] = f"{text} {LOOK}"
        last = _time(self._mac, now)
        if last is not None and now - last > LATE_FOR_THE_MAC:
            since = f"seit {day(last)}" if last else "schon länger"
            found[MAC] = f"Der Mac hat {since} keine Sicherung geholt. Bitte schaltet ihn zu Hause im WLAN ein."
        return found


def _time(path: Path, now: int) -> int | None:
    """When it was last written. None: it is not there. 0: nobody can say."""
    try:
        at = int(os.stat(path).st_mtime)
    except FileNotFoundError:
        return None
    except OSError:
        return 0
    return at if at <= now + AHEAD else 0
