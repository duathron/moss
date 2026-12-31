"""What `mossd` wants to know from inside the wall (deploy/pi/checks.sh). It only reads, and prints no secret.

look.py konto   `leer`: nobody has tried to take the account over. `da NAME` or `da`: the bridge has it, with its user
                name if it knows one. `rest`: something else lies there. signal-cli has no command that shows the own
                user name (read in the source of 0.14.11), and its other commands need the bridge to stand still. So
                this reads the file in which signal-cli keeps both, `data/NUMBER`: fields `registered`, `username`.
look.py daten   four numbers: parents at Signal, calendars allowed, calendars read without a problem since, calendars
                that Google refuses until somebody logs in again.
look.py eintragen  can moss enter appointments? `aus` (no calendar is chosen for it), `gut`, or the problem of the last
                try, and behind it how many wait for Google.
look.py modell  the small model, asked over its socket: `bereit`, `startet`, or `arbeitet` if no answer comes in time.

Exit status 1: it could not be read, so nobody knows.
"""

import contextlib
import json
import os
import re
import socket
import sqlite3
import sys
import time
from pathlib import Path

from moss import store
from moss.channels.signal import CHANNEL

DB = Path("/var/lib/moss/daten/moss.db")


def account(folder: Path) -> str:
    # The same rule as in `add account` of mossd: each try leaves something beside `accounts.json`.
    left = [path for path in folder.iterdir() if not path.name.startswith("accounts.json")] if folder.exists() else []
    if not left:
        return "leer"
    files = [path for path in left if path.is_file()]
    if len(files) != 1:
        return "rest"
    known = json.loads(files[0].read_text(encoding="utf-8"))
    if known["registered"] is not True:
        return "rest"
    name = known.get("username")
    return f"da {name}" if isinstance(name, str) and re.fullmatch("[A-Za-z0-9_.]{3,48}", name) else "da"


def data(db: Path) -> str:
    os.close(store._open_file(db, create=False))
    with contextlib.closing(sqlite3.connect(f"{db.absolute().as_uri()}?mode=ro", uri=True, timeout=5.0)) as conn:
        asked = "SELECT count(*) FROM member WHERE active = 1 AND role = 'parent' AND channel = ?"
        [(parents,)] = conn.execute(asked, (CHANNEL,)).fetchall()
        found = store.calendars(conn)
    good = [one for one in found if one.read_at is not None and one.problem is None]
    return f"{parents} {len(found)} {len(good)} {sum(one.problem == 'login' for one in found)}"


def entering(db: Path) -> str:
    os.close(store._open_file(db, create=False))
    with contextlib.closing(sqlite3.connect(f"{db.absolute().as_uri()}?mode=ro", uri=True, timeout=5.0)) as conn:
        how = "aus" if store.target_calendar(conn) is None else store.target_problem(conn) or "gut"
        return f"{how} {len(store.waiting_entries(conn))}"


def model(place: Path) -> str:
    with socket.socket(socket.AF_UNIX) as connection:
        connection.settimeout(5)
        connection.connect(str(place))
        connection.sendall(b'{"was": "bereit"}\n')
        try:
            answer = json.loads(connection.makefile("rb").readline())
        except TimeoutError:
            return "arbeitet"  # it answers one after the other
    return "bereit" if answer == {"bereit": True} else answer["fehler"]


def main(args: list[str]) -> int:
    for wait in (0.3, 0.3, 0):  # signal-cli writes its file in place: in that moment it is half a file
        try:
            match args:
                case ["konto"]:
                    print(account(Path(os.environ["XDG_DATA_HOME"]) / "signal-cli/data"))
                case ["daten"]:
                    print(data(DB))
                case ["eintragen"]:
                    print(entering(DB))
                case ["modell"]:
                    print(model(Path.home() / ".config/moss/modell/socket"))
                case _:
                    return 2
        except OSError, ValueError, KeyError, TypeError:
            time.sleep(wait)
        except sqlite3.Error, store.StoreError:
            return 1
        else:
            return 0
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
