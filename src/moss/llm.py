"""LLM adapter: the only network point of moss towards the language model (Ollama in the home network).

Part 1d-1. Nothing in the entry path calls this module (scan S3); part 1d-2 wires it. The adapter only reads:
it takes one message and returns a strictly checked reading or a failure, and never writes anywhere.
"""

import ipaddress
import re
from dataclasses import dataclass
from typing import Final

ALLOWED_NETS: Final = (
    ipaddress.IPv4Network("127.0.0.0/8"),
    ipaddress.IPv4Network("10.0.0.0/8"),
    ipaddress.IPv4Network("172.16.0.0/12"),
    ipaddress.IPv4Network("192.168.0.0/16"),
)
DEFAULT_PORT: Final = 11434
CONFIG_ERROR_MESSAGE: Final = "invalid LLM endpoint: only a private IPv4 literal with a port is allowed"


class LlmConfigError(ValueError):
    """The endpoint or the configuration is not allowed. The message never carries the input value."""

    def __init__(self) -> None:
        super().__init__(CONFIG_ERROR_MESSAGE)


@dataclass(frozen=True)
class Endpoint:
    host: str
    port: int

    def __post_init__(self) -> None:
        host, port = self.host, self.port
        if not isinstance(host, str) or type(port) is not int or not 1 <= port <= 65535:
            raise LlmConfigError
        try:
            addr = ipaddress.IPv4Address(host)
        except ValueError:
            raise LlmConfigError from None
        if str(addr) != host or not any(addr in net for net in ALLOWED_NETS):
            raise LlmConfigError


_URL = re.compile(r"http://([0-9.]{7,15})(?::([0-9]{1,5}))?/?", re.ASCII)


def parse_url(value: str) -> Endpoint:
    """`http://IPv4[:port][/]` and nothing else. Default port 11434."""
    match = _URL.fullmatch(value) if isinstance(value, str) else None
    if match is None:
        raise LlmConfigError
    host, port_text = match.groups()
    if port_text is None:
        return Endpoint(host, DEFAULT_PORT)
    if port_text != str(int(port_text)):
        raise LlmConfigError
    return Endpoint(host, int(port_text))
