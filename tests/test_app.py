import pytest

from moss import cli_text
from moss.app import handle
from moss.channel import Inbound, Outbound, Sender
from moss.channels.cli import CLI_LOCAL
from moss.cli_text import HELP_TEXT, UNKNOWN_TEXT


@pytest.mark.parametrize(
    "text",
    [
        "Hilfe",
        "Ｈｉｌｆｅ",
    ],
)
def test_h1_help(text: str) -> None:
    assert handle(Inbound(CLI_LOCAL, text)) == [Outbound(CLI_LOCAL, HELP_TEXT)]


@pytest.mark.parametrize(
    "text",
    [
        "Hallo",
        "Ηilfe",
    ],
)
def test_h2_unknown(text: str) -> None:
    assert handle(Inbound(CLI_LOCAL, text)) == [Outbound(CLI_LOCAL, UNKNOWN_TEXT)]


def test_reply_goes_to_sender() -> None:
    other = Sender("signal", "+490000000000")
    assert handle(Inbound(other, "Hilfe")) == [Outbound(other, HELP_TEXT)]
    assert handle(Inbound(other, "x")) == [Outbound(other, UNKNOWN_TEXT)]


def test_help_text_exact() -> None:
    assert HELP_TEXT == (
        "moss, euer Familienassistent\n\n"
        "Ein Computerprogramm, kein Mensch. Neues gilt erst nach deinem Ja.\n\n"
        "Planen\n"
        "• Vorausdenken: plane Sommerfest am 5. Juli\n"
        "• Ansehen: zeig\n\n"
        "Erinnern und merken\n"
        "• Erinnern: Erinnere mich morgen um 15 Uhr an das Paket\n"
        "• Antwort darauf: erledigt oder später\n"
        "• Alles loswerden, zum Beispiel: Kopf leeren: Turnbeutel, Geschenk\n\n"
        "Nachfragen\n"
        "• Termine: Was ist am Samstag?\n"
        "• Alles, was ich weiß: Was weißt du?\n\n"
        "Wenn es eng wird oder hakt\n"
        "• Voller Tag: Land unter\n"
        "• Ruhe: Pause\n"
        "• Klappt etwas nicht, schreib: Feedback: Termin wird nicht erkannt\n\n"
        "Alles, was geht: Hilfe alles"
    )


def test_unknown_text_exact() -> None:
    assert UNKNOWN_TEXT == "Da komme ich nicht mit. Magst du es anders sagen?"


def test_texts_have_no_tabs_and_say_computer_program() -> None:
    assert "\t" not in HELP_TEXT
    assert "\t" not in UNKNOWN_TEXT
    assert "Computerprogramm, kein Mensch" in HELP_TEXT


def ki_claims(texts: dict[str, object]) -> list[str]:
    """Names of the string constants that claim AI (the code has no AI yet: honesty rule of 1c-3)."""
    return [k for k, v in texts.items() if isinstance(v, str) and "KI" in v]


def test_p12_no_text_claims_ai() -> None:
    texts = {k: v for k, v in vars(cli_text).items() if k.isupper()}
    assert len(texts) >= 15  # positive control: the scan sees the real constants
    assert ki_claims(texts) == []
    assert ki_claims({**texts, "PLANT": "moss arbeitet mit KI-Unterstützung."}) == ["PLANT"]  # null control
