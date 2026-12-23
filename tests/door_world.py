"""A fresh door for a test. `moss.claude` allows one per process; only here the open one is put aside."""

from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from privacy_world import TODAY
from test_claude import KEY, key_file

from moss import claude
from moss.claude import Door

TRANSPORT = claude._Transport


def new_process(monkeypatch: pytest.MonkeyPatch) -> None:
    """As after a start of moss: no door is open yet. Production code cannot do this, see `reach_problems`."""
    monkeypatch.setattr(claude, "_open_door", None)


def open_door(
    monkeypatch: pytest.MonkeyPatch,
    folder: Path,
    transport: Any,
    log: Callable[[str], None] = lambda line: None,
    today: Callable[[], date] = lambda: TODAY,
    fixed: date | None = None,
) -> Door:
    """A door with a made-up key whose requests go through `transport`, on the clock of that and on `today`.

    With `fixed` it is the measuring door for that day.
    """
    new_process(monkeypatch)
    monkeypatch.setattr(claude, "_Transport", lambda key: transport)
    monkeypatch.setattr(claude, "_monotonic", transport._clock)
    monkeypatch.setattr(claude, "_berlin_today", today)
    path = key_file(folder, f"MOSS_CLAUDE_KEY={KEY}\n")
    return Door(path, log) if fixed is None else claude.measuring_door(path, log, fixed)
