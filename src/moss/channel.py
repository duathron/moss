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
    """`sent_at`: when the server of the messenger got it, in Unix seconds. None: it was typed just now.
    `stamp`: the same time as the messenger gives it, so the same message has the same one if it comes a second time.
    `quoted`: the text of the one message it is a reply to."""

    sender: Sender
    text: str = field(repr=False)
    sent_at: int | None = field(default=None, kw_only=True, repr=False)
    stamp: int | None = field(default=None, kw_only=True, repr=False)
    quoted: str | None = field(default=None, kw_only=True, repr=False)


@dataclass(frozen=True)
class Outbound:
    recipient: Sender
    text: str = field(repr=False)


class NotSent(Exception):
    """The message has certainly not gone out. After any other error of `send` it may have arrived."""


class ChannelAdapter(Protocol):
    def receive(self) -> Iterator[Inbound]: ...

    def send(self, msg: Outbound) -> None: ...
