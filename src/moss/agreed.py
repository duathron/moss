"""What Claude has proposed: the question, the one yes that carries it out, and what the parent reads (part W13-2).

`ask` stores the proposal as the one short question of this parent. `carry` is what `confirm.answer` calls after the
yes, inside its transaction: the state is read anew, and everything is done or nothing. Which functions of the store
that needs says the table `operations.TABLE`; `_CALLED` is the only place that connects their names with them.
"""

import sqlite3
from collections.abc import Callable, Sequence
from typing import Any, Final

from moss import chat_plans, confirm, keep, memory, operations, scheduler
from moss.brain import Damaged
from moss.cli_text import BACK_HINT, ENTRY_FAILED_TEXT, KEEP_REST_TEXT, NOT_CHANGED_TEXT, quote
from moss.confirm import Agreed
from moss.memory import Left, Proposed
from moss.operations import Act, Desk
from moss.scheduler import ReminderError
from moss.structure import BULLET, below

_CALLED: Final[dict[str, Callable[..., Any]]] = {
    "keep.carry_out": keep.carry_out,
    "keep.carry_out_options": keep.carry_out_options,
    "keep.end_wait": keep.end_wait,
    "keep.keep_thought": keep.keep_thought,
    "keep.remind_other": keep.remind_other,
    "keep.report": keep.report,
    "keep.say_date": keep.say_date,
    "keep.take_plan": keep.take_plan,
    "memory.activate": memory.activate,
    "memory.add_step": memory.add_step,
    "memory.change_step": memory.change_step,
    "memory.reject": memory.reject,
    "scheduler.add_reminder": scheduler.add_reminder,
}

FITS_TEXT: Final = "Passt das?"
ALL_FIT_TEXT: Final = "Passt das so?"
DONE_TEXT: Final = "Gut, mache ich so:"
NOT_BACK_TEXT: Final = "Davon kann ich nicht zurücknehmen: {what}."
NO_WAY_BACK_TEXT: Final = "Zurücknehmen kann ich das nicht."


# ---- the question ------------------------------------------------------------------------------------------------


def ask(
    conn: sqlite3.Connection, member_id: int, acts: Sequence[Act], desk: Desk, rest: Sequence[Left], now: int
) -> str | None:
    """Stores it, and the lines with the question below them. None: it could not be stored, so nothing may be asked."""
    lines = tuple(operations.line(act, desk) for act in acts)
    is_final = any(operations.is_final(act, desk) for act in acts)
    lapses = tuple(_lapses(act, desk) for act in acts)
    content = Proposed(operations.pack(acts), lines, is_final, lapses, tuple(rest))
    if not confirm.gather(conn, member_id, memory.Gathered("talk", content), now):
        return None
    return f"{_ended(lines[0])} {FITS_TEXT}" if len(lines) == 1 else "\n".join([*map(_bullet, lines), ALL_FIT_TEXT])


def _ended(line: str) -> str:
    """A day without its year has its full stop already."""
    return line if line.endswith(".") else f"{line}."


def _bullet(line: str) -> str:
    return f"{BULLET}{line}"


def _lapses(act: Act, desk: Desk) -> Left:
    """What of it would be lost if nobody says yes, in words that can be kept as a thought."""
    if act.thing is not None and act.name != "ergänzen" or not act.text:
        return Left(operations.line(act, desk).removesuffix(operations._GONE), False)
    when = [] if act.day is None else [chat_plans.day_words(act.day, desk.today)]
    when += [] if act.at is None else [f"{act.at:%H:%M} Uhr"]
    return Left(", ".join((act.text, *when)), True)


# ---- the yes -----------------------------------------------------------------------------------------------------


class _Nothing(Exception):
    """One of them did not work, so none is done."""


def carry(conn: sqlite3.Connection, member_id: int, proposed: Proposed, now: int) -> Agreed:
    """All of it or nothing. Only `confirm.answer` calls this, inside its transaction."""
    try:
        acts, desk = operations.unpack(proposed.acts), operations.desk(conn, member_id, now)
    except ValueError, TypeError, Damaged:
        return Agreed()
    calls = operations.calls(acts, desk)
    if isinstance(calls, str):
        return Agreed(differs=tuple(said for act in acts if (said := _differs(act, desk)) is not None))
    try:
        with memory._transaction(conn):
            return _carried(conn, acts, calls, desk)
    except _Nothing, memory.EntryError, ReminderError, ValueError, OverflowError:
        return Agreed()


def _carried(conn: sqlite3.Connection, acts: Sequence[Act], calls: Sequence[operations.Call], desk: Desk) -> Agreed:
    memory.end_undo(conn, desk.me)  # so what is noted from here on is of these operations
    stays, ways, entered, can_go_back = list[str](), list[str](), list[keep.Done](), False
    for call in calls:
        before = len(memory.undos(conn, desk.me, desk.now))
        result = _CALLED[call.store](conn, *call.values, **call.named)
        if not operations.worked(call, result):
            raise _Nothing
        if isinstance(result, keep.Done) and result.kind == "enter":
            entered.append(result)
        is_noted = len(memory.undos(conn, desk.me, desk.now)) > before
        can_go_back |= is_noted
        if is_noted or call.of is None or not call.is_needed or operations.is_final(acts[call.of], desk):
            continue
        ways += (way := _way_out(call, result))
        named = (
            operations._name(acts[call.of], desk) if acts[call.of].text or acts[call.of].thing else "die Abwesenheit"
        )
        stays.append(f"{named} ({', '.join(way)})" if way else named)
    return Agreed(
        tuple(_after(operations.line(act, desk)) for act in acts),
        can_go_back=can_go_back,
        stays=tuple(stays),
        way_out=tuple(ways),
        entered=tuple(entered),
        accepted=operations._number(acts[0]) if [act.name for act in acts] == ["annehmen"] else None,
        is_final=any(operations.is_final(act, desk) for act in acts),
    )


def _way_out(call: operations.Call, result: Any) -> list[str]:
    """The commands that take away what was stored, for what `zurück` does not know."""
    if call.store == "scheduler.add_reminder":
        return [f"Vergiss Erinnerung {result}"]
    if isinstance(result, keep.Done) and result.kind in ("thoughts", "away"):
        return [f"Vergiss {number}" for number in result.numbers]
    return []


def _after(line: str) -> str:
    """The same line once it is done."""
    return line.replace(f" lösche ich{operations._GONE}", " habe ich gelöscht")


def _differs(act: Act, desk: Desk) -> str | None:
    """What is not any more as it was when moss asked. None: this one still could be done."""
    was, name = act.thing, operations._name(act, desk)
    now = None if was is None else desk.things.get((was.kind, was.number))
    if was is not None and now is None:
        return f"{name} ist inzwischen erledigt oder nicht mehr da."
    if was is not None and now is not None and now != was:
        if was.owner != now.owner:
            whom = (
                "niemand"
                if now.owner is None
                else {"me": "du", "other": desk.other_name, "both": "ihr beide"}[now.owner]
            )
            return (
                f"{name}: Das macht inzwischen {whom}." if now.owner != "me" else f"{name}: Das machst inzwischen du."
            )
        if (was.day, was.at) != (now.day, now.at) and now.day is not None:
            at = "" if now.at is None else f" um {now.at:%H:%M} Uhr"
            return f"{name} ist inzwischen am {chat_plans.day_words(now.day, desk.today)}{at} dran."
        if was.is_waiting != now.is_waiting:
            return f"{name} wartet inzwischen{'' if now.is_waiting else ' nicht mehr'}."
        if was.text != now.text:
            return f"{name} heißt inzwischen {quote(now.text)}."
        return f"Bei {name} hat sich inzwischen etwas geändert."
    fault = operations.row_of(act).fault(act, desk)
    if fault is None:
        return None
    return {
        "over": f"{name}: Der Zeitpunkt ist schon vorbei.",
        "there already": f"{name} steht inzwischen schon im Kalender.",
        "no calendar": f"{name}: Der Kalender ist gerade nicht verbunden.",
    }.get(fault, f"{name}: Das geht so nicht mehr.")


# ---- what the parent reads ---------------------------------------------------------------------------------------


def text(agreed: Agreed, entered: Sequence[str] = ()) -> str:
    """After the yes. `entered`: what is said of an appointment for the calendar."""
    if agreed.differs:
        return " ".join((*agreed.differs, NOT_CHANGED_TEXT))
    if not agreed.done:
        return ENTRY_FAILED_TEXT
    done = agreed.done
    core = f"Gut. {_ended(done[0])}" if len(done) == 1 else "\n".join([DONE_TEXT, *map(_bullet, done)])
    hint = BACK_HINT if agreed.can_go_back else None
    stays = NOT_BACK_TEXT.format(what=", ".join(agreed.stays)) if hint and agreed.stays else None
    # for a reminder `zurück` names the command, for an appointment the place where it can be changed
    if hint is None and len(agreed.stays) > len(agreed.way_out) + len(agreed.entered):
        stays = NO_WAY_BACK_TEXT
    if len(done) == 1:
        return below(" ".join((core, *entered)), hint, stays)
    return below(core, *entered, hint, stays)


def ask_for_the_rest(conn: sqlite3.Connection, member_id: int, rest: Sequence[Left], now: int) -> str | None:
    """Once, after the yes: what came up in the talk and is stored nowhere. None: nothing, or another question waits."""
    texts = tuple(dict.fromkeys(" ".join(one.text.split())[: operations.MAX_NEW] for one in rest))
    if not texts or confirm.waiting(conn, member_id):
        return None
    if not confirm.gather(conn, member_id, memory.Gathered("thoughts", texts), now):
        return None
    return KEEP_REST_TEXT.format(what=", ".join(map(quote, texts)))
