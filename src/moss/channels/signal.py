"""Signal adapter: talks to `signal-cli daemon` ("the bridge", 0.14.11 or newer) over a Unix socket file.

One connection per request: one line of JSON out, one line back. The bridge runs with `--receive-mode manual`, so a
message stays with Signal until moss asks for it, and moss asks for one at a time.

Only `sourceUuid` says who wrote. Name, number and text never do. No text, name, number or identifier goes into a log
line or an error: every sentence here is fixed. Nothing goes to a group.
"""

import json
import logging
import os
import re
import socket
import stat
import threading
import time
from collections import deque
from collections.abc import Callable, Iterator
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from moss.channel import MAX_TEXT, Inbound, NotSent, Outbound, Sender
from moss.structure import Text

log = logging.getLogger(__name__)

CHANNEL: Final = "signal"
SOCKET: Final = "~/.config/moss/signal/socket"
MAX_PATH_BYTES: Final = 103  # macOS takes 103 bytes and a closing zero, Linux 107: the smaller one for both
MIN_VERSION: Final = (0, 14, 11)
MAX_LINE: Final = 1 << 20  # bytes of one answer
RECEIVE_SECONDS: Final = 60  # how long the bridge waits for a message before it answers with none
ANSWER_SECONDS: Final = 30
SEND_SECONDS: Final = 120
LOOK_SECONDS: Final = 600  # after this long without a message Signal itself is asked
MUTE_SECONDS: Final = 3600
RETRY_SECONDS: Final = 4200  # longer than the longest pause between two tries of `notify`
MAX_PAUSE: Final = 60.0
BUSY_PAUSE: Final = 5.0
BUSY_SECONDS: Final = 90.0  # longer than a request left behind by a stopped moss, if there is a network
ALREADY_RECEIVING: Final = -1  # error codes of the bridge
NO_NETWORK: Final = -3
NO_ACCOUNT: Final = -32602
# Unknown key and rate limit: with these the bridge has sent nothing. "Failed to send" (-1) can also be a lost network.
SURELY_NOT: Final = (NO_ACCOUNT, -4, -5)
MOST_PLAIN: Final = 100  # texts, far more than can wait for their next try at the same time
LONG_TEXT: Final = "text/x-signal-plain"  # the rest of a long message, not a file of the sender

# to the parent
ONLY_TEXT: Final = "Ich kann nur Text lesen. Schreib es mir bitte in Worten."
TOO_LONG: Final = "Das ist zu lang für mich. Teil es bitte in kleinere Nachrichten."
EDITED: Final = "Änderungen sehe ich nicht. Schick den Text bitte neu."
# The bridge asks the phone for it again by itself, but not after every kind of error (`handleEnvelope`, 0.14.11). A
# message the parent sends again as well would be done twice.
UNREADABLE: Final = (
    "Deine Nachricht kam unlesbar an. Meist schickt Signal sie gleich von selbst noch einmal, warte bitte kurz. "
    "Kommt in fünf Minuten nichts von mir, schreib sie neu."
)

# to whoever runs moss
PATH_TOO_LONG: Final = f"Der Pfad der Socket-Datei ist länger als {MAX_PATH_BYTES} Byte. Nimm ein kürzeres HOME."
NO_FOLDER: Final = "Der Ordner für die Signal-Brücke fehlt (docs/signal.md)."
FOLDER_OPEN: Final = "Der Ordner für die Signal-Brücke muss dir gehören und für andere zu sein (chmod 700)."
SOCKET_OPEN: Final = "Die Socket-Datei muss dir gehören und für andere zu sein. Starte die Brücke mit umask 077."
NO_BRIDGE: Final = "Die Signal-Brücke ist nicht erreichbar. Läuft sie?"
BAD_ANSWER: Final = "Die Signal-Brücke hat etwas geschickt, das moss nicht lesen kann."
TOO_OLD: Final = "Die Signal-Brücke ist zu alt. moss braucht signal-cli 0.14.11 oder neuer."
NEWER: Final = "Die Signal-Brücke ist neuer als die geprüfte Version 0.14.11. Ich mache weiter."
WAITING: Final = "Die Signal-Brücke empfängt noch für einen früheren Start. Ich warte."
TWICE: Final = "Läuft moss schon einmal? Oder fehlt das Netz, oder der Brücke --receive-mode manual?"
ACCOUNT_MISSING: Final = (
    "Die Signal-Brücke hat nicht genau ein Konto: ohne Netz gestartet oder von Signal abgemeldet (docs/signal.md)."
)
NO_RECEIVE: Final = "Die Signal-Brücke kann gerade nicht empfangen. Ich versuche es weiter."
BACK: Final = "Die Signal-Brücke antwortet wieder."
NEW_KEY: Final = "Eine Nachricht liegt fest: Der Absender hat eine neue Sicherheitsnummer (docs/signal.md)."
NOT_SENT: Final = "Die Signal-Brücke hat nicht gesendet."
NOT_ONE_PERSON: Final = "Signal: Der Empfänger ist keine einzelne Person."

_IDENTIFIER: Final = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")
_UNTRUSTED: Final = "UntrustedIdentityException"
_DUPLICATE: Final = "ProtocolDuplicateMessageException"  # the message was there before


class SignalError(NotSent):
    """moss cannot run like this. str(exc) is one of the sentences above."""


class BridgeError(Exception):
    """One request failed, the next may work. str(exc) is one of the sentences above."""


class Unsent(BridgeError, NotSent):
    """There was no connection, or the bridge says that nothing went out."""


@dataclass(frozen=True)
class Refused(Inbound):
    """A message moss does not read. `text` is empty; `reply` is what the sender gets if they are registered."""

    reply: str


def is_identifier(value: str) -> bool:
    """The fixed identifier of a Signal account, as the bridge writes it: no phone number, no user name, no group."""
    return _IDENTIFIER.fullmatch(value) is not None


def open_bridge(path: Path) -> socket.socket:
    """A connection to the bridge, only if folder and socket file belong to this user and are closed to all others."""
    if len(os.fsencode(path)) > MAX_PATH_BYTES:
        raise SignalError(PATH_TOO_LONG)
    try:
        folder = path.parent.lstat()
    except OSError:
        raise SignalError(NO_FOLDER) from None
    if not stat.S_ISDIR(folder.st_mode) or not _is_private(folder):
        raise SignalError(FOLDER_OPEN)
    try:
        file = path.lstat()
    except OSError:
        raise Unsent(NO_BRIDGE) from None
    if not stat.S_ISSOCK(file.st_mode) or not _is_private(file):
        raise SignalError(SOCKET_OPEN)
    connection = socket.socket(socket.AF_UNIX)
    try:
        connection.settimeout(ANSWER_SECONDS)
        connection.connect(str(path))
    except OSError:
        connection.close()
        raise Unsent(NO_BRIDGE) from None
    return connection


def _is_private(found: os.stat_result) -> bool:
    return found.st_uid == os.getuid() and not found.st_mode & 0o077


class SignalChannel:
    def __init__(
        self,
        connect: Callable[[], socket.socket],
        say: Callable[[str], None],
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._connect = connect
        self._say = say
        self._sleep = sleep
        self._clock = clock
        self._trouble: str | None = None  # what was said last, so that it is said once
        self._unsure = False  # is Signal itself there? Asked after a failed send and after trouble with receiving
        self._gone = False  # it was not
        self._answered: float | None = None  # when a `receive` last came back
        self._looked = clock()
        self._refused: dict[str, tuple[float, float]] = {}  # to whom nothing gets out: the first and the last failure
        self._plain = deque[int](maxlen=MOST_PLAIN)  # hashes of texts that failed with styles, perhaps because of them
        self.back = threading.Event()  # it is there again; whoever acts on it clears it

    def start(self) -> None:
        """Is the bridge there, and new enough? Raises SignalError if not."""
        try:
            result = self._ask("version", {}, ANSWER_SECONDS).get("result")
        except BridgeError as exc:
            raise SignalError(str(exc)) from None
        found = re.match(
            r"([0-9]+)\.([0-9]+)\.([0-9]+)", str(result.get("version")) if isinstance(result, dict) else ""
        )
        version = tuple(int(part) for part in found.groups()) if found else (0,)
        if version < MIN_VERSION:
            raise SignalError(TOO_OLD)
        if version > MIN_VERSION:
            self._say(NEWER)

    def receive(self) -> Iterator[Inbound]:
        """Never ends by itself: a lost connection is opened again. SignalError when moss cannot go on."""
        while True:
            for item in self._fetch():
                try:
                    if _failure(item) == _UNTRUSTED:
                        self._say(NEW_KEY)
                        continue
                    msg = read_item(item)
                except Exception as exc:
                    log.warning("dropped unknown message: %s", type(exc).__name__)
                    continue
                if msg is not None:
                    yield msg

    def send(self, msg: Outbound) -> None:
        """To one person. BridgeError if the bridge does not say that it was sent; never an OSError. It is a `NotSent`
        too if it certainly was not.

        Styles must never cost a message. If the bridge names them as the reason, it has sent nothing, so the text goes
        once more at once, without them. After any other error, or if it hangs up without a word, it may have arrived:
        only the next try has none. Without a network they are not the reason, so the next try has them again."""
        if msg.recipient.channel != CHANNEL or not is_identifier(msg.recipient.id):
            raise Unsent(NOT_ONE_PERSON)
        params = {"recipient": [msg.recipient.id], "message": msg.text}
        styles = [] if hash(msg.text) in self._plain else text_styles(msg.text)
        code: int | None = None
        try:
            reply = self._ask("send", params | ({"textStyle": styles} if styles else {}), SEND_SECONDS)
            if styles and _is_about_styles(reply):
                log.warning("styles refused, sent without")
                reply = self._ask("send", params, SEND_SECONDS)
            if "result" not in reply:
                code = _code(reply)
                log.warning("send failed: code %s", code)
                raise Unsent(NOT_SENT) if code in SURELY_NOT else BridgeError(NOT_SENT)
        except BridgeError as exc:
            is_unconnected = code is None and isinstance(exc, Unsent)
            if styles and code != NO_NETWORK and not is_unconnected:
                self._plain.append(hash(msg.text))
            self._unsure = True
            now = self._clock()
            first, last = self._refused.get(msg.recipient.id, (now, now))
            self._refused[msg.recipient.id] = (first if now - last <= RETRY_SECONDS else now, now)
            raise
        self._refused.clear()
        with suppress(ValueError):
            self._plain.remove(hash(msg.text))

    def is_connected(self) -> bool:
        """As far as moss knows: the last `receive` came back lately and without trouble, and messages get out. For the
        thread that sends."""
        is_well = not self._gone and self._trouble in (None, BAD_ANSWER) and self._answered is not None
        return (
            is_well
            and not self._is_mute()
            and self._clock() - (self._answered or 0) <= RECEIVE_SECONDS + ANSWER_SECONDS
        )

    def _is_mute(self) -> bool:
        """For an hour nothing has reached anybody, although there was something for two. One alone can have a new phone
        or a message that is stuck."""
        now = self._clock()
        return sum(now - a >= MUTE_SECONDS and now - b <= RETRY_SECONDS for a, b in self._refused.values()) > 1

    def _look(self) -> None:
        """Is Signal itself there? A `receive` without a message does not prove it: the bridge also ends it after a
        minute in which it was still connecting (0.14.11, `LibSignalChatConnection.readRequest`). The list of the
        devices of this account comes from the server each time."""
        self._unsure, self._looked = False, self._clock()
        try:
            is_there = "result" in self._ask("listDevices", {}, ANSWER_SECONDS)
        except BridgeError:
            is_there = False
        if not is_there:
            self._unsure = self._gone = True
        elif self._gone:
            self._gone = False
            self.back.set()

    def _fetch(self) -> list[Any]:
        """The next message, or none after a minute. Waits here as long as the bridge has trouble.

        More than one can come if the bridge had kept some: they are gone from it, so all of them are handled.
        """
        pause = 1.0
        busy_since: float | None = None
        while True:
            asked = self._clock()
            try:
                # No time limit: without a network the bridge answers only when it is back. A request given up here
                # would go on in the bridge and take the next message with it.
                reply = self._ask("receive", {"timeout": RECEIVE_SECONDS, "maxMessages": 1}, None)
            except BridgeError as exc:
                trouble, code = str(exc), None
            else:
                result = reply.get("result")
                if isinstance(result, list):
                    # without a network the bridge tries again by itself and answers late
                    hung = self._clock() - asked > RECEIVE_SECONDS + ANSWER_SECONDS
                    if hung or self._trouble not in (None, BAD_ANSWER):  # that one can come from a stranger
                        self._unsure = self._gone = True
                    if self._unsure or (not result and self._clock() - self._looked > LOOK_SECONDS):
                        self._look()
                    if self._trouble is not None:
                        self._trouble = None
                        self._say(BACK)
                    self._answered = self._clock()
                    if not result and self._answered - asked < 1:
                        self._sleep(1.0)
                    return result
                code = _code(reply)
                trouble = {ALREADY_RECEIVING: WAITING, NO_ACCOUNT: ACCOUNT_MISSING}.get(code or 0, NO_RECEIVE)
            if trouble != self._trouble:
                self._trouble = trouble
                self._say(trouble)
            if code == ALREADY_RECEIVING:
                busy_since = asked if busy_since is None else busy_since
                if asked - busy_since > BUSY_SECONDS:
                    raise SignalError(TWICE)
                self._sleep(BUSY_PAUSE)
                continue
            busy_since = None
            if trouble == BAD_ANSWER:  # the bridge is well: a stranger can cause this and must not slow the parents
                self._sleep(1.0)
                continue
            self._sleep(pause)
            pause = min(pause * 2, MAX_PAUSE)

    def _ask(self, method: str, params: dict[str, Any], seconds: float | None) -> dict[str, Any]:
        """One request on its own connection. Lines without a result or an error are not the answer."""
        line = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode("ascii") + b"\n"
        connection = self._connect()
        try:
            connection.settimeout(seconds)
            connection.sendall(line)
            with connection.makefile("rb") as answers:
                while True:
                    raw = answers.readline(MAX_LINE)  # a longer line is cut here, and then it is no JSON
                    if not raw:
                        raise BridgeError(NO_BRIDGE)
                    reply = json.loads(raw)
                    if not isinstance(reply, dict):
                        raise BridgeError(BAD_ANSWER)
                    if "result" in reply or "error" in reply:
                        return reply
        except OSError:
            raise BridgeError(NO_BRIDGE) from None
        except ValueError, RecursionError:
            raise BridgeError(BAD_ANSWER) from None
        finally:
            connection.close()


def text_styles(text: str) -> list[str]:
    """The styles of a text as the bridge takes them: "start:length:STYLE", counted in UTF-16 code units."""

    def units(piece: str) -> int:
        return len(piece.encode("utf-16-le", "surrogatepass")) // 2

    spans = text.spans if isinstance(text, Text) else ()
    return [f"{units(text[: one.start])}:{units(text[one.start : one.end])}:{one.style}" for one in spans]


def _is_about_styles(reply: dict[str, Any]) -> bool:
    """The bridge checks them before it sends (0.14.11, `SendCommand`). The code of that error, -1, has many others."""
    error = reply.get("error")
    return isinstance(error, dict) and "style" in str(error.get("message")).casefold()


def _code(reply: dict[str, Any]) -> int | None:
    error = reply.get("error")
    code = error.get("code") if isinstance(error, dict) else None
    return code if isinstance(code, int) else None


def _failure(item: dict[str, Any]) -> str | None:
    """Why the bridge could not read this message, None if it could."""
    failed = item.get("exception")
    return None if failed is None else str(failed["type"])


def read_item(item: dict[str, Any]) -> Inbound | None:
    """What one received item means. None: nothing to answer (group, reaction, receipt, call, no sender)."""
    envelope = item["envelope"]
    who = envelope.get("sourceUuid")
    if not isinstance(who, str) or not is_identifier(who):
        return None
    sender = Sender(CHANNEL, who)
    stamp = int(envelope["serverReceivedTimestamp"])  # not `timestamp`: that is the clock of the phone
    sent_at = stamp // 1000
    failure = _failure(item)
    if failure is not None:
        return None if failure == _DUPLICATE else Refused(sender, "", UNREADABLE, sent_at=sent_at, stamp=stamp)
    edit = envelope.get("editMessage")
    data = envelope.get("dataMessage") if edit is None else edit["dataMessage"]
    if data is None or data.get("groupInfo") is not None or data.get("reaction") is not None:
        return None
    if edit is not None:
        return Refused(sender, "", EDITED, sent_at=sent_at, stamp=stamp)
    attached = data.get("attachments") or []
    long_texts = [a for a in attached if a.get("contentType") == LONG_TEXT]
    others = ("viewOnce", "sticker", "contacts", "pollCreate", "payment")
    if len(long_texts) < len(attached) or any(data.get(name) for name in others):
        return Refused(sender, "", ONLY_TEXT, sent_at=sent_at, stamp=stamp)
    text = data.get("message") or ""
    size = len(text.encode("utf-8", "surrogatepass"))
    # The bridge puts the whole long text into `message`. If it could not load it, only the beginning is there.
    if len(text) > MAX_TEXT or any((a.get("size") or MAX_LINE) > size for a in long_texts):
        return Refused(sender, "", TOO_LONG, sent_at=sent_at, stamp=stamp)
    quote = data.get("quote")
    said = quote.get("text") if isinstance(quote, dict) else None
    quoted = said if isinstance(said, str) else None
    return Inbound(sender, text, sent_at=sent_at, stamp=stamp, quoted=quoted) if text.strip() else None
