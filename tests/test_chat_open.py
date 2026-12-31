"""Part W6-6: the open questions of running plans, rows 6-7 to 6-12 of the plan, in the briefing and in the chat.

2027: 15 January is a Friday, 7 and 14 February are Sundays.
"""

from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from confirm_world import M1, M2, NOW, lines_of
from memory_world import active, add, parents, plan, seen, step
from test_agenda import at, d
from test_chat_family import Talk
from test_chat_plans_think import Chat
from test_notify import WEEK, Live
from thinking_store import answer, put_in_place

from moss import chat_care, chat_head, chat_open, chat_rules, far_view, keep, memory, more, thinking
from moss.briefing import Line, Part

ASKS = ("Wo?", "Wie viele kommen?")
HEADING = "Offene Fragen:"


@pytest.fixture
def t(tmp_path: Path) -> Iterator[Talk]:
    talk = Talk(tmp_path)
    yield talk
    talk.w.close()


def week(t: Talk, member: int = M1, day: str = "02-07") -> str:
    """The weekly briefing that this parent gets on this Sunday."""
    for one in (M1, M2):
        memory.set_marker(t.conn, f"weekly-{one}", (d(day) - timedelta(days=7)).isoformat())
    live = Live(t.w)
    live.go(f"{day} 18:00")
    t.conn = t.w.conn
    return next(text for who, _, text in live.sent if who == member and text.startswith(WEEK))


def party(t: Talk, title: str = "Geburtstag Mika", day: str = "03-20", *asks: str, **options: Any) -> int:
    content = plan(title, target_on=d(day), steps=(step(due_on=d("03-01")),), questions=asks or ASKS)
    return active(t.conn, content, **options)


# ---- 6-7, 6-8: which plans ---------------------------------------------------------------------------------------


def test_7_the_next_three_with_their_numbers(t: Talk) -> None:
    late, third, first, second = (
        party(t, "Umzug", "06-01"),
        party(t, "Ostern", "03-28", "Wo?"),
        party(t),
        party(t, "Zoo", "03-21"),
    )
    line = f"Ich habe noch 7 Fragen zu 4 Plänen: zeig {first}, zeig {second}, zeig {third}. Alle Pläne zeigt: zeig"
    assert f"\n• {line}\n" in week(t)
    assert f"zeig {late}," not in week(t, day="02-14") and line in week(t, day="02-21")  # every week


def test_7_what_has_nothing_to_ask_is_not_there(t: Talk) -> None:
    active(t.conn, plan(target_on=d("03-20")))
    party(t, "Fasching", "02-06")
    party(t, "Impfung", "03-20", health=True)
    seen(t.conn, add(t.conn, plan("Vorschlag", target_on=d("03-20"), questions=ASKS)))
    assert HEADING not in week(t)
    party(t, "Heute", "02-14")
    assert "Zu Heute habe ich noch " in week(t, day="02-14")


def test_8_a_private_plan_shows_only_to_its_owner(t: Talk) -> None:
    party(t, private=True)
    assert "Zu Geburtstag Mika habe" in week(t)
    assert HEADING not in week(t, M2, "02-14")
    shared = party(t, "Zoo", "03-21")
    assert f"\n• Zu Zoo habe ich noch 2 Fragen: zeig {shared}\n" in week(t, M2, "02-21")


def test_7_finished_plans_are_read_only_for_a_question_about_a_day(t: Talk, monkeypatch: pytest.MonkeyPatch) -> None:
    party(t)
    party(t, "Zoo", "03-21")
    read: list[Any] = []
    entries = memory.entries
    monkeypatch.setattr(memory, "entries", lambda *args: read.append(args[3]) or entries(*args))
    now = int(at("02-07 18:00").timestamp())
    assert chat_open.weekly(t.conn, M1, d("02-07"), now) is not None and read == ["active"]
    party(t, "Ostern", "03-28", f"{thinking.NOT_PLANNED}{thinking.day_text(d('03-02'))}. Was ist an diesem Tag zu tun?")
    chat_open.weekly(t.conn, M1, d("02-07"), now)
    assert read.count("done") == 1


# ---- 6-9, 6-11: answers ------------------------------------------------------------------------------------------


def test_9_the_number_falls_with_every_answer_until_the_line_is_gone(t: Talk) -> None:
    number = party(t)
    memory.settle_questions(t.conn, M1, [number], ["Wo?"])
    assert "habe ich noch 1 Frage" in week(t)
    memory.settle_questions(t.conn, M1, [number], ["Wie viele kommen?"])
    assert HEADING not in week(t, day="02-14")
    assert "Noch offen" not in t.say(f"zeig {number}")


def test_11_a_running_plan_shows_what_it_still_asks_with_the_letters_of_an_answer(t: Talk) -> None:
    number = party(t)
    shown = t.say(f"zeig {number}")
    assert "\n\nNoch offen\na) „Wo?“\nb) „Wie viele kommen?“\n\n" in shown
    assert shown.endswith(f" Antworten: antwort {number}: a) …")
    memory.settle_questions(t.conn, M1, [number], ["Wo?"])
    shown = t.say(f"zeig {number}")
    assert "\n\nNoch offen\nb) „Wie viele kommen?“\n\n" in shown and "a) " not in shown
    assert shown.endswith(f" Antworten: antwort {number}: b) …")


def test_11_an_answer_with_the_letter_from_zeig_settles_that_question(t: Talk, monkeypatch: pytest.MonkeyPatch) -> None:
    parents(t.conn)
    claude, number = put_in_place(monkeypatch), party(t)
    claude.answers = [lambda sent: answer(schritte=[], fragen=[], geklaert=[sent.texts.index(ASKS[1]) + 1])]
    say = Chat(t.conn)
    assert "\nb) „Wie viele kommen?“\n" in say(f"zeig {number}")
    assert say(f"antwort {number}: b) 8 Kinder").startswith("Notiert für")
    say("fertig")
    assert "8 Kinder" in claude.text and "\n\nNoch offen\na) „Wo?“\n\n" in say(f"zeig {number}")
    assert "habe ich noch 1 Frage" in week(t)


def test_9_the_question_about_a_day_goes_when_a_step_has_it(t: Talk) -> None:
    asks = f"{thinking.NOT_PLANNED}{thinking.day_text(d('03-01'))}. Was ist an diesem Tag zu tun?"
    party(t, "Zoo", "03-20", asks)  # its step is on that day
    assert HEADING not in week(t)
    party(t, "Ostern", "03-28", asks.replace("01.03.", "02.03.").replace("Montag", "Dienstag"))
    assert "Zu Ostern habe ich noch 1 Frage" in week(t, day="02-14")


@pytest.mark.parametrize("changes", [{"target_on": d("01-14")}, {"questions": ()}], ids=["over", "no question"])
def test_11_nothing_is_asked_where_no_answer_is_taken(t: Talk, changes: Any) -> None:
    number = active(t.conn, plan(**({"questions": ASKS, "target_on": d("03-20")} | changes)))
    assert "Noch offen" not in t.say(f"zeig {number}")


# ---- 6-10: no more questions -------------------------------------------------------------------------------------


def test_10_off_is_for_this_parent_and_this_plan_until_it_is_on_again(t: Talk) -> None:
    number, other = party(t), party(t, "Zoo", "03-21")
    title = "„Geburtstag Mika“"
    assert t.say(f"Keine Fragen zu {number}") == (
        f"Gut, nach {title} frage ich dich nicht mehr. Doch wieder: Fragen zu {number}"
    )
    assert f"zeig {number}" not in week(t) and f"zeig {number}" in week(t, M2, "02-14")
    assert f"zeig {other}" in week(t, day="02-21")
    assert "\nNoch offen\n" in t.say(f"zeig {number}")
    assert t.say(f"Bitte keine Fragen zu {number}") == t.say(f"Keine Fragen zu {number}, bitte!")
    assert t.say(f"fragen zu {number}?") == f"Gut, die Fragen zu {title} nenne ich dir wieder am Sonntag."
    assert f"zeig {number}" in week(t, day="02-28")


def test_10_off_stays_when_the_plan_gets_a_new_number(t: Talk) -> None:
    number = party(t)
    t.say(f"Keine Fragen mehr zu {number}")
    longer = add(t.conn, plan("Geburtstag Mika, Teil 2", target_on=d("03-20"), questions=ASKS))
    memory.set_marker(t.conn, f"extends-{longer}", str(number))
    t.conn.execute("UPDATE entry SET status = 'active', decided_by = ?, decided_at = ? WHERE id = ?", (M1, NOW, longer))
    assert HEADING not in week(t) and f"zeig {longer}" in week(t, M2, "02-14")
    t.say(f"Keine Fragen zu {longer}")
    assert t.say(f"Fragen zu {longer}") == (
        f"Gut, die Fragen zu „Geburtstag Mika, Teil 2“ ({longer}) und „Geburtstag Mika“ ({number}) "
        "nenne ich dir wieder am Sonntag."
    )
    assert "Teil 2“ nenne ich" in t.say(f"Fragen zu {longer}")  # the other one was on already
    assert f"zeig {longer}" in week(t, day="02-21")


def test_10_a_private_number_is_like_none(t: Talk) -> None:
    number = party(t, private=True)
    for text in ("Keine Fragen zu {}", "Fragen zu {}"):
        hidden = t.say(text.format(number), member=M2)
        assert hidden == t.say(text.format(99), member=M2).replace("99", str(number))
    assert memory.marks(t.conn, M2, "quiet") == {}


# ---- 6-12: the whole briefing ------------------------------------------------------------------------------------


def block(heading: str | None, count: int, first: int, closing: str | None = None) -> Any:
    return lambda *args: Part(heading, tuple(Line(f"„Punkt“ ({n})", n) for n in range(first, first + count)), closing)


def test_12_a_full_week_has_at_most_ten_new_lines(t: Talk, monkeypatch: pytest.MonkeyPatch) -> None:
    for title, day in (("Zoo", "03-20"), ("Ostern", "03-28"), ("Umzug", "06-01"), ("Taufe", "06-02")):
        party(t, title, day)
    monkeypatch.setattr(chat_care, "weekly", block(None, 1, 500))
    monkeypatch.setattr(chat_head, "weekly", block(None, 1, 600))
    monkeypatch.setattr(chat_rules, "weekly", block(None, 1, 700))
    keep.offer_points(t.conn, [(f"Was macht ihr in Woche {n}?", d("2027-03-01")) for n in range(5)], NOW)
    extra = more.weekly(t.conn, M1, d("02-07"), int(at("02-07 18:00").timestamp()))
    assert len(lines_of(extra.blocks)) == 10
    text = week(t)
    assert text.count("„Was macht ihr") == 5 and far_view.HEADING in text
    assert (
        "„Punkt“ (500)" in text and "„Punkt“ (600)" in text and "„Punkt“ (700)" not in text
    )  # the rule waits for a week
    assert "„Punkt“ (700)" in week(t, day="02-14")


def test_12_without_a_new_block_the_week_is_as_before(t: Talk) -> None:
    active(t.conn, plan(target_on=d("02-20"), steps=(step(due_on=d("02-09")),)))
    text = week(t)
    assert not any(word in text for word in (HEADING, "Der weite Blick", "Aufheben", "Nicht mehr fragen"))
