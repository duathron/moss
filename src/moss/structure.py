"""How a longer message is built: a heading, parts with an empty line between them, and one hint at the very bottom.

A style is kept beside the text (`Text`) and never as a sign inside it. So nothing that a parent, a calendar or Claude
has written can make a format, and a channel without styles shows the same text without a trace of them.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from itertools import pairwise
from typing import Final, Literal

Style = Literal["BOLD", "ITALIC"]  # the words of `signal-cli`

BULLET: Final = "• "
FEW: Final = 4  # so many lines are an answer in some sentences, and no list


@dataclass(frozen=True)
class Span:
    """These characters of a text have this style, counted as Python counts them."""

    start: int
    end: int
    style: Style


class Text(str):
    """A text that knows its styles. Only `+` and `joined` keep them, and move them along. Whatever else is done with it
    (cut, replaced, formatted, stored and read again) gives a plain `str`: a style can get lost, but it never stands at
    the wrong place."""

    spans: tuple[Span, ...]

    def __new__(cls, text: str, spans: Iterable[Span] = ()) -> Text:
        made = super().__new__(cls, text)
        made.spans = tuple(spans)
        return made

    def __add__(self, other: str) -> Text:
        return joined("", (self, other))

    def __radd__(self, other: str) -> Text:
        return joined("", (other, self))


def joined(between: str, texts: Iterable[str]) -> Text:
    """Like `between.join(texts)`, with the styles of all of them. `between` itself has none."""
    pieces, spans, at = list[str](), list[Span](), 0
    for text in texts:
        if pieces:
            pieces.append(between)
            at += len(between)
        if isinstance(text, Text):
            spans += [Span(at + one.start, at + one.end, one.style) for one in text.spans]
        pieces.append(text)
        at += len(text)
    return Text("".join(pieces), spans)


def below(*texts: str | None) -> str:
    """Texts one below the other, without the empty ones. Beside one that has parts there is an empty line: else the
    next sentence would belong to its last part. The hint of one of them goes to the very bottom."""
    found = [one if isinstance(one, Text) else Text(one) for one in texts if one]
    pairs = [_without_hint(one) for one in found]
    is_question = bool(found) and found[-1].endswith("?")  # a question is what the next answer is for, so it stays last
    if sum(hint is not None for _, hint in pairs) == 1 and not is_question:  # of two, each stays with its text
        found = [body for body, _ in pairs if body] + [hint for _, hint in pairs if hint is not None]
    made = found[0] if found else Text("")
    for before, one in pairwise(found):
        begins_with_a_part = one.startswith(BULLET) or any(span.start == 0 for span in one.spans)
        has_parts = bool(before.spans) or "\n\n" in before or begins_with_a_part
        made = joined("\n\n" if has_parts else "\n", (made, one))
    return made if made.spans else str(made)


def _without_hint(text: Text) -> tuple[Text, Text | None]:
    last = text.spans[-1] if text.spans else None
    if last is None or last.style != "ITALIC" or last.end != len(text):
        return text, None
    return Text(text[: last.start].rstrip("\n"), text.spans[:-1]), _styled(text[last.start :], "ITALIC")


def _styled(text: str, style: Style) -> Text:
    return Text(text, [Span(0, len(text), style)] if text else ())


@dataclass(frozen=True, repr=False)
class Part:
    """Some lines under a heading of their own, or without one if it is empty. `bullet`: "" for lines that begin with a
    letter or a number which a parent can answer with."""

    heading: str
    lines: Sequence[str]
    bullet: str = BULLET


def numbered(text: str, number: int | None) -> str:
    """The number a parent can answer with stands behind, in brackets: `chat_match` finds it there in a quote."""
    return text if number is None else f"{text} ({number})"


def message(heading: str, parts: Iterable[Part | str], hint: str = "") -> Text:
    """A part without lines is left out together with its heading. A `str` is a paragraph that stands as it is."""
    blocks: list[str] = [_styled(heading, "BOLD")]
    for part in parts:
        if isinstance(part, str):
            blocks.append(part)
        elif part.lines:
            lines = [part.bullet + line for line in part.lines]
            blocks.append(joined("\n", [_styled(part.heading, "BOLD"), *lines] if part.heading else lines))
    blocks.append(_styled(hint, "ITALIC"))
    return joined("\n\n", filter(None, blocks))


def laid_out(groups: Iterable[Part | Sequence[str]], hint: str = "") -> str:
    """An answer that can be short or long. `FEW` lines stand one below the other as they are. More of them, or a part
    with a heading, make a `message`: then each group is a paragraph, and a `Part` without a heading a list."""
    found = [one for one in groups if (one.lines if isinstance(one, Part) else one)]
    lines = [line for one in found for line in (one.lines if isinstance(one, Part) else one)]
    if len(lines) + bool(hint) <= FEW and not any(isinstance(one, Part) and one.heading for one in found):
        return "\n".join([*lines, *([hint] if hint else [])])
    return message("", [one if isinstance(one, Part) else "\n".join(one) for one in found], hint)
