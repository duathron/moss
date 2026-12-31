"""How a longer message is built: a heading, parts with an empty line between them, and one hint at the very bottom.

A style is kept beside the text (`Text`) and never as a sign inside it. So nothing that a parent, a calendar or Claude
has written can make a format, and a channel without styles shows the same text without a trace of them.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Final, Literal

Style = Literal["BOLD", "ITALIC"]  # the words of `signal-cli`

BULLET: Final = "• "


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


def _styled(text: str, style: Style) -> Text:
    return Text(text, [Span(0, len(text), style)] if text else ())


@dataclass(frozen=True, repr=False)
class Part:
    """Some lines under a heading of their own, or without one if it is empty."""

    heading: str
    lines: Sequence[str]


def message(heading: str, parts: Iterable[Part | str], hint: str = "") -> Text:
    """A part without lines is left out together with its heading. A `str` is a paragraph that stands as it is."""
    blocks: list[str] = [_styled(heading, "BOLD")]
    for part in parts:
        if isinstance(part, str):
            blocks.append(part)
        elif part.lines:
            lines = [BULLET + line for line in part.lines]
            blocks.append(joined("\n", [_styled(part.heading, "BOLD"), *lines] if part.heading else lines))
    blocks.append(_styled(hint, "ITALIC"))
    return joined("\n\n", filter(None, blocks))
