"""The demo of part V4b runs, and no name of the invented family is in what would go out."""

import re

import demo_verstehen
import pytest


def test_the_demo_shows_what_goes_out_without_a_name(capsys: pytest.CaptureFixture[str]) -> None:
    assert demo_verstehen.main() == 0
    out = capsys.readouterr().out
    sent = re.findall(r"^Hinaus:  (.*)$", out, re.MULTILINE)
    assert len(sent) == len(demo_verstehen.TALK) and sent.count("(nichts)") == 5
    assert not re.search(r"Mi[ak]|Luna|Sonne|Schnurbel|Impfung", " ".join(sent))
    assert "Hinaus:  Kannst du mich morgen um 9 Uhr an KIND_1 Laterne erinnern?" in out
    assert "„Mikis Laterne“" in out and "Das klingt nach Gesundheit" in out and "Kontingent" in out
