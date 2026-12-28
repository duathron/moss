"""Part W6-0: where the new parts are asked, and their place in the briefings. Rows 0-13 to 0-15, 0-20 and 0-23.

2027: 2 February is a Tuesday, 7 February a Sunday.
"""

import logging
import sqlite3
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from confirm_world import M1, M2, World
from memory_world import active, add, dump, plan, step, stock
from test_agenda import at, d
from test_calendar import Family, on
from test_chat_family import Talk
from test_notify import DAY, WEEK, Live

from moss import (
    briefing,
    chat_ask,
    chat_away,
    chat_care,
    chat_dates,
    chat_facts,
    chat_head,
    chat_load,
    chat_match,
    chat_moved,
    chat_next,
    chat_open,
    chat_rules,
    chat_wait,
    confirm,
    far_view,
    keep,
    lookahead,
    memory,
    more,
)
from moss.briefing import Line, Part
from moss.channel import NotSent
from moss.memory import Fact, Gathered, Give, Journey

FIRST = (chat_head, chat_load, chat_away, chat_care, chat_rules, chat_open, chat_wait, chat_moved, chat_next)
FIRST += (chat_dates, chat_match)
WEEKLY = (chat_open, chat_care, chat_moved, chat_next, far_view, chat_head, chat_rules)
FAILED = "Einen Teil konnte ich nicht lesen."


@pytest.fixture
def live(tmp_path: Path) -> Iterator[Live]:
    w = World(tmp_path)
    yield Live(w)
    w.close()


@pytest.fixture
def t(tmp_path: Path) -> Iterator[Talk]:
    talk = Talk(tmp_path)
    yield talk
    talk.w.close()


def part(name: str, *numbers: int, noted: list[Any] | None = None, **options: Any) -> Any:
    """A stand-in for `weekly` or `daily`: a heading and a line for each number."""
    lines = tuple(Line(f"{n} {name}", n) for n in numbers)
    found = Part(f"{name}:", lines, sent=[].append if noted is None else noted.append, **options)
    return lambda *args: found


def fails(*args: Any) -> Any:
    raise ValueError("Quastenflosser")


# ---- 0-13: every place is asked ----------------------------------------------------------------------------------


@pytest.mark.parametrize("module", [*FIRST, chat_ask])
def test_13_every_file_gets_the_message_and_the_first_answer_counts(
    t: Talk, monkeypatch: pytest.MonkeyPatch, module: Any
) -> None:
    asked: list[Any] = []
    for one in (*FIRST, chat_ask):
        reply = "Übernommen." if one is module else None
        monkeypatch.setattr(one, "claim", lambda *args, one=one, reply=reply: asked.append((one, args)) or reply)
    assert t.say("Quastenflosser basteln") == "Übernommen."  # no script: Claude is not asked
    order = [*FIRST, chat_ask]
    assert [one for one, _ in asked] == order[: order.index(module) + 1]
    assert all(args[1:3] == (M1, "Quastenflosser basteln") for _, args in asked)


def test_13_a_claim_that_fails_leaves_no_question(t: Talk, monkeypatch: pytest.MonkeyPatch) -> None:
    def claim(conn: sqlite3.Connection, member_id: int, text: str, now: int, *rest: Any) -> str:
        confirm.gather(conn, member_id, Gathered("thoughts", ("Turnbeutel",)), now)
        raise ValueError

    monkeypatch.setattr(chat_head, "claim", claim)
    with pytest.raises(ValueError):
        t.say("Kopf leeren")
    assert not confirm.gathers(t.conn, M1)


@pytest.mark.parametrize("answer", ["Festgehalten.", None])
def test_13_the_yes_is_answered_by_its_file_and_an_error_hides_nothing(
    t: Talk, monkeypatch: pytest.MonkeyPatch, answer: str | None
) -> None:
    monkeypatch.setattr(chat_head, "answered", fails if answer is None else lambda *args: answer)
    confirm.gather(t.conn, M1, Gathered("thoughts", ("Turnbeutel",)), t.now + 1_800_000_000)
    assert t.say("ja") == (answer or "Gut, das habe ich übernommen.")
    assert len(keep.thoughts(t.conn, M1)) == 1


def test_13_the_blocks_stand_in_their_place(live: Live, monkeypatch: pytest.MonkeyPatch) -> None:
    active(live.w.conn, stock(amount=1, counted_on=d("02-01")))
    live.go("02-07 18:00")
    [without] = [text for member, _, text in live.sent if member == M1]
    live.sent.clear()
    live.w.conn.execute("DELETE FROM notice")
    live.w.conn.execute("DELETE FROM app_meta WHERE key GLOB 'week*'")
    monkeypatch.setattr(more, "MOST_LINES", 20)
    for n, module in enumerate(WEEKLY):
        monkeypatch.setattr(module, "weekly", part(module.__name__[5:], n))
    extra = more.weekly(live.w.conn, M1, d("02-07"), int(at("02-07 18:00").timestamp()))
    first = ["chat_care", "chat_moved", "chat_next"]
    assert [text.partition(":")[0] for text in extra.blocks] == [*first, "chat_open", "chat_head", "far_view"]
    monkeypatch.setattr(far_view, "weekly", lambda *args: None)
    extra = more.weekly(live.w.conn, M1, d("02-07"), int(at("02-07 18:00").timestamp()))
    assert [text.partition(":")[0] for text in extra.blocks] == [*first, "chat_open", "chat_head", "chat_rules"]
    assert "Vorrat:" in without and "chat_" not in without


# ---- the 10 lines ------------------------------------------------------------------------------------------------


def test_never_more_than_ten_new_lines_and_only_what_is_shown_is_noted(
    live: Live, monkeypatch: pytest.MonkeyPatch
) -> None:
    opened: list[Any] = []
    head: list[Any] = []
    monkeypatch.setattr(chat_open, "weekly", part("Offen", *range(2), noted=opened, closing="Ende"))
    monkeypatch.setattr(chat_care, "weekly", fails)
    monkeypatch.setattr(chat_head, "weekly", part("Gedanken", *range(20, 40), noted=head))
    monkeypatch.setattr(chat_rules, "weekly", part("Regel", 50))
    extra = more.weekly(live.w.conn, M1, d("02-07"), 0)
    lines = "\n".join(extra.blocks).splitlines()
    assert len(lines) == more.MOST_LINES == 10 and lines[-1] == FAILED
    assert (opened, head) == ([], [])
    extra.sent()
    assert (opened, head) == ([(0, 1)], [(20, 21, 22, 23)])


def test_a_line_is_one_line_and_never_too_long(live: Live, monkeypatch: pytest.MonkeyPatch) -> None:
    long = Part(None, (Line(f"57 „{'x' * 300}“\nnoch eine"),))
    monkeypatch.setattr(chat_head, "weekly", lambda *args: long)
    [text] = more.weekly(live.w.conn, M1, d("02-07"), 0).blocks
    assert "\n" not in text and len(text) <= more.MOST_CHARS == 199 and text.endswith("x…“")


# ---- 0-14 and 0-15: errors and sending ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("module", "name", "when", "start"),
    [(chat_head, "weekly", "02-07 18:00", WEEK), (chat_away, "daily", "02-02 06:45", (DAY,))],
)
def test_14_an_error_costs_only_its_block(
    live: Live,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    module: Any,
    name: str,
    when: str,
    start: Any,
) -> None:
    active(
        live.w.conn,
        plan(steps=(step("Leim kaufen", due_on=d("02-02"), owner="both"), step("Laterne", due_on=d("02-08")))),
    )
    if name == "weekly":
        monkeypatch.setattr(chat_open, "weekly", part("Offen", 1))
    monkeypatch.setattr(module, name, fails)
    with caplog.at_level(logging.INFO):
        live.go(when)
    [text] = [text for member, _, text in live.sent if member == M1 and text.startswith(start)]
    assert FAILED in text and "Leim kaufen" in text and ("Offen:" in text) is (name == "weekly")
    assert "ValueError" in caplog.text and "Quastenflosser" not in caplog.text


def test_14_a_failed_part_of_the_morning_is_said_even_alone(live: Live, monkeypatch: pytest.MonkeyPatch) -> None:
    live.go("02-02 06:45")
    assert live.sent == []  # null control: nothing to say
    monkeypatch.setattr(chat_wait, "daily", fails)
    live.go("02-03 06:45")
    assert [(who, text) for who, _, text in live.sent] == [(who, f"Guten Morgen. {FAILED}") for who in (M1, M2)]


def test_15_nothing_is_noted_unless_it_was_sent(live: Live, monkeypatch: pytest.MonkeyPatch) -> None:
    noted: list[Any] = []
    monkeypatch.setattr(chat_away, "daily", part("Unterwegs", 90, noted=noted, sends=True))

    def broken(member: int, text: str) -> None:
        raise NotSent

    live.before = broken
    live.go("02-02 06:45")
    assert noted == [] and live.sent == []
    live.before = lambda member, text: None
    live.go("02-02 07:15")
    assert noted == [(90,), (90,)]  # for each parent
    assert live.to(M1, DAY) == ["02-02 07:15"]


def test_15_only_a_block_that_says_so_sends_a_morning_of_its_own(live: Live, monkeypatch: pytest.MonkeyPatch) -> None:
    noted: list[Any] = []
    monkeypatch.setattr(chat_away, "daily", part("Unterwegs", 90, noted=noted))
    live.go("02-02 06:45")
    assert live.sent == [] and noted == []


def test_15_an_error_while_noting_costs_only_its_own_note(live: Live, monkeypatch: pytest.MonkeyPatch) -> None:
    def writes_and_fails(shown: Any) -> None:
        memory.set_marker(live.w.conn, "far", "2027-01-01")
        raise ValueError

    noted: list[Any] = []
    monkeypatch.setattr(chat_open, "weekly", lambda *args: Part("Offen:", (Line("1", 1),), sent=writes_and_fails))
    monkeypatch.setattr(chat_head, "weekly", part("Gedanken", 2, noted=noted))
    live.go("02-07 18:00", "02-07 18:15")
    assert noted == [(2,), (2,)] and live.mark("far") is None and len(live.to(M1, *WEEK)) == 1


# ---- 0-20: the calendar ------------------------------------------------------------------------------------------


def test_20_the_store_reads_further_than_claude(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    family = Family(tmp_path, monkeypatch, capsys)
    family.have(familie=(None, [on("Zoo", "2027-03-10"), on("Hochzeit", "2027-12-18")]))
    assert family.titles() == ["Zoo", "Hochzeit"]
    seen = lookahead._calendar(family.conn, d("02-21"))
    assert [one.title for one in seen] == ["Zoo"]
    state = briefing.calendar_state(family.conn, M1)
    assert state is not None and state.last == state.read_on + timedelta(days=548)
    family.w.close()


# ---- 0-23 and the offered step -----------------------------------------------------------------------------------


def test_23_a_typed_rule_is_asked_about_and_an_offered_one_is_not(live: Live) -> None:
    now = int(at("02-04 12:00").timestamp())
    conn = live.w.conn
    chat_facts.tell_rule(conn, M1, "Sonntags kochen wir zusammen", now)
    plans = [active(conn, plan(f"Fest {n}", steps=(step(f"Buch {n}", due_on=d("02-20")),))) for n in range(3)]
    ids = [one.id or 0 for number in plans for one in memory.entry(conn, M1, number).content.steps]  # type: ignore[union-attr]
    offered = keep.offer_rule(conn, ids, "Wir schenken ein Buch", now)
    plain = add(conn, Fact("circumstance", "Wir fahren Rad"), by=M2, now=now)
    live.go("02-07 18:00")
    text = "\n".join(text for member, _, text in live.sent if member == M1)
    assert "Sonntags kochen wir zusammen" in text and "Wir fahren Rad" in text
    assert "Wir schenken ein Buch" not in text and offered != plain


def test_an_offered_step_names_both_until_the_journey_is_over(live: Live) -> None:
    conn = live.w.conn
    own = step("Leim kaufen", due_on=d("02-02"), owner="member", member_id=M1)
    number = active(conn, plan(steps=(own, step("Laterne", due_on=d("02-10")))))
    [first, _] = memory.entry(conn, M1, number).content.steps  # type: ignore[union-attr]
    gives = (Give(first.id or 0, first.due_on, False, d("02-11"), M2),)
    now = int(at("02-01 12:00").timestamp())
    confirm.gather(conn, M1, Gathered("away", Journey(d("02-02"), d("02-03"), (), gives)), now)
    assert confirm.answer(conn, M1, "ja", now).outcome == "carried_out"
    live.go("02-02 06:45")
    texts = {member: text for member, _, text in live.sent}
    assert "du, dem anderen Elternteil angeboten" in texts[M1]
    assert "der andere Elternteil, dir angeboten" in texts[M2]
    live.sent.clear()
    live.go("02-04 06:45")
    assert all("angeboten" not in text for _, _, text in live.sent) and live.sent


def test_an_old_question_loses_its_content_in_the_next_round(live: Live) -> None:
    then = at("02-02 12:00")
    confirm.gather(live.w.conn, M1, Gathered("thoughts", ("Turnbeutel",)), int(then.timestamp()))
    for minutes, held in ((10, True), (11, False)):
        live.go(f"02-02 {then + timedelta(minutes=minutes):%H:%M}")
        assert any("Turnbeutel" in line for line in dump(live.w.conn)) is held
