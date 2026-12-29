"""The encrypted backups in the Google Drive of the moss account: python -m moss.drive --login | --upload.

The login (`google.DRIVE`) reaches only files that moss has made itself, and it lies apart from the one for the
calendar. Only what has the exact name of a backup and is encrypted leaves the device. A file counts as there when
Google names its size and its checksum and both are those of the file here. Old ones go by the same rule as here
(`backup.outdated`), and only after a run in which everything has arrived. What Google says is never printed.

How long nothing has arrived is told by `copies.py`; the files it looks at are written here. How to set it up:
docs/backup.md.
"""

import argparse
import hashlib
import json
import re
import sys
import urllib.parse
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Final, NamedTuple

from moss import backup, crash, google
from moss.google import Answer, GoogleError

FOLDER: Final = "moss-Sicherungen"
FOLDER_KIND: Final = "application/vnd.google-apps.folder"
FILES: Final = "/drive/v3/files"
SEND_SECONDS: Final = 1800.0  # for one file, on a slow line
MOST: Final = backup.MAX_IMAGE + 1_000_000  # bytes; `gpg` adds a little to what it cannot make smaller
_ID: Final = re.compile(r"[A-Za-z0-9_-]{1,200}")


class There(NamedTuple):
    """A file in the Drive, as Google describes it."""

    id: str
    name: str
    size: object
    checksum: object
    parents: object


def _good(answer: Answer) -> Answer:
    if answer.status in (200, 201, 204):
        return answer
    if answer.status == 401:
        raise GoogleError(google.REFUSED, "login")
    if answer.status == 403:
        raise GoogleError(
            "Google lehnt ab (Status 403). Ist die Drive API im Google-Projekt eingeschaltet? Ist im Drive noch Platz?"
        )
    raise GoogleError(f"Google antwortet mit Status {answer.status}.")


def _listed(key: str, wish: str) -> list[There]:
    """The files that fit, oldest first. All of them or an error: a part would look like files that are missing."""
    query = {
        "q": f"{wish} and trashed = false",
        "spaces": "drive",
        "orderBy": "createdTime",
        "pageSize": "1000",
        "fields": "nextPageToken,incompleteSearch,files(id,name,size,sha256Checksum,parents)",
    }
    found = google.object_in(_good(google.drive_call(key, "GET", f"{FILES}?{urllib.parse.urlencode(query)}")).body)
    files = found.get("files")
    if not isinstance(files, list) or found.get("nextPageToken") or found.get("incompleteSearch"):
        raise GoogleError(google.USELESS)
    there = []
    for one in files:
        if not isinstance(one, dict) or not isinstance(one.get("name"), str) or not _is_id(one.get("id")):
            raise GoogleError(google.USELESS)
        there.append(There(one["id"], one["name"], one.get("size"), one.get("sha256Checksum"), one.get("parents")))
    return there


def _is_id(value: object) -> bool:
    return isinstance(value, str) and _ID.fullmatch(value) is not None


def _folder(key: str) -> str:
    wish = f"name = '{FOLDER}' and mimeType = '{FOLDER_KIND}'"
    if not (there := _listed(key, wish)):
        about = json.dumps({"name": FOLDER, "mimeType": FOLDER_KIND}).encode()
        _good(google.drive_call(key, "POST", FILES, about, "application/json"))
        there = _listed(key, wish)
    if not there:
        raise GoogleError("Der Ordner im Drive ließ sich nicht anlegen.")
    return there[0].id


def _send(key: str, folder: str, name: str, data: bytes) -> None:
    """In one piece. One that breaks off is no file for Google, and the next run begins anew."""
    about = json.dumps({"name": name, "parents": [folder]}).encode()
    path = f"{google.UPLOAD_PATH}?uploadType=resumable"
    place = _good(google.drive_call(key, "POST", path, about, "application/json")).place
    if place is None:
        raise GoogleError("Google nennt keinen Ort bei sich für das Hochladen. Die Sicherung wurde nicht geschickt.")
    _good(google.drive_call(key, "PUT", place, data, "application/octet-stream", SEND_SECONDS))


def upload(key: str, outbox: Path, now: datetime, arrived: Callable[[], None]) -> str:
    """Bring there what is missing, look after each one whether it is whole, and clear only if everything is there.

    `arrived` is called before the clearing: when that fails, the backups are there all the same.
    """
    names = [name for name in backup.files_in(outbox) if backup.is_name(name)]
    if not names:
        raise GoogleError("Es gibt noch keine Sicherung zum Hochladen.")
    old = backup.outdated(names, now) or []
    folder = _folder(key)
    inside = f"'{folder}' in parents"
    there = _listed(key, inside)
    wanted: dict[str, tuple[str, str]] = {}  # name: size and checksum here
    left_out = sent = 0
    for name in sorted(set(names) - set(old), reverse=True):  # the newest first
        with open(outbox / name, "rb") as file:
            data = file.read(MOST + 1)
        if len(data) > MOST or not backup.is_sealed(data):
            left_out += 1
            continue
        wanted[name] = str(len(data)), hashlib.sha256(data).hexdigest()
        if name in _whole(there, wanted):
            continue
        before = {one.id for one in there}
        _send(key, folder, name, data)
        sent += 1
        there = _listed(key, inside)
        is_shown = any(one.name == name and one.id not in before for one in there)
        if is_shown and name not in _whole(there, wanted):  # stop here: else each run would leave a pile of these
            raise GoogleError("Google zeigt eine andere Größe oder Prüfsumme. Im Drive wurde nichts gelöscht.")
    if _whole(there, wanted).keys() != wanted.keys():  # Google may show a new file a little later
        there = _listed(key, inside)
    kept = _whole(there, wanted)
    if left_out:
        raise GoogleError(f"Nicht verschlüsselt oder zu groß, darum nicht hochgeladen: {left_out}. Bitte nachfragen.")
    if kept.keys() != wanted.keys():
        raise GoogleError("Google zeigt noch nicht alles, was moss geschickt hat. Der nächste Lauf sieht wieder nach.")
    arrived()
    gone = backup.outdated([one.name for one in there if backup.is_name(one.name)], now) or []
    cleared = 0
    for one in there:
        # whatever else Google may list is not ours to delete
        if not backup.is_name(one.name) or one.parents != [folder]:
            continue
        # also a second one of the same name, left by a run that went wrong
        if one.name in gone or kept.get(one.name, one.id) != one.id:
            _good(google.drive_call(key, "DELETE", f"{FILES}/{one.id}"))
            cleared += 1
    return f"Im Drive angekommen: {len(kept)} Sicherungen, davon neu: {sent}. Alte dort gelöscht: {cleared}."


def _whole(there: list[There], wanted: dict[str, tuple[str, str]]) -> dict[str, str]:
    """The ids, by name, of the files whose size and checksum, as Google has them, are those of the files here."""
    found: dict[str, str] = {}
    for one in there:
        if wanted.get(one.name) == (one.size, one.checksum):
            found.setdefault(one.name, one.id)
    return found


def login(port: int) -> None:
    def tell(address: str) -> None:
        print("Öffne diese Adresse im Browser, wähle das moss-Konto und erlaube den Zugriff auf eigene Dateien.")
        print(f"Ich warte zehn Minuten, Strg-C bricht ab.\n\n{address}\n", flush=True)

    days = google.login(port, tell, google.DRIVE)
    print("Angemeldet, nur für Dateien, die moss selbst anlegt.")
    if days is not None:
        print(f"Google beendet diese Anmeldung nach {days} Tagen. Siehe docs/calendar.md.")


def run(outbox: Path, state: Path) -> str:
    """One upload, and what `copies.py` reads of it."""
    refused = state / "anmelden"
    try:
        key = google.access(google.DRIVE)
        refused.unlink(missing_ok=True)
        return upload(key, outbox, datetime.now(UTC), (state / "gut").touch)
    except GoogleError as exc:
        if exc.problem == "login":
            refused.touch()
        raise


def main() -> int:
    parser = argparse.ArgumentParser(prog="moss-drive")
    what = parser.add_mutually_exclusive_group(required=True)
    what.add_argument("--login", action="store_true")
    what.add_argument("--upload", action="store_true")
    parser.add_argument("--port", type=int, default=0, metavar="N")
    parser.add_argument("--from", type=Path, dest="outbox", metavar="FOLDER")
    parser.add_argument("--state", type=Path, metavar="FOLDER")
    args = parser.parse_args()
    if args.upload and (args.outbox is None or args.state is None):
        parser.error("--upload needs --from and --state")
    try:
        if args.login:
            login(args.port)
        else:
            print(run(args.outbox, args.state))
    except GoogleError as exc:
        print(f"moss-drive: {exc}", file=sys.stderr)
        return 4
    except KeyboardInterrupt:
        print("moss-drive: abgebrochen", file=sys.stderr)
        return 130
    except OSError as exc:  # never its name: that is a path
        print(f"moss-drive: Das ging nicht: {exc.strerror or type(exc).__name__}.", file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":
    crash.keep_quiet()
    crash.hear_a_stop()
    sys.exit(main())
