"""One decision for message text: may this character be saved or shown (part 1d-2a).

`is_visible` is used by `scheduler.text_ok` (every save path) and by `channels.cli.sanitize` (the output). Category
`C*`, `Zl`, `Zp` and `Zs` (except the plain space) are never visible. `HIDDEN` adds the characters that no category
catches and that render as nothing: Unicode Default_Ignorable_Code_Point without the categories above and without the
emoji selectors U+FE0E/U+FE0F, plus U+2800 (BRAILLE PATTERN BLANK) and U+1D159 (MUSICAL SYMBOL NULL NOTEHEAD).
"""

import unicodedata
from typing import Final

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
