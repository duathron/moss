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
from moss.cli_text import BACK_HINT, ENTRY_FAILED_TEXT, GATHERED_TEXT, KEEP_REST_TEXT, NOT_CHANGED_TEXT, quote
from moss.confirm import Agreed
from moss.memory import Proposed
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
DELETE_TEXT: Final = "Soll ich {what} löschen? Zurück geht das nicht. Sag ja, wenn es weg soll."
ALL_DELETE_TEXT: Final = "Soll ich das so machen? Dann sag ja."
WAY_BACK_TEXT: Final = "Doch nicht? Schreib: {way}"
WAYS_BACK_TEXT: Final = "Doch nicht? Das geht einzeln: {what}."
NOT_BACK_TEXT: Final = "Das gilt nicht für {what}."
TOLD_TEXT: Final = "{name} liest es im nächsten Briefing."


# ---- the question ------------------------------------------------------------------------------------------------


def ask(conn: sqlite3.Connection, member_id: int, acts: Sequence[Act], desk: Desk, now: int) -> str | None:
    """Stores it, and the lines with the question below them. None: it could not be stored, so nothing may be asked."""
    lines, is_final = operations.lines(acts, desk), operations.has_final(acts, desk)
    content = Proposed(operations.pack(acts), lines, is_final)
    if not confirm.gather(conn, member_id, memory.Gathered("talk", content), now):
        return None
    if len(lines) == 1 and is_final:
        what = lines[0].removesuffix(_DELETED)
        return DELETE_TEXT.format(what=what[0].lower() + what[1:])
    if len(lines) == 1:
        return f"{_ended(lines[0])} {FITS_TEXT}"
    return "\n".join([*map(_bullet, lines), ALL_DELETE_TEXT if is_final else ALL_FIT_TEXT])


_DELETED: Final = f" lösche ich{operations._GONE}"


def _ended(line: str) -> str:
    """A day without its year has its full stop already."""
    return line if line.endswith(".") else f"{line}."


def _bullet(line: str) -> str:
    return f"{BULLET}{line}"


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
        return Agreed(differs=tuple(said for act in acts if (said := _differs(conn, act, desk)) is not None))
    try:
        with memory._transaction(conn):
            return _carried(conn, acts, calls, desk)
    except _Nothing, memory.EntryError, ReminderError, ValueError, OverflowError:
        return Agreed()


def _carried(conn: sqlite3.Connection, acts: Sequence[Act], calls: Sequence[operations.Call], desk: Desk) -> Agreed:
    memory.end_undo(conn, desk.me)  # so what is noted from here on is of these operations
    stays, ways, entered, can_go_back, is_told = list[str](), list[str](), list[keep.Done](), False, False
    changed = [*operations.replaced(acts, desk).values()]  # without its line there is no way back to the old days
    for call in calls:
        before = len(memory.undos(conn, desk.me, desk.now))
        result = _CALLED[call.store](conn, *call.values, **call.named)
        if not operations.worked(call, result):
            raise _Nothing
        if isinstance(result, keep.Done) and result.kind == "enter":
            entered.append(result)
        is_told |= call.store == "keep.report" and bool(result)
        is_noted = len(memory.undos(conn, desk.me, desk.now)) > before
        can_go_back |= is_noted
        if is_noted or call.of is None or not call.is_needed or operations.is_final(acts[call.of], desk):
            continue
        if acts[call.of] in changed:
            stays.append("die Abwesenheit")
            continue
        ways += (way := _way_out(acts[call.of], call, result))
        named = (
            operations._name(acts[call.of], desk) if acts[call.of].text or acts[call.of].thing else "die Abwesenheit"
        )
        stays.append(f"{named} ({', '.join(way)})" if way else named)
    accepted = [operations._number(act) for act in acts if act.name == "annehmen"]
    return Agreed(
        tuple(map(_after, operations.lines(acts, desk))),
        can_go_back=can_go_back,
        stays=tuple(stays),
        way_out=tuple(ways),
        entered=tuple(entered),
        accepted=accepted[0] if len(accepted) == 1 else None,
        told=desk.other_name if is_told else "",
        is_final=operations.has_final(acts, desk),
    )


def _way_out(act: Act, call: operations.Call, result: Any) -> list[str]:
    """The commands that take away what was stored, for what `zurück` does not know."""
    if isinstance(result, keep.Done) and result.kind in ("thoughts", "away"):
        return [f"Vergiss {number}" for number in result.numbers]
    number = None if act.thing is None else act.thing.number
    way = {
        "scheduler.add_reminder": f"Vergiss Erinnerung {result}",
        "memory.add_step": f"streiche {result}",
        "memory.activate": f"Vergiss {number}",
        "keep.keep_thought": f"Vergiss {number}",
        "keep.end_wait": f"{number} wartet",
    }.get(call.store)
    return [] if way is None else [way]


def _after(line: str) -> str:
    """The same line once it is done."""
    return line.replace(_DELETED, " habe ich gelöscht").removesuffix(operations._STAYS)


def _is_gone(conn: sqlite3.Connection, act: Act, desk: Desk) -> str:
    """What became of a thing that is not in the list any more."""
    was = act.thing
    if was is not None and was.kind == "proposal" and (entry := memory.entry(conn, desk.me, was.number)) is not None:
        return {"active": "ist inzwischen schon angenommen", "rejected": "ist inzwischen abgelehnt"}.get(
            entry.status, "ist nicht mehr offen"
        )
    if was is not None and was.kind == "step" and (found := memory.find_step(conn, desk.me, was.number)) is not None:
        return {"done": "ist inzwischen erledigt", "dropped": "fällt inzwischen weg"}.get(
            found[2].status, "ist nicht mehr offen"
        )
    same = (one for one in desk.things.values() if was is not None and (one.kind, one.text) == (was.kind, was.text))
    if was is not None and was.kind == "appointment" and (now := next(same, None)) is not None and now.day is not None:
        at = "" if now.at is None else f" um {now.at:%H:%M} Uhr"
        return f"ist inzwischen am {chat_plans.day_words(now.day, desk.today)}{at}"
    return "ist nicht mehr da"


def _differs(conn: sqlite3.Connection, act: Act, desk: Desk) -> str | None:
    """What is not any more as it was when moss asked. None: this one still could be done."""
    was, name = act.thing, operations._name(act, desk)
    now = None if was is None else desk.things.get((was.kind, was.number))
    if was is not None and now is None:
        return f"{quote(was.text)} {_is_gone(conn, act, desk)}."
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
    core: str | None = GATHERED_TEXT  # the list stands right above the yes
    if len(done) == 1:  # so does the line of an appointment, and `entered` says what comes of it
        core = None if entered else f"Gut. {_ended(done[0])}"
    name = "Der andere Elternteil" if agreed.told.startswith("dem ") else agreed.told
    told = TOLD_TEXT.format(name=name) if name else None
    return below(" ".join(filter(None, (core, *entered, told))), *_ways_back(agreed))


def _ways_back(agreed: Agreed) -> list[str]:
    """How all of it goes back. What does not was said before the yes."""
    if agreed.can_go_back:
        return [BACK_HINT, *([NOT_BACK_TEXT.format(what=", ".join(agreed.stays))] if agreed.stays else [])]
    if len(agreed.way_out) < 2:
        return [WAY_BACK_TEXT.format(way=way) for way in agreed.way_out]
    return [WAYS_BACK_TEXT.format(what=", ".join(one for one in agreed.stays if one.endswith(")")))]


def ask_for_the_rest(conn: sqlite3.Connection, member_id: int, rest: Sequence[str], now: int) -> str | None:
    """What the parent has named and is stored nowhere. None: nothing, or another question waits."""
    texts = tuple(dict.fromkeys(" ".join(one.split())[: operations.MAX_NEW] for one in rest))
    if not texts or confirm.waiting(conn, member_id):
        return None
    if not confirm.gather(conn, member_id, memory.Gathered("thoughts", texts), now):
        return None
    return KEEP_REST_TEXT.format(what=", ".join(map(quote, texts)))
