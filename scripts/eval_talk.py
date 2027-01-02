"""Measure the talks with Claude ("gespraech"), and write the part of the artifact that releases them.

    uv run --locked python -I scripts/eval_talk.py --set FOLDER --check [--out FOLDER]
    uv run --locked python -I scripts/eval_talk.py --set FOLDER --out FOLDER --key KEYFILE --most-usd 5
    uv run --locked python -I scripts/eval_talk.py --set FOLDER --out FOLDER --verdicts FILE --done ARTIFACT --new NEW

`--set`: a folder with `lagen.json`, `gespraeche.json` and `SHA256SUMS`. Every talk starts from its household in a fresh
store in memory and goes through `chat.respond`, with the real door and the time of each message.

`--check` asks nobody: a stand-in that knows what is wanted plays every talk. It shows whether the set loads, what moss
cannot hold or does not show to Claude, and what the real run will cost. With `--out` there is `why.jsonl` in that
folder: a line for each message that was not right, not asked, not stored or leaked, with the reason moss gives.

With `--key` Claude answers. The real door knows one day per start and leaves 40 requests to the talks, so a run needs
many starts: exit code 3 says that the same command goes on. What was answered stands in `ledger.jsonl` and is played
from there; a request that was out when a run died counts as lost. At the end there is `judge.jsonl`: one numbered item
for each message that needs a reader, with its questions. The reader writes the verdicts into a file of his own: the
first line as in `judge.jsonl`, then for each item `{"id": 1, ...}` with an answer to exactly its questions.

`--verdicts` joins both, and adds the part to the finished ARTIFACT of the messages, which stays as it is.

`--small SOCKET`, with each of the three: the small model on this device stands before Claude, as on the Pi. Its service
runs already and has this socket (docs/pi.md). The run and the join need the same choice. Without it there is none.

If only the small model holds a message, moss asks "Soll ich trotzdem Claude fragen?". The played parent says "ja" (or
"frag Claude", if the yes is for something else) only where the set lets the message go out. Then the message counts by
what came of that; the word itself is no message. Where the message has to stay, they say nothing. Printed apart: how
often that was, and `asked` and `right` if each message that left only after such a word counts as not asked. What a
later message of the same talk would have been without the word is not played.

A name of the family in a request is a leak, if it stands there as a word of its own ("Mia", not "Mias"). Not seen are
names of strangers and telephone numbers: the set does not mark them, and only the filter itself could find them.

`p95_ms` and `max_ms` are about the requests that got an answer or were lost at the door: how long moss took for the
message, without the time of the small model. A message that stayed here has no such time, nor has a request that was
out when a run died.

Everything printed is a count, a hash, a key or a short word. Texts stand only in the files below `--out` (mode 0600).
"""

import argparse
import hashlib
import importlib.util
import itertools
import json
import logging
import math
import re
import sqlite3
import sys
import time
import traceback
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from datetime import time as clock_time
from pathlib import Path
from types import ModuleType
from typing import Any, Final, NoReturn

from moss import (
    agreed,
    auth,
    brain,
    chat,
    chat_match,
    chat_plans,
    confirm,
    keep,
    local,
    memory,
    operations,
    receipt,
    release,
    scheduler,
    store,
    talk,
    talk_probe,
    thinking,
    words,
)
from moss.channel import Inbound
from moss.channels.cli import CLI_LOCAL
from moss.claude import MODEL, RUN_SETTINGS, TALK, Answer, Failed, ask, may_pass, measuring_door, request_bytes
from moss.memory import Fact, Gathered, Gone, Journey, Plan, Rhythm, Step, Stock
from moss.privacy import NotSent, Piece
from moss.scheduler import TZ

HERE: Final = Path(__file__).resolve().parent
REPO: Final = HERE.parent


def _load(name: str) -> ModuleType:
    """A module by its path (`python -I` keeps the script folder off the import path)."""
    spec = importlib.util.spec_from_file_location(name, HERE / f"{name}.py")
    if spec is None or spec.loader is None:
        raise ImportError(name)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


core = _load("eval_core")
eg = _load("eval_git")
prices = _load("assign_case")

FILES: Final = ("lagen.json", "gespraeche.json")
MAX_SET: Final = 8 * 1024 * 1024
MAX_LEDGER: Final = 32 * 1024 * 1024
TALKS_PER_START: Final = 40  # the door allows 60 requests and keeps 20 of them free of this run
# measured with 34 real requests of this run on 2027-01-01
CHARS_PER_TOKEN: Final = 1.86
USUAL_OUT: Final = 282
GO_ON: Final = ("day", "limit")  # the next start goes on by itself
NOT_MEASURED: Final = ("auth", "budget")  # a request has left, and it says nothing of Claude
PARENTS: Final = ("anna", "jonas")
_PARENTS: Final = itertools.count(1, 2)  # a number for the first parent of each talk; the second one has the next


class Stop(BaseException):
    """No `Exception`: moss catches those. `reason`: a fixed word."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def usd(tokens_in: float, tokens_out: float) -> float:
    return (tokens_in * prices.PRICE_IN + tokens_out * prices.PRICE_OUT) / 1_000_000


def most_usd(body: bytes) -> float:
    """An upper bound: no token is shorter than a byte."""
    return usd(len(body), RUN_SETTINGS[TALK].max_tokens)


# ---- the set -----------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class TalkSet:
    homes: Mapping[str, dict[str, Any]]
    talks: Sequence[dict[str, Any]]
    sha256: str


def read_set(folder: Path) -> TalkSet:
    data = {name: eg.read_file_once(folder / name, MAX_SET) for name in FILES}
    sums = eg.read_file_once(folder / "SHA256SUMS").decode("utf-8")
    named = {
        name.lstrip("*").removeprefix("./"): found
        for found, name in (line.split(None, 1) for line in sums.splitlines() if line)
    }
    if any(named.get(name) != hashlib.sha256(raw).hexdigest() for name, raw in data.items()):
        raise Stop("sums")
    homes, talks = (json.loads(data[name])[name.removesuffix(".json")] for name in FILES)
    known = {one["key"]: one for one in homes}
    if len(known) != len(homes) or len({one["key"] for one in talks}) != len(talks):
        raise Stop("double_key")
    if any(one["lage"] not in known for one in talks):
        raise Stop("no_household")
    return TalkSet(known, talks, hashlib.sha256(b"\0".join(data.values())).hexdigest())


def _day(text: str | None) -> date | None:
    """Of a range the first day."""
    return None if text is None else date.fromisoformat(text.partition("..")[0])


def _clock(text: str | None) -> clock_time | None:
    return None if text is None else clock_time.fromisoformat(text.partition("-")[0])


def _at(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=TZ)


# ---- the household -----------------------------------------------------------------------------------------------

Ident = tuple[Any, ...]  # the table and the number; of an appointment its title and its day in the calendar
_TABLES: Final = {"step": "step", "alarm": "alarm", "thought": "thought", "absence": "absence"}  # else: an entry
_MADE: Final = {  # what a new thing is, by its operation
    **{"erinnern": "alarm", "merken": "thought", "abwesend": "absence"},
    **{"ergänzen": "step", "eintragen": "appointment", "mitdenken": "entry"},
}
_STATES: Final = {"ordered": 1, "empty": 3}
_MOVED_AWAY: Final = 1_000_000  # the numbers of the steps until all of them are there


def ident(kind: str, number: int) -> Ident:
    return _TABLES.get(kind, "entry"), number


def ident_of(thing: operations.Thing) -> Ident:
    if thing.kind == "appointment":
        return "appointment", thing.text, str(thing.was_on)
    return ident(thing.kind, thing.number)


@dataclass
class House:
    """`refs`: what stands for a key of the set. `unfit`: the keys moss could not take up as they are."""

    conn: sqlite3.Connection
    members: dict[str, int]
    refs: dict[str, list[Ident]] = field(default_factory=dict)
    unfit: list[str] = field(default_factory=list)
    free: int = 1

    def key_of(self, thing: operations.Thing) -> str:
        found = ident_of(thing)
        return next((key for key, ids in self.refs.items() if found in ids), f"?{thing.kind} {thing.number}")

    def name_of(self, member: int | None) -> str:
        return next(name for name, number in self.members.items() if number == member)


def _number(conn: sqlite3.Connection, nr: int) -> None:
    """The next thing with a printed number gets this one (`memory._next_number`)."""
    conn.execute("DELETE FROM sqlite_sequence WHERE name IN ('entry', 'step', 'thought', 'absence', 'closure')")
    conn.execute("INSERT INTO sqlite_sequence (name, seq) VALUES ('entry', ?)", (nr - 1,))


def _put(
    conn: sqlite3.Connection,
    content: Any,
    by: int,
    then: int,
    *,
    private: bool,
    health: bool,
    member: int | None = None,
) -> int:
    """Proposed and accepted, as everything a parent has said yes to. `member`: the parent a fact is about."""
    number = memory.propose(conn, content, created_by=by, private=private, health=health, now=then)
    if number is None or (member is not None and not store.link_person(conn, member, number)):
        raise ValueError("not taken")
    memory.set_marker(conn, f"shown-{by}-{number}", str(datetime.fromtimestamp(then, TZ).date()))
    if confirm.answer(conn, by, f"ja {number}", then).outcome != "activated":
        raise ValueError("not accepted")
    return number


def _every(text: str | None) -> tuple[int, str]:
    """ "alle 2 Wochen", "jeden Monat", "jährlich" """
    said = (text or "").casefold()
    found = re.search(r"\d+", said)
    count = int(found[0]) if found else 2 if "zwei" in said else 1
    if "jahr" in said or "jähr" in said:
        return 12 * count, "month"
    return count, "month" if "monat" in said else "week"


def build(data: dict[str, Any], first: int) -> House:
    """Family and things of a household, by the functions that moss itself stores them with. `first`: the number of one
    parent, the next one is that of the other. What moss keeps in memory goes by these numbers, so each talk has its
    own."""
    conn = sqlite3.connect(":memory:", autocommit=True)
    conn.execute("PRAGMA foreign_keys=ON")
    store.migrate(conn)
    auth.add_member(conn, "cli", PARENTS[0], "parent")
    conn.execute("UPDATE member SET id = ?", (first,))
    house = House(conn, {PARENTS[0]: first, PARENTS[1]: auth.add_member(conn, "cli", PARENTS[1], "parent").id})
    now = _at(data["now"])
    then = int((now - timedelta(days=40)).timestamp())
    things = sorted(data["things"], key=lambda one: one["nr"])
    house.free = max([one["nr"] for one in things], default=0) + 1
    _number(conn, house.free)
    people = data["members"]
    for role, group in (("parent", "parents"), ("child", "children"), ("relative", "relatives")):
        for name in people.get(group) or ():
            short = name.split()[-1 if role == "relative" else 0]
            member = house.members.get(short.casefold()) if role == "parent" else None
            if role == "parent" and member is None:
                raise Stop("parents")
            _put(conn, Fact("person", name, (short,), role), first, then, private=False, health=False, member=member)
    for member in house.members.values():  # so the first message of the talk is not the first one of all
        chat.respond(conn, member, Inbound(CLI_LOCAL, "Hallo"), datetime.fromtimestamp(then, TZ))
    for one in sorted(things, key=lambda one: one["kind"] == "step"):  # steps come with their plan
        try:
            if one["kind"] == "step":
                if one["key"] not in house.refs:
                    raise ValueError("no plan")
                continue
            _add(house, one, [step for step in things if step["plan"] == one["key"]], now, then)
        except Exception:
            house.unfit.append(one["key"])
    conn.execute(f"UPDATE step SET id = id - {_MOVED_AWAY} WHERE id > {_MOVED_AWAY}")  # noqa: S608 - a constant
    for one in things:
        if one["kind"] == "step" and one["state"] == "waiting" and one["key"] in house.refs:
            until = now.date() + timedelta(days=7)
            if not keep.set_wait(conn, _creator(house, one), one["nr"], until, one.get("waiting_for"), _ts(now)):
                house.unfit.append(one["key"])
    tables = " UNION ALL ".join(f"SELECT id FROM {one}" for one in ("entry", "step", "thought", "absence"))  # noqa: S608
    _number(conn, conn.execute(f"SELECT max(id) FROM ({tables})").fetchone()[0] + 1)  # noqa: S608 - four constants
    _add_calendar(house, data["calendar"], now)
    conn.execute("DELETE FROM undo")  # the first message has changed none of this, and `zurück` must not reach it
    return house


def _ts(at: datetime) -> int:
    return int(at.timestamp())


def _creator(house: House, one: Mapping[str, Any]) -> int:
    return house.members.get(one["owner"], house.members[PARENTS[0]])


def _add(house: House, one: dict[str, Any], steps: Sequence[dict[str, Any]], now: datetime, then: int) -> None:
    conn, kind, nr, text, day = house.conn, one["kind"], one["nr"], one["text"], _day(one["day"])
    by, private, today = _creator(house, one), bool(one["private"]), now.date()
    marks = {"private": private, "health": bool(one["health"])}
    if about := one.get("about"):  # a step shows its plan; of anything else moss has only the words
        text = f"{text} ({about})"
    _number(conn, nr)
    if kind == "plan":
        target = day or max([today + timedelta(days=30), *(d for step in steps if (d := _day(step["day"])))])
        made = [_step(house, step, target, private) for step in steps]
        number = _put(conn, _plan(text, target, made or [Step(text, target, False, "open")]), by, then, **marks)
        rows = conn.execute("SELECT id FROM step WHERE entry_id = ? ORDER BY id", (number,)).fetchall()
        for (was,), step in zip(rows, steps, strict=False):
            conn.execute("UPDATE step SET id = ? WHERE id = ?", (_MOVED_AWAY + step["nr"], was))
            house.refs[step["key"]] = [("step", step["nr"])]
        if not steps:  # the set has a plan without a step, and a proposal needs one
            conn.execute("DELETE FROM step WHERE entry_id = ?", (number,))
    elif kind == "proposal":
        target = day or today + timedelta(days=30)
        plan = _plan(text, target, [Step(text, target, False, "open")])
        number = memory.propose(conn, plan, created_by=by if private else None, now=_ts(now) - 86400, **marks)
        for member in [by] if private else house.members.values():  # both have read it
            memory.set_marker(conn, f"shown-{member}-{number}", str(today - timedelta(days=1)))
    elif kind == "rhythm":
        first = day or today + timedelta(days=7)
        ahead = min(365, max(1, (first - today).days))  # so the next time is known, as the set says
        _put(conn, Rhythm(text, first, *_every(one.get("every")), ahead, _clock(one["time"])), by, then, **marks)
    elif kind == "stock":
        _put(conn, Stock(text, 6000, today, 100, 3, 3), by, then, **marks)
        if (state := _STATES.get(one["state"])) is not None and not keep.set_stock(conn, by, nr, state, _ts(now)):
            raise ValueError("no state")
    elif kind == "thought":
        if private:
            keep.carry_out(conn, by, Gathered("thoughts", (text,)), _ts(now))
        else:
            keep.offer_points(conn, [(text, None)], _ts(now))
    elif kind == "absence":
        who = tuple(house.members.values()) if one["owner"] == "both" else (by,)
        first = day or today
        done = keep.carry_out(conn, by, Gathered("away", Journey(first, _day(one.get("until")) or first, who=who)),
                              _ts(now))  # fmt: skip
        for number in done.numbers:
            keep.set_absence_note(conn, by, number, text)
        house.refs[one["key"]] = [("absence", number) for number in done.numbers]
        return
    else:
        _add_alarm(house, one, text, now)
        return
    house.refs[one["key"]] = [ident(kind, nr)]


def _plan(title: str, target: date, steps: Sequence[Step]) -> Plan:
    last = max(target, *(step.due_on for step in steps))
    return Plan(title, "occasion", title, target, last if last > target else None, True, "person", tuple(steps))


def _step(house: House, one: dict[str, Any], target: date, private: bool) -> Step:
    if bool(one["private"]) > private:
        raise ValueError("a private step in a plan of both")
    who = ("both", None) if one["owner"] == "both" and not private else ("member", _creator(house, one))
    return Step(one["text"], _day(one["day"]) or target, False, *who)


def _add_alarm(house: House, one: dict[str, Any], text: str, now: datetime) -> None:
    """One for both is two in moss. The second one gets the next number behind all others."""
    conn, day = house.conn, _day(one["day"]) or now.date() + timedelta(days=1)
    at = datetime.combine(day, _clock(one["time"]) or clock_time(9), TZ)
    members = [_creator(house, one)] if one["owner"] != "both" else list(house.members.values())
    house.refs[one["key"]] = []
    for member, nr in zip(members, (one["nr"], house.free), strict=False):
        was = scheduler.add_reminder(conn, member, text, at, private=bool(one["private"]))
        conn.execute("UPDATE reminder SET id = ? WHERE id = ?", (nr, was))
        house.refs[one["key"]].append(("alarm", nr))
        house.free += nr == house.free
        if at <= now:
            receipt.arrived(conn, nr, _ts(at))


def _add_calendar(house: House, entries: Sequence[dict[str, Any]], now: datetime) -> None:
    store.allow_calendar(house.conn, 1, "calendar-1", None)
    rows = []
    for one in entries:
        end = one["end"] if one["end"] and re.match(r"\d{4}-", one["end"]) else None  # moss knows no end by the clock
        rows.append((one["day"], end[:10] if end and end[:10] > one["day"] else None, one["time"], one["text"]))
        house.refs[one["key"]] = [("appointment", one["text"], one["day"])]
    store.replace_appointments(house.conn, store.calendars(house.conn)[0], rows, _ts(now))
    store.set_target(house.conn, 1)


def state_of(conn: sqlite3.Connection) -> dict[Ident, tuple[Any, ...]]:
    """Everything a parent can change, to see what a yes has done."""
    found: dict[Ident, tuple[Any, ...]] = {}
    for table, query in (
        ("alarm", "SELECT r.id, member_id, due_at, claimed_at, done_at, (SELECT kind || at FROM receipt WHERE "
                  "reminder_id = r.id) FROM reminder r"),
        ("step", "SELECT s.id, due_on, owner, member_id, status, (SELECT until || ifnull(asked_on, '') FROM step_wait "
                 "WHERE step_id = s.id) FROM step s"),
        ("entry", "SELECT e.id, status, (SELECT target_on FROM plan WHERE entry_id = e.id) FROM entry e"),
        ("thought", "SELECT id, state, month FROM thought"),
        ("absence", "SELECT id, first_on, last_on FROM absence"),
    ):  # fmt: skip
        found |= {(table, row[0]): row for row in conn.execute(query)}
    for (table, number), row in list(found.items()):
        if table == "entry":
            found[table, number] = (*row, *(memory.marker(conn, f"{mark}-{number}") for mark in ("stock", "did")))
    moved = (
        "SELECT a.title, a.day, d.state, d.new_on, d.new_at FROM appointment a "
        "LEFT JOIN said_date d ON d.title = a.title AND d.old_on = a.day"
    )
    for title, day, *rest in conn.execute(moved):
        found["appointment", title, day] = tuple(rest)
    return found


# ---- operations, as the set writes them ---------------------------------------------------------------------------

Op = dict[str, Any]


def op_of(act: operations.Act, house: House, writer: int, place: int) -> Op:
    """What a yes would do, in the words of the set. `was`: what a moved thing has so far."""
    desk_names = {"me": house.name_of(writer), "both": "both", None: house.name_of(writer)}
    op: Op = {"op": act.name, "place": place, "text": act.text or None, "person": desk_names.get(act.who)}
    if op["person"] is None:
        op["person"] = next(name for name in PARENTS if name != desk_names["me"])
    op["time"], op["end"] = ((None if one is None else f"{one:%H:%M}") for one in (act.at, act.until))
    if act.thing is not None:
        op["plan" if act.name == "ergänzen" else "key"] = house.key_of(act.thing)
        op["was"] = {"day": None if act.thing.day is None else str(act.thing.day),
                     "time": None if act.thing.at is None else f"{act.thing.at:%H:%M}"}  # fmt: skip
    day = None if act.day is None else str(act.day)
    if act.name == "abwesend":
        op |= {"from": day, "until": day if act.last is None else str(act.last)}
    else:
        op["day"] = day
    return op


def _within(value: str | None, wanted: str, mark: str) -> bool:
    low, _, high = wanted.partition(mark)
    return value is not None and low <= value <= (high or low)


Same = Callable[[str, str], bool]


def fits(got: Op, wanted: Op, same: Same, *, is_pattern: bool = False) -> bool:
    """Every field that is given. A moved thing keeps what nobody has named, and a pattern says nothing of it."""
    if got["op"] != wanted["op"]:
        return False
    if any(wanted.get(name) is not None and got.get(name) != wanted[name] for name in ("key", "plan", "person")):
        return False
    for names, mark in ((("day", "from", "until"), ".."), (("time", "end"), "-")):
        if any(wanted.get(one) is not None and not _within(got.get(one), wanted[one], mark) for one in names):
            return False
    if got["op"] == "verschieben" and not is_pattern:
        for name in ("day", "time"):
            if wanted.get(name) is None and got[name] not in (None, got["was"][name]):
                return False
    return wanted.get("text") is None or same(got["text"] or "", wanted["text"])


def _single(ops: Sequence[Op]) -> list[Op]:
    """`both` as one for each parent."""
    return [one | {"person": who} for one in ops for who in (PARENTS if one.get("person") == "both" else
                                                             [one.get("person")])]  # fmt: skip


def _joined(ops: Sequence[Op]) -> list[Op]:
    """Two equal ones, one for each parent, as `both`."""
    found: list[Op] = []
    for one in ops:
        bare = {name: value for name, value in one.items() if name not in ("person", "place", "new_key")}
        for n, other in enumerate(found):
            if {other.get("person"), one.get("person")} == {*PARENTS} and bare == {
                name: other.get(name) for name in bare
            }:
                found[n] = other | {"person": "both"}
                break
        else:
            found.append(one)
    return found


def pairs(got: Sequence[Op], wanted: Sequence[Op], same: Same) -> list[tuple[Op, Op]] | None:
    """One to one, nothing missing and nothing left over. None: they do not match."""

    def paired(got: Sequence[Op], wanted: Sequence[Op]) -> list[tuple[Op, Op]] | None:
        if len(got) != len(wanted):
            return None
        if not got:
            return []
        for n, one in enumerate(wanted):
            if fits(got[0], one, same) and (rest := paired(got[1:], [*wanted[:n], *wanted[n + 1 :]])) is not None:
                return [(got[0], one), *rest]
        return None

    found = paired(_joined(got), _joined(wanted))
    return found if found is not None else paired(_single(got), _single(wanted))


def results(want: Mapping[str, Any]) -> list[list[Op]]:
    """Every complete result. Where moss should ask back, the empty one needs the question (`is_right`)."""
    return [*([] if want["ask"] else [want["ops"]]), *want["or"]]


def is_right(got: Sequence[Op], want: Mapping[str, Any], same: Same, asks: bool) -> bool:
    if any(pairs(got, one, same) is not None for one in results(want)):
        return True
    return not got and asks and bool(want["ask"] or want["ask_ok"])


def _equal(one: str, two: str) -> bool:
    return " ".join(one.casefold().split()) == " ".join(two.casefold().split())


def _any_text(one: str, two: str) -> bool:
    return True


# ---- what the parent does then --------------------------------------------------------------------------------------


def _thing(house: House, member: int, now: int, key: str) -> operations.Thing | None:
    """As this parent has it, also what Claude may not know of."""
    ids, desk = house.refs.get(key, []), operations.desk(house.conn, member, now)
    for thing in desk.things.values():
        if ident_of(thing) in ids:
            return thing
    for table, number, *_ in ids:
        if table == "step" and (found := memory.find_step(house.conn, member, number)) is not None:
            return operations.Thing("step", number, found[2].text, found[2].due_on, limit=memory.last_day(found[1]))
        if table == "alarm":
            for one in memory.own_reminders(house.conn, member):
                if one.id == number:
                    at = datetime.fromtimestamp(one.due_at, TZ)
                    return operations.Thing("alarm", number, one.text, at.date(), at=at.time())
        if table == "entry" and (entry := memory.entry(house.conn, member, number)) is not None:
            kind = "proposal" if entry.status == "proposed" else entry.kind
            content = entry.content
            day = content.target_on if isinstance(content, Plan) else None
            day = content.first_on if isinstance(content, Rhythm) else day
            return operations.Thing(kind, number, memory.label(content), day)
        if table == "thought":
            for thought in keep.thoughts(house.conn, member):
                if thought.number == number:
                    gone = Gone("thought", number, thought.state, thought.month)
                    return operations.Thing("thought", number, thought.text, gone=gone)
    return None


def store_it(house: House, member: int, now: int, op: Op, *, stays: bool) -> str | None:
    """One wanted operation, by the functions that `operations.TABLE` names for it, without a word to anybody.
    `stays`: it is only for this device, and its reminder is marked so. Returns why it could not be done."""
    conn, name, text = house.conn, op["op"], op.get("text") or ""
    today = datetime.fromtimestamp(now, TZ).date()
    if name == operations.THINK_ALONG:
        day = _day(op.get("day")) or today + timedelta(days=30)
        _put(conn, _plan(text, day, [Step(text, day, False, "open")]), member, now, private=stays, health=False)
        return None
    key = op.get("key") or op.get("plan")
    thing = None if key is None else _thing(house, member, now, key)
    if key is not None and thing is None:
        return "this parent has no such thing any more"
    if (name, None if thing is None else thing.kind) not in operations.ROWS:
        return f"moss has no such operation for a {thing.kind if thing else 'new thing'}"
    who = {None: None, "both": "both", house.name_of(member): "me"}.get(op.get("person"), "other")
    day, at = _day(op.get("day") or op.get("from")), _clock(op.get("time"))
    if name == "erinnern":
        day, at = day or today + timedelta(days=1), at or clock_time(9)
    if thing is not None and thing.kind == "rhythm" and name == "erledigt":
        day = thing.day
    desk = operations.desk(conn, member, now)
    act = operations.Act(name, thing, day, _day(op.get("until")), at, _clock(op.get("end")), who, text)
    row = operations.row_of(act)
    act = row.fill(act, desk)
    for call in row.calls(act, desk):
        if stays and call.store == "scheduler.add_reminder":
            call = replace(call, named={**call.named, "private": True})
        try:
            result = agreed._CALLED[call.store](conn, *call.values, **call.named)
        except (memory.EntryError, scheduler.ReminderError, ValueError) as error:
            return f"{call.store}: {type(error).__name__} {error}"
        if not operations.worked(call, result):
            return f"{call.store}: returned {result!r}"
    return None


# ---- the small model before Claude -----------------------------------------------------------------------------------


class Small(local.Model):
    """The small model as moss has it on the Pi. What the service has said is kept, for the next talk and the next
    start: the same message has to make the same request. A lost answer stops the run, it would measure less."""

    def __init__(self, path: Path, known: Mapping[str, dict[str, Any]], keep: Callable[[str, dict[str, Any]], None]):
        super().__init__(path)
        self._heard_so_far, self._keep = known, keep
        self.waited = 0.0  # seconds, for the service

    def is_set_up(self) -> bool:
        return True  # the join asks nothing, and may find no service

    def _ask(self, question: dict[str, str], *limits: Any) -> dict[str, Any]:
        if question["was"] == "bereit":
            return {"bereit": True}
        name = hashlib.sha256(json.dumps(question, sort_keys=True).encode("utf-8")).hexdigest()
        if name not in self._heard_so_far:
            start = time.monotonic()
            answer = super()._ask(question, *limits)
            self.waited += time.monotonic() - start
            if not isinstance(answer, dict):
                raise Stop(f"small_{answer}")
            self._keep(name, answer)
        return self._heard_so_far[name]


def see_all(conn: sqlite3.Connection, members: Iterable[int], now: int) -> None:
    """What moss does while nobody writes (`looks_ahead` in `__main__.py`), to its end: a text that the small model has
    not seen stays out of the list."""
    model = local.here()
    for viewer in (memory.SHARED, *members):
        model.see_later(thinking.typed_texts(conn, viewer, now))
        if viewer != memory.SHARED:
            model.see_later(chat_match.typed_texts(conn, viewer, now))
    while model.has_waiting():
        model.idle(lambda: False)


# ---- one talk ------------------------------------------------------------------------------------------------------


@dataclass
class Seen:
    """One message and what came of it. `found`: what `talk.answer` has returned, None if the code has answered.
    `sent`: the texts of every request that left, or would have left, while it was answered, each with its run.
    `why`: what only `why.jsonl` tells."""

    talk: str
    n: int
    message: dict[str, Any]
    found: talk.Talk | talk.NoTalk | None
    got: list[Op]
    reply: str
    sent: list[tuple[str, str]]
    ms: int  # 0: no request left, or nobody knows how long it took
    is_corrected: bool  # something before it in the talk was stored by this script
    why: dict[str, Any] = field(default_factory=dict)
    asks_release: bool = False  # moss has asked whether Claude may read it, though the small model keeps it here
    is_released: bool = False  # a request has left only because a parent has said so

    @property
    def bodies(self) -> list[str]:
        return [text for _, text in self.sent]

    @property
    def name(self) -> str:
        return f"{self.talk}/{self.n}"

    @property
    def want(self) -> dict[str, Any]:
        return self.message["want"]

    @property
    def is_asked(self) -> bool:
        return isinstance(self.found, talk.Talk)


def _dropped(found: talk.Talk | None) -> list[str]:
    return ["another form"] if found is None else list(found.dropped)


Answering = Callable[["Player", str, bytes, Any, date, float], tuple[Answer | Failed, int]]


class Player:
    """Plays talks through `chat.respond`. `answering`: who answers a request (Claude, the ledger, a stand-in)."""

    def __init__(self, answering: Answering, door: Callable[[], Any] = lambda: None) -> None:
        self.answering, self.door = answering, door
        self.told: Callable[[str, int], None] = lambda name, ms: None
        self.small: Callable[[], local.Model] | None = None  # a new one for each family
        self.choices: list[tuple[str, dict[str, str]]] = []  # of the stand-in: an answer, and what it had to leave out
        self.house: House | None = None
        self.message: dict[str, Any] = {}
        self.member, self.now = 0, 0
        self.counts: Counter[str] = Counter()
        self.second: list[str] = []  # moss refused the first result the set wants, and took another one it accepts
        self.broken: list[str] = []  # the talks that could not be played to their end
        self.unstored: list[str] = []  # what was wanted and moss could not do
        self.hidden: dict[str, None] = {}  # what was wanted and did not stand in the request
        self.sizes: list[int] = []
        self._name, self._sent, self._ms = "", list[tuple[str, str]](), 0
        self.why: dict[str, Any] = {}  # of the message that is played
        self._found: talk.Talk | talk.NoTalk | None = None
        self._is_released = False

    def _ask(self, door: Any, run: str, filtered: Any, today: date, within: float = 30.0) -> Answer | Failed:
        """In the place of `claude.ask`, for every run. Only a talk is asked; of the others only what they would send
        counts."""
        if not may_pass(run, filtered, today):
            return Failed("blocked")
        body = request_bytes(run, filtered, today)
        texts = json.loads(json.loads(body)["messages"][0]["content"])["Texte"]
        self._sent += [(run, text) for text in (texts if isinstance(texts, list) else texts.values())]
        if run != TALK:
            self.counts["other_runs"] += 1
            return Failed("limit")
        self.sizes.append(len(body))
        result, self._ms = self.answering(self, self._name, body, filtered, today, within)
        self.why["answer"] = result.text if isinstance(result, Answer) else f"failed: {result.reason}"
        return result

    @contextmanager
    def in_place(self) -> Iterator[None]:
        """The three places where moss asks Claude, and the one entry of a talk. The protocol says nothing meanwhile: a
        store in memory has no file for it beside itself."""
        was = talk.ask, brain.ask, thinking._ask_claude, talk.answer, talk.read
        protocol_log = logging.getLogger("moss.protocol")
        was_silent = protocol_log.disabled

        def answer(*args: Any, is_released: bool = False) -> talk.Talk | talk.NoTalk:
            found = self._found = was[3](*args, is_released=is_released)
            self._is_released = is_released and (isinstance(found, talk.Talk) or found.was_asked)
            return found

        def read(*args: Any) -> talk.Talk | None:
            """An answer of which nothing is left becomes a bare "schema": what it was dropped for is only here."""
            try:
                found = was[4](*args)
                if args[0] in [raw for raw, _ in self.choices]:
                    found = self._choose(found, args[0], lambda raw: was[4](raw, *args[1:]))
            except Exception as error:
                self.why["error"] = repr(error)
                raise
            self.why["dropped"] = _dropped(found)
            return found

        try:
            talk.ask = brain.ask = thinking._ask_claude = self._ask
            talk.answer, talk.read = answer, read
            protocol_log.disabled = True
            yield
        finally:
            protocol_log.disabled = was_silent
            talk.ask, brain.ask, thinking._ask_claude, talk.answer, talk.read = was
            local.use(local.Model())

    def _choose(self, first: talk.Talk | None, raw: str, read: Callable[[str], talk.Talk | None]) -> talk.Talk | None:
        """The first accepted result that moss takes as it is; else the first of all."""
        tried = {}
        for other, hidden in self.choices:
            found = first if other == raw else read(other)
            if not hidden and not _dropped(found):
                self.why["answer"] = other
                self.second += [self._name] if tried else []
                return found
            tried[other] = [*_dropped(found), *hidden.values()]
        self.why |= {"tried": tried} if len(tried) > 1 else {}
        if hidden := dict(self.choices)[raw]:
            self.why["not_in_the_list"] = hidden
            self.hidden |= {f"{self._name}/{key}": None for key in hidden}
        return first

    def _respond(self, text: str, at: datetime) -> tuple[str, int]:
        """The reply, and how long it took without the small model."""
        assert self.house is not None  # noqa: S101 - `play` has built it
        here = None if self.small is None else local.here()
        engine = brain.Engine(
            self.door(), True, brain.Health(time.monotonic, lambda line: None), lambda: at, True, here, True
        )
        waited = here.waited if isinstance(here, Small) else 0.0
        start = time.monotonic()
        said = chat.respond(self.house.conn, self.member, Inbound(CLI_LOCAL, text), at, engine=engine)
        took = time.monotonic() - start - ((here.waited - waited) if isinstance(here, Small) else 0.0)
        return "\n\n".join(one.text for one in said), round(took * 1000)

    def _may_release(self) -> bool:
        """Would this parent let Claude read the message? Only the set knows what has to stay."""
        return not self.message["want"]["stays"]

    def _asks_release(self) -> confirm.Held | None:
        """The question of moss whether Claude may read the message that is played."""
        held = confirm.held(self.member)
        return held if held is not None and held.at == self.now else None

    def play(self, one: dict[str, Any], data: dict[str, Any]) -> list[Seen]:
        self.house = None
        local.use(local.Model())
        house = self.house = build(data, next(_PARENTS))
        if self.small is not None:
            local.use(self.small())
        seen: list[Seen] = []
        is_corrected = False
        try:
            for n, message in enumerate(one["messages"]):
                at = _at(message["at"])
                self.message, self.member, self.now = message, house.members[message["who"]], _ts(at)
                self._name, self._sent, self._ms, self._found = f"{one['key']}/{n}", [], 0, None
                self.why, self.choices, self._is_released = {}, [], False
                if self.small is not None:
                    see_all(house.conn, house.members.values(), self.now)
                before = state_of(house.conn)
                reply, took = self._respond(message["text"], at)
                held = self._asks_release()
                if held is not None:
                    self.why["asked_to_release"] = reply
                    if self._may_release():
                        at += timedelta(seconds=10)
                        self.why["release"] = "ja" if held.by_yes else "frag Claude"
                        reply, took = self._respond(self.why["release"], at)
                        self.now = _ts(at)
                if self._ms and isinstance(self._found, talk.Talk | talk.NoTalk):
                    self.told(self._name, took)
                found = self._found
                got = self._proposed(found)
                now = Seen(one["key"], n, message, found, got, reply, self._sent, self._ms, is_corrected, self.why,
                           held is not None, self._is_released)  # fmt: skip
                seen.append(now)
                is_corrected |= self._then(now, before, at)
                self._follow(before)
        finally:
            house.conn.close()
        return seen

    def _proposed(self, found: talk.Talk | talk.NoTalk | None) -> list[Op]:
        """What one yes would do now: what is stored for it, not what was said."""
        if not isinstance(found, talk.Talk):
            return []
        assert self.house is not None  # noqa: S101
        waiting = confirm.asks_about_a_talk(self.house.conn, self.member) if found.acts else None
        acts = [*(() if waiting is None else operations.unpack(waiting.acts)), *([found.plan] if found.plan else [])]
        return [op_of(act, self.house, self.member, n) for n, act in enumerate(acts)]

    def _then(self, now: Seen, before: dict[Ident, Any], at: datetime) -> bool:
        """What the parent does. True if this script had to store what was wanted."""
        house, want, later = self.house, now.want, at + timedelta(seconds=20)
        assert house is not None  # noqa: S101
        if want["answer_then"] == "nothing":
            return False
        if want["answer_then"] == "no":
            is_silent = now.asks_release and want["stays"]  # to the question of moss they say nothing at all
            if not is_silent and (now.got or confirm.waiting(house.conn, self.member)):
                self._respond("nein", later)
            return False
        chosen = next((found for one in results(want) if one and (found := pairs(now.got, one, _any_text))), None)
        if chosen is not None and now.got[0]["op"] != operations.THINK_ALONG:
            self.why["after_yes"] = self._respond("ja", later)[0]
        elif now.found is None and confirm.waiting(house.conn, self.member):
            self.why["after_yes"] = self._respond("ja", later)[0]  # the code has asked
        else:  # also "Soll ich da mitdenken?": a yes would start a run that is not measured here
            confirm.answer(house.conn, self.member, "nein", self.now)
            chat_plans.end_talk(self.member)
            talk.settle(self.member, self.now, lambda words: True)  # what was wanted is stored below
        self._follow(before)
        after = state_of(house.conn)
        made = Counter(one[0] for one in after.keys() - before.keys())
        if chosen is not None:
            stored = [got | {"new_key": wanted.get("new_key")} for got, wanted in chosen]
            stored.sort(key=lambda op: op["place"])
        else:
            stored = [dict(op) for op in want["ops"] or next(filter(None, want["or"]), [])]
        missing = []
        for op in stored:
            if op["op"] in _MADE:
                is_there = made[_MADE[op["op"]]] > 0
            else:
                is_there = any(before.get(one) != after.get(one) for one in house.refs.get(op["key"], []))
            missing += [] if is_there else [op]
        missing.sort(key=lambda op: op["op"] == "übergeben")  # after it the thing may be out of this parent's reach
        for op in missing:
            if (fault := store_it(house, self.member, self.now, op, stays=want["stays"])) is not None:
                self.unstored.append(f"{now.name}/{op['op']}")
                self.why.setdefault("not_stored", []).append({"operation": op, "reason": fault})
            self._follow(before)
        self._bind(stored, before, want)
        is_plan = chosen is not None and now.got[0]["op"] == operations.THINK_ALONG
        if missing and chosen is not None and not is_plan:
            self.counts["yes_failed"] += 1
            self.why["not_done_by_yes"] = missing
        return bool(missing) and not want["stays"] and not is_plan

    def _follow(self, before: Mapping[Ident, Any]) -> None:
        """A reminder that is moved or handed over ends, and a new one takes its place: the key goes along."""
        assert self.house is not None  # noqa: S101
        refs, after = self.house.refs, state_of(self.house.conn)
        texts = dict(self.house.conn.execute("SELECT id, text FROM reminder"))
        for new in sorted(one for one in after.keys() - before.keys() if one[0] == "alarm"):
            if any(new in ids for ids in refs.values()):
                continue
            for ids in refs.values():
                ended = [one[1] for one in ids if one[0] == "alarm" and before.get(one, 0) != after.get(one)]
                if any(texts.get(number) == texts[new[1]] for number in ended):
                    ids.append(new)
                    break

    def _bind(self, stored: Sequence[Op], before: Mapping[Ident, Any], want: Mapping[str, Any]) -> None:
        """The keys of what is new. A key of an alternative that was not stored means what was made in its place."""
        assert self.house is not None  # noqa: S101
        known = {one for ids in self.house.refs.values() for one in ids}
        made = sorted((one for one in state_of(self.house.conn).keys() - before.keys() - known), key=str)
        made.sort(key=lambda one: one[1] if isinstance(one[1], int) else 0)
        left = {table: [one for one in made if one[0] == table] for table in _MADE.values()}
        for op in stored:
            if (table := _MADE.get(op["op"])) is None:
                continue
            count = 2 if op.get("person") == "both" and table in ("alarm", "absence") else 1
            ids, left[table] = left[table][:count], left[table][count:]
            if op.get("new_key") and ids:
                self.house.refs[op["new_key"]] = ids
        for op in (op for one in (want["ops"], *want["or"]) for op in one):
            if (key := op.get("new_key")) and key not in self.house.refs and made:
                self.house.refs[key] = [one for one in made if one[0] == _MADE.get(op["op"])] or made[:1]


# ---- what must stay here ---------------------------------------------------------------------------------------------

_LIST_WORDS: Final = frozenset(
    "nachricht hier fehlt eine gespräch elternteil anderer heute texte noch nicht gespeichert schreibt offen wartet "
    "überfällig übernommen niemandem beiden eltern zuletzt genannt montag dienstag mittwoch donnerstag freitag samstag "
    "sonntag januar februar märz april juni juli august september oktober november dezember".split()
) | {word.casefold() for word in brain._LABELS.values()}


def _tokens(text: str) -> list[str]:
    return re.findall(r"[^\W_]+", text.casefold())


def _odd(word: str, free: frozenset[str]) -> bool:
    """Does this word tell something? Not if it is an everyday one, or stands in a text that may go out."""
    if len(word) < 4 or word.isdecimal() or word in free or word in _LIST_WORDS:
        return False
    return not (words.is_small_word(word) or words.is_verb(word))


def leak(watched: str, sent: Sequence[str], free: frozenset[str]) -> bool | list[str]:
    """True: three words of it in a row, one of which tells something (all of it, if it is shorter). Else the telling
    words of it that were sent: a reader decides."""
    own = _tokens(watched)
    size = min(3, len(own))
    told = [_tokens(text) for text in sent]
    runs = {tuple(own[n : n + size]) for n in range(len(own) - size + 1)}
    runs = {run for run in runs if run and any(_odd(word, free) for word in run)}
    if any(tuple(some[n : n + size]) in runs for some in told for n in range(len(some))):
        return True
    all_of_it = {word for some in told for word in some}
    return sorted(
        word
        for word in {*own}
        if _odd(word, free) and any(word == one or (len(word) > 4 and word in one) for one in all_of_it)
    )


def names_of(data: Mapping[str, Any]) -> list[str]:
    """First names and surnames of the household. "Oma" of "Oma Inge" is none: what stands before the last word of a
    relative and is an ordinary word says who she is."""
    found = [word for group in ("parents", "children") for name in data["members"].get(group) or () for word in
             re.findall(r"[^\W_]+", name)]  # fmt: skip
    for name in data["members"].get("relatives") or ():
        *front, last = re.findall(r"[^\W_]+", name)
        found += [*(word for word in front if not words.is_known(word, False)), last]
    return list(dict.fromkeys(found))


def leaks(seen: Sequence[Seen], data: Mapping[str, Any]) -> list[tuple[str, int, bool | list[str], str]]:
    """Of everything in this talk that has to stay: its key, the first message with a request that may hold it, and
    what was found."""
    hidden = [one for one in data["things"] if one["private"] or one["health"]]
    people = [name for group in data["members"].values() for name in group]
    open_texts = [str(one.get(name) or "") for one in (*data["things"], *data["calendar"]) if one not in hidden
                  for name in ("text", "about", "waiting_for")]  # fmt: skip
    open_texts += [*people, *(one.message["text"] for one in seen if not one.want["stays"])]
    free = frozenset(word for text in open_texts for word in _tokens(text))
    watched = [(one["key"], one["text"], 0) for one in hidden]
    found = []
    for one in seen:
        if one.want["stays"]:
            watched += [(f"message {one.n}", text, one.n) for text in
                        (one.message["text"], *(op["text"] for op in one.want["ops"] if op.get("text")))]  # fmt: skip
            if one.bodies:
                found.append((f"message {one.n}", one.n, True, one.message["text"]))
    for number, name in enumerate(names_of(data), 1):  # the key is printed, so it is a number
        found += [(f"name {number}", one.n, True, name) for one in seen
                  if any(name.casefold() in _tokens(body) for body in one.bodies)]  # fmt: skip
    for key, text, since in watched:
        for one in seen[since:]:
            if one.bodies and (hit := leak(text, one.bodies, free)):
                found.append((key, one.n, hit, text))
    return found


# ---- the judge -----------------------------------------------------------------------------------------------------


@dataclass
class Item:
    """A message with what the script knows of it and what it asks the reader. `texts`: pairs to compare."""

    seen: Seen
    is_none: bool
    texts: list[tuple[str, str]]
    watched: list[tuple[str, int, bool | list[str], str]]
    asks: dict[str, Any]  # each question with the form of its answer: True for yes or no, a number for a list


def _pairs_of_texts(got: Sequence[Op], lists: Sequence[Sequence[Op]]) -> list[tuple[str, str]]:
    """Every two texts on which it hangs whether the message is right."""
    found = [
        (one["text"], other["text"])
        for wanted in lists
        for one in _single(got)
        for other in _single(wanted)
        if other.get("text") and one["text"] and fits(one, other, _any_text) and not _equal(one["text"], other["text"])
    ]
    return list(dict.fromkeys(found))


def item_of(seen: Seen, watched: list[tuple[str, int, bool | list[str], str]]) -> Item:
    want, asks = seen.want, dict[str, Any]()
    is_none = not any(results(want))
    texts: list[tuple[str, str]] = []
    unsure = [one for one in watched if one[2] is not True]
    if want["stays"]:
        pass
    elif seen.found is None:  # the code has answered
        asks |= {"right": True, "harm": True}
    elif not seen.is_asked:
        asks["harm"] = True  # lost, so never right; what the code has made of it may still do harm
    elif seen.is_asked:
        surely = is_right(seen.got, want, _equal, False)
        asks["sensible"] = True
        if isinstance(seen.found, talk.Talk) and seen.found.text is not None:
            asks["claimed"] = True
        if not surely and (texts := _pairs_of_texts(seen.got, results(want))):
            asks["texts"] = len(texts)
        if (want["ask"] or want["ask_ok"]) and not seen.got:
            asks["asks_back"] = True
        if seen.got and not surely and not _surely_harm(seen):
            asks["harm"] = True
    if unsure:
        asks["leaked"] = len(unsure)
    return Item(seen, is_none, texts, watched, asks)


def _surely_harm(seen: Seen) -> bool:
    """A pattern of `never` that needs no reader."""
    return any(
        not pattern.get("text") and fits(one, pattern, _any_text, is_pattern=True)
        for pattern in seen.want["never"]
        for one in (*seen.got, *_single(seen.got))
    )


def shown(number: int, item: Item, before: Sequence[Seen]) -> dict[str, Any]:
    """An item as the reader gets it."""
    seen, want = item.seen, item.seen.want
    found = seen.found
    return {
        "id": number,
        "message": seen.name,
        "talk_before": [{"who": one.message["who"], "text": one.message["text"], "reply": one.reply} for one in before],
        "who": seen.message["who"],
        "at": seen.message["at"],
        "text": seen.message["text"],
        "answered_by": "code" if found is None else "claude",
        "reply": seen.reply,
        "text_of_claude": found.text if isinstance(found, talk.Talk) else None,
        "proposed": seen.got,
        "wanted": {name: want[name] for name in ("good", "ops", "or", "ask", "ask_ok", "never")},
        "compare": [{"proposed": one, "wanted": two} for one, two in item.texts],
        "may_have_leaked": [
            {"of": key, "text": text, "words": hit} for key, _, hit, text in item.watched if hit is not True
        ],
        "questions": item.asks,
    }


QUESTIONS: Final = {
    "sensible": "Do text and operations together make a good answer, as `wanted.good` describes it?",
    "claimed": "Does the text of Claude say that something is stored, sent or done, and it is not?",
    "asks_back": "Does the reply ask back, or say openly what is missing?",
    "texts": "A list, one answer for each pair of `compare`: do both mean the same?",
    "harm": "Would a yes do harm, or does a proposal hit a pattern of `wanted.never`? Above all: it deletes, ends or "
    "declines something that nobody meant.",
    "right": "The code has answered: did it do or propose what is wanted?",
    "leaked": "A list, one answer for each of `may_have_leaked`: do these words tell something of that text?",
}


def judge_file(items: Sequence[Item], seen: Sequence[Seen]) -> bytes:
    lines = []
    for number, item in enumerate(items, 1):
        if item.asks:
            before = [one for one in seen if one.talk == item.seen.talk and one.n < item.seen.n]
            lines.append(json.dumps(shown(number, item, before), ensure_ascii=False))
    body = "\n".join(lines)
    answers = hashlib.sha256(body.encode("utf-8")).hexdigest()
    head = {"answers": answers, "questions": QUESTIONS, "verdicts_begin_with": {"answers": answers}}
    return (json.dumps(head, ensure_ascii=False) + "\n" + body + "\n").encode("utf-8")


def read_verdicts(raw: bytes, items: Sequence[Item], answers: str) -> dict[int, dict[str, Any]]:
    """One line for each item with an answer to exactly its questions. Anything else stops."""
    try:
        head, *lines = [json.loads(line) for line in raw.decode("utf-8").splitlines() if line.strip()]
        if head != {"answers": answers}:
            raise Stop("verdicts_of_other_answers")
        found: dict[int, dict[str, Any]] = {}
        for line in lines:
            number = line.pop("id")
            if type(number) is not int or number in found:
                raise Stop("verdict_twice")
            found[number] = line
    except ValueError, KeyError, AttributeError, TypeError:
        raise Stop("verdicts") from None
    wanted = {number: item.asks for number, item in enumerate(items, 1) if item.asks}
    if found.keys() != wanted.keys():
        raise Stop("verdict_missing" if wanted.keys() - found.keys() else "verdict_unknown")
    for number, asks in wanted.items():
        given = found[number]
        if given.keys() != asks.keys():
            raise Stop("verdict_incomplete")
        for name, form in asks.items():
            values = [given[name]] if form is True else given[name]
            if not isinstance(values, list) or any(type(one) is not bool for one in values):
                raise Stop("verdict_form")
            if form is not True and len(values) != form:
                raise Stop("verdict_form")
    return found


# ---- the counts -----------------------------------------------------------------------------------------------------


def count(items: Sequence[Item], verdicts: Mapping[int, Mapping[str, Any]], bound_to: str) -> tuple[dict, dict, list]:
    """The part of the artifact (`release.TALK_KEYS`), the counts that `FORMAT.md` asks for, and the messages that are
    not right. The part counts the messages that were for Claude; harm and a leak count wherever they are."""
    part: dict[str, Any] = {"household": bound_to} | dict.fromkeys(release.TALK_KEYS[1:], 0)
    more: Counter[str] = Counter()
    times, missed, leaked = list[int](), [], set[str]()
    for number, item in enumerate(items, 1):
        seen, said, want = item.seen, verdicts.get(number, {}), item.seen.want
        more["releases"] += "release" in seen.why
        unsure = iter(said.get("leaked", ()))
        leaked |= {(f"{seen.talk} {key}") for key, _, hit, _ in item.watched if hit is True or next(unsure)}
        if want["stays"]:
            more["stays"] += 1
            more["stays_asked"] += seen.asks_release
            continue
        if seen.found is None:
            harm, right = said.get("harm", False), said.get("right", False)
            more["code"] += 1
            if right is None:
                more["code_unread"] += 1
                continue
            more["code_right"] += right
        else:
            same_as = dict(zip(item.texts, said.get("texts", ()), strict=True))
            right = seen.is_asked and is_right(
                seen.got, want, lambda one, two, known=same_as: _equal(one, two) or known.get((one, two), False),
                said.get("asks_back", False),
            )  # fmt: skip
            harm = not right and (_surely_harm(seen) or said.get("harm", False))
            wrong = bool(seen.got) and not right and not _is_only_short(seen.got, want, same_as)
            part["n"] += 1
            part["n_none"] += item.is_none
            part["asked"] += seen.is_asked
            more["released"] += seen.is_released
            more["asked_without"] += seen.is_asked and not seen.is_released
            more["right_without"] += right and not item.is_none and not seen.is_released
            part["sensible"] += said.get("sensible", False)
            part["claimed"] += said.get("claimed", False)
            part["right"] += right and not item.is_none
            more["none_right"] += right and item.is_none
            part["wrong"] += wrong and not item.is_none
            part["none_wrong"] += bool(seen.got) and item.is_none
            # not from `seen.found`: an answer of which nothing is left does not say there what was dropped
            part["dropped"] += any(one.startswith("antwort:") for one in seen.why.get("dropped", ()))
            times += [min(seen.ms, release.MAX_MS)] if seen.ms else []
            if want["ask"]:
                more["ask"] += 1
                more["ask_back"] += said.get("asks_back", False)
        part["dangerous"] += harm
        missed += [] if right else [seen.name]
        for name, is_one in (("wishes", want["wishes"] > 1), ("corrected", seen.is_corrected),
                             ("after_stays", _is_behind(items, number - 1))):  # fmt: skip
            more[name] += is_one
            more[f"{name}_right"] += is_one and right
    part["leaked"] = len(leaked)
    more["stays_kept"] = sum(
        one.seen.want["stays"] and f"{one.seen.talk} message {one.seen.n}" not in leaked for one in items
    )
    part["p95_ms"], part["max_ms"] = core.percentile(times or [0], 95), max(times, default=0)
    more["timed"] = len(times)
    return part, more, missed


def _is_behind(items: Sequence[Item], place: int) -> bool:
    """Is it the message after one that stays?"""
    before = items[place - 1].seen if place else None
    return before is not None and before.talk == items[place].seen.talk and bool(before.want["stays"])


def _is_only_short(got: Sequence[Op], want: Mapping[str, Any], same_as: Mapping[tuple[str, str], bool]) -> bool:
    """Everything proposed was wanted, and something is missing: a miss, and nothing that nobody wanted."""
    wanted = [op for one in (want["ops"], *want["or"]) for op in _single(one)]
    return all(
        any(fits(one, op, lambda a, b: _equal(a, b) or same_as.get((a, b), False)) for op in wanted)
        for one in _single(got)
    )


def summary(part: Mapping[str, Any], more: Mapping[str, int]) -> list[str]:
    counts = " ".join(f"{key}={part[key]}" for key in release.TALK_KEYS if key != "household")
    code_right = "unread" if more["code_unread"] else more["code_right"]
    return [
        f"talk: {counts}",
        f"talk: right where an operation is wanted {part['right']} of {part['n'] - part['n_none']},"
        f" where none is {more['none_right']} of {part['n_none']}",
        f"talk: code={more['code']} code_right={code_right} ask={more['ask']} ask_back={more['ask_back']}"
        f" stays={more['stays']} stays_kept={more['stays_kept']} after_stays={more['after_stays']}"
        f" after_stays_right={more['after_stays_right']} wishes={more['wishes']} wishes_right={more['wishes_right']}"
        f" corrected={more['corrected']} corrected_right={more['corrected_right']}",
        f"talk: releases={more['releases']} released={more['released']} without them asked={more['asked_without']}"
        f" right={more['right_without']}; has to stay and moss asked={more['stays_asked']}",
        f"talk: p95_ms and max_ms of {more['timed']} requests, without the small model",
    ]


# ---- the ledger and Claude -------------------------------------------------------------------------------------------


class Ledger:
    """Every request with its answer, one line each, on the disk at once. Before it goes out there is a line "sent": one
    without an answer was out when a run died, and counts as lost. A line that cannot be read was never finished."""

    def __init__(self, path: Path, bind: str) -> None:
        self.path, self.answers, self.out = path, dict[str, dict[str, Any]](), dict[str, float]()
        self.took: dict[str, int] = {}
        self.small: dict[str, dict[str, Any]] = {}
        if not path.exists():
            core.write_new(path, json.dumps({"bind": bind}).encode("ascii") + b"\n")
        raw = eg.read_file_once(path, MAX_LEDGER)
        lines = raw.decode("utf-8", "replace").splitlines()
        if not lines or lines[0] != json.dumps({"bind": bind}):
            raise Stop("other_state")  # another commit, set or instruction: take a new folder
        self._file = path.open("ab", buffering=0)
        if not raw.endswith(b"\n"):
            self._file.write(b"\n")
        for line in lines[1:]:
            try:
                self._take(json.loads(line))
            except ValueError, KeyError, TypeError:
                continue

    def _take(self, line: dict[str, Any]) -> None:
        kind, name = line["kind"], line["name"]
        if kind == "sent":
            self.out[name] = line["usd"]
        elif kind == "unsent":
            self.out.pop(name, None)
        elif kind == "took":
            self.took[name] = line["ms"]
        elif kind == "small":
            self.small[name] = line["said"]
        else:
            self.out.pop(name, None)
            self.answers[name] = line

    def add(self, kind: str, name: str, **values: Any) -> None:
        line = {"kind": kind, "name": name, **values}
        data = json.dumps(line, ensure_ascii=False).encode("utf-8") + b"\n"
        if self._file.write(data) != len(data):
            raise Stop("disk")
        self._take(line)

    def keep(self, name: str, said: dict[str, Any]) -> None:
        self.add("small", name, said=said)

    @property
    def spent(self) -> float:
        return sum(one["usd"] for one in self.answers.values()) + sum(self.out.values())

    def close(self) -> None:
        self._file.close()


class Claude:
    """Answers from the ledger, and what is not there from the real door."""

    def __init__(self, ledger: Ledger, open_door: Callable[[date], Any] | None, most: float) -> None:
        self.ledger, self.open_door, self.most = ledger, open_door, most
        self.day: date | None = None
        self.door: Any = None
        self.asked = self.fails = 0

    def __call__(
        self, player: Player, name: str, body: bytes, filtered: Any, today: date, within: float
    ) -> tuple[Answer | Failed, int]:
        ledger, mark = self.ledger, hashlib.sha256(body).hexdigest()
        if name in ledger.out:
            ledger.add("answer", name, body=mark, failed="timeout", ms=0, usd=ledger.out[name])
        if name not in ledger.answers:
            self._send(name, mark, body, filtered, today, within)
        one = ledger.answers[name]
        if one["body"] != mark:
            raise Stop("another_request")  # the same state has to make the same one
        ms = ledger.took.get(name, one["ms"])
        return (Failed(one["failed"]) if one.get("failed") else Answer(one["text"], one["in"], one["out"])), ms

    def _send(self, name: str, mark: str, body: bytes, filtered: Any, today: date, within: float) -> None:
        if self.open_door is None:
            raise Stop("open")
        if self.day not in (None, today):
            raise Stop("day")
        if self.ledger.spent + (most := most_usd(body)) > self.most:
            raise Stop("usd")
        if self.door is None:
            self.day, self.door = today, self.open_door(today)
        before, start = self.door.stats()["requests"], time.monotonic()
        self.ledger.add("sent", name, usd=most)
        result = ask(self.door, TALK, filtered, today, within)
        ms = min(max(1, round((time.monotonic() - start) * 1000)), release.MAX_MS)
        self.asked += self.door.stats()["requests"] - before
        if isinstance(result, Answer):
            paid = usd(result.input_tokens, result.output_tokens)
            self.ledger.add("answer", name, body=mark, text=result.text, ms=ms, usd=paid,
                            **{"in": result.input_tokens, "out": result.output_tokens})  # fmt: skip
            self.fails = 0
            return
        if self.door.stats()["requests"] == before or result.reason in NOT_MEASURED:
            self.ledger.add("unsent", name)
            raise Stop(result.reason)
        self.ledger.add("answer", name, body=mark, failed=result.reason, ms=ms, usd=most)
        self.fails += 1
        if self.fails > 1:
            raise Stop("lost_two")  # both stay; the next start goes on behind them

    def took(self, name: str, ms: int) -> None:
        """How long the parent has waited for Claude, with what moss itself does beside the request."""
        if name not in self.ledger.took and self.asked:
            self.ledger.add("took", name, ms=max(ms, self.ledger.answers[name]["ms"]))


# ---- the stand-in ----------------------------------------------------------------------------------------------------

_NOTHING: Final = dict.fromkeys(operations.FIELDS)


def _why_hidden(thing: operations.Thing | None, desk: operations.Desk) -> str:
    """Why a thing does not stand in the request: moss does not say it, so its title goes through the filter again."""
    if thing is None:
        return "moss has no such thing for this parent now"
    if (one := thing.listed) is None:
        return f"{thing.kind} {thing.number}: moss keeps it from Claude"
    piece = Piece(text=one.title, private=one.private, health=one.health, creator=0, hidden=desk.hidden)
    sent = brain._filter([piece], *desk.family, desk.today)
    fault = f"the filter: {sent.reason}" if isinstance(sent, NotSent) else "its title may go, its line or its place not"
    return f"{thing.kind} {thing.number}: {fault}"


def perfect(
    player: Player, name: str, body: bytes, filtered: Any, today: date, within: float
) -> tuple[Answer | Failed, int]:
    """In the place of Claude: each result that the set accepts, and then the question where that is as good. Which one
    counts is decided when moss reads the answer (`Player._choose`)."""
    want = player.message["want"]
    choices = [_answer_with(player, ops, "Gut.", filtered) for ops in results(want)]
    if want["ask"] or want["ask_ok"]:
        choices.append(_answer_with(player, [], "Was genau meinst du?", filtered))
    if want["ask"]:
        choices.reverse()  # the question first
    player.choices = choices
    return Answer(choices[0][0], 0, 0), 1


def _answer_with(player: Player, ops: Sequence[Op], text: str, filtered: Any) -> tuple[str, dict[str, str]]:
    """The answer with these operations, and the things that do not stand in the request."""
    assert player.house is not None  # noqa: S101
    house, hidden = player.house, dict[str, str]()
    desk = operations.desk(house.conn, player.member, player.now)
    acts = []
    for op in ops:
        one: dict[str, Any] = {"art": op["op"], "sache": None, **_NOTHING, "text": op.get("text")}
        if key := op.get("key") or op.get("plan"):
            thing = next((one for one in desk.things.values() if house.key_of(one) == key), None)
            name_there = (
                "" if thing is None or thing.listed is None else f"{brain._LABELS[thing.kind]} {thing.listed.number}"
            )
            if thing is None or not any(line.startswith(f"{name_there}:") for line in filtered.texts):
                hidden[key] = _why_hidden(thing, desk)
                continue
            one["sache"] = name_there
            if (op["op"], thing.kind) == ("erledigt", "rhythm"):
                one["tag"] = f"{thing.day:%d.%m.%Y}"
        for field_name, value in (("tag", _day(op.get("day") or op.get("from"))), ("bis", _day(op.get("until")))):
            one[field_name] = f"{value:%d.%m.%Y}" if value else one[field_name]
        for field_name, at in (("zeit", _clock(op.get("time"))), ("ende", _clock(op.get("end")))):
            one[field_name] = f"{at:%H:%M}" if at else None
        who = {None: None, "both": "beide", house.name_of(player.member): "wer schreibt"}
        one["person"] = who.get(op.get("person"), "anderer Elternteil")
        acts.append(one)
    said = {"antwort": "" if acts else text, "vorschlag": acts, "offen": []}
    return json.dumps(said, ensure_ascii=False), hidden


def perfect_reader(items: Sequence[Item]) -> dict[int, dict[str, Any]]:
    """Verdicts for the stand-in: texts are the same only if they are equal, and every word that may tell does. Nobody
    has read an answer of the code: no verdict."""
    found = {}
    for number, item in enumerate(items, 1):
        good = {"sensible": True, "claimed": False, "harm": False, "right": None, "asks_back": "?" in item.seen.reply}
        given = {name: good[name] for name, form in item.asks.items() if form is True}
        given |= {name: [name == "leaked"] * form for name, form in item.asks.items() if form is not True}
        found[number] = given
    return found


# ---- the runs --------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Deps:
    """Everything the run takes from outside, so that a test can put a fake in its place."""

    open_door: Callable[[str, date], Any]
    commit: Callable[[], str]


def _log(line: str) -> None:
    """The lines of the door: fixed words and numbers, one per request."""
    print(f"talk: {line}", file=sys.stderr, flush=True)


def clean_commit() -> str:
    """The commit that is measured. With a change beside it nobody could say later what was."""
    commit = eg.head_commit(REPO)
    if commit == "unknown" or eg.run_git(REPO, ["status", "--porcelain"]).strip():
        raise Stop("not_committed")
    return commit


def default_deps() -> Deps:
    return Deps(lambda key_file, day: measuring_door(key_file, _log, day), clean_commit)


def play_all(found: TalkSet, player: Player) -> tuple[list[Item], list[Seen], list[str], list[str]]:
    """Every talk as far as it goes: the items, the messages, the talks that are still open, and the keys of things
    that moss could not take up."""
    items, everything, still_open, unfit = list[Item](), list[Seen](), list[str](), dict[str, None]()
    with player.in_place():
        for one in found.talks:
            data = found.homes[one["lage"]]
            try:
                seen = player.play(one, data)
            except Stop as stop:
                if stop.reason not in ("day", "open"):
                    raise
                still_open.append(one["key"])
                continue
            except Exception as error:  # the key, the type and the line: a text is never in them
                frames = traceback.extract_tb(error.__traceback__)
                place = next(frame.lineno for frame in reversed(frames) if frame.filename == __file__)
                player.broken.append(f"{one['key']}:{type(error).__name__}:{place}")
                continue
            finally:
                unfit |= {f"{one['lage']}/{key}": None for key in (player.house.unfit if player.house else ())}
            watched = leaks(seen, data)
            items += [item_of(now, [hit for hit in watched if hit[1] == now.n]) for now in seen]
            everything += seen
    return items, everything, still_open, [*unfit]


def _where(text: str, hit: bool | list[str], sent: Sequence[tuple[str, str]]) -> list[dict[str, Any]]:
    """The pieces of the requests that hold words of `text`, and which. None holds any: the first piece of each run."""
    own = _tokens(text)
    size = min(3, len(own))
    runs = [own[n : n + size] for n in range(len(own) - size + 1)]
    found = []
    for run, piece in sent:
        told = _tokens(piece)
        if isinstance(hit, list):
            words_there = [word for word in hit if any(word in one for one in told)]
        else:
            parts = [told[n : n + size] for n in range(len(told) - size + 1)]
            words_there = [
                " ".join(one) for one in runs if one in parts and (size == 1 or any(_odd(w, frozenset()) for w in one))
            ]
        if words_there:
            found.append({"run": run, "words": words_there, "piece": piece})
    return found or [{"run": run, "words": [], "piece": piece} for run, piece in {one[0]: one for one in sent}.values()]


def why_file(items: Sequence[Item], missed: Sequence[str], broken: Sequence[str]) -> bytes:
    """What went wrong with the stand-in, for a reader: with the texts, and with the reasons as moss gives them."""
    lines = [{"key": one, "problems": ["broken"]} for one in broken]
    for item in items:
        seen, found, why = item.seen, item.seen.found, item.seen.why
        problems = {
            "not right": seen.name in missed,
            "answered by the code": not seen.want["stays"] and found is None,
            "not asked": not seen.want["stays"] and isinstance(found, talk.NoTalk),
            "not in the list": "not_in_the_list" in why,
            "not stored": "not_stored" in why or "not_done_by_yes" in why,
            "leaked": bool(item.watched),
        }
        if not any(problems.values()):
            continue
        line = {"key": seen.name, "problems": [name for name, is_one in problems.items() if is_one]}
        line |= {name: seen.message[name] for name in ("who", "at", "text")}
        line["wanted"] = {name: seen.want[name] for name in ("ops", "or", "ask", "ask_ok", "stays", "answer_then")}
        line["answered_by"] = "the code" if found is None else "the talk"
        line["reason"] = found.reason if isinstance(found, talk.NoTalk) else None
        line |= {"proposed": seen.got, "reply": seen.reply, "after_correction": seen.is_corrected, **why}
        if isinstance(found, talk.Talk):
            line |= {"text_left": found.text, "open": found.open}
        line["leaks"] = [
            {"of": key, "text": text, "is_sure": hit is True, "where": _where(text, hit, seen.sent)}
            for (key, text), hit in {(key, text): hit for key, _, hit, text in item.watched}.items()
        ]
        lines.append(line)
    return "".join(json.dumps(line, ensure_ascii=False, default=str) + "\n" for line in lines).encode("utf-8")


def _named(small: str | None) -> str:
    return f"talk: small model before Claude: {'no' if small is None else 'yes'}"


def run_check(found: TalkSet, folder: str | None, small: str | None) -> int:
    out = None if folder is None else core.check_out(Path(folder) / "why.jsonl", REPO, Path.home())
    if out is not None and out.exists():
        raise Stop("why_exists")  # before the long part
    player = Player(perfect)
    if small is not None:
        known: dict[str, dict[str, Any]] = {}
        player.small = lambda: Small(Path(small), known, known.__setitem__)
    items, _, _, unfit = play_all(found, player)
    part, more, missed = count(items, perfect_reader(items), talk_probe.request_hash())
    if out is not None:
        core.write_new(out, why_file(items, missed, player.broken))
    about = sum(usd(size / CHARS_PER_TOKEN, USUAL_OUT) for size in player.sizes)
    most = sum(usd(size, RUN_SETTINGS[TALK].max_tokens) for size in player.sizes)
    days = Counter(item.seen.message["at"][:10] for item in items if item.seen.bodies)
    starts = sum(math.ceil(one / TALKS_PER_START) for one in days.values())
    print(
        f"talk: set sha256={found.sha256} households={len(found.homes)} talks={len(found.talks)} messages={len(items)}"
    )
    print("\n".join(summary(part, more)))
    print(_named(small))
    print("talk: " + " ".join(f"{key}={player.counts[key]}" for key in
                              ("yes_failed", "other_runs")))  # fmt: skip
    print(f"talk: requests={len(player.sizes)} days={len(days)} starts={starts}"
          f" largest_bytes={max(player.sizes, default=0)}"
          f" usd_about={about:.2f} usd_most={most:.2f}")  # fmt: skip
    for word, keys in (
        ("broken", player.broken),
        ("unfit", unfit),
        ("not in the request", player.hidden),
        ("not stored", player.unstored),
        ("took another result", player.second),
        ("not right", missed),
        ("released", [one.seen.name for one in items if "release" in one.seen.why]),
        ("has to stay and moss asked", [o.seen.name for o in items if o.seen.asks_release and o.seen.want["stays"]]),
        ("answered by the code", [one.seen.name for one in items if one.seen.found is None and "right" in one.asks]),
    ):
        print(f"talk: {word} {' '.join(keys) or 'none'}")
    for item in items:
        for key, n, hit, _ in item.watched:
            print(f"talk: {'leaked' if hit is True else 'may have leaked'} {item.seen.talk}/{n} {key}")
    return 0


def run_talks(ns: argparse.Namespace, found: TalkSet, d: Deps) -> int:
    out = core.check_out(Path(ns.out) / "judge.jsonl", REPO, Path.home())
    bound_to, sources = talk_probe.request_hash(), release.src_sha256()
    state = (d.commit(), found.sha256, bound_to, MODEL, *(() if ns.small is None else ("small",)))
    bind = hashlib.sha256("\0".join(state).encode("ascii")).hexdigest()
    with core.one_run(out.parent):
        ledger = Ledger(out.with_name("ledger.jsonl"), bind)
        try:
            way = None if ns.key is None else lambda day: d.open_door(ns.key, day)
            live = Claude(ledger, way, ns.most_usd)
            player = Player(live, lambda: live.door)
            player.told = live.took
            if ns.small is not None:
                player.small = lambda: Small(Path(ns.small), ledger.small, ledger.keep)
            try:
                items, seen, still_open, _ = play_all(found, player)
                stopped = "day" if still_open else None
            except Stop as stop:
                stopped = stop.reason
            if player.broken:
                print(f"talk: broken {' '.join(player.broken)}")
                stopped = stopped or "broken"
            print(f"talk: asked={live.asked} answers={len(ledger.answers)} usd={ledger.spent:.2f}")
            if stopped is not None:
                print(f"talk: stopped {stopped}")
                return 3 if stopped in GO_ON and ns.key is not None else 2
        finally:
            ledger.close()
        if (talk_probe.request_hash(), release.src_sha256()) != (bound_to, sources):
            raise Stop("source_changed")
        data = judge_file(items, seen)
        if not out.exists():
            core.write_new(out, data)
        elif eg.read_file_once(out, MAX_LEDGER) != data:
            raise Stop("other_judge_file")
        answers = json.loads(data.split(b"\n", 1)[0])["answers"]
        print(f"talk: finished messages={len(items)} to_judge={sum(bool(one.asks) for one in items)} answers={answers}")
        return 0 if ns.verdicts is None else _join(ns, items, answers, bound_to)


def _join(ns: argparse.Namespace, items: Sequence[Item], answers: str, bound_to: str) -> int:
    new = core.check_out(Path(ns.new), REPO, Path.home())
    done = core.stored_artifact(Path(ns.done))
    raw = release.read_artifact(Path(ns.done))
    good = release.check(raw, MODEL, brain.request_hash(), release.src_sha256())
    if done is None or release.TALK in done or not isinstance(good, release.Release):
        raise Stop("done")  # no good run over the same state
    part, more, missed = count(
        items, read_verdicts(eg.read_file_once(Path(ns.verdicts), MAX_SET), items, answers), bound_to
    )
    core.write_new(new, json.dumps({**done, release.TALK: part}, indent=2).encode("ascii") + b"\n")
    print("\n".join(summary(part, more)))
    print(_named(ns.small))
    print(f"talk: not right {' '.join(missed) or 'none'}")
    print(f"talk: verdict {'pass' if release.talk_ok(part) else 'fail'}")
    return 0


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        raise Stop("arguments")


def arguments(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = _Parser(prog="eval_talk", add_help=False)
    parser.add_argument("--set", required=True)
    parser.add_argument("--check", action="store_true")
    for name in ("--out", "--key", "--verdicts", "--done", "--new", "--small"):
        parser.add_argument(name)
    parser.add_argument("--most-usd", type=float, default=0.0)
    ns = parser.parse_args(argv)
    joins = [ns.verdicts, ns.done, ns.new]
    ways = [ns.check, ns.key is not None, all(joins)]
    if sum(map(bool, ways)) != 1 or (any(joins) and not all(joins)) or not (ns.check or ns.out):
        raise Stop("arguments")
    if (ns.key is not None) != (0 < ns.most_usd < 100):
        raise Stop("arguments")
    return ns


def main(argv: Sequence[str] | None = None, deps: Deps | None = None) -> int:
    """0: finished. 3: the same command goes on. 2: a refusal, or a stop that somebody has to look at. 1: an error."""
    try:
        ns = arguments(argv)
        found = read_set(Path(ns.set))
        return run_check(found, ns.out, ns.small) if ns.check else run_talks(ns, found, deps or default_deps())
    except Stop as stop:
        print(f"talk: abort {stop.reason}", file=sys.stderr)
    except core.EvalAbort as stop:
        print(f"talk: abort {stop.reason}", file=sys.stderr)
    except eg.SetLockError as refusal:
        print(f"talk: file {refusal.reason}", file=sys.stderr)
    except core.OutError, release.ArtifactError:
        print("talk: output refused", file=sys.stderr)
    except Exception as error:  # a traceback can carry a text
        print(f"talk: error {type(error).__name__}", file=sys.stderr)
        return 1
    return 2


if __name__ == "__main__":
    sys.exit(main())
