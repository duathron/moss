"""Entry point: python -m moss --channel cli|signal --db PATH [--llm claude], or --channel signal --echo --db PATH

With `--channel signal --alive FILE` the file says that moss works (`moss.alive`). With `--copies FOLDER` the
briefing says when the backups fail (`moss.copies`)."""

import argparse
import contextlib
import logging
import os
import sqlite3
import sys
import threading
from collections.abc import Callable, Iterable, Iterator
from dataclasses import replace
from datetime import datetime, timedelta
from functools import partial
from pathlib import Path
from time import monotonic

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
    from moss import crash

    crash.keep_quiet()
    crash.end_on_sigterm()
    crash.hear_a_stop()

from moss import (
    access,
    brain,
    chat,
    chat_facts,
    chat_match,
    chat_plans,
    feedback,
    late,
    local,
    memory,
    notify,
    operations,
    pilot,
    thinking,
    words,
)
from moss.alive import after, is_taken
from moss.app import run
from moss.audit import record
from moss.auth import Member, has_active, member_for, parents
from moss.brain import Engine
from moss.channel import ChannelAdapter, Inbound, Outbound
from moss.channels.cli import CLI_LOCAL, CliChannel
from moss.channels.signal import CHANNEL as SIGNAL
from moss.channels.signal import SOCKET, Refused, SignalChannel, SignalError, open_bridge
from moss.copies import Watch
from moss.lookahead import Thinking
from moss.scheduler import TICK_SECONDS, TZ
from moss.store import StoreError, only_moss, open_store, scrub, scrub_is_due

Respond = Callable[[Member, Inbound], Iterable[Outbound]]

_TOKENS: dict[str, pilot.What] = {"input_tokens": "tokens_in", "output_tokens": "tokens_out"}

log = logging.getLogger(__name__)

LOOK_AGAIN = 600.0  # seconds: the calendar changes without this process
AT_ONCE = 20.0  # seconds: so long the small model works on, then the next round is near
SCRUB_AGAIN = 3600  # seconds after a try that another process or a full disk has stopped

ON_SIGNAL = (
    "moss: In dieser Datenbank ist ein Elternteil bei Signal. Starte mit --channel signal, und nimm zum Ausprobieren "
    "im Terminal eine eigene Testdatenbank (docs/signal.md)."
)
NOT_ON_SIGNAL = "moss: In dieser Datenbank ist niemand bei Signal. Erst move-member oder add-member (docs/signal.md)."
RUNNING = "moss: Der Chat über Signal läuft. Strg-C beendet ihn."
SEEN = "moss: Das kleine Modell hat die offene Liste durchgesehen. Texte: {texts}, Sekunden: {seconds}."  # once


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="moss")
    parser.add_argument("--channel", choices=["cli", "signal"], required=True)
    parser.add_argument("--db", required=True)
    parser.add_argument("--llm", choices=["claude"])
    parser.add_argument("--echo", action="store_true")
    parser.add_argument("--alive", type=Path, metavar="FILE")
    parser.add_argument("--copies", type=Path, metavar="FOLDER")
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
        far_view=lambda conn, calendar, now: thinking.far_view(conn, door, calendar, now),
    )


def connect(
    conn: sqlite3.Connection,
    channel: ChannelAdapter,
    engine: Engine | None,
    name: str,
    only_address: str | None,
    copies: Callable[[int], dict[int, str] | None] = lambda now: None,
) -> tuple[Callable[[], None], Respond]:
    """What moss does every 30 seconds, and what it does with a message.

    `only_address` None: for every active parent of this channel, each in their own chat.
    """

    def now() -> int:
        return int(wall_clock().timestamp())

    def end_talk(member_id: int) -> None:
        chat_plans.end_talk(member_id)
        chat_facts.stop_asking(conn, member_id, now())

    spoken = late.Spoken(conn, now()) if name == SIGNAL else None
    back: threading.Event = getattr(channel, "back", threading.Event())  # only a channel with a network has it
    told: dict[int, int] = {}  # by whom a text of this round has reached: when it was out

    def send(msg: Outbound) -> None:
        try:
            channel.send(msg)
        finally:  # a send that has failed can have arrived
            if (member := member_for(conn, msg.recipient)) is not None:
                told[member.id] = now()

    scrub_from = 0  # when the next try may be
    way_out = channel.send if spoken is None else send
    round_ = notify.Round(conn, name, only_address, way_out, end_talk, ahead(engine), copies)

    paid = {"input_tokens": 0, "output_tokens": 0}  # so much is counted already

    @contextlib.contextmanager
    def metered(*, is_answer: bool) -> Iterator[None]:
        """What Claude cost in the block, and whether an answer took long, for the sums of the pilot."""
        begun = wall_clock()
        try:
            yield
        finally:
            try:
                count(is_slow=is_answer and wall_clock() - begun > timedelta(seconds=pilot.SLOW))
            except Exception as exc:  # the answer matters, not the sum
                log.warning("not counted: %s", type(exc).__name__)

    def count(*, is_slow: bool) -> None:
        if is_slow:
            pilot.add(conn, now(), "slow")
        used = {} if engine is None else engine.door.stats()
        for key, what in _TOKENS.items():
            spent = used.get(key, 0) - paid[key]
            paid[key] += spent
            pilot.add(conn, now(), what, spent)

    def tick() -> None:
        with metered(is_answer=False):
            one_round()

    def respond(member: Member, msg: Inbound) -> Iterable[Outbound]:
        with metered(is_answer=True):
            return answer(member, msg)

    def one_round() -> None:
        nonlocal scrub_from
        if back.is_set():
            back.clear()
            round_.back()
        begun = now()
        told.clear()
        try:
            round_.run(begun)
        finally:
            if spoken is not None:
                for member_id, out in told.items():
                    spoken.said(member_id, begun, out)
        # what a message has deleted leaves the file soon after the answer, not only at the next start
        if begun >= scrub_from and scrub_is_due(conn) and not scrub(conn):
            scrub_from = begun + SCRUB_AGAIN

    def answer(member: Member, msg: Inbound) -> Iterable[Outbound]:
        if spoken is not None and msg.sent_at is not None and msg.stamp is not None:
            on_signal(spoken, member, msg, msg.sent_at, msg.stamp)
            return ()
        round_.before_message(now())
        send_now = notify.reply_now(channel.send, msg.sender)
        return chat.respond(conn, member.id, msg, wall_clock(), engine=engine, send_now=send_now)

    def on_signal(spoken: late.Spoken, member: Member, msg: Inbound, sent_at: int, stamp: int) -> None:
        """Sends the answers itself: here an answer that does not get out is noted. After a crash the store knows it."""
        round_.heard(member.id)
        round_.tell_lost(member.id, now(), is_unasked=False)
        begun = now()
        if not spoken.begin(member.id, stamp, sent_at, begun):
            return
        knew = spoken.knew(member.id, sent_at, round_.unclear(member.id, begun))
        try:
            for reply in answers(knew, member, msg, sent_at):
                round_.send_answer(member.id, reply, now())
        except Exception:
            may_repeat = isinstance(msg, Refused) or chat.may_repeat(msg.text, wall_clock())
            spoken.lost(member.id, begun, now(), may_repeat=may_repeat)
            raise
        round_.named(member.id, knew.named, begun)
        spoken.answered(member.id, begun, now())

    def answers(knew: late.Knew, member: Member, msg: Inbound, sent_at: int) -> Iterator[Outbound]:
        round_.before_message(now())
        at = wall_clock()
        above = late.above(sent_at, at)
        if isinstance(msg, Refused):
            yield Outbound(msg.sender, above + msg.reply)
            return
        instead = late.other_day(sent_at, at, is_answer=chat.is_bare_answer(msg.text))
        if instead is not None and not feedback.is_clear(msg.text, int(at.timestamp())):  # there is no day in that
            yield Outbound(msg.sender, instead)
            return

        def send_first(first: Outbound) -> None:
            round_.send_answer(member.id, replace(first, text=above + first.text), now())

        send_now = notify.reply_now(send_first, msg.sender)
        for reply in chat.respond(conn, member.id, msg, at, engine=engine, send_now=send_now, knew=knew):
            yield replace(reply, text=above + reply.text)
            above = ""  # once, also if the first message only says who is speaking

    return tick, respond


def looks_ahead(conn: sqlite3.Connection) -> Callable[[Callable[[], bool]], None]:
    """What moss does when nobody waits: the small model on the device sees the texts that may go to Claude beside
    another one some day, one after the other: first what both parents have open, and of that the proposals. Without the
    model it does nothing."""
    looked, before, begun = -LOOK_AGAIN, -1, monotonic()
    open_list: tuple[str, ...] = ()
    stored: tuple[str, ...] = ()
    is_complete = False

    def idle(is_waited_for: Callable[[], bool]) -> None:
        nonlocal looked, before, open_list, stored, is_complete
        model, now = local.here(), int(wall_clock().timestamp())
        if not model.is_set_up():
            return
        if conn.total_changes != before or monotonic() - looked >= LOOK_AGAIN:
            looked, before = monotonic(), conn.total_changes
            members = [member for member, is_active in parents(conn).items() if is_active]
            proposals, others = _open_list(conn, members, now)
            open_list = tuple(one for one in dict.fromkeys((*proposals, *others)) if one)
            more = [*thinking.typed_texts(conn, memory.SHARED, now)]
            for member in members:
                more += [*thinking.typed_texts(conn, member, now), *chat_match.typed_texts(conn, member, now)]
            stored = (*open_list, *more)
            model.recall(stored)
            model.see_next(proposals, is_talk=False)
            model.see_later((*others, *more))
        end = monotonic() + AT_ONCE
        while not is_waited_for() and model.idle(is_waited_for) and monotonic() < end:
            pass
        if not is_complete and model.has_seen(*open_list):
            is_complete = True
            say(SEEN.format(texts=len(open_list), seconds=int(monotonic() - begun)))
        model.keep(stored)

    return idle


def _open_list(conn: sqlite3.Connection, members: Iterable[int], now: int) -> tuple[list[str], list[str]]:
    """The texts of all that `talk` can list for these parents: of the proposals, and of the rest."""
    proposals, others = list[str](), list[str]()
    for member in members:
        try:
            desk = operations.desk(conn, member, now)
        except ValueError, TypeError, brain.Damaged:  # then Claude is not asked for this parent either
            continue
        for thing, texts in chat.things_to_see(desk):
            (proposals if thing.kind == "proposal" else others).extend(texts)
    return proposals, others


def echo_back(member: Member, msg: Inbound) -> list[Outbound]:
    return [Outbound(msg.sender, msg.reply if isinstance(msg, Refused) else msg.text)]


def signal_channel() -> SignalChannel:
    return SignalChannel(partial(open_bridge, Path(SOCKET).expanduser()), lambda line: say(f"moss: {line}"))


def echo(db: str) -> int:
    """Signal, to try the way there and back: a registered parent gets their own text. No reminders, no Claude."""
    try:
        conn = open_store(Path(db), create=False)
    except StoreError as exc:
        say(f"moss: {exc}")
        return 3
    channel = signal_channel()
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
    if args.alive is not None and (args.channel != "signal" or args.echo):
        parser.error("--alive goes with --channel signal and without --echo")
    if args.alive is not None and is_taken(args.alive, Path(args.db)):
        parser.error("--alive names a file that moss must not replace")
    try:
        if not args.echo:
            words.load()  # a damaged list refuses the start, not the first message; the error names only the file
        with only_moss(Path(args.db)):
            return echo(args.db) if args.echo else start(args)
    except (StoreError, words.WordListError) as exc:
        print(f"moss: {exc}", file=sys.stderr)
        return 3


def start(args: argparse.Namespace) -> int:
    conn = open_store(Path(args.db), create=False)
    on_signal = args.channel == SIGNAL
    try:
        if has_active(conn, SIGNAL) != on_signal:  # one parent, one channel: else what is private shows up in the other
            say(NOT_ON_SIGNAL if on_signal else ON_SIGNAL)
            return 3
        channel: ChannelAdapter
        if on_signal:
            channel = bridge = signal_channel()
            bridge.start()
        else:
            sys.stdin.reconfigure(errors="replace")  # type: ignore[union-attr]
            sys.stdout.reconfigure(errors="replace")  # type: ignore[union-attr]
            channel = CliChannel()
        seen = Path(args.db).with_name(f"{Path(args.db).name}.gesehen")
        local.use(local.Model(Path(local.SOCKET).expanduser(), kept=seen))
        engine = access.open_engine(say, wall_clock, hashed) if args.llm else None
        name, only = (SIGNAL, None) if on_signal else (CLI_LOCAL.channel, CLI_LOCAL.id)
        about_copies = () if args.copies is None else (Watch(args.copies).wrong,)
        tick, respond = connect(conn, channel, engine, name, only, *about_copies)
        if on_signal:
            if args.alive is not None:
                tick = after(tick, conn, bridge.is_connected, args.alive, wall_clock)
            say(RUNNING)
        rc = run(
            channel,
            member_for=partial(member_for, conn),
            audit=partial(record, conn),
            tick=tick,
            interval=TICK_SECONDS,
            respond=respond,
            idle=looks_ahead(conn),
        )
    except SignalError as exc:
        say(f"moss: {exc}")
        return 3
    except KeyboardInterrupt:
        if not on_signal:
            raise
        return 0
    finally:
        conn.close()
    if rc == 1:
        # Python docs, SIGPIPE note: keep interpreter shutdown from flushing into the dead pipe.
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
    return rc


if __name__ == "__main__":
    sys.exit(main())
