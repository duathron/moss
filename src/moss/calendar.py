"""Read the calendars of the family (part V11): a short run of its own beside the chat. It never writes
to a calendar.

    python -m moss.calendar --db DB --login [--port N]
    python -m moss.calendar --db DB [--file FILE] --show | --allow N --for both|MEMBER | --read
    python -m moss.calendar --db DB --forget N

The calendars come from Google (`google.py`), or with `--file` from a file in the same form.

Always with `-m`: started as a file it would stand in front of Python's own `calendar`.

- Only a calendar that a parent has allowed by its number is read. Of all others nothing is stored, not even that they
  exist.
- Of an event moss keeps the title, the days and the time. Description, place and guests are never looked at. What is
  marked as private, and focus time, absence and place of work, is left out.
- An event must have been written in this calendar. An invitation from outside stays out, also an accepted one: who
  invites can set the answer himself. So does what this calendar has declined, and what guests may change. That is
  decided here and kept nowhere.
- A run replaces everything of a calendar at once, and only if the whole answer could be read. Then it notes which
  dates of running plans are on another day now, or gone (part W7-2). It changes no plan: that takes a parent.
- The output of `--read` has numbers and fixed sentences only: the name of a calendar is often an e-mail address.

`Source` is where the answers come from, in the form of Google. Everything behind it is the same for every source.
"""

import argparse
import functools
import json
import re
import sqlite3
import sys
from collections.abc import Callable, Collection, Iterable
from datetime import date, datetime, time, timedelta
from itertools import count
from pathlib import Path
from typing import Any, Final, NamedTuple

from moss import crash, google, keep, memory, store
from moss.cli_text import quote
from moss.google import CalendarError
from moss.keep import Moved
from moss.memory import Plan
from moss.scheduler import TZ
from moss.store import CALENDAR_AHEAD, CALENDAR_BACK, NO_TITLE, AppointmentRow, StoreError, open_store
from moss.thinking import _key, entry_title

MAX_BYTES: Final = 8 * 1024 * 1024  # of one answer
MAX_ID: Final = 1024
KEY_PLACE: Final = "~/.config/moss/google-token.json"
NIGHT_ENDS: Final = time(6)  # what ends later than this on the next day is a second day
STAYS_TEXT: Final = (
    "Vorschläge und Fragen, die aus diesen Terminen schon entstanden sind, bleiben. "
    "Löschen im Chat: Vergiss … (Name oder Nummer)"
)
# Lists of what is let in: a kind that Google invents tomorrow stays out.
_OPEN: Final = ("default", "public")
# No birthdays of Google, and not what Gmail makes out of a mail: anybody can send one, and Google does not say whose
# event that is.
_KINDS: Final = google.KINDS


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


def from_google() -> Source:
    key = functools.cache(google.access)  # one for the whole run, asked for with the first call
    return Source(
        calendars=lambda: google.calendars(key()),
        events=lambda source_id, first, last: google.events(key(), source_id, first, last),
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


def _is_from_outside(item: dict[str, Any]) -> bool:
    """An invitation of somebody else, one this calendar has declined, or one whose guests may write the title.

    `self` means the calendar, not the account that reads it: what a parent writes in the shared calendar has it.
    """
    organizer, guests = item.get("organizer"), item.get("attendees", [])
    if not isinstance(organizer, dict) or organizer.get("self") is not True:
        return True
    # A missing one counts as no, Google's default. Whether a partial answer leaves a default out is not documented.
    if item.get("guestsCanModify", False) is not False:
        return True
    if not isinstance(guests, list) or not all(isinstance(guest, dict) for guest in guests):
        return True
    return any(guest.get("self") is True and guest.get("responseStatus") == "declined" for guest in guests)


def _row(item: dict[str, Any]) -> AppointmentRow | None:
    """One event as moss stores it, or None if it stays outside."""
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


def _rows(pages: Iterable[object], first: date, last: date) -> tuple[list[AppointmentRow], int]:
    """What is stored, and how many invitations are not."""
    items = [item for item in _items(pages) if item.get("status") != "cancelled"]
    own = [item for item in items if not _is_from_outside(item)]
    rows = [row for item in own if (row := _row(item)) is not None]
    wanted = [row for row in rows if row[0] <= last.isoformat() and (row[1] or row[0]) >= first.isoformat()]
    return wanted, len(items) - len(own)


# ---- the dates of running plans ----------------------------------------------------------------------------------

type Span = tuple[date, date]  # the first and the last day


def _spans(rows: Iterable[AppointmentRow], today: date) -> dict[str, set[Span]]:
    """The days of every title, without what is over. The time of day does not count."""
    found: dict[str, set[Span]] = {}
    for day, last_day, _, title in rows:
        span = date.fromisoformat(day), date.fromisoformat(last_day or day)
        if span[1] >= today:
            found.setdefault(title.casefold(), set()).add(span)  # `_row` has put the title through `entry_title`
    return found


def _plans_of(conn: sqlite3.Connection, one: store.Calendar) -> dict[int, Plan]:
    """The running plans that somebody who reads this calendar may see. A check-up has a time span and no date.

    A plan that extends another one goes with it. Only a private one beside a plan for both has a line of its own: who
    takes the plan for both along must not learn of it.
    """
    readers = [one.member_id]
    if one.member_id is None:
        readers = [number for (number,) in conn.execute("SELECT id FROM member WHERE active = 1")]
    seen = {e.id: e for reader in readers if reader for e in memory.entries(conn, reader, "plan", "active")}
    found = {}
    for number, entry in seen.items():
        link = memory.marker(conn, f"extends-{number}")
        first = None if link is None else seen.get(int(link))
        goes_with_it = first is not None and first.private == entry.private
        if isinstance(entry.content, Plan) and entry.content.kind != "checkup" and not goes_with_it:
            found[number] = entry.content
    return found


def _what_happened(
    plan: Plan, was: Moved | None, before: set[Span], after: set[Span], today: date, seen_to: date
) -> Moved | None:
    """What this reading says about the date of a plan. None: it is where it was, or the plan does not hang on it.

    `before` and `after`: the days with its title. `was`: what an earlier reading has said; from then on only `after`
    counts, so a date can move twice or come back. `seen_to`: so far the last reading went. What stands behind that day
    may have been there all the time.
    """
    first, last = plan.target_on, memory.last_day(plan)
    touching = {span for span in before if span[0] <= last and first <= span[1]}
    if was is None and (first < today or not touching):
        return None
    is_there = any(
        a <= first <= b
        or (was is None and a in {day for day, _ in touching})
        or (was is not None and was.state != "moved" and a <= last and first <= b)
        for a, b in after
    )
    [only, *others] = sorted(before) or [None]
    length, is_certain = last - first, was is not None
    if only is not None and not others and (was is None or was.state == "moved"):
        length, is_certain = only[1] - only[0], is_certain or only[0] == first
    if was is not None and before == after:
        found = was
    elif is_there:
        return None
    elif not after:
        found = Moved(first, "gone")
    else:
        [(new, end), *more] = sorted(after)
        is_clear = is_certain and not more and end - new == length and new <= seen_to
        found = Moved(first, "moved", new) if is_clear else Moved(first, "unclear")
    return found if (found.new_on or found.old_on) >= today else None


def _compare(
    conn: sqlite3.Connection,
    one: store.Calendar,
    today: date,
    old: Collection[AppointmentRow],
    new: Collection[AppointmentRow],
) -> None:
    """In the transaction that stores the new rows. The first reading of a calendar has nothing to compare."""
    if one.read_at is None:
        return
    before, after = _spans(old, today), _spans(new, today)
    seen_to = datetime.fromtimestamp(one.read_at, TZ).date() + one.ahead
    noted, plans = keep.moved_in(conn, one.id), _plans_of(conn, one)
    for number in noted.keys() - plans.keys():
        keep.drop_moved(conn, number, one.id)
    for number, plan in plans.items():
        names = {_key(plan.title), _key(plan.occasion)}
        there, here = (set[Span]().union(*(days.get(name, ()) for name in names)) for days in (before, after))
        was = noted.get(number)
        valid = was if was is not None and was.old_on == plan.target_on else None
        found = _what_happened(plan, valid, there, here, today, seen_to)
        if found is None and was is not None:
            keep.drop_moved(conn, number, one.id)
        elif found is not None and found != was:
            keep.set_moved(conn, number, one.id, found)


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
    first, last = now.date() - CALENDAR_BACK, now.date() + CALENDAR_AHEAD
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
            rows, outside = _rows(source.events(one.source_id, first, last), first, last)
        except CalendarError as exc:
            # without a network nobody knows whether a refused login is good again
            store.set_calendar_problem(conn, one, exc.problem or one.problem or "unreadable")
            print(f"Kalender {one.id}: nicht lesbar, der alte Stand bleibt. {exc}")
            is_good = False
            continue
        compare = functools.partial(_compare, conn, one, now.date())
        store.replace_appointments(conn, one, rows, int(now.timestamp()), compare)
        left_out = f", Einladungen weggelassen: {outside}" if outside else ""
        print(f"Kalender {one.id}: {len(set(rows))} Termine{left_out}")
    return is_good


def _number(value: str) -> int:
    """Of a calendar or a member, as far as the database can count."""
    if not re.fullmatch("[0-9]{1,19}", value) or not 1 <= int(value) < 2**63:
        raise argparse.ArgumentTypeError("das ist keine Nummer")
    return int(value)


def login(port: int) -> None:
    def tell(address: str) -> None:
        print("Öffne diese Adresse im Browser, wähle das moss-Konto und erlaube nur das Lesen der Kalender.")
        print(f"Ich warte zehn Minuten, Strg-C bricht ab.\n\n{address}\n", flush=True)

    days = google.login(port, tell)
    print("Angemeldet, nur zum Lesen.")
    if days is not None:
        print(f"Google beendet diese Anmeldung nach {days} Tagen. Siehe docs/calendar.md.")
    print(
        "Prüfe mit --show: Stehen dort deine eigenen Kalender, war es das falsche Konto. Dann bei Google den Zugriff "
        f"entfernen (myaccount.google.com/connections), {KEY_PLACE} löschen und neu anmelden."
    )


def _port(value: str) -> int:
    if not re.fullmatch("[0-9]{4,5}", value) or not 1024 <= int(value) <= 65535:
        raise argparse.ArgumentTypeError("ein Port liegt zwischen 1024 und 65535")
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
    what.add_argument("--login", action="store_true")
    parser.add_argument("--for", dest="reader", type=_reader, metavar="both|MEMBER")
    parser.add_argument("--port", type=_port, metavar="N")
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    if (args.allow is None) != (args.reader is None):
        parser.error("--allow and --for belong together")
    if args.port is not None and not args.login:
        parser.error("--port belongs to --login")
    if args.file is not None and args.login:
        parser.error("--file and --login do not belong together")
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
        if args.login:
            login(args.port or 0)
            return 0
        source = from_google() if args.file is None else from_file(args.file)
        if args.read:
            return 0 if read(conn, source, wall_clock()) else 4
        if args.show:
            show(conn, source)
        else:
            allow(conn, source, args.allow, None if args.reader == "both" else args.reader)
    except CalendarError as exc:
        print(f"moss-calendar: {exc}", file=sys.stderr)
        return 4
    except KeyboardInterrupt:
        print("moss-calendar: abgebrochen", file=sys.stderr)
        return 130
    except sqlite3.Error as exc:  # its text may hold a value
        print(f"moss-calendar: {type(exc).__name__}", file=sys.stderr)
        return 3
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    crash.keep_quiet()
    crash.hear_a_stop()
    sys.exit(main())
