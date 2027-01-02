"""What can be checked of `docs/ton.md`: the old forms, emojis, more than one command, and the length of a text."""

import ast
import re
import unicodedata
from collections.abc import Iterator
from pathlib import Path

import pytest

import moss

SOURCE = Path(moss.__file__).parent
SPOKEN = (
    *(
        "cli_text",
        "briefing",
        "settling",
        "sundays",
        "visits",
        "late",
        "last_time",
        "more",
        "protocol",
        "feedback",
        "operations",
    ),
    *(path.stem for path in SOURCE.glob("chat*.py")),
)
OLD = re.compile(
    r"Richtig\?|Antworte\b|[Bb]itte antworte|\b[Dd]u musst|\b[Ii]hr müsst|Es wurde|Es hat sich nichts geändert|"
    r"[Uu]ngültig|Deine Eingabe|Verworfen|Vorhaben\b|\bgerne!"
)
COMMAND = re.compile(
    r"(?:: |, | oder )(?:ja|nein|zeig|erledigt|verschiebe|streiche|antwort|notiz|ich|beide|offen|gemeinsam|plane|denk"
    r"|nimm|[Vv]ergiss|folgetermin) (?:\{\}|…)"
    r"|: (?:fertig|zurück|Weiter|Pause|Fragen|Überspringen|Schluss|Hilfe)\b"
)
# A parent chooses between two things here, or meets moss for the first time.
A_CHOICE = {
    *("HELP_TEXT", "FIRST_CONTACT_TEXT", "HELLO_TEXT", "CONFIRM_WORD_TEXT", "SHARE_ANEW_TEXT"),
    *("_steps_too", "about_words", "_note", "_show", "followup_text", "moved_texts"),
}
# How moss works, said once: the help, what goes to Claude, what is written down or counted, what is damaged.
MAY_BE_LONG = {
    *("HELP_TEXT", "CLAUDE_NOTICE", "DAMAGED_TEXT", "STOPPED_TEXT", "ON_TEXT", "COUNTS_TEXT", "AGAIN_TEXT"),
}
LONGEST = 240


def _said(source: str) -> Iterator[tuple[str, str]]:
    """The name of the constant or function, and each text in it with {} for a value. No doc strings, no names."""
    tree = ast.parse(source)
    skip = {id(n.value) for n in ast.walk(tree) if isinstance(n, ast.Expr)}
    skip |= {id(part) for n in ast.walk(tree) if isinstance(n, ast.JoinedStr) for part in n.values}
    skip |= {
        id(part)
        for n in ast.walk(tree)
        if isinstance(n, ast.Compare) or (isinstance(n, ast.Call) and ast.unparse(n.func).startswith("re."))
        for part in ast.walk(n)
    }

    def go(node: ast.AST, where: str) -> Iterator[tuple[str, str]]:
        for child in ast.iter_child_nodes(node):
            here = where
            if isinstance(child, ast.FunctionDef | ast.ClassDef):
                here = child.name
            elif isinstance(child, ast.Assign | ast.AnnAssign) and not where:
                here = ast.unparse(child.targets[0] if isinstance(child, ast.Assign) else child.target)
            if id(child) not in skip:
                if isinstance(child, ast.Constant) and isinstance(child.value, str) and " " in child.value:
                    yield here, re.sub(r"\{[^{}]*\}", "{}", child.value)
                elif isinstance(child, ast.JoinedStr):
                    yield here, "".join(str(v.value) if isinstance(v, ast.Constant) else "{}" for v in child.values)
            yield from go(child, here)

    yield from go(tree, "")


def wrong(source: str) -> list[str]:
    found = []
    for where, text in _said(source):
        if where.startswith("_") and where.isupper():
            continue  # words that moss reads
        if OLD.search(text):
            found.append(f"{where}: old: {text}")
        if any(unicodedata.category(char) == "So" or char == "\ufe0f" for char in text):
            found.append(f"{where}: emoji: {text}")
        if where not in A_CHOICE and len(COMMAND.findall(text)) > 1:
            found.append(f"{where}: commands: {text}")
        if where not in MAY_BE_LONG and len(text) > LONGEST:
            found.append(f"{where}: long: {text}")
    return found


@pytest.mark.parametrize("name", SPOKEN)
def test_the_texts_keep_to_the_voice(name: str) -> None:
    source = (SOURCE / f"{name}.py").read_text(encoding="utf-8")
    assert wrong(source) == []


@pytest.mark.parametrize(
    "text",
    [
        "Mika ist euer Kind. Richtig? Antworte ja oder nein.",
        "Gut, eingeplant! 🎉",
        "Ist eingeplant. Ansehen: zeig {n}, erledigt: erledigt {n}",
        "Das ist ein Satz. " * 14,
    ],
)
def test_null_control_a_text_like_a_form_is_found(text: str) -> None:
    assert len(wrong(f"A_TEXT = {text!r}\n")) == 1
    assert len(wrong(f"def say(n: int) -> str:\n    return f{text!r}\n")) == 1


def test_the_names_of_the_exceptions_exist() -> None:
    names = {where for name in SPOKEN for where, _ in _said((SOURCE / f"{name}.py").read_text(encoding="utf-8"))}
    assert names >= A_CHOICE | MAY_BE_LONG
