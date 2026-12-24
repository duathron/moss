"""Part 1d-2a: one decision for "may this character of a message be saved or shown" (rows W1 to W8)."""

import ast
import hashlib
import io
import sys
import unicodedata
from datetime import datetime
from pathlib import Path

import pytest
from confirm_world import M1, NOW, SENTENCE, World, put_row

from moss import admin, confirm, receipt, scheduler
from moss.channels.cli import CliChannel, sanitize
from moss.parse import Unclear, parse
from moss.scheduler import TZ, text_ok
from moss.visible import HIDDEN, has_base, is_mark, is_visible

SRC = Path(__file__).resolve().parent.parent / "src" / "moss"
DATA = Path(__file__).resolve().parent / "data" / "default_ignorable.txt"

# The ranges of the plan block `hidden` (first, last), written out here on purpose: this file does not read them
# from the code under test.
EXPECTED_RANGES = [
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
]
KEPT_VISIBLE = (0xFE0E, 0xFE0F)  # emoji presentation selectors: a saved emoji text must still pass
# SHA-256 of the oracle data lines, written here on purpose: the data file cannot vouch for itself.
ORACLE_SHA256 = "8ed1d963958ba71bf81c6d6ae782796ed5c4a2abd29465ac52d988b3563feb7e"


def _oracle_ranges() -> list[tuple[int, int]]:
    body = [ln for ln in DATA.read_text(encoding="utf-8").splitlines() if ln and not ln.startswith("#")]
    sha = hashlib.sha256(("\n".join(body) + "\n").encode()).hexdigest()
    assert sha == ORACLE_SHA256, "tests/data/default_ignorable.txt differs from the pinned SHA-256"
    out = []
    for ln in body:
        a, b = ln.split()
        out.append((int(a, 16), int(b, 16)))
    return out


def _oracle_hidden() -> set[int]:
    """Default_Ignorable_Code_Point (data file) minus FE0E/FE0F, plus U+180F (Unicode 14) and the two named extras."""
    hidden: set[int] = set()
    for a, b in _oracle_ranges():
        hidden.update(range(a, b + 1))
    hidden -= set(KEPT_VISIBLE)
    hidden.add(ord(unicodedata.lookup("MONGOLIAN FREE VARIATION SELECTOR FOUR")))
    hidden.add(ord(unicodedata.lookup("BRAILLE PATTERN BLANK")))
    hidden.add(ord(unicodedata.lookup("MUSICAL SYMBOL NULL NOTEHEAD")))
    return hidden


def oracle_visible(c: str) -> bool:
    cat = unicodedata.category(c)
    if cat.startswith("C") or cat in ("Zl", "Zp") or (cat == "Zs" and c != " "):
        return False
    return ord(c) not in ORACLE_HIDDEN


ORACLE_HIDDEN = _oracle_hidden()
CODEPOINTS = [cp for cp in range(0x110000) if not 0xD800 <= cp <= 0xDFFF]


# ---- W1 corpus: every code point against an oracle that does not use HIDDEN


def test_w1_every_codepoint_matches_the_oracle() -> None:
    bad = [f"U+{cp:04X}" for cp in CODEPOINTS if is_visible(chr(cp)) != oracle_visible(chr(cp))]
    assert bad == []


def test_w1_every_codepoint_inside_a_text_matches_text_ok() -> None:
    bad = [f"U+{cp:04X}" for cp in CODEPOINTS if text_ok("a" + chr(cp) + "b") != oracle_visible(chr(cp))]
    assert bad == []


def test_w1_counts() -> None:
    invisible = sum(1 for cp in CODEPOINTS if not oracle_visible(chr(cp)))
    print(f"W1: {len(CODEPOINTS)} cases, {invisible} invisible")
    assert len(CODEPOINTS) == 0x110000 - 0x800
    assert invisible >= 60_000  # lower bound: every C*, Zl, Zp, Zs and the hidden table (measured at the build)


def hidden_vs_oracle(oracle: set[int]) -> tuple[set[int], set[int]]:
    """(points `HIDDEN` has and the oracle lacks, points the oracle has and `HIDDEN` lacks), C* points left out."""
    table = {ord(c) for c in HIDDEN}
    oracle = {cp for cp in oracle if not unicodedata.category(chr(cp)).startswith("C")}
    return table - oracle, oracle - table


def test_w1_the_table_and_the_oracle_agree() -> None:
    assert hidden_vs_oracle(ORACLE_HIDDEN) == (set(), set())


def test_w1_null_control_an_oracle_without_a_range_is_reported() -> None:
    extra, missing = hidden_vs_oracle(ORACLE_HIDDEN - set(range(0xE0100, 0xE01F0)))
    assert {0xE0100, 0xE01EF} <= extra
    assert missing == set()


# ---- W2 table


def test_w2_hidden_is_exactly_the_plan_ranges() -> None:
    want = {cp for a, b in EXPECTED_RANGES for cp in range(a, b + 1)} - set(KEPT_VISIBLE)
    assert {ord(c) for c in HIDDEN} == want
    assert len(HIDDEN) == 267


@pytest.mark.parametrize("cp", [0xFE0E, 0xFE0F, 0x0301, 0x0308])
def test_w2_these_stay_visible(cp: int) -> None:
    assert is_visible(chr(cp)) is True


def test_w2_the_emoji_line_survives() -> None:
    assert text_ok("Herz ❤️ Muster") is True
    assert sanitize("❤️") == "❤️"


# ---- W3 text_ok


def _edges() -> list[int]:
    edges = {0x202E, 0x200B, 0xE0041, 0x2028, 0x00AD}
    for a, b in EXPECTED_RANGES:
        edges.update((a, b))
    edges -= set(KEPT_VISIBLE)
    return sorted(edges)


@pytest.mark.parametrize("cp", _edges(), ids=lambda cp: f"U+{cp:04X}")
def test_w3_an_invisible_char_is_refused_anywhere(cp: int) -> None:
    c = chr(cp)
    assert text_ok("a" + c + "b") is False
    assert text_ok(c + "b") is False
    assert text_ok("a" + c) is False


@pytest.mark.parametrize(
    "text",
    ["ä ö ü ß é", "Привет", "你好", "한", "مرحبا", "\U0001f600", "❤️", "ü", "12 3", "„Muster“"],
)
def test_w3_visible_text_is_kept(text: str) -> None:
    assert text_ok(text) is True


def test_w3_the_old_pins_stay() -> None:
    for bad in ("a‮b", "a​b", "a b", "a b", "a b", "a\x00b"):
        assert text_ok(bad) is False


@pytest.mark.parametrize("text", ["️", "︎", "́", "̈", "️︎", "́̈️", "️́"])
def test_w3_a_text_of_only_marks_is_refused(text: str) -> None:
    assert has_base(text) is False
    assert text_ok(text) is False


def test_w3_a_base_makes_it_pass() -> None:
    assert has_base("á") is True
    assert has_base("\U0001f600") is True
    assert has_base("❤️") is True
    assert text_ok("á") is True
    assert text_ok("\U0001f600") is True


def test_w3_is_mark_equals_the_category_oracle_for_every_codepoint() -> None:
    bad = [f"U+{cp:04X}" for cp in CODEPOINTS if is_mark(chr(cp)) != unicodedata.category(chr(cp)).startswith("M")]
    assert bad == []


# ---- W4 every write path


HIDDEN_SAMPLES = sorted({chr(a) for a, _ in EXPECTED_RANGES} | {chr(b) for _, b in EXPECTED_RANGES} - {chr(0xFE0F)})[
    ::6
]


@pytest.mark.parametrize("c", HIDDEN_SAMPLES, ids=lambda c: f"U+{ord(c):04X}")
def test_w4a_parse_refuses_a_hidden_char_in_the_text(c: str) -> None:
    now = datetime(2027, 1, 15, 10, 0, tzinfo=TZ)
    assert parse(f"{SENTENCE}{c}x", now) == Unclear("text")
    assert not isinstance(parse(SENTENCE, now), Unclear)


def _admin_add_reminder(monkeypatch: pytest.MonkeyPatch, db: Path, text: str) -> int:
    monkeypatch.setattr(
        sys,
        "argv",
        ["moss-admin", "--db", str(db), "add-reminder", "--member", str(M1), "--at", "2027-01-15T10:00+01:00"],
    )
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(text.encode() + b"\n")))
    return admin.main()


@pytest.mark.parametrize("c", HIDDEN_SAMPLES, ids=lambda c: f"U+{ord(c):04X}")
def test_w4b_admin_add_reminder_refuses(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, c: str) -> None:
    w = World(tmp_path)
    try:
        assert _admin_add_reminder(monkeypatch, w.path, "Zahnarzt Muster") == 0  # the same call without the char works
        assert _admin_add_reminder(monkeypatch, w.path, f"Zahnarzt{c}Muster") == 4
        assert w.reader.execute("SELECT count(*) FROM reminder").fetchone() == (1,)
    finally:
        w.close()


@pytest.mark.parametrize("c", HIDDEN_SAMPLES, ids=lambda c: f"U+{ord(c):04X}")
def test_w4c_ja_on_a_pending_row_with_a_hidden_char_fails(tmp_path: Path, c: str) -> None:
    w = World(tmp_path)
    try:
        w.conn.execute(
            "INSERT INTO pending (member_id, text, due_at, created_at) VALUES (?, ?, ?, ?)",
            (M1, f"Zahnarzt{c}Muster", NOW + 3600, NOW),
        )
        assert confirm.answer(w.conn, M1, "ja", NOW + 1).outcome == "failed"
        assert w.reminders() == []
    finally:
        w.close()


@pytest.mark.parametrize("c", HIDDEN_SAMPLES, ids=lambda c: f"U+{ord(c):04X}")
def test_w4d_later_on_a_row_with_a_hidden_char_fails_and_stays_open(tmp_path: Path, c: str) -> None:
    w = World(tmp_path)
    try:
        put_row(w.conn, 1, NOW - 10, text=f"Zahnarzt{c}Muster")
        got = receipt.settle(w.conn, M1, "later", NOW, NOW + 3600)
        assert got.outcome == "failed"
        assert w.reader.execute("SELECT count(*) FROM receipt").fetchone() == (0,)
        assert w.reader.execute("SELECT count(*) FROM reminder").fetchone() == (1,)
    finally:
        w.close()


# ---- W5 sanitize


@pytest.mark.parametrize("cp", _edges()[::5], ids=lambda cp: f"U+{cp:04X}")
def test_w5_sanitize_replaces_an_invisible_char(cp: int) -> None:
    assert sanitize("a" + chr(cp) + "b") == "a�b"


def test_w5_sanitize_keeps_newline_and_visible_text() -> None:
    assert sanitize("a\nb") == "a\nb"
    assert sanitize("a\tb") == "a�b"
    assert sanitize("Grüße ❤️") == "Grüße ❤️"
    assert sanitize("x‮y") == "x�y"


def _calls(path: Path) -> list[ast.Call]:
    return [n for n in ast.walk(ast.parse(path.read_text(encoding="utf-8"))) if isinstance(n, ast.Call)]


def _name_of(call: ast.Call) -> str:
    f = call.func
    if isinstance(f, ast.Name):
        return f.id
    if isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name):
        return f"{f.value.id}.{f.attr}"
    return ""


def test_w5_sanitize_calls_is_visible_and_channels_have_no_second_rule() -> None:
    tree = ast.parse((SRC / "channels" / "cli.py").read_text(encoding="utf-8"))
    fn = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "sanitize")
    names = {_name_of(c) for c in ast.walk(fn) if isinstance(c, ast.Call)}
    assert "is_visible" in names
    for p in (SRC / "channels").glob("*.py"):
        assert "unicodedata.category" not in {_name_of(c) for c in _calls(p)}, p.name


# ---- W6 the output place is reached by the real tick


def test_w6_tick_to_the_cli_channel_replaces_a_hidden_char(tmp_path: Path) -> None:
    w = World(tmp_path)
    conn = w.conn
    conn.execute(
        "INSERT INTO reminder (id, member_id, text, due_at) VALUES (1, ?, ?, ?)", (M1, "ZahnarztㅤMuster", NOW - 10)
    )
    out = io.StringIO()
    chan = CliChannel(stdout=out)
    scheduler.tick(conn, NOW, "cli", "local", chan.send)
    assert "�" in out.getvalue()
    assert "ㅤ" not in out.getvalue()
    assert "Zahnarzt�Muster" in out.getvalue()
    w.close()


# ---- W7 the open decision for U+16FE4


def test_w7_u16fe4_is_one_decision_for_both_places() -> None:
    """Decided: visible. Not Default_Ignorable (Unicode 16/18), category Mn, `has_base` stops a text of only it."""
    c = "\U00016fe4"
    assert is_visible(c) is True
    assert (sanitize("a" + c + "b") == "a" + c + "b") == is_visible(c)
    assert text_ok("a" + c + "b") == is_visible(c)


# ---- W8 where the category rule is called


def _category_call_files(root: Path = SRC) -> set[str]:
    found: set[str] = set()
    for p in sorted(root.rglob("*.py")):
        tree = ast.parse(p.read_text(encoding="utf-8"))
        aliases = {
            a.asname or a.name
            for n in ast.walk(tree)
            if isinstance(n, ast.ImportFrom) and n.module == "unicodedata"
            for a in n.names
            if a.name == "category"
        }
        for call in (n for n in ast.walk(tree) if isinstance(n, ast.Call)):
            if _name_of(call) == "unicodedata.category" or (
                isinstance(call.func, ast.Name) and call.func.id in aliases
            ):
                found.add(p.relative_to(root).as_posix())
    return found


def test_w8_the_category_rule_stands_in_three_places() -> None:
    assert _category_call_files() == {"visible.py", "admin.py", "leakcheck.py"}


def test_w8_positive_control_the_scan_sees_all_three_real_places() -> None:
    assert {"visible.py", "admin.py", "leakcheck.py"} <= _category_call_files()


@pytest.mark.parametrize(
    "plant",
    [
        "import unicodedata\nunicodedata.category('a')\n",
        "from unicodedata import category\ncategory('a')\n",
        "from unicodedata import category as cat\ncat('a')\n",
    ],
)
def test_w8_null_control_a_new_place_is_found(tmp_path: Path, plant: str) -> None:
    (tmp_path / "scheduler.py").write_text(plant, encoding="utf-8")
    assert _category_call_files(tmp_path) == {"scheduler.py"}


# ---- fix round r3: pin for the gap the mutation sweep found ------------------------------------------------------


@pytest.mark.parametrize("hidden", ["​", "⠀"])
def test_fixr3_g9_a_base_must_be_a_visible_character(hidden: str) -> None:
    assert is_mark(hidden) is False
    assert is_visible(hidden) is False
    assert has_base(hidden) is False
    assert has_base("a" + hidden) is True
