"""Part W12-3: a longer message with headings, parts and one hint, and its styles on the way to Signal.

The way is the real one: `notify` and `chat` over the counterpart of `signal_world`.
"""

import contextlib
import io
from datetime import date
from typing import Any

import pytest
from signal_world import MIKA, text
from test_signal_chat import Chat, M
from test_signal_chat import chat as chat  # a fixture

from moss import chat as talk
from moss import keep, notify
from moss.channel import Outbound, Sender
from moss.channels.cli import CLI_LOCAL, CliChannel
from moss.channels.signal import BridgeError
from moss.structure import Part, Text, below, joined, laid_out, message

WEEK = message(
    "Eure Woche 🎈, 18. bis 24. Januar",
    [
        "Den Kalender konnte ich nicht lesen.",
        Part("Mittwoch, 20.01.", ["09:30 „**Zahnarzt** 0:9:BOLD“", "Gästeliste schreiben (12)"]),
        Part("Samstag, 23.01.", []),
        Part("", ["ohne Überschrift"]),
    ],
    "Zum Beispiel: erledigt 12",
)
SEEN = """Eure Woche 🎈, 18. bis 24. Januar

Den Kalender konnte ich nicht lesen.

Mittwoch, 20.01.
• 09:30 „**Zahnarzt** 0:9:BOLD“
• Gästeliste schreiben (12)

• ohne Überschrift

Zum Beispiel: erledigt 12"""
STYLED = [
    ("Eure Woche 🎈, 18. bis 24. Januar", "BOLD"),
    ("Mittwoch, 20.01.", "BOLD"),
    ("Zum Beispiel: erledigt 12", "ITALIC"),
]


def on_the_phone(said: str, styles: list[str]) -> list[tuple[str, str]]:
    """What a phone shows in a style. It counts in UTF-16 code units, as Signal does."""
    raw, found = said.encode("utf-16-le"), []
    for start, length, style in (one.split(":") for one in styles):
        begin = 2 * int(start)
        found.append((raw[begin : begin + 2 * int(length)].decode("utf-16-le"), style))
    return found


def pieces(said: str) -> list[tuple[str, str]]:
    return [(said[one.start : one.end], one.style) for one in said.spans] if isinstance(said, Text) else []


def deliver(chat: Chat, monkeypatch: pytest.MonkeyPatch, said: str) -> None:
    """The morning of Mika has this text, and nothing else of the round is sent."""

    def daily(round_: notify.Round, member: int, at: Any) -> None:
        if member == M and round_._is_daily_due(member, at):
            round_.deliver(member, "daily", 0, said, at, lambda sent: round_._mark(f"daily-{member}", at.date()))

    monkeypatch.setattr(notify.Round, "_daily", daily)


def test_a_message_reads_well_without_styles_and_has_them_only_where_moss_put_them() -> None:
    assert WEEK == SEEN
    assert pieces(WEEK) == STYLED  # nothing of the foreign text, whatever signs it has
    out = io.StringIO()
    CliChannel(stdout=out).send(Outbound(CLI_LOCAL, WEEK))
    assert out.getvalue() == SEEN + "\n"
    assert message("", ["Gut, ist notiert."]) == "Gut, ist notiert."


def test_a_short_answer_stays_plain_lines_and_a_long_one_gets_parts() -> None:
    lines = ["Turnen: Sa 16.01.", "Fotos: Mo 18.01.", "Zahnarzt: Mi 20.01."]
    assert laid_out([Part("", lines), []], "Mehr: Termine") == "\n".join([*lines, "Mehr: Termine"])
    more = laid_out([["Am Sonntag steht nichts."], Part("", lines)], "Mehr: Termine")
    listed = "\n".join(f"• {line}" for line in lines)
    assert more == f"Am Sonntag steht nichts.\n\n{listed}\n\nMehr: Termine"
    assert laid_out([Part("Kita zu", lines[:1])]) == f"Kita zu\n• {lines[0]}"


def test_styles_move_with_the_text_or_are_gone() -> None:
    for longer in ("Zu 🎈:\n" + WEEK, WEEK + "\nund", joined("\n", ["davor", WEEK, "danach"])):
        assert pieces(longer) == STYLED
    twice = WEEK + WEEK
    assert pieces(twice) == STYLED * 2
    changed = (WEEK[3:], WEEK.replace("Eure", "Unsere"), f"Oh {WEEK}", "\n".join(["davor", WEEK]), WEEK.strip())
    assert [type(one) for one in changed] == [str] * len(changed)


def test_answers_put_together_keep_their_styles_and_one_hint_stands_last() -> None:
    hint = [("Zum Beispiel: ja 1", "ITALIC")]
    plan = message("Schritte", [Part("", ["Ort buchen (1)"])], hint[0][0])
    said = below("Gut, ist notiert.", plan, None, "Das lest ihr beide.")
    assert said == "Gut, ist notiert.\n\nSchritte\n\n• Ort buchen (1)\n\nDas lest ihr beide.\n\nZum Beispiel: ja 1"
    assert pieces(said) == [("Schritte", "BOLD"), *hint]
    assert pieces(below(plan, "Passt das so?"))[-1:] == hint and below(plan, "Passt das so?").endswith("so?")
    assert below("Gut.", "Das lest ihr beide.") == "Gut.\nDas lest ihr beide."  # short answers stay as they are


def test_the_styles_reach_signal_also_behind_a_line_about_a_late_message(
    chat: Chat, monkeypatch: pytest.MonkeyPatch
) -> None:
    deliver(chat, monkeypatch, WEEK)
    chat.go("01-15 09:00")
    monkeypatch.setattr(talk, "respond", lambda conn, member, msg, now, **more: [Outbound(msg.sender, WEEK)])
    [late] = chat.get("01-15 10:00", text("Woche"), "01-15 09:30")
    assert late == f"Zu deiner Nachricht von 09:30:\n{SEEN}"
    assert chat.to(MIKA) == [SEEN, late]
    for (_, said), styles in zip(chat.bridge.sent, chat.bridge.styles, strict=True):
        assert on_the_phone(said, styles) == STYLED


def test_a_style_that_signal_refuses_costs_no_message_and_sends_none_twice(
    chat: Chat, monkeypatch: pytest.MonkeyPatch
) -> None:
    deliver(chat, monkeypatch, WEEK)
    chat.bridge.no_styles = {"code": -1, "message": "Invalid style: BOLD", "data": None}
    chat.go("01-15 09:00")
    assert (chat.to(MIKA), chat.bridge.styles) == ([SEEN], [[]])  # at once: an answer has no second try
    chat.go("01-15 09:01", "01-15 09:02", "01-15 09:12")
    assert chat.to(MIKA) == [SEEN]


def test_after_an_unknown_error_only_the_next_try_goes_without_styles(
    chat: Chat, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It may have arrived, so moss does not send it again at once; and the reason may have been the styles."""
    deliver(chat, monkeypatch, WEEK)
    chat.bridge.no_styles = {"code": -1, "message": "geheim", "data": None}
    chat.go("01-15 09:00", "01-15 09:01")
    assert chat.to(MIKA) == []
    chat.go("01-15 09:02", "01-15 09:03")
    assert (chat.to(MIKA), chat.bridge.styles) == ([SEEN], [[]])


def test_the_text_is_remembered_if_no_answer_came_and_the_bold_stays_if_it_surely_did_not_go(chat: Chat) -> None:
    def send(said: str) -> None:
        with contextlib.suppress(BridgeError):
            chat.channel.send(Outbound(Sender("signal", MIKA), said))

    chat.bridge.unreachable = MIKA  # no network, says the bridge: it was not the styles
    send(WEEK)
    chat.bridge.unreachable, chat.bridge.unclear = None, MIKA
    send(WEEK)  # the bridge hangs up without a word
    send(WEEK)
    assert [bool(styles) for styles in chat.bridge.styles] == [True, False]
    for number in range(300):
        send(message(f"Woche {number}", [Part("", ["Zoo"])]))
    assert len(chat.channel._plain) <= 100


def test_a_stored_text_comes_back_without_styles(chat: Chat) -> None:
    keep.set_later(chat.conn, M, date(2027, 1, 10), WEEK)
    stored = keep.later(chat.conn, M, date(2027, 1, 10))
    assert (stored, type(stored)) == (SEEN, str)
