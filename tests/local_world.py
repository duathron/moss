"""The world of part W11-2: a stand-in for the small model behind a real Unix socket, and the real door to Claude with a
transport that keeps every request. No model runs and nothing leaves; every answer is written by hand."""

import contextlib
import json
import re
import socket
import sqlite3
import tempfile
import threading
import time
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path
from typing import Any

import netguard
from confirm_world import M1, NOW_DT
from llm_world import FakeClock, door_for

from moss import chat, local, receipt
from moss.brain import Engine, Health
from moss.channel import Inbound
from moss.channels.cli import CLI_LOCAL
from moss.claude import Answer, Failed


class Small:
    """Answers one question for each connection, in the form of docs/pi.md. `ill`: what is about health, a word in the
    text or a function; `read`: message -> absicht, zeit, text. `how`: a fixed line instead, or "stumm" for none.
    `silent`: for which texts alone there is none."""

    def __init__(self) -> None:
        self.folder = tempfile.TemporaryDirectory(prefix="m-", dir="/tmp")  # a path of a socket has 104 bytes at most
        self.path = Path(self.folder.name) / ".config/moss/modell/socket"  # the folder is the HOME of a program
        self.path.parent.mkdir(parents=True)
        self.ill: tuple[str, ...] | Callable[[str], bool] = ()
        self.read: dict[str, tuple[str, str | None, str | None]] = {}
        self.how: str | None = None
        self.silent: Callable[[str], bool] = lambda text: False
        self.version = "1"
        self.asked: list[tuple[str, str]] = []
        self.gone = 0  # callers that have not waited
        self._line = socket.socket(socket.AF_UNIX)
        self._line.bind(str(self.path))
        self._line.listen(8)
        netguard.SOCKET_FILES.add(str(self.path))
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _serve(self) -> None:
        while True:
            try:
                caller, _ = self._line.accept()
            except OSError:
                return
            with caller:
                line = b""
                while not line.endswith(b"\n") and (more := caller.recv(65536)):
                    line += more
                if not line:
                    return  # `close`
                question = json.loads(line)
                if "text" in question:
                    self.asked.append((question["was"], question["text"]))
                if self.how == "stumm" or self.silent(question.get("text", "")):
                    self.gone += caller.recv(1) == b""  # until the caller gives up
                    continue
                said = self.how or json.dumps(self._answer(question), ensure_ascii=False)
                with contextlib.suppress(OSError):  # who asked may be gone
                    caller.sendall(said.encode() + b"\n")

    def _answer(self, question: dict[str, str]) -> dict[str, Any]:
        text = question.get("text", "")
        if question["was"] == "gesundheit":
            return {"ja": self.ill(text) if callable(self.ill) else any(word in text for word in self.ill)}
        if question["was"] == "verstehen":
            assert re.fullmatch(r"\w+, \d\d\.\d\d\.\d{4}", question["heute"])
            intent, when, thing = self.read.get(text, ("unklar", None, None))
            return {"antwort": json.dumps({"absicht": intent, "zeit": when, "text": thing}, ensure_ascii=False)}
        return {"version": self.version} if question["was"] == "version" else {"bereit": True}

    def judged(self) -> list[str]:
        return [text for was, text in self.asked if was == "gesundheit"]

    def close(self) -> None:
        if not self._thread.is_alive():
            return
        with socket.socket(socket.AF_UNIX) as last:
            netguard.SOCKET_FILES.add(str(self.path))
            last.connect(str(self.path))
        self._thread.join(5)
        self._line.close()
        self.folder.cleanup()


class Out:
    """The transport of the real door. It keeps what would leave and has no answer, but `read` for a message."""

    _off = None

    def __init__(self) -> None:
        self.sent: list[str] = []
        self.lines: list[str] = []
        self.read: dict[str, tuple[str, str | None, str | None]] = {}

    def stats(self) -> dict[str, Any]:
        return {"requests": len(self.sent), "input_tokens": 0, "output_tokens": 0, "statuses": {}}

    def send(self, body: bytes, deadline: float, most: int = 2) -> Answer | Failed:
        said = json.loads(body)["messages"][0]["content"]
        self.sent.append(said)
        for text, (intent, when, thing) in self.read.items():
            if text in said:
                return Answer(json.dumps({"absicht": intent, "zeit": when, "text": thing}, ensure_ascii=False), 1, 1)
        return Failed("refusal")  # an answer that says nothing about the line: no pause begins

    def has(self, *words: str) -> bool:
        return any(word in one for one in self.sent for word in words)


class Home:
    """A family in the chat, with Claude, and with the small model or without it."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn, self.out, self.clock = conn, Out(), FakeClock(1000.0)
        self.now = NOW_DT
        self.engine: Engine | None = None
        self.wait: Callable[[str], object] | None = None  # gets what moss says before it thinks
        receipt.begin(0)  # as in conftest: a test can have two of these
        self.start(None)

    def start(self, small: Small | None) -> None:
        """As after a start of moss: what the model has said is forgotten."""
        local.use(local.Model(None if small is None else small.path, self.clock))
        door = door_for(self.out, self.clock, lambda: self.now.date())
        self.engine = Engine(door, True, Health(self.clock, print), lambda: self.now, True, local.here())

    def __call__(self, text: str, *, me: int = M1, after: int = 1, engine: bool = True) -> str:
        self.now += timedelta(minutes=after)
        self.clock.now += 60 * after
        said = chat.respond(
            self.conn,
            me,
            Inbound(CLI_LOCAL, text),
            self.now,
            engine=self.engine if engine else None,
            send_now=self.wait,
        )
        return "\n".join(one.text for one in said)

    @property
    def ts(self) -> int:
        return int(self.now.timestamp())

    def see_all(self, looks: Callable[[Callable[[], bool]], None]) -> None:
        """Every tick in which nobody writes, until nothing is left."""
        looks(lambda: False)
        while local.here().has_waiting():
            looks(lambda: False)


def wait_until(is_so: Callable[[], bool]) -> None:
    end = time.monotonic() + 5
    while not is_so():
        assert time.monotonic() < end
        time.sleep(0.01)
