"""One decision for message text: may this character be saved or shown (part 1d-2a).

`is_visible` is used by `text_ok` (every save path) and by `channels.cli.sanitize` (the output). Category
`C*`, `Zl`, `Zp` and `Zs` (except the plain space) are never visible. `HIDDEN` adds the characters that no category
catches and that render as nothing: Unicode Default_Ignorable_Code_Point without the categories above and without the
emoji selectors U+FE0E/U+FE0F, plus U+2800 (BRAILLE PATTERN BLANK) and U+1D159 (MUSICAL SYMBOL NULL NOTEHEAD).
"""

import re
import unicodedata
from typing import Final

MAX_TEXT: Final = 500  # characters of a stored text

_HIDDEN_RANGES: Final = (
    (0x034F, 0x034F),
    (0x115F, 0x1160),
    (0x17B4, 0x17B5),
    (0x180B, 0x180D),
    (0x180F, 0x180F),
    (0x3164, 0x3164),
    (0xFFA0, 0xFFA0),
    (0xFE00, 0xFE0F),
    (0xE0100, 0xE01EF),
    (0x2800, 0x2800),
    (0x1D159, 0x1D159),
)
_KEPT_VISIBLE: Final = frozenset({0xFE0E, 0xFE0F})  # emoji carry them; a saved emoji text must still pass `später`

HIDDEN: Final = frozenset(
    chr(cp) for first, last in _HIDDEN_RANGES for cp in range(first, last + 1) if cp not in _KEPT_VISIBLE
)

# What a stored text may consist of, besides letters, emoji and dashes: see `plain`.
_KEPT: Final = frozenset(
    " 0123456789.,;:!?…'()[]{}<>/\\&%‰€$£§@#*+=_~|^–—°·•®™×÷−±≤≥≠≈→←⁰¹²³⁴⁵⁶⁷⁸⁹₀₁₂₃₄₅₆₇₈₉¼½¾⅐⅑⅒⅓⅔⅕⅖⅗⅘⅙⅚⅛⅜⅝⅞↉"
)
_LETTERS: Final = ((0x0041, 0x052F), (0x1E00, 0x1FFF))  # the blocks of Latin, Greek and Cyrillic
_EMOJI: Final = (
    *((0x231A, 0x231B), (0x23F0, 0x23F3), (0x2600, 0x27BF), (0x2B05, 0x2B07), (0x2B50, 0x2B50), (0x2B55, 0x2B55)),
    *((0x1F1E6, 0x1F1FF), (0x1F300, 0x1F64F), (0x1F680, 0x1F6FF), (0x1F7E0, 0x1F7EB), (0x1F900, 0x1FAFF)),
)
_EMOJI_LOOK: Final = "\ufe0f"  # asks for the coloured picture; only behind an emoji
_APOSTROPHES: Final = "´`\u02bb\u02bc\u02bd\u2018"  # typed instead of the apostrophe
_PRIMES: Final = "′″‴⁗"  # behind a number: feet, inches, minutes, seconds
# Two of them side by side look like one double quotation mark; or a gap.
_RUN: Final = re.compile(r"([',<>·•^ ])\1+")


def is_visible(c: str) -> bool:
    """True if the character may be saved or shown: no `C*`, `Zl`, `Zp`, `Zs` (but the space) and not in `HIDDEN`."""
    cat = unicodedata.category(c)
    if cat.startswith("C") or cat in ("Zl", "Zp") or (cat == "Zs" and c != " "):
        return False
    return c not in HIDDEN


def is_mark(c: str) -> bool:
    """True for a combining mark (category `M*`): the one place that asks this."""
    return unicodedata.category(c).startswith("M")


def has_base(text: str) -> bool:
    """True if at least one character is visible and not a combining mark (a text of marks only renders empty)."""
    return any(is_visible(c) and not is_mark(c) for c in text)


def text_ok(text: str) -> bool:
    if not text or len(text) > MAX_TEXT or text != text.strip():
        return False
    return all(is_visible(c) for c in text) and has_base(text)


def is_help(text: str) -> bool:
    """True for the help word (any case, any width, white space around it)."""
    return unicodedata.normalize("NFKC", text).strip().casefold() == "hilfe"


def _within(c: str, blocks: tuple[tuple[int, int], ...]) -> bool:
    return any(first <= ord(c) <= last for first, last in blocks)


def _is_letter(c: str) -> bool:
    return unicodedata.category(c) in ("Lu", "Ll", "Lt") and _within(c, _LETTERS)


def _has_value(c: str) -> bool:
    """True for a letter, number, sign or currency, and another form of a kept character (full-width %, one-sign °C)."""
    category = unicodedata.category(c)
    if category[0] in "LN" or category in ("Sm", "Sc"):
        return True
    return any(x != " " and (x in _KEPT or _is_letter(x)) for x in unicodedata.normalize("NFKC", c))


def one_form(text: str) -> str:
    """One spelling for what a phone writes in two: composed umlauts, and `'` for the typographic apostrophe."""
    return unicodedata.normalize("NFC", text).replace("\u2019", "'")


def plain(text: str) -> str | None:
    """Only what is known to be harmless stays, so that a text can never look like the end of a quotation of moss.

    A combining mark falls away, any other unknown character becomes a space, so that nothing is joined. None if a
    letter, a number or a sign would be lost: the text would say something else. Known exception: a symbol that is
    neither a sign nor an emoji (© ⌀) becomes a space too.
    """
    text = one_form(text)
    out: list[str] = []
    emoji = False  # was the character before an emoji?
    for i, c in enumerate(text):
        category = unicodedata.category(c)
        picture = category in ("So", "Sk") and _within(c, _EMOJI) and "QUOTATION" not in unicodedata.name(c, "")
        if c in _KEPT or picture or _is_letter(c) or (c == _EMOJI_LOOK and emoji):
            out.append(c)
        elif category == "Pd":
            out.append("-")
        elif c in _APOSTROPHES and 0 < i < len(text) - 1 and _is_letter(text[i - 1]) and _is_letter(text[i + 1]):
            out.append("'")
        elif _has_value(c) or (c in _PRIMES and out and unicodedata.numeric(out[-1], None) is not None):
            return None
        elif not is_mark(c):
            out.append(" ")
        emoji = picture
    return _RUN.sub(r"\1", "".join(out)).strip()
