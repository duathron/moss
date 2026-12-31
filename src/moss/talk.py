"""Claude answers a message as a whole: the talk so far, what goes out, and what comes back (part W13-1).

`answer` is the one entry. It takes the store, the parent, the message and the time, and returns a `Talk`, everything
in it checked, or a `NoTalk` with the reason to go the way without it. It changes nothing in the store and shows
nothing. Nobody calls it yet.

What goes out: the message, day and time and who writes, the talk so far, and the list of what is open for this parent
(`operations.desk`). All of it goes through the filter `privacy.outgoing` and the last check of the door. Never health,
nothing private, not even one's own, no presents, nobody who looks after a child.

The talk so far is only in memory, for each parent. The caller tells every message and its answer to `note`, and
whether they may stand there: that is the decision of `protocol.note`, and there is no second one. What may not stand
there is a gap. Claude reads that something is missing, never what or why.
"""

import json
import re
import sqlite3
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time
from functools import cache
from typing import Final

from moss import brain, chat_family, local, operations, privacy, protocol, talk_check
from moss.claude import TALK, Failed, ask, may_pass, request_bytes
from moss.operations import Act, Desk
from moss.privacy import Filtered, NotSent, Piece
from moss.scheduler import TZ

MOST_TEXTS: Final = 8  # of both sides together; a gap is one
MAX_TOLD: Final = 600  # characters of one text of the talk so far: a long list of moss says little here
MAX_ANSWER: Final = 500  # characters of a text of Claude, with the names
MOST_ACTS: Final = 8
MOST_LISTED: Final = 50  # more than beside `zuordnen`: here the appointments and the proposals come along
GAP_TEXT: Final = "Gespräch: Hier fehlt eine Nachricht."


# ---- the talk so far ---------------------------------------------------------------------------------------------


@dataclass(frozen=True, repr=False)
class Turn:
    """A message and the answer of moss. `own`: the words in it that Claude wrote itself."""

    text: str
    reply: str
    own: tuple[str, ...] = ()


_turns: dict[int, tuple[date, list[Turn | None]]] = {}  # only in memory, the latest last; None is a gap


def note(member_id: int, now: int, text: str, reply: str, *, may_stand: bool, own: tuple[str, ...] = ()) -> None:
    """After every message. `may_stand`: `protocol.note` has returned texts for it, and `chat_facts.hold` did not
    keep it here. `own`: `Talk.own`, if the text of Claude stands in the answer as it was."""
    turns = _so_far(member_id, now)
    if may_stand:
        turns.append(Turn(_cut(text), _cut(reply), own))
    elif not turns or turns[-1] is not None:
        turns.append(None)
    while sum(1 if one is None else 2 for one in turns) > MOST_TEXTS:
        del turns[0]
    _turns[member_id] = (_day(now), turns)


def end(member_id: int) -> None:
    """After `Vergiss` and `Protokoll aus`."""
    _turns.pop(member_id, None)


def _so_far(member_id: int, now: int) -> list[Turn | None]:
    """The talk ends at midnight."""
    day, turns = _turns.get(member_id, (None, []))
    return list(turns) if day == _day(now) else []


def _day(now: int) -> date:
    return datetime.fromtimestamp(now, TZ).date()


def _cut(text: str) -> str:
    return text if len(text) <= MAX_TOLD else f"{text[:MAX_TOLD].rpartition(' ')[0]} …"


# ---- what goes out -----------------------------------------------------------------------------------------------


@dataclass(frozen=True, repr=False)
class Request:
    """`places`: for each text that is a thing of the list, by its number in the request, that thing. `parent`: what
    this parent has written, as typed; `others`: what moss has. `turns`: the talk as it stands in it."""

    filtered: Filtered
    places: dict[int, operations.Thing]
    parent: tuple[str, ...]
    others: tuple[str, ...]
    turns: list[Turn | None]


def build(
    text: str, desk: Desk, turns: Sequence[Turn | None], may_go: Callable[..., bool] | None = None
) -> Request | NotSent:
    """The request, or why there is none: then the message itself may not leave. `may_go`: whether the small model on
    this device has seen a text of the list and has nothing against it.

    Each thing and each message goes through the filter and the last check of the door alone first, so one that has to
    stay here takes nothing along.
    A thing is left out then, a message of the talk is a gap.
    """
    names, plain_words = desk.family
    hidden = desk.hidden

    @cache  # `brain._line` asks for most of them too
    def seen(line: str, one: brain.Listed | None = None, own: tuple[str, ...] = ()) -> str | None:
        is_private, is_health = (False, False) if one is None else (one.private, one.health)
        piece = Piece(text=line, private=is_private, health=is_health, creator=0, own=own, hidden=hidden)
        sent = brain._filter([piece], names, plain_words, desk.today)
        return None if isinstance(sent, NotSent) or not may_pass(TALK, sent, desk.today) else sent.texts[0]

    if isinstance(alone := brain._filter([brain._message(text, hidden)], names, plain_words, desk.today), NotSent):
        return alone
    turns = _joined(
        one if one is not None and seen(one.text) and (not one.reply or seen(one.reply, own=one.own)) else None
        for one in turns
    )
    head = [(_who_writes(desk), ())]
    for one in turns:
        said = [] if one is None else [(f"Gespräch, Elternteil:\n{one.text}", ())]
        said += [(f"Gespräch, du:\n{one.reply}", one.own)] if one is not None and one.reply else []
        head += said or [(GAP_TEXT, ())]
    listed = _list(desk, seen, may_go)
    lines = [(text, ()), *head, *((line, ()) for line, _ in listed)]

    def filtered(hidden: tuple[privacy.Hidden, ...]) -> Filtered | NotSent:
        pieces = [
            Piece(text=line, private=False, health=False, creator=0, own=own, hidden=hidden) for line, own in lines
        ]
        return brain._filter(pieces, names, plain_words, desk.today)

    first = filtered(hidden)
    if isinstance(first, NotSent):
        return first
    # a name that is hidden in one text is hidden in all: "Herr Vogel kommt" and later "vogel hat abgesagt"
    everything = "\n".join(line for line, _ in lines)
    sent = filtered(tuple(sorted({*hidden, *privacy.hidden_in(first, [everything], (), everything)})))
    if isinstance(sent, NotSent):
        return sent
    if len(sent.texts) != len(lines):
        return NotSent("error")
    said_by_both = [one for one in turns if one is not None]
    return Request(
        privacy.mended(sent),
        {n: thing for n, (_, thing) in enumerate(listed, len(head) + 2)},
        (text, *(one.text for one in said_by_both)),
        tuple(one.reply for one in said_by_both),
        turns,
    )


def _joined(turns: Iterable[Turn | None]) -> list[Turn | None]:
    """Gaps in a row are one."""
    found: list[Turn | None] = []
    for one in turns:
        if one is not None or not found or found[-1] is not None:
            found.append(one)
    return found


def _who_writes(desk: Desk) -> str:
    at = datetime.fromtimestamp(desk.now, TZ)
    who = desk.my_name or "ein Elternteil"
    other = "" if desk.other is None else f", der andere Elternteil ist {desk.other_name}"
    if desk.other is not None and desk.other_name.startswith("dem "):  # moss does not know the name
        other = ", es gibt noch einen anderen Elternteil"
    return f"Es ist {at:%H:%M} Uhr. Es schreibt {who}{other}."


def _list(
    desk: Desk, seen: Callable[[str, brain.Listed], str | None], may_go: Callable[..., bool] | None
) -> list[tuple[str, operations.Thing]]:
    """The lines as they go through the filter, those without a day first: no place in the list tells anything of a day
    that is hidden. If there are too many, the proposals stay and then what comes next."""
    found = []
    for thing in desk.things.values():
        one = thing.listed
        if one is None or (may_go is not None and not may_go(thing.text, one.title)):
            continue
        line = brain._line(one, seen)
        shown = None if line is None else seen(line, one)
        if line is None or shown is None:
            continue
        is_dated = one.day is not None and shown.endswith(brain._day_text(one.day))
        found.append((one.day if is_dated and one.day else date.min, shown, line, thing))
    found.sort(key=lambda one: (one[3].kind != "proposal", one[0], one[1]))
    del found[MOST_LISTED:]
    return [(line, thing) for *_, line, thing in sorted(found, key=lambda one: one[:2])]


def request(text: str, desk: Desk, turns: Sequence[Turn | None] = ()) -> bytes:
    """The finished request, as `answer` would send it. Nothing is sent (`talk_probe`)."""
    made = build(text, desk, turns)
    if isinstance(made, NotSent):
        raise RuntimeError("a probe was held back")
    return request_bytes(TALK, made.filtered, desk.today)


# ---- what comes back ---------------------------------------------------------------------------------------------


@dataclass(frozen=True, repr=False)
class Talk:
    """`text`: what Claude says, None if it was dropped or there is none. `acts`: what one yes would do, all of it or
    nothing, and `lines` what the parent reads of it, one each. `plan`: something new that needs steps; it goes the way
    of "Soll ich da mitdenken?" and never stands beside `acts`. `open`: words of this message that nobody has dealt
    with. `dropped`: what was thrown away and why, without a word of the parent. `own`: see `note`."""

    text: str | None
    acts: tuple[Act, ...]
    lines: tuple[str, ...]
    plan: Act | None
    open: tuple[str, ...]
    dropped: tuple[str, ...]
    own: tuple[str, ...]
    desk: Desk


@dataclass(frozen=True)
class NoTalk:
    """`reason`: one of `brain.REASONS`."""

    reason: str


def read(raw: str, made: Request, desk: Desk) -> Talk | None:
    """The answer, piece by piece: what does not hold is dropped, the rest stays. None if it has another form."""
    data = _shape(raw)
    if data is None:
        return None
    listed = [(made.filtered.texts[n - 1], thing) for n, thing in made.places.items()]
    lines = [line for line, _ in listed]
    own = [line if thing.kind != "appointment" else _without_title(line, thing) for line, thing in listed]
    known = talk_check.known(made.parent, own, (*made.others, *lines, _who_writes(desk)), desk.now)
    dropped: list[str] = []
    acts: list[Act] = []
    for one in data["vorschlag"][:MOST_ACTS]:
        act = _act(one, made, desk, known)
        if isinstance(act, Act) and not operations.fits(act, acts):
            act = "twice"
        if isinstance(act, Act):
            acts.append(act)
        else:
            dropped.append(f"{one['art']}: {act}")
    dropped += ["vorschlag: too many"] if len(data["vorschlag"]) > MOST_ACTS else []
    view = brain._View(made.filtered.texts[0])
    pieces = [brain._copied(piece, made.filtered, view) for piece in data["offen"]]
    dropped += ["offen: not in the message"] * pieces.count(None)
    left = [piece for piece in pieces if piece]
    plans = [act for act in acts if act.name == operations.THINK_ALONG]
    acts = [act for act in acts if act.name != operations.THINK_ALONG]
    plan = plans[0] if plans and not acts else None
    for act in plans if plan is None else plans[1:]:
        dropped.append(f"{act.name}: beside another")
        left.append(act.text)  # so that it is not lost
    text, fault = _text(data["antwort"], made, desk, known, acts, plan)
    dropped += [f"antwort: {fault}"] if fault else []
    return Talk(
        text,
        tuple(acts),
        tuple(operations.line(act, desk) for act in acts),
        plan,
        tuple(dict.fromkeys(left)),
        tuple(dropped),
        () if text is None else tuple(sorted(privacy.own_words(made.filtered, data["antwort"]))),
        desk,
    )


def _without_title(line: str, thing: operations.Thing) -> str:
    """The title of an appointment is a text of somebody else: no operation takes a day or a time from it."""
    behind = (
        "" if thing.listed is None else thing.listed.state,
        "" if thing.day is None else brain._day_text(thing.day),
    )
    return ", ".join(one for one in behind if one and one in line)


def _shape(raw: str) -> dict | None:
    """The closed form of the schema. The door has read the JSON strictly before."""
    try:
        data = json.loads(raw)
    except ValueError, RecursionError:
        return None
    if not isinstance(data, dict) or set(data) != {"antwort", "vorschlag", "offen"}:
        return None
    acts, left = data["vorschlag"], data["offen"]
    if not isinstance(data["antwort"], str) or not isinstance(acts, list) or not isinstance(left, list):
        return None
    if not all(isinstance(one, str) for one in left):
        return None
    for one in acts:
        if not isinstance(one, dict) or set(one) != {"art", "nummer", *operations.FIELDS}:
            return None
        if one["art"] not in operations.NAMES or type(one["nummer"]) not in (int, type(None)):
            return None
        if not all(one[name] is None or isinstance(one[name], str) for name in operations.FIELDS):
            return None
        if one["person"] not in (*operations.WHO, None):
            return None
    return data


def _act(one: dict, made: Request, desk: Desk, known: talk_check.Known) -> Act | str:
    """One operation with the values the code has read, or why there is none."""
    thing = None
    if (one["art"], None) not in operations.ROWS:
        thing = made.places.get(one["nummer"])
        if thing is None:
            return "no such number"
    row = operations.ROWS.get((one["art"], None if thing is None else thing.kind))
    if row is None:
        return "not for this thing"
    one = one | dict.fromkeys(set(operations.FIELDS) - {*row.needs, *row.may})  # what it has no use for
    values: dict[str, object] = {"person": operations.WHO.get(one["person"])}
    for name in ("tag", "bis"):
        if one[name]:
            day = _read_day(one[name], made.filtered, desk)
            if day is None or day not in known.days:
                return f"{name} not said"
            values[name] = day
    for name in ("zeit", "ende"):
        if one[name]:
            at = time.fromisoformat(one[name]) if re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", one[name]) else None
            if at is None or at not in known.times:
                return f"{name} not said"
            values[name] = at
    if one["text"]:
        back = privacy.restore(made.filtered, [(one["text"], operations.MAX_NEW)])
        if back is None:
            return "text"
        said = _short_names(" ".join(back[0].split()).rstrip(".!"), desk)
        if not talk_check.is_own(said, known):
            return "text not said"
        values["text"] = said
    return operations.act_of(one["art"], thing, values, desk)


def _read_day(written: str, filtered: Filtered, desk: Desk) -> date | None:
    """In the one form of the instruction, or a placeholder for a day that the filter has hidden."""
    if re.fullmatch(r"\d{2}\.\d{2}\.\d{4}", written):
        try:
            return date(int(written[6:]), int(written[3:5]), int(written[:2]))
        except ValueError:
            return None
    back = privacy.restore(filtered, [(written, 40)])
    days = [] if back is None or back[0] == written else talk_check.written_days(back[0], desk.today)
    ahead = sorted(day for day in days[0] if day >= desk.today) if len(days) == 1 else []
    return ahead[0] if ahead else None


def _text(
    raw: str, made: Request, desk: Desk, known: talk_check.Known, acts: Sequence[Act], plan: Act | None
) -> tuple[str | None, str | None]:
    """The text with the names, or why it is dropped. An operation beside it never falls with it."""
    if not raw.strip():
        return None, None
    back = privacy.restore(made.filtered, [(raw.strip(), MAX_ANSWER)])
    if back is None:
        return None, "placeholder or length"
    if "?" in raw and (acts or plan):
        return None, "a second question"
    days = [day for act in acts for day in (act.day, act.last) if day is not None]
    times = [act.at for act in acts if act.at is not None]
    fault = talk_check.fault_of(raw, known, days, times, reminds=any(act.name == "erinnern" for act in acts))
    return (None, fault) if fault else (_short_names(back[0], desk), None)


def _short_names(text: str, desk: Desk) -> str:
    """The filter puts "Jonas Muster" where "Jonas" stood."""
    for name in desk.family[0]:
        first, _, rest = name.name.partition(" ")
        if rest and name.rolle.casefold() in ("kind", "elternteil"):
            text = text.replace(name.name, first)
    return text


# ---- the entry ---------------------------------------------------------------------------------------------------


def answer(conn: sqlite3.Connection, member_id: int, text: str, now: int, engine: brain.Engine | None) -> Talk | NoTalk:
    """What Claude makes of this message, checked, or why nobody asks Claude. At most one request leaves. It never
    raises, and the store is only read."""
    if engine is None:
        return NoTalk("off")
    try:
        found = _answer(conn, member_id, text, now, engine)
    except Exception:
        found = NoTalk("own")
    engine.health.count(found.reason if isinstance(found, NoTalk) else "asked")
    return found


def _answer(conn: sqlite3.Connection, member_id: int, text: str, now: int, engine: brain.Engine) -> Talk | NoTalk:
    if not engine.talks:
        return NoTalk("off")
    if len(text) > brain.MAX_INPUT_CHARS:
        return NoTalk("long")
    if engine.health.paused():
        return NoTalk("pause")
    try:
        desk = operations.desk(conn, member_id, now)
        is_for_one = protocol.only_for_one(conn, member_id, now)
    except ValueError, TypeError, brain.Damaged:
        return NoTalk("family")
    if is_for_one(text):
        return NoTalk("private")

    # what was harmless when it was written may be private by now, or the small model has looked at it since
    def stays_here(one: Turn) -> bool:
        may_hold_a_name = chat_family.hold(conn, member_id, one.text, now, is_message=False) is not None
        return may_hold_a_name or any(is_for_one(text) or local.here().holds(text) for text in (one.text, one.reply))

    turns = [None if one is None or stays_here(one) else one for one in _so_far(member_id, now)]
    may_go = None if engine.here is None else engine.here.may_go
    made = build(text, desk, turns, may_go)
    if isinstance(made, NotSent):
        return NoTalk(made.reason)
    if engine.here is not None and engine.here.health(text):
        return NoTalk("health")
    result = ask(engine.door, TALK, made.filtered, desk.today)
    reason = result.reason if isinstance(result, Failed) else "asked"
    found = None if isinstance(result, Failed) else read(result.text, made, desk)
    reason = "schema" if reason == "asked" and (found is None or _is_empty(found)) else reason
    engine.health.heard(reason)
    return found if found is not None and reason == "asked" else NoTalk(reason)


def _is_empty(found: Talk) -> bool:
    return found.text is None and not (found.acts or found.plan or found.open)
