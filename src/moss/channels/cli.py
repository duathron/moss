"""Terminal adapter: one local user on stdin/stdout."""

import logging
import sys
import unicodedata
from collections.abc import Iterator
from typing import Final, TextIO

from moss.channel import MAX_TEXT, Inbound, Outbound, Sender

log = logging.getLogger(__name__)

CLI_LOCAL: Final = Sender("cli", "local")


def cli_allowed(sender: Sender) -> bool:
    return sender == CLI_LOCAL


def sanitize(text: str) -> str:
    return "".join("�" if c != "\n" and unicodedata.category(c) == "Cc" else c for c in text)


class CliChannel:
    def __init__(self, stdin: TextIO | None = None, stdout: TextIO | None = None) -> None:
        self._stdin = stdin
        self._stdout = stdout

    def receive(self) -> Iterator[Inbound]:
        stdin = self._stdin if self._stdin is not None else sys.stdin
        size = MAX_TEXT + 2
        while True:
            line = stdin.readline(size)
            if not line:
                return
            if len(line) == size and not line.endswith("\n"):
                # No terminator yet: drop the rest of this physical line in bounded chunks.
                while True:
                    rest = stdin.readline(size)
                    if not rest or rest.endswith("\n"):
                        break
                log.info("dropped over-long line")
                continue
            text = line.removesuffix("\n").removesuffix("\r")
            if len(text) > MAX_TEXT:
                log.info("dropped over-long line")
                continue
            if not text.strip():
                continue
            yield Inbound(CLI_LOCAL, text)

    def send(self, msg: Outbound) -> None:
        stdout = self._stdout if self._stdout is not None else sys.stdout
        stdout.write(sanitize(msg.text) + "\n")
        stdout.flush()
