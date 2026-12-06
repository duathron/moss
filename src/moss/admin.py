"""Enrol and disable members: python -m moss.admin --db DB add-member|disable-member.

The address is read from stdin, never from argv (argv is visible to every local process).
"""

import argparse
import sys
import unicodedata
from pathlib import Path
from typing import Final

from moss.auth import AuthError, Role, add_member, disable_member
from moss.store import StoreError, open_store

MAX_ADDRESS_BYTES: Final = 1026  # 256 characters of 4 bytes, plus "\r\n"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="moss-admin")
    parser.add_argument("--db", required=True)
    sub = parser.add_subparsers(dest="command", required=True)
    add = sub.add_parser("add-member")
    add.add_argument("--channel", choices=["cli", "signal"], required=True)
    add.add_argument("--role", choices=["parent"], required=True)
    off = sub.add_parser("disable-member")
    off.add_argument("--id", type=int, required=True)
    return parser


def read_address() -> str:
    """One line from stdin. Blocks until MAX_ADDRESS_BYTES + 1 bytes or EOF: non-interactive by design."""
    raw = sys.stdin.buffer.read(MAX_ADDRESS_BYTES + 1)
    if len(raw) > MAX_ADDRESS_BYTES:
        raise AuthError("member invalid") from None
    raw = raw.removesuffix(b"\n").removesuffix(b"\r")
    try:
        address = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise AuthError("member invalid") from None
    if not address or address != address.strip() or any(unicodedata.category(c).startswith("C") for c in address):
        raise AuthError("member invalid") from None
    return address


def _run(args: argparse.Namespace) -> str:
    adding = args.command == "add-member"
    address = read_address() if adding else ""
    conn = open_store(Path(args.db), create=adding)  # only add-member may create the db (R-0f-5)
    try:
        if adding:
            role: Role = args.role
            return f"member {add_member(conn, args.channel, address, role).id}\n"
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
    except AuthError as exc:
        print(f"moss-admin: {exc}", file=sys.stderr)
        return 4
    sys.stdout.write(out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
