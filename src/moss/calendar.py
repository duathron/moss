"""Read the calendars of the family (part V11): a short run of its own beside the chat. It never writes
to a calendar.

    python -m moss.calendar --db DB --file FILE --show | --allow N --for both|MEMBER | --read
    python -m moss.calendar --db DB --forget N

Always with `-m`: started as a file it would stand in front of Python's own `calendar`.

- Only a calendar that a parent has allowed by its number is read. Of all others nothing is stored, not even that they
  exist.
- Of an event moss keeps the title, the days and the time. Description, place and guests are never looked at. What is
  marked as private, and focus time, absence and place of work, is left out.
- A run replaces everything of a calendar at once, and only if the whole answer could be read.
- The output of `--read` has numbers only: the name of a calendar is often an e-mail address.

`Source` is where the answers come from, in the form of Google. Everything behind it is the same for every source.
"""

import argparse
import functools
import json
import re
import sqlite3
import sys
from collections.abc import Callable, Iterable
from datetime import date, datetime, time, timedelta
from itertools import count
from pathlib import Path
from typing import Any, Final, NamedTuple

from moss import memory, store
from moss.cli_text import quote
from moss.scheduler import TZ
from moss.store import AppointmentRow, StoreError, open_store
from moss.thinking import AHEAD, HALF_YEAR, entry_title

MAX_BYTES: Final = 8 * 1024 * 1024  # of one answer
MAX_ID: Final = 1024
NO_TITLE: Final = "Termin ohne Titel"
NIGHT_ENDS: Final = time(6)  # what ends later than this on the next day is a second day
STAYS_TEXT: Final = (
    "Vorschläge und Fragen, die aus diesen Terminen schon entstanden sind, bleiben. "
    "Löschen im Chat: Vergiss … (Name oder Nummer)"
)
# Lists of what is let in: a kind that Google invents tomorrow stays out.
_OPEN: Final = ("default", "public")
_KINDS: Final = ("default", "birthday", "fromGmail")


class CalendarError(Exception):
    """str(exc) is always one of the fixed sentences in this module: never a name, an address or a title."""


class Source(NamedTuple):
    """Both give the pages of one answer as Google sends them (`calendarList.list`, `events.list`), or raise
    `CalendarError`. The days are the first and the last one wanted; more may come back."""

    calendars: Callable[[], Iterable[object]]
    events: Callable[[str, date, date], Iterable[object]]


def wall_clock() -> datetime:
    return datetime.now(TZ)


def from_file(path: Path) -> Source:
    """{"calendarList": [page, ...], "events": {id of the calendar: [page, ...]}}"""

    @functools.cache
    def load() -> dict[str, Any]:
        try:
            with path.open("rb") as file:
                data = file.read(MAX_BYTES + 1)
            if len(data) > MAX_BYTES:
                raise ValueError
            found = json.loads(data)
        except OSError, ValueError, RecursionError:
            raise CalendarError("Die Kalenderdatei lässt sich nicht lesen.") from None
        if not isinstance(found, dict) or not isinstance(found.get("events"), dict):
            raise CalendarError("Die Kalenderdatei lässt sich nicht lesen.")
        return found

    return Source(
        calendars=lambda: load().get("calendarList") or (),
        events=lambda source_id, first, last: load()["events"].get(source_id) or (),
    )


# ---- what an answer says -----------------------------------------------------------------------------------------


def _items(pages: Iterable[object]) -> list[dict[str, Any]]:
    """The entries of all pages. A broken page, or a last one that promises another, makes the whole answer useless."""
    items: list[dict[str, Any]] = []
    is_whole = False
    for page in pages if isinstance(pages, Iterable) else ():
        found = page.get("items") if isinstance(page, dict) else None
        if not isinstance(found, list) or not all(isinstance(item, dict) for item in found):
            raise CalendarError("Die Antwort des Kalenders ist unbrauchbar.")
        items += found
        is_whole = "nextPageToken" not in page
    if not is_whole:
        raise CalendarError("Die Antwort des Kalenders ist unvollständig.")
    return items


def _moment(value: str) -> datetime:
    found = datetime.fromisoformat(value)
    if found.tzinfo is None:
        raise ValueError
    return found.astimezone(TZ)


def _row(item: dict[str, Any]) -> AppointmentRow | None:
    """One event as moss stores it, or None if it stays outside."""
    if item.get("status") == "cancelled":
        return None
    if item.get("visibility", "default") not in _OPEN or item.get("eventType", "default") not in _KINDS:
        return None
    try:
        start, end = item["start"], item["end"]
        if "date" in start:  # Google names the day after the last one
            day, at = date.fromisoformat(start["date"]), None
            last = date.fromisoformat(end["date"]) - timedelta(days=1)
        else:
            begin, finish = _moment(start["dateTime"]), _moment(end["dateTime"])
            day, at = begin.date(), f"{begin:%H:%M}"
            # an evening that ends after midnight is one day, a night away and a journey are several
            is_long = finish.time() > NIGHT_ENDS or finish - begin >= timedelta(days=1)
            last = (finish - timedelta(seconds=1)).date() if is_long else day
        title = entry_title(item.get("summary", "")[:MAX_ID]) or NO_TITLE
    except LookupError, TypeError, ValueError, AttributeError, OverflowError:
        raise CalendarError("Die Antwort des Kalenders ist unbrauchbar.") from None
    return day.isoformat(), last.isoformat() if last > day else None, at, title


def _rows(pages: Iterable[object], first: date, last: date) -> list[AppointmentRow]:
    rows = [row for item in _items(pages) if (row := _row(item)) is not None]
    return [row for row in rows if row[0] <= last.isoformat() and (row[1] or row[0]) >= first.isoformat()]


# ---- the commands ------------------------------------------------------------------------------------------------


class Listed(NamedTuple):
    source_id: str
    name: str


def _listed(conn: sqlite3.Connection, source: Source) -> dict[int, Listed]:
    """The calendars of the source by number. An allowed one has its number in the store, the others the free ones."""
    names: dict[str, str] = {}
    for item in _items(source.calendars()):
        source_id, name = item.get("id"), item.get("summaryOverride") or item.get("summary") or ""
        if not isinstance(source_id, str) or not 1 <= len(source_id) <= MAX_ID or not source_id.isprintable():
            raise CalendarError("Die Antwort des Kalenders ist unbrauchbar.")
        names[source_id] = entry_title(name[:MAX_ID] if isinstance(name, str) else "") or "ohne Namen"
    allowed = {one.source_id: one.id for one in store.calendars(conn)}
    free = (number for number in count(1) if number not in allowed.values())
    numbers = {source_id: allowed.get(source_id) or next(free) for source_id in names}
    return {number: Listed(source_id, names[source_id]) for source_id, number in numbers.items()}


def _readers(member_id: int | None) -> str:
    return "für beide" if member_id is None else f"nur für Mitglied {member_id}"


def show(conn: sqlite3.Connection, source: Source) -> None:
    listed = _listed(conn, source)
    allowed = {one.id: one for one in store.calendars(conn)}
    for number in sorted({*listed, *allowed}):
        name = quote(listed[number].name) if number in listed else "nicht mehr geteilt"
        one = allowed.get(number)
        if one is None:
            print(f"{number} {name}: wird nicht gelesen")
            continue
        when = "noch nie" if one.read_at is None else f"{datetime.fromtimestamp(one.read_at, TZ):%d.%m.%Y %H:%M}"
        failed = "" if one.problem is None else ", danach nicht lesbar"
        print(f"{number} {name}: {_readers(one.member_id)}, zuletzt gelesen: {when}{failed}")


def allow(conn: sqlite3.Connection, source: Source, number: int, member_id: int | None) -> None:
    if member_id is not None and not memory.is_active_member(conn, member_id):
        raise CalendarError("Dieses Mitglied gibt es nicht.")
    found = _listed(conn, source).get(number)
    if found is None:
        raise CalendarError("Diese Kalendernummer gibt es nicht.")
    print(f"{number} {quote(found.name)}, {_readers(member_id)}")
    print("Diesen Kalender lesen? Arbeitskalender bitte nicht. Antworte ja oder nein: ", end="", flush=True)
    if sys.stdin.readline(100).strip().casefold() != "ja":
        print("Nichts geändert.")
        return
    was_shared = any(one.id == number and one.member_id is None for one in store.calendars(conn))
    store.allow_calendar(conn, number, found.source_id, member_id)
    print("Erlaubt.")
    if was_shared and member_id is not None:
        print(STAYS_TEXT)


def read(conn: sqlite3.Connection, source: Source, now: datetime) -> bool:
    """Every allowed calendar, each for itself. False if one could not be read: it keeps what it had."""
    first, last = now.date() - HALF_YEAR, now.date() + AHEAD
    is_good = True
    allowed = store.calendars(conn)
    if not allowed:
        print("Noch ist kein Kalender erlaubt.")
    store.drop_appointments_of_inactive(conn)
    for one in allowed:
        if one.member_id is not None and not memory.is_active_member(conn, one.member_id):
            print(f"Kalender {one.id}: das Mitglied ist nicht aktiv, wird nicht gelesen")
            continue
        try:
            rows = _rows(source.events(one.source_id, first, last), first, last)
        except CalendarError:
            store.set_calendar_problem(conn, one, "unreadable")
            print(f"Kalender {one.id}: nicht lesbar, der alte Stand bleibt")
            is_good = False
            continue
        store.replace_appointments(conn, one, rows, int(now.timestamp()))
        print(f"Kalender {one.id}: {len(set(rows))} Termine")
    return is_good


def _number(value: str) -> int:
    """Of a calendar or a member, as far as the database can count."""
    if not re.fullmatch("[0-9]{1,19}", value) or not 1 <= int(value) < 2**63:
        raise argparse.ArgumentTypeError("das ist keine Nummer")
    return int(value)


def _reader(value: str) -> str | int:
    return value if value == "both" else _number(value)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="moss-calendar")
    parser.add_argument("--db", required=True)
    parser.add_argument("--file", type=Path)
    what = parser.add_mutually_exclusive_group(required=True)
    what.add_argument("--show", action="store_true")
    what.add_argument("--allow", type=_number, metavar="N")
    what.add_argument("--forget", dest="gone", type=_number, metavar="N")
    what.add_argument("--read", action="store_true")
    parser.add_argument("--for", dest="reader", type=_reader, metavar="both|MEMBER")
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    if (args.allow is None) != (args.reader is None):
        parser.error("--allow and --for belong together")
    if args.gone is None and args.file is None:
        parser.error("--file is needed")
    try:
        conn = open_store(Path(args.db), create=False)
    except StoreError as exc:
        print(f"moss-calendar: {exc}", file=sys.stderr)
        return 3
    try:
        if args.gone is not None:
            if not store.forget_calendar(conn, args.gone):
                raise CalendarError("Diese Kalendernummer gibt es nicht.")
            print(f"Kalender {args.gone}: vergessen, mit allen Terminen")
            print(STAYS_TEXT)
            return 0
        source = from_file(args.file)
        if args.read:
            return 0 if read(conn, source, wall_clock()) else 4
        if args.show:
            show(conn, source)
        else:
            allow(conn, source, args.allow, None if args.reader == "both" else args.reader)
    except CalendarError as exc:
        print(f"moss-calendar: {exc}", file=sys.stderr)
        return 4
    except sqlite3.Error as exc:  # its text may hold a value
        print(f"moss-calendar: {type(exc).__name__}", file=sys.stderr)
        return 3
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
