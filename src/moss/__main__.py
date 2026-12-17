"""Entry point: python -m moss --channel cli [--llm ollama --llm-url http://127.0.0.1:PORT]"""

import argparse
import os
import sys
import time
from collections.abc import Callable
from datetime import datetime
from functools import partial
from pathlib import Path

from moss import chat, scheduler
from moss.app import run
from moss.audit import record
from moss.auth import member_for
from moss.brain import LABELS, MODEL, Engine, Health
from moss.channels.cli import CLI_LOCAL, CliChannel
from moss.llm import LlmConfigError, OllamaLlm, SocketTransport, parse_url
from moss.scheduler import TZ
from moss.store import StoreError, open_store


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="moss")
    parser.add_argument("--channel", choices=["cli"], required=True)
    parser.add_argument("--db", required=True)
    parser.add_argument("--llm", choices=["off", "ollama"], default="off")
    parser.add_argument("--llm-url")
    return parser


def wall_clock() -> datetime:
    """The one source of `now`: for `respond` and for the engine's second look after the model call."""
    return datetime.now(TZ)


def say_on_stderr(line: str) -> None:
    """One fixed line, flushed at once (a 24/7 service ends with SIGTERM and never reaches the end line)."""
    print(line, file=sys.stderr, flush=True)


def on_breaker(event: str, fails: int) -> None:
    say_on_stderr(f"moss: llm breaker open fails={fails}" if event == "open" else "moss: llm breaker closed")


def on_first(key: str) -> None:
    say_on_stderr(f"moss: llm {key} first")


def llm_wanted(parser: argparse.ArgumentParser, args: argparse.Namespace) -> bool:
    """True for `--llm ollama` with an allowed address; a wrong combination stops at the parser (exit 2).

    The messages are fixed words: they never carry the value of `--llm-url`.
    """
    if args.llm == "off":
        if args.llm_url is not None:
            parser.error("--llm-url only goes with --llm ollama")
        return False
    if args.llm_url is None:
        parser.error("--llm ollama needs --llm-url")
    try:
        parse_url(args.llm_url)
    except LlmConfigError as exc:
        parser.error(str(exc))
    return True


def build_adapter(url: str, clock: Callable[[], float]) -> OllamaLlm:
    """The one adapter of the model path; the eval of part 1e builds the same one."""
    transport = SocketTransport(parse_url(url), clock)
    return OllamaLlm(transport, clock, model=MODEL, options=LABELS)


def build_engine(url: str) -> Engine:
    clock = time.monotonic
    return Engine(build_adapter(url, clock), Health(clock), wall_clock, clock, on_breaker, on_first)


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    wanted = llm_wanted(parser, args)
    try:
        conn = open_store(Path(args.db), create=False)
    except StoreError as exc:
        print(f"moss: {exc}", file=sys.stderr)
        return 3
    sys.stdin.reconfigure(errors="replace")  # type: ignore[union-attr]
    sys.stdout.reconfigure(errors="replace")  # type: ignore[union-attr]
    engine = build_engine(args.llm_url) if wanted else None
    try:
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
        if engine is not None:
            say_on_stderr(engine.health.summary())
    if rc == 1:
        # Python docs, SIGPIPE note: keep interpreter shutdown from flushing into the dead pipe.
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
    return rc


if __name__ == "__main__":
    sys.exit(main())
