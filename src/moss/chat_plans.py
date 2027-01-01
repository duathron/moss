"""Plans in the chat (part V8): the one text that shows a proposal, the pure rules that read a message, the commands
for steps, and the places where `chat.py` calls this file.

The rules know no database and change nothing. An exact command is a `Command`. A message that is almost one, or that
has two readings, is an `AskBack`: never the first reading that fits.

Everything is read as the person who gets the text. What is stored stands in „…“, and `memory` keeps no quotation mark
in a stored text, so a letter of the Kita can never go on in the voice of moss.

Nothing here calls `confirm.answer`: `chat.py` has done so before, and after an error it brings an offer back.
"""

import logging
import re
import sqlite3
import unicodedata
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time, timedelta
from functools import partial
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Final, Literal

from moss import (
    auth,
    brain,
    chat_facts,
    chat_family,
    confirm,
    family,
    keep,
    last_time,
    local,
    memory,
    parse,
    portions,
    privacy,
    receipt,
    state,
    structure,
    thinking,
)
from moss.cli_text import (
    BACK_HINT,
    DAMAGED_TEXT,
    ENTRY_FAILED_TEXT,
    NO_ALARM_OPEN_TEXT,
    NOT_OPEN_TEXT,
    NOTHING_OPEN_TEXT,
    UNKNOWN_TEXT,
    UNSEEN_TEXT,
    quote,
)
from moss.memory import Fact, Plan, Step
from moss.portions import lettered, open_letters
from moss.scheduler import TZ
from moss.store import asking, person_of
from moss.structure import below, numbered
from moss.thinking import NOT_PLANNED
from moss.visible import MAX_TEXT, is_help, plain
from moss.words import is_known

if TYPE_CHECKING:
    from moss.late import Knew

log = logging.getLogger(__name__)

# What Claude may understand that this file answers. `chat.py` takes the owner of every intent from here.
INTENTS: Final = ("vorhaben", "vorbereiten", "erledigt", "streichen", "übergeben", "verschieben")
_WEEKDAYS: Final = ("Mo", "Di", "Mi", "Do", "Fr", "Sa", "So")
_FAR: Final = 183  # days: from here on a day without its year could be taken for the one of another year
_GUESS: Final = "etwa"  # moss proposed this day, nobody named it


def _day(day: date, today: date) -> str:
    year = f"{day:%Y}" if abs((day - today).days) >= _FAR else ""
    return f"{_WEEKDAYS[day.weekday()]} {day:%d.%m.}{year}"


day_words = _day  # the same day reads the same in the briefings


def _source(step: Step, plan: Plan) -> str:
    """What is known about the day: moss proposed it, or it stands in a text. Else nothing: a changed proposal counts as
    one of a person, and the store cannot tell which of its days that person has named."""
    if plan.kind == "checkup":
        return ""
    if not step.due_fixed:
        return _GUESS
    return "laut Text" if plan.origin == "text" else ""


def _owner(step: Step, member_id: int, names: dict[int, str]) -> str:
    """Empty for an open step."""
    if step.owner == "open":
        return ""
    if step.owner == "both":
        return ", für euch beide"
    if step.member_id == member_id:
        return ", für dich"
    name = names.get(step.member_id or 0)
    return ", für den anderen Elternteil" if name is None else f", für {name}"


def _step_line(step: Step, plan: Plan, member_id: int, today: date, names: dict[int, str]) -> str:
    until = f"{_source(step, plan)} bis {_day(step.due_on, today)}".strip()
    return f"{in_a_list(step.text, plan)}, {until}{_owner(step, member_id, names)}"


def wait_text(wait: keep.Wait | None, today: date) -> str:
    """Behind the line of a step: whom it waits for, and until when. Empty once that day is over."""
    if wait is None or wait.until < today:
        return ""
    return f", wartet{'' if wait.reason is None else f' auf {quote(wait.reason)}'} bis {_day(wait.until, today)}"


def moved_texts(conn: sqlite3.Connection, member_id: int, today: date) -> dict[int, tuple[str, str]]:
    """Plan -> what this parent is told about its moved date, without the title, and the mark for having read it."""
    found, both = keep.moved(conn, member_id, today), keep.moved(conn, memory.SHARED, today, by_own=False)
    texts = {}
    for number, one in found.items():
        entry, old = memory.entry(conn, member_id, number), _day(one.old_on, today)
        # what both may know is something else: this day is only in a calendar of this parent
        tells = " Den neuen Tag lest ihr dann beide." if entry and not entry.private and both.get(number) != one else ""
        end = "" if old.endswith(".") else "."
        if one.new_on is not None and one.new_on < today:
            text = (
                f"Der Termin war schon am {_day(one.new_on, today)}, nicht erst am {old}{end} Alles erledigt? "
                f"Dann: Vergiss {number}.{tells} Neuer Tag: nimm {number} mit auf {GAP}"
            )
        elif one.new_on is not None:
            text = (
                f"Der Termin ist jetzt am {_day(one.new_on, today)} statt am {old}{end}{tells} Alles "
                f"mitnehmen: nimm {number} mit"
            )
        elif one.state == "unclear":
            text = (
                f"Der Termin steht nicht mehr am {old} im Kalender, und beim neuen Tag bin ich nicht sicher.{tells} "
                f"Schreib ihn mir: nimm {number} mit auf {GAP}"
            )
        else:
            text = (
                f"Der Termin am {old} steht nicht mehr im Kalender. Gilt er noch? Wenn nicht: Vergiss {number}.{tells} "
                f"Neuer Tag: nimm {number} mit auf {GAP}"
            )
        # "gone" and "unclear" are two different things to read
        mark = {"gone": "0", "unclear": "1"}.get(one.state) or f"{one.new_on}"
        texts[number] = (mark, text)
    return texts


def _moved_line(conn: sqlite3.Connection, member_id: int, number: int, now: int) -> str | None:
    """The same for one plan in an answer: from now on this parent has read it, so `nimm 14 mit` counts."""
    mark, text = moved_texts(conn, member_id, _today(now)).get(number, (None, None))
    if mark is not None:
        memory.set_marker(conn, f"moved-{member_id}-{number}", mark)
    return text


KNOWN_TEXT: Final = "Das weiß ich schon"


def _answer_lines(conn: sqlite3.Connection, member_id: int, entry: memory.Entry) -> list[str]:
    """What the parents have answered to this plan. What an extension asked is answered beside the plan it extends."""
    stored = keep.answers(conn, member_id)
    found = list(stored.get(entry.id, ()))
    link = memory.marker(conn, f"extends-{entry.id}")
    if link is not None and isinstance(entry.content, Plan):
        found += [one for one in stored.get(int(link), ()) if one.question in entry.content.questions]
    if not found:
        return []
    lines = [answer_text(one) for one in found]
    more = len(lines) - MOST_ANSWERS
    return [*lines[-MOST_ANSWERS:], *([f"und {more} weitere"] if more > 0 else [])]


def answer_text(answer: keep.Answer) -> str:
    asked = "Außerdem:" if answer.question is None else quote(_most(answer.question))
    return f"{asked} {_most(answer.text)}{' (nur für dich)' if answer.is_own else ''}"


def _most(text: str) -> str:
    return text if len(text) <= 100 else f"{text[:99].rstrip()}…"


def _title(
    conn: sqlite3.Connection, member_id: int, plan: Plan, today: date, named: Callable[[str], str] = quote
) -> str:
    """Title and day. A check-up has its child and the latest day on which it is still possible, both with the year.
    `named`: `unmarked` under a heading."""
    child = ""
    if plan.kind == "checkup":
        about = None if plan.about is None else memory.entry(conn, member_id, plan.about)
        child = " ohne Kind" if about is None else f" für {named(memory.label(about.content))}"
    if plan.kind == "checkup" and plan.end_on is not None:
        days = f"{plan.target_on:%d.%m.%Y} bis spätestens {plan.end_on:%d.%m.%Y}"
    else:
        days = _day(plan.target_on, today)
        if plan.end_on is not None and plan.end_on != plan.target_on:
            days += f" bis {_day(plan.end_on, today)}"
    guess = "" if plan.target_fixed else f"{_GUESS} "
    return f"{named(plan.title)}{child}, {guess}{days}"


FIRST_QUESTIONS: Final = 3  # Claude puts the ones that change the plan in front


def plan_text(conn: sqlite3.Connection, member_id: int, number: int, now: int, how: str = "") -> str | None:
    """The whole proposal in one message, never shortened. `how`: a sentence about answers, below its questions.

    None unless `number` is a plan this person may see and can still say yes to. The caller cannot tell why: a private
    proposal of the other parent is like a number that never existed. The caller asks for active members only.
    """
    found = memory.entry(conn, member_id, number)
    if found is None or not isinstance(found.content, Plan):
        return None
    plan = found.content
    if not confirm.can_answer(found, plan, now):
        return None
    today = datetime.fromtimestamp(now, TZ).date()
    readers = "nur für dich" if found.private else "für euch beide"
    head = numbered(f"Vorschlag {readers}: {_title(conn, member_id, plan, today)}", number)
    names = _names(conn, member_id)
    steps = [numbered(_step_line(step, plan, member_id, today, names), step.id) for step in plan.steps]
    answered = _answer_lines(conn, member_id, found)
    parts: list[structure.Part | str] = [structure.Part("Schritte", steps)]
    if plan.note is not None:
        parts.append(f"Notiz: {quote(plan.note)}")
    parts.append(structure.Part(KNOWN_TEXT, answered))
    learned = memory.marker(conn, f"learned-{number}")
    if learned is not None:  # only what Claude was really told
        parts.append("\n".join(last_time.lines(conn, plan, int(learned))))
    questions = open_letters(conn, member_id, found)
    guesses = _guesses(conn, member_id, number)
    days = [f"{letter}) {quote(q)}" for letter, q in questions.items() if q.startswith(NOT_PLANNED)]
    parts.append(structure.Part("Das kann eine Frist sein, einen Schritt habe ich dafür noch nicht", days, ""))
    optional = [
        f"{letter}) {quote(q)}{guesses.get(q, '')}" for letter, q in questions.items() if not q.startswith(NOT_PLANNED)
    ]
    if optional and found.health:
        parts.append(structure.Part("Noch offen", optional, ""))
    elif optional:
        # after an answer the old questions stand in front, and nobody has said which are the most important now
        count = len(optional) if answered else FIRST_QUESTIONS
        parts.append(structure.Part("Das hilft mir, muss aber nicht sein", optional[:count], ""))
        parts.append(structure.Part("Wenn ihr mögt", optional[count:], ""))
    parts += [how, *_guessed(conn, member_id, found)]
    answers = f"Einplanen: {_cmd('ja', number)}. Weglassen: {_cmd('nein', number)}"
    if questions and found.health:  # nothing of it goes to Claude, so an answer would lead nowhere
        answers += f". Eigene Schritte: {_cmd('dazu', number, text=GAP)}"
    return structure.message(head, filter(None, parts), answers)


def _guesses(conn: sqlite3.Connection, member_id: int, number: int) -> dict[str, str]:
    """What moss has told that it assumes, behind the question it stands for."""
    return {
        question: f", ich plane erst mal so: {quote(one.assumption)}"
        for (entry, question), one in keep.plan_questions(conn, member_id).items()
        if entry == number and one.told_on is not None and one.assumption is not None
    }


# ---- a plan in small portions ------------------------------------------------------------------------------------
# `portions` decides what is said, here are the words.

_NUMBERS: Final = ("null", *"ein zwei drei vier fünf sechs sieben acht neun zehn elf zwölf".split())
MOST_WHY: Final = 160  # characters of the sentence of Claude that says what is urgent
FRIENDLY: Final = "Danke, das passt zu dem, was wir schon haben."
NO_IDEA: Final = "Mehr fällt mir dazu gerade nicht ein."


def _count(number: int, one: str = "ein") -> str:
    return one if number == 1 else _NUMBERS[number] if number < len(_NUMBERS) else str(number)


def _steps_word(number: int) -> str:
    return "einen Schritt" if number == 1 else f"{_count(number)} Schritte"


def _long_day(day: date, today: date) -> str:
    year = f" {day:%Y}" if abs((day - today).days) >= _FAR else ""
    return f"{day.day}. {parse._MONTHS[day.month - 1].capitalize()}{year}"


_FAR_AWAY: Final = 7 * 13


def _until(day: date, today: date) -> str:
    days = (day - today).days
    if days < 2:
        return "Das ist schon morgen." if days == 1 else "Das ist schon heute."
    if days < 14:
        return f"Bis dahin sind es {_count(days)} Tage."
    if days >= _FAR_AWAY:
        return f"Bis dahin sind es etwa {_count(round(days / 30.4))} Monate."
    return f"Bis dahin sind es {'' if days % 7 == 0 else 'gut '}{_count(days // 7)} Wochen."


def _around(day: date) -> str:
    part = "Anfang" if day.day <= 10 else "Mitte" if day.day <= 20 else "Ende"
    return f"{part} {parse._MONTHS[day.month - 1].capitalize()}"


_LIKE_MOSS: Final = re.compile(r"\b(?:schreibt?|antworte[nt]?|ja|nein|passt|moss|claude)\b")
# A number of moss, see `structure.numbered`, a new line of it, or a quotation mark without its other one: whatever
# stands behind that one would count as quoted.
_LIKE_A_NUMBER: Final = re.compile(r"[(（]\s*\d+\s*[)）]|^\s*[•*-]|„[^“]*\Z|\A[^„]*“")


# The commands that `_NAMES_A_COMMAND` leaves out, and those of one word.
_ALSO_A_COMMAND: Final = re.compile(
    r"\bvergiss\b|\bnimm \d|\A\W*(?:pause|weiter|zurueck|hilfe|fertig|erledigt|plane das)\W*\Z"
)
# The headings of the briefings and of "Land unter", and the question `ASK_WHO_TAKES`.
_LIKE_A_HEADING: Final = re.compile(
    r"wer uebernimmt \d|\A\W*(?:(?:heute )?noch offen|ueberfaellig|heute dran|das braucht euch noch|gut zu wissen"
    r"|laeuft schon|termine|ausserdem|vorrat|das muss bleiben|was diese woche zusammenhaengt"
    r"|diese vorschlaege warten noch auf deine antwort)\W*\Z"
)


def sounds_like_moss(text: str) -> bool:
    """Would it be taken for a question, a command or a number of moss if it stood there without quotation marks?"""
    whole = text.casefold().replace("…", "")  # the end of a cut one is no command
    if _LIKE_A_NUMBER.search(text) is not None or _NAMES_A_COMMAND.search(whole) is not None:
        return True
    return any(one.search(thinking._fold(text)) is not None for one in (_LIKE_MOSS, _ALSO_A_COMMAND, _LIKE_A_HEADING))


def unmarked(text: str) -> str:
    """A title under a heading, also one from outside: with quotation marks only if it sounds like moss."""
    return quote(text) if sounds_like_moss(text) else text


def _spoken(text: str, plan: Plan) -> str:
    """A stored text without quotation marks, so that it reads like a talk. Not one from outside, and none that
    sounds as if moss told somebody what to write: these must never speak as moss."""
    is_like_moss = _LIKE_A_NUMBER.search(text) is not None or _LIKE_MOSS.search(thinking._fold(text)) is not None
    return quote(text) if plan.is_foreign or is_like_moss else text


def in_a_list(text: str, plan: Plan) -> str:
    """`unmarked` for a step or the title of its plan. If one step needs the marks, every step of this plan has them, so
    that a list looks the same from its first line to its last."""
    return quote(text) if any(map(sounds_like_moss, (text, *(step.text for step in plan.steps)))) else text


def in_a_sentence(text: str, plan: Plan) -> str:
    """The same where no heading stands above it: there a text from outside always has its marks."""
    return quote(text) if plan.is_foreign else in_a_list(text, plan)


def _bullets(steps: Iterable[Step], plan: Plan, today: date) -> list[str]:
    """What only stands in a letter is named as such. No number: `alles` has them."""
    said = {True: ", laut Text bis ", False: ", bis "}
    is_letter = plan.origin == "text"
    return [
        f"{in_a_list(step.text, plan)}{said[is_letter and step.due_fixed]}{_long_day(step.due_on, today)}"
        for step in steps
    ]


def _days_text(days: Iterable[str]) -> list[str]:
    return [f"Das kann eine Frist sein, einen Schritt habe ich dafür noch nicht: {quote(day)}" for day in days]


PASST: Final = "Mit „passt“ plane ich es ein"


BOTH_READ: Final = "Lesen könnt ihr es beide."
SHOWS_ALL: Final = ", „alles“ zeigt den Rest"
SHOWS_THEM: Final = "Alle {} Schritte zeigt: alles"


def _closing(is_all: bool) -> str:
    return PASST if is_all else f"{PASST}{SHOWS_ALL}"


def _first_text(entry: memory.Entry, look: portions.Look, why: str, now: int, *, adds: bool, names: bool) -> str:
    """The first answer to an order: a talk, so it has no heading. `why`: the sentence of Claude about what is urgent.
    `adds`: to a running plan."""
    plan, today = entry.content, _today(now)
    assert isinstance(plan, Plan)  # noqa: S101 - `portions` has looked at it
    lead = []
    if not adds:
        if plan.origin == "text" or (names and plan.target_fixed):
            lead.append(f"{quote(plan.title)} ist am {_long_day(plan.target_on, today)}.")
        elif not plan.target_fixed:
            lead.append(f"Ich rechne mal mit etwa {_day(plan.target_on, today)}.")
        elif _IS_A_FEAST.search(thinking._fold(plan.title)) is not None:
            lead.append("Schön!")
        lead.append(_until(plan.target_on, today))
        if plan.end_on is not None:
            lead.append(f"Es geht bis zum {_long_day(plan.end_on, today)}.")
        if why and len(why) <= MOST_WHY:
            lead.append(_spoken(why, plan))
    if adds:
        rest = f"Dazu habe ich noch {_steps_word(look.count)} im Kopf, los geht es mit:"
        lead.append("Dazu käme noch:" if look.is_all else rest)
    else:
        rest = f"Ich habe {_steps_word(look.count)} im Kopf, los geht es mit:"
        lead.append("Das schlage ich vor:" if look.is_all else rest)
    asked = [_spoken(question, plan) for question in look.questions]
    steps = structure.Part("", _bullets(look.steps, plan, today))
    parts = [" ".join(lead), steps, *_days_text(look.days), " ".join([*asked, BOTH_READ])]
    return structure.message("", parts, _closing(look.is_all))


def all_questions(conn: sqlite3.Connection, member_id: int, entry: memory.Entry, now: int) -> str:
    """ "frag mich alles": every open question of the plan at once, so that none of them comes later by itself."""
    today = _today(now)
    questions = portions.open_now(conn, member_id, entry, today)
    if not questions:
        return "Dazu habe ich gerade keine Fragen."
    for question in questions.values():
        keep.note_asked(conn, member_id, entry.id, question, today)
    _shown_now(member_id, entry.id, questions, now, runs=True)
    lines = [f"{letter}) {quote(question)}" for letter, question in questions.items()]
    how = _closing(is_all=False) if is_short(member_id, entry.id) else f"Einplanen: {_cmd('ja', entry.id)}"
    return structure.message(
        "Das wüsste ich gern", [structure.Part("", lines, "")], how if entry.status == "proposed" else ""
    )


def _asks(
    conn: sqlite3.Connection, member_id: int, entry: memory.Entry, now: int, before: Collection[str] | None = None
) -> str | None:
    """The next question about the plan moss speaks of right now. One whose time has not come is only mentioned: moss
    asks it once more then, and nobody has to answer."""
    today, talk, plan = _today(now), _state(member_id), entry.content
    one = portions.next_question(conn, member_id, today, talk=entry, without=talk.mentioned, before=before)
    if one is None or not isinstance(plan, Plan):
        return None
    talk.mentioned.add(one.question)
    text = _days_text([one.question])[0] if one.question.startswith(NOT_PLANNED) else _spoken(one.question, plan)
    if entry.status == "active":  # the answer is for this one, with or without a letter
        _shown_now(member_id, entry.id, {one.letter: one.question}, now, runs=True)
    if one.on > today + timedelta(days=3):
        return f"{text} Sonst frage ich {_around(one.on)} noch einmal."
    keep.note_asked(conn, member_id, entry.id, one.question, today)
    return text


def _what_changed(conn: sqlite3.Connection, member_id: int, before: Plan, entry: memory.Entry, now: int) -> str | None:
    """After answers: only what is different in the proposal now, and one new question. None: it has to be shown in
    full."""
    plan, today = entry.content, _today(now)
    assert isinstance(plan, Plan)  # noqa: S101 - `thinking` has just stored it
    old = {step.text: step for step in before.steps}
    new = [step for step in plan.steps if step.text not in old]
    look = portions.first_look(conn, member_id, entry, new)
    if look is None:
        return None
    moved = [step for step in plan.steps if step.text in old and old[step.text].due_on != step.due_on]
    gone = [step.text for step in before.steps if step.text not in {step.text for step in plan.steps}]
    more = len(gone) - portions.MOST_STEPS
    rest = [f"und {_steps_word(more)} mehr"] if more > 0 else []
    changed = [
        structure.Part("Neu dazu", _bullets(look.steps, plan, today)),
        structure.Part("Verschoben", _bullets(moved[: portions.MOST_STEPS], plan, today)),
        structure.Part("Fällt weg", [*map(quote, gone[: portions.MOST_STEPS]), *rest]),
    ]
    lines: list[structure.Part | str] = [part for part in changed if part.lines]
    is_all = len(new) == len(look.steps) and len(moved) <= portions.MOST_STEPS and len(gone) <= portions.MOST_STEPS
    if not lines:
        lines.append(FRIENDLY)
    elif not is_all:
        lines.append(f"Jetzt sind es {_steps_word(len(plan.steps))}.")
    _seen(conn, member_id, entry, [*look.steps, *moved], now)
    lines += _days_text(look.days)
    if not look.days and (question := _asks(conn, member_id, entry, now, before.questions)) is not None:
        lines.append(question)
    return structure.message("", lines, _closing(is_all=False))


def _seen(conn: sqlite3.Connection, member_id: int, entry: memory.Entry, steps: Iterable[Step], now: int) -> None:
    """This parent has read these steps of a proposal, and how many there are: so a "passt" counts for all of it."""
    talk = _state(member_id)
    memory.set_marker(conn, f"shown-{member_id}-{entry.id}", _today(now).isoformat())
    texts = frozenset(step.text for step in steps)
    talk.short = (entry.id, texts | talk.short[1] if talk.short is not None else texts)
    _talk_about(member_id, now)
    questions = lettered(entry.content) if isinstance(entry.content, Plan) else {}
    _shown_now(member_id, entry.id, questions, now, runs=bool(questions))


def is_short(member_id: int, number: int) -> bool:
    """Has moss named the ways to go on with this plan as "passt" and "alles"? Then a yes needs no number."""
    short = _state(member_id).short
    return short is not None and _current(short[0]) == number


def _after_yes(
    conn: sqlite3.Connection,
    member_id: int,
    entry: memory.Entry,
    now: int,
    before: Collection[str] | None = None,
) -> str | None:
    """What moss says once a plan runs: what it assumes, and one question at most, about the plan or who begins.
    `before`: there were answers beside the yes, and these are the questions from before them."""
    has_answered = before is not None
    today, lines = _today(now), []
    # after an answer Claude has had the last word, and a guess beside it would sound as if moss had not listened
    if not has_answered and (guess := told_assumptions(conn, member_id, now, talk=entry)) is not None:
        lines.append(guess)
    ready = portions.next_question(conn, member_id, today, talk=entry, without=_state(member_id).mentioned)
    if ready is not None and (has_answered or ready.on <= today):
        lines.append(_asks(conn, member_id, entry, now, before) or "")
    elif isinstance(entry.content, Plan) and (who := _who_does_it(conn, member_id, entry, entry.content, now)):
        lines.append(who)
    return below(*lines) or None


def told_assumptions(conn: sqlite3.Connection, member_id: int, now: int, *, talk: memory.Entry) -> str | None:
    """ "Ich plane erst mal so: zu Hause." Said once, and what the parent writes to it is an answer to the question."""
    today = _today(now)
    found = portions.assumed(conn, member_id, today, talk=talk)
    if not found:
        return None
    for one in found:
        keep.note_told(conn, member_id, talk.id, one.question, today)
    _shown_now(member_id, talk.id, {one.letter: one.question for one in found}, now, runs=True)
    return f"Ich plane erst mal so: {_assumptions(found)} {IF_WRONG}"


IF_WRONG: Final = "Passt was nicht, sag Bescheid."


def _assumptions(found: Sequence[portions.Next]) -> str:
    """Not with commas between them, for a guess can have its own. The last one can end with a day, "bis zum 29.3."."""
    said = [(one.assumption or "", one.entry.content) for one in found]
    text = "; ".join(_spoken(guess, plan) for guess, plan in said if isinstance(plan, Plan))
    return text if text.endswith(".") else f"{text}."


def morning_text(found: portions.Morning) -> str:
    """One plan, so it is named once."""
    one = found.question
    plan = (one or found.guesses[0]).entry.content
    if not isinstance(plan, Plan):
        return ""
    named, lines = quote(plan.title), []
    if found.guesses:
        lines.append(f"Bei {named} plane ich erst mal so: {_assumptions(found.guesses)} {IF_WRONG}")
    if one is not None and one.question.startswith(NOT_PLANNED):
        lines.append(f"Zu {named}: {_days_text([one.question])[0]}")
    elif one is not None:
        lines.append(f"{'Dann noch' if lines else f'Zu {named}'}: {_spoken(one.question, plan)}")
    return "\n".join(lines)


def morning_said(conn: sqlite3.Connection, member_id: int, found: portions.Morning, now: int) -> None:
    """It has reached this parent: none of it comes again, and what they write next can be the answer."""
    today, asked = _today(now), [*found.guesses, *((found.question,) if found.question is not None else ())]
    for one in found.guesses:
        keep.note_told(conn, member_id, one.entry.id, one.question, today)
    if found.question is not None:
        keep.note_asked(conn, member_id, found.question.entry.id, found.question.question, today)
        portions.has_asked(conn, member_id, today)
    _shown_now(member_id, asked[0].entry.id, {one.letter: one.question for one in asked}, now, runs=True)


def _is_guessed(conn: sqlite3.Connection, number: int) -> bool:
    """Has moss itself made this proposal private, and nobody has asked for it since ("0")?"""
    return memory.marker(conn, f"guessed-{number}") in ("1", memory.BY_YES, memory.STAYS)


def _is_unjudged(conn: sqlite3.Connection, number: int) -> bool:
    """Is it private only until Claude has judged whether it is a present?"""
    return memory.marker(conn, f"guessed-{number}") == memory.WAITS


def _guessed(conn: sqlite3.Connection, member_id: int, found: memory.Entry) -> list[str]:
    """Why a proposal is private that nobody has asked to be, and the way out."""
    unjudged = _is_unjudged(conn, found.id)
    if not found.private or not (unjudged or _is_guessed(conn, found.id)):
        return []
    if _goes_to_both(conn, member_id, found):
        return ["Noch siehst nur du das, nach deinem Ja ihr beide."]
    why = "Nur für dich, " + ("bis ich nachgedacht habe." if unjudged else "weil es nach einem Geschenk klingt.")
    if memory.marker(conn, f"guessed-{found.id}") in (memory.BY_YES, memory.STAYS):
        why = "Nur für dich, auch nach deinem Ja."
    if thinking.is_ill(conn, member_id, found):
        return [why]
    return [f"{why} Soll der andere Elternteil es auch lesen, schreib: {_cmd('gemeinsam', found.id)}"]


# ---- what a message can be ---------------------------------------------------------------------------------------

TALK_SECONDS: Final = 600  # so long an "ok" or "ja" can belong to what moss has said
ANSWER_SECONDS: Final = 24 * 3600  # so long an answer to the questions of a proposal needs no letter and no number
MAX_ANSWER: Final = 200  # characters of an answer without a letter
MAX_HITS: Final = 5
MOST_ANSWERS: Final = 10  # stored ones that `zeig` names, the newest

CommandWord = Literal[
    "plane",
    "plane das",
    "zeig",
    "antwort",
    "fertig",
    "zurück",
    "denk",
    "erledigt",
    "verschiebe",
    "streiche",
    "wer",
    "dazu",
    "vorbereiten",
    "notiz",
    "folgetermin",
    "gemeinsam",
    "ja",  # these two are only written here: `confirm` reads them
    "nein",
]


@dataclass(frozen=True, repr=False)
class Command:
    """`text` is the plan, the answer, the note, or the words for the day (for `read_day`). `who` is `ich`, `beide`,
    `offen`, `der andere` or the first name of a parent in the form of `key`."""

    word: CommandWord
    numbers: tuple[int, ...] = ()
    text: str = ""
    who: str = ""


@dataclass(frozen=True, repr=False)
class AskBack:
    """Nothing may happen. `unsure`: `offers` are the commands it may have meant, ready to type (maybe none). Else this
    is missing for the command `word`."""

    missing: Literal["number", "text", "day", "unsure"]
    word: CommandWord | None = None
    numbers: tuple[int, ...] = ()
    offers: tuple[str, ...] = ()


@dataclass(frozen=True)
class Bare:
    """A yes or no without a number. It never decides anything."""

    yes: bool


@dataclass(frozen=True, repr=False)
class Part:
    """One answer; `letter` is the one of its question, `step` the number of the step it is about."""

    letter: str | None
    text: str
    step: int | None = None


@dataclass(frozen=True, repr=False)
class Named:
    """A step with its number and the title of its plan."""

    number: int | None
    text: str
    title: str


@dataclass(frozen=True, repr=False)
class Matches:
    """The open steps that words may mean, at most `MAX_HITS`. `more`: there were others."""

    steps: tuple[Named, ...]
    more: bool = False


@dataclass(frozen=True, repr=False)
class Talk:
    """The proposal moss has shown last. `since`: when it was shown or last answered; None: no more free answers."""

    letters: tuple[str, ...]
    since: int | None


Reading = Command | AskBack | Bare | Matches | tuple[Part, ...]


# ---- words -------------------------------------------------------------------------------------------------------


def key(word: str) -> str:
    """The form in which words are compared: "Zurück!" is "zurueck"."""
    low = unicodedata.normalize("NFKC", word).casefold().strip(" .,;:!?()\"'")
    return low.replace("ä", "ae").replace("ö", "oe").replace("ü", "ue")


def _set(words: str) -> frozenset[str]:
    return frozenset(words.split())


_OPEN: Final[dict[str, CommandWord]] = {
    "plane": "plane",
    "zeig": "zeig",
    "zeige": "zeig",
    "antwort": "antwort",
    "fertig": "fertig",
    "zurueck": "zurück",
    "denk": "denk",
    "denke": "denk",
    "erledigt": "erledigt",
    "verschiebe": "verschiebe",
    "verschieb": "verschiebe",
    "schiebe": "verschiebe",
    "schieb": "verschiebe",
    "streiche": "streiche",
    "streich": "streiche",
    "dazu": "dazu",
    "vorbereiten": "vorbereiten",
    "notiz": "notiz",
    "folgetermin": "folgetermin",
    "gemeinsam": "gemeinsam",
}
# The first words of the commands, in the form of `key`: the one list, also for part V9. The commands that say who does
# a step ("ich 31 32", "Jonas 34") and the answers with a letter ("b: 8") begin with no fixed word and are not in it.
OPENINGS: Final = frozenset(_OPEN) | {"plan"}

_UNSEEN: Final = dict.fromkeys((0x200B, 0x200C, 0x200E, 0x200F, *range(0x202A, 0x202F), 0x2060, 0xFEFF))
_WORD: Final = re.compile(r"\w+")
_HELLO: Final = re.compile(r"(?:(?:bitte|hallo|hey|hi|moss)\b[\s,.!:]*)+", re.IGNORECASE)
_COPIED: Final = " \t\n\r\u00a0\"'„“”‚‘»«(-–•*"  # stands in front of a command that was copied from a message
_FIRST: Final = re.compile(r"([^\W\d_]+)(?!-)(.*)", re.DOTALL)
# They change no command: they may stand between its parts, everywhere. Not "gleich", "dann", "noch", "schon": they say
# when, and "erledigt 37 gleich" is not done.
_PARTICLES: Final = _set("mal doch bitte danke jetzt nun auch nochmal gern gerne einfach halt eben lieber")
_FILL: Final = rf"(?:(?:{'|'.join(sorted(_PARTICLES))})\b[\s,]*)"
_BEFORE_NUMBER: Final = rf"(?:{_FILL}|(?:den|die|das|schritte?|vorschlag|vorhaben|nummer)\s+|nr\b\.?\s*)*#?\s?"
# The number of a step is a whole number: not "38,5", "2,50", "37.5", "3/4", "14:30", "37-39".
_NUMBER: Final = r"(\d+)(?!\w|[.,:;/+&-]\d)"
_ONE: Final = re.compile(_BEFORE_NUMBER + _NUMBER, re.IGNORECASE)
_NEXT: Final = re.compile(r"(?:,\s+|\s+(?:und|u\.?)\s+|\s+)#?" + _NUMBER, re.IGNORECASE)
_ANY_NUMBER: Final = re.compile(_BEFORE_NUMBER + r"\d", re.IGNORECASE)
_WITH_COLON: Final = re.compile(_BEFORE_NUMBER + r"(\d+)\s*:(?!\d\d(?!\d))(.*)", re.IGNORECASE | re.DOTALL)
_TOWARDS: Final = re.compile(r"\A(?:zu|zum|auf|an|für|fuer)\s+", re.IGNORECASE)
_OR_ANOTHER: Final = re.compile(r"\s+(?:und|oder|u\.?)\s+#?\d", re.IGNORECASE)
_JOINED: Final = re.compile(r"\d(?:\s?[.:/-]\s?|,)\d")

_YES_SIGNS: Final = "👍✅✔"
_NO_SIGNS: Final = "👎❌🚫"
_POLITE: Final = _set("bitte danke")
_JOIN: Final = _set("und oder u bis")
_DENIAL: Final = _set("nicht nichts nix nie kein keine keinen keinem keiner")
# Words without content: with nothing else behind it, `plane` means the message before.
_NO_CONTENT: Final = _PARTICLES | _set(
    """der die das den dem des ein eine einen einem einer eines es er sie ihn ihm ihr ihnen ich du wir mich mir dich
    dir uns euch dies diese dieses diesen alles alle fuer nur so ja ok dann noch schon gleich erst also da hier mehr"""
)
_MONTHS: Final = frozenset(map(key, parse._MONTH_NUMBER))
_OFFSETS: Final = frozenset(map(key, parse._DAY_OFFSET))
_ENDS_A_DAY: Final = _MONTHS | frozenset(map(key, parse._WEEKDAYS)) | _OFFSETS
# Behind a number they say what is counted: "ich 31 Minuten", "erledigt 3 Sachen"
_COUNTED: Final = _MONTHS | _set(
    """uhr h minute minuten min stunde stunden std tag tage tagen woche wochen monat monate monaten jahr jahre jahren
    euro eur cent prozent mal x kilo kg g gramm liter l ml km m cm meter grad kind kinder personen leute erwachsene
    gaeste stueck sachen dinge packungen dosen flaschen seiten punkte von"""
)
_SHOW_FILL: Final = _PARTICLES | _set("mir uns alle alles noch den die das vorschlag vorhaben plaene nr nummer an")
_THINK_FILL: Final = _PARTICLES | _set("noch ueber nach neu vorschlag vorhaben den das nr nummer")
_PRIVATE: Final = _set("privat geheim")
_BESIDE_A_DAY: Final = _set("am um uhr bis zum")

_WHO: Final[dict[tuple[str, ...], str]] = {
    ("ich",): "ich",
    ("beide",): "beide",
    ("wir", "beide"): "beide",
    ("offen",): "offen",
    ("der", "andere"): "der andere",
    ("die", "andere"): "der andere",
}
_SAY_DONE: Final = _set("erledigt gemacht fertig geschafft abgehakt")
_SAY_DROP: Final = _set("streichen streich streiche")
_SAY_YES: Final = _set("ja jaa jo jep jup jawohl ok okay oki passt klar einverstanden einplanen")
_SAY_NO: Final = _set("nein ne nee noe nope")
_SAY_DO: Final = _set("mache mach macht machen nehme nehm nimmt nehmen uebernehme uebernimmt uebernehmen")
_AROUND: Final = _set(
    """ist sind hab habe haben ich wir schon jetzt bitte danke zu fuer zum und gern gerne schritt schritte nummer nr
    vorschlag vorhaben die den das"""
)
_PRAISE: Final = _set("gut super top perfekt prima genau stimmt richtig joa okidoki k")
_AROUND_BARE: Final = _set("bitte danke so gern gerne alles sehr dann lieber moss geht idee mach plan ein das")
_TIMES: Final = _set("ich wir bin sind so jetzt dann also nun endlich bitte danke") | _SAY_YES
_THAT_IS_ALL: Final = (
    "das wars",
    "das war s",
    "das war es",
    "das war alles",
    "das ist alles",
    "mehr nicht",
    "nichts mehr",
)
# On their own they answer nothing.
_NOTHING: Final = _set(
    """danke dank dankeschoen vielen schoenen herzlichen hallo hi hey moin moss moment mal warte gleich sofort nachher
    hm hmm aeh aehm sorry ups haha lol bitte bis spaeter bald"""
)
_GREETINGS: Final = ("guten morgen", "guten tag", "guten abend", "gute nacht")
_ASKS: Final = re.compile(  # in the form of `key`, a question without its mark
    r"(?:und )?(?:"
    r"(?:wann|wer|wen|wem|wieso|warum|weshalb|wohin|woher|welche[rsn]?|wieviele?)\b|wie (?:viele?|lange|oft|spaet)\b"
    r"|(?:was|wo|wie) (?:ist|sind|war|waren|hat|haben|kommt|kostet|macht|machen|soll|sollen|muss|muessen|geht|heisst"
    r"|steht|stehen|stand|standen|liegt|liegen|lag|lagen|habe|hatte|hatten)\b"
    r"|(?:(?:was|wo|wie) )?\w+st du\b|wie gehts\b)"
)
# also every message that `parse` reads as a reminder: they all begin so
_REMINDS: Final = re.compile(
    r"(?:bitte )?erinner(?:e|t|ung)?\b|.*\berinnere? (?:mich|uns|sie|ihn)\b|.*\b(?:mich|uns) erinnern\b"
)


def _one_form(text: str) -> str:
    """Composed umlauts, the plain apostrophe, and none of the signs that a phone copies along unseen."""
    return unicodedata.normalize("NFC", text).replace("\u2019", "'").translate(_UNSEEN).strip()


def _words(text: str) -> list[str]:
    return [key(w) for w in _WORD.findall(text)]


def _is_question(text: str) -> bool:
    return "?" in unicodedata.normalize("NFKC", text)


def typed(command: Command) -> str:
    """The command as moss writes it, so that a parent can copy it. Every command in a message is built here."""
    numbers = " ".join(map(str, command.numbers))
    head = f"{command.who if command.word == 'wer' else command.word} {numbers}".strip()
    if not command.text:
        return head
    if command.word == "verschiebe":
        return f"{head} auf {command.text}"
    return f"{head}{':' if numbers else ''} {command.text}"


def _cmd(word: CommandWord, *numbers: int, text: str = "", who: str = "") -> str:
    return typed(Command(word, numbers, text, who))


# ---- fixed commands ----------------------------------------------------------------------------------------------


def command(text: str, parents: Iterable[str]) -> Command | AskBack | None:
    """The fixed command in this message, or the question what was meant. None: it is no command.

    Decided by the text alone, whatever is going on. `parents` are the first names of the two parents: "Jonas 34" is a
    command, "Gleis 7" is none.
    """
    got = _command(text, parents)
    # more than a few offers are no help, and a part of them would look like all
    return AskBack("unsure") if isinstance(got, AskBack) and len(got.offers) > MAX_HITS else got


def _start(text: str) -> str:
    """The message from its first word on that is no greeting."""
    text = _one_form(text).lstrip(_COPIED)
    greeting = _HELLO.match(text)
    return text[greeting.end() :] or text if greeting is not None else text


def _command(text: str, parents: Iterable[str]) -> Command | AskBack | None:
    text = _start(text)
    names = (tuple(_words(_one_form(name))) for name in parents)
    # a parent with a first name like "Notiz": the command keeps its meaning
    who = {**{name: " ".join(name) for name in names if name and name[0] not in OPENINGS}, **_WHO}
    first = _FIRST.match(text)
    if first is not None and key(first[1]) in _OPEN:
        got = _opened(_OPEN[key(first[1])], first[2], who)
        return _doubt(got) if first[2][:1].isdecimal() else got  # "erledigt37"
    if first is not None and key(first[1]) == "plan" and _words(first[2]):
        got = _plane(first[2].strip(" :,"))
        if _ends_with_a_day(first[2]) or (isinstance(got, Command) and got.word == "plane das"):
            return _doubt(got)
    return _said_who(text, who) or _slip(first, who) or _scrambled(text, who)


def _doubt(got: Command | AskBack | None) -> AskBack | None:
    return AskBack("unsure", offers=(typed(got),)) if isinstance(got, Command) else got


def _opened(word: CommandWord, raw: str, who: dict[tuple[str, ...], str]) -> Command | AskBack | None:
    rest = raw.lstrip(_COPIED + ",.!:")
    if word == "plane":
        return _plane(rest)
    if word in ("fertig", "zurück"):
        return _alone(word, rest)
    if word in ("zeig", "denk"):
        fill = _SHOW_FILL if word == "zeig" else _THINK_FILL
        rest = " ".join(w for w in rest.split() if key(w) not in fill and (_words(w) or _is_question(w)))
        rest = rest.rstrip("? ") if word == "zeig" else rest  # it only shows: a question mark changes nothing
        if not rest:
            return Command("zeig") if word == "zeig" else AskBack("number", "denk")
    if word == "verschiebe":
        return _move(rest)
    if word == "folgetermin":  # always for this part
        m = _WITH_COLON.fullmatch(rest) or re.fullmatch(r"(\d+)()[.!]?", rest) or re.fullmatch(r"(\d+) (\d+\..*)", rest)
        if m is not None:
            valid = _valid([m[1]])
            return _numbered_text(word, m[1], m[2].strip()) if m[2] or valid is None else AskBack("day", word, valid)
        return Command(word, text=rest) if _words(rest) else AskBack("day", word)
    if word in ("antwort", "dazu", "vorbereiten", "notiz"):
        return _with_text(word, rest, raw.lstrip().startswith(":"))
    if word == "streiche" and not _words(rest):
        return AskBack("number", word)
    return _numbered(word, "", rest, who)  # "erledigt" alone is none, it is for the reminder


def _plane(rest: str) -> Command | AskBack | None:
    words = _words(rest)
    if _is_question(_WORD.split(rest)[-1]) or words[:1] in (["ich"], ["wir"]):  # "plane ich später"
        return None
    if not words:
        return AskBack("text", "plane")
    private = bool({*words} & _PRIVATE) or {"nur", "mich"} <= {*words}
    before = Command("plane das", text="privat" if private else "")
    refusal = {*words} & (_DENIAL | {"spaeter"})
    content = {*words} - _NO_CONTENT - _PRIVATE - refusal
    no_wish = all(w.isdecimal() or w in _ENDS_A_DAY or w in _BESIDE_A_DAY for w in content)  # nothing, or only a day
    if no_wish and refusal:
        return None  # "plane erst mal nichts mehr"; but "plane Sommerfest, keine Nüsse" is a wish
    if content and no_wish and not {*words} & {"das", "dies", "es", "dieses", "alles"}:
        return AskBack("text", "plane")  # "plane am 3.4."
    if not content:
        return before
    # "plane das morgen"; and "das was ...", "das von ..." may be the message before
    if no_wish or (words[0] == "das" and words[1] in ("was", "von", "hier")):
        return _doubt(before)
    return Command("plane", text=rest)


def _alone(word: CommandWord, rest: str) -> Command | AskBack | None:
    """`fertig` sends something to Claude, so it counts only alone."""
    if {*_words(rest)} <= _POLITE and not _is_question(rest):
        return Command(word)
    numbers, tail = _list_of_numbers(rest)
    if word == "fertig" and numbers and _tail(tail) == "clean":
        return AskBack("unsure", offers=("fertig", *_offers("erledigt", "", numbers)))
    return None


def _valid(numbers: Sequence[str]) -> tuple[int, ...] | None:
    """As `confirm` reads them: 1 to 9 ASCII digits without a leading zero. Each number once."""
    if any(re.fullmatch(r"[1-9][0-9]{0,8}", n) is None for n in numbers):
        return None
    return tuple(dict.fromkeys(map(int, numbers)))


def _list_of_numbers(rest: str) -> tuple[list[str], str]:
    """The numbers at the start, as they are written, and what stands behind them."""
    m = _ONE.match(rest)
    if m is None:
        return [], rest
    numbers, end = [m[1]], m.end()
    while (m := _NEXT.match(rest, end)) is not None:
        numbers.append(m[1])
        end = m.end()
    return numbers, rest[end:]


def _tail(tail: str) -> Literal["clean", "counted", "joined", "text"]:
    """What stands behind the numbers. `counted`: the number was no number of moss. `joined`: it goes on with more."""
    words = _words(tail)
    if any(sign in tail for sign in _NO_SIGNS):
        return "joined"
    if (words and words[0] in _COUNTED) or "uhr" in words or tail.lstrip()[:1] in ("€", "%", "°"):
        return "counted"  # also "3 mal", before the particles are left out
    words = [w for w in words if w not in _PARTICLES]
    if _is_question(tail) or (words and (words[0] in _JOIN | _DENIAL or words[0].isdecimal())):
        return "joined"
    return "text" if words else "clean"


def _offers(word: CommandWord, who: str, numbers: Sequence[str]) -> tuple[str, ...]:
    """The command for these numbers: one for all where several are allowed, else one for each."""
    kept = tuple(dict.fromkeys(int(n) for n in numbers if len(n) <= 9 and int(n) > 0))
    if kept and word in ("erledigt", "wer"):
        return (typed(Command(word, kept, who=who)),)
    return tuple(typed(Command(word, (n,), who=who)) for n in kept)


def _numbered(
    word: CommandWord, who: str, rest: str, everybody: dict[tuple[str, ...], str]
) -> Command | AskBack | None:
    """A command that is only its word and numbers."""
    everyday = word in ("wer", "gemeinsam")  # words of any sentence: only what is surely meant for moss
    numbers, tail = _list_of_numbers(rest)
    if not numbers:
        return AskBack("unsure") if _ANY_NUMBER.match(rest) and not everyday else None  # "37-39", "14.3."
    kind = _tail(tail)
    another = _is_another(tail, everybody)
    split = _JOINED.search(tail) is not None  # "ich 31 38,5"
    if kind == "counted" or (everyday and (split or (kind == "text" and not another))):
        return None
    valid = _valid(numbers)
    sure = kind == "clean" and (not everyday or {*_words(tail)} <= _POLITE)  # "beide 5 jetzt" may be an age
    if sure and valid is not None and (len(valid) == 1 or word in ("erledigt", "wer")):
        return Command(word, valid, who=who)
    words = _words(tail)
    more = [w for w in words if w.isdecimal()]
    if (
        another
        or split
        or _DENIAL & {*words}
        or any(sign in tail for sign in _NO_SIGNS)
        or (more and not {*words} - {*more} <= {"oder", "und", "u"})
    ):
        return AskBack("unsure")
    if more:  # "37 oder 38"
        return AskBack("unsure", offers=tuple(o for n in (*numbers, *more) for o in _offers(word, who, [n])))
    return AskBack("unsure", offers=_offers(word, who, numbers))


def _is_another(tail: str, everybody: dict[tuple[str, ...], str]) -> bool:
    """Does another command begin behind the numbers?"""
    words = _words(tail)
    if not any(w.isdecimal() for w in words):
        return False
    return words[0] in _OPEN or any(tuple(words[: len(name)]) == name for name in everybody)


def _with_text(word: CommandWord, rest: str, colon_first: bool) -> Command | AskBack | None:
    """A command with a number and a text behind it. Only `notiz` may go without a number."""
    m = _WITH_COLON.fullmatch(rest)
    if m is not None:
        return _numbered_text(word, m[1], m[2].strip())
    m = _WITH_COLON.fullmatch(_TOWARDS.sub("", rest, count=1))
    if m is not None:  # "notiz für 14: ..."
        return _doubt(_numbered_text(word, m[1], m[2].strip()))
    m = _ONE.match(rest)
    if colon_first and word != "notiz":
        return AskBack("number", word)  # "antwort: 8 Kinder"
    if m is None:
        return AskBack("unsure") if _ANY_NUMBER.match(rest) else _without_number(word, rest)
    tail = rest[m.end() :]
    words, kind = _words(tail), _tail(tail)
    if word == "dazu" and kind == "counted":
        return None  # "dazu 3 Stück Kuchen"
    if words and ((words[0].isdecimal() and ":" in tail) or _OR_ANOTHER.match(tail)):
        return AskBack("unsure")  # "14, 15: ...", "14 und 15 ..."
    got = _numbered_text(word, m[1], tail.strip(" \t\n\r,.;-–"))
    sure = word in ("antwort", "vorbereiten") and kind != "counted" and not (words and words[0].isdecimal())
    return got if sure else _doubt(got)


def _numbered_text(word: CommandWord, number: str, text: str) -> Command | AskBack:
    valid = _valid([number])
    if valid is None:
        return AskBack("unsure")
    return Command(word, valid, text) if _words(text) else AskBack("text", word, valid)


def _without_number(word: CommandWord, rest: str) -> Command | AskBack | None:
    if word == "notiz":
        return Command(word, text=rest) if _words(rest) else AskBack("text", word)
    if word == "vorbereiten" or _MARK.match(rest) or not _words(rest):
        return AskBack("number", word)
    return None  # "Antwort kam gestern", "Dazu gibt es Saft"


_TO: Final = re.compile(rf"[\s,:]*(?:{_FILL}|(?:auf|zum|bis|den|dem|die)\b\s*)*", re.IGNORECASE)
_AND_ANOTHER: Final = re.compile(r"\s*(?:[,;+&]|(?:und|oder|u\.?)\s)\s*#?\d+(?![\d.])", re.IGNORECASE)


def _move(rest: str) -> Command | AskBack | None:
    """One step. Whether the words behind it are a day is for `read_day`."""
    if not _words(rest):
        return AskBack("number", "verschiebe")
    m = _ONE.match(rest)
    if m is None:
        return AskBack("unsure") if _ANY_NUMBER.match(rest) else None
    valid, tail = _valid([m[1]]), rest[m.end() :]
    if valid is None or _AND_ANOTHER.match(tail):
        return AskBack("unsure")
    said = _TO.sub("", tail, count=1).split()
    while said and key(said[-1]) in _PARTICLES:
        said.pop()
    day = " ".join(said)
    if day and {*_words(day)} <= _DENIAL:
        return AskBack("unsure")
    return Command("verschiebe", valid, day) if _words(day) else AskBack("day", "verschiebe", valid)


def _said_who(text: str, who: dict[tuple[str, ...], str]) -> Command | AskBack | None:
    """`ich 31 32`, `beide 33`, `Jonas 34`"""
    found = list(_WORD.finditer(text))
    for name in sorted(who, key=len, reverse=True):
        if tuple(key(m[0]) for m in found[: len(name)]) == name:
            return _numbered("wer", who[name], text[found[len(name) - 1].end() :].lstrip(" \t\n\r\u00a0,:"), who)
    return None


def _is_slip(a: str, b: str) -> bool:
    """One letter missing, too many or wrong, or two next to each other changed."""
    while a and b and a[0] == b[0]:
        a, b = a[1:], b[1:]
    while a and b and a[-1] == b[-1]:
        a, b = a[:-1], b[:-1]
    return max(len(a), len(b)) == 1 or (len(a) == 2 and a == b[::-1])


def _slip(first: re.Match[str] | None, who: dict[tuple[str, ...], str]) -> AskBack | None:
    """A typing mistake in the first word, only where the rest looks like the command."""
    if first is None:
        return None
    word, rest = key(first[1]), first[2]
    if {*_words(rest)} <= _POLITE and not _is_question(rest):
        for meant in ("fertig", "zurueck"):
            if _is_slip(word, meant):  # "zuruck" is one too: the e of "ue" is missing
                return AskBack("unsure", offers=(_OPEN[meant],))
    if _ANY_NUMBER.match(rest.lstrip(" \t:,")) is None:
        return None
    for meant in ("antwort", "erledigt", "verschiebe", "streiche", "vorbereiten", "notiz", "gemeinsam"):
        if _is_slip(word, meant):
            return _doubt(_opened(_OPEN[meant], rest, who))
    return None


_ON_A_DAY: Final = re.compile(
    _BEFORE_NUMBER + _NUMBER + rf"\s+(?:{_FILL}|(?:verschieben|verschiebe|schieben)\s+)*auf\s+(.+)",
    re.IGNORECASE,
)


def _scrambled(text: str, who: dict[tuple[str, ...], str]) -> AskBack | None:
    """The words of a command in another order, and nothing else: "37 erledigt", "ich mache 31", "ok 14"."""
    m = _ON_A_DAY.fullmatch(text)
    if m is not None and _ends_with_a_day(m[2]):
        return _doubt(_move(f"{m[1]} {m[2]}"))
    words = _words(re.sub(r"\A([^\W\d_]+)(?=\d)", r"\1 ", text))  # "ja14"
    numbers = [w for w in words if w.isdecimal()]
    if not numbers or _JOINED.search(text):
        return None
    said = [w for w in words if not w.isdecimal()]
    if not said and any(sign in text for sign in "✅✔"):
        return AskBack("unsure", offers=_offers("erledigt", "", numbers))
    if tuple(said) in _WHO:
        return AskBack("unsure", offers=_offers("wer", _WHO[tuple(said)], numbers))
    names = {name for name in who.values() if name not in _WHO.values() and f" {name} " in f" {' '.join(said)} "}
    rest = {*said} - _AROUND - _DENIAL - {w for name in names for w in name.split()}
    kinds = [k for k in (_SAY_DONE, _SAY_DROP, _SAY_YES, _SAY_NO, _SAY_DO) if rest & k]
    if rest - frozenset().union(*kinds):
        return None  # another word: an everyday sentence
    if kinds == [_SAY_DO] or (not kinds and names):
        doers = names | {name for w, name in (("ich", "ich"), ("wir", "beide")) if w in said}
        sure = len(doers) == 1 and not _DENIAL & {*said}
        return AskBack("unsure", offers=_offers("wer", *doers, numbers) if sure else ()) if doers else None
    if not kinds:
        return None
    if len(kinds) > 1 or names or _DENIAL & {*said}:
        return AskBack("unsure")
    if kinds[0] in (_SAY_DONE, _SAY_DROP):
        return AskBack("unsure", offers=_offers("erledigt" if kinds[0] is _SAY_DONE else "streiche", "", numbers))
    answer: CommandWord = "ja" if kinds[0] is _SAY_YES else "nein"
    return AskBack("unsure", offers=tuple(_cmd(answer, n) for n in _valid(numbers) or ()))


# ---- days --------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Day:
    """`clock`: a time of day was said too. A step cannot keep it."""

    day: date
    clock: bool = False


@dataclass(frozen=True)
class DayAsk:
    """No day, or two: `options` are today and the day in a week if the weekday is the one of today."""

    options: tuple[date, ...] = ()


_SHORT_DAYS: Final = tuple(day.lower() for day in _WEEKDAYS)
_DAY_AND_DATE: Final = re.compile(
    r"(?:am )?(" + "|".join((*parse._WEEKDAYS, *_SHORT_DAYS)) + r")\.? (?:den |dem )?(\d.*)", re.IGNORECASE
)
_DATE_AT_END: Final = re.compile(r"(?<!\d)\d{1,2}\. ?\d{1,2}(?:\.(?:\d{4})?)?\W*\Z")


_MONTH_WORD: Final = "|".join(sorted(map(re.escape, parse._MONTH_NUMBER), key=len, reverse=True))
_HOW_MANY: Final = {**parse._NUMBER_OF, "einer": 1, "vierzehn": 14}
_SPELLINGS: Final = (  # what `parse` does not read, in the form it does; every rule leaves its own result alone
    (re.compile(r"\bheut\b", re.IGNORECASE), "heute"),
    (re.compile(r"\b(20\d\d)-(\d\d)-(\d\d)\b"), r"\3.\2.\1"),
    (re.compile(r"\b(\d{1,2}) ?uhr (\d{2})(?=\s*(?:$|[,;\n]))", re.IGNORECASE), r"\1:\2 Uhr"),
    (re.compile(r"\b(\d{1,2}(?::\d{2})?)h\b", re.IGNORECASE), r"\1 Uhr"),
    (re.compile(rf"(?<=\d)(\.? ?(?:{_MONTH_WORD})\.?) (\d{{2}})(?=\s*(?:$|[:;,\n]))", re.IGNORECASE), r"\1 20\2"),
    (re.compile(r"\b(\d{1,2})\.(\d{2})(?= ?uhr\b)", re.IGNORECASE), r"\1:\2"),
    (re.compile(rf"\b(\d{{1,2}})\.? ?({_MONTH_WORD})\b(?!-)", re.IGNORECASE), r"\1. \2"),
    (re.compile(r"(?<![\d.:,])(\d{1,2}\.\d{1,2}\.)(\d{2})(?![\d.:,]\d|\d)"), r"\g<1>20\2"),
    (re.compile(r"\b(?:von |ab )?(\d{1,2}(?::\d{2})?)(?: ?uhr)? ?(?:-|–|bis) ?\d{1,2}(?::\d{2})? ?uhr\b",
                re.IGNORECASE), r"um \1 Uhr"),
    (re.compile(rf"\b({'|'.join(parse._WEEKDAYS)})({'|'.join(parse._PARTS)})\b", re.IGNORECASE), r"\1 \2"),
    (re.compile(r"\b(?:ab|gegen) (?=\d{1,2}(?::\d{2})? ?uhr\b)", re.IGNORECASE), "um "),
    (re.compile(r"\bum (\d{1,2})\.(\d{2})(?![\d.:])", re.IGNORECASE), r"um \1:\2"),
    (re.compile(rf"\b(\d{{1,2}}\.\d{{1,2}}\.(?:\d{{4}})?) \(?({'|'.join(parse._WEEKDAYS)})\b\)?",
                re.IGNORECASE), r"\2 \1"),
    (re.compile(rf"\b({'|'.join(parse._PARTS)}) (?:des|vom|am) (\d{{1,2}}\.(?:\d{{1,2}}\.(?:\d{{4}})?| \w+))",
                re.IGNORECASE), r"\2 \1"),
)  # fmt: skip
_IN_WEEKS: Final = re.compile(
    rf"\b(?:(heute|(?:über|ueber)?morgen) )?in (\d{{1,2}}|{'|'.join(_HOW_MANY)}) (wochen?|tagen)\b", re.IGNORECASE
)


def _spelled(text: str, today: date) -> str:
    """The days in this text as `parse` reads them: "14 märz", "24.8.27", "19.30 Uhr", "in 3 Wochen"."""

    def later(m: re.Match[str]) -> str:
        count = int(m[2]) if m[2].isdecimal() else _HOW_MANY[m[2].lower()]
        days = (count if key(m[3]) == "tagen" else 7 * count) + parse._DAY_OFFSET[(m[1] or "heute").lower()]
        return f"{today + timedelta(days=days):%d.%m.%Y}" if count else m[0]

    for form, instead in _SPELLINGS:
        text = form.sub(instead, text)
    return _IN_WEEKS.sub(later, text)


def _ends_with_a_day(text: str) -> bool:
    words = _words(text)
    return _DATE_AT_END.search(text) is not None or (bool(words) and words[-1] in _ENDS_A_DAY)


def read_day(words: str, now: int) -> Day | DayAsk:
    """The day that these words name. Only `parse.parse_when` reads it; whatever it does not know is asked for."""
    if len(words) > parse.MAX_WHEN:
        return DayAsk()
    here = datetime.fromtimestamp(now, TZ)
    today = here.date()
    pieces = _TO.sub("", _spelled(_one_form(words), today).replace(",", " "), count=1).strip(" .!").split()
    found: set[Day | DayAsk] = set()
    for cut in range(len(pieces) + 1):
        for named, clock in ((pieces[:cut], pieces[cut:]), (pieces[cut:], pieces[:cut])):
            day = _date(" ".join(named), today)
            if day is None or (clock and not _is_clock(clock, named, here)):
                continue
            weekday = named[-1].lower() in parse._WEEKDAYS
            twice = weekday and day.weekday() == today.weekday()  # "Freitag" on a Friday
            found.add(DayAsk((today, today + timedelta(days=7))) if twice else Day(day, bool(clock)))
    return found.pop() if len(found) == 1 else DayAsk()


def _date(text: str, today: date) -> date | None:
    """Counted from midnight, at noon: so the hour of the message and a time that is over change nothing."""
    m = _DAY_AND_DATE.fullmatch(text)
    if m is not None:  # both must be the same day
        day = _date(m[2], today)
        names = _SHORT_DAYS if len(m[1]) == 2 else parse._WEEKDAYS
        return day if day is not None and day.weekday() == names.index(m[1].lower()) else None
    midnight = datetime.combine(today, time(0), tzinfo=TZ)
    distance = parse._REL.fullmatch(text)
    if not text or (distance is not None and distance["day"] is None):
        return None
    at = parse.parse_when(text if distance is not None else f"{text} um 12:00", midnight)
    return None if isinstance(at, parse.Unclear) else at.date()


def _is_clock(words: list[str], named: list[str], here: datetime) -> bool:
    """A time of day beside the day: "15 Uhr", "um 8", "früh". A bare number is none."""
    parts = [w.lower() for w in words if w.lower() in parse._PARTS]
    rest = " ".join(w for w in words if w.lower() not in parse._PARTS)
    early = here.hour < parse._TOMORROW_FROM_HOUR and parse._DAY_OFFSET.get(named[-1].lower(), 0) > 0
    if len(parts) > 1 or (early and {*parts} & {*parse._MORNING}):
        return False  # "morgen früh" at two in the night may be today
    if not rest:
        return True
    m = parse._TIME_ONLY.fullmatch(rest)
    if m is None or not (parts or m["um"] or m["uhr"] or m["mi"] or m["half"]):
        return False
    return m["half"] is not None or (int(m["h"]) < 24 and int(m["mi"] or 0) < 60)


# ---- steps by words ----------------------------------------------------------------------------------------------


def _stem(word: str) -> str:
    for ending in ("en", "er", "es", "e", "n", "s"):
        if word.endswith(ending) and len(word) - len(ending) >= 4:
            return word[: -len(ending)]
    return word


# They say nothing about which step is meant.
_EMPTY_WORDS: Final = (
    frozenset(map(key, parse.DAY_WORDS))
    | _SAY_DONE
    | _SAY_DROP
    | _SAY_YES
    | _SAY_NO
    | _SAY_DO
    | _AROUND
    | _DENIAL
    | _set(
        """der dem des ein eine einen einem einer es er sie ihr du mich dich uns euch mir dir mein meine unser unsere
        euer eure sein seine ihre am im in an auf aus bei bis mit nach von vom vor zur um ueber unter ohne oder aber
        auch nur noch mal doch da dann wenn dass war waren wird werden wurde hat hast hatte bin bist kann koennen muss
        muessen soll sollen will wollen raus weg los schieb schiebe schieben verschiebe verschieb verschieben was wer wo
        wie alle alles man hier so sehr"""
    )
)
# What one does with a thing, and words of every family. They find a step only if the message has nothing else.
_COMMON: Final = frozenset(
    map(
        _stem,
        _set(
            """kaufen besorgen holen bringen mitbringen buchen bestellen packen backen abgeben abholen gehen geben
            ueberweisen bezahlen schreiben suchen kind kinder"""
        ),
    )
)


def _stems(text: str) -> list[str]:
    return [_stem(w) for w in _words(text) if w not in _EMPTY_WORDS and len(w) > 1 and not w.isdecimal()]


def _alike(a: str, b: str) -> bool:
    """The same word, or one is a part of the other ("Kuchen", "Geburtstagskuchen"). "U7" is not "U7a"."""
    short, long = sorted((a, b), key=len)
    return a == b or (len(short) >= 4 and (long.startswith(short) or long.endswith(short)))


def find_steps(words: str, entries: Iterable[memory.Entry]) -> Matches:
    """The open steps of these plans that the words may mean, those with more words in common first.

    It never decides: also a single hit is only named, with its command. The caller passes what the person may see.
    """
    wanted = list(dict.fromkeys(_stems(_one_form(words))))
    things = [w for w in wanted if w not in _COMMON]
    hits: list[tuple[int, Named]] = []
    for entry in entries:
        if not isinstance(entry.content, Plan):
            continue
        for step in entry.content.steps:
            own = [w for w in _stems(step.text) if not things or w not in _COMMON]
            common = sum(any(_alike(w, o) for w in things or wanted) for o in own)
            if step.status == "open" and common:
                hits.append((common, Named(step.id, step.text, entry.content.title)))
    hits.sort(key=lambda hit: -hit[0])
    return Matches(tuple(named for _, named in hits[:MAX_HITS]), len(hits) > MAX_HITS)


# ---- answers -----------------------------------------------------------------------------------------------------

_MARK: Final = re.compile(r"\(?([a-o])\s*[:)]", re.IGNORECASE)
_YES_OR_NO: Final = r"(?:ja|jep|ok|okay|passt|nein|ne|nee|nö)\b"
_NO_DAY_BEHIND: Final = rf"(?!\s*(?:\d|(?:{'|'.join(sorted(parse._MONTH_NUMBER))})\b))"
# As people type it in front of an answer: "a.", "A)", "B:", "G, fällt aus", "F muffins". Not "d. h." and "e-mail".
_LINE_LETTER: Final = re.compile(r"[\s•*-]*\(?([a-o])(?:\s*[:).,](?!\s?h\.)|(?=\s+(?!mails?\b)\w))", re.IGNORECASE)
# "5. Ja", "7 ja", "6) später". Not "5 Kinder" and "5. Februar".
_LINE_STEP: Final = re.compile(
    rf"[\s•*-]*\(?([1-9]\d{{0,8}})(?:\s*[:)](?!\d)|\s*\.{_NO_DAY_BEHIND}|(?=\s+{_YES_OR_NO}))", re.IGNORECASE
)
_NEXT_LETTER: Final = re.compile(r"(?<=[\s,;])\(?([a-oA-O])\s*(?:([:)])|(\.)(?=\s)(?!\s?[hH]\.))")
_NEXT_STEP_SAID: Final = re.compile(rf"(?<=[\s,;])\(?([1-9]\d{{0,8}})\s*[.:)]?(?=\s+{_YES_OR_NO})", re.IGNORECASE)
_NAMED_BY_LETTER: Final = re.compile(
    r"(?:\b(?:plan|gruppe|klasse|team|haus|block|halle|variante|teil|stufe|vitamin)|\bz\.)\s*\Z", re.IGNORECASE
)
_BETWEEN: Final = re.compile(r"(?:[\s,;/]|\bund\b)+\Z", re.IGNORECASE)
_ANY_QUESTIONS: Final = re.compile(  # "Noch Fragen offen?": the plan that comes next answers it
    r"(?:(?:hast|gibt|sind|ist|du|es|noch|sonst|weitere|irgendwelche|alle|alles) )*(?:rueck)?fragen?"
    r"(?: (?:noch|offen|dazu|geklaert|uebrig))*"
)


_MARKED: Final = re.compile(r"[\s•*-]*\(?(?:[a-o]|\d{1,9})\s*([:).,]?)\s*(\w*)", re.IGNORECASE)
_BEGINS_AN_ANSWER: Final = _set(
    """im in am an auf ab um bei beim bis zu zum zur ja jep nein ne nee ok okay wir ich er sie es der die das den dem
    ein eine einen einer kein keine keinen mit ohne nur alle alles nicht nichts noch vielleicht von fuer nach vor so
    erst lieber gern gerne"""
)
_TWO_LETTERS: Final = re.compile(r"[\s•*-]*\(?([a-o])\)?\s*(?:und|[/+&,])\s*\(?([a-o])\s*[:).]\s*(?=\S)", re.IGNORECASE)


def is_clear_mark(line: str) -> bool:
    """Is this mark at the start of a line surely one, also alone? Not "B. Weber hat angerufen", "C Jugend spielt" and
    "10. Geburtstag von Paul"."""
    found = _MARKED.match(line)
    if found is None:
        return False
    sign, word = found[1], found[2]
    if sign in (":", ")") or key(word) in _BEGINS_AN_ANSWER | thinking._KIN:
        return True
    return word[:1].isdecimal() or (bool(sign) and word[:1].islower())


_UNKNOWN_LETTER: Final = re.compile(r"[\s•*-]*\(?[a-z](?:\s*[:).,](?!\s?h\.)|(?=\s+(?!mails?\b)\w))\s*", re.IGNORECASE)


type _AtMark = tuple[int, int, str | None, int | None]


def _marks_in(line: str, letters: Sequence[str], steps: Collection[int]) -> list[_AtMark]:
    """The marks of one line: where each begins and ends, and the letter or the step it names. None at all unless the
    line begins with one."""

    def of(found: re.Match[str] | None) -> _AtMark | None:
        if found is None:
            return None
        if found[1].isdecimal():
            return (found.start(), found.end(), None, int(found[1])) if int(found[1]) in steps else None
        return (found.start(), found.end(), found[1].lower(), None) if found[1].lower() in letters else None

    first = of(_LINE_LETTER.match(line)) or of(_LINE_STEP.match(line))
    if first is None:
        return []
    marks, is_capital = [first], line[: first[1]].strip(" (•*-")[:1].isupper()
    behind = [*_NEXT_LETTER.finditer(line, first[1]), *_NEXT_STEP_SAID.finditer(line, first[1])]
    for found in sorted(behind, key=lambda one: one.start()):
        if (mark := of(found)) is None or mark[0] < marks[-1][1]:
            continue
        if mark[2] is not None and found[1].isupper() and not is_capital:
            # a phone writes a capital only at the start of a line or sentence: "a: Plan B: Zoo" is one answer
            last = marks[-1][2]
            goes_on = found[3] is not None and last is not None and ord(mark[2]) == ord(last) + 1
            if not goes_on or _NAMED_BY_LETTER.search(line[: mark[0]]):
                continue
        if found.re is _NEXT_LETTER and found[3] is not None and _NAMED_BY_LETTER.search(line[: mark[0]]):
            continue
        marks.append(mark)
    return marks


def split_answer(text: str, letters: Sequence[str], steps: Collection[int] = ()) -> tuple[Part, ...] | None:
    """`a: Halle b: 8` as two answers, and so "a. Halle", "B) 8", "G, fällt aus", "F muffins" and, for the `steps` of
    the plan, "5. Ja". A line without a mark goes on with the one right above it, or is an answer of its own. A letter
    without a question is part of the text, but in front of a line below another answer it begins one of its own. None:
    an answer is empty."""
    text = _one_form(text)
    parts: list[Part] = []
    goes_on = False
    for line in text.splitlines():
        both = _TWO_LETTERS.match(line)  # "a und b: im Garten"
        if both is not None and both[1].lower() in letters and both[2].lower() in letters:
            parts += [Part(letter.lower(), line[both.end() :].strip()) for letter in both.groups()]
            goes_on = False
            continue
        marks = _marks_in(line, letters, steps)
        if not marks:
            unknown = _UNKNOWN_LETTER.match(line) if goes_on else None
            if not line.strip():
                goes_on = False
            elif unknown is not None and line[unknown.end() :].strip():
                parts.append(Part(None, line[unknown.end() :].strip()))
            elif goes_on:
                parts[-1] = replace(parts[-1], text=f"{parts[-1].text}\n{line.strip()}".strip())
            else:
                parts.append(Part(None, line.strip()))
            continue
        goes_on = True
        ends = [*(mark[0] for mark in marks[1:]), len(line)]
        found = [Part(one[2], line[one[1] : end].strip(), one[3]) for one, end in zip(marks, ends, strict=True)]
        parts += [replace(part, text=_BETWEEN.sub("", part.text)) for part in found[:-1]] + found[-1:]
    if len(parts) > 1:
        parts = [part for part in parts if part.letter or part.step or not _says_nothing(part.text)] or parts[:1]
    return tuple(parts) if parts and all(part.text for part in parts) else None


def _says_nothing(line: str) -> bool:
    words = _words(line)
    return {*words} <= _NOTHING or _ANY_QUESTIONS.fullmatch(" ".join(words)) is not None


# "Alle ja", "alles ja", "ja zu allem", "passt alles": yes to the whole proposal, with or without answers behind it.
_ALL_YES: Final = re.compile(
    r"\W*(?:(?:ok|okay|super|prima|perfekt|gut|danke|ja|passt)\b[\s,.!]*)*"
    r"(?:all(?:e|es|en|em) (?:ja|passt|annehmen|einplanen)"
    r"|ja (?:zu )?(?:alle|alles|allen|allem)|passt (?:so )?alles(?: so)?"
    r"|(?:ja|ok|okay) (?:bitte )?(?:mach(?:en)? (?:es |das |wir )?so|so machen|(?:alles )?einplanen))(?: bitte| danke)?"
    r"(?:\s+und(?=\s+\(?[a-o]\s*[.:)]))?"
    r"(?=\s*(?:\Z|[,.;:!\n👍]|au(?:ß|ss)er\b|bis auf\b|\(?[a-o]\s*[.:)]))[\s,.;:!👍]*",
    re.IGNORECASE,
)
_OBJECTS: Final = re.compile(
    r"\b(?:ausser|bis auf|aber|nur|nicht|nichts|kein\w*|ohne|statt|sondern|nein|nee?|noe|weg|streich\w*|spaeter"
    r"|falls|wenn)\b"
)


def _bare(text: str) -> Bare | None:
    words = {*_words(text)}
    if not words:
        signs = [any(c in text for c in signs) for signs in (_YES_SIGNS, _NO_SIGNS)]
        return Bare(signs[0]) if signs[0] != signs[1] else None
    yes, no = words & (_SAY_YES | _PRAISE), words & _SAY_NO
    if words - yes - no - _AROUND_BARE - {"nicht"} or (yes and no) or _is_question(text):
        return None
    if no or "nicht" in words:
        return Bare(False)
    return Bare(True) if yes else None


def _is_running(talk: Talk | None, now: int) -> bool:
    return talk is not None and talk.since is not None and 0 <= now - talk.since <= TALK_SECONDS


def _takes_answers(talk: Talk | None, now: int) -> bool:
    """Can a message without a letter still answer the questions? Then moss may ask whether it does."""
    return talk is not None and talk.since is not None and 0 <= now - talk.since <= ANSWER_SECONDS


def _yes_or_no(text: str, is_asked: bool) -> Bare | None:
    """`ja` and `nein` always, `ok` and the like only after something this file has said."""
    said = confirm.read_answer(text)
    if said is not None and (said.is_plain or is_asked):
        return Bare(said.yes)
    return _bare(text) if is_asked else None


def _for_somebody_else(text: str, now: int, is_other: Callable[[str], bool]) -> bool:
    """A question, a reminder, a fixed word of another part, or nothing at all."""
    at = datetime.fromtimestamp(now, TZ)
    words = _words(text)
    small = " ".join(words)
    return (
        _is_question(text)
        or _ASKS.match(small) is not None
        or {*words} <= _NOTHING
        or small in _GREETINGS
        or _REMINDS.match(small) is not None
        or is_help(" ".join(w for w in words if w not in _POLITE))
        or state.command(text) is not None
        or parse.snooze(text, at) is not None
        or is_other(text)
    )


def reading(
    text: str,
    talk: Talk | None,
    *,
    now: int,
    parents: Iterable[str],
    active: Iterable[memory.Entry],
    is_other: Callable[[str], bool],
) -> Reading | None:
    """What the message is for this part; None: it goes on to the others.

    `talk` is None if moss knows no proposal that was shown (also after a restart). `active` are the plans this person
    may see. `is_other` knows the sentences of part V9; it has no default, so that nobody forgets it.
    """
    text = _one_form(text)
    fixed = command(text, parents)
    if fixed is not None:
        return fixed
    if _MARK.match(text):
        if talk is None:
            return AskBack("number", "antwort")
        parts = split_answer(text, talk.letters)
        if parts is None:
            return AskBack("text", "antwort")
        if parts[0].letter is not None:
            return parts
    bare = _yes_or_no(text, _is_running(talk, now))
    if bare is not None or not _is_running(talk, now):
        return bare
    if len(text) > MAX_ANSWER or len(text.splitlines()) != 1 or _for_somebody_else(text, now, is_other):
        return None
    words = _words(text)
    if "fertig" in words and {*words} <= _TIMES | _DENIAL | {"fertig", "noch"} and _DENIAL & {*words}:
        return None  # "noch nicht fertig"
    if " ".join(words) in _THAT_IS_ALL or ("fertig" in words and {*words} <= _TIMES | {"fertig"}):
        return AskBack("unsure", offers=("fertig",))
    hits = find_steps(text, [e for e in active if e.status == "active"])
    return hits if hits.steps else (Part(None, text),)


# ---- what moss remembers of the talk with one parent -------------------------------------------------------------

NOTE_SECONDS: Final = 3600  # so long a note needs no number after moss has asked for one
SOON: Final = timedelta(days=7)  # a step due later than this is not done without a question


@dataclass(frozen=True, repr=False)
class _Last:
    """What one answer of moss leaves for the very next message of this person, whatever that message is.

    `named`: the commands it named together with the text of their steps. `note_for`: the plan it asked a note for.
    `visit_for`: the one after which it asked for the next appointment. `free`: the steps it asked who does them.
    `belongs`: the plan and the message of "Gehört das zu 32?", or the plans of `BELONGS_TEXT` in their order.
    """

    at: int = 0
    named: frozenset[str] = frozenset()
    note_for: int | None = None
    visit_for: int | None = None
    free: tuple[int, ...] = ()
    belongs: tuple[tuple[int, ...], str] | None = None


@dataclass(frozen=True)
class _Asked:
    """What a yes or no without a number belongs to, instead of a reminder that waits: the proposal moss speaks about,
    the question who does its steps, or any other question or command this file has named (`other`)."""

    about: Literal["proposal", "who", "other"]
    since: int


@dataclass(frozen=True, repr=False)
class _Shown:
    """The plan that letters and free answers belong to. `questions` as they were shown. `since` as in `Talk`.
    `begun`: when moss has put them, however often it has spoken about them since."""

    number: int
    questions: Mapping[str, str]
    since: int | None
    begun: int


@dataclass(frozen=True, repr=False)
class _Waits:
    """An order as it was typed that has not gone to Claude yet: moss has asked about `words` of its title first.

    `plan`: the proposal the code has made of it meanwhile, None if it names no day. `since`: when it was typed.
    `names`: what the filter hid then.
    """

    text: str
    words: tuple[int, ...]
    plan: int | None
    since: int
    names: frozenset[object]


@dataclass(frozen=True)
class Visits:
    """moss has asked at this time whether the visits that ended since that day have a follow-up."""

    at: int
    since: date


@dataclass(frozen=True, repr=False)
class _MovedStep:
    proposal: int  # with the new day
    before: Step  # with its number in this proposal, but as it was
    at: int


@dataclass(frozen=True, repr=False)
class About:
    """What the last sentence of a parent was about, by kind and number, and the parts of it that moss asked to write
    once more. Only `chat_match` uses it."""

    at: int
    things: frozenset[tuple[str, int]]
    parts: frozenset[str]


@dataclass(frozen=True)
class _Notes:
    """moss has asked at this time whether it shall think this plan through with what is noted for it."""

    at: int
    plan: int


@dataclass(frozen=True, repr=False)
class Belongs:
    """`is_plan`: with a no it can still become a plan of its own. `plan` None: it belongs to none, and moss has asked
    whether to think along."""

    at: int
    plan: int | None
    text: str
    is_plan: bool = False


@dataclass(repr=False)
class _State:
    """Only in memory, gone after a restart. `before`: the answer before this message. `here`: the answer to it.
    `asked`: what moss has asked last. About a proposal or its steps it stays for `TALK_SECONDS`, anything else
    (`other`) only for the very next message. `was`: the same before this message, `kept`: what of it stays.
    `renumbered`: as in `_newer`, but not stored yet. `shown`: the plan of the talk. `text`: this message, `earlier`:
    the one that `plane das` means. What waits for `fertig` is not here but in the store (`memory.notes`).
    `unread`: the plan of the talk, if this message was written before its questions were out.
    `letter`: a long text of which nothing came yet. `plane das` means it until it is planned or another one comes.
    `waits`: the orders that wait for an answer about a word, whatever is written meanwhile.
    `visits`: the question after an appointment about health, until moss asks something else.
    `notes`: the same for the question in the evening about what waits for `fertig`.
    `moved`: the step of a proposal that was moved last, for `zurück`; a running plan has the table `undo` for it.
    `about`: for "mach ich morgen früh" right after it.
    `is_new`: moss has not looked yet whether a proposal was shown before a restart.
    `told`: the facts out of a longer message that moss has asked about below its plan.
    `belongs`: the message about which moss has just asked whether it belongs to this plan.
    `thinks_on`: this yes brought answers that are thought through at once, so nobody needs `fertig`.
    `offered`: the proposal that the last answer about one was about, and when that was, see `chat_talk.note_said`.
    `thought`: the proposal that came at once of answers, for `zurück`.
    `waits_since`: when moss has said last, below another reply, that an order still waits for the names.
    `no_present`: the plans of which this parent has said that a present there is for none of the parents.
    `is_lost`: moss has not understood the last message.
    `short`: the proposal of which moss has shown only a part, and the steps in it. `mentioned`: the questions that moss
    has put before their time. `taken`: the answer without a mark in this message, for `chat_talk.at_once`."""

    before: _Last = _Last()
    here: _Last = _Last()
    was: _Asked | None = None
    kept: _Asked | None = None
    asked: _Asked | None = None
    renumbered: dict[int, int] = field(default_factory=dict)
    shown: _Shown | None = None
    unread: _Shown | None = None
    text: str = ""
    earlier: str = ""
    letter: str = ""
    waits: list[_Waits] = field(default_factory=list)
    visits: Visits | None = None
    notes: _Notes | None = None
    moved: _MovedStep | None = None
    about: About | None = None
    no_present: set[int] = field(default_factory=set)
    is_new: bool = True
    is_lost: bool = False
    told: tuple[int, ...] = ()
    belongs: Belongs | None = None
    thinks_on: bool = False
    offered: tuple[int, int] = (0, 0)
    thought: int | None = None
    waits_since: int = -1
    short: tuple[int, frozenset[str]] | None = None
    mentioned: set[str] = field(default_factory=set)
    taken: _Taken | None = None


_states: dict[int, _State] = {}
_newer: dict[int, int] = {}  # the number of a changed proposal -> the one it has now, for both parents


def _state(member_id: int) -> _State:
    return _states.setdefault(member_id, _State())


def _talk_about(member_id: int, now: int, *, who: bool = False) -> None:
    _state(member_id).asked = _Asked("who" if who else "proposal", now)


def _asked(member_id: int, now: int) -> str | None:
    """What a bare `ok` in this message belongs to."""
    asked = _state(member_id).was
    return asked.about if asked is not None and 0 <= now - asked.since <= TALK_SECONDS else None


_IN_QUOTES: Final = re.compile("„[^“]*“")
_NAMES_A_COMMAND: Final = re.compile(
    r"[?…]|\b[Ss]chreib\b|(?<!\w)(?:"
    + "|".join(sorted({*_OPEN.values(), *_WHO.values(), "ja", "nein"}))
    + r") (?:\d|…)"
    r"|: (?:zeig|fertig|zurück|plane das)\b"
)


# How the questions of this file end that `confirm` keeps: the yes to them is counted there.
ASKS_FOR_A_YES: Final = (" Schon erledigt?", " streichen?")


def _said[T: (str, str | None)](member_id: int, now: int, reply: T) -> T:
    """The one place that decides whose `ok` the next one is; every text of this file for a parent goes through it. If
    it asks something or names a command, a bare `ok` or `ja` belongs to that and ticks off no reminder."""
    state, bare = _state(member_id), _IN_QUOTES.sub("", reply or "")
    # else moss has just spoken about a proposal or its steps; a question for yes or no is the one of `confirm`
    is_new = state.asked is not None and state.asked is not state.kept
    if not is_new and _NAMES_A_COMMAND.search(bare) and not bare.endswith(ASKS_FOR_A_YES):
        state.asked = _Asked("other", now)
    return reply


def _current(number: int) -> int:
    """The number that a changed proposal has now."""
    while number in _newer:
        number = _newer[number]
    return number


def talk_with(member_id: int) -> Talk | None:
    shown = _state(member_id).shown
    return None if shown is None or shown is _state(member_id).unread else Talk(tuple(shown.questions), shown.since)


def _shown_now(member_id: int, number: int, questions: Mapping[str, str], now: int, *, runs: bool) -> None:
    """These questions are the ones of the talk. If they were it already, they stay as old as they are."""
    old = _state(member_id).shown
    goes_on = old is not None and old.since is not None and (old.number, old.questions) == (number, questions)
    begun = old.begun if old is not None and goes_on else now
    _state(member_id).shown = _Shown(number, questions, now if runs else None, begun)
    _state(member_id).offered = (number, now)


def _end_free_answers(member_id: int) -> None:
    """A letter still finds its question, and what is noted stays."""
    state = _state(member_id)
    state.shown = None if state.shown is None else replace(state.shown, since=None)


def _answers(conn: sqlite3.Connection, member_id: int) -> dict[int, list[thinking.Reply]]:
    """What waits for `fertig`, for each plan, the one answered last at the end."""
    return {
        number: [note.text if note.question is None else (note.question, note.text) for note in noted]
        for number, noted in memory.notes(conn, member_id).items()
    }


def _drop_answers(conn: sqlite3.Connection, member_id: int, number: int) -> None:
    memory.drop_notes(conn, member_id, [note.id for note in memory.notes(conn, member_id).get(number, ())])


def heard(member_id: int, text: str, knew: Callable[[int], bool] | None = None) -> None:
    """`chat.py` calls this first for every message: whatever the answer before the last one left is gone.

    `knew`: could the writer know the text that moss has made at this time? What only a later text says means nothing
    for this message. None: everything was read, as in the terminal."""
    state = _state(member_id)
    if command(state.text, ()) not in (Command("plane das"), Command("plane das", text="privat")):
        state.earlier = state.text  # after a failed `plane das` the next one still means the same text
    state.text, state.thinks_on, state.taken = text, False, None
    if _is_long(text):
        state.letter = ""
    state.before, state.here = state.here if knew is None or knew(state.here.at) else _Last(), _Last()
    state.was = state.asked if state.asked is None or knew is None or knew(state.asked.since) else None
    state.unread = state.shown if state.shown is not None and knew is not None and not knew(state.shown.begun) else None
    state.kept = state.asked = None if state.asked is not None and state.asked.about == "other" else state.asked


def ask_about_visits(member_id: int, now: int, since: date) -> None:
    _state(member_id).visits = Visits(now, since)


def visits_asked(member_id: int) -> Visits | None:
    return _state(member_id).visits


def end_visits(member_id: int) -> None:
    _state(member_id).visits = None


_ASKS_YES_OR_NO: Final = re.compile(r"\?|\bja oder nein\b|\b(?:ja|nein) \d")


def without_hints(reply: str) -> str:
    """What moss has said, without stored texts and without its two sentences that look like a question and are none:
    how to take something back, and that it has not understood."""
    bare = _IN_QUOTES.sub("", reply)
    return bare.replace(BACK_HINT, "").replace(UNKNOWN_TEXT, "")


def end_visits_after(member_id: int, reply: str) -> None:
    """The last question of moss counts: if this reply asks something, the one after a visit or about notes is over.
    Read from the text and from memory only: after an answer that is stored nothing may fail."""
    if has_asked(member_id) or _ASKS_YES_OR_NO.search(without_hints(reply)) is not None:
        end_visits(member_id)
        _state(member_id).notes = None


def takes_ok(member_id: int, now: int, knew: Callable[[int], bool]) -> bool:
    """Does an `ok` belong to something this file has said, and not to a reminder? For a message not yet `heard`."""
    asked = _state(member_id).asked
    return asked is not None and 0 <= now - asked.since <= TALK_SECONDS and knew(asked.since)


def speaks_of(conn: sqlite3.Connection, member_id: int, text: str) -> int | None:
    """The plan of a `gemeinsam 14` or `antwort 14: ...`: both count only from who has read it."""
    got = command(text, [p.name for p in _parents(conn, member_id) if p.name is not None])
    if not isinstance(got, Command) or got.word not in ("gemeinsam", "antwort"):
        return None
    return got.numbers[0] if got.numbers else None


def has_asked(member_id: int) -> bool:
    """Has this file asked something or named a command in its answer to this message? Then nobody asks below it."""
    state = _states.get(member_id)
    return state is not None and state.asked is not None and state.asked is not state.kept


def _note_named(member_id: int, now: int, commands: Iterable[str]) -> None:
    _state(member_id).here = _Last(now, named=frozenset(commands))


# ---- the two parents ---------------------------------------------------------------------------------------------


@dataclass(frozen=True, repr=False)
class _Parent:
    id: int
    active: bool
    name: str | None


def _first_name(conn: sqlite3.Connection, viewer: int, member_id: int) -> str | None:
    """Every message comes by here, so a damaged person only costs the name."""
    try:
        number = person_of(conn, member_id)
        found = None if number is None else memory.entry(conn, viewer, number)
    except Exception as exc:
        log.warning("name of a parent unreadable: %s", type(exc).__name__)
        return None
    return found.content.name.split()[0] if found is not None and isinstance(found.content, Fact) else None


def _names(conn: sqlite3.Connection, viewer: int) -> dict[int, str]:
    return {p.id: p.name for p in _parents(conn, viewer) if p.name is not None}


def _parents(conn: sqlite3.Connection, viewer: int) -> tuple[_Parent, ...]:
    return tuple(_Parent(m, active, _first_name(conn, viewer, m)) for m, active in auth.parents(conn).items())


# ---- texts about steps -------------------------------------------------------------------------------------------
# A command in a reply can be typed exactly as it stands, and then does what the text says. Whatever nobody has said
# (a day, a time, a note) is never made up as an example: `GAP` stands there, and with it nothing is changed.
# Only the question after a visit shows a day, and says that it is an example (`visits`).

GAP: Final = "…"
# Only the questions: a yes to the whole proposal always needs its number, see `_which_proposal`.
ANSWER_FREELY: Final = "Antworten kannst du bis morgen einfach so."
BOTH_READ_ANSWERS: Final = "Das lest ihr dann beide."
NOTHING_CHANGED: Final = "Geändert habe ich nichts."
OK_ALONE: Final = (
    "Ja allein reicht hier nicht, schreib bitte den Befehl dazu. Eine Erinnerung hakst du mit erledigt ab."
)
WHO_THEN: Final = "Und wer macht es: du, der andere Elternteil oder ihr beide?"
SHOW_ALL: Final = "Alles mit Nummer zeigt: zeig."
SHOW_RUNNING: Final = "Was läuft, zeigt mit Nummer: zeig."  # a note is also for a finished one
NO_MATCH_TEXT: Final = "Dazu finde ich nichts Offenes."
NOTHING_UNDER_TEXT: Final = "Unter {number} finde ich nichts."
# True too if it is private, about health or a thing of the other parent, and it does not tell that there is one.
NOTHING_TEXT: Final = "Dazu finde ich bei dir nichts, geändert habe ich nichts. Was offen ist, zeigt: zeig"
NOT_ASSIGNED_TEXT: Final = "Ich weiß nicht, was du meinst. Schreib die Nummer dazu, zum Beispiel: {}"
ONLY_YOU_TWO: Final = "Abgeben geht nur an euch beide."
ONLY_FOR_YOU: Final = "Dieser Schritt ist nur für dich."
UNSURE_TEXT: Final = f"Da bin ich mir nicht sicher. {NOTHING_CHANGED} Schreib bitte nur das Wort und die Nummer."
# as part V7 writes the two steps of a check-up; a test compares them with a real proposal
_APPOINTMENT: Final = "Termin für die {} machen"
_VISIT: Final = "zur {} gehen"
_KEPT: Final[tuple[memory.Status, ...]] = ("active", "done")  # a parent has said yes to it


class _No(Exception):
    """Nothing is changed, and `reply` tells why. It is not in `args`: the text of an exception may reach the log."""

    def __init__(self, reply: str, moved: tuple[int, str] | None = None) -> None:
        super().__init__("refused")
        self.reply = reply
        self.moved = moved  # the plan whose new day the reply names, and its mark


@dataclass(frozen=True, repr=False)
class _Target:
    entry: memory.Entry
    plan: Plan
    step: Step

    @property
    def number(self) -> int:
        if self.step.id is None:
            raise RuntimeError("a stored step has its number")
        return self.step.id


def _today(now: int) -> date:
    return datetime.fromtimestamp(now, TZ).date()


def _quoted(texts: Iterable[str]) -> str:
    return ", ".join(map(quote, texts))


def _dated(steps: Iterable[Step], today: date) -> str:
    return ", ".join(f"{quote(step.text)} ({_day(step.due_on, today)})" for step in steps)


def _typed_day(day: date, now: int, beside: str = "") -> str:
    """The day as moss writes it into a command: with the year only if it would be read as another day without, or if a
    year stands in the text beside it."""
    short = f"{day:%d.%m.}"
    is_clear = read_day(short, now) == Day(day) and _YEAR.search(beside) is None
    return short if is_clear else f"{day:%d.%m.%Y}"


def _has_text(entry: memory.Entry | None, now: int) -> bool:
    """Is there a plan or a proposal that `zeig` shows?"""
    if entry is None or not isinstance(entry.content, Plan):
        return False
    return entry.status in ("active", "done") or confirm.can_answer(entry, entry.content, now)


def _targets(conn: sqlite3.Connection, member_id: int, numbers: Sequence[int], now: int) -> list[_Target]:
    """The steps with these numbers, all of them open, or the reason why not. A step of the other parent's private plan
    is answered exactly like a number that never existed."""
    several = f" {NOTHING_CHANGED}" if len(numbers) > 1 else ""
    found = [memory.find_step(conn, member_id, n) for n in numbers]
    missing = [n for n, at in zip(numbers, found, strict=True) if at is None]
    if missing:
        plan = memory.entry(conn, member_id, missing[0])
        if len(missing) == 1 and _has_text(plan, now):
            raise _No(f"{missing[0]} ist ein ganzer Plan. Die Schritte zeigt: {_cmd('zeig', missing[0])}.{several}")
        named = " und ".join(map(str, missing))
        raise _No(f"Unter {named} finde ich keinen offenen Schritt.{several} {SHOW_ALL}")
    targets = [_Target(*at) for at in found if at is not None]
    for target in targets:
        why = _why_closed(target, now)
        if why is not None:
            raise _No(f"{quote(target.step.text)} {why}{several}")
    return targets


def _why_closed(target: _Target, now: int) -> str | None:
    if target.step.status != "open":
        return "ist schon erledigt." if target.step.status == "done" else "ist schon gestrichen."
    if target.entry.status == "active" or confirm.can_answer(target.entry, target.plan, now):
        return None
    return "gehört zu keinem offenen Plan mehr."


def _checked(
    conn: sqlite3.Connection, member_id: int, got: Command, now: int, parents: Sequence[_Parent]
) -> list[_Target]:
    """The steps of this command, or the reason why it cannot be done. Also asked before moss names a command."""
    try:
        targets = _targets(conn, member_id, got.numbers, now)
    except _No as no:  # the number of a whole plan: if its date has moved, all of it can
        only = got.numbers[0] if got.word == "verschiebe" and len(got.numbers) == 1 else 0
        if (moved := moved_texts(conn, member_id, _today(now)).get(only)) is not None:
            raise _No(below(no.reply, moved[1]), (only, moved[0])) from None
        raise
    for target in targets:
        entry, plan, step = target.entry, target.plan, target.step
        if got.word == "erledigt" and entry.status != "active":
            drop = f" Nur diesen Schritt streichen: {_cmd('streiche', target.number)}." if len(plan.steps) > 1 else ""
            raise _No(
                f"{quote(step.text)} gehört zu Vorschlag {entry.id}, der ist noch nicht eingeplant. "
                f"{NOTHING_CHANGED} Einplanen: {_cmd('ja', entry.id)}.{drop}"
            )
        if got.word == "streiche" and entry.status != "active" and len(plan.steps) == 1:
            raise _No(
                f"{quote(step.text)} ist der letzte Schritt von Vorschlag {entry.id}. Den ganzen Vorschlag "
                f"weglassen: {_cmd('nein', entry.id)}."
            )
        if got.word == "verschiebe":
            day = read_day(got.text, now) if got.text else DayAsk()
            if isinstance(day, DayAsk):
                asked = _which_day(target.number, day, now, said=bool(got.text))
                raise _No(f"{quote(step.text)} ({quote(plan.title)}): {asked}")
        if got.word == "wer":
            by_name = got.who not in _WHO.values()
            choices = _choices(conn, member_id, got.numbers, now, parents) if by_name else ""
            owner, parent = _assignee(got.who, member_id, parents, choices)
            if entry.private and (owner == "both" or (parent is not None and parent.id != member_id)):
                raise _No(
                    f"{quote(step.text)} gehört zu {quote(plan.title)}, und das ist nur für dich. "
                    f"{NOTHING_CHANGED} Abgeben kann ich davon nichts."
                )
    return targets


# ---- a new version of a proposal ---------------------------------------------------------------------------------


def _show_first(
    conn: sqlite3.Connection, member_id: int, number: int, now: int, why: str, *, adds: bool, names: bool = False
) -> str | None:
    """The first answer to an order: the next steps and the questions that count most. In full if `portions` says so.
    `names`: something else came between, so it says which plan it is."""
    entry = memory.entry(conn, member_id, number)
    if entry is None or plan_text(conn, member_id, number, now) is None:
        return None
    if (look := portions.first_look(conn, member_id, entry)) is None:
        return _show_proposal(conn, member_id, number, now)
    chat_facts.stop_asking(conn, member_id, now)
    _state(member_id).short = None
    _seen(conn, member_id, entry, look.steps, now)
    for question in look.questions:
        keep.note_asked(conn, member_id, number, question, _today(now))
    return _first_text(entry, look, why, now, adds=adds, names=names)


def _show_proposal(conn: sqlite3.Connection, member_id: int, number: int, now: int) -> str | None:
    """The one place that shows all of an open proposal in the chat: afterwards this person has seen it in full."""
    found = memory.entry(conn, member_id, number)
    can_answer = found is not None and not found.health and isinstance(found.content, Plan)
    questions = lettered(found.content) if can_answer else {}
    is_asked = bool(questions) and found is not None and bool(open_letters(conn, member_id, found))
    how = f"{ANSWER_FREELY}{'' if found is None or found.private else f' {BOTH_READ_ANSWERS}'}" if is_asked else ""
    shown = plan_text(conn, member_id, number, now, how)
    if shown is not None:
        if not is_short(member_id, number):
            _state(member_id).short = None
        elif found is not None and isinstance(found.content, Plan):
            _state(member_id).short = (number, frozenset(step.text for step in found.content.steps))
        memory.set_marker(conn, f"shown-{member_id}-{number}", _today(now).isoformat())
        chat_facts.stop_asking(conn, member_id, now)
        _talk_about(member_id, now)
        # without a question of moss nothing is an answer
        _shown_now(member_id, number, questions, now, runs=bool(questions))
    return shown


def _new_version(
    conn: sqlite3.Connection,
    member_id: int,
    old: memory.Entry,
    plan: Plan,
    changed: dict[int, Step | None],
    now: int,
    added: tuple[Step, ...] = (),
) -> tuple[dict[int, int], str]:
    """The proposal with these steps instead (None: without the step) and the added ones. The new number of every old
    step, and the text."""
    kept = [s for s in plan.steps if s.id is not None and changed.get(s.id, s) is not None]
    steps, freed = [], []
    for step in kept:
        new = (changed.get(step.id) if step.id is not None else None) or step
        if new.owner == "member" and not memory.is_active_member(conn, new.member_id):
            freed.append(new.text)
            new = replace(new, owner="open", member_id=None)
        steps.append(new)
    steps += added
    if tuple(steps) == plan.steps:  # nothing is different: the numbers stay, and so does who has seen it
        return {s.id: s.id for s in steps if s.id is not None}, ""
    content = replace(plan, steps=tuple(steps), origin="person")
    health = old.health or any(_has_to_stay(conn, member_id, step.text, step.due_on) for step in added)
    number = memory.propose_change(conn, member_id, old.id, content, health=health, now=now)
    stored = memory.entry(conn, member_id, number)
    shown = _show_proposal(conn, member_id, number, now)
    if stored is None or not isinstance(stored.content, Plan) or shown is None:
        raise _No(ENTRY_FAILED_TEXT)
    _state(member_id).renumbered[old.id] = number
    lines = [f"Das ist jetzt Vorschlag {number}, vorher {old.id}."]
    if freed:
        lines.append(f"Wieder frei, weil der Elternteil dafür nicht mehr dabei ist: {_quoted(freed)}.")
    numbers = {a.id: b.id for a, b in zip(kept, stored.content.steps, strict=False) if a.id is not None and b.id}
    return numbers, below(*lines, shown)


# ---- the commands for steps --------------------------------------------------------------------------------------
# Only `claim` comes here, never `handle`: what Claude has understood changes nothing. All of it runs in one
# transaction that `claim` holds, so a command with several numbers changes all of them or none.


def _change(
    conn: sqlite3.Connection, member_id: int, target: _Target, action: memory.StepAction, now: int, **to: Any
) -> bool:
    """Change a step of an active plan. True if its plan is finished now."""
    result = memory.change_step(conn, member_id, target.number, action, now, **to)
    if result.outcome not in ("changed", "finished"):
        raise _No(ENTRY_FAILED_TEXT)
    return result.outcome == "finished"


def _done(
    conn: sqlite3.Connection, member_id: int, targets: list[_Target], got: Command, now: int, named: frozenset[str]
) -> str:
    today = _today(now)
    far = [t for t in targets if t.step.due_on > today + SOON]
    if far and typed(got) not in named:
        if len(targets) == 1:
            [one] = targets
            _ask(conn, member_id, "done", one, now)
            return (
                f"{quote(one.step.text)} ({quote(one.plan.title)}) ist erst am {_day(one.step.due_on, today)} "
                "dran. Schon erledigt?"
            )
        raise _No(_too_early(member_id, targets, far, now))
    finished = [target for target in targets if _change(conn, member_id, target, "done", now)]
    question = _question_after(conn, member_id, targets, finished, now)
    over = [t for t in finished if t.plan.kind != "checkup"]
    if len(targets) == 1:
        lines = [f"Danke, {quote(targets[0].step.text)} ist erledigt."]
        lines += [f"Damit ist {quote(t.plan.title)} fertig." for t in over]
        return " ".join([*lines, question] if question else lines)
    ticked = structure.Part("", [numbered(quote(t.step.text), t.number) for t in targets])
    titles = structure.Part("Damit ist fertig", [quote(t.plan.title) for t in over])
    return structure.message("Danke, das ist erledigt", filter(None, [ticked, titles, question]))


def _too_early(member_id: int, targets: Sequence[_Target], far: Sequence[_Target], now: int) -> str:
    today = _today(now)
    said = " ".join(
        f"{quote(t.step.text)} ({quote(t.plan.title)}) ist erst am {_day(t.step.due_on, today)} dran." for t in far
    )
    command = _cmd("erledigt", *(t.number for t in far))
    lines, named = [f"{said} {NOTHING_CHANGED}"], [command]
    rest = tuple(t.number for t in targets if t not in far)
    if rest:
        named.append(_cmd("erledigt", *rest))
        lines.append(f"Nur das andere: {named[1]}")
    _note_named(member_id, now, named)
    return below(*lines, f"Doch schon erledigt: {command}")


def _ask(conn: sqlite3.Connection, member_id: int, action: memory.StepAction, target: _Target, now: int) -> None:
    if not confirm.ask(conn, member_id, action, now, step_id=target.number):
        raise _No(ENTRY_FAILED_TEXT)
    _state(member_id).asked = None  # an `ok` is for this question now


def _drop(conn: sqlite3.Connection, member_id: int, targets: list[_Target], now: int) -> str:
    [target] = targets
    if target.entry.status == "active":
        _ask(conn, member_id, "drop", target, now)
        due = _day(target.step.due_on, _today(now))
        return f"{quote(target.step.text)} ({quote(target.plan.title)}, bis {due}) streichen?"
    _, shown = _new_version(conn, member_id, target.entry, target.plan, {target.number: None}, now)
    return below(f"Gestrichen: {quote(target.step.text)}.", shown)


def _which_day(number: int, asked: DayAsk, now: int, *, said: bool = True) -> str:
    """The question for the day. A day in the past is never read as a day."""
    if asked.options:
        first, second = (_cmd("verschiebe", number, text=_typed_day(day, now)) for day in asked.options)
        return f"Meinst du heute oder in einer Woche? Schreib: {first} oder {second}"
    why = "Der Tag ist vorbei, oder ich lese ihn nicht." if said else "Welcher Tag?"
    return f"{why} Schreib ihn dahinter: {_cmd('verschiebe', number, text=GAP)}"


_STILL_IT: Final = timedelta(days=31)  # a later day is about something else: "Pfand bis 1.9. zurückbringen"
_PHONE: Final = re.compile(r"\b0\d{2,}[\d /.-]*")


def last_day(plan: Plan) -> date:
    """The last day a plan is about: its own, or a later one that its title or a step names ("Schließtag am 8. März und
    Flohmarkt am 13. März"). Before that it is not over."""
    last = memory.last_day(plan)
    if plan.kind == "checkup":
        return last
    steps = [step.text for step in plan.steps if step.status != "dropped" and not thinking.is_birthday(step.text)]
    named = {day for text in (plan.title, *steps) for day in thinking.days_in(_PHONE.sub(" ", text), plan.target_on)}
    return max([last, *(day for day in named if day <= plan.target_on + _STILL_IT)])


def _too_late(what: str, day: date, plan: Plan, today: date) -> list[str]:
    last = last_day(plan)
    if day <= last:
        return []
    after_ = "nach dem spätesten Tag für" if plan.kind == "checkup" else "nach"
    return [f"{what} ist {after_} {quote(plan.title)} ({_day(last, today)})."]


def _no_clock(read: Day, now: int) -> list[str]:
    if not read.clock:
        return []
    return [
        (
            "Die Uhrzeit merke ich mir dabei nicht. Dafür ist eine Erinnerung da: Erinnere mich am "
            f"{_typed_day(read.day, now)} um {GAP} Uhr an {GAP}"
        )
    ]


def _reschedule(conn: sqlite3.Connection, member_id: int, targets: list[_Target], got: Command, now: int) -> str:
    today, [target] = _today(now), targets
    step, plan = target.step, target.plan
    read = read_day(got.text, now)
    if isinstance(read, DayAsk):
        raise _No(f"{quote(step.text)} ({quote(plan.title)}): {_which_day(target.number, read, now)}")
    said = [f"Gut, verschoben auf {_day(read.day, today)}: {quote(step.text)} ({quote(plan.title)})."]
    said += [*_too_late("Das", read.day, plan, today), *_no_clock(read, now)]
    if target.entry.status == "active":
        _change(conn, member_id, target, "move", now, due_on=read.day)
        other = keep.other_parent(conn, member_id)
        if other is not None and (step.owner, step.member_id) == ("member", other):
            if read.day != step.due_on and keep.report(conn, member_id, target.number, "moved", now):
                who = _first_name(conn, member_id, other) or "Der andere Elternteil"
                said.append(f"{who} liest es im nächsten Briefing.")
        return " ".join(said)
    changed = replace(step, due_on=read.day, due_fixed=True)
    numbers, shown = _new_version(conn, member_id, target.entry, target.plan, {target.number: changed}, now)
    if shown:
        _state(member_id).moved = _MovedStep(
            _newest(member_id, target.entry.id), replace(step, id=numbers[target.number]), now
        )
    return below(" ".join(said), shown)


def _newest(member_id: int, number: int) -> int:
    return _state(member_id).renumbered.get(number, number)


def _move_back(conn: sqlite3.Connection, member_id: int, now: int) -> str | None:
    """`zurück` after a step of an open proposal was moved. None: there is nothing of this kind to take back."""
    state = _state(member_id)
    was, state.moved = state.moved, None
    if was is None or now - was.at > memory.UNDO_SECONDS or was.before.id is None:
        return None
    found = memory.find_step(conn, member_id, was.before.id)
    if found is None or found[0].id != was.proposal or found[0].status != "proposed":
        return None  # it was planned, dropped or changed again meanwhile
    target = _Target(*found)
    _, shown = _new_version(conn, member_id, target.entry, target.plan, {was.before.id: was.before}, now)
    said = f"{quote(was.before.text)} ist wieder am {_day(was.before.due_on, _today(now))}"
    return below(f"{said.removesuffix('.')}.", shown)


def _choices(
    conn: sqlite3.Connection, member_id: int, numbers: Sequence[int], now: int, parents: Sequence[_Parent]
) -> str:
    """The words that work for all of these steps, for the parent to choose from."""
    fit = []
    for who in ("ich", "beide", "offen"):
        with suppress(_No):
            _offered(conn, member_id, _cmd("wer", *numbers, who=who), now, parents)
            fit.append(who)
    return " oder ".join([", ".join(fit[:-1]), *fit[-1:]])


def _assignee(
    who: str, member_id: int, parents: Sequence[_Parent], choices: str = ""
) -> tuple[memory.Owner, _Parent | None]:
    """`choices`: what to say instead of a name that both parents have."""
    if who == "beide":
        return "both", None
    if who == "offen":
        return "open", None
    if who == "ich":
        return "member", next(p for p in parents if p.id == member_id)
    if who == "der andere":
        found = [p for p in parents if p.id != member_id and p.active]
    else:
        found = [p for p in parents if p.name is not None and " ".join(_words(p.name)) == who]
        found = [p for p in found if p.active] or found  # enrolled again with a new number
    if len(found) > 1:
        raise _No(f"Da kann ich euch nicht unterscheiden. {NOTHING_CHANGED} Es geht mit: {choices}.")
    if not found:
        raise _No(f"Ein zweiter Elternteil ist bei mir gerade nicht dabei. {NOTHING_CHANGED}")
    if not found[0].active:
        raise _No(f"{quote(found[0].name or who)} ist bei mir gerade nicht dabei. {NOTHING_CHANGED}")
    return "member", found[0]


def _assign(
    conn: sqlite3.Connection, member_id: int, targets: list[_Target], got: Command, now: int, parents: Sequence[_Parent]
) -> str:
    owner, parent = _assignee(got.who, member_id, parents)
    assignee = None if parent is None else parent.id
    numbers: dict[int, int] = {t.number: t.number for t in targets}
    versions: list[str] = []
    for target in targets:
        if target.entry.status == "active":
            _change(conn, member_id, target, "assign", now, owner=owner, assignee=assignee)
        elif numbers[target.number] == target.number:  # else its proposal has a new version already
            same = [t for t in targets if t.entry.id == target.entry.id]
            changed: dict[int, Step | None] = {t.number: replace(t.step, owner=owner, member_id=assignee) for t in same}
            new, shown = _new_version(conn, member_id, target.entry, target.plan, changed, now)
            numbers.update((t.number, new[t.number]) for t in same)
            versions += [shown] if shown else []
    steps = _dated((t.step for t in targets), _today(now))
    if assignee == member_id:
        said = f"Gut, du machst {steps}."
    elif parent is not None:
        name = "der andere Elternteil" if parent.name is None else parent.name
        said = f"Gut, {name} übernimmt {steps}."
        if any(t.entry.status == "active" for t in targets):
            said += " Das steht im nächsten Briefing."
    else:
        said = f"{'Für euch beide' if owner == 'both' else 'Offen'}: {steps}."
    undo = _undo(
        member_id, [t for t in targets if (t.step.owner, t.step.member_id) != (owner, assignee)], numbers, parents
    )
    return below(said, *versions, "\n".join(undo))  # below the proposal, whose numbers it names


def _undo(member_id: int, changed: Sequence[_Target], numbers: dict[int, int], parents: Sequence[_Parent]) -> list[str]:
    """The commands that give each step back to whom it belonged: one for each of them.

    Each command gives a proposal new numbers. So only the first one can name steps of it, and the rest is told.
    """
    others = [p.id for p in parents if p.id != member_id and p.active]
    before: dict[str, list[_Target]] = {}
    for target in changed:
        step = target.step
        if step.owner != "member":
            who = "beide" if step.owner == "both" else "offen"
        elif step.member_id == member_id:
            who = "ich"
        elif others == [step.member_id]:
            who = "der andere"
        else:
            continue  # it belonged to a parent who is not there any more
        before.setdefault(who, []).append(target)
    commands, later, renumbered = [], [], set[int]()
    for who, targets in before.items():
        first = [t for t in targets if t.entry.id not in renumbered]
        if first:
            commands.append(_cmd("wer", *(numbers[t.number] for t in first), who=who))
            renumbered |= {t.entry.id for t in first if t.entry.status != "active"}
        rest = [t for t in targets if t not in first]
        if rest:
            what = "die neue Nummer" if len(rest) == 1 else "die neuen Nummern"
            later.append(f"Danach noch: {who} und {what} von {_quoted(t.step.text for t in rest)}.")
    if len(commands) == 1:
        return [f"Zurücknehmen: {commands[0]}", *later]
    return ["Zurücknehmen, einzeln schreiben:", *commands, *later] if commands else []


# ---- after the last step, and the note for next year -------------------------------------------------------------


def _question_after(
    conn: sqlite3.Connection, member_id: int, done: Sequence[_Target], finished: Sequence[_Target], now: int
) -> str | None:
    """The one question below "Erledigt", never one for yes or no. `finished`: one step of each finished plan."""
    closed = {t.number for t in done}
    for target in done:
        if target.plan.kind == "checkup" and target.step.text == _APPOINTMENT.format(target.plan.occasion):
            visit = _VISIT.format(target.plan.occasion)
            for step in target.plan.steps:
                if step.text == visit and step.status == "open" and step.id not in closed:
                    which = "er" if len(done) == 1 else f"der Termin für die {target.plan.occasion}"
                    return f"Wann ist {which}? Schreib den Tag dahinter: {_cmd('verschiebe', step.id, text=GAP)}"
    visits = [t for t in done if t.plan.kind == "checkup" and t.step.text == _VISIT.format(t.plan.occasion)]
    ill = [t for t in finished if thinking.is_ill(conn, member_id, t.entry)]
    visits += [t for t in ill if t.plan.kind != "checkup"]
    if visits:
        if len({t.entry.id for t in done}) == 1:
            kept = _state(member_id)
            kept.here = replace(kept.here, at=now, visit_for=visits[0].entry.id)
        ways = ", ".join(f"zu {quote(t.plan.title)}: {_cmd('folgetermin', t.entry.id, text=GAP)}" for t in visits)
        return f"Gibt es einen Folgetermin? Wenn nicht, schreib einfach nichts. Sonst den Tag dahinter, {ways}"
    others = [t for t in finished if t not in ill]
    if not others:
        return None
    ask = "merken? Wenn nichts, schreib einfach nichts. Sonst"
    if len(others) > 1:
        ways = ", ".join(f"zu {quote(t.plan.title)}: {_cmd('notiz', t.entry.id, text=GAP)}" for t in others)
        return f"Was wollt ihr euch fürs nächste Jahr {ask} {ways}"
    [one] = others
    if len(finished) == 1:  # else a note without a number could be meant for the plan that is not asked about
        kept = _state(member_id)
        kept.here = replace(kept.here, at=now, note_for=one.entry.id)
    who = "willst du dir" if one.entry.private else "wollt ihr euch"
    return f"Was {who} zu {quote(one.plan.title)} fürs nächste Jahr {ask}: {_cmd('notiz', one.entry.id, text=GAP)}"


_NEXT_VISIT: Final = frozenset(map(_stem, ("folgetermin", "folgetermine", "termin", "termine")))


def _is_about(plan: str, visit: str) -> bool:
    """Do these titles share a word? A follow-up that says nothing else may belong to every visit."""
    own = [w for w in _stems(plan) if w not in _NEXT_VISIT]
    if not own:
        return "folgetermin" in key(plan)
    return any(_alike(a, b) for a in own for b in _stems(visit) if b not in _NEXT_VISIT)


def asks_by_itself(conn: sqlite3.Connection, member_id: int, title: str, first: date, last: date) -> bool:
    """Is there a running or finished plan about health for this visit, or for the one after it? Then `_question_after`
    asks what comes next. `first`, `last`: the days of the visit."""
    for entry in (e for status in _KEPT for e in memory.entries(conn, member_id, "plan", status)):
        plan = entry.content
        if not isinstance(plan, Plan) or not thinking.is_ill(conn, member_id, entry):
            continue
        if plan.kind != "checkup":
            if plan.target_on >= first and _is_about(plan.title, title):
                return True
        elif any(
            s.text == _VISIT.format(plan.occasion) and s.status != "dropped" and first <= s.due_on <= last
            for s in plan.steps
        ):
            return True  # its period is weeks long, only the day of the visit counts
    return False


_PLAIN_WORD: Final = re.compile(r"(?:Dr|Prof|med)\.|[^\W_]+(?:-[^\W_]+)*")
_MAX_VISIT: Final = 60  # characters of a title in a sentence that a parent sends back


def follow_up(conn: sqlite3.Connection, member_id: int, title: str | None, day: str, now: int, *, private: bool) -> str:
    """The command that plans the next appointment after this one, ready to copy.

    A title of a calendar stands here outside of any quotation marks. So it is named only if it is nothing but a few
    plain words, and if the whole sentence is read back as exactly this plan and stays on the device. Else the sentence
    goes without it.
    """
    first = "privat " if private else ""
    short = _cmd("plane", text=f"{first}Folgetermin am {day}")
    if title is None or len(title) > _MAX_VISIT or not all(map(_PLAIN_WORD.fullmatch, title.split())):
        return short
    name = f"Folgetermin {title}"
    is_read = day if day != GAP else f"{_today(now) + SOON:%d.%m.%Y}"
    try:
        made = _made(conn, member_id, Command("plane", text=f"{first}{name} am {is_read}"), now)
    except _No:
        return short
    step = Step(name, made.plan.target_on, True, "open")
    wanted = Plan(name, "occasion", name, made.plan.target_on, None, True, "person", (step,))
    if Day(made.plan.target_on) != read_day(is_read, now) or made != _Made(wanted, private, True, False, ()):
        return short
    return _cmd("plane", text=f"{first}{name} am {day}")


_YES_FIRST: Final = re.compile(
    r"(?:ja+|jo|jep|jup|jawohl)\b[\s,.:;!–-]*(?:(?:der |ein |einen )?folgetermin(?: ist)?\b)?", re.I
)
_NONE: Final = _SAY_NO | _set("kein keine keinen keiner")
_BESIDE_NONE: Final = _NONE | _POLITE | _set("es gibt folgetermin folgetermine weiterer weiteren mehr noetig alles gut")
_MAX_SIMPLE: Final = 60


def visit_answer(text: str, now: int) -> Bare | Day | DayAsk | None:
    """A simple answer to the question whether there is a follow-up: no, yes, or a day with or without a yes.

    None: more than that, or something that is a word of its own ("ok", "ja 14", and "Morgen", which is a hello).
    """
    text = _one_form(text)
    words = {*_words(text)}
    if len(text) > _MAX_SIMPLE or _is_question(text):
        return None
    if words & _NONE and words <= _BESIDE_NONE:
        return Bare(False)
    rest = _YES_FIRST.sub("", text, count=1) if (yes := _YES_FIRST.match(text)) is not None else text
    left = {*_words(rest)}
    if yes is not None and left <= _POLITE:
        return Bare(True)
    names_a_day = _LIKE_A_DATE.search(rest) is not None or left & _ENDS_A_DAY - (frozenset() if yes else _OFFSETS)
    if not names_a_day or not all(_is_day_word(w) or key(w) in ("und", "oder") for w in rest.split() if _words(w)):
        return None
    return read_day(rest, now)


def with_day(day: Day | DayAsk, write: Callable[[str], str], before: str, now: int) -> str:
    """The command that `write` makes with this day, or the question for one that moss can take."""
    if isinstance(day, DayAsk):
        return _ask_day(day, write, now).reply
    return "\n".join([f"{before}{write(_typed_day(day.day, now))}", *_no_clock(day, now)])


def _is_about_health(conn: sqlite3.Connection, member_id: int, text: str, day: date | None = None) -> bool:
    """By the word lists alone. `day`: the one the text is for. It counts too: "Bei Dr. Huber anrufen" is health because
    a day belongs to it."""
    try:
        names, _ = family.for_filter(conn, member_id)
    except ValueError:  # nobody can say which practices the family has: in doubt it is health
        return True
    return privacy.is_health(text if day is None else f"{text}\n{thinking.day_text(day)}", names)


def _why_it_stays(
    conn: sqlite3.Connection, member_id: int, text: str, day: date | None = None, *, asks: bool = True
) -> Literal["health", "stays"] | None:
    """Why this text stays on the device. "stays": only the small model has said so, and it does not say why.

    `asks`: this is something a parent has just written, so the small model is asked behind the word lists. Else only
    what it has said already counts: whoever looks through a list must not wait for it."""
    if _is_about_health(conn, member_id, text, day):
        return "health"
    return "stays" if (local.here().is_yes if asks else local.here().holds)(text) else None


def _has_to_stay(
    conn: sqlite3.Connection, member_id: int, text: str, day: date | None = None, *, asks: bool = True
) -> bool:
    return _why_it_stays(conn, member_id, text, day, asks=asks) is not None


def _for_note(conn: sqlite3.Connection, member_id: int, number: int, now: int) -> tuple[memory.Entry, Plan]:
    found = memory.entry(conn, member_id, number)
    if found is None or not isinstance(found.content, Plan) or found.status not in ("active", "done"):
        if found is not None and isinstance(found.content, Plan) and confirm.can_answer(found, found.content, now):
            raise _No(f"Eine Notiz geht erst, wenn der Vorschlag eingeplant ist. Einplanen: {_cmd('ja', found.id)}.")
        step = _is_a_step(conn, member_id, number)
        raise _No(step or f"Unter {number} finde ich keinen Plan für eine Notiz. {SHOW_RUNNING}")
    return found, found.content


def _read_together(conn: sqlite3.Connection, member_id: int, entry: memory.Entry, plan: Plan) -> list[str]:
    """The steps and notes that both parents read together with this plan: its own, and those of all that extends it."""
    link = memory.marker(conn, f"extends-{entry.id}")
    first = str(entry.id) if link is None else link
    statuses: tuple[memory.Status, ...] = ("active", "done", "proposed")
    plans = [plan]
    for e in (e for status in statuses for e in memory.entries(conn, member_id, "plan", status)):
        if e.id != entry.id and not e.private and isinstance(e.content, Plan):
            if str(e.id) == first or memory.marker(conn, f"extends-{e.id}") == first:
                plans.append(e.content)
    return [text for p in plans for text in (*(step.text for step in p.steps), p.note) if text is not None]


def _gift_in(
    conn: sqlite3.Connection,
    member_id: int,
    entry: memory.Entry,
    plan: Plan,
    new: Sequence[tuple[str, str | None]],
    waiting: Iterable[str] = (),
) -> Literal["", "named", "unclear"]:
    """Do new words for a plan that both parents read tell about a present for one of them? `new`: each text, and the
    question it answers. `waiting`: what comes to the plan with them."""
    beside = [plan.title, *([] if plan.note is None else [plan.note])]
    others = [*_read_together(conn, member_id, entry, plan), *waiting]
    gift = _gift(
        conn,
        member_id,
        lambda names: [
            thinking.gift_for([*beside, *(text for text, _ in new)], names),
            *(
                thinking.gift_beside(text, beside if question is None else [*beside, question], names, others)
                for text, question in new
            ),
        ],
    )
    if gift == "unclear" and _is_for_somebody_else(conn, member_id, plan.title, [text for text, _ in new]):
        return ""
    return gift


_WHOSE: Final = re.compile(
    r"(?:geburtstag|namenstag|taufe|hochzeit|geschenk\w*) (?:von|fuer) (?P<of>\w+)"
    r"|\b(?P<own>\w{2,})s \w*(?:geburtstag|namenstag|taufe|hochzeit|geschenk)\b"
)


_ASKED_THERE: Final = re.compile(r"\b(?:kind(?:er)?|sohn|tochter|baby)\w*\b.*\beingeladen|\beinladung\w*.*\bkind")


def _is_for_somebody_else(conn: sqlite3.Connection, member_id: int, title: str, new: Sequence[str]) -> bool:
    """Is the plan clearly about somebody who is no parent ("Geburtstag von Lina"), and do the new words name no parent
    either? Then "Geschenk fehlt noch" is about that one. In doubt no."""
    try:
        names, _ = family.for_filter(conn, member_id)
    except ValueError:
        return False
    reader = thinking.Reader(names)
    if reader.read(title).parents() or not all(_names_no_parent(reader, text) for text in new):
        return False
    folded = thinking._fold(title)
    if len(thinking.PRESENT_DAYS.findall(folded)) > 1:  # "Omas Geburtstag und Vatertag"
        return False
    if "kindergeburtstag" in folded or _ASKED_THERE.search(folded):
        return True
    whose = _WHOSE.search(folded)
    if whose is None:
        return False
    who = whose["of"] or whose["own"]  # a name that moss does not know may be a pet name of a parent
    if any(_is_invited(names, text, who) for text in new):
        return True
    return any(who in {one, f"{one}s"} for one in reader.others) or _SOMEBODY.fullmatch(who) is not None


def _is_invited(names: Sequence[privacy.Name], text: str, host: str) -> bool:
    """ "Mika ist eingeladen": a child of the family is a guest there, so it is not the day of a parent."""
    children = {thinking._fold(n.name).split()[0] for n in names if n.rolle.casefold() == "kind"}
    who = "|".join(map(re.escape, children))
    return (
        bool(who)
        and re.search(rf"\b(?:{who}) ist (?:(?:da|dort|bei {re.escape(host)}) )?eingeladen\b", thinking._fold(text))
        is not None
    )


_ONE_OF_US: Final = re.compile(  # "sie liebt silber", "ich mache ihr einen antrag", "meine süße"
    r"\b(?:er|sie|ihm|ihr|ihn|ihre\w*|sein(?:e\w*|(?= \w))|suess(?:e[rn]?|i)|schatz\w*|schaetz\w*|liebling\w*"
    r"|(?:aller)?liebste[rnm]?|(?<!am )(?:aller)?beste[rnm]?|schoenste[rnm]?|(?:ehe|traum)(?:frau|mann)|gatt(?:e|en|in)"
    r"|deine?[rs]|fuer (?:zwei|2)(?= (?:ist|sind|hab\w*|am|um|und)\b|[,.]|$)"
    r"|freundin|verlobte\w*|mein\w* (?:herz\w*|engel|maus|hase|gross\w*|klein\w*|baby|maedchen|prinzessin))\b"
)
_THEY: Final = re.compile(  # several, so none of the parents: "8 kinder, sie kommen um 15 uhr"
    r"(?:^|[,.;:!?]\s*|\b(?:und|weil|dass|wenn) )sie (?=(?:kommen|bleiben|bringen|sind|gehen|fahren|essen)\b(?! wir\b))"
    r"|(?<!\bwir )\b(?:kommen|bleiben) sie\b"
)
_BEHIND_FOR: Final = re.compile(
    r"\bfuers? (?:(?:d(?:ie|en|as|em|er)|alle|unser\w*|mein\w*|ein\w*|jede\w*) )*(?P<who>\w+)"
)


_FOR_CLEAR: Final = _set("alle gaeste tisch tische torte kuchen garten buffet grill spiele deko raum saal halle")


def _may_mean_a_parent(reader: thinking.Reader, text: str, *, is_news: bool = False) -> bool:
    """Can the other parent be meant without a name: "er", "für meine süße", "für annchen"? In doubt yes. Behind "für"
    only a number, a day, a place, `_FOR_CLEAR` and somebody else whom moss knows are clear. `is_news`: about guests,
    and there a name that moss does not know is one of them."""
    folded = thinking._fold(text)
    if thinking._SECRET.search(folded) or _ONE_OF_US.search(_THEY.sub(" ", folded)):
        return True
    clear = {*reader.others, *_PLACES, *_FOR_CLEAR, *map(thinking._fold, (*parse._WEEKDAYS, *_HOW_MANY))}
    for found in _BEHIND_FOR.finditer(folded):
        who = found["who"]
        if not (who.isdecimal() or {who, who.removesuffix("s")} & clear or _SOMEBODY.fullmatch(who)):
            return True
    return not is_news and not all(map(_is_a_thing, _unknown_words(reader, text)))


def _unknown_words(reader: thinking.Reader, text: str) -> list[str]:
    """The words that stand in no list and are no name of somebody else whom moss knows."""
    known = {word for name in reader.others for word in name.split()}
    unknown = (w for w in _WORD.findall(text) if w.isalpha() and len(w) > 1 and _is_no_word(w))
    return [one for one in unknown if not {(w := thinking._fold(one)), w.removesuffix("s")} & known]


def _is_a_thing(typed: str) -> bool:
    """A word that no list has, but it ends in one that is known: "Pokemonkarten"."""
    return any(thinking.is_known(typed[at:].capitalize(), False) for at in range(2, len(typed) - 4))


def _names_no_parent(reader: thinking.Reader, text: str) -> bool:
    """In doubt no, and no for "das bleibt unter uns" too."""
    if not reader.is_whole or reader.read(text).parents() or _may_mean_a_parent(reader, text):
        return False
    return not (_for_me(text)[1] or asks_for_silence(text) or _HIM_OR_HER.search(thinking._fold(text)))


_FOR_WHOM: Final = re.compile(r"\b(?:fuer|er|ihn|ihm|sie|ihr|sein\w*)\b")


def _is_cleared(conn: sqlite3.Connection, member_id: int, text: str) -> bool:
    """Can it only be about the present that this parent has just been asked about: "geschenk ist jetzt ein buch"?"""
    try:
        names, _ = family.for_filter(conn, member_id)
    except ValueError:
        return False
    folded = thinking._fold(text)
    is_open = thinking._SECRET.search(folded) is None and _FOR_WHOM.search(folded) is None
    return is_open and _names_no_parent(thinking.Reader(names), text)


def _is_no_word(typed: str) -> bool:
    """So it is a name: "Lina", but not "den" and not "Klempner"."""
    return not any(thinking.is_known(one, False) for one in (typed.lower(), typed.capitalize()))


def _refuse_gift(
    conn: sqlite3.Connection,
    member_id: int,
    found: memory.Entry,
    plan: Plan,
    text: str,
    now: int,
    named: frozenset[str],
) -> None:
    """A note both parents read must not hold what one of them wants to keep, or tell about a present. If moss cannot
    tell, the parent decides: the same note once more, right after the question, is stored."""
    refused = "diese Notiz könnt ihr beide lesen. Gespeichert habe ich sie nicht. Nur für dich geht"
    if _for_me(text)[1]:
        raise _No(f"Du willst es für dich behalten, aber {refused}: {_cmd('plane', text=f'privat {GAP}')}")
    gift = _gift_in(conn, member_id, found, plan, [(text, None)])
    if gift == "named":
        raise _No(f"Das klingt nach einem Geschenk, und {refused}: {_cmd('plane', text=f'privat {GAP}')}")
    again = _cmd("notiz", found.id, text=text)
    if gift == "unclear" and again not in named:
        _note_named(member_id, now, [again])
        raise _No(
            f"Ist das ein Geschenk für einen von euch? Die Notiz zu {quote(plan.title)} könnt ihr beide "
            f"lesen, darum ist sie noch nicht gespeichert. Soll sie trotzdem hinein, schreib: {again}"
        )


def _note(conn: sqlite3.Connection, member_id: int, got: Command, now: int, named: frozenset[str]) -> str:
    text, last = " ".join(got.text.split()), _state(member_id).before
    too_long = "Die Notiz ist zu lang, {} Zeichen, höchstens {} gehen. Gespeichert ist sie nicht."
    if len(text) > MAX_TEXT:
        raise _No(too_long.format(len(text), MAX_TEXT))
    number = got.numbers[0] if got.numbers else last.note_for
    if number is None:
        raise _No(f"Zu welchem Plan? Schreib hinter notiz auch seine Nummer. {SHOW_RUNNING}")
    found, plan = _for_note(conn, member_id, number, now)
    if not got.numbers and not 0 <= now - last.at <= NOTE_SECONDS:
        raise _No(f"Zu {quote(plan.title)}? Dann schreib: {_cmd('notiz', found.id, text=text)}")
    if not found.private:
        _refuse_gift(conn, member_id, found, plan, text, now, named)
    if plan.note is not None:  # a note is never replaced: the other parent may have written it
        text = "; ".join((plan.note, text))
        if len(text) > MAX_TEXT:
            raise _No("Mit der Notiz, die schon da ist: " + too_long.format(len(text), MAX_TEXT))
    try:
        memory.set_note(conn, member_id, found.id, text, health=_has_to_stay(conn, member_id, text))
    except memory.EntryError:
        raise _No("Ein Zeichen darin kann ich nicht speichern, die Notiz ist nicht gespeichert.") from None
    _, stored = _for_note(conn, member_id, found.id, now)
    if stored.note is None:
        raise _No(ENTRY_FAILED_TEXT)
    said = f"Notiert zu {quote(stored.title)}: {quote(stored.note)}."
    return said if found.private else f"{said} Das lest ihr beide."


# ---- a plan without Claude ---------------------------------------------------------------------------------------
# Everything here is read by the rules above and goes nowhere. The words of a parent are stored in three places: the
# plan (`_suggest`), a step of an open proposal (`_new_version`) and the note (`_note`). `claim` leads to all of them.

WHAT_TO_PLAN: Final = "Was soll ich planen? Schreib es mit dem Tag dahinter"
BY_MYSELF: Final = "Nachdenken kann ich gerade nicht. So merke ich es mir schon mal:"
NO_SUCH_PROPOSAL: Final = "So einen Vorschlag finde ich nicht."
MAX_TITLE: Final = 100
MAX_STEP: Final = 200
# Longer is no title and no step, with a day or without. The time of the reading grows faster than the text, so this is
# asked before any day is looked for.
_MAX_HEAD: Final = 3 * MAX_TITLE
_MAX_RAW_STEP: Final = 2 * MAX_STEP

_PRIVATE_FIRST: Final = re.compile(r"\A(?:(?:nur f(?:ü|ue)r mich|privat|geheim)\b[\s,:]*)+", re.IGNORECASE)
_COLON: Final = re.compile(r":(?!\d\d(?!\d))")  # not the one in "19:30"
_BRACKETS: Final = re.compile(r"([^()]*)\(([^()]*)\)([^()]*)")
_NEXT_STEP: Final = re.compile(r"[;\n]+|,(?=\s)(?![^()]*\))")  # not the one in "(weiß, blau)"
_BEFORE_A_DAY: Final = _set("am an im in vom ab bis zum zur den dem die der auf um")
_GOES_ON: Final = _BEFORE_A_DAY | _set("von mit bei beim fuer nach vor und ohne")  # behind the day, still the title
_WHICH_WEEK: Final = re.compile(r"(?:ueber)?naechste[rnms]?|kommende[rnms]?|diese[rnms]?")
_DAY_WORDS: Final = (
    frozenset(map(key, parse.DAY_WORDS))
    | _ENDS_A_DAY
    | _BESIDE_A_DAY
    | _BEFORE_A_DAY
    | frozenset(map(key, _SHORT_DAYS))
) - _set("min minute minuten std stunde stunden")
_LIKE_A_DATE: Final = re.compile(r"\d\s?\.\s?\d")
_MAX_RUN: Final = 8


@dataclass(frozen=True, repr=False)
class _Cut:
    """A text and the day that stood in it. None: it names no day. `DayAsk`: one moss cannot take, or more than one.
    `behind`: what of the text stood behind the day, if something stood before it too."""

    text: str
    day: Day | DayAsk | None
    behind: str = ""


@dataclass(frozen=True, repr=False)
class _Wish:
    title: str
    day: Day
    private: bool
    steps: tuple[tuple[str, Day | None], ...]
    is_shared: bool  # the day of the last step was taken for all of them
    end: date | None


@dataclass(frozen=True, repr=False)
class _More:
    """A step for a plan. `private`: the parent wants to keep it."""

    entry: memory.Entry
    plan: Plan
    step: Step
    read: Day
    private: bool


def _is_day_word(word: str) -> bool:
    words = _words(word)
    named = all(w in _DAY_WORDS or w[0].isdecimal() or _WHICH_WEEK.fullmatch(w) for w in words)
    return GAP in word or (bool(words) and named)


_PART_WORDS: Final = frozenset(map(key, parse._PARTS)) | {"uhr"}  # left over, they would be garbage in a title


def _names_a_day(words: Sequence[str]) -> bool:
    text = " ".join(words)
    said = {*_words(text)} - {"um"}
    return (
        GAP in text
        or bool(said & _PART_WORDS)
        or _LIKE_A_DATE.search(text) is not None
        or bool(said & (_ENDS_A_DAY - {"morgens", "abends"}))
        or any(_WHICH_WEEK.fullmatch(w) and not w.startswith("diese") for w in said)
    )


def _without_end(words: list[str]) -> list[str]:
    """Without the words that belong to the day behind them: "am", "bis", "oder"."""
    end = len(words)
    while end and (key(words[end - 1]) in _BEFORE_A_DAY | {"und", "oder"} or words[end - 1] in ("/", "-", "–")):
        end -= 1
    return words[:end]


def _day_in(run: list[str], now: int) -> tuple[Day | DayAsk | None, list[str]]:
    """The day in words that all can belong to one, and the words that are left."""
    spans = [(a, b) for a in range(len(run)) for b in range(a + 1, len(run) + 1)]
    for a, b in sorted(spans, key=lambda span: span[0] - span[1]):
        day = read_day(" ".join(run[a:b]), now)
        if day != DayAsk():
            left = [*_without_end(run[:a]), *run[b:]]
            return (DayAsk(), []) if _names_a_day(left) else (day, left)
    if not _names_a_day(run):
        return None, run
    number = next((i for i, word in enumerate(run) if not word.isdecimal()), 0)  # "Zelt 7 am 1.1.2020"
    return DayAsk(), run[:number] if number and key(run[number]) in _BEFORE_A_DAY else []


_VAGUE: Final = re.compile(  # a time without a day, or a day moss does not read: never a part of a title
    r"\b(?:(?:am |zum |ab |bis |in |im )?(?:(?:anfang|mitte|ende|gegen ende|nächste[rnms]?|kommende[rnms]?|diese[rnms]?"
    r"|übernächste[rnms]?) (?:der |des |vom )?)+(?:woche|wochen|wochenendes?|monats?|jahr(?:es)?|"
    + "|".join((*parse._MONTHS, *parse._WEEKDAYS))
    + r")\b(?: \d{4}\b)?|(?:am|ab|bis|zum|übers) wochenende\b|(?:in|im) (?:\w+ )?(?:monat(?:en)?|jahr(?:en)?)\b"
    r"|(?:(?:am|vom) \d{1,2}\.?|(?<![\d.])\d{1,2}\.) ?(?:oder|und|bis|u\.|-|–|/) ?\d{1,2}\."
    r"(?: ?\d{1,2}\.(?:\d{4}|\d{2})?| (?:"
    + "|".join(parse._MONTHS)
    + r")\b)|in (?:(?:ca\.?|circa|etwa|ungefähr) \w+|\d+ ?(?:-|–|bis) ?\d+) (?:tagen|wochen)\b|\b\d{1,2}/20\d\d\b"
    r"|(?:\w+ (?:tage?|wochen?) |am tag )(?:vorher|davor|zuvor)\b|am vortag\b|am \w+ten (?:"
    + "|".join(parse._MONTHS)
    + r")\b|(?:am )?(?:ersten|zweiten|dritten|vierten|letzten) (?:"
    + "|".join(parse._WEEKDAYS)
    + r")\b(?: (?:im|des) \w+)?"
    r"|(?:am|ab|bis|zum|vom) \d{1,2}/\d{1,2}(?:/\d+)?(?!\w)|(?:am|bis|zum) \d{1,2}\.?(?=\s*(?:$|[:,;(\n])))",
    re.IGNORECASE,
)


_YEAR: Final = re.compile(r"(?<!\d)20\d\d(?!\d)")
_CLOCK_ALONE: Final = re.compile(r"(?:um )?\d{1,2}(?::\d{2})? uhr\W*|um \d{1,2}(?::\d{2})?\W*", re.IGNORECASE)
_LATEST: Final = _set("spaetestens genau schon")
_ABOUT: Final = _set(
    "ca circa etwa ungefaehr rund seit nicht ausser zwischen sondern fruehestens evtl eventuell vielleicht"
)


def _cut_day(text: str, now: int) -> _Cut:
    text = _spelled(text, _today(now))
    vague = _VAGUE.search(text) is not None
    words, kept, found, at, behind = _VAGUE.sub(" ", text).split(), list[str](), set[Day | DayAsk](), 0, None
    clock = False
    while at < len(words):
        end = at
        while end < min(len(words), at + _MAX_RUN) and _is_day_word(words[end]):
            end += 1
        if end == at:
            kept.append(words[at])
            at += 1
            continue
        day, left = _day_in(words[at:end], now)
        is_clock = _CLOCK_ALONE.fullmatch(" ".join(words[at:end])) is not None  # "am 6.3. im Garten ab 10 Uhr"
        clock, at = clock or is_clock, end
        if is_clock:
            kept = _without_end(kept)
            continue
        if day is not None:
            kept = _without_end(kept)
            while kept and key(kept[-1]) in _LATEST:
                kept = _without_end(kept[:-1])
            if kept and key(kept[-1]) in _GOES_ON | _ABOUT:  # "vor dem 15.4." is not the 15th
                day, kept = DayAsk(), _without_end(kept[:-1])
            found.add(day)
            behind = len(kept) if kept else None
        kept += left
    if vague or (clock and not found):
        found.add(DayAsk())
    if found:
        kept = _without_end(kept)
    if clock:
        found = {replace(day, clock=True) if isinstance(day, Day) else day for day in found}
    years = {*_YEAR.findall(text)}  # "Skiurlaub 2028 am 5.2.": only a day that says its year itself is clear
    if years and any(isinstance(day, Day) and str(day.day.year) not in years for day in found):
        found.add(DayAsk())
    rest, after_ = (" ".join(some).strip(" \t,.;:-–") for some in (kept, kept[behind:] if behind else []))
    return _Cut(rest, found.pop() if len(found) == 1 else DayAsk() if found else None, after_)


def _cut_step(text: str, now: int) -> _Cut:
    """`_cut_day` for a step. A day inside its words that moss cannot take stays there, and then the one behind a last
    "bis" counts: "Karten für den 1.3. kaufen bis 20.2." So nothing is missing in a command that asks for the day."""
    cut = _cut_day(text, now)
    text = " ".join(_spelled(text, _today(now)).split())
    if not isinstance(cut.day, DayAsk) or cut.text in text:
        return cut
    front, until, end = text.rpartition(" bis ")
    front, end = front.strip(" ,;:-–"), end.strip(" ,.;:-–")
    if until and all(map(_is_day_word, end.split())):
        day = read_day(end, now)
        # "Zelt bis nächste Woche und Torte bis 10.3." may be two steps
        is_one = " bis " not in front or _is_day_word(front.split()[-1])
        if isinstance(day, Day) and is_one and isinstance(_cut_day(front, now).day, DayAsk):
            return _Cut(front, day)
        if GAP in end:
            return _Cut(front, cut.day)
    return _Cut(text, cut.day)


def _pieces(text: str) -> list[str]:
    found: list[str] = []
    for piece in _NEXT_STEP.split(text):
        piece = piece.strip(_COPIED)
        if found and piece and all(map(_is_day_word, piece.split())):  # "Ort buchen bis Freitag, 22.1."
            found[-1] += f" {piece}"
        elif _words(piece):
            found.append(piece)
    return found


@dataclass(frozen=True, repr=False)
class _Own:
    """A step that a parent typed with a new plan. `day` as in `_Cut`. `listed`: only a comma stands behind it."""

    text: str
    day: Day | DayAsk | None
    listed: bool


_REGULAR: Final = re.compile(
    r"\b(?:immer (?:am|im|an|in|zu)|"
    r"jede[nrsm]? \d{1,2}(?=\.)|täglich|wöchentlich|monatlich|jährlich|"
    r"jede[nrsm]? (?:\d+\. |zweite[nrs]? |dritte[nrs]? |erste[nrs]? "
    r"|letzte[nrs]? )?(?:tag|woche|monat|jahr|morgen|abend|" + "|".join(parse._WEEKDAYS) + r")"
    r"|alle (?:\w+ )?(?:tage|wochen|monate|jahre)|(?:" + "|".join(parse._WEEKDAYS) + r")s)\b",
    re.IGNORECASE,
)


NOT_ONLY_FOR_YOU: Final = (
    "Das klingt nach {what} könnt ihr immer beide lesen. "
    + NOTHING_CHANGED
    + " Nur für dich geht es nicht. Was geht, ist eine Erinnerung für einen Tag: "
    "Erinnere mich am Montag um 9 Uhr an …, nur für mich"
)


def _not_regular(text: str, now: int, private: bool) -> None:
    """Something regular is no plan: read as one it would happen once. Part V9 keeps it, but always for both parents."""
    if _REGULAR.search(text) is None:
        return
    if private or is_to_keep(text):
        raise _No(NOT_ONLY_FOR_YOU.format(what="etwas Regelmäßigem, und das"))
    said = " ".join(text.split())
    way = "schreib, was ansteht, und dahinter jeden und den Wochentag."
    found = chat_facts.sentence(said, _today(now))
    if isinstance(found, chat_facts.Found) and all(isinstance(c, memory.Rhythm) for c in found.contents):
        way = f"schreib nur: {said}"
    raise _No(f"Das klingt nach etwas Regelmäßigem, und ein Plan ist für einmal. {NOTHING_CHANGED} Sonst {way}")


def _head_and_steps(text: str, now: int) -> tuple[str, list[str]]:
    """The title with its day, and the lines with own steps: behind a colon, below it, or in brackets or behind a comma
    if the day stands before."""
    lines = [line.strip() for line in text.splitlines() if _words(line) or GAP in line] or [""]
    alone = [line for line in lines[1:] if all(map(_is_day_word, line.split()))]  # a line with only a day
    lines = [" ".join([lines[0], *alone]), *(line for line in lines[1:] if line not in alone)]
    head, *tail = _COLON.split(lines[0], maxsplit=1)
    more = [*tail, *lines[1:]]
    first, comma, others = more[0].partition(",") if more else ("", "", "")
    if first.strip() and all(map(_is_day_word, first.split())):  # "Schulanfang: 23.8., Schultüte basteln"
        head += f" {first}"
        more[:1] = [others] if comma else []
    if len(head) > _MAX_HEAD:
        raise _too_long_a_title()
    m = _BRACKETS.fullmatch(head)
    if m is not None and all(_is_day_word(word) or key(word) == "oder" for word in m[2].split()):
        head = f"{m[1]} {m[2]} {m[3]}"
    elif m is not None and _cut_day(m[2], now).day is None and not re.search(r"[,;]", m[2]) and not _is_to_do(m[2]):
        # "(im Garten)"
        head = f"{m[1]} {m[2]} {m[3]}" if _has_day(m[1], now) else head
    elif m is not None and _words(m[1]) and not _words(m[3]) and (_has_day(m[1], now) or _has_day(m[2], now)):
        return m[1], [m[2], *more]
    for comma in re.finditer(r",\s|\s[-–]\s|;", head):
        before, behind = head[: comma.start()], head[comma.end() :]
        begin = behind.split()[:1]
        goes_on = [
            w
            for w in begin
            if key(w) == "sondern"
            or _is_day_word(w)
            and (not w.isdecimal() or _YEAR.fullmatch(w) or "uhr" in _words(behind)[:5])
        ]
        if _words(behind) and not goes_on and _has_day(before, now):
            if _is_beside(behind, now):  # "am 11.6., mit Leo"
                return f"{before} {behind}", more
            return before, [behind, *more]
    return head, more


def _too_long_a_title() -> _No:
    return _No(
        "Das ist als Titel zu lang, und lange Texte kann ich gerade nicht lesen. Schreib in ein paar "
        f"Worten, was ansteht, und den Tag: {_cmd('plane', text=GAP)}"
    )


def _too_long_a_step(text: str) -> _No:
    return _No(f"Ein Schritt ist zu lang, {len(text)} Zeichen, höchstens {MAX_STEP} gehen. {NOTHING_CHANGED}")


def _is_to_do(text: str) -> bool:
    return re.search(r"\b[a-zäöü]+(?:en|ern|eln)\W*\Z", text) is not None


def _is_beside(text: str, now: int) -> bool:
    """Only more about the plan ("im Garten", "mit Leo"), and nothing to do ("für Mika Schuhe kaufen")."""
    words = text.split()
    is_to_do = re.search(r"[,;]", text) is not None or _is_to_do(text)
    is_beside = bool(words) and key(words[0]) in _GOES_ON and (not is_to_do or key(words[0]) == "bei")
    return is_beside and _cut_day(text, now).day is None


def _step_before(head: str, now: int) -> tuple[_Cut, _Own] | None:
    """In "Fest am 14.3. Einladungen bis 1.3." the second day is no other day of the plan."""
    words = head.split()
    for i in range(len(words) - 1, 0, -1):
        if not _is_day_word(words[i - 1]) or _is_day_word(words[i]) or key(words[i]) in {"und", "oder"}:
            continue
        first, second = _cut_day(" ".join(words[:i]), now), _cut_day(" ".join(words[i:]), now)
        if isinstance(first.day, Day) and isinstance(second.day, Day) and first.text and second.text:
            if second.day.day <= first.day.day:
                return first, _Own(second.text, second.day, True)
    return None


def _has_day(text: str, now: int) -> bool:
    cut = _cut_day(text, now)
    return bool(cut.text) and cut.day is not None


_NUMBERED: Final = re.compile(rf"(?:\A|(?<=\s))\d{{1,2}}[.)] (?!(?:{_MONTH_WORD})\b)(?=[^\W\d])", re.IGNORECASE)


def _own_steps(lines: Iterable[str], now: int) -> list[_Own]:
    found = []
    text = "\n".join(line.strip() for line in lines)
    text = re.sub(r"\(([^()]*)\)", lambda m: m[1] if all(map(_is_day_word, m[1].split())) else m[0], text)
    if _NUMBERED.match(text) is not None:  # "1. Zelt leihen 2. Karten kaufen"
        text = _NUMBERED.sub("\n", text)
    if text:
        for part in re.split(r"[;\n]+", text):
            pieces = _pieces(part)
            for piece in pieces:
                if len(piece) > _MAX_RAW_STEP:
                    raise _too_long_a_step(piece)
                halves = re.split(r"\s+und\s+", piece)  # "Einladungen bis 1.3. und Torte bis 10.3."
                cuts = [_cut_step(half, now) for half in halves]
                if len(cuts) == 1 or not all(cut.text and isinstance(cut.day, Day) for cut in cuts):
                    halves, cuts = [piece], [_cut_step(piece, now)]
                for half, cut in zip(halves, cuts, strict=True):
                    found.append(_Own(cut.text or half, cut.day, piece is not pieces[-1]))
    return found


def _with_days(steps: list[_Own]) -> tuple[list[_Own], bool]:
    """In "Brot, Käse kaufen bis 5.3." the day at the end is for all of the list. If it cannot be told how far a day
    goes, the steps before it get an open one. And whether a day was taken over."""
    dated = [i for i, step in enumerate(steps) if step.day is not None]
    free = [i for i in range(len(steps)) if steps[i].day is None and steps[i].listed and _next_day(steps, i)]
    if not free:
        return steps, False
    whole = dated == [len(steps) - 1] and all(step.listed for step in steps[:-1])
    day = steps[-1].day if whole else DayAsk()
    return [replace(step, day=day) if i in free else step for i, step in enumerate(steps)], isinstance(day, Day)


def _next_day(steps: Sequence[_Own], i: int) -> bool:
    """Does the list that this step stands in go on to one with a day?"""
    while steps[i].listed and i + 1 < len(steps):
        i += 1
        if steps[i].day is not None:
            return True
    return False


def _written(steps: Iterable[_Own], now: int) -> str:
    """The steps as moss writes them into a command, so that they are read again as they are now."""
    said = []
    for step in steps:
        day = (
            ""
            if step.day is None
            else f" bis {_typed_day(step.day.day, now, step.text) if isinstance(step.day, Day) else GAP}"
        )
        said.append(f"{step.text}{day}")
    return "; ".join(said)


def _ask_day(day: Day | DayAsk | None, write: Callable[[str], str], now: int, about: str | None = None) -> _No:
    """The question for the day of a new plan or step. `write` makes the command with this day in it. `about`: the
    title of the plan whose number stands in it."""
    start = NOTHING_CHANGED if about is None else f"{NOTHING_CHANGED} Es geht um etwas zu {quote(about)}:"
    if isinstance(day, DayAsk) and day.options:
        ways = [write(_typed_day(one, now, write(GAP))) for one in day.options]
        return _No("\n".join([f"{start} Meinst du heute oder in einer Woche? Schreib eins davon:", *ways]))
    why = "Welcher Tag?"
    if day is not None:
        why = "Der Tag ist vorbei, ich lese ihn nicht, oder es sind mehrere."
    return _No(f"{start} {why} Schreib es noch einmal mit einem Tag: {write(GAP)}")


_NO_DAY_YET: Final = re.compile(r"(?:\s+(?:am|im|zum|vom|bis|den))+\s*\Z", re.IGNORECASE)  # "plane Fest am"
_PLEASE: Final = re.compile(r"\s*(?:(?:bitte|mal)\b[\s,]*)+(?=\w)", re.IGNORECASE)


def _for_me(text: str) -> tuple[str, bool]:
    """Does the parent want to keep this ("privat", "geheim", "nur für mich")? And the text without that in front. Every
    command that stores words of a parent asks here."""
    words = _words(text)
    private = bool({*words} & _PRIVATE) or re.search(r"\bnur fuer mich\b", " ".join(words)) is not None
    return _PRIVATE_FIRST.sub("", text), private


def _wished(got: Command, now: int) -> _Wish:
    """The plan in the words behind `plane`: the title with its day, and own steps behind a colon."""
    text, private = _for_me(got.text)
    text = text[m.end() :] if (m := _PLEASE.match(text)) else text
    _not_regular(text, now, private)
    head, lines = _head_and_steps(text, now)
    head = _NO_DAY_YET.sub("", head)
    spans = thinking.spans_in(head, _today(now))
    span = spans[0] if len(spans) == 1 else None
    if span is not None:  # "vom 7.8. bis 21.8.": the plan begins on the first day and has the last one too
        head = f"{head[: span.at[0]]} am {span.first:%d.%m.%Y} {head[span.at[1] :]}"
    cut = _cut_day(head, now)
    if not cut.text or GAP in cut.text:
        raise _No(f"{WHAT_TO_PLAN}: {_cmd('plane', text=GAP)}")
    if len(cut.text) > MAX_TITLE:
        raise _too_long_a_title()
    own, is_shared = _with_days(_own_steps(lines, now))
    if len(own) > memory.MAX_STEPS:
        raise _No(f"Das sind {len(own)} Schritte, höchstens {memory.MAX_STEPS} gehen. {NOTHING_CHANGED}")
    kept = [(_step_text(step.text), step.day) for step in own]
    title, first = _storable(cut.text), "privat " if private else ""

    def write(day: str, title: str = cut.text, steps: Sequence[_Own] = own) -> str:
        return _cmd("plane", text=f"{first}{title} am {day}{f': {_written(steps, now)}' if steps else ''}")

    if not isinstance(cut.day, Day):
        pair = _step_before(head, now) if isinstance(cut.day, DayAsk) else None
        if pair is not None and isinstance(pair[0].day, Day):
            way = write(_typed_day(pair[0].day.day, now, head), pair[0].text, [pair[1], *own])
            raise _No(
                f"Darin stehen zwei Tage. {NOTHING_CHANGED} Ist der zweite für einen Schritt, dann schreib: {way}"
            )
        raise _ask_day(cut.day, write, now)
    day, behind = _typed_day(cut.day.day, now, cut.text), cut.behind
    if span is not None:
        last = _typed_day(span.last, now, cut.text)
        day = f"{day} bis {last}"
    if (len(behind.split()) > 1 or behind[:1].isupper()) and (
        key(behind.split()[0]) not in _GOES_ON or _is_to_do(behind)
    ):
        step = _Own(behind, None, True)
        ways = [write(day, cut.text.removesuffix(behind).rstrip(" ,"), [step, *own]), write(day)]
        ask = (
            f"Ist {quote(_storable(behind))} ein Schritt oder ein Teil vom Titel? {NOTHING_CHANGED} Schreib eins davon:"
        )
        raise _No("\n".join([ask, *ways]))
    unread = [text for text, at in kept if isinstance(at, DayAsk)]
    if unread:
        raise _No(
            f"Bis wann ist das: {_quoted(unread)}? Den Tag lese ich nicht, oder er ist vorbei. {NOTHING_CHANGED} "
            f"Schreib es mit den Tagen: {write(day)}"
        )
    return _Wish(
        title,
        cut.day,
        private,
        tuple((text, at) for text, at in kept if not isinstance(at, DayAsk)),
        is_shared,
        None if span is None else span.last,
    )


def _storable(text: str) -> str:
    """The text as the store will keep it, so that it can be quoted before it is stored."""
    kept = plain(text)
    if kept is None:
        raise _No(f"Ein Zeichen darin kann ich nicht speichern. {NOTHING_CHANGED}")
    return kept


def _step_text(text: str) -> str:
    text = thinking.step_text(_storable(text))
    if len(text) > MAX_STEP:
        raise _too_long_a_step(text)
    return text


def _gift(
    conn: sqlite3.Connection,
    member_id: int,
    judge: Callable[[Sequence[privacy.Name]], Iterable[thinking.Receivers]],
) -> Literal["", "named", "unclear"]:
    """Is it about a present for a parent? The rule is the one of `thinking`. `unclear`: moss cannot tell."""
    try:
        names, _ = family.for_filter(conn, member_id)
    except ValueError:  # nobody can say how the parents are called
        return "unclear"
    found = [receivers for receivers in judge(names) if receivers is not None]
    if not found:
        return ""
    return "named" if all(found) else "unclear"


def _is_there(conn: sqlite3.Connection, member_id: int, plan: Plan, now: int, private: bool) -> int | None:
    """The number of the same plan, if it runs or waits already: the message came twice."""

    def parts(p: Plan) -> tuple[Any, ...]:
        return p.title, p.target_on, p.about, [(step.text, step.due_on) for step in p.steps]

    statuses: tuple[memory.Status, ...] = ("active", "proposed")
    for e in (e for status in statuses for e in memory.entries(conn, member_id, "plan", status)):
        if isinstance(e.content, Plan) and e.private is private and parts(e.content) == parts(plan):
            if e.status == "active" or confirm.can_answer(e, e.content, now):
                return e.id
    return None


def _suggest(
    conn: sqlite3.Connection,
    member_id: int,
    plan: Plan,
    now: int,
    *,
    private: bool,
    health: bool = False,
    gift: bool = False,
    extends: int | None = None,
) -> str:
    """Store a new proposal of this parent and show it. `gift`: moss itself makes it private, and says so."""
    number = _keep(conn, member_id, plan, now, private=private, health=health, gift=gift)
    if extends is not None:
        memory.set_marker(conn, f"extends-{number}", str(extends))
    shown = _show_proposal(conn, member_id, number, now)
    if shown is None:
        raise _No(ENTRY_FAILED_TEXT)
    return shown


def _keep(
    conn: sqlite3.Connection, member_id: int, plan: Plan, now: int, *, private: bool, health: bool, gift: bool
) -> int:
    """Store a new proposal of this parent, private too if it is a `gift`. Every text of it is judged here: does it
    stay on the device?"""
    there = _is_there(conn, member_id, plan, now, private or gift)
    if there is not None:
        raise _No(f"{quote(plan.title)} gibt es schon genau so. {NOTHING_CHANGED} Ansehen: {_cmd('zeig', there)}")
    health = health or _plan_has_to_stay(conn, member_id, plan)
    number = memory.propose(conn, plan, created_by=member_id, private=private or gift, health=health, now=now)
    if number is None:
        raise _No(ENTRY_FAILED_TEXT)
    if gift and not private:
        memory.set_marker(conn, f"guessed-{number}", "1")
    return number


def _plan_has_to_stay(conn: sqlite3.Connection, member_id: int, plan: Plan) -> bool:
    texts = ((f"{plan.title}\n{step.text}", step.due_on) for step in plan.steps)
    return any(_has_to_stay(conn, member_id, text, day, asks=False) for text, day in texts)


PREPARE: Final = "Vorbereiten: "  # begins the one step of a plan nobody has said more about
LEAD: Final = timedelta(weeks=4)  # so long before the day it lies


@dataclass(frozen=True, repr=False)
class _Made:
    """The plan the code makes of an order. `gift`: moss itself has to keep it private."""

    plan: Plan
    private: bool
    health: bool
    gift: bool
    hints: tuple[str, ...]


def _made(conn: sqlite3.Connection, member_id: int, got: Command, now: int) -> _Made:
    """`plane Geburtstag Mika am 14.3.: Ort buchen bis 22.1., Einladungen`, without Claude. Stores nothing."""
    wish, today = _wished(got, now), _today(now)
    title, target = wish.title, wish.day.day
    own = [text for text, _ in wish.steps]
    gift = _gift(
        conn,
        member_id,
        lambda names: [
            thinking.gift_for([title], names),
            # each pair once: `gift_beside` looks in both directions
            *(thinking.gift_beside(text, [title], names, own[:i]) for i, text in enumerate(own)),
            thinking.gift_for_the_day([title, *own], names),
        ],
    )
    health = _has_to_stay(conn, member_id, got.text, target)
    steps = [Step(text, day.day if day else target, day is not None, "open") for text, day in wish.steps]
    if not steps and _is_about_health(
        conn, member_id, got.text, target
    ):  # a day at the doctor needs no preparation of its own
        steps = [Step(title, target, True, "open")]
    elif not steps:
        steps = [Step(f"{PREPARE}{title}", max(target - LEAD, min(today + SOON, target)), False, "open")]
    plan = Plan(title, "occasion", title, target, wish.end, True, "person", tuple(steps))
    late = [line for step in steps for line in _too_late(quote(step.text), step.due_on, plan, today)]
    clocks = [day for day in (wish.day, *(day for _, day in wish.steps)) if day is not None and day.clock]
    hints = [*late, *(_no_clock(clocks[0], now) if clocks else [])]
    if wish.is_shared:
        hints.append(f"{_day(steps[-1].due_on, today)} habe ich für alle {len(steps)} Schritte genommen.")
    return _Made(plan, wish.private, health, gift != "", tuple(hints))


def _plan_new(conn: sqlite3.Connection, member_id: int, got: Command, now: int, first: str = BY_MYSELF) -> str:
    """The plan of the code, stored and shown. `first` tells why, but not for something that never goes to Claude."""
    made = _made(conn, member_id, got, now)
    shown = _suggest(conn, member_id, made.plan, now, private=made.private, health=made.health, gift=made.gift)
    steps, stored = made.plan.steps, _state(member_id).shown
    ask = []
    if len(steps) == 1 and steps[0].text.startswith(PREPARE) and stored is not None:
        ask = [(f"Was gehört alles zu {quote(made.plan.title)}? Schreib: {_cmd('dazu', stored.number, text=GAP)}")]
    return below("\n".join(made.hints), "" if made.health else first, shown, "\n".join(ask))


NEED_DAYS: Final = timedelta(days=7)  # "etwa in einer Woche"


UNREAD_DAY_TEXT: Final = "Den Tag konnte ich nicht lesen, darum rechne ich mit etwa einer Woche."
STAYS_TEXT: Final = "Das bleibt auch nach deinem Ja nur für dich."
_FOR_THE_DAY: Final = (  # "ein Kuchen für Samstag" is due then, as with "am"
    (re.compile(r"\bfür (?=(?:über)?morgen\b|heute\b)", re.IGNORECASE), ""),
    (re.compile(rf"\bfür (?:den |diesen )?(?=(?:{'|'.join(parse._WEEKDAYS)})\b|\d{{1,2}}\.)", re.IGNORECASE), "am "),
    (re.compile(r"\b(?:bis )?(?:zum|fürs|für das|am|übers) wochenende\b", re.IGNORECASE), "am Samstag"),
)
_SEASON: Final = re.compile(r"\b(?:im|zum|für den|bis zum) (?:frühling|frühjahr|sommer|herbst|winter)\b", re.IGNORECASE)


_MONTH_ALONE: Final = re.compile(rf"\b(?:im|bis|ab|anfang|mitte|ende) (?:{_MONTH_WORD})\b", re.IGNORECASE)
_WHAT_FOR: Final = re.compile(r"\b(?:für|fürs|zum|zur)\b", re.IGNORECASE)
_IS_THE_DAY: Final = re.compile(r"^(?:ist|sind|hat|haben|habe|hab)\b(?: (?:wir|ich)\b)? ?", re.IGNORECASE)


def _before(day: date, today: date) -> date:
    """When to have what a day needs: in a week, for a day far ahead `LEAD` before it, and never on that day."""
    return max(today, min(day - timedelta(days=1), max(day - LEAD, today + NEED_DAYS)))


def small_plan(
    conn: sqlite3.Connection,
    member_id: int,
    text: str,
    now: int,
    *,
    message: str,
    occasion: str = "",
    is_wish: bool = False,
) -> str | None:
    """A need in the parent's own words ("mika braucht neue hausschuhe") as a proposal with them as its only step. Only
    its writer sees it until the yes, and after that too if the whole `message` sounds like a present or a secret. None:
    moss cannot plan it from that: it is about health, too long, or its day is over.

    `occasion`: what else the message says about the day ("jonas wird am 19.3. 39"). `is_wish`: something to get or to
    do without a word of need. There a day of what it is for ("karten fürs theater am 20.3. besorgen") is the one of the
    plan, and the step comes before it.

    If it names a running plan of both, it is offered as a step of that one, by the same rule."""
    named = _for_a_plan(conn, member_id, text, message, now) if not occasion else False
    if isinstance(named, str):
        return named
    words, today = _for_me(text)[0], _today(now)
    is_mine = _for_me(message)[1]
    dated = words
    for form, instead in _FOR_THE_DAY:
        dated = form.sub(instead, dated)
    cut, label = _cut_day(dated, now), ""
    is_before = is_wish and isinstance(cut.day, Day) and _is_day_of_it(words)
    if occasion and cut.day is None:
        of_day = _cut_day(_for_me(occasion)[0], now)
        if isinstance(of_day.day, Day):
            label, is_before = _IS_THE_DAY.sub("", of_day.text), True
            cut = replace(cut, day=of_day.day)
    day = cut.day if isinstance(cut.day, Day) else None
    is_unread = cut.day is not None and day is None or _SEASON.search(words) is not None
    is_unread = is_unread or (day is None and _MONTH_ALONE.search(words) is not None)
    written = cut.text if day is not None or cut.day is None else words.strip(" \t,.;:-–")
    target = today + NEED_DAYS if day is None else day.day
    if not written or len(written) > MAX_TITLE or GAP in written or target < today:
        return None
    if _has_to_stay(conn, member_id, "\n".join(filter(None, (words, occasion))), target):
        return None
    title = f"{label}: {written}" if label and len(label) + len(written) + 2 <= MAX_TITLE else written
    due = _before(target, today) if is_before else target
    hints = [UNREAD_DAY_TEXT] if is_unread else []
    plan = _one_step(title, target, day is not None, Step(written, due, day is not None and not is_before, "open"))
    return _offer_small(
        conn,
        member_id,
        plan,
        now,
        words,
        hints,
        is_mine=is_mine,
        stays=named or stays_private(conn, member_id, message),
    )


def _is_day_of_it(words: str) -> bool:
    """ "karten fürs theater am 20.3." and "karten für samstag", but not "am samstag karten fürs theater" and not
    "bis zum 20.3."."""
    if "bis" in _words(words):
        return False
    what, at = _WHAT_FOR.search(words), _DAY_IN_WORDS.search(words)
    is_behind = what is not None and at is not None and what.start() < at.start()
    return is_behind or _FOR_A_DAY.search(words) is not None


_A_DAY: Final = rf"(?:\d{{1,2}}\.|(?:{'|'.join(parse._WEEKDAYS)}|(?:über)?morgen)\b)"
_DAY_IN_WORDS: Final = re.compile(rf"\b(?:am|an dem|den) {_A_DAY}", re.IGNORECASE)
_FOR_A_DAY: Final = re.compile(rf"\b(?:für|zum) (?:den |diesen )?{_A_DAY}", re.IGNORECASE)


def day_in(text: str, now: int) -> date | None:
    """The one day this sentence names, beside whatever else it says. None: no day, more than one or an unclear one."""
    found = _cut_day(text, now).day
    return found.day if isinstance(found, Day) else None


def names_day(text: str, now: int) -> bool:
    return day_in(text, now) is not None


def _one_step(title: str, target: date, is_fixed: bool, step: Step) -> Plan:
    return Plan(title, "occasion", title, target, None, is_fixed, "person", (step,))


def _offer_small(
    conn: sqlite3.Connection,
    member_id: int,
    plan: Plan,
    now: int,
    words: str,
    hints: Sequence[str],
    *,
    is_mine: bool,
    stays: bool = True,
    health: bool = False,
    extends: int | None = None,
) -> str:
    """Only its writer sees it before the yes, with `stays` or `is_mine` after it too. `is_mine`: they want it so."""
    try:
        _not_regular(words, now, is_mine)
        title = _storable(plan.title)
        occasion = title if extends is None else plan.occasion
        steps = tuple(replace(one, text=_storable(one.text)) for one in plan.steps)
        plan = replace(plan, title=title, occasion=occasion, steps=steps)
        if not is_mine and (there := _is_there(conn, member_id, plan, now, private=False)) is not None:
            raise _No(f"{quote(title)} gibt es schon genau so. {NOTHING_CHANGED} Ansehen: {_cmd('zeig', there)}")
        number = _keep(conn, member_id, plan, now, private=True, health=health, gift=False)
        if not is_mine:
            memory.set_marker(conn, f"guessed-{number}", memory.STAYS if stays else memory.BY_YES)
        if extends is not None:
            memory.set_marker(conn, f"extends-{number}", str(extends))
        shown = _show_proposal(conn, member_id, number, now)
        if shown is None:
            raise _No(ENTRY_FAILED_TEXT)
        said = below("\n".join(hints), shown, STAYS_TEXT if is_mine else "")
    except _No as no:
        said = no.reply
    return _said(member_id, now, said)


# ---- "in 6 Monaten" ----

_IN_A_WHILE: Final = re.compile(
    r"\b(?:so )?in (?:etwa |ca\.? |circa |ungefähr |rund )?(?:(?P<half>(?:einem |nem |'nem )?halben jahr)"
    rf"|(?P<count>\d{{1,2}}|einem|'?nem|{'|'.join(_HOW_MANY)}) (?P<unit>tagen|wochen?|monat(?:en)?|jahr(?:en)?))\b",
    re.IGNORECASE,
)
_KEEP_IN_MIND: Final = re.compile(
    r"[\s,;.]*\b(?:bitte )?(?:merke? (?:es )?dir(?: das| es)?|(?:das )?(?:bitte )?(?:merken|nicht vergessen)"
    r"|vergiss (?:das|es) nicht|denke? (?:bitte )?(?:dran|daran)|erinnere? mich(?: dran| daran)?)(?: bitte)?\b"
    r"[\s,;.!]*",
    re.IGNORECASE,
)
_ASK_FOR_ONE: Final = "Termin machen: "


def _after_a_while(m: re.Match[str], today: date) -> date | None:
    months = 6
    if m["half"] is None:
        typed, unit = m["count"].lower().lstrip("'"), m["unit"].lower()
        count = int(typed) if typed.isdecimal() else 1 if typed in ("einem", "nem") else _HOW_MANY[typed]
        if count == 0:
            return None
        if unit.startswith(("tag", "woche")):
            return today + timedelta(days=count if unit.startswith("tag") else 7 * count)
        months = count * (12 if unit.startswith("jahr") else 1)
    year, month = divmod(today.month - 1 + months, 12)
    for day in range(today.day, 27, -1):  # "in einem Monat" on 31 January
        with suppress(ValueError):
            return date(today.year + year, month + 1, day)
    return date(today.year + year, month + 1, min(today.day, 28))


def in_a_while(conn: sqlite3.Connection, member_id: int, text: str, now: int) -> str | None:
    """ "nächster zahnarzt in 6 monaten, merk dir das" as a proposal around that day, read by the code alone. It is
    about health, so only its writer reads it, and nothing of it goes to Claude. None: no such distance, or nothing
    beside it."""
    found, today = _IN_A_WHILE.search(text), _today(now)
    if found is None or _IN_A_WHILE.search(text, found.end()) is not None:
        return None
    day = _after_a_while(found, today)
    left = f"{text[: found.start()].rstrip(' ,')} {text[found.end() :].lstrip(' ,')}"
    title = " ".join(_KEEP_IN_MIND.sub(" ", _for_me(left)[0]).split()).strip(" ,.;:-–!")
    if day is None or not _words(title) or len(title) + len(_ASK_FOR_ONE) > MAX_TITLE or GAP in title:
        return None
    is_far = day - today >= 2 * LEAD  # then there is time to ask for an appointment
    step = Step(f"{_ASK_FOR_ONE}{title}" if is_far else title, day - LEAD if is_far else day, False, "open")
    return _offer_small(conn, member_id, _one_step(title, day, False, step), now, text, (), is_mine=True, health=True)


# ---- what a running plan needs ----

WHICH_PLAN_TEXT: Final = "Wozu gehört das? Schreib: {ways}. Das lest ihr dann beide."


def _shared_plans(conn: sqlite3.Connection, member_id: int, today: date) -> list[tuple[memory.Entry, Plan]]:
    """The running plans of both parents that are not over. What extends one is a part of it, and not named itself."""
    return [
        (one, one.content)
        for one in memory.entries(conn, member_id, "plan", "active")
        if isinstance(one.content, Plan) and not one.private and not one.health and one.content.kind != "checkup"
        if last_day(one.content) >= today and memory.marker(conn, f"extends-{one.id}") is None
    ]


def _what_for(conn: sqlite3.Connection, member_id: int, text: str) -> list[tuple[tuple[int, int], frozenset[str]]]:
    """Where a text says what something is for, and the words of that: "für mikas geburtstag" is mika and geburtstag."""
    facts = [one.content for one in memory.entries(conn, member_id, "fact", "active")]
    people = {key(w) for f in facts if isinstance(f, Fact) for name in (f.name, *f.nicknames) for w in name.split()}
    found = []
    for m in _WHAT_FOR.finditer(text):
        words, whose, thing, end = list(_WORD.finditer(text, m.end())), set[str](), "", m.end()
        for n, word in enumerate(words[:6]):
            if text[end : word.start()].strip():
                break  # behind a comma
            said = key(word[0])
            name = next((one for one in (said, said.removesuffix("s")) if one in people), None)
            if name is not None:
                whose.add(name)
            elif thing:
                if said == "von" and n + 1 < len(words):
                    end = word.end()
                    continue
                break
            elif said not in _BEFORE_A_THING:
                thing = "" if said in _PLACES else said  # "für die kita" says where, and names no plan
                if not thing:
                    break
            end = word.end()
        # "zum Geburtstag" says not whose, and it may be the one of a parent
        if len(thing) >= 4 and (whose or not (thing.startswith("geburtstag") or thinking.PRESENT_DAYS.match(thing))):
            found.append(((m.start(), end), frozenset({thing, *whose})))
    return found


_PLACES: Final = _set("kita kindergarten schule hort krippe")
_BEFORE_A_THING: Final = _set(
    "den die das der dem unser unsere unseren unserem unserer mein meine meinen meinem meiner"
)


def _day_for(plan: Plan, wanted: Iterable[str], today: date) -> date:
    """The day of what is named: the 13th for the "Flohmarkt" of "Schließtag am 8. März und Flohmarkt am 13. März"."""
    for part in re.split(r",|;|\bund\b", plan.title):
        days = thinking.days_in(part, plan.target_on)
        if len(days) == 1 and _names_plan(part, wanted):
            return max(today, *days)
    return plan.target_on if plan.target_on >= today else last_day(plan)


def _names_plan(title: str, wanted: Iterable[str]) -> bool:
    typed = _words(title)
    return all(any(w.endswith(one) or w == f"{one}s" for w in typed) for one in wanted)


def _for_a_plan(conn: sqlite3.Connection, member_id: int, text: str, message: str, now: int) -> str | bool:
    """A need that names a running plan of both ("für mikas geburtstag") as a step of it, or the question which of them.
    False: it names none, or moss cannot read it as a step. True: it names one, but may be a present for a parent or a
    secret, so it stays with its writer."""
    today = _today(now)
    if _has_to_stay(conn, member_id, text):
        return False
    plans = _shared_plans(conn, member_id, today)
    for (start, end), wanted in _what_for(conn, member_id, text):
        fits = [(entry, plan) for entry, plan in plans if _names_plan(plan.title, wanted)]
        if not fits:
            continue
        if not all(_is_open_talk(conn, member_id, entry, plan, message) for entry, plan in fits):
            return True
        rest = " ".join(f"{text[:start].rstrip()} {text[end:].lstrip()}".split()).strip(" ,.;")
        # for whom a present is stays in the text
        is_whole = len(_words(rest)) < 2 or thinking.is_about_a_present(thinking.Reader(()).read(text))
        need = text if is_whole else rest
        if len(fits) > 1:
            ways = " oder ".join(f"{_cmd('dazu', entry.id, text=need)} ({quote(plan.title)})" for entry, plan in fits)
            return _said(member_id, now, WHICH_PLAN_TEXT.format(ways=ways))
        [(entry, plan)] = fits
        try:
            more = _addition(conn, member_id, Command("dazu", (entry.id,), need), now)
        except _No:  # above all a day that moss cannot read
            return False
        step = more.step
        if not step.due_fixed:
            step = replace(step, due_on=_before(_day_for(plan, wanted, today), today))
        if step.text in _read_together(conn, member_id, entry, plan):
            return _said(member_id, now, f"{quote(step.text)} steht schon in {quote(plan.title)}. {NOTHING_CHANGED}")
        content = replace(_beside(plan, step, today), title=thinking.extension_title(plan.title))
        hints = [f"{quote(plan.title)} läuft schon, darum ein eigener Vorschlag:"]
        hints += [*_too_late(quote(step.text), step.due_on, plan, today), *_no_clock(more.read, now)]
        return _offer_small(conn, member_id, content, now, need, hints, is_mine=False, stays=False, extends=entry.id)
    return False


def _is_open_talk(
    conn: sqlite3.Connection,
    member_id: int,
    entry: memory.Entry,
    plan: Plan,
    message: str,
    *,
    is_news: bool = False,
) -> bool:
    """May the other parent read this message beside this plan? In doubt no. The birthday of a child is no secret.
    `is_news`: as in `_may_mean_a_parent`."""
    folded, beside = thinking._fold(message), message
    if _for_me(message)[1] or asks_for_silence(message) or thinking._SECRET.search(folded):
        return False
    if _HIM_OR_HER.search(folded) or any(_ROUND_BIRTHDAY.search(one) for one in (folded, thinking._fold(plan.title))):
        return False
    for (start, end), wanted in reversed(_what_for(conn, member_id, message)):
        if _names_plan(plan.title, wanted):
            beside = f"{beside[:start]} {beside[end:]}"
    if thinking.PRESENT_DAYS.search(thinking._fold(beside)) or thinking.is_birthday(beside):
        return False  # "das ist ja auch sein geburtstag"
    try:
        names, _ = family.for_filter(conn, member_id)
    except ValueError:
        return False
    if _may_mean_a_parent(thinking.Reader(names), beside, is_news=is_news):
        return False
    mine = _first_name(conn, member_id, member_id)
    parents = thinking.Reader(names).read(message, plan.title).parents()
    if any(not who or any(one.name.split()[0] != mine for one in who) for who in parents):
        return False
    return not _gift(conn, member_id, lambda some: [thinking.gift_for([message], some)]) and not _gift_in(
        conn, member_id, entry, plan, [(message, None)]
    )


_QUIET: Final = re.compile(  # beside the words of `thinking._SECRET`
    r"vertraulich|diskret|anonym|stillschweig|\bpss+t|\bpsch+t|\bnur ich\b"
    r"|\b(?:unter|zwischen) uns\b|\bunter (?:vier|4) augen\b"
    r"|\b(?:sag|erzaehl)\w* (?:\S+ ){0,3}(?:keine[rm]|niemand\w*)\b|\bbehalt\w* (?:\S+ ){0,3}fuer (?:dich|mich|uns)\b"
    r"|\b(?:kein(?:e[rnm]?)?|niemand\w*|nicht (?:jeder|alle)) (?:\S+ ){0,4}"
    r"(?:wissen|weiss|erfahren|erfaehrt|sehen|sieht|be?merk\w*|merk(?:en|t)|mitbek\w*|mitkrieg\w*|ahn(?:en|t)"
    r"|(?:weiter)?sagen|(?:weiter)?erzaehl\w*)\b"
    r"|\bohne dass (?:\S+ ){1,4}(?:be?merk\w*|merk(?:en|t)|weiss|wissen|erfaehrt|erfahren|sieht|sehen|mitbek\w*"
    r"|mitkrieg\w*)\b"
    # whoever it is that shall not hear of it: "erzähl jonas nichts davon", "das soll mama nicht lesen"
    r"|\b(?:erzaehl|erzahl|verrat|petz|plauder)\w* (?:\S+ ){0,4}nichts?\b"
    r"|\b(?:muss|soll\w*|darf|braucht?) (?:\S+ ){1,3}nichts? (?:\S+ )?(?:hoeren|lesen)\b"
    r"|\bgeht (?:\S+ ){0,2}nur mich\b|\bgeht (?:\S+ ){1,3}nichts an\b"
    r"|\bnicht fuer (?:ihn|(?:den |meinen )?(?:mann|papa)|(?:die |meine )?(?:frau|mama))\b"
)
_ALSO_PRIVATE: Final = _set("private privates privater privaten")
_COLON_OF_A_HEAD: Final = re.compile(r":(?!\d\d)")
_MOST_IN_A_HEAD: Final = 4
_ROUND_BIRTHDAY: Final = re.compile(  # no day of a month has such a number
    r"\b(?:zum|zu \w+em|fuer (?:den|\w+en)) "
    r"(?:(?:[4-9]0|100)\b(?! ?(?:mal|prozent|euro|cent|%|meter|km|kg|liter|cm|minuten))"
    r"|(?:vierzig|fuenfzig|sechzig|siebzig|achtzig|neunzig|hundert)sten\b(?! mal))"
)
_HIM_OR_HER: Final = re.compile(
    r"\bfuer (?:ihn|sie|(?:die|meine) frau|(?:den|meinen) mann)\b|\bwuensch\w* (?:\S+ )?(?:er|sie) sich\b"
    r"|\b(?:er|sie) (?:\S+ ){0,2}sich (?:\S+ ){0,3}(?:ge)?wuensch"
    r"|\b(?:hat|hatte) (?:er|sie) sich (?:\S+ ){0,3}gewuenscht\b"
)
_SOMEBODY: Final = re.compile(  # whom the word can mean without being on the list
    r"\b(?:kind(?:er|ern|es)?|sohn\w*|toechter\w*|tochter\w*|baby\w*|junge[ns]?|maedchen|bruder\w*|schwester\w*"
    r"|oma|opa|omi|opi|tante|onkel|nachbar\w*|freund\w*|lehrer\w*|erzieher\w*|hund\w*|katze\w*|kater\w*)\b"
)


def _is_meant_private(text: str) -> bool:
    """ "private Erinnerung: …", "…, privt": a form of "privat", or that word with one wrong letter, but only where such
    a word is said about the message: in front, before a colon or at the end. "die private Krankenkasse" is a thing."""
    words = _words(text)
    head, *behind = _COLON_OF_A_HEAD.split(text, maxsplit=1)
    front = _words(head) if behind else []
    said = {*words[:1], *words[-1:], *(front if len(front) <= _MOST_IN_A_HEAD else ())}
    slips = (one for one in said if privacy._is_near("privat", one, 1))
    return bool(said & _ALSO_PRIVATE) or any(slips)


def asks_for_silence(text: str) -> bool:
    """ "bitte vertraulich", "das soll keiner wissen", "private Erinnerung: …"."""
    return _QUIET.search(thinking._fold(text)) is not None or _is_meant_private(text)


def is_to_keep(text: str, others: Iterable[str] = ()) -> bool:
    """Does the parent say that this is private: "nur für mich", "das soll keiner wissen", "sag jonas nichts"?
    `others`: how the other parent is called, for "nicht für jonas"."""
    folded = thinking._fold(text)
    if _for_me(text)[1] or asks_for_silence(text) or thinking._SECRET.search(folded):
        return True
    return any(re.search(rf"\bnicht fuer {re.escape(thinking._fold(one))}\b", folded) for one in others)


def called(conn: sqlite3.Connection, member_id: int) -> list[str]:
    """How the other parent is called."""
    return [name for who, name in _names(conn, member_id).items() if who != member_id]


def stays_private(conn: sqlite3.Connection, member_id: int, *texts: str, judged: str = "") -> bool:
    """Could the other parent learn of a present or a secret from this? In doubt yes: sharing it is one command, and
    nothing takes it back. So one word for a present, its day or a secret is enough, or that a parent is named.

    "für ihn" counts if nobody else is named whom it could mean. `judged`: a text that was read with its whole message
    before, where somebody was."""
    if any(
        _for_me(text)[1] or asks_for_silence(text) or _ROUND_BIRTHDAY.search(thinking._fold(text)) for text in texts
    ):
        return True
    try:
        names, _ = family.for_filter(conn, member_id)
    except ValueError:  # nobody can say how the parents are called
        return True
    texts = tuple(text for text in texts if not _is_for_a_child(conn, member_id, names, text))
    if not texts:
        return False
    read = thinking.Reader(names).read(*texts)
    if (
        thinking.is_about_a_present(read)
        or thinking.PRESENT_DAYS.search(read.folded)
        or any(map(thinking.is_birthday, texts))
    ):
        return True
    is_open = any(_HIM_OR_HER.search(thinking._fold(text)) for text in texts if text != judged)
    if is_open and "N" not in read.kinds and not _SOMEBODY.search(read.folded):
        return True
    mine = _first_name(conn, member_id, member_id)
    return any(not who or any(one.name.split()[0] != mine for one in who) for who in read.parents())


_A_PRESENT: Final = re.compile(r"\b\w*(?:geschenk|gutschein|praesent)\w*")
_KIN: Final = re.compile(r"\w*kindergeburtstags?|neffen?|nichten?|cousin\w*|enkel\w*")


def _is_a_guest(reader: thinking.Reader, who: str) -> bool:
    """Is it somebody but a parent: whom moss knows, "oma", or a name that no list has? What begins like the name of a
    parent ("annchen") is none."""
    forms = {who, who.removesuffix("s")}
    if re.fullmatch(thinking._PARENT_WORDS, who) or any(one[:3] == who[:3] for one in reader.theirs):
        return False
    known = {word for name in reader.others for word in name.split()}
    return bool(forms & known) or any(one.fullmatch(who) for one in (_SOMEBODY, _KIN)) or _is_no_word(who)


def may_offer_both(conn: sqlite3.Connection, member_id: int, text: str, *, goes_on: bool = False) -> bool:
    """May moss ask whether the other parent shall read this? Not if it can be a secret or a present for them. It is
    asked, so unlike `stays_private` this lets a present for a guest whom moss does not know through: "Geschenk für
    Emil". `goes_on`: it is about a present that both know of, so it need not say for whom."""
    folded = thinking._fold(text)
    if is_to_keep(text, called(conn, member_id)) or _ONE_OF_US.search(_THEY.sub(" ", folded)):
        return False
    if not stays_private(conn, member_id, text):
        return True
    try:
        reader = thinking.Reader(family.for_filter(conn, member_id)[0])
    except ValueError:
        return False
    whom = [found["who"] for found in _BEHIND_FOR.finditer(folded)]
    whom += [who for who in re.findall(r"\bund (\w+)", folded) if _is_no_word(who)]  # "für Emil und Annchen"
    if not all(_is_a_guest(reader, who) for who in whom) or not (whom or goes_on):
        return False
    rest = re.sub(rf"{_BEHIND_FOR.pattern}(?: (?:zum )?\w*geburtstag)?", " ", folded)
    return not stays_private(conn, member_id, _A_PRESENT.sub(" ", rest))


def _is_for_a_child(conn: sqlite3.Connection, member_id: int, names: Sequence[privacy.Name], text: str) -> bool:
    """Is it clearly a present for a child of the family ("geschenk für mikas geburtstag")? In doubt no."""
    kids, folded = "|".join(map(re.escape, _children(conn, member_id))), thinking._fold(text)
    if not kids or "G" not in thinking.Reader(names).read(text).kinds or _HIM_OR_HER.search(folded):
        return False
    rest = re.sub(rf"\bfuer (?:{kids})s?\b(?: \w*geburtstag\b)?", " ", folded)
    if rest == folded or thinking.PRESENT_DAYS.search(rest) or thinking.is_birthday(rest):
        return False
    return not _may_mean_a_parent(thinking.Reader(names), text) and thinking.gift_for([text], names) is None


def _goes_to_both(conn: sqlite3.Connection, member_id: int, found: memory.Entry) -> bool:
    """Do both parents see this proposal after the yes of its writer? What was added since counts too, and an answer to
    a question was only for the writer."""
    plan = found.content
    if memory.marker(conn, f"guessed-{found.id}") != memory.BY_YES or not isinstance(plan, Plan):
        return False
    if thinking.is_ill(conn, member_id, found):
        return False
    if found.id in _answers(conn, member_id) or found.id in keep.answers(conn, member_id):
        return False
    new = (*(step.text for step in plan.steps), *plan.questions, plan.note or "")
    if (link := memory.marker(conn, f"extends-{found.id}")) is not None:
        first = memory.entry(conn, member_id, int(link))
        if first is None or first.private or not isinstance(first.content, Plan):
            return False
        if thinking.is_ill(conn, member_id, first):
            return False
        return all(_is_open_talk(conn, member_id, first, first.content, one) for one in new if one)
    texts = (plan.title, *new)
    return not stays_private(conn, member_id, *texts, judged=plan.title)


def _to_both(conn: sqlite3.Connection, member_id: int, number: int, now: int) -> int:
    """The new number of a proposal that both may read from now on."""
    with memory._transaction(conn):
        if memory.marker(conn, f"guessed-{number}") in (memory.BY_YES, memory.STAYS):
            memory.set_marker(conn, f"guessed-{number}", "1")  # what `memory.share` knows
        return memory.share(conn, member_id, number, now)


def before_yes(conn: sqlite3.Connection, member_id: int, text: str, now: int) -> str:
    """The message as `confirm.answer` shall read it. A `ja 15` to a need shows it to both parents first, and that gives
    it a new number. Every other message stays as it is."""
    number = confirm.yes_to(text)
    found = None if number is None else memory.entry(conn, member_id, number)
    if found is None or not isinstance(found.content, Plan) or not _goes_to_both(conn, member_id, found):
        return text
    is_read = found.id in memory.marks(conn, member_id, "shown")
    if not is_read or not confirm.can_answer(found, found.content, now) or not memory.is_active_member(conn, member_id):
        return text
    new = _to_both(conn, member_id, found.id, now)
    memory.set_marker(conn, f"shown-{member_id}-{new}", _today(now).isoformat())
    return f"ja {new}"


_GUESTS: Final = (  # "unsere 2 Kinder" are no guests
    r"(?<!\bunsere )(?<!\bdie )(?<!\bmeine )(?:\d{1,2}|"
    + "|".join(_HOW_MANY)
    + r") (?:\w+ )?(?:kinder|gaeste|leute|personen|erwachsene|familien)\b"
)
_IS_OURS: Final = re.compile(r"\bbei uns\b")
_FROM_TO: Final = re.compile(r"\b\d{1,2}(?: \d\d)? bis \d{1,2}(?: \d\d)? uhr\b")
_AT_OURS: Final = re.compile(r"(?:ja |also |wir feiern )?bei uns(?: (?:daheim|zuhause|zu hause|im garten))?")
_IS_COUNTED: Final = re.compile(rf"\b{_GUESTS}")
_COMES_OR_NOT: Final = re.compile(
    r"\b(?:kommt|kommen)\b.*\b(?:auch|mit|nicht|doch|dazu)\b"
    r"|\b(?:kann|koennen) (?:leider |doch |auch )*nicht(?: (?:mit)?kommen| dabei sein)?$"
    r"|\b(?:ab|zu)gesagt\b|\bsag(?:t|en) (?:\w+ )?(?:ab|zu)\b|\bist (?:auch |nicht |doch )*dabei\b"
)


def is_about_a_party(text: str) -> bool:
    """How many come: "8 Kinder, bei uns daheim, 15 bis 18 Uhr". A time counts only beside a place: "bei uns, 15 bis 18
    Uhr", but not "die Kita hat von 8 bis 12 Uhr auf"."""
    plain = " ".join(_words(text))
    is_there = _FROM_TO.search(plain) is not None and _IS_OURS.search(plain) is not None
    return _IS_COUNTED.search(plain) is not None or (is_there and "ich" not in plain.split())


def is_beside_guests(text: str) -> bool:
    """A part of such a message: "bei uns daheim", "15 bis 18 uhr"."""
    plain = " ".join(_words(text))
    return is_about_a_party(text) or _AT_OURS.fullmatch(plain) is not None or _FROM_TO.fullmatch(plain) is not None


def _children(conn: sqlite3.Connection, member_id: int) -> set[str]:
    facts = [one.content for one in memory.entries(conn, member_id, "fact", "active")]
    kids = [one for one in facts if isinstance(one, Fact) and one.kind == "person" and one.role == "child"]
    return {key(name.split()[0]) for one in kids for name in (one.name, *one.nicknames) if name.split()}


def _is_somebody(conn: sqlite3.Connection, member_id: int, text: str) -> bool:
    """Does it begin with a guest ("paul", "oma hilde")? The parents and their children are none, and "der klempner" and
    "das paket" neither."""
    try:
        names, _ = family.for_filter(conn, member_id)
    except ValueError:
        return False
    first = [w for w in _WORD.findall(text) if key(w) not in _set("und aber ach ok ja der die")][:1]
    if not first or thinking.Reader(names).read(first[0]).parents():
        return False
    typed = key(first[0])
    if typed in _children(conn, member_id):
        return False
    return (
        _SOMEBODY.fullmatch(typed) is not None
        or any(typed == w for one in thinking.Reader(names).others for w in one.split())
        or _is_no_word(first[0])
    )


def tells_news(conn: sqlite3.Connection, member_id: int, text: str) -> bool:
    """Could it be news for a plan: how many come, when and where, or that somebody comes or not?"""
    if is_about_a_party(text):
        return True
    comes = any(_COMES_OR_NOT.search(" ".join(_words(one))) for one in _clauses(text))
    return comes and _is_somebody(conn, member_id, text)


def _clauses(text: str) -> list[str]:
    return re.split(r"[,;!]|(?<!\d)\.", text)


def _is_about_a_guest(conn: sqlite3.Connection, member_id: int, clause: str) -> bool:
    return _COMES_OR_NOT.search(" ".join(_words(clause))) is not None and _is_somebody(conn, member_id, clause)


_BARE_DAY: Final = re.compile(r"\b(?:am|den|zum) (\d{1,2})\.(?!\s*\d)", re.IGNORECASE)
_WEEKDAY_IN: Final = re.compile(rf"\b(?:{'|'.join(parse._WEEKDAYS)})\b", re.IGNORECASE)
_NEAR_DAY: Final = re.compile(r"\b(heute?|übermorgen|morgen)\b", re.IGNORECASE)


def _named_days(text: str, today: date) -> tuple[frozenset[date], bool]:
    """The days in a text that somebody has only told, also "am 20." and "Samstag", and whether it names any."""
    found = {*thinking.days_in(text, today)}
    is_any = bool(found) or _VAGUE.search(text) is not None
    ahead = [today + timedelta(days=n) for n in range(31)]
    for m in () if found else _BARE_DAY.finditer(text):
        found |= {next((day for day in ahead if day.day == int(m[1])), today - timedelta(days=1))}
    for m in _WEEKDAY_IN.finditer(text):
        found |= {day for day in ahead[:7] if parse._WEEKDAYS[day.weekday()] == m[0].lower()}
    for m in _NEAR_DAY.finditer(text):
        found.add(today + timedelta(days={"heut": 0, "heute": 0, "morgen": 1}.get(m[1].lower(), 2)))
    return frozenset(found), is_any or bool(found)


def _asks_now(conn: sqlite3.Connection, member_id: int, today: date, now: int) -> dict[int, Plan]:
    """The plans and proposals for both whose questions moss has shown today, to whichever parent."""
    asked = {
        number
        for parent in _parents(conn, member_id)
        for number, day in memory.marks(conn, parent.id, "shown").items()
        if day == today.isoformat()
    }
    mine, found = memory.marks(conn, member_id, "shown"), dict[int, Plan]()
    for number in sorted(asked):
        entry = memory.entry(conn, member_id, number)
        if entry is None or entry.private or entry.health or not isinstance(entry.content, Plan):
            continue
        is_open = entry.status == "active" and bool(open_questions(conn, member_id, entry, today))
        if entry.status == "proposed":  # nobody hears here of a proposal that moss has not shown to them yet
            can_answer = confirm.can_answer(entry, entry.content, now)
            is_open = number in mine and can_answer and bool(entry.content.questions)
        if is_open:
            found[number] = entry.content
    return found


def _is_on(plan: Plan, day: date) -> bool:
    return plan.target_on <= day <= memory.last_day(plan) or day == last_day(plan)


BELONGS_TEXT: Final = "Wozu gehört das?"
ONE_OF_THEM_TEXT: Final = "Schreib 1 oder keins."
WHICH_ONE_TEXT: Final = "Welche Nummer meinst du? Nur eine, zum Beispiel 1, oder keins."
MOST_PLANS: Final = 4  # to choose from
_IS_A_FEAST: Final = re.compile(r"geburtstag|party|feier(?!tag|abend)|fest\b|taufe|hochzeit|jubilaeum")


def ask_where_it_belongs(conn: sqlite3.Connection, member_id: int, text: str, now: int) -> str | None:
    """ "8 Kinder, bei uns daheim": is it an answer to the one plan whose questions moss has shown today, or news for
    the one running plan of both that it can mean? With a day only a plan on that day, without one only a plan
    that still asks something. News is first about a feast, and up to `MOST_PLANS` plans are named to choose from.
    None: no such plan that this parent can read, or too many. Nothing is stored."""
    today = _today(now)
    found = _asks_now(conn, member_id, today, now)
    days, names_a_day = _named_days(text, today)
    if is_news := tells_news(conn, member_id, text):
        running = {entry.id: (entry, plan) for entry, plan in _shared_plans(conn, member_id, today)}
        if names_a_day:
            found |= {number: plan for number, (_, plan) in running.items()}
            found = {number: plan for number, plan in found.items() if any(_is_on(plan, day) for day in days)}
        else:
            found |= {n: plan for n, (entry, plan) in running.items() if open_questions(conn, member_id, entry, today)}
        feasts = {n: plan for n, plan in found.items() if _IS_A_FEAST.search(thinking._fold(plan.title))}
        found = feasts or found
    if not 1 <= len(found) <= (MOST_PLANS if is_news else 1):
        return None
    entries = {number: memory.entry(conn, member_id, number) for number in found}
    open_ones = [  # after the answer both read it
        (number, found[number])
        for number, entry in entries.items()
        if entry is not None and _is_open_talk(conn, member_id, entry, found[number], text, is_news=is_news)
    ]
    if not open_ones:
        return None
    open_ones.sort(key=lambda one: (one[1].target_on, one[0]))
    _asks_where(member_id, tuple(number for number, _ in open_ones), " ".join(text.split()), now)
    if len(open_ones) == 1:
        [(number, plan)] = open_ones
        return f"Gehört das zu {numbered(quote(plan.title), number)}?"
    lines = [f"{n} {quote(plan.title)}, {_day(plan.target_on, today)}" for n, (_, plan) in enumerate(open_ones, 1)]
    return "\n".join([BELONGS_TEXT, *lines, ONE_OF_THEM_TEXT])


def _asks_where(member_id: int, numbers: tuple[int, ...], message: str, now: int) -> None:
    end_talk(member_id)
    _state(member_id).here = _Last(now, belongs=(numbers, message))
    _state(member_id).asked = _Asked("other", now)


def ask_which_one(member_id: int, numbers: tuple[int, ...], message: str, now: int) -> str:
    """After an answer to the choice that is none of its numbers alone: the choice stays open."""
    _asks_where(member_id, numbers, message, now)
    return WHICH_ONE_TEXT


def asked_where(member_id: int, now: int) -> tuple[tuple[int, ...], str, int] | None:
    """The plans, the message and the time of that question, if it was the answer right before this message."""
    last = _state(member_id).before
    return (*last.belongs, last.at) if last.belongs is not None and 0 <= now - last.at <= TALK_SECONDS else None


def answer_to(conn: sqlite3.Connection, member_id: int, number: int, text: str, now: int) -> str:
    """After the yes, as `antwort 32: ...`."""
    try:
        said = _note_answer(conn, member_id, _current(number), text, None, now, frozenset())
    except _No as no:
        said = no.reply
    return _said(member_id, now, said)


def _is_a_step(conn: sqlite3.Connection, member_id: int, number: int) -> str | None:
    """The number of the plan, for a step where a plan was wanted. None too for a step this person may not see: it is
    answered like a number that never existed."""
    at = memory.find_step(conn, member_id, number)
    if at is None:
        return None
    return f"{number} ist ein Schritt. Der Plan dazu ist {quote(at[1].title)}, Nummer {at[0].id}."


def _plan_for(conn: sqlite3.Connection, member_id: int, number: int, now: int) -> tuple[memory.Entry, Plan]:
    """The plan or open proposal that gets a new step."""
    found = memory.entry(conn, member_id, number)
    if found is not None and isinstance(found.content, Plan):
        if found.status == "active" or confirm.can_answer(found, found.content, now):
            return found, found.content
        if found.status == "done":
            raise _No(f"{quote(found.content.title)} ist schon fertig. Neu geht es mit: {_cmd('plane', text=GAP)}")
    if (step := _is_a_step(conn, member_id, number)) is not None:
        raise _No(step)
    newer = _newer_number(conn, member_id, number, now)
    raise _No(f"Unter {number} finde ich keinen offenen Plan. {newer or SHOW_ALL}")


def _addition(conn: sqlite3.Connection, member_id: int, got: Command, now: int) -> _More:
    entry, plan = _plan_for(conn, member_id, got.numbers[0], now)
    text, private = _for_me(got.text)
    _not_regular(text, now, private or entry.private)
    if len(text) > _MAX_RAW_STEP:
        raise _too_long_a_step(text)
    cut, today = _cut_step(text, now), _today(now)
    if not cut.text:
        raise _No(f"Welcher Schritt soll dazu? Schreib ihn dahinter: {_cmd('dazu', entry.id, text=GAP)}")
    text = _step_text(cut.text)
    last = last_day(plan)
    if isinstance(cut.day, DayAsk) or (cut.day is None and last < today):
        first = "privat " if private else ""
        raise _ask_day(
            cut.day, lambda day: _cmd("dazu", entry.id, text=f"{first}{cut.text} bis {day}"), now, plan.title
        )
    # without a day of its own it belongs to the day of the plan
    read = cut.day or Day(plan.target_on if plan.target_on >= today else last)
    return _More(entry, plan, Step(text, read.day, cut.day is not None, "open"), read, private)


def _add(conn: sqlite3.Connection, member_id: int, got: Command, now: int) -> str:
    """`dazu 14: Kostüm abgeben bis 20.2.`"""
    return _with_step(conn, member_id, _addition(conn, member_id, got, now), now)


def _beside(plan: Plan, step: Step, today: date) -> Plan:
    """What a plan of its own takes over from the one it belongs to; never the kind of a check-up."""
    last = memory.last_day(plan)
    return replace(
        plan,
        kind="occasion" if plan.kind == "checkup" else plan.kind,
        origin="person",
        steps=(step,),
        questions=(),
        note=None,
        target_on=plan.target_on if last >= today else step.due_on,
        end_on=plan.end_on if last >= today else None,
    )


def _with_step(conn: sqlite3.Connection, member_id: int, more: _More, now: int) -> str:
    """A running plan stays as it is, so there the step becomes a proposal."""
    entry, plan, step, today = more.entry, more.plan, more.step, _today(now)
    hints = [*_too_late(quote(step.text), step.due_on, plan, today), *_no_clock(more.read, now)]
    alone = _beside(plan, step, today)
    others = _read_together(conn, member_id, entry, plan)
    gift = not entry.private and _gift(
        conn, member_id, lambda names: [thinking.gift_beside(step.text, [plan.title], names, others)]
    )
    if gift or (more.private and not entry.private):
        title = thinking.entry_title(step.text)
        own = replace(alone, title=title, occasion=title, kind="occasion", about=None, was_foreign=False)
        shown = _suggest(conn, member_id, own, now, private=more.private, health=entry.health, gift=bool(gift))
        what = "Du willst es für dich behalten" if more.private else "Das klingt nach einem Geschenk"
        why = f"{what}, und {entry.id} könnt ihr beide lesen. Darum ein eigener Vorschlag:"
        return below("\n".join(hints), why, shown)
    first, waits = _extended(conn, member_id, entry, plan, now)
    if any(
        (old.text, old.due_on, old.status) == (step.text, step.due_on, "open")
        for p in (plan, *([waits[1]] if waits is not None else []))
        for old in p.steps
    ):
        raise _No(f"{_dated([step], today)} steht schon in {quote(plan.title)}. {NOTHING_CHANGED}")
    if waits is not None:
        old, content = waits
        if more.private and _is_guessed(conn, old.id):  # from now on it is private because the parent wants it so
            memory.set_marker(conn, f"guessed-{old.id}", "0")
        elif more.private and _is_unjudged(conn, old.id):
            memory.let_wait(conn, member_id, old.id, (), alone=True)
        if len(content.steps) >= memory.MAX_STEPS:
            raise _No(f"Mehr als {memory.MAX_STEPS} Schritte gehen nicht. {NOTHING_CHANGED}")
        _, shown = _new_version(conn, member_id, old, content, {}, now, (step,))
        return below(f"Neu dabei: {_dated([step], today)}.", "\n".join(hints), shown)
    title = thinking.extension_title(plan.title)
    content = replace(alone, title=title)
    shown = _suggest(conn, member_id, content, now, private=entry.private, health=entry.health, extends=first)
    return below(f"{quote(plan.title)} läuft schon, darum ein eigener Vorschlag:", "\n".join(hints), shown)


def _extended(
    conn: sqlite3.Connection, member_id: int, entry: memory.Entry, plan: Plan, now: int
) -> tuple[int, tuple[memory.Entry, Plan] | None]:
    """The first plan that this one belongs to, and the open proposal that takes a new step for it, if there is one."""
    link = memory.marker(conn, f"extends-{entry.id}")
    first = entry.id if link is None else int(link)
    if entry.status == "proposed":
        return first, (entry, plan)
    for e in memory.entries(conn, member_id, "plan", "proposed"):
        if memory.marker(conn, f"extends-{e.id}") == str(first) and e.private == entry.private:
            if isinstance(e.content, Plan) and confirm.can_answer(e, e.content, now):
                return first, (e, e.content)
    return first, None


def _visit_after(
    conn: sqlite3.Connection, member_id: int, got: Command, now: int
) -> tuple[memory.Entry, Plan, Day | None]:
    """The plan after which an appointment follows, and its day (None: the command names none)."""
    last = _state(member_id).before
    number = got.numbers[0] if got.numbers else last.visit_for if 0 <= now - last.at <= NOTE_SECONDS else None
    if number is None:
        raise _No(
            "Zu welchem Plan? Schreib hinter folgetermin seine Nummer und einen Doppelpunkt. Oder plane "
            f"ihn neu: {_cmd('plane', text=f'Folgetermin am {GAP}')}"
        )
    found = memory.entry(conn, member_id, number)
    if found is None or not isinstance(found.content, Plan) or found.status not in ("active", "done"):
        step = _is_a_step(conn, member_id, number)
        raise _No(step or f"Unter {number} finde ich keinen Plan für einen Folgetermin. {SHOW_RUNNING}")
    if not got.text:
        return found, found.content, None
    day = read_day(got.text, now)
    if isinstance(day, DayAsk):
        raise _ask_day(day, lambda text: _cmd("folgetermin", found.id, text=text), now, found.content.title)
    return found, found.content, day


def _when_is_the_visit(entry: memory.Entry, before: Plan) -> str:
    ask = f"Wann ist er, zu {quote(before.title)}? Schreib den Tag dahinter"
    return f"{ask}: {_cmd('folgetermin', entry.id, text=GAP)}"


def _plan_visit(conn: sqlite3.Connection, member_id: int, got: Command, now: int) -> str:
    """`folgetermin 14: 12.5.` It inherits who may read it and the child, and is always health."""
    entry, before, day = _visit_after(conn, member_id, got, now)
    if day is None:
        raise _No(_when_is_the_visit(entry, before))
    title = thinking.entry_title(f"Folgetermin: {before.title}")
    steps = (Step("zum Folgetermin gehen", day.day, True, "open"),)
    plan = Plan(title, "occasion", title, day.day, None, True, "person", steps, about=before.about)
    plan = replace(plan, was_foreign=before.is_foreign)  # its title stands in this one
    shown = _suggest(conn, member_id, plan, now, private=entry.private, health=True)
    return below(*_no_clock(day, now), shown)


def _sharable(conn: sqlite3.Connection, member_id: int, number: int, now: int) -> memory.Entry:
    found = memory.entry(conn, member_id, number)
    if found is None or not isinstance(found.content, Plan):
        raise _No(_is_a_step(conn, member_id, number) or NO_SUCH_PROPOSAL)
    title = quote(found.content.title)
    if not found.private:
        raise _No(f"{title} könnt ihr schon beide lesen.")
    if not confirm.can_answer(found, found.content, now):
        raise _No(f"{title} ist kein offener Vorschlag mehr. {NOTHING_CHANGED}")
    if thinking.is_ill(conn, member_id, found):
        raise _No(f"{title} hat mit Gesundheit zu tun und bleibt nur für dich. {NOTHING_CHANGED}")
    if not (_is_guessed(conn, number) or _is_unjudged(conn, number)):
        raise _No(f"{title} sollte nur für dich sein. {NOTHING_CHANGED}")
    return found


def _share(conn: sqlite3.Connection, member_id: int, number: int, now: int) -> str:
    """`gemeinsam 17`: only for whoever has read in full what the other parent will read then."""
    found = _sharable(conn, member_id, number, now)
    if number not in memory.marks(conn, member_id, "shown"):
        return below(UNSEEN_TEXT, _show_proposal(conn, member_id, number, now))
    # they were for a plan nobody else reads, and Claude would make steps of them for both: `memory.share` drops them
    dropped = number in keep.answers(conn, member_id) or number in _answers(conn, member_id)
    new = _to_both(conn, member_id, found.id, now)
    # not in `renumbered`: the other parent must not learn that the old number was one
    shown = _show_proposal(conn, member_id, new, now)
    gone = " Was du dazu geantwortet hast, war nur für dich, das habe ich gestrichen." if dropped else ""
    return below(f"Das ist jetzt Vorschlag {new}, vorher {number}. Ihr könnt ihn beide lesen.{gone}", shown)


# ---- zeig --------------------------------------------------------------------------------------------------------


def _overview(conn: sqlite3.Connection, member_id: int, now: int) -> str:
    today = _today(now)
    lists: dict[str, list[tuple[memory.Entry, Plan]]] = {"Geplant": [], "Noch offen": []}
    for head, status in zip(lists, ("active", "proposed"), strict=True):
        for e in memory.entries(conn, member_id, "plan", status):
            if isinstance(e.content, Plan) and (status == "active" or confirm.can_answer(e, e.content, now)):
                lists[head].append((e, e.content))
    parts = []
    named = unmarked if sum(map(len, lists.values())) > 1 else quote  # one plan is no list
    for head, found in lists.items():
        found.sort(key=lambda at: (at[1].target_on, at[0].id))
        lines = [
            numbered(f"{_title(conn, member_id, p, today, named)}{', nur für dich' if e.private else ''}", e.id)
            for e, p in found
        ]
        if lines:
            parts.append(structure.Part(head, lines))
    if not parts and (others := chat_facts.waiting(conn, member_id, now)) is not None:  # facts, rhythms, stock, words
        return f"Gerade ist nichts geplant. {others}."
    if not parts:
        return "Gerade ist nichts geplant, und offen ist auch nichts."
    first = next(found for found in lists.values() if found)[0][0]
    how = f"Mehr dazu: {_cmd('zeig', first.id)}"
    if sum(len(part.lines) for part in parts) == 1:
        return f"{parts[0].heading}: {parts[0].lines[0]}\n{how}."
    return structure.message("", parts, how)


WAITS_HEAD: Final = "Diese Vorschläge warten noch auf deine Antwort"
WAITS_LINE: Final = "Ein Vorschlag wartet noch auf deine Antwort: {title}."
# No `ja` here: beside a bare title nobody knows what they agree to.
WAITS_PLAN: Final = "Mehr dazu: {show}. Nicht mehr nötig: {no}"
WAITS_OTHER: Final = "Was ich mir merken soll, zeigt: Was weißt du?"
MOST_WAITING: Final = 5


def waiting(conn: sqlite3.Connection, member_id: int, now: int) -> list[memory.Entry]:
    """The one source for what waits for the yes or no of this parent. Whoever answers what is open or due asks here
    before it says that there is nothing. Plans come first.

    Only what moss has shown to this parent, or named in a week: of anything else nobody hears here."""
    named = {n for n, day in memory.marks(conn, member_id, "announced").items() if day[:1].isdecimal()}
    known, found = named | memory.marks(conn, member_id, "shown").keys(), list[memory.Entry]()
    kinds: tuple[memory.Kind, ...] = ("plan", "fact", "rhythm", "stock")  # a word asks another question
    for entry in (e for kind in kinds for e in memory.entries(conn, member_id, kind, "proposed") if e.id in known):
        plan = entry.content
        if confirm.can_answer(entry, plan, now) if isinstance(plan, Plan) else memory.is_open(entry, now):
            found.append(entry)
    return found


def waiting_text(found: Sequence[memory.Entry]) -> str:
    """These of `waiting`, as a part of its own below an answer. Empty if there is none."""
    if not found:
        return ""
    is_list = len(found) > 1

    def title(entry: memory.Entry) -> str:
        text = memory.label(entry.content)
        if not isinstance(entry.content, Plan):
            return numbered(unmarked(text) if is_list else quote(text), entry.id)
        return numbered((in_a_list if is_list else in_a_sentence)(text, entry.content), entry.id)

    more, how = len(found) - MOST_WAITING, []
    if isinstance(first := found[0].content, Plan):
        show = _cmd("zeig") if more > 0 else _cmd("zeig", found[0].id)
        how.append(WAITS_PLAN.format(show=show, no=_cmd("nein", found[0].id)))
    if not isinstance(first, Plan) or not isinstance(found[-1].content, Plan):  # plans come first
        how.append(WAITS_OTHER)
    hint = ". ".join(how)
    if not is_list:
        return f"{WAITS_LINE.format(title=title(found[0]))}\n{hint}"
    lines = [title(entry) for entry in found[:MOST_WAITING]]
    if more > 0:
        lines.append(f"und {more} weitere")
    return structure.message("", [structure.Part(WAITS_HEAD, lines)], hint)


def nothing_waits(conn: sqlite3.Connection, member_id: int, now: int) -> str:
    """The reply to a receipt if no reminder waits for one."""
    waits = waiting_text(waiting(conn, member_id, now))
    return below(NO_ALARM_OPEN_TEXT, waits) if waits else NOTHING_OPEN_TEXT


def _newer_number(conn: sqlite3.Connection, member_id: int, number: int, now: int) -> str | None:
    """Where a proposal is that got a new number by a change. None too if this person may not see the new one."""
    latest = _current(number)
    if latest == number or not _has_text(memory.entry(conn, member_id, latest), now):
        return None
    return f"Der Vorschlag hat jetzt die Nummer {latest}. Ansehen: {_cmd('zeig', latest)}."


def _offered_rule(conn: sqlite3.Connection, member_id: int, number: int, now: int) -> str | None:
    """An open offer of a rule, as soon as this parent has got it: before that the number means nothing to them."""
    found = memory.entry(conn, member_id, number)
    is_offer = any(one.is_open and one.entry == number for one in keep.rule_offers(conn, now))
    if found is None or not is_offer or number not in memory.marks(conn, member_id, "shown"):
        return None
    return (
        f"Vorschlag für euch beide: {numbered(quote(memory.label(found.content)), number)}. Soll das eure "
        f"Regel sein? {_cmd('ja', number)} oder {_cmd('nein', number)}"
    )


def _nothing_to_show(
    conn: sqlite3.Connection, member_id: int, found: memory.Entry | None, number: int, now: int
) -> str:
    offered = _offered_rule(conn, member_id, number, now)
    if offered is not None:
        return offered
    if found is None or not isinstance(found.content, Plan):
        if (step := _is_a_step(conn, member_id, number)) is not None:
            return step
        newer = _newer_number(conn, member_id, number, now)
        return NOTHING_UNDER_TEXT.format(number=number) + (f" {newer}" if newer is not None else "")
    return f"{quote(found.content.title)} ist kein offener Vorschlag mehr."


def open_questions(
    conn: sqlite3.Connection, member_id: int, entry: memory.Entry, today: date
) -> tuple[tuple[str, str], ...]:
    """Letter and text of what a running plan still asks, as long as `antwort` takes an answer (`_plan_for_claude`)."""
    is_over = not isinstance(entry.content, Plan) or entry.content.target_on < today
    return () if entry.health or is_over else thinking.open_questions(conn, member_id, entry.id, today)


def _show(conn: sqlite3.Connection, member_id: int, number: int, now: int) -> str:
    """The whole plan or proposal with this number."""
    shown = _show_proposal(conn, member_id, number, now)
    if shown is not None:
        return shown
    found = memory.entry(conn, member_id, number)
    if found is None or not isinstance(found.content, Plan) or found.status not in ("active", "done"):
        return _nothing_to_show(conn, member_id, found, number, now)
    _end_free_answers(member_id)
    plan, today, names = found.content, _today(now), _names(conn, member_id)
    readers = "nur für dich" if found.private else "für euch beide"
    head = numbered(f"Plan {readers}: {_title(conn, member_id, plan, today)}", number)
    waits, moved = keep.waits(conn, member_id), _moved_line(conn, member_id, number, now)
    left = [step for step in plan.steps if step.status == "open"]
    steps = [
        _step_line(step, plan, member_id, today, names) + wait_text(waits.get(step.id or 0), today) for step in left
    ]
    closed = [
        numbered(in_a_list(step.text, plan) + (", gestrichen" if step.status == "dropped" else ""), step.id)
        for step in plan.steps
        if step.status != "open"
    ]
    guesses, questions = _guesses(conn, member_id, number), open_questions(conn, member_id, found, today)
    parts = [
        moved,
        structure.Part("Schritte", [numbered(line, step.id) for line, step in zip(steps, left, strict=True)]),
        structure.Part("Erledigt", closed),
        "" if plan.note is None else f"Notiz: {quote(plan.note)}",
        structure.Part(KNOWN_TEXT, _answer_lines(conn, member_id, found)),
        structure.Part("Noch offen", [f"{letter}) {quote(q)}{guesses.get(q, '')}" for letter, q in questions], ""),
        "" if left else "Der Plan ist fertig.",
    ]
    ways = ["Ändern geht mit erledigt, verschiebe, streiche oder ich und der Nummer"] if left else []
    if questions:
        ways.append(f"Antworten: {_cmd('antwort', number, text=f'{questions[0][0]}) {GAP}')}")
    return structure.message(head, filter(None, parts), ". ".join(ways))


# ---- a yes or no to a proposal -----------------------------------------------------------------------------------


def _which_proposal(conn: sqlite3.Connection, member_id: int, bare: Bare, now: int) -> str | None:
    """The answer to a yes or no without a number: only the command, and only for what this person has read in full.
    It stores no question: two impatient `ja` must not decide anything."""
    found = [memory.entry(conn, member_id, n) for n in sorted(memory.marks(conn, member_id, "shown"), reverse=True)]
    seen = [e for e in found if e is not None and isinstance(e.content, Plan) and confirm.can_answer(e, e.content, now)]
    if not seen:
        return None
    _talk_about(member_id, now)
    word: CommandWord = "ja" if bare.yes else "nein"
    which = "" if bare.yes else ", wenn du den ganzen Vorschlag meinst"
    talk = talk_with(member_id)
    one = (
        f"Meinst du nur Frage {talk.letters[0]}, dann schreib: {talk.letters[0]}: nein"
        if talk is not None and talk.letters
        else ""
    )
    also = [one] if one and not bare.yes and _is_running(talk, now) else []
    if len(seen) == 1 and not bare.yes and is_short(member_id, seen[0].id):
        return f"Soll ich das ganz weglassen? Dann schreib: {_cmd(word, seen[0].id)}. Sonst sag mir, was nicht passt."
    if len(seen) == 1:
        return "\n".join([f"Schreib bitte die Nummer dazu{which}: {_cmd(word, seen[0].id)}.", *also])
    lines = [f"{_cmd(word, e.id)}: {quote(memory.label(e.content))}" for e in seen[:MAX_HITS]]
    more = [f"Es gibt noch mehr. {SHOW_ALL}"] if len(seen) > MAX_HITS else []
    return structure.message(f"Schreib bitte die Nummer dazu{which}", [structure.Part("", lines), *more, *also])


WHO_AHEAD: Final = timedelta(days=21)  # a step later than that has time


def _who_does_it(conn: sqlite3.Connection, member_id: int, entry: memory.Entry, plan: Plan, now: int) -> str | None:
    """The question after the yes, only for the step that comes next. None if it has time, if somebody does it already,
    or if only one parent can."""
    ahead = sorted((step for step in plan.steps if step.status == "open"), key=lambda step: step.due_on)
    others = [p for p in _parents(conn, member_id) if p.active and p.id != member_id]
    if entry.private or not others or not ahead:
        return None
    step = ahead[0]
    if step.owner != "open" or step.id is None or step.due_on > _today(now) + WHO_AHEAD:
        return None
    _state(member_id).here = _Last(now, free=(step.id,))
    _talk_about(member_id, now, who=True)
    other = others[0].name or "der andere Elternteil"
    name = quote(_beginning(step.text))
    return f"Wer kümmert sich um {name}, du oder {other}? Sonst erinnere ich euch beide."


MOST_IN_A_QUESTION: Final = 60


def _beginning(text: str) -> str:
    """Enough of a step to know which one is meant, inside of a sentence. The whole one stands in the plan."""
    if len(text) <= MOST_IN_A_QUESTION:
        return text
    return f"{text[:MOST_IN_A_QUESTION].rpartition(' ')[0].rstrip(' ,;:.(') or text[:MOST_IN_A_QUESTION]}…"


_TAKES: Final = _set(
    "mache macht machen uebernehme uebernimmt uebernehmen kuemmere kuemmert mich sich um nummer schritt das"
)


def split_who(
    conn: sqlite3.Connection, member_id: int, text: str, steps: Collection[int]
) -> tuple[tuple[tuple[int, str], ...], str]:
    """ "13 mache ich, 14 macht Jonas" beside a yes: who does which step, and the text without it."""
    parents = _parents(conn, member_id)
    who = {**{tuple(_words(p.name)): _typed_name(p, parents, member_id) for p in parents if p.name}, **_WHO}
    taken, left = [], ""
    for piece in re.split(r"([,.;\n]\s*|\s+und\s+)", text):
        words = [word for word in _words(piece) if word not in _TAKES]
        numbers = [int(word) for word in words if word.isdecimal()]
        named = who.get(tuple(word for word in words if not word.isdecimal()))
        if len(numbers) == 1 and numbers[0] in steps and named not in (None, "offen"):
            taken.append((numbers[0], key(named)))
        else:
            left += piece
    return tuple(taken), left.strip(" ,.;\n") if taken else text


def hand_out(conn: sqlite3.Connection, member_id: int, taken: Iterable[tuple[tuple[int, ...], str]], now: int) -> str:
    said, parents = [], _parents(conn, member_id)
    for numbers, who in taken:
        try:
            with memory._transaction(conn):
                said.append(_changed(conn, member_id, Command("wer", numbers, who=who), now, frozenset(), parents))
        except _No as no:
            said.append(no.reply)
    return "\n".join(said)


def _bare_who(member_id: int, text: str, now: int, parents: Sequence[_Parent], last: _Last) -> str | None:
    """Who does it, if `last` has asked for that and the message says nothing else."""
    if not last.free or not 0 <= now - last.at <= TALK_SECONDS:
        return None
    words = tuple(w for w in _words(_one_form(text)) if w not in _POLITE | _SAY_DO | {"das", "alles"})
    names = {tuple(_words(p.name)): _typed_name(p, parents, member_id) for p in parents if p.name is not None}
    who = {**names, **_WHO, ("wir",): "beide"}.get(words)
    if who is None or who == "offen" or _is_question(text):
        return None
    return key(who) if who in names.values() else who


def says_who(conn: sqlite3.Connection, member_id: int, text: str, now: int) -> bool:
    """Is this the whole answer to "Wer kümmert sich um …?"? Changes nothing."""
    return _bare_who(member_id, text, now, _parents(conn, member_id), _state(member_id).before) is not None


def _only_who(conn: sqlite3.Connection, member_id: int, text: str, now: int, parents: Sequence[_Parent]) -> str | None:
    """A bare `ich` or a name right after moss has asked who does the next step: the whole answer.
    None: moss has not just asked that, or the message says something else."""
    last = _state(member_id).before
    if (who := _bare_who(member_id, text, now, parents, last)) is None:
        return None
    try:
        with memory._transaction(conn):
            got = Command("wer", last.free, who=who)
            return _changed(conn, member_id, got, now, frozenset(), parents)
    except _No as no:
        return no.reply


ASK_WHO_TAKES: Final = "Wer übernimmt {numbers}? Zum Beispiel: {ways}"
WHICH_FREE: Final = "Da sind noch {n} frei. Welche meinst du: {numbers}? Zum Beispiel: {who} {first} oder {who} alle"
NONE_FREE: Final = "Davon ist nichts mehr frei."
ASKED_WHO: Final = re.compile(
    r"^(?:• )?(?:Wer übernimmt|Da sind noch \d+ frei\. Welche meinst du:) (?P<numbers>\d+(?:(?:, | und | oder )\d+)*)\?"
    r"(?P<how> Zum Beispiel: (?P<who>\D+) \d+ oder (?P=who) alle$)?.*$",
    re.MULTILINE,
)
_ASKS_WHO: Final = re.compile(r"\b[Ww]er\b[^?\n]*\?")
_AND_MORE: Final = "\n\n?"
_COMMAND_WITH_MARK: Final = re.compile(r": Was [^?\n]*\?")  # "Alles Offene zeigt: Was ist offen?" asks nothing


def _in_words(numbers: Sequence[int], word: str) -> str:
    *most, last = map(str, numbers)
    return f"{', '.join(most)} {word} {last}" if most else last


def who_takes(conn: sqlite3.Connection, member_id: int, free: Sequence[int]) -> str:
    """The one question for steps that nobody does, with answers as this parent can type them."""
    parents = _parents(conn, member_id)
    ways = [_cmd("wer", free[0], who="ich")]
    found = {number: memory.find_step(conn, member_id, number) for number in free}
    shared = [number for number, at in found.items() if at is not None and not at[0].private]
    other = next((p for p in parents if p.id != member_id and p.active), None)
    if other is not None and shared:
        is_clear = other.name is not None and [p.name for p in parents].count(other.name) == 1
        who = _typed_name(other, parents, member_id) if is_clear else "der andere"
        ways.append(_cmd("wer", next((n for n in shared if n != free[0]), shared[0]), who=who))
    return ASK_WHO_TAKES.format(numbers=_in_words(free, "und"), ways=" oder ".join(ways))


@dataclass(frozen=True, repr=False)
class WhoAnswer:
    """What an answer to that question means. `takes`: the steps of each person it names. `typed`: the same as commands.
    `reply`: it is not clear yet, or there is nothing left to take; then nothing of `typed` is done."""

    typed: str = ""
    takes: tuple[tuple[tuple[int, ...], str], ...] = ()
    reply: str = ""


def who_question(text: str) -> str:
    """The question out of a message of moss, for its answer. Nothing else of the message stays, only whether it asks
    something more: then a second paragraph says so."""
    asked = ASKED_WHO.search(text)
    if asked is None:
        return ""
    before, after = (_COMMAND_WITH_MARK.sub("", one) for one in text.split(asked[0], 1))
    asks_more = _ASKS_WHO.search(before + after) is not None or "?" in after.partition("\n\n")[2]
    return f"{asked[0]}{_AND_MORE if asks_more else ''}"


def who_answer(conn: sqlite3.Connection, member_id: int, text: str, asked_in: str, now: int) -> WhoAnswer | None:
    """`ich`, `alle Jonas`, `4 ich, 6 Jonas` after "Wer übernimmt 4, 6 und 10?" in `asked_in`, the message of moss that
    this one answers. Only the steps named there count, and only while nobody does them. A name alone is no answer if
    something else is asked there too. None: it says something else."""
    asked = ASKED_WHO.search(asked_in)
    if asked is None or _is_question(text):
        return None
    parents, found = _parents(conn, member_id), dict[int, _Target]()
    for number in map(int, re.findall(r"\d+", asked["numbers"])):
        if (at := memory.find_step(conn, member_id, number)) is not None and at[2].owner == "open":
            found[number] = _Target(*at)
    free = [number for number, target in found.items() if _why_closed(target, now) is None]
    names = {tuple(_words(p.name)): _typed_name(p, parents, member_id) for p in parents if p.name is not None}
    people = {**names, **_WHO, ("wir",): "beide"}
    words = [w for w in _words(_one_form(text)) if w not in _POLITE | {"das", "und", "u", "ja", "ok"}]
    if len(words) > 1:
        words = [w for w in words if w not in _SAY_DO]
    said, shape = list[str](), ""  # W: a person, N: a number, A: all of them
    if not words:
        return None
    while words:
        name = next((one for one in sorted(people, key=len, reverse=True) if tuple(words[: len(one)]) == one), ())
        shape += "W" if name else "N" if words[0].isdecimal() else "A" if words[0] in ("alle", "alles") else "?"
        said.append(people[name] if name else words[0])
        del words[: len(name) or 1]
    if said == ["beide"] and asked["who"] and len(re.findall(r"\d+", asked["numbers"])) == 2:  # both of the two steps
        said, shape = ["alle"], "A"
    if shape in ("A", "N" * len(shape)) and asked["who"]:  # moss has asked only which ones
        said, shape = [asked["who"], *said], f"W{shape}"
    if re.fullmatch(r"(?:N+W)+", shape):
        said, shape = said[::-1], shape[::-1]
    if "offen" in said or not re.fullmatch(r"W|WA|AW|(?:WN+)+", shape) or (shape, said[-1]) == ("AW", "beide"):
        return None
    takes: list[tuple[int, str]] = []
    if "N" in shape:
        who = ""
        for kind, one in zip(shape, said, strict=True):
            who = one if kind == "W" else who
            takes += [(int(one), who)] if kind == "N" else []
        if len({number for number, _ in takes}) < len(takes) or not {number for number, _ in takes} <= {*free}:
            return None
    else:
        if shape == "W" and who_question(asked_in).endswith(_AND_MORE):
            return None
        who = said[shape.index("W")]
        typed = _cmd("wer", *(free or map(int, re.findall(r"\d+", asked["numbers"]))), who=who)
        if not free:
            return WhoAnswer(typed, reply=NONE_FREE)
        if shape == "W" and len(free) > 1:
            numbers = _in_words(free, "oder")
            return WhoAnswer(typed, reply=WHICH_FREE.format(n=len(free), numbers=numbers, who=who, first=free[0]))
        takes = [(number, who) for number in free]
    of = dict(takes)
    whose = {who: tuple(n for n in free if of.get(n) == who) for who in (of[n] for n in free if n in of)}
    typed = ", ".join(_cmd("wer", *numbers, who=who) for who, numbers in whose.items())
    return WhoAnswer(typed, tuple((numbers, " ".join(_words(who))) for who, numbers in whose.items()))


# ---- words instead of a number, and questions back ---------------------------------------------------------------

_BY_WORDS: Final[dict[CommandWord, str]] = {
    "erledigt": "erledigt",
    "streiche": "streichen",
    "verschiebe": "verschieben",
}
_NAME_AND_NUMBER: Final = re.compile(r"([^\W\d_]{2,})\s+#?([1-9]\d{0,8})\s*[.!]?")
# Before a number they are no person.
_NO_NAMES: Final = (
    _AROUND | _COUNTED | _PARTICLES | _NOTHING | _SAY_YES | _SAY_NO | _DENIAL | OPENINGS
    | _set("ich beide offen gleis linie bus tor raum zimmer haus seite klasse groesse schuhgroesse")
)  # fmt: skip
# Commands that other tasks of this part build.


def _by_words(
    conn: sqlite3.Connection, member_id: int, intent: str, words: str, when: str, now: int, parents: Sequence[_Parent]
) -> str:
    """Which step the words may mean, each with the command to type. It changes nothing and asks nothing for a yes."""
    running = memory.entries(conn, member_id, "plan", "active")
    waiting = [
        e
        for e in memory.entries(conn, member_id, "plan", "proposed")
        if isinstance(e.content, Plan) and confirm.can_answer(e, e.content, now)
    ]
    # nothing of a proposal is done yet: such a step is named only if nothing else fits
    groups = [running, waiting] if intent == "erledigt" else [[*running, *waiting]]
    hits = next((m for m in (find_steps(words, group) for group in groups) if m.steps), None)
    if hits is None:
        return NO_MATCH_TEXT
    write, missing = _writer(intent, words, when, now, parents, member_id)
    commands, steps, refused = [], [], []
    for step in hits.steps:
        if step.number is None:
            continue
        offer = write(step.number)
        try:
            _offered(conn, member_id, offer if not missing else _cmd("wer", step.number, who="ich"), now, parents)
        except _No as no:
            refused.append(no.reply)
        else:
            commands.append(offer)
            steps.append(step)
    if not commands:
        return refused[0]
    if not missing:
        _note_named(member_id, now, commands)
    more = [f"Es gibt noch mehr. {SHOW_ALL}"] if hits.more else []
    numbers = [step.number for step in steps if step.number is not None]
    choices = _choices(conn, member_id, numbers, now, parents) if missing == "who" else ""
    if len(commands) > 1:
        how = {"day": " Schreib den Tag dahinter.", "who": f" Schreib {choices} und dahinter die Nummer."}
        lines = [f"{offer}: {quote(step.text)}" for offer, step in zip(commands, steps, strict=True)]
        return "\n".join([f"Was davon?{how.get(missing, '')}", *lines, *more])
    [step], [offer] = steps, commands
    how = {
        "day": f"schreib den Tag dahinter: {offer}",
        "who": f"schreib {choices} und dahinter {offer}.",
    }
    dot = f"schreib: {offer.rstrip('.')}."
    meant = numbered(f"{quote(step.text)} aus {quote(step.title)}", step.number)
    return " ".join([f"Meinst du {meant}? Dann {how.get(missing, dot)}", *more])


def _writer(
    intent: str, words: str, when: str, now: int, parents: Sequence[_Parent], me: int
) -> tuple[Callable[[int], str], Literal["", "day", "who"]]:
    """How to write the command for a step, and what of it nobody has said."""
    if intent == "erledigt":
        return lambda n: _cmd("erledigt", n), ""
    if intent == "streichen":
        return lambda n: _cmd("streiche", n), ""
    if intent == "verschieben":
        day = read_day(when, now) if when else DayAsk()
        if isinstance(day, DayAsk):
            return lambda n: _cmd("verschiebe", n, text=GAP), "day"
        to = _typed_day(day.day, now)
        return lambda n: _cmd("verschiebe", n, text=to), ""
    said = _words(words)
    names = [_typed_name(p, parents, me) for p in parents if p.name is not None and _is_said(p.name, said)]
    roles = [who for who, signs in (("beide", {"beide", "wir", "uns"}), ("ich", {"ich", "mir"})) if signs & {*said}]
    doers = names or roles
    if len(doers) != 1:
        return str, "who"
    return lambda n: _cmd("wer", n, who=doers[0]), ""


def _is_said(name: str, said: Sequence[str]) -> bool:
    words = {*_words(name)}
    return bool(words) and words <= {*said}


def _typed_name(parent: _Parent, parents: Sequence[_Parent], me: int) -> str:
    """How moss writes this parent into a command. A first name that is a command itself ("Notiz") cannot be typed."""
    name = parent.name or ""
    got = command(_cmd("wer", 1, who=name), [p.name for p in parents if p.name is not None])
    if got == Command("wer", (1,), who=" ".join(_words(name))):
        return name
    return "ich" if parent.id == me else "der andere"


def _offered(conn: sqlite3.Connection, member_id: int, offer: str, now: int, parents: Sequence[_Parent]) -> str:
    """What the command that moss is about to name is about. It is refused here if it would be refused when typed."""
    got = command(offer, [p.name for p in parents if p.name is not None])
    if isinstance(got, Command):
        if got.word in ("erledigt", "streiche", "verschiebe", "wer"):
            return _quoted(t.step.text for t in _checked(conn, member_id, got, now, parents))
        if got.word == "plane":
            return quote(_wished(got, now).title)
        if got.word == "plane das":
            return quote(_short(_earlier(conn, member_id, now)))
        if got.word in ("fertig", "zurück"):
            number, replies = _last_answers(conn, member_id, now)
            return _quoted(map(_short_reply, replies)) if number else ""
        if got.word in ("antwort", "denk", "vorbereiten"):
            return quote(_plan_for_claude(conn, member_id, got.word, got.numbers[0], now)[1].title)
        if got.word == "dazu":
            return quote(_addition(conn, member_id, got, now).plan.title)
        if got.word == "folgetermin":
            return quote(_visit_after(conn, member_id, got, now)[1].title)
        if got.word == "gemeinsam":
            return quote(memory.label(_sharable(conn, member_id, got.numbers[0], now).content))
        found = memory.entry(conn, member_id, got.numbers[0]) if got.numbers else None
        if got.word == "zeig" and not _has_text(found, now):
            raise _No(_nothing_to_show(conn, member_id, found, got.numbers[0], now))
        if got.word == "notiz":
            found, _ = _for_note(conn, member_id, got.numbers[0], now)
        return "" if found is None else f"{quote(memory.label(found.content))}"
    found = memory.entry(conn, member_id, int(offer.split()[1]))  # `ja 14` and `nein 14`
    closed = found is None or not memory.is_open(found, now)
    if (
        found is None
        or closed
        or (isinstance(found.content, Plan) and not confirm.can_answer(found, found.content, now))
    ):
        raise _No(f"{NOT_OPEN_TEXT} {NOTHING_CHANGED}")
    return f"{quote(memory.label(found.content))}"


def _not_a_command(
    conn: sqlite3.Connection, member_id: int, text: str, now: int, parents: Sequence[_Parent]
) -> str | None:
    """`streiche die Einladungen` and `Oma 33`: almost a command. Everything else goes on to the others."""
    start = _start(text)
    first = _FIRST.match(start)
    word = None if first is None else _OPEN.get(key(first[1]))
    if word in _BY_WORDS and first is not None and not chat_facts.is_command(text):
        _, _, when = first[2].rpartition(" auf ")
        said = _by_words(conn, member_id, _BY_WORDS[word], start, when, now, parents)
        return None if word == "erledigt" and said == NO_MATCH_TEXT else said  # "erledigt" begins other sentences too
    m = _NAME_AND_NUMBER.fullmatch(start)
    if m is None or key(m[1]) in _NO_NAMES or _answers_v9(conn, member_id, now) or chat_facts.is_command(text):
        return None
    at = memory.find_step(conn, member_id, int(m[2]))
    if at is None or _why_closed(_Target(*at), now) is not None:
        return None
    choices = _choices(conn, member_id, [int(m[2])], now, parents)
    return f"{ONLY_FOR_YOU if at[0].private else ONLY_YOU_TWO} Schreib {choices} vor die Nummer."


def _answers_v9(conn: sqlite3.Connection, member_id: int, now: int) -> bool:
    """Has part V9 asked something just now? Then "Mika 33" is a shoe size."""
    asked = asking(conn, member_id)
    return asked is not None and asked.mode != "stopped" and 0 <= now - asked.asked_at <= TALK_SECONDS


def _ask_back(conn: sqlite3.Connection, member_id: int, got: AskBack, now: int, parents: Sequence[_Parent]) -> str:
    """What is missing, or which commands may be meant, with the texts of their steps."""
    if got.word == "folgetermin":
        entry, before, _ = _visit_after(conn, member_id, Command("folgetermin", got.numbers), now)
        return _when_is_the_visit(entry, before)
    if got.missing == "day":
        [target] = _targets(conn, member_id, got.numbers, now)
        asked = _which_day(target.number, DayAsk(), now, said=False)
        return f"{quote(target.step.text)} ({quote(target.plan.title)}): {asked}"
    if got.missing == "number" and got.word == "dazu":
        return f"Zu welchem Plan? Schreib hinter dazu seine Nummer und einen Doppelpunkt. {SHOW_ALL}"
    if got.missing == "number" and got.word in ("antwort", "denk", "vorbereiten"):
        behind = "seine Nummer." if got.word == "denk" else "seine Nummer und einen Doppelpunkt."
        return f"Zu welchem Plan? Schreib hinter {got.word} {behind} {SHOW_ALL}"
    if got.missing == "number":
        return f"Welcher Schritt? Schreib {got.word} und dahinter die Nummer. {SHOW_ALL}"
    if got.missing == "text" and got.word == "plane":
        return f"{WHAT_TO_PLAN}: {_cmd('plane', text=GAP)}"
    if got.missing == "text" and got.word == "dazu":
        found, plan = _plan_for(conn, member_id, got.numbers[0], now)
        ask = f"Welcher Schritt soll zu {quote(plan.title)} dazu? Schreib ihn dahinter"
        return f"{ask}: {_cmd('dazu', found.id, text=GAP)}"
    if got.missing == "text" and got.word == "antwort":
        if not got.numbers:
            return f"{NOTHING_CHANGED} Deine Antwort ist leer. Schreib sie hinter den Buchstaben."
        found, plan = _plan_for_claude(conn, member_id, "antwort", got.numbers[0], now)
        return (
            f"Was ist deine Antwort zu {quote(plan.title)}? Schreib sie dahinter: {_cmd('antwort', found.id, text=GAP)}"
        )
    if got.missing == "text" and got.word == "vorbereiten":
        raise _what_to_write(*_plan_for_claude(conn, member_id, "vorbereiten", got.numbers[0], now))
    if got.missing == "text":
        about = "".join(f" zu {quote(memory.label(_for_note(conn, member_id, n, now)[1]))}" for n in got.numbers)
        return f"Was soll ich mir{about} merken? Schreib es dahinter: {_cmd('notiz', *got.numbers, text=GAP)}"
    if not got.offers:
        return UNSURE_TEXT
    kept: list[tuple[str, str]] = []
    refused = []
    for offer in got.offers:
        try:
            kept.append((offer, _offered(conn, member_id, offer, now, parents)))
        except _No as no:
            refused.append(no)
    if not kept:
        raise refused[0]
    _note_named(member_id, now, [offer for offer, _ in kept])
    if len(kept) == 1:
        [(offer, about)] = kept
        return f"{NOTHING_CHANGED} Meinst du {about or 'das'}? Dann schreib: {offer}"
    lines = [f"{offer}: {about}" if about else offer for offer, about in kept]
    return "\n".join([f"{NOTHING_CHANGED} Was davon meinst du?", *lines])


# ---- thinking with Claude ----------------------------------------------------------------------------------------
# Every way to Claude goes through `thinking`, and only what stands here calls it. No transaction is open meanwhile, and
# after it moss asks nothing that a `ja` typed in the waiting time could answer.

_THINKING: Final = frozenset(("plane", "plane das", "antwort", "fertig", "zurück", "denk", "vorbereiten"))
_KEEPS_WORDS: Final = frozenset(("dazu", "notiz", "folgetermin"))  # `chat_facts.hold` is asked before they are stored

WAITING: Final = "Moment, ich denke kurz nach."
CANNOT_THINK: Final = "Nachdenken kann ich gerade nicht."
NOTHING_USEFUL: Final = "Dazu ist mir nichts Brauchbares eingefallen."
HEALTH_STAYS: Final = "Das klingt nach Gesundheit, das schicke ich nicht an Claude."
# only the small model has said so, and it does not say why
STAYS_HERE: Final = "Das bleibt hier auf dem Gerät, ich schicke es nicht an Claude."
ABOUT_A_PRESENT: Final = (
    "Etwas davon klingt nach einem Geschenk für einen von euch. Für wen, weiß ich nicht sicher, "
    "darum ist es nicht gespeichert."
)
MAX_ANSWERS: Final = 20
_SHORT: Final = 40

# Why a run brought nothing, in one sentence. A test compares the keys with the causes of `thinking`.
_WHY_NOT: Final[Mapping[thinking.Cause, str]] = MappingProxyType(
    {
        "off": CANNOT_THINK,
        "net": CANNOT_THINK,
        "timeout": CANNOT_THINK,
        "store": CANNOT_THINK,
        "budget": "Mein Kontingent für Claude ist gerade aufgebraucht.",
        thinking.UNUSABLE: NOTHING_USEFUL,
        "filter": "Den Text kann ich so nicht an Claude schicken.",
        "memory": DAMAGED_TEXT,
        "health": HEALTH_STAYS,
        "stays": STAYS_HERE,
        "private": "Für private Pläne schreibe ich keine Texte.",
        "whom": ABOUT_A_PRESENT,
        "nothing": NO_IDEA,
        "unknown": NOT_OPEN_TEXT,
        "over": NOT_OPEN_TEXT,
    }
)
# Before the first call to Claude, about words of the title. Answered only with the number.
ASK_FIRST: Final = "Vorher noch: Ist das ein normales Wort oder ein Name?"
ASK_ALL_FIRST: Final = "Vorher noch: Sind das normale Wörter oder Namen?"
ASK_MORE: Final = "Vorher noch eins:"
AFTER_THE_ANSWER: Final = "Danach mache ich allein weiter."
WITH_THE_NUMBER: Final = "Schreib bitte die Nummer dazu:"
NOT_BY_ITSELF: Final = "Von allein geht es hier nicht mehr weiter."
_TRY_AGAIN: Final = frozenset(("off", "net", "timeout", "store", "budget", thinking.UNUSABLE))
_MARKS_OF_SPEECH: Final = dict.fromkeys(map(ord, '„“”"«»'), "'")


def _said_once(text: str) -> str:
    """A text that is not stored, as `quote` wants it."""
    return text.translate(_MARKS_OF_SPEECH)


def _short(text: str) -> str:
    text = " ".join(_said_once(text).split())
    return text if len(text) <= _SHORT else f"{text[: _SHORT - 1].rstrip()}{GAP}"


def _answer_of(reply: thinking.Reply) -> str:
    return reply if isinstance(reply, str) else reply[1]


def _short_reply(reply: thinking.Reply) -> str:
    return _short(_answer_of(reply))


ONCE_MORE: Final = "Das dauert länger als sonst, ich versuche es noch einmal."


def _announce(send_now: Callable[[str], object] | None, text: str = WAITING) -> Callable[[], None]:
    """Tell the parent to wait, once. If that fails, only this message is missing."""
    is_told = send_now is None

    def tell() -> None:
        nonlocal is_told
        if is_told or send_now is None:
            return
        is_told = True
        try:
            send_now(text)
        except Exception as exc:
            log.warning("waiting message not sent: %s", type(exc).__name__)

    return tell


def _with_patience(
    run: Callable[[Callable[[], None]], thinking.Result],
    send_now: Callable[[str], object] | None,
    tell: Callable[[], None],
) -> thinking.Result:
    """One run, and exactly one more if Claude did not answer in time. The door counts both against the budget. `tell`:
    the `_announce` of this message."""
    result = _ran(lambda: run(tell), thinking.Result("store"))
    if result.cause != "timeout":
        return result
    return _ran(lambda: run(_announce(send_now, ONCE_MORE)), thinking.Result("store"))


def _ran[T](run: Callable[[], T], failed: T) -> T:
    """After "Ich denke nach" there is always an answer. An error can hold what is stored: only its type is logged."""
    try:
        return run()
    except Exception as exc:
        log.warning("thinking failed: %s", type(exc).__name__)
        return failed


def _with_claude(
    conn: sqlite3.Connection,
    member_id: int,
    got: Command,
    now: int,
    engine: brain.Engine | None,
    send_now: Callable[[str], object] | None,
    named: frozenset[str],
) -> str:
    if got.word == "plane":
        return _plan(conn, member_id, got, now, engine, send_now)
    if got.word == "plane das":
        return _plan_letter(conn, member_id, got, now, engine, send_now)
    if got.word == "zurück":
        return _take_back(conn, member_id, now)
    if got.word == "fertig":
        number, replies = _last_answers(conn, member_id, now, to_think=True)
        return _think_again(conn, member_id, number, replies, now, engine, send_now)
    [number] = got.numbers
    if got.word == "denk":
        return _think_again(conn, member_id, number, (), now, engine, send_now)
    if got.word == "vorbereiten":
        return _write(conn, member_id, number, got.text, now, engine, send_now)
    return _note_answer(conn, member_id, number, got.text, None, now, named)


def _open_plan(conn: sqlite3.Connection, member_id: int, number: int, now: int) -> tuple[memory.Entry, Plan]:
    """As `_plan_for`, with one more answer for a proposal that this parent may see and that is closed."""
    found = memory.entry(conn, member_id, number)
    is_closed = found is not None and isinstance(found.content, Plan) and found.status not in ("active", "done")
    if is_closed and not _has_text(found, now) and _newer_number(conn, member_id, number, now) is None:
        raise _No(f"Der Vorschlag ist nicht mehr offen. Neu geht es mit: {_cmd('plane', text=GAP)}")
    return _plan_for(conn, member_id, number, now)


def _plan_for_claude(
    conn: sqlite3.Connection,
    member_id: int,
    word: Literal["antwort", "denk", "vorbereiten"],
    number: int,
    now: int,
) -> tuple[memory.Entry, Plan]:
    """The plan for a command that ends at Claude. What `thinking` would refuse is refused here, before moss names the
    command or notes anything for it, and with what works instead. `vorbereiten` takes the number of a step too: it
    only shows a draft for its plan."""
    at = memory.find_step(conn, member_id, number) if word == "vorbereiten" else None
    if at is not None and at[0].id is not None:
        number = at[0].id
    entry, plan = _open_plan(conn, member_id, number, now)
    if entry.health or (word == "vorbereiten" and plan.kind == "checkup"):
        raise _No(_never_sent(entry, plan, is_ill=plan.kind == "checkup" or thinking.is_ill(conn, member_id, entry)))
    if word == "vorbereiten" and entry.private:
        own = _cmd("dazu", entry.id, text=GAP)
        raise _No(f"{_WHY_NOT['private']} Einen eigenen Schritt zu {quote(plan.title)} merke ich mir so: {own}")
    if entry.status == "done" or plan.target_on < _today(now):
        raise _No(f"{quote(plan.title)} ist schon vorbei oder läuft gerade. Dazu denke ich nicht mehr nach.")
    return entry, plan


# ---- a new plan ----


def _thought(
    conn: sqlite3.Connection,
    member_id: int,
    text: str,
    origin: Literal["person", "text"],
    day: date | None,
    private: bool,
    now: int,
    engine: brain.Engine | None,
    send_now: Callable[[str], object] | None,
    first: Callable[[], str | None] = lambda: None,
    old: int | None = None,
) -> thinking.Result | str:
    """The one way of a new order to Claude. A text: moss wants to know something first, and nothing has left."""
    held = chat_facts.hold(conn, member_id, text, now)
    if held is not None:
        return held
    if (why := _why_it_stays(conn, member_id, text, day, asks=False)) is not None:
        return thinking.Result(why)
    if (question := first()) is not None:
        return question
    tell = _announce(send_now)
    if engine is not None and local.here().is_set_up():
        tell()
    if (why := _why_it_stays(conn, member_id, text, day)) is not None:
        return thinking.Result(why)
    return _with_patience(
        lambda announce: thinking.think(
            conn,
            None if engine is None else engine.door,
            thinking.Order(text, origin, day, private),
            thinking.shared_calendar(conn, _today(now)),
            asked_by=member_id,
            now=now,
            announce=announce,
            old=old,
        ),
        send_now,
        tell,
    )


WHO_FIRST: Final = (
    "Vorher eine Frage: {question}\nSo kann ich eure Namen ersetzen und verrate keine "
    f"Überraschung. Danach plane ich allein weiter.\nDoch nicht? Schreib: {_cmd('zurück')}"
)


def _who_first(
    conn: sqlite3.Connection,
    member_id: int,
    way: keep.Way,
    text: str,
    now: int,
    engine: brain.Engine | None,
    private: bool = False,
) -> str | None:
    """The question for a parent whom moss does not know: until then a present for one of them could reach the other.
    The order waits in the store. `chat_talk.go_on_waiting` runs it. None: both are known, or nothing would leave."""
    topic = None if engine is None else chat_family.missing_parent(conn, member_id)
    if topic is None:
        return None
    keep.let_order_wait(conn, member_id, keep.Order(way, text, private, now))
    return WHO_FIRST.format(question=chat_family.ask_for_a_parent(conn, member_id, topic, now))


def order_name(conn: sqlite3.Connection, member_id: int, order: keep.Order) -> str:
    """How moss speaks of an order that waits."""
    if order.way != "again":
        return quote(_short(order.text))
    entry = memory.entry(conn, member_id, int(order.text))
    return quote("" if entry is None else _short(memory.label(entry.content)))


def drop_waiting(conn: sqlite3.Connection, member_id: int, words: str | None = None) -> str | None:
    """The order that waits for the names goes, and with it the question. `words`: only if all of them stand in it.
    None: there is no such order."""
    order = keep.waiting_order(conn, member_id)
    if order is None:
        return None
    name = order_name(conn, member_id, order)
    if words is not None and not (_words(words) and {*_words(words)} <= {*_words(order.text), *_words(name)}):
        return None
    with memory._transaction(conn):
        keep.drop_order(conn, member_id)
    chat_family.names_are_known(conn, member_id)
    return f"Gut, {name} plane ich nicht."


def _is_long(text: str) -> bool:
    """A text from outside, not the words of the parent: several lines, or longer than anybody types."""
    return len(text.strip().splitlines()) > 1 or len(text) > brain.MAX_PIECE


def _ordered(
    conn: sqlite3.Connection,
    member_id: int,
    said: str,
    now: int,
    engine: brain.Engine | None,
    send_now: Callable[[str], object] | None,
    first: Callable[[], str | None] = lambda: None,
    old: int | None = None,
) -> thinking.Result | str:
    """An order in the words of a parent. One day in front of the colon is the day of the plan."""
    text, private = _for_me(said)
    if not _is_long(text):
        _not_regular(text, now, private)
    try:
        head, _ = _head_and_steps(text, now)
    except _No:  # too long for the code, not for Claude
        head = ""
    day = _cut_day(head, now).day
    if isinstance(day, DayAsk) and day.options and len(head) <= MAX_TITLE:  # today or in a week: Claude cannot know
        _wished(Command("plane", text=said), now)
    is_target = isinstance(day, Day) and (len(head) <= MAX_TITLE or not _is_long(text))
    origin: Literal["person", "text"] = "text" if _is_long(text) else "person"
    target = day.day if isinstance(day, Day) and is_target else None
    return _thought(conn, member_id, text, origin, target, private, now, engine, send_now, first, old)


def _plan(
    conn: sqlite3.Connection,
    member_id: int,
    got: Command,
    now: int,
    engine: brain.Engine | None,
    send_now: Callable[[str], object] | None,
) -> str:
    """`plane ...` Without an answer of Claude the plan has what the parent has written, and nothing is lost."""
    if engine is None or GAP in got.text:  # "plane Fest am …" is only copied
        held = chat_facts.hold(conn, member_id, got.text, now)
        return held if held is not None else _plan_alone(conn, member_id, got, now, None)

    def first() -> str | None:
        who = _who_first(conn, member_id, "plane", got.text, now, engine)
        return who if who is not None else _ask_words(conn, member_id, got, now, engine, send_now)

    result = _ordered(conn, member_id, got.text, now, engine, send_now, first)
    if isinstance(result, str):
        return result
    shown = None if result.cause is not None else _after_a_run(conn, member_id, result, now, _for_me(got.text)[1])
    if shown is not None:
        return shown
    cause = result.cause or thinking.UNUSABLE  # it is only for the other parent: like an answer nobody can use
    if cause in ("whom", "memory"):
        return _WHY_NOT[cause]
    return _plan_alone(conn, member_id, got, now, cause)


def plan_from(
    conn: sqlite3.Connection,
    member_id: int,
    text: str,
    day: date,
    private: bool,
    now: int,
    engine: brain.Engine | None,
    send_now: Callable[[str], object] | None,
) -> tuple[str, tuple[int, ...]]:
    """A `plane ...` in words that are stored already (a thought, part W6-1), on the way of every other one. The answer,
    and the numbers of the proposals that stand now: a run can make a private one beside the one for both parents."""
    head, *steps = _COLON.split(text, maxsplit=1)
    order = f"{'privat ' if private else ''}{head.strip()} am {day:%d.%m.%Y}{''.join(f':{rest}' for rest in steps)}"
    before = {e.id for e in memory.entries(conn, member_id, "plan", "proposed")}
    shown = _state(member_id).shown
    try:
        said = _plan(conn, member_id, Command("plane", text=order), now, engine, send_now)
    except _No as no:
        _state(member_id).shown = shown
        return _said(member_id, now, no.reply), ()
    except BaseException as exc:  # as in `_claimed`
        _state(member_id).here, _state(member_id).shown = _Last(), shown
        if isinstance(exc, memory.EntryError):
            return ENTRY_FAILED_TEXT, ()
        raise
    new = (e.id for e in memory.entries(conn, member_id, "plan", "proposed") if e.id not in before)
    return _said(member_id, now, said), tuple(new)


def _plan_alone(conn: sqlite3.Connection, member_id: int, got: Command, now: int, cause: thinking.Cause | None) -> str:
    """The plan of the code. `cause`: why Claude has not made it; None: there is no access to Claude at all."""
    why = "" if cause is None else _WHY_NOT[cause]
    first = BY_MYSELF if cause is None else f"{why} So merke ich es mir schon mal:"
    try:
        made = _made(conn, member_id, got, now)
        there = _is_there(conn, member_id, made.plan, now, made.private or made.gift) if made.health else None
        if there is not None:  # it was stored while nobody could say that it stays here
            memory.mark_stays(conn, member_id, there)
        with memory._transaction(conn):
            said = _plan_new(conn, member_id, got, now, first)
    except _No as no:
        if cause is not None and _is_long(got.text) and no.reply == _too_long_a_title().reply:
            return _no_letter(cause, "plane")
        raise _No(f"{why} {no.reply}".strip()) from None
    shown = _state(member_id).shown
    stored = None if shown is None else memory.entry(conn, member_id, shown.number)
    if cause in ("health", "stays"):
        return below(why, said)
    if cause is None or stored is None or stored.health:
        return said
    return below(said, f"Meine Ideen dazu später mit: {_cmd('denk', stored.id)}")


def _ask_words(
    conn: sqlite3.Connection,
    member_id: int,
    got: Command,
    now: int,
    engine: brain.Engine | None,
    send_now: Callable[[str], object] | None,
) -> str | None:
    """The question about the unknown words of a title, before anything of it goes to Claude. None: nothing to ask.

    The order waits in memory. With a day the plan of the code is stored at once, so that nothing is lost if no answer
    comes. Only Claude may be able to tell that it is a present. Until then the plan and the words are for this parent
    alone. The same if the words were answered for an order that came to nothing: then this one runs at once.
    """
    text, private = _for_me(got.text)
    if _is_long(text):
        return None
    try:
        title = _cut_day(_head_and_steps(text, now)[0], now).text
    except _No:
        return None
    words = chat_facts.unasked(conn, member_id, title, now)
    answered = [word.id for word in thinking.answered_words(conn, member_id, [text])]
    if not words and not answered:
        return None
    old = _open_order(conn, member_id, words, now)
    number = None if old is None else old.id
    with memory._transaction(conn):
        with suppress(_No):  # no day, or the same plan is there already
            made = _made(conn, member_id, got, now)
            same = _is_there(conn, member_id, made.plan, now, True)
            if same is not None and memory.is_waiting(conn, same):
                number = same
            elif old is None:
                number = _keep(conn, member_id, made.plan, now, private=True, health=False, gift=False)
            else:
                health = _plan_has_to_stay(conn, member_id, made.plan)
                number = memory.propose_change(conn, member_id, old.id, made.plan, health=health, now=now)
        asked = (*chat_facts.ask_first(conn, member_id, words, now), *answered)
        memory.let_wait(conn, member_id, number, asked, alone=private)
    if old is not None and number is not None and number != old.id:
        _newer[old.id] = number
    state = _state(member_id)
    waits = _Waits(got.text, asked, number, now, family.hidden_names(conn))
    state.waits = [*(w for w in state.waits if not {*w.words} & {*asked}), waits]
    if not words:
        return _run_waiting(conn, member_id, waits, now, engine, send_now)
    _end_free_answers(member_id)
    questions = chat_facts.open_words(conn, member_id, asked, now)
    lines = [ASK_FIRST if len(questions) == 1 else ASK_ALL_FIRST, *questions, AFTER_THE_ANSWER]
    if number is not None:
        lines.append(f"Bis dahin ist es Vorschlag {number}. Ansehen: {_cmd('zeig', number)}")
    return "\n".join(lines)


def _open_order(conn: sqlite3.Connection, member_id: int, words: Sequence[str], now: int) -> memory.Entry | None:
    """The plan of an order that waits for one of these words already: this one corrects it, also after a restart."""
    said = {key(word) for word in words}
    for word in memory.waiting_words(conn, member_id):
        if word.status == "proposed" and key(memory.label(word.content)) in said:
            plan = _plan_of_word(conn, member_id, word.id)
            if plan is not None and memory.is_open(plan, now) and memory.is_waiting(conn, plan.id):
                return plan
    return None


def _plan_of_word(conn: sqlite3.Connection, member_id: int, number: int) -> memory.Entry | None:
    word = memory.entry(conn, member_id, number)
    source = word.content.source_entry if word is not None and isinstance(word.content, memory.Word) else None
    return None if source is None else memory.entry(conn, member_id, source)


def _run_waiting(
    conn: sqlite3.Connection,
    member_id: int,
    waits: _Waits,
    now: int,
    engine: brain.Engine | None,
    send_now: Callable[[str], object] | None,
) -> str | None:
    """The order goes to Claude now, as the filter lets it out. Its proposal of the code gives way to the new one. None:
    moss does not have it any more. It waits no longer, also if this fails: a second yes must not call Claude again."""
    state = _state(member_id)
    state.waits.remove(waits)
    if not waits.names <= family.hidden_names(conn):  # the text may hold the name that is gone
        return None
    kept = None if waits.plan is None else memory.entry(conn, member_id, _current(waits.plan))
    if kept is None and waits.plan is not None:  # shared by `gemeinsam`, or forgotten
        kept = next(filter(None, (_plan_of_word(conn, member_id, n) for n in waits.words)), None)
    is_today = _today(now) == _today(waits.since)
    if kept is None and (waits.plan is not None or not is_today):  # "nächste Woche" is another one by now
        return None
    if kept is not None and not memory.is_open(kept, now):
        return None
    if kept is not None and (kept.id != waits.plan or not is_today):  # what is stored counts
        return _think_again(conn, member_id, kept.id, (), now, engine, send_now)
    had_answers = kept is not None and kept.id in keep.answers(conn, member_id)
    result = _ordered(conn, member_id, waits.text, now, engine, send_now, old=None if kept is None else kept.id)
    if isinstance(result, str):  # moss wants to know something else first
        state.waits.append(waits)
        return result
    shown = None
    if result.cause is None:
        shown = _after_a_run(conn, member_id, result, now, _for_me(waits.text)[1], kept, had_answers, True)
    if shown is not None:
        return shown
    cause = result.cause or thinking.UNUSABLE
    if kept is None and cause in ("whom", "memory"):
        return _WHY_NOT[cause]
    if kept is None:
        return _plan_alone(conn, member_id, Command("plane", text=waits.text), now, cause)
    stays = f"{quote(memory.label(kept.content))} bleibt Vorschlag {kept.id}. Ansehen: {_cmd('zeig', kept.id)}"
    later = f"\nMeine Ideen dazu später mit: {_cmd('denk', kept.id)}" if cause in _TRY_AGAIN else ""
    return f"{_WHY_NOT[cause]} {stays}{later}"


def _not_by_itself(conn: sqlite3.Connection, member_id: int, word: int, now: int) -> str:
    """The answer about a word whose order moss does not have any more: what to type."""
    plan = _plan_of_word(conn, member_id, word)
    if plan is not None:
        with suppress(_No):  # decided against, over, or it stays here
            found, _ = _plan_for_claude(conn, member_id, "denk", plan.id, now)
            title = quote(memory.label(found.content))
            return f"{NOT_BY_ITSELF} Meine Ideen zu {title} kommen mit: {_cmd('denk', found.id)}"
    return f"{NOT_BY_ITSELF} Schreib den Auftrag bitte noch einmal: {_cmd('plane', text=GAP)}"


_ABOUT_A_WORD: Final = frozenset(
    "ja nein ok okay normal normale normales normaler wort wörter woerter name namen ein eine kein keine das ist sind "
    "es beide alle und bitte".split()
)


def _without_its_number(conn: sqlite3.Connection, member_id: int, text: str, now: int) -> str | None:
    """How to answer a question about a word of a title, for whoever has tried in another way. It releases nothing.

    None: no such question is open, or the message is for another one.
    """
    said = [w.casefold() for w in re.findall(r"\w+", _one_form(text))]
    numbers = {int(w) for w in said if w.isdecimal()}
    rest = {w for w in said if not w.isdecimal()}
    bare = _yes_or_no(_one_form(text), True) is not None
    if not (bare or (rest and rest <= _ABOUT_A_WORD)):
        return None
    waiting = [word.id for word in memory.waiting_words(conn, member_id)]
    waiting += [n for w in _state(member_id).waits for n in w.words if n not in waiting]
    open_ones = [n for n in waiting if chat_facts.open_words(conn, member_id, [n], now)]
    if not open_ones or (numbers and not numbers & {*open_ones}):
        return None
    if not numbers and rest <= {"ja", "nein", "ok", "okay", "bitte"}:
        asked = _asked(member_id, now)
        # after a proposal, or a question of part V9, it belongs there, and an `ok` at any time to a reminder
        if asked in ("proposal", "who") or _answers_v9(conn, member_id, now):
            return None
        if asked is None and not rest & {"ja", "nein"}:
            return None
    return "\n".join([WITH_THE_NUMBER, *chat_facts.open_words(conn, member_id, open_ones, now)])


def about_a_letter(text: str) -> str | None:
    """The line below "Das habe ich nicht verstanden" for a text that was only forwarded."""
    if not _is_long(text):
        return None
    return f"Das sieht nach einem Brief aus. Soll ich einen Plan daraus machen? Schreib: {_cmd('plane das')}"


def _no_letter(cause: thinking.Cause, word: Literal["plane", "plane das"]) -> str:
    """Nothing came of a long text, and the code cannot read one."""
    own = _cmd("plane", text=f"{GAP} am {GAP}")
    if cause == "health":
        return (
            "Da geht es auch um Gesundheit, darum schicke ich den Text nicht an Claude. Schreib mir, was "
            f"zählt, ohne dieses Thema: {own}"
        )
    if cause == "stays":
        return f"{STAYS_HERE} Schreib mir nur, was zu planen ist: {own}"
    if cause not in _TRY_AGAIN:
        return _WHY_NOT[cause]
    if cause == thinking.UNUSABLE:
        return f"{NOTHING_USEFUL} Erzähl mir etwas mehr, zum Beispiel wer kommt und was schon feststeht: {own}"
    again = f"mit: {_cmd('plane das')}" if word == "plane das" else "mit demselben Text."
    return f"{_WHY_NOT[cause]} Versuch es später noch einmal {again}\nEilt ein Tag, dann schreib: {own}"


def _earlier(conn: sqlite3.Connection, member_id: int, now: int) -> str:
    """The letter that still waits, or the message before this one if `plane das` can mean it: no command, no answer, no
    word of another part."""
    text = _one_form(_state(member_id).letter or _state(member_id).earlier)
    names = [p.name for p in _parents(conn, member_id) if p.name is not None]
    is_other = (
        len(_words(text)) < 2
        or command(text, names) is not None
        or _yes_or_no(text, True) is not None
        or is_help(text)
        or state.command(text) is not None
        or parse.snooze(text, datetime.fromtimestamp(now, TZ)) is not None
        or chat_facts.is_command(text)
    )
    if is_other:
        raise _No(
            f"Welchen Text meinst du? Schick ihn mir noch einmal und gleich danach: {_cmd('plane das')}\n"
            f"Oder schreib es selbst: {_cmd('plane', text=GAP)}"
        )
    return text


def _plan_letter(
    conn: sqlite3.Connection,
    member_id: int,
    got: Command,
    now: int,
    engine: brain.Engine | None,
    send_now: Callable[[str], object] | None,
) -> str:
    """`plane das`: the message before, as a text from outside. The code alone makes no plan of it."""
    text = _earlier(conn, member_id, now)
    if _is_long(text):
        _state(member_id).letter = text
    private = got.text != "" or (not _is_long(text) and _for_me(text)[1])
    first = partial(_who_first, conn, member_id, "letter", text, now, engine, private)
    result = _thought(conn, member_id, text, "text", None, private, now, engine, send_now, first)
    if isinstance(result, str):
        return result
    shown = None if result.cause is not None else _after_a_run(conn, member_id, result, now, private)
    if shown is None:
        cause = result.cause or thinking.UNUSABLE
        if cause not in _TRY_AGAIN:
            _state(member_id).letter = ""
        return _no_letter(cause, "plane das")
    _state(member_id).text = _state(member_id).earlier = _state(member_id).letter = (
        ""  # it is planned: the same command must not plan it twice
    )
    return shown


def _plan_understood(
    conn: sqlite3.Connection,
    member_id: int,
    text: str,
    now: int,
    engine: brain.Engine | None,
    send_now: Callable[[str], object] | None,
) -> str:
    """A sentence that Claude has understood as a plan. Its own words are taken, never what Claude made of them, and
    without a second answer of Claude nothing is stored."""
    if _is_long(text):
        _state(member_id).letter = text
    first = partial(_who_first, conn, member_id, "sentence", text, now, engine)
    result = _ordered(conn, member_id, text, now, engine, send_now, first)
    if isinstance(result, str):
        return result
    shown = None if result.cause is not None else _after_a_run(conn, member_id, result, now, _for_me(text)[1])
    if shown is not None:
        _state(member_id).letter = ""
    word: Literal["plane", "plane das"] = "plane das" if len(_words(text)) > 1 else "plane"  # as in `_earlier`
    return _no_letter(result.cause or thinking.UNUSABLE, word) if shown is None else shown


ANSWERS_GONE: Final = "Was du vorher dazu geantwortet hast, war nur für dich, das habe ich gestrichen."


def _after_a_run(
    conn: sqlite3.Connection,
    member_id: int,
    result: thinking.Result,
    now: int,
    private: bool,
    old: memory.Entry | None = None,
    had_answers: bool = False,
    is_unjudged: bool = False,
) -> str | None:
    """What a run has stored for this parent, and what did not get in: a plan of both in portions, everything else in
    full. None: nothing for this parent. `is_unjudged`: `old` was only there until Claude has judged the order. If
    something is only for the other one, this parent must not learn that there is anything. `private`: the parent wanted
    it so; everything else moss itself has made private, and says so."""
    mine = [number for member, number in result.private if member == member_id]
    is_new = result.number is not None and (old is None or result.number != old.id)
    numbers = [*mine, *([result.number] if is_new and result.number is not None else [])]  # the talk is about the last
    hints = [] if len(mine) < len(result.private) else _hints(conn, member_id, result, numbers, now)
    if not numbers:
        return "\n".join(hints) or None
    if (short := _in_portions(conn, member_id, result, now, old, is_unjudged)) is not None:
        if old is not None and memory.entry(conn, member_id, old.id) is None:
            _newer[old.id] = numbers[-1]
            if had_answers and old.private:
                hints.append(ANSWERS_GONE)
        return below("\n".join(hints), short)
    lines = []
    if old is not None and memory.entry(conn, member_id, old.id) is None:
        [*_, new] = numbers
        _newer[old.id] = new
        gone = f" {ANSWERS_GONE}" if had_answers and old.private and new == result.number else ""
        lines.append(f"Das ist jetzt Vorschlag {new}, vorher {old.id}.{gone}")
    for number in numbers:
        if number in mine and not private:
            memory.set_marker(conn, f"guessed-{number}", "1")
        lines.append(_show_proposal(conn, member_id, number, now) or ENTRY_FAILED_TEXT)
    return below("\n".join(hints), *lines)


def _in_portions(
    conn: sqlite3.Connection,
    member_id: int,
    result: thinking.Result,
    now: int,
    old: memory.Entry | None,
    is_unjudged: bool,
) -> str | None:
    """The part of a run that this parent has to read now. None: `portions` wants all of it shown, or the run was about
    more than one plan of both."""
    number = result.number
    entry = None if number is None else memory.entry(conn, member_id, number)
    if number is None or entry is None or any(member == member_id for member, _ in result.private):
        return None
    is_there = old is not None and memory.entry(conn, member_id, old.id) is not None
    if old is not None and not is_there and not is_unjudged and isinstance(old.content, Plan):
        return _what_changed(conn, member_id, old.content, entry, now)
    if portions.first_look(conn, member_id, entry) is None:
        return None
    return _show_first(conn, member_id, number, now, result.why_now, adds=is_there, names=is_unjudged)


def _hints(
    conn: sqlite3.Connection, member_id: int, result: thinking.Result, numbers: Sequence[int], now: int
) -> list[str]:
    """What the parent who has asked should know beside the proposal."""
    today, lines = _today(now), []
    plans = [e.content for n in numbers if (e := memory.entry(conn, member_id, n)) and isinstance(e.content, Plan)]
    asked = {day for plan in plans for question in plan.questions for day in thinking.days_in(question, today)}
    left = [_day(day, today) for day in result.missing if day not in asked]
    if left:
        lines.append(f"Diese Tage sind noch nicht eingeplant: {', '.join(left)}")
    if result.dropped_steps:
        some = "Ein Schritt passte" if result.dropped_steps == 1 else f"{result.dropped_steps} Schritte passten"
        lines.append(f"{some} nicht hinein.")
    if result.dropped_gifts:
        lines.append(ABOUT_A_PRESENT)
    for step, day in result.moved:
        if step.id is not None:
            to = _cmd("verschiebe", step.id, text=_typed_day(day, now))
            lines.append(f"{_dated([step], today)} läuft schon. Soll er auf {_day(day, today)}, dann schreib: {to}")
    for step in result.kept:
        now_at = [s.id for plan in plans for s in plan.steps if (s.text, s.due_on) == (step.text, step.due_on) and s.id]
        gone = f" Gilt sie nicht mehr, schreib: {_cmd('streiche', now_at[0])}" if now_at else ""
        lines.append(f"Die Frist {_dated([step], today)} habe ich stehen lassen.{gone}")
    return lines


# ---- answers to a plan ----


def _not_done(
    conn: sqlite3.Connection, member_id: int, answers: Mapping[int, list[thinking.Reply]]
) -> dict[int, list[thinking.Reply]]:
    """Without those to a plan that is done: they only wait there because `zurück` may open it again."""
    plans = {number: memory.entry(conn, member_id, number) for number in answers}
    return {n: found for n, found in answers.items() if (plan := plans[n]) is None or plan.status != "done"}


def _last_answers(
    conn: sqlite3.Connection, member_id: int, now: int, *, to_think: bool = False
) -> tuple[int, tuple[thinking.Reply, ...]]:
    """The plan that was answered last, and all that waits for it. `to_think`: rather one that is not done."""
    answers = _answers(conn, member_id)
    answers = (to_think and _not_done(conn, member_id, answers)) or answers
    if answers:
        number = [*answers][-1]
        return number, tuple(answers[number])
    shown = _state(member_id).shown
    if shown is not None and _state(member_id).thought == (number := _current(shown.number)):
        raise _No(f"Deine Antworten sind schon drin. {how_to_undo(number)}")
    if shown is not None and shown.questions:
        try:
            _plan_for_claude(conn, member_id, "antwort", number, now)
        except _No:  # it is closed by now
            pass
        else:
            raise _No(
                f"Du hast noch nichts geantwortet. Schreib: {_cmd('antwort', number, text=GAP)}\n"
                f"Ohne Antworten denke ich neu nach mit: {_cmd('denk', number)}"
            )
    raise _No(f"Du hast noch nichts geantwortet. Einen Schritt hakst du ab mit erledigt und seiner Nummer. {SHOW_ALL}")


def how_to_undo(number: int) -> str:
    return (
        f"Soll etwas anders sein, schreib: {_cmd('antwort', number, text=GAP)} Alles weglassen: {_cmd('nein', number)}"
    )


def _take_back(conn: sqlite3.Connection, member_id: int, now: int) -> str:
    moved, noted = _state(member_id).moved, answered_at(conn, member_id)
    if moved is not None and (noted is None or noted <= moved.at):
        if (said := _move_back(conn, member_id, now)) is not None:
            return said
    number, waiting = _last_answers(conn, member_id, now)
    notes = memory.notes(conn, member_id)[number]
    count = sum(note.at == notes[-1].at for note in notes)  # the whole message
    left, gone = waiting[:-count], waiting[-count:]
    for _ in gone:
        memory.strike_note(conn, member_id)
    rest = f"Es bleiben: {_quoted(map(_short_reply, left))}." if left else "Jetzt ist keine Antwort mehr notiert."
    return f"Gestrichen: {_quoted(map(_short_reply, gone))}. {rest}"


_IS_USED_UP: Final = re.compile(
    r"\b(?:ist|sind|wird|werden|fast|haben) (?:\w+ ){0,2}(?:alle|leer|aufgebraucht|knapp)\W*\Z"
)
_BEGINS_ANEW: Final = re.compile(  # said long after the questions, it is rather something new than an answer
    r"\A(?:und |bitte |noch )?(?:(?:wir|ich) (?:muss|muessen|brauchen?|will|wollen|moechten?|soll\w*|fahren?|gehen?"
    r"|hab|haben?|bekommen?|kaufen?|hole?n?)|kauf\w*|bestell\w*|besorg\w*|buch\w*|ruf\w*|mach\w*|hol\w*|bring\w*"
    r"|denkt?|merk\w*|notier\w*)\b|\bnicht vergessen\b"
)
_ANOTHER_FEAST: Final = re.compile(r"\b\w{3,}fest\b|\w*(?:taufe|hochzeit|jubilaeum)\b")
_NO_NAME_OF_IT: Final = _set("vorhaben geburtstag geburtstages feier planen fuer von mit und der die das am im zum")


def speaks_about(conn: sqlite3.Connection, member_id: int, number: int, text: str, now: int) -> bool | None:
    """Does the text name the day, the person or the thing of this plan? False: it names another day, or the birthday
    of somebody else. None: it says nothing about that."""
    entry = memory.entry(conn, member_id, _current(number))
    if entry is None or not isinstance(entry.content, Plan):
        return False
    plan, today = entry.content, _today(now)
    days, names_a_day = _named_days(text, today)
    known = {*_words(f"{plan.title} {plan.occasion or ''}")} - _NO_NAME_OF_IT
    told = (memory.entry(conn, member_id, one) for one in _state(member_id).told)
    known |= {word for one in told if one is not None for word in _words(memory.label(one.content))}
    called = {
        key(word)
        for n, word in enumerate(_WORD.findall(text))
        if not word.isdecimal() and (not is_known(word, n == 0) or key(word) in thinking._KIN | thinking._RELATED)
    }
    is_named = any(word in known or word.removesuffix("s") in known for word in _words(text) if len(word) > 2)
    if any(_is_on(plan, day) for day in days):
        return True
    if thinking.is_birthday(text) and called and not is_named:
        return False
    if names_a_day and days:
        return False
    is_feast = _IS_A_FEAST.search(thinking._fold(plan.title)) is not None
    return True if is_named or (is_feast and is_about_a_party(text)) else None


def _is_something_else(conn: sqlite3.Connection, member_id: int, number: int, text: str, talk: Talk, now: int) -> bool:
    """A message without a letter that is no answer, though the talk runs: "Milch ist alle", another feast."""
    if _MARK.match(_one_form(text)) or not _is_running(talk, now):
        return False
    folded = thinking._fold(text)
    # "am 6.3. ist Sommerfest", but "die Feier ist am 27.2." can be the answer to "am Geburtstag selbst?"
    is_occasion = thinking.is_birthday(text) or _ANOTHER_FEAST.search(folded) is not None
    is_other = is_occasion and speaks_about(conn, member_id, number, text, now) is False
    return is_other or _IS_USED_UP.search(folded) is not None


def _is_last_said(conn: sqlite3.Connection, member_id: int, shown: _Shown, now: int) -> bool:
    """Are the questions of this plan the last thing that moss has said to this parent?"""
    offered, at = _state(member_id).offered
    is_it = bool(shown.questions) and _current(offered) == _current(shown.number)
    return is_it and 0 <= now - at <= ANSWER_SECONDS and receipt.is_last(conn, member_id, at, now)


_I_DO_IT: Final = re.compile(r"(?:ja )?(?:das )?mache? ich(?: das)?|(?:ja )?ich mache? (?:das|es)")


def shortly_answered(conn: sqlite3.Connection, member_id: int, text: str, now: int) -> int | None:
    """The plan whose one question "ja", "nein" or "mache ich" answers, because nothing was said since. None: they mean
    what they always mean."""
    said, shown = confirm.read_answer(text), _state(member_id).shown
    if not (said is not None and said.is_plain) and _I_DO_IT.fullmatch(" ".join(_words(text))) is None:
        return None
    if shown is None or shown is _state(member_id).unread or len(shown.questions) != 1:
        return None
    [question], number, last = shown.questions.values(), _current(shown.number), _state(member_id).before
    entry = memory.entry(conn, member_id, number)
    if entry is None or entry.status != "active" or not _is_still_asked(conn, member_id, shown, text, now):
        return None
    if last.free and 0 <= now - last.at <= TALK_SECONDS:
        return None  # who does the next step
    known = keep.plan_questions(conn, member_id).get((number, question))
    is_a_guess = known is not None and known.told_on is not None  # then a "nein" is about what moss plans with
    return None if is_a_guess else number


def is_answer(conn: sqlite3.Connection, member_id: int, text: str, now: int) -> bool:
    """Is this an answer to the questions of a plan? With the letter of one at any time, else only while they are the
    last thing moss has said. Changes nothing."""
    shown, talk = _state(member_id).shown, talk_with(member_id)
    if shown is None or talk is None:
        return False
    text, names = _one_form(text), [p.name for p in _parents(conn, member_id) if p.name is not None]
    if command(text, names) is not None:
        return False
    if shortly_answered(conn, member_id, text, now) is not None:
        return True
    if _MARK.match(text):
        parts = split_answer(text, talk.letters)
        return parts is not None and parts[0].letter is not None
    if not _is_last_said(conn, member_id, shown, now):
        return False
    talk = replace(talk, since=now) if _is_still_asked(conn, member_id, shown, text, now) else talk
    if _is_something_else(conn, member_id, shown.number, text, talk, now):
        return False
    active = memory.entries(conn, member_id, "plan", "active")
    is_other = partial(chat_facts.is_command, is_asked=True)
    return reading(text, talk, now=now, parents=names, active=active, is_other=is_other) is not None


_NOT_NEEDED: Final = re.compile(
    r"(?:(?:das|den|die|es) )?(?:brauchen wir (?:doch )?nicht(?: mehr)?|(?:ist )?(?:doch )?nicht (?:mehr )?noetig"
    r"|streichen)"
)


def not_needed(conn: sqlite3.Connection, member_id: int, text: str, now: int) -> str | None:
    """ "brauchen wir nicht" on the day of a step: shall it go? None: several are due today or none, or something else
    was asked."""
    shown = _state(member_id).shown
    if _NOT_NEEDED.fullmatch(" ".join(_words(text))) is None or confirm.waiting(conn, member_id):
        return None
    if shown is not None and _is_last_said(conn, member_id, shown, now):
        return None
    due = [
        _Target(entry, entry.content, step)
        for entry in memory.entries(conn, member_id, "plan", "active")
        if isinstance(entry.content, Plan)
        for step in entry.content.steps
        if step.status == "open" and step.due_on == _today(now) and step.member_id in (None, member_id)
    ]
    return _drop(conn, member_id, due, now) if len(due) == 1 else None


_A_TIME: Final = re.compile(r"\b\d{1,2}(?::\d\d| ?uhr)\b")


def _is_still_asked(conn: sqlite3.Connection, member_id: int, shown: _Shown, text: str, now: int) -> bool:
    """Later than `TALK_SECONDS`, but this question is still the last thing moss has said to this parent: the morning
    briefing is read at noon. A message with a day or a time can be a new date, then moss asks whether it belongs."""
    entry = None if shown.since is None else memory.entry(conn, member_id, _current(shown.number))
    if entry is None or not (entry.status == "active" or is_short(member_id, entry.id)):
        return False
    if not _is_last_said(conn, member_id, shown, now):
        return False
    is_dated = bool(thinking.days_in(text, _today(now))) or _A_TIME.search(thinking._fold(text)) is not None
    return not is_dated or any(thinking._asks_for(question)[0] for question in shown.questions.values())


def _free_answer(
    conn: sqlite3.Connection, member_id: int, text: str, now: int, parents: Sequence[_Parent]
) -> str | None:
    """An answer with a letter, or without anything as long as the talk runs. None: the message is for the others."""
    talk, names = talk_with(member_id), [p.name for p in parents if p.name is not None]
    last = _state(member_id).shown
    if last is not None and talk is not None and _is_still_asked(conn, member_id, last, text, now):
        talk = replace(talk, since=now)
    if last is not None and talk is not None and _is_something_else(conn, member_id, last.number, text, talk, now):
        return None
    active = memory.entries(conn, member_id, "plan", "active") if _is_running(talk, now) else ()
    is_asked = last is not None and _is_last_said(conn, member_id, last, now)
    is_other = partial(chat_facts.is_command, is_asked=is_asked)
    got = reading(text, talk, now=now, parents=names, active=active, is_other=is_other)
    try:
        if isinstance(got, AskBack):
            asks = got.missing != "number" or any(
                isinstance(e.content, Plan) and e.content.questions and confirm.can_answer(e, e.content, now)
                for e in memory.entries(conn, member_id, "plan", "proposed")
            )
            return _ask_back(conn, member_id, got, now, parents) if asks else None
        shown = _state(member_id).shown
        if shown is None or not isinstance(got, Matches | tuple):
            return None
        number = _current(shown.number)
        if isinstance(got, Matches):
            _, plan = _open_plan(conn, member_id, number, now)
            way = _cmd("antwort", number, text=GAP)
            said = _by_words(conn, member_id, "erledigt", text, "", now, parents)
            return f"{said}\nIst es eine Antwort zu {quote(plan.title)}, schreib: {way}"
        taken = _take_answers(conn, member_id, number, text, shown.questions, now, frozenset())
        if isinstance(taken, str):
            return taken
        _state(member_id).taken = taken
        return _noted_text(conn, taken)
    except _No as no:
        return no.reply


@dataclass(frozen=True, repr=False)
class _Taken:
    """What of a message was noted for this plan. `asked`: the questions by their letters. `before`: what was noted
    already. `left_out`: why a part of the message was not taken."""

    entry: memory.Entry
    plan: Plan
    asked: Mapping[str, str]
    before: tuple[thinking.Reply, ...]
    kept: tuple[str, ...]
    left_out: str


_QUOTES: Final = re.compile('[„“”«»"]')  # the store keeps none and would leave a gap
_OTHER_STEP: Final = re.compile(  # "zusammen mit 5", "nach Nr. 5". Not "mit 11 Kindern" and "nach 13 Uhr"
    r"\b(?:(?P<how>(?:mit|wie|nach|vor|zu) )?(?:nr\.?|schritt|punkt) (?P<named>\d{1,9})\b"
    r"|(?P<with>zusammen mit|wie|zu) (?P<last>\d{1,9})(?=\W*\Z))",
    re.IGNORECASE,
)


def _about_steps(plan: Plan, parts: Iterable[Part]) -> tuple[Part, ...]:
    """The number of a step means nothing to Claude and changes with the proposal: its text stands there instead. A mere
    yes to a step says nothing new, it is in the plan."""
    texts = {step.id: step.text for step in plan.steps}

    def named(m: re.Match[str]) -> str:
        number = int(m["named"] or m["last"])
        how = (m["how"] or m["with"] or "").strip()
        return f"{how} {texts[number]}".strip() if number in texts else m[0]

    found = []
    for part in (replace(part, text=_QUOTES.sub("", part.text)) for part in parts):
        if part.step is None:
            found.append(part)
        elif (bare := _yes_or_no(part.text, True)) is None or not bare.yes:
            found.append(Part(None, f"{texts[part.step]}: {_OTHER_STEP.sub(named, part.text)}"))
    return tuple(found)


def _without_what_stays(
    conn: sqlite3.Connection, member_id: int, parts: tuple[Part, ...], text: str
) -> tuple[tuple[Part, ...], str]:
    """The answers that may go to Claude, and what moss says about those that stay here. The others
    go only if each stands behind its own letter: else the lines beside it can belong to it."""
    is_held = _has_to_stay(conn, member_id, text)  # first, so that the small model sees the parts only if it has to
    kept = [p for p in parts if _has_to_stay(conn, member_id, p.text) or (is_held and local.here().stays(p.text))]
    if not kept and not is_held:
        return parts, ""
    is_ill = any(_is_about_health(conn, member_id, one) for one in (text, *(part.text for part in kept)))
    left = tuple(part for part in parts if part not in kept)
    is_clear = bool(kept) and all(part.letter is not None for part in parts)
    if not left or (is_clear and not _has_to_stay(conn, member_id, "\n".join(part.text for part in left))):
        why = "klingt nach Gesundheit" if is_ill else "bleibt hier auf dem Gerät"
        return left, f"Das {why}, das nehme ich nicht mit."
    what = f": {_quoted(_short(part.text) for part in kept)}" if kept else ""
    why = "klingt nach Gesundheit und bleibt hier" if is_ill else "bleibt hier auf dem Gerät"
    raise _No(
        f"Etwas davon {why}{what}. Darum habe ich aus dieser "
        "Nachricht nichts notiert. Schick mir den Rest bitte noch einmal ohne das."
    )


def _put_aside(conn: sqlite3.Connection, member_id: int, entry: memory.Entry, named: Iterable[str], now: int) -> str:
    """A message was refused because of a present for a parent: what is noted before and after it can be that present.
    So `fertig` does not share it, all of it stands beside the plan for its writer alone, until they use one of the
    commands that share it (`_may_share`). `named`: those that the refusal names. What moss says about it."""
    for number in _plans_of(conn, entry):
        memory.set_marker(conn, f"present-{member_id}-{number}", "1")
    going = memory.notes(conn, member_id).get(entry.id, ())
    ways = [_cmd("antwort", entry.id, text=note.text) for note in going]
    _note_named(member_id, now, [*named, *ways])
    if not going:
        return ""
    with memory._transaction(conn):
        kept = [(note.question, thinking._storable(note.text, 500)) for note in going]
        memory.keep_answers(conn, member_id, entry.id, kept, now, alone=True)
        memory.drop_notes(conn, member_id, [note.id for note in going])
    texts = _quoted(_short(note.text) for note in going)
    more = "Sollt ihr es beide lesen, schreib" if len(ways) == 1 else "Sollt ihr etwas davon beide lesen, zum Beispiel"
    return f"{texts} habe ich nur für dich notiert. {more}: {ways[0]}"


def _is_about_a_present(conn: sqlite3.Connection, member_id: int, entry: memory.Entry) -> bool:
    return any(memory.marker(conn, f"present-{member_id}-{number}") == "1" for number in _plans_of(conn, entry))


def _may_share(conn: sqlite3.Connection, member_id: int, entry: memory.Entry) -> None:
    for number in _plans_of(conn, entry):
        memory.set_marker(conn, f"present-{member_id}-{number}", "0")


def _take_answers(
    conn: sqlite3.Connection,
    member_id: int,
    number: int,
    text: str,
    asked: Mapping[str, str] | None,
    now: int,
    named: frozenset[str],
) -> _Taken | str:
    """Only noted, for this parent alone: `fertig` sends it. `asked`: the questions the parent has read, by their
    letters; None: the ones the plan has now. What comes of it stands in the plan, so a present is judged as in a
    note. A text: moss wants to know something first, or both read it already."""
    entry, plan = _plan_for_claude(conn, member_id, "antwort", number, now)
    held = chat_facts.hold(conn, member_id, text, now)  # now, because it is sent later
    if held is not None:
        return held
    questions = lettered(plan) if asked is None else asked
    parts = split_answer(text, tuple(questions), {step.id for step in plan.steps if step.id is not None})
    if parts is None or GAP in text:
        raise _No(f"{NOTHING_CHANGED} Schreib deine Antwort dahinter: {_cmd('antwort', entry.id, text=GAP)}")
    parts = _about_steps(plan, parts)
    if entry.status == "active" and len(questions) == 1 and asked is not None:  # moss has asked just this
        parts = tuple(replace(part, letter=part.letter or next(iter(questions))) for part in parts)
    if not entry.private and _for_me(text)[1]:
        raise _No(
            f"Du willst es für dich behalten, aber {quote(plan.title)} könnt ihr beide lesen. Notiert ist "
            f"es nicht. Nur für dich geht: {_cmd('plane', text=f'privat {GAP}')}"
        )
    before = tuple(_answers(conn, member_id).get(entry.id, []))
    if not entry.private:
        only = next(iter(questions.values())) if len(questions) == 1 else None

        # judged as a whole: "eine silberne Kette" is one because of the line below it
        new = [(part.text, only if part.letter is None else questions[part.letter]) for part in parts]
        gift = _gift_in(conn, member_id, entry, plan, new, map(_answer_of, before)) if parts else ""
        again = _cmd("antwort", entry.id, text=" ".join(text.split()))
        if gift == "named":
            aside = _put_aside(conn, member_id, entry, [], now)
            nothing = "es nicht" if len(parts) == 1 else "aus dieser Nachricht nichts"
            raise _No(
                f"Das klingt nach einem Geschenk, und {quote(plan.title)} könnt ihr beide lesen. "
                f"Ich habe {nothing} notiert. Nur für dich geht: {_cmd('plane', text=f'privat {GAP}')}"
                f"{aside and f'\nAuch {aside}'}"
            )
        cleared, is_cleared = _state(member_id).no_present, _is_cleared(conn, member_id, text)
        if gift == "unclear" and again in named:
            _may_share(conn, member_id, entry)
            if is_cleared:
                cleared.add(entry.id)
        elif gift == "unclear" and not (is_cleared and entry.id in cleared):
            aside = _put_aside(conn, member_id, entry, [again], now)
            raise _No(
                f"Ist das ein Geschenk für einen von euch? {quote(plan.title)} könnt ihr beide lesen, darum "
                f"ist es noch nicht notiert. Soll es trotzdem hinein, schreib: {again}{aside and f'\nAuch {aside}'}"
            )
        if parts and (said := _for_both_now(conn, member_id, entry, plan, parts, again, now, named)) is not None:
            return said
    parts, left_out = _without_what_stays(conn, member_id, parts, text)
    length = max((len(thinking._storable(part.text, len(text) + MAX_NAMED)) for part in parts), default=0)
    if length > memory.MAX_NOTE:
        raise _No(
            f"Das ist zu lang, {length} Zeichen, höchstens {memory.MAX_NOTE} gehen. Notiert ist es nicht. "
            "Schick es mir bitte in Teilen."
        )
    kept = [
        (None if part.letter is None else questions[part.letter], thinking._storable(part.text, memory.MAX_NOTE))
        for part in parts
    ]
    if len(before) + len(kept) > MAX_ANSWERS:
        raise _No(
            f"Mehr als {MAX_ANSWERS} Antworten auf einmal gehen nicht. Schreib erst {_cmd('fertig')}, dann diese."
        )
    try:
        memory.add_notes(conn, member_id, entry.id, kept, now)
    except memory.EntryError:
        raise _No("Ein Zeichen darin kann ich nicht speichern, notiert ist es nicht.") from None
    _talk_about(member_id, now)
    _shown_now(member_id, entry.id, questions, now, runs=entry.status == "proposed")
    if not entry.private and _is_about_a_present(conn, member_id, entry):
        return " ".join(filter(None, (left_out, _put_aside(conn, member_id, entry, [], now))))
    return _Taken(entry, plan, questions, before, tuple(one for _, one in kept), left_out)


MAX_NAMED: Final = 2 * MAX_STEP  # what the text of a step adds to an answer that names its number


def _note_answer(
    conn: sqlite3.Connection,
    member_id: int,
    number: int,
    text: str,
    asked: Mapping[str, str] | None,
    now: int,
    named: frozenset[str],
) -> str:
    taken = _take_answers(conn, member_id, number, text, asked, now, named)
    return taken if isinstance(taken, str) else _noted_text(conn, taken)


def _noted_text(conn: sqlite3.Connection, taken: _Taken) -> str:
    entry, plan, before = taken.entry, taken.plan, taken.before
    if not taken.kept:
        if not taken.left_out:
            return f"Gut, das bleibt so in {quote(plan.title)}. Einplanen: {_cmd('ja', entry.id)}"
        return f"{taken.left_out}{' Deine anderen Antworten bleiben.' if before else ''}"
    noted = [*map(_answer_of, before), *taken.kept]
    said = f"Notiert für {quote(plan.title)}: {_quoted(map(_short, noted))}."
    ways = f"Mit {_cmd('fertig')} denke ich neu nach, mit {_cmd('zurück')} fällt die letzte Antwort weg."
    is_first = not before and _will_be_for_both(conn, entry)  # once for all that is noted together
    return " ".join(filter(None, (taken.left_out, said, ways, BOTH_WILL_READ if is_first else "")))


def _for_both_now(
    conn: sqlite3.Connection,
    member_id: int,
    entry: memory.Entry,
    plan: Plan,
    parts: Sequence[Part],
    again: str,
    now: int,
    named: frozenset[str],
) -> str | None:
    """The same answer once more that moss has kept for this parent alone. If moss has just named this command, both may
    read it from now on. Claude has had it already. None: it is a new answer."""
    own = {one.text: one.question for one in keep.answers(conn, member_id).get(entry.id, ()) if one.is_own}
    texts = [thinking._storable(part.text, 500) for part in parts]
    if not all(text in own for text in texts):
        return None
    if again not in named:
        _note_named(member_id, now, [again])
        raise _No(f"Das habe ich schon für dich allein aufgehoben. Sollt ihr es beide lesen, schreib: {again}")
    _may_share(conn, member_id, entry)
    memory.keep_answers(conn, member_id, entry.id, [(own[text], text) for text in texts], now)
    return f"Das steht jetzt bei {quote(plan.title)}. Ihr könnt es beide lesen."


BOTH_WILL_READ: Final = "Nach fertig lest ihr das beide."
BOTH_READ_THEN: Final = "Danach lest ihr das beide."


def _will_be_for_both(conn: sqlite3.Connection, entry: memory.Entry) -> bool:
    """A plan that Claude has not judged yet can become one for both."""
    return not entry.private or _is_unjudged(conn, entry.id)


def _never_sent(entry: memory.Entry, plan: Plan, *, is_ill: bool) -> str:
    why = "hat mit Gesundheit zu tun, das" if is_ill else "bleibt hier auf dem Gerät, das"
    return (
        f"{quote(plan.title)} {why} schicke ich nicht an Claude. Eigene Schritte gehen so: "
        f"{_cmd('dazu', entry.id, text=GAP)}"
    )


def _think_again(
    conn: sqlite3.Connection,
    member_id: int,
    number: int,
    replies: Sequence[thinking.Reply],
    now: int,
    engine: brain.Engine | None,
    send_now: Callable[[str], object] | None,
) -> str:
    """`fertig` and `denk 14`. If it fails the answers stay. They passed the hold when they were noted, but since then
    moss may have asked for a name, or one was forgotten."""
    try:
        entry, plan = _plan_for_claude(conn, member_id, "denk", number, now)
    except _No:
        if replies and number in _not_done(conn, member_id, _answers(conn, member_id)):  # they lead nowhere any more
            _drop_answers(conn, member_id, number)
        raise
    if (question := _who_first(conn, member_id, "again", str(entry.id), now, engine)) is not None:
        return question
    noted = memory.notes(conn, member_id).get(entry.id, ()) if replies else ()
    gone, tell = "", _announce(send_now)
    if noted and engine is not None and local.here().is_set_up():
        tell()
    if kept := [note for note in noted if local.here().is_yes(note.text)]:  # noted while nobody could say so
        memory.drop_notes(conn, member_id, [note.id for note in kept])
        gone = f"{_quoted(_short(note.text) for note in kept)} bleibt hier auf dem Gerät, das nehme ich nicht mit."
        noted, replies = tuple(note for note in noted if note not in kept), _answers(conn, member_id).get(entry.id, [])
        if not replies:
            return gone
    for reply in replies:
        held = chat_facts.hold(conn, member_id, _answer_of(reply), now)
        if held is not None:
            stay = f"Deine Antworten zu {quote(plan.title)} bleiben notiert. Danach: {_cmd('fertig')}"
            return below(gone, held, stay)
    unjudged, had_answers = _is_unjudged(conn, entry.id), entry.id in keep.answers(conn, member_id)
    result = _with_patience(
        lambda announce: thinking.refine(
            conn,
            None if engine is None else engine.door,
            entry.id,
            replies,
            thinking.shared_calendar(conn, _today(now)),
            asked_by=member_id,
            now=now,
            announce=announce,
            is_harmless=not entry.private and _are_harmless(conn, member_id, entry, plan, replies, _today(now)),
            used=[note.id for note in noted],
        ),
        send_now,
        tell,
    )
    if result.cause not in (None, "nothing"):
        raise _No(below(gone, _not_thought(conn, member_id, entry, plan, result.cause, bool(replies), now)))
    shown = _after_a_run(conn, member_id, result, now, entry.private and not unjudged, entry, had_answers, unjudged)
    if shown is None or (result.cause == "nothing" and not result.settled):
        shown = below(_nothing_new(conn, member_id, entry.id, plan, result, replies, now), shown)
    if result.is_kept_alone:
        shown = below(shown, _kept_alone(conn, member_id, entry, plan, result, replies, now))
    others = _not_done(conn, member_id, _answers(conn, member_id))
    waits = f"Zu einem anderen Plan hast du noch Antworten. Auch dafür: {_cmd('fertig')}" if others else ""
    return below(gone, shown, waits)


def _nothing_new(
    conn: sqlite3.Connection,
    member_id: int,
    number: int,
    before: Plan,
    result: thinking.Result,
    replies: Sequence[thinking.Reply],
    now: int,
) -> str:
    """The plan is as it was. What moss wants to know next, or how to go on with a proposal."""
    entry = memory.entry(conn, member_id, number)
    said = f"{FRIENDLY if replies else NO_IDEA}{'' if result.is_kept_alone else _what_was_cut(replies)}"
    if entry is None or entry.private or entry.health:
        return f"{said} Ansehen: {_cmd('zeig', number)}"
    if _state(member_id).thinks_on:  # below the "Eingeplant."
        rest = _after_yes(conn, member_id, entry, now, before.questions)
        return said if rest is None else rest
    question = _asks(conn, member_id, entry, now, before.questions)
    if entry.status == "proposed" and is_short(member_id, number):
        _seen(conn, member_id, entry, (), now)
        return below(said, question, _closing(is_all=False))
    return below(said, question)


def _what_was_cut(replies: Sequence[thinking.Reply]) -> str:
    is_cut = any(len(thinking._storable(_answer_of(reply), memory.MAX_NOTE)) > 500 for reply in replies)
    return " Von einer langen Antwort sind es nur die ersten 500 Zeichen." if is_cut else ""


def _plans_of(conn: sqlite3.Connection, entry: memory.Entry) -> set[int]:
    """Where the answers to this plan stand: beside it, or beside the plan that it extends."""
    link = memory.marker(conn, f"extends-{entry.id}")
    return {entry.id} if link is None else {entry.id, int(link)}


def _kept_alone(
    conn: sqlite3.Connection,
    member_id: int,
    entry: memory.Entry,
    plan: Plan,
    result: thinking.Result,
    replies: Sequence[thinking.Reply],
    now: int,
) -> str:
    """What became of the answers that only their writer reads, and how both can read them after all."""
    places = _plans_of(conn, entry) | ({result.number} if result.number else set())
    texts = {thinking._storable(_answer_of(reply), 500) for reply in replies}
    beside = keep.answers(conn, member_id).items()
    own = [(number, one.text) for number, all_ in beside for one in all_ if number in places and one.is_own]
    own = [(number, text) for number, text in own if text in texts]
    if not own:  # both read them already
        return ""
    which = "" if len(own) == len(replies) else f" {_quoted(_short(text) for _, text in own)}"
    is_one = len(own) == 1
    said = (KEPT_ALONE if is_one else ALL_KEPT_ALONE).format(which) + _what_was_cut(replies)
    number, text = own[0]
    if asks_for_silence(text) or _for_me(text)[1] or _gift_in(conn, member_id, entry, plan, [(text, None)]) == "named":
        return said
    again = _cmd("antwort", number, text=text)
    _note_named(member_id, now, [again])
    more = "Sollt ihr sie beide lesen, schreib" if is_one else "Sollt ihr eine davon beide lesen, schreib zum Beispiel"
    return f"{said} {more}: {again}"


_IN_DOUBT: Final = re.compile(  # beside "kommt nicht": a delivery, or something that is not told
    r"\b(?:rechtzeitig|puenktlich|spaeter|verspaetet)\b|paket|paeckchen|liefer|bestell|versand|verschickt"
    r"|\bweiss (?:\S+ ){0,3}(?:keine[rnm]?|niemand\w*)\b|\b(?:weiss|wissen) (?:\S+ ){0,3}noch (?:nicht|nichts)\b"
)


def _are_harmless(
    conn: sqlite3.Connection,
    member_id: int,
    entry: memory.Entry,
    plan: Plan,
    replies: Sequence[thinking.Reply],
    today: date,
) -> bool:
    """May both read these answers although Claude has said nothing to them? In doubt no: a word that nobody knows can
    be a present ("Eine Swarovskikette"), and so can a day ("Am 10.2. hole ich den Ring
    ab"). They are none only if all of the answer is about the guests, or time and place of the feast: "Paul kommt doch
    nicht, sind jetzt 7 Kinder"."""
    try:
        names, _ = family.for_filter(conn, member_id)
    except ValueError:
        return False
    reader = thinking.Reader(names)

    def is_open(text: str) -> bool:
        unknown = _unknown_words(reader, text)
        if unknown or any(day > today for day in thinking.days_in(text, today)):
            if any(map(_is_a_thing, unknown)) or _IN_DOUBT.search(thinking._fold(text)):
                return False
            for clause in filter(str.strip, _clauses(text)):
                is_feast = is_beside_guests(clause) and not _unknown_words(reader, clause)
                if not is_feast and not _is_about_a_guest(conn, member_id, clause):
                    return False
        return _is_open_talk(conn, member_id, entry, plan, text, is_news=True)

    return all(is_open(_answer_of(reply)) for reply in replies)


def notes_question(conn: sqlite3.Connection, member_id: int, now: int) -> tuple[int, str] | None:
    """For the evening: the plan with notes of this parent that wait for `fertig` and that moss has not asked about yet,
    and the question. Only the one that was answered last; another one has its turn on the next evening."""
    for number, noted in reversed(memory.notes(conn, member_id).items()):
        if all(note.is_asked for note in noted):
            continue
        try:
            entry, plan = _plan_for_claude(conn, member_id, "denk", number, now)
        except _No:  # it is closed or over by now
            continue
        count = "eine Antwort" if len(noted) == 1 else f"{len(noted)} Antworten"
        text = f"Zu {quote(plan.title)} hast du mir {count} gegeben, die noch nicht eingeplant "
        text += "ist" if len(noted) == 1 else "sind"
        both = f" {BOTH_READ_THEN}" if _will_be_for_both(conn, entry) else ""
        return entry.id, f"{text}. Soll ich damit neu nachdenken?{both}"
    return None


def ask_about_notes(conn: sqlite3.Connection, member_id: int, number: int, now: int) -> None:
    """That question has reached the parent: about these notes it never comes again."""
    memory.notes_asked(conn, member_id, number)
    _state(member_id).notes = _Notes(now, number)


def notes_answer(
    conn: sqlite3.Connection,
    member_id: int,
    text: str,
    now: int,
    engine: brain.Engine | None,
    send_now: Callable[[str], object] | None,
    knew: Knew | None,
) -> str | None:
    """The reply to a yes or no to `notes_question`, on the same day. None: the message is something else. An "ok" may
    be about the steps above the question, so only a "ja" sends something to Claude."""
    asked, said = _state(member_id).notes, confirm.read_answer(text)
    if asked is None or said is None or (said.yes and not said.is_plain):
        return None
    if not receipt.is_last(conn, member_id, asked.at, now, knew):
        return None
    if _today(asked.at) != _today(now):
        return None
    if confirm.asked_at(conn, member_id, now) or chat_facts.asked_at(conn, member_id, now):
        return None
    _state(member_id).notes = None
    number = _current(asked.plan)
    replies = _answers(conn, member_id).get(number)
    if not replies:
        return None
    if not said.yes:
        return f"Gut, es bleibt notiert. Willst du es später doch, schreib: {_cmd('fertig')}"
    try:
        return _said(member_id, now, _think_again(conn, member_id, number, replies, now, engine, send_now))
    except _No as no:
        return _said(member_id, now, no.reply)


def _not_thought(
    conn: sqlite3.Connection,
    member_id: int,
    entry: memory.Entry,
    plan: Plan,
    cause: thinking.Cause,
    has_replies: bool,
    now: int,
) -> str:
    """Nothing has changed, and what was noted is still there."""
    if cause in ("health", "stays"):
        return _never_sent(entry, plan, is_ill=cause == "health")
    if cause in ("over", "unknown"):
        _open_plan(conn, member_id, entry.id, now)  # it may have been answered or changed meanwhile
        return f"{quote(plan.title)} hat sich gerade geändert. {NOTHING_CHANGED} Ansehen: {_cmd('zeig', entry.id)}"
    if cause not in _TRY_AGAIN:
        return _WHY_NOT[cause]
    again = _cmd("fertig") if has_replies else _cmd("denk", entry.id)
    kept = " Was du geantwortet hast, habe ich noch." if has_replies else ""
    return f"{_WHY_NOT[cause]}{kept} Versuch es später noch einmal mit: {again}"


# ---- writing a text ----


KEPT_ALONE: Final = "Deine Antwort{} siehst nur du, ich war mir nicht sicher, ob ihr sie beide lesen sollt."
ALL_KEPT_ALONE: Final = "Deine Antworten{} siehst nur du, ich war mir nicht sicher, ob ihr sie beide lesen sollt."


def _what_to_write(entry: memory.Entry, plan: Plan) -> _No:
    return _No(f"Was soll ich zu {quote(plan.title)} schreiben? {_cmd('vorbereiten', entry.id, text=GAP)}")


def _write(
    conn: sqlite3.Connection,
    member_id: int,
    number: int,
    text: str,
    now: int,
    engine: brain.Engine | None,
    send_now: Callable[[str], object] | None,
) -> str:
    """`vorbereiten 14: Einladungstext` It is only shown: nothing is stored or sent to anybody."""
    entry, plan = _plan_for_claude(conn, member_id, "vorbereiten", number, now)
    if GAP in text:
        raise _what_to_write(entry, plan)
    waiting = _answers(conn, member_id)
    for reply in (one for replies in waiting.values() for one in replies):  # as in `_think_again`
        held = chat_facts.hold(conn, member_id, _answer_of(reply), now)
        if held is not None:
            return held
    held = chat_facts.hold(conn, member_id, text, now)
    if held is not None:
        return held
    made = _ran(
        lambda: thinking.prepare(
            conn,
            None if engine is None else engine.door,
            entry.id,
            text,
            asked_by=member_id,
            now=now,
            announce=_announce(send_now),
            waiting=waiting,
        ),
        thinking.Prepared("store"),
    )
    if made.cause in ("health", "stays") and not entry.health and plan.kind != "checkup":
        raise _No(_WHY_NOT[made.cause])
    if made.cause is not None and made.cause in _TRY_AGAIN:
        raise _No(f"{_WHY_NOT[made.cause]} Versuch es später noch einmal.")
    if made.cause is not None:
        raise _No(_not_thought(conn, member_id, entry, plan, made.cause, False, now))
    _end_free_answers(member_id)
    lines = [f"Entwurf: {quote(_said_once(made.text))}"]
    if made.gaps:
        lines.append(f"Hier fehlt noch: {_quoted(map(_said_once, made.gaps))}.")
    beside = keep.answers(conn, member_id)
    if any(one.is_own for number in _plans_of(conn, entry) for one in beside.get(number, ())):
        lines.append("Was ich dazu nur für dich aufgehoben habe, steht nicht darin.")
    return "\n".join([*lines, "Gespeichert oder verschickt habe ich nichts."])


def _is_ahead(entry: memory.Entry, now: int) -> bool:
    return (
        isinstance(entry.content, Plan) and entry.content.kind != "checkup" and entry.content.target_on >= _today(now)
    )


def _write_understood(
    conn: sqlite3.Connection,
    member_id: int,
    text: str,
    now: int,
    engine: brain.Engine | None,
    send_now: Callable[[str], object] | None,
) -> str:
    """Without a number only if the words name exactly one plan."""
    wanted = _stems(_one_form(text))
    found = [
        e
        for e in memory.entries(conn, member_id, "plan", "active")
        if isinstance(e.content, Plan) and any(_alike(a, b) for a in _stems(e.content.title) for b in wanted)
    ]
    if len(found) > 1:  # only what works is offered
        found = [e for e in found if not e.private and not e.health and _is_ahead(e, now)] or found[:1]
    if len(found) == 1:
        return _write(conn, member_id, found[0].id, text, now, engine, send_now)
    lines = [f"{_cmd('vorbereiten', e.id, text=GAP)} {quote(memory.label(e.content))}" for e in found[:MAX_HITS]]
    ask = "Zu welchem Plan? Schreib hinter vorbereiten seine Nummer, einen Doppelpunkt und was ich schreiben soll."
    return "\n".join([ask, *lines] if lines else [f"{ask} {SHOW_ALL}"])


# ---- where `chat.py` calls this file ----


def _changed(
    conn: sqlite3.Connection,
    member_id: int,
    got: Command,
    now: int,
    named: frozenset[str],
    parents: Sequence[_Parent],
) -> str:
    if got.word == "notiz":
        return _note(conn, member_id, got, now, named)
    if got.word == "dazu":
        return _add(conn, member_id, got, now)
    if got.word == "folgetermin":
        return _plan_visit(conn, member_id, got, now)
    if got.word == "gemeinsam":
        return _share(conn, member_id, got.numbers[0], now)
    targets = _checked(conn, member_id, got, now, parents)
    if got.word == "erledigt":
        return _done(conn, member_id, targets, got, now, named)
    if got.word == "streiche":
        return _drop(conn, member_id, targets, now)
    if got.word == "verschiebe":
        return _reschedule(conn, member_id, targets, got, now)
    return _assign(conn, member_id, targets, got, now, parents)


def _claimed(
    conn: sqlite3.Connection,
    member_id: int,
    text: str,
    now: int,
    engine: brain.Engine | None,
    send_now: Callable[[str], object] | None,
) -> str | None:
    last = _state(member_id).before
    named = last.named if 0 <= now - last.at <= TALK_SECONDS else frozenset()
    parents = _parents(conn, member_id)
    names = [p.name for p in parents if p.name is not None]
    got = command(text, names)
    if (said := _without_its_number(conn, member_id, text, now)) is not None:
        return said
    if got is None:
        asked = _asked(member_id, now)
        bare = _yes_or_no(_one_form(text), asked is not None)
        if bare is not None and asked == "who":
            _state(member_id).here = _Last(now, free=last.free)  # `ich` still answers the question
            _talk_about(member_id, now, who=True)
            return WHO_THEN
        if bare is not None and asked == "other":
            return OK_ALONE if bare.yes else NOTHING_CHANGED
        # the last question counts: after one of part V9 a yes or no is not for a proposal that was shown before
        ours = bare is not None and not _answers_v9(conn, member_id, now)
        if ours and (said := _which_proposal(conn, member_id, bare, now)) is not None:
            return said
        if (said := _only_who(conn, member_id, text, now, parents)) is not None:
            return said
        said = _not_a_command(conn, member_id, text, now, parents)
        return _free_answer(conn, member_id, text, now, parents) if said is None else said
    shown = _state(member_id).shown
    try:
        if isinstance(got, AskBack):
            return _ask_back(conn, member_id, got, now, parents)
        if got.word == "zeig":
            return _show(conn, member_id, got.numbers[0], now) if got.numbers else _overview(conn, member_id, now)
        if got.word in _THINKING:
            return _with_claude(conn, member_id, got, now, engine, send_now, named)
        held = chat_facts.hold(conn, member_id, got.text, now) if got.word in _KEEPS_WORDS else None
        if held is not None:
            return held
        _state(member_id).renumbered.clear()
        if typed(got) in named:  # of several commands in one answer each one counts, one after the other
            _state(member_id).here = _Last(now, named=named - {typed(got)})
        with memory._transaction(conn):
            said = _changed(conn, member_id, got, now, named, parents)
        _newer.update(_state(member_id).renumbered)  # only now: a refused command has renumbered nothing
        return said
    except _No as no:
        _state(member_id).shown = shown  # a proposal of this message is gone again
        if no.moved is not None:  # only here: what was stored before the refusal is undone
            memory.set_marker(conn, f"moved-{member_id}-{no.moved[0]}", no.moved[1])
        return no.reply
    except BaseException as exc:  # nothing was stored, so nothing of the answer counts for the next message
        _state(member_id).here, _state(member_id).shown = _Last(), shown
        if isinstance(exc, memory.EntryError):
            return ENTRY_FAILED_TEXT
        raise


def claim(
    conn: sqlite3.Connection,
    member_id: int,
    text: str,
    now: int,
    engine: brain.Engine | None,
    send_now: Callable[[str], object] | None,
) -> str | None:
    """The answer to a whole message this file knows by itself, before anybody else reads it. None: not ours.

    A `ja` or `nein` without a question comes here too, and `ok`. `engine`: the access to Claude, with or without the
    release for understanding. `send_now` sends one message before the answer; without it that message is left out. It
    is bound to the person who writes, for this message only: never keep it, and never use it for the other parent.

    A yes or no without a number decides nothing here: it can be older than the proposal, or meant for something else.
    """
    return _said(member_id, now, _claimed(conn, member_id, text, now, engine, send_now))


def _with_number(intent: str) -> str:
    if intent == "verschieben":
        return _cmd("verschiebe", 7, text="Freitag")
    if intent == "übergeben":
        return _cmd("wer", 7, who="der andere")
    return _cmd("streiche" if intent == "streichen" else "erledigt", 7)


def _named_in(conn: sqlite3.Connection, member_id: int, text: str, now: int, wish: brain.Wish) -> str:
    parents = _parents(conn, member_id)
    return _by_words(conn, member_id, wish.intent, wish.text or text, wish.when or "", now, parents)


def fits_nothing(conn: sqlite3.Connection, member_id: int, text: str, now: int, wish: brain.Wish) -> bool:
    """Is there nothing with these words, also in no proposal?"""
    return _named_in(conn, member_id, text, now, wish) == NO_MATCH_TEXT


def handle(
    conn: sqlite3.Connection,
    member_id: int,
    text: str,
    now: int,
    engine: brain.Engine | None,
    send_now: Callable[[str], object] | None,
    wish: brain.Wish,
) -> str:
    """The answer to an intent of `INTENTS` that Claude understood. It never changes anything without a `ja`.

    It may store a question with `confirm.ask`. If it raises, that question is gone again.
    """
    if wish.intent in ("vorhaben", "vorbereiten"):
        understood = _plan_understood if wish.intent == "vorhaben" else _write_understood
        try:
            return _said(member_id, now, understood(conn, member_id, text, now, engine, send_now))
        except _No as no:
            return _said(member_id, now, no.reply)
    said = _named_in(conn, member_id, text, now, wish)
    if said == NO_MATCH_TEXT:  # that nothing is open there would be untrue: Claude may not see everything
        is_open = any(memory.entries(conn, member_id, "plan", status) for status in ("active", "proposed"))
        said = NOT_ASSIGNED_TEXT.format(_with_number(wish.intent)) if is_open else NOTHING_TEXT
    return _said(member_id, now, said)


def show_unseen(conn: sqlite3.Connection, member_id: int, number: int, now: int) -> str | None:
    """The whole proposal for a parent who said yes before having seen it. None if there is nothing left to show."""
    shown = _show_proposal(conn, member_id, number, now)
    return None if shown is None else below(UNSEEN_TEXT, shown)


def after(conn: sqlite3.Connection, member_id: int, answered: confirm.Answer, now: int) -> str | None:
    """A line below the reply to a yes or no about an entry or a step. What was answered is stored already."""
    return _said(member_id, now, _added(conn, member_id, answered, now))


def _not_yet_read(conn: sqlite3.Connection, member_id: int, entry: memory.Entry, now: int) -> str | None:
    """After a "passt" to a part: how to see all steps, and those that no briefing would name before their day."""
    plan, today = entry.content, _today(now)
    if _state(member_id).offered == (0, 0) and (look := portions.first_look(conn, member_id, entry)) is not None:
        # after a restart nobody knows how much of it was shown, so moss takes the least
        _state(member_id).short = (entry.id, frozenset(step.text for step in look.steps))
    short = _state(member_id).short
    if short is None or short[0] != entry.id or not isinstance(plan, Plan):
        return None
    left = [step for step in plan.steps if step.text not in short[1]]
    if not left:
        return None
    soon = portions.before_the_week(plan, [step for step in plan.steps if step.text in short[1]], today)
    ahead = structure.Part("Bis Sonntag steht noch an", _bullets(soon, plan, today))
    return below(SHOWS_THEM.format(_count(len(plan.steps))), structure.message("", [ahead]))


def _added(conn: sqlite3.Connection, member_id: int, answered: confirm.Answer, now: int) -> str | None:
    if answered.outcome in ("activated", "rejected", "not_open", "entry_past"):  # the answers to a proposal
        _state(member_id).asked = None
        if answered.about == "step" and answered.step_id is not None:
            # the reply names `erledigt`: that needs no question then, and an `ok` ticks off no reminder
            _note_named(member_id, now, [_cmd("erledigt", answered.step_id)])
            _state(member_id).asked = _Asked("other", now)
            return None
        if answered.entry_id is None:
            return None
        if answered.outcome == "not_open":
            number = answered.entry_id
            if (newer := _newer_number(conn, member_id, number, now)) is not None:
                return newer
            at = memory.find_step(conn, member_id, number)  # in a running plan there is nothing to say yes to
            return _is_a_step(conn, member_id, number) if at and confirm.can_answer(at[0], at[1], now) else None
        _end_free_answers(member_id)
        planned = memory.entry(conn, member_id, answered.entry_id) if answered.outcome == "activated" else None
        if planned is None or not isinstance(planned.content, Plan):
            return None
        left = _answers(conn, member_id).get(planned.id, [])
        count = "Deine Antwort ist" if len(left) == 1 else f"Deine {len(left)} Antworten sind"
        noted: str | None = f"{count} noch nicht drin. Schreib {_cmd('fertig')}, dann denke ich damit weiter."
        if _state(member_id).thinks_on:  # `chat_talk.think_on` says the rest
            return _not_yet_read(conn, member_id, planned, now)
        noted = noted if left else None  # a guess could stand against such an answer
        unread = _not_yet_read(conn, member_id, planned, now)  # before moss speaks about the plan again
        rest = None if left else _after_yes(conn, member_id, planned, now)
        return below(unread, noted, rest) or None
    if answered.action != "done" or answered.outcome not in ("step_changed", "step_finished"):
        return None
    found = None if answered.entry_id is None else memory.entry(conn, member_id, answered.entry_id)
    if found is None or not isinstance(found.content, Plan):
        return None
    done = [_Target(found, found.content, step) for step in found.content.steps if step.id == answered.step_id]
    return _question_after(conn, member_id, done, done if answered.outcome == "step_finished" else [], now)


def go_on(
    conn: sqlite3.Connection,
    member_id: int,
    answered: confirm.Answer,
    now: int,
    engine: brain.Engine | None,
    send_now: Callable[[str], object] | None,
) -> str | None:
    """After an answer about a word: the plan that waited for it, or how to go on if moss does not have the order any
    more. None: none waited.

    `not_open` counts too: the other parent has answered first, or the plan was forgotten and the word with it.
    """
    number = answered.entry_id
    if answered.outcome not in ("activated", "rejected", "not_open") or number is None:
        return None
    waits = next((w for w in _state(member_id).waits if number in w.words), None)
    if waits is None:
        is_ours = answered.outcome != "not_open" and any(w.id == number for w in memory.waiting_words(conn, member_id))
        return _said(member_id, now, _not_by_itself(conn, member_id, number, now)) if is_ours else None
    left = chat_facts.open_words(conn, member_id, waits.words, now)
    if left:
        return _said(member_id, now, "\n".join([ASK_MORE, *left]))
    try:
        said = _run_waiting(conn, member_id, waits, now, engine, send_now)
    except _No as no:
        said = no.reply
    return _said(member_id, now, _not_by_itself(conn, member_id, number, now) if said is None else said)


def answered_at(conn: sqlite3.Connection, member_id: int) -> int | None:
    """When this parent has noted the answer that `zurück` would strike. None: none waits for `fertig`."""
    noted = memory.notes(conn, member_id)
    return [*noted.values()][-1][-1].at if noted else None


def tick(conn: sqlite3.Connection, member_id: int, numbers: Sequence[int], now: int) -> str | None:
    """Ticks off these open steps as `erledigt 8` does, but without the question about one that is due much later. None,
    and nothing changed, if one of them is not open for this parent or its plan does not run."""
    got = Command("erledigt", tuple(numbers))
    try:
        with memory._transaction(conn):
            targets = _checked(conn, member_id, got, now, _parents(conn, member_id))
            return _said(member_id, now, _done(conn, member_id, targets, got, now, frozenset({typed(got)})))
    except _No:
        return None


def has_plan(member_id: int) -> bool:
    """Has moss shown this parent a plan that an answer could be about?"""
    return _state(member_id).shown is not None


def in_talk(member_id: int, now: int) -> bool:
    """Does this file take the next message as a free answer?"""
    return _is_running(talk_with(member_id), now)


def unsaid(member_id: int, begun: int) -> None:
    """The answer moss has made from `begun` on did not get out: nothing can be a reply to it, a letter neither."""
    end_talk(member_id)
    state = _states.get(member_id)
    if state is not None and state.shown is not None and state.shown.begun >= begun:
        state.shown = None


def noted(member_id: int) -> object:
    """What of a parent is only in memory and would be there twice if they sent it again."""
    return tuple(_state(member_id).waits)


def forget_text(member_id: int) -> None:
    """Another part has taken this message: a later `plane das` does not mean it, and it never goes to Claude."""
    _state(member_id).text = ""


def end_talk(member_id: int) -> None:
    """The next message is no free answer, no `ok` to a proposal and no note without a number any more: moss has said
    something else. What was noted for `fertig` stays, and so does the message for `plane das`."""
    state = _states.get(member_id)
    if state is None:
        return
    state.before = state.here = _Last()
    state.was = state.kept = state.asked = state.visits = state.notes = state.belongs = None
    _end_free_answers(member_id)
