"""The database around an update (`mossd update`, `mossd rollback`), while moss stands still.

db_copy.py machen DB TARGET: one whole file, also when moss was killed and has left its last entries in `moss.db-wal`.
db_copy.py passt DB: `passt` if the moss on PYTHONPATH can read the database, `neuer` if a later one has rebuilt it.
"""

import contextlib
import os
import sqlite3
import sys
from pathlib import Path

from moss import backup, crash, store


def copy(db: Path, target: Path) -> str:
    image = backup.image_of(db)
    for path in (target.with_name(f"{target.name}.part"), target):  # of an update that did not come to its end
        path.unlink(missing_ok=True)
    backup._write_new(target, image, os.replace)
    return "Kopiert."


def fits(db: Path) -> str:
    os.close(store._open_file(db, create=False))
    conn = sqlite3.connect(f"{db.absolute().as_uri()}?mode=ro", uri=True, timeout=5.0)
    with contextlib.closing(conn):
        [(version,)] = conn.execute("PRAGMA user_version").fetchall()
    return "passt" if version <= len(store.MIGRATIONS) else "neuer"


def main(args: list[str]) -> int:
    try:
        match args:
            case ["machen", db, target]:
                print(copy(Path(db), Path(target)))
            case ["passt", db]:
                print(fits(Path(db)))
            case _:
                return 2
    except store.StoreError as exc:
        line = f"Die Datenbank ist nicht in Ordnung: {exc}."
    except sqlite3.Error as exc:
        line = f"Die Datenbank ist nicht in Ordnung: {store._message_for(exc)}."
    except OSError as exc:
        line = f"Das ging nicht: {exc.strerror or type(exc).__name__}."
    else:
        return 0
    print(line, file=sys.stderr)
    return 3


if __name__ == "__main__":
    crash.keep_quiet()
    crash.hear_a_stop()
    sys.exit(main(sys.argv[1:]))
