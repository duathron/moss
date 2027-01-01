"""The one way to the Claude API: the transport (part V2a) and the only door to it, `ask` (part V2b).

`ask` takes a `privacy.Filtered` and nothing else, and the caller chooses only the kind of run: instruction and schema
are constants in `moss.prompts`. The door alone puts the user text together, one JSON object under the labels of
`FIELDS`:

    {"Heute": "Dienstag, 22.12.2026",
     "Texte": {"1": "KIND_1 hat am DATUM_1 Geburtstag", "2": "Kuchen backen"},
     "Alter": {"KIND_1": 7},
     "Geburtstag": "03.04."}

The texts keep their order and are numbered without a gap: text n is the piece `filtered.kept[n - 1]`. A gap would tell
Claude that an entry was held back. In a talk (`TALK`) they are a list without numbers: parents write
numbers there, and none may be taken for the place of a text. "Alter" (full years) and "Geburtstag" (day and month)
stand there only if the filtered value has them. "Heute" does not go through the filter: a stored birthday of today
would hide it. So the door takes only the day of its own clock or the day before.

Right before the send `_is_safe` reads the finished bytes: the fixed part must be the one built when this file was
loaded, the rest is judged text by text. It has rules of its own but for `privacy.tells_a_name`, the one rule for a
word of our own supplement with a listed name in it. It changes nothing, it only stops.
`request_bytes` builds the same bytes without any way to send them.

`measuring_door` opens the same door with a fixed day, for the two scripts that measure with invented texts of that day:
only this day is "Heute" and the day of the last check. Everything else, also the count of the requests, goes by the
real clock, and every line of the log says "measuring".

There is one door per process, and a `Door` is an empty handle: the transport, the count of the day, the pause and the
switch live in `_open_door`, which only this file names. All of it guards against mistakes, not against hostile code in
this process.

The transport: only the standard library. The host is a constant, the certificate is verified, no environment variable
chooses an address, a proxy or a certificate file, and a redirect is never followed. One absolute deadline covers a call
with its one retry; only the name lookup is not bound by it (residual S7). What comes back is an `Answer` or a `Failed`
with a fixed word; texts, messages of the API, request ids and the key are in no `repr`, no exception and no counter.
No key is read and no connection opened at import.
"""

import contextlib
import http.client
import json
import math
import os
import re
import socket
import ssl
import threading
import time
import unicodedata
from collections import Counter
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from functools import lru_cache
from types import MappingProxyType
from typing import Any, Final, Literal, NamedTuple, get_args
from zoneinfo import ZoneInfo

from moss.leakcheck import ConfigError, _read_env_file
from moss.privacy import (
    _ABBREVIATIONS,
    _AFTER_COLON,
    _KINDS,
    _MONTH_NAME,
    _STREET_WORD,
    _TITLES,
    Filtered,
    Name,
    _Index,
    _starts_sentence,
    _Token,
    tells_a_name,
)
from moss.prompts import durchdenken, gespraech, probe, verstehen, vorbereiten, weitblick, wochenausblick, zuordnen
from moss.words import everyday_endings, is_known, is_listed, is_surname

HOST: Final = "api.anthropic.com"
PORT: Final = 443
PATH: Final = "/v1/messages"
API_VERSION: Final = "2026-10-21"
MODEL: Final = "claude-sonnet-5-6"
INFERENCE_GEO: Final = "us"  # owner decision 2026-12-22: the model runs in the US only
MAX_TOTAL: Final = 30.0  # seconds for a call with its retry; the loop of moss waits no longer than this
RETRY_WAIT: Final = 0.5  # seconds before the retry, if the server names no time
RETRY_STATUS: Final = (429, 500, 504, 529)
MAX_RESPONSE: Final = 1024 * 1024  # 16,000 tokens fit with room: 65 bytes per token
MAX_ERROR: Final = 65536
KEY_NAME: Final = "MOSS_CLAUDE_KEY"
KEY_PATTERN: Final = re.compile(r"[A-Za-z0-9_-]{20,200}")
STOP_REASONS: Final = (
    "end_turn",
    "max_tokens",
    "stop_sequence",
    "tool_use",
    "pause_turn",
    "refusal",
    "model_context_window_exceeded",
    "schema_enforcement_failed",
)
# A spend limit the owner set answers 400 and has no error code, only these two fixed beginnings; the cap of the
# usage tier answers 429 with the code (reference: rate limits).
LIMIT_MESSAGES: Final = (
    "You have reached your specified API usage limits",
    "You have reached your specified workspace API usage limits",
)
LIMIT_CODE: Final = "enforced_spend_limit_reached"
FIELDS: Final = ("Heute", "Texte", "Alter", "Geburtstag")  # the labels in the user text, ordinary words
WEEKDAYS: Final = ("Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag")
MAX_REQUESTS: Final = 60  # a day, against a loop that never ends; a retry counts, it may be billed
KEPT_FREE: Final = 20  # of them a talk leaves for the other runs, which think ahead
TALK: Final = "gespraech"
PAUSE: Final = 24 * 3600.0  # seconds without a call after a spend limit
_READ_SIZE: Final = 4096
_MAX_INT_DIGITS: Final = 40  # in one number of a JSON text
_COUNT_MAX: Final = 10**9
_NO_TEXT: Final = re.compile(r"[\x00\ud800-\udfff]")  # cannot be stored or encoded later

Reason = Literal[
    # no answer, or none that may be used
    "net",
    "timeout",
    "http",
    "size",
    "answer",
    "schema",
    "refusal",
    "length",
    "internal",
    "blocked",  # the last check found something in the finished bytes
    "date",  # `today` is not the day of the door's clock
    "limit",  # `MAX_REQUESTS` of this day are used up
    "budget",  # a spend limit is reached; also during the `PAUSE` after it
    # see `OFF`
    "auth",
    "cert",
    "key",
]
REASONS: Final = get_args(Reason)
OFF: Final = ("auth", "cert", "key")  # Claude is switched off until the next start

ConnectionFactory = Callable[[str, int, ssl.SSLContext, float], Any]


@dataclass(frozen=True)
class Answer:
    """The one text of a finished answer. The text is not in the `repr`."""

    text: str = field(repr=False)
    input_tokens: int
    output_tokens: int


@dataclass(frozen=True)
class Failed:
    """A call without an answer, as a value (never raised). The reasons in `OFF` stay until the next start."""

    reason: Reason

    def __post_init__(self) -> None:
        if self.reason not in REASONS:
            raise ValueError("unknown reason")


class KeyRefusedError(ValueError):
    """The key or its file is not acceptable. The message never carries a value or a path."""

    def __init__(self) -> None:
        super().__init__("key refused")


class _Stop(Exception):  # noqa: N818 - internal control flow, never leaves `send`
    """One attempt failed. `wait` is the time before a retry; None forbids it."""

    def __init__(self, reason: Reason, wait: float | None = None) -> None:
        super().__init__(reason)
        self.reason = reason
        self.wait = wait


def _read_key(path: str) -> str:
    """The key from its own file, one line `MOSS_CLAUDE_KEY=...`, under the file rules of `leakcheck`."""
    try:
        values = _read_env_file(path)
    except ConfigError, ValueError:
        values = {}
    key = values.get(KEY_NAME, "")
    if set(values) != {KEY_NAME} or KEY_PATTERN.fullmatch(key) is None:
        raise KeyRefusedError
    return key


def _request_body(system: str, text: str, schema: Mapping[str, object], *, effort: str, max_tokens: int) -> bytes:
    """The finished request. No `thinking` (always on), no `temperature`, no tools, no fallback model."""
    payload = {
        "model": MODEL,
        "max_tokens": max_tokens,
        "inference_geo": INFERENCE_GEO,
        "system": system,
        "messages": [{"role": "user", "content": text}],
        "output_config": {"effort": effort, "format": {"type": "json_schema", "schema": schema}},
    }
    try:
        return json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    except UnicodeEncodeError:
        raise ValueError("text is not valid Unicode") from None


def _tls_context() -> ssl.SSLContext:
    """What `ssl.create_default_context()` makes, from the trust store compiled into OpenSSL.

    That function reads `SSL_CERT_FILE`, `SSL_CERT_DIR` and `SSLKEYLOGFILE` (it would write the session keys there).
    Here nothing reads them, so the environment of the process need not be changed, which no lock could make safe.
    """
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)  # verifies the certificate and the host name
    context.verify_flags |= ssl.VERIFY_X509_PARTIAL_CHAIN | ssl.VERIFY_X509_STRICT
    paths = ssl.get_default_verify_paths()  # the `openssl_` fields are the compiled ones, not those of the environment
    cafile = paths.openssl_cafile if os.path.isfile(paths.openssl_cafile) else None
    context.load_verify_locations(cafile, paths.openssl_capath)
    return context


def _dial(address: tuple[str, int], timeout: float, source_address: None = None) -> socket.socket:
    """Connect to the first address that answers, all of them within `timeout` (`http.client` gives it to each).

    Every try gets an equal share of the time that is left, and one share stays for the handshake and the answer. The
    socket keeps the rest as its timeout, which bounds the whole TLS handshake.
    """
    end = time.monotonic() + timeout
    found = socket.getaddrinfo(*address, type=socket.SOCK_STREAM)
    failure = OSError("no address")
    for left in range(len(found), 0, -1):
        rest = end - time.monotonic()
        if rest <= 0:
            raise TimeoutError
        try:
            sock = socket.create_connection(found[-left][4][:2], rest / (left + 1))
        except OSError as error:
            failure = error
            continue
        sock.settimeout(max(end - time.monotonic(), 0.001))
        return sock
    raise failure


def _https(host: str, port: int, context: ssl.SSLContext, timeout: float) -> http.client.HTTPSConnection:
    conn = http.client.HTTPSConnection(host, port, timeout=timeout, context=context)
    conn._create_connection = _dial  # type: ignore[attr-defined]
    conn.auto_open = 0  # a lost connection is an error, never silently a second one
    return conn


class _Abort(Exception):  # noqa: N818 - internal control flow, never leaves this module or the runs
    """What `_strict_loads` raises for a text it does not take. It says nothing about the text."""


def _strict_loads(data: bytes | str) -> object:
    """JSON with no duplicate keys, no NaN/Infinity, no huge numbers. Every failure is `_Abort`."""

    def pairs(items: list[tuple[str, object]]) -> dict[str, object]:
        result = dict(items)
        if len(result) != len(items):
            raise ValueError("duplicate key")
        return result

    def constant(name: str) -> object:
        raise ValueError("constant")

    def integer(text: str) -> int:
        if len(text.lstrip("-")) > _MAX_INT_DIGITS:
            raise ValueError("number too long")
        return int(text)

    def real(text: str) -> float:
        value = float(text)
        if not math.isfinite(value):
            raise ValueError("number out of range")
        return value

    with contextlib.suppress(ValueError, RecursionError, TypeError):
        text = data.decode("utf-8") if isinstance(data, bytes) else data
        return json.loads(text, object_pairs_hook=pairs, parse_constant=constant, parse_int=integer, parse_float=real)
    raise _Abort  # outside the handler: an exception raised in it would keep the whole text in `__context__`


def _count(value: object) -> int:
    return value if type(value) is int and 0 <= value <= _COUNT_MAX else 0


def _retry_wait(response: Any) -> float | None:
    """Seconds before a retry of this answer, None if the server forbids one or names no usable time."""
    if (response.getheader("x-should-retry") or "true").strip().lower() != "true":
        return None
    after = response.getheader("Retry-After")
    if after is None:
        return RETRY_WAIT
    return float(after) if re.fullmatch(r"[0-9]{1,4}", after) else None


def _limit_reached(raw: bytes) -> bool:
    """Does this error say that a spend limit is reached? The text is only compared, never kept."""
    try:
        parsed = _strict_loads(raw)
    except _Abort:
        return False
    error = parsed.get("error") if isinstance(parsed, dict) else None
    if not isinstance(error, dict):
        return False
    details, text = error.get("details"), error.get("message")
    if isinstance(details, dict) and details.get("error_code") == LIMIT_CODE:
        return True
    return isinstance(text, str) and text.startswith(LIMIT_MESSAGES)


class _Watchdog:
    """One timer for one exchange: at the deadline it shuts the connection down, so a blocked call returns at once.

    Per-read socket timeouts cannot bound a call through `http.client` (a dripped chunk-size line, a socket it drops
    after the headers). The timer is the bound; `fired` tells the caller that the time was up, whatever came back.

    The timer thread never calls `shutdown` or `close` of the `SSLSocket`: both drop the TLS object first, and a send
    of the other thread would then go out in clear text. It shuts down the kernel socket only; the owner closes.
    """

    def __init__(self, sock: socket.socket, delay: float) -> None:
        self.fired = False
        self._sock = sock
        self._timer = threading.Timer(delay, self._fire)
        self._timer.name = "claude-watchdog"
        self._timer.daemon = True

    def start(self) -> None:
        self._timer.start()

    def _fire(self) -> None:
        self.fired = True
        with contextlib.suppress(OSError):
            socket.socket.shutdown(self._sock, socket.SHUT_RDWR)  # the base class method, not the one of `SSLSocket`

    def stop(self) -> None:
        self._timer.cancel()
        self._timer.join()


class _Transport:
    """Sends finished bytes to the Messages API: at most two identical requests per call, no stream."""

    def __init__(
        self,
        key: str,
        *,
        connection_factory: ConnectionFactory = _https,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if not isinstance(key, str) or KEY_PATTERN.fullmatch(key) is None:
            raise KeyRefusedError
        self._factory = connection_factory
        self._clock = clock
        self._sleep = sleep
        self._headers = lambda: {  # the key lives in this closure: not in `repr`, `str` or `vars`
            "content-type": "application/json",
            "accept": "application/json",
            "accept-encoding": "identity",
            "anthropic-version": API_VERSION,
            "x-api-key": key,
        }
        self._off: Reason | None = None
        self._calls = 0
        self._requests = 0
        self._input = 0
        self._output = 0
        self._results: dict[str, int] = {}
        self._stops: dict[str, int] = {}
        self._statuses: dict[int, int] = {}

    def __repr__(self) -> str:
        return "_Transport()"

    def stats(self) -> dict[str, Any]:
        """Only numbers under fixed words and HTTP statuses."""
        return {
            "calls": self._calls,
            "requests": self._requests,
            "input_tokens": self._input,
            "output_tokens": self._output,
            "results": dict(self._results),
            "stop_reasons": dict(self._stops),
            "statuses": dict(self._statuses),
        }

    def send(self, body: bytes, deadline: float, most: int = 2) -> Answer | Failed:
        """One call of at most `most` requests. `deadline` is a time of the clock and covers the retry. Never raises an
        `Exception`."""
        self._calls += 1
        result = self._send(body, deadline, most)
        word = result.reason if isinstance(result, Failed) else "ok"
        self._results[word] = self._results.get(word, 0) + 1
        return result

    def _send(self, body: bytes, deadline: float, most: int) -> Answer | Failed:
        if self._off is not None:
            return Failed(self._off)
        try:
            usable = type(body) is bytes and math.isfinite(deadline)
        except TypeError, OverflowError:
            usable = False
        if not usable:  # a caller bug: no connection
            return Failed("internal")
        limit = min(deadline, self._clock() + MAX_TOTAL)
        try:
            return self._attempt(body, limit)
        except _Stop as stop:
            reason, wait = stop.reason, stop.wait
        if wait is None or most < 2 or self._clock() + wait >= limit:
            return Failed(reason)
        self._sleep(wait)
        try:
            return self._attempt(body, limit)
        except _Stop as stop:
            return Failed(stop.reason)

    def _attempt(self, body: bytes, limit: float) -> Answer:
        """One request. Raises `_Stop` and no other `Exception`."""
        try:
            return self._exchange(body, limit)
        except _Stop:
            raise
        except _Abort:
            raise _Stop("answer") from None
        except TimeoutError:
            raise _Stop("timeout") from None
        except ssl.SSLCertVerificationError:
            self._off = "cert"
            raise _Stop("cert") from None
        except OSError, http.client.IncompleteRead:
            raise _Stop("net", RETRY_WAIT) from None
        except http.client.HTTPException:
            raise _Stop("http") from None
        except Exception:
            raise _Stop("internal") from None

    def _rest(self, limit: float) -> float:
        rest = limit - self._clock()
        if rest <= 0:
            raise _Stop("timeout")
        return rest

    def _exchange(self, body: bytes, limit: float) -> Answer:
        try:
            context = _tls_context()
        except OSError:  # the list of authorities is damaged or cannot be read: no retry mends that
            self._off = "cert"
            raise _Stop("cert") from None
        conn = self._factory(HOST, PORT, context, self._rest(limit))
        try:
            conn.set_debuglevel(0)
            conn.connect()  # ends within its own timeout; only then is there a socket to watch
            watch = _Watchdog(conn.sock, self._rest(limit))
            watch.start()  # from here on the exchange ends at `limit`, whatever the peer does
            try:
                raw, wait = self._talk(conn, body, limit)
            except Exception:
                if watch.fired:  # the socket was shut down under the call: whatever it raised, the time was up
                    raise _Stop("timeout") from None
                raise
            finally:
                watch.stop()
            if watch.fired:
                raise _Stop("timeout")
        finally:
            with contextlib.suppress(Exception):
                conn.close()
        return self._answer(raw, wait)

    def _talk(self, conn: Any, body: bytes, limit: float) -> tuple[bytes, float | None]:
        """The request and the raw body of a 200, with the wait before a retry of it."""
        self._requests += 1
        conn.request("POST", PATH, body=body, headers=self._headers())
        response = conn.getresponse()
        self._statuses[response.status] = self._statuses.get(response.status, 0) + 1
        if response.status != 200:
            raise self._refused(response, limit)
        return self._body(response, limit), _retry_wait(response)

    def _refused(self, response: Any, limit: float) -> _Stop:
        """What an answer other than 200 means. Its text is read only to find a reached spend limit."""
        status = response.status
        if status in (401, 403):
            self._off = "auth"
            return _Stop("auth")
        if status == 402:
            return _Stop("budget")
        if status in (400, 429):
            raw = b""
            with contextlib.suppress(OSError, http.client.HTTPException):
                raw = self._take(response, MAX_ERROR, limit)
            if _limit_reached(raw):
                return _Stop("budget")
        if status not in RETRY_STATUS or (status == 429 and response.getheader("Retry-After") is None):
            return _Stop("http")
        return _Stop("http", _retry_wait(response))

    def _take(self, response: Any, most: int, limit: float) -> bytes:
        """At most `most` bytes of the body."""
        data = bytearray()
        while len(data) < most:
            self._rest(limit)  # on every turn, with or without a socket
            chunk = response.read1(min(_READ_SIZE, most - len(data)))  # one `recv`; the watchdog ends one that blocks
            if not chunk:
                break
            data += chunk
        return bytes(data)

    def _body(self, response: Any, limit: float) -> bytes:
        if response.getheader("Content-Encoding") is not None:
            raise _Stop("http")
        length = response.getheader("Content-Length")
        if length is not None and (re.fullmatch(r"[0-9]{1,9}", length) is None or int(length) > MAX_RESPONSE):
            raise _Stop("size")
        raw = self._take(response, MAX_RESPONSE + 1, limit)
        if len(raw) > MAX_RESPONSE:
            raise _Stop("size")
        if length is not None and len(raw) < int(length):  # `read1` does not tell that the connection broke off
            raise _Stop("net", _retry_wait(response))
        return raw

    def _answer(self, raw: bytes, wait: float | None) -> Answer:
        """The one text of a finished message. Thinking before it is skipped; anything else is no answer."""
        message = _strict_loads(raw)
        if not isinstance(message, dict):
            raise _Stop("answer")
        stop = message.get("stop_reason")
        word = stop if isinstance(stop, str) and stop in STOP_REASONS else "other"
        self._stops[word] = self._stops.get(word, 0) + 1
        usage = message.get("usage")
        usage = usage if isinstance(usage, dict) else {}
        used = (_count(usage.get("input_tokens")), _count(usage.get("output_tokens")))
        self._input += used[0]
        self._output += used[1]
        if word == "schema_enforcement_failed":
            raise _Stop("schema", wait)
        if word == "refusal":
            raise _Stop("refusal")
        if word in ("max_tokens", "model_context_window_exceeded"):
            raise _Stop("length")
        blocks = message.get("content")
        if word != "end_turn" or not isinstance(blocks, list) or not all(isinstance(b, dict) for b in blocks):
            raise _Stop("answer")
        while blocks and blocks[0].get("type") in ("thinking", "redacted_thinking"):
            blocks = blocks[1:]
        if len(blocks) != 1 or blocks[0].get("type") != "text":
            raise _Stop("answer")
        text = blocks[0].get("text")
        if not isinstance(text, str) or not text or _NO_TEXT.search(text):
            raise _Stop("answer")
        return Answer(text, *used)


# ---- the last look at the finished bytes -----------------------------------------------------------------------------
# Written apart from the filter, on purpose with its own lists: a mistake there must not be made again here. It asks the
# same vocabulary, so it finds no gap in the word lists, and shares the rule for the start of a sentence,
# the abbreviations, the names of the months and the street words.
# `test_door_check.py` holds the two together.

_MARKS: Final = frozenset(" \n.,;:!?()-–—'\"„“”‚‘’/&+%€_")
_PLACEHOLDER: Final = re.compile(rf"(?<!\w)(?:{'|'.join(_KINDS)})_[1-9][0-9]*(?!\w)")
_BIRTHDAY: Final = re.compile(r"[0-3][0-9]\.[01][0-9]\.")
_BERLIN: Final = ZoneInfo("Europe/Berlin")
_YEARS_AHEAD: Final = 5
_PIECE: Final = re.compile(r"[^\W\d_]+|[0-9]+|#")  # a word, a number, a placeholder
_UMLAUTS: Final = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue"})
_MOST_DIGITS: Final = 4  # in one run of numbers that is no date, time or amount
_DAY: Final = r"(?:0?[1-9]|[12][0-9]|3[01])"  # or a month: the two may be swapped
_SEP: Final = r"(?:\s?[^\w\s:]\s?|\s)"
_CLOCK: Final = r"[0-2]?[0-9](?:[.:][0-5][0-9])?"
_TIME: Final = re.compile(
    rf"(?<![0-9])(?<![0-9][^\w\s]){_CLOCK}(?:\s?(?:-|–|bis|und|oder)\s?{_CLOCK})?\s?(?:uhr|h)(?![^\W_])"
    r"|(?<![0-9])(?<![0-9][.:/])[0-2]?[0-9]:[0-5][0-9](?![0-9])",
    re.IGNORECASE,
)
# An "h" behind a number is a house as often as an hour: "Am Anger 7h". It is an hour only if the text says so: with
# minutes, behind "um" and the like, or behind a day that opens a sentence. "§" stands for a placeholder of a date, "¤"
# for an unknown word.
_REACH: Final = r"\s?(?:-|–|bis|und|oder)\s?"
_WEEKDAY: Final = (
    r"[^\W\d_]*(?:montag|dienstag|mittwoch|donnerstag|freitag|samstag|sonnabend|sonntag)s?"
    r"(?:früh|morgen|vormittag|mittag|nachmittag|abend|nacht)?|(?-i:Mo|Di|Mi|Do|Fr|Sa|So)\.?"
)
_PART_OF_DAY: Final = (
    r"heute|gestern|(?:über|ueber)?morgen|früh|frueh|(?:vor|nach)?mittags?|morgens|abends?|nachts?|heiligabend|silvester"
    r"|wochenende|feiertag"
)
_A_DATE: Final = rf"§|[0-9]{{1,2}}\.\s?(?:[01]?[0-9]\.(?:(?:20)?[0-9]{{2}})?|{_MONTH_NAME}(?:\s20[0-9]{{2}})?)"
_DAYS: Final = rf"(?:{_WEEKDAY}|{_PART_OF_DAY})(?:,?[ ](?:{_WEEKDAY}|{_PART_OF_DAY})){{0,2}}"  # "heute Abend"
_HOURS: Final = re.compile(
    rf"(?:(?<!\w)(?:(?P<word>um|ab|bis|gegen|seit)[ ](?:(?:ca\.?|circa|etwa|ungefähr)[ ])?"
    rf"|(?P<day>{_A_DATE}|{_DAYS})[,:]?[ ]){_CLOCK}"
    rf"|(?<!\w)(?:von|zwischen)\s{_CLOCK}(?=(?:\s?(?:uhr|h))?{_REACH}[0-9])"
    rf"|(?<![0-9])(?<![0-9][^\w\s])(?P<clear>[0-2]?[0-9][.:][0-5][0-9]|[0-2]?[0-9](?=\s?uhr)))"
    rf"(?:(?:\s?(?:uhr|h))?{_REACH}{_CLOCK})?\s?h(?!\w)",
    re.IGNORECASE,
)
# "Hauptstraße 7 bis 9h", "Hauptstraße 7 bis 9.30h": neither the "bis" nor the minutes tell what the 7 is
_BEFORE_BIS: Final = re.compile(r"[0-9]\W{0,3}(?:(?:uhr|h)\W{0,3})?\Z", re.IGNORECASE)
_FIRST_PART: Final = re.compile(rf"[0-9]\W{{0,3}}(?:(?:uhr|h)\W{{0,3}})?{_REACH}\Z", re.IGNORECASE)
_SENTENCE_END: Final = re.compile(r"(?:#|(?P<word>[^\W\d_]{3,}))\.\Z")
# "Hauptstraße Haus Nr. 7": only words for a house between the street and its number. The filter has made
# "No." and "Hausnr." an unknown word with a point.
_HOUSE_WORD: Final = r"(?:(?i:hausnummer|haus|nummer|nr)(?!\w))"
_HOUSE_NUMBER: Final = re.compile(
    rf"{_STREET_WORD.pattern}[^\w#§¤]{{0,5}}(?:{_HOUSE_WORD}[^\w#§¤]{{0,4}})+(?:¤\.[^\w#§¤]{{0,3}})?[0-9]"
)
_MONTHS: Final = (  # as `_plain` writes them
    "jan(?:uar)?|jaen(?:ner)?",
    "feb(?:ruar)?",
    "maerz|maer|mrz",
    "apr(?:il)?",
    "mai",
    "jun(?:i|o)?",
    "jul(?:i|ei)?",
    "aug(?:ust)?",
    "sept?(?:ember)?",
    "okt(?:ober)?",
    "nov(?:ember)?",
    "dez(?:ember)?",
)
_ORDINALS: Final = tuple(
    """erst zweit dritt viert fuenft sechst siebt acht neunt zehnt elft zwoelft dreizehnt vierzehnt fuenfzehnt sechzehnt
    siebzehnt achtzehnt neunzehnt zwanzigst einundzwanzigst zweiundzwanzigst dreiundzwanzigst vierundzwanzigst
    fuenfundzwanzigst sechsundzwanzigst siebenundzwanzigst achtundzwanzigst neunundzwanzigst dreissigst
    einunddreissigst""".split()
)


@lru_cache(maxsize=4)
def _long_numbers(year: int) -> re.Pattern[str]:
    """The only longer numbers that may leave besides times: amounts, and dates from last year on."""
    years = "|".join(str(y) for y in range(year - 1, year + _YEARS_AHEAD + 1))
    short = "|".join(str(y)[2:] for y in range(year - 1, year + _YEARS_AHEAD + 1))
    return re.compile(
        r"(?<![0-9])(?:"
        rf"(?<![0-9][^\w\s])(?:(?:{years}){_SEP}{_DAY}{_SEP}{_DAY}"
        rf"|{_DAY}{_SEP}{_DAY}(?:{_SEP}(?:{years})|[^\w\s:](?:{short})))"
        rf"|{_DAY}\s?\.\s?{_DAY}\.|{_DAY}\.(?:{years})|(?:{years})"
        r"|(?<![0-9][.,])[0-9]{1,3}(?:\.[0-9]{3})?,[0-9]{2}"
        r")(?![0-9])"
    )


def _birth_forms(born: date) -> str:
    """The usual ways to write the day of one birth, for a text as `_plain` writes it; the one place that knows them.

    Day and month together count, whatever year stands there or none; day and month in digits also swapped. Without a
    year two numbers need a mark: "3, 4 Kinder" is no date. Not known are words between the two ("3. im April")
    and numbers written out ("drei vier").
    """
    day, month, year = f"0?{born.day}", f"0?{born.month}", str(born.year)
    name, end = f"(?:{_MONTHS[born.month - 1]})(?![^\\W\\d_])", "(?![0-9]|:[0-9])"
    gap, mark = r"[^\w#]{1,5}", r"[^\w#,]{0,2}[./|–—-][^\w#,]{0,2}"
    any_year = r"(?:(?:19|20)[0-9]{2}|[0-9]{2})" + end
    spoken = f"{_ORDINALS[born.day - 1]}e[nrsm]?"
    spoken_month = rf"{_ORDINALS[born.month - 1]}e[nrsm]?(?![^\W\d_])"
    forms = [f"{a}{gap}{b}{gap}{any_year}" for a, b in ((day, month), (month, day))]
    forms += [f"{a}{mark}{b}{end}" for a, b in ((day, month), (month, day))]
    forms += [rf"(?:19|20)[0-9]{{2}}{gap}{a}{gap}{b}{end}" for a, b in ((day, month), (month, day))]
    forms += [rf"{day}(?:t?e[nrs]?)?[^\w#]{{0,5}}{name}", f"{year}{gap}{day}{gap}{name}"]
    forms += [rf"{day}\.[^\w#]{{0,4}}{spoken_month}"]
    words = [rf"{spoken}{gap}(?:{name}|{spoken_month}|{month}\.)"]
    words += [f"{name}{gap}(?:(?:19|20)[0-9]{{2}}{gap})?{day}{end}"]
    words += [f"{name}{gap}{spoken}(?![^\\W\\d_])"]
    return rf"(?<![0-9])(?:{'|'.join(forms)})|(?<![^\W_])(?:{'|'.join(words)})"


def _full_dates() -> re.Pattern[str]:
    """A day, a month and a year in a row: any date, for a text as `_plain` writes it."""
    gap, year = r"[^\w#,]{1,3}", "(?:(?:19|20)[0-9]{2}|[0-9]{2})(?![0-9])"
    name, spoken = f"(?:{'|'.join(_MONTHS)})", f"(?:{'|'.join(_ORDINALS)})e[nrsm]?"
    month = rf"(?:{gap}(?:{_DAY}|{spoken}){gap}|[^\w#]{{0,5}}{name}[^\w#]{{1,5}})"
    return re.compile(
        rf"(?<![0-9])(?:{_DAY}(?:t?e[nrs]?)?{month}{year}|(?:19|20)[0-9]{{2}}{gap}{_DAY}{gap}{_DAY}(?![0-9]))"
        rf"|(?<![^\W_]){spoken}{month}{year}"
    )


_FULL_DATE: Final = _full_dates()


def _birth_months(born: date) -> str:
    """Month and year of one birth. Beside a day they say nothing: a child may be born in the month of a normal date."""
    month, name, year = f"0?{born.month}", f"(?:{_MONTHS[born.month - 1]})(?![^\\W\\d_])", str(born.year)
    gap, end = r"[^\w#]{1,5}", "(?![0-9]|:[0-9])"
    forms = [f"{month}{gap}{year}{end}", f"{year}{gap}(?:{month}{end}|{name})", rf"{month}\s?/\s?{year[2:]}{end}"]
    words = [rf"{name}\s?['’]?{year[2:]}(?=\s{{0,3}}(?:[,.;!?)]|$))", rf"{name}[^\w#]{{0,5}}{year}{end}"]
    return rf"(?<![0-9])(?:{'|'.join(forms)})|(?<![^\W_])(?:{'|'.join(words)})"


class _Births(NamedTuple):
    days: re.Pattern[str]
    months: re.Pattern[str]


def _births(dates: Sequence[date]) -> _Births | None:
    if not dates:
        return None
    return _Births(*(re.compile("|".join(map(forms, dates))) for forms in (_birth_forms, _birth_months)))


def _tells_birth(text: str, births: _Births) -> bool:
    return births.days.search(text) is not None or births.months.search(_FULL_DATE.sub("#", text)) is not None


_NUMBER_RUN: Final = re.compile(r"[0-9]+(?:[^\w#]{1,8}[0-9]+)*")
_DATE_BEFORE: Final = re.compile(r"[0-9]\.[0-9]{1,2}\.\Z")
_FOUR_DIGITS: Final = re.compile(r"[0-9]{4}")  # alone only a coming year, which `_long_numbers` has taken out
# parts of a listed name that say nothing about who or what it is; alone they may leave
_NO_NAME: Final = frozenset(
    """a am an auf aus bei beim da das de del dem den der des di die du e ein eine einem einen einer eines fuer
    hinter ihr ihre im in la le mit nach neben ob oder of och ohne op te ten ter the ueber und unser unsere unserem
    unseren unserer unter van vom von vor y zu zum zur
    herr herrn hr hrn frau fr fraeulein frl familie familien fam tante onkel dr doktor prof professor med dent
    vet""".split()
)
_KIN: Final = frozenset("oma opa omi opi mama papa mami papi mutter vater bruder schwester cousin cousine".split())
_HOUSE: Final = re.compile(  # what a place is, not which one
    r"(?:kitas?|kinderg(?:arten|artens|aerten)|schul(?:e|en)?|praxis|praxen|haus|hauses|haeusern?|zentr(?:um|ums|en)"
    r"|vereine?|vereine?[ns]|kind|kinde[rs]|kindern|jugend|medizin|heilkunde)+"
    r"|kindertagesstaette|krippe|hort|tagesmutter|grundschule|musikschule|schwimmschule|sportverein|turnverein"
    r"|gemeinschaftspraxis|zahnarztpraxis|arztpraxis|klinik|krankenhaus|apotheke|strasse|str|stadt|bad|sankt|st"
    r"|turnhalle|kirche|gemeinde|buero|amt"
)
_ENDING: Final = "(?:s|es|n|en|ens)?"
_NO_SMALL_NAME: Final = re.compile(  # ordinary words that look like the small form of a listed name
    "(?:kirchen|maerchen|maedchen|brunchen|jaeckchen|matschen|solchen|haehnchen|plaetzchen|wuerstchen)s?"
)


def _plain(text: str) -> str:
    """The form in which names are compared: no case, ä as ae, ß as ss, no accents."""
    text = unicodedata.normalize("NFC", text).casefold().translate(_UMLAUTS)
    return "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))


def _small_forms(part: str) -> Iterator[str]:
    """ "roes", "ros" and "rose" of "rose", before "chen" and "lein"."""
    for stem in {part, re.sub(r"[aeiouy]$", "", part)}:
        yield from {stem, re.sub(r"a(?=u[^aeiou]*$)|(?<!a)[aou](?=[^aeiou]*$)", r"\g<0>e", stem)}


def _spellings(names: Sequence[Name]) -> set[str]:
    """A pattern for every listed name and every part of one that tells who or what it is, with its endings."""
    forms: set[str] = set()
    for name in names:
        person = name.art.casefold() == "person"
        for written in (name.name, *name.spitznamen):
            parts = re.findall(r"[0-9]+|[^\W\d_]+", _plain(written))
            if not parts:
                continue
            everyday = everyday_endings(written) if person else {}
            if len(parts) > 1:
                forms.add(r"\W{0,4}".join(parts) + _ENDING)
            for part in parts:
                if len(parts) > 1 and (len(part) < 2 or part.isdigit() or part in _NO_NAME):
                    continue
                if len(parts) > 1 and (part in _KIN if person else _HOUSE.fullmatch(part)):
                    continue
                ordinary = "|".join(sorted(everyday.get(part, (frozenset(), True))[0]))  # "lassen" is no form of Lasse
                forms.add(part + (rf"(?!(?:{ordinary})(?![^\W\d_]))" if ordinary else "") + _ENDING)
                forms |= {f"{stem}(?:chen|lein)s?" for stem in _small_forms(part) if len(stem) > 2}
    return forms


def _name_forms(names: Sequence[Name]) -> re.Pattern[str] | None:
    """All of them as words of their own."""
    forms = _spellings(names)
    return re.compile(rf"(?<![^\W\d_])(?:{'|'.join(sorted(forms))})(?![^\W\d_])") if forms else None


def _confirmed(plain_words: Sequence[str], names: Sequence[Name]) -> frozenset[str]:
    """The confirmed words without those that have a listed name in them: "Mikafest" is about Mika."""
    inside = re.compile("|".join(sorted(_spellings(names))) or r"(?!)")
    return frozenset(
        word
        for word in map(_plain, plain_words)
        if all(_NO_SMALL_NAME.fullmatch(found.group()) for found in inside.finditer(word))
    )


def _may_start(text: str, before: _Token | None, start: int, word: str) -> bool:
    """Does a sentence start at this word, so that it may have a capital? The rule is the filter's own.

    A mistake in it must not open both layers: here a mark or a line break has to stand before the word as well.
    """
    end = before.end if before else 0
    if before and not any(mark in text[end:start] for mark in ".!?:\n"):
        return False
    # the point of "24.12." belongs to the date, as in the filter
    date_end = end + 1 if _DATE_BEFORE.search(text, max(0, end - 5), end + 1) else 0
    if _starts_sentence(text, before, start, date_end):
        return True
    return _AFTER_COLON.fullmatch(text, max(end, date_end), start) is not None and not is_surname(word)


def _opens(front: str) -> bool:
    """Does a new sentence start behind this text? A day there is one, elsewhere it may be a street: "Alter Sonntag 7h".

    A line is new only behind a finished one, else "Straße des" could stand there.
    """
    before = front.rstrip()
    gap = front[len(before) :]
    if not before or gap.count("\n") > 1:
        return True
    end = _SENTENCE_END.search(before[-40:])
    if end is not None and (word := end["word"]):
        if _plain(word) in _ABBREVIATIONS | _TITLES or _STREET_WORD.fullmatch(word):  # "Lange Straße. 17. Juni 7h"
            return False
    return gap != "" and (end is not None or before[-1] in "!?" or (before[-1] == ":" and "\n" in gap))


def _hours(text: str) -> set[int]:
    """The places of the times of day at which an "h" is an hour, because the text says so."""
    found: set[int] = set()
    start = 0
    while hour := _HOURS.search(text, start):
        front, start = text[: hour.start()], hour.end()
        if hour["day"] is not None:
            if not _opens(front):
                start = hour.end("day")  # an hour with minutes may stand behind it
                continue
        elif (hour["clear"] and _FIRST_PART.search(front[-40:])) or (
            _plain(hour["word"] or "") == "bis" and _BEFORE_BIS.search(front[-40:])
        ):
            continue
        found.update(range(*hour.span()))
    return found


def _is_safe_text(
    text: str,
    listed: re.Pattern[str] | None,
    births: _Births | None,
    confirmed: frozenset[str],
    now: date,
    index: _Index,
) -> bool:
    """True if a text holds only known words, valid placeholders, short numbers and the allowed marks.

    `index`: the names of this text once more, for the known words that tell one ("Laternenbasteln" beside a "Laterne").
    """
    if not all(c.isalpha() or c in "0123456789" or c in _MARKS for c in text):
        return False
    marked = _PLACEHOLDER.sub(lambda m: {"DATUM": "§", "UNBEKANNT": "¤"}.get(m.group().partition("_")[0], "#"), text)
    rest = re.sub("[§¤]", "#", marked)
    if "_" in rest:
        return False
    hours = _hours(marked)
    before: _Token | None = None  # the word, number or placeholder before
    for found in _PIECE.finditer(rest):
        word = found.group()
        if word == "h" and found.start() in hours:
            before = _Token(found.start(), found.end(), "word", "hour")  # a sentence may start behind it
            continue
        starts = _may_start(rest, before, found.start(), word)
        kind = "number" if word.isdigit() else "word"
        before = _Token(found.start(), found.end(), kind, "name" if word == "#" else _plain(word))
        if not word.isalpha() or _plain(word) in confirmed:
            continue
        if is_known(word, starts) and not tells_a_name(word, index):
            continue
        if not (word.isupper() and is_known(word[0] + word[1:].lower(), False)) or tells_a_name(word, index):
            return False
    if _HOUSE_NUMBER.search(_TIME.sub("#", marked)):
        return False
    timeless = _TIME.sub("#", rest)
    if births is not None and _tells_birth(_plain(timeless), births):
        return False
    runs = _NUMBER_RUN.findall(_long_numbers(now.year).sub("#", timeless))
    if any(sum(c.isdigit() for c in run) > _MOST_DIGITS or _FOUR_DIGITS.search(run) for run in runs):
        return False
    return listed is None or all(_NO_SMALL_NAME.fullmatch(m.group()) for m in listed.finditer(_plain(rest)))


def _is_age(years: object) -> bool:
    return type(years) is int and 0 <= years <= 130  # never a year of birth


def _are_numbered(placeholders: set[str]) -> bool:
    """True if every kind is numbered 1, 2, 3 ... without a gap, so that no other number can hide in a placeholder."""
    found: dict[str, set[int]] = {}
    for placeholder in placeholders:
        kind, _, number = placeholder.partition("_")
        found.setdefault(kind, set()).add(int(number))
    return all(numbers == set(range(1, len(numbers) + 1)) for numbers in found.values())


def _is_safe(
    body: bytes,
    run: str,
    names: Sequence[Name],
    plain_words: Sequence[str],
    now: date,
    own: Sequence[Sequence[str]] = (),
    hidden: Sequence[Sequence[Name]] = (),
) -> bool:
    """The last check of the finished bytes. Whatever it cannot read is not safe.

    `own`: for each text the words Claude wrote there itself. They pass in that text only, and none on a list of names.
    `hidden`: for each text what was hidden when it was made. There it counts like a listed name or birth date.
    """
    try:
        head, tail = _FRAMES[run]
        middle = body[len(head) : len(body) - len(tail)]
        if body != head + middle + tail:  # model, instruction, schema, effort, limits: what this file was loaded with
            return False
        content = json.loads(middle)
        user = json.loads(content)
        if _compact(content).encode() != middle or _compact(user) != content:  # nothing beside the parsed values
            return False
        confirmed = _confirmed(plain_words, names)
        today, texts, ages, birthday = (user.pop(label, None) for label in FIELDS)
        is_in_order = (
            isinstance(texts, list)
            if run == TALK
            else isinstance(texts, dict) and list(texts) == [str(n + 1) for n in range(len(texts))]
        )
        texts = texts if isinstance(texts, list) else list(texts.values())
        placeholders = {found for text in texts for found in _PLACEHOLDER.findall(text)}
        here = [(*names, *more) for more in hidden or [()] * len(texts)]
        forms = {all_here: _name_forms(all_here) for all_here in here}
        index = {all_here: _Index(all_here) for all_here in forms}
        births = {all_here: _births([n.geburtsdatum for n in all_here if n.geburtsdatum]) for all_here in here}
        mine = [
            _confirmed([w for w in one if not is_listed(w)], all_here)
            for one, all_here in zip(own or [()] * len(texts), here, strict=True)
        ]
        return (
            user == {}
            and today in {_day_text(day) for day in _todays(now)}
            and is_in_order
            and all(
                _is_safe_text(text, forms[all_here], births[all_here], confirmed | free, now, index[all_here])
                for text, all_here, free in zip(texts, here, mine, strict=True)
            )
            and _are_numbered(placeholders)
            and (ages is None or (set(ages) <= placeholders and all(map(_is_age, ages.values()))))
            and (birthday is None or (run == "durchdenken" and _BIRTHDAY.fullmatch(birthday) is not None))
        )
    except Exception:
        return False


def _day_text(day: date) -> str:
    return f"{WEEKDAYS[day.weekday()]}, {day:%d.%m.%Y}"


def _todays(now: date) -> tuple[date, date]:
    """What a caller may call today: a message sent before midnight may be asked about after it."""
    return now, now - timedelta(days=1)


def _compact(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


# ---- the door --------------------------------------------------------------------------------------------------------


class RunSettings(NamedTuple):
    system: str
    schema: str  # JSON text: nothing can change a part of it
    effort: str
    max_tokens: int  # with the thinking
    seconds: float  # for the call with its retry
    filtered_as: str  # the run the text was filtered for: what may leave depends on it
    most: int = 2  # requests of one call: the first and its retry


RUN_SETTINGS: Final[Mapping[str, RunSettings]] = MappingProxyType(
    {
        "verstehen": RunSettings(verstehen.SYSTEM, _compact(verstehen.SCHEMA), "low", 4096, 20.0, "verstehen"),
        # the second look at one message: it goes out once, and only in the time the first one has left
        "zuordnen": RunSettings(zuordnen.SYSTEM, _compact(zuordnen.SCHEMA), "low", 4096, 20.0, "verstehen", 1),
        # a whole answer; it goes out once, because the parent waits
        TALK: RunSettings(gespraech.SYSTEM, _compact(gespraech.SCHEMA), "low", 4096, 20.0, "verstehen", 1),
        "durchdenken": RunSettings(
            durchdenken.SYSTEM, _compact(durchdenken.SCHEMA), "medium", 16000, 30.0, "durchdenken"
        ),
        "wochenausblick": RunSettings(  # "high" took 32 to 36 seconds in real runs, "medium" 17 to 18
            wochenausblick.SYSTEM, _compact(wochenausblick.SCHEMA), "medium", 16000, 30.0, "wochenausblick"
        ),
        "vorbereiten": RunSettings(
            vorbereiten.SYSTEM, _compact(vorbereiten.SCHEMA), "medium", 16000, 30.0, "vorbereiten"
        ),
        "weitblick": RunSettings(weitblick.SYSTEM, _compact(weitblick.SCHEMA), "high", 16000, 30.0, "weitblick"),
        "probe": RunSettings(probe.SYSTEM, _compact(probe.SCHEMA), "low", 4096, 20.0, "verstehen"),
    }
)


def _body(settings: RunSettings, text: str) -> bytes:
    schema = json.loads(settings.schema)
    return _request_body(settings.system, text, schema, effort=settings.effort, max_tokens=settings.max_tokens)


def _frame(settings: RunSettings) -> tuple[bytes, bytes]:
    """The request before and after its user text."""
    head, _, tail = _body(settings, "").partition(b'"content":""}]')
    return head + b'"content":', b"}]" + tail


_FRAMES: Final = MappingProxyType(dict(zip(RUN_SETTINGS, map(_frame, RUN_SETTINGS.values()), strict=True)))


def _is_storable(value: object) -> bool:
    """True if no text in a parsed answer, name or value, has a NUL or half a character ("\\u0000", "\\ud800")."""
    if isinstance(value, dict):
        return all(_is_storable(k) and _is_storable(v) for k, v in value.items())
    if isinstance(value, list):
        return all(map(_is_storable, value))
    return not (isinstance(value, str) and _NO_TEXT.search(value))


def _is_good_json(text: str) -> bool:
    """True if an answer is one JSON object, read strictly, and every text in it can be stored."""
    try:
        data = _strict_loads(text)
        return isinstance(data, dict) and _is_storable(data)
    except _Abort, RecursionError:
        return False


def _berlin_today() -> date:
    return datetime.now(_BERLIN).date()


_monotonic: Final = time.monotonic


class _OpenDoor:
    """What belongs to the process until its next start: the transport with its key, the requests of this day, a pause.

    For one thread. `log` gets one line per call and one when Claude is switched off: fixed words and numbers, never a
    text. `fixed` is the day of a measuring door; the normal way of moss has none.
    """

    def __init__(self, transport: _Transport | None, log: Callable[[str], None], fixed: date | None) -> None:
        self._transport = transport
        self._log = log
        self._fixed = fixed
        self._day = _berlin_today()
        self._days = {self._day}  # every day that was seen: none of them starts a second count
        self._sent_before = 0  # requests of the transport before this day; it counts each one before it is sent
        self._paused_until = float("-inf")
        self._told = False
        self._results: Counter[str] = Counter()
        self._tell()

    def stats(self) -> dict[str, Any]:
        sent = self._transport.stats() if self._transport else {}
        return {
            "results": dict(self._results),
            "requests": sent.get("requests", 0),
            "input_tokens": sent.get("input_tokens", 0),
            "output_tokens": sent.get("output_tokens", 0),
            "statuses": sent.get("statuses", {}),
        }

    def _off(self) -> Reason | None:
        return self._transport._off if self._transport else "key"

    def _say(self, line: str) -> None:
        with contextlib.suppress(Exception):  # a log that is gone must not cost the answer
            self._log(f"claude {line}" if self._fixed is None else f"claude measuring {line}")

    def _tell(self) -> None:
        """One notice, not one per call."""
        if (reason := self._off()) is not None and not self._told:
            self._told = True
            self._say(f"off until restart: {reason}")

    def _call(self, run: str, filtered: Filtered, today: date, within: float) -> Answer | Failed:
        body = request_bytes(run, filtered, today)  # refuses whatever the filter did not build
        before, start = self.stats(), _monotonic()
        result = self._try(run, body, filtered, today, within)
        after, seconds = self.stats(), _monotonic() - start
        word = result.reason if isinstance(result, Failed) else "ok"
        self._results[word] += 1
        statuses = Counter(after["statuses"]) - Counter(before["statuses"])
        line = [f"{run} {word}", f"status={','.join(map(str, statuses.elements())) or '-'}"]
        line.append(f"ms={round(seconds * 1000)}")
        line += [
            f"{short}={after[key] - before[key]}" for short, key in (("in", "input_tokens"), ("out", "output_tokens"))
        ]
        kinds = filtered.counts
        self._say(" ".join(line + [f"{kind}={kinds[kind]}" for kind in sorted(kinds)]))
        self._tell()
        return result

    def _try(self, run: str, body: bytes, filtered: Filtered, today: date, within: float) -> Answer | Failed:
        if self._transport is None:
            return Failed("key")
        if (off := self._off()) is not None:
            return Failed(off)
        if _monotonic() < self._paused_until:
            return Failed("budget")
        now = _berlin_today()
        if today not in (_todays(now) if self._fixed is None else (self._fixed,)):
            return Failed("date")
        if now > self._day and now not in self._days:  # a calendar that goes to and fro opens no new count
            self._sent_before = self._transport.stats()["requests"]
        self._day = now
        self._days.add(now)
        left = MAX_REQUESTS - (self._transport.stats()["requests"] - self._sent_before)
        left -= KEPT_FREE if run == TALK else 0
        if left < 1:
            return Failed("limit")
        names, plain_words = filtered.names, filtered.plain_words
        if not _is_safe(body, run, names, plain_words, self._fixed or now, filtered.own, filtered.hidden):
            return Failed("blocked")
        settings = RUN_SETTINGS[run]
        answer = self._transport.send(body, _monotonic() + min(settings.seconds, within), min(left, settings.most))
        if isinstance(answer, Failed):
            if answer.reason == "budget":
                self._paused_until = _monotonic() + PAUSE
            return answer
        return answer if _is_good_json(answer.text) else Failed("answer")


_open_door: _OpenDoor | None = None  # set once by `_open_the_door`; only tests put it back


def _open_the_door(key_file: str, log: Callable[[str], None], fixed: date | None) -> None:
    global _open_door
    if _open_door is not None:
        raise RuntimeError("one door per process")
    transport = None
    with contextlib.suppress(KeyRefusedError):
        transport = _Transport(_read_key(key_file))
    _open_door = _OpenDoor(transport, log, fixed)


class Door:
    """The one door of this process, an empty handle: nothing a caller holds leads to the transport or its counters.

    `key_file` holds the key, `log` gets the lines of `_OpenDoor`. A second door is refused, because the limit of a day,
    the pause and "off until restart" must hold for the whole process.
    """

    __slots__ = ()

    def __init__(self, key_file: str, log: Callable[[str], None]) -> None:
        _open_the_door(key_file, log, None)

    def __repr__(self) -> str:
        return "Door()"

    def stats(self) -> dict[str, Any]:
        """Only numbers under fixed words."""
        return _open_door.stats() if _open_door else {}


def measuring_door(key_file: str, log: Callable[[str], None], day: date) -> Door:
    """The one door of this process with `day` as its today until the process ends. Only for invented texts.

    `tests/test_llm_scans.py` names the only two scripts that may call it.
    """
    if type(day) is not date:
        raise TypeError("a measuring door needs a date")
    _open_the_door(key_file, log, day)
    return Door.__new__(Door)


def request_bytes(run: str, filtered: Filtered, today: date) -> bytes:
    """The finished request, as `ask` sends it. Nothing is sent: the release gate hashes it for fixed probe texts."""
    if type(filtered) is not Filtered:
        raise TypeError("only a filtered value")
    if type(today) is not date:
        raise TypeError("today must be a date")
    settings = RUN_SETTINGS.get(run)
    if settings is None or filtered.run != settings.filtered_as:
        raise ValueError("unknown run, or filtered for another one")
    texts = [*filtered.texts] if run == TALK else {str(n): text for n, text in enumerate(filtered.texts, 1)}
    values = (_day_text(today), texts, dict(filtered.ages), filtered.birthday)
    user = {label: value for label, value in zip(FIELDS, values, strict=True) if value}  # no empty label
    return _body(settings, _compact(user))


def may_pass(run: str, filtered: Filtered, today: date) -> bool:
    """Would the last check let this request out? Nothing is sent. For a caller that puts many texts into one request:
    one of them that is refused must not hold back the others. `ask` checks the whole request all the same."""
    body = request_bytes(run, filtered, today)
    return _is_safe(body, run, filtered.names, filtered.plain_words, today, filtered.own, filtered.hidden)


def ask(door: Door, run: str, filtered: Filtered, today: date, within: float = MAX_TOTAL) -> Answer | Failed:
    """Send one filtered request and return its answer. The only way to the Claude API.

    The last check takes the names and the confirmed words from the filtered value, so no caller can open it. A wrong
    call raises and sends nothing. The placeholders stay in the answer: `privacy.restore` puts the names back.
    `within`: seconds, for a caller that has less time left than the run may take.
    """
    if type(door) is not Door or _open_door is None:
        raise TypeError("a door is needed")
    return _open_door._call(run, filtered, today, within)
