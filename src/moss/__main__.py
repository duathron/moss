"""Entry point: python -m moss --channel cli --db PATH [--llm claude]"""

import argparse
import contextlib
import os
import sys
import time
from datetime import datetime
from functools import partial
from pathlib import Path

if __name__ == "__main__" and any(word.startswith("--llm") for word in sys.argv):
    # Before the rest of moss is loaded: its code comes from the source files, never from an old cache file. The release
    # is bound to the source, and without this line it does not count (`access`).
    sys.pycache_prefix = os.devnull

from moss import access, chat, scheduler, words
from moss.app import run
from moss.audit import record
from moss.auth import member_for
from moss.channels.cli import CLI_LOCAL, CliChannel
from moss.scheduler import TZ
from moss.store import StoreError, open_store


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="moss")
    parser.add_argument("--channel", choices=["cli"], required=True)
    parser.add_argument("--db", required=True)
    parser.add_argument("--llm", choices=["claude"])
    return parser


def wall_clock() -> datetime:
    """The one source of `now` for `respond`."""
    return datetime.now(TZ)


def say(line: str) -> None:
    """One line for whoever runs moss. A closed stderr must not cost a reminder."""
    with contextlib.suppress(OSError, ValueError):
        print(line, file=sys.stderr, flush=True)


def main() -> int:
    args = build_parser().parse_args()
    try:
        words.load()  # a damaged list refuses the start, not the first message; the error names only the file
        conn = open_store(Path(args.db), create=False)
    except (StoreError, words.WordListError) as exc:
        print(f"moss: {exc}", file=sys.stderr)
        return 3
    sys.stdin.reconfigure(errors="replace")  # type: ignore[union-attr]
    sys.stdout.reconfigure(errors="replace")  # type: ignore[union-attr]
    try:
        engine = access.open_engine(say, wall_clock) if args.llm else None
        cli = CliChannel()
        rc = run(
            cli,
            member_for=partial(member_for, conn),
            audit=partial(record, conn),
            tick=lambda: scheduler.tick(conn, int(time.time()), "cli", CLI_LOCAL.id, cli.send),
            interval=scheduler.TICK_SECONDS,
            respond=lambda member, msg: chat.respond(conn, member.id, msg, wall_clock(), engine=engine),
        )
    finally:
        conn.close()
    if rc == 1:
        # Python docs, SIGPIPE note: keep interpreter shutdown from flushing into the dead pipe.
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
    return rc


if __name__ == "__main__":
    sys.exit(main())
