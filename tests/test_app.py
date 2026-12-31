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
        "moss ist dein Familienassistent, ein Computerprogramm, kein Mensch.\n"
        "Vorausdenken: plane Sommerfest am 5. Juli\n"
        "Ansehen, antworten: zeig 14, antwort 14: 8 Kinder\n"
        "Schritte: erledigt 37, verschiebe 37 auf Freitag, ich 37, 37 wartet\n"
        "Schreiben: vorbereiten 14: Einladung\n"
        "Erinnern: Erinnere mich morgen um 15 Uhr an das Paket\n"
        "Danach: erledigt, oder später (nach 30 Minuten noch einmal)\n"
        "Merken: Papiermüll jeden Mittwoch. Für immer: Regel: …\n"
        "Wissen: Was weißt du?, Vergiss …, Fragen. Missverstanden: Protokoll an\n"
        "Alles loswerden: Kopf leeren: Turnbeutel, Kita-Zettel, Geschenk\n"
        "Nächstes Mal: Beim nächsten Schwimmen: Badekappe einpacken\n"
        "Voller Tag: Land unter. Verreist: Ich bin Dienstag bis Donnerstag weg\n"
        "Nachfragen: Was ist am Samstag? Wie lange reicht das Futter?\n"
        "Betreuung: Kita zu: 7.5., 2.8. bis 20.8.\n"
        "Ruhe: Pause (2 Stunden), Weiter beendet sie. Einstellen: Einspielen\n"
        "Klappt etwas nicht: Feedback: Termin wird nicht richtig erkannt\n"
        "Bestätigen: ja oder nein. Neues gilt erst nach deinem Ja."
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
