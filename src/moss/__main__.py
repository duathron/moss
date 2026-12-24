"""Entry point: python -m moss --channel cli --db PATH [--llm claude], or --channel signal --echo --db PATH"""

import argparse
import contextlib
import os
import sqlite3
import sys
from collections.abc import Callable
from datetime import datetime
from functools import partial
from pathlib import Path

hashed: str | None = None  # the source files as they were before the rest of moss was loaded
if __name__ == "__main__":
    # If 0, 1 or 2 was closed at the start, the next file that is opened, or a line for stderr, would take its place.
    while (_free := os.open(os.devnull, os.O_RDWR)) < 3:
        pass
    os.close(_free)
    if sys.stderr is None:
        sys.stderr = open(2, "w", closefd=False)
    if any(word.startswith("--llm") for word in sys.argv):
        # The code comes from the source files, never from an old cache file. The release is bound to the source, and
        # without these lines it does not count (`access`).
        sys.pycache_prefix = os.devnull
        with contextlib.suppress(Exception):
            from moss import release

            hashed = release.src_sha256()

from moss import access, chat, chat_facts, chat_plans, notify, thinking, words
from moss.app import run
from moss.audit import record
from moss.auth import Member, member_for
from moss.brain import Engine
from moss.channel import Inbound, Outbound
from moss.channels.cli import CLI_LOCAL, CliChannel
from moss.channels.signal import SOCKET, Refused, SignalChannel, SignalError, open_bridge
from moss.lookahead import Thinking
from moss.scheduler import TICK_SECONDS, TZ
from moss.store import StoreError, open_store

Respond = Callable[[Member, Inbound], list[Outbound]]

ONLY_ECHO = "moss: Über Signal gibt es bisher nur das Echo (--echo). Der Chat über Signal ist noch nicht gebaut."


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="moss")
    parser.add_argument("--channel", choices=["cli", "signal"], required=True)
    parser.add_argument("--db", required=True)
    parser.add_argument("--llm", choices=["claude"])
    parser.add_argument("--echo", action="store_true")
    return parser


def wall_clock() -> datetime:
    """The one clock of moss: whatever the entry point starts gets its time from here."""
    return datetime.now(TZ)


def say(line: str) -> None:
    """One line for whoever runs moss. A broken stderr must not cost a reminder."""
    with contextlib.suppress(Exception):
        print(line, file=sys.stderr, flush=True)


def ahead(engine: Engine | None) -> Thinking:
    """The outlook of the week, with the same access to Claude as the chat, or none. It needs no release."""
    door = None if engine is None else engine.door
    return Thinking(
        outlook=thinking.outlook,
        judge=lambda conn, block, calendar, now: thinking.judge(conn, door, block, calendar, now),
        choose=thinking.choose,
        think_pick=lambda conn, pick, calendar, now: thinking.think_pick(conn, door, pick, calendar, now),
        is_on=door is not None,
    )


def connect(conn: sqlite3.Connection, cli: CliChannel, engine: Engine | None) -> tuple[Callable[[], None], Respond]:
    """What moss does every 30 seconds, and what it does with a message."""

    def now() -> int:
        return int(wall_clock().timestamp())

    def end_talk(member_id: int) -> None:
        chat_plans.end_talk(member_id)
        chat_facts.stop_asking(conn, member_id, now())

    round_ = notify.Round(conn, "cli", CLI_LOCAL.id, cli.send, end_talk, ahead(engine))

    def respond(member: Member, msg: Inbound) -> list[Outbound]:
        round_.before_message(now())
        send_now = notify.reply_now(cli.send, msg.sender)
        return chat.respond(conn, member.id, msg, wall_clock(), engine=engine, send_now=send_now)

    return lambda: round_.run(now()), respond


def echo_back(member: Member, msg: Inbound) -> list[Outbound]:
    return [Outbound(msg.sender, msg.reply if isinstance(msg, Refused) else msg.text)]


def echo(db: str) -> int:
    """Signal, to try the way there and back: a registered parent gets their own text. No reminders, no Claude."""
    try:
        conn = open_store(Path(db), create=False)
    except StoreError as exc:
        say(f"moss: {exc}")
        return 3
    channel = SignalChannel(partial(open_bridge, Path(SOCKET).expanduser()), lambda line: say(f"moss: {line}"))
    try:
        channel.start()
        say("moss: Das Echo läuft. Strg-C beendet es.")
        return run(
            channel,
            member_for=partial(member_for, conn),
            audit=partial(record, conn),
            tick=lambda: None,
            interval=TICK_SECONDS,
            respond=echo_back,
        )
    except SignalError as exc:
        say(f"moss: {exc}")
        return 3
    except KeyboardInterrupt:
        return 0
    finally:
        conn.close()


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    if args.echo and (args.channel != "signal" or args.llm):
        parser.error("--echo goes with --channel signal and without --llm")
    if args.channel == "signal":
        if args.echo:
            return echo(args.db)
        say(ONLY_ECHO)
        return 2
    try:
        words.load()  # a damaged list refuses the start, not the first message; the error names only the file
        conn = open_store(Path(args.db), create=False)
    except (StoreError, words.WordListError) as exc:
        print(f"moss: {exc}", file=sys.stderr)
        return 3
    sys.stdin.reconfigure(errors="replace")  # type: ignore[union-attr]
    sys.stdout.reconfigure(errors="replace")  # type: ignore[union-attr]
    try:
        engine = access.open_engine(say, wall_clock, hashed) if args.llm else None
        cli = CliChannel()
        tick, respond = connect(conn, cli, engine)
        rc = run(
            cli,
            member_for=partial(member_for, conn),
            audit=partial(record, conn),
            tick=tick,
            interval=TICK_SECONDS,
            respond=respond,
        )
    finally:
        conn.close()
    if rc == 1:
        # Python docs, SIGPIPE note: keep interpreter shutdown from flushing into the dead pipe.
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
    return rc


if __name__ == "__main__":
    sys.exit(main())
