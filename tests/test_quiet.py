"""Part 1b: E5, the quiet hours 23:00 to 06:00 Berlin (rows B1-B5)."""

import ast
import time
from datetime import time as clock
from pathlib import Path

import pytest

import moss
from moss import scheduler
from moss.scheduler import in_quiet_hours

SRC = Path(moss.__file__).parent

# B1: winter, 15./16.01.2027 (Berlin = UTC+1)
WINTER = [
    (1_800_046_800, False),  # 22:00:00
    (1_800_050_399, False),  # 22:59:59
    (1_800_050_400, True),  # 23:00:00
    (1_800_054_000, True),  # 00:00:00
    (1_800_075_599, True),  # 05:59:59
    (1_800_075_600, False),  # 06:00:00
    (1_800_010_800, False),  # 12:00:00
]
# B2: spring forward, 27./28.03.2027 (01:00 UTC jumps 02:00 to 03:00): the quiet night is 6 hours long
SPRING = [
    (1_806_184_799, False),  # 22:59:59 CET
    (1_806_184_800, True),  # 23:00:00 CET
    (1_806_195_600, True),  # 03:00:00 CEST, right after the jump
    (1_806_206_399, True),  # 05:59:59 CEST
    (1_806_206_400, False),  # 06:00:00 CEST
]
# B2b: fall back, 30./31.10.2027 (01:00 UTC jumps 03:00 to 02:00): the quiet night is 8 hours long
FALL = [
    (1_824_929_999, False),  # 22:59:59 CEST
    (1_824_930_000, True),  # 23:00:00 CEST
    (1_824_942_600, True),  # 02:30 CEST
    (1_824_946_200, True),  # 02:30 CET, the second one
    (1_824_958_799, True),  # 05:59:59 CET
    (1_824_958_800, False),  # 06:00:00 CET
]


@pytest.mark.parametrize(("at", "quiet"), [*WINTER, *SPRING, *FALL])
def test_b1_b2_the_quiet_window_edges(at: int, quiet: bool) -> None:
    assert in_quiet_hours(at) is quiet


def test_b1_the_old_window_would_be_red() -> None:
    assert in_quiet_hours(1_800_046_800) is False  # 22:00:00: the old start was 22:00
    assert in_quiet_hours(1_800_075_600) is False  # 06:00:00: the old end was 07:00


def test_b1_the_window_constants() -> None:
    assert (scheduler.QUIET_START, scheduler.QUIET_END) == (clock(23, 0), clock(6, 0))


# B3: every minute of 2027 against an oracle that knows only the two jumps and fixed offsets

YEAR_START = 1_798_761_600  # 2027-01-01T00:00:00Z
MINUTES = 525_600
UP = 1_806_195_600  # 2027-03-28T01:00:00Z: from here on UTC+2
DOWN = 1_824_944_400  # 2027-10-31T01:00:00Z: from here on UTC+1 again


def oracle(t: int, up: int, down: int, plus: int = 0) -> bool:
    offset = (7200 if up <= t < down else 3600) + plus
    wall = (t + offset) % 86400
    return wall >= 23 * 3600 or wall < 6 * 3600


def disagreements(up: int, down: int, plus: int = 0) -> int:
    return sum(in_quiet_hours(t) != oracle(t, up, down, plus) for t in range(YEAR_START, YEAR_START + MINUTES * 60, 60))


def test_b3_every_minute_of_2027_agrees_with_the_oracle() -> None:
    assert disagreements(UP, DOWN) == 0


def test_b3_null_control_an_oracle_with_a_wrong_offset_or_jump_disagrees() -> None:
    assert disagreements(UP, DOWN, plus=3600) > 0
    assert disagreements(UP + 6 * 3600, DOWN) > 0


# B4: one definition, one call, the constants only inside it


def uses(sources: dict[str, str]) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {"def": [], "call": [], "const": []}
    for name, source in sorted(sources.items()):
        tree = ast.parse(source)
        defs = [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)]

        def owner(line: int, defs: list[ast.FunctionDef] = defs) -> str:
            return next((d.name for d in defs if d.lineno <= line <= (d.end_lineno or d.lineno)), "<module>")

        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef) and node.name == "in_quiet_hours":
                found["def"].append(f"{name}")
            called = None
            if isinstance(node, ast.Call):
                f = node.func
                called = f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else None
            if called == "in_quiet_hours":
                found["call"].append(f"{name}:{owner(node.lineno)}")
            ident = node.id if isinstance(node, ast.Name) else node.attr if isinstance(node, ast.Attribute) else None
            if ident in ("QUIET_START", "QUIET_END"):
                found["const"].append(f"{name}:{owner(node.lineno)}")
            if isinstance(node, ast.ImportFrom) and any(a.name in ("QUIET_START", "QUIET_END") for a in node.names):
                found["const"].append(f"{name}:import")
    return found


def real_sources() -> dict[str, str]:
    return {p.relative_to(SRC).as_posix(): p.read_text() for p in SRC.rglob("*.py")}


def test_b4_one_definition_one_call_and_the_constants_stay_inside() -> None:
    got = uses(real_sources())
    assert got["def"] == ["scheduler.py"]
    assert got["call"] == ["chat_facts.py:_is_quiet", "notify.py:_briefings", "scheduler.py:tick"]
    assert sorted(set(got["const"])) == ["scheduler.py:<module>", "scheduler.py:in_quiet_hours"]
    assert {c for c in got["const"] if c.endswith("<module>")} == {"scheduler.py:<module>"}


@pytest.mark.parametrize(
    ("target", "code"),
    [
        ("chat.py", "\nfrom moss.scheduler import in_quiet_hours\n\n\ndef _x(t):\n    return in_quiet_hours(t)\n"),
        ("receipt.py", "\nfrom moss import scheduler\n\n\ndef _x(t):\n    return t < scheduler.QUIET_START\n"),
        ("scheduler.py", "\n\ndef _again(t):\n    return in_quiet_hours(t)\n"),
        ("app.py", "\nimport moss.scheduler\nX = moss.scheduler.QUIET_END\n"),
    ],
)
def test_b4_null_control_each_plant_changes_the_result(target: str, code: str) -> None:
    sources = real_sources()
    base = uses(sources)
    sources[target] += code
    assert uses(sources) != base


# B5: the process time zone changes nothing


def test_b5_the_result_does_not_depend_on_the_process_time_zone(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TZ", "Pacific/Auckland")
    time.tzset()
    try:
        assert [in_quiet_hours(t) for t, _ in WINTER + SPRING + FALL] == [q for _, q in WINTER + SPRING + FALL]
    finally:
        monkeypatch.undo()
        time.tzset()


def test_b5_null_control_a_naive_local_time_gives_other_answers(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TZ", "Pacific/Auckland")
    time.tzset()
    try:
        naive = [time.localtime(t).tm_hour >= 23 or time.localtime(t).tm_hour < 6 for t, _ in WINTER]
        assert naive != [q for _, q in WINTER]
    finally:
        monkeypatch.undo()
        time.tzset()
