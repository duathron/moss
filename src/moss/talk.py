"""Claude answers a message as a whole: the talk so far, what goes out, and what comes back (part W13-1).

`answer` is the one entry. It takes the store, the parent, the message and the time, and returns a `Talk`, everything
in it checked, or a `NoTalk` with the reason to go the way without it. It changes nothing in the store and shows
nothing. `chat.respond` is the one caller; which messages come here says `switch.is_for_code`.

What goes out: the message, day and time and who writes, the talk so far, and the list of what is open for this parent
(`operations.desk`). All of it goes through the filter `privacy.outgoing` and the last check of the door. Never health,
nothing private, not even one's own, no presents, nobody who looks after a child.

The talk so far is only in memory, for each parent. The caller tells every message and its answer to `note`, and
whether they may stand there: that is the decision of `protocol.note`, and there is no second one. What may not stand
there is a gap. Claude reads that something is missing, never what or why.

Every text of a request, the new message, each one of the talk so far and each answer of moss, has gone past the small
model on this device first, whoever has answered (`_past_the_model`). `note` lets it look as soon as nobody waits.

What came up and is stored nowhere is a mark on the turn in which it came up, and stands nowhere else: a proposal
without its yes, and words of the parent that nobody has dealt with. Claude reads it beside the next message. Whatever
takes the turn out takes the mark along.
"""

import json
import re
import sqlite3
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time
from itertools import pairwise
from typing import Final

from moss import (
    brain,
    chat_family,
    chat_match,
    chat_plans,
    confirm,
    local,
    matching,
    operations,
    parse,
    privacy,
    talk_check,
    thinking,
    when,
    words,
)
from moss.claude import TALK, Failed, ask, may_pass, request_bytes
from moss.cli_text import NOT_SURE_TEXT, REST_UNSURE_TEXT, UNREAD_TEXT, WHAT_HOUR_TEXT, WHICH_TEXT
from moss.operations import Act, Desk
from moss.privacy import Filtered, NotSent, Piece
from moss.scheduler import TZ
from moss.visible import one_form

MOST_TEXTS: Final = 8  # of both sides together; a gap is one
MAX_TOLD: Final = 600  # characters of one text of the talk so far: a long list of moss says little here
MAX_ANSWER: Final = 500  # characters of a text of Claude, with the names
MOST_ACTS: Final = 8
MOST_LISTED: Final = 50  # more than beside `zuordnen`: here the appointments and the proposals come along
GAP_TEXT: Final = "Gespräch: Hier fehlt eine Nachricht."
HIDDEN_DAY: Final = ", Tag nicht sichtbar"  # else Claude says that there is none


# ---- the talk so far ---------------------------------------------------------------------------------------------


@dataclass(frozen=True, repr=False)
class Turn:
    """A message and the answer of moss, None if only that has to stay here. Without a message moss has spoken by
    itself: a reminder, a question. `own`: the words in it that Claude wrote itself, None if no text of Claude stands
    in it. Not stored: `open`, words of the message that nobody has dealt with, and `proposed`, the lines of the answer
    that got no yes. `at`: when it was. `is_released`: the parent has let Claude read it, though the small model keeps
    it here. That counts for the message and for what Claude has said to it, and for nothing else. `short`: a fixed
    sentence that may stand for the reply where that has to stay here: Claude knows what was answered, as after the yes
    to its own proposal. `beside`: what moss has added to an answer of Claude."""

    text: str
    reply: str | None
    own: tuple[str, ...] | None = None
    open: tuple[str, ...] = ()
    proposed: tuple[str, ...] = ()
    at: int = 0
    is_released: bool = False
    short: str = ""
    beside: str = ""

    @property
    def by_moss(self) -> str:
        """What no text of Claude is. Only that can tell Claude something: what it has written it knows."""
        return self.beside if self.own is not None else self.reply or ""

    def without_reply(self) -> Turn:
        return replace(self, reply=self.short or None, own=(), proposed=(), beside="")


_turns: dict[int, tuple[date, list[Turn | None]]] = {}  # only in memory, the latest last; None is a gap
_gap_at: dict[int, int] = {}  # when the last message came that alone has made a gap
MOST_TURNS: Final = 40  # of a day: only the latest go out, of the others what is still open
NOT_STORED: Final = "Bisher nicht gespeichert: "


def note(member_id: int, turn: Turn, *, may_stand: bool, is_secret: bool = False, people: Iterable[str] = ()) -> None:
    """After every message. `may_stand`: `protocol.note` has returned texts for it, and `chat_facts.hold` did not
    keep it here. `is_secret`: "das ist geheim", "erzähl jonas nichts davon": what it is about goes too,
    for good. It says so itself ("von der kamera") or means what stands right above it. `people`: the names of the
    parents, which say nothing of that."""
    turns = _so_far(member_id, turn.at)
    if is_secret and turns and (last := turns.pop()) is not None:
        named = re.sub(rf"\b(?:{'|'.join(map(re.escape, people)) or '(?!)'})\b", " ", turn.text, flags=re.IGNORECASE)
        # in small letters, or "Erzähl" would be the only noun in it
        about = [named.lower(), last.text, *re.findall(r"„([^“\n]*)“", last.reply or "")]
        turns = [
            None if one is not None and talk_check.names_it(f"{one.text}\n{one.reply or ''}", about) else one
            for one in turns
        ]
    if may_stand and not is_secret:
        turns.append(replace(turn, reply=_as_read(turn.reply or "")))
    elif not turns or turns[-1] is not None:
        turns.append(None)
        _gap_at[member_id] = turn.at
    _turns[member_id] = (_day(turn.at), turns[-MOST_TURNS:])
    if (latest := turns[-1]) is not None and not latest.is_released and (model := local.here()).is_set_up():
        model.see_next([*_of_the_parent(latest), *_of_moss(latest)])


def end() -> None:
    """After `Vergiss` and `Protokoll aus`. Of both parents: the other one can have spoken of the same thing."""
    _turns.clear()
    _looked.clear()


def let_go(member_id: int, at: int) -> None:
    """The parent releases the message of this time: it is no gap any more."""
    day, turns = _turns.get(member_id, (date.min, []))
    if _gap_at.get(member_id) == at and turns and turns[-1] is None:
        _turns[member_id] = (day, turns[:-1])


def is_released(member_id: int, text: str, now: int) -> bool:
    """Has this parent released this very text today?"""
    turns = [one for one in _so_far(member_id, now) if one is not None and one.is_released]
    return any(one_form(one.text) == one_form(text) for one in turns)


def has_released(member_id: int, now: int) -> bool:
    return any(one is not None and one.is_released for one in _so_far(member_id, now))


def end_releases(member_id: int, now: int) -> tuple[str, ...]:
    """After `zurück` and `Vergiss …`: what was released is a gap. These texts stay here again."""
    turns = _so_far(member_id, now)
    _turns[member_id] = (_day(now), [None if one is not None and one.is_released else one for one in turns])
    return tuple(one.text for one in turns if one is not None and one.is_released)


def unsaid(member_id: int, begun: int) -> None:
    """The answers from `begun` on did not get out: nobody has read them, and no yes can come to what they proposed."""
    day, turns = _turns.get(member_id, (date.min, []))
    found = [one if one is None or one.at < begun else replace(one, reply=None, proposed=(), short="") for one in turns]
    _turns[member_id] = (day, found)


def open_words(member_id: int, now: int) -> tuple[str, ...]:
    """What the parent has named today and nobody has dealt with."""
    return tuple(dict.fromkeys(words for one in _so_far(member_id, now) if one is not None for words in one.open))


def settle(member_id: int, now: int, is_settled: Callable[[str], bool]) -> None:
    """These marks go: it is stored or refused, moss has asked about it, or a new proposal is about it."""

    def kept(marks: tuple[str, ...]) -> tuple[str, ...]:
        return tuple(one for one in marks if not is_settled(one))

    turns = [one and replace(one, open=kept(one.open), proposed=kept(one.proposed)) for one in _so_far(member_id, now)]
    _turns[member_id] = (_day(now), turns)


def is_in(text: str, acts: Sequence[Act]) -> bool:
    """Is one of these operations about it?"""
    about = [said for act in acts for said in (act.text, "" if act.thing is None else act.thing.text) if said]
    return talk_check.names_it(text, about)


def is_refused(words: str, message: str) -> bool:
    """A no to these words: one part of the message is nothing but a no for `confirm`, and it names them. "nee, und das
    mit den tapeten lassen wir auch". Words that it brings up again are a mark of their own."""
    said = map(confirm.read_answer, matching._CLAUSE.split(message))
    return any(one is not None and not one.yes for one in said) and talk_check.names_it(words, [message])


def _so_far(member_id: int, now: int) -> list[Turn | None]:
    """The talk ends at midnight."""
    day, turns = _turns.get(member_id, (None, []))
    return list(turns) if day == _day(now) else []


def _day(now: int) -> date:
    return datetime.fromtimestamp(now, TZ).date()


_NUMBER_BEHIND: Final = re.compile(r"(„[^“\n]*“) \((\d+)\)")
_QUESTION_BEHIND: Final = re.compile(r"[.\s]*\bPasst das( so)?\?$")


def _as_read(reply: str) -> str:
    """An answer of moss in a form that the filter does not misread: "an die Ostsee“ (55)" is an address for it, and a
    "Passt" on a line of its own a name, as is the first word below a line without a full stop. What is hidden in one
    text is hidden in all of them."""
    lines = _QUESTION_BEHIND.sub(r", passt das\1?", _NUMBER_BEHIND.sub(r"\2 \1", reply))
    return re.sub(r"(?<=\w)(?=\n)", ".", re.sub(r"(?<=\d)(?=\n)", "!", lines))  # "10." could be a day


def _cut(text: str) -> str:
    return text if len(text) <= MAX_TOLD else f"{text[:MAX_TOLD].rpartition(' ')[0]} …"


# ---- what goes out -----------------------------------------------------------------------------------------------


@dataclass(frozen=True, repr=False)
class Request:
    """`listed`: each line of the list as it goes out, and its thing. `parent`: what this parent has written, as typed,
    the new message first and then the latest, `read` the same with the guesses for slips of the pen; `others`: what
    moss has, `last`: the answer right above the message.
    `waiting`: the messages right above it, the latest first, as long as moss has asked back below each.
    `unknown`: the words of the message that Claude cannot read and has no guess for."""

    filtered: Filtered
    listed: tuple[tuple[str, operations.Thing], ...]
    parent: tuple[str, ...]
    read: tuple[str, ...]
    others: tuple[str, ...]
    last: str = ""
    waiting: tuple[str, ...] = ()
    unknown: tuple[str, ...] = ()

    def thing(self, name: str | None) -> operations.Thing | None:
        """By what stands before the colon: "Vorschlag 33", with the number that the parents know."""
        return next((thing for line, thing in self.listed if line.partition(":")[0] == name), None)


def build(
    text: str,
    desk: Desk,
    turns: Sequence[Turn | None],
    may_go: Callable[..., bool] | None = None,
    withheld: Sequence[str] = (),
) -> Request | NotSent:
    """The request, or why there is none: then the message itself may not leave. `may_go`: whether the small model on
    this device has seen a text of the list and has nothing against it. `withheld`: messages that are a gap already. A
    name in them is hidden in the others too.

    Each thing and each message goes through the filter and the last check of the door alone first, so one that has to
    stay here takes nothing along: a thing is left out then, a message of the talk is a gap and takes
    its answer along.
    """
    names, plain_words = desk.family
    hidden = desk.hidden
    looked = _looked_at(desk)

    def seen(line: str, one: brain.Listed | None = None, own: tuple[str, ...] = ()) -> str | None:
        is_private, is_health = (False, False) if one is None else (one.private, one.health)
        day = None if one is None else _day_behind(line, (one.day, *(one.span or ())))
        key = (line, is_private, is_health, own, day)
        if key not in looked:
            number = "" if one is None else one.number
            piece = Piece(
                text=line,
                private=is_private,
                health=is_health,
                creator=0,
                own=own,
                hidden=hidden,
                number=number,
                day=day,
            )
            sent = brain._filter([piece], names, plain_words, desk.today)
            is_kept = isinstance(sent, NotSent) or not may_pass(TALK, sent, desk.today)
            looked[key] = None if isinstance(sent, NotSent) or is_kept else sent.texts[0]
        return looked[key]

    if isinstance(alone := _alone(text, desk), NotSent):
        return alone
    head = [(_who_writes(desk), ())]
    typed = [0]  # which of the lines are of this parent
    told: list[Turn] = []
    withheld = list(withheld)
    first = _first_told(turns)
    # of what was said too long ago to stand here
    older = [words for one in turns[:first] if one is not None and seen(one.text) for words in one.open]
    unsaved, last = [*older], ""
    waiting: list[str] = []
    for one in turns[first:]:
        last = ""
        gap = [(GAP_TEXT, ())] if head[-1][0] != GAP_TEXT else []  # two in a row are one
        if one is None or (one.text and not seen(one.text)):
            head += gap
            withheld += [] if one is None else [one.text]
            waiting = []
            continue
        if one.reply and not seen(one.reply, own=one.own or ()):
            one = one.without_reply()
        reply = one.reply
        told.append(replace(one, reply=reply))
        last = reply or ""
        waiting = [one.text, *waiting] if last.endswith("?") else []
        unsaved += (*(one.proposed if reply is not None else ()), *one.open)
        if one.text:
            typed.append(len(head) + 1)
            head.append((f"Gespräch, Elternteil.\n{_cut(one.text)}", ()))
            gap = [(GAP_TEXT, ())]
        head += gap if reply is None else [(f"Gespräch, du.\n{_cut(reply)}", one.own or ())] if reply else []
    unsaved = [one for one in dict.fromkeys(unsaved) if seen(f"{NOT_STORED}{one}")]
    head += [(f"{NOT_STORED}{one}", ()) for one in unsaved]
    listed = _list(desk, seen, may_go)
    lines = [(text, (), "", None), *((*one, "", None) for one in head)]
    lines += [(line, (), number, _day_behind(line, (thing.day,))) for line, number, thing in listed]

    def filtered(hidden: tuple[privacy.Hidden, ...], guessed: Sequence[str] = ()) -> Filtered | NotSent:
        pieces = [
            Piece(text=line, private=False, health=False, creator=0, own=own, hidden=hidden, number=number, day=day)
            for line, own, number, day in (*lines, *((line, (), "", None) for line in guessed))
        ]
        return brain._filter(pieces, names, plain_words, desk.today)

    first = filtered(hidden)
    if isinstance(first, NotSent):
        return first
    # a name that is hidden in one text is hidden in all: "Herr Vogel kommt" and later "vogel hat abgesagt"
    alone = [(brain._filter([brain._message(one, hidden)], names, plain_words, desk.today), one) for one in withheld]
    found = [(first, "\n".join(line for line, *_ in lines)), *alone]
    more = {
        note
        for made, all_of_it in found
        if isinstance(made, Filtered)
        for note in privacy.hidden_in(made, [all_of_it], (), all_of_it)
    }
    guesses = _guesses(first, typed, first.texts[len(head) + 1 :], withheld, seen, [line for line, *_ in lines])
    guessed = [_guess_line(one, meant) for one, meant in guesses.items()]
    sent = first if more <= {*hidden} and not guessed else filtered(tuple(sorted({*hidden, *more})), guessed)
    if isinstance(sent, NotSent):
        return sent
    if len(sent.texts) != len(lines) + len(guessed):
        return NotSent("error")
    sent = privacy.mended(sent)
    parent = (text, *(_cut(one.text) for one in reversed(told) if one.text), *older)
    return Request(
        sent,
        tuple(zip(sent.texts[len(head) + 1 : len(lines)], (thing for *_, thing in listed), strict=True)),
        parent,
        tuple(talk_check.as_meant(one, guesses) for one in parent),
        (*(_cut(one.reply or "") for one in told), *unsaved),
        last,
        tuple(talk_check.as_meant(one, guesses) for one in waiting),
        tuple(one for one in privacy.unknown_in(sent, 0) if one.casefold() not in guesses),
    )


LONG_WORD: Final = 8  # letters


def _guess_line(typed: str, meant: str) -> str:
    return f"{typed}, vielleicht: {meant}."


def _guesses(
    made: Filtered,
    typed: Iterable[int],
    listed: Iterable[str],
    withheld: Iterable[str],
    seen: Callable[[str], str | None],
    texts: Sequence[str],
) -> dict[str, str]:
    """For a hidden word of the parent the one word that it may be a slip for. Claude reads it beside the placeholder,
    and the code reads the message so. What was typed never leaves, and nothing is guessed of a word that may be a name
    or stands in a message that stays here. Two unknown words in a row may be a name, but not a long
    one that is one slip away from a word of the list. `texts`: all of the request, as written."""
    sure = {*privacy.no_names(made, typed)}
    near = {word for line in listed for word in _letters(privacy.without_placeholders(line)) if len(word) > 3}
    gone = {word.casefold() for text in withheld for word in _letters(text)}
    found = {}
    for word in privacy.no_names(made, typed, in_a_row=True):
        is_month = talk_check.stands_behind_a_day(word, texts)
        meant = None if word in gone else talk_check.guess(word, near, is_month=is_month)
        if word not in sure and (len(word) < LONG_WORD or meant not in near or meant.lower() in parse._WEEKDAYS):
            continue
        shown = None if meant is None else seen(_guess_line(word, meant))
        if meant is not None and shown == _guess_line("UNBEKANNT_1", meant):
            found[word] = meant
    return found


def _alone(text: str, desk: Desk) -> Filtered | NotSent:
    """The new message alone through the filter."""
    names, plain_words = desk.family
    return brain._filter([brain._message(text, desk.hidden)], names, plain_words, desk.today)


def _first_told(turns: Sequence[Turn | None]) -> int:
    """From which one on the talk stands in the request."""
    sizes = [1 if one is None else 2 for one in turns]
    return next((n for n in range(len(turns)) if sum(sizes[n:]) <= MOST_TEXTS), len(turns))


type _Looked = dict[tuple[str, bool, bool, tuple[str, ...], date | None], str | None]
_looked: dict[int, tuple[object, _Looked]] = {}  # only in memory
MOST_LOOKED: Final = 2000


def _looked_at(desk: Desk) -> _Looked:
    """What the filter and the last check have made of each line alone, for this parent. Most of a list is the same in
    the next message, and looking at it is what takes the time. It counts only for the same family, the same hidden
    values and the same day: the filter looks at nothing else."""
    names, plain_words = desk.family
    fits = (tuple(names), tuple(plain_words), desk.hidden, desk.today)
    found = _looked.get(desk.me)
    if found is None or found[0] != fits or len(found[1]) > MOST_LOOKED:
        found = _looked[desk.me] = (fits, {})
    return found[1]


def _day_behind(line: str, days: Iterable[date | None]) -> date | None:
    """The one of these that the program has written at the end of the line."""
    return next((day for day in days if day is not None and line.endswith(brain._day_text(day))), None)


def _who_writes(desk: Desk) -> str:
    at = datetime.fromtimestamp(desk.now, TZ)
    who = desk.my_name or "ein Elternteil"
    other = "" if desk.other is None else f", der andere Elternteil ist {desk.other_name}"
    if desk.other is not None and desk.other_name.startswith("dem "):  # moss does not know the name
        other = ", es gibt noch einen anderen Elternteil"
    return f"Es ist {at:%H:%M} Uhr. Es schreibt {who}{other}."


def _list(
    desk: Desk, seen: Callable[[str, brain.Listed], str | None], may_go: Callable[..., bool] | None
) -> list[tuple[str, str, operations.Thing]]:
    """The lines with their numbers as they go through the filter, those without a day first: no place in the list tells
    anything of a day that is hidden. If there are too many, the proposals stay and then what comes next."""
    found = []
    others = iter(desk.free)  # parents see none of these, as of those of the appointments
    for thing in desk.things.values():
        one = thing.listed
        # who is away and when says the program itself: there is nothing in it that the small model could judge
        if one is None or (may_go is not None and thing.kind != "absence" and not may_go(thing.text, one.title)):
            continue
        line = brain._line(one, seen)
        shown = None if line is None else seen(line, one)
        if shown is None and len(one.number) > 3:  # the door lets no number with four digits out
            one = replace(one, number=str(next(others, one.number)))
            line = brain._line(one, seen)
            shown = None if line is None else seen(line, one)
        if line is None or shown is None:
            continue
        is_dated = one.day is not None and shown.endswith(brain._day_text(one.day))
        if thing.day is not None and not is_dated and thing.kind != "absence":  # an absence says its days in its text
            line = f"{line}{HIDDEN_DAY}"
            if (shown := seen(line, one)) is None:
                continue
        found.append((one.day if is_dated and one.day else date.min, shown, line, one.number, thing))
    found.sort(key=lambda one: (one[-1].kind != "proposal", one[0], one[1]))
    del found[MOST_LISTED:]
    return [(line, number, thing) for *_, line, number, thing in sorted(found, key=lambda one: one[:2])]


def request(filtered: Filtered, today: date) -> bytes:
    """The finished request, as it is sent. Nothing is sent here (`talk_probe`)."""
    return request_bytes(TALK, filtered, today)


# ---- what comes back ---------------------------------------------------------------------------------------------


@dataclass(frozen=True, repr=False)
class Talk:
    """`text`: what Claude says, None if it was dropped or there is none. `acts`: what one yes would do, all of it or
    nothing, and `lines` what the parent reads of it, one each. `plan`: something new that needs steps; it goes the way
    of "Soll ich da mitdenken?", without a day moss asks for that first. It never stands beside `acts`. `open`: words
    of this message that nobody has dealt with. `dropped`: what was thrown away and why, without a word of the parent.
    `own`: as in `Turn`, None if `text` is a sentence of the code."""

    text: str | None
    acts: tuple[Act, ...]
    lines: tuple[str, ...]
    plan: Act | None
    open: tuple[str, ...]
    dropped: tuple[str, ...]
    own: tuple[str, ...] | None
    desk: Desk


@dataclass(frozen=True)
class NoTalk:
    """`reason`: one of `brain.REASONS`. `was_asked`: a request has left, or the door has refused it. Then nobody asks
    once more for this message. `may_release`: every rule of the code lets it go, only the small model does not. Then
    the parent may. `says`: Claude has read the message and wanted nothing done, but its text said something that nobody
    knows. moss says this then, unless the code can make something of the message."""

    reason: str
    was_asked: bool = field(default=False, compare=False)
    may_release: bool = field(default=False, compare=False)
    says: str = field(default="", compare=False)


_BESIDE: Final = "antwort: beside a dropped one"
_NO_TIME: Final = "erinnern: without zeit"  # the one thing that moss can ask for itself


def read(raw: str, made: Request, desk: Desk) -> Talk | None:
    """The answer, piece by piece: what does not hold is dropped, the rest stays. None if it has another form."""
    data = _shape(raw)
    if data is None:
        return None
    listed = [(line.partition(": ")[2], thing) for line, thing in made.listed]  # its number is no number of a parent
    lines = [line for line, _ in listed]
    own = [line if thing.kind != "appointment" else _without_title(line, thing) for line, thing in listed]
    known = talk_check.known(made.read, own, (*made.others, *lines, _who_writes(desk)), desk.now, typed=made.parent)
    dropped: list[str] = []
    acts: list[Act] = []
    lost: list[str] = []  # the words of the parent for what was dropped
    unasked: list[str] = []  # the same for what nobody has asked for: no word of the text is about it
    changed: list[tuple[dict, int]] = []  # an absence nobody has named, and its number
    wanted = data["vorschlag"]
    for one in wanted[:MOST_ACTS]:
        one = _in_the_evening(one, made, desk)
        act = _lost_time(one, wanted, made, known, desk.now) or _act(one, made, desk, known)
        if isinstance(act, Act) and act.name in _NEW and not _is_wanted(made, known):
            dropped.append(f"{act.name}: nobody has asked")
            unasked.append(_words_for(one, made))
            continue
        why = act if isinstance(act, str) else operations.misfit(act, acts)
        if isinstance(act, Act) and why is None:
            acts.append(act)
            continue
        if why == "not named" and (thing := made.thing(one["sache"])) is not None and thing.kind == "absence":
            changed.append((one, thing.number))
            continue
        dropped.append(f"{one['art']}: {why}")
        lost += [] if why == "twice" else [_words_for(one, made)]
    olds = operations.replaced(acts, desk)
    for one, number in changed:
        if number not in olds:
            dropped.append(f"{one['art']}: not named")
            lost.append(_words_for(one, made))
    if len(wanted) > MOST_ACTS:
        dropped.append("vorschlag: too many")
        lost.append(made.parent[0])
    acts = [act for act in acts if act.thing is None or act.thing.kind != "absence" or act.thing.number not in olds]
    if which := _which_one(acts, made, desk, known):
        return Talk(which, (), (), None, (), (*dropped, "vorschlag: two with this name"), None, desk)
    if unread := _unread_thing(acts, made, desk, known):
        return Talk(unread, (), (), None, (), (*dropped, "vorschlag: a thing that is not named"), None, desk)
    acts = [*(operations.Act("streichen", desk.things["absence", number]) for number in olds), *acts]
    plans = [act for act in acts if act.name == operations.THINK_ALONG]
    acts = [act for act in acts if act.name != operations.THINK_ALONG]
    plan = plans[0] if plans and not acts else None
    for act in plans if plan is None else plans[1:]:
        dropped.append(f"{act.name}: beside another")
        lost.append(_clause(made.parent[0], [act.text]))
    view = brain._View(made.filtered.texts[0])
    pieces = [brain._copied(piece, made.filtered, view) for piece in data["offen"]]
    dropped += ["offen: not in the message"] * pieces.count(None)
    left = [*(piece for piece in pieces if piece), *lost]
    if lost:  # the text may speak of it as if it were there
        text, fault = None, _BESIDE.removeprefix("antwort: ") if data["antwort"].strip() else None
        left = left if acts or plan else []
        if dropped == [_NO_TIME] and not left:
            text = WHAT_HOUR_TEXT
    else:
        text, fault = _text(data["antwort"], made, desk, known, asks=bool(acts or (plan and plan.day)), acts=acts)
    dropped += [f"antwort: {fault}"] if fault else []
    if plan is not None and plan.day is None:  # found again when the day comes
        left.append(_clause(made.parent[0], [plan.text]))
    if text is None and not (acts or plan or lost):
        left += unasked
    own_words = () if text is None else tuple(sorted(privacy.own_words(made.filtered, data["antwort"])))
    return Talk(
        text,
        tuple(acts),
        operations.lines(acts, desk),
        plan,
        tuple(dict.fromkeys(left)),
        tuple(dropped),
        None if text == WHAT_HOUR_TEXT else own_words,
        desk,
    )


_NEW: Final = frozenset({"erinnern", "eintragen"})
_ASKS: Final = re.compile(  # in the form of `chat_plans.key`
    r"erinner\w*|(?:ein)?trag\w*|eintrag\w*|termin\w*|kalender|bescheid|vergiss|vergess\w*|denk|dran|daran|merke?n?"
    r"|notier\w*|(?:auf)?schreib\w*|meld\w*|weck\w*|planen?|bitte|will|wollen|moechten?|muss|muesst?en|solle?n?|sollten?"
    r"|brauche?n?"
)
_ASKS_TYPED: Final = ("erinnere", "erinner", "eintragen", "termin", "kalender", "bescheid", "vergessen", "notiere")


def _is_wanted(made: Request, known: talk_check.Known) -> bool:
    """Has this parent asked for something new with a day? They have named one that is not over, in this talk, or the
    message asks or says what has to be done, or it answers a question of moss. "voriges mal hatten wir beim camping
    kein licht" does nothing of it."""
    if known.is_day_named or made.last.endswith("?"):
        return True

    def asks(word: str) -> bool:
        is_typo = len(word) > 4 and any(chat_plans._is_slip(word, meant) for meant in _ASKS_TYPED)
        return is_typo or _ASKS.fullmatch(word) is not None

    return any(asks(chat_plans.key(word)) for word in _letters(made.read[0]))


def _which_one(acts: Sequence[Act], made: Request, desk: Desk, known: talk_check.Known) -> str | None:
    """The question of moss if an operation takes one of two things with the same words away and the parent has not said
    which. Then nothing of the proposal counts. An answer to that question is not asked about once more."""
    if made.last.startswith(WHICH_TEXT.partition("{")[0]):
        return None
    message = made.read[0]  # "erledigt" alone is about what stands right above it
    names_one = any(talk_check.names_it(message, [thing.text]) for _, thing in made.listed)
    told = message if names_one else f"{message}\n{made.last}"
    numbers = known.numbers[0]
    days = when.read(told, desk.now).days

    def marks(thing: operations.Thing) -> int:
        title = _title(thing) if thing.kind == "step" else ""
        is_numbered = thing.number in numbers[thing.kind == "alarm"] or thing.number in numbers[0]
        is_at = thing.at is not None and any(thing.at in some for some in known.new.times)
        return sum((is_numbered, thing.day in days, is_at, bool(title) and talk_check.names_it(told, [title])))

    about = {(act.thing.kind, act.thing.number) for act in acts if act.thing is not None}
    for act in acts:
        others = [one for one in operations.taken_for(act, desk) if (one.kind, one.number) not in about]
        if act.thing is not None and others and marks(act.thing) <= max(map(marks, others)):
            *first, last = operations.names_apart([act.thing, *others], desk)
            return WHICH_TEXT.format(things=f"{', '.join(first)} oder {last}" if first else last)
    return None


def _unread_thing(acts: Sequence[Act], made: Request, desk: Desk, known: talk_check.Known) -> str | None:
    """The question of moss if Claude could not read a word of the message and has taken a thing of which the parent has
    only said the day: "helferlsite schaff ich nich bis mittwoch" is not about the bicycles of that day."""
    for thing in (act.thing for act in acts):
        if not made.unknown or thing is None or thing.kind == "absence" or thing.day not in known.new.days:
            continue
        if not (_is_named(thing, made, known, desk) or talk_check.names_it(made.last, [thing.text, _title(thing)])):
            word = next((one for one in made.unknown if not words.is_small_word(one.lower())), made.unknown[0])
            return UNREAD_TEXT.format(word=word)
    return None


def _words_for(one: dict, made: Request) -> str:
    """What the parent has written about an operation that is dropped. Never a word of Claude or of a title."""
    back = privacy.restore(made.filtered, [(one["text"] or "", operations.MAX_NEW)])
    thing = made.thing(one["sache"])
    return _clause(made.parent[0], [*(back or ()), *(() if thing is None else (thing.text, _title(thing)))])


def _clause(message: str, texts: Sequence[str]) -> str:
    """The part of the message that names one of these, else all of it."""
    found = (part.strip() for part in matching._CLAUSE.split(message) if talk_check.names_it(part, texts))
    return next(found, message.strip())


def _title(thing: operations.Thing) -> str:
    return "" if thing.listed is None else thing.listed.title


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
        if not isinstance(one, dict) or set(one) != {"art", "sache", *operations.FIELDS}:
            return None
        if one["art"] not in operations.NAMES:
            return None
        if not all(one[name] is None or isinstance(one[name], str) for name in ("sache", *operations.FIELDS)):
            return None
        if one["person"] not in (*operations.WHO, None):
            return None
    return data


def _in_the_evening(one: dict, made: Request, desk: Desk) -> dict:
    """ "am freitag abend", without an hour: the usual one of `parse`, unless it is over already."""
    if one["art"] != "erinnern" or one["zeit"] or not one["tag"]:
        return one
    told = next((text for text in (made.read[0], *made.waiting) if _speaks_of_a_time(text, desk.now)), "")
    if when.read(told, desk.now).times or not (parts := _parts_of_the_day(told)) or not parts <= {*parse._EVENING}:
        return one
    at, day = time(*(parse._default_clock("abends") or ())), _read_day(one["tag"], made.filtered, desk)
    is_over = day is not None and datetime.combine(day, at, TZ).timestamp() <= desk.now
    return one if is_over else {**one, "zeit": f"{at:%H:%M}"}


def _speaks_of_a_time(text: str, now: int) -> bool:
    said = when.read(text, now)
    return bool(said.times) or said.is_time_open


def _parts_of_the_day(text: str) -> set[str]:
    return {*re.findall(r"\w+", text.lower())} & {*parse._PARTS}


def _lost_time(one: dict, wanted: Sequence[dict], made: Request, known: talk_check.Known, now: int) -> str | None:
    """A reminder without a time gets its usual one, but not if the parent has said a time that no operation has, in
    this message or in one that moss has asked back about. "morgen früh" is that usual one."""
    if one["art"] != "erinnern" or one["zeit"]:
        return None
    given = {it[name] for it in wanted for name in ("zeit", "ende")}

    def is_lost(said: when.Read) -> bool:
        return any(given.isdisjoint(f"{at:%H:%M}" for at in some) for some in said.times)

    def is_open(text: str, said: when.Read) -> bool:
        parts = _parts_of_the_day(text)
        return said.is_time_open and not (parts and parts <= {*parse._MORNING})

    if is_lost(known.new):
        return "zeit left out"
    if known.new.times or known.new.is_time_open:
        return "without zeit" if is_open(made.read[0], known.new) else None
    for text in made.waiting:
        if _speaks_of_a_time(text, now):  # the latest one counts
            said = when.read(text, now)
            return "without zeit" if is_lost(said) or is_open(text, said) else None
    return None


def _own_days(name: str, who: object, thing: operations.Thing | None, desk: Desk) -> set[date]:
    """The days that belong to what this is about: no operation has invented them. Someone who is away longer is away
    from the same day on. The last day of anything else is not its day: "erst am freitag" does not move it there."""
    about = [thing] if thing is not None else []
    if name == "abwesend":
        about = [one for one in desk.things.values() if one.kind == "absence" and who in (one.owner, "both")]
    return {day for one in about for day in (one.day, one.last if name == "abwesend" else None) if day is not None}


def _is_beside(day: date, own: Iterable[date], text: str) -> bool:
    """ "freitag reicht doch auch", said of something for the Wednesday of next week: the Friday after that one."""
    is_near = any(abs((day - one).days) <= 7 for one in own)
    return is_near and parse._WEEKDAYS[day.weekday()] in re.findall(r"\w+", text.lower())


def _act(one: dict, made: Request, desk: Desk, known: talk_check.Known) -> Act | str:
    """One operation with the values the code has read, or why there is none."""
    thing = None
    if (one["art"], None) not in operations.ROWS:
        thing = made.thing(one["sache"])
        if thing is None:
            return "no such thing"
    if chat_plans.key(made.parent[0]).startswith("danke") and all(map(words.is_small_word, _letters(made.parent[0]))):
        return "only thanks"
    row = operations.ROWS.get((one["art"], None if thing is None else thing.kind))
    if row is None:
        return "not for this thing"
    if thing is not None and not _is_meant(thing, made, known, desk):
        return "another number"
    values: dict[str, object] = {"person": operations.WHO.get(one["person"])}
    who = values["person"] or ("me" if row.name == "abwesend" else None)
    own = _own_days(row.name, who, thing, desk)
    for name in ("tag", "bis"):
        if one[name]:
            day = values[name] = _read_day(one[name], made.filtered, desk)
            begins_today = name == "tag" and day == desk.today and bool(one["bis"])  # "bis freitag"
            is_said = day is not None and (known.has_day(day) or day in own or _is_beside(day, own, made.read[0]))
            if day is None or not (begins_today or name not in (*row.needs, *row.may) or is_said):
                return f"{name} not said"
    for name in ("zeit", "ende"):
        if one[name]:
            at = time.fromisoformat(one[name]) if re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", one[name]) else None
            values[name] = at
            is_own = thing is not None and at == thing.at
            if at is None or not (name not in (*row.needs, *row.may) or is_own or known.has_time(at)):
                return f"{name} not said"
    if one["text"] and "text" in row.needs:
        back = privacy.restore(made.filtered, [(one["text"], operations.MAX_NEW)])
        if back is None:
            return "text"
        said = _short_names(" ".join(back[0].split()).rstrip(".!"), desk)
        about = [thing.text for _, thing in made.listed if _is_about(thing, made, known)]
        if not talk_check.is_own(said, known, [name for names in desk.people for name in names], about):
            return "text not said"
        values["text"] = said
    if lost := _without_use(row, thing, values, desk):
        return f"{lost} has no place"
    is_right = who is None or "person" not in (*row.needs, *row.may) or _is_whose(who, made.read[0], desk)
    # "Erinnerung: Jonas anrufen" is for whoever writes
    if not is_right and (row.name, who) != ("erinnern", "me"):
        return "person not said"
    if row.name == "abwesend" and not known.is_day_named:  # it has no words that could be compared
        return "not named"
    act = operations.act_of(one["art"], thing, values, desk)
    if isinstance(act, Act) and act.name == "verschieben" and operations.says_nothing_new(act):
        if not (act.day and known.has_day(act.day)):  # its own day, where the parent has named another one
            return "tag not said"
    if isinstance(act, Act) and operations.is_final(act, desk) and not (thing and _is_named(thing, made, known, desk)):
        return "not named"
    return act


def _without_use(
    row: operations.Row, thing: operations.Thing | None, values: dict[str, object], desk: Desk
) -> str | None:
    """A value this operation has no field for. It must not vanish: "vom 9. bis 11." is not one day. Nothing is lost if
    it only says again what the thing is, or when and by whom it was done."""
    is_done = row.name == "erledigt"
    same: dict[str, set[object]] = {"person": {"me"}, "tag": {desk.today}, "bis": {values.get("tag")}}
    if thing is not None:
        days = {thing.day, thing.last}
        same = {"person": {"me", thing.owner}, "tag": days | {desk.today}, "bis": days, "zeit": {thing.at}}
    for name in ("tag", "bis", "zeit", "ende", "person"):
        value = values.get(name)
        if value is None or name in (*row.needs, *row.may) or value in same.get(name, ()):
            continue
        if name == "person" and (row.ends or thing is None):
            continue
        if not is_done or (isinstance(value, date) and value > desk.today):
            return name
    return None


def _letters(text: str) -> list[str]:
    return re.findall(r"[^\W\d_]+", text)


_ME: Final = frozenset("ich i mir mich mein meine".split())


def _is_whose(who: object, message: str, desk: Desk) -> bool:
    """False if the message names only one of the parents, and it is another one: "den kuchen macht jonas" is not "du".
    Whoever does not do it may be named too."""
    if desk.other_name.startswith("dem "):
        return True
    is_me, is_other = _named_parents(message, desk)
    return is_other == is_me or who == ("other" if is_other else "me")


def _named_parents(message: str, desk: Desk) -> tuple[bool, bool]:
    """Does it name whoever writes, and the other parent? "mein mann" is the other one and not "ich"."""
    rest, partners = thinking.MY_PARTNER.subn(" ", thinking._fold(message))
    said = {*_letters(rest)}
    mine = _ME | {thinking._fold((desk.my_name or "ich").split()[0])}
    return bool(said & mine), bool(partners) or thinking._fold(desk.other_name.split()[0]) in said


def _is_meant(thing: operations.Thing, made: Request, known: talk_check.Known, desk: Desk) -> bool:
    """If the message holds the number of a thing of the list, nothing else is changed unless the parent has named it
    too, now or before in the talk: "38 löschen" says nothing about 33."""
    numbers, of_a_reminder = known.numbers[0]
    listed = {one.number for _, one in made.listed if one.kind != "appointment"}
    return not (numbers | of_a_reminder) & listed or _is_named(thing, made, known, desk)


_POINTS_BACK: Final = frozenset("da dran daran dazu dafür davon das es".split())


def _is_about(thing: operations.Thing, made: Request, known: talk_check.Known) -> bool:
    """Is the new message about this thing? It names it, or it names nothing and points back ("sag mir da um 6
    bescheid"), and the answer of moss right above it names it."""
    message = made.read[0]
    if thing.number in known.numbers[0][thing.kind == "alarm"] or talk_check.names_it(message, [thing.text]):
        return True
    said = _letters(known.new.rest.lower())
    points_back = not _POINTS_BACK.isdisjoint(said) and all(
        word == "bescheid" or words.is_small_word(word) for word in said
    )
    return points_back and talk_check.names_it(made.last, [thing.text])


def _is_away_named(thing: operations.Thing, message: str, desk: Desk) -> bool:
    """An absence has no word of its own: the parent names who is away, and of "ich" also that it is about being away or
    one of its days."""
    is_me, is_other = _named_parents(message, desk)
    if thing.owner != "me":
        return is_other
    days = when.read(message, desk.now).days
    is_its_day = any(thing.day <= day <= thing.last for day in days) if thing.day and thing.last else False
    return is_me and ("weg" in _letters(message.lower()) or is_its_day)


def _is_named(thing: operations.Thing, made: Request, known: talk_check.Known, desk: Desk) -> bool:
    """Has the parent named it in this talk, by its number or by a word of it?"""
    if thing.kind == "absence" and any(_is_away_named(thing, said, desk) for said in known.typed):
        return True
    is_alarm = thing.kind == "alarm"
    is_taken = any(one.number == thing.number and one.kind != "alarm" for _, one in made.listed)
    for said, (numbers, of_a_reminder) in zip(known.typed, known.numbers, strict=True):
        if thing.number in (of_a_reminder if is_alarm else numbers):
            return True
        if is_alarm and not is_taken and thing.number in numbers:
            return True
        if talk_check.names_it(said, (thing.text, _title(thing))):
            return True
    return False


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
    raw: str, made: Request, desk: Desk, known: talk_check.Known, *, asks: bool, acts: Sequence[Act]
) -> tuple[str | None, str | None]:
    """The text with the names, or why it is dropped. An operation beside it never falls with it. `asks`: moss asks for
    a yes below it. An unknown day or time takes only its sentence along and what follows, and
    moss says so: then both are there."""
    if not raw.strip():
        return None, None
    back = privacy.restore(made.filtered, [(raw.strip(), MAX_ANSWER)])
    if back is None:
        return None, "placeholder or length"
    if "?" in raw and asks:
        return None, "a second question"
    days = [day for act in acts for day in (act.day, act.last) if day is not None]
    times = [act.at for act in acts if act.at is not None]

    def written(placeholder: str) -> str:
        return (privacy.restore(made.filtered, [(placeholder, MAX_ANSWER)]) or (placeholder,))[0]

    is_reminded = any(act.name == "erinnern" for act in acts)
    things = [(thing.text, thing.day, thing.kind) for _, thing in made.listed]

    def fault_of(said: str) -> str | None:
        return talk_check.fault_of(said, known, days, times, reminds=is_reminded, written=written, things=things)

    if (fault := fault_of(raw)) in ("date", "time"):
        front = talk_check.in_front(raw.strip(), lambda said: fault_of(said) is None)
        back = privacy.restore(made.filtered, [(front, MAX_ANSWER)]) if front else None
        if back is None:
            return None, fault
        return f"{_short_names(back[0], desk)}\n{REST_UNSURE_TEXT}", f"{fault}, cut from there on"
    return (None, fault) if fault else (_short_names(back[0], desk), None)


def _short_names(text: str, desk: Desk) -> str:
    """The filter puts "Jonas Muster" where "Jonas" stood."""
    for name in desk.family[0]:
        first, _, rest = name.name.partition(" ")
        if rest and name.rolle.casefold() in ("kind", "elternteil"):
            text = text.replace(name.name, first)
    return text


# ---- the entry ---------------------------------------------------------------------------------------------------


def answer(
    conn: sqlite3.Connection,
    member_id: int,
    text: str,
    now: int,
    engine: brain.Engine | None,
    *,
    is_released: bool = False,
) -> Talk | NoTalk:
    """What Claude makes of this message, checked, or why nobody asks Claude. At most one request leaves. It never
    raises, and the store is only read. `is_released`: the parent has said that Claude may read this very text. Then the
    small model is not asked about it, but every rule of the code is."""
    if engine is None:
        return NoTalk("off")
    asked = list[bool]()
    try:
        found = _answer(conn, member_id, text, now, engine, asked, is_released)
    except Exception:
        found = NoTalk("own")
    if isinstance(found, NoTalk):
        found = replace(found, was_asked=bool(asked))
    engine.health.count(found.reason if isinstance(found, NoTalk) else "asked")
    return found


def _answer(
    conn: sqlite3.Connection,
    member_id: int,
    text: str,
    now: int,
    engine: brain.Engine,
    asked: list[bool],
    is_released: bool,
) -> Talk | NoTalk:
    if not engine.talks:
        return NoTalk("off")
    if len(text) > brain.MAX_INPUT_CHARS:
        return NoTalk("long")
    if engine.health.paused():
        return NoTalk("pause")

    def send(filtered: Filtered, today: date) -> str | NoTalk:
        asked.append(True)
        result = ask(engine.door, TALK, filtered, today)
        found = NoTalk(result.reason) if isinstance(result, Failed) else result.text
        engine.health.heard(found.reason if isinstance(found, NoTalk) else "asked")
        return found

    return through(conn, member_id, text, now, engine.here, send, is_released=is_released)


def through(
    conn: sqlite3.Connection,
    member_id: int,
    text: str,
    now: int,
    here: brain.Here | None,
    send: Callable[[Filtered, date], str | NoTalk],
    *,
    is_released: bool = False,
) -> Talk | NoTalk:
    """All of `answer` that decides what goes out and what comes back. `send`: the way to Claude, and back comes the
    text. The release is bound to what this does with an invented household, and there `send` only keeps the request
    (`talk_probe`)."""
    so_far = _so_far(member_id, now)
    try:
        desk = operations.desk(conn, member_id, now, offered=_offered_of(so_far, conn, member_id))
    except ValueError, TypeError, brain.Damaged:
        return NoTalk("family")
    if desk.is_by_rule(text):
        return NoTalk("health" if privacy.is_health(text, desk.family[0]) else "private")
    if isinstance(alone := _alone(text, desk), NotSent):  # the word lists come first
        return NoTalk(alone.reason)
    if not is_released and desk.is_for_one(text):  # it names what the small model has kept here today
        return _only_the_model("private", text, desk)
    model = local.here() if here is None else here
    harmless = _still_harmless(conn, member_id, text, now, desk, so_far, is_released)
    turns = _past_the_model(text, harmless, model, is_released)
    if turns is None:
        return _only_the_model("stays", text, desk)
    withheld = [one.text for one, left in zip(so_far, turns, strict=True) if one is not None and left is None]
    made = build(text, desk, turns, None if here is None else here.may_go, withheld)
    if isinstance(made, NotSent):
        return NoTalk(made.reason)
    raw = send(made.filtered, desk.today)
    if isinstance(raw, NoTalk):
        return raw
    found = read(raw, made, desk)
    if found is not None and not _is_empty(found):
        return found
    has_only_said = found is not None and any(one.startswith("antwort: ") and one != _BESIDE for one in found.dropped)
    return NoTalk("schema", says=NOT_SURE_TEXT if has_only_said else "")


def _offered_of(turns: Sequence[Turn | None], conn: sqlite3.Connection, member_id: int) -> tuple[str, ...]:
    """The thoughts that moss has offered to keep and that are words of a message Claude has read and answered: they
    are not private for waiting. One that the parent keeps is."""
    read = [{*_letters(one.text.casefold())} for one in turns if one is not None and one.own is not None]
    return tuple(
        one
        for one in confirm.thoughts_asked_about(conn, member_id)
        if any({*_letters(one.casefold())} <= said for said in read)
    )


def _only_the_model(reason: str, text: str, desk: Desk) -> NoTalk:
    """The small model keeps this message here. If the filter and the last check of the door would not let it go either,
    no yes of a parent could change that."""
    made = build(text, desk, ())
    if isinstance(made, NotSent):
        return NoTalk(made.reason)
    return NoTalk(reason, may_release=True) if may_pass(TALK, made.filtered, desk.today) else NoTalk("blocked")


# What the code says of who looks after a child, of the family, and of what a step waits for
_TELLS: Final = re.compile(
    r"Betreuung|Schließzeit|Da ist: |“ ist da\b|\bwartet auf |\bgeboren am\b|\bist (?:euer|dein) Kind\b|\bverwandt\b"
    r"|\bgeht hin\b|\bbringt hin\b|\bbei den Kindern\b|\bWeißt du über\b",
    re.IGNORECASE,
)


def _still_harmless(
    conn: sqlite3.Connection,
    member_id: int,
    text: str,
    now: int,
    desk: Desk,
    turns: Sequence[Turn | None],
    is_released: bool = False,
) -> list[Turn | None]:
    """The talk so far, and a gap for what was harmless when it was written and is private by now, or the small model
    has looked at it since. Two messages of the parent in a row may be harmless only one by one: "ben bekommt schlecht",
    "luft"."""
    names = desk.family[0]
    relatives = [one for one in names if one.art.casefold() == "person" and one.rolle.casefold() not in _AT_HOME]

    def tells(reply: str) -> bool:
        if desk.is_for_one(reply) or chat_match._tells_an_age(reply) or _TELLS.search(reply):
            return True
        return any(talk_check.names_it(reply, [one.name, *one.spitznamen]) for one in relatives)

    left = list[Turn | None]()
    for one in turns:
        is_gap = one is None or (
            one.text
            and (
                chat_family.hold(conn, member_id, one.text, now, is_message=False) is not None  # it may hold a name
                or (desk.is_by_rule if one.is_released else desk.is_for_one)(one.text)
                or privacy.is_health(one.text, names)
                or (not one.is_released and local.here().holds(one.text))
            )
        )
        if one is None or is_gap:
            left.append(None)
            continue
        # "Fehlt noch ein Geschenk?" of Claude tells nothing, and without it the talk has no thread
        is_held = tells(one.by_moss) or (not one.is_released and local.here().holds(one.by_moss))
        left.append(one.without_reply() if is_held else one)
    said = [(n, one.text, one.is_released) for n, one in enumerate(left) if one is not None and one.text]
    said.append((len(left), text, is_released))
    for (n, first, was_free), (behind, second, is_free) in pairwise(said):
        joined, is_for_one = f"{first} {second}", desk.is_by_rule if was_free or is_free else desk.is_for_one
        if None not in left[n:behind] and (is_for_one(joined) or privacy.is_health(joined, names)):
            left[n] = None
            if behind < len(left):
                left[behind] = None
    return left


_AT_HOME: Final = ("kind", "elternteil")


def _of_the_parent(turn: Turn) -> tuple[str, ...]:
    return tuple(text for text in (turn.text, *turn.open) if text)


def _of_moss(turn: Turn) -> tuple[str, ...]:
    """What the small model is asked about in an answer."""
    return tuple(text for text in (_cut(turn.by_moss), *(turn.proposed if turn.own is None else ())) if text)


def _past_the_model(
    text: str, turns: Sequence[Turn | None], model: brain.Here, is_released: bool = False
) -> list[Turn | None] | None:
    """The talk so far with a gap for what the small model keeps here, or None: then it keeps the new message. It is
    asked on the spot about all that it has not seen, together with the message and in the time that the message has.
    Without it, or if it is too slow, this changes nothing, as for a single message. What the parent has released it is
    not asked about."""
    left, seen, held = list(turns), set[str](), frozenset[str]()
    while True:
        first = _first_told(left)
        needed = [] if is_released else [text]
        for n, one in enumerate(left):
            # of the older ones only what is open goes along
            if one is not None and not one.is_released and (n >= first or one.open):
                needed += [*_of_the_parent(one), *(_of_moss(one) if n >= first else ())]
        if seen.issuperset(needed):  # a gap is shorter, so an older one may have come in
            return left
        held |= model.which_stay(one for one in needed if one not in seen)
        seen.update(needed)
        if text in held and not is_released:
            return None
        for n, one in enumerate(left):
            if one is None or one.is_released:
                continue
            if not held.isdisjoint(_of_the_parent(one)):
                left[n] = None
            elif not held.isdisjoint(_of_moss(one)) or any(map(model.tells, (one.reply or "", *one.proposed))):
                left[n] = one.without_reply()


def _is_empty(found: Talk) -> bool:
    return found.text is None and not (found.acts or found.plan or found.open)
