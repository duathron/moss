"""The small model on this device (part W11-2, docs/pi.md): moss asks it over a Unix socket, and nothing leaves for it.

It does two things. Behind the word lists it says whether a text is about health: a yes keeps the text away from Claude,
a no changes nothing. And it reads a message that Claude does not read. It never frees what the lists hold back, never
saves anything and never answers a yes or no of moss.

One question for each connection, one line of JSON there and back; the caller sets the limit and closes. Without the
service, or if it is too slow, the word lists alone decide, as before.

What it has said of a text stays in memory only, and no text and no verdict is logged, stored or in a `repr`. A yes for
a plan, a fact or a list is stored with it as its health mark by whoever stores it. All of this belongs to the one
thread that answers messages.
"""

import json
import re
import socket
import stat
import unicodedata
from collections.abc import Callable, Iterable
from pathlib import Path
from time import monotonic
from typing import Any, Final

SOCKET: Final = "~/.config/moss/modell/socket"
CONNECT: Final = 0.3  # seconds
HEALTH: Final = 6.0  # seconds for a short text
FURTHER: Final = 2.0  # and for each further piece of a longer one: the service judges it sentence by sentence
SHORT: Final = 25  # characters: a shorter sentence is judged together with the next one
LONG: Final = 200  # a longer one is cut
LONGEST: Final = 90.0  # nobody waits longer than that, then the word lists alone decide
READING: Final = 15.0
WHOLE: Final = 400  # characters: a longer text is not read here
READY: Final = 1.0  # to say whether it is ready
FAILS: Final = 2  # so many lost answers in a row begin a pause
PAUSE: Final = 60.0
BACK_OFF: Final = 300.0  # after a lost answer in the background
STARTING: Final = 600.0  # so long moss waits for a model that is loading
FIRST: Final = 120.0  # so long after the start of moss the service may not even have its socket yet
BROKEN: Final = 3600.0
MOST: Final = 20_000  # texts of each kind that are remembered
_ANSWER: Final = 64 * 1024  # bytes

Lost = str  # why there is no answer: "absent", "starting", "stopped", "other" or "failed"


def _key(text: str) -> str:
    """The words of a text, each between two spaces: `a in b` then compares whole words."""
    words = re.findall(r"\w+", unicodedata.normalize("NFKC", text).casefold())
    return f" {' '.join(words)} " if words else ""


def _time_for(text: str) -> float:
    """How long the answer about this text may take."""
    ends = len(re.findall(r"[.!?]\s|\n", text.strip()))
    return min(HEALTH + FURTHER * (min(ends, len(text) // SHORT) + len(text) // LONG), LONGEST)


class Model:
    """`path` None: there is no such model. `clock` is a monotonic clock."""

    def __init__(self, path: Path | None = None, clock: Callable[[], float] = monotonic) -> None:
        self._path, self._clock = path, clock
        self._yes: dict[str, None] = {}
        self._no: dict[str, None] = {}
        self._apart: dict[str, None] = {}  # harmless, though it is a part of something about health
        self._waiting: dict[str, str] = {}  # texts for `idle`, by their key
        self._begun = self._heard = clock()  # when it has answered last
        self._fails, self._last_fail, self._idle_from = 0, 0.0, 0.0
        self._lost = 0  # lost answers in a row, those in the background too
        self._is_gone = False  # there is a socket, but nobody behind it
        self._loading: float | None = None  # since when it says that it is loading

    # ---- health ----

    def health(self, text: str, *, alone: bool = False) -> bool:
        """Is this about health? Asked on the spot if it is not known. Without an answer it is not, as far as the model
        goes. A part of a text that was held back is held back too, but for one judged `alone`, and then without an
        answer it is held."""
        key = _key(text)
        if alone and key in self._no:
            self._apart[key] = None
        known = self._verdict(key)
        if known is not None and not (alone and known and key not in self._yes):
            return known
        answer = self._ask({"was": "gesundheit", "text": text}, _time_for(text))
        return self._learn(key, answer, alone=alone) if isinstance(answer, dict) else alone

    def any_health(self, texts: Iterable[str]) -> bool:
        """Is one of these texts, which stand on their own, about health? One question for all that are new, and only if
        that is a yes one for each of them."""
        new = []
        for text in dict.fromkeys(texts):
            known = self._verdict(_key(text))
            if known:
                return True
            if known is None:
                new.append(text)
        if len(new) < 2:
            return any(map(self.health, new))
        return self.health("\n".join(new)) and any([self.health(text, alone=True) for text in new])

    def holds(self, text: str) -> bool:
        """What is known already, without a question."""
        return self._verdict(_key(text)) is True

    def said_yes(self, text: str) -> bool:
        """Has the model said so of this very text, and not only of one around it?"""
        return _key(text) in self._yes

    def may_go(self, *texts: str) -> bool:
        """May these go along beside something else? While there is a model only what it has seen; it sees the rest
        later."""
        known = {text: self._verdict(_key(text)) for text in texts}
        if any(known.values()):
            return False
        new = [text for text, verdict in known.items() if verdict is None]
        if not new or not self._is_there():
            return True
        self.see_later(new)
        return False

    def see_later(self, texts: Iterable[str]) -> None:
        for text in texts:
            key = _key(text)
            if len(self._waiting) < MOST and self._verdict(key) is None:
                self._waiting.setdefault(key, text)

    def judge(self, texts: Iterable[str], within: float) -> None:
        """As many of these as there is time for, now."""
        end = self._clock() + within
        for text in texts:
            if self._clock() >= end:
                return
            self.health(text)

    def idle(self, stop: Callable[[], bool]) -> None:
        """One text that waits, while nobody else does: `stop` ends it."""
        while self._waiting and self._clock() >= self._idle_from:
            key, text = next(iter(self._waiting.items()))
            if self._verdict(key) is not None:
                del self._waiting[key]
                continue
            answer = self._ask({"was": "gesundheit", "text": text}, _time_for(text), stop)
            if isinstance(answer, dict):
                self._learn(key, answer)
            if answer in ("failed", "other"):  # behind all the others, and not at once
                self._idle_from = self._clock() + BACK_OFF
                self._waiting[key] = self._waiting.pop(key)
            return

    def has_waiting(self) -> bool:
        return bool(self._waiting)

    def _verdict(self, key: str) -> bool | None:
        """`key` of a text; None: nobody has said anything about it yet."""
        if not key or key in self._apart:
            return False
        is_more = key.count(" ") > 2  # a single word says too little of the text it stands in
        if key in self._yes or any((is_more and key in held) or held in key for held in self._yes):
            return True
        return False if key in self._no or any(key in seen for seen in self._no) else None

    def _learn(self, key: str, answer: dict[str, Any], *, alone: bool = False) -> bool:
        is_health = bool(answer["ja"])
        kept = self._yes if is_health else self._apart if alone else self._no
        kept[key] = None
        if len(kept) > MOST:
            del kept[next(iter(kept))]
        self._waiting.pop(key, None)
        return is_health

    # ---- understanding ----

    def read(self, text: str, today: str) -> str | None:
        """What the model makes of a message, as the JSON of the run "verstehen". The caller checks it."""
        if len(text) > WHOLE:
            return None
        answer = self._ask({"was": "verstehen", "text": text, "heute": today}, READING)
        return answer["antwort"] if isinstance(answer, dict) else None

    # ---- how it is ----

    def is_starting(self) -> bool:
        """Is it loading? For at most ten minutes, then moss goes on without it."""
        if self._path is None or not self._path.parent.is_dir():
            return False
        answer = self._ask({"was": "bereit"}, READY)
        if answer == "absent":
            return self._clock() < self._begun + FIRST
        return answer == "starting" and self._is_there()

    def is_broken(self) -> bool:
        """It is set up, but has not answered for an hour and does not now."""
        if not self.is_set_up() or self._clock() < self._heard + BROKEN:
            return False
        return not isinstance(self._ask({"was": "bereit"}, READY), dict)

    def is_set_up(self) -> bool:
        return self._path is not None and _is_socket(self._path)

    def _is_there(self) -> bool:
        """Will it answer soon? Else nothing waits for it."""
        if self._is_gone or self._lost >= FAILS or not self.is_set_up():
            return False
        return self._loading is None or self._clock() < self._loading + STARTING

    def _is_paused(self) -> bool:
        return self._fails >= FAILS and self._clock() < self._last_fail + PAUSE

    # ---- the line ----

    def _ask(
        self, question: dict[str, str], limit: float, stop: Callable[[], bool] | None = None
    ) -> dict[str, Any] | Lost:
        """The checked answer, or why there is none. With `stop` it is work in the background: then a lost answer says
        nothing about the pause, a long text of the calendar must not switch off the guard for messages."""
        if not self.is_set_up() or (question["was"] != "bereit" and self._is_paused()):
            return "absent"
        self._is_gone = False
        try:
            answer = _checked(question["was"], self._exchange(question, limit, stop))
        except FileNotFoundError, ConnectionRefusedError, PermissionError:
            self._is_gone = True
            return "absent"
        except InterruptedError:
            return "stopped"
        except Exception:
            answer = "failed"
        if isinstance(answer, dict):
            self._lost, self._loading, self._heard = 0, None, self._clock()
            self._fails = self._fails if question["was"] == "bereit" else 0
        elif answer == "starting":
            self._loading = self._clock() if self._loading is None else self._loading
        elif answer == "failed":
            self._lost += 1
            if stop is None and question["was"] != "bereit":
                self._fails += 1
                self._last_fail = self._clock()
        return answer

    def _exchange(self, question: dict[str, str], limit: float, stop: Callable[[], bool] | None) -> bytes:
        end, got = monotonic() + limit, b""
        with socket.socket(socket.AF_UNIX) as line:
            line.settimeout(CONNECT)
            line.connect(str(self._path))
            line.sendall(json.dumps(question, ensure_ascii=False).encode("utf-8", "replace") + b"\n")
            while b"\n" not in got and len(got) <= _ANSWER:
                if stop is not None and stop():
                    raise InterruptedError
                if (left := end - monotonic()) <= 0:
                    raise TimeoutError
                line.settimeout(left if stop is None else min(left, 0.1))
                try:
                    more = line.recv(_ANSWER)
                except TimeoutError:
                    continue
                if not more:
                    break
                got += more
        return got


def _is_socket(path: Path) -> bool:
    try:
        return stat.S_ISSOCK(path.stat().st_mode)
    except OSError:
        return False


def _checked(asked: str, line: bytes) -> dict[str, Any] | Lost:
    """An answer in the one form that belongs to the question."""
    data = json.loads(line)
    name, kind = {"gesundheit": ("ja", bool), "verstehen": ("antwort", str), "bereit": ("bereit", bool)}[asked]
    if isinstance(data, dict) and set(data) == {name} and type(data[name]) is kind:
        return data
    problem = data.get("fehler") if isinstance(data, dict) else None
    if problem == "startet":
        return "starting"
    return "other" if problem in ("frage", "zu lang") else "failed"


_model = Model()


def use(model: Model) -> None:
    """The model of this process, from its start on. Before that, and in every measurement, there is none."""
    global _model
    _model = model


def here() -> Model:
    return _model
