"""A small counterpart of `signal-cli daemon --receive-mode manual`, after the JSON shapes of release 0.14.11.

It speaks the same lines over connected socket pairs, so no test opens a network. All identifiers are invented.
"""

import contextlib
import json
import socket
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from moss.channels.signal import open_bridge

MIKA = "0a1b2c3d-0000-4000-8000-00000000000a"
JONAS = "0a1b2c3d-0000-4000-8000-00000000000b"
STRANGER = "0a1b2c3d-0000-4000-8000-0000000000ff"
OWN = "0a1b2c3d-0000-4000-8000-000000000001"  # the account of moss
NUMBER = "+490000000000"  # invented

BUSY = {"code": -1, "message": "Receive command cannot be used if messages are already being received.", "data": None}


NO_NET = {"code": -3, "message": "Failed: geheim", "data": None}


class Done(Exception):
    """The script of the bridge is at its end."""


def data(message: str | None, **more: Any) -> dict[str, Any]:
    fixed = {"expiresInSeconds": 0, "isExpirationUpdate": False, "viewOnce": False, "hasProfileKey": True}
    return {"timestamp": 1800000000000, "message": message, **fixed, **more}


def item(who: str | None = MIKA, exception: str | None = None, **content: Any) -> dict[str, Any]:
    """One received envelope. `content`: dataMessage, editMessage, receiptMessage ..."""
    envelope = {
        "source": NUMBER,  # the number if the bridge knows it: only `sourceUuid` is always the identifier
        "sourceNumber": NUMBER,
        "sourceUuid": who,
        "sourceName": "Mika Muster",  # a name proves nothing: strangers get the same one
        "sourceDevice": 1,
        "timestamp": 1800000000000,
        "serverReceivedTimestamp": 1800000000100,
        "serverDeliveredTimestamp": 1800000000200,
        "isUnidentifiedSender": True,
        **content,
    }
    failed = {} if exception is None else {"exception": {"message": "geheim", "type": exception}}
    return {"account": OWN, "envelope": envelope, **failed}


def text(message: str, who: str = MIKA) -> dict[str, Any]:
    return item(who, dataMessage=data(message))


def attachment(content_type: str, size: int) -> dict[str, Any]:
    empty = dict.fromkeys(("filename", "width", "height", "caption"))
    fixed = {"id": "x.bin", "uploadTimestamp": 1800000000000, "isVoiceNote": False}
    return {"contentType": content_type, "size": size, **empty, **fixed}


class Bridge:
    """`script`: what each `receive` gets, in order. A dict is one message, a list the whole result, bytes are sent as
    they are, `BUSY` is an error, None closes the connection without an answer."""

    def __init__(self, *script: Any, version: str = "0.14.11") -> None:
        self.script = list(script)
        self.version = version
        self.asked: list[dict[str, Any]] = []  # the parameters of every `receive`
        self.sent: list[tuple[list[str], str]] = []
        self.styles: list[list[str]] = []  # of each of them
        self.no_styles: dict[str, Any] | None = None  # the error of every `send` with styles
        self.slept: list[float] = []
        self.limits: set[tuple[str, float | None]] = set()  # how long moss waits for each answer
        self.refuse: dict[str, Any] | None = None  # the error every `send` gets
        self.unreachable: str | None = None  # nothing can be sent to this person
        self.unclear: str | None = None  # what is sent to this person arrives, but the bridge hangs up without a word
        self.stuck: str | None = None  # a message with this word can never be sent, to nobody
        self.stuck_code = -32602  # certain; what really fails for one message is unclear: -32603, -1
        self.has_net = True  # without: nothing is sent, and Signal itself cannot be asked
        self.away: Path | None = None  # the bridge does not run: here its socket file would be
        self.leaves: Path | None = None  # it goes `away` like this after the next message
        self.at_the_end: Callable[[], object] = lambda: None

    def connect(self) -> socket.socket:
        if self.away is not None:
            return open_bridge(self.away)
        ours, theirs = socket.socketpair()
        threading.Thread(target=self.serve, args=(theirs, ours), daemon=True).start()
        return ours

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        if not self.script:
            raise Done

    def serve(self, connection: socket.socket, client: socket.socket | None = None) -> None:
        with connection, connection.makefile("rb") as lines:
            request = json.loads(lines.readline())
            assert (request["jsonrpc"], request["id"]) == ("2.0", 1)
            if client is not None:
                self.limits.add((request["method"], client.gettimeout()))
            answer = getattr(self, f"_{request['method'].lower()}")(request["params"])
            if answer is not None:
                with contextlib.suppress(OSError):  # moss hangs up on a line that is too long
                    connection.sendall(answer)

    def _line(self, **content: Any) -> bytes:
        # another line first: notifications can come at any time
        note = json.dumps({"jsonrpc": "2.0", "method": "callEvent", "params": {}})
        return f"{note}\n{json.dumps({'jsonrpc': '2.0', **content, 'id': 1}, ensure_ascii=False)}\n".encode()

    def _version(self, params: dict[str, Any]) -> bytes:
        return self._line(result={"version": self.version})

    def _listdevices(self, params: dict[str, Any]) -> bytes:
        return self._line(result=[{"id": 1}]) if self.has_net else self._line(error=NO_NET)

    def _send(self, params: dict[str, Any]) -> bytes | None:
        assert {"recipient", "message"} <= set(params) <= {"recipient", "message", "textStyle"}
        if "textStyle" in params and self.no_styles is not None:
            return self._line(error=self.no_styles)
        if params["recipient"] == [self.unreachable]:
            return self._line(error={"code": -3, "message": f"Failed to send to {self.unreachable}", "data": None})
        if not self.has_net:
            return self._line(error=NO_NET)
        if self.refuse is not None:
            return self._line(error=self.refuse)
        if self.stuck is not None and self.stuck in params["message"]:
            return self._line(error={"code": self.stuck_code, "message": "geheim", "data": None})
        self.sent.append((params["recipient"], params["message"]))
        self.styles.append(params.get("textStyle", []))
        if params["recipient"] == [self.unclear]:
            return None
        done = [{"recipientAddress": {"uuid": who, "number": None}, "type": "SUCCESS"} for who in params["recipient"]]
        return self._line(result={"timestamp": 1800000000300, "results": done})

    def _receive(self, params: dict[str, Any]) -> bytes | None:
        self.asked.append(params)
        if not self.script:
            self.at_the_end()
            return None
        step = self.script.pop(0)
        self.away, self.leaves = self.leaves, None
        if step is None or isinstance(step, bytes):
            return step
        if "code" in step:
            return self._line(error=step)
        return self._line(result=step if isinstance(step, list) else [step])
