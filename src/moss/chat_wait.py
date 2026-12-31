"""Steps that wait for somebody else (part W7-1): "37 wartet auf den Handwerker, bis Freitag".

The step rests until that day, then moss asks once in the morning briefing. `agenda` decides what stands where; a real
deadline is told all the same. The reason never leaves this device, and moss writes to nobody.
"""

import sqlite3
from collections.abc import Callable
from datetime import date, timedelta
from typing import Final

from moss import agenda, chat_forms, chat_load, chat_plans, keep
from moss.agenda import Item
from moss.brain import Engine
from moss.briefing import Line, Part
from moss.chat_plans import GAP, NOTHING_CHANGED, Command, Day, DayAsk, _No, _Target
from moss.cli_text import ENTRY_FAILED_TEXT, quote
from moss.structure import numbered

MAX_REASON: Final = 60
HOW_TEXT: Final = "Das habe ich nicht verstanden. Schreib jeden Schritt einzeln, so: {n} wartet auf …, bis …"
AFTER_TODAY_TEXT: Final = "Der Tag muss nach heute liegen."
UNREAD_DAY_TEXT: Final = "Den Tag lese ich nicht, oder er ist schon vorbei."


def claim(
    conn: sqlite3.Connection,
    member_id: int,
    text: str,
    now: int,
    engine: Engine | None,
    send_now: Callable[[str], object] | None,
) -> str | None:
    """The answer to a whole message this file knows by itself. None: not ours."""
    form = chat_forms.read(text, member_id, now)
    if form is None or form.kind != "wait" or form.number is None:
        return None
    if form.is_nearly:
        return chat_plans._said(member_id, now, HOW_TEXT.format(n=form.number))
    try:
        # a step that is done, unknown or of a proposal gets the same answer as for `erledigt`
        [target] = chat_plans._checked(conn, member_id, Command("erledigt", (form.number,)), now, ())
        if form.name is not None and chat_plans._words(form.name) != chat_plans._words(target.step.text):
            raise _No(HOW_TEXT.format(n=form.number))
        if form.is_over:
            said = _no_more(conn, member_id, target, now)
        else:
            said = _wait(conn, member_id, target, form.what, form.day, now)
    except _No as no:
        said = no.reply
    return chat_plans._said(member_id, now, said)


def _command(number: int, reason: str | None, day: str) -> str:
    """The message as it can be sent."""
    return f"{number} wartet bis {day}" if reason is None else f"{number} wartet auf {reason}, bis {day}"


def _no_more(conn: sqlite3.Connection, member_id: int, target: _Target, now: int) -> str:
    name = numbered(quote(target.step.text), target.number)
    if target.number not in keep.waits(conn, member_id):
        return f"{name} wartet auf niemanden. {NOTHING_CHANGED}"
    if not keep.end_wait(conn, member_id, target.number, now):
        raise _No(ENTRY_FAILED_TEXT)
    today, due = chat_plans._today(now), target.step.due_on
    said = f"{name} wartet nicht mehr und ist wieder offen."
    return f"{said} Dran ist er am {_end_of(chat_plans.day_words(due, today))}" if due > today else said


def _wait(
    conn: sqlite3.Connection, member_id: int, target: _Target, what: str | None, words: str | None, now: int
) -> str:
    number = target.number
    reason = None if what is None else chat_plans._storable(" ".join(what.split()))
    if reason is not None and len(reason) > MAX_REASON:
        raise _No(f"Das ist mir zu lang, höchstens {MAX_REASON} Zeichen gehen. {NOTHING_CHANGED}")
    read = None if words is None else chat_plans.read_day(words, now)
    if reason is not None and not target.entry.private:
        day = chat_plans._typed_day(read.day, now) if isinstance(read, Day) else GAP
        _refuse_secret(conn, member_id, target, reason, day, now)
    if read is None:
        # "37 wartet", as the help has it: show all of the form
        raise _No(f"Bis wann? Schreib: {_command(number, reason or GAP, GAP)}")
    until = _until(read, number, reason, now)
    if not keep.set_wait(conn, member_id, number, until, reason, now):
        raise _No(ENTRY_FAILED_TEXT)
    said = _rests(conn, member_id, target, until, now)
    said += chat_plans._too_late("Das", until, target.plan, chat_plans._today(now))
    said += chat_plans._no_clock(read, now) if isinstance(read, Day) else []
    if reason is not None and not target.entry.private:
        said.append("Das lest ihr beide.")
    return " ".join(said)


def _until(read: Day | DayAsk, number: int, reason: str | None, now: int) -> date:
    today = chat_plans._today(now)
    if isinstance(read, Day):
        if read.day > today:
            return read.day
    elif read.options:  # "bis Freitag" on a Friday
        in_a_week = _command(number, reason, chat_plans._typed_day(read.options[-1], now))
        raise _No(f"{AFTER_TODAY_TEXT} Meinst du in einer Woche? Schreib: {in_a_week}")
    else:  # not understood, or a day that is over: the reader does not say which
        in_a_week = _command(number, reason, chat_plans._typed_day(today + timedelta(days=7), now))
        raise _No(f"{UNREAD_DAY_TEXT} Schreib ihn zum Beispiel so: {in_a_week}")
    raise _No(f"Bis wann? {AFTER_TODAY_TEXT} Schreib: {_command(number, reason, GAP)}")


def _refuse_secret(conn: sqlite3.Connection, member_id: int, target: _Target, reason: str, day: str, now: int) -> None:
    """Both parents read the reason beside the step. The rules are those for a note, see `chat_plans._refuse_gift`."""
    without = f"Ohne den Grund geht es: {_command(target.number, None, day)}"
    if chat_plans._for_me(reason)[1]:
        raise _No(f"Den Grund könnt ihr beide lesen, darum ist nichts gespeichert. {without}")
    gift = chat_plans._gift_in(conn, member_id, target.entry, target.plan, [(reason, None)])
    if gift == "named":
        raise _No(
            f"Das klingt nach einem Geschenk, und den Grund könnt ihr beide lesen. Gespeichert ist nichts. {without}"
        )
    last, again = chat_plans._state(member_id).before, _command(target.number, reason, day)
    is_said_again = 0 <= now - last.at <= chat_plans.TALK_SECONDS and again in last.named
    if gift == "unclear" and not is_said_again:
        chat_plans._note_named(member_id, now, [again])
        raise _No(
            "Ist das ein Geschenk für einen von euch? Den Grund könnt ihr beide lesen, darum ist noch "
            f"nichts gespeichert. {_end_of(without)} Soll er trotzdem hinein, schreib: {again}"
        )


def _rests(conn: sqlite3.Connection, member_id: int, target: _Target, until: date, now: int) -> list[str]:
    today, step = chat_plans._today(now), target.step
    reason = keep.waits(conn, member_id)[target.number].reason
    days = chat_plans.day_words(until, today)
    rests = _end_of(days) if reason is None else f"{days}, wartet auf {quote(reason)}."
    owner, other = agenda._owner(conn, step)
    whom = ""
    if owner == "member" and other is not None and other != member_id:
        whom = f" bei {chat_load.called(conn, member_id, other, 'dem')}"
    said = [f"{numbered(quote(step.text), target.number)} ruht bis {rests} Dann frage ich einmal{whom} nach."]
    due = chat_plans.day_words(step.due_on, today)
    if step.due_fixed:
        is_over = step.due_on < today
        said.append(
            f"Die Frist war am {due}, das melde ich trotzdem." if is_over else f"Die Frist am {due} melde ich trotzdem."
        )
    elif step.due_on > until:
        said.append(f"Dran ist er am {_end_of(due)}")
    return said


def _end_of(text: str) -> str:
    """A day of this year ends with a full stop already, and "…" needs none."""
    return text if text.endswith((".", GAP)) else f"{text}."


# ---- the morning -------------------------------------------------------------------------------------------------


def daily(conn: sqlite3.Connection, member_id: int, today: date, now: int) -> Part | None:
    """The one question about each step whose day has come, for whoever does it. It alone is worth a briefing."""
    asked = [item for _, item in agenda._steps(conn, member_id, today, None) if item.asks]
    if not asked:
        return None
    asked.sort(key=agenda._by_day)
    lines = tuple(Line(_question(conn, member_id, item, today), item.number) for item in asked)
    return Part(None, lines, sends=True, sent=lambda shown: keep.wait_asked(conn, member_id, shown, today))


def _question(conn: sqlite3.Connection, member_id: int, item: Item, today: date) -> str:
    """Without a question mark: a yes would mean nothing here."""
    if item.wait is None:
        raise RuntimeError("only a step that waits is asked about")
    due = item.on or today
    name = chat_load._named(conn, member_id, item) if item.checkup else numbered(quote(item.text), item.number)
    until, day = (chat_plans.day_words(one, today) for one in (item.wait.until, due))
    whom = "" if item.wait.reason is None else f", wartet auf {quote(item.wait.reason)}"
    said = [f"{name} sollte bis {until} ruhen{whom}."]
    if item.fixed and due == today:
        said.append("Frist heute.")
    elif item.fixed:
        said.append(_end_of(f"Frist {'war' if due < today else 'ist'} am {day}"))
    said.append(f"Fertig: erledigt {item.number}. Noch nicht: {item.number} wartet bis {GAP}")
    if (due - today).days <= 1:
        said.append("Sonst steht es ab morgen wieder bei den offenen.")
    elif not item.fixed:  # the day of a deadline stands there already
        said.append(f"Sonst ist es am {day} dran.")
    return " ".join(said)
