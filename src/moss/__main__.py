"""Entry point: python -m moss --channel cli [--llm ollama --llm-url http://127.0.0.1:PORT]"""

import argparse
import os
import sys
import time
from collections.abc import Callable
from datetime import datetime
from functools import partial
from pathlib import Path

from moss import chat, release, scheduler, words
from moss.app import run
from moss.audit import record
from moss.auth import member_for
from moss.brain import LABELS, MODEL, Engine, Health
from moss.channels.cli import CLI_LOCAL, CliChannel
from moss.llm import LlmConfigError, OllamaLlm, SocketTransport, parse_url, prompt_hash
from moss.scheduler import TZ
from moss.store import StoreError, open_store

UNREADABLE = "unreadable"  # the one reason of a refusal that is not a word of `release.REASONS`


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="moss")
    parser.add_argument("--channel", choices=["cli"], required=True)
    parser.add_argument("--db", required=True)
    parser.add_argument("--llm", choices=["off", "ollama"], default="off")
    parser.add_argument("--llm-url")
    parser.add_argument("--llm-release")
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
        if args.llm_release is not None:
            parser.error("--llm-release only goes with --llm ollama")
        return False
    if args.llm_url is None:
        parser.error("--llm ollama needs --llm-url")
    try:
        parse_url(args.llm_url)
    except LlmConfigError as exc:
        parser.error(str(exc))
    if args.llm_release is None:
        parser.error("--llm ollama needs --llm-release")
    return True


def build_adapter(url: str, clock: Callable[[], float]) -> OllamaLlm:
    """The one adapter of the model path; the eval of part 1e builds the same one."""
    transport = SocketTransport(parse_url(url), clock)
    return OllamaLlm(transport, clock, model=MODEL, options=LABELS)


def build_engine(adapter: OllamaLlm, released: release.Release) -> Engine:
    """The engine of the model path. It exists only for a `Release` value, which only `release.check` makes."""
    if not isinstance(released, release.Release):
        raise TypeError("an engine needs the Release of an eval artifact")
    clock = time.monotonic
    return Engine(adapter, Health(clock), wall_clock, clock, on_breaker, on_first)


def open_gate(parser: argparse.ArgumentParser, args: argparse.Namespace) -> tuple[OllamaLlm, release.Release]:
    """The adapter and the release that allows it, or a stop at the parser (exit 2) before any store is opened.

    The message is a fixed word (a reason of `release.REASONS`, or `unreadable`): never the path or a value of the file.
    """
    adapter = build_adapter(args.llm_url, time.monotonic)
    try:
        got = release.check(release.read_artifact(args.llm_release), MODEL, prompt_hash(adapter), release.src_sha256())
    except release.ArtifactError:
        parser.error(f"--llm-release: refused: {UNREADABLE}")
    if isinstance(got, release.Refused):
        parser.error(f"--llm-release: refused: {got.reason}")
    return adapter, got


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    gate = open_gate(parser, args) if llm_wanted(parser, args) else None
    try:
        words.load()  # a damaged list refuses the start, not the first message; the error names only the file
        conn = open_store(Path(args.db), create=False)
    except (StoreError, words.WordListError) as exc:
        print(f"moss: {exc}", file=sys.stderr)
        return 3
    sys.stdin.reconfigure(errors="replace")  # type: ignore[union-attr]
    sys.stdout.reconfigure(errors="replace")  # type: ignore[union-attr]
    engine = build_engine(*gate) if gate is not None else None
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
