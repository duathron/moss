import dataclasses

import pytest

from moss.channel import MAX_TEXT, Inbound, Outbound, Sender
from moss.channels.cli import CLI_LOCAL


def test_max_text() -> None:
    assert MAX_TEXT == 4096


def test_cli_local() -> None:
    assert CLI_LOCAL == Sender("cli", "local")


@pytest.mark.parametrize(
    "obj",
    [Sender("cli", "local"), Inbound(Sender("cli", "local"), "x"), Outbound(Sender("cli", "local"), "x")],
)
def test_frozen(obj: object) -> None:
    field = dataclasses.fields(obj)[0].name  # type: ignore[arg-type]
    with pytest.raises(dataclasses.FrozenInstanceError):
        setattr(obj, field, "changed")


def test_inbound_repr_hides_text() -> None:
    assert repr(Inbound(CLI_LOCAL, "x")) == "Inbound(sender=Sender(channel='cli', id='local'))"


def test_outbound_repr_hides_text() -> None:
    assert repr(Outbound(CLI_LOCAL, "x")) == "Outbound(recipient=Sender(channel='cli', id='local'))"
