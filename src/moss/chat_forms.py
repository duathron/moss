"""The three new forms of a message, read in one place (part W7-0): "37 wartet auf ..., bis ...", "Beim nächsten
Schwimmen: ..." and "nimm 14 mit".

`chat_wait`, `chat_next` and `chat_moved` only call `read`. A message that nearly has one of the first two forms comes
back as such: moss then says how it is written, and nothing of it is stored or goes to Claude.
"""

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Final, Literal

from moss import brain, chat_plans
from moss.scheduler import TZ

MOST_CHARS: Final = 400  # a longer message has no form, at most nearly one
_NEAR: Final = 120  # so far into a message a form that is only nearly one is looked for


@dataclass(frozen=True, repr=False)
class Form:
    """`number`: the step that waits, or the plan to take along. `what`: whom it waits for, or the word of the next
    date. `day`: the words that name it, for `chat_plans.read_day`. `text`: what to say at the next date. Pieces that
    were not typed are None. With `is_nearly` only `kind` and perhaps `number` are filled."""

    kind: Literal["wait", "next", "take"]
    number: int | None = None
    what: str | None = None
    day: str | None = None
    text: str | None = None
    is_always: bool = False
    is_nearly: bool = False


_NUMBER: Final = r"#?(?P<n>[1-9]\d{0,8})(?![\w/&+-]|[.,:]\d)"
_WAITS: Final = re.compile(rf"(?:schritt\s+)?{_NUMBER}\s+wartet\b(?P<rest>.*)", re.IGNORECASE | re.DOTALL)
_UNTIL: Final = re.compile(r"\bbis\b", re.IGNORECASE)
_FOR: Final = re.compile(r"auf\s+(?P<what>\S.*)", re.IGNORECASE | re.DOTALL)
_PLEASE: Final = re.compile(r"[\s,]+bitte\W*\Z", re.IGNORECASE)

_SEVERAL: Final = r"(?:(?:\s*,\s*|\s+)(?:(?:und|u\.)\s+)?#?\d{1,9}(?![\w/&+-]|[.,:]\d))*"
_NUMBER_FIRST: Final = re.compile(
    rf"(?:(?:der|die|den|das|nr|nummer|schritte?)\b\.?\s*){{0,3}}{_NUMBER}{_SEVERAL}", re.IGNORECASE
)
_WAITS_FIRST: Final = re.compile(rf"wartet\s+(?:(?:der|die|das)\s+)?(?:schritt\s+)?{_NUMBER}\s+auf\b", re.IGNORECASE)
_WAITING: Final = chat_plans._set("warte wartet warten wart wartete")
_MUST: Final = chat_plans._set("muss muessen")

_AT: Final = r"(?:beim|bei(?:\s+(?:der|dem|den))?)"
_EACH: Final = r"jedes\s*mal"
_NOT_JUST_TIME: Final = r"(?!mal\b(?!\s+\w))"  # "Beim nächsten Mal" alone names nothing
_NEXT: Final = rf"{_AT}\s+n(?:ä|ae)chste[nmrs]?\s+{_NOT_JUST_TIME}(?:mal\s+(?:{_AT}\s+)?)?"
_AT_NEXT: Final = re.compile(
    rf"{_NEXT}(?P<next>.+)|wenn\s+wieder\s+(?P<again>.+?)(?:\s+da)?\s+(?:ist|sind)"
    rf"|{_EACH}\s+{_AT}\s+(?P<each>.+)|{_AT}\s+(?P<always>.+?),?\s+{_EACH}",
    re.IGNORECASE,
)
# The same, nearly so. `mal` with a small word behind it is a sentence: "Beim nächsten Mal bringe ich Kuchen mit"
_NEARLY_AT: Final = re.compile(
    r"(?:be?i?e?m|bein|bei(?:\s+(?:der|dem|den))?|zu[mr]?)\s+(?:n(?:ä|ae)(?:ch|h?st)|nachst)\w*"
    r"\s+(?P<mal>mal\b\s*)?(?P<word>\w+)?",
    re.IGNORECASE,
)
_NEARLY_NEXT: Final = re.compile(
    r"(?:(?:das|der|die|den|im|am|fürs?)\s+)?n(?:ä|ae)(?:ch?t?s|hs)\w*\s+(?P<mal>mal\b\s*)?(?P<word>\w+)?",
    re.IGNORECASE,
)
_AGAIN: Final = re.compile(rf"wenn\s+wieder\s+\w|{_EACH}\s+{_AT}\s+\w|{_AT}\s+\S+\s+{_EACH}\b", re.IGNORECASE)
_AGAIN_BEFORE_COLON: Final = re.compile(rf"wenn\b.*\bwieder\b|immer\s+{_AT}\s+\w", re.IGNORECASE | re.DOTALL)
_A_TIME: Final = chat_plans._set("wochenende fruehling fruehjahr sommer herbst winter ferien") | chat_plans._COUNTED
_COLON: Final = re.compile(r":(?!\d\d(?!\d))")  # not the one of a clock time

_FILL: Final = r"(?:(?:den|die|das|vorhaben|schritte|alle|alles|bitte|doch|mal|dann)\s+)*"
_TAKES: Final = re.compile(rf"nimm\s+{_FILL}{_NUMBER}\s+{_FILL}mit(?:\s+auf\s+(?P<day>\S.*))?", re.IGNORECASE)


def read(text: str, member_id: int, now_ts: int) -> Form | None:
    """The form of this message; None: it has none, or it is a reminder.

    Only while moss would take a free sentence of this parent as an answer to a plan, "Beim nächsten Schwimmen
    Badekappe" without its colon is nearly a form: else a thought of one parent would stand in a plan of both.
    """
    now = datetime.fromtimestamp(now_ts, TZ)
    form = _read(chat_plans._start(text).strip(), member_id, now)
    return None if form is None or brain.by_code(text, now) != brain.NoReminder() else form


def _read(text: str, member_id: int, now: datetime) -> Form | None:
    is_long = len(text) > MOST_CHARS
    found = _wait(text) or _next(text, now)
    if found is not None and not (is_long and found.kind == "next"):  # a letter can begin "Beim nächsten Elternabend: "
        return Form(found.kind, found.number, is_nearly=True) if is_long else found
    if not is_long and (m := _TAKES.fullmatch(_PLEASE.sub("", text).rstrip(" .!"))) is not None:
        return Form("take", int(m["n"]), day=m["day"])
    head = text[:_NEAR]
    is_next = not is_long and "?" not in text and _nearly_next(text, now)
    if is_next and chat_plans.in_talk(member_id, int(now.timestamp())):
        return Form("next", is_nearly=True)
    return _nearly_waits(head)


def _wait(text: str) -> Form | None:
    m = _WAITS.fullmatch(text)
    if m is None or "?" in text:
        return None
    rest, day = _PLEASE.sub("", m["rest"]).strip(" ,.!\n"), None
    if (cuts := [cut.span() for cut in _UNTIL.finditer(rest)]) and rest[cuts[-1][1] :].strip():
        day = rest[cuts[-1][1] :].strip()
        rest = rest[: cuts[-1][0]].strip(" ,\n")
    whom = _FOR.fullmatch(rest)
    if rest and whom is None:  # "37 wartet noch auf ..."
        return None
    return Form("wait", int(m["n"]), None if whom is None else whom["what"], day)


def _nearly_waits(head: str) -> Form | None:
    if (m := _WAITS_FIRST.match(head)) is not None:
        return Form("wait", int(m["n"]), is_nearly=True)
    m = _NUMBER_FIRST.match(head)
    if m is None:
        return None
    words = chat_plans._WORD.findall(head[m.end() :])
    keys = [chat_plans.key(word) for word in words]
    if keys and keys[0] in _MUST:
        is_near = "warten" in keys
    else:
        before = next((n for n, word in enumerate(keys[:3]) if word in _WAITING), None)
        # "3 Kinder warten", "3 Handwerker warten": the number counts something
        is_near = before is not None and not any(
            word[0].isupper() or known in chat_plans._COUNTED
            for word, known in zip(words[:before], keys[:before], strict=True)
        )
    return Form("wait", int(m["n"]), is_nearly=True) if is_near else None


def _nearly_next(text: str, now: datetime) -> bool:
    """Would a parent mean "Beim nächsten Schwimmen: ..." by this? Not if it names a time: "Nächste Woche"."""
    colon = _COLON.search(text)
    if colon is not None and brain.by_code(text[colon.end() :].strip(), now) != brain.NoReminder():
        return False
    if _AGAIN.match(text) is not None:
        return True
    if colon is not None and _AGAIN_BEFORE_COLON.match(text[: colon.start()]) is not None:
        return True
    at, bare = _NEARLY_AT.match(text), _NEARLY_NEXT.match(text)
    m = at or bare
    if m is None:
        return False
    word, before = m["word"], colon is not None and colon.start() <= _NEAR
    is_named = word is not None and (colon is None or m.start("word") < colon.start())
    if m["mal"] is not None and not is_named:
        return at is None and before  # "Beim nächsten Mal: ..." names nothing, "Nächstes Mal: ..." is in the help
    if not is_named or chat_plans._is_day_word(word) or chat_plans.key(word) in _A_TIME:
        return False
    if m["mal"] is not None:
        return before or word[0].isupper()
    if at is not None:
        return True
    # "Nächster Elternabend: 12.3." tells a day
    if colon is None or not before:
        return False
    return not isinstance(chat_plans.read_day(text[colon.end() :], int(now.timestamp())), chat_plans.Day)


def _next(text: str, now: datetime) -> Form | None:
    colon = _COLON.search(text)
    m = None if colon is None or colon.start() > _NEAR else _AT_NEXT.fullmatch(text[: colon.start()].strip())
    if colon is None or m is None or "?" in m[0]:
        return None
    word, said = next(filter(None, m.groups())).strip(" ,.\n"), text[colon.end() :].strip()
    if not chat_plans._words(word) or brain.by_code(said, now) != brain.NoReminder():
        return None
    if not said:
        return Form("next", is_nearly=True)
    return Form("next", what=word, text=said, is_always=bool(m["each"] or m["always"]))
