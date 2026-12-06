"""Channel types shared by all adapters."""

from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Final, Protocol

MAX_TEXT: Final = 4096


@dataclass(frozen=True)
class Sender:
    """Who sent a message.

    Build it ONLY inside an adapter, from the transport's authenticated field.
    Never build it from message text or from a display name.
    """

    channel: str
    id: str


@dataclass(frozen=True)
class Inbound:
    sender: Sender
    text: str = field(repr=False)


@dataclass(frozen=True)
class Outbound:
    recipient: Sender
    text: str = field(repr=False)


class ChannelAdapter(Protocol):
    def receive(self) -> Iterator[Inbound]: ...

    def send(self, msg: Outbound) -> None: ...
