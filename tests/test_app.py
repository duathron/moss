import pytest

from moss.app import handle
from moss.channel import Inbound, Outbound, Sender
from moss.channels.cli import CLI_LOCAL
from moss.cli_text import HELP_TEXT, UNKNOWN_TEXT


@pytest.mark.parametrize("text", ["Hilfe", "hilfe", "HILFE", "  Hilfe  ", "\tHilfe\n", "Ｈｉｌｆｅ", "hiLFe"])
def test_h1_help(text: str) -> None:
    assert handle(Inbound(CLI_LOCAL, text)) == [Outbound(CLI_LOCAL, HELP_TEXT)]


@pytest.mark.parametrize("text", ["Hallo", "Hilfe!", "hilfe bitte", "Ηilfe", "Hil\x00fe", "", "Hilf"])
def test_h2_unknown(text: str) -> None:
    assert handle(Inbound(CLI_LOCAL, text)) == [Outbound(CLI_LOCAL, UNKNOWN_TEXT)]


def test_reply_goes_to_sender() -> None:
    other = Sender("signal", "+490000000000")
    assert handle(Inbound(other, "Hilfe")) == [Outbound(other, HELP_TEXT)]
    assert handle(Inbound(other, "x")) == [Outbound(other, UNKNOWN_TEXT)]


def test_help_text_exact() -> None:
    assert HELP_TEXT == (
        "moss ist dein Familienassistent. Schreibe Hilfe, um diesen Text zu sehen.\n"
        "Hinweis: Mit KI-Unterstützung. moss speichert nichts ohne deine Bestätigung."
    )


def test_unknown_text_exact() -> None:
    assert UNKNOWN_TEXT == "Das habe ich nicht verstanden. Schreibe Hilfe für eine Übersicht."


def test_texts_have_no_tabs_and_ki_notice() -> None:
    assert "\t" not in HELP_TEXT
    assert "\t" not in UNKNOWN_TEXT
    assert "KI-Unterstützung" in HELP_TEXT
