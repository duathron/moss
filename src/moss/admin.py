"""Enrol, move and disable members, add reminders: python -m moss.admin --db DB
add-member|disable-member|add-reminder|move-member|reported|feedback. `move-member` takes a parent to Signal (or to
another identifier there) under the same number; with `--swap-with` two entries swap theirs, and nothing is read.
`reported` prints the feedback of the parents and what they have reported from their protocol, without saying who; with
`--share` without what is confidential. `feedback` prints how much there is, in one line or nothing.

The address and the reminder text are read from stdin, never from argv (argv is visible to every local process).
"""

import argparse
import sys
import unicodedata
from datetime import datetime
from pathlib import Path
from typing import Final

from moss import crash, protocol_file
from moss.auth import AuthError, Role, add_member, disable_member, move_member, swap_members
from moss.channels.signal import CHANNEL, is_identifier
from moss.scheduler import MAX_TEXT, ReminderError, add_reminder
from moss.store import StoreError, open_store

MAX_ADDRESS_BYTES: Final = 1026  # 256 characters of 4 bytes, plus "\r\n"
NOT_SIGNAL: Final = "signal identifier invalid (like 01234567-89ab-cdef-0123-456789abcdef, not a number or a name)"
MAX_REMINDER_BYTES: Final = MAX_TEXT * 4 + 2  # 500 characters of 4 bytes, plus "\r\n"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="moss-admin")
    parser.add_argument("--db", required=True)
    sub = parser.add_subparsers(dest="command", required=True)
    add = sub.add_parser("add-member")
    add.add_argument("--channel", choices=["cli", "signal"], required=True)
    add.add_argument("--role", choices=["parent"], required=True)
    off = sub.add_parser("disable-member")
    off.add_argument("--id", type=int, required=True)
    rem = sub.add_parser("add-reminder")
    rem.add_argument("--member", type=int, required=True)
    rem.add_argument("--at", required=True)
    move = sub.add_parser("move-member")
    move.add_argument("--id", type=int, required=True)
    move.add_argument("--swap-with", type=int)
    sub.add_parser("reported").add_argument("--share", action="store_true")
    sub.add_parser("feedback")
    return parser


def read_line(max_bytes: int, error: Exception) -> str:
    """One line from stdin. Blocks until max_bytes + 1 bytes or EOF: non-interactive by design. Raises `error`."""
    raw = sys.stdin.buffer.read(max_bytes + 1)
    if len(raw) > max_bytes:
        raise error from None
    raw = raw.removesuffix(b"\n").removesuffix(b"\r")
    try:
        address = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise error from None
    if not address or address != address.strip() or any(unicodedata.category(c).startswith("C") for c in address):
        raise error from None
    return address


def _parse_at(value: str) -> datetime:
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        raise ReminderError from None


def _run(args: argparse.Namespace) -> str:
    if args.command == "reported":
        return f"{protocol_file.reported_text(Path(args.db), is_to_share=args.share)}\n"
    if args.command == "feedback":
        count = protocol_file.feedback_count(Path(args.db))
        return f"{count}\n" if count else ""
    adding = args.command == "add-member"
    swapping = args.command == "move-member" and args.swap_with is not None
    moving = args.command == "move-member" and not swapping
    address = read_line(MAX_ADDRESS_BYTES, AuthError("member invalid")) if adding or moving else ""
    if (moving or (adding and args.channel == CHANNEL)) and not is_identifier(address):
        raise AuthError(NOT_SIGNAL)  # before the store is opened, so no database is created
    reminding = args.command == "add-reminder"
    text = read_line(MAX_REMINDER_BYTES, ReminderError()) if reminding else ""
    at = _parse_at(args.at) if reminding else None
    conn = open_store(Path(args.db), create=adding)  # only add-member may create the db (R-0f-5)
    try:
        if adding:
            role: Role = args.role
            return f"member {add_member(conn, args.channel, address, role).id}\n"
        if at is not None:
            return f"reminder {add_reminder(conn, args.member, text, at)}\n"
        if moving:
            move_member(conn, args.id, CHANNEL, address)
            return f"member {args.id} moved\n"
        if swapping:
            swap_members(conn, args.id, args.swap_with)
            return f"member {args.id} and {args.swap_with} swapped\n"
        disable_member(conn, args.id)
        return f"member {args.id} disabled\n"
    finally:
        conn.close()


def main() -> int:
    args = build_parser().parse_args()
    try:
        out = _run(args)
    except StoreError as exc:
        print(f"moss-admin: {exc}", file=sys.stderr)
        return 3
    except (AuthError, ReminderError) as exc:
        print(f"moss-admin: {exc}", file=sys.stderr)
        return 4
    sys.stdout.write(out)
    return 0


if __name__ == "__main__":
    crash.keep_quiet()
    sys.exit(main())
